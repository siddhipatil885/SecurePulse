# Phase 3 audit — before backend implementation

Baseline: c3ac692. Phase 2 provides secure session storage, database-backed reporter
membership checks, camera/event reads, and protected navigation. Live viewing,
media review, and report actions are explicitly unavailable in its screens.

## Existing infrastructure

- FastAPI `/frigate/cameras/{id}/webrtc` proxies SDP to go2rtc `/api/webrtc`.
  It requires the operator `read` scope, which reporter tokens intentionally lack.
- Frigate credentials and internal hostnames live in backend settings. The current
  latest-camera snapshot is NOT historical evidence for a detection.
- MQTT metadata contains `has_snapshot`, `has_clip`, and a Frigate event ID.
- `SecurityEvent` is the existing incident record. `IncidentStatusHistory` and
  `AuditRecord` persist actor, reason, and timestamps; generic commands support
  dismissal, but reporter credentials cannot call them. No confirmation/report
  endpoint exists. No active marshal dispatcher or assignment API exists.
- Ingestion creates an ambiguous `INCIDENT_OPENED` outbox item. Phase 3 will make
  its owner audience explicit. No dispatch notification will be created by review,
  dismissal, or ingestion. Confirmation records eligibility, not an assignment.
- `CameraHealthObservation` exists but has no live collector. Frigate `/api/stats`
  provides actual camera frame-rate observations; upstream failure means unknown.
- Frigate config variants advertise loopback ICE candidates. Compose maps host
  8556 to 8555 and has go2rtc on the private container network. Remote devices need
  a reachable ICE candidate/network path; a native development build is required.

## Missing capabilities to add

| Capability | Planned reporter contract |
| --- | --- |
| Health | Existing camera reads gain status and observation timestamp from Frigate stats; no guessed online status |
| Streaming | `POST /reporter/cameras/{id}/webrtc`, reuse existing signaling proxy after live membership authorization |
| Evidence | Authenticated `GET /reporter/events/{id}/media/{snapshot,clip}`; fixed event-specific Frigate paths, never a camera's latest image |
| Detail | Existing event response gains property/camera labels, media flags and confirmed verification data |
| False alarm | `POST /reporter/events/{id}/false-alarm`; owner-only, persisted audited transition, original record retained |
| Report | `POST /reporter/incidents`; explicit confirmation, category/description/location, existing event ID or selected property camera for a genuine manual report |

No database rebuild or new dispatch algorithm is needed. Manual reports use the
existing incident record with explicit `MANUAL_REPORT` / `human_report` labels;
they are never represented as sensor detections. A camera association is required
by the existing schema. Request UUIDs make retries safe. Existing detection IDs
and event content are retained when an owner confirms a detection.

## Validation plan and boundaries

Backend tests: membership revocation, cross-property access, upstream failures,
bounded media/signaling, illegal transitions, retries, owner-only mutations, and
absence of marshal notifications/assignments. Mobile tests: real API contract,
offline/disabled rendering, signaling retry and cleanup, mutation confirmations.
Run the existing backend suite, app tests, TypeScript, and platform JS bundles.
Device WebRTC/clip playback cannot be claimed from mocks or a successful bundle.
Never apply migrations against a configured live database for these checks.

Reference implementations: react-native-webrtc with the Expo config plugin,
go2rtc's existing SDP HTTP API, and Expo SDK 53-compatible expo-video for clips.
https://github.com/react-native-webrtc/react-native-webrtc
https://github.com/expo/config-plugins/blob/main/packages/react-native-webrtc/README.md
https://github.com/AlexxIT/go2rtc/blob/master/website/api/openapi.yaml
