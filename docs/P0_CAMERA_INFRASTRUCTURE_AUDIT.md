# SecurePulse P0 Camera Infrastructure Audit

**Audit Date:** 2026-11-29  
**Repository Branch:** `1225-edi-securepulse` (base `16a726f`)  
**Scope:** Phase 0 end-to-end audit of camera ingestion, Frigate NVR, MediaMTX/go2rtc, Mosquitto MQTT, FastAPI pipelines, PostgreSQL models, Dashboard WebRTC/overlays, Mobile playback, and onboarding/remote access gaps.

---

## 1. Existing Architecture Overview

SecurePulse uses an edge-to-cloud security pipeline:

```
RTSP / Local Camera ─▶ MediaMTX (:8554) ─▶ Frigate NVR (0.13.2) + embedded go2rtc (:1984 / :8555)
                                                  │
                              MQTT (:1883, frigate/events)
                                                  ▼
PostgreSQL 16 ◀──── FastAPI Backend (:8000) ◀── FrigateClient (Paho MQTT) + EventProcessor
      │                     │
      │                     ├── HTTP Cookie + WebSocket (/api/v1/dashboard/...) ──▶ Operator Dashboard (React/Vite)
      │                     ├── Bearer JWT + WebRTC Proxy (/api/v1/frigate/...) ──▶ Operator / Browser Clients
      │                     └── Bearer JWT + Signed HLS Proxy (/api/v1/reporter/cameras/{id}/live) ──▶ Shopkeeper App
```

---

## 2. Active Docker Compose Project & Infrastructure Inventory

| Component | Authoritative Path / Identifier | Status at Audit Time | Notes |
|---|---|---|---|
| **Canonical Compose File** | `backend/deployment/docker-compose.yml` | Audited (Daemon offline) | Docker Desktop pipe `dockerDesktopLinuxEngine` was unavailable during this audit; configuration validated via inspection. |
| **Canonical Runtime Project** | `securepulse-person1` (also `name: securepulse` default) | Daemon stopped | Must preserve named volumes (`postgres_data`, `frigate_config`, `mosquitto_data`, `mosquitto_log`, `reporter_evidence`, `marshal_identities`). |
| **Legacy Standalone Frigate** | `backend/frigate/docker-compose.yml` | Opt-in (`legacy-standalone`) | Uses Frigate `0.18.2` on loopback (`18971`, `28554`, `28556`). Retained separately to prevent port collisions. |
| **Root Legacy Folders** | `frigate/`, `mediamtx/`, `deployment/` | Untracked local remnants | Not mounted by `backend/deployment/docker-compose.yml` (which mounts `../frigate/` and `../mediamtx/` relative to `backend/deployment/`). |
| **MQTT Broker** | `eclipse-mosquitto:2.0.21` (`mqtt`) | Configured (`127.0.0.1:11883`) | `allow_anonymous false`, password file + topic ACLs (`frigate` writes `frigate/#`; `securepulse` reads `frigate/events`, `frigate/available`, `$SYS/broker/uptime`). |
| **MediaMTX & Probe** | `bluenviron/mediamtx:1.12.3` + `video-readiness` | Configured (`127.0.0.1:18554`) | `video-readiness` sidecar runs `backend/scripts/probe_rtsp.py --paths live,webcam` every 10s, checking RTSP `DESCRIBE` SDP `m=video`. |
| **Frigate NVR + go2rtc** | `ghcr.io/blakeblackshear/frigate:0.13.2` | Configured (`127.0.0.1:15000`, `11984`, `18556`) | Embedded go2rtc handles RTSP restreaming and WebRTC (`8555/tcp`, `8555/udp`). CPU detector (`num_threads: 3`). |
| **Sample Test Publisher** | `sample-publisher` (`profiles: ["test-pattern"]`) | Opt-in profile | Publishes `testsrc2=size=1280x720:rate=10` H.264 to `rtsp://mediamtx:8554/live`. |
| **Host DirectShow Camera** | `HP Wide Vision HD Camera` | Physically attached | Verified via `ffmpeg -list_devices true -f dshow -i dummy`. No physical IP/ONVIF LAN cameras attached during audit. |

---

## 3. Existing Camera Configuration & Persistence Audit

### A. Frigate Config (`backend/frigate/config/frigate.yml`)
- **Configured cameras:**
  1. `front_door`: `go2rtc` pulls `{FRIGATE_RTSP_URL}` (`rtsp://mediamtx:8554/live` in `.env`), camera detect reads `rtsp://127.0.0.1:8554/front_door` at hardcoded `640x480` `fps: 5`.
  2. `laptop_camera`: `go2rtc` pulls `rtsp://mediamtx:8554/webcam`, camera detect reads `rtsp://127.0.0.1:8554/laptop_camera` at `1280x720` `fps: 5`.
- **Identified Defects:**
  1. **Clip Recording Disabled (`record.enabled: false`):** Both `front_door` and `laptop_camera` have `record.enabled: false`, preventing Frigate from saving event video clips (`has_clip` remains `false`, breaking Phase 2/4 clip playback).
  2. **Front Door Resolution Mismatch & Black-Frame Exposure:** `sample-publisher` emits `1280x720` while `front_door.detect` forces `640x480`. Prior host logs (`docs/END_TO_END_TEST_REPORT.md`) flagged `/live` black frames from an external capture publisher while `probe_rtsp.py` only validated RTSP SDP presence without checking pixel/black-frame liveness.
  3. **Loopback-only WebRTC Candidate:** `go2rtc.webrtc.candidates` defaults to `127.0.0.1:18556`, preventing external/remote WebRTC ICE negotiation outside the host unless TURN/public ICE candidates are configured.

