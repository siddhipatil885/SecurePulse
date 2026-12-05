# Phase 9: reliability fixes

**Date:** 2026-11-30  
**Scope:** resolve the three high-priority findings from the [integration audit](complete-integration-audit.md). All edits are local; no credentials or real notifications were used.

## Root causes

1. **Reporter/SOS reassignment:** `DispatchService.respond` and `expire` already reassigned camera incidents. For reporter incidents, they only queued a dispatcher escalation. The existing selector `dispatch_next_reporter` already enforced source locking, active-offer checks, membership, fresh availability, capacity, capabilities, priority, prior-attempt exclusion, and a bounded attempt count, so the gap was a missing call to that service.
2. **SOS abuse controls:** creation endpoints required authentication (except a panic button's hashed device credential), idempotency keys, and an active-SOS uniqueness constraint, but did not measure request velocity. A hard per-account reject could suppress a real later emergency.
3. **Push configuration:** `DISPATCH_NOTIFICATION_PROVIDER=disabled` is an intentional safe default; it prevents local development from contacting recipients and leaves durable outbox work queued. Expo/EAS project IDs and Android/iOS provider credentials are project-specific and not available in this repository. The server previously offered little startup indication that delivery was disabled or Expo API authentication was omitted.

## Implementation

### 1. Automatic reassignment

- On a reporter assignment decline or timeout, the existing transaction calls `dispatch_next_reporter` with the incident/property IDs, the original required capabilities, and a unique correlation ID.
- The selector excludes responders with declined/expired assignments and continues to require active property membership, an approved/enabled profile, fresh on-duty availability, remaining capacity, and any required property capabilities.
- Reporter incident row locking and the one-active-assignment check guard duplicate work. A concurrent/repeated timeout observes the already-transitioned assignment; retries cannot loop forever because prior attempts are counted and the existing limit is 20.
- If the fleet is exhausted or no eligible responder remains, `DISPATCH_ESCALATION_REQUIRED` is durably queued for dispatch. Assignment history and outbox offers remain transactionally coupled; failures roll back the decline/timeout rather than report a reassignment that did not commit.
- Existing assignment transition/outbox records notify dispatchers and the reporter projection; the new offer outbox targets the next marshal. Supervisor approval/rejection behavior is unchanged.

### 2. Emergency-safe SOS velocity signals

- Reporter, dashboard, and physical panic-button SOS creation routes now check a rolling 60-second signal bucket (default threshold 5; configure with `SOS_RATE_SIGNAL_PER_MINUTE`). Authenticated calls use account/property identity, plus a registered device identity when supplied by the app. Panic buttons use their database-validated button ID as device identity. The unauthenticated physical-button entry point separately applies a hard 30/minute per-peer limit to **invalid credentials only**; valid button credentials are never throttled.
- Exceeding the threshold writes `SOS_RATE_SIGNAL` to the audit log and emits a structured warning. **It never returns 429 and never rejects a valid SOS.** Existing idempotency and active-SOS uniqueness remain hard duplicate controls, so duplicate taps reuse the existing incident.
- Reporter app SOS requests send their SecureStore device ID when available. If no registered device ID exists, the account/property signal still applies.
- This is a soft emergency-safe control, not a hard ceiling on new SOS creation. A distributed edge/WAF rate policy can protect infrastructure, but it must preserve the authenticated emergency route and must not silently discard a valid new incident. The limiter itself is process-local; use gateway/shared telemetry for multi-instance aggregation.

### 3. Explicit push setup and diagnostics

- Development remains `APP_ENV=development` and `DISPATCH_NOTIFICATION_PROVIDER=disabled`; the worker does not send push, and notification intents remain durable in the outbox.
- `APP_ENV=staging` is now supported and applies the same authentication, database, and non-wildcard CORS requirements as production. The recording fake is restricted to development.
- Startup logs the selected push mode. Disabled delivery and an absent `EXPO_PUSH_ACCESS_TOKEN` are reported clearly without logging any secret. Expo push access tokens are optional at Expo's API layer, but this runbook requires one for staging.
- The Expo worker retains per-device ticket/receipt tracking, bounded retries, outbox dedupe, invalid-token deactivation, and failure receipts. Existing payload keys, channels, sounds, and notification routes are unchanged.
- The mobile apps already fail with actionable errors when the EAS project ID is missing. Expo-managed FCM/APNs credentials belong in the respective EAS project's credential store, not in the repository or `EXPO_PUBLIC_*` variables. Expo's setup guide describes project IDs, device tokens, Android FCM and iOS APNs requirements: [Expo push notification setup](https://docs.expo.dev/push-notifications/push-notifications-setup/), [FCM credentials](https://docs.expo.dev/push-notifications/fcm-credentials/).

## Staging push setup (manual, no credentials committed)

1. Create/select separate EAS projects for reporter and marshal apps. In each app's EAS `preview` environment, set `EXPO_PUBLIC_EXPO_PROJECT_ID` to that app's actual project UUID and `EXPO_PUBLIC_SERVER_URL` to the HTTPS staging API. The `preview` EAS build profile is the controlled staging build.
2. Configure Android FCM V1 service credentials and iOS APNs credentials in each corresponding EAS project using Expo's credential manager/dashboard. Do not put service-account JSON, APNs keys, or signing keys in source control or public Expo variables.
3. In the protected backend staging environment set `APP_ENV=staging`, `AUTH_ENABLED=true`, a unique JWT secret of at least 32 characters, `DATABASE_URL` for the staging PostgreSQL instance, exact HTTPS `CORS_ORIGINS`, `DISPATCH_NOTIFICATION_PROVIDER=expo`, and `EXPO_PUSH_ACCESS_TOKEN`. Keep `DISPATCH_NOTIFICATION_PROVIDER=disabled` in local development. No production auto-enable is added.
4. Apply migrations only to the staging database through the normal controlled migration process. Build/install each app through its EAS `preview` profile; grant push permission and register at least one reporter and marshal device.
5. Enable the relevant `INCIDENT_UPDATES` / `DISPATCH_UPDATES` preferences on those accounts. Use the app's push self-test and a clearly marked non-emergency test incident. Verify the assignment payload opens the intended assignment, worker receipts are persisted, and device delivery is observed on both Android and iOS. A provider ticket alone is not proof of physical delivery.
6. Check backend startup logs for explicit `expo` mode, notification attempts/outbox state, and provider errors. Revert the staging variable to `disabled` after acceptance if test delivery should stop; pending intents are not evidence of delivery.

No staging secrets, project IDs, device tokens, or credentials were available or configured during this change. No real notification was sent.

## Files changed

- `backend/app/services/dispatch_service.py` — reporter/SOS reassignment after decline/timeout.
- `backend/app/api/sos.py` — user/device/panic-button velocity signals, structured warning, and audit record.
- `backend/app/core/config.py`, `backend/app/main.py` — staging safety invariants and provider startup diagnostics.
- `backend/.env.example`, `backend/deployment/.env.example`, `backend/deployment/docker-compose.yml` — explicit environment setting and SOS signal threshold.
- `mobile/reporter-app/src/api/client.ts`, `mobile/reporter-app/src/components/SOSButton.tsx` — pass registered SecureStore device ID on SOS calls.
- `backend/tests/test_dispatch.py`, `backend/tests/test_sos.py`, `backend/tests/test_auth.py`, `backend/tests/integration/test_postgres_cases.py` — reassignment, exhaustion, timeout, rollback, SOS burst, and staging config coverage.
- `docs/status/complete-integration-audit.md` — updated disposition of the three findings.

## Tests

Requested suites were attempted after the code changes:

- Backend pytest (`test_dispatch.py`, `test_sos.py`, `test_auth.py`, PostgreSQL integration): **not executable in this workspace** because `pytest` is not installed and `backend/.venv` is absent. The PostgreSQL concurrency case is additionally opt-in with `RUN_POSTGRES_TESTS=1` and requires a disposable PostgreSQL schema; it was not run.
- Backend Python syntax compilation: **passed** for changed app and test modules. This does not execute tests or validate ORM/database behavior.
- Reporter app TypeScript check: **passed**.
- Reporter unit tests: **passed**, 24 tests across 4 files.
- Reporter navigation tests: **passed**, 29 tests across 6 suites.
- Provider calls in existing worker tests use mocked transports/fake providers; no live provider calls were made.
- `python -m compileall` is used as a syntax check where available; it does not replace pytest or database integration coverage.

## Remaining limitations and manual verification

- The SOS velocity limiter is process-local and intentionally observational to avoid dropping emergencies. Production abuse control needs shared edge telemetry and anomaly response; do not convert it to a blanket user-level reject.
- Reassignment concurrency, transaction rollback, PostgreSQL partial indexes, and migration compatibility require the disposable PostgreSQL acceptance suite.
- Real Expo/EAS project credentials, APNs/FCM setup, device registration, Android/iOS delivery, alarm behavior, and Expo receipt behavior remain unverified.
- Existing dashboard build/lint and browser-test dependency gaps from the integration audit remain unrelated to this phase.
- Manual review must verify a reporter-visible update, notification delivery to the next responder, retry exhaustion escalation, and preserved supervisor review on staging.
