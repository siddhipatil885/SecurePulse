"""Structured, atomic Frigate configuration updates with backup and rollback."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import shutil

import httpx
import yaml

from app.core.config import Settings
from app.core.exceptions import ApplicationError

logger = logging.getLogger(__name__)

_CAMERA_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")


def resolve_frigate_config_path(settings: Settings) -> Path:
    """Resolve the active Frigate YAML path safely without allowing arbitrary filesystem writes."""
    if settings.frigate_config_path:
        return Path(settings.frigate_config_path).resolve()
    return Path(__file__).resolve().parents[2] / "frigate" / "config" / "frigate.yml"


def generate_frigate_camera_name(display_name: str, property_id: int) -> str:
    """Derive a safe, valid Frigate camera identifier from the user-entered camera name."""
    slug = re.sub(r"[^a-z0-9]+", "_", display_name.lower()).strip("_") or "camera"
    candidate = f"prop{property_id}_{slug}"[:49].rstrip("_")
    if not _CAMERA_ID_RE.match(candidate):
        candidate = f"prop{property_id}_cam"
    return candidate


def validate_frigate_camera_name(name: str) -> str:
    normalized = name.strip().lower()
    if not _CAMERA_ID_RE.match(normalized):
        raise ApplicationError(
            "INVALID_CAMERA_IDENTIFIER",
            "Camera identifier must use 2–49 lowercase letters, digits, or underscores.",
            422,
        )
    return normalized


def _validate_frigate_doc(doc: object) -> dict:
    if not isinstance(doc, dict):
        raise ValueError("Frigate configuration root must be a YAML mapping")
    if "cameras" not in doc or not isinstance(doc["cameras"], dict):
        raise ValueError("Frigate configuration must define a 'cameras' mapping")
    if "mqtt" not in doc or "detectors" not in doc:
        raise ValueError("Frigate configuration is missing required 'mqtt' or 'detectors' sections")
    return doc


def _atomic_write_yaml(config_path: Path, payload: dict) -> None:
    rendered = yaml.safe_dump(payload, sort_keys=False, default_flow_style=False)
    # Re-parse rendered YAML before replacing the active config file.
    _validate_frigate_doc(yaml.safe_load(rendered))
    tmp_path = config_path.with_suffix(".yml.tmp")
    tmp_path.write_text(rendered, encoding="utf-8")
    os.replace(tmp_path, config_path)


async def _reload_and_verify_frigate(camera_name: str, settings: Settings) -> None:
    """Trigger a safe Frigate restart and verify the registered camera appears."""
    base_url = settings.frigate_url.rstrip("/")
    async with httpx.AsyncClient(timeout=10.0, verify=settings.frigate_verify_ssl, trust_env=False) as client:
        if settings.frigate_username and settings.frigate_password:
            login = await client.post(
                f"{base_url}/api/login",
                json={"user": settings.frigate_username, "password": settings.frigate_password},
            )
            login.raise_for_status()
        restart = await client.post(f"{base_url}/api/restart")
        restart.raise_for_status()
        config_res = await client.get(f"{base_url}/api/config")
        config_res.raise_for_status()
        config_data = config_res.json()
        cameras = config_data.get("cameras") if isinstance(config_data, dict) else None
        if not isinstance(cameras, dict) or camera_name not in cameras:
            raise RuntimeError(f"Camera {camera_name} did not appear in Frigate /api/config after reload")


async def register_camera_in_frigate(
    *,
    frigate_camera_name: str,
    rtsp_source_url: str,
    detect_width: int,
    detect_height: int,
    detect_fps: int,
    enabled: bool,
    settings: Settings,
) -> Path | None:
    """Safely insert a camera into Frigate config with backup, validation, and rollback."""
    camera_key = validate_frigate_camera_name(frigate_camera_name)
    config_path = resolve_frigate_config_path(settings)
    if not config_path.is_file():
        raise ApplicationError(
            "FRIGATE_CONFIG_MISSING",
            "Frigate configuration file could not be found on this host.",
            503,
        )

    backup_path = config_path.with_name(
        f"{config_path.name}.bak.{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    )
    try:
        raw = config_path.read_text(encoding="utf-8")
        doc = _validate_frigate_doc(yaml.safe_load(raw))
    except (OSError, yaml.YAMLError, ValueError) as error:
        raise ApplicationError(
            "FRIGATE_CONFIG_INVALID",
            f"Existing Frigate configuration could not be validated: {error}",
            500,
        ) from None

    if camera_key in doc["cameras"]:
        raise ApplicationError(
            "DUPLICATE_CAMERA",
            f"A camera with identifier '{camera_key}' already exists in Frigate.",
            409,
        )

    go2rtc = doc.setdefault("go2rtc", {})
    if isinstance(go2rtc, dict):
        streams = go2rtc.setdefault("streams", {})
        if isinstance(streams, dict):
            streams[camera_key] = rtsp_source_url

    doc["cameras"][camera_key] = {
        "ffmpeg": {
            "inputs": [
                {
                    "path": f"rtsp://127.0.0.1:8554/{camera_key}",
                    "input_args": "preset-rtsp-restream",
                    "roles": ["detect", "record"],
                }
            ]
        },
        "detect": {
            "enabled": enabled,
            "width": detect_width,
            "height": detect_height,
            "fps": detect_fps,
        },
        "objects": {"track": ["person"]},
        "record": {
            "enabled": True,
            "retain": {"days": 3, "mode": "motion"},
            "events": {"retain": {"default": 7, "mode": "active_objects"}},
        },
        "snapshots": {
            "enabled": True,
            "clean_copy": True,
            "timestamp": True,
            "bounding_box": True,
            "crop": False,
            "retain": {"default": 14},
        },
    }

    shutil.copy2(config_path, backup_path)
    try:
        _atomic_write_yaml(config_path, doc)
        if settings.frigate_auto_reload:
            await _reload_and_verify_frigate(camera_key, settings)
    except Exception as error:
        logger.error("Frigate camera update failed for %s; rolling back configuration: %s", camera_key, type(error).__name__)
        shutil.copy2(backup_path, config_path)
        raise ApplicationError(
            "FRIGATE_RELOAD_FAILED",
            "Failed to apply camera configuration to Frigate; previous configuration was restored.",
            502,
        ) from None
    return backup_path


async def rollback_camera_in_frigate(
    frigate_camera_name: str,
    settings: Settings,
    backup_path: Path | None = None,
) -> None:
    """Restore previous Frigate configuration if database persistence fails or camera is removed."""
    config_path = resolve_frigate_config_path(settings)
    if backup_path and backup_path.is_file():
        shutil.copy2(backup_path, config_path)
        return
    if not config_path.is_file():
        return
    try:
        doc = _validate_frigate_doc(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValueError):
        return
    doc["cameras"].pop(frigate_camera_name, None)
    go2rtc = doc.get("go2rtc")
    if isinstance(go2rtc, dict) and isinstance(go2rtc.get("streams"), dict):
        go2rtc["streams"].pop(frigate_camera_name, None)
    _atomic_write_yaml(config_path, doc)


async def remove_camera_from_frigate(
    frigate_camera_name: str,
    settings: Settings,
) -> tuple[bool, Path | None]:
    """Safely remove one camera from Frigate config with backup and rollback support."""
    camera_key = validate_frigate_camera_name(frigate_camera_name)
    config_path = resolve_frigate_config_path(settings)
    if not config_path.is_file():
        return False, None

    try:
        doc = _validate_frigate_doc(yaml.safe_load(config_path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValueError) as error:
        raise ApplicationError(
            "FRIGATE_CONFIG_INVALID",
            f"Existing Frigate configuration could not be validated: {error}",
            500,
        ) from None

    in_cameras = camera_key in doc["cameras"]
    go2rtc = doc.get("go2rtc")
    in_streams = isinstance(go2rtc, dict) and isinstance(go2rtc.get("streams"), dict) and camera_key in go2rtc["streams"]
    if not in_cameras and not in_streams:
        return False, None

    backup_path = config_path.with_name(
        f"{config_path.name}.bak.{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    )
    shutil.copy2(config_path, backup_path)
    doc["cameras"].pop(camera_key, None)
    if in_streams:
        go2rtc["streams"].pop(camera_key, None)
    try:
        _atomic_write_yaml(config_path, doc)
        if settings.frigate_auto_reload:
            base_url = settings.frigate_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10.0, verify=settings.frigate_verify_ssl, trust_env=False) as client:
                if settings.frigate_username and settings.frigate_password:
                    login = await client.post(
                        f"{base_url}/api/login",
                        json={"user": settings.frigate_username, "password": settings.frigate_password},
                    )
                    login.raise_for_status()
                restart = await client.post(f"{base_url}/api/restart")
                restart.raise_for_status()
    except Exception as error:
        logger.error("Frigate camera removal failed for %s; rolling back configuration: %s", camera_key, type(error).__name__)
        shutil.copy2(backup_path, config_path)
        raise ApplicationError(
            "FRIGATE_RELOAD_FAILED",
            "Failed to remove camera from Frigate; previous configuration was restored.",
            502,
        ) from None
    return True, backup_path
