"""Owner SOS and authenticated physical button adapter."""
import hashlib
import secrets
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Response, File, UploadFile, Request
from pydantic import BaseModel, Field, model_validator
from typing import Literal
from sqlalchemy import select
from app.core.dependencies import get_session, get_event_publisher
from app.core.config import get_settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.exceptions import ApplicationError
from app.core.reporter_auth import get_reporter
from app.api.dashboard import browser_request, current_user
from app.api.reporter import _owned_incident, _incident_response, _latest_dispatch
from app.models import (PanicButton, PropertyMembership, User, ReporterIncident,
    ReporterIncidentTimeline, Assignment, AuditRecord, NotificationOutbox)
from app.models.operations import UserDeviceToken
from app.services.dispatch_service import DispatchService, ALL_ACTIVE_ASSIGNMENT_STATUSES
from app.services.case_service import CaseService
from app.schemas.case import CaseCommand
from app.services.sos import trigger_sos
from app.services.sos_snapshot import attach_sos_snapshot

router = APIRouter(tags=["SOS"])
logger = logging.getLogger(__name__)
sos_activity_limiter = SlidingWindowRateLimiter(get_settings().sos_rate_signal_per_minute)
panic_invalid_credential_limiter = SlidingWindowRateLimiter(30)

async def _record_sos_rate_signal(session, *, property_id: int, actor: str, account_id: int,
                                 request_key: str, source: str,
                                 device_id: str | None = None) -> bool:
    """Record suspicious request velocity without ever suppressing an SOS.

    SOS is a safety-critical write. The short window is an abuse signal and
    audit trail; dedupe/active-SOS constraints remain the hard duplicate guard.
    """
    settings = get_settings()
    user_retry = await sos_activity_limiter.check(f"user:{account_id}:property:{property_id}")
    device_retry = None
    if device_id:
        if source == "panic_button":
            registered = True  # The route supplies a database-validated button ID.
        else:
            registered = await session.scalar(select(UserDeviceToken.id).where(
                UserDeviceToken.user_id == account_id, UserDeviceToken.device_id == device_id,
                UserDeviceToken.active.is_(True))) is not None
        if registered:
            device_hash = hashlib.sha256(device_id.encode()).hexdigest()
            device_retry = await sos_activity_limiter.check(f"device:{device_hash}")
    suspicious = user_retry is not None or device_retry is not None
    if suspicious:
        session.add(AuditRecord(
            property_id=property_id,
            actor_subject=actor,
            action="SOS_RATE_SIGNAL",
            resource_type="sos_request",
            resource_id="velocity-threshold",
            correlation_id="sos-rate:" + hashlib.sha256(request_key.encode()).hexdigest()[:40],
            details={"source": source, "window_seconds": 60,
                     "threshold_per_minute": settings.sos_rate_signal_per_minute},
        ))
        logger.warning("SOS request velocity exceeded the configured signal threshold",
            extra={"property_id": property_id, "actor": actor, "source": source,
                   "user_retry_after": user_retry, "device_retry_after": device_retry})
    return suspicious
class ButtonInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)

class SOSRequest(BaseModel):
    description: str | None = Field(default=None, max_length=4000)
    dispatch_location_source: Literal["property", "reporter"] = "property"
    device_latitude: float | None = Field(default=None, ge=-90, le=90)
    device_longitude: float | None = Field(default=None, ge=-180, le=180)
    device_location_accuracy: float | None = Field(default=None, ge=0, le=100000)
    device_location_recorded_at: datetime | None = None

    @model_validator(mode="after")
    def validate_location(self):
        if (self.device_latitude is None) != (self.device_longitude is None):
            raise ValueError("Reporter GPS latitude and longitude must be provided together.")
        if self.device_latitude is None and (self.device_location_accuracy is not None or self.device_location_recorded_at is not None):
            raise ValueError("Reporter GPS accuracy and timestamp require GPS coordinates.")
        if self.device_latitude is not None and self.device_location_recorded_at is None:
            raise ValueError("Reporter GPS coordinates require their capture timestamp.")
        if self.device_location_recorded_at is not None:
            stamp = self.device_location_recorded_at
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("Reporter GPS timestamp must include a timezone.")
            if stamp.astimezone(timezone.utc).timestamp() > datetime.now(timezone.utc).timestamp() + 300:
                raise ValueError("Reporter GPS timestamp cannot be in the future.")
        if self.dispatch_location_source == "reporter" and self.device_latitude is None:
            raise ValueError("Reporter GPS coordinates are required when choosing current position for dispatch.")
        return self

