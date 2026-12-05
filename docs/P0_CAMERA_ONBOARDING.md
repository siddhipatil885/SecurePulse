# SecurePulse P0 Camera Onboarding Wizard

**Date:** 2026-11-29  
**Components Implemented:** Database migration `0024_camera_onboarding`, Discovery/Validation/Credential/Frigate-Config services, FastAPI endpoints (`/api/v1/cameras/...` & `/api/v1/dashboard/properties/{property_id}/cameras/...`), and Dashboard UI (`CameraOnboardingWizard.tsx`).

---

## 1. Architecture & Workflow

1. **Authorized Local ONVIF Discovery (`backend/app/services/camera_discovery.py`):**
   - `validate_discovery_cidr()` restricts scans to RFC1918 private IPv4 subnets matching `CAMERA_DISCOVERY_ALLOWED_CIDRS` (`192.168.0.0/16,10.0.0.0/8,172.16.0.0/12` by default) and caps scans at `/24` (254 hosts).
   - Rejects public IPs, loopback (`127.0.0.0/8`), link-local (`169.254.0.0/16`), and non-allowlisted ranges (`403`/`422`).
   - Sends WS-Discovery UDP probes (`239.255.255.250:3702`) and fetches ONVIF `GetDeviceInformation` + `GetProfiles` when supported; gracefully supports Manual RTSP fallback when ONVIF is absent.

2. **Credential Security (`backend/app/services/camera_credentials.py`):**
   - Encrypts camera usernames and passwords at rest using Fernet (`CAMERA_CREDENTIAL_KEY`; fails closed with `503` in `APP_ENV=production` if unconfigured).
   - `sanitize_rtsp_url()` strips embedded credentials from `stream_reference` stored in DB and from all logs/responses.
   - `CameraResponse` exposes only `has_credentials: bool` — never passwords or `encrypted_credentials`.

3. **Stream Connectivity & Frame Validation (`backend/app/services/camera_validation.py`):**
   - Connects over TCP and executes RTSP `DESCRIBE` with Basic and Digest challenge handling.
   - Rejects bad credentials explicitly with `INVALID_CAMERA_CREDENTIALS` without echoing passwords.
   - Extracts video codec/resolution from SDP `a=rtpmap` / `a=framesize` and captures a live JPEG preview frame via `ffprobe`/`ffmpeg` when available.

4. **Controlled Atomic Frigate Configuration Update (`backend/app/services/frigate_config_manager.py`):**
   - Validates `frigate_camera_name` (`^[a-z][a-z0-9_]{1,48}$`) and prevents duplicate camera names (`409`).
   - Creates a timestamped backup (`frigate.yml.bak.<timestamp>`), inserts the new camera into `go2rtc.streams` and `cameras`, validates the re-parsed YAML schema, and writes atomically via `os.replace`.
   - When `FRIGATE_AUTO_RELOAD=true`, triggers `POST /api/restart`, verifies the camera in `/api/config`, and automatically rolls back to the backup on reload failure or DB commit error.

5. **Dashboard UI (`backend/dashboard/src/components/CameraOnboardingWizard.tsx`):**
   - Available to `owner` and `dispatcher` roles (`+ Add camera` / `Add your first camera`), blocked for `reporter` (`403` enforced server-side).
   - Guides non-technical shopkeepers through Discovery / Manual RTSP &rarr; Credentials &amp; Live Validation Preview &rarr; Name/Zone &amp; Activation.

---

## 2. Verification Results

- **Automated Backend Suite (`tests/test_camera_onboarding.py`):** `10 passed` covering CIDR allowlist enforcement, ONVIF XML parsing, Fernet encryption & production fail-closed check, RTSP credential rejection & SDP parsing, Frigate config rollback on reload failure, property/role authorization, and secret non-leakage.
- **Dashboard Lint & Build:** `oxlint` (`0` errors) and `vite build` passed.
- **Physical ONVIF Camera Acceptance:** Pending physical ONVIF IP camera hardware on the LAN (`BLOCKED` in this environment).
