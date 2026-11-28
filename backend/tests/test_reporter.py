"""Real SQL-backed auth/authorization tests; isolated in-memory DB, no MQTT."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from contextlib import asynccontextmanager
from uuid import uuid4

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
import httpx
from sqlalchemy import delete, update
from sqlalchemy import create_engine, inspect, select
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.auth import get_websocket_principal
from app.core.config import Settings
from app.core.dependencies import get_session
from app.core.dependencies import get_mutation_rate_limiter
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.exceptions import ApplicationError
from app.core.reporter_auth import hash_password
from app.database.base import Base
from app.main import app
from app.models import Alert, Camera, Property, PropertyMembership, SecurityEvent, User

SECRET = "reporter-test-only-secret-with-32-characters"
PASSWORD = "isolated-test-password"


def upstream(handler):
    @asynccontextmanager
    async def client():
        async with AsyncClient(base_url="http://private-frigate", transport=httpx.MockTransport(handler)) as value:
            yield value
    return client


@pytest_asyncio.fixture
async def fixture(monkeypatch):
    monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(lambda request: httpx.Response(200, json={"cameras": {}})))
    settings = Settings(auth_enabled=True, jwt_secret=SECRET, jwt_issuer="securepulse-tests")
    monkeypatch.setattr("app.core.auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.core.reporter_auth.get_settings", lambda: settings)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all([Property(id=1, slug="first", name="First property"), Property(id=2, slug="other", name="Other property")])
        session.add_all([User(id=1, subject="owner", email="owner@example.test", display_name="Owner", password_hash=hash_password(PASSWORD)),
                         User(id=2, subject="reporter", email="reporter@example.test", display_name="Reporter", password_hash=hash_password(PASSWORD))])
        await session.flush()
        session.add_all([PropertyMembership(user_id=1, property_id=1, role="owner"),
                         PropertyMembership(user_id=2, property_id=2, role="reporter")])
        for id in [1, 2, 3]:
            session.add(Camera(id=id, property_id=1 if id == 1 else 2, name=f"Camera {id}", frigate_camera_name=f"private_{id}", enabled=True))
        await session.flush()
        for id in [1, 2, 3]:
            session.add(SecurityEvent(id=id, property_id=1 if id == 1 else 2, camera_id=id, event_type="PERSON_DETECTED", object_type="person",
                confidence=.9, timestamp=datetime.now(timezone.utc), severity="INFO", status="OPEN", event_metadata={"internal": "hidden"}))
        await session.flush()
        session.add_all([Alert(camera_id=1, security_event_id=1, severity="INFO", status="ACTIVE"),
                         Alert(camera_id=2, security_event_id=2, severity="INFO", status="ACTIVE")])
        await session.commit()
    async def override_session():
        async with factory() as session:
            yield session
    app.dependency_overrides[get_session] = override_session
    limiter = SlidingWindowRateLimiter(100)
    app.dependency_overrides[get_mutation_rate_limiter] = lambda: limiter
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, factory, settings
    app.dependency_overrides.clear()
    await engine.dispose()


async def sign_in(client, email="owner@example.test"):
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_login_profile_scoped_reads_and_redaction(fixture):
    client, _, _ = fixture
    token = await sign_in(client)
    headers = {"Authorization": f"Bearer {token}"}
    profile = (await client.get("/api/v1/auth/me", headers=headers)).json()
    assert profile == {"id": 1, "email": "owner@example.test", "name": "Owner",
                       "properties": [{"id": 1, "name": "First property", "role": "owner"}]}
    cameras = await client.get("/api/v1/reporter/cameras?property_id=1", headers=headers)
    assert cameras.status_code == 200
    assert [item["id"] for item in cameras.json()] == [1]
    assert cameras.json()[0]["connection_status"] == "unknown"
    assert "frigate_camera_name" not in cameras.json()[0]
    events = await client.get("/api/v1/reporter/events?property_id=1&page_size=1", headers=headers)
    assert events.json()["total"] == 1
    assert [item["id"] for item in events.json()["items"]] == [1]
    assert "metadata" not in events.json()["items"][0]
    assert (await client.get("/api/v1/reporter/events?property_id=1&page=2", headers=headers)).json()["items"] == []
    summary = (await client.get("/api/v1/reporter/summary?property_id=1", headers=headers)).json()
    assert summary == {"camera_count": 1, "event_count": 1, "active_alert_count": 1,
                       "connected_camera_count": None, "active_incident_count": 0, "security_status": "unknown"}


@pytest.mark.asyncio
async def test_ownership_enforced_for_lists_and_direct_ids(fixture):
    client, _, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client)}
    for resource in ["cameras", "events", "summary", "cameras/2", "events/2"]:
        assert (await client.get(f"/api/v1/reporter/{resource}?property_id=2", headers=headers)).status_code == 403
    for resource in ["cameras/2", "events/2", "cameras/3", "events/3", "events/999"]:
        assert (await client.get(f"/api/v1/reporter/{resource}?property_id=1", headers=headers)).status_code == 404
    for resource in ["cameras/1", "events/1"]:
        assert (await client.get(f"/api/v1/reporter/{resource}?property_id=1", headers=headers)).status_code == 200
    assert (await client.get("/api/v1/reporter/events", headers=headers)).status_code == 422
    assert (await client.get("/api/v1/reporter/events?property_id=1&page_size=101", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_reporter_role_and_unassigned_user(fixture):
    client, factory, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client, "reporter@example.test")}
    assert (await client.get("/api/v1/auth/me", headers=headers)).json()["properties"][0]["role"] == "reporter"
    assert (await client.get("/api/v1/reporter/cameras?property_id=2", headers=headers)).status_code == 200
    async with factory() as session:
        await session.execute(delete(PropertyMembership).where(PropertyMembership.user_id == 2))
        await session.commit()
    assert (await client.get("/api/v1/auth/me", headers=headers)).json()["properties"] == []
    assert (await client.get("/api/v1/reporter/cameras?property_id=2", headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_reporter_cannot_access_global_legacy_or_media_endpoints(fixture):
    client, _, _ = fixture
    token = await sign_in(client)
    headers = {"Authorization": "Bearer " + token}
    for path in ["cameras", "cameras/1", "events", "events/1", "tracks", "frigate/cameras/private_1/snapshot"]:
        assert (await client.get("/api/v1/" + path, headers=headers)).status_code == 403
    assert (await client.post("/api/v1/frigate/cameras/1/webrtc", headers=headers)).status_code == 403
    with pytest.raises(ApplicationError) as caught:
        await get_websocket_principal(SimpleNamespace(headers=headers | {"authorization": "Bearer " + token}, query_params={}))
    assert caught.value.status_code == 403


@pytest.mark.asyncio
async def test_missing_forged_expired_and_revoked_tokens(fixture):
    client, factory, _ = fixture
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    token = await sign_in(client)
    claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer="securepulse-tests")
    expired = jwt.encode(claims | {"exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, SECRET, algorithm="HS256")
    forged = jwt.encode(claims, "wrong-secret-with-at-least-thirty-two-characters", algorithm="HS256")
    for invalid in ["bad", expired, forged]:
        assert (await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + invalid})).status_code == 401
    headers = {"Authorization": "Bearer " + token}
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=headers)).status_code == 401
    token2 = await sign_in(client)
    async with factory() as session:
        await session.execute(update(User).where(User.id == 1).values(active=False))
        await session.commit()
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + token2})).status_code == 401


@pytest.mark.asyncio
async def test_credentials_lockout_and_disabled_auth(fixture):
    client, _, settings = fixture
    for _ in range(5):
        response = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "incorrect"})
        assert response.status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": PASSWORD})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": "unknown@example.test", "password": PASSWORD})).status_code == 401
    settings.auth_enabled = False
    assert (await client.post("/api/v1/auth/login", json={"email": "reporter@example.test", "password": PASSWORD})).status_code == 503
    assert (await client.get("/api/v1/auth/me")).status_code == 503


def test_additive_migration_preserves_existing_camera():
    engine = create_engine("sqlite:///:memory:")
    spec = importlib.util.spec_from_file_location("reporter_migration", Path(__file__).parents[1] / "alembic/versions/0010_reporter_credentials.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY, subject VARCHAR(255) NOT NULL UNIQUE, email VARCHAR(320), display_name VARCHAR(255), active BOOLEAN NOT NULL DEFAULT 1, created_at DATETIME, updated_at DATETIME)")
        connection.exec_driver_sql("CREATE TABLE properties (id INTEGER PRIMARY KEY)")
        Camera.__table__.create(connection)
        connection.execute(Camera.__table__.insert().values(id=1, property_id=1, name="Existing camera", frigate_camera_name="existing", enabled=True))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        assert set(inspect(connection).get_table_names()) == {"cameras", "properties", "users"}
        assert connection.scalar(select(Camera.name)) == "Existing camera"
    engine.dispose()


@pytest.mark.asyncio
async def test_provisioning_is_atomic_and_does_not_reassign_cameras(fixture, monkeypatch):
    from app.provision_reporter import provision
    client, factory, _ = fixture
    monkeypatch.setattr("app.provision_reporter.get_session_factory", lambda: factory)
    args = SimpleNamespace(email="new@example.test", name="New owner", role="owner", property_id=None,
                           property_name="New property", camera_id=[1])
    with pytest.raises(ValueError, match="already belongs"):
        await provision(args, PASSWORD)
    async with factory() as session:
        assert await session.scalar(select(Property).where(Property.name == "New property")) is None
        assert await session.scalar(select(User).where(User.email == "new@example.test")) is None
    args.property_id = 2
    args.property_name = None
    args.camera_id = [3]
    await provision(args, PASSWORD)
    token = await sign_in(client, "new@example.test")
    headers = {"Authorization": "Bearer " + token}
    profile = (await client.get("/api/v1/auth/me", headers=headers)).json()
    property_id = profile["properties"][0]["id"]
    cameras = await client.get(f"/api/v1/reporter/cameras?property_id={property_id}", headers=headers)
    assert [camera["id"] for camera in cameras.json()] == [2, 3]
    with pytest.raises(ValueError, match="already exists"):
        await provision(args, PASSWORD)


@pytest.mark.asyncio
async def test_camera_health_uses_upstream_observations_and_handles_failure(fixture, monkeypatch):
    client, factory, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client)}
    for fps, expected in [(8.0, "online"), (0, "offline"), (None, "unknown")]:
        monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(
            lambda request: httpx.Response(200, json={"cameras": {"private_1": {"camera_fps": fps}}})))
        response = await client.get("/api/v1/reporter/cameras?property_id=1", headers=headers)
        assert response.status_code == 200
        assert response.json()[0]["connection_status"] == expected
        assert bool(response.json()[0]["status_observed_at"]) == (fps is not None)
        assert "private_1" not in response.text
    for updated in [0, "invalid", datetime.now(timezone.utc).timestamp() + 3600]:
        # A reachable stats endpoint must not turn stale telemetry into "online".
        monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(
            lambda request: httpx.Response(200, json={"cameras": {"private_1": {"camera_fps": 8}}, "service": {"last_updated": updated}})))
        result = (await client.get("/api/v1/reporter/cameras/1?property_id=1", headers=headers)).json()
        assert result["connection_status"] == "unknown" and result["status_observed_at"] is None
    monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(lambda request: httpx.Response(503)))
    assert (await client.get("/api/v1/reporter/cameras/1?property_id=1", headers=headers)).json()["connection_status"] == "unknown"
    async with factory() as session:
        await session.execute(update(Camera).where(Camera.id == 1).values(enabled=False))
        await session.commit()
    assert (await client.get("/api/v1/reporter/cameras/1?property_id=1", headers=headers)).json()["connection_status"] == "disabled"


@pytest.mark.asyncio
async def test_reporter_signaling_is_scoped_and_revocation_blocks_it(fixture, monkeypatch):
    from unittest.mock import AsyncMock
    client, factory, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client), "Content-Type": "application/sdp"}
    proxy = AsyncMock(return_value=httpx.Response(200))
    from fastapi import Response
    proxy.return_value = Response("v=0\r\nanswer", media_type="application/sdp")
    monkeypatch.setattr("app.api.reporter.proxy_webrtc", proxy)
    assert (await client.post("/api/v1/reporter/cameras/1/webrtc?property_id=1", headers=headers, content="v=0")).status_code == 200
    assert proxy.call_args.args[0].id == 1
    proxy.reset_mock()
    for camera_id, property_id, expected in [(2, 1, 404), (2, 2, 403)]:
        assert (await client.post(f"/api/v1/reporter/cameras/{camera_id}/webrtc?property_id={property_id}", headers=headers, content="v=0")).status_code == expected
    assert (await client.post("/api/v1/reporter/cameras/1/webrtc?property_id=1", content="v=0")).status_code == 401
    async with factory() as session:
        await session.execute(update(PropertyMembership).where(PropertyMembership.user_id == 1).values(active=False))
        await session.commit()
    assert (await client.post("/api/v1/reporter/cameras/1/webrtc?property_id=1", headers=headers, content="v=0")).status_code == 403
    proxy.assert_not_called()


@pytest.mark.asyncio
async def test_reporter_rejects_disabled_or_invalid_signaling_before_upstream(fixture):
    client, factory, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client), "Content-Type": "application/sdp"}
    path = "/api/v1/reporter/cameras/1/webrtc?property_id=1"
    assert (await client.post(path, headers=headers, content=b"x" * 256001)).status_code == 400
    assert (await client.post(path, headers=headers, content=b"")).status_code == 400
    assert (await client.post(path, headers=headers | {"Content-Type": "application/json"}, json={})).status_code == 415
    async with factory() as session:
        await session.execute(update(Camera).where(Camera.id == 1).values(enabled=False))
        await session.commit()
    assert (await client.post(path, headers=headers, content="v=0")).status_code == 409


@pytest.mark.asyncio
async def test_media_is_event_specific_scoped_and_supports_ranges(fixture, monkeypatch):
    client, factory, _ = fixture
    async with factory() as session:
        await session.execute(update(SecurityEvent).where(SecurityEvent.id == 1).values(frigate_event_id="123.abc", event_metadata={"has_snapshot": True, "has_clip": True}))
        await session.commit()
    seen = []
    def handler(request):
        seen.append(request)
        if request.url.path.endswith("snapshot.jpg"):
            return httpx.Response(200, content=b"jpeg", headers={"content-type": "image/jpeg"})
        return httpx.Response(206, content=b"clip", headers={"content-type": "video/mp4", "content-range": "bytes 0-3/4", "accept-ranges": "bytes"})
    monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(handler))
    headers = {"Authorization": "Bearer " + await sign_in(client)}
    detail = (await client.get("/api/v1/reporter/events/1?property_id=1", headers=headers)).json()
    assert detail["camera_name"] == "Camera 1" and detail["property_name"] == "First property"
    assert detail["has_snapshot"] and detail["has_clip"]
    response = await client.get("/api/v1/reporter/events/1/media/snapshot?property_id=1", headers=headers)
    assert response.content == b"jpeg" and response.headers["cache-control"] == "no-store"
    assert seen[-1].url.path == "/api/events/123.abc/snapshot.jpg"
    response = await client.get("/api/v1/reporter/events/1/media/clip?property_id=1", headers=headers | {"Range": "bytes=0-3"})
    assert response.status_code == 206 and response.content == b"clip"
    assert seen[-1].headers["range"] == "bytes=0-3"
    before = len(seen)
    assert (await client.get("/api/v1/reporter/events/2/media/snapshot?property_id=1", headers=headers)).status_code == 404
    assert (await client.get("/api/v1/reporter/events/1/media/clip?property_id=1", headers=headers | {"Range": "bytes=0-1,2-3"})).status_code == 416
    assert len(seen) == before
    monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(lambda request: httpx.Response(404)))
    assert (await client.get("/api/v1/reporter/events/1/media/snapshot?property_id=1", headers=headers)).status_code == 404
    for upstream_headers, expected in [({"content-type": "text/html"}, 502), ({"content-type": "image/jpeg", "content-length": str(9 * 1024 * 1024)}, 413)]:
        monkeypatch.setattr("app.services.reporter_media.frigate_client", upstream(lambda request: httpx.Response(200, content=b"invalid", headers=upstream_headers)))
        assert (await client.get("/api/v1/reporter/events/1/media/snapshot?property_id=1", headers=headers)).status_code == expected


def report_body(**changes):
    return {"request_id": str(uuid4()), "event_id": 1, "camera_id": 1, "category": "intrusion",
            "description": "A person entered the locked entrance", "location": "Front entrance", "confirmed": True} | changes


@pytest.mark.asyncio
async def test_false_alarm_is_audited_idempotent_and_never_dispatches(fixture):
    from app.models.operations import AuditRecord, IncidentStatusHistory, Assignment, NotificationOutbox
    from app.services.reporter_commands import require_dispatch_confirmation
    client, factory, _ = fixture
    headers = {"Authorization": "Bearer " + await sign_in(client)}
    body = {"request_id": str(uuid4())}
    for _ in range(2):
        result = await client.post("/api/v1/reporter/events/1/false-alarm?property_id=1", headers=headers, json=body)
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "DISMISSED" and result.json()["verified_at"]
    async with factory() as session:
        event = await session.get(SecurityEvent, 1)
        assert event.event_type == "PERSON_DETECTED"
        assert len((await session.scalars(select(IncidentStatusHistory))).all()) == 1
        audit = await session.scalar(select(AuditRecord).where(AuditRecord.action == "DETECTION_DISMISSED_BY_OWNER"))
        assert audit.actor_subject == "reporter:1" and audit.occurred_at
        assert (await session.get(Alert, 1)).status == "DISMISSED"
        assert not (await session.scalars(select(Assignment))).all()
        assert not (await session.scalars(select(NotificationOutbox))).all()
        with pytest.raises(ApplicationError, match="owner-confirmed"):
            await require_dispatch_confirmation(session, event)
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=headers, json=report_body())).status_code == 409


@pytest.mark.asyncio
async def test_confirmation_manual_reports_and_permissions(fixture):
    from app.models.operations import Assignment, NotificationOutbox, AuditRecord
    from app.services.reporter_commands import require_dispatch_confirmation
    client, factory, _ = fixture
    owner = {"Authorization": "Bearer " + await sign_in(client)}
    reporter = {"Authorization": "Bearer " + await sign_in(client, "reporter@example.test")}
    assert (await client.post("/api/v1/reporter/events/2/false-alarm?property_id=2", headers=reporter, json={"request_id": str(uuid4())})).status_code == 403
    assert (await client.post("/api/v1/reporter/incidents?property_id=2", headers=reporter, json=report_body(camera_id=2, event_id=2))).status_code == 403
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=report_body(camera_id=2, event_id=2))).status_code == 404
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=report_body(confirmed=False))).status_code == 422
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=report_body(description="  "))).status_code == 422
    async with factory() as session:
        with pytest.raises(ApplicationError):
            await require_dispatch_confirmation(session, await session.get(SecurityEvent, 1))
    body = report_body()
    response = await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["incident_id"] == 1 and response.json()["status"] == "CONFIRMED"
    retry = await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=body)
    assert retry.json()["incident_id"] == 1
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=body | {"location": "Other place"})).status_code == 409
    assert (await client.post("/api/v1/reporter/events/1/false-alarm?property_id=1", headers=owner, json={"request_id": str(uuid4())})).status_code == 409
    manual = report_body(event_id=None)
    response = await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=manual)
    assert response.status_code == 200, response.text
    manual_id = response.json()["incident_id"]
    assert manual_id != 1
    assert (await client.post("/api/v1/reporter/incidents?property_id=1", headers=owner, json=manual)).json()["incident_id"] == manual_id
    async with factory() as session:
        original = await session.get(SecurityEvent, 1)
        assert original.event_type == "PERSON_DETECTED" and original.event_metadata == {"internal": "hidden"}
        await require_dispatch_confirmation(session, original)
        assert (await session.get(SecurityEvent, manual_id)).event_type == "MANUAL_REPORT"
        assert not (await session.scalars(select(Assignment))).all()
        assert not (await session.scalars(select(NotificationOutbox))).all()
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.action == "INCIDENT_CONFIRMED_BY_OWNER"))).all()
        assert len(audits) == 2 and audits[0].details["location"] == "Front entrance"
