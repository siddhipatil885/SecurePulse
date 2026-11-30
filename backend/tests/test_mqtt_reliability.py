"""Automated failure, recovery, and reliability tests for P1 MQTT Event Ingestion."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.auth import Principal
from app.core.config import Settings
from app.database.base import Base
from app.domain.events import DetectionEvent
from app.integrations.frigate import FrigateClient, FrigateEventParser
from app.models.camera import Camera
from app.models.mqtt_inbox import MQTTEventInbox
from app.models.security_event import SecurityEvent
from app.models.tenancy import Property
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor, EventProcessResult
from app.services.mqtt_inbox_service import MQTTInboxService


@pytest_asyncio.fixture
async def db_factory(tmp_path):
    """File-backed SQLite async session factory with complete schema."""
    db_file = (tmp_path / "test_mqtt.db").as_posix()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # Seed baseline property and camera
    async with factory() as session:
        prop = Property(id=1, slug="main-building", name="Main Building", address="100 Main St")
        cam = Camera(
            id=1,
            property_id=1,
            name="Front Door",
            frigate_camera_name="front_door",
            enabled=True,
        )
        session.add_all([prop, cam])
        await session.commit()

    yield factory
    await engine.dispose()


def make_frigate_payload(
    event_id: str = "test-event-1",
    camera: str = "front_door",
    label: str = "person",
    event_type: str = "new",
    top_score: float = 0.88,
    start_time: float = 1790000000.0,
    box: list[int] | None = None,
) -> bytes:
    """Generate a realistic Frigate MQTT JSON payload."""
    payload = {
        "type": event_type,
        "before": {},
        "after": {
            "id": event_id,
            "camera": camera,
            "label": label,
            "top_score": top_score,
            "start_time": start_time,
            "timestamp": start_time,
            "box": box or [100, 150, 300, 450],
            "zones": ["front_entry"],
            "has_snapshot": True,
            "has_clip": False,
        },
    }
    return json.dumps(payload).encode("utf-8")


# ---------------------------------------------------------------------------
# Test Cases 1 & 2: Normal Ingestion and QoS 1 Manual ACK
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_normal_ingestion_and_qos1_manual_ack(db_factory):
    """Verify normal Frigate event is persisted to inbox and manually acknowledged."""
    settings = Settings(mqtt_qos=1, mqtt_manual_ack=True)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-001", event_type="new")
    mock_mqtt_msg = MagicMock()
    mock_mqtt_msg.topic = "frigate/events"
    mock_mqtt_msg.payload = payload
    mock_client = MagicMock()

    client = FrigateClient(
        settings=settings,
        inbox_persister=inbox_service.ingest_message,
        loop=asyncio.get_running_loop(),
    )

    client._on_message(mock_client, None, mock_mqtt_msg)
    await asyncio.sleep(0.05)

    # Verify manual ACK was sent
    mock_client.ack.assert_called_once_with(mock_mqtt_msg)

    # Verify record in DB
    async with db_factory() as session:
        item = await session.scalar(
            select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "evt-001")
        )
        assert item is not None
        assert item.status == "PENDING"
        assert item.camera_name == "front_door"
        assert item.property_id == 1
        assert item.camera_id == 1
        assert item.event_phase == "new"


# ---------------------------------------------------------------------------
# Test Case 3: Duplicate Message Delivery & Deduplication
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_duplicate_message_delivery_and_deduplication(db_factory):
    """Verify duplicate QoS 1 retransmissions do not create duplicate rows."""
    settings = Settings(mqtt_qos=1, mqtt_manual_ack=True)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-dupe", event_type="new")
    mock_mqtt_msg = MagicMock()
    mock_mqtt_msg.topic = "frigate/events"
    mock_mqtt_msg.payload = payload
    mock_client = MagicMock()

    client = FrigateClient(
        settings=settings,
        inbox_persister=inbox_service.ingest_message,
        loop=asyncio.get_running_loop(),
    )

    # First delivery
    client._on_message(mock_client, None, mock_mqtt_msg)
    await asyncio.sleep(0.05)
    assert mock_client.ack.call_count == 1

    # Second delivery (QoS 1 duplicate)
    client._on_message(mock_client, None, mock_mqtt_msg)
    await asyncio.sleep(0.05)
    assert mock_client.ack.call_count == 2  # Acknowledged so broker stops retrying

    # DB must have exactly 1 record
    async with db_factory() as session:
        count = await session.scalar(
            select(func.count(MQTTEventInbox.id)).where(
                MQTTEventInbox.source_event_id == "evt-dupe"
            )
        )
        assert count == 1
    assert inbox_service.metrics.messages_duplicate == 1


# ---------------------------------------------------------------------------
# Test Case 4: Legitimate Frigate Lifecycle Updates (new -> update -> end)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_frigate_lifecycle_updates_preserved(db_factory):
    """Verify legitimate lifecycle updates (new, update, end) are each preserved."""
    settings = Settings(mqtt_qos=1)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    p_new = make_frigate_payload(event_id="evt-life", event_type="new", top_score=0.80)
    p_upd = make_frigate_payload(event_id="evt-life", event_type="update", top_score=0.92, box=[110, 160, 310, 460])
    p_end = make_frigate_payload(event_id="evt-life", event_type="end", top_score=0.92)

    await inbox_service.ingest_message("frigate/events", p_new)
    await inbox_service.ingest_message("frigate/events", p_upd)
    await inbox_service.ingest_message("frigate/events", p_end)

    async with db_factory() as session:
        items = (
            await session.scalars(
                select(MQTTEventInbox)
                .where(MQTTEventInbox.source_event_id == "evt-life")
                .order_by(MQTTEventInbox.id.asc())
            )
        ).all()

        assert len(items) == 3
        assert [i.event_phase for i in items] == ["new", "update", "end"]
        assert len({i.idempotency_key for i in items}) == 3  # Distinct idempotency keys


# ---------------------------------------------------------------------------
# Test Case 5 & 9: Backend Restart Recovery & Pending Event Recovery
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_backend_restart_and_pending_event_recovery(db_factory):
    """Simulate backend crash with pending inbox items; verify worker recovers them."""
    settings = Settings()

    # Pre-populate pending items directly in DB (as if left pending before restart)
    async with db_factory() as session:
        item1 = MQTTEventInbox(
            idempotency_key="frigate:restart-1:new:rev1",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="restart-1",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.90,
            status="PENDING",
            payload=json.loads(make_frigate_payload(event_id="restart-1")),
            occurred_at=datetime.now(timezone.utc),
        )
        session.add(item1)
        await session.commit()

    # Start new inbox service instance (simulating restart)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    processed_detections = []
    def mock_processor_builder(s):
        proc = MagicMock()
        async def fake_process(detection):
            processed_detections.append(detection)
            ev = SecurityEvent(
                id=99,
                property_id=1,
                camera_id=1,
                event_type="DETECTION",
                object_type="person",
                confidence=0.9,
                timestamp=datetime.now(timezone.utc),
                severity="LOW",
                status="OPEN",
            )
            return EventProcessResult(event=ev, duplicate=False)
        proc.process = fake_process
        return proc

    inbox_service.set_processor_builder(mock_processor_builder)

    count = await inbox_service.process_batch(batch_size=10)
    assert count == 1
    assert len(processed_detections) == 1
    assert processed_detections[0].source_event_id == "restart-1"

    async with db_factory() as session:
        updated = await session.scalar(
            select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "restart-1")
        )
        assert updated.status == "PROCESSED"
        assert updated.processed_at is not None


# ---------------------------------------------------------------------------
# Test Case 7: Temporary Database Outage (Refuses to ACK)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_temporary_database_outage_refuses_to_ack(db_factory):
    """When DB is unavailable, message must NOT be acknowledged so broker retains it."""
    settings = Settings(mqtt_qos=1, mqtt_manual_ack=True)

    # Failing session factory
    failing_factory = MagicMock()
    failing_factory.side_effect = RuntimeError("Database connection pool exhausted")

    inbox_service = MQTTInboxService(session_factory=failing_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-db-down")
    mock_mqtt_msg = MagicMock()
    mock_mqtt_msg.topic = "frigate/events"
    mock_mqtt_msg.payload = payload
    mock_client = MagicMock()

    client = FrigateClient(
        settings=settings,
        inbox_persister=inbox_service.ingest_message,
        loop=asyncio.get_running_loop(),
    )

    client._on_message(mock_client, None, mock_mqtt_msg)
    await asyncio.sleep(0.05)

    # MUST NOT call ack
    mock_client.ack.assert_not_called()
    assert inbox_service.metrics.messages_failed >= 1


# ---------------------------------------------------------------------------
# Test Case 10 & 11: Failed Event Retry & Dead-Letter Queue
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_failed_event_retry_and_dead_letter(db_factory):
    """Verify transient failures trigger exponential retries until DEAD_LETTER."""
    settings = Settings(mqtt_inbox_max_retries=3, mqtt_inbox_retry_base_delay=0.1)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-fail-test")
    await inbox_service.ingest_message("frigate/events", payload)

    # Configure processor builder that always fails
    def failing_builder(s):
        proc = MagicMock()
        proc.process.side_effect = RuntimeError("External classifier connection timeout")
        return proc

    inbox_service.set_processor_builder(failing_builder)

    # Attempt 1
    await inbox_service.process_batch()
    async with db_factory() as session:
        item = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "evt-fail-test"))
        assert item.status == "RETRY_SCHEDULED"
        assert item.retry_count == 1
        # Fast-forward next_retry_at to now for test speed
        item.next_retry_at = datetime.now(timezone.utc)
        await session.commit()

    # Attempt 2
    await inbox_service.process_batch()
    async with db_factory() as session:
        item = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "evt-fail-test"))
        assert item.status == "RETRY_SCHEDULED"
        assert item.retry_count == 2
        item.next_retry_at = datetime.now(timezone.utc)
        await session.commit()

    # Attempt 3 (Reaches max_retries = 3 -> DEAD_LETTER)
    await inbox_service.process_batch()
    async with db_factory() as session:
        item = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "evt-fail-test"))
        assert item.status == "DEAD_LETTER"
        assert item.retry_count == 3
        assert "External classifier connection timeout" in item.last_error
        assert item.error_reason == "RuntimeError"

    assert inbox_service.metrics.messages_dead_letter == 1


# ---------------------------------------------------------------------------
# Test Case 12: Safe Dead-Letter Replay
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_safe_dead_letter_replay(db_factory):
    """Verify administrator can replay dead-letter items safely."""
    settings = Settings()
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    # Seed a dead-letter item
    async with db_factory() as session:
        dl_item = MQTTEventInbox(
            idempotency_key="frigate:dlq-1:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="dlq-1",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.85,
            status="DEAD_LETTER",
            retry_count=5,
            last_error="Persistent timeout",
            payload=json.loads(make_frigate_payload(event_id="dlq-1")),
            occurred_at=datetime.now(timezone.utc),
        )
        session.add(dl_item)
        await session.commit()
        dl_id = dl_item.id

    # Replay it
    replayed = await inbox_service.replay_dead_letter(dl_id)
    assert replayed is True

    async with db_factory() as session:
        item = await session.get(MQTTEventInbox, dl_id)
        assert item.status == "PENDING"
        assert item.retry_count == 0
        assert item.last_error is None


# ---------------------------------------------------------------------------
# Test Case 13 & 14: Concurrent Duplicate Safety & No Duplicate Incident
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_concurrent_duplicate_safety(db_factory):
    """Verify concurrent inserts of the same idempotency key resolve safely."""
    settings = Settings()
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-concur")

    # Run 5 parallel ingestion coroutines for the exact same payload
    results = await asyncio.gather(
        inbox_service.ingest_message("frigate/events", payload),
        inbox_service.ingest_message("frigate/events", payload),
        inbox_service.ingest_message("frigate/events", payload),
        inbox_service.ingest_message("frigate/events", payload),
        inbox_service.ingest_message("frigate/events", payload),
    )

    # All should return True (safe to ACK)
    assert all(results)

    # Exactly 1 row in the table
    async with db_factory() as session:
        count = await session.scalar(
            select(func.count(MQTTEventInbox.id)).where(
                MQTTEventInbox.source_event_id == "evt-concur"
            )
        )
        assert count == 1


# ---------------------------------------------------------------------------
# Test Case 15: Poison-Pill / Malformed Payload Handling
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_malformed_payload_lossless_quarantine_in_dead_letter(db_factory):
    """Malformed unparseable payloads are losslessly preserved in DEAD_LETTER and acknowledged."""
    settings = Settings(mqtt_manual_ack=True)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    # 1. Non-JSON payload
    malformed_json = b"NOT_VALID_JSON{}"
    result = await inbox_service.ingest_message("frigate/events", malformed_json)
    assert result is True  # True to ACK poison pill only after DB commit
    assert inbox_service.metrics.messages_failed == 1
    assert inbox_service.metrics.messages_dead_letter == 1

    async with db_factory() as session:
        item = await session.scalar(
            select(MQTTEventInbox).where(MQTTEventInbox.event_phase == "malformed")
        )
        assert item is not None
        assert item.status == "DEAD_LETTER"
        assert item.idempotency_key == f"malformed:frigate/events:{hashlib.sha256(malformed_json).hexdigest()}"
        assert item.payload["encoding"] == "base64"
        assert base64.b64decode(item.payload["raw"]) == malformed_json
        assert item.payload["byte_length"] == len(malformed_json)
        assert item.error_reason in ["FrigatePayloadError", "JSONDecodeError", "ValueError"]

    # 2. Invalid UTF-8 bytes
    invalid_utf8 = b"\xff\xfe\x00\x01\x80\x90\xaa"
    result_utf8 = await inbox_service.ingest_message("frigate/events", invalid_utf8)
    assert result_utf8 is True

    async with db_factory() as session:
        items = (await session.scalars(
            select(MQTTEventInbox).where(MQTTEventInbox.event_phase == "malformed")
        )).all()
        assert len(items) == 2
        utf8_item = next(it for it in items if it.payload["byte_length"] == len(invalid_utf8))
        assert base64.b64decode(utf8_item.payload["raw"]) == invalid_utf8

    # 3. Empty payload bytes
    empty_bytes = b""
    result_empty = await inbox_service.ingest_message("frigate/events", empty_bytes)
    assert result_empty is True

    # 4. Duplicate malformed payload acknowledged without duplicate rows
    dupe_result = await inbox_service.ingest_message("frigate/events", malformed_json)
    assert dupe_result is True
    assert inbox_service.metrics.messages_duplicate >= 1

    async with db_factory() as session:
        count = await session.scalar(
            select(func.count(MQTTEventInbox.id)).where(MQTTEventInbox.event_phase == "malformed")
        )
        assert count == 3  # exactly 3 distinct malformed messages (no duplicate row)


@pytest.mark.asyncio
async def test_malformed_payload_db_failure_refuses_ack(db_factory):
    """If database persistence fails during malformed quarantine, return False (refuse ACK)."""
    settings = Settings(mqtt_manual_ack=True)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    # Patch session_factory to simulate DB outage
    failing_factory = MagicMock()
    failing_factory.side_effect = RuntimeError("Database connection refused")
    inbox_service.session_factory = failing_factory

    result = await inbox_service.ingest_message("frigate/events", b"corrupted-bytes")
    assert result is False  # Refuses to ACK so broker keeps the message


@pytest.mark.asyncio
async def test_malformed_payload_same_topic_dedup_and_cross_topic_isolation(db_factory):
    """Identical malformed payloads on different topics create separate records; same topic dedups."""
    settings = Settings(mqtt_manual_ack=True)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = b"CORRUPTED_IDENTICAL_BYTES"

    # 1. First delivery on topic A
    res_a1 = await inbox_service.ingest_message("frigate/events", payload)
    assert res_a1 is True

    # 2. Duplicate delivery on topic A -> must be deduplicated
    res_a2 = await inbox_service.ingest_message("frigate/events", payload)
    assert res_a2 is True
    assert inbox_service.metrics.messages_duplicate >= 1

    # 3. Identical delivery on topic B -> must create separate dead-letter record
    res_b1 = await inbox_service.ingest_message("cameras/debug", payload)
    assert res_b1 is True

    async with db_factory() as session:
        records = (await session.scalars(
            select(MQTTEventInbox).where(MQTTEventInbox.event_phase == "malformed")
        )).all()

        # Should be exactly 2 records: one for frigate/events, one for cameras/debug
        assert len(records) == 2
        topics = {r.topic for r in records}
        assert topics == {"frigate/events", "cameras/debug"}

        # Verify idempotency keys have topic scoping
        sha = hashlib.sha256(payload).hexdigest()
        keys = {r.idempotency_key for r in records}
        assert keys == {f"malformed:frigate/events:{sha}", f"malformed:cameras/debug:{sha}"}
        for r in records:
            assert r.status == "DEAD_LETTER"
            assert base64.b64decode(r.payload["raw"]) == payload


# ---------------------------------------------------------------------------
# Test Case 16: No Duplicate Incident Creation Across Retries and Replays
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_no_duplicate_incident_creation_across_replays(db_factory):
    """Replaying or retrying an event must not produce duplicate incidents."""
    settings = Settings()
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    payload = make_frigate_payload(event_id="evt-inc-dupe")
    await inbox_service.ingest_message("frigate/events", payload)

    created_events = []
    def recording_processor_builder(s):
        proc = EventProcessor(
            session=s,
            camera_repository=CameraRepository(s),
            event_repository=EventRepository(s),
        )
        return proc

    from app.repositories.cameras import CameraRepository
    from app.repositories.events import EventRepository

    inbox_service.set_processor_builder(recording_processor_builder)

    # First processing pass
    count1 = await inbox_service.process_batch()
    assert count1 == 1

    async with db_factory() as session:
        events_count = await session.scalar(
            select(func.count(SecurityEvent.id)).where(SecurityEvent.frigate_event_id == "evt-inc-dupe")
        )
        assert events_count == 1

        inbox_item = await session.scalar(
            select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "evt-inc-dupe")
        )
        assert inbox_item.status == "PROCESSED"
        # Force it back to PENDING as if replayed
        inbox_item.status = "PENDING"
        await session.commit()

    # Second processing pass (replayed)
    count2 = await inbox_service.process_batch()
    assert count2 == 1

    # Incidents count must still be exactly 1
    async with db_factory() as session:
        events_count_after = await session.scalar(
            select(func.count(SecurityEvent.id)).where(SecurityEvent.frigate_event_id == "evt-inc-dupe")
        )
        assert events_count_after == 1


# ---------------------------------------------------------------------------
# Test Case 17: Replay All Dead Letters Batch Functionality
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_replay_all_dead_letters(db_factory):
    """Verify batch replay resets all dead-lettered records."""
    settings = Settings()
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    async with db_factory() as session:
        for i in range(3):
            session.add(
                MQTTEventInbox(
                    idempotency_key=f"frigate:batch-dlq-{i}:new:0",
                    topic="frigate/events",
                    source_system="frigate",
                    source_event_id=f"batch-dlq-{i}",
                    event_phase="new",
                    camera_name="front_door",
                    object_type="person",
                    confidence=0.85,
                    status="DEAD_LETTER",
                    retry_count=5,
                    last_error="Simulated failure",
                    payload=json.loads(make_frigate_payload(event_id=f"batch-dlq-{i}")),
                    occurred_at=datetime.now(timezone.utc),
                )
            )
        await session.commit()

    replayed_count = await inbox_service.replay_all_dead_letters()
    assert replayed_count == 3

    counts = await inbox_service.get_inbox_counts()
    assert counts.get("PENDING", 0) >= 3
    assert counts.get("DEAD_LETTER", 0) == 0


# ---------------------------------------------------------------------------
# Test Case 18: Live Mosquitto Broker QoS 1 End-to-End Delivery
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_live_mosquitto_qos1_delivery():
    """Verify publisher and subscriber interact with the running Mosquitto broker via QoS 1."""
    import paho.mqtt.client as mqtt
    import os
    from dotenv import dotenv_values

    env = dotenv_values("backend/deployment/.env")
    backend_pass = env.get("MQTT_BACKEND_PASSWORD") or os.environ.get("MQTT_BACKEND_PASSWORD")
    frigate_pass = env.get("MQTT_FRIGATE_PASSWORD") or os.environ.get("MQTT_FRIGATE_PASSWORD")
    if not backend_pass or not frigate_pass:
        pytest.skip("Deployment .env credentials not available for live broker test")

    loop = asyncio.get_running_loop()
    received_messages = []
    delivered_event = asyncio.Event()

    def on_msg(client, userdata, message):
        try:
            data = json.loads(message.payload.decode("utf-8"))
            if data.get("test") == "qos1-verified":
                received_messages.append(data)
                loop.call_soon_threadsafe(delivered_event.set)
        except Exception:
            pass

    sub_client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="test-reliability-sub",
        clean_session=True,
    )
    sub_client.username_pw_set("securepulse", backend_pass)
    sub_client.on_message = on_msg

    pub_client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="test-reliability-pub",
    )
    pub_client.username_pw_set("frigate", frigate_pass)

    try:
        sub_client.connect("127.0.0.1", 11883, keepalive=10)
        sub_client.loop_start()
        sub_client.subscribe("frigate/events", qos=1)

        await asyncio.sleep(0.5)

        pub_client.connect("127.0.0.1", 11883, keepalive=10)
        pub_client.loop_start()

        test_payload = {"test": "qos1-verified", "timestamp": time.time()}
        info = pub_client.publish(
            "frigate/events",
            json.dumps(test_payload).encode("utf-8"),
            qos=1,
        )
        info.wait_for_publish(timeout=3.0)

        # Wait for delivery
        await asyncio.wait_for(delivered_event.wait(), timeout=5.0)

        assert len(received_messages) == 1
        assert received_messages[0]["test"] == "qos1-verified"

    finally:
        sub_client.loop_stop()
        sub_client.disconnect()
        pub_client.loop_stop()
        pub_client.disconnect()


# ---------------------------------------------------------------------------
# Test Case 19: Stale Processing Lease Recovery
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stale_processing_lease_recovery(db_factory):
    """Worker crash recovery: items with expired leases are rescheduled or moved to DEAD_LETTER."""
    settings = Settings(mqtt_inbox_lease_timeout_seconds=300, mqtt_inbox_max_retries=5)
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    now = datetime.now(timezone.utc)
    expired_lease_time = now - timedelta(seconds=600)  # 10 minutes ago
    active_lease_time = now - timedelta(seconds=30)     # 30 seconds ago (active lease)

    async with db_factory() as session:
        # Item 1: Stale lease, retry_count=0 -> should be rescheduled (RETRY_SCHEDULED)
        item1 = MQTTEventInbox(
            idempotency_key="frigate:stale-1:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="stale-1",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.88,
            property_id=1,
            status="PROCESSING",
            retry_count=0,
            max_retries=5,
            processing_started_at=expired_lease_time,
            payload=json.loads(make_frigate_payload(event_id="stale-1")),
            occurred_at=expired_lease_time,
        )
        # Item 2: Active lease -> should NOT be touched
        item2 = MQTTEventInbox(
            idempotency_key="frigate:active-2:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="active-2",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.90,
            property_id=1,
            status="PROCESSING",
            retry_count=0,
            max_retries=5,
            processing_started_at=active_lease_time,
            payload=json.loads(make_frigate_payload(event_id="active-2")),
            occurred_at=active_lease_time,
        )
        # Item 3: Stale lease with max retries nearly exhausted (retry_count=4, max=5) -> should move to DEAD_LETTER
        item3 = MQTTEventInbox(
            idempotency_key="frigate:stale-3:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="stale-3",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.85,
            property_id=1,
            status="PROCESSING",
            retry_count=4,
            max_retries=5,
            processing_started_at=expired_lease_time,
            payload=json.loads(make_frigate_payload(event_id="stale-3")),
            occurred_at=expired_lease_time,
        )
        session.add_all([item1, item2, item3])
        await session.commit()

    recovered = await inbox_service.recover_stale_processing(lease_timeout_seconds=300)
    assert recovered == 2  # items 1 and 3 recovered

    async with db_factory() as session:
        db_item1 = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "stale-1"))
        assert db_item1.status == "RETRY_SCHEDULED"
        assert db_item1.retry_count == 1
        assert db_item1.processing_started_at is None
        assert db_item1.error_reason == "LeaseExpired"
        assert db_item1.next_retry_at is not None

        db_item2 = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "active-2"))
        assert db_item2.status == "PROCESSING"
        assert db_item2.retry_count == 0
        assert db_item2.processing_started_at is not None  # Preserved!

        db_item3 = await session.scalar(select(MQTTEventInbox).where(MQTTEventInbox.source_event_id == "stale-3"))
        assert db_item3.status == "DEAD_LETTER"
        assert db_item3.retry_count == 5
        assert db_item3.processing_started_at is None
        assert db_item3.error_reason == "LeaseExpired"


# ---------------------------------------------------------------------------
# Test Case 20: Replay Endpoints Property Authorization
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_replay_endpoints_property_authorization(db_factory):
    """Verify tenant isolation and property authorization on dead-letter replay endpoints."""
    from app.api.frigate import replay_dead_letter_event, replay_all_dead_letters as api_replay_all_dead_letters

    settings = Settings()
    inbox_service = MQTTInboxService(session_factory=db_factory, settings=settings)

    # Seed property 2
    async with db_factory() as session:
        session.add(Property(id=2, slug="annex", name="Annex Building", address="200 Annex Ave"))
        await session.commit()

    # Seed 3 dead-letter records:
    # 101 -> property_id=1
    # 102 -> property_id=2
    # 103 -> property_id=None (malformed / unassigned)
    async with db_factory() as session:
        item_prop1 = MQTTEventInbox(
            id=101,
            idempotency_key="frigate:prop1-dlq:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="prop1-dlq",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.85,
            property_id=1,
            status="DEAD_LETTER",
            retry_count=5,
            last_error="Fail 1",
            payload=json.loads(make_frigate_payload(event_id="prop1-dlq")),
            occurred_at=datetime.now(timezone.utc),
        )
        item_prop2 = MQTTEventInbox(
            id=102,
            idempotency_key="frigate:prop2-dlq:new:0",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="prop2-dlq",
            event_phase="new",
            camera_name="front_door",
            object_type="person",
            confidence=0.85,
            property_id=2,
            status="DEAD_LETTER",
            retry_count=5,
            last_error="Fail 2",
            payload=json.loads(make_frigate_payload(event_id="prop2-dlq")),
            occurred_at=datetime.now(timezone.utc),
        )
        item_unassigned = MQTTEventInbox(
            id=103,
            idempotency_key="malformed:deadbeef1234",
            topic="frigate/events",
            source_system="frigate",
            source_event_id="malformed-deadbeef",
            event_phase="malformed",
            camera_name="unknown",
            object_type="unknown",
            confidence=0.0,
            property_id=None,
            status="DEAD_LETTER",
            retry_count=0,
            last_error="Malformed bytes",
            payload={"encoding": "base64", "raw": "AA==", "byte_length": 1},
            occurred_at=datetime.now(timezone.utc),
        )
        session.add_all([item_prop1, item_prop2, item_unassigned])
        await session.commit()

    # Principals:
    principal_prop1 = Principal(
        subject="admin:prop1",
        scopes=frozenset({"admin", "read"}),
        property_ids=frozenset({1}),
    )
    principal_prop2 = Principal(
        subject="admin:prop2",
        scopes=frozenset({"admin", "read"}),
        property_ids=frozenset({2}),
    )
    principal_superadmin = Principal(
        subject="admin:global",
        scopes=frozenset({"admin", "read"}),
        property_ids=None,
    )

    with patch("app.main._mqtt_inbox_service", inbox_service):
        # 1. Nonexistent item -> 404
        with pytest.raises(HTTPException) as exc_info:
            await replay_dead_letter_event(99999, principal=principal_prop1)
        assert exc_info.value.status_code == 404

        # 2. Scoped admin replaying unauthorized property -> 403
        with pytest.raises(HTTPException) as exc_info:
            await replay_dead_letter_event(102, principal=principal_prop1)
        assert exc_info.value.status_code == 403

        # 3. Scoped admin replaying unassigned item -> 403
        with pytest.raises(HTTPException) as exc_info:
            await replay_dead_letter_event(103, principal=principal_prop1)
        assert exc_info.value.status_code == 403

        # 4. Scoped admin replaying authorized item -> 200 OK
        resp = await replay_dead_letter_event(101, principal=principal_prop1)
        assert resp["status"] == "ok"

        # Verify item 101 transitioned to PENDING
        async with db_factory() as session:
            item101 = await session.get(MQTTEventInbox, 101)
            assert item101.status == "PENDING"
            assert item101.retry_count == 0

        # Reset item 101 back to DEAD_LETTER for bulk tests
        async with db_factory() as session:
            db_item = await session.get(MQTTEventInbox, 101)
            db_item.status = "DEAD_LETTER"
            await session.commit()

        # 5. Superadmin replaying unassigned item -> 200 OK
        resp_unassigned = await replay_dead_letter_event(103, principal=principal_superadmin)
        assert resp_unassigned["status"] == "ok"

        # 6. Bulk replay: Scoped admin requesting unauthorized property_id -> 403
        with pytest.raises(HTTPException) as exc_info:
            await api_replay_all_dead_letters(property_id=2, principal=principal_prop1)
        assert exc_info.value.status_code == 403

        # 7. Bulk replay: Scoped admin replaying their own scope (property_id=None or 1)
        bulk_resp = await api_replay_all_dead_letters(property_id=None, principal=principal_prop1)
        assert bulk_resp["status"] == "ok"
        assert bulk_resp["replayed_count"] == 1  # Only item 101 replayed!

        # Verify item 102 (property 2) remains DEAD_LETTER
        async with db_factory() as session:
            item102 = await session.get(MQTTEventInbox, 102)
            assert item102.status == "DEAD_LETTER"

