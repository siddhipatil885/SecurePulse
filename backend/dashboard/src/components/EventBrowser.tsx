import { useEffect, useState } from "react";
import { get, isActiveIncident, mapEvent } from "../api";
import type { EventPage } from "../api";
import type { Camera, SecurityEvent } from "../types";

export default function EventBrowser({
  cameras,
  alertsOnly,
  onSelect,
  revision,
}: {
  cameras: Camera[];
  alertsOnly: boolean;
  onSelect: (event: SecurityEvent) => void;
  revision: number;
}) {
  const [page, setPage] = useState(1);
  const [cameraId, setCameraId] = useState("");
  const [severity, setSeverity] = useState("");
  const [data, setData] = useState<EventPage | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ page: String(page), page_size: "25" });
    if (alertsOnly) query.set("active_alerts", "true");
    if (cameraId) query.set("camera_id", cameraId);
    if (severity) query.set("severity", severity);
    // Resetting request state tracks an external fetch, not derived UI state.
    // oxlint-disable-next-line react/set-state-in-effect
    setLoading(true);
    setError("");
    setData(null);
    get<EventPage>(`/events?${query}`, controller.signal)
      .then(setData)
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error ? err.message : "Unable to load events",
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [page, cameraId, severity, revision, alertsOnly]);
  const rows = (data?.items.map(mapEvent) ?? []).filter(
    (event) =>
      !alertsOnly ||
      (isActiveIncident(event) &&
        ["HIGH", "CRITICAL"].includes(event.severity?.toUpperCase() ?? "")),
  );
  return (
    <section className="workspace-panel">
      <h2>{alertsOnly ? "Active alerts" : "Event history"}</h2>
      <div className="toolbar">
        <label>
          Camera
          <select
            value={cameraId}
            onChange={(e) => {
              setCameraId(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All cameras</option>
            {cameras.map((camera) => (
              <option key={camera.id} value={camera.id}>
                {camera.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Severity
          <select
            value={severity}
            onChange={(e) => {
              setSeverity(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All severities</option>
            {["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL", "UNCLASSIFIED"].map(
              (value) => (
                <option key={value}>{value}</option>
              ),
            )}
          </select>
        </label>
      </div>
      {loading && <p role="status">Loading events…</p>}
      {error && <p role="alert">{error}</p>}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Time</th>
              <th>Camera</th>
              <th>Event</th>
              <th>Severity</th>
              <th>Status</th>
              <th>Review</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((event) => (
              <tr key={event.id}>
                <td>{new Date(event.timestamp).toLocaleString()}</td>
                <td>
                  {cameras.find((camera) => camera.id === event.cameraId)
                    ?.name ?? event.cameraId}
                </td>
                <td>{event.type}</td>
                <td>{event.severity}</td>
                <td>{event.status}</td>
                <td>
                  <button onClick={() => onSelect(event)}>
                    Details #{event.id}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!loading && !error && !rows.length && (
        <p>
          No matching {alertsOnly ? "active alerts on this page" : "events"}.
        </p>
      )}
      <div className="toolbar">
        <button
          disabled={loading || page <= 1}
          onClick={() => setPage((value) => value - 1)}
        >
          Previous
        </button>
        <span>
          Page {page} / {Math.max(1, Math.ceil((data?.total ?? 0) / 25))}
        </span>
        <button
          disabled={loading || !data || page * 25 >= data.total}
          onClick={() => setPage((value) => value + 1)}
        >
          Next
        </button>
      </div>
    </section>
  );
}
