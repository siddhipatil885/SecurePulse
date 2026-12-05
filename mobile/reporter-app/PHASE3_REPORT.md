# Phase 3 completion report

> Historical pre-merge report. The current application and validation are described
> in [the merge report](../../docs/status/merge-verification-2026-11-29.md).

Implementation is present locally. Automated backend/mobile checks pass. Live
camera playback and reconnection on physical Android/iOS devices have not been
validated, so this is not a claim of completed device acceptance or production
readiness. Phase 2 authentication, property selection, protected navigation,
settings, and existing backend ingestion remain in place.

## Implemented

- Real camera lists/details and frame-rate health observations from FastAPI and
  Frigate, including loading, offline, disabled, unknown, and upstream failures.
- Receive-only native WebRTC integration using the existing go2rtc SDP proxy;
  bounded retry, cancellation, timeout, foreground/focus/network cleanup, manual
  reconnect, and periodic signaling authorization renewal.
- Detection details with real event IDs, camera/property labels, timestamps,
  severity/status, exact event snapshots and optional recorded clips. No
  placeholder video, fake production events, or current-camera images passed
  off as historical evidence.
- Explicit false-alarm confirmation, persisted owner decision/time, original
  event retention, linked alert dismissal, server-confirmed UI updates.
- Owner incident form with category, description, location, explicit confirmation,
  existing-detection and manual-report paths, server incident ID/status, and
  identical-request retry protection.
- Server authorization for every camera/evidence request; active membership and
  property checks; owner-only mutations; request validation, audited state
  transitions, idempotency, and row locks coordinating ingestion with decisions.
- Owner-only detection outbox messages. Review, dismissal, ingestion, and report
  submission create no marshal assignment or dispatch notification. A future
  dispatcher guard requires persisted human confirmation, not MQTT metadata.

## Backend changes

The [pre-implementation audit](PHASE3_AUDIT.md) documents missing capabilities.
The [setup guide](PHASE3_SETUP.md) documents exact endpoint contracts and limits.
New reporter endpoints cover scoped SDP negotiation, event media, false alarms,
and incident submission; existing read endpoints gain health/detail fields.

Existing `SecurityEvent`, `IncidentStatusHistory`, `AuditRecord`, and
`NotificationOutbox` models are reused. No new migration, database rebuild,
Frigate/go2rtc rebuild, security-engine replacement, or dispatch algorithm was
introduced. CI now installs the existing test requirements, and PostgreSQL tests
reference the existing `0010_reporter_credentials` migration head.

## Successful validation

| Check | Observed result |
| --- | --- |
| Full backend `python -m pytest -q` | 232 passed; 7 PostgreSQL tests skipped |
| Mobile `npm test` | 20 Vitest tests and 6 Jest UI/navigation tests passed |
| `npm run typecheck` | Passed with no TypeScript errors |
| `npx expo install --check` | Dependencies are up to date for the installed Expo SDK |
| Android JavaScript/Hermes export | Passed |
| iOS JavaScript/Hermes export | Passed |
| FastAPI process startup and `/health` | Startup completed; HTTP 200, using isolated non-production settings |
| Expo Metro startup and `/status` | Server started; `packager-status:running` |
| `git diff --check` | Passed |

Backend tests exercise real SQL against isolated SQLite databases and mocked
Frigate/go2rtc HTTP transports. They cover cross-property access, membership
revocation, real-response health parsing including stale/failed telemetry,
disabled/oversized/invalid signaling, event-specific media and ranges, media
type/size rejection, owner-only decisions, invalid states, audit persistence,
idempotency, manual reports, and no automatic dispatch. Source-end updates also
preserve `CONFIRMED` decisions. Mobile tests cover API headers/contracts, receive
only signaling, retry bounds, timeouts, cancellation, authorization failure,
camera loading/offline rendering, explicit false-alarm confirmation, incident
submission/server result, and the existing navigation/auth behavior. Upstream
and native mocks are test fixtures only.

## Remaining limitations and next steps

1. Build and run the native app on Android and iOS with actual cameras, reachable
   ICE candidates, and real event recordings. No attached devices, Android SDK,
   Xcode, Docker camera stack, or physical-camera access were available here.
   Native compilation, hardware playback, clip seeking, and device reconnection
   remain unverified. Follow the acceptance scenarios in the setup guide.
2. Run the skipped PostgreSQL suite against a dedicated test database, including
   concurrency acceptance. SQLite tests cannot prove PostgreSQL lock behavior.
   No production migration or account provisioning was performed.
3. Configure the existing deployment's loopback ICE candidate for the actual
   network. Cross-NAT access may require VPN/TURN; no TURN client configuration
   or deployment was added. Keep camera management APIs private and use HTTPS.
4. New signaling/evidence requests enforce revocation. Immediate termination of
   an already negotiated peer is not implemented by the existing proxy; server
   peer tracking/expiry and go2rtc teardown are needed for strict live-session
   revocation. The client closes/renews its own sessions but cannot enforce this
   against a modified client.
5. Confirmation records an incident but performs no dispatch or notification
   delivery. Future dispatch entry points must enforce the backend guard plus
   their authorization/state rules. Existing legacy outbox rows are untouched.
6. Manual reports require an existing property camera because of the current
   incident schema. Evidence may expire under Frigate retention. The UI reports
   unavailable media rather than substituting a stream or snapshot.
7. npm reported 23 dependency advisories (16 moderate, 7 high) during dependency
   installation. No broad dependency/security migration was performed. Bundling
   also reports an upstream `event-target-shim` package-export fallback warning;
   exports succeeded, but native release validation remains necessary.

Changes remain in the local working tree; no Phase 3 commit, push, merge,
deployment, or database migration was performed. The prior main-branch merge is
the baseline for this work. See [PHASE2_REPORT.md](PHASE2_REPORT.md) for the
preserved Phase 2 implementation history.
