# SOS and tracking implementation — 29 November 2026

Implemented in the existing working tree at `E:/SecurePulse`, preserving the
ongoing website-testing changes. No deployment database was modified and no
changes were committed or pushed.

- Dashboard shop-coordinate editing and owner one-tap SOS on web/mobile.
- Atomic urgent incident receipt, saved destination snapshot, retry protection,
  immediate eligible-marshal offer and explicit dispatcher escalation.
- CRITICAL queue visibility, post-dispatch evidence upload and private viewing.
- Property-bound physical-button credentials, press receipts and revocation.
- Opt-in OSRM road duration/distance with bounded timeout, labeled fallback and
  stale-position ETA suppression. Compose configuration passes routing settings.
- Five-second high-accuracy foreground/background requests without a movement
  threshold, owner refresh alignment, actual capture timestamps, stale-batch
  rejection, background authentication cleanup and serialized tracking lifecycle.
- README reconciled with requested cadence and remaining physical acceptance.

## Validation

| Check | Result |
| --- | --- |
| Full backend pytest | 416 passed, 15 skipped (PostgreSQL/Compose prerequisites) |
| New SOS browser workflow | 2 passed: Chromium and WebKit |
| Dashboard production build | Passed |
| Dashboard lint | Passed, two pre-existing OperatorWorkspace hook warnings |
| Owner mobile typecheck | Passed |
| Owner mobile tests | Vitest 25 passed; Jest 24 passed |
| Marshal typecheck | Passed |
| Marshal tracking lifecycle tests | 5 passed |
| Git whitespace check | Passed |

The browser drill uses a disposable SQL database, temporary evidence and
disabled provider delivery. It saves shop coordinates, requests SOS, verifies an
OFFERED response, uploads evidence, registers/hides/revokes a physical-button
credential and opens the incident queue. Separate ports preserve an already
running website test session.

Backend coverage includes owner/property/origin isolation, idempotency, no
eligible responder escalation, actual offer creation, private evidence,
credential hashing/revocation, migration upgrade/downgrade, routing/failure
fallback and stale GPS capture timestamps. Native task tests simulate Expo
dependencies; they do not execute the Android/iOS operating-system services.

## Activation and remaining acceptance

Apply reviewed migration `0025_sos` to the intended database, save shop
coordinates, and configure `ROUTING_BASE_URL` for road estimates. Routing is
disabled by default. No live routing provider, physical panic-button gateway,
signed phone build, push delivery or five-second end-to-end cadence was verified.
Follow [the SOS and tracking runbook](../runbooks/sos-tracking.md) for setup and
the physical-device acceptance procedure.
