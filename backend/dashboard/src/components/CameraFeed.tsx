import React, { useCallback, useEffect, useState } from "react";
import type { Camera } from "../types";
import type { PersonTrack } from "../types";
import { apiFetch } from "../api";
import DetectionOverlay from "./DetectionOverlay";
import "./CameraFeed.css";

interface CameraFeedProps {
  camera: Camera;
  isPrimary: boolean;
  tracks: PersonTrack[];
}

const CameraFeed: React.FC<CameraFeedProps> = ({
  camera,
  isPrimary,
  tracks,
}) => {
  const fitMode: "cover" | "contain" =
    import.meta.env.VITE_VIDEO_OBJECT_FIT === "contain" ? "contain" : "cover";
  const [time, setTime] = useState<Date>(new Date());
  const [videoElement, setVideoElement] = useState<HTMLVideoElement | null>(
    null,
  );
  const [streamState, setStreamState] = useState<
    "connecting" | "live" | "unavailable"
  >("connecting");
  const [retry, setRetry] = useState(0);
  const setVideoRef = useCallback((element: HTMLVideoElement | null) => {
    setVideoElement(element);
  }, []);

  useEffect(() => {
    const timer = setInterval(() => setTime(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    let disposed = false;
    let peer: RTCPeerConnection | null = null;
    const controller = new AbortController();
    let connectionTimeout: number | undefined;
    let finishGathering: (() => void) | undefined;
    const streamVideo = videoElement;

    const startStream = async () => {
      if (camera.status !== "enabled" || !streamVideo) return;
      setStreamState("connecting");
      try {
        const connection = new RTCPeerConnection();
        peer = connection;
        connectionTimeout = window.setTimeout(() => {
          controller.abort();
          connection.close();
          if (!disposed) setStreamState("unavailable");
        }, 20000);
        connection.addTransceiver("video", { direction: "recvonly" });
        connection.ontrack = (event) => {
          if (!disposed) {
            window.clearTimeout(connectionTimeout);
            streamVideo.srcObject =
              event.streams[0] ?? new MediaStream([event.track]);
            setStreamState("live");
          }
        };
        connection.onconnectionstatechange = () => {
          if (
            !disposed &&
            ["failed", "disconnected"].includes(connection.connectionState)
          ) {
            window.clearTimeout(connectionTimeout);
            connection.close();
            setStreamState("unavailable");
          }
        };

        const offer = await connection.createOffer();
        if (disposed) return;
        await connection.setLocalDescription(offer);
        if (connection.iceGatheringState !== "complete") {
          await new Promise<void>((resolve) => {
            const finish = () => {
              window.clearTimeout(timeout);
              connection.removeEventListener(
                "icegatheringstatechange",
                gatheringComplete,
              );
              finishGathering = undefined;
              resolve();
            };
            const gatheringComplete = () => {
              if (connection.iceGatheringState === "complete") {
                finish();
              }
            };
            const timeout = window.setTimeout(finish, 8000);
            finishGathering = finish;
            connection.addEventListener(
              "icegatheringstatechange",
              gatheringComplete,
            );
            gatheringComplete();
          });
        }
        if (disposed) return;
        const response = await apiFetch(
          `/frigate/cameras/${encodeURIComponent(camera.id)}/webrtc`,
          {
            method: "POST",
            headers: { "Content-Type": "application/sdp" },
            body: connection.localDescription?.sdp,
            signal: controller.signal,
          },
        );
        if (!response.ok)
          throw new Error(`RTC negotiation failed (${response.status})`);
        const sdp = await response.text();
        if (!disposed)
          await connection.setRemoteDescription({ type: "answer", sdp });
      } catch {
        window.clearTimeout(connectionTimeout);
        peer?.close();
        if (!disposed) setStreamState("unavailable");
      }
    };

    void startStream();
    return () => {
      disposed = true;
      controller.abort();
      window.clearTimeout(connectionTimeout);
      finishGathering?.();
      if (streamVideo) streamVideo.srcObject = null;
      peer?.close();
    };
  }, [camera.id, camera.status, videoElement, retry]);

  return (
    <div
      className={`camera-feed-container ${isPrimary ? "primary" : "secondary"} ${camera.status === "disabled" ? "offline" : ""}`}
    >
      <div className="video-placeholder">
        {camera.status === "enabled" ? (
          <video
            ref={setVideoRef}
            className={`camera-snapshot ${fitMode}`}
            autoPlay
            playsInline
            muted
            aria-label={`Live video from ${camera.name}`}
          />
        ) : (
          <div className="offline-message">CAMERA DISABLED</div>
        )}
        {camera.status === "enabled" && streamState !== "live" && (
          <div className="offline-message">
            {streamState === "connecting" ? (
              "CONNECTING TO CAMERA"
            ) : (
              <button onClick={() => setRetry((value) => value + 1)}>
                Stream unavailable · Retry
              </button>
            )}
          </div>
        )}
        <DetectionOverlay
          video={videoElement}
          tracks={tracks}
          debug={import.meta.env.VITE_DEBUG_DETECTIONS === "true"}
          fitMode={fitMode}
        />
      </div>

      <div className="overlay-top-left">
        <div className="camera-name">
          {camera.name} ({camera.id})
        </div>
      </div>

      <div className="overlay-top-right">
        <div
          className={`live-indicator ${camera.status === "enabled" ? "online" : "offline"}`}
        >
          <span className="live-dot"></span>
          {camera.status !== "enabled"
            ? "DISABLED"
            : streamState === "live"
              ? "LIVE"
              : streamState === "unavailable"
                ? "UNAVAILABLE"
                : "CONNECTING"}
        </div>
      </div>

      <div className="overlay-bottom-left">
        <div className="timestamp">
          {time.toLocaleDateString("en-GB", {
            day: "2-digit",
            month: "short",
            year: "numeric",
          })}
          <br />
          {time.toLocaleTimeString("en-GB")}
        </div>
        <div className="people-count">Current people: {tracks.length}</div>
      </div>
    </div>
  );
};

export default CameraFeed;
