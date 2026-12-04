# SecurePulse Emergency Response Baseline

**Audit date:** 29 November 2026  
**Scope:** Repository implementation and recorded local automated verification. No live deployment, physical device, camera or provider acceptance was performed for this audit.

## Executive summary

SecurePulse has a substantial local emergency-response implementation: owner/reporter and marshal clients, tenant-scoped FastAPI APIs, PostgreSQL models/migrations, outbox notifications, dispatch offers, responder tracking, incident evidence, command dashboard and supervisor review. The SOS flow creates an urgent incident at saved property coordinates and attempts an immediate marshal offer. Code and local tests do not prove production operations.

The principal acceptance gaps are physical-device push and background tracking, live notification-provider delivery, real camera/Frigate/MQTT operation, an actual physical panic-button gateway, and proof of dispatch/escalation behavior under real operational conditions. English is the only evident UI language; Hindi, Marathi and localized emergency voice announcements were not found.

## Existing architecture

- **Backend:** FastAPI (`backend/app/main.py`) with API routers for reporter, SOS, marshal, dispatch, incidents, operator cases, evidence, dashboard, cameras, events and realtime. Async SQLAlchemy models/repositories/services and Alembic migrations reside under `backend/app/` and `backend/alembic/versions/`.
- **Identity/access:** Managed authentication and reporter sessions, JWT/cookie flows, active property membership and role checks. Owner, dispatcher, marshal and reporter scopes are enforced in APIs. Marshal profiles require onboarding and administrator approval before duty. See `backend/app/core/`, `backend/app/api/reporter.py`, `backend/app/api/marshal_onboarding.py` and `backend/app/api/dispatch.py`.
- **Persistence:** PostgreSQL deployment in `backend/deployment/docker-compose.yml`; SQLite fixtures support isolated tests. Migrations currently extend through `0025_sos.py`. Models include `ReporterIncident`, incident timelines/evidence, `Assignment`, availability, audit records, notification outbox/attempts, device tokens/preferences, marshal locations/history and marshal evidence.
- **Detection/video:** Frigate MQTT listener and event processor feed security events/incidents; Frigate and MediaMTX configuration plus camera onboarding/live-view exist. Deployment configuration does not demonstrate an operational camera. The project constraint is one physical camera (the laptop webcam); no multiple-camera connection or real camera deployment acceptance is claimed.
- **Clients:** Expo reporter app (`mobile/reporter-app`), separate Expo marshal app (`mobile/marshal-app`), and React/Vite command dashboard (`backend/dashboard`).
- **Dispatch/notifications:** Dispatch service handles offer creation, eligibility, acceptance/decline, expiry, team/broadcast offers, progress, cancellation and supervisor review. Notification outbox workers support Expo push and optional external webhook/routing integrations. Provider credentials and platform setup are external prerequisites.
- **Location/routing:** Marshal app uses Expo location task APIs; backend stores assignment-scoped locations and calculates distance/ETA, optionally using an OSRM-compatible route endpoint with a labeled fallback.
- **CI/tests:** Backend tests and GitHub Actions workflow, reporter unit/integration and navigation tests, marshal tracking lifecycle test, dashboard unit/browser suites. `docs/status/merge-verification-2026-11-29.md` and `docs/status/sos-tracking-2026-11-29.md` record local test results and skipped/external acceptance boundaries.

## Feature classifications

Classification meanings: **Implemented and tested** means relevant automated behavior is covered by recorded local test evidence; it does not mean production acceptance. **Implemented but not adequately tested** means code exists but focused test/acceptance evidence is insufficient. **Partially implemented** means a material requested sub-capability is missing. **Missing** means no implementation was found. **Blocked by external hardware/provider** identifies a required external dependency. **Cannot verify** identifies runtime behavior that cannot be concluded from source and local simulations.