### B. Database Schema (`backend/app/models/camera.py` & `camera_operations.py`)
- `cameras` table (Alembic `0001`–`0008`, `0005` adds `property_id`): stores `id`, `property_id`, `name`, `frigate_camera_name`, `location`, `enabled`, `created_at`, `updated_at`.
- `camera_health_observations` (`0008`): stores `camera_id`, `status`, `source`, `observed_at`, `details` JSON.
- `zones` (`0008`): stores restricted polygons per camera.
- **Missing Metadata for Onboarding:** No columns exist for camera host/IP, RTSP port, stream profile/reference, discovery protocol, or encrypted camera credentials.

### C. MQTT & Backend Ingestion (`app/integrations/frigate.py`, `app/services/event_processor.py`, `app/main.py`)
- **Verified Working:**
  - `FrigateClient` subscribes to `frigate/events` (default) with reconnect backoff (`1s..30s`), parses `new`/`update`/`end` payloads, validates `top_score` in `[0, 1]`, preserves `source_event_id`, extracts normalized `bounding_box` + `frame_width`/`frame_height`, rejects malformed JSON/types without crashing, and tracks `invalid_event_count`.
  - `main.py` decouples Paho callback from asyncio via bounded `queue.Queue(maxsize=settings.mqtt_event_queue_size)` and logs queue rejections and processing failures cleanly.
  - `EventProcessor` deduplicates replays via `SourceEventReceipt` (`source_system`, `source_event_id`, `event_phase`, `revision`), correlates updates to existing incidents, updates status on `end`, attaches `SNAPSHOT`/`CLIP` `Evidence` rows, updates `PersonTracker`, and publishes `security_event` + `person_tracks` over `InMemoryEventPublisher`.
  - **Existing Limitation:** MQTT subscription uses QoS 0 (`main.py` / `frigate.py`), so messages lost while the backend container is down are not replayed by the broker.

### D. Video Streaming, Overlays & Authorization
- **Dashboard (`backend/dashboard/src/components/CameraFeed.tsx`, `DetectionOverlay.tsx`, `overlayGeometry.ts`):**
  - Uses `RTCPeerConnection` recvonly SDP posted to `/api/v1/dashboard/properties/{property_id}/cameras/{camera_id}/webrtc` (proxied to `go2rtc /api/webrtc`).
  - `DetectionOverlay` projects normalized box coordinates using container dimensions, video `videoWidth/Height`, and `cover`/`contain` fit mode, clearing stale tracks on WS disconnect.
  - **Gap:** `CameraFeed.tsx` sets empty `new RTCPeerConnection()` (`iceServers: []`) with no configurable STUN/TURN servers and no automatic reconnect retry loop on `unavailable`.
- **Shopkeeper Mobile App (`app/api/reporter_live.py` & `mobile/reporter-app`):**
  - Supports native WebRTC proxy AND camera-scoped signed HLS proxy (`/api/v1/reporter/cameras/{id}/live/access` + `/live`) with 5-minute TTL, parent session expiration clamping, `token_version` revocation, and playlist URL rewriting.
- **Marshal Mobile App (`mobile/marshal-app`):**
  - Intentionally restricts camera access to event-bound `EvidencePhoto` snapshots granted per active assignment (`marshal_evidence` / `evidence.py`); live stream access is disabled on cancelled/expired offers.

### E. Missing P0 Features
1. **Camera Onboarding Wizard (Phase 5):**
   - `app/api/cameras.py` and `app/api/dashboard.py` expose only read endpoints (`GET /cameras`, `GET /cameras/{id}`, `GET /properties/{id}/cameras`).
   - Missing: authorized ONVIF WS-Discovery, RTSP credential & frame/codec validator, encrypted camera credential storage, `POST` camera registration + toggle APIs, atomic Frigate `frigate.yml` updater with schema validation/backup/reload/rollback, and Dashboard UI wizard.
2. **Secure Remote Camera Access & ICE/Revocation Hardening (Phase 6):**
   - Dashboard WebRTC uses hardcoded empty ICE config and relies on loopback `127.0.0.1:18556` in `frigate.yml`. Missing backend ICE config endpoint, stream revocation enforcement when a user logs out/loses membership on ongoing WebRTC signaling, and deployment tunnel/TLS documentation.
3. **Front Door / Black-Frame & Clip Recording Fixes (Phase 2/4):**
   - `record.enabled` is `false` in `frigate.yml`, blocking clip generation.
   - `front_door` detect resolution (`640x480`) conflicts with `sample-publisher` (`1280x720`).
   - `edge_operations.py` / `probe_rtsp.py` lacks an explicit combined stream diagnostic summary for codec/resolution/FPS alongside black-frame checks.

---

## 4. Risks & P0 Execution Plan

| Risk | Mitigation in P0 Implementation |
|---|---|
| Broken `frigate.yml` update could crash Frigate NVR for all shop cameras | Validate YAML syntax and camera uniqueness before write, save timestamped `.bak` backup, atomic `os.replace`, verify Frigate `/api/config` or `/api/restart`, auto-rollback on error. |
| Camera RTSP passwords leaked in logs, API responses, or Frigate config errors | Encrypt credentials with Fernet (`CAMERA_CREDENTIAL_KEY`), redact `rtsp://user:pass@` everywhere in validators/errors/logs, omit secrets from `CameraResponse`. |
| Unrestricted ONVIF/RTSP scanning acts as SSRF / port scanner | Enforce explicit CIDR allowlist (`CAMERA_DISCOVERY_ALLOWED_CIDRS`, private RFC1918 subnets only) on discovery and block link-local metadata IPs (`169.254.0.0/16`). |
| Docker Desktop stopped / physical IP cameras absent during this session | Implement and thoroughly test all code, configs, migrations, UI, and regression tests cleanly; check Docker startability safely and clearly separate automated vs hardware-pending verification. |
