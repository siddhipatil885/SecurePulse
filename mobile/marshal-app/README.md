# SecurePulse Marshal

Separate native Expo SDK 58 app for provisioned QRT marshals. The owner app stays
in `../reporter-app`; owner accounts cannot use this marshal workspace.

For EAS development, preview and store-build profiles, environment setup,
credentials and exact Android/iOS build commands, see the
[standalone build runbook](../../docs/runbooks/standalone-mobile-builds.md).

Before duty, marshals complete the three-step identity, photo and emergency
contact form and wait for administrator approval. See
[private onboarding and review](../../docs/runbooks/marshal-onboarding.md).

Use Node 24.3+ (24 LTS recommended). From this directory:

```sh
npm ci
cp .env.example .env
# Set EXPO_PUBLIC_SERVER_URL to the phone-reachable backend origin, without /api/v1.
npm start -- --lan --go
```

Metro uses port 8082, so the owner app can remain running on 8081. Expo Go is
useful for UI work, but it cannot receive remote push or run the native
background location service. Use a development build on a physical phone to
validate those features.

For "Failed to download remote update", follow the
[two-app QR startup checks](../../docs/runbooks/mobile-qr-startup.md).

## Urgent assignment alerts

On sign-in the app asks for notification permission, registers an Expo push
token, and enables the marshal's dispatch-alert preference. New assignment
offers use a high-priority notification, a dedicated Android alert channel,
vibration, and `assets/assignment-alarm.wav`. Tapping an alert opens that job.
The foreground alarm repeats while there is a live, unsilenced offer. Push
expires with the offer, so an offline phone should not get a late alarm.
Android uses alarm audio attributes. Use **Open Do Not Disturb access** to
allow the app, then verify the existing **Urgent marshal assignments** channel
in Android settings. On iPhone, enable the app's Time Sensitive Notifications.

Link this app to an Expo project with `npx eas-cli@latest init`, set its UUID as
`EXPO_PUBLIC_EXPO_PROJECT_ID` in `.env` and in the selected EAS build
environment, then configure Android FCM v1 and iOS APNs credentials in EAS.
Set the backend's `DISPATCH_NOTIFICATION_PROVIDER=expo` and (when push security
is enabled) `EXPO_PUSH_ACCESS_TOKEN`. Build and install the native client:

```sh
npx eas-cli@latest build --profile development --platform android
# or --platform ios (requires Apple Developer credentials)
npx expo start --dev-client --port 8082
```

For standalone internal builds, run
`npx eas-cli@latest build --profile preview --platform all`. Use the production
profile for store-signed distribution. Verify a live offer on locked Android and
iPhone devices with normal, silent and Do Not Disturb or Focus settings. Compare
what happens when the offer is live, when it expires, and when it is accepted
elsewhere. A locked or terminated app uses the operating system's notification
sound rather than the in-app audio loop. iPhone silent-switch bypass requires
Apple's separate Critical Alerts approval.
There is no web sign-in or default backend. Session credentials are kept in
SecureStore and validated before restored access. Account provisioning is an
administrator operation; no marshal is created automatically.

Deploy the updated backend, then provision a marshal from `backend/`:

```sh
python -m app.provision_reporter --email REAL_MARSHAL_EMAIL --name "Responder Name" --role marshal --property-id VERIFIED_PROPERTY_ID
```

Password is prompted. Existing accounts are never overwritten. The existing
model assigns one marshal profile to one property; multi-property response
territories require a future data-model change.

## Working flow

1. Sign in with the account provided by your dispatcher. In **Jobs**, choose
   **Open verification** to submit personal details, an ID and portrait, and an
   emergency contact. Use **Check verification status** while awaiting approval.
   You can also reach this screen under **Coverage → Personal details and verification**.
2. Go **On duty** and allow location access. Open an assignment from **Jobs**
   or its notification, then accept or decline it before the offer expires.
3. Open directions, start the journey, confirm arrival, and begin the
   investigation. Add notes and evidence, then submit the **Investigation summary**
   for supervisor review. The supervisor can close the incident or return it
   for more investigation.
4. Open **History** for completed, declined, expired, and cancelled responses.
   Pull to refresh any tab or assignment detail.

The backend verifies active marshal membership and profile for every marshal
workspace request. Only personally assigned incidents are returned. Progress
commands retain the backend's current-version conflict checks. Duty heartbeats
are foreground-only; eligibility expires after five minutes without an update.
Going off duty does not cancel accepted work. Sign-out revokes the account's
existing application sessions, consistent with the backend auth model.

Owner dispatch offers have a five-minute deadline. Broadcast offers use first
acceptance; team invitations permit multiple responders to accept. Marshals can
request nearby backup, coordinate in a shared chat, assign task labels, capture
photos or videos, and upload field evidence. Incident and field media use
short-lived authenticated grants. Supervisors review the investigation and
either close the incident or return it to the marshal.
Navigation opens an external maps app using the supplied coordinates or property
address. During active assignments, the app requests foreground and background
location access and requests high-accuracy points every five seconds, including
while stationary (zero distance threshold). This is a request to the OS, not a
guaranteed delivery interval; battery policy, signal, suspension and connectivity
can delay updates. Stale batches older than 30 seconds are discarded. Android displays its required foreground-service notification. Owners
and dispatchers see the current point, recent route, and incident directions in
the owner app. The API exposes up to 24 hours of assignment-scoped GPS history.
If background permission is declined, location updates continue only while the
app is open. Location sharing ends when there is no active assignment or the
marshal signs out.

Location and push behavior still need physical-device acceptance using an EAS
development/release build; Expo Go cannot verify either background service.

## Offline retry recovery

Assignment status updates (`accept`, `decline`, progress transitions), field
notes, and incident chat messages that fail with a transient network or 5xx/429
error are saved to an origin- and account-scoped `SecureStore` retry queue
(`offlineQueue.ts`, max 50 items per account, exponential backoff from 2s to
60s, max 8 attempts).

- **Account scoping & HTTP 401 pause-and-preserve**: Queued actions are bound to
  `(origin, accountId)`. An HTTP `401` expires the active session without
  clearing the queue or re-entering the queue lock, pausing synchronization until
  the same account re-authenticates. A different account signing in on the same
  device cannot view or replay another account's queued actions.
- **Explicit sign-out**: Signing out explicitly clears only the signing-out
  account's offline queue.
- **Note idempotency**: Field notes generate a stable `client_request_id` on
  creation and reuse it on every retry. Backend migration
  `0031_marshal_note_idempotency` enforces uniqueness per
  `(assignment_id, actor_subject, client_request_id)` so lost-response retries
  return the original saved note without duplicating events, and conflicting
  payloads return `409`.
- **Queue capacity**: When 50 items are already queued, new offline actions are
  explicitly rejected with `"Offline queue is full. Your new action has not been saved. Please reconnect and synchronize pending actions before trying again."`
  so existing queued work is never silently discarded.

Physical-device cellular disconnect/reconnect behavior still requires external
device acceptance testing.

## Verification

```sh
npm run typecheck
node --test tests/activeLocation.test.cjs tests/localization.test.cjs tests/offlineQueue.test.cjs
npx expo-doctor@latest
npx expo export --platform android --platform ios --output-dir dist
# from backend/
python -m pytest tests/test_marshal.py tests/test_dispatch.py -q
```

Real device sign-in, assignment handoff and maps navigation need physical-device
acceptance with a provisioned marshal and an actual dispatcher-created offer.
