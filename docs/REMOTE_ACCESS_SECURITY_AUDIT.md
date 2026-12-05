# SecurePulse — Remote Access & Infrastructure Security Audit

**Date:** 2026-11-30  
**Phase:** P0 Remote Camera Access & Infrastructure Security  
**Branch:** `1225-edi-securepulse`  
**Reference Commit:** `bf279a2`

---

## 1. Executive Summary

This audit assesses the deployment topology, network boundaries, WebRTC/ICE traversal, reverse proxy readiness, MQTT message security, and Docker container state of SecurePulse for remote camera streaming and infrastructure hardening.

Currently:
- The core camera pipeline (laptop webcam & synthetic stream → MediaMTX → Frigate → MQTT → FastAPI Backend → Dashboard/Mobile) is operational on loopback bindings.
- No TLS reverse proxy is currently containerized in the active Docker Compose deployment; backend and dashboard rely on unencrypted HTTP / WS or direct port access.
- No Coturn (TURN/STUN) relay server is configured, meaning remote WebRTC streaming across symmetric NAT / mobile carrier networks will fail to establish peer connections.
- Legacy Docker containers from past prototypes (`securepulse-mqtt` on `0.0.0.0:1883`, `frigate` on `0.0.0.0:8554/8971/8556`) are present and need to be isolated/decommissioned safely without affecting active volumes.
- Backend settings include STUN/TURN configuration hooks (`WEBRTC_ICE_SERVERS`, `WEBRTC_TURN_USERNAME`, `WEBRTC_TURN_CREDENTIAL`) that are not yet populated in the canonical Compose environment.

---

## 2. Docker Deployment & Port Audit

### 2.1 Canonical Compose Project (`securepulse-person1`)

The active Compose definition is located at `backend/deployment/docker-compose.yml`.

| Service | Image | Container Port | Host Port Binding | Bound Interface | Security Evaluation |
|---|---|---|---|---|---|
| `postgres` | `postgres:16-alpine` | `5432/tcp` | `15432` | `127.0.0.1` | **SECURE** — strictly localhost-bound; strong password required. |
| `mqtt` | `eclipse-mosquitto:2.0.21` | `1883/tcp` | `11883` | `127.0.0.1` | **SECURE** — strictly localhost-bound; ACL enforced; anonymous disabled. |
| `mediamtx` | `bluenviron/mediamtx:1.12.3` | `8554/tcp` | `18554` | `127.0.0.1` | **SECURE** — loopback only; accepts publishers internally. |
| `video-readiness` | `python:3.12-alpine` | None | None | Internal | **SECURE** — hardened container (`cap_drop: [ALL]`, `read_only: true`, unprivileged UID 65534). |
| `sample-publisher` | `jrottenberg/ffmpeg:7.1` | None | None | Internal | **SECURE** — test pattern source publishing to MediaMTX via internal network. |
| `frigate` | `ghcr.io/blakeblackshear/frigate:0.13.2` | `5000, 1984, 8555` | `15000, 11984, 18556` | `127.0.0.1` | **SECURE** — administrative Web UI, go2rtc API, and WebRTC signalling strictly loopback-bound. |
| `backend` | Built from `backend/Dockerfile` | `8000/tcp` | `18000` | `0.0.0.0` (in runtime) | **WARNING** — `.env` specified `BACKEND_BIND_ADDRESS=0.0.0.0`. Must be restricted to `127.0.0.1` or internal network once a reverse proxy is introduced. |

### 2.2 Legacy Containers Audit

| Container Name | Created Date | Image | Bound Ports | Analysis & Action |
|---|---|---|---|---|
| `securepulse-mqtt` | 2026-11-03 | `eclipse-mosquitto:2.0` | `0.0.0.0:1883->1883/tcp` | **HIGH RISK EXPOSURE** — Publicly exposes port 1883 from a legacy container. Active stack uses `securepulse-person1-mqtt-1` on 11883. Action: Stop and isolate legacy container. |
| `frigate` | 2026-09-28 | `ghcr.io/.../frigate:stable` | `0.0.0.0:8554`, `8971`, `8556` | **HIGH RISK EXPOSURE** — Legacy Frigate container mapping public RTSP and WebRTC ports. Active stack uses `securepulse-person1-frigate-1`. Action: Stop and isolate legacy container. |
| `securepulse-frigate-1` | 2026-11-03 | `frigate:0.13.2` | None (exited/dormant) | Dormant, no host port conflict. |
| `securepulse-postgres-1`| 2026-11-03 | `postgres:16` | None | Dormant. Persistent volume `postgres_data` is preserved. |
| `securepulse-mqtt-1` | 2026-11-03 | `mosquitto:2.0.21` | None | Dormant. |
| `securepulse-mediamtx-1`| 2026-11-03 | `mediamtx:1.12.3` | None | Dormant. |

---

## 3. Reverse Proxy & Transport Security

### 3.1 Current Status
- Currently, no reverse proxy exists in the canonical Compose stack.
- The React dashboard dev server runs on Vite (`127.0.0.1:5173`) in development, while production requests target the FastAPI backend (`127.0.0.1:18000`).
- No TLS certificates or termination exist on the host; traffic flows over unencrypted HTTP and plain WebSockets (`ws://`).

### 3.2 Target Reverse Proxy Requirements (Phase 2)
1. **Engine**: Caddy v2 (or Nginx). Caddy is selected for its automated certificate management, native WebSocket proxying, and secure default TLS 1.3 ciphers.
2. **Routing Rules**:
   - `/api/` &rarr; FastAPI Backend (`http://backend:8000`)
   - `/health/` &rarr; FastAPI Backend (`http://backend:8000`)
   - `/` &rarr; Operator Dashboard static distribution or dashboard container
