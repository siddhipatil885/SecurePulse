# SecurePulse final test results

**Run date:** 2026-11-30  
**Scope:** local working tree; no production services or data

## Summary

| Area | Result | Evidence |
|---|---|---|
| Backend | **Blocked / not run** | Required Python 3.12 is unavailable; no backend venv or pytest. Syntax compilation passed under Python 3.14. |
| Reporter app | **Passed with integration blocked** | Typecheck passed; 24 unit tests and 29 navigation tests passed. Combined test command failed starting absent backend venv; one test skipped. |
| Marshal app | **Passed** | Typecheck passed; 8 Node tests passed. |
| Dashboard | **Build/unit passed; browser blocked** | Production build passed; 3 unit tests passed; browser fixture could not start without Uvicorn/backend venv. |
| Infra | **Not run** | Docker/Compose and Mosquitto CLIs unavailable. Static MQTT ACL and migration-chain inspection only. |
| Native/device | **Not run** | Android/iOS JS bundle export passed for each app; native builds and physical device/provider behavior remain unverified. |

## Commands and results

### Backend

- `python -m pytest -q tests/test_dispatch.py tests/test_sos.py tests/test_auth.py tests/test_expo_push.py tests/test_rate_limit.py tests/integration/test_postgres_cases.py` — **blocked:** `No module named pytest` in Python 3.14.
- `py -3.11 -m pytest --version` — **blocked:** Windows Store Python launcher returned access denied. The CI-required Python 3.12 is not installed.
- `python -m compileall -q app tests/test_dispatch.py tests/test_sos.py tests/test_auth.py tests/test_expo_push.py tests/test_rate_limit.py tests/integration/test_postgres_cases.py` — **passed** (syntax compilation only; no test assertions executed).
- PostgreSQL tests and migrations — **not run**; no isolated test database or backend test runtime.

### Reporter app

- `npm.cmd run typecheck` — **passed**.
- `npm.cmd run test:unit` — **passed: 4 files, 24 tests**.
- `npm.cmd run test:navigation` — **passed: 6 suites, 29 tests**.
- `npm.cmd test` — **failed to complete:** unit tests had 24 passes and one skipped test, but the integration test's server startup failed because `backend/.venv/Scripts/python.exe` does not exist.
- Expo `install --check` — **passed:** dependencies match SDK metadata after restoring from the existing lockfile.
- Expo export for Android and iOS — **passed:** Hermes bundles generated to unique temporary output; this is not a native build.

### Marshal app

- `npm.cmd run typecheck` — **passed**.
- `node --test tests/*.test.cjs` — **passed: 8 tests**, 0 failures, covering location lifecycle and localization/voice selection.
- Expo `install --check` — **passed**.
- Expo export for Android and iOS — **passed:** Hermes bundles generated to unique temporary output; this is not a native build.

### Dashboard

- `npm.cmd run build` — initially failed on duplicate `useSyncExternalStore` import and missing English translation index type. After the targeted fix in `src/i18n.tsx`, **passed**.
- `npm.cmd test` — **passed: 3 tests**.
- `npm.cmd run lint` — **completed with warnings:** 0 errors; six Fast Refresh export warnings in `i18n.tsx` and two React hook warnings in `OperatorWorkspace.tsx`.
- `npm.cmd run test:browser` — **blocked:** Playwright's fixture server could not start because Uvicorn is missing from Python 3.14 and the expected Python 3.12 venv does not exist.

### Infrastructure and general checks

- `git diff --check` — **passed**, with only existing LF/CRLF working-copy warnings.
- Docker Compose rendering, PostgreSQL migrations, live MQTT/broker tests, camera streaming, Frigate integration, and security-engine integration — **not run:** required tools/services unavailable.
- npm install audit: current reporter lock tree has **22 moderate, 0 high**; production-only reporter tree has **20 moderate, 0 high**. Marshal has **3 moderate, 0 high**. Dashboard install reported **0 vulnerabilities**.

## Failures and skipped work

No failing assertion was hidden. The combined reporter suite and browser suite failed before their application assertions because their local Python fixture server could not be launched. Backend tests were not executable. No production migration, real push notification, real SOS, or hardware test was attempted.

## Follow-up execution prerequisites

Install the CI-pinned Python 3.12 runtime and `backend/requirements-test.txt` in an isolated backend venv; provision a disposable PostgreSQL database; then run the complete pytest suite and dashboard browser suite. For infrastructure acceptance, provision isolated Compose/Mosquitto/Frigate fixtures. For native acceptance, use the supervised manual checklist and staging-only test accounts/devices.
