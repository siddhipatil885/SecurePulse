# Phase 6 — marshal tracking and ETA

## Implemented

- Reused the existing assignment-scoped `MarshalLocationHistory`, authorized
  location API, publisher and property WebSocket. Dashboard refreshes the case
  after a `marshal_location` event and has a 10-second polling fallback. The
  reporter app polls assignment and history every five seconds.
- Marshal foreground/background code continues to request high accuracy every
  five seconds with no movement threshold. It only runs for `ACCEPTED`,
  `EN_ROUTE`, `ON_SCENE` and `INVESTIGATING`; server authorization rejects
  points outside that lifecycle. A completed, revoked or otherwise inactive
  assignment stops the native task. Background access is optional and the app
  reports foreground-only mode when permission/platform support is unavailable.
- API rejects delayed capture timestamps beyond 30 seconds, future timestamps
  beyond five seconds, and points sent more frequently than the four-second
  server limit. Location is scoped to active assignments, and history is
  retained for at most 24 hours. Existing property-role checks restrict history
  to authorized owners/dispatchers; live location visibility also requires an
  authorized assignment.
- Reporter and operator views show the last update, reported accuracy, stale
  state and movement inferred from the GPS speed field. Movement is labelled as
  reported and becomes unknown when the location is stale. The reporter map
  shows incident and marshal positions, recent GPS points, and configured road
  route geometry when returned. Operator view links to a driving route in Maps
  when both points are known.
- ETA uses an explicitly configured OSRM-compatible driving route when
  available; its simplified road geometry is returned for the reporter map.
  Traffic is not included. If routing is unavailable, the service
  labels its estimate `gps_speed` or `urban_fallback` and labels its distance
  straight-line. It does not call straight-line distance a road route. Fixes
  older than 30 seconds, future-dated fixes, and reported accuracy worse than
  100 metres produce no ETA. Position itself remains visible with its reported
  accuracy.

## Cadence and trade-offs

Keep the existing five-second high-accuracy request for an active emergency:
this prioritizes actionable movement updates and is already the documented
project target. It may use more battery and mobile data than a distance-based or
15–30-second cadence, especially while stationary. The four-second server
throttle prevents closely spaced uploads, but neither client requests nor the
server acceptance threshold guarantee five-second delivery. OS scheduling,
power-saving mode, GPS signal, background permission and network can all delay
points. The existing acceptance runbook specifies collecting median, p95 and
maximum update gaps plus battery/network readings on real devices before
changing this interval. No physical-device battery, network, accuracy or update
reliability measurement was performed in this environment.

## Checks and limitations

- Added ETA unit tests asserting an inaccurate fix does not call the routing
  provider or return a false ETA, and that road geometry is converted for the
  map. Marshal task tests cover denied foreground/background permissions,
  unavailable GPS/no fix, stale points, network failures, revoked/completed
  assignments and start/stop serialization.
- `python -m py_compile` passed for the changed backend modules.
- Marshal active location tests passed (6 tests); reporter Jest controls tests
  passed (16 tests), including moving/stationary display; reporter TypeScript check passed; dashboard geometry tests
  passed (3 tests); `git diff --check` passed.
- Full reporter test script had 24 passing tests and one integration test could
  not start because `backend/.venv/Scripts/python.exe` is absent. Backend pytest
  could not run because pytest is not installed. Dashboard build could not run
  because dashboard TypeScript dependencies are absent.
- Background operation, OS permission prompts, terminated-app behavior, battery
  consumption, GPS accuracy in poor-signal conditions and actual routing require
  physical-device acceptance. Routing requires an operator-configured
  `ROUTING_BASE_URL`; no paid provider was added. Reporter mobile uses five-
  second polling rather than the dashboard WebSocket.

See [the tracking runbook](../runbooks/sos-tracking.md) for the device acceptance
procedure and provider configuration.
