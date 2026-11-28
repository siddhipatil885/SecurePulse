"""At-least-once webhook delivery for the transactional outbox.

The configured provider must deduplicate Idempotency-Key. Row locks prevent
concurrent workers from delivering the same item, while retries survive restarts.
No network calls happen unless a notification worker is explicitly configured.
"""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select

from app.models.operations import Assignment, NotificationAttempt, NotificationOutbox


class NotificationService:
    def __init__(self, session, client, *, webhook_url, webhook_token, max_attempts=8):
        self.session = session
        self.client = client
        self.webhook_url = webhook_url
        self.webhook_token = webhook_token
        self.max_attempts = max_attempts

    async def deliver_next(self):
        now = datetime.now(timezone.utc)
        row = await self.session.scalar(
            select(NotificationOutbox)
            .where(
                NotificationOutbox.status == "PENDING",
                NotificationOutbox.available_at <= now,
            )
            .order_by(NotificationOutbox.available_at, NotificationOutbox.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if row is None:
            return False
        if row.kind == "MARSHAL_OFFER":
            assignment = await self.session.get(
                Assignment, row.payload.get("assignment_id")
            )
            if (
                assignment is None
                or assignment.status != "OFFERED"
                or assignment.expires_at.replace(tzinfo=timezone.utc) <= now
            ):
                row.status = "CANCELLED"
                await self.session.commit()
                return True
        attempt_number = 1 + (
            await self.session.scalar(
                select(func.count())
                .select_from(NotificationAttempt)
                .where(NotificationAttempt.outbox_id == row.id)
            )
        )
        error_code = None
        provider_reference = None
        permanent = False
        try:
            response = await self.client.post(
                self.webhook_url,
                json={
                    "notification_id": row.id,
                    "kind": row.kind,
                    "property_id": row.property_id,
                    "incident_id": row.security_event_id,
                    "payload": row.payload,
                },
                headers={
                    "Authorization": f"Bearer {self.webhook_token}",
                    "Idempotency-Key": row.dedupe_key,
                },
                timeout=10,
                follow_redirects=False,
            )
            if not 200 <= response.status_code < 300:
                error_code = f"HTTP_{response.status_code}"
                permanent = (
                    400 <= response.status_code < 500
                    and response.status_code not in {408, 429}
                )
            else:
                provider_reference = (
                    response.headers.get("X-Delivery-ID", "")[:255] or None
                )
        except httpx.HTTPError:
            error_code = "PROVIDER_UNAVAILABLE"
        self.session.add(
            NotificationAttempt(
                outbox_id=row.id,
                attempt_number=attempt_number,
                provider="webhook",
                status="FAILED" if error_code else "SENT",
                provider_reference=provider_reference,
                error_code=error_code,
                attempted_at=now,
            )
        )
        if error_code:
            row.status = (
                "DEAD_LETTER"
                if permanent or attempt_number >= self.max_attempts
                else "PENDING"
            )
            row.available_at = now + timedelta(
                seconds=min(3600, 5 * 2 ** (attempt_number - 1))
            )
        else:
            row.status = "SENT"
            row.sent_at = now
        await self.session.commit()
        return True
