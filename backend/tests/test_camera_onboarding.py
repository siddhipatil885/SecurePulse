"""P0 camera onboarding, discovery, RTSP validation, Frigate rollback, and remote ICE tests."""

from __future__ import annotations

import os
import stat

from cryptography.fernet import Fernet
from unittest.mock import patch
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, MockTransport, Response
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
import yaml

from app.api import dashboard
from app.core.config import Settings
from app.core.dependencies import get_session
from app.core.exceptions import ApplicationError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.reporter_auth import hash_password
from app.database.base import Base
from app.main import app
from app.models import Property, PropertyMembership, User
from app.schemas.camera import CameraValidationResponse
from app.services.camera_credentials import (
    decrypt_camera_credentials,
    encrypt_camera_credentials,
    sanitize_rtsp_url,
)
from app.services.camera_discovery import discover_onvif_cameras, validate_discovery_cidr
from app.services.camera_validation import validate_camera_stream
from app.services.frigate_config_manager import _reload_and_verify_frigate, register_camera_in_frigate

PASSWORD = "Onboarding-test-pass123"
SECRET = "camera-onboarding-test-secret-at-least-32-chars"
ROOT = "/api/v1/dashboard"


@pytest_asyncio.fixture
async def onboarding_site(monkeypatch, tmp_path):
    frigate_yml = tmp_path / "frigate.yml"
    frigate_yml.write_text(
        yaml.safe_dump(
            {
                "mqtt": {"enabled": True, "host": "mqtt"},
                "detectors": {"cpu1": {"type": "cpu"}},
                "go2rtc": {"streams": {"front_door": "rtsp://mediamtx:8554/live"}},
                "cameras": {
                    "front_door": {
                        "ffmpeg": {"inputs": [{"path": "rtsp://127.0.0.1:8554/front_door", "roles": ["detect"]}]}
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    settings = Settings(
        auth_enabled=True,
        jwt_secret=SECRET,
        camera_credential_key=Fernet.generate_key().decode(),
        camera_discovery_allowed_cidrs="192.168.1.0/24",
        frigate_config_path=str(frigate_yml),
        frigate_stream_secrets_dir=str(tmp_path),
        frigate_auto_reload=False,
        webrtc_ice_servers="stun:stun.example.test:3478,turns:turn.example.test:5349",
        webrtc_turn_username="turn-user",
        webrtc_turn_credential="turn-secret",
    )
    for module in (
        "app.core.auth",
        "app.core.reporter_auth",
        "app.api.dashboard",
        "app.api.frigate",
        "app.services.camera_service",
    ):
        monkeypatch.setattr(module + ".get_settings", lambda: settings)
    monkeypatch.setattr(dashboard, "auth_limiter", SlidingWindowRateLimiter(limit=1000))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dashboard, "get_session_factory", lambda: factory)

    async with factory() as session:
        session.add_all([Property(id=1, slug="shop-1", name="Shop 1"), Property(id=2, slug="shop-2", name="Shop 2")])
        session.add_all(
            [
                User(id=1, subject="owner1", email="owner1@example.test", display_name="Owner", password_hash=hash_password(PASSWORD)),
                User(id=2, subject="reader1", email="reader1@example.test", display_name="Reader", password_hash=hash_password(PASSWORD)),
            ]
        )
        await session.flush()
        session.add(PropertyMembership(user_id=1, property_id=1, role="owner"))
        session.add(PropertyMembership(user_id=2, property_id=1, role="reporter"))
        await session.commit()

    async def override_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:5173") as client:
            yield client, frigate_yml, settings
    finally:
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()


async def _login(client: AsyncClient, email: str) -> None:
    res = await client.post(
        f"{ROOT}/auth/login",
        json={"email": email, "password": PASSWORD},
        headers={"X-Dashboard-Request": "1"},
    )
    assert res.status_code == 200


@pytest.mark.parametrize(
    "cidr",
    ["8.8.8.0/24", "127.0.0.0/24", "169.254.1.0/24", "10.0.0.0/24", "192.168.1.0/16"],
)
def test_discovery_rejects_unauthorized_or_oversized_networks(cidr: str) -> None:
    settings = Settings(camera_discovery_allowed_cidrs="192.168.1.0/24")
    with pytest.raises(ApplicationError):
        validate_discovery_cidr(cidr, settings)


@pytest.mark.asyncio
async def test_onvif_discovery_parses_probe_and_profiles(monkeypatch) -> None:
    settings = Settings(camera_discovery_allowed_cidrs="192.168.1.0/24")
    monkeypatch.setattr(
        "app.services.camera_discovery._probe_ws_discovery",
        lambda _timeout: ["http://192.168.1.55:80/onvif/device_service", "http://10.0.0.99:80/onvif/device_service"],
    )

    async def fake_meta(_xaddr, _timeout):
        from app.schemas.camera import DiscoveredStreamProfile

        return "Hikvision", "DS-2CD2043G2", [
            DiscoveredStreamProfile(token="Profile_1", name="mainStream", encoding="H264", resolution="1920x1080")
        ]

    monkeypatch.setattr("app.services.camera_discovery._fetch_onvif_metadata", fake_meta)
    devices = await discover_onvif_cameras("192.168.1.0/24", settings)
    assert len(devices) == 1
    assert devices[0].ip_address == "192.168.1.55"
    assert devices[0].manufacturer == "Hikvision"
    assert devices[0].profiles[0].resolution == "1920x1080"


def test_camera_credentials_encrypt_decrypt_and_fail_closed_in_production() -> None:
    dev_settings = Settings(app_env="development", jwt_secret=SECRET)
    token = encrypt_camera_credentials("camadmin", "top-secret-pw", dev_settings)
    assert token and "top-secret-pw" not in token
    assert decrypt_camera_credentials(token, dev_settings) == ("camadmin", "top-secret-pw")

    sanitized, host, port, scheme = sanitize_rtsp_url("rtsp://camadmin:top-secret-pw@192.168.1.60:554/stream1")
    assert sanitized == "rtsp://192.168.1.60:554/stream1"
    assert "top-secret-pw" not in sanitized
    assert (host, port, scheme) == ("192.168.1.60", 554, "rtsp")

    prod_settings = Settings(app_env="production", auth_enabled=True, jwt_secret=SECRET,
        database_url="postgresql://u:p@h/db", marshal_onboarding_required=True)
    with pytest.raises(ApplicationError) as err:
        encrypt_camera_credentials("camadmin", "top-secret-pw", prod_settings)
    assert err.value.status_code == 503


def test_rtsp_validation_rejects_invalid_credentials_and_parses_valid_sdp(monkeypatch) -> None:
    def fake_describe_unauthorized(_host, _port, _uri, _timeout, auth_header=None, cseq=1):
        if auth_header is None:
            return 401, {"www-authenticate": 'Digest realm="cam", nonce="abc123"'}, b""
        return 401, {}, b""

    monkeypatch.setattr("app.services.camera_validation._send_rtsp_describe", fake_describe_unauthorized)
    bad = validate_camera_stream(
        "rtsp://192.168.1.70:554/live",
        username="admin",
        password="wrong-password",
        capture_preview=False,
    )
    assert bad.reachable is True
    assert bad.authenticated is False
    assert bad.error_code == "INVALID_CAMERA_CREDENTIALS"
    assert "wrong-password" not in bad.message
    assert "wrong-password" not in bad.sanitized_rtsp_url

    sdp = b"v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=framesize:96 1280-720\r\n"
    monkeypatch.setattr(
        "app.services.camera_validation._send_rtsp_describe",
        lambda *_args, **_kwargs: (200, {"content-type": "application/sdp"}, sdp),
    )
    good = validate_camera_stream("rtsp://192.168.1.70:554/live", capture_preview=False)
    assert good.reachable is True
    assert good.authenticated is True
    assert good.codec == "H264"
    assert good.resolution == "1280x720"


@pytest.mark.asyncio
async def test_frigate_config_manager_rolls_back_on_reload_failure(monkeypatch, tmp_path) -> None:
    frigate_yml = tmp_path / "frigate.yml"
    original = yaml.safe_dump(
        {
            "mqtt": {"enabled": True, "host": "mqtt"},
            "detectors": {"cpu1": {"type": "cpu"}},
            "go2rtc": {"streams": {"front_door": "rtsp://mediamtx:8554/live"}},
            "cameras": {"front_door": {"detect": {"enabled": True}}},
        },
        sort_keys=False,
    )
    frigate_yml.write_text(original, encoding="utf-8")
    settings = Settings(
        frigate_config_path=str(frigate_yml),
        frigate_stream_secrets_dir=str(tmp_path),
        frigate_auto_reload=True,
    )

    reloads = []

    async def fail_reload(_name, _settings, *, present=True):
        reloads.append(present)
        if present:
            raise RuntimeError("Frigate offline")

    monkeypatch.setattr("app.services.frigate_config_manager._reload_and_verify_frigate", fail_reload)
    with pytest.raises(ApplicationError) as err:
        await register_camera_in_frigate(
            frigate_camera_name="prop1_entrance",
            rtsp_source_url="rtsp://viewer:rollback-secret@192.168.1.80:554/stream1",
            detect_width=1280,
            detect_height=720,
            detect_fps=5,
            enabled=True,
            settings=settings,
        )
    assert err.value.code == "FRIGATE_RELOAD_FAILED"
    assert frigate_yml.read_text(encoding="utf-8") == original
    assert reloads == [True, False]
    assert not list(tmp_path.glob("FRIGATE_STREAM_*"))


@pytest.mark.asyncio
async def test_frigate_restart_waits_for_the_new_config(monkeypatch):
    statuses = iter([
        (200, {"cameras": {"front_door": {}}}),
        (502, {}),
        (200, {"cameras": {"front_door": {}, "prop1_new": {}}}),
    ])
    requests = []

    def handle(request):
        requests.append((request.method, request.url.path))
        if request.method == "POST":
            return Response(200)
        status, payload = next(statuses)
        return Response(status, json=payload)

    async def no_wait(_seconds):
        pass

    monkeypatch.setattr("app.services.frigate_config_manager.httpx.AsyncClient",
                       lambda **kwargs: AsyncClient(transport=MockTransport(handle), **kwargs))
    monkeypatch.setattr("app.services.frigate_config_manager.asyncio.sleep", no_wait)
    await _reload_and_verify_frigate("prop1_new", Settings())
    assert requests == [("POST", "/api/restart"), *[("GET", "/api/config")] * 3]


@pytest.mark.asyncio
async def test_camera_onboarding_apis_enforce_auth_and_update_frigate_without_leaking_secrets(onboarding_site) -> None:
    client, frigate_yml, _settings = onboarding_site

    # Unauthenticated and reporter roles cannot register cameras or access other properties.
    anon = await client.post(
        f"{ROOT}/properties/1/cameras",
        json={"property_id": 1, "name": "Counter", "rtsp_url": "rtsp://192.168.1.90:554/s1"},
        headers={"X-Dashboard-Request": "1"},
    )
    assert anon.status_code == 401

    await _login(client, "reader1@example.test")
    reporter_post = await client.post(
        f"{ROOT}/properties/1/cameras",
        json={"property_id": 1, "name": "Counter", "rtsp_url": "rtsp://192.168.1.90:554/s1"},
        headers={"X-Dashboard-Request": "1"},
    )
    assert reporter_post.status_code == 403

    await _login(client, "owner1@example.test")
    forbidden_prop = await client.post(
        f"{ROOT}/properties/2/cameras",
        json={"property_id": 2, "name": "Other Shop", "rtsp_url": "rtsp://192.168.1.91:554/s1"},
        headers={"X-Dashboard-Request": "1"},
    )
    assert forbidden_prop.status_code == 403

    reg = await client.post(
        f"{ROOT}/properties/1/cameras",
        json={
            "property_id": 1,
            "name": "Main Counter",
            "location": "Cash Desk",
            "rtsp_url": "rtsp://shopuser:super-secret-pass@192.168.1.90:554/stream1",
            "stream_profile": "mainStream",
            "discovery_protocol": "manual_rtsp",
        },
        headers={"X-Dashboard-Request": "1"},
    )
    assert reg.status_code == 201
    body = reg.json()
    assert body["name"] == "Main Counter"
    assert body["frigate_camera_name"] == "prop1_main_counter"
    assert body["stream_reference"] == "rtsp://192.168.1.90:554/stream1"
    assert body["has_credentials"] is True
    assert "super-secret-pass" not in str(body)
    assert "encrypted_credentials" not in body

    parsed_yml = yaml.safe_load(frigate_yml.read_text(encoding="utf-8"))
    assert "front_door" in parsed_yml["cameras"]
    assert "prop1_main_counter" in parsed_yml["cameras"]
    secret_path = frigate_yml.parent / "FRIGATE_STREAM_PROP1_MAIN_COUNTER"
    assert parsed_yml["go2rtc"]["streams"]["prop1_main_counter"] == "{FRIGATE_STREAM_PROP1_MAIN_COUNTER}"
    assert secret_path.read_text(encoding="utf-8") == "rtsp://shopuser:super-secret-pass@192.168.1.90:554/stream1"
    backups = list(frigate_yml.parent.glob("frigate.yml.bak.*"))
    assert len(backups) == 1
    for config_file in [frigate_yml, *backups]:
        assert "super-secret-pass" not in config_file.read_text(encoding="utf-8")
    if os.name == "posix":
        for private_file in [frigate_yml, secret_path, *backups]:
            assert stat.S_IMODE(private_file.stat().st_mode) == 0o600

    ice_res = await client.get(f"{ROOT}/properties/1/cameras/webrtc-config")
    assert ice_res.status_code == 200
    ice_servers = ice_res.json()["ice_servers"]
    assert ice_servers[0] == {"urls": "stun:stun.example.test:3478"}
    assert ice_servers[1]["urls"] == "turns:turn.example.test:5349"
    assert ice_servers[1]["username"] == "turn-user"

    # Reconnect and remove camera without affecting existing cameras on the property.
    cam_id = body["id"]
    with patch(
        "app.services.camera_service.validate_camera_stream",
        return_value=CameraValidationResponse(
            reachable=True,
            authenticated=True,
            frame_captured=False,
            sanitized_rtsp_url="rtsp://192.168.1.90:554/stream1",
            message="Camera stream validated successfully.",
        ),
    ):
        reconn = await client.post(
            f"{ROOT}/properties/1/cameras/{cam_id}/reconnect",
            headers={"X-Dashboard-Request": "1"},
        )
    assert reconn.status_code == 200
    reconn_body = reconn.json()
    assert reconn_body["reconnected"] is True
    assert reconn_body["reconnection_attempts"] >= 1
    assert "super-secret-pass" not in str(reconn_body)

    deleted = await client.delete(
        f"{ROOT}/properties/1/cameras/{cam_id}",
        headers={"X-Dashboard-Request": "1"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["frigate_updated"] is True

    parsed_after_delete = yaml.safe_load(frigate_yml.read_text(encoding="utf-8"))
    assert "front_door" in parsed_after_delete["cameras"]
    assert "prop1_main_counter" not in parsed_after_delete["cameras"]


@pytest.mark.asyncio
async def test_camera_health_details_tracks_recovery_and_redacts_credentials() -> None:
    from types import SimpleNamespace
    from app.services.camera_health import camera_health_details, clear_health_cache
    from app.services.camera_validation import _redact_credentials

    assert _redact_credentials(
        "rtsp://admin:my-secret-pw@192.168.1.55:554/h264 failed",
        username="admin",
        password="my-secret-pw",
    ) == "rtsp://***@192.168.1.55:554/h264 failed"

    clear_health_cache()
    cams = [
        SimpleNamespace(id=1, frigate_camera_name="front_door", enabled=True),
        SimpleNamespace(id=2, frigate_camera_name="laptop_camera", enabled=True),
        SimpleNamespace(id=3, frigate_camera_name="disabled_cam", enabled=False),
    ]
    settings = SimpleNamespace(
        frigate_url="http://frigate:5000",
        frigate_username="",
        frigate_password="",
        frigate_verify_ssl=False,
    )

    with patch(
        "app.services.camera_health._fetch_frigate_camera_stats",
        side_effect=[
            {"front_door": {"camera_fps": 5.0, "process_fps": 2.0, "detection_enabled": 1}, "laptop_camera": {"camera_fps": 5.0, "process_fps": 2.5, "detection_enabled": 1}},
            {"front_door": {"camera_fps": 0.0, "process_fps": 0.0, "detection_enabled": 1}, "laptop_camera": {"camera_fps": 5.0, "process_fps": 2.5, "detection_enabled": 1}},
            {"front_door": {"camera_fps": 5.1, "process_fps": 2.1, "detection_enabled": 1}, "laptop_camera": {"camera_fps": 5.0, "process_fps": 2.5, "detection_enabled": 1}},
        ],
    ):
        s1 = await camera_health_details(cams, settings)
        assert s1[1]["connection_state"] == "online"
        assert s1[1]["stream_available"] is True
        assert s1[1]["reconnection_attempts"] == 0
        assert s1[2]["connection_state"] == "online"
        assert s1[3]["connection_state"] == "disabled"

        s2 = await camera_health_details(cams, settings)
        assert s2[1]["connection_state"] == "reconnecting"
        assert s2[1]["stream_available"] is False
        assert s2[1]["reconnection_attempts"] == 1
        assert s2[1]["decoding_errors"] == 1
        assert s2[2]["connection_state"] == "online"

        s3 = await camera_health_details(cams, settings)
        assert s3[1]["connection_state"] == "online"
        assert s3[1]["stream_available"] is True
        assert s3[1]["reconnection_attempts"] == 1
        assert s3[1]["last_successful_frame_at"] is not None
