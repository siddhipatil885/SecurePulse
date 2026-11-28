"""Property-scoped camera access and audited owner decisions. No dispatch."""
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, Response, Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.dependencies import get_session
from app.core.dependencies import get_mutation_rate_limiter
from app.core.dependencies import get_event_publisher
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.exceptions import ApplicationError
from app.core.reporter_auth import (get_reporter, hash_password, issue_token,
                                    require_reporter_auth_enabled, verify_password)
from app.models import Alert, Camera, Property, PropertyMembership, SecurityEvent, User
from app.schemas.reporter import (LoginRequest, PropertyAccess, ReporterCamera, ReporterEvent,
    ReporterEventPage, ReporterProfile, ReporterSummary, TokenResponse,
    FalseAlarmRequest, IncidentReportRequest, IncidentReportResponse)
from app.models.operations import IncidentStatusHistory
from app.api.frigate import proxy_webrtc
from app.services.reporter_media import camera_health, event_media
from app.services import reporter_commands

def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["reporter"], dependencies=[Depends(private_response)])
_dummy_hash = hash_password("unknown-account-timing-comparison")


@router.post("/auth/login", response_model=TokenResponse, dependencies=[Depends(require_reporter_auth_enabled)])
async def login(body: LoginRequest, response: Response, session: AsyncSession = Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    user = await session.scalar(select(User).where(
        User.email == body.email.strip().lower()).with_for_update())
    valid = await run_in_threadpool(verify_password, body.password, (user.password_hash if user else None) or _dummy_hash)
    now = datetime.now(timezone.utc)
    locked = user and user.locked_until and user.locked_until.replace(tzinfo=timezone.utc) > now
    if not user or not user.active or not user.password_hash or not valid or locked:
        if user and not locked:
            user.failed_attempts += 1
            if user.failed_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
                user.failed_attempts = 0
            await session.commit()
        raise ApplicationError("INVALID_CREDENTIALS", "Unable to sign in. Check your credentials or try again later.", 401)
    user.failed_attempts = 0
    user.locked_until = None
    token, expires = issue_token(user)
    await session.commit()
    return TokenResponse(access_token=token, expires_at=expires)


@router.get("/auth/me", response_model=ReporterProfile)
async def me(user: User = Depends(get_reporter), session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Property, PropertyMembership.role).join(
        PropertyMembership, PropertyMembership.property_id == Property.id
    ).where(PropertyMembership.user_id == user.id, PropertyMembership.active.is_(True),
            Property.active.is_(True), PropertyMembership.role.in_(["owner", "reporter"])).order_by(Property.id))).all()
    return ReporterProfile(id=user.id, email=user.email, name=user.display_name or "",
        properties=[PropertyAccess(id=p.id, name=p.name, role=role) for p, role in rows])


@router.post("/auth/logout", status_code=204)
async def logout(user: User = Depends(get_reporter), session: AsyncSession = Depends(get_session)):
    await session.execute(update(User).where(User.id == user.id).values(
        token_version=User.token_version + 1))
    await session.commit()
    return Response(status_code=204)


async def allowed_property(property_id: int = Query(ge=1), user: User = Depends(get_reporter),
                           session: AsyncSession = Depends(get_session)) -> int:
    membership = await session.scalar(select(PropertyMembership).join(Property).where(
        PropertyMembership.user_id == user.id,
        PropertyMembership.property_id == property_id,
        PropertyMembership.active.is_(True),
        Property.active.is_(True),
    ))
    if membership is None or membership.role not in {"owner", "reporter"}:
        raise ApplicationError("FORBIDDEN", "You do not have access to this property.", 403)
    return property_id


def camera_ids(property_id: int):
    return select(Camera.id).where(Camera.property_id == property_id)


@router.get("/reporter/cameras", response_model=list[ReporterCamera])
async def cameras(property_id: int = Depends(allowed_property), session: AsyncSession = Depends(get_session)):
    items = (await session.scalars(select(Camera).where(Camera.property_id == property_id).order_by(Camera.id))).all()
    return await camera_health(items)


@router.get("/reporter/cameras/{camera_id}", response_model=ReporterCamera)
async def camera(camera_id: int, property_id: int = Depends(allowed_property), session: AsyncSession = Depends(get_session)):
    result = await session.scalar(select(Camera).where(Camera.id == camera_id, Camera.id.in_(camera_ids(property_id))))
    if result is None:
        raise ApplicationError("NOT_FOUND", "Camera not found.", 404)
    return (await camera_health([result]))[0]


