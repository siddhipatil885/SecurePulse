# Video Streaming Troubleshooting

Troubleshooting guide for SecurePulse camera video streaming issues.

---

## Quick Diagnostic Commands

```bash
# Check all services
docker compose ps

# Backend health
curl http://127.0.0.1:18000/health/ready

# Edge health (cameras, MQTT, Frigate)
curl http://127.0.0.1:18000/health/edge

# Frigate camera stats
curl http://127.0.0.1:15000/api/stats | python -m json.tool

# RTSP stream probe
docker exec securepulse-video-readiness-1 \
  python /opt/probe_rtsp.py --host mediamtx --paths live,webcam
```

---

## Common Issues

### 1. Black Frames / No Preview (`frame_captured: false`)

**Symptom:** Camera validation returns `frame_captured: false` or streams show black video.

**Root Cause:** FFmpeg is not installed in the backend container.

**Fix:** Ensure the Dockerfile includes FFmpeg:

```dockerfile
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
```

Then rebuild:
```bash
docker compose build backend
docker compose up -d backend
```

**Verify:**
```bash
docker exec securepulse-backend-1 which ffmpeg
docker exec securepulse-backend-1 which ffprobe
```

---

### 2. RTSP Stream Not Reachable

**Symptom:** Validation returns `CAMERA_UNREACHABLE`.

**Checks:**
1. Verify the camera is powered on and connected to the network.
2. Test TCP connectivity:
   ```bash
   docker exec securepulse-backend-1 \
     python -c "import socket; s=socket.create_connection(('mediamtx', 8554), 3); print('OK'); s.close()"
   ```
3. For external cameras, verify the IP and port from within the Docker network.
4. Check firewall rules on the camera.

---

### 3. RTSP Authentication Failed

**Symptom:** Validation returns `INVALID_CAMERA_CREDENTIALS` or `CAMERA_AUTH_REQUIRED`.

**Checks:**
1. Verify the camera's RTSP username and password.
2. Some cameras use different credentials for RTSP vs. their web interface.
3. Check if the camera supports Basic or Digest authentication (both are supported).
4. Embedded credentials in the URL (e.g., `rtsp://user:pass@host/path`) are automatically extracted.

---

### 4. WebRTC Playback Fails

**Symptom:** Dashboard shows "Connecting..." but video never appears.

**Checks:**

1. **go2rtc streams configured:**
   ```bash
   curl http://127.0.0.1:11984/api/streams
   ```
   Verify your camera appears in the stream list.

2. **ICE candidates:**
   In `frigate.yml`, under `go2rtc.webrtc.candidates`, verify the IP/port matches your host:
   ```yaml
   go2rtc:
     webrtc:
       candidates:
         - "127.0.0.1:18556"    # For local access
         - "YOUR_LAN_IP:18556"  # For LAN access
   ```

3. **Port accessibility:**
   WebRTC requires both TCP and UDP on the WebRTC port (default 18556). Verify both are open:
   ```bash
   # Check port binding
   netstat -an | findstr 18556
   ```

4. **Firewall/NAT:**
   If accessing from another machine, `127.0.0.1` candidates won't work. Add the host's LAN IP or configure a TURN server.

5. **Browser compatibility:**
   WebRTC requires a modern browser. Test in Chrome first.

---

### 5. HLS Playback Fails (Mobile)

**Symptom:** Mobile app shows no video or playlist errors.

**Checks:**

1. **go2rtc HLS endpoint:**
   ```bash
   curl -I http://127.0.0.1:11984/api/stream.m3u8?src=laptop_camera
   ```
   Should return `200 OK` with `Content-Type: application/vnd.apple.mpegurl`.

2. **Segment generation:**
   HLS requires time for initial segment generation. Wait 5-10 seconds after first request.

3. **Authentication:**
   Mobile endpoints require valid JWT tokens. Check token expiry and refresh.

4. **CORS:**
   Verify `CORS_ORIGINS` includes the mobile app's origin.

---

### 6. Frigate Shows Camera Offline

