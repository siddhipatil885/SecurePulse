"""Regression checks for historical evidence and complete alert pagination."""
# ruff: noqa: F811 -- Imported pytest fixtures are deliberately used by name.

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from fastapi import Response

from tests.test_dispatch import dispatch_db  # noqa: F401
from tests.test_event_processor import make_detection, make_processor
from app.core.auth import Principal, get_websocket_principal
from app.core.config import Settings
from app.models import Evidence, SecurityEvent


@pytest.mark.asyncio
async def test_late_source_clip_is_catalogued_without_duplicate_snapshot():
    existing = SecurityEvent(
        id=1, property_id=1, camera_id=1, status="CONFIRMED", event_metadata={}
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
    assert len(media) == 1
    assert media[0].type == "CLIP"
    assert media[0].file_path == "frigate://events/frigate-123/clip"
    assert existing.status == "CONFIRMED"


@pytest.mark.asyncio
async def test_legacy_snapshot_grant_proxies_its_event_and_rechecks_property(
    dispatch_db, monkeypatch
):
    client, factory, identity = dispatch_db
    settings = Settings(
        jwt_secret="test-evidence-signing-secret-at-least-32-characters"
    )
    monkeypatch.setattr("app.api.evidence.get_settings", lambda: settings)
    calls = []

    async def media(event, kind, range_header):
        calls.append((event.frigate_event_id, kind, range_header))
        return Response(b"historical-event-image", media_type="image/jpeg")

    monkeypatch.setattr("app.api.evidence.event_media", media)
    async with factory() as session:
        event = await session.get(SecurityEvent, 1)
        event.frigate_event_id = "source-event-123"
        session.add(
            Evidence(
                id=1,
                event_id=1,
                type="SNAPSHOT",
                file_path="/api/v1/frigate/cameras/door/snapshot",
                timestamp=event.timestamp,
            )
        )
        await session.commit()
    grant = await client.post("/api/v1/evidence/1/access")
    assert grant.status_code == 200, grant.text
    response = await client.get(grant.json()["url"])
    assert response.content == b"historical-event-image"
    assert calls == [("source-event-123", "snapshot", None)]
    identity["principal"] = Principal("operator", frozenset({"read"}), frozenset({2}))
    assert (await client.get(grant.json()["url"])).status_code == 404


@pytest.mark.asyncio
async def test_active_alert_pagination_includes_older_unresolved_incidents(dispatch_db):
    client, factory, _ = dispatch_db
    async with factory() as session:
        for id in (1, 2, 3):
            event = await session.get(SecurityEvent, id)
            event.status = "DISMISSED"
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
    response = await client.get("/api/v1/events?active_alerts=true&page_size=1")
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["id"] == old_id
    assert (await client.get("/api/v1/events?active_alerts=true&severity=HIGH")).json()[
        "total"
    ] == 0


@pytest.mark.asyncio
async def test_browser_websocket_auth_uses_protocol_header(monkeypatch):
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
    websocket = SimpleNamespace(
        headers={"sec-websocket-protocol": f"bearer, {token}"}, query_params={}
    )
    principal = await get_websocket_principal(websocket)
    assert principal.subject == "operator"
    assert principal.property_ids == frozenset({1})
