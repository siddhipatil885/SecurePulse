"""Run the offer timeout/reassignment worker: python -m app.workers.dispatch.

Each incident is locked in its own transaction, so multiple workers are safe.
No notification providers are called by this worker.
"""

import argparse
import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.database.database import dispose_database, get_session_factory
from app.models.operations import Assignment
from app.services.dispatch_service import DispatchService

logger = logging.getLogger(__name__)


async def sweep(factory):
    async with factory() as session:
        ids = list(
            (
                await session.scalars(
                    select(Assignment.security_event_id)
                    .where(
                        Assignment.status == "OFFERED",
                        Assignment.expires_at <= datetime.now(timezone.utc),
                    )
                    .distinct()
                    .limit(100)
                )
            ).all()
        )
    for incident_id in ids:
        try:
            async with factory() as session:
                await DispatchService(session).expire(incident_id)
        except Exception:
            logger.exception(
                "Dispatch expiry failed", extra={"incident_id": incident_id}
            )


async def run(once=False):
    try:
        while True:
            await sweep(get_session_factory())
            if once:
                return
            await asyncio.sleep(5)
    finally:
        await dispose_database()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    asyncio.run(run(parser.parse_args().once))
