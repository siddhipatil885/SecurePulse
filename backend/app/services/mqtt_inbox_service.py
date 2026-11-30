"""Durable MQTT event inbox ingestion and processing service."""

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import random
import time
from typing import Any, Callable

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.domain.events import DetectionEvent
from app.integrations.frigate import FrigateEventParser, FrigatePayloadError
from app.models.camera import Camera
from app.models.mqtt_inbox import MQTTEventInbox
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor, EventProcessResult

logger = logging.getLogger(__name__)


@dataclass
class MQTTMetrics:
    """In-memory observability metrics for MQTT event ingestion."""

    messages_received: int = 0
    messages_persisted: int = 0
    messages_processed: int = 0
    messages_duplicate: int = 0
    messages_failed: int = 0
    messages_dead_letter: int = 0
    reconnect_count: int = 0
    last_connected_at: datetime | None = None
    last_message_received_at: datetime | None = None
    last_message_processed_at: datetime | None = None
    ingestion_latency_sum_ms: float = 0.0
    ingestion_latency_count: int = 0
    processing_latency_sum_ms: float = 0.0
    processing_latency_count: int = 0

    def record_ingestion_latency(self, latency_ms: float) -> None:
        self.ingestion_latency_sum_ms += latency_ms
        self.ingestion_latency_count += 1

    def record_processing_latency(self, latency_ms: float) -> None:
        self.processing_latency_sum_ms += latency_ms
        self.processing_latency_count += 1

    def to_dict(self) -> dict[str, Any]:
        avg_ingestion_ms = (
            self.ingestion_latency_sum_ms / self.ingestion_latency_count
            if self.ingestion_latency_count > 0
            else 0.0
        )
        avg_processing_ms = (
            self.processing_latency_sum_ms / self.processing_latency_count
            if self.processing_latency_count > 0
            else 0.0
        )
        return {
            "messages_received": self.messages_received,
            "messages_persisted": self.messages_persisted,
            "messages_processed": self.messages_processed,
            "messages_duplicate": self.messages_duplicate,
            "messages_failed": self.messages_failed,
            "messages_dead_letter": self.messages_dead_letter,
            "reconnect_count": self.reconnect_count,
            "last_connected_at": (
                self.last_connected_at.isoformat() if self.last_connected_at else None
            ),
            "last_message_received_at": (
                self.last_message_received_at.isoformat()
                if self.last_message_received_at
                else None
            ),
            "last_message_processed_at": (
                self.last_message_processed_at.isoformat()
                if self.last_message_processed_at
                else None
            ),
            "average_ingestion_latency_ms": round(avg_ingestion_ms, 2),
            "average_processing_latency_ms": round(avg_processing_ms, 2),
        }


