# SecurePulse Remote Access Deployment Guide

**Date:** 2026-11-30  
**Phase:** P0 Remote Camera Access & Infrastructure Security  
**Branch:** `1225-edi-securepulse`

---

## 1. Overview

SecurePulse exposes its operator dashboard, authenticated APIs, real-time WebSockets, and media streams over encrypted HTTPS and WSS via a dedicated reverse proxy (Caddy v2.8) and a secure WebRTC relay server (Coturn 4.6.2).

### Architecture

```
Internet / Remote Clients (Web / Mobile)
               │
               ├──[ TCP 443 / HTTPS & WSS ]──→ Caddy Reverse Proxy
               │                                   │
               │                                   ├──→ /api/*, /health/*  ──→ FastAPI Backend (Port 8000)
               │                                   └──→ / (Static SPA)     ──→ Operator Dashboard (/srv/dashboard)
               │
               └──[ UDP/TCP 3478, UDP 49152-49172 ]──→ Coturn STUN/TURN Server
                                                           │
                                                           └── NAT Traversal Relay ──→ Frigate go2rtc WebRTC (Port 8555)
```

Internal edge components (PostgreSQL, Mosquitto MQTT, MediaMTX RTSP, and Frigate NVR Admin) remain strictly isolated on loopback (`127.0.0.1`) and internal Docker bridge networks.

---

## 2. Prerequisites

1. **Docker & Docker Compose**: Docker Engine 24+ with Compose v2.
2. **Public Domain Name**: Configured DNS A/AAAA record pointing to the host's public IP (e.g., `securepulse.yourdomain.com`).
3. **Firewall / Port Forwarding**:
   - `80/tcp` (HTTP redirect to HTTPS)
   - `443/tcp` (HTTPS / WSS)
   - `3478/tcp` & `3478/udp` (STUN / TURN signaling)
   - `5349/tcp` & `5349/udp` (TURNS TLS signaling)
   - `49152-49172/udp` (TURN relay media ports)

---

## 3. Deployment Configuration

### 3.1 Environment File (`backend/deployment/.env`)

Configure the following variables in `backend/deployment/.env`:

```ini
# Canonical Database & Messaging Credentials
POSTGRES_USER=securepulse
POSTGRES_PASSWORD=your_strong_postgres_password_here
POSTGRES_DB=securepulse
POSTGRES_PORT=15432
POSTGRES_BIND_ADDRESS=127.0.0.1

MQTT_PORT=11883
MQTT_BACKEND_PASSWORD=your_strong_mqtt_backend_password
MQTT_FRIGATE_PASSWORD=your_strong_mqtt_frigate_password

# Loopback-Only Backend Binding
BACKEND_PORT=18000
BACKEND_BIND_ADDRESS=127.0.0.1

# Application Security
APP_ENV=production
AUTH_ENABLED=true
JWT_SECRET=your_32_plus_character_secure_jwt_secret
CORS_ORIGINS=https://localhost,https://127.0.0.1,https://securepulse.yourdomain.com

# Reverse Proxy (Caddy)
SERVER_NAME=securepulse.yourdomain.com
HTTP_PORT=80
HTTPS_PORT=443

# WebRTC & TURN Relay Configuration
WEBRTC_ICE_SERVERS=stun:securepulse.yourdomain.com:3478,turn:securepulse.yourdomain.com:3478?transport=udp,turn:securepulse.yourdomain.com:3478?transport=tcp
WEBRTC_TURN_USERNAME=securepulse
WEBRTC_TURN_CREDENTIAL=<generate-strong-alphanumeric-turn-secret>
TURN_REALM=securepulse.local
```

### 3.2 Caddy Reverse Proxy (`backend/deployment/caddy/Caddyfile`)

Caddy handles automatic certificate issuance (via Let's Encrypt / ZeroSSL) for public domains, or uses its internal TLS CA when `SERVER_NAME=localhost`.

Key routing directives:
- `/api/*` &rarr; `http://backend:8000` (FastAPI backend with streaming & WebSocket support)
- `/health/*` &rarr; `http://backend:8000` (Health and readiness probes)
- `/` &rarr; Static file server mounting pre-built React SPA (`/srv/dashboard`) with `try_files {path} /index.html` fallback.
- Security response headers: HSTS, `nosniff`, `DENY` frame embedding, and `Server` banner stripping.

---

## 4. Starting the Service Stack

From the deployment directory:

```bash
cd backend/deployment

# Validate configuration
docker compose config --quiet

# Launch the full production stack
docker compose up -d

# Verify container health
docker compose ps
```

Expected output:
- `securepulse-person1-caddy-1` &mdash; Up (Ports 80, 443)
- `securepulse-person1-coturn-1` &mdash; Up (Ports 3478, 5349, 49152-49172)
- `securepulse-person1-backend-1` &mdash; Up (healthy) (Bound to 127.0.0.1:18000)
- `securepulse-person1-postgres-1` &mdash; Up (healthy) (Bound to 127.0.0.1:15432)
- `securepulse-person1-mqtt-1` &mdash; Up (healthy) (Bound to 127.0.0.1:11883)
- `securepulse-person1-frigate-1` &mdash; Up (healthy) (Bound to 127.0.0.1:15000, 11984, 18556)
- `securepulse-person1-mediamtx-1` &mdash; Up (Bound to 127.0.0.1:18554)

---

## 5. Verification Commands

### 5.1 HTTPS & Certificate Verification
```bash
# Check HTTPS health probe
curl -k https://localhost/health/ready

# Check security headers
curl -k -I https://localhost/
```

### 5.2 STUN & TURN Resolution
```bash
# Run python probe against STUN
python -c "
import socket, struct, os
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.settimeout(2.0)
sock.sendto(struct.pack('!HHI12s', 0x0001, 0, 0x2112A442, os.urandom(12)), ('127.0.0.1', 3478))
data, addr = sock.recvfrom(1024)
print('STUN Binding Response Received, Type:', hex(struct.unpack('!H', data[:2])[0]))
"
```

### 5.3 WebRTC Negotiation & Streaming
```bash
# Obtain ICE server list as authenticated user
curl -k -H "Authorization: Bearer <TOKEN>" https://localhost/api/v1/frigate/webrtc-config
```

---

## 6. Troubleshooting

| Issue | Root Cause | Solution |
|---|---|---|
| Caddy fails to obtain ACME certificate | Port 80 not reachable from the public internet for HTTP-01 challenge | Ensure port 80 is forwarded and DNS points to the public IP. |
| WebRTC connects locally but fails on mobile network | ICE reflexive/relay candidates unavailable or blocked by firewall | Verify Coturn is running; check that UDP ports 3478 and 49152-49172 are open on the firewall. |
| `403 Forbidden` on WebSocket `/stream` | Origin or CSRF header mismatch | Verify `Origin` header matches `CORS_ORIGINS` and `X-Dashboard-Request: 1` is sent. |
| Camera snapshots return `502 Bad Gateway` | Frigate container unreachable from backend | Verify `securepulse-person1-frigate-1` is healthy on the Docker bridge network. |