**Symptom:** Frigate dashboard shows camera as offline or `camera_fps: 0`.

**Checks:**

1. **RTSP source running:**
   ```bash
   # For webcam
   # Verify FFmpeg DirectShow publisher is running

   # For test pattern
   docker logs securepulse-sample-publisher-1 --tail 20
   ```

2. **MediaMTX receiving the stream:**
   ```bash
   docker logs securepulse-mediamtx-1 --tail 20 | grep -i "ready\|error"
   ```

3. **Frigate RTSP input path:**
   In `frigate.yml`, camera inputs use `rtsp://127.0.0.1:8554/<path>` (go2rtc internal address). Verify the path matches the go2rtc stream name.

4. **go2rtc stream active:**
   ```bash
   curl http://127.0.0.1:11984/api/streams
   ```

5. **Shared memory:**
   Frigate requires sufficient shared memory (`shm_size: 256mb` in Compose). If detection causes crashes, increase this value.

---

### 7. No Detection Events

**Symptom:** Camera online but no person detection events.

**Checks:**

1. **Detection enabled:**
   In `frigate.yml`, verify `detect.enabled: true` for the camera.

2. **Object filters:**
   Check `min_score` and `threshold` in `objects.filters.person`. Lower values increase sensitivity:
   ```yaml
   objects:
     filters:
       person:
         min_score: 0.45
         threshold: 0.5
   ```

3. **Detection FPS:**
   ```bash
   curl http://127.0.0.1:15000/api/stats | python -c "
   import sys,json
   s=json.load(sys.stdin)
   for c,v in s.get('cameras',{}).items():
       print(f'{c}: detect_fps={v.get(\"detection_fps\",0)}')"
   ```

4. **MQTT delivery:**
   ```bash
   docker exec securepulse-mqtt-1 mosquitto_sub \
     -u securepulse -P <password> -t 'frigate/events' -C 1 -W 30
   ```

---

### 8. Stream Reconnection Issues

**Symptom:** Camera shows "reconnecting" state indefinitely.

**Checks:**

1. Verify the RTSP source is still publishing.
2. Check MediaMTX logs for disconnection errors.
3. Use the reconnect API:
   ```bash
   curl -X POST http://127.0.0.1:18000/api/cameras/{id}/reconnect
   ```
4. If the source has changed IP, update the camera's RTSP URL and re-register.

---

### 9. Dashboard Video Component Not Loading

**Symptom:** Dashboard renders but video area is blank.

**Checks:**

1. **Browser console:** Open DevTools (F12) and check for JavaScript errors.
2. **API connectivity:** Verify the dashboard can reach the backend:
   ```bash
   curl http://127.0.0.1:18000/api/properties
   ```
3. **CORS:** Verify `CORS_ORIGINS` includes the dashboard URL.
4. **WebSocket:** WebRTC signaling uses WebSocket. Check if `ws://` connections succeed.

---

## Log Locations

| Component | How to Access |
|-----------|---------------|
| Backend | `docker logs securepulse-backend-1 --tail 100` |
| Frigate | `docker logs securepulse-frigate-1 --tail 100` |
| MediaMTX | `docker logs securepulse-mediamtx-1 --tail 100` |
| MQTT | `docker logs securepulse-mqtt-1 --tail 100` |
| Sample Publisher | `docker logs securepulse-sample-publisher-1 --tail 100` |
| Video Readiness | `docker logs securepulse-video-readiness-1 --tail 100` |

---

## Performance Tuning

| Parameter | Default | Recommendation |
|-----------|---------|----------------|
| `detect.fps` | 5 | 5 for CPU detection; increase for GPU |
| `detect.width/height` | 1280×720 | Match camera resolution; lower for CPU savings |
| `shm_size` | 256mb | Increase for many cameras (64mb per camera) |
| `num_threads` (detector) | 3 | Match available CPU cores |
| `min_score` | 0.45 | Lower for sensitivity; higher for fewer false positives |
| `record.retain.days` | 3 | Increase for longer retention; monitor disk space |
