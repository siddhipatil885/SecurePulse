# SecurePulse P0 Physical Camera Input Verification

**Date:** 2026-11-29  
**Host Hardware Detected:** `HP Wide Vision HD Camera` (USB DirectShow device verified via `ffmpeg -hide_banner -list_devices true -f dshow -i dummy`).  
**External IP / ONVIF Cameras Attached:** None during this session.

---

## 1. Front Door Black-Frame Investigation & Fixes Applied

### Root Causes Identified in Repository Configuration
1. **Unfed or External Publisher Black Frames on `/live`:**
   - `backend/deployment/.env` sets `FRIGATE_RTSP_URL=rtsp://mediamtx:8554/live`, which `frigate.yml` pulls under `go2rtc.streams.front_door`.
   - Prior diagnostic records (`docs/END_TO_END_TEST_REPORT.md`) confirmed `/live` decoded 640x480 H.264 frames that triggered FFmpeg `blackdetect`, while `/webcam` (`laptop_camera`) produced healthy non-black frames.
   - Because `sample-publisher` is opt-in (`profiles: ["test-pattern"]`), whenever `/live` is left unstarted or fed by an uninitialized/covered capture source, black frames or unavailable SDPs occur.
2. **Detect Resolution Mismatch in `backend/frigate/config/frigate.yml`:**
   - `sample-publisher` generates `1280x720` (`testsrc2=size=1280x720:rate=10`), whereas `cameras.front_door.detect` was pinned to `640x480`.
3. **Clip Recording Disabled (`record.enabled: false`):**
   - Both `front_door` and `laptop_camera` had `record.enabled: false` (and `laptop_camera` lacked `- record` under `ffmpeg.inputs[0].roles`), preventing recorded event clips from being saved.

### Changes Implemented
- **`backend/frigate/config/frigate.yml`:**
  - Updated `front_door.detect` from `640x480` to `1280x720` (`fps: 5`) to match `sample-publisher` and the global `detect` dimensions.
  - Enabled bounded recording (`record.enabled: true`, `retain: days: 3, mode: motion`, `events.retain.default: 7, mode: active_objects`) on both `front_door` and `laptop_camera`, and added `- record` role to `laptop_camera`.
- **`backend/scripts/probe_rtsp.py`:**
  - Extended SDP probing to parse video codec (`a=rtpmap`) and framesize (`a=framesize`) alongside `m=video` presence.
- **`backend/app/services/camera_validation.py`:**
  - Added RTSP TCP `DESCRIBE` + Basic/Digest auth + `ffprobe`/`ffmpeg` single-frame JPEG capture validation for onboarded cameras.

---

## 2. Camera Input Verification Matrix

| Camera | Input Path | Config / Automated Check | Physical / Live Stream Check |
|---|---|---|---|
| **Front Door (`front_door`)** | `rtsp://mediamtx:8554/live` | **PASS** (`frigate.yml` syntax & 1280x720 + recording validated) | **BLOCKED** (Docker Desktop stopped; requires `--profile test-pattern` or physical Front Door RTSP camera feed) |
| **Laptop Camera (`laptop_camera`)** | `rtsp://mediamtx:8554/webcam` | **PASS** (Device present via DirectShow; `frigate.yml` 1280x720 + recording validated) | **BLOCKED** (Docker Desktop stopped; requires MediaMTX container + host FFmpeg dshow publisher running) |

---

## 3. Host Verification Commands (When Docker Desktop Is Running)

```powershell
# Start Laptop Camera DirectShow stream into MediaMTX
ffmpeg -hide_banner -f dshow -video_size 1280x720 -framerate 30 -vcodec mjpeg -i video="HP Wide Vision HD Camera" -an -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:18554/webcam

# Start test-pattern publisher (for Front Door /live verification without physical IP camera)
docker compose --project-name securepulse-person1 --env-file backend/deployment/.env -f backend/deployment/docker-compose.yml --profile test-pattern up -d sample-publisher

# Run automated non-black-frame decode probe across both paths
python backend/scripts/edge_operations.py source-check --paths live,webcam
```
