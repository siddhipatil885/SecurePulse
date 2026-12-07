param(
    [string]$DeviceName = "HP Wide Vision HD Camera",
    [string]$RtspUrl = "rtsp://127.0.0.1:18554/webcam",
    [string]$VideoSize = "1280x720",
    [int]$InputFps = 30,
    [int]$OutputFps = 15
)

$ErrorActionPreference = "Stop"

$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) {
    throw "ffmpeg was not found on PATH. Install FFmpeg on Windows before starting the webcam publisher."
}

Write-Host "Starting SecurePulse webcam publisher..."
Write-Host "  Device : $DeviceName ($VideoSize @ $InputFps fps MJPEG)"
Write-Host "  Target : $RtspUrl (H.264 Baseline @ $OutputFps fps)"
Write-Host "Press Ctrl+C to stop."

& $ffmpeg.Source `
    -hide_banner `
    -loglevel warning `
    -f dshow `
    -vcodec mjpeg `
    -video_size $VideoSize `
    -framerate $InputFps `
    -i "video=$DeviceName" `
    -c:v libx264 `
    -preset ultrafast `
    -tune zerolatency `
    -pix_fmt yuv420p `
    -profile:v baseline `
    -r $OutputFps `
    -g ($OutputFps * 2) `
    -an `
    -f rtsp `
    -rtsp_transport tcp `
    $RtspUrl
