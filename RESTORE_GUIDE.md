# SecurePulse — Restoration Guide

Use this guide to restore and run the complete SecurePulse system from the GitHub archive after a fresh clone.

---

## 1. Required Software & Versions
- **Git**
- **Docker Desktop** (with Docker Compose v2+)
- **Node.js** `v20+` (verified on `v24.19.0`) & `npm`
- **Python** `3.12+` (verified on `3.13.15`)
- **FFmpeg** (on Windows `PATH`, e.g. `winget install Gyan.FFmpeg`) — required for local webcam RTSP publishing
- **Expo Go** (on mobile devices, same Wi-Fi LAN for Reporter & Marshal apps)

---

## 2. Clone the Repository
```powershell
git clone -b Final-One https://github.com/siddhipatil885/SecurePulse.git
cd SecurePulse
```

---

## 3. Configure Environment Files & Secrets

### Backend (`backend/deployment/.env`)
1. Copy the template:
   ```powershell
   Copy-Item backend/deployment/.env.example backend/deployment/.env
   ```
2. Set unique local values in `backend/deployment/.env` (never commit `.env`):
   - `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
   - `MQTT_FRIGATE_PASSWORD`, `MQTT_BACKEND_PASSWORD`
   - `JWT_SECRET` (32+ chars)
   - `USE_LOCAL_SECURITY_ENGINE=true`
   - `SECURITY_ENGINE_SUPPORTS_TRACKING=true`
   - `TRACKING_LOST_TRACK_TIMEOUT_SECONDS=4`
   - `TRACKING_MINIMUM_DETECTION_CONFIDENCE=0.45`
   - `BACKEND_BIND_ADDRESS=0.0.0.0` (if mobile phones on LAN will connect)
3. Generate the Mosquitto password file matching `MQTT_FRIGATE_PASSWORD` and `MQTT_BACKEND_PASSWORD`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File backend/scripts/setup_mqtt_auth.ps1
   ```

### Mobile Apps (`mobile/reporter-app/.env` and `mobile/marshal-app/.env`)
Find your laptop's Wi-Fi IPv4 address (`ipconfig`) and create:
- `mobile/reporter-app/.env`:
  ```env
  EXPO_PUBLIC_SERVER_URL=http://<YOUR_LAN_IP>:18000
  EXPO_PUBLIC_EXPO_PROJECT_ID=
  ```
- `mobile/marshal-app/.env`:
  ```env
  EXPO_PUBLIC_SERVER_URL=http://<YOUR_LAN_IP>:18000
  ```

---

## 4. Required Ports
| Service | Host Port | Notes |
| :--- | :--- | :--- |
| Backend API | `18000` | Health: `http://127.0.0.1:18000/health` |
| Dashboard (Vite dev) | `5173` | UI: `http://localhost:5173/` |
| Frigate Web UI / API | `15000` | UI: `http://127.0.0.1:15000` |
| go2rtc / WebRTC | `11984`, `18556` | Live stream restreaming |
| MediaMTX RTSP | `18554` | Webcam RTSP ingest (`rtsp://127.0.0.1:18554/webcam`) |
| Mosquitto MQTT | `11883` | Internal/host MQTT broker |
| PostgreSQL | `15432` | Database |
| Reporter / Marshal Expo | `8081` / `8082` | Mobile Metro Bundlers |

---

## 5. Model Weights & Restoration
### Person Detection (Default Live Pipeline)
- Handled automatically by **Frigate `0.13.2`** (`ghcr.io/blakeblackshear/frigate:0.13.2`) using its built-in COCO CPU detector configured in `backend/frigate/config/frigate.yml`. No external download is required.

### Experimental YOLOv7 Pistol/Knife ONNX Model (`OnnxWeaponDetector`)
- **Inference code:** `backend/app/integrations/weapon_detector.py` (`WEAPON_DETECTION_ENABLED`, `WEAPON_MODEL_PATH`).
- **Source & Architecture:** YOLOv7 trained on the reduced UGR OD-WeaponDetection pistol+knife dataset (`best.pt` / exported `best.onnx`, classes: `0=pistol`, `1=knife`).
- **To restore:**
  1. Place the preserved `best.onnx` checkpoint (or re-export from `best.pt`) at a path mounted into the `backend` container (e.g. `/models/best.onnx`).
  2. Install `onnxruntime>=1.15.1` in `backend/requirements.txt` if enabling live/on-demand ONNX scans.
  3. Set `WEAPON_DETECTION_ENABLED=true` and `WEAPON_MODEL_PATH=/models/best.onnx` in `backend/deployment/.env`.

---

## 6. Database Initialization & User Provisioning
Database migrations (`Alembic`) run automatically when `backend` starts, or manually with:
```powershell
docker exec securepulse-person1-backend-1 alembic upgrade head
```
To provision test accounts for Property `3`:
```powershell
docker exec securepulse-person1-backend-1 python -c "import asyncio, types; from app.provision_reporter import provision; asyncio.run(provision(types.SimpleNamespace(email='owner-e2e@securepulse.local', name='E2E Owner', role='owner', property_id=3, property_name=None, camera_id=[], service_area=None, max_active_assignments=1), 'SecurePulse-E2E-Test-123'))"
```
(Replace `role='reporter'` or `role='marshal'` for Reporter/Marshal accounts.)

---

## 7. Build, Start & Verify the System
1. **Start Docker infrastructure:**
   ```powershell
   docker compose -f backend/deployment/docker-compose.yml up -d --build
   ```
2. **Start laptop webcam RTSP stream:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File backend/scripts/start_webcam_publisher.ps1
   ```
3. **Install & start Dashboard:**
   ```powershell
   npm --prefix backend/dashboard install
   npm --prefix backend/dashboard run dev
   ```
4. **Install & start Mobile Apps (optional):**
   ```powershell
   npm --prefix mobile/reporter-app install
   cd mobile/reporter-app; npx expo start --port 8081 --host lan

   npm --prefix mobile/marshal-app install
   cd mobile/marshal-app; npx expo start --port 8082 --host lan
   ```
5. **Verify Health:**
   - Backend: `curl.exe -s http://127.0.0.1:18000/health` → `{"status":"ok"}`
   - Frigate: `curl.exe -s http://127.0.0.1:15000/api/stats`
   - Dashboard: `http://localhost:5173/`

---

## 8. Troubleshooting
- **Frigate shows `0.0 fps`:** Ensure `start_webcam_publisher.ps1` is running and `DeviceName` matches your Windows camera.
- **Dashboard `CAMERA DISABLED`:** Click **Turn camera on** on the camera card, or set `enabled = true` in the `cameras` table.
- **Expo Go cannot connect:** Confirm your phone and PC are on the same Wi-Fi, `EXPO_PUBLIC_SERVER_URL` matches `ipconfig`, and Windows Firewall allows ports `8081`, `8082`, and `18000`.
