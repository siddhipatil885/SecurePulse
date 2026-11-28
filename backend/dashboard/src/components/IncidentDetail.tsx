import { useEffect, useState } from "react";
import { apiFetch, get, post } from "../api";
import type { SecurityEvent } from "../types";
import DispatchPanel from "./DispatchPanel";

interface History {
  id: number;
  previous_status: string | null;
  new_status: string;
  actor_subject: string;
  reason: string | null;
  occurred_at: string;
}
interface Evidence {
  id: number;
  type: string;
  timestamp: string;
}

function EvidenceMedia({ evidence }: { evidence: Evidence }) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const grant = await post<{ url: string }>(
        `/evidence/${evidence.id}/access`,
        {},
      );
      // Use only the grant query; the resource URL is fixed by this client.
      const query = new URL(grant.url, window.location.origin).search;
      const response = await apiFetch(
        `/evidence/${evidence.id}/content${query}`,
      );
      setUrl(URL.createObjectURL(await response.blob()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Media unavailable");
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="evidence-card">
      <p>
        {evidence.type} · {new Date(evidence.timestamp).toLocaleString()}
      </p>
      {!url && (
        <button disabled={loading} onClick={() => void load()}>
          {loading ? "Loading…" : "Load evidence"}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {url &&
        (["clip", "video"].includes(evidence.type.toLowerCase()) ? (
          <video controls src={url} />
        ) : (
          <img src={url} alt="Incident evidence" />
        ))}
    </div>
  );
}

export default function IncidentDetail({
  event,
  onClose,
  onChanged,
}: {
  event: SecurityEvent;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [history, setHistory] = useState<History[]>([]);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      get<History[]>(`/incidents/${event.id}/history`, controller.signal),
      get<Evidence[]>(`/incidents/${event.id}/evidence`, controller.signal),
    ])
      .then(([rows, media]) => {
        setHistory(rows);
        setEvidence(media);
      })
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error ? err.message : "Unable to load incident",
          );
      });
    return () => controller.abort();
  }, [event.id, revision]);
  useEffect(() => {
    const close = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [busy, onClose]);
  const command = async (action: string) => {
    setBusy(true);
    setError("");
    try {
      await post(`/incidents/${event.id}/commands`, {
        command: action,
        reason: reason.trim(),
        correlation_id: crypto.randomUUID(),
      });
      setReason("");
      setRevision((value) => value + 1);
      onChanged();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to update incident",
      );
    } finally {
      setBusy(false);
    }
  };
  const status = event.status?.toUpperCase();
  const commands =
    status === "OPEN"
      ? ["acknowledge", "resolve", "dismiss"]
      : status === "ACKNOWLEDGED"
        ? ["resolve", "dismiss"]
        : status === "CONFIRMED"
          ? ["resolve"]
          : status === "UNCLASSIFIED"
            ? ["dismiss"]
            : ["RESOLVED", "DISMISSED", "CLOSED"].includes(status ?? "")
              ? ["reopen"]
              : [];
  return (
    <section className="incident-detail" aria-label={`Incident ${event.id}`}>
      <div className="toolbar">
        <h2>
          Incident #{event.id} · {event.type}
        </h2>
        <button onClick={onClose} disabled={busy}>
          Close details
        </button>
      </div>
      <p>
        {event.status} · {event.severity} · Camera {event.cameraId} ·{" "}
        {new Date(event.timestamp).toLocaleString()}
      </p>
      {event.reason && <p>{event.reason}</p>}
      {error && (
        <p role="alert" className="error-message">
          {error}
        </p>
      )}
      <h3>Review decision</h3>
      <label>
        Reason
        <textarea
          value={reason}
          maxLength={1000}
          onChange={(e) => setReason(e.target.value)}
          disabled={busy}
        />
      </label>
      <div className="toolbar">
        {commands.map((action) => (
          <button
            key={action}
            onClick={() => void command(action)}
            disabled={busy || !reason.trim()}
          >
            {action}
          </button>
        ))}
      </div>
      <DispatchPanel incidentId={event.id} confirmed={status === "CONFIRMED"} />
      <h3>Evidence</h3>
      {!evidence.length && <p>No catalogued evidence is available.</p>}
      {evidence.map((item) => (
        <EvidenceMedia key={item.id} evidence={item} />
      ))}
      <h3>History</h3>
      <ol className="history-list">
        {history.map((row) => (
          <li key={row.id}>
            <strong>{row.new_status}</strong> ·{" "}
            {new Date(row.occurred_at).toLocaleString()}
            <p>
              {row.actor_subject}: {row.reason}
            </p>
          </li>
        ))}
      </ol>
    </section>
  );
}
