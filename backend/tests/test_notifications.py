"""Provider retry, idempotency and dead-letter tests with a fake HTTP transport."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.base import Base
from app.models import Property
from app.models.operations import NotificationAttempt, NotificationOutbox
from app.services.notification_service import NotificationService


@pytest_asyncio.fixture
async def outbox_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Property(id=1, slug="notifications", name="Test"))
        await session.flush()
        session.add(
            NotificationOutbox(
                id=1,
                property_id=1,
                kind="OWNER_DETECTION_REVIEW",
                dedupe_key="incident:1:opened",
                status="PENDING",
                available_at=datetime.now(timezone.utc),
                payload={"audience": "property_owner"},
            )
        )
        await session.commit()
    yield factory
    await engine.dispose()


async def deliver(factory, handler, **kwargs):
    async with (
        factory() as session,
        httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
    ):
        return await NotificationService(
            session,
            client,
            webhook_url="https://provider.test/notify",
            webhook_token="test-only",
            **kwargs,
        ).deliver_next()


@pytest.mark.asyncio
async def test_retry_survives_new_session_and_preserves_provider_dedupe_key(outbox_db):
    keys = []

    def fail(request):
        keys.append(request.headers["Idempotency-Key"])
        return httpx.Response(503)

    assert await deliver(outbox_db, fail)
    async with outbox_db() as session:
        row = await session.get(NotificationOutbox, 1)
        assert row.status == "PENDING"
        assert row.available_at.replace(tzinfo=timezone.utc) > datetime.now(
            timezone.utc
        )
        row.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

    def success(request):
        keys.append(request.headers["Idempotency-Key"])
        return httpx.Response(202, headers={"X-Delivery-ID": "provider-receipt-1"})

    assert await deliver(outbox_db, success)
    assert keys == ["incident:1:opened"] * 2
    async with outbox_db() as session:
        assert (await session.get(NotificationOutbox, 1)).status == "SENT"
        attempts = (
            await session.scalars(
                select(NotificationAttempt).order_by(NotificationAttempt.id)
            )
        ).all()
        assert [row.status for row in attempts] == ["FAILED", "SENT"]
        assert attempts[1].provider_reference == "provider-receipt-1"
    assert not await deliver(
        outbox_db, lambda _: pytest.fail("Sent notification must not be sent again")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status,max_attempts", [(401, 8), (503, 1), (429, 1)])
async def test_permanent_or_exhausted_delivery_is_dead_lettered(
    outbox_db, status, max_attempts
):
    assert await deliver(
        outbox_db, lambda _: httpx.Response(status), max_attempts=max_attempts
    )
    async with outbox_db() as session:
        assert (await session.get(NotificationOutbox, 1)).status == "DEAD_LETTER"


@pytest.mark.asyncio
async def test_stale_marshal_offer_is_cancelled_without_provider_call(outbox_db):
    async with outbox_db() as session:
        row = await session.get(NotificationOutbox, 1)
        row.kind = "MARSHAL_OFFER"
        row.payload = {"assignment_id": 999}
        await session.commit()
    assert await deliver(
        outbox_db, lambda _: pytest.fail("Obsolete offer must never be sent")
    )
    async with outbox_db() as session:
        assert (await session.get(NotificationOutbox, 1)).status == "CANCELLED"
