"""SOS acceptance uses isolated SQL data and disabled notification delivery."""
from datetime import datetime, timedelta, timezone
import hashlib
import httpx
import pytest
from sqlalchemy import select, func
from app.models import Camera, Property, ReporterIncident, Assignment, NotificationOutbox, PanicButton, User, PropertyMembership, MarshalProfile, AuditRecord
from app.models.operations import MarshalAvailability, NotificationAttempt, NotificationPreference, UserDeviceToken
from app.services.sos import trigger_sos
from app.services.case_service import CaseService
from app.core.exceptions import ApplicationError
from tests.test_dashboard import site, login, ROOT
from tests.test_dispatch import factory

@pytest.mark.asyncio
async def test_sos_requires_saved_coordinates_and_owner(site):
    client, _, _ = site
    await login(client)
    headers = {"X-Idempotency-Key": "sos-location-check-1"}
    assert (await client.post(ROOT + "/properties/1/sos", headers=headers)).status_code == 409
    assert (await client.post(ROOT + "/properties/3/sos", headers=headers)).status_code == 403
    await login(client, "reader@example.test")
    assert (await client.post(ROOT + "/properties/1/sos", headers=headers)).status_code == 403

async def save_shop(client):
    result = await client.patch(ROOT + "/properties/1", json={"name": "Shop", "address": "11 North Street", "latitude": 18.52, "longitude": 73.85})
    assert result.status_code == 200, result.text


@pytest.mark.asyncio
async def test_sos_captures_one_enabled_same_property_camera_after_commit(site, monkeypatch):
    client, factory, settings = site
    monkeypatch.setattr("app.api.reporter.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.sos_snapshot.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.sos_snapshot.get_session_factory", lambda: factory)
    cameras = []

    async def snapshot(_client, camera, _limit):
        cameras.append(camera)
        async with factory() as session:
            assert await session.scalar(select(ReporterIncident.id).where(ReporterIncident.incident_type == "SOS"))
        return b"\xff\xd8\xfftest\xff\xd9"

    monkeypatch.setattr("app.services.sos_snapshot._fetch_snapshot", snapshot)
    await login(client)
    await save_shop(client)
    async with factory() as session:
        await session.execute(Camera.__table__.update().values(enabled=False))
        session.add_all([
            Camera(property_id=2, name="Other shop", frigate_camera_name="other_shop", enabled=True),
            Camera(property_id=1, name="SOS entrance", frigate_camera_name="sos_entrance", enabled=True),
        ])
        await session.commit()
    path = ROOT + "/properties/1/sos"
    headers = {"X-Idempotency-Key": "sos-camera-test-111"}
    first = await client.post(path, headers=headers)
    second = await client.post(path, headers=headers)
    assert first.status_code == second.status_code == 201
    assert cameras == ["sos_entrance"]
    assert len(second.json()["evidence"]) == 1

@pytest.mark.asyncio
async def test_sos_retries_critical_queue_and_evidence(site, monkeypatch):
    client, factory, settings = site
    monkeypatch.setattr("app.api.reporter.get_settings", lambda: settings)
    await login(client); await save_shop(client)
    path = ROOT + "/properties/1/sos"
    first = await client.post(path, headers={"X-Idempotency-Key": "sos-retry-check-111"})
    assert first.status_code == 201, first.text
    incident = first.json()
    assert incident["latitude"] == 18.52 and incident["longitude"] == 73.85
    assert incident["dispatch"] is None
    for key in ("sos-retry-check-111", "sos-second-tap-1111"):
        retry = await client.post(path, headers={"X-Idempotency-Key": key})
        assert retry.status_code == 201 and retry.json()["id"] == incident["id"]
    queue = await client.get(ROOT + "/properties/1/cases", params={"severity": "CRITICAL"})
    assert queue.json()["items"][0]["incident_type"] == "SOS"
    upload = await client.post(path + f'/{incident["id"]}/evidence',
        files={"file": ("proof.jpg", b"\xff\xd8test", "image/jpeg")}, headers={"X-Idempotency-Key": "sos-evidence-111111"})
    assert upload.status_code == 200, upload.text
    assert len(upload.json()["evidence"]) == 1
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(ReporterIncident)) == 1
        assert await session.scalar(select(NotificationOutbox.id).where(NotificationOutbox.dedupe_key == f'sos:{incident["id"]}:urgent'))
    cross_origin = await client.post(path, headers={"Origin": "https://untrusted.example", "X-Idempotency-Key": "sos-cross-origin-111"})
    assert cross_origin.status_code == 403

