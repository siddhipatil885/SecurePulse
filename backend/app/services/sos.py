"""Atomic SOS receipt and immediate dispatch using the saved shop location."""
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.core.exceptions import ApplicationError
from app.models import Property, PropertyMembership, ReporterIncident, ReporterIncidentTimeline, AuditRecord, NotificationOutbox, User
from app.services.dispatch_service import DispatchService

logger = logging.getLogger(__name__)

async def trigger_sos(session, property_id, user, key, actor=None, *, description=None,
                      device_latitude=None, device_longitude=None,
                      device_location_accuracy=None, device_location_recorded_at=None,
                      dispatch_location_source="property"):
    if dispatch_location_source not in {"property", "reporter"}:
        raise ApplicationError("INVALID_LOCATION_SOURCE", "Choose the saved property or confirmed current reporter location.", 422)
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
        def utc(value):
            if value is None:
                return None
            return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).astimezone(timezone.utc)
        expected = (description or "Urgent assistance requested.", device_latitude,
                    device_longitude, device_location_accuracy, utc(device_location_recorded_at))
        actual = (existing.description, existing.device_latitude, existing.device_longitude,
                  existing.device_location_accuracy, utc(existing.device_location_recorded_at))
        if actual != expected or existing.location_source != dispatch_location_source:
            raise ApplicationError("IDEMPOTENCY_CONFLICT", "This SOS request key was already used with different details.", 409)
        return existing, False
    if dispatch_location_source == "property" and (shop.latitude is None or shop.longitude is None):
        raise ApplicationError("SHOP_LOCATION_REQUIRED", "Save the shop coordinates before using SOS.", 409)
    if dispatch_location_source == "reporter" and (device_latitude is None or device_longitude is None):
        raise ApplicationError("REPORTER_LOCATION_REQUIRED", "A current GPS fix is required for this dispatch destination.", 409)
    # A second tap or another button must not create parallel urgent responses.
    existing = await session.scalar(select(ReporterIncident).where(
        ReporterIncident.property_id == property_id, ReporterIncident.reporter_user_id == user.id,
        ReporterIncident.incident_type == "SOS", ReporterIncident.status.in_(("RECEIVED", "OPEN", "ACKNOWLEDGED")))
        .order_by(ReporterIncident.id.desc()).limit(1))
    if existing:
        return existing, False
    if device_location_recorded_at is not None:
        recorded = (device_location_recorded_at.replace(tzinfo=timezone.utc)
                    if device_location_recorded_at.tzinfo is None else device_location_recorded_at).astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if recorded > now + timedelta(minutes=5) or recorded < now - timedelta(minutes=10):
            raise ApplicationError("STALE_REPORTER_LOCATION", "Capture a fresh current GPS position before sending this SOS.", 422)
    actor = actor or f"reporter:{user.id}"
    incident = ReporterIncident(property_id=property_id, reporter_user_id=user.id,
        incident_type="SOS", description=description or "Urgent assistance requested.",
        address=shop.address if dispatch_location_source == "property" else None,
        latitude=shop.latitude if dispatch_location_source == "property" else device_latitude,
        longitude=shop.longitude if dispatch_location_source == "property" else device_longitude,
        location_accuracy=None if dispatch_location_source == "property" else device_location_accuracy,
        location_source=dispatch_location_source, device_latitude=device_latitude,
        device_longitude=device_longitude, device_location_accuracy=device_location_accuracy,
        device_location_recorded_at=device_location_recorded_at,
        status="RECEIVED", idempotency_key=key)
    try:
        async with session.begin_nested():
            session.add(incident)
            await session.flush()
    except IntegrityError:
        # The partial unique index is the final guard if simultaneous taps race
        # past a database's row-lock semantics (for example SQLite fixtures).
        existing = await session.scalar(select(ReporterIncident).where(
            ReporterIncident.property_id == property_id,
            ReporterIncident.reporter_user_id == user.id,
            ReporterIncident.incident_type == "SOS",
            ReporterIncident.status.in_(("RECEIVED", "OPEN", "ACKNOWLEDGED")))
            .order_by(ReporterIncident.id.desc()).limit(1))
        if existing is None:
            raise
        return existing, False
    session.add(ReporterIncidentTimeline(incident_id=incident.id, status="RECEIVED",
        actor_subject=actor, message="Urgent SOS received. Automatic dispatch requested."))
    session.add(AuditRecord(property_id=property_id, actor_subject=actor, action="SOS_TRIGGERED",
        resource_type="reporter_incident", resource_id=str(incident.id), correlation_id=key,
        details={"priority": "CRITICAL"}))
    session.add(NotificationOutbox(property_id=property_id, kind="SOS_RECEIVED",
        destination=f"property:{property_id}:dispatchers", dedupe_key=f"sos:{incident.id}:urgent",
        payload={"reporter_incident_id": incident.id, "priority": "CRITICAL", "status": "RECEIVED"}))
    session.add(NotificationOutbox(property_id=property_id, kind="SOS_OWNER_RECEIPT",
        destination=f"reporter:{user.id}", dedupe_key=f"sos:{incident.id}:owner-receipt",
        payload={"reporter_incident_id": incident.id, "status": "RECEIVED"}))
    try:
        # Dispatch is isolated so a dispatch-domain rejection does not erase the
        # emergency receipt. Database/outbox failures still abort the transaction.
        async with session.begin_nested():
            await DispatchService(session).dispatch_next_reporter(
                reporter_incident_id=incident.id, property_id=property_id,
                expires_in_seconds=300, actor_subject=actor, correlation_id=key)
    except Exception as exc:
        logger.exception("SOS dispatch attempt failed", extra={"reporter_incident_id": incident.id})
        reason = exc.code if isinstance(exc, ApplicationError) else "DISPATCH_UNAVAILABLE"
        session.add(NotificationOutbox(property_id=property_id, kind="DISPATCH_ESCALATION_REQUIRED",
            destination=f"property:{property_id}:dispatchers", dedupe_key=f"sos:{incident.id}:dispatch-failure",
            payload={"reporter_incident_id": incident.id, "priority": "CRITICAL", "reason": reason}))
        session.add(ReporterIncidentTimeline(incident_id=incident.id, status=incident.status,
            actor_subject=actor, message="Automatic dispatch could not complete; dispatchers were notified."))
    await session.flush()
    return incident, True
