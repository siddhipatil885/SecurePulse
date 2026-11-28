"""SQL-backed dispatch acceptance tests. No live provider, MQTT, or customer DB."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.auth import Principal, get_current_principal
from app.core.dependencies import get_session, get_mutation_rate_limiter
from app.core.rate_limit import SlidingWindowRateLimiter
from app.database.base import Base
from app.main import app
from app.models import Camera, Property, PropertyMembership, SecurityEvent, User
from app.models.operations import (
    Assignment,
    AssignmentEvent,
    AuditRecord,
    MarshalAvailability,
    MarshalProfile,
    NotificationOutbox,
)
from app.services.dispatch_service import DispatchService


@pytest_asyncio.fixture
async def dispatch_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add_all(
            [
                Property(id=1, slug="dispatch-test", name="Property"),
                Property(id=2, slug="other", name="Other"),
            ]
        )
        for id in (1, 2, 3):
            session.add(User(id=id, subject=f"marshal-{id}", active=True))
        await session.flush()
        session.add(
            Camera(id=1, property_id=1, name="Door", frigate_camera_name="door")
        )
        for id in (1, 2, 3):
            property_id = 1 if id < 3 else 2
            session.add(
                PropertyMembership(
                    user_id=id, property_id=property_id, role="marshal", active=True
                )
            )
            session.add(
                MarshalProfile(
                    id=id, user_id=id, property_id=property_id, active=True, capacity=1
                )
            )
        await session.flush()
        for id in (1, 2, 3):
            session.add(
                MarshalAvailability(
                    marshal_profile_id=id, on_duty=True, available=True, updated_at=now
                )
            )
        for id in (1, 2, 3):
            session.add(
                SecurityEvent(
                    id=id,
                    property_id=1,
                    camera_id=1,
                    event_type="INTRUSION",
                    object_type="person",
                    confidence=0.9,
                    timestamp=now,
                    severity="HIGH",
                    status="CONFIRMED" if id != 2 else "OPEN",
                    event_metadata={},
                )
            )
            if id != 2:
                session.add(
                    AuditRecord(
                        property_id=1,
                        actor_subject="reporter:owner",
                        action="INCIDENT_CONFIRMED_BY_OWNER",
                        resource_type="security_event",
                        resource_id=str(id),
                        correlation_id=str(uuid4()),
                        details={},
                    )
                )
        await session.commit()
    identity = {
        "principal": Principal("operator", frozenset({"read", "write"}), frozenset({1}))
    }

    async def db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = db
    app.dependency_overrides[get_current_principal] = lambda: identity["principal"]
    app.dependency_overrides[get_mutation_rate_limiter] = lambda: (
        SlidingWindowRateLimiter(1000)
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, factory, identity
    app.dependency_overrides.clear()
    await engine.dispose()


def request():
    return {"request_id": str(uuid4()), "reason": "Reviewed confirmed incident"}


def marshal(identity, id=1):
    identity["principal"] = Principal(
        f"marshal-{id}",
        frozenset({"dispatch:respond"}),
        frozenset({1 if id < 3 else 2}),
    )


async def command(client, row, action, **extra):
    return await client.post(
        f"/api/v1/marshal/assignments/{row['id']}/commands",
        json={
            **request(),
            "command": action,
            "expected_version": row["version"],
            **extra,
        },
    )


@pytest.mark.asyncio
async def test_confirmation_is_mandatory_and_request_retries_are_safe(dispatch_db):
    client, factory, _ = dispatch_db
    response = await client.post("/api/v1/incidents/2/dispatch", json=request())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "HUMAN_CONFIRMATION_REQUIRED"
    body = request()
    first = await client.post("/api/v1/incidents/1/dispatch", json=body)
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    assert (await client.post("/api/v1/incidents/1/dispatch", json=body)).json()[
        "id"
    ] == first.json()["id"]
    assert (
        await client.post("/api/v1/incidents/1/dispatch", json=request())
    ).status_code == 409
    assert (
        await client.post("/api/v1/incidents/3/dispatch", json=body)
    ).status_code == 409
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(Assignment)) == 1
        assert (
            await session.scalar(select(func.count()).select_from(NotificationOutbox))
            == 1
        )


@pytest.mark.asyncio
async def test_responder_lifecycle_ownership_versions_and_resolution(dispatch_db):
    client, factory, identity = dispatch_db
    row = (await client.post("/api/v1/incidents/1/dispatch", json=request())).json()
    marshal(identity, 2)
    assert (await command(client, row, "accept")).status_code == 403
    assert (
        await client.get(f"/api/v1/marshal/assignments/{row['id']}/incident")
    ).status_code == 404
    marshal(identity)
    detail = await client.get(f"/api/v1/marshal/assignments/{row['id']}/incident")
    assert detail.status_code == 200
    assert detail.json()["camera_name"] == "Door"
    assert "frigate_camera_name" not in detail.text
    assert len((await client.get("/api/v1/marshal/assignments")).json()) == 1
    assert (await command(client, row, "on_scene")).status_code == 409
    assert (
        await command(client, row, "accept", expected_version=999)
    ).status_code == 409
    retry_body = {**request(), "command": "accept", "expected_version": 1}
    response = await client.post(
        f"/api/v1/marshal/assignments/{row['id']}/commands", json=retry_body
    )
    assert response.status_code == 200, response.text
    assert (
        await client.post(
            f"/api/v1/marshal/assignments/{row['id']}/commands", json=retry_body
        )
    ).status_code == 200
    row = response.json()
    for action in ("en_route", "on_scene", "resolve"):
        response = await command(client, row, action)
        assert response.status_code == 200, response.text
        row = response.json()
    assert row["status"] == "RESOLVED"
    async with factory() as session:
        assert (await session.get(SecurityEvent, 1)).status == "RESOLVED"
        assert (
            await session.scalar(select(func.count()).select_from(AssignmentEvent)) == 5
        )


@pytest.mark.asyncio
async def test_expiry_reoffers_once_and_escalates_when_candidates_exhausted(
    dispatch_db,
):
    client, factory, identity = dispatch_db
    row = (await client.post("/api/v1/incidents/1/dispatch", json=request())).json()
    async with factory() as session:
        assignment = await session.get(Assignment, row["id"])
        assignment.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()
    marshal(identity)
    assert (await command(client, row, "accept")).json()["error"][
        "code"
    ] == "OFFER_EXPIRED"
    async with factory() as session:
        await DispatchService(session).expire(1)
    async with factory() as session:
        await DispatchService(session).expire(1)
        assignments = (
            await session.scalars(select(Assignment).order_by(Assignment.id))
        ).all()
        assert [a.status for a in assignments] == ["EXPIRED", "OFFERED"]
        assert assignments[1].marshal_profile_id == 2
        second_id = assignments[1].id
    marshal(identity, 2)
    response = await command(client, {"id": second_id, "version": 1}, "reject")
    assert response.status_code == 200, response.text
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(NotificationOutbox)
                .where(NotificationOutbox.kind == "DISPATCH_ESCALATION")
            )
            == 1
        )


@pytest.mark.asyncio
async def test_capacity_freshness_and_property_isolation(dispatch_db):
    client, factory, identity = dispatch_db
    async with factory() as session:
        availability = await session.get(MarshalAvailability, 2)
        availability.updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await session.commit()
    assert (
        await client.post("/api/v1/incidents/1/dispatch", json=request())
    ).status_code == 200
    assert (await client.post("/api/v1/incidents/3/dispatch", json=request())).json()[
        "error"
    ]["code"] == "NO_AVAILABLE_MARSHAL"
    marshal(identity, 2)
    response = await client.post(
        "/api/v1/marshal/availability", json={"on_duty": False, "available": True}
    )
    assert response.json()["available"] is False
    marshal(identity, 3)
    assert (await client.get("/api/v1/marshal/assignments")).json() == []
    identity["principal"] = Principal(
        "other", frozenset({"read", "write"}), frozenset({2})
    )
    assert (await client.get("/api/v1/dispatch/assignments")).json() == []
    assert (
        await client.post("/api/v1/incidents/1/dispatch", json=request())
    ).status_code == 404


@pytest.mark.asyncio
async def test_operator_resolution_cancels_assignment_atomically(dispatch_db):
    client, factory, _ = dispatch_db
    row = (await client.post("/api/v1/incidents/1/dispatch", json=request())).json()
    response = await client.post(
        "/api/v1/incidents/1/commands",
        json={
            "command": "resolve",
            "reason": "Resolved remotely",
            "correlation_id": str(uuid4()),
        },
    )
    assert response.status_code == 200, response.text
    async with factory() as session:
        assert (await session.get(Assignment, row["id"])).status == "CANCELLED"


@pytest.mark.asyncio
async def test_revoked_membership_prevents_response_and_availability(dispatch_db):
    client, factory, identity = dispatch_db
    row = (await client.post("/api/v1/incidents/1/dispatch", json=request())).json()
    async with factory() as session:
        membership = await session.scalar(
            select(PropertyMembership).where(PropertyMembership.user_id == 1)
        )
        membership.active = False
        await session.commit()
    marshal(identity)
    assert (await command(client, row, "accept")).status_code == 403
    assert (
        await client.post(
            "/api/v1/marshal/availability", json={"on_duty": True, "available": True}
        )
    ).status_code == 403
