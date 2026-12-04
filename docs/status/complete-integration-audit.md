# SecurePulse complete integration audit

> **Final validation update — 2026-11-30:** See the [final project completion report](final-project-completion-report.md) and [test results](final-test-results.md) for the latest local verification. The original audit below is a point-in-time record. Since it was written, locked dashboard/mobile dependencies were restored; the dashboard production build now passes after a small `i18n.tsx` compile fix; dashboard unit tests (3), reporter unit/navigation tests (24/29), marshal tests (8), mobile typechecks, Expo SDK checks, and both apps' Android/iOS JS bundle exports passed. Dashboard lint completes with eight warnings. The backend and browser fixture suites remain blocked by the unavailable Python 3.12 environment and missing backend venv. Current readiness remains **NOT READY** pending backend/PostgreSQL, browser, infrastructure, provider and device acceptance.

**Audit date:** 2026-11-30  
**Branch:** `main` (tracks `origin/main`; local commit divergence: 0 ahead / 0 behind)  
**Audit scope:** current working tree, including pre-existing uncommitted implementation changes.

## Executive assessment

The seven phases have substantial local implementation, with useful service, API, mobile, and dashboard tests. This is **not production-ready** and the implementation is not fully validated as an integrated release. The reporter/SOS reassignment gap now has a local fix invoking the existing bounded selector after decline/timeout; backend and PostgreSQL tests could not run here. SOS velocity now produces account/device-aware audit signals without rejecting emergencies. Push delivery remains opt-in and disabled by default in development, with explicit staging configuration and startup diagnostics. See [Phase 9 reliability fixes](phase-9-reliability-fixes.md). Backend test execution and dashboard build/lint/browser verification were blocked by missing local dependencies. PostgreSQL migration execution and physical-device/provider acceptance remain outstanding.

**Controlled staging:** suitable only for a controlled, non-emergency, instrumented staging exercise after provisioning authentication, PostgreSQL migrations, a real notification provider, and an eligible marshal. Keep manual dispatcher oversight and treat alerts as untrusted until device delivery has been verified.  
**Deployment preparation:** can proceed as planning/configuration work, but a release candidate should be blocked on the high-priority items below and on successful backend/database and dashboard verification.

## Repository safety and local work

