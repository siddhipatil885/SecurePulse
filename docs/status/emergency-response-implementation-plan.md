# SecurePulse Emergency Response Implementation Plan

**Prepared:** 29 November 2026  
**Purpose:** Close the acceptance gaps documented in [the emergency-response baseline](emergency-response-baseline.md). This is a proposed sequence; it does not itself authorize a production deployment.

## Recommended implementation order

### 0. Establish operational decisions and acceptance environment

1. Name the pilot property, dispatcher/supervisor, marshal roster and owner account; confirm the saved property location and fallback contact/escalation process.
2. Decide SOS cancellation semantics, false-alarm handling, whether SOS should request/attach current device GPS in addition to the saved shop address, and who owns escalation after the first offer expires or is declined.
3. Select the pilot channels (Expo push and any optional SMS/voice/webhook) and notification delivery targets. Agree which provider receipts count as delivered and how operators respond to failure.
4. Identify one pilot camera input using the available laptop webcam. Record that this is a single-camera test; define camera/privacy consent and do not represent it as a multi-camera deployment.
5. Choose physical Android and iOS acceptance devices and build profiles. Establish a test property/data set isolated from production.

**Dependencies:** Product/operations decisions; access to pilot accounts, provider credentials, devices and the laptop webcam.

### 1. Verify and harden the backend emergency transaction

- Walk the full SOS request path in `backend/app/services/sos.py` and `backend/app/services/dispatch_service.py`: owner/property authorization, idempotency conflict, active-SOS dedupe, location snapshot, incident timeline/audit, notification outbox and dispatch outcome.
- Add or refine explicit owner cancellation/false-alarm transition only after the policy in step 0 is agreed. Keep authorization, reason, actor, idempotency and audit history consistent with the existing incident-command architecture.
- Make escalation ownership observable: distinguish no eligible marshal, decline, expiration and provider-delivery failure; expose next action and responsible role in the incident timeline/dashboard. Preserve existing dispatch and supervisor-review state machines.
- Confirm SOS retries and repeat taps behave predictably across transaction rollback, simultaneous requests, dispatcher retry and stale outbox state. Existing database constraints and row locking should remain the concurrency authority.
- Decide whether SOS should accept an optional device GPS fix. If approved, validate accuracy/timestamp/range, label it separately from the property destination, preserve the property snapshot and clearly expose both locations to dispatchers/marshals. Do not silently replace the property location.
- Review provider failure/retry/exhaustion and emergency-channel preference policy for critical SOS events; ensure a user preference cannot unintentionally suppress required emergency operations without an explicit policy decision.

**Likely database changes:** None are inherently required for external acceptance. If cancellation policy needs a dedicated reason/actor or if a separate device-location observation is required, first assess whether existing `ReporterIncidentTimeline`, `AuditRecord`, incident coordinates/accuracy fields and JSON payloads can represent it safely. Create a reviewed additive Alembic migration only if they cannot; include upgrade/downgrade and concurrency tests. Never revise applied migrations in place.

**Acceptance criteria:** One valid SOS produces one incident and one active response path; a retry with the same key returns the same incident; reuse across a different operation is rejected; simultaneous taps cannot create duplicate active SOS incidents; missing shop coordinates fail clearly; unauthorized/cross-property requests fail; dispatch outcome and escalation reason are visible and audited; evidence remains private and scoped.

### 2. Configure and prove notification delivery

- Create/link the Expo project for both mobile apps, configure EAS development builds, Android FCM v1 and iOS APNs credentials, and enable the backend Expo provider with the required access token.
- Register real owner and marshal device tokens; verify device disable/revocation and notification preferences.
- On both platforms test foreground, background and terminated states, notification sound/channel behavior, assignment/SOS content, tap deep links, duplicate suppression, token invalidation, provider throttling and network interruption/recovery.
- Inspect outbox rows, attempts, provider tickets/receipts and final delivery errors during the drill. Exercise worker restart and retry/exhaustion behavior using the configured test provider.
- Configure optional SMS/voice/webhook only if a real receiving service and operational owner are selected. Confirm webhook signatures/authentication and delivery receipts; do not imply connection to public emergency services.

**Dependencies:** Steps 0 and 1; EAS project, native builds, credentials, physical devices, reachable provider.

**Acceptance criteria:** Test notifications reach named devices on Android and iOS for each required app state; taps open the correct incident/assignment; duplicate business events do not produce duplicate actionable alerts; delivery failures remain visible and retry/exhaustion is observable; measured delivery times and device/provider versions are recorded.

### 3. Prove dispatch and complete incident lifecycle