@pytest.mark.asyncio
async def test_button_auth_scope_retries_revocation_and_owner_revocation(site):
    client, factory, _ = site
    await login(client); await save_shop(client)
    registered = await client.post(ROOT + "/properties/1/panic-buttons", json={"name": "Front desk"})
    assert registered.status_code == 201
    device = registered.json()
    listed = await client.get(ROOT + "/properties/1/panic-buttons")
    assert "token" not in listed.json()[0]
    async with factory() as session:
        row = await session.get(PanicButton, device["id"])
        assert row.token_hash == hashlib.sha256(device["token"].encode()).hexdigest()
    headers = {"X-Panic-Token": device["token"], "X-Idempotency-Key": "physical-press-1111"}
    bad = await client.post(device["press_url"], headers={**headers, "X-Panic-Token": "x" * 43})
    assert bad.status_code == 403
    first = await client.post(device["press_url"], headers=headers)
    assert first.status_code == 201, first.text
    assert "evidence" not in first.json()
    retry = await client.post(device["press_url"], headers=headers)
    assert retry.json()["id"] == first.json()["id"]
    wrong_property = await client.delete(ROOT + f'/properties/2/panic-buttons/{device["id"]}')
    assert wrong_property.status_code == 404
    async with factory() as session:
        member = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == 1, PropertyMembership.property_id == 1))
        member.active = False; await session.commit()
    assert (await client.post(device["press_url"], headers=headers)).status_code == 403
    async with factory() as session:
        member = await session.get(PropertyMembership, member.id); member.active = True; await session.commit()
    assert (await client.delete(ROOT + f'/properties/1/panic-buttons/{device["id"]}')).status_code == 204
    assert (await client.post(device["press_url"], headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_invalid_panic_credentials_are_throttled_but_valid_emergency_is_not(site, monkeypatch):
    from app.core.rate_limit import SlidingWindowRateLimiter
    client, _, _ = site
    monkeypatch.setattr("app.api.sos.panic_invalid_credential_limiter", SlidingWindowRateLimiter(1))
    await login(client); await save_shop(client)
    registered = await client.post(ROOT + "/properties/1/panic-buttons", json={"name": "Reception"})
    button = registered.json()
    headers = {"X-Panic-Token": "x" * 43, "X-Idempotency-Key": "invalid-button-key-1"}
    assert (await client.post(button["press_url"], headers=headers)).status_code == 403
    blocked = await client.post(button["press_url"], headers={**headers, "X-Idempotency-Key": "invalid-button-key-2"})
    assert blocked.status_code == 429
    valid = await client.post(button["press_url"], headers={
        "X-Panic-Token": button["token"], "X-Idempotency-Key": "valid-button-key-1111"})
    assert valid.status_code == 201

@pytest.mark.asyncio
async def test_coordinates_validation_and_backward_compatible_edit(site):
    client, factory, _ = site
    await login(client); await save_shop(client)
    for change in ({"latitude": 19}, {"latitude": 91, "longitude": 73}):
        response = await client.patch(ROOT + "/properties/1", json={"name": "Shop", "address": "11 North Street", **change})
        assert response.status_code == 422
    assert (await client.patch(ROOT + "/properties/1", json={"name": "Renamed shop", "address": "11 North Street"})).status_code == 200
    async with factory() as session:
        shop = await session.get(Property, 1); assert shop.latitude == 18.52

@pytest.mark.asyncio
async def test_sos_offers_nearest_eligible_marshal_and_preserves_snapshot(factory):
    async with factory() as session:
        shop = await session.get(Property, 1); shop.latitude = 18.52; shop.longitude = 73.85
        availability = await session.get(MarshalAvailability, 1)
        availability.latitude, availability.longitude = 18.52, 73.8501
        availability.location_updated_at = datetime.now(timezone.utc)
        availability.location_accuracy_m = 10
        user = User(id=3, subject="test-owner", display_name="Owner")
        session.add(user); await session.flush()
        session.add(PropertyMembership(user_id=3, property_id=1, role="owner")); await session.flush()
        incident, created = await trigger_sos(session, 1, user, "sos-immediate-offer-111")
        assert created
        await session.commit()
        assignment = await session.scalar(select(Assignment).where(Assignment.reporter_incident_id == incident.id))
        assert assignment and assignment.status == "OFFERED"
        detail = await CaseService(session).detail(1, "reporter", incident.id)
        assert detail.severity == "CRITICAL"
        shop.latitude = 19
        replay, created = await trigger_sos(session, 1, user, "sos-immediate-offer-111")
        assert not created
        assert replay.id == incident.id and replay.latitude == 18.52

@pytest.mark.asyncio
async def test_sos_idempotency_key_cannot_reuse_manual_report(factory):
    async with factory() as session:
        membership = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == 1))
        membership.role = "owner"; await session.flush()
        with pytest.raises(ApplicationError) as exc:
            await trigger_sos(session, 1, await session.get(User, 1), "reporter-incident-1")
        assert exc.value.code == "IDEMPOTENCY_CONFLICT"

