"""Optional provider delivery: python -m app.workers.notifications [--once]."""

import argparse
import asyncio
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.database.database import dispose_database, get_session_factory
from app.services.notification_service import NotificationService


async def run(once=False):
    settings = get_settings()
    url = settings.notification_webhook_url
    parsed = urlsplit(url)
    if (
        not parsed.hostname
        or parsed.scheme not in {"http", "https"}
        or parsed.username
        or parsed.password
        or not settings.notification_webhook_token
    ):
        raise ValueError(
            "Configure NOTIFICATION_WEBHOOK_URL and NOTIFICATION_WEBHOOK_TOKEN before starting this worker."
        )
    if settings.app_env == "production" and parsed.scheme != "https":
        raise ValueError("Production notification providers require HTTPS.")
    try:
        async with httpx.AsyncClient() as client:
            while True:
                async with get_session_factory()() as session:
                    delivered = await NotificationService(
                        session,
                        client,
                        webhook_url=url,
                        webhook_token=settings.notification_webhook_token,
                    ).deliver_next()
                if once:
                    return
                if not delivered:
                    await asyncio.sleep(2)
    finally:
        await dispose_database()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    asyncio.run(run(parser.parse_args().once))
