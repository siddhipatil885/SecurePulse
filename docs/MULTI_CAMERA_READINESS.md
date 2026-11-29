# Multi-Camera Readiness Assessment

This document evaluates SecurePulse's readiness to support multiple physical cameras and outlines the work needed for production multi-camera deployments.

---

## Current State

### Tested Camera Sources

| Source | Type | Stream Path | Status |
|--------|------|-------------|--------|
| HP Wide Vision HD Camera | Physical webcam | `/webcam` | ✅ Verified |
| sample-publisher | Synthetic test pattern | `/live` | ✅ Verified |

### Architecture for Multi-Camera

The current architecture is designed for multi-camera support:

```
Camera 1 ──RTSP──→ MediaMTX /cam1 ──→ go2rtc ──→ Frigate (cam1)
Camera 2 ──RTSP──→ MediaMTX /cam2 ──→ go2rtc ──→ Frigate (cam2)
Camera N ──RTSP──→ MediaMTX /camN ──→ go2rtc ──→ Frigate (camN)
                                                       │
                                                       ├──MQTT──→ Backend ──→ per-camera events
                                                       └──WebRTC──→ Dashboard (per-camera feeds)
```

---

## Multi-Camera Support Features

### Per-Camera Configuration

| Feature | Status | Details |
|---------|--------|---------|
| Independent Frigate camera entries | ✅ Ready | Each camera gets its own section in `frigate.yml` |
| Independent go2rtc streams | ✅ Ready | Each camera gets a named stream |
| Per-camera detection settings | ✅ Ready | FPS, resolution, enabled/disabled per camera |
| Per-camera recording settings | ✅ Ready | Retention days, event retention, snapshot settings |
| Per-camera object filters | ✅ Ready | min_score, threshold, min/max area per camera |

### Camera Naming

The onboarding system generates unique Frigate camera identifiers:

```
prop{property_id}_{sanitized_name}
```

Examples:
- `prop1_front_entrance`
- `prop1_parking_lot`
- `prop2_lobby_cam`

Duplicate detection prevents name collisions. Names are validated against `^[a-z][a-z0-9_]{1,48}$`.

### Property Isolation

| Feature | Status |
|---------|--------|
| Cameras belong to exactly one property | ✅ |
| API enforces property-scoped access | ✅ |
| Dashboard shows only property cameras | ✅ |
| Mobile apps see only authorized properties | ✅ |

### Per-Camera Health Monitoring

| Metric | Tracked Per Camera | Source |
|--------|-------------------|--------|
| `connection_state` | ✅ | Frigate `/api/stats` |
| `camera_fps` | ✅ | Frigate `/api/stats` |
| `process_fps` | ✅ | Frigate `/api/stats` |
| `detection_fps` | ✅ | Frigate `/api/stats` |
| `detection_enabled` | ✅ | Frigate `/api/stats` |
| `reconnection_attempts` | ✅ | Backend runtime state |
| `decoding_errors` | ✅ | Backend runtime state |
| `last_successful_frame_at` | ✅ | Backend runtime state |
| `last_detection_at` | ✅ | PostgreSQL |

The health system uses a 5-second TTL cache on Frigate stats, so all cameras are fetched in one API call regardless of count.

### Camera Lifecycle

| Operation | Multi-Camera Safe | Notes |
|-----------|-------------------|-------|
| Add camera | ✅ | Atomic config write, no effect on existing cameras |
| Remove camera | ✅ | Removes only the target camera from config and DB |
| Reconnect camera | ✅ | Per-camera RTSP validation |
| Enable/disable camera | ✅ | Per-camera toggle |
| Health check | ✅ | Independent per-camera health projection |

---

## Scaling Considerations

### Resource Requirements Per Camera

