# SecurePulse P0 Video Playback and AI Overlays Report

**Date:** 2026-11-29  
**Subsystems:** Operator Web Dashboard (`backend/dashboard/`), Shopkeeper Mobile App (`mobile/reporter-app/`), Marshal Mobile App (`mobile/marshal-app/`)

---

## 1. Architecture & Code Verification

| Capability | Implementation | Verification Status |
|---|---|---|
| **Dashboard WebRTC Playback** | `CameraFeed.tsx` + `frigate.py` (`proxy_webrtc`) + `fetchWebRtcIceServers()` | **PASS (Build/Lint/Config)**; live SDP playback requires running go2rtc/Frigate containers. |
| **Aspect Ratio & Resized Bounding Boxes** | `DetectionOverlay.tsx` + `overlayGeometry.ts` (`cover` & `contain` transforms) | **PASS (Automated):** `tests/overlayGeometry.test.mjs` (3/3 passed). |
| **Stale Track Clearing & Active Counts** | `Dashboard.tsx` clears `tracksByCamera` on WS close; `PersonTracker` expires lost tracks | **PASS (Automated):** `tests/test_person_tracker.py`. |
| **Event Snapshots & Video Clips** | `evidence.py` + `OperatorWorkspace.tsx` (`POST /evidence/{id}/access` signed 60s grant) | **PASS (Automated):** `tests/test_completion_regressions.py`. |
| **Unavailable/Expired Media Handling** | `onError` clears broken URL and prompts fresh grant request | **PASS (Automated & Code Verified)**. |
| **Shopkeeper App Live HLS & Playback** | `reporter_live.py` (5-min JWT grant, playlist rewriting) | **PASS (Automated):** `reporter-app` Vitest + Jest + HTTP integration tests passed. |
| **Marshal App Incident Evidence** | `EvidencePhoto.tsx` (assignment-bound signed access; revoked on cancel/expiry) | **PASS (Automated):** `tests/test_marshal_evidence.py`, `marshal-app` `tsc --noEmit`. |

---

## 2. Physical & Browser Acceptance Pending Live Stack

1. Open `http://127.0.0.1:5173` with Docker running and verify both `Laptop Camera` and `Front Door` transition from `CONNECTING` to `LIVE` and play smoothly.
2. Step in front of `laptop_camera` and confirm green `person` boxes align with movement in `cover` and `contain` modes and clear within `TRACKING_LOST_TRACK_TIMEOUT_SECONDS` (10s) after leaving frame.
3. Verify recorded event clip playback in the Incident details panel (`EvidencePreview`).
4. Verify live HLS playback on physical Android/iOS devices running `mobile/reporter-app` and assignment snapshot viewing on `mobile/marshal-app`.