- On the pilot property, test duty heartbeat freshness, eligible marshal list, distance ranking, one-property authorization, offer expiry, accept/decline races, first acceptance for broadcasts, team assignment behavior, reassignment, cancellation and escalation.
- Complete the workflow: offer → accepted → en route → arrived → investigating → evidence/summary submitted → supervisor approves or returns for changes → closed.
- Verify the reporter and dispatcher see state changes; verify that only authorized actors can read location, evidence, assignment chat and reports.
- Measure assignment notification-to-acceptance and SOS-to-first-offer. Test marshal unavailable/off duty, stale position, push failure, app restart, loss of connectivity, duplicate commands and dispatcher recovery.
- Preserve the existing supervisor approval architecture; marshals must not bypass the review gate to close an investigation.

**Dependencies:** Steps 1 and 2; provisioned/approved marshal, dispatcher and supervisor accounts.

**Acceptance criteria:** The tested actor/state matrix passes; each transition has actor, timestamp and audit/timeline record; stale or unauthorized commands are rejected; expiry/reassignment is deterministic; one incident cannot receive unintended concurrent active assignments; supervisor approval/return and final closure are recorded.

### 4. Validate location and ETA on physical devices

- Install development/release-like builds on pilot Android and iOS devices and grant foreground/background permissions.
- Measure actual location capture/upload intervals while stationary and moving, screen locked, app backgrounded, network interrupted, low-power mode enabled and permissions revoked. Record device OS, battery settings, accuracy and observed gaps.
- Verify task starts/stops with assignment lifecycle and sign-out; ensure stale/future batches are rejected and location is not exposed outside the assignment/property scopes.
- With `ROUTING_BASE_URL` disabled, verify the UI labels straight-line/speed fallback. If routing is enabled, test provider outage, invalid route, timeout and representative paths; document the provider and its geographic limits.
- Tune capture cadence only based on measured operational and battery requirements. Treat five seconds as a requested interval, not a guaranteed SLA.

**Dependencies:** Step 3, physical devices, location permissions and optional routing service.

**Acceptance criteria:** Location-sharing starts only for active assignments, stops when required, stale points do not appear as current, the map/ETA clearly identifies source and age, and measured cadence meets a product-approved threshold without unacceptable battery impact.

### 5. Complete camera and emergency evidence acceptance

- Use only the available laptop webcam for the camera pilot; verify the configured Frigate input and MQTT event path, recording/snapshot retrieval, camera-health state and evidence authorization end to end.
- Exercise the one-camera scenario alongside SOS/incident dispatch, but keep camera-generated detections distinct from owner-originated SOS unless an explicit product rule links them.
- Verify uploaded SOS evidence on reporter/dashboard/marshal paths, MIME/size limits, private media grants, expiry/revocation, storage capacity and retention.
- Record that additional camera sources, site installation, outdoor/night conditions and deployment acceptance remain outstanding until separately supplied and tested.

**Dependencies:** Steps 0–3, laptop webcam, Frigate/MQTT deployment, test evidence storage.

**Acceptance criteria:** One webcam source can produce a documented test event and authorized playback/evidence view; no other physical camera is claimed; failed/unavailable camera states are visible; unauthorized media requests are denied.

### 6. Localization and operational readiness

- Define the English, Hindi and Marathi translation source, terminology glossary, reviewer and supported locale selection/fallback behavior.
- Externalize visible UI strings for reporter, marshal and dashboard surfaces; translate authentication, SOS, incident, permissions, error, notification and review flows first.
- Define whether emergency voice announcements are required, on which surfaces, for which events, and how they behave with mute/focus/accessibility settings. Obtain native-language review and test recorded/synthesized audio on target devices.
- Add language coverage and missing-key checks to CI. Keep emergency wording safety-reviewed by operations.

**Dependencies:** Product/language decisions and native-language reviewers. Localization implementation can proceed independently after string inventory; voice announcements depend on channel/platform decisions.

**Acceptance criteria:** A user can complete the critical SOS/report/assignment paths in each supported language; no untranslated safety-critical string appears under the selected locale; fallback and voice behavior are documented and tested on supported devices.

### 7. Operational sign-off and resilience

- Perform a complete owner → SOS → dispatcher → marshal → supervisor drill on Android and iOS using test accounts; capture timestamps, outbox/provider receipts, assignment transitions, location samples and evidence references.
- Repeat with no eligible marshal, rejected/expired offer, push failure, offline marshal, app termination, backend/worker restart and duplicate SOS tap.
- Review storage reserve, evidence retention, backup/restore, secrets/key management, alerting, access logs and incident response runbooks.
- Record pass/fail, software commit identifier, database migration revision, device/OS/build, provider configuration (without secrets), known deviations and responsible sign-off.

