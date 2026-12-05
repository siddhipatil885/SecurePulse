"""Opt-in PostgreSQL locking tests in a generated disposable schema only."""
import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from tests.integration.test_postgres_domain import database, postgres_schema  # Reuse isolated-schema fixtures.
from app.core.exceptions import ApplicationError
from app.models import (Assignment, AssignmentEvent, MarshalAvailability, MarshalProfile,
    NotificationOutbox, Property, PropertyMembership, ReporterIncident,
    ReporterIncidentTimeline, User)
from app.schemas.case import CaseCommand
from app.services.case_service import CaseService
from app.services.dispatch_service import DispatchService
from app.services.sos import trigger_sos

pytestmark = pytest.mark.skipif(os.getenv("RUN_POSTGRES_TESTS") != "1",
                               reason="Requires PostgreSQL disposable-schema acceptance configuration")


async def seed(factory, capacity=2):
    marker = uuid4().hex
    async with factory() as session:
        property = Property(slug=marker, name="Case acceptance")
        user = User(subject=marker, email=f"{marker}@example.test", active=True)
        session.add_all([property, user])
        await session.flush()
        profile = MarshalProfile(user_id=user.id, property_id=property.id, capacity=capacity, verification_status='APPROVED')
        session.add_all([profile, PropertyMembership(user_id=user.id, property_id=property.id, role="marshal")])
        await session.flush()
        session.add(MarshalAvailability(marshal_profile_id=profile.id, on_duty=True, available=True,
                                        updated_at=datetime.now(timezone.utc)))
        reports = [ReporterIncident(reporter_user_id=user.id, property_id=property.id, incident_type="THEFT",
            status="RECEIVED", address="Acceptance location", idempotency_key=uuid4().hex) for _ in range(2)]
        session.add_all(reports)
        await session.commit()
        return property.id, profile.id, [item.id for item in reports]


async def offer(factory, property_id, profile_id, report_id, key):
    async with factory() as session:
        try:
            item = await DispatchService(session).create_offer(property_id=property_id,
                marshal_profile_id=profile_id, reporter_incident_id=report_id,
                expires_in_seconds=60, idempotency_key=key, actor_subject="acceptance:dispatcher")
            await session.commit()
            return item.id
        except ApplicationError as error:
            await session.rollback()
            return error.code


async def test_same_key_concurrent_replay_writes_one_offer_history_and_outbox(database):
    property_id, profile_id, reports = await seed(database)
    key = uuid4().hex
    results = await asyncio.gather(*(offer(database, property_id, profile_id, reports[0], key) for _ in range(3)))
    assert all(isinstance(value, int) for value in results) and len(set(results)) == 1
    async with database() as session:
        assert await session.scalar(select(func.count()).select_from(Assignment).where(Assignment.property_id == property_id)) == 1
        assert await session.scalar(select(func.count()).select_from(AssignmentEvent).where(AssignmentEvent.assignment_id == results[0])) == 1
        assert await session.scalar(select(func.count()).select_from(NotificationOutbox).where(NotificationOutbox.property_id == property_id)) == 1


async def test_different_keys_cannot_create_two_active_offers_for_one_report(database):
    property_id, profile_id, reports = await seed(database)
    results = await asyncio.gather(*(offer(database, property_id, profile_id, reports[0], uuid4().hex) for _ in range(2)))
    assert sum(isinstance(value, int) for value in results) == 1
    assert "ACTIVE_ASSIGNMENT_EXISTS" in results


