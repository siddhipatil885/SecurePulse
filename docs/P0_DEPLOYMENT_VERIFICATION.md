# SecurePulse P0 Deployment Verification

**Verification Date:** 2026-11-29  
**Compose Definition:** `backend/deployment/docker-compose.yml`  
**Target Project:** `securepulse-person1` (also `securepulse` default)

---

## 1. Execution Summary

| Check | Status | Observed Result / Command |
|---|---|---|
| **Docker Daemon Availability** | **BLOCKED** | `docker info --format "{{.ServerVersion}}"` failed: `open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.` Docker Desktop daemon was not running on the host during this session. |
| **Compose Config Rendering** | **PASS (Automated)** | Tested via `backend/tests/test_deployment_config.py` using `docker compose --project-name securepulse-config-check --env-file NUL -f backend/deployment/docker-compose.yml config --format json`. Verifies `postgres`, `mqtt`, `mediamtx`, `video-readiness`, `frigate`, `backend`, named volumes, and env interpolation without starting containers. |
| **Container Runtime Health & Restarts** | **BLOCKED (Daemon Offline)** | Live container inspection (`postgres`, `mqtt`, `mediamtx`, `frigate`, `backend`, `video-readiness`) could not run because Docker Desktop is stopped. |

---

## 2. Verified Configuration Architecture

1. **Network & Port Exposure:**
   - `postgres`: `127.0.0.1:15432:5432` (loopback only by default).
   - `mqtt`: `127.0.0.1:11883:1883` (`allow_anonymous false`, password file + ACLs).
   - `mediamtx`: `127.0.0.1:18554:8554` (loopback RTSP).
   - `frigate`: `127.0.0.1:15000:5000`, `127.0.0.1:11984:1984`, `127.0.0.1:18556:8555` TCP/UDP.
   - `backend`: `${BACKEND_BIND_ADDRESS:-127.0.0.1}:${BACKEND_PORT:-18000}:8000`.
2. **Restart Policies & Healthchecks:**
   - All core services declare `restart: unless-stopped`.
   - `postgres` (`pg_isready`), `mqtt` (`mosquitto_sub` uptime probe), `video-readiness` (`probe_rtsp.py --check-state`), and `backend` (`http://localhost:8000/health/ready`) have explicit health checks.
3. **Persistent Volumes Preserved:**
   - No volumes were deleted and no database resets were performed (`postgres_data`, `frigate_config`, `mosquitto_data`, `mosquitto_log`, `reporter_evidence`, `marshal_identities`).

---

## 3. Manual Host Verification Steps (Once Docker Desktop Is Started)

Run from `C:\SecurePulse` **without `-v` (never remove volumes)**:

```powershell
# 1. Start stack safely preserving volumes
docker compose --project-name securepulse-person1 --env-file backend/deployment/.env -f backend/deployment/docker-compose.yml up -d

# 2. Apply Alembic migrations through 0024_camera_onboarding
docker compose --project-name securepulse-person1 --env-file backend/deployment/.env -f backend/deployment/docker-compose.yml exec backend alembic upgrade head

# 3. Verify container health and dependencies
docker compose --project-name securepulse-person1 ps
curl.exe -s http://127.0.0.1:18000/health/ready
curl.exe -s http://127.0.0.1:18000/health/edge
```
