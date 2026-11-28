"""Read-only, authenticated Frigate observations and event-specific media."""

import math
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from fastapi.responses import StreamingResponse

from app.core.config import get_settings
from app.core.exceptions import ApplicationError


@asynccontextmanager
async def frigate_client():
    settings = get_settings()
    async with httpx.AsyncClient(base_url=settings.frigate_url.rstrip("/"),
                                 timeout=15, verify=settings.frigate_verify_ssl,
                                 follow_redirects=False) as client:
        if settings.frigate_username and settings.frigate_password:
            login = await client.post("/api/login", json={
                "user": settings.frigate_username, "password": settings.frigate_password,
            })
            login.raise_for_status()
        yield client


async def camera_health(cameras):
    """Never infer a working connection from registration or old observations."""
    stats = {}
    observed_at = None
    if any(camera.enabled for camera in cameras):
        try:
            async with frigate_client() as client:
                response = await client.get("/api/stats", timeout=3)
                response.raise_for_status()
                body = response.json()
                stats = body.get("cameras", {})
                if not isinstance(stats, dict):
                    stats = {}
                observed_at = datetime.now(timezone.utc)
                service = body.get("service", {})
                if isinstance(service, dict) and "last_updated" in service:
                    updated = service["last_updated"]
                    if (not isinstance(updated, (int, float)) or isinstance(updated, bool)
                            or not math.isfinite(updated)
                            or not -30 <= observed_at.timestamp() - updated <= 120):
                        stats = {}
                    else:
                        observed_at = datetime.fromtimestamp(updated, timezone.utc)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
    results = []
    for camera in cameras:
        observation = stats.get(camera.frigate_camera_name, {})
        fps = observation.get("camera_fps") if isinstance(observation, dict) else None
        valid = isinstance(fps, (int, float)) and not isinstance(fps, bool) and math.isfinite(fps) and fps >= 0
        status = "disabled" if not camera.enabled else (
            ("online" if fps > 0 else "offline") if valid else "unknown")
        results.append({"id": camera.id, "name": camera.name, "location": camera.location,
                        "enabled": camera.enabled, "property_id": camera.property_id,
                        "connection_status": status,
                        "status_observed_at": observed_at if valid else None})
    return results


async def event_media(event, kind: str, range_header: str | None):
    """Only fixed Frigate event paths; no arbitrary URL or latest-camera fallback."""
    source_id = event.frigate_event_id
    if not source_id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", source_id):
        raise ApplicationError("MEDIA_NOT_FOUND", "No recorded media is available.", 404)
    path = f"/api/events/{quote(source_id, safe='')}/{'snapshot.jpg' if kind == 'snapshot' else 'clip.mp4'}"
    headers = {}
    if range_header and kind == "clip":
        if not re.fullmatch(r"bytes=(\d+-\d*|-\d+)", range_header):
            raise ApplicationError("INVALID_RANGE", "A single byte range is required.", 416)
        headers["Range"] = range_header
    context = frigate_client()
    client = None
    upstream = None
    try:
        client = await context.__aenter__()
        upstream = await client.send(client.build_request("GET", path, headers=headers), stream=True)
        if upstream.status_code in {404, 416}:
            raise ApplicationError("MEDIA_NOT_FOUND", "Recorded media is unavailable or expired.", upstream.status_code)
        upstream.raise_for_status()
        expected = "image/jpeg" if kind == "snapshot" else "video/mp4"
        if upstream.headers.get("content-type", "").split(";")[0] != expected:
            raise ApplicationError("MEDIA_UNAVAILABLE", "The recording service returned invalid media.", 502)
        limit = 8 * 1024 * 1024 if kind == "snapshot" else 256 * 1024 * 1024
        if int(upstream.headers.get("content-length", "0")) > limit:
            raise ApplicationError("MEDIA_TOO_LARGE", "The recording exceeds the playback limit.", 413)
        output_headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        for key in ("content-range", "accept-ranges", "content-length"):
            if key in upstream.headers:
                output_headers[key] = upstream.headers[key]
    except Exception as error:
        if upstream is not None:
            await upstream.aclose()
        if client is not None:
            await context.__aexit__(None, None, None)
        if isinstance(error, ApplicationError):
            raise
        raise ApplicationError("MEDIA_UNAVAILABLE", "The recording service is unavailable.", 502) from None

    async def chunks():
        size = 0
        try:
            async for chunk in upstream.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise RuntimeError("Media response exceeds playback limit")
                yield chunk
        finally:
            await upstream.aclose()
            await context.__aexit__(None, None, None)

    return StreamingResponse(chunks(), status_code=upstream.status_code,
                             media_type=expected, headers=output_headers)
