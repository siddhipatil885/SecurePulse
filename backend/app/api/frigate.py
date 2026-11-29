"""Proxy Frigate camera media and WebRTC signaling."""

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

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
