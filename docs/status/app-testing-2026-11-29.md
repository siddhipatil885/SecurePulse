# Application testing — 29 November 2026

Tested the existing dashboard, backend, reporter app and marshal app locally.
Browser scenarios used the actual FastAPI routes with disposable SQLite data,
test identities and disabled notification delivery. Screenshots show test data;
they do not demonstrate live cameras or native phone execution.

| Check | Result |
| --- | --- |
| Backend pytest | 402 passed, 15 skipped |
| Dashboard geometry | 3 passed |
| Dashboard browser workflows | 36 passed: 18 Chromium, 18 WebKit |
| Narrow-screen regression after layout fix | 2 passed: Chromium and WebKit |
| Dashboard production build | Passed, including after layout fix |
| Dashboard lint | Passed with two existing OperatorWorkspace hook warnings |
| Reporter TypeScript | Passed |
| Reporter Vitest | 25 passed, including backend HTTP integration |
| Reporter Jest | 24 passed |
| Reporter Expo dependency compatibility | Passed |
| Reporter Android/iOS JavaScript exports | Passed |
| Marshal TypeScript | Passed after installing dependencies and after alignment |
| Marshal Expo dependency compatibility | Passed after alignment |
| Marshal Android/iOS JavaScript exports | Passed after alignment |
| Git whitespace check | Passed |

Browser coverage includes registration, sign-in/out, refresh persistence,
cross-origin mutation rejection, property isolation, revoked/read-only access,
incident commands and evidence, manual reports, dispatch acceptance through
supervisor approval, live/stale locations, exports, failed-request recovery,
pagination, video retry controls and five-minute offer limits.

## Corrections

- Aligned marshal dependencies with Expo SDK 58's expected package versions and
  registered the requested expo-status-bar and expo-video configuration plugins.
- Fixed incident filters collapsing into unreadably narrow controls at a
  390-pixel viewport. Filters wrap with a useful width. Added browser assertions
  for filter width and page overflow alongside screenshot capture.

## Screenshots

The screenshot test writes five images per browser into the ignored directory
`backend/dashboard/playwright-report/screenshots/`: sign-in, monitoring, incident
details, dispatch offer and the narrow dashboard. This is a responsive web
dashboard capture, not a screenshot of either native mobile app.

Recreate them from `backend/dashboard` with
`npm run test:browser -- screenshots-review`. If the bundled Chromium is absent
on Windows, set `PLAYWRIGHT_CHROME_CHANNEL=chrome` to use installed Chrome.

## Remaining verification boundaries

- Twelve PostgreSQL acceptance tests and three Compose checks were skipped:
  local PostgreSQL/Compose prerequisites were unavailable. No deployment
  database or migration was modified.
- No attached Android/iOS device or emulator was available. Native exports
  verify JavaScript bundling, not signed binary compilation, push delivery,
  background GPS, camera/microphone permissions or OS interruption behavior.
- Live cameras, MQTT, remote streaming, SMS/WhatsApp/webhook delivery and
  production backup/restore were not exercised.
- Marshal npm audit reports three moderate findings through Expo's
  fingerprint/minimatch dependency chain. Its proposed automatic fix downgrades
  Expo to SDK 52; that breaking change was not applied.
- Two pre-existing dashboard hook lint warnings remain. No standalone marshal
  UI test suite is currently defined in its package scripts.

Changes are local; this verification did not commit or push them.
