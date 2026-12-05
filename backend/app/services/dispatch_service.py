"""Property-authorized, race-safe assignment orchestration."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApplicationError
from app.core.config import get_settings
from app.models import (
    Assignment,
    AuditRecord,
    MarshalAvailability,
    MarshalPropertyCapability,
    MarshalProfile,
    NotificationOutbox,
    PropertyMembership,
    Property,
    ReporterIncident,
    SecurityEvent,
    User,
)
from app.repositories.dispatch import DispatchRepository
from app.services.location import distance_metres

ACTIVE_ASSIGNMENT_STATUSES = ("ACCEPTED", "EN_ROUTE", "ON_SCENE", "INVESTIGATING", "PENDING_REVIEW")
ALL_ACTIVE_ASSIGNMENT_STATUSES = ("OFFERED", *ACTIVE_ASSIGNMENT_STATUSES)


class DispatchService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = DispatchRepository(session)

    @staticmethod
    def _same_source(offer):
        return (Assignment.security_event_id == offer.security_event_id if offer.security_event_id is not None
                else Assignment.reporter_incident_id == offer.reporter_incident_id)

    async def _lock_offer_source(self, offer_id):
        snapshot = await self.session.get(Assignment, offer_id)
        if snapshot is None:
            raise ApplicationError('NOT_FOUND', 'Assignment offer not found.', 404)
        model, source_id = (SecurityEvent, snapshot.security_event_id) if snapshot.security_event_id is not None else (ReporterIncident, snapshot.reporter_incident_id)
        await self.session.scalar(select(model).where(model.id == source_id).with_for_update())

    async def _other_pending(self, offer):
        now = datetime.now(timezone.utc)
        return await self.session.scalar(select(Assignment.id).where(self._same_source(offer),
            Assignment.id != offer.id, self._capacity_filter(now)).limit(1)) is not None

    @staticmethod
    def _same_offer(
        existing: Assignment,
        *,
        property_id: int,
        incident_id: int | None,
        reporter_incident_id: int | None,
        marshal_profile_id: int,
        expires_in_seconds: int,
        required_capabilities: set[str] | None = None,
    ) -> Assignment:
        offered_at = existing.offered_at
        expires_at = existing.expires_at

        if offered_at.tzinfo is None and expires_at.tzinfo is not None:
            offered_at = offered_at.replace(tzinfo=expires_at.tzinfo)
        elif expires_at.tzinfo is None and offered_at.tzinfo is not None:
            expires_at = expires_at.replace(tzinfo=offered_at.tzinfo)

        duration_matches = (
            abs((expires_at - offered_at).total_seconds() - expires_in_seconds) <= 1
        )
        request_matches = (
            existing.property_id,
            existing.security_event_id,
            existing.reporter_incident_id,
            existing.marshal_profile_id,
        ) == (
            property_id,
            incident_id,
            reporter_incident_id,
            marshal_profile_id,
        )
        if sorted(existing.required_capabilities or []) != sorted(required_capabilities or []):
            raise ApplicationError("IDEMPOTENCY_CONFLICT", "Idempotency key belongs to a request with different capability requirements.", 409)

        if not duration_matches or not request_matches:
            raise ApplicationError(
                "IDEMPOTENCY_CONFLICT",
                "Idempotency key belongs to another request.",
                409,
            )

        return existing

    @staticmethod
    def _capacity_filter(now: datetime):
        """Count active assignments and offers whose deadlines have not elapsed."""
        return or_(
            Assignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES),
            and_(
                Assignment.status == "OFFERED",
                Assignment.expires_at > now,
            ),
        )

    async def _queue_reporter_escalation(
        self,
        offer: Assignment,
        *,
        reason: str,
    ) -> None:
        """Notify dispatchers when a reporter-incident offer needs reassignment."""
        dedupe_key = f"assignment:{offer.id}:escalation:{offer.version}"
        existing = await self.session.scalar(
            select(NotificationOutbox.id).where(
                NotificationOutbox.dedupe_key == dedupe_key
            )
        )
        if existing is not None:
            return

        self.session.add(
            NotificationOutbox(
                property_id=offer.property_id,
                security_event_id=offer.security_event_id,
                kind="DISPATCH_ESCALATION_REQUIRED",
                destination=f"property:{offer.property_id}:dispatchers",
                payload={
                    "assignment_id": offer.id,
                    "incident_id": offer.security_event_id,
                    "reporter_incident_id": offer.reporter_incident_id,
                    "reason": reason,
                },
                dedupe_key=dedupe_key,
                status="PENDING",
            )
        )
        await self.session.flush()

    async def create_offer(
        self,
        *,
        incident_id: int | None = None,
        reporter_incident_id: int | None = None,
        property_id: int,
        marshal_profile_id: int,
        expires_in_seconds: int,
        idempotency_key: str,
        actor_subject: str,
        broadcast: bool = False,
        team_key: str | None = None,
        required_capabilities: set[str] | None = None,
    ) -> Assignment:
        if (incident_id is None) == (reporter_incident_id is None):
            raise ApplicationError(
                "INVALID_INCIDENT_SOURCE",
                "Exactly one incident source is required.",
                422,
            )

        existing = await self.repository.find_by_idempotency_key(idempotency_key)
        if existing is not None:
            return self._same_offer(
                existing,
                property_id=property_id,
                incident_id=incident_id,
                reporter_incident_id=reporter_incident_id,
                marshal_profile_id=marshal_profile_id,
                expires_in_seconds=expires_in_seconds,
                required_capabilities=required_capabilities,
            )

        if incident_id is not None:
            incident = await self.session.scalar(
                select(SecurityEvent)
                .where(
                    SecurityEvent.id == incident_id,
                    SecurityEvent.property_id == property_id,
                )
                .with_for_update()
            )
            allowed_statuses = {
                "OPEN",
                "ACKNOWLEDGED",
                "DISPATCHING",
                "ESCALATED",
            }
            error_code = "INCIDENT_NOT_DISPATCHABLE"
            error_message = "Incident is not in a dispatchable state."
        else:
            incident = await self.session.scalar(
                select(ReporterIncident)
                .where(
                    ReporterIncident.id == reporter_incident_id,
                    ReporterIncident.property_id == property_id,
                )
                .with_for_update()
            )
            allowed_statuses = {"OPEN", "ACKNOWLEDGED", "RECEIVED"}
            error_code = "INCIDENT_CLOSED"
            error_message = "Only open or acknowledged incidents can be dispatched."

        if incident is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Incident not found for this property.",
                404,
            )

        if incident.status not in allowed_statuses:
            raise ApplicationError(error_code, error_message, 409)

        # Recheck after locking the incident, so concurrent requests cannot
        # both proceed based only on the initial idempotency lookup.
        existing = await self.repository.find_by_idempotency_key(idempotency_key)
        if existing is not None:
            return self._same_offer(
                existing,
                property_id=property_id,
                incident_id=incident_id,
                reporter_incident_id=reporter_incident_id,
                marshal_profile_id=marshal_profile_id,
                expires_in_seconds=expires_in_seconds,
                required_capabilities=required_capabilities,
            )

        if incident_id is not None:
            source_filter = Assignment.security_event_id == incident_id
        else:
            source_filter = (
                Assignment.reporter_incident_id == reporter_incident_id
            )

        active_statuses = ACTIVE_ASSIGNMENT_STATUSES if broadcast else ALL_ACTIVE_ASSIGNMENT_STATUSES
        active_offer = await self.session.scalar(
            select(Assignment)
            .where(
                source_filter,
                Assignment.status.in_(active_statuses),
            )
            .with_for_update()
        )
        if active_offer is not None and team_key is None:
            raise ApplicationError(
                "ACTIVE_ASSIGNMENT_EXISTS",
                "This incident already has an active assignment.",
                409,
            )
        if active_offer is not None and team_key is not None:
            active_team_keys = set((await self.session.scalars(
                select(Assignment.team_key).where(
                    source_filter,
                    Assignment.status.in_(active_statuses),
                )
            )).all())
            if active_team_keys != {team_key}:
                raise ApplicationError(
                    "ACTIVE_ASSIGNMENT_EXISTS",
                    "This incident already has a different active response team.",
                    409,
                )

        eligibility_result = await self.session.execute(
            select(MarshalProfile, MarshalAvailability)
            .join(
                MarshalAvailability,
                MarshalAvailability.marshal_profile_id == MarshalProfile.id,
            )
            .join(User, User.id == MarshalProfile.user_id)
            .join(
                PropertyMembership,
                and_(
                    PropertyMembership.user_id == MarshalProfile.user_id,
                    PropertyMembership.property_id == property_id,
                ),
            )
            .where(
                MarshalProfile.id == marshal_profile_id,
                MarshalProfile.active.is_(True),
                (MarshalProfile.verification_status == 'APPROVED') if get_settings().marshal_onboarding_required else True,
                User.active.is_(True),
                PropertyMembership.active.is_(True),
                PropertyMembership.role == "marshal",
                Property.id == property_id,
                Property.active.is_(True),
            )
            .join(Property, Property.id == PropertyMembership.property_id)
            .with_for_update()
        )
        eligibility = eligibility_result.first()
        now = datetime.now(timezone.utc)

        if eligibility is None:
            raise ApplicationError(
                "MARSHAL_UNAVAILABLE",
                "Marshal is not eligible for this property.",
                409,
            )

        required = set(required_capabilities or ())
        if required:
            available_capabilities = set((await self.session.scalars(select(MarshalPropertyCapability.capability).where(
                MarshalPropertyCapability.marshal_profile_id == marshal_profile_id,
                MarshalPropertyCapability.property_id == property_id,
                MarshalPropertyCapability.capability.in_(required),
            ))).all())
            if not required.issubset(available_capabilities):
                raise ApplicationError("MARSHAL_CAPABILITY_MISMATCH", "Marshal lacks a required property-certified capability.", 409)

        profile, availability = eligibility
        updated_at = availability.updated_at
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)

        if (
            not availability.on_duty
            or not availability.available
            or updated_at < now - timedelta(minutes=5)
        ):
            raise ApplicationError(
                "MARSHAL_UNAVAILABLE",
                "Marshal availability is absent or stale.",
                409,
            )

        active_assignment_count = await self.session.scalar(
            select(func.count(Assignment.id)).where(
                Assignment.marshal_profile_id == profile.id,
                self._capacity_filter(now),
            )
        )
        if (active_assignment_count or 0) >= profile.capacity:
            raise ApplicationError(
                "MARSHAL_AT_CAPACITY",
                "Marshal has reached assignment capacity.",
                409,
            )

        offer = Assignment(
            property_id=property_id,
            security_event_id=incident_id,
            reporter_incident_id=reporter_incident_id,
            marshal_profile_id=marshal_profile_id,
            team_key=team_key,
            required_capabilities=sorted(required_capabilities or []),
            status="OFFERED",
            offered_at=now,
            expires_at=now + timedelta(seconds=expires_in_seconds),
            idempotency_key=idempotency_key,
        )

        try:
            async with self.session.begin_nested():
                created = await self.repository.add_offer(
                    offer,
                    actor_subject=actor_subject,
                    correlation_id=idempotency_key,
                )
                if incident_id is not None:
                    await self.repository.set_incident_status(
                        incident,
                        status="DISPATCHING",
                        actor_subject=actor_subject,
                        reason="Marshal offer created",
                        correlation_id=idempotency_key,
                    )
            return created

        except IntegrityError:
            existing = await self.repository.find_by_idempotency_key(
                idempotency_key
            )
            if existing is not None:
                return self._same_offer(
                    existing,
                    property_id=property_id,
                    incident_id=incident_id,
                    reporter_incident_id=reporter_incident_id,
                    marshal_profile_id=marshal_profile_id,
                    expires_in_seconds=expires_in_seconds,
                    required_capabilities=required_capabilities,
                )

            active_id = await self.session.scalar(
                select(Assignment.id)
                .where(
                    source_filter,
                    Assignment.status.in_(
                        ALL_ACTIVE_ASSIGNMENT_STATUSES
                    ),
                )
                .limit(1)
            )
            if active_id is not None:
                raise ApplicationError(
                    "ACTIVE_ASSIGNMENT_EXISTS",
                    "This incident already has an active assignment.",
                    409,
                )

            raise ApplicationError(
                "DISPATCH_CONFLICT",
                "Another assignment changed this incident. Reload before retrying.",
                409,
            ) from None

    async def respond(
        self,
        *,
        offer_id: int,
        user_id: int,
        accept: bool,
        expected_version: int,
        actor_subject: str,
    ) -> Assignment:
        await self._lock_offer_source(offer_id)
        offer = await self.repository.lock_offer(offer_id)
        if offer is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        profile = await self.session.scalar(
            select(MarshalProfile)
            .where(MarshalProfile.id == offer.marshal_profile_id)
            .with_for_update()
        )
        if profile is None or profile.user_id != user_id:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        membership = await self.session.scalar(select(PropertyMembership.id).join(
            Property, Property.id == PropertyMembership.property_id).where(
                PropertyMembership.user_id == user_id,
                PropertyMembership.property_id == offer.property_id,
                PropertyMembership.active.is_(True), PropertyMembership.role == "marshal",
                Property.active.is_(True)))
        if membership is None:
            raise ApplicationError("MARSHAL_UNAVAILABLE", "Marshal is no longer authorized for this property.", 409)

        now = datetime.now(timezone.utc)
        expires_at = offer.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if offer.status != "OFFERED" or offer.version != expected_version:
            raise ApplicationError(
                "OFFER_CONFLICT",
                "The offer has already changed.",
                409,
            )
        if expires_at <= now:
            raise ApplicationError(
                "OFFER_EXPIRED",
                "The assignment offer has expired.",
                409,
            )

        if accept:
            if get_settings().marshal_onboarding_required and profile.verification_status != 'APPROVED':
                raise ApplicationError('ONBOARDING_REQUIRED', 'Complete marshal onboarding and administrator review first.', 403)
            if not profile.active:
                raise ApplicationError(
                    "MARSHAL_UNAVAILABLE",
                    "Marshal profile is disabled.",
                    409,
                )

            availability = await self.session.get(MarshalAvailability, profile.id, with_for_update=True)
            updated_at = availability.updated_at if availability else None
            if updated_at is not None and updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            if (not availability or not availability.on_duty or not availability.available
                    or updated_at is None or updated_at < now - timedelta(minutes=5)):
                raise ApplicationError("MARSHAL_UNAVAILABLE", "Marshal is no longer available; the offer can expire and be reassigned.", 409)
            required = set(offer.required_capabilities or [])
            if required:
                capabilities = set((await self.session.scalars(select(MarshalPropertyCapability.capability).where(
                    MarshalPropertyCapability.marshal_profile_id == profile.id,
                    MarshalPropertyCapability.property_id == offer.property_id,
                    MarshalPropertyCapability.capability.in_(required)))).all())
                if not required.issubset(capabilities):
                    raise ApplicationError("MARSHAL_CAPABILITY_MISMATCH", "A required property-certified capability is no longer active.", 409)

            other_active_count = await self.session.scalar(
                select(func.count(Assignment.id)).where(
                    Assignment.marshal_profile_id == profile.id,
                    Assignment.id != offer.id,
                    self._capacity_filter(now),
                )
            )
            if (other_active_count or 0) >= profile.capacity:
                raise ApplicationError(
                    "MARSHAL_AT_CAPACITY",
                    "Marshal has reached assignment capacity.",
                    409,
                )

        if accept and offer.team_key is None:
            siblings = (await self.session.scalars(select(Assignment).where(
                self._same_source(offer), Assignment.id != offer.id,
                Assignment.status.in_(ALL_ACTIVE_ASSIGNMENT_STATUSES)
            ).order_by(Assignment.id).with_for_update())).all()
            if any(item.status != 'OFFERED' for item in siblings):
                raise ApplicationError('OFFER_CONFLICT', 'Another marshal has already accepted this incident.', 409)
            for sibling in siblings:
                await self.repository.transition(sibling, status='CANCELLED', now=now,
                    actor_subject='system:first-accept', correlation_id=f'winner:{offer.id}:{sibling.id}',
                    reason='Another marshal accepted the incident')

        transitioned = await self.repository.transition(
            offer,
            status="ACCEPTED" if accept else "DECLINED",
            now=now,
            actor_subject=actor_subject,
            correlation_id=f"response:{offer.id}:{expected_version}",
        )

        if not accept and not await self._other_pending(offer):
            if offer.security_event_id is not None:
                await self.dispatch_next(
                    incident_id=offer.security_event_id,
                    property_id=offer.property_id,
                    expires_in_seconds=300,
                    actor_subject="system:reassignment",
                    correlation_id=f"declined:{offer.id}:{offer.version}",
                )
            else:
                # Reporter-created incidents (including SOS) follow the same
                # bounded, source-locked selector used by initial dispatch.
                # The decline is already recorded in assignment history, so
                # eligible_marshals excludes this responder on the next pass.
                await self.dispatch_next_reporter(
                    reporter_incident_id=offer.reporter_incident_id,
                    property_id=offer.property_id,
                    expires_in_seconds=300,
                    actor_subject="system:reassignment",
                    correlation_id=f"declined:{offer.id}:{offer.version}",
                    required_capabilities=set(offer.required_capabilities or []),
                )

        return transitioned

    async def expire(
        self,
        *,
        offer_id: int,
        actor_subject: str,
    ) -> Assignment:
        await self._lock_offer_source(offer_id)
        offer = await self.repository.lock_offer(offer_id)
        if offer is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        now = datetime.now(timezone.utc)
        expires_at = offer.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if offer.status != "OFFERED":
            raise ApplicationError(
                "OFFER_CONFLICT",
                "The offer has already changed.",
                409,
            )
        if expires_at > now:
            raise ApplicationError(
                "OFFER_NOT_EXPIRED",
                "The offer deadline has not elapsed.",
                409,
            )

        result = await self.repository.transition(
            offer,
            status="EXPIRED",
            now=now,
            actor_subject=actor_subject,
            correlation_id=f"timeout:{offer.id}:{offer.version}",
            reason="deadline elapsed",
        )

        if await self._other_pending(offer):
            return result
        if offer.security_event_id is not None:
            await self.dispatch_next(
                incident_id=offer.security_event_id,
                property_id=offer.property_id,
                expires_in_seconds=300,
                actor_subject="system:reassignment",
                correlation_id=f"expired:{offer.id}:{offer.version}",
            )
        else:
            # TimeoutEscalator and the explicit expiry API share this path.
            # Locking the incident and checking active assignments makes a
            # repeated timeout pass idempotent; prior expired responders are
            # excluded and exhaustion queues a dispatcher escalation.
            await self.dispatch_next_reporter(
                reporter_incident_id=offer.reporter_incident_id,
                property_id=offer.property_id,
                expires_in_seconds=300,
                actor_subject="system:reassignment",
                correlation_id=f"expired:{offer.id}:{offer.version}",
                required_capabilities=set(offer.required_capabilities or []),
            )

        return result

    async def dispatch_next(
        self,
        *,
        incident_id: int,
        property_id: int,
        expires_in_seconds: int,
        actor_subject: str,
        correlation_id: str,
        required_capabilities: set[str] | None = None,
        require_verified_location: bool = False,
        request_key: str | None = None,
    ) -> Assignment | None:
        """Rank eligible marshals and audit escalation after three offers."""
        incident = await self.session.scalar(
            select(SecurityEvent)
            .where(
                SecurityEvent.id == incident_id,
                SecurityEvent.property_id == property_id,
            )
            .with_for_update()
        )
        if incident is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Incident not found for this property.",
                404,
            )
        replay_key = f"camera-dispatch:{incident_id}:{request_key}" if request_key else None
        if replay_key:
            previous = await self.repository.find_by_idempotency_key(replay_key)
            if previous is not None:
                return self._same_offer(
                    previous, property_id=property_id, incident_id=incident_id, reporter_incident_id=None,
                    marshal_profile_id=previous.marshal_profile_id, expires_in_seconds=expires_in_seconds,
                    required_capabilities=required_capabilities,
                )
        if incident.status not in {
            "OPEN",
            "ACKNOWLEDGED",
            "DISPATCHING",
            "ESCALATED",
        }:
            raise ApplicationError(
                "INCIDENT_NOT_DISPATCHABLE",
                "Incident is not in a dispatchable state.",
                409,
            )

        active = await self.session.scalar(
            select(Assignment).where(
                Assignment.security_event_id == incident_id,
                Assignment.status.in_(
                    ALL_ACTIVE_ASSIGNMENT_STATUSES
                ),
            )
        )
        if active is not None:
            return active

        if require_verified_location and incident.status not in {"ACKNOWLEDGED", "ESCALATED", "DISPATCHING"}:
            raise ApplicationError("ACKNOWLEDGEMENT_REQUIRED", "Review and acknowledge the camera incident before ranked dispatch.", 409)

        attempt_count = await self.repository.assignment_attempt_count(incident_id)
        max_attempts = 3
        excluded_profile_ids = (
            await self.repository.prior_attempt_profile_ids(incident_id)
        )
        destination = None
        shop = await self.session.get(Property, property_id)
        if shop and shop.latitude is not None and shop.longitude is not None:
            destination = (shop.latitude, shop.longitude)
        if require_verified_location and destination is None:
            raise ApplicationError("DESTINATION_REQUIRED", "Save the property location before ranked dispatch.", 409)
        priority = "HIGH" if incident.severity in {"HIGH", "CRITICAL"} else "NORMAL"

        eligible = await self.repository.eligible_marshals(
            property_id,
            datetime.now(timezone.utc) - timedelta(minutes=5),
            excluded_profile_ids,
            destination,
            required_capabilities,
            priority,
            require_fresh_location=require_verified_location,
        )
        if not eligible or attempt_count >= max_attempts:
            reason = "No eligible marshal is currently available"
            if attempt_count >= max_attempts:
                reason = "Maximum marshal offer attempts reached"

            await self.repository.add_no_marshal_escalation(
                incident,
                actor_subject=actor_subject,
                reason=reason,
                correlation_id=correlation_id,
            )
            return None

        marshal = eligible[0]
        idempotency_key = replay_key or (
            f"dispatch:{incident_id}:attempt:{attempt_count + 1}:"
            f"marshal:{marshal.id}"
        )
        return await self.create_offer(
            incident_id=incident_id,
            property_id=property_id,
            marshal_profile_id=marshal.id,
            expires_in_seconds=expires_in_seconds,
            idempotency_key=idempotency_key,
            actor_subject=actor_subject,
            required_capabilities=required_capabilities,
        )

    async def dispatch_next_reporter(
        self,
        *,
        reporter_incident_id: int,
        property_id: int,
        expires_in_seconds: int,
        actor_subject: str,
        correlation_id: str,
        required_capabilities: set[str] | None = None,
    ) -> Assignment | None:
        """Offer a reporter incident to the nearest fresh, available marshal."""
        incident = await self.session.scalar(select(ReporterIncident).where(
            ReporterIncident.id == reporter_incident_id,
            ReporterIncident.property_id == property_id,
        ).with_for_update())
        if incident is None:
            raise ApplicationError("NOT_FOUND", "Incident not found for this property.", 404)
        if incident.status not in {"OPEN", "ACKNOWLEDGED", "RECEIVED"}:
            raise ApplicationError("INCIDENT_NOT_DISPATCHABLE", "Incident is not available for dispatch.", 409)
        active = await self.session.scalar(select(Assignment).where(
            Assignment.reporter_incident_id == reporter_incident_id,
            Assignment.status.in_(ALL_ACTIVE_ASSIGNMENT_STATUSES),
        ).order_by(Assignment.id).with_for_update())
        if active is not None:
            return active

        attempts = await self.repository.assignment_attempt_count(reporter_incident_id=reporter_incident_id)
        priority = "EMERGENCY" if incident.incident_type == "SOS" else "NORMAL"
        eligible = await self.repository.eligible_marshals(
            property_id,
            datetime.now(timezone.utc) - timedelta(minutes=5),
            await self.repository.prior_attempt_profile_ids(reporter_incident_id=reporter_incident_id),
            (incident.latitude, incident.longitude)
            if incident.latitude is not None and incident.longitude is not None
            else None,
            required_capabilities,
            priority,
        )
        if incident.incident_type == "SOS" and incident.latitude is not None and incident.longitude is not None:
            now = datetime.now(timezone.utc)
            located = []
            for profile in eligible:
                location = await self.session.get(MarshalAvailability, profile.id)
                recorded = location.location_updated_at if location else None
                if recorded and recorded.tzinfo is None:
                    recorded = recorded.replace(tzinfo=timezone.utc)
                if (location and location.latitude is not None and location.longitude is not None
                        and location.location_accuracy_m is not None and location.location_accuracy_m <= 100
                        and recorded and recorded >= now - timedelta(minutes=2)):
                    located.append((distance_metres(location.latitude, location.longitude,
                        incident.latitude, incident.longitude), profile.id, profile))
            eligible = [profile for _distance, _id, profile in sorted(located)]
        if not eligible or attempts >= 20:
            dedupe_key = f"reporter-incident:{reporter_incident_id}:no-eligible:{attempts}"
            existing = await self.session.scalar(select(NotificationOutbox.id).where(
                NotificationOutbox.dedupe_key == dedupe_key
            ))
            if existing is None:
                self.session.add(NotificationOutbox(
                    property_id=property_id,
                    kind="DISPATCH_ESCALATION_REQUIRED",
                    destination=f"property:{property_id}:dispatchers",
                    payload={"reporter_incident_id": reporter_incident_id,
                             "reason": "No fresh, eligible marshal is available"},
                    dedupe_key=dedupe_key,
                    status="PENDING",
                ))
            return None

        # SOS offers are sent in groups of three. `create_offer(broadcast=True)`
        # permits parallel outstanding offers while the source incident lock
        # and first-accept cancellation keep claiming atomic.
        candidates = eligible[:3] if incident.incident_type == "SOS" else eligible[:1]
        offers = []
        for offset, marshal in enumerate(candidates):
            offers.append(await self.create_offer(
                reporter_incident_id=reporter_incident_id,
                property_id=property_id,
                marshal_profile_id=marshal.id,
                expires_in_seconds=expires_in_seconds,
                idempotency_key=f"reporter-dispatch:{reporter_incident_id}:attempt:{attempts + offset + 1}:marshal:{marshal.id}",
                actor_subject=actor_subject,
                broadcast=incident.incident_type == "SOS",
                required_capabilities=required_capabilities,
            ))
        return offers[0] if offers else None

    async def create_team_offers(
        self,
        *,
        incident_id: int | None,
        reporter_incident_id: int | None,
        property_id: int,
        marshal_profile_ids: list[int],
        expires_in_seconds: int,
        idempotency_key: str,
        actor_subject: str,
        required_capabilities: set[str] | None = None,
    ) -> list[Assignment]:
        """Invite several responders into one team without first-accept cancellation."""
        if (incident_id is None) == (reporter_incident_id is None):
            raise ApplicationError("INVALID_INCIDENT_SOURCE", "Exactly one incident source is required.", 422)
        ids = sorted(set(marshal_profile_ids))
        if not ids or len(ids) > 20:
            raise ApplicationError("INVALID_MARSHAL", "Select between one and twenty responders.", 422)

        if incident_id is not None:
            source_filter = Assignment.security_event_id == incident_id
            source = await self.session.scalar(select(SecurityEvent).where(
                SecurityEvent.id == incident_id, SecurityEvent.property_id == property_id
            ).with_for_update())
            allowed_statuses = {"OPEN", "ACKNOWLEDGED", "DISPATCHING", "ESCALATED"}
        else:
            source_filter = Assignment.reporter_incident_id == reporter_incident_id
            source = await self.session.scalar(select(ReporterIncident).where(
                ReporterIncident.id == reporter_incident_id, ReporterIncident.property_id == property_id
            ).with_for_update())
            allowed_statuses = {"OPEN", "ACKNOWLEDGED", "RECEIVED"}
        if source is None:
            raise ApplicationError("NOT_FOUND", "Incident not found for this property.", 404)
        if source.status not in allowed_statuses:
            raise ApplicationError("INCIDENT_NOT_DISPATCHABLE", "Incident is not available for team dispatch.", 409)

        existing_team_offer = await self.session.scalar(select(Assignment).where(
            Assignment.idempotency_key == f"team:{idempotency_key}:{ids[0]}"
        ))
        active_rows = (await self.session.scalars(select(Assignment).where(
            source_filter,
            self._capacity_filter(datetime.now(timezone.utc)),
        ).with_for_update())).all()
        team_keys = {item.team_key for item in active_rows if item.team_key}
        if len(team_keys) > 1:
            raise ApplicationError("TEAM_CONFLICT", "The incident already has conflicting responder teams.", 409)
        team_key = (existing_team_offer.team_key if existing_team_offer else None) or (
            next(iter(team_keys), None) or uuid4().hex
        )
        for item in active_rows:
            if item.team_key is None:
                item.team_key = team_key
            elif item.team_key != team_key:
                raise ApplicationError("TEAM_CONFLICT", "The incident already belongs to another team.", 409)

        offers = []
        for profile_id in ids:
            existing_member = next(
                (item for item in active_rows if item.marshal_profile_id == profile_id),
                None,
            )
            if existing_member is not None:
                required = set(required_capabilities or ())
                if sorted(existing_member.required_capabilities or []) != sorted(required):
                    raise ApplicationError("IDEMPOTENCY_CONFLICT", "Active team member has different capability requirements.", 409)
                if required:
                    certified = set((await self.session.scalars(select(MarshalPropertyCapability.capability).where(
                        MarshalPropertyCapability.marshal_profile_id == profile_id,
                        MarshalPropertyCapability.property_id == property_id,
                        MarshalPropertyCapability.capability.in_(required)))).all())
                    if not required.issubset(certified):
                        raise ApplicationError("MARSHAL_CAPABILITY_MISMATCH", "A team member lacks a required property-certified capability.", 409)
                offers.append(existing_member)
                continue
            offers.append(await self.create_offer(
                incident_id=incident_id,
                reporter_incident_id=reporter_incident_id,
                property_id=property_id,
                marshal_profile_id=profile_id,
                expires_in_seconds=expires_in_seconds,
                idempotency_key=f"team:{idempotency_key}:{profile_id}",
                actor_subject=actor_subject,
                broadcast=True,
                team_key=team_key,
                required_capabilities=required_capabilities,
            ))
        return offers

    async def cancel(
        self,
        *,
        offer_id: int,
        actor_subject: str,
    ) -> Assignment:
        offer = await self.repository.lock_offer(offer_id)
        if offer is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )
        if offer.status not in ALL_ACTIVE_ASSIGNMENT_STATUSES:
            raise ApplicationError(
                "OFFER_CONFLICT",
                "The assignment is already terminal.",
                409,
            )

        return await self.repository.transition(
            offer,
            status="CANCELLED",
            now=datetime.now(timezone.utc),
            actor_subject=actor_subject,
            correlation_id=f"cancel:{offer.id}:{offer.version}",
        )

    async def marshal_progress(
        self,
        *,
        offer_id: int,
        user_id: int,
        status: str,
        expected_version: int,
        actor_subject: str,
        review_summary: str | None = None,
    ) -> Assignment:
        transitions = {
            "EN_ROUTE": ("ACCEPTED",),
            "ON_SCENE": ("EN_ROUTE",),
            "INVESTIGATING": ("ON_SCENE",),
            "PENDING_REVIEW": ("INVESTIGATING",),
        }
        if status not in transitions:
            raise ApplicationError(
                "INVALID_ASSIGNMENT_TRANSITION",
                "Unsupported marshal progress state.",
                409,
            )

        # Read the assignment to determine which incident row to lock first.
        # Progress updates use source-incident -> assignment lock order.
        snapshot = await self.session.get(Assignment, offer_id)
        if snapshot is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        profile = await self.session.get(
            MarshalProfile,
            snapshot.marshal_profile_id,
        )
        if profile is None or profile.user_id != user_id:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        if snapshot.security_event_id is not None:
            source_model = SecurityEvent
            source_id = snapshot.security_event_id
        else:
            source_model = ReporterIncident
            source_id = snapshot.reporter_incident_id

        if source_id is None:
            raise ApplicationError(
                "INVALID_INCIDENT_SOURCE",
                "Assignment has no incident source.",
                409,
            )

        source = await self.session.scalar(
            select(source_model)
            .where(source_model.id == source_id)
            .with_for_update()
        )
        if source is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Incident not found.",
                404,
            )

        offer = await self.repository.lock_offer(offer_id)
        if offer is None:
            raise ApplicationError(
                "NOT_FOUND",
                "Assignment offer not found.",
                404,
            )

        if offer.version != expected_version or offer.status not in transitions[status]:
            raise ApplicationError(
                "OFFER_CONFLICT",
                f"Cannot move assignment from {offer.status} to {status}.",
                409,
            )

        now = datetime.now(timezone.utc)
        result = await self.repository.transition(
            offer,
            status=status,
            now=now,
            actor_subject=actor_subject,
            correlation_id=f"progress:{offer.id}:{expected_version}",
            reason=review_summary if status == "PENDING_REVIEW" else None,
        )
        return result

    async def supervisor_review(self, *, offer_id: int, expected_version: int, approved: bool,
                                reason: str, actor_subject: str) -> Assignment:
        """Approve final closure or return an investigation to the marshal."""
        snapshot = await self.session.get(Assignment, offer_id)
        if snapshot is None:
            raise ApplicationError("NOT_FOUND", "Assignment not found.", 404)
        source_model = SecurityEvent if snapshot.security_event_id is not None else ReporterIncident
        source_id = snapshot.security_event_id if snapshot.security_event_id is not None else snapshot.reporter_incident_id
        source = await self.session.scalar(select(source_model).where(source_model.id == source_id).with_for_update())
        if source is None:
            raise ApplicationError("NOT_FOUND", "Incident not found.", 404)
        offer = await self.repository.lock_offer(offer_id)
        if offer is None or offer.version != expected_version or offer.status != "PENDING_REVIEW":
            raise ApplicationError("REVIEW_CONFLICT", "This response changed. Reload it before reviewing.", 409)

        now = datetime.now(timezone.utc)
        target_status = "COMPLETED" if approved else "INVESTIGATING"
        correlation = f"supervisor-review:{offer.id}:{expected_version}"
        result = await self.repository.transition(offer, status=target_status, now=now,
            actor_subject=actor_subject, correlation_id=correlation, reason=reason)
        self.session.add(NotificationOutbox(property_id=offer.property_id,
            security_event_id=offer.security_event_id, kind="SUPERVISOR_DECISION",
            destination=f"property:{offer.property_id}:dispatchers",
            payload={"assignment_id": offer.id, "incident_id": offer.security_event_id,
                     "reporter_incident_id": offer.reporter_incident_id,
                     "status": target_status, "approved": approved},
            dedupe_key=f"supervisor-review:{offer.id}:{expected_version}:notification"))
        self.session.add(AuditRecord(property_id=offer.property_id, actor_subject=actor_subject,
            action="MARSHAL_INVESTIGATION_REVIEWED", resource_type="assignment", resource_id=str(offer.id),
            correlation_id=correlation, details={"approved": approved, "reason": reason, "result": target_status}))

        if approved:
            if offer.team_key:
                pending_offers = (await self.session.scalars(select(Assignment).where(
                    Assignment.team_key == offer.team_key, Assignment.status == "OFFERED").with_for_update())).all()
                for member in pending_offers:
                    await self.repository.transition(member, status="CANCELLED", now=now,
                        actor_subject=actor_subject, correlation_id=f"review-close:{offer.id}:{member.id}",
                        reason="Supervisor approved response closure")
                active_members = await self.session.scalar(select(func.count(Assignment.id)).where(
                    Assignment.team_key == offer.team_key,
                    Assignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES))) or 0
                if active_members:
                    return result
            await self.repository.resolve_incident(offer.security_event_id,
                reporter_incident_id=offer.reporter_incident_id, actor_subject=actor_subject,
                correlation_id=f"supervisor-review:{offer.id}:{result.version}")
        return result
