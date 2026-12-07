"""Cookie-authenticated dashboard with live database-backed property permissions."""
import asyncio
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from typing import Literal
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection

from app.api import evidence as evidence_api, frigate as frigate_api, reporter as reporter_api
from app.core.auth import Principal
from app.core.config import get_settings
from app.core.dependencies import (get_session, get_camera_service, get_event_service,
    get_incident_service, get_person_tracker, get_event_publisher, get_mutation_rate_limiter)
from app.core.exceptions import ApplicationError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.reporter_auth import get_reporter, hash_password, issue_token, require_reporter_auth_enabled
from app.database.database import get_session_factory
from app.models import Property, PropertyMembership, User, SecurityEvent
from app.models.camera import Camera
from app.models.mqtt_inbox import MQTTEventInbox
from app.schemas.camera import (
    CameraDeleteResponse,
    CameraDiscoveryRequest,
    CameraReconnectResponse,
    CameraRegisterRequest,
    CameraResponse,
    CameraUpdateRequest,
    CameraValidateRequest,
    CameraValidationResponse,
    DiscoveredCameraResponse,
)
from app.schemas.event import EventPage, EventResponse
from app.schemas.incident import IncidentCommand, IncidentHistoryResponse, EvidenceResponse
from app.schemas.reporter import LoginRequest, LanguagePreferenceUpdate
from app.services.camera_service import CameraService
from app.services.event_service import EventService
from app.services.incident_service import IncidentService
from app.services.incident_replay import ReplayRequest, ReplayResult, compare_detections, sample_detections
from app.security.adapters.frigate import FrigateDetectionAdapter
from app.integrations.neon_auth import NeonAuth
from app.integrations.frigate import FrigateEventParser

COOKIE = "securepulse_dashboard"
COOKIE_PATH = "/api/v1/dashboard"
auth_limiter = SlidingWindowRateLimiter(limit=15)


def allowed_origin(origin: str, base_url: str) -> bool:
    return origin.rstrip("/") in {*get_settings().parsed_cors_origins, base_url.rstrip("/")}


async def browser_request(request: HTTPConnection, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if request.scope.get("method", "GET") not in {"GET", "HEAD", "OPTIONS"}:
        if request.headers.get("x-dashboard-request") != "1":
            raise ApplicationError("INVALID_REQUEST", "Reload the dashboard and try again.", 403)
        origin = request.headers.get("origin")
        if origin and not allowed_origin(origin, str(request.base_url)):
            raise ApplicationError("FORBIDDEN", "This origin cannot change dashboard data.", 403)


router = APIRouter(prefix="/dashboard", tags=["dashboard"], dependencies=[Depends(browser_request)])


class PropertyInput(BaseModel):
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)

    @model_validator(mode="after")
    def coordinates_together(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Provide both shop coordinates.")
        return self

    name: str = Field(min_length=2, max_length=255)
    address: str = Field(min_length=5, max_length=1000)

    @field_validator("name", "address", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class Registration(PropertyInput):
    full_name: str = Field(min_length=2, max_length=255)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=12, max_length=128)

    @field_validator("full_name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("password")
    @classmethod
    def password_strength(cls, value):
        if not any(letter.isalpha() for letter in value) or not any(letter.isdigit() for letter in value):
            raise ValueError("Use at least 12 characters, including a letter and a number")
        return value


async def throttle(request: Request):
    retry = await auth_limiter.check(request.client.host if request.client else "unknown")
    if retry is not None:
        raise ApplicationError("RATE_LIMITED", "Too many attempts. Please try again shortly.", 429,
                               {"Retry-After": str(retry)})


def set_cookie(response: Response, token: str, expires: datetime):
    response.set_cookie(COOKIE, token, httponly=True, secure=get_settings().app_env == "production",
                        samesite="strict", path=COOKIE_PATH, expires=expires)


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    token = request.cookies.get(COOKIE)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token) if token else None
    return await get_reporter(credentials=credentials, session=session)


async def property_access(property_id: int, user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)) -> Principal:
    membership = await session.scalar(select(PropertyMembership).join(Property).where(
        PropertyMembership.user_id == user.id, PropertyMembership.property_id == property_id,
        PropertyMembership.active.is_(True), Property.active.is_(True)))
    if membership is None or membership.role not in {"owner", "dispatcher", "reporter"}:
        raise ApplicationError("FORBIDDEN", "You do not have dashboard access to this property.", 403)
    scopes = {"read", "write"} if membership.role in {"owner", "dispatcher"} else {"read"}
    return Principal(f"reporter:{user.id}", frozenset(scopes), frozenset({property_id}))


