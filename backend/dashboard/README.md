# SecurePulse Dashboard

The dashboard reads cameras and security events from the backend API. During local
development, Vite proxies `/api` to `http://localhost:8000` by default.

To use another backend URL, set `VITE_BACKEND_URL` for the dev proxy and
`VITE_API_BASE_URL` for browser requests, for example:

```sh
VITE_BACKEND_URL=http://localhost:8000
VITE_API_BASE_URL=/api/v1
npm run dev
```

The UI does not include fallback camera, alert, event, stream, or detection data.
When the API is unavailable it shows an error state.

## Operator and responder workflows

Run `npm ci` and `npm run dev`. With backend authentication enabled, enter an
operator token issued by `python -m app.provision_access --role operator` (see
the required arguments in the [dispatch runbook](../../docs/runbooks/dispatch.md)).
Tokens are held in memory and cleared on disconnect; reloading requires a new
sign-in. REST, WebRTC signaling and the WebSocket handshake all authenticate.
The WebSocket uses a protocol header rather than putting the token in its URL.

Dashboard, Cameras, Events and Alerts are functional views. Event and alert
history is paginated and filtered by the server. Incident details include review
commands, reasons, history, catalogued evidence and response assignment controls.
Evidence uses short-lived grants plus bearer authorization. Disabled cameras
remain visible; an enabled camera is not assumed to be online.

The responder portal is `/?mode=marshal`. It uses a separate restricted token,
duty heartbeat, five-second assignment polling, assigned incident details and
accept/reject/en-route/on-scene/resolve commands. Offers require an explicitly
owner-confirmed incident and a subsequent operator request.

WebSockets reconnect with bounded backoff. REST reconciles current state on
reconnect and every 30 seconds; this is not a durable replay cursor. Production
hosting must proxy `/api` (including WebSocket upgrades) to the backend, or set
`VITE_API_BASE_URL` and optionally `VITE_WS_URL` at build time. Credentials must
only be sent to a trusted backend over TLS outside local development.

## Verification

```sh
npm test
npm run lint
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser smoke tests intercept the API and exercise desktop and phone-width
workflows. They do not replace live backend/camera integration tests. Visual QA
screenshots and traces are written under ignored `test-results/`.

## Detection overlay

The dashboard loads `/api/v1/tracks` and consumes `person_tracks` messages on
the existing WebSocket. Each temporary anonymous person track is rendered in a
dedicated layer above the WebRTC video. The layer maps normalised detector
coordinates through the video's `object-fit: cover` rectangle, including crop
offsets, so boxes remain aligned when the card is resized.

Set `VITE_DEBUG_DETECTIONS=true` only for development to display temporary
track IDs and confidence. The normal operator view shows only a Person label
and the current-person count; it never displays or stores facial identities.
