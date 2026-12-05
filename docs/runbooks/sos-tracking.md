# SOS and response tracking

Apply the reviewed `0025_sos` migration to the intended backend before running
this version (`python -m alembic upgrade head` from `backend`). It adds nullable
property coordinates and a physical-button credential table. Existing shops
remain usable; SOS requires saved coordinates. This change does not apply the
migration automatically to a running deployment.

## Owner SOS

On the dashboard, choose the property, open **Edit shop location**, enter the
shop's latitude/longitude and save. Verify the destination against a map.
The dashboard and owner-app home screen offer **SOS**. One tap sends an urgent
incident at the saved shop, without requesting the phone's current location.
The server immediately offers the incident to the nearest eligible responder,
using existing duty, verification, freshness, capacity and property checks.
An offer does not mean a marshal has accepted. When none is eligible, the incident
remains visible as CRITICAL and dispatcher escalation is queued.

The shop position is copied into the incident so later shop edits cannot move an
active response. Retries use the same request key, and repeat taps by one owner
reuse their open SOS. After closure, a new tap creates a fresh incident.
Owners can attach JPG/PNG/MP4 after dispatch from the dashboard SOS receipt or the
mobile SOS detail screen. Upload failure does not undo the saved SOS or dispatch.
Evidence uses existing private storage, size/type checks and access controls.
After the SOS is saved, the backend tries up to three enabled cameras on that
shop and attaches the first available JPEG as private evidence. Open or refresh
the incident to see it. The attempt is best effort and runs just after the press,
so a camera failure or backend shutdown does not postpone dispatch.

## Physical panic buttons

Expand **Physical panic buttons** in the dashboard SOS panel and register the
device. Copy the credential once to a trusted hardware gateway; only its SHA-256
hash is stored. The gateway sends an HTTPS POST to the returned `press_url`, with
`X-Panic-Token` and `X-Idempotency-Key` headers. Generate a unique request key of
16–128 characters per physical press and reuse it for network retries. Device
credentials are bound to a shop and owner; the press cannot supply a destination
or another property. Revoking the button or removing its owner's access blocks
subsequent presses. The device receives a receipt, without private evidence.

For compatible Bluetooth or Zigbee buttons, install the
[Home Assistant gateway package](../../backend/deployment/home-assistant/securepulse_panic.yaml).
Enable Home Assistant packages, then add the package and put
`securepulse_panic_url` (the full HTTPS press URL) and
`securepulse_panic_token` in the gateway's private `secrets.yaml`. Pair the
button via its Home Assistant integration, such as BTHome for supported BLE
buttons or ZHA/Zigbee2MQTT for supported Zigbee buttons.

For buttons exposed as `event.*` entities, copy the
[event blueprint](../../backend/deployment/home-assistant/panic_event_blueprint.yaml)
into `blueprints/automation/securepulse/`, reload automations, select the paired
entity and enter the observed event type. For devices exposed as device
triggers, select the exact press action in the Home Assistant automation UI and
call `script.securepulse_panic_press`. Install a separate package/action name
and credential for each button if a gateway serves multiple properties.
The script retries transient failures using the same press key and posts a
local failure notice if it receives no SOS receipt. Test only against an
isolated property before pairing a live button.

## ETA routing

Set `ROUTING_BASE_URL` to a trusted OSRM-compatible driving routing service, and
optionally `ROUTING_TIMEOUT_SECONDS` (default 2). Compose passes both through.
The adapter follows the [OSRM HTTP API](https://github.com/Project-OSRM/osrm-backend/blob/master/docs/http.md) and calls `/route/v1/driving/lon,lat;lon,lat` with overview disabled and
uses route duration and road distance. Locations are sent only to the configured
service. No public routing service is enabled by default. Live traffic is not
included. Requests that fail, time out or return no valid route fall back to the
existing GPS-speed/urban straight-line approximation, explicitly labeled in both
owner interfaces. Locations over 30 seconds old do not produce ETA values.

## Five-second tracking acceptance

Foreground and native background modes request high-accuracy updates every
5,000 ms with zero movement threshold; background deferral is also 5,000 ms.
Owner assignment/history refresh requests run every five seconds. This aligns
the requested cadence with the README/PRD target; it does not prove a five-second
end-to-end SLA. The background task ignores old fixes, bounds HTTP requests,
stops on revoked/completed assignments and serializes start/stop operations.
The marshal UI identifies background-enabled versus foreground-only operation.
Sharing ends after the active response, before supervisor review.

Automated checks: `node --test tests/activeLocation.test.cjs` in the marshal app;
backend `pytest tests/test_sos.py tests/test_routing_eta.py tests/test_location.py`;
dashboard `npm run test:browser -- --config playwright.sos.config.ts` (separate
ports 18083/15175 so an existing test session can stay open). All use isolated test data.

For physical acceptance, use signed Android and iOS development/release builds:

1. Accept an isolated assignment; verify a first point, stationary updates and
   moving updates against server UTC timestamps and assignment history.
2. Test foreground, screen locked and background states for at least ten minutes,
   measuring median, p95 and maximum update gaps. Record device/OS, permission,
   battery optimization, network and signal conditions.
3. Deny background access and confirm the foreground-only message; grant access
   in settings and restart the response tracking flow.
4. Lose/regain network, change active jobs and sign out during permission prompts.
   Confirm sharing stops, credentials are removed and old jobs do not restart.
5. Progress to supervisor review, complete/cancel/revoke access and force-stop the
   app. Confirm server rejection and task cleanup. OS force-stop may prevent all
   delivery until the app is reopened; Expo Go cannot validate native background
   operation. Do not mark physical cadence or terminated-state behavior verified
   from JavaScript tests or bundle exports.
