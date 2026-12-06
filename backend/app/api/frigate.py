"""Proxy Frigate camera media and WebRTC signaling."""

from datetime import datetime
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.core.auth import Principal, require_scope
from app.core.config import get_settings
from app.core.dependencies import get_camera_service
from app.services.camera_service import CameraService

router = APIRouter(prefix="/frigate", tags=["frigate"])

_frigate_token: str | None = None


@router.get("/cameras/{camera_name}/snapshot", summary="Get the latest Frigate snapshot")
async def latest_snapshot(
    camera_name: str,
    principal: Principal = Depends(require_scope("read")),
    service: CameraService = Depends(get_camera_service),
) -> Response:
    """Return the latest JPEG without exposing Frigate directly to the browser."""

    camera = await service.get_by_frigate_name(camera_name, principal.property_ids)
    settings = get_settings()
    base_url = settings.frigate_url.rstrip("/")
    try:
        async with httpx.AsyncClient(
            timeout=5, verify=settings.frigate_verify_ssl
        ) as client:
            global _frigate_token
            if _frigate_token:
                client.cookies.set("frigate_token", _frigate_token)
            elif settings.frigate_username and settings.frigate_password:
                login = await client.post(
                    f"{base_url}/api/login",
                    json={
                        "user": settings.frigate_username,
                        "password": settings.frigate_password,
                    },
                )
                login.raise_for_status()
                _frigate_token = client.cookies.get("frigate_token")

            url = f"{base_url}/api/{camera.frigate_camera_name}/latest.jpg"
            response = await client.get(url)
            if response.status_code == 401 and settings.frigate_username and settings.frigate_password:
                _frigate_token = None
                login = await client.post(
                    f"{base_url}/api/login",
                    json={
                        "user": settings.frigate_username,
                        "password": settings.frigate_password,
                    },
                )
                login.raise_for_status()
                _frigate_token = client.cookies.get("frigate_token")
                response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Frigate snapshot unavailable") from error

    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def webrtc_ice_servers() -> list[dict[str, object]]:
    """Return configured STUN/TURN server definitions for browser/mobile ICE."""
    settings = get_settings()
    servers: list[dict[str, object]] = []
    urls = [item.strip() for item in settings.webrtc_ice_servers.split(",") if item.strip()]
    for url in urls:
        entry: dict[str, object] = {"urls": url}
        if url.startswith(("turn:", "turns:")) and settings.webrtc_turn_username:
            entry["username"] = settings.webrtc_turn_username
            entry["credential"] = settings.webrtc_turn_credential
        servers.append(entry)
    return servers


@router.get("/webrtc-config", summary="Return non-secret ICE server configuration for WebRTC")
async def get_webrtc_config(
    principal: Principal = Depends(require_scope("read")),
) -> dict[str, object]:
    """Expose sanitized STUN/TURN entries only to authenticated principals."""
    _ = principal
    return {"ice_servers": webrtc_ice_servers()}


@router.post(
    "/cameras/{camera_id}/webrtc",
    summary="Negotiate a WebRTC stream for a camera",
    response_class=Response,
)
async def negotiate_webrtc(
    camera_id: int,
    request: Request,
    principal: Principal = Depends(require_scope("read")),
    service: CameraService = Depends(get_camera_service),
) -> Response:
    """Proxy SDP negotiation to Frigate after validating camera access."""
    camera = await service.get(camera_id, property_ids=principal.property_ids)
    return await proxy_webrtc(camera, request)


async def proxy_webrtc(camera, request: Request) -> Response:
    """Shared transport; callers must authorize the camera before calling."""
    if not camera.enabled:
        raise HTTPException(status_code=409, detail="Camera is disabled")
    if request.headers.get("content-type", "application/sdp").split(";")[0].strip().lower() != "application/sdp":
        raise HTTPException(status_code=415, detail="An application/sdp offer is required")

    offer = b""
    async for chunk in request.stream():
        offer += chunk
        if len(offer) > 256_000:
            raise HTTPException(status_code=400, detail="A valid SDP offer is required")
    if not offer or len(offer) > 256_000:
        raise HTTPException(status_code=400, detail="A valid SDP offer is required")

    settings = get_settings()
    base_url = settings.go2rtc_url.rstrip("/")
    url = f"{base_url}/api/webrtc"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                url,
                params={"src": camera.frigate_camera_name},
                content=offer,
                headers={"Content-Type": "application/sdp"},
            )
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/sdp":
                raise HTTPException(status_code=502, detail="Invalid WebRTC negotiation response")
    except httpx.HTTPStatusError as error:
        raise HTTPException(status_code=502, detail="Frigate WebRTC negotiation failed") from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Frigate WebRTC negotiation unavailable") from error

    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get("content-type", "application/sdp"),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/mqtt-metrics", summary="Return MQTT reliable ingestion and inbox metrics")
