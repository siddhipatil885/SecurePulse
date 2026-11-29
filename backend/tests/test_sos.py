"""SOS acceptance uses isolated SQL data and disabled notification delivery."""
from datetime import datetime, timedelta, timezone
import hashlib
import pytest
from sqlalchemy import select, func
from app.models import Property, ReporterIncident, Assignment, NotificationOutbox, PanicButton, User, PropertyMembership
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
        user = User(id=3, subject="test-owner", display_name="Owner")
        session.add(user); await session.flush()
        session.add(PropertyMembership(user_id=3, property_id=1, role="owner")); await session.flush()
        incident = await trigger_sos(session, 1, user, "sos-immediate-offer-111")
        await session.commit()
        assignment = await session.scalar(select(Assignment).where(Assignment.reporter_incident_id == incident.id))
        assert assignment and assignment.status == "OFFERED"
        detail = await CaseService(session).detail(1, "reporter", incident.id)
        assert detail.severity == "CRITICAL"
        shop.latitude = 19
        replay = await trigger_sos(session, 1, user, "sos-immediate-offer-111")
        assert replay.id == incident.id and replay.latitude == 18.52

@pytest.mark.asyncio
async def test_sos_idempotency_key_cannot_reuse_manual_report(factory):
    async with factory() as session:
        membership = await session.scalar(select(PropertyMembership).where(PropertyMembership.user_id == 1))
        membership.role = "owner"; await session.flush()
        with pytest.raises(ApplicationError) as exc:
            await trigger_sos(session, 1, await session.get(User, 1), "reporter-incident-1")
        assert exc.value.code == "IDEMPOTENCY_CONFLICT"


def test_sos_migration_round_trip():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, inspect, MetaData, Table, Column, Integer
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).parents[1] / "alembic/versions/0024_sos.py"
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
