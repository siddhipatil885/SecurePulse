"""SQL-backed dispatch transaction and state-machine tests."""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.exceptions import ApplicationError
from app.database.base import Base
from app.domain.events import DetectionEvent as IngestDetection
from app.domain.security import SecurityContext
from app.integrations.local_security_engine import LocalSecurityEngine
from app.models import (
    Assignment,
    AssignmentEvent,
    Camera,
    MarshalAvailability,
    MarshalPropertyCapability,
    MarshalProfile,
    NotificationAttempt,
    NotificationOutbox,
    Property,
    PropertyMembership,
    ReporterIncident,
    SecurityEvent,
    User,
)
from app.repositories.cameras import CameraRepository
from app.repositories.dispatch import OutboxRepository
from app.repositories.events import EventRepository
from app.security.config import SecurityConfig
from app.security.engine import SecurityEngine
from app.security.models import Point, Zone
from app.services.dispatch_service import DispatchService
from app.services.dispatch_workers import (
    DeliveryResult,
    NotificationDispatcher,
    RecordingFakeProvider,
    TimeoutEscalator,
)
from app.services.event_processor import EventProcessor


@pytest_asyncio.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions() as session:
        session.add_all(
            [
                Property(id=1, slug="property", name="Property"),
                User(
                    id=1,
                    subject="marshal:1",
                    email="marshal@example.test",
                    display_name="Marshal",
                ),
                User(
                    id=2,
                    subject="marshal:2",
                    email="marshal2@example.test",
                    display_name="Marshal 2",
                ),
                Camera(
                    id=1,
                    property_id=1,
                    name="Camera",
                    frigate_camera_name="camera",
                    enabled=True,
                ),
            ]
        )
        await session.flush()

        profile = MarshalProfile(
            verification_status='APPROVED',
            id=1,
            user_id=1,
            property_id=1,
            service_area="North",
            capacity=1,
        )
        profile2 = MarshalProfile(
            verification_status='APPROVED',
            id=2,
            user_id=2,
            property_id=1,
            service_area="South",
            capacity=1,
        )
        now = datetime.now(timezone.utc)

        session.add_all(
            [
                PropertyMembership(
                    user_id=1,
                    property_id=1,
                    role="marshal",
                ),
                PropertyMembership(
                    user_id=2,
                    property_id=1,
                    role="marshal",
                ),
                profile,
                profile2,
                MarshalAvailability(
                    marshal_profile_id=1,
                    on_duty=True,
                    available=True,
                    updated_at=now,
                ),
                MarshalAvailability(
                    marshal_profile_id=2,
                    on_duty=True,
                    available=True,
                    updated_at=now,
                ),
                SecurityEvent(
                    id=1,
                    property_id=1,
                    camera_id=1,
                    event_type="INTRUSION",
                    object_type="person",
                    confidence=0.9,
                    timestamp=datetime.now(timezone.utc),
                    severity="HIGH",
                    status="OPEN",
                    event_metadata={},
                ),
            ]
        )
        session.add(
            ReporterIncident(
                id=1,
                reporter_user_id=1,
                property_id=1,
                incident_type="THEFT",
                address="1 Test Street",
                status="RECEIVED",
                idempotency_key="reporter-incident-1",
            )
        )
        await session.commit()

    yield sessions
    await engine.dispose()


async def complete_investigation(service, offer_id, version):
    await service.marshal_progress(offer_id=offer_id, user_id=1, status="INVESTIGATING",
        expected_version=version, actor_subject="marshal:1")
    pending = await service.marshal_progress(offer_id=offer_id, user_id=1, status="PENDING_REVIEW",
        expected_version=version + 1, actor_subject="marshal:1", review_summary="Investigation completed; no remaining threat.")
    assert pending.status == "PENDING_REVIEW"
    return await service.supervisor_review(offer_id=offer_id, expected_version=pending.version,
        approved=True, reason="Reviewed response and evidence", actor_subject="dispatcher:1")


@pytest.mark.asyncio
async def test_offer_history_and_outbox_are_created_together(factory):
    async with factory() as session:
        offer = await DispatchService(session).create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-0001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        assert offer.status == "OFFERED"
        assert await session.scalar(select(func.count(AssignmentEvent.id))) == 1

        outbox = await session.scalar(select(NotificationOutbox))
        assert outbox and outbox.kind == "ASSIGNMENT_OFFERED"


