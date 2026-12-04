# SecurePulse local project run report

**Run date:** 2026-11-30  
**Branch:** `main`  
**Result:** front-end development servers are running; the complete stack could not be started because backend runtime, database, and Docker/MQTT tools are unavailable.

## 1. Overall startup status

The dashboard Vite server, Reporter Expo Go Metro server, and Marshal Expo Go Metro server are running in persistent terminal sessions. Their HTTP checks succeeded. The dashboard HTML is served, and both Metro servers served their bundles. The dashboard cannot reach its backend and reports a 502 through its API proxy.

The backend was attempted with the documented Uvicorn entrypoint and failed because Uvicorn is not installed in the only accessible Python (`3.14.3`). The project CI and README target Python 3.12; that interpreter and `backend/.venv` are absent. Docker/Compose, PostgreSQL command-line tools, Mosquitto tools, Android tooling, and a database service are also unavailable. No credentials or test account were configured in the repository environment.

No SOS request, migration, real push, production service, or existing database was touched.

## 2. Services and dependencies

The canonical Compose file defines PostgreSQL, Mosquitto, MediaMTX, a video-readiness sidecar, an optional test-pattern publisher, Frigate, and the backend. It does **not** define the dashboard, mobile Metro servers, or a separate security-engine service. The README runs the dashboard and each Expo app independently. The security engine must be configured as an external endpoint or enabled through the backend's local-engine option.

| Component | Depends on | Run result |
|---|---|---|
| Dashboard Vite server | Node/npm; backend API for data and authentication | **Running**, port 5173; HTML HTTP 200. API proxy is **502** because backend port 18000 is closed. |
| Reporter Metro / Expo Go | Node/npm, Reporter packages | **Running**, port 8081; `/status` HTTP 200; iOS development bundle HTTP 200 (8,231,248 bytes). |
| Marshal Metro / Expo Go | Node/npm, Marshal packages | **Running**, port 8082; `/status` HTTP 200; iOS development bundle HTTP 200 (4,387,002 bytes). |
| Backend API | Python 3.12 environment, installed requirements, configured database | **Blocked**; `python -m uvicorn app.main:app ...` reports `No module named uvicorn`. Health endpoint on 8000 did not respond. |
| PostgreSQL | Docker/Compose or a separately installed server; local DB credentials | **Not running**; ports 5432 and 15432 closed, no PostgreSQL service/tool found. |
| Mosquitto MQTT | Docker/Compose or broker install; local credentials and ACL/password file | **Not running**; ports 1883 and 11883 closed, no broker/tool found. |
| Security engine | Configured `SECURITY_ENGINE_URL` or backend local-engine opt-in | **Not running**; not a Compose service and backend is blocked. |
| Frigate / MediaMTX / cameras | Docker/Compose, camera inputs, MQTT and stream configuration | **Not running**; ports 15000 and 18554 closed. No camera hardware was tested. |
| Expo/APNs/FCM notification delivery | EAS project IDs, platform credentials, backend provider opt-in and device tokens | **Not enabled or tested**; development provider default remains `disabled`. |

There is no local `.env` in the backend, deployment, or either mobile app directory; only `.env.example` templates were present. No values were read or reproduced. The app-specific `EXPO_PUBLIC_SERVER_URL` is therefore unset. The Expo apps can serve bundles, but their sign-in, SOS, assignment and backend workflows cannot work until a reachable backend URL is configured and the backend is started.

## 3. Exact local URLs and running processes