3. **Internal Protection**:
   - Frigate administrative endpoints (`/api/`, port 5000), go2rtc admin (port 1984), MediaMTX, Mosquitto, and PostgreSQL **must never** be exposed through the proxy.
   - All media access (snapshots, clips, WebRTC negotiation, HLS streams) must route exclusively through authorized FastAPI endpoints.
4. **Header Handling**:
   - Pass `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Real-IP`, `Host`.
   - Support `Upgrade` / `Connection` hop-by-hop headers for WebSocket connections (`/properties/{id}/stream`).

---

## 4. WebRTC Signaling, ICE & TURN Configuration

### 4.1 Current Signaling Flow
1. Client calls `GET /api/v1/dashboard/properties/{id}/cameras/webrtc-config` to retrieve non-secret ICE server configurations.
2. Client creates an `RTCPeerConnection` with the returned ICE server list.
3. Client creates an SDP offer and posts it to `POST /api/v1/dashboard/properties/{id}/cameras/{camera_id}/webrtc`.
4. FastAPI validates property authorization and forwards the SDP offer via HTTP POST to `http://frigate:1984/api/webrtc?src={frigate_camera_name}`.
5. go2rtc generates the SDP answer and returns it through FastAPI to the client.

### 4.2 ICE Traversal Gap
- Currently, `WEBRTC_ICE_SERVERS` is empty in `.env`.
- In `backend/frigate/config/frigate.yml`, `go2rtc.webrtc.candidates` only advertises `127.0.0.1:18556`.
- **Result**: WebRTC connects successfully when both client and server run on the same localhost machine, but **will fail completely** over an external network or mobile carrier connection where symmetric NAT prevents direct peer-to-peer UDP.
- **Remediation**:
  1. Deploy an authenticated Coturn instance.
  2. Configure `WEBRTC_ICE_SERVERS` to supply STUN and TURN URIs.
  3. Supply Coturn credentials to go2rtc via `frigate.yml` (`webrtc.ice_servers`).
  4. Constrain Coturn relay ports (e.g. 49152–49172) and block loopback/internal peer IP relaying to prevent SSRF.

---

## 5. MQTT Authentication, ACL & Transport

1. **Authentication**:
   - `allow_anonymous false` configured in `mosquitto.conf`.
   - Passwords managed via `/mosquitto/config/passwordfile`.
2. **Access Control List (`mosquitto.acl`)**:
   - User `frigate`: Write access to `frigate/#`; read access to `frigate/+/+/set`.
   - User `securepulse`: Read-only access to `frigate/events`, `frigate/available`, and `$SYS/broker/uptime`.
3. **Transport**:
   - Plaintext TCP inside the Docker internal network (`1883`).
   - Host binding is `127.0.0.1:11883`.
   - In production cloud/edge split deployments, an mTLS listener on port 8883 is required. For local edge deployment behind reverse proxy, internal Docker network transport is acceptable.

---

## 6. Service Perimeter & Access Classification

| Component | Target Exposure | Access Method | Enforcement Mechanism |
|---|---|---|---|
| **Operator Dashboard** | **Public / Remote** | HTTPS (443) via Reverse Proxy | Session Cookie (`HttpOnly`, `SameSite=strict`) + `X-Dashboard-Request: 1` |
| **API Endpoints** | **Public / Remote** | HTTPS (443) via Reverse Proxy | JWT Bearer Authentication / Scoped RBAC |
| **Dashboard WebSocket** | **Public / Remote** | WSS (443) via Reverse Proxy | Origin verification, Cookie auth, Property isolation |
| **Mobile HLS Stream** | **Public / Remote** | HTTPS (443) via Reverse Proxy | Short-lived signed JWT grant (`/reporter/cameras/{id}/live`) |
| **WebRTC Media (UDP/TCP)** | **Public / Remote** | Direct (Host) / TURN Relay (Coturn) | Authenticated STUN/TURN (3478, 5349, Relay ports) |
| **FastAPI Backend** | **Internal Only** | HTTP (8000) inside Docker | Bound to `127.0.0.1` or internal network only |
| **Frigate Web UI & API** | **Internal Only** | Port 5000 loopback only | Direct browser access blocked; proxied via FastAPI |
| **go2rtc API** | **Internal Only** | Port 1984 loopback only | Direct browser access blocked; proxied via FastAPI |
| **MediaMTX RTSP** | **Internal Only** | Port 8554 loopback only | Cameras stream internally; no public RTSP endpoints |
| **Mosquitto MQTT** | **Internal Only** | Port 1883 loopback only | Password + ACL enforced |
| **PostgreSQL** | **Internal Only** | Port 5432 loopback only | Password auth; no external exposure |

---

## 7. Action Plan for Phase 2 – 5

1. **Phase 2 (Reverse Proxy)**:
   - Create Caddy service configuration with TLS support (self-signed/internal CA for local, automatic Let's Encrypt for public domain).
   - Set up reverse proxy routing for API, health, WebSockets, and dashboard.
   - Configure timeouts, proxy headers, and security response headers (HSTS, nosniff, frame-options).
2. **Phase 3 (Coturn & WebRTC)**:
   - Configure Coturn container in `docker-compose.yml` with authenticated TURN access, restricted relay ports, and SSRF peer blocks.
   - Update `webrtc_ice_servers` in backend environment and `frigate.yml`.
3. **Phase 4 & 5 (Security Hardening & Verification)**:
   - Stop and decommission legacy public-facing containers (`securepulse-mqtt` on port 1883 and legacy `frigate` on ports 8554/8556).
   - Change `BACKEND_BIND_ADDRESS` to `127.0.0.1`.
   - Verify snapshots, recordings, HLS, WebSockets, and WebRTC streaming through the reverse proxy.