@pytest.mark.asyncio
async def test_offer_can_target_reporter_incident(factory):
    async with factory() as session:
        offer = await DispatchService(session).create_offer(
            reporter_incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="reporter-offer-1",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        assert offer.reporter_incident_id == 1
        assert offer.security_event_id is None


@pytest.mark.asyncio
async def test_reporter_decline_automatically_reassigns_and_audits_history(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-first-offer")
        await session.commit()
        assert first is not None and first.marshal_profile_id == 1

        declined = await DispatchService(session).respond(
            offer_id=first.id, user_id=1, accept=False, expected_version=1,
            actor_subject="marshal:1")
        next_offer = await session.scalar(select(Assignment).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED"))
        transitions = (await session.scalars(select(AssignmentEvent).where(
            AssignmentEvent.assignment_id == first.id).order_by(AssignmentEvent.id))).all()
        await session.commit()

        assert declined.status == "DECLINED"
        assert next_offer is not None and next_offer.marshal_profile_id == 2
        assert [row.new_status for row in transitions] == ["OFFERED", "DECLINED"]
        assert await session.scalar(select(func.count(NotificationOutbox.id)).where(
            NotificationOutbox.kind == "ASSIGNMENT_OFFERED",
            NotificationOutbox.destination == "marshal:2")) == 1


@pytest.mark.asyncio
async def test_reporter_offer_timeout_reassigns_and_duplicate_timeout_is_safe(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-timeout-first")
        first.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

        expired = await DispatchService(session).expire(offer_id=first.id,
            actor_subject="worker:timeout")
        next_offer = await session.scalar(select(Assignment).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED"))
        await session.commit()
        assert expired.status == "EXPIRED"
        assert next_offer is not None and next_offer.marshal_profile_id == 2

        with pytest.raises(ApplicationError) as error:
            await DispatchService(session).expire(offer_id=first.id,
                actor_subject="worker:timeout")
        assert error.value.code == "OFFER_CONFLICT"
        assert await session.scalar(select(func.count(Assignment.id)).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED")) == 1


@pytest.mark.asyncio
async def test_sos_dispatch_offers_three_nearest_then_advances_and_claims_once(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "SOS"
        incident.latitude, incident.longitude = 18.52, 73.85
        now = datetime.now(timezone.utc)
        longitudes = {1: 73.8501, 2: 73.8600, 3: 73.8502, 4: 73.8503, 5: 73.8504}
        for profile_id in range(1, 6):
            if profile_id > 2:
                session.add(User(id=profile_id, subject=f"marshal:{profile_id}",
                    email=f"marshal{profile_id}@example.test"))
                await session.flush()
                session.add_all([
                    MarshalProfile(id=profile_id, user_id=profile_id, property_id=1,
                        active=True, capacity=1, verification_status="APPROVED"),
                    PropertyMembership(user_id=profile_id, property_id=1, role="marshal", active=True),
                    MarshalAvailability(marshal_profile_id=profile_id, on_duty=True, available=True,
                        updated_at=now, latitude=18.52, longitude=longitudes[profile_id],
                        location_updated_at=now, location_accuracy_m=10),
                ])
            else:
                availability = await session.get(MarshalAvailability, profile_id)
                availability.latitude, availability.longitude = 18.52, longitudes[profile_id]
                availability.location_updated_at = now
                availability.location_accuracy_m = 10
        await session.flush()
        service = DispatchService(session)
        first = await service.dispatch_next_reporter(reporter_incident_id=1, property_id=1,
            expires_in_seconds=60, actor_subject="reporter:1", correlation_id="sos-batch-1")
        offers = (await session.scalars(select(Assignment).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED").order_by(Assignment.id))).all()
        assert first is not None and len(offers) == 3
        assert {offer.marshal_profile_id for offer in offers} == {1, 3, 4}
        for offer in offers:
            await service.respond(offer_id=offer.id, user_id=offer.marshal_profile_id,
                accept=False, expected_version=offer.version,
                actor_subject=f"marshal:{offer.marshal_profile_id}")
        next_offers = (await session.scalars(select(Assignment).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED").order_by(Assignment.id))).all()
        assert {offer.marshal_profile_id for offer in next_offers} == {2, 5}
        winner = next(offer for offer in next_offers if offer.marshal_profile_id == 5)
        await service.respond(offer_id=winner.id, user_id=5, accept=True,
            expected_version=winner.version, actor_subject="marshal:5")
        await session.flush()
        assert winner.status == "ACCEPTED"
        assert all(offer.status == "CANCELLED" for offer in next_offers if offer.id != winner.id)


@pytest.mark.asyncio
async def test_reporter_reassignment_exhaustion_escalates_without_loop(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-exhaust-first")
        await DispatchService(session).respond(offer_id=first.id, user_id=1,
            accept=False, expected_version=1, actor_subject="marshal:1")
        second = await session.scalar(select(Assignment).where(
            Assignment.reporter_incident_id == 1, Assignment.status == "OFFERED"))
        assert second is not None and second.marshal_profile_id == 2
        await DispatchService(session).respond(offer_id=second.id, user_id=2,
            accept=False, expected_version=1, actor_subject="marshal:2")
        escalation = await session.scalar(select(NotificationOutbox).where(
            NotificationOutbox.kind == "DISPATCH_ESCALATION_REQUIRED",
            NotificationOutbox.payload["reporter_incident_id"].as_integer() == 1))
        active = await session.scalar(select(Assignment.id).where(
            Assignment.reporter_incident_id == 1,
            Assignment.status.in_(["OFFERED", "ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW"])))
        await session.commit()
        assert escalation is not None
        assert active is None


@pytest.mark.asyncio
async def test_reporter_decline_escalates_when_other_responder_is_unavailable(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        second_availability = await session.get(MarshalAvailability, 2)
        second_availability.on_duty = False
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-no-eligible")
        await session.commit()

        await DispatchService(session).respond(offer_id=first.id, user_id=1,
            accept=False, expected_version=1, actor_subject="marshal:1")
        escalation = await session.scalar(select(NotificationOutbox).where(
            NotificationOutbox.kind == "DISPATCH_ESCALATION_REQUIRED",
            NotificationOutbox.payload["reporter_incident_id"].as_integer() == 1))
        assert escalation is not None


@pytest.mark.asyncio
async def test_reporter_timeout_worker_reassigns_once(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        offer = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-worker-timeout")
        offer.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

    assert await TimeoutEscalator(factory).run_once() == 1
    assert await TimeoutEscalator(factory).run_once() == 0
    async with factory() as session:
        active = (await session.scalars(select(Assignment).where(
            Assignment.reporter_incident_id == 1,
            Assignment.status.in_(["OFFERED", "ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW"])))).all()
        assert len(active) == 1 and active[0].marshal_profile_id == 2


@pytest.mark.asyncio
async def test_failed_reassignment_transaction_does_not_commit_decline(factory):
    async with factory() as session:
        incident = await session.get(ReporterIncident, 1)
        incident.incident_type = "THEFT"
        first = await DispatchService(session).dispatch_next_reporter(
            reporter_incident_id=1, property_id=1, expires_in_seconds=60,
            actor_subject="reporter:3", correlation_id="sos-rollback-first")
        first_id = first.id
        await session.commit()
        await session.execute(text("""CREATE TRIGGER reject_second_marshal_offer
            BEFORE INSERT ON notification_outbox WHEN NEW.destination = 'marshal:2'
            BEGIN SELECT RAISE(ABORT, 'simulated notification intent failure'); END"""))
        await session.commit()

        with pytest.raises(ApplicationError) as error:
            await DispatchService(session).respond(offer_id=first.id, user_id=1,
                accept=False, expected_version=1, actor_subject="marshal:1")
        assert error.value.code == "DISPATCH_CONFLICT"
        await session.rollback()
        persisted = await session.get(Assignment, first_id)
        active = await session.scalar(select(Assignment.id).where(
            Assignment.reporter_incident_id == 1,
            Assignment.status.in_(["OFFERED", "ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW"])))
        await session.commit()
        assert persisted.status == "OFFERED"
        assert active == first_id


@pytest.mark.asyncio
async def test_shared_fleet_requires_target_membership_and_certified_capability(factory):
    async with factory() as session:
        session.add(Property(id=2, slug="shared-property", name="Shared Property"))
        session.add(User(id=3, subject="owner:shared", email="owner@shared.example.test"))
        session.add_all([
            PropertyMembership(user_id=1, property_id=2, role="marshal"),
            PropertyMembership(user_id=3, property_id=2, role="owner"),
            ReporterIncident(id=2, reporter_user_id=3, property_id=2, incident_type="MEDICAL_EMERGENCY",
                address="2 Shared Street", latitude=18.52, longitude=73.85, status="RECEIVED",
                idempotency_key="shared-incident-2"),
        ])
        await session.commit()

        service = DispatchService(session)
        with pytest.raises(ApplicationError) as missing:
            await service.create_offer(reporter_incident_id=2, property_id=2, marshal_profile_id=1,
                expires_in_seconds=60, idempotency_key="shared-cap-key", actor_subject="dispatcher:2",
                required_capabilities={"MEDICAL"})
        assert missing.value.code == "MARSHAL_CAPABILITY_MISMATCH"

        session.add(MarshalPropertyCapability(marshal_profile_id=1, property_id=2,
            capability="MEDICAL", assigned_by="dispatcher:2"))
        await session.flush()
        eligible = await DispatchService(session).repository.eligible_marshals(
            2, datetime.now(timezone.utc) - timedelta(minutes=5), required_capabilities={"MEDICAL"})
        assert [profile.id for profile in eligible] == [1]

        offer = await service.create_offer(reporter_incident_id=2, property_id=2, marshal_profile_id=1,
            expires_in_seconds=60, idempotency_key="shared-cap-key", actor_subject="dispatcher:2",
            required_capabilities={"MEDICAL"})
        assert offer.property_id == 2
        assert offer.required_capabilities == ["MEDICAL"]
        await session.commit()


@pytest.mark.asyncio
async def test_fleet_ranking_skips_unavailable_and_prefers_fresh_travel_estimate(factory):
    async with factory() as session:
        now = datetime.now(timezone.utc)
        incident = await session.get(ReporterIncident, 1)
        incident.latitude, incident.longitude = 18.5204, 73.8567
        near = await session.get(MarshalAvailability, 1)
        far = await session.get(MarshalAvailability, 2)
        near.latitude, near.longitude = 18.5205, 73.8568
        near.location_updated_at = now
        near.location_speed_mps = 5
        far.latitude, far.longitude = 18.60, 73.90
        far.location_updated_at = now - timedelta(minutes=10)
        await session.commit()

        repository = DispatchService(session).repository
        eligible = await repository.eligible_marshals(1, now - timedelta(minutes=5),
            destination=(incident.latitude, incident.longitude))
        assert [profile.id for profile in eligible] == [1, 2]

        near.available = False
        await session.commit()
        eligible = await repository.eligible_marshals(1, datetime.now(timezone.utc) - timedelta(minutes=5),
            destination=(incident.latitude, incident.longitude))
        assert [profile.id for profile in eligible] == [2]


@pytest.mark.asyncio
async def test_offer_acceptance_rechecks_marshal_availability(factory):
    async with factory() as session:
        offer = await DispatchService(session).create_offer(incident_id=1, property_id=1,
            marshal_profile_id=1, expires_in_seconds=60, idempotency_key="unavailable-offer",
            actor_subject="dispatcher:1")
        await session.commit()
        availability = await session.get(MarshalAvailability, 1)
        availability.available = False
        await session.commit()

        with pytest.raises(ApplicationError) as unavailable:
            await DispatchService(session).respond(offer_id=offer.id, user_id=1, accept=True,
                expected_version=offer.version, actor_subject="marshal:1")
        assert unavailable.value.code == "MARSHAL_UNAVAILABLE"
        assert offer.status == "OFFERED"


@pytest.mark.asyncio
async def test_idempotency_and_one_active_offer(factory):
    async with factory() as session:
        service = DispatchService(session)
        first = await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-0001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        same = await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-0001",
            actor_subject="dispatcher:1",
        )
        assert same.id == first.id

        with pytest.raises(ApplicationError) as error:
            await service.create_offer(
                incident_id=1,
                property_id=1,
                marshal_profile_id=1,
                expires_in_seconds=60,
                idempotency_key="request-0002",
                actor_subject="dispatcher:1",
            )

        assert error.value.code == "ACTIVE_ASSIGNMENT_EXISTS"


@pytest.mark.asyncio
async def test_idempotency_key_reuse_for_different_incident_conflicts(factory):
    async with factory() as session:
        session.add(
            SecurityEvent(
                id=2,
                property_id=1,
                camera_id=1,
                event_type="INTRUSION",
                object_type="person",
                confidence=0.9,
                timestamp=datetime.now(timezone.utc),
                severity="HIGH",
                status="OPEN",
                event_metadata={},
            )
        )
        await session.commit()

        service = DispatchService(session)
        await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-same-key",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        with pytest.raises(ApplicationError) as error:
            await service.create_offer(
                incident_id=2,
                property_id=1,
                marshal_profile_id=1,
                expires_in_seconds=60,
                idempotency_key="request-same-key",
                actor_subject="dispatcher:1",
            )
        assert error.value.code == "IDEMPOTENCY_CONFLICT"

        with pytest.raises(ApplicationError) as error:
            await service.create_offer(
                incident_id=1,
                property_id=1,
                marshal_profile_id=1,
                expires_in_seconds=90,
                idempotency_key="request-same-key",
                actor_subject="dispatcher:1",
            )
        assert error.value.code == "IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_compare_and_swap_accept_and_capacity(factory):
    async with factory() as session:
        service = DispatchService(session)
        offer = await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-0001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        accepted = await service.respond(
            offer_id=offer.id,
            user_id=1,
            accept=True,
            expected_version=1,
            actor_subject="marshal:1",
        )
        await session.commit()

        assert (accepted.status, accepted.version) == ("ACCEPTED", 2)

        with pytest.raises(ApplicationError) as error:
            await service.respond(
                offer_id=offer.id,
                user_id=1,
                accept=True,
                expected_version=1,
                actor_subject="marshal:1",
            )
        assert error.value.code == "OFFER_CONFLICT"


@pytest.mark.asyncio
async def test_marshal_progress_and_completion_resolve_incident(factory):
    async with factory() as session:
        service = DispatchService(session)
        offer = await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="progress-0001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        await service.respond(
            offer_id=offer.id,
            user_id=1,
            accept=True,
            expected_version=1,
            actor_subject="marshal:1",
        )
        await service.marshal_progress(
            offer_id=offer.id,
            user_id=1,
            status="EN_ROUTE",
            expected_version=2,
            actor_subject="marshal:1",
        )
        await service.marshal_progress(
            offer_id=offer.id,
            user_id=1,
            status="ON_SCENE",
            expected_version=3,
            actor_subject="marshal:1",
        )
        completed = await complete_investigation(service, offer.id, 4)
        await session.commit()

        incident = await session.get(SecurityEvent, 1)
        history = list(
            (
                await session.scalars(
                    select(AssignmentEvent)
                    .where(AssignmentEvent.assignment_id == offer.id)
                    .order_by(AssignmentEvent.id)
                )
            ).all()
        )

        assert completed.status == "COMPLETED"
        assert incident.status == "RESOLVED"
        assert [event.new_status for event in history] == [
            "OFFERED",
            "ACCEPTED",
            "EN_ROUTE",
            "ON_SCENE",
            "INVESTIGATING",
            "PENDING_REVIEW",
            "COMPLETED",
        ]


@pytest.mark.asyncio
async def test_marshal_progress_rejects_wrong_user_and_transition(factory):
    async with factory() as session:
        service = DispatchService(session)
        offer = await service.create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="progress-0002",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        await service.respond(
            offer_id=offer.id,
            user_id=1,
            accept=True,
            expected_version=1,
            actor_subject="marshal:1",
        )

        with pytest.raises(ApplicationError) as error:
            await service.marshal_progress(
                offer_id=offer.id,
                user_id=999,
                status="EN_ROUTE",
                expected_version=2,
                actor_subject="marshal:999",
            )
        assert error.value.code == "NOT_FOUND"

        with pytest.raises(ApplicationError) as error:
            await service.marshal_progress(
                offer_id=offer.id,
                user_id=1,
                status="ON_SCENE",
                expected_version=2,
                actor_subject="marshal:1",
            )
        assert error.value.code == "OFFER_CONFLICT"


@pytest.mark.asyncio
async def test_dispatch_next_selects_least_loaded_and_reassigns_after_decline(factory):
    async with factory() as session:
        offer = await DispatchService(session).dispatch_next(
            incident_id=1,
            property_id=1,
            expires_in_seconds=60,
            actor_subject="dispatcher:1",
            correlation_id="dispatch-run-1",
        )
        await session.commit()

        assert offer is not None
        assert offer.marshal_profile_id == 1

        service = DispatchService(session)
        declined = await service.respond(
            offer_id=offer.id,
            user_id=1,
            accept=False,
            expected_version=1,
            actor_subject="marshal:1",
        )
        reassigned = await session.scalar(
            select(Assignment).where(
                Assignment.security_event_id == 1,
                Assignment.status == "OFFERED",
            )
        )
        await session.commit()

        assert declined.status == "DECLINED"
        assert reassigned is not None
        assert reassigned.marshal_profile_id == 2


@pytest.mark.asyncio
async def test_no_eligible_marshal_escalates_incident_and_queues_operator_intent(
    factory,
):
    async with factory() as session:
        for profile_id in (1, 2):
            availability = await session.get(MarshalAvailability, profile_id)
            availability.on_duty = False
        await session.commit()

        outcome = await DispatchService(session).dispatch_next(
            incident_id=1,
            property_id=1,
            expires_in_seconds=60,
            actor_subject="dispatcher:1",
            correlation_id="dispatch-no-marshal",
        )
        await session.commit()

        incident = await session.get(SecurityEvent, 1)
        intent = await session.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.kind == "DISPATCH_NO_ELIGIBLE_MARSHAL"
            )
        )

        assert outcome is None
        assert incident.status == "ESCALATED"
        assert intent is not None


@pytest.mark.asyncio
async def test_timeout_creates_history_and_escalation(factory):
    async with factory() as session:
        offer = Assignment(
            security_event_id=1,
            property_id=1,
            marshal_profile_id=1,
            status="OFFERED",
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            idempotency_key="request-expired",
        )
        session.add(offer)
        await session.commit()

        expired = await DispatchService(session).expire(
            offer_id=offer.id,
            actor_subject="worker:timeout",
        )
        await session.commit()

        assert expired.status == "EXPIRED"
        next_offer = await session.scalar(
            select(Assignment).where(
                Assignment.security_event_id == 1,
                Assignment.status == "OFFERED",
            )
        )
        assert next_offer is not None
        assert next_offer.marshal_profile_id == 2


@pytest.mark.asyncio
async def test_timeout_worker_recovers_expired_offer_from_database(factory):
    async with factory() as session:
        session.add(
            Assignment(
                security_event_id=1,
                property_id=1,
                marshal_profile_id=1,
                status="OFFERED",
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=2),
                idempotency_key="restart-expired-1",
            )
        )
        await session.commit()

    worker = TimeoutEscalator(factory)
    assert await worker.run_once() == 1
    assert await TimeoutEscalator(factory).run_once() == 0

    async with factory() as session:
        expired = await session.scalar(
            select(Assignment).where(
                Assignment.idempotency_key == "restart-expired-1"
            )
        )
        next_offer = await session.scalar(
            select(Assignment).where(
                Assignment.security_event_id == 1,
                Assignment.status == "OFFERED",
            )
        )

        assert expired.status == "EXPIRED"
        assert next_offer is not None
        assert next_offer.marshal_profile_id == 2


@pytest.mark.asyncio
async def test_outbox_claim_and_attempt_receipt(factory):
    async with factory() as session:
        await DispatchService(session).create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="request-0001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

        repository = OutboxRepository(session)
        claimed = await repository.claim_batch(
            "worker-1",
            datetime.now(timezone.utc),
        )
        assert len(claimed) == 1
        assert claimed[0].status == "PROCESSING"

        await repository.record_attempt(
            claimed[0].id,
            provider="test",
            result="DELIVERED",
            provider_reference="provider-1",
            now=datetime.now(timezone.utc),
        )
        await session.commit()

        receipt = await session.scalar(select(NotificationAttempt))
        assert receipt
        assert receipt.attempt_number == 1


class FailingProvider:
    name = "test-failure"

    async def deliver(self, destination, event_type, payload, idempotency_key):
        return DeliveryResult(
            delivered=False,
            error="temporary failure",
        )


@pytest.mark.asyncio
async def test_notification_failure_retries_then_exhausts(factory):
    worker = NotificationDispatcher(
        factory,
        FailingProvider(),
        worker_id="test-worker",
    )

    async with factory() as session:
        await DispatchService(session).create_offer(
            incident_id=1,
            property_id=1,
            marshal_profile_id=1,
            expires_in_seconds=60,
            idempotency_key="retry-00001",
            actor_subject="dispatcher:1",
        )
        await session.commit()

    for _attempt in range(5):
        async with factory() as session:
            outbox = await session.scalar(
                select(NotificationOutbox).order_by(NotificationOutbox.id)
            )
            outbox.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await session.commit()

        await worker.run_once()

    async with factory() as session:
        outbox = await session.scalar(
            select(NotificationOutbox).order_by(NotificationOutbox.id)
        )
        assert outbox.status == "EXHAUSTED"
        assert await session.scalar(
            select(func.count(NotificationAttempt.id))
        ) == 5


@pytest.mark.asyncio
async def test_detection_to_resolution_drill_with_fake_notification_provider(
    factory,
):
    zone = Zone(
        id="restricted",
        name="Restricted",
        camera_id="1",
        polygon=[
            Point(x=400, y=200),
            Point(x=800, y=200),
            Point(x=800, y=600),
            Point(x=400, y=600),
        ],
    )
    local_engine = LocalSecurityEngine(
        SecurityEngine(SecurityConfig(zones=[zone]))
    )
    decision = await local_engine.evaluate(
        SecurityContext(
            camera_id=1,
            object_type="person",
            confidence=0.95,
            timestamp=datetime.now(timezone.utc),
            track_id="track-event-1",
            bounding_box={"x": 0.35, "y": 0.2, "width": 0.3, "height": 0.6},
            frame_width=1280,
            frame_height=720,
            evidence_refs=["frigate:event-1:snapshot"],
        )
    )
    assert decision.event_type == "ZONE_ENTRY"

    class PilotDecisionAdapter:
        async def evaluate(self, _context):
            return decision

    async with factory() as session:
        processor = EventProcessor(
            session,
            CameraRepository(session),
            EventRepository(session),
            security_engine=PilotDecisionAdapter(),
        )
        processed = await processor.process(
            IngestDetection(
                source="frigate",
                source_event_id="event-1",
                camera="camera",
                object_type="person",
                confidence=0.95,
                timestamp=datetime.now(timezone.utc),
                metadata={
                    "lifecycle": "new",
                    "has_snapshot": True,
                },
            )
        )
        incident = processed.event
        assert incident.status == "OPEN"
        assert incident.zone == "restricted"
        assert incident.event_metadata["security_decision"]["metadata"][
            "evidence_refs"
        ] == ["frigate:event-1:snapshot"]

        service = DispatchService(session)
        offer = await service.dispatch_next(
            incident_id=incident.id,
            property_id=1,
            expires_in_seconds=60,
            actor_subject="dispatcher:1",
            correlation_id="pilot-drill-01",
        )
        assert offer is not None

        await service.respond(
            offer_id=offer.id,
            user_id=1,
            accept=True,
            expected_version=1,
            actor_subject="marshal:1",
        )
        await service.marshal_progress(
            offer_id=offer.id,
            user_id=1,
            status="EN_ROUTE",
            expected_version=2,
            actor_subject="marshal:1",
        )
        await service.marshal_progress(
            offer_id=offer.id,
            user_id=1,
            status="ON_SCENE",
            expected_version=3,
            actor_subject="marshal:1",
        )
        await complete_investigation(service, offer.id, 4)
        await session.commit()

    fake_provider = RecordingFakeProvider()
    await NotificationDispatcher(
        factory,
        fake_provider,
        worker_id="pilot-drill",
    ).run_once()

    async with factory() as session:
        resolved = await session.get(SecurityEvent, incident.id)
        history = list(
            (
                await session.scalars(
                    select(AssignmentEvent)
                    .where(AssignmentEvent.assignment_id == offer.id)
                    .order_by(AssignmentEvent.id)
                )
            ).all()
        )
        attempts = list(
            (await session.scalars(select(NotificationAttempt))).all()
        )

        assert resolved.status == "RESOLVED"
        assert [row.new_status for row in history] == [
            "OFFERED",
            "ACCEPTED",
            "EN_ROUTE",
            "ON_SCENE",
            "INVESTIGATING",
            "PENDING_REVIEW",
            "COMPLETED",
        ]
        assert attempts
        assert all(row.status == "DELIVERED" for row in attempts)
        assert len(fake_provider.records) == len(attempts)
