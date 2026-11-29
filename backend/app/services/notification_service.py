"""Optional webhook adapter using the application's existing durable outbox.

Only explicitly addressed webhook jobs are claimed. Native push, SMS and other
provider jobs retain their existing delivery paths and retry semantics.
"""

from datetime import datetime, timezone

import httpx

from app.repositories.dispatch import OutboxRepository
from app.services.dispatch_workers import DeliveryResult, ExternalAlertDispatcher


class WebhookProvider:
    name = "webhook"

    def __init__(self, client, url: str, token: str):
        self.client, self.url, self.token = client, url, token

    async def deliver(self, destination, event_type, payload, idempotency_key):
        try:
            response = await self.client.post(
                self.url,
                json={
                    "destination": destination,
                    "kind": event_type,
                    "payload": payload,
                },
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Idempotency-Key": idempotency_key,
                },
                timeout=10,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            return DeliveryResult(delivered=False, error="PROVIDER_UNAVAILABLE")
        if not 200 <= response.status_code < 300:
            return DeliveryResult(delivered=False, error=f"HTTP_{response.status_code}")
        return DeliveryResult(
            delivered=True,
            provider_message_id=response.headers.get("X-Delivery-ID", "")[:255] or None,
        )


class WebhookDispatcher(ExternalAlertDispatcher):
    async def run_once(self, limit=50):
        async with self.session_factory() as session, session.begin():
            rows = await OutboxRepository(session).claim_batch(
                self.worker_id,
                datetime.now(timezone.utc),
                limit,
                destination_prefixes=("webhook:",),
            )
            jobs = [
                (row.id, row.destination, row.kind, row.payload, row.dedupe_key)
                for row in rows
            ]
        return await self._deliver_jobs(jobs)
