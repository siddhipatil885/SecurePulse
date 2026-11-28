"""Dispatch race tests against the existing disposable PostgreSQL fixture."""
# ruff: noqa: F811 -- Imported pytest fixtures are deliberately used by name.

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from tests.integration.test_postgres_domain import (
    database as database,
    postgres_schema as postgres_schema,
    seed,
    pytestmark as pytestmark,
)
from app.core.auth import Principal
from app.core.exceptions import ApplicationError
from app.models import PropertyMembership, SecurityEvent, User
from app.models.operations import (
    Assignment,
    AuditRecord,
    MarshalAvailability,
    MarshalProfile,
)
from app.services.dispatch_service import DispatchService


async def scenario(factory, incident_count):
    camera = await seed(factory)
    async with factory() as session:
        user = User(subject=uuid4().hex, active=True)
        session.add(user)
        await session.flush()
        profile = MarshalProfile(
            user_id=user.id, property_id=camera.property_id, active=True, capacity=1
        )
        session.add(profile)
        session.add(
            PropertyMembership(
                user_id=user.id,
                property_id=camera.property_id,
                active=True,
                role="marshal",
            )
        )
        await session.flush()
        session.add(
            MarshalAvailability(
                marshal_profile_id=profile.id,
                on_duty=True,
                available=True,
                updated_at=datetime.now(timezone.utc),
            )
        )
        incidents = []
        for _ in range(incident_count):
            incident = SecurityEvent(
                property_id=camera.property_id,
                camera_id=camera.id,
                event_type="MANUAL_REPORT",
                object_type="human_report",
                confidence=0,
                timestamp=datetime.now(timezone.utc),
                severity="HIGH",
                status="CONFIRMED",
                event_metadata={},
            )
            session.add(incident)
            await session.flush()
            session.add(
                AuditRecord(
                    property_id=camera.property_id,
                    actor_subject="owner",
                    action="INCIDENT_CONFIRMED_BY_OWNER",
                    resource_type="security_event",
                    resource_id=str(incident.id),
                    correlation_id=uuid4().hex,
                    details={},
                )
            )
            incidents.append(incident.id)
        await session.commit()
    return camera.property_id, incidents


async def dispatch(factory, property_id, incident_id):
    async with factory() as session:
        try:
            assignment = await DispatchService(session).dispatch(
                incident_id,
                Principal("operator", frozenset({"write"}), frozenset({property_id})),
                SimpleNamespace(request_id=uuid4(), reason="Concurrent dispatch test"),
            )
            return assignment.id
        except ApplicationError as error:
            await session.rollback()
            return error.code


@pytest.mark.asyncio
async def test_concurrent_dispatch_has_one_active_offer(database):
    property_id, incidents = await scenario(database, 1)
    results = await asyncio.gather(
        *(dispatch(database, property_id, incidents[0]) for _ in range(2))
    )
    assert sum(isinstance(result, int) for result in results) == 1
    assert "ALREADY_ASSIGNED" in results
    async with database() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Assignment)
                .where(Assignment.property_id == property_id)
            )
            == 1
        )


@pytest.mark.asyncio
async def test_concurrent_incidents_respect_single_marshal_capacity(database):
    property_id, incidents = await scenario(database, 2)
    results = await asyncio.gather(
        *(dispatch(database, property_id, incident_id) for incident_id in incidents)
    )
    assert sum(isinstance(result, int) for result in results) == 1
    assert "NO_AVAILABLE_MARSHAL" in results