@pytest.mark.asyncio
async def test_sos_auth_gps_description_and_unavailable_gps(site, factory):
    client, session_factory, _ = site
    unauthenticated = await client.post("/api/v1/reporter/properties/1/sos", headers={"X-Idempotency-Key": "sos-unauthenticated-1"})
    assert unauthenticated.status_code == 401
    await login(client); await save_shop(client)
    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    path = "/api/v1/reporter/properties/1/sos"
    without_gps = await client.post(path, headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-no-gps-0000001"})
    assert without_gps.status_code == 201, without_gps.text
    assert without_gps.json()["latitude"] == 18.52
    assert without_gps.json()["device_latitude"] is None

@pytest.mark.asyncio
async def test_sos_records_distinct_gps_and_rejects_invalid_coordinates(site):
    client, _, _ = site
    await login(client); await save_shop(client)
    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    path = "/api/v1/reporter/properties/1/sos"
    with_gps = await client.post(path, headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-with-gps-000001"}, json={
        "description": "Smoke near the entry", "device_latitude": 18.51, "device_longitude": 73.84,
        "device_location_accuracy": 12.5, "device_location_recorded_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()})
    assert with_gps.status_code == 201, with_gps.text
    incident = with_gps.json()
    assert incident["latitude"] == 18.52 and incident["longitude"] == 73.85
    assert incident["device_latitude"] == 18.51 and incident["device_location_accuracy"] == 12.5
    assert incident["description"] == "Smoke near the entry"
    invalid = await client.post(path, headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-invalid-coordinates"}, json={
        "device_latitude": 91, "device_longitude": 73, "device_location_recorded_at": datetime.now(timezone.utc).isoformat()})
    assert invalid.status_code == 422

@pytest.mark.asyncio
async def test_sos_uses_current_gps_only_after_explicit_location_source_choice(site):
    client, _, _ = site
    await login(client)
    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    path = "/api/v1/reporter/properties/1/sos"
    gps = {"dispatch_location_source": "reporter", "device_latitude": 18.51,
        "device_longitude": 73.84, "device_location_accuracy": 18,
        "device_location_recorded_at": datetime.now(timezone.utc).isoformat()}
    missing = await client.post(path, headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-no-location-gps-1"})
    assert missing.status_code == 409
    response = await client.post(path, headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-current-gps-destination"}, json=gps)
    assert response.status_code == 201, response.text
    assert response.json()["location_source"] == "reporter"
    assert response.json()["latitude"] == 18.51 and response.json()["longitude"] == 73.84
    assert response.json()["address"] is None

@pytest.mark.asyncio
async def test_sos_dispatch_domain_failure_keeps_incident_and_escalates(site, monkeypatch):
    client, factory, _ = site
    await login(client); await save_shop(client)
    async def unavailable(*args, **kwargs):
        raise ApplicationError("DISPATCH_TEMPORARY_FAILURE", "Dispatch unavailable", 503)
    monkeypatch.setattr("app.services.sos.DispatchService.dispatch_next_reporter", unavailable)
    response = await client.post(ROOT + "/properties/1/sos", headers={"X-Idempotency-Key": "sos-dispatch-failure-1"})
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["incident_type"] == "SOS" and item["dispatch"] is None
    async with factory() as session:
        queued = await session.scalar(select(NotificationOutbox.id).where(NotificationOutbox.dedupe_key == f"sos:{item['id']}:dispatch-failure"))
        assert queued is not None


@pytest.mark.asyncio
async def test_sos_burst_is_audited_but_does_not_block_a_new_emergency(site, monkeypatch):
    from app.core.rate_limit import SlidingWindowRateLimiter
    client, factory, _ = site
    monkeypatch.setattr("app.api.sos.sos_activity_limiter", SlidingWindowRateLimiter(1))
    await login(client); await save_shop(client)
    path = ROOT + "/properties/1/sos"
    first = await client.post(path, headers={"X-Idempotency-Key": "sos-burst-first-1111", "X-Device-ID": "registered-phone-a"})
    duplicate = await client.post(path, headers={"X-Idempotency-Key": "sos-burst-duplicate-1", "X-Device-ID": "registered-phone-b"})
    assert first.status_code == 201 and duplicate.status_code == 201
    assert duplicate.json()["id"] == first.json()["id"]

    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    cancelled = await client.post(f"/api/v1/reporter/incidents/{first.json()['id']}/cancel",
        headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-burst-cancel-1111"})
    assert cancelled.status_code == 200
    legitimate_repeat = await client.post(path, headers={"X-Idempotency-Key": "sos-legitimate-repeat-1", "X-Device-ID": "registered-phone-b"})
    assert legitimate_repeat.status_code == 201
    assert legitimate_repeat.json()["id"] != first.json()["id"]

    async with factory() as session:
        signals = await session.scalar(select(func.count()).select_from(AuditRecord).where(AuditRecord.action == "SOS_RATE_SIGNAL"))
        incidents = await session.scalar(select(func.count()).select_from(ReporterIncident).where(ReporterIncident.incident_type == "SOS"))
        assert signals >= 2 and incidents == 2

@pytest.mark.asyncio
async def test_sos_owner_notification_provider_failure_is_recorded_and_retryable(site):
    from app.services.expo_push import ExpoPushWorker
    client, factory, _ = site
    await login(client); await save_shop(client)
    created = await client.post(ROOT + "/properties/1/sos", headers={"X-Idempotency-Key": "sos-push-failure-001"})
    assert created.status_code == 201, created.text
    incident_id = created.json()["id"]
    async with factory() as session:
        session.add(UserDeviceToken(user_id=1, device_id="sos-test-device", provider="expo", push_token="ExpoPushToken[sos-test]"))
        session.add(NotificationPreference(user_id=1, category="INCIDENT_UPDATES", enabled=True))
        await session.commit()
        row = await session.scalar(select(NotificationOutbox).where(NotificationOutbox.dedupe_key == f"sos:{incident_id}:owner-receipt"))
        row_id = row.id
    worker = ExpoPushWorker(factory, transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    assert await worker.run_once() >= 1
    async with factory() as session:
        row = await session.get(NotificationOutbox, row_id)
        attempt = await session.scalar(select(NotificationAttempt).where(NotificationAttempt.outbox_id == row_id))
        assert row.status == "PENDING" and attempt is not None and attempt.status == "FAILED"

@pytest.mark.asyncio
async def test_sos_cancellation_only_before_acceptance_and_is_idempotent(site):
    client, factory, _ = site
    await login(client); await save_shop(client)
    created = await client.post(ROOT + "/properties/1/sos", headers={"X-Idempotency-Key": "sos-cancel-create-1"})
    assert created.status_code == 201, created.text
    incident_id = created.json()["id"]
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(User(id=4, subject="marshal-offered", email="offered@example.test", display_name="Marshal"))
        session.add(MarshalProfile(id=4, user_id=4, property_id=1, active=True, capacity=1, verification_status="APPROVED"))
        await session.flush()
        session.add(Assignment(property_id=1, reporter_incident_id=incident_id, marshal_profile_id=4,
            status="OFFERED", offered_at=now, expires_at=now + timedelta(minutes=5),
            idempotency_key="offered-cancel-test"))
        await session.commit()
    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    response = await client.post(f"/api/v1/reporter/incidents/{incident_id}/cancel", headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-cancel-action-1"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "DISMISSED"
    repeated = await client.post(f"/api/v1/reporter/incidents/{incident_id}/cancel", headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-cancel-action-1"})
    assert repeated.status_code == 200 and repeated.json()["status"] == "DISMISSED"
    async with factory() as session:
        incident = await session.get(ReporterIncident, incident_id)
        assert incident.status == "DISMISSED"
        assignment = await session.scalar(select(Assignment).where(Assignment.reporter_incident_id == incident_id))
        assert assignment.status == "CANCELLED"

@pytest.mark.asyncio
async def test_reporter_cannot_cancel_after_marshal_accepts(site):
    client, factory, _ = site
    await login(client); await save_shop(client)
    created = await client.post(ROOT + "/properties/1/sos", headers={"X-Idempotency-Key": "sos-cancel-accepted-1"})
    assert created.status_code == 201, created.text
    incident_id = created.json()["id"]
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(User(id=4, subject="marshal-accepted", email="marshal@example.test", display_name="Marshal"))
        session.add(MarshalProfile(id=4, user_id=4, property_id=1, active=True, capacity=1, verification_status="APPROVED"))
        await session.flush()
        session.add(Assignment(property_id=1, reporter_incident_id=incident_id, marshal_profile_id=4,
            status="ACCEPTED", offered_at=now, accepted_at=now, expires_at=now + timedelta(minutes=5),
            idempotency_key="accepted-cancel-test"))
        await session.commit()
    auth = await client.post("/api/v1/auth/login", json={"email": "owner@example.test", "password": "Dashboard-test-pass123"})
    token = auth.json()["access_token"]
    response = await client.post(f"/api/v1/reporter/incidents/{incident_id}/cancel",
        headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": "sos-cancel-after-accept"})
    assert response.status_code == 409

def test_sos_migration_round_trip():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, inspect, MetaData, Table, Column, Integer
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).parents[1] / "alembic/versions/0025_sos.py"
    spec = importlib.util.spec_from_file_location("sos_migration", path)
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        metadata = MetaData()
        Table("properties", metadata, Column("id", Integer, primary_key=True))
        Table("users", metadata, Column("id", Integer, primary_key=True))
        metadata.create_all(connection)
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        assert "panic_buttons" in inspect(connection).get_table_names()
        assert {"latitude", "longitude"} <= {c["name"] for c in inspect(connection).get_columns("properties")}
        migration.downgrade()
        assert "panic_buttons" not in inspect(connection).get_table_names()
        assert [c["name"] for c in inspect(connection).get_columns("properties")] == ["id"]
    engine.dispose()

def test_sos_device_location_migration_round_trip():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, inspect, MetaData, Table, Column, Integer
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).parents[1] / "alembic/versions/0026_sos_device_location.py"
    spec = importlib.util.spec_from_file_location("sos_location_migration", path)
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        metadata = MetaData()
        Table("reporter_incidents", metadata, Column("id", Integer, primary_key=True))
        metadata.create_all(connection)
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        names = {column["name"] for column in inspect(connection).get_columns("reporter_incidents")}
        assert {"device_latitude", "device_longitude", "device_location_accuracy", "device_location_recorded_at"} <= names
        migration.downgrade()
        assert [column["name"] for column in inspect(connection).get_columns("reporter_incidents")] == ["id"]
    engine.dispose()

def test_active_sos_index_rejects_concurrent_duplicate_state():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, inspect, MetaData, Table, Column, Integer, String
    from sqlalchemy.exc import IntegrityError as SQLIntegrityError
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).parents[1] / "alembic/versions/0027_active_sos_uniqueness.py"
    spec = importlib.util.spec_from_file_location("active_sos_migration", path)
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        table = Table("reporter_incidents", MetaData(), Column("id", Integer, primary_key=True),
            Column("property_id", Integer), Column("reporter_user_id", Integer),
            Column("incident_type", String), Column("status", String))
        table.create(connection)
        migration.op = Operations(MigrationContext.configure(connection)); migration.upgrade()
        connection.execute(table.insert().values(id=1, property_id=1, reporter_user_id=1, incident_type="SOS", status="RECEIVED"))
        with pytest.raises(SQLIntegrityError):
            connection.execute(table.insert().values(id=2, property_id=1, reporter_user_id=1, incident_type="SOS", status="RECEIVED"))
        connection.execute(table.update().where(table.c.id == 1).values(status="DISMISSED"))
        connection.execute(table.insert().values(id=2, property_id=1, reporter_user_id=1, incident_type="SOS", status="RECEIVED"))
        migration.downgrade()
        assert "uq_reporter_active_sos" not in {index["name"] for index in inspect(connection).get_indexes("reporter_incidents")}
    engine.dispose()