| Area / requested capability | Classification | Evidence and limits |
|---|---|---|
| A. One-tap SOS, urgent incident, saved shop/property location, idempotency/deduplication, immediate eligible marshal offer, no-eligible escalation, evidence upload/private access | Implemented and tested | `backend/app/api/sos.py`, `backend/app/services/sos.py`, `backend/alembic/versions/0025_sos.py`, reporter `SOSButton.tsx`/`SOSEvidence.tsx`, dashboard `SOSPanel.tsx`; `backend/tests/test_sos.py`; SOS tracking status records isolated browser/backend checks. |
| A. Device GPS on SOS, cancellation, configurable escalation/retry, owner notifications in every delivery condition | Partially implemented | SOS uses saved shop coordinates; a reporter manual incident can capture GPS, but SOS does not attach a device GPS fix. There is no reporter-facing SOS cancellation route/flow found. Dispatcher escalation and timeout paths exist; delivery depends on outbox/provider workers. |
| A. Physical panic button | Blocked by external hardware/provider | Backend supports hashed property-bound button credentials, press receipt and revocation. No physical button or gateway was available/verified; credential API does not prove hardware integration. |
| B. Reporter registration/login, property management, SOS, reports, evidence, location sharing, incident history/status, notification preferences, profile/account management | Implemented and tested | Reporter app screens/API clients and backend reporter APIs; tests in `backend/tests/test_reporter.py`, `test_reporter_features.py`, SOS tests and reporter app tests. Local tests do not prove signed-device behavior or provider delivery. |
| B. Reporter push delivery and background notification/deep-link behavior on devices | Cannot verify | Expo registration, notification bridge/tap handling, preferences and backend outbox exist; recorded tests are simulated/local. Native push credentials and physical-device acceptance are explicitly outstanding. |
| C. Marshal authentication/profile/onboarding/approval, assignment alerts, accept/decline, maps handoff, location, arrival/progress, investigation, evidence, status/history, team coordination | Implemented and tested | `backend/app/api/marshal.py`, `marshal_onboarding.py`, dispatch API/service; `mobile/marshal-app/App.tsx`, `Onboarding.tsx`, `push.ts`, `activeLocation.ts`, `EvidencePhoto.tsx`; backend marshal/dispatch/evidence tests and `activeLocation.test.cjs`. |
| C. Marshal push alarm/background notifications and background tracking on real OS builds | Cannot verify | Native configuration, Expo token registration, alarm channel/sound asset and background task requests exist. Expo Go and JS exports cannot validate terminated/background execution; physical-device acceptance is outstanding. |
| D. Availability/duty freshness, distance-based selection when coordinates exist, one-property eligibility, team/broadcast assignment, expiration, reassignment/escalation, concurrent protection | Implemented and tested | `backend/app/services/dispatch_service.py`, `backend/app/api/dispatch.py`, assignment models and migrations; `test_dispatch.py`, `test_broadcast_dispatch.py`, `test_owner_assignment.py`, `test_sos.py`. Eligibility is one-property scoped; skill/territory matching and traffic policy are not present. |
| D. Skill-based/geographic territory eligibility and cross-property fleet | Missing | Current marshal profile belongs to one property; README and marshal README identify shared territory/skill matching as future work. |
| E. Expo token registration, outbox, provider delivery attempts/receipts, retry/exhaustion, webhook integration and deduplication keys | Implemented and tested | `operations.py`, `expo_push.py`, `dispatch_workers.py`, `notification_service.py`, tests `test_expo_push.py`, `test_notifications.py`, `test_reporter.py`; mock/fake transports only. |
| E. Real FCM/APNs/Expo delivery, emergency sound under OS settings, terminated-state handling, live provider failure/recovery | Blocked by external hardware/provider | Requires Expo project, EAS build, APNs/FCM credentials, device/network and OS acceptance. Sound behavior is subject to channel/focus/volume policy. No real delivery was recorded. |
| E. SMS/voice/WhatsApp/public emergency-service delivery | Partially implemented | Adapter/routing configuration can route to configured destinations; real credentials/integrations are not verified. No direct public emergency-service connection is established. |
| F. GPS collection/API, assignment-scoped history, stale-location checks, distance/ETA, optional road routing | Implemented and tested | `activeLocation.ts`, `backend/app/api/marshal.py`, `backend/app/services/location.py`, `test_location.py`, `test_routing_eta.py`, tracking lifecycle tests. Five-second high-accuracy updates are requested, not guaranteed by the OS. |
| F. Real background cadence, battery behavior, routing-provider availability/accuracy | Cannot verify | Tests simulate Expo task lifecycle and routing responses. No physical-device cadence or live routing provider acceptance was performed. |
| G. Incident create, offer, accept, en-route, arrived, investigating, evidence/summary, supervisor approve/return, closure, audit/timeline | Implemented and tested | Dispatch transitions in `dispatch_service.py`; incident APIs and dashboard `OperatorWorkspace.tsx`/`IncidentWorkspace.tsx`; `test_dispatch.py`, `test_completion_regressions.py`, `test_operator_cases.py`, browser scenarios recorded in merge verification. |
| G. Automatic closure report, media bundle and complete export of GPS/media | Partially implemented | On-demand JSON report exists; README states automatic closure report, media package and GPS history in export remain incomplete. |
| H. English UI | Implemented and tested | Client UI strings and automated screens/workflows are English. |
| H. Hindi, Marathi, translated UI, localized emergency voice announcements | Missing | No localization catalogs/framework or translated UI/voice announcement implementation found in reporter app, marshal app or dashboard. |
| Camera/MQTT/video as source for emergency response | Cannot verify | Code/config and local contract tests exist. No live Frigate/MQTT/camera acceptance in the recorded verification. One laptop webcam is the only currently available physical camera. |

## Relevant APIs and files

