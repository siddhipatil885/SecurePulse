import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Header from "./Header";
import CameraMonitor from "./CameraMonitor";
import CameraFeed from "./CameraFeed";
import SecuritySummary from "./SecuritySummary";
import ActiveAlerts from "./ActiveAlerts";
import RecentEvents from "./RecentEvents";
import CameraStatus from "./CameraStatus";
import EventBrowser from "./EventBrowser";
import IncidentDetail from "./IncidentDetail";
import {
  ApiError,
  eventStreamUrl,
  eventStreamProtocols,
  fetchDashboardData,
  isActiveIncident,
  mapAlert,
  mapEvent,
  mapTrack,
  setAccessToken,
  get,
} from "../api";
import type { DashboardData } from "../api";
import type { SecurityEvent, SystemStatus } from "../types";
import "./Dashboard.css";

export type View = "Dashboard" | "Cameras" | "Events" | "Alerts";
const emptyData: DashboardData = {
  cameras: [],
  alerts: [],
  events: [],
  tracksByCamera: {},
  activeAlertCount: 0,
  criticalAlertCount: 0,
};

export default function Dashboard() {
  const [data, setData] = useState<DashboardData>(emptyData);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [authRequired, setAuthRequired] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [session, setSession] = useState(0);
  const [view, setView] = useState<View>("Dashboard");
  const [streamConnected, setStreamConnected] = useState(false);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<SecurityEvent | null>(null);
  const [primaryCameraId, setPrimaryCameraId] = useState<string | null>(null);
  const generation = useRef(0);
  const requestNumber = useRef(0);
  const refresh = useCallback(async (signal?: AbortSignal) => {
    const currentGeneration = generation.current;
    const currentRequest = ++requestNumber.current;
    try {
      const next = await fetchDashboardData(signal);
      if (
        signal?.aborted ||
        currentGeneration !== generation.current ||
        currentRequest !== requestNumber.current
      )
        return;
      setData(next);
      setError("");
      setAuthRequired(false);
    } catch (err) {
      if (
        signal?.aborted ||
        currentGeneration !== generation.current ||
        currentRequest !== requestNumber.current
      )
        return;
      if (err instanceof ApiError && err.status === 401) {
        generation.current++;
        setAccessToken("");
        setData(emptyData);
        setSelected(null);
        setAuthRequired(true);
      }
      setError(err instanceof Error ? err.message : "Unable to load dashboard");
    } finally {
      if (!signal?.aborted && currentGeneration === generation.current)
        setLoading(false);
    }
  }, []);
  useEffect(() => {
    if (authRequired) return;
    const controller = new AbortController();
    // This effect synchronizes a remote data source on session changes.
    // oxlint-disable-next-line react/set-state-in-effect
    void refresh(controller.signal);
    const timer = window.setInterval(
      () => void refresh(controller.signal),
      30000,
    );
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refresh, session, authRequired]);

  useEffect(() => {
    if (authRequired) return;
    let active = true;
    let socket: WebSocket | undefined;
    let timer: number | undefined;
    let failures = 0;
    const connect = () => {
      if (!active) return;
      socket = new WebSocket(eventStreamUrl(), eventStreamProtocols());
      socket.onopen = () => {
        if (!active) return;
        failures = 0;
        setStreamConnected(true);
        void refresh();
      };
      socket.onmessage = (message) => {
        if (!active) return;
        try {
          const payload = JSON.parse(message.data);
          if (payload.type === "person_tracks" && payload.data) {
            const { camera_id, tracks } = payload.data;
            setData((current) => ({
              ...current,
              tracksByCamera: {
                ...current.tracksByCamera,
                [String(camera_id)]: tracks.map(mapTrack),
              },
            }));
          } else if (payload.type === "security_event" && payload.data) {
            const incoming = mapEvent(payload.data);
            setData((current) => ({
              ...current,
              events: [
                incoming,
                ...current.events.filter((event) => event.id !== incoming.id),
              ]
                .sort(
                  (a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp),
                )
                .slice(0, 100),
              alerts: [
                ...(isActiveIncident(incoming) &&
                ["HIGH", "CRITICAL"].includes(
                  incoming.severity?.toUpperCase() ?? "",
                )
                  ? [mapAlert(incoming)]
                  : []),
                ...current.alerts.filter((alert) => alert.id !== incoming.id),
              ].slice(0, 100),
            }));
            setSelected((current) =>
              current?.id === incoming.id ? incoming : current,
            );
            void refresh();
          }
        } catch {
          void refresh();
        }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (!active) return;
        setStreamConnected(false);
        setData((current) => ({ ...current, tracksByCamera: {} }));
        timer = window.setTimeout(
          connect,
          Math.min(30000, 1000 * 2 ** Math.min(failures++, 5)),
        );
      };
    };
    connect();
    return () => {
      active = false;
      window.clearTimeout(timer);
      socket?.close();
      setStreamConnected(false);
    };
  }, [session, authRequired, refresh]);

  const changed = async () => {
    await refresh();
    setRevision((value) => value + 1);
    if (selected) {
      try {
        setSelected(
          mapEvent(
            await get<Parameters<typeof mapEvent>[0]>(
              `/incidents/${selected.id}`,
            ),
          ),
        );
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Unable to refresh incident",
        );
      }
    }
  };
  const primaryCamera =
    data.cameras.find((camera) => camera.id === primaryCameraId) ??
    data.cameras[0];
  const status: SystemStatus = useMemo(
    () => ({
      online: !error && streamConnected,
      activeAlerts: data.activeAlertCount,
      criticalAlerts: data.criticalAlertCount,
      camerasOnline: data.cameras.filter(
        (camera) => camera.status === "enabled",
      ).length,
      totalCameras: data.cameras.length,
      peopleDetected: streamConnected
        ? Object.values(data.tracksByCamera).flat().length
        : 0,
    }),
    [data, error, streamConnected],
  );

  if (authRequired)
    return (
      <main className="login-page">
        <form
          className="workspace-panel"
          onSubmit={(e) => {
            e.preventDefault();
            generation.current++;
            setLoading(true);
            setAccessToken(tokenInput);
            setTokenInput("");
            setAuthRequired(false);
            setSession((value) => value + 1);
          }}
        >
          <h1>SecurePulse operator access</h1>
          <p>
            Enter your operator access token. It is held in memory for this
            session.
          </p>
          {error && <p role="alert">{error}</p>}
          <label>
            Access token
            <input
              type="password"
              autoComplete="off"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              required
            />
          </label>
          <button type="submit" disabled={!tokenInput.trim()}>
            Connect
          </button>
          <a href="?mode=marshal">Responder portal</a>
        </form>
      </main>
    );

  return (
    <div className="dashboard-container">
      <Header
        status={status}
        view={view}
        onNavigate={(next) => {
          setView(next);
          setSelected(null);
        }}
        onSignOut={() => {
          generation.current++;
          setAccessToken("");
          setData(emptyData);
          setSelected(null);
          setAuthRequired(true);
          setError("");
        }}
      />
      <div className="toolbar dashboard-toolbar">
        <span role="status">
          {streamConnected
            ? "Live updates connected"
            : "Live updates disconnected · retrying"}
        </span>
        <button
          disabled={loading}
          onClick={() => {
            void refresh();
            setRevision((value) => value + 1);
          }}
        >
          Refresh
        </button>
      </div>
      {error && (
        <div role="alert" className="error-message">
          {error}
        </div>
      )}
      {loading && <p role="status">Loading dashboard…</p>}
      <main
        className={`dashboard-main ${view !== "Dashboard" || selected ? "workspace-main" : ""}`}
      >
        {selected ? (
          <IncidentDetail
            key={selected.id}
            event={selected}
            onClose={() => setSelected(null)}
            onChanged={() => void changed()}
          />
        ) : (
          <>
            {view === "Dashboard" && (
              <>
                <div className="dashboard-center-section">
                  {primaryCamera ? (
                    <CameraMonitor
                      primaryCamera={primaryCamera}
                      secondaryCameras={data.cameras
                        .filter((camera) => camera.id !== primaryCamera.id)
                        .slice(0, 2)}
                      onSelectCamera={setPrimaryCameraId}
                      tracksByCamera={
                        streamConnected ? data.tracksByCamera : {}
                      }
                    />
                  ) : (
                    !loading && (
                      <p>No cameras configured for your properties.</p>
                    )
                  )}
                </div>
                <div className="dashboard-right-sidebar">
                  <SecuritySummary status={status} />
                  <ActiveAlerts
                    alerts={data.alerts}
                    onSelect={(id) => {
                      void get<Parameters<typeof mapEvent>[0]>(
                        `/incidents/${id}`,
                      )
                        .then((value) => setSelected(mapEvent(value)))
                        .catch((err) =>
                          setError(
                            err instanceof Error
                              ? err.message
                              : "Unable to load incident",
                          ),
                        );
                    }}
                  />
                  <RecentEvents events={data.events} onSelect={setSelected} />
                  <CameraStatus cameras={data.cameras} />
                </div>
              </>
            )}
            {view === "Cameras" && (
              <section className="workspace-panel">
                <h2>All cameras</h2>
                <p>
                  Enabled cameras are configured to stream. The player reports
                  whether a connection succeeds.
                </p>
                <div className="camera-grid">
                  {data.cameras.map((camera) => (
                    <div key={camera.id}>
                      <CameraFeed
                        camera={camera}
                        isPrimary={false}
                        tracks={
                          streamConnected
                            ? (data.tracksByCamera[camera.id] ?? [])
                            : []
                        }
                      />
                    </div>
                  ))}
                </div>
                {!data.cameras.length && <p>No cameras configured.</p>}
              </section>
            )}
            {(view === "Events" || view === "Alerts") && (
              <EventBrowser
                key={view}
                cameras={data.cameras}
                alertsOnly={view === "Alerts"}
                onSelect={setSelected}
                revision={revision}
              />
            )}
          </>
        )}
      </main>
    </div>
  );
}
