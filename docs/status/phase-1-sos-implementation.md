# Phase 1 SOS Implementation

**Date:** 29 November 2026  
**Scope:** Local implementation only. No production database migration, real alert, live camera or external notification was used.

## Delivered

- Reporter home screen SOS requires a destructive confirmation action, shows GPS/submission progress, a retry action, and routes to incident status on success. The request keeps the same idempotency key and payload after uncertain network failure.
- The app requests a fresh foreground GPS fix when permission/services allow. If saved shop coordinates exist, GPS is attached separately and dispatch remains targeted to the shop. If they do not exist, the reporter must explicitly choose the current GPS position as the dispatch destination. A denied/unavailable GPS fix never silently substitutes a location.
- SOS accepts optional reporter description/GPS metadata and an explicit dispatch-location source, validates coordinate pairs, ranges, timestamp timezone/freshness and future skew, and retains the existing owner-only access/property rules.
- A new owner receipt notification is queued; marshal assignment uses the existing eligibility/dispatch service. Dispatch-domain failure is isolated from SOS receipt and queues dispatcher escalation. Provider delivery remains asynchronous through the existing outbox.
- New SOS cancellation endpoint permits the incident owner to dismiss an SOS and cancel an offer only while it is still `OFFERED`. Once accepted or later in the lifecycle, cancellation is refused and the reporter is directed to dispatch. Cancellation is audited and idempotent.
- Reporter incident detail displays the saved dispatch destination separately from the reporter GPS fix, live status, assignment status, evidence and timeline. Existing photo/video attachment and retry flows are reused.
- Operator detail now includes property name/address, reporter name/email, saved incident location, separate reporter GPS metadata, existing assignment information, evidence and lifecycle timeline.
- Database now has additive migrations `0026_sos_device_location` (supplemental GPS fields and location-source marker) and `0027_active_sos_uniqueness`; the second adds a partial unique index to prevent concurrent active SOS duplicates for the same property/reporter. Migrations were not applied to any deployment database.

## API changes

- Existing `POST /api/v1/reporter/properties/{property_id}/sos` remains compatible with an empty request body and existing `X-Idempotency-Key`. Optional JSON fields: `description`, `dispatch_location_source` (`property` or explicitly chosen `reporter`), `device_latitude`, `device_longitude`, `device_location_accuracy`, `device_location_recorded_at`.
- SOS incident responses now include `location_source` and optional `device_latitude`, `device_longitude`, `device_location_accuracy`, and `device_location_recorded_at`. Existing `latitude`/`longitude` represent the dispatch destination, which may be the saved property location or an explicitly selected current GPS position.
- `/api/v1/auth/me` property entries now include address and optional saved coordinates so the app can present the correct location-choice flow.
- Added `POST /api/v1/reporter/incidents/{incident_id}/cancel` with required `X-Idempotency-Key`; reporter bearer authentication is required. Only pre-acceptance SOS cancellation is allowed.
- Operator case detail includes `property_name`, `property_address`, `reporter_name`, `reporter_email`, and supplemental reporter GPS fields under `location`.

## Tests added

- Successful SOS with and without GPS, explicit separation of dispatch destination and device fix, description/accuracy/timestamp association.
- Invalid authentication and invalid coordinates.
- Dispatch-domain failure retains incident and queues escalation.
- Expo notification-provider failure is recorded and leaves the outbox retryable.
- Cancellation and idempotent cancellation replay; cancellation after marshal acceptance is refused.
- PostgreSQL-gated concurrent SOS requests with distinct idempotency keys produce one active incident.
- Round-trip migration checks for GPS/source columns and the active-SOS unique index.

Existing tests continue to cover unauthorized properties, active-SOS repeat taps, evidence upload/private access, marshal eligibility and dispatch offer, and SOS idempotency conflict.

## Verification and limits

- `python -m pytest tests/test_sos.py -q` was attempted but could not start: this environment's Python 3.14 has no `pytest` module. Dependencies were not installed. The PostgreSQL concurrency test was added but not executed here.
- Python AST parsing passed for the nine changed Python modules/tests/migrations.
- `git diff --check` passed; Git emitted only a line-ending normalization warning for the rewritten reporter SOS component.
- Reporter/dashboard `node_modules` are absent, so their TypeScript/unit/browser suites could not be run. No native Android/iOS build or physical device was available/used.
- No actual Expo push, external provider, Frigate/MQTT camera, physical panic button or real emergency response was exercised. A single laptop webcam remains the only available physical camera; this work makes no multiple-camera acceptance claim.
- Apply migrations `0026` and `0027` only through the normal reviewed deployment process. They were not run here.
