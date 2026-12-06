"""Native best frames and timestamped incidents across ingestion and playback."""
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.base import Base
from app.domain.security import SecurityDecision
from app.integrations.frigate import FrigateEventParser
from app.models import Camera, Evidence, Property
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor
from app.services.snapshot_selection import snapshot_selection
from tests.test_event_processor import make_detection
from tests.test_dashboard import login, site


@pytest.mark.parametrize("value", [None, "base64", {"frame_time": True},
                                   {"frame_time": float("nan")}, {"frame_time": -1}])
def test_invalid_snapshot_metadata_is_ignored(value):
    assert snapshot_selection(value) is None


def test_parser_keeps_only_valid_native_snapshot_fields():
    detection = FrigateEventParser().parse({"type": "update", "after": {
        "id": "visit-1", "camera": "front_door", "label": "person", "top_score": .99,
        "start_time": 1700000000, "frame_time": 1700000008, "snapshot": {
            "frame_time": 1700000005, "score": .8, "box": [10, 20, 50, 90],
            "area": 2800, "image_base64": "do-not-store", "attributes": [{"name": "private"}],
        },
    }})
    assert detection.metadata["snapshot"] == {
        "frame_time": 1700000005, "score": .8, "box": [10, 20, 50, 90], "area": 2800}
    assert "face_visible" not in detection.metadata
    assert detection.metadata["frame_time"] == 1700000008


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

        async def ingest(source, frame, revision, phase="update", clip=False,
                         decision=None, has_snapshot=True):
            # A new processor/session on every update tests persistent dedup.
            async with factory() as session:
                security = AsyncMock() if decision is not None else None
                if security is not None:
                    security.evaluate.return_value = decision
                processor = EventProcessor(session, CameraRepository(session), EventRepository(session), security)
                return await processor.process(make_detection(source_event_id=source, metadata={
                    "lifecycle": phase, "revision": str(revision), "has_snapshot": has_snapshot, "has_clip": clip,
                    "frame_time": make_detection().timestamp.timestamp() + frame,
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
            snapshots = (await session.scalars(select(Evidence).where(Evidence.type == "SNAPSHOT").order_by(Evidence.id))).all()
            assert len(snapshots) == 2
            assert snapshots[1].event_id != first_event
            assert snapshots[1].file_path == "frigate://events/visit-2/snapshot"
        # Enter a restricted zone, then escalate without a new Frigate best frame.
        entered = SecurityDecision(event_type="ZONE_ENTRY", score=55, severity="MEDIUM",
            reason="Entered restricted zone", metadata={"zone_id": "loading"})
        escalated = SecurityDecision(event_type="LOITERING", score=90, severity="HIGH",
            reason="Stayed in restricted zone", metadata={"zone_id": "loading"})
        result = await ingest("visit-2", 130, 2, decision=entered, has_snapshot=False)
        incident_id = result.event.id
        assert incident_id != snapshots[1].event_id
        await ingest("visit-2", 135, 3, decision=entered)
        await ingest("visit-2", 140, 4, decision=escalated)
        await ingest("visit-2", 140, 4, decision=escalated)
        await ingest("visit-2", 145, 5, decision=escalated)
        async with factory() as session:
            rows = (await session.scalars(select(Evidence).where(Evidence.event_id == incident_id).order_by(Evidence.id))).all()
            assert len(rows) == 3
            assert rows[0].evidence_metadata["reason"] == "perimeter_incident_opened"
            assert rows[1].file_path == "frigate://events/visit-2/snapshot"
            assert rows[2].evidence_metadata["reason"] == "severity_increase"
            assert (rows[2].timestamp - rows[0].timestamp).total_seconds() == 10
            assert rows[2].evidence_metadata["severity"] == "HIGH"
    finally:
        await engine.dispose()


async def test_dashboard_serves_recorded_frame_for_original_camera_only(site, monkeypatch):
    client, factory, settings = site
    monkeypatch.setattr("app.api.operator_cases.get_settings", lambda: settings)
    png = b"\x89PNG\r\n\x1a\nfixture"
    fetch = AsyncMock(return_value=png)
    monkeypatch.setattr("app.api.evidence.read_frigate_image", fetch)
    async with factory() as session:
        item = await session.get(Evidence, 1)
        item.file_path = "frigate://events/event-1/recording-snapshot/1700000008.000000"
        item.evidence_metadata = {"frigate_camera_name": "camera1"}
        await session.commit()
    await login(client)
    access = await client.post("/api/v1/dashboard/properties/1/cases/camera/1/evidence/1/access")
    assert access.status_code == 200, access.text
    response = await client.get(access.json()["url"])
    assert response.content == png
    assert response.headers["content-type"] == "image/png"
    fetch.assert_awaited_once_with("/api/camera1/recordings/1700000008.000000/snapshot.png", png[:8])
    async with factory() as session:
        camera = await session.get(Camera, 1)
        camera.frigate_camera_name = "different-camera"
        await session.commit()
    assert (await client.get(access.json()["url"])).status_code == 404
    assert fetch.await_count == 1
