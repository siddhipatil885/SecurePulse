"""Merge regressions using current cookie authentication and incident models."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest

from tests.test_dashboard import site as site, login
from tests.test_event_processor import make_detection, make_processor
from app.core.auth import get_websocket_principal
from app.core.config import Settings
from app.models import Evidence, SecurityEvent


@pytest.mark.asyncio
async def test_camera_clip_uses_current_case_cookie_and_rechecks_membership(
    site, monkeypatch
):
    from fastapi import Response
    from app.models import PropertyMembership
    from sqlalchemy import select

    client, factory, settings = site
    monkeypatch.setattr("app.api.operator_cases.get_settings", lambda: settings)
    calls = []

    async def recorded_clip(event, kind, range_header):
        calls.append((event.frigate_event_id, kind))
        return Response(b"historical-event-clip", media_type="video/mp4")

    monkeypatch.setattr("app.api.evidence.event_media", recorded_clip)
    async with factory() as session:
        event = await session.get(SecurityEvent, 1)
        event.frigate_event_id = "source-clip-1"
        evidence = await session.get(Evidence, 1)
        evidence.type, evidence.file_path = (
            "CLIP",
            "frigate://events/source-clip-1/clip",
        )
        await session.commit()
    await login(client)
    access = await client.post(
        "/api/v1/dashboard/properties/1/cases/camera/1/evidence/1/access"
    )
    assert access.status_code == 200, access.text
    url = access.json()["url"]
    response = await client.get(url)
    assert response.status_code == 200 and response.content == b"historical-event-clip"
    assert calls == [("source-clip-1", "clip")]
    assert (await client.get(url.replace("/camera/", "/reporter/"))).status_code == 401
    async with factory() as session:
        membership = await session.scalar(
            select(PropertyMembership).where(
                PropertyMembership.user_id == 1, PropertyMembership.property_id == 1
            )
        )
        membership.active = False
        await session.commit()
    assert (await client.get(url)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("expired", [False, True])
async def test_bearer_stream_negotiates_protocol_and_checks_expiration(
    monkeypatch, expired
):
    import asyncio
    from unittest.mock import AsyncMock
    from fastapi import WebSocketDisconnect
    from app.api import realtime
    from app.core.auth import Principal
    from app.core.exceptions import ApplicationError

    queue = asyncio.Queue()
    queue.put_nowait({"type": "heartbeat"})
    publisher = SimpleNamespace(
        subscribe=AsyncMock(return_value=queue), unsubscribe=AsyncMock()
    )
    monkeypatch.setattr(realtime, "get_event_publisher", lambda: publisher)
    identity = Principal("operator", frozenset({"read"}), frozenset({1}))
    authenticate = AsyncMock(
        return_value=identity,
        side_effect=ApplicationError("UNAUTHORIZED", "Session expired", 401)
        if expired
        else None,
    )
    monkeypatch.setattr(realtime, "get_websocket_principal", authenticate)
    websocket = SimpleNamespace(
        headers={"sec-websocket-protocol": "bearer, test-token"},
        accept=AsyncMock(),
        close=AsyncMock(),
        send_json=AsyncMock(side_effect=WebSocketDisconnect()),
    )
    await realtime.event_stream(websocket, identity)
    websocket.accept.assert_awaited_once_with(subprotocol="bearer")
    authenticate.assert_awaited_once()
    publisher.unsubscribe.assert_awaited_once_with(queue)
    if expired:
        websocket.close.assert_awaited_once_with(code=1008)
        websocket.send_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_late_clip_catalog_preserves_a_human_incident_status():
    existing = SecurityEvent(
        id=1, property_id=1, camera_id=1, status="ACKNOWLEDGED", event_metadata={}
    )
    processor, session, _, repository = make_processor(existing=existing)
    repository.evidence_types.return_value = {"SNAPSHOT"}
    await processor.process(
        make_detection(
            metadata={"lifecycle": "end", "has_snapshot": True, "has_clip": True}
        )
    )
    media = [
        call.args[0]
        for call in session.add.call_args_list
        if isinstance(call.args[0], Evidence)
    ]
    assert len(media) == 1 and media[0].type == "CLIP"
    assert media[0].file_path == "frigate://events/frigate-123/clip"
    assert existing.status == "ACKNOWLEDGED"


@pytest.mark.asyncio
async def test_alert_filter_precedes_pagination_and_enforces_cookie_membership(site):
    client, factory, _ = site
    await login(client)
    async with factory() as session:
        for index in range(30):
            session.add(
                SecurityEvent(
                    property_id=1,
                    camera_id=1,
                    event_type="INTRUSION",
                    object_type="person",
                    timestamp=datetime.now(timezone.utc),
                    confidence=0.9,
                    severity="HIGH",
                    status="CLOSED",
                    event_metadata={},
                )
            )
        old = SecurityEvent(
            property_id=1,
            camera_id=1,
            event_type="INTRUSION",
            object_type="person",
            timestamp=datetime.now(timezone.utc) - timedelta(days=1),
            confidence=0.9,
            severity="CRITICAL",
            status="ACKNOWLEDGED",
            event_metadata={},
        )
        session.add(old)
        await session.commit()
        old_id = old.id
    url = "/api/v1/dashboard/properties/1/incidents?active_alerts=true&severity=CRITICAL&page_size=1"
    result = await client.get(url)
    assert result.status_code == 200
    assert result.json()["total"] == 1
    assert result.json()["items"][0]["id"] == old_id
    assert (
        await client.get(url.replace("properties/1", "properties/3"))
    ).status_code == 403


@pytest.mark.asyncio
async def test_native_bearer_websocket_can_use_protocol_header(monkeypatch):
    settings = Settings(
        auth_enabled=True,
        jwt_secret="test-websocket-signing-secret-at-least-32-characters",
    )
    monkeypatch.setattr("app.core.auth.get_settings", lambda: settings)
    token = jwt.encode(
        {
            "sub": "operator",
            "scope": "read",
            "property_ids": [1],
            "exp": datetime.now(timezone.utc) + timedelta(minutes=1),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    principal = await get_websocket_principal(
        SimpleNamespace(
            headers={"sec-websocket-protocol": f"bearer, {token}"}, query_params={}
        )
    )
    assert principal.subject == "operator" and principal.property_ids == frozenset({1})
