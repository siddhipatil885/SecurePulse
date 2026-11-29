# SecurePulse P0 Infrastructure Security Report

**Date:** 2026-11-29

---

## 1. Security Controls Matrix

| Control Area | Verification Result | Details |
|---|---|---|
| **MQTT Authentication & ACLs** | **PASS (Config Verified)** | `mosquitto.conf` enforces `allow_anonymous false` with password file + `mosquitto.acl` (`frigate` writes `frigate/#` only; `securepulse` reads `frigate/events`, `frigate/available`, `$SYS/broker/uptime` only). |
| **Internal-Only Bindings** | **PASS (Config Verified)** | `docker-compose.yml` binds Postgres, MQTT, MediaMTX, and Frigate to `127.0.0.1` by default (`BACKEND_BIND_ADDRESS` also defaults to `127.0.0.1`). |
| **Hardcoded Credentials Check** | **PASS (Verified)** | No production passwords, JWT secrets, or RTSP passwords committed in tracked files (`backend/.env` is gitignored; placeholders in `.env.example`). |
| **Camera Credential Encryption** | **PASS (Automated)** | Credentials encrypted with Fernet via `CAMERA_CREDENTIAL_KEY`, redacted in `RedactingFormatter` (`app/core/logging.py`), and stripped from `stream_reference` & API responses. Fails closed (`503`) in production without key. |
| **ONVIF Discovery SSRF/Scan Limits** | **PASS (Automated)** | `validate_discovery_cidr()` strictly permits allowlisted private IPv4 subnets up to `/24` and rejects public, loopback, and link-local ranges. |
| **Property-Level Authorization** | **PASS (Automated)** | `dashboard.py`, `cameras.py`, `frigate.py`, `evidence.py`, and `reporter_live.py` enforce `property_ids` scoping and restrict onboarding mutations to `owner`/`dispatcher` (`write` scope). |
| **CORS & Cookie Security** | **PASS (Automated)** | `Settings` rejects wildcard `*` CORS in production; dashboard cookies use `HttpOnly`, `SameSite=strict`, `X-Dashboard-Request: 1`, and `Origin` verification. |
| **Database TLS & Access** | **PASS (Automated)** | `test_database.py` verifies `sslmode` preservation for remote PostgreSQL/Neon connections and rejects invalid/non-Postgres URLs. |
| **Media Storage & Retention** | **PASS (Config & Automated)** | Path traversal rejected in `evidence.py` (`404`); `frigate.yml` configures bounded retention (3 days motion, 7 days active-object events, 14 days snapshots). |
| **HTTPS / WSS Transport** | **PARTIAL** | Enforced at application cookie/endpoint validation (`APP_ENV=production`); requires external TLS proxy/tunnel termination in production deployment. |
| **MQTT TLS Transport** | **PENDING INFRA** | Docker Compose uses plaintext MQTT inside private Docker network; mTLS listener on port `8883` required before connecting remote edge hosts over untrusted networks. |
