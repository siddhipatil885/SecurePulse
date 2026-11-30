# Camera Onboarding Guide

This guide explains how to add, validate, and manage cameras in SecurePulse.

---

## Overview

SecurePulse supports two camera onboarding methods:

1. **ONVIF Discovery** — Automatic detection of IP cameras on the local network
2. **Manual RTSP** — Direct entry of an RTSP stream URL

Both methods validate the camera stream before registration and configure Frigate NVR for AI detection.

---

## Prerequisites

- SecurePulse stack running (see [CAMERA_INFRASTRUCTURE_DEPLOYMENT.md](CAMERA_INFRASTRUCTURE_DEPLOYMENT.md))
- Backend API accessible at `http://127.0.0.1:18000`
- Dashboard accessible at `http://127.0.0.1:5173` (dev) or via reverse proxy
- Camera on the same network or reachable via RTSP

---

## Method 1: ONVIF Discovery

### From the Dashboard

1. Open the dashboard and navigate to a property's camera section.
2. Click **"+ Add Camera"** to open the Camera Onboarding Wizard.
3. Select **"Discover cameras on network"**.
4. Enter the network CIDR (e.g., `192.168.1.0/24`) and optional timeout.
5. The system scans for ONVIF-compatible cameras and lists discovered devices.
6. Select a camera and provide its RTSP credentials if prompted.
7. The system validates the stream (connectivity, authentication, codec, preview frame).
8. Assign a name, select the property, and confirm registration.

### Via API

```bash
# Discover ONVIF cameras
curl -X POST http://127.0.0.1:18000/api/cameras/discover \
  -H "Content-Type: application/json" \
  -d '{"network_cidr": "192.168.1.0/24", "timeout_seconds": 5}'
```

---

## Method 2: Manual RTSP Entry

### From the Dashboard

1. Click **"+ Add Camera"** in the Camera Onboarding Wizard.
2. Select **"Enter RTSP URL manually"**.
3. Enter the RTSP URL (e.g., `rtsp://192.168.1.100:554/stream1`).
4. Enter RTSP username and password if required.
5. Click **"Validate"** to test the stream.
6. Review the validation result: codec, resolution, FPS, preview frame.
7. Assign a name and location, then confirm registration.

### Via API

```bash
# Step 1: Validate the stream
curl -X POST http://127.0.0.1:18000/api/cameras/validate \
  -H "Content-Type: application/json" \
  -d '{
    "rtsp_url": "rtsp://192.168.1.100:554/stream1",
    "username": "admin",
    "password": "camera_password",
    "capture_preview": true
  }'

# Step 2: Register the camera
curl -X POST http://127.0.0.1:18000/api/cameras/register \
  -H "Content-Type: application/json" \
  -d '{
    "property_id": 1,
    "name": "Front Entrance",
    "rtsp_url": "rtsp://192.168.1.100:554/stream1",
    "username": "admin",
    "password": "camera_password",
    "location": "Main entrance",
    "enabled": true,
    "apply_frigate_config": true,
    "detect_width": 1280,
    "detect_height": 720,
    "detect_fps": 5
  }'
```

---

## What Happens During Registration

1. **URL sanitization** — Embedded credentials are stripped; the clean URL is stored.
2. **Credential encryption** — Username and password are encrypted (AES-GCM via Fernet) before database storage.
3. **Frigate camera name** — A safe identifier is generated (e.g., `prop1_front_entrance`), or you can specify one.
4. **Frigate config update** — If `apply_frigate_config` is true:
   - The camera is added to `frigate.yml` under `cameras:` and `go2rtc.streams:`.
   - A timestamped backup of the previous config is created.
   - Frigate is restarted to load the new camera.
   - If the reload fails, the previous config is automatically restored.
5. **Database record** — The camera row is created in PostgreSQL with property association.

---

## Stream Validation Details

The validation process checks:

