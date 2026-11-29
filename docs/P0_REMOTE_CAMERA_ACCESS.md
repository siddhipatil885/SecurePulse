# SecurePulse P0 Secure Remote Camera Access

**Date:** 2026-11-29  
**Architecture:** Edge Hub (Shop LAN) &rarr; Encrypted Tunnel / Reverse Proxy &rarr; Authenticated FastAPI Media Gateway &rarr; Remote Web &amp; Mobile Clients.

---

## 1. Security Model & Traffic Boundaries

1. **Internal-Only Edge Services (Never Exposed to Public Internet):**
   - PostgreSQL (`127.0.0.1:15432`), Mosquitto MQTT (`127.0.0.1:11883`), MediaMTX RTSP (`127.0.0.1:18554`), and Frigate NVR (`127.0.0.1:15000`, `11984`, `18556`) remain bound to loopback or internal Docker networks.
   - Cameras stay isolated on the shop's private LAN; clients never receive RTSP URLs with credentials or direct Frigate credentials.

2. **Authenticated Media Pathways:**
   - **Dashboard WebSockets & WebRTC (`/api/v1/dashboard/properties/{property_id}/stream`, `.../webrtc`):**
     - Requires `HttpOnly`, `SameSite=strict` session cookie (`secure=true` in production), `X-Dashboard-Request: 1`, and CORS origin validation.
     - WebSocket validates property membership and session validity on connect, every heartbeat, and every message, closing (`1008`) immediately on revocation.
   - **WebRTC ICE / TURN Configuration (`/api/v1/dashboard/properties/{property_id}/cameras/webrtc-config`, `/api/v1/frigate/webrtc-config`):**
     - Exposes `WEBRTC_ICE_SERVERS` (with optional `WEBRTC_TURN_USERNAME` / `WEBRTC_TURN_CREDENTIAL`) strictly to authenticated, property-authorized principals.
     - `CameraFeed.tsx` loads configured ICE servers dynamically rather than hardcoding empty loopback-only candidates.
   - **Mobile Native HLS Proxy (`/api/v1/reporter/cameras/{id}/live/access` &amp; `/live`):**
     - Issues short-lived (5-minute, clamped to parent JWT expiry) resource-hashed HLS grants signed with `JWT_SECRET`, validated against `user.active` and `user.token_version` so logout or password change immediately invalidates playback grants.

3. **Recommended Remote Deployment Topologies:**
   - **HTTPS / WSS Reverse Proxy:** Terminate TLS 1.2/1.3 at Nginx/Caddy or Cloudflare Tunnel in front of FastAPI (`PORT=18000` / `8000`) with `APP_ENV=production`, `AUTH_ENABLED=true`, strict `CORS_ORIGINS=https://dashboard.your-domain`, and `WEBRTC_ICE_SERVERS=stun:...,turns:...` (coturn) for NAT traversal.
   - **Edge-to-Cloud Event Delivery:** If backend runs in cloud while Frigate runs at the shop edge, connect via WireGuard VPN or mTLS MQTT bridge (`TLS 8883`) — never plain unencrypted port 1883 over the internet.

---

## 2. Firewall & Environment Checklist

| Item | Requirement |
|---|---|
| Public Ports Open | **443/tcp** (HTTPS/WSS reverse proxy) and **3478/5349** (TURN server, if remote WebRTC across symmetric NAT is required). |
| Blocked From Public Internet | `5432/15432` (Postgres), `1883/11883` (MQTT), `8554/18554` (RTSP), `5000/15000` (Frigate UI/API), `1984/11984` (go2rtc). |
| New Environment Variables | `CAMERA_CREDENTIAL_KEY`, `CAMERA_DISCOVERY_ALLOWED_CIDRS`, `FRIGATE_CONFIG_PATH`, `FRIGATE_AUTO_RELOAD`, `WEBRTC_ICE_SERVERS`, `WEBRTC_TURN_USERNAME`, `WEBRTC_TURN_CREDENTIAL`. |

---

## 3. Verification Status

- **Automated:** Cross-property access rejection (`403`), unauthenticated rejection (`401`), `webrtc-config` auth & response sanitization, HLS `token_version` revocation, and dashboard cookie security verified in `pytest`.
- **External Mobile 4G/5G Live Stream Test:** **BLOCKED** pending public HTTPS tunnel / cloud deployment and live Docker stack.
