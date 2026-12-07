# SecurePulse — Archival & Storage Cleanup Report

**Date:** 2026-12-07  
**Repository:** https://github.com/siddhipatil885/SecurePulse.git  
**Archived Branch:** `Final-One`  

---

## 1. GitHub Backup & Verification
- **Committed & pushed:** All backend, dashboard, mobile (`marshal-app`, `reporter-app`), Frigate config templates, Alembic migrations, Docker Compose/Dockerfiles, `RESTORE_GUIDE.md`, and hardened `.gitignore`.
- **Excluded from Git (verified via `git ls-files` and fresh clone):** `.env` files, Mosquitto `passwordfile`, `node_modules/`, `.venv/`, `frigate/media/` recordings & clips, YOLO datasets, and `.pt`/`.onnx` model weights.
- **Fresh-clone verification (`C:\temp\securepulse-restore-test`):**
  - Confirmed `RESTORE_GUIDE.md`, `docker-compose.yml`, `.env.example`, `weapon_detector.py`, and `frigate.yml` are present.
  - Confirmed `.env` and `frigate/media/recordings` are absent.
  - Verified `npm --prefix backend/dashboard ci && npm --prefix backend/dashboard run build` succeeded (`dist/assets/index-BNFspwgk.js`, built in `884ms`).

---

## 2. Files & Folders Deleted (33.39 GB Recovered)
| Path | Approximate Size | Status |
| :--- | :--- | :--- |
| `C:\SecurePulse\backend\frigate\media\recordings` | `24,307.67 MB` | Deleted |
| `C:\SecurePulse\backend\frigate\media\clips` | `1,296.94 MB` | Deleted |
| `C:\SecurePulse-weapon-gpu-handoff\.weapon-training\gpu-trial` | `3,317.51 MB` | Deleted |
| `C:\SecurePulse-weapon-gpu-handoff\dataset-audit` | `1,076.22 MB` | Deleted |
| `C:\SecurePulse-weapon-gpu-handoff\.weapon-training\reduced-pistol-knife` (datasets + `epoch_*.pt`, `init.pt`, `last.pt`, `best.torchscript.*`) | `~2,954 MB` | Deleted |
| `C:\SecurePulse\backend\dashboard\node_modules` | `~124 MB` | Deleted |
| `C:\SecurePulse\mobile\marshal-app\node_modules` | `~329 MB` | Deleted |
| `C:\SecurePulse\mobile\reporter-app\node_modules` | `~539 MB` | Deleted |
| **Total Disk Space Recovered (measured on `C:`)** | **`33.39 GB`** | **Completed** |

---

## 3. Retained Locally
- **Source & Secrets:** `C:\SecurePulse\backend\deployment\.env`, `C:\SecurePulse\mobile\*\*.env`, Mosquitto `passwordfile`.
- **Deployed/Trained Weapon Model Weights (`C:\SecurePulse-weapon-gpu-handoff\.weapon-training\reduced-pistol-knife\runs\securepulse-pistol-knife\weights\`):**
  - `best.onnx` (`139.30 MB`)
  - `best.pt` (`71.32 MB`)
  - `prototype-pistol-knife.onnx` (`139.32 MB`)

---

## 4. Pending Manual / Confirmation Actions
- **Docker Cleanup (Docker Desktop was not running during cleanup):**
  Once Docker Desktop is started, inspect and prune unused SecurePulse images/build cache (and optionally inspect/remove `securepulse-person1_*` volumes only after confirming you no longer need local Postgres history):
  ```powershell
  docker system df
  docker image prune -a
  docker builder prune -a
  # Inspect volumes before removing any persistent database data:
  docker volume ls
  ```
- **Model Weights:** `best.onnx` (`139.30 MB`) and `best.pt` (`71.32 MB`) were preserved locally because they are not hosted on a public URL. Back them up to a private GitHub Release or cloud drive if you plan to wipe `C:\SecurePulse-weapon-gpu-handoff`.