| Check | Description |
|-------|-------------|
| **Reachability** | TCP connection to the RTSP host and port |
| **Authentication** | RTSP DESCRIBE with Basic or Digest auth |
| **Video SDP** | Verifies the stream contains a video track |
| **Codec** | Extracts codec name (e.g., H.264) via ffprobe |
| **Resolution** | Extracts width × height from stream metadata |
| **FPS** | Extracts average frame rate |
| **Frame capture** | Decodes one JPEG frame via ffmpeg (requires ffmpeg in the container) |

### Validation Response Codes

| Code | Meaning |
|------|---------|
| (none) | Validation successful |
| `CAMERA_UNREACHABLE` | Could not connect to RTSP host |
| `CAMERA_AUTH_REQUIRED` | Camera requires credentials (401) |
| `INVALID_CAMERA_CREDENTIALS` | Credentials rejected by camera |
| `CAMERA_AUTH_UNSUPPORTED` | Unsupported authentication method |
| `STREAM_UNAVAILABLE` | RTSP returned non-200 status |
| `NO_VIDEO_STREAM` | SDP has no video track |
| `FFMPEG_UNAVAILABLE` | ffmpeg not installed in container |
| `PREVIEW_CAPTURE_FAILED` | ffmpeg could not decode a frame |
| `PREVIEW_CAPTURE_TIMEOUT` | Frame capture timed out |

---

## Managing Cameras

### Reconnect a Camera

If a camera goes offline, trigger a reconnection check:

```bash
curl -X POST http://127.0.0.1:18000/api/cameras/{camera_id}/reconnect
```

This re-validates the RTSP stream and refreshes the health state.

### Delete a Camera

Remove a camera from both the database and Frigate:

```bash
curl -X DELETE http://127.0.0.1:18000/api/cameras/{camera_id}
```

This:
1. Removes the camera from `frigate.yml` (with backup).
2. Cleans up related database records (alerts, tracks, event receipts).
3. Deletes the camera row.
4. Clears runtime health state.

If the Frigate config update fails, the previous config is restored and the database deletion is rolled back.

### Property-Scoped Operations

Dashboard users access cameras through their property:

```bash
# Reconnect via property
POST /api/dashboard/properties/{property_id}/cameras/{camera_id}/reconnect

# Delete via property
DELETE /api/dashboard/properties/{property_id}/cameras/{camera_id}
```

---

## Camera Health Monitoring

Each camera's live health is projected from Frigate stats:

| Field | Description |
|-------|-------------|
| `connection_state` | `online`, `offline`, `reconnecting`, `degraded`, `detection_disabled`, `disabled`, `unknown` |
| `stream_available` | Whether frames are flowing |
| `camera_fps` | Current camera frame rate |
| `process_fps` | Current processing frame rate |
| `detection_fps` | Current detection frame rate |
| `detection_enabled` | Whether Frigate detection is active |
| `reconnection_attempts` | Count of reconnection attempts |
| `decoding_errors` | Count of decoding error transitions |
| `last_successful_frame_at` | Timestamp of last good frame |
| `last_detection_at` | Timestamp of last detection event |

Health data is refreshed every 5 seconds from Frigate's `/api/stats` endpoint.

---

## Troubleshooting

| Issue | Resolution |
|-------|-----------|
| Discovery finds no cameras | Verify cameras and backend are on the same subnet; check ONVIF is enabled on cameras |
| Validation shows `CAMERA_UNREACHABLE` | Verify IP address and port; check firewall rules |
| Validation shows `FFMPEG_UNAVAILABLE` | Rebuild the backend container — FFmpeg should be installed via `apt-get` in the Dockerfile |
| Camera registered but no detections | Verify `enabled: true` in Frigate config; check detection FPS > 0 |
| Camera shows "reconnecting" | Stream may have dropped; check RTSP source; try reconnect API |

---

## Security Notes

- RTSP credentials are **never** stored in plaintext; they are encrypted with the application's Fernet key.
- RTSP credentials are **never** returned in API responses or logged.
- Diagnostic messages redact any embedded credentials from RTSP URLs.
- Frigate config backups may contain authenticated RTSP URLs; protect the host filesystem.
