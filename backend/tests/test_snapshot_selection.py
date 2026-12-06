"""Native best-frame selection must not create per-update snapshot evidence."""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.base import Base
from app.integrations.frigate import FrigateEventParser
from app.models import Camera, Evidence, Property, SecurityEvent
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor
from app.services.snapshot_selection import snapshot_selection
from tests.test_event_processor import make_detection


@pytest.mark.parametrize("value", [None, "base64", {"frame_time": True},
                                   {"frame_time": float("nan")}, {"frame_time": -1}])
def test_invalid_snapshot_metadata_is_ignored(value):
    assert snapshot_selection(value) is None


def test_parser_keeps_only_valid_native_snapshot_fields():
    detection = FrigateEventParser().parse({"type": "update", "after": {
        "id": "visit-1", "camera": "front_door", "label": "person", "top_score": .99,
        "start_time": 1700000000, "snapshot": {
            "frame_time": 1700000005, "score": .8, "box": [10, 20, 50, 90],
            "area": 2800, "image_base64": "do-not-store", "attributes": [{"name": "private"}],
        },
    }})
    assert detection.metadata["snapshot"] == {
        "frame_time": 1700000005, "score": .8, "box": [10, 20, 50, 90], "area": 2800}
    assert "face_visible" not in detection.metadata


@pytest.mark.asyncio
async def test_snapshot_slot_survives_restarts_improvements_clips_and_new_visits():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(Property(id=1, slug="test", name="Test", active=True))
            session.add(Camera(id=1, property_id=1, name="Front door", frigate_camera_name="front_door", enabled=True))
            await session.commit()

        async def ingest(source, frame, revision, phase="update", clip=False):
            # A new processor/session on every update tests persistent dedup.
            async with factory() as session:
                processor = EventProcessor(session, CameraRepository(session), EventRepository(session))
                return await processor.process(make_detection(source_event_id=source, metadata={
                    "lifecycle": phase, "revision": str(revision), "has_snapshot": True, "has_clip": clip,
                    "snapshot": {"frame_time": frame, "score": .8, "box": [10, 20, 50, 90]},
                }))

        await ingest("visit-1", 100, 1, "new")
        await ingest("visit-1", 100, 2)
        await ingest("visit-1", 110, 3)
        await ingest("visit-1", 105, 4)  # Late MQTT delivery must not revert metadata.
        await ingest("visit-1", 110, 5, "end", clip=True)
        await ingest("visit-1", 110, 5, "end", clip=True)  # Exact replay.
        async with factory() as session:
            rows = (await session.scalars(select(Evidence).order_by(Evidence.id))).all()
            assert [row.type for row in rows] == ["SNAPSHOT", "CLIP"]
            assert rows[0].evidence_metadata["snapshot"]["frame_time"] == 110
            assert rows[0].evidence_metadata["selection_policy"] == "frigate_best_frame_per_track"
            first_event = rows[0].event_id
        await ingest("visit-2", 120, 1, "new")
        async with factory() as session:
            snapshots = (await session.scalars(select(Evidence).where(Evidence.type == "SNAPSHOT"))).all()
            assert len(snapshots) == 2
            assert snapshots[1].event_id != first_event
            assert snapshots[1].file_path == "frigate://events/visit-2/snapshot"
        # A separate zone incident for the same visit must retain its own slot.
        async with factory() as session:
            original = await session.get(SecurityEvent, first_event)
            incident = SecurityEvent(property_id=1, camera_id=1, event_type="INTRUSION",
                object_type="person", confidence=.9, timestamp=original.timestamp,
                severity="HIGH", status="OPEN", frigate_event_id="visit-1")
            session.add(incident)
            await session.flush()
            processor = EventProcessor(session, CameraRepository(session), EventRepository(session))
            detection = make_detection(source_event_id="visit-1", metadata={
                "has_snapshot": True, "snapshot": {"frame_time": 130}})
            await processor._persist_available_evidence(incident, detection, None)
            await session.flush()
            slot = await session.scalar(select(Evidence).where(Evidence.event_id == incident.id))
            slot_id = slot.id
            incident.severity = "CRITICAL"
            await processor._persist_available_evidence(incident, detection, None)
            await session.commit()
            rows = (await session.scalars(select(Evidence).where(Evidence.event_id == incident.id))).all()
            assert len(rows) == 1 and rows[0].id == slot_id
            assert rows[0].evidence_metadata["severity"] == "CRITICAL"
            assert rows[0].file_path == "frigate://events/visit-1/snapshot"
            assert await session.get(Evidence, snapshots[0].id) is not None
    finally:
        await engine.dispose()
