# Camera Security Checklist

Security audit checklist for the SecurePulse camera infrastructure.

---

## Port Binding Audit

| Service | Default Bind | Status | Risk if Changed |
|---------|-------------|--------|-----------------|
| PostgreSQL | `127.0.0.1:15432` | ✅ Localhost-only | Direct database access from network |
| MQTT | `127.0.0.1:11883` | ✅ Localhost-only | Event injection, camera spoofing |
| MediaMTX RTSP | `127.0.0.1:18554` | ✅ Localhost-only | Unauthorized stream access |
| Frigate Web | `127.0.0.1:15000` | ✅ Localhost-only | Camera feed access, config changes |
| go2rtc API | `127.0.0.1:11984` | ✅ Localhost-only | Stream enumeration, WebRTC signaling |
| go2rtc WebRTC | `127.0.0.1:18556` | ✅ Localhost-only | Live video interception |
| Backend API | `127.0.0.1:18000` | ✅ Localhost-only | Full API access |

> **Critical:** All ports default to `127.0.0.1`. Changing bind addresses to `0.0.0.0` without a reverse proxy and firewall exposes services to the network.

### Verification

```bash
# Check all listening ports
netstat -an | findstr "LISTENING" | findstr "15432\|11883\|18554\|15000\|11984\|18556\|18000"
```

All should show `127.0.0.1:PORT`.

---

## MQTT Security

### Authentication

| Setting | Value | Status |
|---------|-------|--------|
| Anonymous access | `allow_anonymous false` | ✅ Disabled |
| Password file | `/mosquitto/config/passwordfile` | ✅ Configured |
| Backend user | `securepulse` | ✅ Dedicated user |
| Frigate user | `frigate` | ✅ Dedicated user |

### Access Control Lists (ACLs)

```
# Frigate: publish events only
user frigate
topic write frigate/#
topic read frigate/+/+/set

# Backend: read events only
user securepulse
topic read frigate/events
topic read frigate/available
topic read $SYS/broker/uptime
```

| Principle | Status |
|-----------|--------|
| Frigate cannot read arbitrary topics | ✅ |
| Backend cannot publish to Frigate topics | ✅ |
| Backend reads only event and availability topics | ✅ |
| No wildcard write access for backend | ✅ |
| System topics limited to uptime | ✅ |

### MQTT Recommendations

- [ ] Rotate MQTT passwords periodically
- [ ] Enable TLS for MQTT in production (`listener 8883` with certificates)
- [ ] Monitor for failed authentication attempts in Mosquitto logs

---

## Credential Management

### RTSP Camera Credentials

| Aspect | Implementation | Status |
|--------|---------------|--------|
| Storage | AES-GCM encrypted (Fernet) in PostgreSQL | ✅ |
| API responses | Never returned in plaintext | ✅ |
| Log output | Redacted by `_redact_credentials()` | ✅ |
| Diagnostic URLs | Stripped via `sanitize_rtsp_url()` | ✅ |
| Frigate config | Contains authenticated RTSP URLs | ⚠️ See below |

> **Warning:** `frigate.yml` and its `.bak.*` backups contain RTSP URLs with embedded credentials when cameras use authentication. Protect the host filesystem and limit access to the config directory.

### Application Secrets

| Secret | Storage | Status |
|--------|---------|--------|
| `POSTGRES_PASSWORD` | `.env` file | ⚠️ Protect file permissions |
| `MQTT_BACKEND_PASSWORD` | `.env` file | ⚠️ Protect file permissions |
| `MQTT_FRIGATE_PASSWORD` | `.env` file | ⚠️ Protect file permissions |
| `JWT_SECRET` | `.env` file | ⚠️ Protect file permissions |
| Camera encryption key | Derived from app settings | ✅ |

### Recommendations

- [ ] Set `.env` file permissions to `600` (owner read/write only)
- [ ] Never commit `.env` files to version control
- [ ] Use a secrets manager (HashiCorp Vault, AWS Secrets Manager) in production
- [ ] Rotate JWT secrets when staff changes

