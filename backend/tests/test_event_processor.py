"""Phase 4 event processor tests."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from types import SimpleNamespace
from sqlalchemy.exc import IntegrityError
from app.models.operations import AuditRecord, IncidentStatusHistory, NotificationOutbox

import pytest

from app.domain.events import DetectionEvent
from app.domain.security import SecurityDecision
from app.models.camera import Camera
from app.models.security_event import SecurityEvent
from app.realtime.publisher import InMemoryEventPublisher
from app.integrations.security_engine import SecurityEngineError
from app.services.person_tracker import PersonTracker
from app.services.event_processor import (
    CameraDisabledError,
    CameraNotFoundError,
    EventProcessor,
    EventProcessingError,
    SecurityEngineUnavailableError,
)



def make_detection(**overrides: object) -> DetectionEvent:
    values: dict[str, object] = {
        "source": "frigate",
        "source_event_id": "frigate-123",
        "camera": "front_door",
        "object_type": "person",
        "confidence": 0.94,
        "timestamp": datetime(2026, 9, 19, 19, 30, 20, tzinfo=timezone.utc),
        "metadata": {"zones": ["entrance"]},
    }
    values.update(overrides)
    return DetectionEvent(**values)


@pytest.mark.asyncio
async def test_automatic_detections_only_queue_owner_review_even_with_forged_confirmation():
    from app.models.operations import NotificationOutbox, Assignment, AuditRecord
    engine = AsyncMock()
    engine.evaluate.return_value = SecurityDecision(event_type="INTRUSION", score=90, severity="HIGH", reason="Detection")
    processor, session, _, _ = make_processor(security_engine=engine)
    await processor.process(make_detection(metadata={"confirmed": True, "dispatch_allowed": True}))
    added = [call.args[0] for call in session.add.call_args_list]
    notifications = [item for item in added if isinstance(item, NotificationOutbox)]
    assert notifications and all(item.kind == "INCIDENT_OPENED" for item in notifications)
    assert all(not item.payload.get("dispatch_allowed", False) for item in notifications)
    assert not any(isinstance(item, (Assignment, AuditRecord)) for item in added)


def make_processor(
    camera: Camera | None = Camera(
        id=1, property_id=1, name="Front Door", frigate_camera_name="front_door", enabled=True
    ),
    existing: SecurityEvent | None = None,
    security_engine: AsyncMock | None = None,
    failure_mode: str = "STORE_UNCLASSIFIED",
    publisher: InMemoryEventPublisher | None = None,
) -> tuple[EventProcessor, AsyncMock, AsyncMock, AsyncMock]:
    session = AsyncMock()
    camera_repository = AsyncMock()
    camera_repository.get_by_frigate_name.return_value = camera
    event_repository = AsyncMock()
    event_repository.get_by_frigate_event_id.return_value = existing
    event_repository.get_receipt.return_value = None
    event_repository.get_recent_by_camera_object.return_value = None
    event_repository.get_by_incident_key.return_value = None
    def persist(event: SecurityEvent) -> SecurityEvent:
        event.id = event.id or 1
        return event

    event_repository.create.side_effect = persist
    return (
        EventProcessor(
            session,
            camera_repository,
            event_repository,
            security_engine=security_engine,
            security_engine_failure_mode=failure_mode,
            publisher=publisher,
        ),
        session,
        camera_repository,
        event_repository,
    )


@pytest.mark.asyncio
async def test_processor_persists_unclassified_event() -> None:
    processor, session, _, event_repository = make_processor()

    result = await processor.process(make_detection())

    assert result.duplicate is False
    assert result.event.event_type == "DETECTION"
    assert result.event.severity == "UNCLASSIFIED"
    assert result.event.status == "UNCLASSIFIED"
    assert result.event.camera_id == 1
    assert result.event.zone == "entrance"
    event_repository.create.assert_awaited_once()
    event_repository.create_receipt.assert_awaited_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_processor_short_circuits_an_already_received_phase() -> None:
    persisted = SecurityEvent(id=42, property_id=1)
    receipt = AsyncMock()
    receipt.security_event = persisted
    processor, session, _, event_repository = make_processor()
    event_repository.get_receipt.return_value = receipt

    result = await processor.process(make_detection(metadata={"lifecycle": "new"}))

    assert result.duplicate is True
    assert result.event is persisted
    event_repository.create.assert_not_awaited()
    event_repository.create_receipt.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_processor_returns_duplicate_without_creating_event() -> None:
    existing = SecurityEvent(id=42)
    processor, session, _, event_repository = make_processor(existing=existing)

    result = await processor.process(make_detection())

    assert result.duplicate is True
    assert result.event.id == 42
    event_repository.create.assert_not_awaited()
    session.commit.assert_awaited_once()
    event_repository.create_receipt.assert_awaited_once()


@pytest.mark.asyncio
async def test_processor_does_not_suppress_a_second_native_frigate_track() -> None:
    """Database uniqueness, not a camera-wide cooldown, deduplicates frames."""
    recent = SecurityEvent(id=41, object_type="person")
    processor, session, _, event_repository = make_processor()
    event_repository.get_recent_by_camera_object.return_value = recent

    result = await processor.process(
        make_detection(
            source_event_id="frigate-new-tracking-id",
            timestamp=datetime(2026, 9, 19, 19, 30, 40, tzinfo=timezone.utc),
            metadata={"lifecycle": "new"},
        )
    )

    assert result.duplicate is False
    assert result.event.frigate_event_id == "frigate-new-tracking-id"
    event_repository.create.assert_awaited_once()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_processor_persists_update_lifecycle_data() -> None:
    existing = SecurityEvent(
        id=42,
        object_type="person",
        confidence=0.70,
        status="UNCLASSIFIED",
        event_metadata={"lifecycle": "new"},
    )
    processor, session, _, event_repository = make_processor(existing=existing)

    result = await processor.process(
        make_detection(
            confidence=0.98,
            metadata={"lifecycle": "update", "zones": ["driveway"], "bounding_box": [1, 2, 3, 4]},
        )
    )

    assert result.duplicate is True
    assert existing.confidence == 0.98
    assert existing.event_metadata["zones"] == ["driveway"]
    assert existing.status == "UNCLASSIFIED"
    event_repository.create.assert_not_awaited()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_processor_closes_event_on_end_lifecycle() -> None:
    existing = SecurityEvent(
        id=42,
        object_type="person",
        confidence=0.70,
        status="OPEN",
        event_metadata={"lifecycle": "new"},
    )
    processor, session, _, event_repository = make_processor(existing=existing)

    result = await processor.process(
        make_detection(
            metadata={"lifecycle": "end", "end_time": 1790105425.5}
        )
    )

    assert result.duplicate is True
    assert existing.status == "CLOSED"
    assert existing.timestamp.timestamp() == 1790105425.5
    event_repository.create.assert_not_awaited()
    session.commit.assert_awaited_once()


@pytest.mark.parametrize("status", ["ACKNOWLEDGED", "RESOLVED", "DISMISSED", "CONFIRMED"])
async def test_source_end_preserves_operator_decision(status):
    """An object leaving the frame must not undo a human incident command."""
    existing = SecurityEvent(id=42, status=status, event_metadata={})
    processor, session, _, _ = make_processor(existing=existing)
    await processor.process(make_detection(metadata={"lifecycle": "end"}))
    assert existing.status == status
    assert not any(isinstance(call.args[0], IncidentStatusHistory) for call in session.add.call_args_list)


@pytest.mark.parametrize("revision", [True, None, 1.5, {}])
async def test_conflict_recovery_uses_normalized_revision(revision):
    """Malformed revisions normalize identically for insertion and recovery."""
    processor, session, _, repository = make_processor()
    winner = SecurityEvent(id=99)
    repository.get_receipt.side_effect = [None, SimpleNamespace(security_event=winner)]
    repository.create.side_effect = IntegrityError("insert", {}, Exception("duplicate"))
    result = await processor.process(make_detection(metadata={"revision": revision}))
    assert result.event is winner and result.duplicate
    assert all(call.kwargs["revision"] == "0" for call in repository.get_receipt.call_args_list)


@pytest.mark.asyncio
async def test_processor_rejects_unknown_camera() -> None:
    processor, _, _, _ = make_processor(camera=None)

    with pytest.raises(CameraNotFoundError):
        await processor.process(make_detection())


@pytest.mark.asyncio
async def test_processor_rejects_disabled_camera() -> None:
    camera = Camera(
        id=1, property_id=1, name="Front Door", frigate_camera_name="front_door", enabled=False
    )
    processor, _, _, _ = make_processor(camera=camera)

    with pytest.raises(CameraDisabledError):
        await processor.process(make_detection())


@pytest.mark.asyncio
async def test_processor_rejects_non_frigate_sources() -> None:
    processor, _, _, _ = make_processor()

    with pytest.raises(EventProcessingError):
        await processor.process(make_detection(source="unknown"))


@pytest.mark.asyncio
async def test_processor_applies_security_decision() -> None:
    security_engine = AsyncMock()
    security_engine.evaluate.return_value = SecurityDecision(
        event_type="LOITERING",
        score=82,
        severity="HIGH",
        reason="Person remained in restricted area",
    )
    processor, _, _, _ = make_processor(security_engine=security_engine)

    result = await processor.process(make_detection())

    assert result.event.event_type == "LOITERING"
    assert result.event.score == 82
    assert result.event.severity == "HIGH"
    assert result.event.status == "OPEN"
    security_engine.evaluate.assert_awaited_once()


def test_incident_key_is_stable_for_updates_in_same_zone() -> None:
    from app.domain.security import SecurityDecision

    first = make_detection(metadata={"observed_at": "2026-09-19T19:30:20Z"})
    later = make_detection(timestamp=datetime(2026, 9, 19, 19, 31, tzinfo=timezone.utc),
        metadata={"observed_at": "2026-09-19T19:31:00Z"})
    zone_entry = SecurityDecision(event_type="ZONE_ENTRY", score=55, severity="MEDIUM",
        reason="entered", metadata={"zone_id": "loading"})
    loitering = SecurityDecision(event_type="LOITERING", score=75, severity="HIGH",
        reason="loitering", metadata={"zone_id": "loading"})

    assert EventProcessor._incident_key(first, zone_entry, None) == \
        EventProcessor._incident_key(later, loitering, None)


@pytest.mark.asyncio
async def test_update_escalates_same_zone_incident_without_creating_duplicate() -> None:
    engine = AsyncMock()
    engine.evaluate.side_effect = [
        SecurityDecision(event_type="ZONE_ENTRY", score=55, severity="MEDIUM",
            reason="Entered restricted zone", metadata={"zone_id": "loading", "policy_version": "v1"}),
        SecurityDecision(event_type="LOITERING", score=75, severity="HIGH",
            reason="Stayed in restricted zone", metadata={"zone_id": "loading", "policy_version": "v1"}),
    ]
    processor, session, _, repository = make_processor(security_engine=engine)

    opened = await processor.process(make_detection(metadata={"lifecycle": "new"}))
    persisted = opened.event
    repository.get_by_frigate_event_id.return_value = persisted
    repository.get_by_incident_key.return_value = persisted

    escalated = await processor.process(make_detection(metadata={
        "lifecycle": "update", "revision": 1,
    }))

    assert opened.event.incident_key == escalated.event.incident_key
    assert escalated.event.severity == "HIGH"
    assert escalated.event.event_type == "LOITERING"
    assert escalated.duplicate is False
    assert repository.create.await_count == 1
    assert any(isinstance(call.args[0], AuditRecord) for call in session.add.call_args_list)
    assert any(isinstance(call.args[0], NotificationOutbox) for call in session.add.call_args_list)


@pytest.mark.asyncio
async def test_escalation_queues_one_external_alert_per_destination():
    engine = AsyncMock()
    engine.evaluate.side_effect = [SecurityDecision(event_type='LOITERING', score=score,
        severity=severity, reason='Test escalation', metadata={'zone_id': 'loading'})
        for severity, score in [('MEDIUM', 55), ('HIGH', 75), ('CRITICAL', 95), ('CRITICAL', 95)]]
    processor, session, _, repository = make_processor(security_engine=engine)
    processor.alert_routing_destinations = ('sms:+15550010', 'emergency:police', 'sms:+15550010')
    session.scalar.return_value = None
    opened = await processor.process(make_detection())
    repository.get_by_frigate_event_id.return_value = opened.event
    repository.get_by_incident_key.return_value = opened.event
    for revision in range(1, 4):
        await processor.process(make_detection(metadata={'lifecycle': 'update', 'revision': revision}))
    alerts = [call.args[0] for call in session.add.call_args_list
        if isinstance(call.args[0], NotificationOutbox) and call.args[0].kind == 'INCIDENT_EXTERNAL_ALERT']
    assert {row.destination for row in alerts} == {'sms:+15550010', 'emergency:police'}
    assert len(alerts) == len({row.dedupe_key for row in alerts}) == 2


@pytest.mark.asyncio
async def test_property_alert_routing_does_not_fall_back_to_global_recipients():
    engine = AsyncMock()
    engine.evaluate = AsyncMock(return_value=SecurityDecision(event_type="LOITERING", score=75,
        severity="HIGH", reason="Camera rules triggered"))
    processor, session, _, _ = make_processor(security_engine=engine)
    processor.alert_routing_destinations = ("email:global@example.test",)
    processor.property_alert_destinations = {2: ("email:other@example.test",)}
    opened = await processor.process(make_detection())
    alerts = [call.args[0] for call in session.add.call_args_list
              if isinstance(call.args[0], NotificationOutbox) and call.args[0].kind == "INCIDENT_EXTERNAL_ALERT"]
    assert alerts == []
    processor.property_alert_destinations = {opened.event.property_id: ("email:owner@example.test",)}
    session.scalar.return_value = None
    await processor._queue_external_alerts(opened.event)
    assert session.add.call_args.args[0].destination == "email:owner@example.test"


@pytest.mark.asyncio
async def test_processor_stores_unclassified_when_engine_fails() -> None:
    security_engine = AsyncMock()
    security_engine.evaluate.side_effect = SecurityEngineError("timeout")
    processor, _, _, _ = make_processor(security_engine=security_engine)

    result = await processor.process(make_detection())

    assert result.event.status == "UNCLASSIFIED"
    assert result.event.score is None


@pytest.mark.asyncio
async def test_processor_can_reject_when_engine_fails() -> None:
    security_engine = AsyncMock()
    security_engine.evaluate.side_effect = SecurityEngineError("timeout")
    processor, session, _, event_repository = make_processor(
        security_engine=security_engine, failure_mode="REJECT"
    )

    with pytest.raises(SecurityEngineUnavailableError):
        await processor.process(make_detection())

    event_repository.create.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_processor_publishes_only_after_commit() -> None:
    publisher = InMemoryEventPublisher()
    queue = await publisher.subscribe()
    processor, session, _, _ = make_processor(publisher=publisher)

    await processor.process(make_detection())

    session.commit.assert_awaited_once()
    message = await queue.get()
    assert message["type"] == "security_event"
    assert message["data"]["id"] == 1  # type: ignore[index]


@pytest.mark.asyncio
async def test_processor_publishes_anonymous_track_separately_from_incident() -> None:
    """A continuous Frigate track is live UI state, not a new alert per frame."""
    publisher = InMemoryEventPublisher()
    queue = await publisher.subscribe()
    tracker = PersonTracker()
    processor, _, _, _ = make_processor(publisher=publisher)
    processor.person_tracker = tracker

    result = await processor.process(
        make_detection(
            metadata={
                "lifecycle": "new",
                "bounding_box": [128, 72, 512, 648],
                "frame_width": 1280,
                "frame_height": 720,
            }
        )
    )

    track_message = await queue.get()
    event_message = await queue.get()
    assert track_message["type"] == "person_tracks"
    assert track_message["data"]["tracks"][0]["track_id"] == "person_track_frigate-123"  # type: ignore[index]
    assert event_message["type"] == "security_event"
    assert result.event.event_metadata["track_id"] == "person_track_frigate-123"


@pytest.mark.asyncio
async def test_processor_clears_live_projection_for_ended_track() -> None:
    publisher = InMemoryEventPublisher()
    queue = await publisher.subscribe()
    tracker = PersonTracker()
    processor, _, _, _ = make_processor(publisher=publisher)
    processor.person_tracker = tracker
    metadata = {
        "bounding_box": [128, 72, 512, 648],
        "frame_width": 1280,
        "frame_height": 720,
    }
    tracker.observe(
        make_detection(metadata={**metadata, "lifecycle": "new"}), "1"
    )
    tracker.observe(
        make_detection(metadata={**metadata, "lifecycle": "end"}), "1"
    )

    await processor._publish_tracks("1", property_id=1)

    message = await queue.get()
    assert message["type"] == "person_tracks"
    assert message["data"] == {"camera_id": "1", "tracks": []}  # type: ignore[index]
