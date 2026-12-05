"""Short-lived live Frigate health projection and runtime recovery tracking."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import math
from time import monotonic

import httpx

_cache: dict[tuple, tuple[float, dict]] = {}
_lock = asyncio.Lock()
_runtime_state: dict[str, dict[str, object]] = {}


def _finite_float(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


async def _fetch_frigate_camera_stats(settings) -> dict:
    key = (
        settings.frigate_url,
        settings.frigate_username,
        settings.frigate_password,
        settings.frigate_verify_ssl,
    )
    async with _lock:
        cached = _cache.get(key)
        if not cached or monotonic() - cached[0] >= 5:
            stats: dict = {}
            try:
                async with httpx.AsyncClient(
                    timeout=3, verify=settings.frigate_verify_ssl, trust_env=False
                ) as client:
                    if settings.frigate_username and settings.frigate_password:
                        response = await client.post(
                            settings.frigate_url.rstrip("/") + "/api/login",
                            json={
                                "user": settings.frigate_username,
                                "password": settings.frigate_password,
                            },
                        )
                        response.raise_for_status()
                    response = await client.get(settings.frigate_url.rstrip("/") + "/api/stats")
                    response.raise_for_status()
                    payload = response.json()
                    if isinstance(payload, dict) and isinstance(payload.get("cameras"), dict):
                        stats = payload["cameras"]
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                pass
            if len(_cache) > 8:
                _cache.clear()
            _cache[key] = (monotonic(), stats)
        return _cache[key][1]


def record_reconnection_attempt(frigate_camera_name: str) -> int:
    """Increment and return tracked reconnection attempts for a camera."""
    entry = _runtime_state.setdefault(
        frigate_camera_name,
        {
            "last_status": "unknown",
            "last_successful_frame_at": None,
            "reconnection_attempts": 0,
            "decoding_errors": 0,
        },
    )
    entry["reconnection_attempts"] = int(entry.get("reconnection_attempts", 0)) + 1
    return int(entry["reconnection_attempts"])


def reset_camera_runtime_state(frigate_camera_name: str) -> None:
    """Clear tracked runtime health state when a camera is removed."""
    _runtime_state.pop(frigate_camera_name, None)


def clear_health_cache() -> None:
    """Clear short-lived Frigate stats cache and runtime tracking (for tests/restarts)."""
    _cache.clear()
    _runtime_state.clear()


async def camera_health_details(
    cameras,
    settings,
    last_detections: dict[int, datetime] | None = None,
) -> dict[int, dict[str, object]]:
    """Project real-time Frigate camera health, FPS, recovery attempts, and error signals."""
    stats = await _fetch_frigate_camera_stats(settings)
    now = datetime.now(timezone.utc)
    result: dict[int, dict[str, object]] = {}

    for camera in cameras:
        cam_name = camera.frigate_camera_name
        tracker = _runtime_state.setdefault(
            cam_name,
            {
                "last_status": "unknown",
                "last_successful_frame_at": None,
                "reconnection_attempts": 0,
                "decoding_errors": 0,
            },
        )
        prev_status = str(tracker.get("last_status", "unknown"))
        camera_fps: float | None = None
        process_fps: float | None = None
        detection_fps: float | None = None
        detection_enabled: bool | None = None

        if not camera.enabled:
            connection_state = "disabled"
            stream_available = False
        else:
            item = stats.get(cam_name)
            if isinstance(item, dict):
                camera_fps = _finite_float(item.get("camera_fps"))
                process_fps = _finite_float(item.get("process_fps"))
                detection_fps = _finite_float(item.get("detection_fps"))
                raw_det_enabled = item.get("detection_enabled")
                if isinstance(raw_det_enabled, bool):
                    detection_enabled = raw_det_enabled
                elif _finite_float(raw_det_enabled) is not None:
                    detection_enabled = float(raw_det_enabled) > 0

                if camera_fps is None:
                    connection_state = "unknown"
                    stream_available = False
                elif camera_fps <= 0:
                    stream_available = False
                    if prev_status in {"online", "degraded", "reconnecting"}:
                        connection_state = "reconnecting"
                        tracker["reconnection_attempts"] = int(tracker.get("reconnection_attempts", 0)) + 1
                    else:
                        connection_state = "offline"
                    if prev_status != connection_state:
                        tracker["decoding_errors"] = int(tracker.get("decoding_errors", 0)) + 1
                else:
                    stream_available = True
                    tracker["last_successful_frame_at"] = now
                    if detection_enabled is False:
                        connection_state = "detection_disabled"
                    elif process_fps is not None and process_fps <= 0:
                        connection_state = "degraded"
                    else:
                        connection_state = "online"
            else:
                connection_state = "unknown"
                stream_available = False

        tracker["last_status"] = connection_state
        result[camera.id] = {
            "camera_id": camera.id,
            "frigate_camera_name": cam_name,
            "connection_state": connection_state,
            "stream_available": stream_available,
            "camera_fps": camera_fps,
            "process_fps": process_fps,
            "detection_fps": detection_fps,
            "detection_enabled": detection_enabled,
            "last_successful_frame_at": tracker.get("last_successful_frame_at"),
            "reconnection_attempts": int(tracker.get("reconnection_attempts", 0)),
            "last_detection_at": (last_detections or {}).get(camera.id),
            "decoding_errors": int(tracker.get("decoding_errors", 0)),
            "observed_at": now,
        }
    return result


async def camera_states(cameras, settings) -> dict[int, str]:
    """Return simple status mapping (online/offline/disabled/unknown) for reporter API."""
    details = await camera_health_details(cameras, settings)
    mapped: dict[int, str] = {}
    for camera_id, info in details.items():
        state = str(info["connection_state"])
        if state in {"reconnecting", "offline"}:
            mapped[camera_id] = "offline"
        elif state in {"degraded", "detection_disabled"}:
            mapped[camera_id] = "online"
        else:
            mapped[camera_id] = state
    return mapped
