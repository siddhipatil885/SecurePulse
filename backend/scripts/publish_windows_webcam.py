"""List DirectShow cameras or publish one to local SecurePulse MediaMTX."""

import argparse
import shutil
import subprocess
import sys


def publish_command(ffmpeg: str, device: str, port: int) -> list[str]:
    return [
        ffmpeg, "-hide_banner", "-nostdin", "-f", "dshow", "-i", f"video={device}",
        "-an", "-vf",
        "fps=10,scale=1280:720:force_original_aspect_ratio=decrease,"
        "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
        "-pix_fmt", "yuv420p", "-g", "20", "-f", "rtsp", "-rtsp_transport", "tcp",
        f"rtsp://127.0.0.1:{port}/webcam",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="List Windows video and audio device names")
    action.add_argument("--device", help="Exact video device name from --list")
    parser.add_argument("--port", type=int, default=18554, help="Host RTSP port from deployment settings")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if sys.platform != "win32":
        parser.error("run this on the Windows computer with the webcam attached")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.error("install a Windows FFmpeg build with DirectShow and libx264 and add it to PATH")
    try:
        if args.list:
            listing = subprocess.run(
                [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                capture_output=True, text=True, errors="replace", timeout=15,
            )
            # FFmpeg lists devices on stderr and may exit nonzero after enumeration.
            print(listing.stderr, end="", file=sys.stderr)
            return 0 if "(video)" in listing.stderr or "DirectShow video devices" in listing.stderr else 1
        return subprocess.run(publish_command(ffmpeg, args.device, args.port)).returncode
    except KeyboardInterrupt:
        return 130
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"FFmpeg could not run: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
