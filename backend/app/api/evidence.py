"""Short-lived, audited access to evidence in a configured media directory."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import quote
import re

import jwt
import httpx
from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, require_scope
from app.core.config import get_settings
from app.core.dependencies import get_session
from app.core.exceptions import ApplicationError
from app.models import Camera, Evidence, SecurityEvent
from app.models.operations import AuditRecord
from app.services.reporter_media import event_media
from app.services.snapshot_selection import FRIGATE_IDENTIFIER, recording_snapshot_time

router = APIRouter(prefix="/evidence", tags=["evidence"])


def frigate_snapshot(evidence, incident) -> bool:
    return (evidence.type.upper() == "SNAPSHOT" and bool(incident.frigate_event_id)
            and (evidence.file_path.startswith("/api/v1/frigate/cameras/")
                 or evidence.file_path == f"frigate://events/{incident.frigate_event_id}/snapshot"
                 or bool(frigate_recording_frame(evidence, incident))))


def frigate_clip(evidence, incident) -> bool:
    return (evidence.type.upper() == "CLIP" and bool(incident.frigate_event_id)
            and evidence.file_path == f"frigate://events/{incident.frigate_event_id}/clip")


def frigate_recording_frame(evidence, incident) -> str | None:
    if evidence.type.upper() == "SNAPSHOT":
        return recording_snapshot_time(evidence.file_path, incident.frigate_event_id)
    return None


def media_path(reference: str) -> Path:
    root = get_settings().evidence_root
    if not root:
        raise ApplicationError("MEDIA_NOT_CONFIGURED", "Evidence storage is not configured.", 503)
    base = Path(root).resolve()
    path = (base / reference).resolve()
    if not path.is_relative_to(base):
        raise ApplicationError("MEDIA_NOT_FOUND", "Evidence media is unavailable.", 404)
    if not path.is_file():
        # Legacy camera references were relative to Frigate's media directory.
        # Keep them compatible with the isolated read-only camera mount.
        camera_path = (base / "camera" / reference).resolve()
        if camera_path.is_relative_to(base / "camera") and camera_path.is_file():
            path = camera_path
        else:
            raise ApplicationError("MEDIA_NOT_FOUND", "Evidence media is unavailable.", 404)
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".mp4", ".webm"}:
        raise ApplicationError("MEDIA_NOT_FOUND", "Evidence media is unavailable.", 404)
    return path


async def lookup(session, evidence_id, property_ids):
    statement = select(Evidence, SecurityEvent).join(SecurityEvent, Evidence.event_id == SecurityEvent.id).where(Evidence.id == evidence_id)
    if property_ids is not None:
        statement = statement.where(SecurityEvent.property_id.in_(property_ids))
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        raise ApplicationError("EVIDENCE_NOT_FOUND", "The requested evidence does not exist.", 404)
    return row


async def audit(session, evidence, incident, actor, action):
    session.add(AuditRecord(
        property_id=incident.property_id, actor_subject=actor, action=action,
        resource_type="evidence", resource_id=str(evidence.id),
        correlation_id=str(uuid4()), details={},
    ))
    await session.commit()


@router.post("/{evidence_id}/access")
async def grant_access(
    evidence_id: int,
    principal: Principal = Depends(require_scope("read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    evidence, incident = await lookup(session, evidence_id, principal.property_ids)
    if not frigate_snapshot(evidence, incident) and not frigate_clip(evidence, incident):
        media_path(evidence.file_path)
    settings = get_settings()
    if len(settings.jwt_secret) < 32:
        raise ApplicationError("MEDIA_NOT_CONFIGURED", "Evidence signing is not configured.", 503)
    expires = datetime.now(timezone.utc) + timedelta(seconds=60)
    token = jwt.encode({
        "sub": principal.subject, "aud": "evidence-playback", "exp": expires,
        "evidence_id": evidence.id, "property_id": incident.property_id,
    }, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    await audit(session, evidence, incident, principal.subject, "EVIDENCE_ACCESS_GRANTED")
    return {"url": f"/api/v1/evidence/{evidence_id}/content?grant={token}", "expires_at": expires.isoformat()}


@router.get("/{evidence_id}/content")
async def content(
    evidence_id: int,
    grant: str = Query(min_length=1, max_length=4096),
    principal: Principal = Depends(require_scope("read")),
    session: AsyncSession = Depends(get_session),
):
    settings = get_settings()
    if len(settings.jwt_secret) < 32:
        raise ApplicationError("MEDIA_NOT_CONFIGURED", "Evidence signing is not configured.", 503)
    try:
        claims = jwt.decode(grant, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                            audience="evidence-playback", options={"require": ["exp", "sub", "aud", "evidence_id", "property_id"]})
        if claims["sub"] != principal.subject or claims["evidence_id"] != evidence_id:
            raise ValueError("Grant binding mismatch")
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise ApplicationError("INVALID_MEDIA_GRANT", "The evidence grant is invalid or expired.", 401) from None
    evidence, incident = await lookup(session, evidence_id, principal.property_ids)
    if claims["property_id"] != incident.property_id:
        raise ApplicationError("INVALID_MEDIA_GRANT", "The evidence grant is invalid.", 401)
    return await serve_evidence(evidence, incident, principal, session)


async def frigate_snapshot_bytes(incident):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", incident.frigate_event_id or ""):
        raise ApplicationError("MEDIA_NOT_FOUND", "Recorded evidence is unavailable.", 404)
    return await read_frigate_image(
        f"/api/events/{quote(incident.frigate_event_id, safe='')}/snapshot.jpg", b"\xff\xd8"
    )


async def read_frigate_image(path: str, signature: bytes) -> bytes:
    settings = get_settings()
    data = bytearray()
    try:
        async with httpx.AsyncClient(timeout=10, verify=settings.frigate_verify_ssl) as client:
            if settings.frigate_username and settings.frigate_password:
                login = await client.post(f"{settings.frigate_url.rstrip('/')}/api/login",
                    json={"user": settings.frigate_username, "password": settings.frigate_password})
                login.raise_for_status()
            async with client.stream("GET", f"{settings.frigate_url.rstrip('/')}{path}") as result:
                if result.status_code == 404:
                    raise ApplicationError("MEDIA_NOT_FOUND", "This snapshot is no longer available in Frigate.", 404)
                result.raise_for_status()
                async for chunk in result.aiter_bytes(chunk_size=65536):
                    if len(data) + len(chunk) > 16 * 1024 * 1024:
                        raise ApplicationError("MEDIA_TOO_LARGE", "The camera snapshot exceeds the size limit.", 413)
                    data.extend(chunk)
    except httpx.HTTPError:
        raise ApplicationError("MEDIA_UNAVAILABLE", "The snapshot service is unavailable. Try again shortly.", 502) from None
    if not data.startswith(signature):
        raise ApplicationError("INVALID_MEDIA", "Frigate did not return a valid snapshot.", 502)
    return bytes(data)


async def frigate_recording_frame_bytes(evidence, incident, session, frame_time: str) -> bytes:
    camera_name = await session.scalar(select(Camera.frigate_camera_name).where(
        Camera.id == incident.camera_id, Camera.property_id == incident.property_id
    ))
    captured_camera = (evidence.evidence_metadata or {}).get("frigate_camera_name")
    if not FRIGATE_IDENTIFIER.fullmatch(camera_name or "") or camera_name != captured_camera:
        raise ApplicationError("MEDIA_NOT_FOUND", "The original incident camera is unavailable.", 404)
    # PNG is supported by both Frigate 0.13 and newer releases.
    return await read_frigate_image(
        f"/api/{quote(camera_name, safe='')}/recordings/{frame_time}/snapshot.png",
        b"\x89PNG\r\n\x1a\n",
    )


async def serve_evidence(evidence, incident, principal, session):
    """Serve an already authorized evidence record; callers validate their grant."""
    if frigate_clip(evidence, incident):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", incident.frigate_event_id or ""):
            raise ApplicationError("MEDIA_NOT_FOUND", "Recorded evidence is unavailable.", 404)
        await audit(session, evidence, incident, principal.subject, "EVIDENCE_CONTENT_ACCESSED")
        return await event_media(incident, "clip", None)
    if frigate_snapshot(evidence, incident):
        frame_time = frigate_recording_frame(evidence, incident)
        if frame_time:
            content = await frigate_recording_frame_bytes(evidence, incident, session, frame_time)
            media_type = "image/png"
        else:
            content = await frigate_snapshot_bytes(incident)
            media_type = "image/jpeg"
        await audit(session, evidence, incident, principal.subject, "EVIDENCE_CONTENT_ACCESSED")
        return Response(content, media_type=media_type, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})
    path = media_path(evidence.file_path)
    await audit(session, evidence, incident, principal.subject, "EVIDENCE_CONTENT_ACCESSED")
    return FileResponse(path, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})