@router.get("/reporter/events", response_model=ReporterEventPage)
async def events(property_id: int = Depends(allowed_property), page: int = Query(1, ge=1),
                 page_size: int = Query(20, ge=1, le=100), session: AsyncSession = Depends(get_session)):
    permitted = (SecurityEvent.camera_id.in_(camera_ids(property_id))) & (SecurityEvent.property_id == property_id)
    total = await session.scalar(select(func.count()).select_from(SecurityEvent).where(permitted))
    items = (await session.scalars(select(SecurityEvent).where(permitted).order_by(
        SecurityEvent.timestamp.desc(), SecurityEvent.id.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return ReporterEventPage(items=items, total=total or 0, page=page, page_size=page_size)


async def authorized_event(session, event_id, property_id, *, lock=False):
    statement = select(SecurityEvent).where(SecurityEvent.id == event_id,
        SecurityEvent.property_id == property_id, SecurityEvent.camera_id.in_(camera_ids(property_id)))
    if lock:
        statement = statement.with_for_update()
    result = await session.scalar(statement)
    if result is None:
        raise ApplicationError("NOT_FOUND", "Alert not found.", 404)
    return result


async def event_view(session, result, user):
    camera_record = await session.get(Camera, result.camera_id)
    property_record = await session.get(Property, result.property_id)
    membership = await session.scalar(select(PropertyMembership).where(
        PropertyMembership.user_id == user.id, PropertyMembership.property_id == result.property_id,
        PropertyMembership.active.is_(True)))
    history = await session.scalar(select(IncidentStatusHistory).where(
        IncidentStatusHistory.security_event_id == result.id,
        IncidentStatusHistory.new_status.in_(["DISMISSED", "CONFIRMED"]),
    ).order_by(IncidentStatusHistory.occurred_at.desc(), IncidentStatusHistory.id.desc()).limit(1))
    data = ReporterEvent.model_validate(result)
    data.camera_name = camera_record.name
    data.property_name = property_record.name
    data.can_verify = bool(membership and membership.role == "owner" and result.status in reporter_commands.REVIEWABLE)
    data.has_snapshot = bool(result.frigate_event_id and (result.event_metadata or {}).get("has_snapshot"))
    data.has_clip = bool(result.frigate_event_id and (result.event_metadata or {}).get("has_clip"))
    data.verified_at = history.occurred_at if history else None
    data.verified_by = history.actor_subject if history else None
    return data


@router.get("/reporter/events/{event_id}", response_model=ReporterEvent)
async def event(event_id: int, property_id: int = Depends(allowed_property),
                user: User = Depends(get_reporter), session: AsyncSession = Depends(get_session)):
    result = await authorized_event(session, event_id, property_id)
    return await event_view(session, result, user)


async def owner_property(property_id: int = Depends(allowed_property), user: User = Depends(get_reporter),
                         session: AsyncSession = Depends(get_session),
                         limiter: SlidingWindowRateLimiter = Depends(get_mutation_rate_limiter)):
    # Serialize a user's mutation retries across cameras/events without new tables.
    await session.scalar(select(User.id).where(User.id == user.id).with_for_update())
    role = await session.scalar(select(PropertyMembership.role).where(
        PropertyMembership.user_id == user.id, PropertyMembership.property_id == property_id,
        PropertyMembership.active.is_(True)))
    if role != "owner":
        raise ApplicationError("FORBIDDEN", "Only a property owner can verify or report an incident.", 403)
    retry_after = await limiter.check(f"reporter:{user.id}")
    if retry_after is not None:
        raise ApplicationError("RATE_LIMITED", "Please wait before submitting another decision.", 429,
                               {"Retry-After": str(retry_after)})
    return property_id


@router.post("/reporter/cameras/{camera_id}/webrtc")
async def reporter_webrtc(camera_id: int, request: Request,
                          property_id: int = Depends(allowed_property), session: AsyncSession = Depends(get_session)):
    result = await session.scalar(select(Camera).where(Camera.id == camera_id, Camera.property_id == property_id))
    if result is None:
        raise ApplicationError("NOT_FOUND", "Camera not found.", 404)
    return await proxy_webrtc(result, request)


@router.get("/reporter/events/{event_id}/media/{kind}")
async def reporter_event_media(event_id: int, kind: str, request: Request,
                               property_id: int = Depends(allowed_property), session: AsyncSession = Depends(get_session)):
    if kind not in {"snapshot", "clip"}:
        raise ApplicationError("NOT_FOUND", "Media not found.", 404)
    result = await authorized_event(session, event_id, property_id)
    return await event_media(result, kind, request.headers.get("range"))


@router.post("/reporter/events/{event_id}/false-alarm", response_model=ReporterEvent)
async def false_alarm(event_id: int, body: FalseAlarmRequest,
                      property_id: int = Depends(owner_property), user: User = Depends(get_reporter),
                      session: AsyncSession = Depends(get_session)):
    result = await authorized_event(session, event_id, property_id, lock=True)
    await reporter_commands.dismiss(session, result, user, body)
    await get_event_publisher().publish(result)
    return await event_view(session, result, user)


@router.post("/reporter/incidents", response_model=IncidentReportResponse)
async def report_incident(body: IncidentReportRequest,
                          property_id: int = Depends(owner_property), user: User = Depends(get_reporter),
                          session: AsyncSession = Depends(get_session)):
    result = await reporter_commands.report(session, property_id, user, body)
    incident = await session.get(SecurityEvent, result["incident_id"])
    await get_event_publisher().publish(incident)
    return result


@router.get("/reporter/summary", response_model=ReporterSummary)
async def summary(property_id: int = Depends(allowed_property), session: AsyncSession = Depends(get_session)):
    ids = camera_ids(property_id)
    camera_rows = (await session.scalars(select(Camera).where(Camera.property_id == property_id))).all()
    health = await camera_health(camera_rows)
    connected = None if any(item["connection_status"] == "unknown" for item in health) else sum(item["connection_status"] == "online" for item in health)
    events_count = await session.scalar(select(func.count()).select_from(SecurityEvent).where(SecurityEvent.property_id == property_id, SecurityEvent.camera_id.in_(ids)))
    active_alerts = await session.scalar(select(func.count()).select_from(Alert).where(Alert.camera_id.in_(ids), Alert.status == "ACTIVE"))
    confirmed = await session.scalar(select(func.count()).select_from(SecurityEvent).where(SecurityEvent.property_id == property_id, SecurityEvent.status == "CONFIRMED"))
    return ReporterSummary(camera_count=len(camera_rows), event_count=events_count or 0,
                           active_alert_count=active_alerts or 0, connected_camera_count=connected,
                           active_incident_count=confirmed or 0)
