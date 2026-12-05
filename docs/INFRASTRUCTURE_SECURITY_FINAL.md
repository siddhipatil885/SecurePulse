# SecurePulse Infrastructure Security Final Report

**Date:** 2026-11-30  
**Phase:** P0 Remote Camera Access & Infrastructure Security  
**Branch:** `1225-edi-securepulse`

---

## 1. Executive Security Posture

SecurePulse has implemented defense-in-depth controls across transport encryption, edge network boundaries, authentication/authorization mechanisms, media delivery isolation, and credential management.

---

## 2. Security Control Implementation Matrix

### 2.1 Transport Layer Security & Reverse Proxy

| Threat / Requirement | Implementation | Status |
|---|---|---|
| Unencrypted HTTP / Cleartext Traffic | Caddy reverse proxy terminates TLS on port 443 with automatic redirection from port 80. | **ENFORCED** |
| Missing Security Headers | Strict response headers added: `Strict-Transport-Security: max-age=31536000`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`. | **ENFORCED** |
| Server Fingerprinting | `Server` banner stripped in Caddy configuration. | **ENFORCED** |
| Denial of Service via Large Payloads | Caddy enforces `request_body { max_size 50MB }`. | **ENFORCED** |

### 2.2 Network Boundary & Port Hardening

| Service | Internal Port | Host Port Binding | Bound Interface | Access Rule |
|---|---|---|---|---|
| **Caddy Reverse Proxy** | `80`, `443` | `80`, `443` | `0.0.0.0` (Public) | Only public HTTP/HTTPS entry point. |
| **Coturn STUN/TURN** | `3478`, `5349`, `49152-49172` | `3478`, `5349`, `49152-49172` | `0.0.0.0` (Public) | Authenticated STUN and TURN relays only. |
| **FastAPI Backend** | `8000` | `18000` | `127.0.0.1` | **Loopback only**; external access through Caddy. |
| **PostgreSQL Database** | `5432` | `15432` | `127.0.0.1` | **Loopback only**; password required; no public exposure. |
| **Mosquitto MQTT Broker** | `1883` | `11883` | `127.0.0.1` | **Loopback only**; ACL enforced; anonymous disabled. |
| **Frigate NVR Web & API** | `5000` | `15000` | `127.0.0.1` | **Loopback only**; client access proxied via FastAPI. |
| **go2rtc API** | `1984` | `11984` | `127.0.0.1` | **Loopback only**; direct client access blocked. |
| **MediaMTX RTSP** | `8554` | `18554` | `127.0.0.1` | **Loopback only**; raw RTSP streams internal to edge. |
| **Video Readiness Probe** | None | None | None | Hardened container (`read_only: true`, `cap_drop: [ALL]`, UID 65534). |

### 2.3 WebRTC Relay Hardening (Coturn)

| Control | Setting | Effect |
|---|---|---|
| Authentication Mechanism | `lt-cred-mech` | Requires HMAC-SHA1 message integrity for all TURN allocate requests. |
| Anti-SSRF Protection | `denied-peer-ip=10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8` | Prevents attackers from using Coturn to probe internal private networks or loopback services. |
| Administration Endpoint | `no-cli` | Disables telnet management port (5766). |
| Constrained Relays | `min-port=49152`, `max-port=49172` | Restricts dynamic media relay allocation to 21 UDP ports. |

### 2.4 Authentication, Authorization & Session Management

| Component | Control Details | Verification Result |
|---|---|---|
| **Dashboard Web UI** | Session cookie (`securepulse_dashboard`) with `HttpOnly`, `SameSite=strict`, and `Path=/api/v1/dashboard`. CSRF protection enforced via `X-Dashboard-Request: 1` and Origin validation. | **PASS** |
| **API Tokens** | Scoped JWT tokens (`JWT_SECRET`, algorithm HS256) checked on every request. Property access validated against `property_memberships`. | **PASS** |
| **Session Revocation** | `user.token_version` checked on each authenticated request; password change or logout increments version and invalidates all active sessions immediately. | **PASS** |
| **Mobile HLS Media Grants** | Short-lived (5-minute) signed JWT grants tied to resource hashes (`/reporter/cameras/{id}/live`). Whitelisted path enforcement prevents arbitrary file access. | **PASS** |
| **WebSockets** | Validates `securepulse_dashboard` cookie, origin match, and property authorization before accepting connection. Closes (`code=1008`) immediately on revocation. | **PASS** |

### 2.5 Credential & Secret Management

- **Camera Credentials**: RTSP credentials encrypted at rest using Fernet symmetric encryption (`CAMERA_CREDENTIAL_KEY`). Plaintext passwords never logged; stripped in `sanitize_rtsp_url()` and `_redact_credentials()`.
- **Database & Messaging**: Production passwords managed via environment variables; `.env` excluded from version control.
- **Certificate & Key Protection**: `*.pem`, `*.key`, `*.crt`, and `certs/` added to `.gitignore` to prevent committing private keys.

---

## 3. Legacy Container Audit & Remediation

During the audit, two legacy standalone containers from past prototypes were identified as exposing ports to `0.0.0.0`:
1. `securepulse-mqtt` (image `eclipse-mosquitto:2.0`, created 2026-11-03) bound to `0.0.0.0:1883`.
2. `frigate` (image `ghcr.io/.../frigate:stable`, created 2026-09-28) bound to `0.0.0.0:8554, 8971, 8556`.

**Action Taken**:
- Verified that active canonical project `securepulse-person1` has zero dependencies on these standalone containers (the active stack uses `securepulse-person1-mqtt-1` on port 11883 and `securepulse-person1-frigate-1` on port 15000/18556).
- Safely stopped both legacy containers using `docker stop securepulse-mqtt frigate`, immediately closing public port exposures `1883`, `8554`, `8971`, and `8556`.
- Data volumes remain preserved without destructive removal.

---

## 4. Residual Risks & Next Phase Recommendations

1. **Public Domain & Production TLS Certificate**:
   - Currently, Caddy issues local certificates using its internal CA for `localhost`.
   - Once a public DNS A record (e.g. `securepulse.example.com`) is pointed to the edge host and `SERVER_NAME` is set in `.env`, Caddy will automatically provision valid Let's Encrypt / ZeroSSL certificates.
2. **External Mobile Network Validation**:
   - WebRTC, HLS, snapshot, and WebSocket streaming contracts were thoroughly verified through the HTTPS reverse proxy and Coturn relay on the local network interface.
   - Physical 4G/5G mobile client validation remains a documented hardware dependency.
3. **TURN TLS (TURNS / Port 5349)**:
   - Plain STUN and TURN over UDP/TCP (Port 3478) are verified and operational.
   - For environments blocking UDP/TCP port 3478, mount valid TLS certificates to Coturn to activate TURNS over port 5349.