- Current branch is `main`, tracking `origin/main`; it is neither ahead nor behind its upstream according to local refs.
- The initial working tree had **79 modified tracked files** and numerous untracked files covering backend, dashboard, reporter app, marshal app, tests, migrations, and status documentation. `git diff --stat` reported 1,845 insertions and 251 deletions in tracked files at audit start; untracked files are not included in that count.
- These changes are treated as existing contributor work and were not overwritten. No Git history or remote operation was performed. No existing source or test file was modified for this audit; this report is the only file created by the audit.
- `git diff --check` reported no whitespace errors (only Git's LF-to-CRLF working-copy warnings).
- No production migrations were executed.

## Seven-phase verification

| Phase | Classification | Evidence and gaps |
|---|---|---|
| 1. Emergency SOS | **Implemented but incompletely tested; requires physical-device testing** | Reporter and dashboard SOS routes; owner/property authorization; required idempotency key; one-active-SOS uniqueness index; optional GPS capture distinct from dispatch destination; transactionally persisted incident/timeline/audit/outbox; tests added in `backend/tests/test_sos.py`. Backend tests could not run in this environment. Device permissions, SOS ergonomics, and real GPS are unverified. |
| 2. Push notifications and emergency alarms | **Implemented but incompletely tested; blocked by external dependency; requires physical-device testing** | Durable notification outbox, Expo provider worker, receipt polling/retry state, invalid token handling, urgent channel/sound configuration, and marshal app alarm are present. `DISPATCH_NOTIFICATION_PROVIDER` defaults to `disabled`; real Firebase/APNs/Expo project credentials and OS delivery were not available. The reporter backend integration test did not start. |
| 3. Android/iOS configuration | **Partially implemented; requires physical-device testing** | Reporter and marshal `app.json`/`eas.json` parse; reporter `app.config.js` loads; TypeScript checks pass. Native permission, channel, background mode, sound-resource packaging, EAS build profiles, signing, and installation on actual Android/iOS are not verified. |
| 4. Complete incident lifecycle | **Implemented but incompletely tested** | Reporter incident and assignment state models/API cover evidence submission, `PENDING_REVIEW`, supervisor approve/reject, and reporter projections/notifications. Reporter integration test describes this path but fails before assertions because the local backend executable is missing. No live end-to-end run occurred. |
| 5. Shared marshal fleet and intelligent dispatch | **Implemented but incompletely tested** | Property membership and capabilities, fresh availability, capacity, priority, workload ordering, first-accept cancellation for broadcast offers, and assignment concurrency guards exist. Reporter/SOS decline/expiry now invokes the existing bounded selector; exhaustion queues dispatcher escalation. New backend tests cover these paths but pytest/PostgreSQL were unavailable. Fleet sharing is property-membership scoped. |
| 6. Live tracking and ETA | **Implemented but incompletely tested; requires physical-device testing; routing provider unavailable** | Authenticated active-assignment location updates, timestamp/rate validation, per-assignment history, short retention, scoped projections, and mobile background tracking are present. Current ETA is straight-line distance using current speed or an urban fallback, not traffic-aware route ETA. Background behavior, OS throttling, permission changes, and GPS quality require devices. |
| 7. English/Hindi/Marathi and voice alerts | **Implemented but incompletely tested; requires physical-device testing** | Reporter and marshal localization, saved preference, backend notification copy selection, and matching-voice/English fallback logic exist. Marshal localization unit tests pass; reporter localization screen is included in the passing reporter suite. Device TTS voice availability/pronunciation and notification rendering are not verified on hardware. |

## End-to-end workflow results

| Workflow | Result | Audit notes |
|---|---|---|
| A. Reporter login → SOS → incident → location → dispatch → marshal notification | **Partially implemented; not end-to-end verified** | Authenticated reporter flow, idempotent incident persistence, location validation, immediate `dispatch_next_reporter`, and assignment notification intent are present. Actual push delivery is disabled by default and requires provider credentials/device token. Backend integration tests were blocked. |
| B. Assignment → accept → travel → location/ETA → arrival → investigation | **Implemented but incompletely tested; device testing required** | Assignment state endpoints, mobile location updates/history, and ETA projection exist. Automated mobile location tests passed; the integrated backend workflow and live map/GPS behavior were not run. ETA is an estimate without routing provider. |
| C. Evidence → pending supervisor review → decision → reporter status | **Implemented but incompletely tested** | Marshal evidence endpoint persists evidence and outbox event; assignment can enter `PENDING_REVIEW`; operator review and reporter status projection are present. Reporter integration test contains the flow but did not launch its backend. |
| D. Decline/failure ? retry/reassign | **Implemented locally; backend/PostgreSQL tests pending** | Camera and reporter/SOS decline/expiry invoke their existing bounded selectors. New tests cover reassignment, no eligible marshal, exhaustion and duplicate timeout; a PostgreSQL test covers concurrent expiry with one reassignment winner. These tests were not executable here. |
| E. Provider failure → retry, record failure, no duplicate incident/assignment | **Implemented but incompletely tested; external provider unavailable** | Outbox rows and idempotency/dedupe keys are persisted; Expo worker records receipts and retries transient/ticket failures; SOS key and active-SOS uniqueness guard duplicate creation. Provider behavior, crash windows, and database concurrency were not integration-tested here. |
| F. Language change → UI/notifications/voice | **Implemented but incompletely tested; device voice testing required** | Preference persists through account API and notification copy lookup; app language state and TTS matching/fallback code are present. Tests validate selection logic, not actual localized push/OS voice output. |

## Security findings

### High priority

- **SOS velocity control is an audit signal, not a hard reject.** Requests above the short-window threshold are logged and audited by account/property and registered device/button identity while valid emergencies remain accepted. The limiter is process-local; production needs shared edge monitoring/capacity controls that do not drop a real emergency.
- **Reporter/SOS reassignment fix is local but unverified by backend tests.** PostgreSQL concurrency and rollback coverage must pass before release.
- **Push provider defaults to disabled intentionally.** Startup now reports disabled delivery and missing optional Expo API auth configuration. An outbox row is not proof of delivery; staging must configure real project credentials and verify devices.

### Positive controls observed

- Authentication is explicitly required by reporter routes; production configuration rejects `AUTH_ENABLED=false`, requires a 32-character JWT secret when enabled, and rejects wildcard CORS in production.
- Property authorization and active membership checks are used across owner, dispatcher, marshal, reporter, incident, and evidence routes. Marshal eligibility requires active account/profile, approved verification, property marshal membership, current availability, capacity, and required capabilities.
- Assignment source rows are locked during transitions; expected versions, idempotency keys, partial uniqueness, active-source constraints, and database uniqueness are used to reduce duplicate/racing assignments. PostgreSQL concurrency behavior was not exercised in this audit.
- Marshal location endpoints require the assigned authenticated marshal and an active assignment; projections are property/assignment scoped. History cleanup is configured for a 24-hour window. Device background-location privacy disclosure and OS behavior still need review on-device.
- Evidence access uses assignment ownership, signed short-lived grants, media-root validation, and audit events. Notification tokens are associated with users/devices and token values are not returned in routine profile data.
- API payloads use Pydantic validation for coordinates, enums, lengths, timestamps, state transitions, and upload media types/size limits. Rate limiting exists for some auth, push-test, and operator mutations; it is process-local and requires a shared gateway limit in multi-instance deployment.
- Audit records and append-only assignment-event controls are present. No secret values are reproduced in this report. A complete secret scanner/history scan was not available as a verified test result.

## Database and API findings

- ORM models and migration history include reporter incidents, assignment source links, device SOS coordinates, a partial active-SOS uniqueness index, property marshal capabilities, and preferred language.
- The four local migrations `0026`–`0029` form a linear chain after `0025`. Model metadata includes relevant foreign keys, uniqueness constraints, and indexes. Migration upgrade/downgrade against PostgreSQL was not run; existing duplicate data, database-version compatibility, lock duration, and rollback behavior remain unverified.
- API changes appear predominantly additive: SOS GPS fields, language preference, assignment/report status fields, and marshal location/evidence routes. No generated OpenAPI compatibility diff or client contract suite completed in this environment.
- Transactional writes group SOS incident/timeline/audit/outbox creation; dispatch offer creation writes assignment/history/notification intent; provider calls occur after an outbox claim transaction. Evidence file/database atomicity uses cleanup on commit failure, but crash/orphan behavior requires integration validation.
- Reporter/SOS auto-dispatch has a special escalation path: dispatch exceptions are caught and an escalation outbox record is persisted. This preserves SOS receipt, but does not guarantee a marshal offer exists.

## Test and validation results

| Check | Result |
|---|---|
| Backend `python -m pytest -q` | **Not run:** `pytest` is not installed in the available Python 3.14 environment. |
| Backend integration / PostgreSQL tests | **Not run:** backend tests unavailable; no production database/migration was touched. |
| Dashboard production build | **Blocked:** dashboard `node_modules` are absent; `tsc` not found. |
| Dashboard lint | **Blocked:** `oxlint` not found (dashboard dependencies absent). |
| Dashboard unit tests | **Passed:** 3 tests, 0 failures. |
| Dashboard browser tests | **Blocked:** Playwright executable/browser dependencies not installed. |
| Reporter TypeScript check | **Passed:** `npm run typecheck`. |
| Reporter unit tests | **Passed:** 24 tests across 4 files (`npm run test:unit`). |
| Reporter navigation tests | **Passed:** 29 tests across 6 suites (`npm run test:navigation`). |
| Reporter combined test command | **Failed to complete:** Vitest integration suite could not spawn `backend/.venv/Scripts/python.exe` (file absent); unit/navigation suites were run separately and passed. |
| Marshal TypeScript check | **Passed:** `npm run typecheck`. |
| Marshal tests | **Passed:** 8 Node tests (active location and localization). |
| Mobile config validation | **Passed, limited:** reporter/marshal `app.json` and `eas.json` parse; reporter config JS loads. Does not validate native builds or provisioning. |
| `git diff --check` | **Passed:** no whitespace errors; Git emitted line-ending conversion warnings. |

No tests were altered or suppressed. Relevant unrun tests are listed above with the local dependency or hardware limitation.

## Hardware and provider requirements

- **Physical Android devices:** push permission/channel/sound, alarm behavior, background location, battery restrictions, camera capture, and real installation/build verification.
- **Physical iPhones:** APNs delivery, permissions, background location, sound/voice behavior, camera capture, signing, and real installation/build verification.
- **Real Firebase/APNs/Expo credentials:** required to enable production push; Expo push access token/project configuration and device tokens are not supplied.
- **Real push delivery:** must be tested on registered devices; provider ticket acceptance alone is not end-device delivery confirmation.
- **Real background tracking:** must be validated under screen lock, OS process suspension, app termination/restart, permission revocation, and network loss.
- **Real camera hardware:** only a laptop webcam is currently available. Camera discovery/streaming can receive a single-camera smoke test; **multi-camera hardware acceptance is not claimed**.
- **Routing provider:** current ETA is straight-line/fallback-speed estimate. Traffic-aware/navigation ETA requires a configured routing provider and validation. External SMS/voice/WhatsApp/emergency webhooks also need configured, approved endpoints and delivery acceptance.
- **Production deployment environment:** PostgreSQL migrations, HTTPS origins, JWT/Neon or equivalent authentication, object storage/evidence retention, backup/monitoring, shared rate limits, secrets management, worker health, and real provider settings must be provisioned and validated.

## Regressions and remaining blockers

- No regression suite could be run against the backend; this is an evidence gap, not a pass.
- Dashboard compilation, lint, and browser test coverage are unverified due to missing dashboard dependencies.
- Reporter backend integration is unverified because its expected virtual environment is absent.
- Reporter/SOS reassignment and the new decline, timeout, exhaustion, rollback, and PostgreSQL concurrency tests need successful execution in a backend test environment.
- SOS velocity is auditable but not hard-limited to preserve emergency acceptance; multi-instance abuse monitoring/capacity protection remains a deployment requirement.
- Push, background tracking, camera capture, native build configuration, and real voice output need physical-device/provider validation.
- PostgreSQL migration chain and concurrency/foreign-key behavior need testing on a disposable staging database before release.

## Recommended next steps

1. Run the new backend reassignment/SOS/configuration tests and disposable PostgreSQL concurrency/migration suite; resolve any failures.
2. Keep a shared edge abuse and availability policy for SOS, ensuring it records suspicious traffic without silently dropping valid emergency incidents.
3. Install the pinned backend/dashboard dependencies in an isolated local environment; run backend unit/integration tests, PostgreSQL migration tests, dashboard build/lint, and Playwright browser tests.
4. Apply migrations only to a disposable staging database first; validate upgrade, downgrade policy, indexes, constraints, and concurrent SOS/assignment requests.
5. Configure staging authentication and a real push provider; run reporter-to-marshal delivery and supervisor decision flows on physical Android and iPhone devices.
6. Validate background tracking, camera evidence capture, localized notifications/TTS, and document actual device/provider outcomes. Test one laptop webcam only; plan separate multi-camera acceptance when additional cameras are available.
7. Add operational alerts for failed/exhausted notification outbox rows, dispatch escalation, stale marshal location, and SOS requests without an active assignment.

## Release recommendation

**Controlled staging:** conditionally appropriate as a supervised integration exercise after real staging auth/database/provider setup; do not use it as an unattended emergency-response service until device delivery and reassignment behavior pass.  
**Deployment preparation:** preparation work may proceed, but deployment readiness is blocked by unrun reassignment/backend/PostgreSQL checks, lack of shared SOS abuse telemetry, missing dashboard verification, and real provider/device acceptance. No production deployment or migration was attempted.
