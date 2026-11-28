import { useEffect, useState } from "react";
import { get, post } from "../api";

export interface Assignment {
  id: number;
  security_event_id: number;
  marshal_profile_id: number;
  status: string;
  expires_at: string;
  version: number;
}
interface History {
  id: number;
  new_status: string;
  actor_subject: string;
  reason: string;
  occurred_at: string;
}
const active = (row: Assignment) =>
  ["OFFERED", "ACCEPTED", "EN_ROUTE", "ON_SCENE"].includes(row.status);

export default function DispatchPanel({
  incidentId,
  confirmed,
}: {
  incidentId: string;
  confirmed: boolean;
}) {
  const [rows, setRows] = useState<Assignment[]>([]);
  const [history, setHistory] = useState<History[]>([]);
  const [error, setError] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      get<Assignment[]>(
        `/dispatch/assignments?incident_id=${incidentId}`,
        controller.signal,
      )
        .then(setRows)
        .catch((err) => {
          if (!controller.signal.aborted)
            setError(
              err instanceof Error ? err.message : "Unable to load dispatch",
            );
        });
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [incidentId, refresh]);
  const submit = async (row?: Assignment) => {
    setBusy(true);
    setError("");
    try {
      const body = { reason: reason.trim(), request_id: crypto.randomUUID() };
      if (row)
        await post(`/dispatch/assignments/${row.id}/commands`, {
          ...body,
          command: "cancel",
          expected_version: row.version,
        });
      else await post(`/incidents/${incidentId}/dispatch`, body);
      setReason("");
      setRefresh((value) => value + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Dispatch request failed");
    } finally {
      setBusy(false);
    }
  };
  const viewHistory = async (id: number) => {
    try {
      setHistory(await get<History[]>(`/dispatch/assignments/${id}/history`));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load assignment history",
      );
    }
  };
  return (
    <section>
      <h3>Response assignment</h3>
      {error && <p role="alert">{error}</p>}
      <p>
        {confirmed
          ? "An owner has confirmed this incident. You can request an available property marshal."
          : "Dispatch requires confirmation from the property owner in the reporter app."}
      </p>
      <label>
        Dispatch or cancellation reason
        <input
          maxLength={1000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          disabled={busy}
        />
      </label>
      <div className="toolbar">
        <button
          disabled={!confirmed || busy || !reason.trim() || rows.some(active)}
          onClick={() => void submit()}
        >
          Request marshal
        </button>
      </div>
      {rows.map((row) => (
        <div className="toolbar" key={row.id}>
          <span>
            Assignment #{row.id} · Marshal #{row.marshal_profile_id} ·{" "}
            {row.status}
            {row.status === "OFFERED" &&
              ` · Expires ${new Date(row.expires_at).toLocaleTimeString()}`}
          </span>
          <button onClick={() => void viewHistory(row.id)}>
            Assignment history
          </button>
          {active(row) && (
            <button
              disabled={busy || !reason.trim()}
              onClick={() => void submit(row)}
            >
              Cancel assignment
            </button>
          )}
        </div>
      ))}
      <ol className="history-list">
        {history.map((row) => (
          <li key={row.id}>
            {row.new_status} · {new Date(row.occurred_at).toLocaleString()}
            <p>
              {row.actor_subject}: {row.reason}
            </p>
          </li>
        ))}
      </ol>
    </section>
  );
}