async def profile(user: User, session: AsyncSession):
    rows = (await session.execute(select(Property, PropertyMembership.role).join(PropertyMembership).where(
        PropertyMembership.user_id == user.id, PropertyMembership.active.is_(True), Property.active.is_(True),
        PropertyMembership.role.in_(["owner", "dispatcher", "reporter"])).order_by(Property.id))).all()
    return {"id": user.id, "name": user.display_name, "email": user.email,
            "preferred_language": user.preferred_language or "en",
            "properties": [{"id": item.id, "name": item.name, "address": item.address, "latitude": item.latitude, "longitude": item.longitude, "role": role}
                           for item, role in rows]}


@router.put("/auth/language")
async def update_language(body: LanguagePreferenceUpdate, user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):
    user.preferred_language = body.language
    await session.commit()
    return await profile(user, session)


@router.get("/config")
async def config():
    settings = get_settings()
    return {"auth_enabled": settings.auth_enabled, "registration_enabled": settings.dashboard_registration_enabled}


@router.post("/auth/register", status_code=201)
async def register(body: Registration, request: Request, response: Response,
                   session: AsyncSession = Depends(get_session)):
    require_reporter_auth_enabled()
    if not get_settings().dashboard_registration_enabled:
        raise ApplicationError("REGISTRATION_DISABLED", "Registration is disabled. Contact your administrator.", 403)
    await throttle(request)
    if await session.scalar(select(User.id).where(User.email == body.email)):
        raise ApplicationError("REGISTRATION_CONFLICT", "Unable to register with those details. Try signing in.", 409)
    if get_settings().neon_auth_base_url:
        identity = await NeonAuth().signup(body.email, body.password, body.full_name)
        user = User(subject="neon:" + identity["id"], email=body.email, display_name=body.full_name)
    else:
        user = User(subject=f"dashboard:{uuid4().hex}", email=body.email, display_name=body.full_name,
                    password_hash=await run_in_threadpool(hash_password, body.password))
    # A new account may create a new property, never claim an existing property.
    item = Property(slug=uuid4().hex, name=body.name, address=body.address, latitude=body.latitude, longitude=body.longitude)
    try:
        session.add_all([user, item])
        await session.flush()
        session.add(PropertyMembership(user_id=user.id, property_id=item.id, role="owner"))
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ApplicationError("REGISTRATION_CONFLICT", "Unable to register with those details. Try signing in.", 409) from None
    token, expires = issue_token(user)
    set_cookie(response, token, expires)
    return await profile(user, session)


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, response: Response,
                session: AsyncSession = Depends(get_session)):
    require_reporter_auth_enabled()
    await throttle(request)
    result = await reporter_api.login(body, response, session)
    set_cookie(response, result.access_token, result.expires_at)
    user = await session.scalar(select(User).where(User.email == body.email.strip().lower()))
    return await profile(user, session)