async def owner(session, user, property_id):
    row = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == user.id,
        PropertyMembership.property_id == property_id, PropertyMembership.active.is_(True),
        PropertyMembership.role == "owner"))
    if row is None:
        raise ApplicationError("FORBIDDEN", "Owner access is required.", 403)

async def finish(session, property_id, user, key, background_tasks, actor=None, body: SOSRequest | None = None):
    body = body or SOSRequest()
    incident, created = await trigger_sos(session, property_id, user, key, actor,
        description=body.description, device_latitude=body.device_latitude,
        device_longitude=body.device_longitude,
        device_location_accuracy=body.device_location_accuracy,
        device_location_recorded_at=body.device_location_recorded_at,
        dispatch_location_source=body.dispatch_location_source)
    await session.commit()
    if created:
        background_tasks.add_task(attach_sos_snapshot, property_id, incident.id, user.id)
    await get_event_publisher().publish_case(property_id, f"reporter:{incident.id}")
    return await _incident_response(await _owned_incident(incident.id, user.id, session),
        await _latest_dispatch(incident.id, session))

@router.post("/reporter/properties/{property_id}/sos", status_code=201)
async def mobile_sos(property_id: int, response: Response, background_tasks: BackgroundTasks, body: SOSRequest | None = None,
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        device_id: str | None = Header(default=None, alias="X-Device-ID", min_length=1, max_length=128),
        user=Depends(get_reporter), session=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    await _record_sos_rate_signal(session, property_id=property_id,
        actor=f"reporter:{user.id}", account_id=user.id, request_key=key,
        source="reporter", device_id=device_id)
    return await finish(session, property_id, user, key, background_tasks, body=body)

@router.post("/dashboard/properties/{property_id}/sos", status_code=201, dependencies=[Depends(browser_request)])
async def dashboard_sos(property_id: int, background_tasks: BackgroundTasks, body: SOSRequest | None = None,
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        device_id: str | None = Header(default=None, alias="X-Device-ID", min_length=1, max_length=128),
        user=Depends(current_user), session=Depends(get_session)):
    await _record_sos_rate_signal(session, property_id=property_id,
        actor=f"user:{user.id}", account_id=user.id, request_key=key,
        source="dashboard", device_id=device_id)
    return await finish(session, property_id, user, key, background_tasks, body=body)

@router.post("/reporter/incidents/{incident_id}/cancel", status_code=200)
async def cancel_reporter_sos(incident_id: int, response: Response,
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        user=Depends(get_reporter), session=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    # Only the owner who raised the SOS may withdraw it. An offered assignment
    # can be cancelled; once a marshal accepts, the existing response workflow
    # owns cancellation and this endpoint refuses to interrupt it.
    incident = await session.scalar(select(ReporterIncident).where(
        ReporterIncident.id == incident_id, ReporterIncident.reporter_user_id == user.id,
        ReporterIncident.incident_type == "SOS").with_for_update())
    if incident is None:
        raise ApplicationError("INCIDENT_NOT_FOUND", "The requested incident does not exist.", 404)
    incident = await _owned_incident(incident.id, user.id, session)
    receipt = await session.scalar(select(AuditRecord).where(
        AuditRecord.property_id == incident.property_id,
        AuditRecord.resource_type == "reporter_incident", AuditRecord.resource_id == str(incident.id),
        AuditRecord.action == "CASE_STATUS_CHANGED", AuditRecord.correlation_id == f"sos-cancel:{key}"))
    if receipt is not None:
        return await CaseService(session).detail(incident.property_id, "reporter", incident.id)
    if incident.status not in {"RECEIVED", "OPEN", "ACKNOWLEDGED"}:
        raise ApplicationError("SOS_CANCELLATION_NOT_ALLOWED", "This SOS can no longer be cancelled.", 409)
    offer = await session.scalar(select(Assignment).where(
        Assignment.reporter_incident_id == incident.id,
        Assignment.status.in_(ALL_ACTIVE_ASSIGNMENT_STATUSES)).with_for_update())
    if offer is not None:
        if offer.status != "OFFERED":
            raise ApplicationError("SOS_CANCELLATION_NOT_ALLOWED", "A marshal has accepted this response. Contact dispatch to cancel.", 409)
        await DispatchService(session).cancel(offer_id=offer.id, actor_subject=f"reporter:{user.id}")
    result = await CaseService(session).command(incident.property_id, "reporter", incident.id,
        CaseCommand(command="dismiss", expected_status="OPEN" if incident.status == "RECEIVED" else incident.status,
                    reason="SOS cancelled by reporter",
                    correlation_id=f"sos-cancel:{key}"),
        f"reporter:{user.id}")
    await get_event_publisher().publish_case(incident.property_id, f"reporter:{incident.id}")
    return result

@router.post("/dashboard/properties/{property_id}/panic-buttons", status_code=201, dependencies=[Depends(browser_request)])
async def register_button(property_id: int, body: ButtonInput, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    token = secrets.token_urlsafe(32)
    button = PanicButton(property_id=property_id, owner_user_id=user.id, name=body.name,
        token_hash=hashlib.sha256(token.encode()).hexdigest())
    session.add(button)
    await session.commit()
    return {"id": button.id, "name": button.name, "token": token,
        "press_url": f"/api/v1/panic-buttons/{button.id}/press"}

@router.get("/dashboard/properties/{property_id}/panic-buttons", dependencies=[Depends(browser_request)])
async def list_buttons(property_id: int, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    rows = (await session.scalars(select(PanicButton).where(PanicButton.property_id == property_id,
        PanicButton.active.is_(True)))).all()
    return [{"id": row.id, "name": row.name} for row in rows]

@router.delete("/dashboard/properties/{property_id}/panic-buttons/{button_id}", status_code=204, dependencies=[Depends(browser_request)])
async def revoke_button(property_id: int, button_id: int, user=Depends(current_user), session=Depends(get_session)):
    await owner(session, user, property_id)
    row = await session.get(PanicButton, button_id)
    if row is None or row.property_id != property_id:
        raise ApplicationError("NOT_FOUND", "Button not found.", 404)
    row.active = False
    await session.commit()

@router.post("/panic-buttons/{button_id}/press", status_code=201)
async def press_button(button_id: int, request: Request, response: Response, background_tasks: BackgroundTasks,
        token: str = Header(alias="X-Panic-Token", min_length=32, max_length=128),
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128), session=Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    button = await session.get(PanicButton, button_id)
    if not button or not button.active or not secrets.compare_digest(button.token_hash, hashlib.sha256(token.encode()).hexdigest()):
        client_host = request.client.host if request.client else "unknown"
        retry = await panic_invalid_credential_limiter.check(f"peer:{client_host}")
        if retry is not None:
            logger.warning("Panic-button credential attempts exceeded the short-window limit")
            raise ApplicationError("RATE_LIMITED", "Too many invalid panic-button attempts. Try again shortly.", 429,
                {"Retry-After": str(retry)})
        raise ApplicationError("FORBIDDEN", "Invalid panic button credential.", 403)
    user = await session.get(User, button.owner_user_id)
    if user is None:
        raise ApplicationError("FORBIDDEN", "Button owner is unavailable.", 403)
    await _record_sos_rate_signal(session, property_id=button.property_id,
        actor=f"panic-button:{button.id}", account_id=user.id, request_key=key, source="panic_button",
        device_id=f"panic-button:{button.id}")
    incident = await finish(session, button.property_id, user,
        f"button:{button_id}:" + hashlib.sha256(key.encode()).hexdigest(), background_tasks,
        f"panic-button:{button.id}")
    # Devices receive a receipt only, never the owner's private evidence.
    return {"id": incident.id, "status": incident.status, "dispatch": incident.dispatch}


@router.post("/dashboard/properties/{property_id}/sos/{incident_id}/evidence", dependencies=[Depends(browser_request)])
async def sos_evidence(property_id: int, incident_id: int, file: UploadFile = File(...),
        key: str = Header(alias="X-Idempotency-Key", min_length=16, max_length=128),
        user=Depends(current_user), session=Depends(get_session)):
    from app.api.reporter import upload_reporter_evidence
    await owner(session, user, property_id)
    incident = await _owned_incident(incident_id, user.id, session)
    if incident.property_id != property_id or incident.incident_type != "SOS":
        raise ApplicationError("NOT_FOUND", "SOS not found.", 404)
    return await upload_reporter_evidence(incident_id, file, key, user, session)