async def test_concurrent_reporter_timeout_reassignment_has_one_winner(database):
    marker = uuid4().hex
    async with database() as session:
        property = Property(slug=marker, name="SOS timeout acceptance", latitude=18.52, longitude=73.85)
        reporter = User(subject=f"reporter:{marker}", email=f"r-{marker}@example.test", active=True)
        marshal_users = [User(subject=f"marshal:{marker}:{index}",
            email=f"m-{index}-{marker}@example.test", active=True) for index in range(2)]
        session.add_all([property, reporter, *marshal_users])
        await session.flush()
        profiles = [MarshalProfile(user_id=user.id, property_id=property.id, capacity=1,
            verification_status="APPROVED") for user in marshal_users]
        session.add_all(profiles)
        await session.flush()
        now = datetime.now(timezone.utc)
        for index, (user, profile) in enumerate(zip(marshal_users, profiles)):
            session.add_all([
                PropertyMembership(user_id=user.id, property_id=property.id, role="marshal"),
                MarshalAvailability(marshal_profile_id=profile.id, on_duty=True, available=index == 0,
                    updated_at=now, latitude=18.52, longitude=73.8501 + index * 0.0001,
                    location_updated_at=now, location_accuracy_m=10),
            ])
        incident = ReporterIncident(reporter_user_id=reporter.id, property_id=property.id,
            incident_type="SOS", status="RECEIVED", address="Acceptance location",
            latitude=18.52, longitude=73.85, idempotency_key=uuid4().hex)
        session.add(incident)
        await session.flush()
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=incident.id, property_id=property.id, expires_in_seconds=60,
            actor_subject=f"reporter:{reporter.id}", correlation_id=uuid4().hex)
        assert first is not None
        # The backup becomes eligible after the original SOS offer.
        backup = await session.get(MarshalAvailability, profiles[1].id)
        backup.available = True
        first.expires_at = datetime.now(timezone.utc)
        first_id, incident_id = first.id, incident.id
        await session.commit()

    async def expire_once():
        async with database() as session:
            try:
                result = await DispatchService(session).expire(offer_id=first_id,
                    actor_subject="worker:concurrent-timeout")
                await session.commit()
                return result.status
            except ApplicationError as error:
                await session.rollback()
                return error.code

    results = await asyncio.gather(expire_once(), expire_once())
    assert results.count("EXPIRED") == 1
    assert results.count("OFFER_CONFLICT") == 1
    async with database() as session:
        assignments = (await session.scalars(select(Assignment).where(
            Assignment.reporter_incident_id == incident_id).order_by(Assignment.id))).all()
        active = [item for item in assignments if item.status == "OFFERED"]
        assert len(assignments) == 2 and len(active) == 1
        assert active[0].marshal_profile_id != assignments[0].marshal_profile_id


async def test_pending_offers_reserve_capacity_across_concurrent_incidents(database):
    property_id, profile_id, reports = await seed(database, capacity=1)
    results = await asyncio.gather(*(offer(database, property_id, profile_id, report_id, uuid4().hex) for report_id in reports))
    assert sum(isinstance(value, int) for value in results) == 1
    assert "MARSHAL_AT_CAPACITY" in results


async def test_concurrent_manual_status_commands_have_one_winner(database):
    property_id, _, reports = await seed(database)
    async def acknowledge():
        async with database() as session:
            try:
                await CaseService(session).command(property_id, "reporter", reports[0],
                    CaseCommand(command="acknowledge", expected_status="OPEN", reason="Reviewed",
                                correlation_id=uuid4().hex), "acceptance:dispatcher")
                return "ok"
            except ApplicationError as error:
                await session.rollback()
                return error.code
    assert sorted(await asyncio.gather(acknowledge(), acknowledge())) == ["CASE_CONFLICT", "ok"]
    async with database() as session:
        assert await session.scalar(select(func.count()).select_from(ReporterIncidentTimeline)
                                    .where(ReporterIncidentTimeline.incident_id == reports[0])) == 1


async def test_concurrent_sos_taps_with_distinct_keys_create_one_incident(database):
    marker = uuid4().hex
    async with database() as session:
        property = Property(slug=marker, name="SOS acceptance", address="Acceptance location",
                            latitude=18.52, longitude=73.85)
        user = User(subject=marker, email=f"{marker}@example.test", active=True)
        session.add_all([property, user]); await session.flush()
        session.add(PropertyMembership(user_id=user.id, property_id=property.id, role="owner"))
        await session.commit()
        property_id, user_id = property.id, user.id

    async def tap(index):
        async with database() as session:
            user = await session.get(User, user_id)
            incident, _ = await trigger_sos(session, property_id, user, f"concurrent-sos-{marker}-{index}")
            await session.commit()
            return incident.id

    results = await asyncio.gather(*(tap(index) for index in range(6)))
    assert len(set(results)) == 1
    async with database() as session:
        assert await session.scalar(select(func.count()).select_from(ReporterIncident)
                                    .where(ReporterIncident.property_id == property_id,
                                           ReporterIncident.incident_type == "SOS")) == 1