class MQTTInboxService:
    """Manages transactional inbox persistence, idempotency, retries, and DLQ."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings | None = None,
        parser: FrigateEventParser | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings or get_settings()
        self.parser = parser or FrigateEventParser()
        self.metrics = MQTTMetrics()
        self._work_available = asyncio.Event()
        self._running = False
        self._worker_task: asyncio.Task[None] | None = None
        self._processor_factory: Callable[[], EventProcessor] | None = None
        self._processor_builder: Callable[[AsyncSession], EventProcessor] | None = None

    def set_processor_factory(self, factory: Callable[[], EventProcessor]) -> None:
        self._processor_factory = factory

    def set_processor_builder(self, builder: Callable[[AsyncSession], EventProcessor]) -> None:
        self._processor_builder = builder

    async def ingest_message(self, topic: str, payload_bytes: bytes) -> bool:
        """Persist raw event into mqtt_event_inbox before ACK.
        
        Returns:
            True if persisted or recognized as duplicate (safe to ACK).
            False if database persistence failed (do NOT ACK; broker must retry).
        """
        start_time = time.monotonic()
        self.metrics.messages_received += 1
        self.metrics.last_message_received_at = datetime.now(timezone.utc)

        # 1. Parse and validate payload
        try:
            detection = self.parser.parse(payload_bytes)
        except (FrigatePayloadError, ValueError, Exception) as parse_error:
            # Malformed, non-JSON, invalid UTF-8, or unexpected shape payload:
            # Durably quarantine in DEAD_LETTER before allowing MQTT ACK.
            b64_payload = base64.b64encode(payload_bytes).decode("ascii")
            sha = hashlib.sha256(payload_bytes).hexdigest()
            idempotency_key = f"malformed:{topic}:{sha}"
            now = datetime.now(timezone.utc)

            try:
                async with self.session_factory() as session:
                    existing = await session.scalar(
                        select(MQTTEventInbox).where(
                            MQTTEventInbox.idempotency_key == idempotency_key
                        )
                    )
                    if existing is not None:
                        self.metrics.messages_duplicate += 1
                        # Already safely quarantined; ACK duplicate to broker
                        return True

                    quarantine_item = MQTTEventInbox(
                        idempotency_key=idempotency_key,
                        topic=topic,
                        source_system="frigate",
                        source_event_id=f"malformed-{sha[:16]}",
                        event_phase="malformed",
                        revision="0",
                        camera_name="unknown",
                        object_type="unknown",
                        confidence=0.0,
                        property_id=None,
                        camera_id=None,
                        status="DEAD_LETTER",
                        retry_count=0,
                        max_retries=self.settings.mqtt_inbox_max_retries,
                        last_error=str(parse_error)[:2000],
                        error_reason=type(parse_error).__name__,
                        payload={
                            "encoding": "base64",
                            "raw": b64_payload,
                            "byte_length": len(payload_bytes),
                        },
                        occurred_at=now,
                        received_at=now,
                    )
                    session.add(quarantine_item)
                    await session.commit()

                self.metrics.messages_failed += 1
                self.metrics.messages_dead_letter += 1
                logger.warning(
                    "Durably quarantined malformed MQTT event in DEAD_LETTER",
                    extra={
                        "topic": topic,
                        "byte_length": len(payload_bytes),
                        "error_reason": type(parse_error).__name__,
                    },
                )
                return True
            except IntegrityError:
                self.metrics.messages_duplicate += 1
                return True
            except Exception as db_err:
                self.metrics.messages_failed += 1
                logger.error(
                    "Database failure while quarantining malformed MQTT event; refusing to ACK",
                    extra={"topic": topic, "error": str(db_err)},
                    exc_info=True,
                )
                return False

        lifecycle = detection.metadata.get("event_phase") or detection.metadata.get("lifecycle") or "update"
        revision = detection.metadata.get("revision") or "0"
        idempotency_key = f"{detection.source}:{detection.source_event_id}:{lifecycle}:{revision}"

        # 2. Persist in database transaction
        try:
            async with self.session_factory() as session:
                # Check for existing record
                stmt = select(MQTTEventInbox).where(
                    MQTTEventInbox.idempotency_key == idempotency_key
                )
                existing = await session.scalar(stmt)
                if existing is not None:
                    self.metrics.messages_duplicate += 1
                    logger.debug(
                        "Duplicate MQTT event received in inbox",
                        extra={"idempotency_key": idempotency_key, "status": existing.status},
                    )
                    # Already persisted safely; return True to ACK duplicate to broker
                    return True

                # Lookup camera for property / camera relationship
                camera_repo = CameraRepository(session)
                camera = await camera_repo.get_by_frigate_name(detection.camera)

                raw_data = self.parser._decode_payload(payload_bytes)

                inbox_item = MQTTEventInbox(
                    idempotency_key=idempotency_key,
                    topic=topic,
                    source_system=detection.source,
                    source_event_id=detection.source_event_id,
                    event_phase=lifecycle,
                    revision=revision,
                    camera_name=detection.camera,
                    object_type=detection.object_type,
                    confidence=detection.confidence,
                    property_id=camera.property_id if camera else None,
                    camera_id=camera.id if camera else None,
                    status="PENDING",
                    retry_count=0,
                    max_retries=self.settings.mqtt_inbox_max_retries,
                    payload=raw_data,
                    occurred_at=detection.timestamp,
                )
                session.add(inbox_item)
                await session.commit()

            # Record metrics
            latency_ms = (time.monotonic() - start_time) * 1000.0
            self.metrics.record_ingestion_latency(latency_ms)
            self.metrics.messages_persisted += 1
            self._work_available.set()

            logger.info(
                "Durably persisted MQTT event to inbox",
                extra={
                    "idempotency_key": idempotency_key,
                    "source_event_id": detection.source_event_id,
                    "camera": detection.camera,
                    "phase": lifecycle,
                    "latency_ms": round(latency_ms, 2),
                },
            )
            return True

        except IntegrityError:
            # Concurrent duplicate inserted in parallel
            self.metrics.messages_duplicate += 1
            logger.debug(
                "Concurrent duplicate MQTT event resolved by DB constraint",
                extra={"idempotency_key": idempotency_key},
            )
            return True
        except Exception as error:
            self.metrics.messages_failed += 1
            logger.error(
                "Database error while persisting MQTT event to inbox; refusing to ACK",
                extra={"idempotency_key": idempotency_key, "error": str(error)},
                exc_info=True,
            )
            return False

    async def process_batch(self, batch_size: int = 50) -> int:
        """Process pending and retry-scheduled items from mqtt_event_inbox."""
        now = datetime.now(timezone.utc)
        processed_count = 0

        async with self.session_factory() as session:
            stmt = (
                select(MQTTEventInbox)
                .where(
                    MQTTEventInbox.status.in_(["PENDING", "RETRY_SCHEDULED"]),
                    (MQTTEventInbox.next_retry_at.is_(None))
                    | (MQTTEventInbox.next_retry_at <= now),
                )
                .order_by(MQTTEventInbox.id.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            result = await session.execute(stmt)
            items = list(result.scalars().all())

            if not items:
                return 0

            for item in items:
                start_time = time.monotonic()
                item.status = "PROCESSING"
                item.processing_started_at = datetime.now(timezone.utc)
                await session.flush()

                try:
                    # Parse detection from stored payload
                    detection = self.parser.parse(item.payload)

                    if self._processor_builder is not None:
                        processor = self._processor_builder(session)
                    elif self._processor_factory is not None:
                        processor = self._processor_factory()
                    else:
                        processor = EventProcessor(
                            session=session,
                            camera_repository=CameraRepository(session),
                            event_repository=EventRepository(session),
                        )

                    process_result = await processor.process(detection)

                    item.status = "PROCESSED" if not process_result.duplicate else "DUPLICATE"
                    item.processed_at = datetime.now(timezone.utc)
                    item.processing_started_at = None
                    item.security_event_id = (
                        process_result.event.id if process_result.event else None
                    )
                    item.last_error = None
                    item.error_reason = None

                    latency_ms = (time.monotonic() - start_time) * 1000.0
                    self.metrics.record_processing_latency(latency_ms)
                    self.metrics.messages_processed += 1
                    self.metrics.last_message_processed_at = datetime.now(timezone.utc)
                    processed_count += 1

                except Exception as error:
                    latency_ms = (time.monotonic() - start_time) * 1000.0
                    self.metrics.record_processing_latency(latency_ms)
                    self.metrics.messages_failed += 1

                    item.retry_count += 1
                    item.processing_started_at = None
                    item.last_error = str(error)[:2000]
                    item.error_reason = type(error).__name__

                    if item.retry_count >= item.max_retries:
                        item.status = "DEAD_LETTER"
                        item.next_retry_at = None
                        self.metrics.messages_dead_letter += 1
                        logger.error(
                            "MQTT inbox event exceeded max retries; moved to DEAD_LETTER",
                            extra={
                                "inbox_id": item.id,
                                "source_event_id": item.source_event_id,
                                "retry_count": item.retry_count,
                                "error": str(error),
                            },
                        )
                    else:
                        item.status = "RETRY_SCHEDULED"
                        base = self.settings.mqtt_inbox_retry_base_delay
                        max_d = self.settings.mqtt_inbox_retry_max_delay
                        delay = min(base * (2 ** (item.retry_count - 1)) + random.uniform(0.1, 0.5), max_d)
                        item.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                        logger.warning(
                            "MQTT inbox event processing failed; scheduled retry",
                            extra={
                                "inbox_id": item.id,
                                "retry_count": item.retry_count,
                                "next_retry_at": item.next_retry_at.isoformat(),
                                "error": str(error),
                            },
                        )

            await session.commit()
            return processed_count

    async def recover_stale_processing(self, lease_timeout_seconds: int | None = None) -> int:
        """Recover items stuck in PROCESSING due to worker crash or timeout."""
        if lease_timeout_seconds is None:
            lease_timeout_seconds = self.settings.mqtt_inbox_lease_timeout_seconds

        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_timeout_seconds)
        recovered_count = 0

        async with self.session_factory() as session:
            stmt = (
                select(MQTTEventInbox)
                .where(
                    MQTTEventInbox.status == "PROCESSING",
                    MQTTEventInbox.processing_started_at <= cutoff,
                )
                .order_by(MQTTEventInbox.id.asc())
                .with_for_update(skip_locked=True)
            )
            result = await session.execute(stmt)
            stale_items = list(result.scalars().all())

            for item in stale_items:
                item.retry_count += 1
                item.processing_started_at = None
                item.last_error = f"Processing lease expired after {lease_timeout_seconds}s (worker crash or timeout)"
                item.error_reason = "LeaseExpired"

                if item.retry_count >= item.max_retries:
                    item.status = "DEAD_LETTER"
                    item.next_retry_at = None
                    self.metrics.messages_dead_letter += 1
                    logger.warning(
                        "Stale processing lease exceeded max retries; moved to DEAD_LETTER",
                        extra={"inbox_id": item.id, "retry_count": item.retry_count},
                    )
                else:
                    item.status = "RETRY_SCHEDULED"
                    base = self.settings.mqtt_inbox_retry_base_delay
                    max_d = self.settings.mqtt_inbox_retry_max_delay
                    delay = min(base * (2 ** (item.retry_count - 1)) + random.uniform(0.1, 0.5), max_d)
                    item.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                    logger.warning(
                        "Stale processing lease recovered; scheduled for retry",
                        extra={
                            "inbox_id": item.id,
                            "retry_count": item.retry_count,
                            "next_retry_at": item.next_retry_at.isoformat(),
                        },
                    )
                recovered_count += 1

            if recovered_count > 0:
                await session.commit()
                self._work_available.set()
                logger.info(
                    "Recovered stale MQTT inbox processing items",
                    extra={"recovered_count": recovered_count},
                )

        return recovered_count

    async def get_item(self, inbox_id: int) -> MQTTEventInbox | None:
        """Fetch a single inbox item by ID."""
        async with self.session_factory() as session:
            stmt = select(MQTTEventInbox).where(MQTTEventInbox.id == inbox_id)
            return await session.scalar(stmt)

    async def replay_dead_letter(self, inbox_id: int) -> bool:
        """Reset a dead-letter item to PENDING for safe idempotent replay."""
        async with self.session_factory() as session:
            stmt = select(MQTTEventInbox).where(MQTTEventInbox.id == inbox_id)
            item = await session.scalar(stmt)
            if item is None or item.status != "DEAD_LETTER":
                return False

            item.status = "PENDING"
            item.retry_count = 0
            item.processing_started_at = None
            item.next_retry_at = None
            item.last_error = None
            item.error_reason = None
            await session.commit()
            self._work_available.set()
            return True

    async def replay_all_dead_letters(self, property_ids: list[int] | None = None) -> int:
        """Reset dead-letter items to PENDING, optionally constrained by authorized property_ids."""
        async with self.session_factory() as session:
            stmt = update(MQTTEventInbox).where(MQTTEventInbox.status == "DEAD_LETTER")
            if property_ids is not None:
                stmt = stmt.where(MQTTEventInbox.property_id.in_(property_ids))
            stmt = stmt.values(
                status="PENDING",
                retry_count=0,
                processing_started_at=None,
                next_retry_at=None,
                last_error=None,
                error_reason=None,
            )
            result = await session.execute(stmt)
            await session.commit()
            count = result.rowcount
            if count > 0:
                self._work_available.set()
            return count

    async def get_inbox_counts(self) -> dict[str, int]:
        """Return counts of items by status."""
        async with self.session_factory() as session:
            stmt = select(MQTTEventInbox.status, func.count(MQTTEventInbox.id)).group_by(
                MQTTEventInbox.status
            )
            rows = (await session.execute(stmt)).all()
            return {status: count for status, count in rows}

    def start_worker(self) -> None:
        """Start the background inbox processor loop."""
        if self._running:
            return
        self._running = True
        self._worker_task = asyncio.create_task(self._inbox_worker_loop())
        logger.info("MQTT Inbox background processor started")

    async def stop_worker(self) -> None:
        """Stop the background inbox processor loop."""
        self._running = False
        self._work_available.set()
        if self._worker_task is not None:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None
        logger.info("MQTT Inbox background processor stopped")

    async def _inbox_worker_loop(self) -> None:
        """Background loop that polls and drains the inbox."""
        poll_interval = self.settings.mqtt_inbox_poll_interval_seconds
        batch_size = self.settings.mqtt_inbox_batch_size
        last_lease_sweep = 0.0

        # Initial sweep on startup to recover any items stuck from prior crashes
        try:
            await self.recover_stale_processing()
        except Exception as error:
            logger.error("Error during initial stale processing recovery", extra={"error": str(error)}, exc_info=True)

        while self._running:
            try:
                now_mono = time.monotonic()
                if now_mono - last_lease_sweep >= 30.0:
                    last_lease_sweep = now_mono
                    try:
                        await self.recover_stale_processing()
                    except Exception as sweep_err:
                        logger.error("Error during periodic stale processing recovery", extra={"error": str(sweep_err)}, exc_info=True)

                processed = await self.process_batch(batch_size=batch_size)
                if processed == 0:
                    try:
                        await asyncio.wait_for(
                            self._work_available.wait(), timeout=poll_interval
                        )
                        self._work_available.clear()
                    except asyncio.TimeoutError:
                        pass
            except asyncio.CancelledError:
                break
            except Exception as error:
                logger.error("Error in MQTT inbox worker loop", extra={"error": str(error)}, exc_info=True)
                await asyncio.sleep(1.0)