| Resource | Estimate | Notes |
|----------|----------|-------|
| Frigate shared memory | ~64 MB per camera | Configured via `shm_size` |
| CPU (detection) | ~0.5-1 core per camera at 5fps | CPU detector; GPU recommended for >4 cameras |
| Disk (recording) | ~2-10 GB/day per camera | Depends on resolution, motion, retention |
| Disk (snapshots) | ~50-200 MB/day per camera | With bounding boxes, timestamps |
| Network bandwidth | ~2-5 Mbps per camera | H.264 1080p stream |
| PostgreSQL | Minimal per camera | Events are lightweight rows |

### Recommended Limits by Hardware

| Setup | Max Cameras | Detector |
|-------|-------------|----------|
| Laptop/Desktop (4 cores, 8GB) | 2-4 | CPU |
| Server (8 cores, 16GB) | 4-8 | CPU |
| Server + Coral TPU | 8-16 | Coral USB |
| Server + GPU | 16+ | GPU (TensorRT) |

### Frigate Detector Scaling

Currently using CPU detection (3 threads). For more cameras:

```yaml
# Single Coral USB accelerator
detectors:
  coral:
    type: edgetpu
    device: usb

# Multiple detectors
detectors:
  cpu1:
    type: cpu
    num_threads: 2
  coral:
    type: edgetpu
    device: usb
```

---

## Camera Removal Safety

The delete operation is designed to be safe in a multi-camera environment:

1. **Frigate config:** Only the target camera is removed from `cameras:` and `go2rtc.streams:`
2. **Backup:** A timestamped backup is created before any change
3. **Rollback:** If Frigate reload fails, the previous config (with all cameras) is restored
4. **Database cleanup:** Related alerts, tracks, and event receipts are cleaned before the camera row is deleted
5. **No cascade damage:** Other cameras are unaffected by the removal

---

## What Has NOT Been Tested

| Item | Reason | Required For |
|------|--------|-------------|
| 3+ concurrent physical cameras | No hardware available | Production readiness |
| ONVIF camera discovery | No ONVIF camera | Auto-discovery feature |
| Coral/GPU detector | No hardware available | Scaling beyond 4 cameras |
| Cross-property camera isolation under load | Requires multi-property test data | Multi-tenant deployments |
| Concurrent camera add/remove | Requires >2 cameras | Race condition verification |
| Long-duration stability (>24h) | Requires extended test | Production reliability |
| Disk space management under multi-camera recording | Requires sustained recording | Storage planning |

---

## Recommended Next Steps

### Before First Multi-Camera Deployment

1. **Acquire 1-2 IP cameras** (ONVIF-compatible recommended)
2. **Test ONVIF discovery** with real cameras
3. **Test simultaneous streaming** from 3+ sources
4. **Monitor CPU and memory** under multi-camera load
5. **Verify disk usage** with multi-camera recording over 24h

### For Production Scale

1. **Deploy Coral TPU or GPU** for detection acceleration
2. **Increase `shm_size`** proportionally (64MB × camera count)
3. **Configure per-camera recording profiles** (reduce FPS/resolution for less critical cameras)
4. **Set up disk space monitoring** and alerting
5. **Implement camera group management** in the dashboard
6. **Add batch operations** (enable/disable multiple cameras)
7. **Configure recording retention policies** per camera or property

### Infrastructure Changes for Scale

| Change | When Needed |
|--------|-------------|
| GPU/TPU detector | >4 cameras |
| Dedicated PostgreSQL instance | >10 cameras with high event volume |
| Object storage (S3) for recordings | >1 TB recording storage |
| Load balancer for backend | >100 concurrent dashboard users |
| MQTT cluster | >50 cameras with high event rates |

---

## Summary

SecurePulse's camera infrastructure is **architecturally ready** for multi-camera deployments:

- ✅ Per-camera configuration, detection, and health monitoring
- ✅ Safe camera add/remove operations with rollback
- ✅ Property-scoped access control
- ✅ Unique camera naming with collision prevention
- ✅ Independent per-camera health projection

**Blockers for production multi-camera sign-off:**
- Physical multi-camera hardware testing not yet performed
- ONVIF discovery not tested with real cameras
- Long-duration stability not verified
- Detection hardware scaling (Coral/GPU) not tested