- SOS: `backend/app/api/sos.py`; `POST /api/v1/reporter/properties/{property_id}/sos`, dashboard SOS, evidence, panic-button registration/revocation/press.
- Reporter: `backend/app/api/reporter.py`; reporter incident, evidence, property, device-token, preference and profile flows; `mobile/reporter-app/src/screens/`, `src/components/SOSButton.tsx`, `src/notifications.ts`.
- Dispatch: `backend/app/api/dispatch.py`; eligible marshals, offers/broadcast/team, accept/decline, progress, review, expire/cancel, location history. Domain transitions in `backend/app/services/dispatch_service.py`.
- Marshal: `backend/app/api/marshal.py`, `backend/app/api/marshal_onboarding.py`; `mobile/marshal-app/App.tsx`, `activeLocation.ts`, `push.ts`, `EvidencePhoto.tsx`.
- Dashboard/operator: `backend/app/api/operator_cases.py`, `backend/app/api/incidents.py`; `backend/dashboard/src/components/OperatorWorkspace.tsx`, `IncidentWorkspace.tsx`, `SOSPanel.tsx`.
- Notifications/location: `backend/app/services/expo_push.py`, `dispatch_workers.py`, `notification_service.py`, `location.py`.
- Data/deploy: `backend/app/models/operations.py`, `reporter_incident.py`, `tenancy.py`; `backend/alembic/versions/0011_dispatch_orchestration.py` through `0025_sos.py`; `backend/deployment/docker-compose.yml`.

## Test coverage and verification evidence

- `backend/tests/test_sos.py`: SOS authorization/location requirements, repeat requests, urgent queue, evidence, panic credentials/revocation, immediate offer and migration round trip.
- `backend/tests/test_dispatch.py`, `test_broadcast_dispatch.py`, `test_owner_assignment.py`, `test_completion_regressions.py`, `test_operator_cases.py`: dispatch lifecycle, offer rules, access control, concurrency constraints, audit/review/report flows.
- `backend/tests/test_marshal.py`, `test_location.py`, `test_marshal_evidence.py`, `test_marshal_onboarding.py`: marshal workspace, tracking API, evidence and onboarding.
- `backend/tests/test_expo_push.py`, `test_notifications.py`, `test_reporter.py`: registration, outbox/provider worker behavior, preferences and reporter APIs.
- `mobile/reporter-app/tests/`: session, API/report submission, notifications, navigation and backend integration.
- `mobile/marshal-app/tests/activeLocation.test.cjs`: simulated foreground/background task lifecycle and stale timestamp handling; no native OS execution.
- `backend/dashboard` browser/unit test configuration and cases exercise workflows against isolated test services.
- Recorded results: `docs/status/merge-verification-2026-11-29.md` reports backend 402 passed/15 skipped, reporter TypeScript and tests, dashboard build/lint and 34 browser scenarios. `docs/status/sos-tracking-2026-11-29.md` later reports backend 416 passed/15 skipped, two SOS browser checks, marshal tracking tests and mobile checks. These are recorded historical runs, not commands rerun during this audit. PostgreSQL/Compose cases were skipped locally; real camera, native device, push and provider checks were not done.

## Existing risks and gaps

1. Emergency response still needs a signed mobile build and physical Android/iOS acceptance for push sound, background/terminated handling, GPS cadence and permission-loss behavior.
2. SOS's emergency destination is the saved shop coordinate. A live device fix is not attached to SOS; location ambiguity can affect responders if the caller is away from the property.
3. No owner SOS cancellation path was found. Operational cancellation and false-alarm handling should be specified, audited and tested.
4. SOS dispatch is attempted during incident creation; if no eligible marshal exists it queues escalation. Human escalation follow-through and retry/timeout recovery need operational acceptance.
5. Push and other external channels require credentials and live receiver/provider setup; outbox success and mock responses do not prove recipient delivery.
6. Requested five-second GPS interval is an OS request. Battery, suspension, network loss and device policy can make actual cadence slower.
7. Routing is opt-in and uses an OSRM-compatible endpoint; live route coverage, traffic, provider availability and ETA quality have not been demonstrated.
8. One-property marshal eligibility limits geographic coverage; skill, territory and cross-property fleet rules are absent.
9. Camera and Frigate integration has not been validated with the one available laptop webcam in this audit; no multi-camera deployment claim is supported.
10. Localization (Hindi/Marathi) and localized emergency voice announcements are absent.
11. Reporter and marshal share reporter-auth infrastructure/endpoints in parts of the backend; continue to verify role boundaries and property scoping as features evolve.

## External dependencies

- PostgreSQL deployment and reviewed application of migration `0025_sos`.
- Expo/EAS project and native builds; Android FCM v1 and iOS APNs credentials; platform notification permissions.
- Optional OSRM-compatible routing service and network access.
- Configured notification/webhook/SMS/voice/WhatsApp providers and receiving endpoints for any enabled channels.
- Frigate/MQTT/video source and camera PC for real detection/streaming acceptance; currently only the laptop webcam is available.
- Physical panic-button device and authenticated gateway, if that feature is to be used.
- Physical Android/iOS devices and dispatcher/marshal test accounts for complete operational drills.
