# Dispatch and notification operations

The merged application uses the newer `main` authentication, case and dispatch
systems. The November 28 standalone bearer-token dashboard and its separate
timeout worker have been superseded.

## Current application workflow

- [Dashboard sign-in and property management](dashboard.md)
- [Rules, dispatch configuration and worker operations](rules-dispatch.md)
- [Marshal onboarding and verification](marshal-onboarding.md)
- [Reporter setup and evidence](reporter-completion.md)

Use the existing account sign-in and property membership checks. The dashboard
uses its HttpOnly session cookie; native apps use the existing reporter token.
Do not bypass marshal onboarding or provision an unverified responder through
the older token script. The native marshal application is `mobile/marshal-app`.

Current response progress is acceptance → en route → on scene → investigating
→ pending review. A property owner or dispatcher then approves closure or returns
the investigation for more work. Marshals do not directly mark work completed.
The API process owns the existing timeout/escalation worker; a second standalone
worker with the old service signature must not be started.

Broadcast/team offers, responder locations, messages, evidence uploads, supervisor
review and native push support remain intact from current `main`.

## Evidence carried forward from the branch

New camera evidence references its Frigate event, rather than the camera's current
frame. The catalog adds snapshots/clips when they first become available, including
source-end clips, without duplicating an existing media type. Legacy snapshot
records continue to resolve through their associated event.

Operator grants remain bound to the authenticated actor, property, case, evidence
and media source. Marshal grants retain their assignment binding and live
membership checks. The merge fixes null assignment bindings for ordinary operator
evidence and accepts the camera/reporter source names emitted by marshal grants.
CLIP records work through the current operator/marshal case APIs. Frigate clip
proxying has bounded sizes/timeouts and fixed event-specific paths.

Active camera alerts are filtered before database pagination. Dashboard alert
previews are fetched independently of the recent-event list, so recent closed
events do not hide older active alerts. Full browsing remains in the existing
incident/case workspace.

## Optional webhook provider

The branch's webhook worker has been adapted to the existing outbox repository,
claim leases, attempt records, backoff and exhaustion states. It claims only
destinations beginning with `webhook:`. Native push, SMS, voice and other existing
destinations keep their existing providers and workers. No webhook job is created
automatically and no provider was contacted during verification.

Configure these settings in the worker environment:

```dotenv
NOTIFICATION_WEBHOOK_URL=https://your-provider.example/securepulse
NOTIFICATION_WEBHOOK_TOKEN=your-provider-credential
```

Then run from `backend`:

```powershell
python -m app.workers.notifications
```

`--once` processes one batch. Production mode requires HTTPS. The receiver gets
`destination`, `kind` and `payload`, with bearer authorization and the outbox
dedupe key in `Idempotency-Key`. It must deduplicate that key, validate the
destination and route only to its intended audience. A 2xx response
acknowledges acceptance; optional `X-Delivery-ID` is persisted as a receipt.

Delivery remains at least once: a provider acceptance followed by a database
failure may retry. The existing outbox policy retries failed jobs with exponential
delay/jitter and marks them `EXHAUSTED` after five failed attempts. Inspect
`notification_outbox` and `notification_attempts`; provider acceptance does not prove
delivery to a phone. Keep credentials out of source control.

See [merge verification](../status/merge-verification-2026-11-29.md) for the checks
performed and the live infrastructure checks that remain outstanding.