**Acceptance criteria:** All mandatory pilot scenarios pass; each failure mode has an operational owner and recoverable next action; no unresolved critical authorization, duplicate-dispatch or data-loss defect remains; limitations and measured service levels are documented.

## Workstream checklist

| Workstream | Tasks | Depends on |
|---|---|---|
| Backend | Clarify SOS cancellation/GPS policy; verify transactional SOS/idempotency and dedupe; improve escalation reason/ownership visibility; verify outbox retry/delivery telemetry; preserve current auth, dispatch and supervisor review checks. | Operational policy; pilot test data |
| Database | Reuse current incident/timeline/audit/location fields where adequate; if needed, propose additive reviewed migration for cancellation or distinct SOS device fix; test migration round trip, locks and uniqueness. | Backend data-model review |
| Reporter app | Configure native push; test SOS and notification deep links; decide/show property destination versus optional device fix; implement approved cancellation UX; verify evidence upload, incident history and account/property flows on devices. | Backend contract and provider/device setup |
| Marshal app | Build/install native apps; test alert alarm/deep links; prove acceptance/progress/evidence and supervisor return; measure location lifecycle/cadence and permission/network failures; retain external maps handoff. | EAS/platform setup; approved marshal; step 3 |
| Dashboard | Make SOS urgency, saved location, dispatch outcome, delivery failures, escalation owner and cancellation/review trail clear; verify responsive command flows and realtime/polling recovery. | Backend response contracts; dispatcher workflow |
| Video/infrastructure | Test one laptop webcam through Frigate/MQTT and authorized evidence playback; validate camera health and provider-independent fallback. Do not expand camera count claims. | Laptop webcam; test deployment |
| Localization | Inventory and externalize strings; add reviewed Hindi/Marathi translations; define voice-announcement surface/policy; add locale coverage checks. | Language owner/reviewers |
| Operations/QA | Android/iOS end-to-end drills, failure drills, timestamps and receipts; backup/restore and runbook review; evidence-based sign-off. | All mandatory workstreams |

## Test requirements

1. **Backend unit:** SOS auth/location checks, incident deduplication, idempotency conflict, cancellation policy, GPS validation if added, escalation decisions, ETA freshness and provider error mapping.
2. **Backend/database integration:** PostgreSQL migrations, concurrent SOS, duplicate/expired offers, simultaneous accept/expire, rollback on outbox failure, active-assignment constraints, worker restart/retry, tenant/role authorization and audit history.
3. **Notification integration:** Expo ticket and receipt processing, invalid token deactivation, rate-limit/backoff, duplicate key handling, failure exhaustion and operator visibility; use controlled test credentials and receivers.
4. **Mobile component/contract:** permission states, secure session, API error/retry, SOS idempotency key, deep links, evidence upload and notification preferences.
5. **Native device:** foreground/background/terminated notifications and location on physical Android and iOS; alarm channel behavior; battery/network/permission transitions. JS exports and mocked task tests are not substitutes.
6. **Dashboard browser:** SOS trigger/location/evidence, offer/dispatch/escalation, cancel if implemented, operator review, realtime reconnect/poll fallback, evidence authorization and narrow viewport.
7. **End to end:** one complete owner-to-marshal-to-supervisor drill plus no-responder, rejection, timeout, provider outage, stale GPS, app restart and duplicate-tap scenarios.
8. **Camera:** one laptop webcam input, Frigate event, MQTT ingestion and evidence playback; record camera model/OS/config and avoid claims beyond that setup.
9. **Localization:** locale switching/fallback, missing-key CI, translated critical flows and native-language review; verify audio announcements on target platforms if in scope.

## External setup requirements

- EAS project IDs and native dev/release builds for reporter and marshal apps.
- Android FCM v1 and Apple APNs credentials; Expo push access token if configured; real physical devices and notification permissions.
- Backend deployment with reviewed migration `0025_sos`, PostgreSQL, secrets and workers enabled for selected providers.
- Optional OSRM-compatible routing service, endpoint/network path and geographic coverage decision.
- Optional SMS/voice/WhatsApp/webhook accounts, receiver endpoints, secrets, allowlists and operational monitoring.
- One available laptop webcam and Frigate/MQTT test host. Additional physical cameras are outside current availability.
- Owner, dispatcher, supervisor and approved marshal test accounts; test property with verified coordinates.
- Native-language reviewers for Hindi and Marathi; product decision on emergency voice announcements.

## Release gate

Do not label emergency response production-accepted until the operational sign-off step records successful physical-device push and location behavior, complete dispatch/review drills, external-provider results, camera scope (one laptop webcam only unless new equipment is supplied), migration revision and recovery evidence. Automated tests remain necessary but cannot prove external hardware/provider or OS behavior.
