import { useEffect, useState } from "react";
import { get, post, setAccessToken } from "../api";
import type { Assignment } from "./DispatchPanel";

interface Incident {
  incident_id: number;
  event_type: string;
  severity: string;
  camera_name: string;
  location: string | null;
  description: string | null;
  category: string | null;
}

export default function MarshalPortal() {
  const [connected, setConnected] = useState(false);
  const [token, setToken] = useState("");
  const [onDuty, setOnDuty] = useState(false);
  const [rows, setRows] = useState<Assignment[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [revision, setRevision] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [incident, setIncident] = useState<Incident | null>(null);
  const connect = async () => {
    setBusy(true);
    setError("");
    setAccessToken(token);
    try {
      await post("/marshal/availability", { on_duty: false, available: false });
      setToken("");
      setConnected(true);
    } catch (err) {
      setAccessToken("");
      setError(err instanceof Error ? err.message : "Unable to sign in");
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    const load = async () => {
      try {
        setRows(
          await get<Assignment[]>("/marshal/assignments", controller.signal),
        );
        setNow(Date.now());
      } catch (err) {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error ? err.message : "Unable to load assignments",
          );
      }
    };
    void load();
    const poll = window.setInterval(() => void load(), 5000);
    // Availability must be renewed while the responder is present.
    const heartbeat = window.setInterval(() => {
      if (onDuty)
        void post("/marshal/availability", {
          on_duty: true,
          available: true,
        }).catch((err) =>
          setError(
            err instanceof Error ? err.message : "Unable to renew availability",
          ),
        );
    }, 30000);
    return () => {
      controller.abort();
      window.clearInterval(poll);
      window.clearInterval(heartbeat);
    };
  }, [connected, onDuty, revision]);
  const duty = async () => {
    setBusy(true);
    setError("");
    try {
      await post("/marshal/availability", {
        on_duty: !onDuty,
        available: !onDuty,
      });
      setOnDuty(!onDuty);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to update duty");
    } finally {
      setBusy(false);
    }
  };
  const command = async (row: Assignment, action: string) => {
    setBusy(true);
    setError("");
    try {
      await post(`/marshal/assignments/${row.id}/commands`, {
        command: action,
        reason: reason.trim(),
        request_id: crypto.randomUUID(),
        expected_version: row.version,
      });
      setReason("");
      setRevision((value) => value + 1);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to update assignment",
      );
    } finally {
      setBusy(false);
    }
  };
  const disconnect = async () => {
    setBusy(true);
    setError("");
    try {
      await post("/marshal/availability", { on_duty: false, available: false });
      setAccessToken("");
      setConnected(false);
      setOnDuty(false);
      setRows([]);
    } catch {
      setError(
        "Could not update server availability. It expires within two minutes without a heartbeat.",
      );
    } finally {
      setAccessToken("");
      setConnected(false);
      setOnDuty(false);
      setRows([]);
      setIncident(null);
      setBusy(false);
    }
  };
  return (
    <main className="marshal-page workspace-panel">
      <div className="toolbar">
        <h1>SecurePulse responder</h1>
        <a href="/">Operator dashboard</a>
      </div>
      {error && <p role="alert">{error}</p>}
      {!connected ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void connect();
          }}
        >
          <label>
            Responder access token
            <input
              type="password"
              autoComplete="off"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </label>
          <button disabled={busy || !token.trim()}>Connect</button>
        </form>
      ) : (
        <>
          <div className="toolbar">
            <button onClick={() => void duty()} disabled={busy}>
              {onDuty ? "Go off duty" : "Go on duty"}
            </button>
            <span>
              {onDuty
                ? "On duty · availability renewed while this page is open"
                : "Off duty"}
            </span>
            <button onClick={() => void disconnect()} disabled={busy}>
              End duty and disconnect
            </button>
          </div>
          <label>
            Response update
            <textarea
              maxLength={1000}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              disabled={busy}
            />
          </label>
          <div aria-live="polite">
            {!rows.length && <p>No assignments.</p>}
            {rows.map((row) => {
              const expired =
                row.status === "OFFERED" && Date.parse(row.expires_at) <= now;
              const actions = expired
                ? []
                : row.status === "OFFERED"
                  ? ["accept", "reject"]
                  : row.status === "ACCEPTED"
                    ? ["en_route"]
                    : row.status === "EN_ROUTE"
                      ? ["on_scene"]
                      : row.status === "ON_SCENE"
                        ? ["resolve"]
                        : [];
              return (
                <section
                  className="workspace-panel assignment-card"
                  key={row.id}
                >
                  <h2>Incident #{row.security_event_id}</h2>
                  <p>
                    Assignment #{row.id} ·{" "}
                    {expired ? "Offer expired" : row.status}
                  </p>
                  {row.status === "OFFERED" && (
                    <p>
                      Offer expires {new Date(row.expires_at).toLocaleString()}
                    </p>
                  )}
                  <button
                    onClick={() => {
                      void get<Incident>(
                        `/marshal/assignments/${row.id}/incident`,
                      )
                        .then(setIncident)
                        .catch((err) =>
                          setError(
                            err instanceof Error
                              ? err.message
                              : "Unable to load incident",
                          ),
                        );
                    }}
                  >
                    Incident details
                  </button>
                  <div className="toolbar">
                    {actions.map((action) => (
                      <button
                        key={action}
                        disabled={busy || !reason.trim()}
                        onClick={() => void command(row, action)}
                      >
                        {action.replace("_", " ")}
                      </button>
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
          {incident && (
            <section className="workspace-panel">
              <h2>Incident #{incident.incident_id} details</h2>
              <p>
                {incident.event_type} · {incident.severity}
              </p>
              <p>
                {incident.camera_name} ·{" "}
                {incident.location || "Location not provided"}
              </p>
              <p>
                {incident.category} · {incident.description}
              </p>
              <button onClick={() => setIncident(null)}>Close details</button>
            </section>
          )}
        </>
      )}
    </main>
  );
}
