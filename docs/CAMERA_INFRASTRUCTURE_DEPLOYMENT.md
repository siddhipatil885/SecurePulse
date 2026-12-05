# Camera Infrastructure Deployment Guide

This document describes how to deploy, configure, and operate the SecurePulse camera infrastructure stack.

---

## Architecture Overview

```
Camera Sources                   Media Layer              AI / Events              Application
─────────────────               ───────────────          ────────────────          ─────────────
Physical IP Camera ──RTSP──┐
                            ├──→ MediaMTX ──RTSP──→ Frigate NVR ──MQTT──→ FastAPI Backend ──→ Dashboard
Laptop Webcam ──FFmpeg─────┘       ↑                   (person          (security engine,     (live video,
                                   │                    detection,       event processing,     overlays,
Sample Publisher ──FFmpeg──────────┘                    snapshots,       PostgreSQL)           onboarding)
(test pattern)                                          recording)
                                                                                           ──→ Mobile Apps
                                                                                              (HLS, alerts)
```

---

## Docker Compose Stack

The canonical Compose file is at:

```
backend/deployment/docker-compose.yml
```

### Services

| Service | Image | Purpose | Health Check |
|---------|-------|---------|--------------|
| `postgres` | `postgres:16-alpine` | Database for events, cameras, users | `pg_isready` |
| `mqtt` | `eclipse-mosquitto:2.0.21` | Event bus between Frigate and backend | `mosquitto_sub` on `$SYS` |
| `mediamtx` | `bluenviron/mediamtx:1.12.3` | RTSP relay/restreamer | — |
| `video-readiness` | `python:3.12-alpine` | SDP verification sidecar | Custom probe script |
| `sample-publisher` | `jrottenberg/ffmpeg:7.1` | Synthetic test-pattern source (profile: `test-pattern`) | — |
| `frigate` | `ghcr.io/blakeblackshear/frigate:0.13.2` | NVR with AI object detection | Built-in |
| `backend` | Built from `backend/Dockerfile` | FastAPI application server | HTTP `/health/ready` |

### Start the Stack

```bash
cd backend/deployment

# Production (without test pattern):
docker compose up -d

# Development (with test pattern):
docker compose --profile test-pattern up -d
```

### Stop the Stack

```bash
docker compose down          # Stop containers, preserve volumes
docker compose down -v       # Stop containers AND delete volumes (DATA LOSS)
```

---

## Environment Variables

Create `backend/deployment/.env` with required secrets:

```ini
# Required — no defaults
POSTGRES_PASSWORD=<strong-password>
MQTT_BACKEND_PASSWORD=<strong-password>
MQTT_FRIGATE_PASSWORD=<strong-password>

# Optional with defaults
POSTGRES_USER=securepulse
POSTGRES_DB=securepulse
POSTGRES_PORT=15432
POSTGRES_BIND_ADDRESS=127.0.0.1

MQTT_PORT=11883

RTSP_PORT=18554
RTSP_REQUIRED_PATHS=live,webcam

FRIGATE_PORT=15000
FRIGATE_BIND_ADDRESS=127.0.0.1
FRIGATE_WEBRTC_PORT=18556
FRIGATE_WEBRTC_BIND_ADDRESS=127.0.0.1
GO2RTC_PORT=11984
FRIGATE_RTSP_URL=rtsp://mediamtx:8554/live

BACKEND_PORT=18000
BACKEND_BIND_ADDRESS=127.0.0.1

AUTH_ENABLED=false
APP_ENV=development
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
LOG_LEVEL=INFO
TZ=UTC

# JWT / Auth
JWT_SECRET=<secret-key>
JWT_ALGORITHM=HS256
```

---

## Port Bindings

All ports bind to `127.0.0.1` by default for security:

| Service | Host Port | Container Port | Env Override |
|---------|-----------|----------------|--------------|
| PostgreSQL | 15432 | 5432 | `POSTGRES_PORT`, `POSTGRES_BIND_ADDRESS` |
| MQTT | 11883 | 1883 | `MQTT_PORT` |
| MediaMTX RTSP | 18554 | 8554 | `RTSP_PORT` |
| Frigate Web | 15000 | 5000 | `FRIGATE_PORT`, `FRIGATE_BIND_ADDRESS` |
| go2rtc API | 11984 | 1984 | `GO2RTC_PORT` |
| go2rtc WebRTC | 18556 | 8555 | `FRIGATE_WEBRTC_PORT`, `FRIGATE_WEBRTC_BIND_ADDRESS` |
| Backend API | 18000 | 8000 | `BACKEND_PORT`, `BACKEND_BIND_ADDRESS` |

