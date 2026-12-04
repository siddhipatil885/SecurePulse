# SecurePulse physical-device acceptance checklist

**Status:** Not run. This checklist is for supervised, non-emergency staging only. Do not use public emergency endpoints or real emergency recipients.

Record app version/build ID, OS/device, backend staging version, tester, date/time and result for every item. Redact tokens, personal location and evidence from test records.

## Before testing

- [ ] Confirm the backend points only to isolated staging PostgreSQL with reviewed migrations.
- [ ] Confirm provider delivery is disabled until a controlled test window, then explicitly enable only the staging Expo provider and test recipients.
- [ ] Confirm a dispatcher/supervisor is present, can view escalation, and knows the stop procedure.
- [ ] Register separate test Reporter and Marshal accounts, devices, property memberships and approved marshal profile.
- [ ] Verify the test property has an eligible marshal, required capabilities, fresh availability and capacity.
- [ ] Create a clearly marked non-emergency test incident. Never generate a real public alert.

## Reporter app — Android and iOS

- [ ] Install the correctly signed app; verify app name, icon, package/bundle ID and deep-link scheme.
- [ ] Sign in, restore a session after app restart, sign out, and verify revoked/expired sessions require sign-in.
- [ ] Verify location permission is optional until the reporter elects to attach current location; reject/disable permission and confirm safe behavior.
- [ ] Submit a staging SOS with a test idempotency key; verify a single incident, accurate status and no sensitive data in notifications/logs.
- [ ] Retry with the same idempotency key and verify it does not create a second incident. Submit a distinct, legitimate staging test later and verify it is not suppressed by burst signaling.
- [ ] Verify user-visible status and cancellation behavior before marshal acceptance; after acceptance, confirm the existing dispatch control applies.
- [ ] Attach a harmless test image/video; test denied picker permission, upload retry, network loss and safe error recovery.
- [ ] Verify English, Hindi and Marathi screens and accessibility labels.
- [ ] Test push permission, notification tap routing and settings preferences using a non-emergency test event.

## Marshal app — Android and iOS

- [ ] Install separately signed app; verify distinct app name, icon, package/bundle ID and deep-link scheme.
- [ ] Complete approved test onboarding; verify a non-approved profile cannot go on duty or accept an assignment.
- [ ] Test duty/availability changes and push permission; receive one test assignment and confirm correct incident details and alarm presentation.
- [ ] Accept one test assignment and verify state progresses through en route, arrived and investigating.
- [ ] Decline a test assignment and verify the next eligible test marshal receives a new offer; verify history and reporter/dispatcher status.
- [ ] Allow a separate offer to expire and verify one reassignment only. Exhaust test responders and verify supervisor/manual-dispatch escalation.
- [ ] Verify location updates only while responding to an active assignment; check background permission, app suspension, device lock, network loss/recovery, permission revocation and completion cleanup.
- [ ] Verify ETA is labeled as an estimate and does not imply traffic routing when only straight-line fallback is configured.
- [ ] Capture and submit harmless test evidence; verify assignment ownership and upload retry/failure behavior.
- [ ] Verify language selection and voice fallback with available device voices.

## Supervisor and complete incident lifecycle

- [ ] Verify dispatcher sees assignment transitions, failed notification status and exhausted-fleet escalation.
- [ ] Complete investigation and submit evidence so the case enters **Pending Review**.
- [ ] Verify the supervisor can inspect the correct property-scoped timeline/evidence and approve or return the investigation.
- [ ] Verify closure occurs only after the existing supervisor approval action; reject attempts to bypass review.
- [ ] Confirm audit history records reporter, assignment, marshal, evidence, notification and supervisor actions.
- [ ] Test duplicate API submissions and two simultaneous responder actions against staging; verify one valid state transition and no duplicate active assignment.

## Camera and physical infrastructure

- [ ] Validate each approved camera stream and health state with the camera owner present.
- [ ] Send staged test-pattern/MQTT events; verify authenticated publisher permissions, topic ACLs, event validation, deduplication, reconnection and stale-processing recovery.
- [ ] Test camera loss/recovery and dashboard visibility without exposing streams to unauthorized roles.
- [ ] Repeat with the intended multi-camera layout. A single laptop webcam is not multi-camera acceptance.

## Evidence and sign-off

- [ ] Preserve redacted request IDs, timestamps, assignment history and provider receipts; do not store credentials or unnecessary personal data.
- [ ] Record failed/skipped checks and file defects by priority. Retest all P0/P1 fixes.
- [ ] Obtain separate approval from backend/database, mobile, security/privacy, infrastructure and operations owners.
- [ ] Keep production push and public emergency integrations disabled until explicit production authorization and an approved launch procedure.
