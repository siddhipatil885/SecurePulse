"""Atomic SOS receipt and immediate dispatch using the saved shop location."""
from sqlalchemy import select
from app.core.exceptions import ApplicationError
from app.models import Property, PropertyMembership, ReporterIncident, ReporterIncidentTimeline, AuditRecord, NotificationOutbox, User
from app.services.dispatch_service import DispatchService

async def trigger_sos(session, property_id, user, key, actor=None):
    # Serialize devices and owners at the property, before checking receipts.
    shop = await session.scalar(select(Property).where(Property.id == property_id).with_for_update())
    membership = await session.scalar(select(PropertyMembership).where(
        PropertyMembership.property_id == property_id, PropertyMembership.user_id == user.id,
        PropertyMembership.active.is_(True), PropertyMembership.role == "owner"))
    if not shop or not shop.active or not user.active or membership is None:
        raise ApplicationError("FORBIDDEN", "Owner access is required for SOS.", 403)
    existing = await session.scalar(select(ReporterIncident).where(
        ReporterIncident.reporter_user_id == user.id, ReporterIncident.idempotency_key == key))
    if existing:
        if existing.property_id != property_id or existing.incident_type != "SOS":
            raise ApplicationError("IDEMPOTENCY_CONFLICT", "This request key belongs to another incident.", 409)
        return existing
    if shop.latitude is None or shop.longitude is None:
        raise ApplicationError("SHOP_LOCATION_REQUIRED", "Save the shop coordinates before using SOS.", 409)
    # A second tap or another button must not create parallel urgent responses.
    existing = await session.scalar(select(ReporterIncident).where(
        ReporterIncident.property_id == property_id, ReporterIncident.reporter_user_id == user.id,
        ReporterIncident.incident_type == "SOS", ReporterIncident.status.in_(("RECEIVED", "OPEN", "ACKNOWLEDGED")))
        .order_by(ReporterIncident.id.desc()).limit(1))
    if existing:
        return existing
    actor = actor or f"reporter:{user.id}"
    incident = ReporterIncident(property_id=property_id, reporter_user_id=user.id,
        incident_type="SOS", description="Urgent assistance requested at the saved shop location.",
        address=shop.address, latitude=shop.latitude, longitude=shop.longitude,
        status="RECEIVED", idempotency_key=key)
    session.add(incident)
    await session.flush()
    session.add(ReporterIncidentTimeline(incident_id=incident.id, status="RECEIVED",
        actor_subject=actor, message="Urgent SOS received. Automatic dispatch requested."))
    session.add(AuditRecord(property_id=property_id, actor_subject=actor, action="SOS_TRIGGERED",
        resource_type="reporter_incident", resource_id=str(incident.id), correlation_id=key,
        details={"priority": "CRITICAL"}))
    session.add(NotificationOutbox(property_id=property_id, kind="DISPATCH_ESCALATION_REQUIRED",
        destination=f"property:{property_id}:dispatchers", dedupe_key=f"sos:{incident.id}:urgent",
        payload={"reporter_incident_id": incident.id, "priority": "CRITICAL", "reason": "Urgent SOS"}))
    await DispatchService(session).dispatch_next_reporter(reporter_incident_id=incident.id,
        property_id=property_id, expires_in_seconds=300, actor_subject=actor, correlation_id=key)
    await session.flush()
    return incident
