"""Explicit owner decisions; never creates marshal notifications or assignments."""

from datetime import datetime, timezone
from sqlalchemy import select, update

from app.core.exceptions import ApplicationError
from app.models import Alert, Camera, SecurityEvent
from app.models.operations import AuditRecord
from app.repositories.incidents import IncidentRepository
from app.schemas.reporter import IncidentReportRequest

REVIEWABLE = {"OPEN", "UNCLASSIFIED", "ACKNOWLEDGED", "CLOSED"}


async def previous_decision(session, property_id, actor, request_id):
    return await session.scalar(select(AuditRecord).where(
        AuditRecord.property_id == property_id, AuditRecord.actor_subject == actor,
        AuditRecord.correlation_id == str(request_id),
        AuditRecord.action.in_(["DETECTION_DISMISSED_BY_OWNER", "INCIDENT_CONFIRMED_BY_OWNER"]),
    ))


def ensure_same_request(previous, action, details):
    if previous.action != action or previous.details != details:
        raise ApplicationError("REQUEST_CONFLICT", "This request ID was used for a different decision.", 409)


async def dismiss(session, event, user, body):
    actor = f"reporter:{user.id}"
    details = {"event_id": event.id, "reason": body.reason}
    previous = await previous_decision(session, event.property_id, actor, body.request_id)
    if previous:
        ensure_same_request(previous, "DETECTION_DISMISSED_BY_OWNER", details)
        return
    if event.status not in REVIEWABLE:
        raise ApplicationError("INVALID_INCIDENT_TRANSITION", "This detection is no longer awaiting review.", 409)
    session.add(AuditRecord(property_id=event.property_id, actor_subject=actor,
        action="DETECTION_DISMISSED_BY_OWNER", resource_type="security_event", resource_id=str(event.id),
        correlation_id=str(body.request_id), details=details))
    await session.execute(update(Alert).where(Alert.security_event_id == event.id).values(status="DISMISSED"))
    await IncidentRepository(session).record_transition(event, new_status="DISMISSED",
        actor_subject=actor, reason=body.reason, correlation_id=str(body.request_id))


async def report(session, property_id: int, user, body: IncidentReportRequest):
    actor = f"reporter:{user.id}"
    details = body.model_dump(mode="json")
    # Serialize decisions on this property camera, including duplicate manual requests.
    camera = await session.scalar(select(Camera).where(Camera.id == body.camera_id,
        Camera.property_id == property_id).with_for_update())
    if camera is None:
        raise ApplicationError("NOT_FOUND", "Camera not found in this property.", 404)
    previous = await previous_decision(session, property_id, actor, body.request_id)
    if previous:
        ensure_same_request(previous, "INCIDENT_CONFIRMED_BY_OWNER", details)
        event = await session.get(SecurityEvent, int(previous.resource_id))
        return {"incident_id": event.id, "status": event.status, "confirmed_at": previous.occurred_at}
    if body.event_id is not None:
        event = await session.scalar(select(SecurityEvent).where(SecurityEvent.id == body.event_id,
            SecurityEvent.property_id == property_id, SecurityEvent.camera_id == camera.id).with_for_update())
        if event is None:
            raise ApplicationError("NOT_FOUND", "Detection not found in this property and camera.", 404)
        if event.status not in REVIEWABLE:
            raise ApplicationError("INVALID_INCIDENT_TRANSITION", "This detection is no longer awaiting review.", 409)
    else:
        event = SecurityEvent(property_id=property_id, camera_id=camera.id,
            event_type="MANUAL_REPORT", object_type="human_report", confidence=0,
            timestamp=datetime.now(timezone.utc), severity="UNCLASSIFIED", status="OPEN",
            incident_key=f"manual-report:{user.id}:{body.request_id}",
            reason="Manually submitted by the property owner", event_metadata={"source": "human"})
        session.add(event)
        await session.flush()
    confirmed_at = datetime.now(timezone.utc)
    session.add(AuditRecord(property_id=property_id, actor_subject=actor,
        action="INCIDENT_CONFIRMED_BY_OWNER", resource_type="security_event", resource_id=str(event.id),
        correlation_id=str(body.request_id), occurred_at=confirmed_at, details=details))
    await IncidentRepository(session).record_transition(event, new_status="CONFIRMED",
        actor_subject=actor, reason=f"Owner confirmed {body.category}; details retained in the audit record",
        correlation_id=str(body.request_id))
    return {"incident_id": event.id, "status": event.status, "confirmed_at": confirmed_at}


async def require_dispatch_confirmation(session, event):
    """Mandatory precondition for a future dispatcher; ingestion metadata is not proof."""
    proof = await session.scalar(select(AuditRecord.id).where(
        AuditRecord.property_id == event.property_id,
        AuditRecord.resource_type == "security_event", AuditRecord.resource_id == str(event.id),
        AuditRecord.action == "INCIDENT_CONFIRMED_BY_OWNER",
    ))
    if event.status != "CONFIRMED" or proof is None:
        raise ApplicationError("HUMAN_CONFIRMATION_REQUIRED", "An owner-confirmed incident is required before dispatch.", 409)
