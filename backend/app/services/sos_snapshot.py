"""Capture optional, private camera evidence after an SOS has been committed."""
import asyncio
from io import BytesIO
import logging
from urllib.parse import quote

import httpx
from sqlalchemy import select
from starlette.datastructures import Headers, UploadFile

from app.core.config import get_settings
from app.database.database import get_session_factory
from app.models import Camera, User

logger = logging.getLogger(__name__)


async def _fetch_snapshot(client, camera_name, limit):
    async with client.stream("GET", f"/api/{quote(camera_name, safe='')}/latest.jpg") as response:
        response.raise_for_status()
        content = bytearray()
        async for chunk in response.aiter_bytes():
            if len(content) + len(chunk) > limit:
                return None
            content.extend(chunk)
        if content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9"):
            return bytes(content)
        return None


async def attach_sos_snapshot(property_id: int, incident_id: int, owner_id: int) -> None:
    from app.api.reporter import upload_reporter_evidence

    settings = get_settings()
    if settings.evidence_storage == "local" and not settings.evidence_root:
        return
    try:
        factory = get_session_factory()
        async with factory() as session:
            cameras = (await session.scalars(select(Camera.frigate_camera_name).where(
                Camera.property_id == property_id, Camera.enabled.is_(True),
            ).order_by(Camera.id).limit(3))).all()
        if not cameras:
            return

        async with asyncio.timeout(8), httpx.AsyncClient(
            base_url=settings.frigate_url.rstrip("/"), timeout=2,
            verify=settings.frigate_verify_ssl, trust_env=False,
        ) as client:
            if settings.frigate_username and settings.frigate_password:
                login = await client.post("/api/login", json={
                    "user": settings.frigate_username, "password": settings.frigate_password,
                })
                login.raise_for_status()
            for camera in cameras:
                try:
                    snapshot = await _fetch_snapshot(client, camera, settings.reporter_evidence_max_bytes)
                except httpx.HTTPError:
                    continue
                if snapshot:
                    break
            else:
                return

        async with factory() as session:
            user = await session.get(User, owner_id)
            if user is None or not user.active:
                return
            photo = UploadFile(BytesIO(snapshot), filename="SOS camera snapshot.jpg",
                               headers=Headers({"content-type": "image/jpeg"}))
            await upload_reporter_evidence(incident_id, photo, f"sos-auto-snapshot:{incident_id}", user, session)
    except Exception as error:
        logger.warning("SOS %s snapshot could not be attached (%s)", incident_id, type(error).__name__)