> **Warning:** Do NOT bind ports to `0.0.0.0` without a firewall or reverse proxy.

---

## Volumes

| Volume | Purpose | Backup Priority |
|--------|---------|-----------------|
| `postgres_data` | Database files | **Critical** |
| `frigate_config` | Frigate runtime config | Medium |
| `mosquitto_data` | MQTT persistence | Low |
| `mosquitto_log` | MQTT logs | Low |
| `reporter_evidence` | Reporter-uploaded evidence files | High |
| `marshal_identities` | Marshal identity documents | High |
| `frigate/media` (bind mount) | Recordings, snapshots, clips | Medium |

### Backup PostgreSQL

```bash
docker exec securepulse-postgres-1 \
  pg_dump -U securepulse securepulse > backup_$(date +%Y%m%d).sql
```

---

## Camera Source Setup

### Physical Webcam (Windows)

Publish a webcam via FFmpeg to MediaMTX:

```bash
ffmpeg -hide_banner \
  -f dshow -video_size 1280x720 -framerate 30 -vcodec mjpeg \
  -i video="HP Wide Vision HD Camera" \
  -an -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p \
  -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:18554/webcam
```

### Synthetic Test Pattern

Enabled automatically when using the `test-pattern` Docker Compose profile. Publishes to `rtsp://mediamtx:8554/live`.

### Physical IP Camera

Add via the camera onboarding API or dashboard wizard. See [CAMERA_ONBOARDING_GUIDE.md](CAMERA_ONBOARDING_GUIDE.md).

---

## Frigate Configuration

Located at `backend/frigate/config/frigate.yml`. Key sections:

- **MQTT:** Connects to Mosquitto with dedicated credentials
- **go2rtc:** WebRTC streaming with ICE candidates
- **Detectors:** CPU-based detection (3 threads)
- **Cameras:** Per-camera RTSP input, detection, recording, and snapshot settings
- **Objects:** Tracks `person` with configurable confidence thresholds

The camera onboarding system manages this file programmatically with:
- Atomic YAML writes (write to `.tmp`, then `os.replace`)
- Timestamped backups before every change
- Automatic rollback on failure

---

## MediaMTX Configuration

Located at `backend/mediamtx/mediamtx.yml`:

```yaml
logLevel: info
logDestinations: [stdout]
rtsp: true
rtspAddress: :8554
paths:
  all_others:
    source: publisher
```

All RTSP paths are accepted from any publisher. Cameras publish to named paths (e.g., `/webcam`, `/live`), and Frigate consumes via go2rtc restreaming.

---

## Database Migrations

Migrations are managed by Alembic and run automatically on backend startup:

```bash
# Manual migration
docker exec securepulse-backend-1 alembic upgrade head

# Check current revision
docker exec securepulse-backend-1 alembic current
```

Key camera-related migrations:
- `0021_camera_registration` — Base camera table
- `0022_camera_onboarding_extended` — Onboarding fields
- `0023_camera_health_observations` — Health tracking
- `0024_camera_onboarding` — Additional onboarding columns

---

## Service Dependencies

```
postgres ────────────┐
                     ├──→ backend
mqtt (healthy) ──────┘
                     
mediamtx ──→ video-readiness
         └──→ frigate
         └──→ sample-publisher

mqtt (healthy) ──→ frigate
```

The backend waits for both PostgreSQL and MQTT to be healthy before starting. Frigate waits for MQTT. The video-readiness sidecar monitors MediaMTX streams.

---

## Verifying the Deployment

```bash
# All containers healthy
docker compose ps

# Backend health
curl http://127.0.0.1:18000/health/ready

# Edge health (cameras + MQTT + Frigate)
curl http://127.0.0.1:18000/health/edge

# Frigate stats
curl http://127.0.0.1:15000/api/stats

# RTSP stream probe
docker exec securepulse-video-readiness-1 \
  python /opt/probe_rtsp.py --host mediamtx --paths live,webcam
```

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Backend exits on startup | Check `DATABASE_URL` and `MQTT_*` env vars in `.env` |
| Frigate shows no cameras | Verify `frigate.yml` is mounted and valid |
| MediaMTX has no streams | Verify camera publishers are running |
| MQTT connection refused | Check password file and ACL configuration |
| Port conflict | Change port env vars (`POSTGRES_PORT`, `BACKEND_PORT`, etc.) |
| Volume permissions | Ensure Docker has access to bind-mount directories |
