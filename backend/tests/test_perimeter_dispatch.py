"""Urgent perimeter dispatch is opt-in and idempotent."""
import pytest
from sqlalchemy import select

from app.models import Assignment, SecurityEvent
from app.repositories.cameras import CameraRepository
from app.repositories.events import EventRepository
from app.services.event_processor import EventProcessor
from tests.test_dispatch import factory


@pytest.mark.parametrize(('enabled', 'severity', 'expected'), [
    (False, 'CRITICAL', 0), (True, 'MEDIUM', 0), (True, 'HIGH', 1), (True, 'CRITICAL', 1),
])
async def test_only_urgent_opted_in_events_create_one_offer(factory, enabled, severity, expected):
    async with factory() as session:
        event = await session.get(SecurityEvent, 1)
        event.event_type = 'ZONE_ENTRY'
        event.severity = severity
        processor = EventProcessor(session, CameraRepository(session), EventRepository(session),
            auto_dispatch_perimeter_incidents=enabled)
        await processor._auto_dispatch_perimeter(event)
        await processor._auto_dispatch_perimeter(event)
        await session.commit()
        offers = (await session.scalars(select(Assignment))).all()
        assert len(offers) == expected
        if offers:
            assert offers[0].property_id == event.property_id
            assert offers[0].security_event_id == event.id
