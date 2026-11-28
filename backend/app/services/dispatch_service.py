"""Transactional, explicitly requested dispatch. No automatic sensor dispatch.

Lock order is incident, then marshal profiles in ID order. Profile locks serialize
capacity decisions across incidents. Durable outbox records represent delivery
intent; responders receive offers through the authenticated polling API.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.exceptions import ApplicationError
from app.models import Alert, Property, PropertyMembership, SecurityEvent, User
from app.models.operations import (
    Assignment,
    AssignmentEvent,
    AuditRecord,
    IncidentStatusHistory,
    MarshalAvailability,
    MarshalProfile,
    NotificationOutbox,
)
from app.services.reporter_commands import require_dispatch_confirmation

ACTIVE = ("OFFERED", "ACCEPTED", "EN_ROUTE", "ON_SCENE")
TRANSITIONS = {
    "accept": ("OFFERED", "ACCEPTED"),
    "reject": ("OFFERED", "REJECTED"),
    "en_route": ("ACCEPTED", "EN_ROUTE"),
    "on_scene": ("EN_ROUTE", "ON_SCENE"),
    "resolve": ("ON_SCENE", "RESOLVED"),
}


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class DispatchService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        offer_seconds: int = 60,
        freshness_seconds: int = 120,
    ):
        self.session = session
        self.offer_seconds = offer_seconds
        self.freshness_seconds = freshness_seconds

    async def incident(self, incident_id: int, principal: Principal) -> SecurityEvent:
        query = (
            select(SecurityEvent)
            .where(SecurityEvent.id == incident_id)
            .with_for_update()
        )
        if principal.property_ids is not None:
            query = query.where(SecurityEvent.property_id.in_(principal.property_ids))
        incident = await self.session.scalar(query)
        if incident is None:
            raise ApplicationError("INCIDENT_NOT_FOUND", "Incident not found.", 404)
        return incident

    def audit(self, incident, actor, action, request_id, details):
        self.session.add(
            AuditRecord(
                property_id=incident.property_id,
                actor_subject=actor,
                action=action,
                resource_type="security_event",
                resource_id=str(incident.id),
                correlation_id=str(request_id),
                details=details,
            )
        )

    def transition(self, assignment, status, actor, request_id, reason, now):
        previous = assignment.status
        assignment.status = status
        assignment.version += 1
        if status == "ACCEPTED":
            assignment.accepted_at = now
        if status not in ACTIVE:
            assignment.closed_at = now
        self.session.add(
            AssignmentEvent(
                assignment_id=assignment.id,
                previous_status=previous,
                new_status=status,
                actor_subject=actor,
                correlation_id=str(request_id),
                reason=reason,
                occurred_at=now,
            )
        )

    async def offer(
        self, incident, actor, request_id, reason, now
    ) -> Assignment | None:
        # Only active users with current marshal membership and fresh availability
        # are eligible. An operator provisions the profile after verification.
        profiles = (
            await self.session.scalars(
                select(MarshalProfile)
                .join(User)
                .join(
                    PropertyMembership,
                    (PropertyMembership.user_id == User.id)
                    & (PropertyMembership.property_id == MarshalProfile.property_id),
                )
                .join(Property, Property.id == MarshalProfile.property_id)
                .where(
                    MarshalProfile.property_id == incident.property_id,
                    MarshalProfile.active.is_(True),
                    User.active.is_(True),
                    Property.active.is_(True),
                    PropertyMembership.active.is_(True),
                    PropertyMembership.role == "marshal",
                )
                .order_by(MarshalProfile.id)
                .with_for_update(of=MarshalProfile)
            )
        ).all()
        attempted = set(
            (
                await self.session.scalars(
                    select(Assignment.marshal_profile_id).where(
                        Assignment.security_event_id == incident.id
                    )
                )
            ).all()
        )
        for profile in profiles:
            if profile.id in attempted:
                continue
            availability = await self.session.get(
                MarshalAvailability, profile.id, populate_existing=True
            )
            if (
                not availability
                or not availability.on_duty
                or not availability.available
            ):
                continue
            if utc(availability.updated_at) < now - timedelta(
                seconds=self.freshness_seconds
            ):
                continue
            load = await self.session.scalar(
                select(func.count())
                .select_from(Assignment)
                .where(
                    Assignment.marshal_profile_id == profile.id,
                    Assignment.status.in_(ACTIVE),
                )
            )
            if load >= profile.capacity:
                continue
            assignment = Assignment(
                property_id=incident.property_id,
                security_event_id=incident.id,
                marshal_profile_id=profile.id,
                status="OFFERED",
                offered_at=now,
                expires_at=now + timedelta(seconds=self.offer_seconds),
                version=1,
            )
            self.session.add(assignment)
            await self.session.flush()
            self.session.add(
                AssignmentEvent(
                    assignment_id=assignment.id,
                    previous_status=None,
                    new_status="OFFERED",
                    actor_subject=actor,
                    correlation_id=str(request_id),
                    reason=reason,
                    occurred_at=now,
                )
            )
            self.session.add(
                NotificationOutbox(
                    property_id=incident.property_id,
                    security_event_id=incident.id,
                    kind="MARSHAL_OFFER",
                    dedupe_key=f"assignment:{assignment.id}:offered",
                    payload={
                        "audience": "marshal",
                        "marshal_profile_id": profile.id,
                        "assignment_id": assignment.id,
                        "expires_at": assignment.expires_at.isoformat(),
                    },
                )
            )
            return assignment
        return None

    async def dispatch(self, incident_id, principal, body):
        incident = await self.incident(incident_id, principal)
        await require_dispatch_confirmation(self.session, incident)
        prior = await self.session.scalar(
            select(AuditRecord).where(
                AuditRecord.property_id == incident.property_id,
                AuditRecord.actor_subject == principal.subject,
                AuditRecord.action == "DISPATCH_REQUESTED",
                AuditRecord.correlation_id == str(body.request_id),
            )
        )
        if prior:
            if (
                prior.resource_id != str(incident.id)
                or prior.details.get("reason") != body.reason
            ):
                raise ApplicationError(
                    "REQUEST_CONFLICT", "Request ID was used for another dispatch.", 409
                )
            return await self.session.get(Assignment, prior.details["assignment_id"])
        current = await self.session.scalar(
            select(Assignment).where(
                Assignment.security_event_id == incident.id,
                Assignment.status.in_(ACTIVE),
            )
        )
        if current:
            raise ApplicationError(
                "ALREADY_ASSIGNED",
                "This incident already has an active assignment.",
                409,
            )
        assignment = await self.offer(
            incident,
            principal.subject,
            body.request_id,
            body.reason,
            datetime.now(timezone.utc),
        )
        if assignment is None:
            raise ApplicationError(
                "NO_AVAILABLE_MARSHAL",
                "No fresh, on-duty marshal has capacity for this property.",
                409,
            )
        self.audit(
            incident,
            principal.subject,
            "DISPATCH_REQUESTED",
            body.request_id,
            {"reason": body.reason, "assignment_id": assignment.id},
        )
        await self.session.commit()
        return assignment

    async def responder_profile(self, principal, *, lock=False):
        statement = (
            select(MarshalProfile)
            .join(User)
            .join(
                PropertyMembership,
                (PropertyMembership.user_id == User.id)
                & (PropertyMembership.property_id == MarshalProfile.property_id),
            )
            .join(Property, Property.id == MarshalProfile.property_id)
            .where(
                User.subject == principal.subject,
                User.active.is_(True),
                MarshalProfile.active.is_(True),
                Property.active.is_(True),
                PropertyMembership.active.is_(True),
                PropertyMembership.role == "marshal",
            )
        )
        if principal.property_ids is not None:
            statement = statement.where(
                MarshalProfile.property_id.in_(principal.property_ids)
            )
        if lock:
            statement = statement.with_for_update(of=MarshalProfile)
        profile = await self.session.scalar(statement)
        if profile is None:
            raise ApplicationError(
                "FORBIDDEN",
                "An active marshal profile and membership are required.",
                403,
            )
        return profile

    async def availability(self, principal, body):
        profile = await self.responder_profile(principal, lock=True)
        row = await self.session.get(MarshalAvailability, profile.id)
        if row is None:
            row = MarshalAvailability(marshal_profile_id=profile.id)
            self.session.add(row)
        row.on_duty = body.on_duty
        row.available = body.available and body.on_duty
        row.updated_at = datetime.now(timezone.utc)
        await self.session.commit()
        return {
            "on_duty": row.on_duty,
            "available": row.available,
            "updated_at": row.updated_at,
        }

    async def command(self, assignment_id, principal, body, *, operator=False):
        # Read the incident ID first, then take the same lock order as dispatch.
        query = select(Assignment).where(Assignment.id == assignment_id)
        if principal.property_ids is not None:
            query = query.where(Assignment.property_id.in_(principal.property_ids))
        assignment = await self.session.scalar(query)
        if assignment is None:
            raise ApplicationError("ASSIGNMENT_NOT_FOUND", "Assignment not found.", 404)
        incident = await self.incident(assignment.security_event_id, principal)
        await self.session.refresh(assignment)
        if operator:
            if body.command != "cancel":
                raise ApplicationError(
                    "FORBIDDEN", "Operators may only cancel assignments.", 403
                )
        else:
            profile = await self.responder_profile(principal)
            if assignment.marshal_profile_id != profile.id or body.command == "cancel":
                raise ApplicationError(
                    "FORBIDDEN", "This assignment belongs to another marshal.", 403
                )
        prior = await self.session.scalar(
            select(AssignmentEvent).where(
                AssignmentEvent.assignment_id == assignment.id,
                AssignmentEvent.correlation_id == str(body.request_id),
            )
        )
        desired = (
            "CANCELLED" if body.command == "cancel" else TRANSITIONS[body.command][1]
        )
        if prior:
            if (
                prior.actor_subject != principal.subject
                or prior.new_status != desired
                or prior.reason != body.reason
            ):
                raise ApplicationError(
                    "REQUEST_CONFLICT", "Request ID was used for another command.", 409
                )
            return assignment
        if assignment.version != body.expected_version:
            raise ApplicationError(
                "STALE_ASSIGNMENT", "Assignment changed. Refresh before retrying.", 409
            )
        now = datetime.now(timezone.utc)
        if (
            assignment.status == "OFFERED"
            and utc(assignment.expires_at) <= now
            and not operator
        ):
            raise ApplicationError("OFFER_EXPIRED", "This offer has expired.", 409)
        allowed = (
            assignment.status in ACTIVE
            if operator
            else assignment.status == TRANSITIONS[body.command][0]
        )
        if not allowed or (not operator and incident.status != "CONFIRMED"):
            raise ApplicationError(
                "INVALID_ASSIGNMENT_TRANSITION",
                "This assignment cannot make that transition.",
                409,
            )
        self.transition(
            assignment, desired, principal.subject, body.request_id, body.reason, now
        )
        self.audit(
            incident,
            principal.subject,
            "ASSIGNMENT_STATUS_CHANGED",
            body.request_id,
            {
                "assignment_id": assignment.id,
                "new_status": desired,
                "reason": body.reason,
            },
        )
        await self.session.flush()
        if desired == "RESOLVED":
            previous_status = incident.status
            incident.status = "RESOLVED"
            self.session.add(
                IncidentStatusHistory(
                    security_event_id=incident.id,
                    previous_status=previous_status,
                    new_status="RESOLVED",
                    actor_subject=principal.subject,
                    reason=body.reason,
                    correlation_id=str(body.request_id),
                    occurred_at=now,
                )
            )
            await self.session.execute(
                update(Alert)
                .where(Alert.security_event_id == incident.id)
                .values(status="RESOLVED")
            )
        elif desired == "REJECTED":
            await self.reoffer(incident, now)
        await self.session.commit()
        return assignment

    async def reoffer(self, incident, now):
        if incident.status != "CONFIRMED":
            return
        assignment = await self.offer(
            incident,
            "system:dispatch",
            str(uuid4()),
            "Previous offer rejected or expired",
            now,
        )
        if assignment is None:
            key = f"dispatch:{incident.id}:exhausted"
            if not await self.session.scalar(
                select(NotificationOutbox.id).where(
                    NotificationOutbox.dedupe_key == key
                )
            ):
                self.session.add(
                    NotificationOutbox(
                        property_id=incident.property_id,
                        security_event_id=incident.id,
                        kind="DISPATCH_ESCALATION",
                        dedupe_key=key,
                        payload={
                            "audience": "operator",
                            "reason": "No remaining eligible marshal",
                        },
                    )
                )

    async def expire(self, incident_id):
        principal = Principal("system:dispatch", frozenset(), None)
        incident = await self.incident(incident_id, principal)
        now = datetime.now(timezone.utc)
        offers = (
            await self.session.scalars(
                select(Assignment).where(
                    Assignment.security_event_id == incident.id,
                    Assignment.status == "OFFERED",
                    Assignment.expires_at <= now,
                )
            )
        ).all()
        for assignment in offers:
            self.transition(
                assignment,
                "EXPIRED",
                principal.subject,
                str(uuid4()),
                "Offer timed out",
                now,
            )
            self.audit(
                incident,
                principal.subject,
                "ASSIGNMENT_EXPIRED",
                str(uuid4()),
                {"assignment_id": assignment.id},
            )
        if offers:
            await self.session.flush()
            await self.reoffer(incident, now)
            await self.session.commit()