async def get_mqtt_metrics(
    principal: Principal = Depends(require_scope("read")),
) -> dict[str, object]:
    """Expose MQTT metrics and inbox backlog to authenticated principals."""
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        return {"status": "inbox_service_inactive", "metrics": {}, "inbox_counts": {}}

    if principal.property_ids is None:
        metrics = {"scope": "global", **_mqtt_inbox_service.metrics.to_dict()}
        inbox_counts = await _mqtt_inbox_service.get_inbox_counts(property_ids=None)
    else:
        target_property_ids = list(principal.property_ids)
        metrics = await _mqtt_inbox_service.get_scoped_metrics(target_property_ids)
        inbox_counts = await _mqtt_inbox_service.get_inbox_counts(
            property_ids=target_property_ids
        )
    return {
        "status": "active",
        "metrics": metrics,
        "inbox_counts": inbox_counts,
    }


@router.get("/inbox", summary="List MQTT inbox and dead-letter events")
async def list_inbox_events(
    property_id: int | None = Query(None, description="Optional property ID filter"),
    status: Literal[
        "PENDING",
        "PROCESSING",
        "RETRY_SCHEDULED",
        "PROCESSED",
        "DUPLICATE",
        "DEAD_LETTER",
    ] | None = Query(None, description="Optional inbox status filter"),
    camera_name: str | None = Query(None, max_length=255, description="Optional camera name filter"),
    received_from: datetime | None = Query(None, description="Optional ISO lower bound for received_at"),
    received_to: datetime | None = Query(None, description="Optional ISO upper bound for received_at"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(25, ge=1, le=100, description="Items per page (max 100)"),
    principal: Principal = Depends(require_scope("admin")),
) -> dict[str, object]:
    """Admin-only paginated listing of MQTT inbox and dead-letter items with property scoping."""
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise HTTPException(status_code=503, detail="MQTT inbox service is inactive")

    if principal.property_ids is not None:
        if property_id is not None and property_id not in principal.property_ids:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Not authorized to view inbox events for this property",
            )
        target_property_ids = (
            [property_id] if property_id is not None else list(principal.property_ids)
        )
    else:
        target_property_ids = [property_id] if property_id is not None else None

    items, total = await _mqtt_inbox_service.list_items(
        property_ids=target_property_ids,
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


@router.post("/inbox/{inbox_id}/replay", summary="Replay a specific dead-letter event")
async def replay_dead_letter_event(
    inbox_id: int,
    principal: Principal = Depends(require_scope("admin")),
) -> dict[str, object]:
    """Admin-only replay of a dead-letter event with property scoping."""
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise HTTPException(status_code=503, detail="MQTT inbox service is inactive")

    item = await _mqtt_inbox_service.get_item(inbox_id)
    if item is None or item.status != "DEAD_LETTER":
        raise HTTPException(
            status_code=404,
            detail=f"Dead-letter event {inbox_id} not found or not in DEAD_LETTER status",
        )

    if principal.property_ids is not None:
        if item.property_id is None or item.property_id not in principal.property_ids:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Not authorized to replay events for this property",
            )

    replayed = await _mqtt_inbox_service.replay_dead_letter(inbox_id)
    if not replayed:
        raise HTTPException(
            status_code=404,
            detail=f"Dead-letter event {inbox_id} not found or not in DEAD_LETTER status",
        )
    return {"status": "ok", "message": f"Event {inbox_id} scheduled for replay"}


@router.post("/inbox/replay-dead-letters", summary="Replay all dead-letter events")
async def replay_all_dead_letters(
    property_id: int | None = Query(None, description="Optional property ID filter"),
    principal: Principal = Depends(require_scope("admin")),
) -> dict[str, object]:
    """Admin-only batch replay of dead-letter events with property scoping."""
    from app.main import _mqtt_inbox_service
    if _mqtt_inbox_service is None:
        raise HTTPException(status_code=503, detail="MQTT inbox service is inactive")

    if principal.property_ids is not None:
        if property_id is not None and property_id not in principal.property_ids:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Not authorized to replay events for this property",
            )
        target_property_ids = [property_id] if property_id is not None else list(principal.property_ids)
    else:
        target_property_ids = [property_id] if property_id is not None else None

    count = await _mqtt_inbox_service.replay_all_dead_letters(property_ids=target_property_ids)
    return {"status": "ok", "replayed_count": count}
