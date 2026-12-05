"""Webhook compatibility, routing isolation and durable retry regressions."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from tests.test_dispatch import factory as factory
from app.models import NotificationOutbox, NotificationAttempt
from app.services.notification_service import WebhookDispatcher, WebhookProvider


@pytest.mark.asyncio
async def test_webhook_dispatcher_preserves_push_and_external_channel_jobs(factory):
    async with factory() as session, session.begin():
        for index, destination in enumerate(
            ("webhook:operations", "user:1", "sms:operations"), 1
        ):
            session.add(
                NotificationOutbox(
                    id=index,
                    property_id=1,
                    kind="REVIEW",
                    destination=destination,
                    dedupe_key=f"test-webhook-{index}",
                    status="PENDING",
                    payload={"incident_id": 1},
                )
            )
    requests = []

    def success(request):
        requests.append(request)
        return httpx.Response(202, headers={"X-Delivery-ID": "provider-123"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(success)) as client:
        worker = WebhookDispatcher(
            factory,
            WebhookProvider(client, "https://provider.test/notify", "test-only"),
            "webhook-test",
        )
        assert await worker.run_once() == 1
        assert await worker.run_once() == 0
    assert len(requests) == 1
    assert requests[0].headers["Idempotency-Key"] == "test-webhook-1"
    async with factory() as session:
        assert (await session.get(NotificationOutbox, 1)).status == "SENT"
        assert (await session.get(NotificationOutbox, 2)).status == "PENDING"
        assert (await session.get(NotificationOutbox, 3)).status == "PENDING"
        attempt = await session.scalar(select(NotificationAttempt))
        assert attempt.provider_reference == "provider-123"


@pytest.mark.asyncio
async def test_webhook_retry_survives_worker_restart_with_same_dedupe_key(factory):
    async with factory() as session, session.begin():
        session.add(
            NotificationOutbox(
                id=1,
                property_id=1,
                kind="REVIEW",
                destination="webhook:operations",
                dedupe_key="retry-webhook-1",
                status="PENDING",
                payload={},
            )
        )
    keys = []

    def respond(request):
        keys.append(request.headers["Idempotency-Key"])
        return httpx.Response(503 if len(keys) == 1 else 202)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert (
            await WebhookDispatcher(
                factory,
                WebhookProvider(client, "https://provider.test/notify", "test"),
                "worker-1",
            ).run_once()
            == 1
        )
        async with factory() as session, session.begin():
            row = await session.get(NotificationOutbox, 1)
            assert row.status == "FAILED"
            assert row.available_at.replace(tzinfo=timezone.utc) > datetime.now(
                timezone.utc
            )
            row.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert (
            await WebhookDispatcher(
                factory,
                WebhookProvider(client, "https://provider.test/notify", "test"),
                "worker-2",
            ).run_once()
            == 1
        )
    assert keys == ["retry-webhook-1", "retry-webhook-1"]
    async with factory() as session:
        assert (await session.get(NotificationOutbox, 1)).status == "SENT"


@pytest.mark.asyncio
async def test_native_delivery_does_not_claim_explicit_webhook_destinations(factory):
    from app.services.dispatch_workers import (
        NotificationDispatcher,
        RecordingFakeProvider,
    )
    from app.services.expo_push import ExpoPushWorker

    async with factory() as session, session.begin():
        session.add(
            NotificationOutbox(
                id=1,
                property_id=1,
                kind="REVIEW",
                destination="webhook:operations",
                dedupe_key="isolation-webhook-1",
                status="PENDING",
                payload={},
            )
        )
    assert (
        await NotificationDispatcher(
            factory, RecordingFakeProvider(), "fake-test"
        ).run_once()
        == 0
    )
    assert await ExpoPushWorker(factory).run_once() == 0