@router.get("/auth/session")
async def session_profile(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return await profile(user, session)


@router.post("/auth/logout", status_code=204)
async def logout(response: Response, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    await reporter_api.logout(user, session)
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, samesite="strict",
                           secure=get_settings().app_env == "production")


@router.post("/properties", status_code=201)
async def create_property(body: PropertyInput, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    item = Property(slug=uuid4().hex, name=body.name, address=body.address, latitude=body.latitude, longitude=body.longitude)
    session.add(item)
    await session.flush()
    session.add(PropertyMembership(user_id=user.id, property_id=item.id, role="owner"))
    await session.commit()
    return await profile(user, session)


@router.patch("/properties/{property_id}")
async def update_property(property_id: int, body: PropertyInput, user: User = Depends(current_user),
                          principal: Principal = Depends(property_access), session: AsyncSession = Depends(get_session)):
    membership = await session.scalar(select(PropertyMembership).where(
        PropertyMembership.user_id == user.id, PropertyMembership.property_id == property_id))
    if membership.role != "owner":
        raise ApplicationError("FORBIDDEN", "Only the property owner may edit these details.", 403)
    item = await session.get(Property, property_id)
    item.name, item.address = body.name, body.address
    if "latitude" in body.model_fields_set or "longitude" in body.model_fields_set:
        item.latitude, item.longitude = body.latitude, body.longitude
    await session.commit()
    return await profile(user, session)


@router.get("/properties/{property_id}/cameras", response_model=list[CameraResponse])
async def cameras(principal: Principal = Depends(property_access), service: CameraService = Depends(get_camera_service)):
    return await service.list(property_ids=principal.property_ids)


@router.get("/properties/{property_id}/incidents", response_model=EventPage)
async def incidents(page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=100),
                    active_alerts: bool = Query(False),
                    status: Literal["OPEN", "ACKNOWLEDGED", "UNCLASSIFIED", "RESOLVED", "DISMISSED", "CLOSED"] | None = None,
                    severity: Literal["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None,
                    principal: Principal = Depends(property_access), session: AsyncSession = Depends(get_session)):
    statement = select(SecurityEvent).where(SecurityEvent.property_id.in_(principal.property_ids))
    if active_alerts:
        statement = statement.where(SecurityEvent.severity.in_(["HIGH", "CRITICAL"]),
            SecurityEvent.status.not_in(["RESOLVED", "DISMISSED", "CLOSED"]))
    if status is not None:
        statement = statement.where(SecurityEvent.status == status)
    if severity is not None:
        statement = statement.where(SecurityEvent.severity == severity)
    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    items = list((await session.scalars(statement.order_by(SecurityEvent.timestamp.desc(), SecurityEvent.id.desc())
                       .offset((page - 1) * page_size).limit(page_size))).all())
    return EventPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/properties/{property_id}/overview")
async def overview(property_id: int, principal: Principal = Depends(property_access), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(SecurityEvent.status, SecurityEvent.severity, func.count()).where(
        SecurityEvent.property_id == property_id).group_by(SecurityEvent.status, SecurityEvent.severity))).all()
    return {"total_incidents": sum(count for _, _, count in rows),
            "active_incidents": sum(count for status, _, count in rows if status in {"OPEN", "ACKNOWLEDGED"}),
            "critical_incidents": sum(count for status, severity, count in rows
                                      if status in {"OPEN", "ACKNOWLEDGED"} and severity.upper() == "CRITICAL")}


@router.get("/properties/{property_id}/tracks")
async def tracks(principal: Principal = Depends(property_access), service: CameraService = Depends(get_camera_service)):
    ids = {str(item.id) for item in await service.list(property_ids=principal.property_ids)}
    return {key: value for key, value in get_person_tracker().snapshot().items() if key in ids}


@router.get("/properties/{property_id}/incidents/{incident_id}", response_model=EventResponse)
async def incident(incident_id: int, principal: Principal = Depends(property_access), service: EventService = Depends(get_event_service)):
    return await service.get(incident_id, property_ids=principal.property_ids)


@router.get("/properties/{property_id}/incidents/{incident_id}/history", response_model=list[IncidentHistoryResponse])
async def history(incident_id: int, principal: Principal = Depends(property_access), service: IncidentService = Depends(get_incident_service)):
    return await service.history(incident_id, principal.property_ids)


@router.get("/properties/{property_id}/incidents/{incident_id}/evidence", response_model=list[EvidenceResponse])
async def evidence(incident_id: int, principal: Principal = Depends(property_access), service: IncidentService = Depends(get_incident_service)):
    return await service.evidence(incident_id, principal.property_ids, actor_subject=principal.subject, correlation_id=str(uuid4()))


@router.post("/properties/{property_id}/incidents/{incident_id}/commands", response_model=EventResponse)
async def command(incident_id: int, body: IncidentCommand, principal: Principal = Depends(property_access),
                  service: IncidentService = Depends(get_incident_service)):
    if "write" not in principal.scopes:
        raise ApplicationError("FORBIDDEN", "Only owners and dispatchers may change incidents.", 403)
    if await get_mutation_rate_limiter().check(principal.subject) is not None:
        raise ApplicationError("RATE_LIMITED", "Too many changes. Try again shortly.", 429)
    body.reason = body.reason.strip()
    if not body.reason:
        raise ApplicationError("INVALID_REASON", "Provide a reason for this action.", 422)
    result = await service.command(incident_id, body.command, actor_subject=principal.subject,
        property_ids=principal.property_ids, reason=body.reason, correlation_id=body.correlation_id)
    await get_event_publisher().publish(result)
    return result


@router.post("/properties/{property_id}/evidence/{evidence_id}/access")
async def evidence_access(property_id: int, evidence_id: int, principal: Principal = Depends(property_access), session: AsyncSession = Depends(get_session)):
    result = await evidence_api.grant_access(evidence_id, principal, session)
    result["url"] = result["url"].replace(f"/api/v1/evidence/{evidence_id}", f"{COOKIE_PATH}/properties/{property_id}/evidence/{evidence_id}")
    return result


@router.get("/properties/{property_id}/evidence/{evidence_id}/content")
async def evidence_content(evidence_id: int, grant: str = Query(min_length=1, max_length=4096), principal: Principal = Depends(property_access), session: AsyncSession = Depends(get_session)):
    return await evidence_api.content(evidence_id, grant, principal, session)


@router.post("/properties/{property_id}/cameras/{camera_id}/webrtc")
async def webrtc(camera_id: int, request: Request, principal: Principal = Depends(property_access), service: CameraService = Depends(get_camera_service)):
    return await frigate_api.negotiate_webrtc(camera_id, request, principal, service)


@router.get("/properties/{property_id}/cameras/webrtc-config")
async def property_webrtc_config(principal: Principal = Depends(property_access)):
    _ = principal
    return {"ice_servers": frigate_api.webrtc_ice_servers()}


def _require_camera_admin(principal: Principal) -> None:
    if "write" not in principal.scopes:
        raise ApplicationError("FORBIDDEN", "Only property owners and dispatchers may onboard or manage cameras.", 403)


@router.post("/properties/{property_id}/cameras/discover", response_model=list[DiscoveredCameraResponse])
async def discover_property_cameras(
    body: CameraDiscoveryRequest,
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    return await service.discover_cameras(body)


@router.post("/properties/{property_id}/cameras/validate", response_model=CameraValidationResponse)
async def validate_property_camera(
    body: CameraValidateRequest,
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    return await service.validate_stream(body)


@router.post("/properties/{property_id}/cameras", response_model=CameraResponse, status_code=201)
async def register_property_camera(
    property_id: int,
    body: CameraRegisterRequest,
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    if body.property_id != property_id:
        raise ApplicationError("PROPERTY_MISMATCH", "Camera property ID does not match the selected property.", 422)
    return await service.register_camera(body)


@router.patch("/properties/{property_id}/cameras/{camera_id}", response_model=CameraResponse)
async def update_property_camera(
    camera_id: int,
    body: CameraUpdateRequest,
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    return await service.update_camera(camera_id, body, property_ids=principal.property_ids)


@router.post("/properties/{property_id}/cameras/{camera_id}/reconnect", response_model=CameraReconnectResponse)
async def reconnect_property_camera(
    camera_id: int,
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    return await service.reconnect_camera(camera_id, property_ids=principal.property_ids)


@router.delete("/properties/{property_id}/cameras/{camera_id}", response_model=CameraDeleteResponse)
async def delete_property_camera(
    camera_id: int,
    remove_from_frigate: bool = Query(True),
    principal: Principal = Depends(property_access),
    service: CameraService = Depends(get_camera_service),
):
    _require_camera_admin(principal)
    return await service.remove_camera(
        camera_id, property_ids=principal.property_ids, remove_from_frigate=remove_from_frigate
    )


@router.post("/properties/{property_id}/cameras/{camera_id}/weapon-scan")
async def scan_camera_frame_for_weapons(
    property_id: int,
    camera_id: int,
    file: UploadFile = File(...),
    principal: Principal = Depends(property_access),
    session: AsyncSession = Depends(get_session),
):
    """Run the optional ONNX weapon detector on a camera frame without fabricating detections."""
    _require_camera_admin(principal)
    camera = await session.get(Camera, camera_id)
    if camera is None or camera.property_id != property_id:
        raise ApplicationError("NOT_FOUND", "Camera not found.", 404)
    settings = get_settings()
    if not settings.weapon_detection_enabled:
        return {"available": False, "reason": "WEAPON_DETECTION_ENABLED is false.", "detections": [], "event_ids": []}
    from datetime import timezone
    from app.domain.events import DetectionEvent
    from app.integrations.weapon_detector import OnnxWeaponDetector
    from app.repositories.cameras import CameraRepository
    from app.repositories.events import EventRepository
    from app.services.event_processor import EventProcessor

    image_bytes = await file.read()
    detector = OnnxWeaponDetector(settings.weapon_model_path)
    allowed = settings.parsed_weapon_detection_labels
    min_conf = settings.weapon_detection_min_confidence
    scan = await run_in_threadpool(
        detector.predict, image_bytes, allowed_labels=allowed, min_confidence=min_conf
    )
    if not scan.available:
        return {"available": False, "reason": scan.reason, "detections": [], "event_ids": []}

    processor = EventProcessor(
        session=session,
        camera_repository=CameraRepository(session),
        event_repository=EventRepository(session),
        publisher=get_event_publisher(),
        person_tracker=get_person_tracker(),
        weapon_detection_enabled=settings.weapon_detection_enabled,
        weapon_detection_labels=allowed,
        weapon_detection_min_confidence=min_conf,
    )
    event_ids: list[int] = []
    detections_out: list[dict] = []
    now = datetime.now(timezone.utc)
    for idx, pred in enumerate(scan.predictions):
        det = DetectionEvent(
            source="weapon_detector",
            source_event_id=f"weapon-{camera.id}-{uuid4().hex[:12]}",
            camera=camera.frigate_camera_name,
            object_type=pred.label,
            confidence=pred.confidence,
            timestamp=now,
            metadata={
                "source_system": "weapon_detector",
                "source_model": pred.source_model,
                "event_phase": "new",
                "lifecycle": "new",
                "bounding_box_normalized": pred.box_normalized,
                "frame_width": scan.image_width,
                "frame_height": scan.image_height,
                "track_id": f"weapon_track_{camera.id}_{idx}_{uuid4().hex[:8]}",
            },
        )
        res = await processor.process(det)
        event_ids.append(res.event.id)
        detections_out.append({
            "class": pred.label,
            "confidence": pred.confidence,
            "bounding_box": pred.box_normalized,
            "source": pred.source_model,
            "event_id": res.event.id,
        })
    return {"available": True, "reason": None, "detections": detections_out, "event_ids": event_ids}


@router.post("/properties/{property_id}/incident-replay", response_model=ReplayResult)
async def incident_replay(
    property_id: int, body: ReplayRequest, principal: Principal = Depends(property_access),
    session: AsyncSession = Depends(get_session),
) -> ReplayResult:
    """Evaluate recent camera observations without updating live state."""
    if "write" not in principal.scopes:
        raise ApplicationError("FORBIDDEN", "Operator access is required for Incident Replay.", 403)
    if body.camera_id is None:
        return compare_detections(sample_detections(), body, truncated=False, skipped=0)

    camera = await session.scalar(select(Camera.id).where(
        Camera.id == body.camera_id, Camera.property_id == property_id,
    ))
    if camera is None:
        raise ApplicationError("NOT_FOUND", "Camera not found for this property.", 404)

    payloads = (await session.scalars(select(MQTTEventInbox.payload).where(
        MQTTEventInbox.camera_id == camera, MQTTEventInbox.property_id == property_id,
        MQTTEventInbox.event_phase.in_(("new", "update", "end")),
    ).order_by(MQTTEventInbox.received_at.desc(), MQTTEventInbox.id.desc()).limit(101))).all()
    detections = []
    skipped = 0
    parser = FrigateEventParser()
    for payload in reversed(payloads[:100]):
        try:
            observation = parser.parse(payload)
            detection = FrigateDetectionAdapter.parse(payload)
            detections.append(detection.model_copy(update={"confidence": observation.confidence}))
        except ValueError:
            skipped += 1
    return compare_detections(detections, body, truncated=len(payloads) > 100, skipped=skipped)


async def require_property_owner(
    property_id: int,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    """Require an authenticated property owner for admin-scoped MQTT operations."""
    membership = await session.scalar(
        select(PropertyMembership).join(Property).where(
            PropertyMembership.user_id == user.id,
            PropertyMembership.property_id == property_id,
            PropertyMembership.active.is_(True),
            Property.active.is_(True),
        )
    )
    if membership is None or membership.role != "owner":
        raise ApplicationError(
            "FORBIDDEN",
            "Only the property owner may access MQTT reliability controls.",
            403,
        )
    return Principal(f"reporter:{user.id}", frozenset({"read", "write", "admin"}), frozenset({property_id}))


@router.get("/properties/{property_id}/mqtt/metrics")
async def property_mqtt_metrics(
    property_id: int,
    principal: Principal = Depends(require_property_owner),
) -> dict[str, object]:
    """Return MQTT reliability metrics and property-scoped inbox counts."""
    _ = principal
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        return {"status": "inbox_service_inactive", "metrics": {}, "inbox_counts": {}}

    metrics = await _mqtt_inbox_service.get_scoped_metrics([property_id])
    inbox_counts = await _mqtt_inbox_service.get_inbox_counts(property_ids=[property_id])
    return {
        "status": "active",
        "metrics": metrics,
        "inbox_counts": inbox_counts,
    }


@router.get("/properties/{property_id}/mqtt/inbox")
async def property_mqtt_inbox(
    property_id: int,
    status: Literal[
        "PENDING",
        "PROCESSING",
        "RETRY_SCHEDULED",
        "PROCESSED",
        "DUPLICATE",
        "DEAD_LETTER",
    ] | None = Query(None),
    camera_name: str | None = Query(None, max_length=255),
    received_from: datetime | None = Query(None),
    received_to: datetime | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    principal: Principal = Depends(require_property_owner),
) -> dict[str, object]:
    """List property-scoped MQTT inbox and dead-letter events for property owners."""
    _ = principal
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise ApplicationError("SERVICE_UNAVAILABLE", "MQTT inbox service is inactive", 503)

    items, total = await _mqtt_inbox_service.list_items(
        property_ids=[property_id],
        status=status,
        camera_name=camera_name,
        received_from=received_from,
        received_to=received_to,
        page=page,
        page_size=page_size,
    )
    return {
        "items": [_mqtt_inbox_service.serialize_item(item) for item in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/properties/{property_id}/mqtt/inbox/{inbox_id}/replay")
async def replay_property_mqtt_dead_letter(
    property_id: int,
    inbox_id: int,
    principal: Principal = Depends(require_property_owner),
) -> dict[str, object]:
    """Replay a single property-scoped dead-letter event for property owners."""
    _ = principal
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise ApplicationError("SERVICE_UNAVAILABLE", "MQTT inbox service is inactive", 503)

    item = await _mqtt_inbox_service.get_item(inbox_id)
    if item is None or item.status != "DEAD_LETTER":
        raise ApplicationError(
            "NOT_FOUND",
            f"Dead-letter event {inbox_id} not found or not in DEAD_LETTER status",
            404,
        )
    if item.property_id != property_id:
        raise ApplicationError(
            "FORBIDDEN",
            "Not authorized to replay events for this property",
            403,
        )
    replayed = await _mqtt_inbox_service.replay_dead_letter(inbox_id)
    if not replayed:
        raise ApplicationError(
            "NOT_FOUND",
            f"Dead-letter event {inbox_id} not found or not in DEAD_LETTER status",
            404,
        )
    return {"status": "ok", "message": f"Event {inbox_id} scheduled for replay"}


@router.post("/properties/{property_id}/mqtt/inbox/replay-dead-letters")
async def replay_all_property_mqtt_dead_letters(
    property_id: int,
    principal: Principal = Depends(require_property_owner),
) -> dict[str, object]:
    """Replay all dead-letter events belonging to the selected property."""
    _ = principal
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise ApplicationError("SERVICE_UNAVAILABLE", "MQTT inbox service is inactive", 503)

    count = await _mqtt_inbox_service.replay_all_dead_letters(property_ids=[property_id])
    return {"status": "ok", "replayed_count": count}


@router.websocket("/properties/{property_id}/stream")
async def stream(websocket: WebSocket, property_id: int):
    origin = websocket.headers.get("origin")
    if not origin or not allowed_origin(origin, str(websocket.base_url).replace("ws://", "http://").replace("wss://", "https://")):
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get(COOKIE)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token) if token else None

    async def authorize():
        async with get_session_factory()() as session:
            user = await get_reporter(credentials=credentials, session=session)
            return await property_access(property_id, user, session)

    async def authorize_location(target_property, assignment_id):
        from app.api.dispatch import can_view_assignment_location
        async with get_session_factory()() as session:
            user = await get_reporter(credentials=credentials, session=session)
            principal = await property_access(property_id, user, session)
            return await can_view_assignment_location(principal, target_property, assignment_id, session)

    queue = None
    disconnect_task = None
    message_task = None
    publisher = get_event_publisher()
    try:
        await authorize()
        await websocket.accept()
        queue = await publisher.subscribe(frozenset({property_id}), location_access=authorize_location)
        async def wait_for_disconnect():
            while True:
                if (await websocket.receive())["type"] == "websocket.disconnect":
                    return
        disconnect_task = asyncio.create_task(wait_for_disconnect())
        while True:
            message_task = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({message_task, disconnect_task}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            if disconnect_task in done:
                break
            if message_task not in done:
                message_task.cancel()
                await asyncio.gather(message_task, return_exceptions=True)
                await authorize()
                await websocket.send_json({"type": "heartbeat"})
                continue
            await authorize()
            message = message_task.result()
            if message.get('type') == 'marshal_location' and not await authorize_location(message['property_id'], message['data']['assignment_id']):
                continue
            await websocket.send_json(message)
    except ApplicationError:
        try:
            await websocket.close(code=1008)
        except (WebSocketDisconnect, RuntimeError):
            pass
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        tasks = [task for task in (message_task, disconnect_task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if queue is not None:
            await publisher.unsubscribe(queue)