- Dashboard: [http://127.0.0.1:5173/](http://127.0.0.1:5173/) — Vite serves the page. Login/data features are not verified because API requests fail at the backend proxy.
- Reporter Metro health: `http://127.0.0.1:8081/status`; Expo Go server listens on port 8081 and displayed a QR code in its terminal session.
- Marshal Metro health: `http://127.0.0.1:8082/status`; Expo Go server listens on port 8082 and displayed a QR code in its terminal session.
- Dashboard API proxy check: `/api/v1/dashboard/config` returned **502 Bad Gateway**; Vite logged `ECONNREFUSED` to its default backend target.

Use Expo Go to scan the QR code in each running Expo terminal session. To start the apps from a local terminal after stopping their current sessions, use:

```powershell
cd C:\Users\patil\OneDrive\Desktop\projects\SecurePulse\mobile\reporter-app
npm.cmd start -- --go --lan --port 8081
```

```powershell
cd C:\Users\patil\OneDrive\Desktop\projects\SecurePulse\mobile\marshal-app
npm.cmd start -- --go --lan
```

Set each app's `EXPO_PUBLIC_SERVER_URL` to the backend's phone-reachable LAN address before signing in. Do not use a phone's `localhost` address; Expo's LAN tunnel does not tunnel the backend API. No URL was invented for this run.

The three running Node listener PIDs at report time were dashboard `31276`, Reporter `26164`, and Marshal `16572`. Stop them safely with Ctrl+C in their running terminal sessions. If those sessions are no longer attached, use `Stop-Process -Id 31276,26164,16572` in PowerShell. The session commands are:

```powershell
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
npm.cmd start -- --go --lan --port 8081
npm.cmd start -- --go --lan
```

## 4. Database and migration status

No PostgreSQL listener or local database was available, so connectivity, schema/table presence, and current Alembic revision could not be queried. Migrations were **not run**. Local migration files `0026`–`0029` are present in a linear chain after `0025`, but that does not establish that any database has applied them. Do not run the migrations until a disposable local database and an approved backup/data-safety plan are confirmed.

Compose requires local PostgreSQL and MQTT credentials through environment variables; private local values were not present. The required variables were not guessed or filled in.

## 5. Backend, dashboard, mobile and infrastructure verification

- **Backend:** not started; Python reports missing Uvicorn, and backend dependencies/venv are absent. Reporter authentication, role checks, SOS, persistence, dispatch, acceptance/decline, timeout/reassignment, evidence and supervisor review were not exercised against a running backend.
- **Dashboard:** Vite is started and serves HTTP 200. API proxy is 502. Login, roles, incidents, dispatch, marshals and camera screens are not verified in a browser; no test account or live API is available. Browser console inspection was not possible.
- **Reporter:** Expo Go Metro is started, `/status` is HTTP 200, and the iOS bundle endpoint is HTTP 200. App was not opened on a device/emulator; API URL is unset, so auth/SOS/evidence/notifications were not tested.
- **Marshal:** Expo Go Metro is started, `/status` is HTTP 200, and the iOS bundle endpoint is HTTP 200. App was not opened on a device/emulator; auth, assignments, location, evidence and alarms were not tested.
- **MQTT/cameras:** not started. Static config inspection shows the Mosquitto template disables anonymous access and separates Frigate and backend topic permissions. No live authentication, sample publish, stream, health, camera, or recovery check was possible.
- **Security engine:** not started or connected. A standalone engine is not present in Compose, and no local `.env` endpoint configuration exists.

The Expo CLI logged a non-blocking React Native DevTools download/cache permission warning and used its fallback. Metro health and bundle requests still passed. This warning does not verify a native build or physical device behavior.

## 6. Tests and checks

These are actual local results from the current working tree's prior validation on 2026-11-30:

| Check | Result |
|---|---|
| Reporter typecheck | **Passed** |
| Reporter unit suite | **Passed: 24 tests / 4 files** |
| Reporter navigation suite | **Passed: 29 tests / 6 suites** |
| Reporter combined `npm test` | **Failed to complete:** integration setup cannot spawn missing `backend/.venv/Scripts/python.exe`; 24 unit tests passed and 1 test was skipped before the failure. |
| Marshal typecheck | **Passed** |
| Marshal Node tests | **Passed: 8** location/localization tests |
| Dashboard production build | **Passed** after fixing the duplicate hook import/type in `backend/dashboard/src/i18n.tsx` during the prior audit. |
| Dashboard unit tests | **Passed: 3** geometry tests |
| Dashboard lint | **Completed with 8 warnings**, no errors (six Fast Refresh warnings and two hook warnings). |
| Dashboard browser tests | **Blocked:** fixture server requires Uvicorn/backend virtual environment. |
| Expo compatibility and platform JS exports | **Passed:** SDK checks and Android/iOS bundle exports for both apps. This is not native build/device acceptance. |
| Backend pytest | **Blocked:** Python 3.12 is unavailable; available Python 3.14 has no pytest/backend dependencies. |
| Backend Python syntax compilation | **Passed**; this is not execution of tests. |
| `git diff --check` | **Passed**, with existing LF/CRLF working-copy warnings. |

Live checks in this run: dashboard root HTTP 200, Reporter and Marshal Metro `/status` HTTP 200, both iOS Metro bundle endpoints HTTP 200, and dashboard API proxy 502. No emergency workflow or real notification was triggered.

## 7. Explanation of changes already present in the working tree

The working tree began this run on `main` with 85 modified tracked paths and 29 untracked status entries. `git diff --stat` against `HEAD` showed 2,230 insertions and 329 deletions across those tracked files; untracked files are additional. The changes span prior feature work and reliability fixes; they are not all new features from one change. Detailed earlier assessments are in the [complete integration audit](complete-integration-audit.md), [Phase 9 report](phase-9-reliability-fixes.md), and [final completion report](final-project-completion-report.md).

### Backend

- **API/auth/lifecycle:** `backend/app/api/dashboard.py`, `dispatch.py`, `marshal.py`, `operator_cases.py`, `reporter.py`, and `sos.py` add/extend authenticated, property-scoped account, incident, dispatch, marshal, evidence and SOS flows. Supervisor approval remains part of the existing investigation lifecycle.
- **Configuration/runtime:** `backend/app/core/config.py`, `backend/app/main.py`, `backend/.env.example`, and `backend/deployment/.env.example` add staging safety checks, environment options, provider startup diagnostics and SOS velocity signal settings. Development push stays disabled by default.
- **Persistence/contracts:** `backend/app/models/__init__.py`, `models/operations.py`, `models/reporter_incident.py`, `models/tenancy.py`, `repositories/dispatch.py`, and schemas `case.py`, `dispatch.py`, `reporter.py` add fields and contracts for reporter incidents, assignment history, device location, capability/fleet eligibility, and preferred language.
- **Services:** `services/case_service.py`, `dispatch_service.py`, `expo_push.py`, `location.py`, and `sos.py` implement incident transitions, bounded marshal selection/reassignment, location/ETA projections, transactional/idempotent SOS creation and push outbox/ticket/receipt/retry handling.
- **Migrations:** new `0026_sos_device_location.py`, `0027_active_sos_uniqueness.py`, `0028_shared_marshal_fleet.py`, and `0029_preferred_language.py` extend the chain. They have not been applied locally.
- **Tests:** `backend/tests/integration/test_postgres_cases.py`, `test_auth.py`, `test_dashboard.py`, `test_dispatch.py`, `test_expo_push.py`, `test_location.py`, `test_operator_cases.py`, `test_reporter.py`, `test_routing_eta.py`, and `test_sos.py` add or extend regression coverage. Backend tests remain unexecuted here.

### Reporter application

- **Configuration/dependencies:** `mobile/reporter-app/app.config.js`, `app.json`, `eas.json`, `package.json`, `package-lock.json`, `README.md`, and `app/_layout.tsx` configure a separate Expo app, environment-driven API/EAS settings, native permissions, routing and build profiles.
- **API, SOS and screens:** `src/api/client.ts`, `src/api/types.ts`, `components/SOSButton.tsx`, `SOSEvidence.tsx`, `AssignMarshal.tsx`, `LiveCamera.tsx`, `Content.tsx`, `InfoCard.tsx`, `PrimaryButton.tsx`, and `notifications.ts` wire incident/SOS requests, idempotency/device metadata, optional location/evidence, dispatch projections and notification handling.
- **Screens/tests:** `src/screens/ActivityScreen.tsx`, `CamerasScreen.tsx`, `DetailScreens.tsx`, `HomeScreen.tsx`, `IncidentScreens.tsx`, `LoginScreen.tsx`, `ProfileScreen.tsx`, `RecoveryScreen.tsx`, `ReportScreen.tsx`, and `SettingsScreen.tsx` extend the owner/reporter account and response flows. `tests/backend.integration.test.ts`, `controls.screen.test.tsx`, and `session.test.ts` extend checks; new `src/localization.tsx`, `src/expo-speech.d.ts`, `tests/localization.screen.test.tsx`, and app assets add localization/voice and app resources.
- **Dependency security change already present:** `query-string` was unused in app source and removed; Axios's transitive `follow-redirects` was patched to `1.16.3`. The reporter tree still has moderate npm advisories; see [security audit](final-security-audit.md).

### Marshal application

- **App/runtime:** `mobile/marshal-app/App.tsx`, `app.json`, `eas.json`, `package.json`, `package-lock.json`, and `README.md` configure a distinct app and its onboarding, alarm, notification, location and build behavior.
- **Response experience:** `EvidencePhoto.tsx`, `IncomingAlarm.tsx`, and `Onboarding.tsx` add/extend evidence capture, assignment alarm/voice and approved onboarding flows. New `localization.tsx`, `expo-speech.d.ts`, icons/splash assets, and localization tests support language/voice selection.
- **Location/tests:** `tests/activeLocation.test.cjs` and the new `tests/localization.test.cjs` cover location lifecycle and language/voice behavior. This app has not been opened on a device in this run.

### Dashboard

- `backend/dashboard/src/App.tsx`, `account.css`, `api.ts`, `cases.ts`, and components `AccountFlow.tsx`, `Dashboard.tsx`, `Header.tsx`, `OperatorWorkspace.tsx`, `SOSPanel.tsx` extend sign-in/account/property selection, localized UI, incident detail/timeline, SOS, assignment and responder views.
- New `backend/dashboard/src/i18n.tsx` provides English/Hindi/Marathi selection. Its duplicate React hook import and translation index type were fixed in the prior audit; the build passed afterward.
- `backend/dashboard/tests/browser/response-tools.spec.ts` extends browser interaction tests. Browser tests still cannot run without the backend fixture environment.

### Infrastructure and documentation

- `backend/deployment/docker-compose.yml` and deployment/backend environment templates pass configuration options for local/staging setup; they do not supply private credentials. Compose services include Postgres, Mosquitto, MediaMTX, Frigate, readiness and backend. No infrastructure definition was started because Docker is missing.
- Root `README.md`, mobile READMEs, `docs/runbooks/standalone-mobile-builds.md`, and status documents describe feature scope, setup, limitations and previous audits. The migration summary in the root README still says through `0027` although the local files extend through `0029`.
- Untracked status documents already present include `complete-integration-audit.md`, `emergency-response-baseline.md`, `emergency-response-implementation-plan.md`, `phase-1-sos-implementation.md`, `phase-2-push-notification-acceptance.md`, `phase-5-dispatch.md`, `phase-6-location-tracking.md`, `phase-9-reliability-fixes.md`, `final-project-completion-report.md`, `final-test-results.md`, `final-security-audit.md`, `final-deployment-readiness.md`, and `physical-device-acceptance-checklist.md`.

## 8. Changes made during this execution

- Started Vite and both Expo Go Metro servers in persistent terminal sessions and verified their HTTP endpoints/bundles.
- No implementation source file, dependency manifest, lockfile, database, or existing contributor file was changed during this run.
- Created this `docs/status/local-project-run-report.md` report. Expo and Vite runtime logs/caches are outside the repository or ignored local build artifacts.

## 9. Remaining issues and required manual steps

1. Install/activate the project's intended Python 3.12 runtime and backend test requirements in an isolated `backend/.venv`; do not substitute production credentials.
2. Provision an explicitly disposable local PostgreSQL database and local-only credentials; verify its target before applying migrations. Inspect migration status first.
3. Provide local Mosquitto passwords/ACL file and Docker Compose, or a separately installed local broker. Start Postgres/MQTT before the backend.
4. Choose a configured external security engine or explicitly opt into the local engine. Supply a reachable Frigate/MediaMTX configuration and actual camera inputs only when available.
5. Start backend on port 8000 for direct development or configure the dashboard proxy target (current dashboard Vite default is port 18000). Set the mobile apps' `EXPO_PUBLIC_SERVER_URL` to a phone-reachable backend LAN address.
6. Use a non-emergency test account/property and registered test marshal; run auth, reporter SOS, dispatch accept/decline/timeout/reassignment, notification mocks, evidence and supervisor review against the isolated database.
7. Open the dashboard in a browser, verify auth/role screens and console, then use Expo Go QR codes on devices. Verify permissions, localization, location/background behavior and alarm with physical devices.
8. Test MQTT auth/ACL and a safe sample event; verify Frigate streams and camera health with physical camera hardware. One device/webcam does not establish multi-camera acceptance.
9. Keep notification provider disabled until a controlled staging test window with explicit test credentials and recipients. Never send actual emergency notifications during local verification.

## 10. Current Git status and safety

At the start of this run the branch was `main` with 85 modified tracked paths and 29 untracked status entries. This report adds one untracked file; expected status after creation is 85 modified tracked paths and 30 untracked entries. Existing contributor changes were preserved. No commit, push, merge, rebase, pull request, remote operation, production migration, or real emergency notification occurred.
