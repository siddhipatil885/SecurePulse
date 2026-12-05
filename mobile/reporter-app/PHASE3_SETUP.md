# Phase 3 setup and acceptance checks

> Historical pre-merge instructions. Current `main` uses Expo 58, authenticated
> HLS playback and the current reporter incident APIs. Follow [README.md](README.md)
> and [the merge report](../../docs/status/merge-verification-2026-11-29.md).

Phase 3 extends the existing reporter app and FastAPI service. Read the
[audit](PHASE3_AUDIT.md) for the infrastructure and missing-capability analysis,
and the [completion report](PHASE3_REPORT.md) for tested and untested behavior.

## Backend and existing camera infrastructure

Use the existing PostgreSQL database, MQTT ingestion, security engine, Frigate,
and go2rtc deployment. This phase adds no migration. The repository's existing
migration head is `0010_reporter_credentials`. Before deployment, review and
apply any outstanding repository migrations using your normal database backup
and deployment procedure. No production migration was run during this work.

From `backend/`, activate the existing virtual environment, install
`requirements.txt`, and configure these existing server settings:

| Setting | Purpose |
| --- | --- |
| `AUTH_ENABLED=true` | Required for reporter authentication |
| `JWT_SECRET` | Server-only strong signing secret, at least 32 characters |
| `DATABASE_URL` | Existing SecurePulse PostgreSQL database |
| `FRIGATE_URL` | Backend-reachable Frigate API, e.g. `http://frigate:5000` inside Compose |
| `GO2RTC_URL` | Backend-reachable go2rtc API, e.g. `http://frigate:1984` inside Compose |
| `FRIGATE_USERNAME`, `FRIGATE_PASSWORD` | Optional server-only Frigate authentication |
| `FRIGATE_VERIFY_SSL` | Keep TLS verification enabled for HTTPS upstreams |

Start FastAPI with `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000`
for LAN development, or use the existing deployed HTTPS service. Provision a
real owner against the camera's existing property, using the local administrator
command; replace these example identifiers:

```sh
python -m app.provision_reporter --email owner@your-domain.example --name "Property owner" --role owner --property-id 1 --camera-id 1
```

The command prompts for a password. It does not reassign cameras between
properties. Use existing property and camera IDs. `owner` memberships can verify
and report; `reporter` memberships can view their property's cameras and events.
Both the property and membership must be active.

Camera registration must match the existing Frigate/go2rtc stream name. Camera
health comes from Frigate `/api/stats`: positive `camera_fps` means online, zero
means offline, and disabled cameras remain disabled. Missing, invalid, failed,
or stale telemetry means unknown. When Frigate supplies `service.last_updated`,
observations older than 120 seconds or more than 30 seconds in the future are
rejected; keep server clocks synchronized. Health is a frame-ingestion
observation, not proof that a particular phone can negotiate WebRTC.

The existing Compose deployment maps host `8556` to Frigate/go2rtc `8555` over
TCP and UDP. Its loopback ICE default cannot serve a physical phone. Configure
`FRIGATE_WEBRTC_CANDIDATE` with your actual reachable host and mapped port, for
example `192.168.1.20:8556`, in the existing deployment environment. Check the
active Frigate config: config variants have different defaults. NAT traversal,
VPN access, or TURN may be required outside the LAN; none was deployed here.
The mobile peer currently supplies no TURN configuration.

Keep go2rtc's control API (`1984`), camera RTSP sources, and Frigate management
interfaces private using the existing network/firewall controls. A phone only
needs the authenticated FastAPI service and the negotiated WebRTC media path.
SDP necessarily contains ICE transport candidates; no reusable RTSP URL,
go2rtc control URL, or Frigate credentials are returned by reporter endpoints.
Use real configured cameras for acceptance testing: the repository includes an
RTSP simulator default, which is not evidence of live-camera acceptance.

## Native mobile build

From `mobile/reporter-app/`, use Node 20.19+:

```sh
npm ci
```

Copy `.env.example` to `.env` and set only the public FastAPI address:

```dotenv
EXPO_PUBLIC_SERVER_URL=https://your-securepulse-server.example
```

Do not append `/api/v1`. No credentials or streaming URLs belong in public Expo
variables. Phones need a reachable LAN address or HTTPS deployment; loopback is
rejected. Metro does not tunnel FastAPI or WebRTC media. Native cleartext rules
may reject LAN HTTP; use HTTPS or an explicitly configured development build
policy, without disabling production TLS verification.

WebRTC requires a native development build; Expo Go cannot test live viewing.
The locked versions are Expo SDK 53, `react-native-webrtc` 124.0.5, and its Expo
config plugin 12.0.0. `expo-video`, `expo-crypto`, and `expo-dev-client` use SDK 53
compatible versions. With the Android SDK/JDK installed:

```sh
npx expo run:android --device
```

On macOS with Xcode and CocoaPods, build for iOS:

```sh
npx expo run:ios --device
```

Subsequent development sessions can use `npx expo start --dev-client`. Rebuild
the native binary after changing native dependencies or plugins. The app is
receive-only and does not request camera or microphone capture; Android capture
permissions are blocked. The existing `npm run android` / `npm run ios` scripts
start Metro for an already installed client; they do not compile a native build.

## Reporter API additions

Paths are relative to `/api/v1`. Every reporter request requires a bearer token
and `property_id`. Membership, account status, token version, property status,
and resource ownership are checked on the server. Cross-property resource IDs
cannot be used to select a stream or evidence file.

| Endpoint | Contract |
| --- | --- |
| Existing camera list/detail | Adds `property_id`, `connection_status`, `status_observed_at`; no internal stream names |
| `POST /reporter/cameras/{id}/webrtc` | `Content-Type: application/sdp`, raw offer; returns the existing go2rtc SDP answer after authorization; disabled camera is 409; offer limited to 256,000 bytes |
| Existing event detail | Adds camera/property names, media availability, verification eligibility, actor and time |
| `GET /reporter/events/{id}/media/snapshot` | Authorized event-specific JPEG; no latest-camera substitution |
| `GET /reporter/events/{id}/media/clip` | Authorized event-specific MP4; supports one byte range |
| `POST /reporter/events/{id}/false-alarm` | Owner-only JSON `{request_id: UUID, reason?: string}`; returns persisted event with `DISMISSED` status |
| `POST /reporter/incidents` | Owner-only explicit report; returns `incident_id`, current `status`, `confirmed_at`, `dispatch_status: "not_dispatched"` |
| Existing summary | Real online-camera count, null if health is unknown; count of currently confirmed incidents; general security status remains unknown |

Incident request example (use a new UUID for a new decision):

```json
{
  "request_id": "660d8f86-df16-47aa-b95d-a4cc1f5fa508",
  "event_id": 123,
  "camera_id": 1,
  "category": "intrusion",
  "description": "A person entered the locked entrance.",
  "location": "Front entrance, ground floor",
  "confirmed": true
}
```

Categories: `intrusion`, `suspicious_activity`, `fire`, `medical`, `other`.
Descriptions require 10–2,000 trimmed characters; locations require 3–500.
Omit `event_id` for an actual manually submitted report. The existing schema
requires a property camera association, even for a manual report. Such records
are labeled `MANUAL_REPORT` / `human_report`, with no claimed sensor detection.

Eligible statuses are `OPEN`, `UNCLASSIFIED`, `ACKNOWLEDGED`, and source-ended
`CLOSED`. False alarms become `DISMISSED`; explicit reports become `CONFIRMED`.
Conflicting or already decided transitions return 409. Decisions persist an
actor, timestamp, request UUID, and audit/history entries. Original detection
IDs and content are retained. Retry the same UUID and identical request body to
recover a lost response; reusing the UUID for different data returns 409. The
mobile form freezes submitted details while retrying. Starting a new manual
form creates a new request, so recover an uncertain submission before creating
another report.

