# Merge verification — 2026-11-29

Integrated branch `feat/complete-review-dispatch-workflows` (`5e65351`) with the
newer mainline (`d9547f9`). The merge preserves both histories. It does not replace
mainline's newer account system, native marshal application or dispatch design
with the older standalone implementations from the feature branch.

## Resolution decisions

- Retained cookie-authenticated dashboard onboarding/property access, current
  reporter/native marshal APIs, broadcast/team assignments, responder locations,
  messages, uploaded evidence, supervisor review, migrations and deployment stack.
- Retained current completion policy: investigation → pending review → supervisor
  approval. Updated older service, HTTP, mobile-integration and browser drills to
  exercise that policy instead of directly completing an assignment as a marshal.
- Adapted event-specific snapshot/clip cataloguing and late source-end clips to
  current ingestion and case APIs. Legacy snapshots still resolve by event ID.
- Carried forward active-alert filtering before pagination, separate dashboard
  alert fetching, bounded WebRTC signaling validation, peer failure cleanup,
  bearer WebSocket protocol authentication and expiration checks. The existing
  cookie WebSocket's live membership and responder-location authorization remain.
- Adapted the optional webhook worker to current outbox claim leases, attempts,
  retry and exhaustion behavior. Explicit `webhook:` destinations cannot be
  consumed by native push or the recording provider. Provider transport tests
  use fake HTTP responses; no real notifications were sent.
- Preserved newer Expo 58/native HLS playback, mapped the older Phase 3 documents
  to historical status, and retained existing CI rather than adding a duplicate
  pipeline for superseded APIs.

## Defects found during verification

A detached checkout of untouched `d9547f9` reproduced eight failures in the
database/dispatch/marshal/operator test groups. Integration addressed them:

1. Ordinary operator grants contain an explicit null assignment binding. JWT
   required-claim validation rejected those valid grants. Null now remains
   allowed while claim presence, actor, property, case and evidence are checked.
2. Marshal grants emitted camera/reporter source values their content endpoint
   rejected. Content accepts the emitted values while preserving signature,
   assignment ownership and current membership checks.
3. Older completion tests omitted investigation and supervisor review. They now
   exercise the full intended lifecycle, including review approval.
4. The metadata inventory test omitted the existing assignment-message, marshal
   location-history and marshal-evidence tables. It now checks the full schema.

Additional checks found a missing Windows timezone database dependency, a missing
native-map mock in Jest and Expo SDK 58 dependency drift. Added the Windows-only
dependency, isolated native maps in UI tests, aligned compatible SDK 58 package
versions, and added the status-bar/video config plugins requested by Expo.

Browser security checks inspect the server's `SameSite=strict` header and verify
that cross-origin cookie-authenticated mutations are rejected without ending the
valid session. This avoids relying on engine-specific cookie-inspection metadata.

## Verification results

| Check | Result |
| --- | --- |
| Backend `python -m pytest -q` | 402 passed, 15 skipped |
| Added evidence/auth/filter regressions | 6 passed |
| Dashboard geometry tests | 3 passed |
| Dashboard production build | Passed |
| Dashboard lint | Passed with two pre-existing OperatorWorkspace hook warnings |
| Chromium browser scenarios against isolated backend | 17 passed |
| WebKit browser scenarios against isolated backend | 17 passed |
| Reporter TypeScript | Passed |
| Reporter unit/HTTP integration tests | 25 passed |
| Reporter navigation/UI/runtime tests | 24 passed |
| Reporter `expo install --check` | Dependencies up to date |
| Reporter Android and iOS JavaScript exports | Both passed |

All 34 browser scenarios passed in the final combined run.

The browser suite runs the real FastAPI routes against a disposable SQLite
database/media directory. It checks sign-in, registration, tenant switching,
revocation, incident commands/evidence, response progress, locations and reports.
It does not connect to the deployment database or live cameras.

## Validation boundaries

Twelve PostgreSQL acceptance cases and three Compose CLI configuration checks
were skipped locally because the required local tools/services were unavailable.
No production migration, camera detection, real
WebRTC/HLS stream, physical-device push/background-delivery check or provider
delivery drill was performed. Existing CI supplies PostgreSQL for its enabled
acceptance cases. Test artifacts and build outputs are ignored by Git.

The initial low-disk upload failures were the expected storage-reserve safeguard;
the final backend and mobile runs used the normal reserve after free space became
available. Production storage limits remain unchanged. Deployment hardware and
provider acceptance are still required; passing these tests is not a guarantee
against every runtime fault.
