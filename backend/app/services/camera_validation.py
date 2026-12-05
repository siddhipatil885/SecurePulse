"""RTSP stream connectivity, credential authentication, codec & preview validation."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import shutil
import socket
import subprocess
import time
from urllib.parse import urlsplit

from app.schemas.camera import CameraValidationResponse
from app.services.camera_credentials import (
    build_authenticated_rtsp_url,
    extract_embedded_credentials,
    sanitize_rtsp_url,
)

logger = logging.getLogger(__name__)


def _parse_digest_challenge(header_value: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for key, val in re.findall(r'([a-zA-Z0-9_]+)="([^"]*)"', header_value):
        params[key] = val
    return params


def _authorization_header(
    challenge: str,
    method: str,
    uri: str,
    username: str,
    password: str,
) -> str | None:
    lower = challenge.lower()
    if lower.startswith("basic "):
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"
    if lower.startswith("digest "):
        params = _parse_digest_challenge(challenge)
        realm = params.get("realm", "")
        nonce = params.get("nonce", "")
        if not nonce:
            return None
        ha1 = hashlib.md5(f"{username}:{realm}:{password}".encode("utf-8")).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode("utf-8")).hexdigest()
        response_digest = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode("utf-8")).hexdigest()
        return (
            f'Digest username="{username}", realm="{realm}", '
            f'nonce="{nonce}", uri="{uri}", response="{response_digest}"'
        )
    return None


def _send_rtsp_describe(
    host: str,
    port: int,
    rtsp_uri: str,
    timeout: float,
    auth_header: str | None = None,
    cseq: int = 1,
) -> tuple[int, dict[str, str], bytes]:
    deadline = time.monotonic() + timeout
    with socket.create_connection((host, port), timeout=timeout) as conn:
        lines = [
            f"DESCRIBE {rtsp_uri} RTSP/1.0",
            f"CSeq: {cseq}",
            "Accept: application/sdp",
            "User-Agent: SecurePulse-Onboarding/1.0",
        ]
        if auth_header:
            lines.append(f"Authorization: {auth_header}")
        request_bytes = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        conn.sendall(request_bytes)

        received = b""
        while b"\r\n\r\n" not in received:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("RTSP DESCRIBE timed out")
            conn.settimeout(max(0.05, remaining))
            chunk = conn.recv(4096)
            if not chunk or len(received) + len(chunk) > 65536:
                raise OSError("Incomplete RTSP response")
            received += chunk

        header_raw, body = received.split(b"\r\n\r\n", 1)
        header_lines = header_raw.decode("ascii", errors="ignore").split("\r\n")
        status_parts = header_lines[0].split()
        if len(status_parts) < 2 or not status_parts[1].isdigit():
            raise ValueError("Invalid RTSP status line")
        status_code = int(status_parts[1])
        headers: dict[str, str] = {}
        for line in header_lines[1:]:
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()

        content_length = int(headers.get("content-length", "0") or "0")
        if content_length > 65536:
            content_length = 65536
        while len(body) < content_length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            conn.settimeout(max(0.05, remaining))
            chunk = conn.recv(min(4096, content_length - len(body)))
            if not chunk:
                break
            body += chunk
        return status_code, headers, body[:content_length] if content_length else body


def _parse_sdp_video_info(sdp: bytes) -> tuple[bool, str | None, str | None, int | None, int | None]:
    lines = sdp.splitlines()
    has_video = any(line.startswith(b"m=video ") for line in lines)
    codec = None
    resolution = None
    width = None
    height = None
    in_video = False
    for line in lines:
        if line.startswith(b"m=video "):
            in_video = True
        elif line.startswith(b"m="):
            in_video = False
        elif in_video and line.startswith(b"a=rtpmap:") and codec is None:
            parts = line.decode("ascii", errors="ignore").split(None, 1)
            if len(parts) == 2:
                codec = parts[1].split("/", 1)[0].strip()
        elif in_video and line.startswith(b"a=framesize:") and resolution is None:
            parts = line.decode("ascii", errors="ignore").split(None, 1)
            if len(parts) == 2:
                res = parts[1].strip()
                match = re.fullmatch(r"(\d+)-(\d+)", res)
                if match:
                    width, height = int(match.group(1)), int(match.group(2))
                    resolution = f"{width}x{height}"
                else:
                    resolution = res
    return has_video, codec, resolution, width, height


def _redact_credentials(text: str, username: str | None = None, password: str | None = None) -> str:
    """Strip any embedded RTSP credentials or explicit secret values from diagnostics."""
    redacted = re.sub(r"(rtsps?://)([^/@\s]+)@", r"\1***@", text, flags=re.IGNORECASE)
    if password:
        redacted = redacted.replace(password, "***")
    if username:
        redacted = redacted.replace(f"{username}:", "***:")
    return redacted


def _capture_preview_with_ffmpeg(
    authenticated_url: str,
    sanitized_url: str,
    timeout: float,
    username: str | None = None,
    password: str | None = None,
) -> tuple[bytes | None, str | None, int | None, int | None, float | None, str | None]:
    """Capture one decoded JPEG frame and inspect stream metadata via ffprobe/ffmpeg if present."""
    if not shutil.which("ffmpeg"):
        logger.warning("ffmpeg binary is unavailable; skipping frame capture for %s", sanitized_url)
        return None, None, None, None, None, "FFMPEG_UNAVAILABLE"
    codec = None
    width = None
    height = None
    fps = None
    if shutil.which("ffprobe"):
        try:
            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-rtsp_transport",
                    "tcp",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=codec_name,width,height,avg_frame_rate",
                    "-of",
                    "json",
                    authenticated_url,
                ],
                capture_output=True,
                text=True,
                timeout=min(timeout + 2.0, 10.0),
            )
            if probe.returncode == 0:
                import json

                info = json.loads(probe.stdout or "{}")
                streams = info.get("streams") or []
                if streams and isinstance(streams[0], dict):
                    stream = streams[0]
                    codec = stream.get("codec_name")
                    width = stream.get("width") if isinstance(stream.get("width"), int) else None
                    height = stream.get("height") if isinstance(stream.get("height"), int) else None
                    raw_fps = str(stream.get("avg_frame_rate") or "")
                    if "/" in raw_fps:
                        num, den = raw_fps.split("/", 1)
                        if num.isdigit() and den.isdigit() and int(den) > 0:
                            fps = round(int(num) / int(den), 2)
        except subprocess.TimeoutExpired:
            logger.warning("ffprobe timed out for %s", sanitized_url)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            logger.warning("ffprobe failed for %s: %s", sanitized_url, type(error).__name__)

    try:
        frame = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-rtsp_transport",
                "tcp",
                "-i",
                authenticated_url,
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-",
            ],
            capture_output=True,
            timeout=min(timeout + 3.0, 12.0),
        )
        if frame.returncode == 0 and frame.stdout:
            return frame.stdout, codec, width, height, fps, None
        stderr_hint = _redact_credentials(
            (frame.stderr or b"").decode("utf-8", errors="ignore").strip(),
            username=username,
            password=password,
        )
        if stderr_hint:
            logger.warning("ffmpeg preview capture failed for %s: %s", sanitized_url, stderr_hint[:200])
        return None, codec, width, height, fps, "PREVIEW_CAPTURE_FAILED"
    except subprocess.TimeoutExpired:
        logger.warning("ffmpeg preview capture timed out for %s", sanitized_url)
        return None, codec, width, height, fps, "PREVIEW_CAPTURE_TIMEOUT"
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("ffmpeg preview capture error for %s: %s", sanitized_url, type(error).__name__)
        return None, codec, width, height, fps, "PREVIEW_CAPTURE_FAILED"


def validate_camera_stream(
    rtsp_url: str,
    username: str | None = None,
    password: str | None = None,
    timeout_seconds: float = 5.0,
    capture_preview: bool = True,
) -> CameraValidationResponse:
    """Validate RTSP reachability, authentication, video SDP/codec, and optional frame capture."""
    sanitized_url, host, port, _scheme = sanitize_rtsp_url(rtsp_url)
    embedded_user, embedded_pass = extract_embedded_credentials(rtsp_url)
    eff_user = username if username is not None else embedded_user
    eff_pass = password if password is not None else embedded_pass

    try:
        status, headers, body = _send_rtsp_describe(host, port, sanitized_url, timeout_seconds, cseq=1)
        if status == 401:
            if not eff_user:
                return CameraValidationResponse(
                    reachable=True,
                    authenticated=False,
                    frame_captured=False,
                    sanitized_rtsp_url=sanitized_url,
                    error_code="CAMERA_AUTH_REQUIRED",
                    message="Camera requires RTSP username and password.",
                )
            challenge = headers.get("www-authenticate", "")
            auth_header = _authorization_header(challenge, "DESCRIBE", sanitized_url, eff_user, eff_pass or "")
            if not auth_header:
                return CameraValidationResponse(
                    reachable=True,
                    authenticated=False,
                    frame_captured=False,
                    sanitized_rtsp_url=sanitized_url,
                    error_code="CAMERA_AUTH_UNSUPPORTED",
                    message="Camera authentication method is unsupported.",
                )
            status, headers, body = _send_rtsp_describe(
                host, port, sanitized_url, timeout_seconds, auth_header=auth_header, cseq=2
            )
            if status == 401:
                return CameraValidationResponse(
                    reachable=True,
                    authenticated=False,
                    frame_captured=False,
                    sanitized_rtsp_url=sanitized_url,
                    error_code="INVALID_CAMERA_CREDENTIALS",
                    message="Camera rejected the provided RTSP credentials.",
                )

        if status != 200:
            return CameraValidationResponse(
                reachable=True,
                authenticated=True,
                frame_captured=False,
                sanitized_rtsp_url=sanitized_url,
                error_code="STREAM_UNAVAILABLE",
                message=f"Camera returned RTSP status {status} for the stream path.",
            )

        has_video, codec, resolution, width, height = _parse_sdp_video_info(body)
        if not has_video:
            return CameraValidationResponse(
                reachable=True,
                authenticated=True,
                frame_captured=False,
                sanitized_rtsp_url=sanitized_url,
                error_code="NO_VIDEO_STREAM",
                message="Connected to camera, but the RTSP SDP contains no video stream.",
            )

        preview_b64 = None
        frame_captured = False
        fps = None
        preview_error = None
        if capture_preview:
            auth_url = build_authenticated_rtsp_url(sanitized_url, eff_user, eff_pass)
            jpeg, probe_codec, probe_w, probe_h, probe_fps, preview_error = _capture_preview_with_ffmpeg(
                auth_url,
                sanitized_url,
                timeout_seconds,
                username=eff_user,
                password=eff_pass,
            )
            if probe_codec:
                codec = probe_codec
            if probe_w and probe_h:
                width, height = probe_w, probe_h
                resolution = f"{width}x{height}"
            if probe_fps:
                fps = probe_fps
            if jpeg:
                frame_captured = True
                preview_b64 = base64.b64encode(jpeg).decode("ascii")

        message = "Camera stream validated successfully."
        if capture_preview and not frame_captured and preview_error:
            message = "RTSP stream authenticated, but preview frame capture failed or timed out."

        return CameraValidationResponse(
            reachable=True,
            authenticated=True,
            frame_captured=frame_captured,
            sanitized_rtsp_url=sanitized_url,
            codec=codec,
            resolution=resolution,
            width=width,
            height=height,
            fps=fps,
            preview_jpeg_base64=preview_b64,
            error_code=preview_error if (capture_preview and not frame_captured) else None,
            message=message,
        )
    except (OSError, TimeoutError, ValueError) as error:
        logger.warning("RTSP validation failed for %s: %s", sanitized_url, type(error).__name__)
        return CameraValidationResponse(
            reachable=False,
            authenticated=False,
            frame_captured=False,
            sanitized_rtsp_url=sanitized_url,
            error_code="CAMERA_UNREACHABLE",
            message="Could not reach the RTSP stream at the configured host and port.",
        )