Media uses bearer headers, never query-string tokens. Responses are uncached,
redirects are not followed, and source event IDs select fixed Frigate paths.
Snapshots are limited to 8 MiB and clip responses to 256 MiB. Missing/expired
evidence is shown as unavailable. Availability flags reflect stored Frigate
metadata; retention or in-progress recording can still make playback unavailable.

## Dispatch enforcement and session boundaries

Ingestion queues `OWNER_DETECTION_REVIEW` with `audience: property_owner` and
`dispatch_allowed: false`. Merely reviewing media performs no incident mutation.
False alarms preserve the detection and dismiss its linked alert. Neither action
creates an assignment or marshal notification. Explicit incident confirmation
persists a human audit decision; it also creates no assignment. No marshal UI,
dispatch algorithm, push sender, or notification delivery worker was added.

`require_dispatch_confirmation` is the backend precondition supplied for a
future dispatcher: both `CONFIRMED` status and a persisted owner-confirmation
audit record are required. MQTT fields cannot supply that proof. Any future
dispatch entry point must call this guard and apply its own authorization and
assignment rules. Existing legacy `INCIDENT_OPENED` outbox rows are untouched;
an external consumer must never interpret them as dispatch instructions.

The app closes streams on background, navigation away, offline state, property
change, and logout. It retries transient failures up to three times and renews
signaling every 60 seconds with current authorization. Signaling and media
requests reject revoked access server-side. An already negotiated WebRTC peer
has no server-enforced expiry/teardown in the existing go2rtc proxy. Immediate
revocation of an established peer, including a modified client, requires
server-managed peer sessions and upstream teardown; this remains a deployment
limitation. Client renewal alone is not a server-side revocation guarantee.

## Reproducible automated checks

From `backend/`, using the existing virtual environment:

```sh
python -m pip install -r requirements-test.txt
python -m pytest -q
```

Default tests use isolated test data and mock upstream transports. PostgreSQL
acceptance tests require a separately configured test database and
`RUN_POSTGRES_TESTS=1`; they create/drop their own random schema. Those tests were
skipped in this environment. Do not point acceptance tests at production.

From the app directory:

```sh
npm run typecheck
npm test
npx expo install --check
npx expo export --platform android --platform ios --output-dir .phase3-export/final
```

JavaScript exports and mock lifecycle tests do not validate native compilation,
hardware decoding, ICE connectivity, or real-camera playback.

## Physical-device acceptance still required

Run each scenario on a real Android phone and iPhone against a real property and
camera, recording device/OS, backend version, network, and actual results:

1. Sign in as an owner; compare camera IDs/statuses with real Frigate telemetry.
   Disconnect a camera and verify offline/unknown behavior; restore it and refresh.
2. Open a live camera; verify actual changing footage. Interrupt Wi-Fi, restore it,
   exercise automatic/manual reconnection, and check background/foreground,
   navigation away, property switching, logout, and token expiration.
3. Attempt another property's camera using a valid account; verify 403/404 and no
   upstream negotiation. Revoke membership and verify new requests fail. Record
   the established-peer revocation limitation separately.
4. Open a real detection and verify its ID, type, camera/property, timestamp, and
   exact event snapshot/clip. Verify clip seeking and expired-evidence handling.
5. Dismiss an eligible detection and verify the returned status, audit/history,
   preserved original row, dismissed linked alert, and absence of assignments or
   marshal notifications. Reviewing it alone must leave status unchanged.
6. Confirm another real detection and submit a real manual incident. Check form
   validation, report ID/status, owner-only access, idempotent retry after a lost
   response, and absence of automatic dispatch. Confirm ingestion cannot bypass
   human confirmation even for high-severity events.

Reference documentation: [WebRTC native module](https://github.com/react-native-webrtc/react-native-webrtc),
[Expo plugin compatibility](https://github.com/expo/config-plugins/blob/main/packages/react-native-webrtc/README.md),
[go2rtc API](https://github.com/AlexxIT/go2rtc/blob/master/website/api/openapi.yaml),
and [Frigate stats implementation](https://github.com/blakeblackshear/frigate/blob/v0.13.2/frigate/stats.py).