---

## Network Security

### Docker Network Isolation

| Aspect | Status |
|--------|--------|
| Services communicate via internal Docker network | ✅ |
| External access only through mapped ports | ✅ |
| No `network_mode: host` | ✅ |

### CORS Configuration

| Setting | Default | Notes |
|---------|---------|-------|
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | ✅ Restricted to dev URLs |

- [ ] Update CORS origins for production domains
- [ ] Never use `*` as CORS origin in production

---

## Container Security

### Video-Readiness Sidecar

| Hardening | Status |
|-----------|--------|
| `read_only: true` | ✅ |
| `user: "65534:65534"` (nobody) | ✅ |
| `cap_drop: [ALL]` | ✅ |
| `security_opt: ["no-new-privileges:true"]` | ✅ |
| tmpfs for `/tmp` | ✅ |

### Other Containers

- [ ] Add `read_only: true` where feasible (backend needs write for temp files)
- [ ] Add `cap_drop: [ALL]` and `security_opt: ["no-new-privileges:true"]` to backend, mqtt
- [ ] Set explicit non-root users for backend container
- [ ] Limit container memory and CPU where appropriate

---

## Reverse Proxy Requirements (Production)

For production deployment, place a reverse proxy (nginx, Caddy, Traefik) in front of the backend:

| Requirement | Purpose |
|-------------|---------|
| TLS termination (HTTPS) | Encrypt API and dashboard traffic |
| WSS for WebRTC signaling | Secure WebSocket connections |
| Rate limiting | Prevent brute-force attacks |
| Request size limits | Prevent upload abuse |
| HSTS headers | Force HTTPS |
| IP allowlisting | Restrict management access |

### TURN Server for Remote WebRTC

For remote camera viewing (outside the LAN):

- [ ] Deploy a TURN server (coturn)
- [ ] Configure ICE servers in go2rtc
- [ ] Use TLS on the TURN server
- [ ] Set TURN credentials and rotation

---

## Frigate Configuration Security

| Aspect | Status |
|--------|--------|
| Config file backed up before changes | ✅ |
| Atomic writes prevent corruption | ✅ |
| Automatic rollback on failure | ✅ |
| Config validation before write | ✅ |

### Recommendations

- [ ] Restrict filesystem permissions on `frigate/config/` directory
- [ ] Clean up old `.bak.*` files periodically (they may contain credentials)
- [ ] Monitor Frigate API access in logs

---

## Authentication & Authorization

| Feature | Status |
|---------|--------|
| Dashboard authentication | ✅ Configurable via `AUTH_ENABLED` |
| Property-scoped camera access | ✅ Cameras are property-isolated |
| JWT token authentication | ✅ For API and mobile |
| Dashboard registration control | ✅ Via `DASHBOARD_REGISTRATION_ENABLED` |

### Recommendations

- [ ] Enable `AUTH_ENABLED=true` in production
- [ ] Disable `DASHBOARD_REGISTRATION_ENABLED` after initial setup
- [ ] Implement token refresh and expiry
- [ ] Add rate limiting on login endpoints

---

## Checklist Summary

### Passing ✅

- [x] All ports localhost-bound by default
- [x] MQTT anonymous access disabled
- [x] MQTT ACLs enforce least-privilege
- [x] RTSP credentials encrypted at rest
- [x] Credentials redacted from logs and API responses
- [x] Frigate config backup/rollback on changes
- [x] Video-readiness container fully hardened
- [x] Property-scoped camera access

### Action Items ⚠️

- [ ] Deploy TLS reverse proxy
- [ ] Configure TURN server
- [ ] Harden remaining containers (cap_drop, read_only, non-root user)
- [ ] Protect `.env` file permissions
- [ ] Clean up Frigate config backups containing credentials
- [ ] Enable authentication in production
- [ ] Set up MQTT TLS
- [ ] Implement rate limiting
- [ ] Set up secrets rotation
