# SOS integration with main ? 29 November 2026

Integrated the SOS/tracking work and local application-testing fixes with
`origin/main` at `04083248a690b92f33287aad4a7d30cd02a0a33f` (camera onboarding).

The dashboard API conflict retains both camera onboarding interfaces and shop
coordinates. Camera discovery, stream validation, encrypted credentials and the
onboarding wizard are preserved alongside SOS, evidence and panic-button flows.
The SOS migration is now `0025_sos`, following `0024_camera_onboarding`; Alembic
reports a single head. PostgreSQL upgrade SQL from `0023_marshal_field_tools`
through both migrations was generated successfully without opening a database.

## Verification on the merged code

| Check | Result |
| --- | --- |
| Full backend suite | 426 passed, 15 skipped |
| Full browser acceptance | 38 passed: 19 Chromium, 19 WebKit |
| Dashboard production build | Passed |
| Dashboard lint | Passed with two existing OperatorWorkspace hook warnings |
| Dashboard geometry tests | 3 passed |
| Owner mobile TypeScript | Passed |
| Owner mobile tests | Vitest 25 passed; Jest 24 passed |
| Marshal TypeScript | Passed |
| Marshal background-task lifecycle | 5 passed |
| Alembic head | `0025_sos` only |
| Diff whitespace relative to upstream main | Passed |

Browser checks used disposable test data, temporary evidence and disabled
notification delivery, on separate API/UI ports so an existing website-testing
session could stay running. Run the full isolated browser suite with
`npm run test:browser -- --config playwright.integration.config.ts` from
`backend/dashboard`.

The 15 skips require PostgreSQL/Compose prerequisites. No deployed schema was
modified. Physical-phone background cadence, hardware panic buttons, live
cameras and delivery-provider acceptance remain outside these automated checks.
For activation, apply the reviewed migrations through `0025_sos`, save the shop
coordinates and configure the desired routing provider. The standalone project
status PDF was left local and excluded from the code commits.
