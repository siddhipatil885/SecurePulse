"""Encrypted camera credential storage and RTSP URL sanitization."""

from __future__ import annotations

import base64
import hashlib
import json
from urllib.parse import quote, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import ApplicationError


def _build_fernet(settings: Settings) -> Fernet:
    """Resolve the camera credential Fernet cipher without silent prod fallback."""
    key = settings.camera_credential_key.strip()
    if key:
        try:
            return Fernet(key.encode("utf-8"))
        except (ValueError, TypeError):
            raise ApplicationError(
                "CAMERA_CREDENTIALS_NOT_CONFIGURED",
                "Camera credential encryption key is invalid.",
                503,
            ) from None
    if settings.app_env == "development" and len(settings.jwt_secret) >= 32:
        digest = hashlib.sha256(f"camera-cred:{settings.jwt_secret}".encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))
    raise ApplicationError(
        "CAMERA_CREDENTIALS_NOT_CONFIGURED",
        "Encrypted camera credential storage is not configured on this server.",
        503,
    )


def encrypt_camera_credentials(
    username: str | None,
    password: str | None,
    settings: Settings,
) -> str | None:
    """Encrypt non-empty camera credentials using Fernet."""
    if not username and not password:
        return None
    cipher = _build_fernet(settings)
    payload = json.dumps({"username": username or "", "password": password or ""}).encode("utf-8")
    return cipher.encrypt(payload).decode("utf-8")


def decrypt_camera_credentials(token: str | None, settings: Settings) -> tuple[str | None, str | None]:
    """Decrypt stored camera credentials for internal validation or config export."""
    if not token:
        return None, None
    cipher = _build_fernet(settings)
    try:
        data = json.loads(cipher.decrypt(token.encode("utf-8")).decode("utf-8"))
    except (InvalidToken, ValueError, TypeError):
        raise ApplicationError(
            "CAMERA_CREDENTIALS_UNAVAILABLE",
            "Stored camera credentials could not be decrypted.",
            503,
        ) from None
    return data.get("username") or None, data.get("password") or None


def sanitize_rtsp_url(rtsp_url: str) -> tuple[str, str, int, str]:
    """Strip embedded credentials and extract host, port, and sanitized URL."""
    raw = rtsp_url.strip()
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"rtsp", "rtsps"} or not parsed.hostname:
        raise ApplicationError(
            "INVALID_RTSP_URL",
            "Provide a valid rtsp:// or rtsps:// stream URL with a hostname.",
            422,
        )
    if parsed.fragment:
        raise ApplicationError("INVALID_RTSP_URL", "RTSP URLs cannot contain fragments.", 422)
    port = parsed.port or (322 if scheme == "rtsps" else 554)
    host = parsed.hostname
    netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    sanitized = urlunsplit((scheme, netloc, parsed.path or "", parsed.query or "", ""))
    return sanitized, host, port, scheme


def extract_embedded_credentials(rtsp_url: str) -> tuple[str | None, str | None]:
    """Return optional embedded username/password from a URL without logging them."""
    parsed = urlsplit(rtsp_url.strip())
    return parsed.username, parsed.password


def build_authenticated_rtsp_url(
    sanitized_url: str,
    username: str | None,
    password: str | None,
) -> str:
    """Inject escaped credentials into a sanitized RTSP URL for internal probing only."""
    if not username:
        return sanitized_url
    parsed = urlsplit(sanitized_url)
    user_enc = quote(username, safe="")
    auth = f"{user_enc}:{quote(password or '', safe='')}@"
    host = parsed.hostname or ""
    host_part = f"[{host}]" if ":" in host else host
    port_part = f":{parsed.port}" if parsed.port else ""
    return urlunsplit((parsed.scheme, f"{auth}{host_part}{port_part}", parsed.path, parsed.query, ""))
