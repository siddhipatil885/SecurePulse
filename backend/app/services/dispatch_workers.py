"""Retry-safe timeout and notification worker building blocks."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy import select

from app.repositories.dispatch import DispatchRepository, OutboxRepository
from app.services.dispatch_service import DispatchService
from app.models import NotificationOutbox, PropertyOperationsPolicy, ReporterIncident, SecurityEvent
from app.domain.operator_guidance import operator_guidance

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeliveryResult:
    delivered: bool
    provider_message_id: str | None = None
    error: str | None = None
    metadata: dict[str, Any] | None = None


class NotificationProvider(Protocol):
    name: str

    async def deliver(
        self,
        destination: str,
        event_type: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> DeliveryResult: ...


class ResponseSLAMonitor:
    """Queue one property-scoped breach alert for each unacknowledged camera incident."""

    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def run_once(self, limit: int = 100) -> int:
        now = datetime.now(timezone.utc)
        created = 0
        async with self.session_factory() as session, session.begin():
            policies = (await session.scalars(select(PropertyOperationsPolicy).limit(limit))).all()
            for policy in policies:
                cutoff = now - timedelta(seconds=policy.response_deadline_seconds)
                incidents = (await session.scalars(select(SecurityEvent).where(
                    SecurityEvent.property_id == policy.property_id,
                    SecurityEvent.status == "OPEN", SecurityEvent.created_at <= cutoff
                ).limit(limit))).all()
                reporter_incidents = (await session.scalars(select(ReporterIncident).where(
                    ReporterIncident.property_id == policy.property_id,
                    ReporterIncident.status.in_(("RECEIVED", "OPEN")), ReporterIncident.created_at <= cutoff
                ).limit(limit))).all()
                sources = [(f"incident:{incident.id}", incident.id,
                            {"incident_id": incident.id, "severity": incident.severity,
                             "event_type": incident.event_type}) for incident in incidents]
                sources.extend((f"reporter-incident:{incident.id}", None,
                                {"reporter_incident_id": incident.id,
                                 "severity": "CRITICAL" if incident.incident_type == "SOS" else "HIGH",
                                 "event_type": incident.incident_type}) for incident in reporter_incidents)
                for source_key, event_id, payload in sources:
                    key = f"{source_key}:response-sla-breached"
                    exists = await session.scalar(select(NotificationOutbox.id).where(
                        NotificationOutbox.dedupe_key == key))
                    if exists is not None:
                        continue
                    payload["breach_seconds"] = policy.response_deadline_seconds
                    guidance = operator_guidance(payload["severity"])
                    payload.update(priority=guidance.priority, recommended_action=guidance.recommended_action)
                    session.add(NotificationOutbox(property_id=policy.property_id,
                        security_event_id=event_id, kind="RESPONSE_SLA_BREACHED",
                        destination=f"property:{policy.property_id}:dispatchers", dedupe_key=key,
                        status="PENDING", payload=payload))
                    for destination in dict.fromkeys(policy.breach_recipients or []):
                        destination_key = hashlib.sha256(destination.encode()).hexdigest()[:24]
                        session.add(NotificationOutbox(property_id=policy.property_id,
                            security_event_id=event_id, kind="RESPONSE_SLA_BREACHED",
                            destination=destination, dedupe_key=f"{key}:{destination_key}",
                            status="PENDING", payload=payload))
                    created += 1
        return created


class RecordingFakeProvider:
    """Local sink for development and drills; never contacts a real recipient."""

    name = "recording-fake"

    def __init__(self, max_records: int = 1000) -> None:
        self.max_records = max_records
        self.records: list[dict[str, Any]] = []

    async def deliver(
        self,
        destination: str,
        event_type: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> DeliveryResult:
        self.records.append(
            {
                "destination": destination,
                "event_type": event_type,
                "payload": payload,
                "idempotency_key": idempotency_key,
            }
        )
        del self.records[:-self.max_records]
        return DeliveryResult(
            delivered=True,
            provider_message_id=f"fake:{idempotency_key}",
        )


class TimeoutEscalator:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self.session_factory = session_factory

    async def run_once(self, limit: int = 50) -> int:
        now = datetime.now(timezone.utc)

        async with self.session_factory() as session, session.begin():
            repository = DispatchRepository(session)
            offers = await repository.due_offers(now, limit)
            service = DispatchService(session)

            for offer in offers:
                await service.expire(
                    offer_id=offer.id,
                    actor_subject="system:timeout",
                )

            return len(offers)


class NotificationDispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        provider: NotificationProvider,
        worker_id: str,
    ) -> None:
        self.session_factory = session_factory
        self.provider = provider
        self.worker_id = worker_id

    async def run_once(self, limit: int = 50) -> int:
        now = datetime.now(timezone.utc)

        async with self.session_factory() as session, session.begin():
            claimed = await OutboxRepository(session).claim_batch(
                self.worker_id,
                now,
                limit,
                exclude_destination_prefixes=("webhook:",),
            )
            jobs = [
                (
                    row.id,
                    row.destination or "",
                    row.kind,
                    row.payload,
                    row.dedupe_key,
                )
                for row in claimed
            ]

        for outbox_id, destination, event_type, payload, key in jobs:
            try:
                result = await self.provider.deliver(
                    destination,
                    event_type,
                    payload,
                    key,
                )
            except Exception as error:
                logger.exception(
                    "Notification provider failed",
                    extra={"outbox_id": outbox_id},
                )
                result = DeliveryResult(
                    delivered=False,
                    error=type(error).__name__,
                )

            async with self.session_factory() as session, session.begin():
                await OutboxRepository(session).record_attempt(
                    outbox_id,
                    provider=self.provider.name,
                    result="DELIVERED" if result.delivered else "FAILED",
                    now=datetime.now(timezone.utc),
                    provider_reference=result.provider_message_id,
                    error=result.error,
                    response_metadata=result.metadata,
                )

        return len(jobs)


class ExternalAlertDispatcher(NotificationDispatcher):
    """Dispatch only explicitly addressed external channels."""

    def __init__(self, session_factory, provider, worker_id: str = "external-alerts"):
        super().__init__(session_factory, provider, worker_id)

    async def run_once(self, limit: int = 50) -> int:
        now = datetime.now(timezone.utc)
        async with self.session_factory() as session, session.begin():
            claimed = await OutboxRepository(session).claim_batch(
                self.worker_id,
                now,
                limit,
                destination_prefixes=("sms:", "voice:", "whatsapp:", "emergency:", "email:"),
            )
            jobs = [
                (row.id, row.destination or "", row.kind, row.payload, row.dedupe_key)
                for row in claimed
            ]
        return await self._deliver_jobs(jobs)

    async def _sla_still_open(self, outbox_id: int) -> bool:
        async with self.session_factory() as session, session.begin():
            row = await session.get(NotificationOutbox, outbox_id)
            if row is None or row.kind != "RESPONSE_SLA_BREACHED":
                return True
            payload = row.payload or {}
            if row.security_event_id is not None:
                incident = await session.get(SecurityEvent, row.security_event_id)
                is_open = incident is not None and incident.status == "OPEN"
            else:
                incident_id = payload.get("reporter_incident_id")
                incident = await session.get(ReporterIncident, incident_id) if isinstance(incident_id, int) else None
                is_open = incident is not None and incident.status in {"RECEIVED", "OPEN"}
            if not is_open:
                row.status = "SKIPPED"
            return is_open

    async def _deliver_jobs(self, jobs):
        for outbox_id, destination, event_type, payload, key in jobs:
            if event_type == "RESPONSE_SLA_BREACHED" and not await self._sla_still_open(outbox_id):
                continue
            try:
                result = await self.provider.deliver(destination, event_type, payload, key)
            except Exception as error:
                logger.exception("External alert provider failed", extra={"outbox_id": outbox_id})
                result = DeliveryResult(delivered=False, error=type(error).__name__)
            async with self.session_factory() as session, session.begin():
                await OutboxRepository(session).record_attempt(
                    outbox_id,
                    provider=self.provider.name,
                    result="DELIVERED" if result.delivered else "FAILED",
                    now=datetime.now(timezone.utc),
                    provider_reference=result.provider_message_id,
                    error=result.error,
                    response_metadata=result.metadata,
                )
        return len(jobs)
