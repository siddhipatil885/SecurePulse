# SecurePulse Coturn WebRTC STUN/TURN Configuration

**Date:** 2026-11-30  
**Phase:** P0 Remote Camera Access & Infrastructure Security  
**Branch:** `1225-edi-securepulse`

---

## 1. Role in SecurePulse WebRTC Pipeline

In WebRTC peer-to-peer streaming, direct UDP connectivity frequently fails when either the camera hub or the remote viewing device sits behind symmetric NAT, enterprise firewalls, or carrier-grade NAT (CGNAT) on mobile 4G/5G networks.

Coturn fulfills two roles in SecurePulse:
1. **STUN (Session Traversal Utilities for NAT)**: Discovers the client and server's public reflexive IP addresses and UDP ports.
2. **TURN (Traversal Using Relays around NAT)**: Relays encrypted video packet streams when direct peer-to-peer traversal is impossible.

---

## 2. Coturn Container Configuration

Coturn is deployed via Docker Compose using the official `coturn/coturn:4.6.2-alpine` image with configuration mounted at `/etc/coturn/turnserver.conf`.

### 2.1 Configuration Directives (`backend/deployment/coturn/turnserver.conf`)

```conf
# Network Listeners
listening-port=3478
tls-listening-port=5349
listening-ip=0.0.0.0

# Relay Port Range
min-port=49152
max-port=49172

# Security & Authentication Mechanism
fingerprint
lt-cred-mech
realm=securepulse.local
# User credentials injected at runtime via deployment environment parameters

# Administrative Hardening
no-cli
no-loopback-peers
no-multicast-peers

# Anti-SSRF Protection: Block Relaying to Internal Private Subnets
denied-peer-ip=10.0.0.0-10.255.255.255
denied-peer-ip=172.16.0.0-172.31.255.255
denied-peer-ip=192.168.0.0-192.168.255.255
denied-peer-ip=127.0.0.0-127.255.255.255

# Logging
verbose
log-file=stdout
```

---

## 3. Security Controls & SSRF Mitigation

| Security Control | Implementation | Purpose |
|---|---|---|
| **Long-Term Credential Mechanism** | `lt-cred-mech` | Requires HMAC-SHA1 message integrity for all TURN allocate requests. Rejects unauthenticated traffic. |
| **No CLI / Telnet Admin** | `no-cli` | Disables telnet-based administrative interface on port 5766, preventing unauthorized administration. |
| **Anti-SSRF IP Blocks** | `denied-peer-ip=...` | Blocks relay allocation targets to internal RFC1918 subnets (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) and loopback (`127.0.0.0/8`). Prevents attackers from using the TURN server as a proxy to probe internal infrastructure. |
| **No Loopback / Multicast Peers** | `no-loopback-peers`, `no-multicast-peers` | Prevents loopback amplification attacks and local broadcast spoofing. |
| **Constrained Relay Range** | `min-port=49152`, `max-port=49172` | Restricts ephemeral UDP relay allocations to a dedicated 21-port window, minimizing firewall exposure. |

---

## 4. Integration with Frigate & go2rtc

Frigate's embedded go2rtc restreamer is configured to discover candidates through Coturn in `backend/frigate/config/frigate.yml`:

```yaml
go2rtc:
  webrtc:
    candidates:
      - "127.0.0.1:18556"
      - "stun:coturn:3478"
  streams:
    front_door: "{FRIGATE_RTSP_URL}"
    laptop_camera: "rtsp://mediamtx:8554/webcam"
```

Inside the Docker bridge network, `coturn:3478` resolves via Docker DNS, allowing go2rtc to register its server-reflexive candidates with Coturn.

---

## 5. Integration with Backend & Client ICE Delivery

FastAPI exposes the configured STUN/TURN endpoints to authorized dashboard and mobile clients through:
- `GET /api/v1/frigate/webrtc-config`
- `GET /api/v1/dashboard/properties/{property_id}/cameras/webrtc-config`

### Dynamic Configuration from Environment

```ini
WEBRTC_ICE_SERVERS=stun:127.0.0.1:3478,turn:127.0.0.1:3478?transport=udp,turn:127.0.0.1:3478?transport=tcp
WEBRTC_TURN_USERNAME=securepulse
WEBRTC_TURN_CREDENTIAL=<strong-random-turn-secret>
TURN_REALM=securepulse.local
```

When an authenticated principal queries `/webrtc-config`, the response returns:

```json
{
  "ice_servers": [
    {
      "urls": "stun:127.0.0.1:3478"
    },
    {
      "urls": "turn:127.0.0.1:3478?transport=udp",
      "username": "securepulse",
      "credential": "<turn-secret>"
    },
    {
      "urls": "turn:127.0.0.1:3478?transport=tcp",
      "username": "securepulse",
      "credential": "<turn-secret>"
    }
  ]
}
```

Unauthenticated requests receive `401 Unauthorized`.

---

## 6. Functional Verification

### 6.1 STUN Binding Verification
STUN Binding Request (RFC 5389):
- Sent: 20-byte Binding Request (`0x0001`) with transaction ID to UDP `127.0.0.1:3478`.
- Received: 88-byte Binding Success Response (`0x0101`) with matching magic cookie (`0x2112A442`).
- Result: **PASS**

### 6.2 TURN Authentication Challenge Verification
TURN Allocate Request (RFC 5766):
- Sent: Allocate Request (`0x0003`) with `REQUESTED-TRANSPORT: UDP`.
- Received: Allocate Error Response (`0x0113`) with 401 Unauthorized, returning `REALM="securepulse.local"` and nonce.
- Result: **PASS**

### 6.3 TURN Authenticated Allocation Verification
TURN Authenticated Allocate Request (RFC 5766):
- Sent: Allocate Request with `USERNAME="securepulse"`, `REALM="securepulse.local"`, nonce, and HMAC-SHA1 `MESSAGE-INTEGRITY`.
- Received: Allocate Success Response (`0x0103`) allocating dynamic relay port `49159` within the constrained range (`49152-49172`).
- Result: **PASS**
