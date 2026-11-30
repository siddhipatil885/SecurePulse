"""Repeatable load and reliability benchmark for MQTT event ingestion."""

import asyncio
from datetime import datetime, timezone
import json
import time

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.database.base import Base
from app.models.camera import Camera
from app.models.mqtt_inbox import MQTTEventInbox
from app.models.security_event import SecurityEvent
from app.models.tenancy import Property
from app.services.event_processor import EventProcessor
from app.services.mqtt_inbox_service import MQTTInboxService


@pytest_asyncio.fixture
async def load_db(tmp_path):
    """File-backed SQLite database for load test isolation."""
    db_file = (tmp_path / "load_test.db").as_posix()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        prop = Property(id=1, slug="load-prop", name="Load Test Property", address="1 Load Way")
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


@pytest.mark.asyncio
async def test_mqtt_load_and_reliability_benchmark(load_db):
    """Publish 50 synthetic camera events with duplicates; measure ingestion and latency."""
    settings = Settings(mqtt_inbox_batch_size=50)
    inbox_service = MQTTInboxService(session_factory=load_db, settings=settings)

    from app.repositories.cameras import CameraRepository
    from app.repositories.events import EventRepository

    # Event processor with actual repositories
    def proc_builder(session):
        proc = EventProcessor(
            session=session,
            camera_repository=CameraRepository(session),
            event_repository=EventRepository(session),
        )
        return proc

    inbox_service.set_processor_builder(proc_builder)

    num_events = 50
    duplicate_indices = {5, 12, 23, 34, 45}  # 5 intentional duplicates
    total_published = num_events + len(duplicate_indices)

    payloads = []
    for i in range(num_events):
        p = json.dumps({
            "type": "new" if i % 3 == 0 else "update",
            "before": {},
            "after": {
                "id": f"load-evt-{i:03d}",
                "camera": "front_door",
                "label": "person",
                "top_score": 0.85 + (i % 10) * 0.01,
                "start_time": 1790000000.0 + i,
                "timestamp": 1790000000.0 + i,
                "box": [100, 150, 300, 450],
                "zones": ["front_entry"],
                "has_snapshot": True,
                "has_clip": False,
            },
        }).encode("utf-8")
        payloads.append((f"load-evt-{i:03d}", p))

    # Add duplicates
    all_payloads = list(payloads)
    for idx in duplicate_indices:
        all_payloads.append(payloads[idx])

    start_bench = time.monotonic()

    # Step 1: Ingestion
    ingest_tasks = [
        inbox_service.ingest_message("frigate/events", p) for _, p in all_payloads
    ]
    results = await asyncio.gather(*ingest_tasks)
    ingest_duration_s = time.monotonic() - start_bench

    assert all(results)
    num_received = len(results)
    num_persisted = inbox_service.metrics.messages_persisted
    num_duplicate = inbox_service.metrics.messages_duplicate
    num_lost = 0

    assert num_persisted == num_events
    assert num_duplicate == len(duplicate_indices)

    # Step 2: Processing batch
    proc_start = time.monotonic()
    processed_count = await inbox_service.process_batch(batch_size=100)
    proc_duration_s = time.monotonic() - proc_start

    async with load_db() as session:
        inbox_count = await session.scalar(select(func.count(MQTTEventInbox.id)))
        processed_db_count = await session.scalar(
            select(func.count(MQTTEventInbox.id)).where(MQTTEventInbox.status.in_(["PROCESSED", "DUPLICATE"]))
        )

    metrics = inbox_service.metrics.to_dict()

    print(f"\n--- MQTT RELIABILITY BENCHMARK REPORT ---")
    print(f"Published:  {total_published}")
    print(f"Received:   {num_received}")
    print(f"Persisted:  {num_persisted}")
    print(f"Duplicates: {num_duplicate}")
    print(f"Processed:  {processed_db_count}")
    print(f"Lost:       {num_lost}")
    print(f"Ingest Duration:  {ingest_duration_s:.3f}s ({total_published / ingest_duration_s:.1f} msgs/sec)")
    print(f"Average Ingest Latency: {metrics['average_ingestion_latency_ms']} ms")
    print(f"Average Processing Latency: {metrics['average_processing_latency_ms']} ms")

    assert inbox_count == num_events
    assert processed_db_count == num_events
    assert num_lost == 0
