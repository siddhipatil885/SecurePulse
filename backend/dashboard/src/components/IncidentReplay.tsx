import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { request } from '../api';
import type { Camera } from '../types';

type Decision = { event_type: string; severity: string; reason: string };
type ReplayResult = {
  truncated: boolean;
  skipped: number;
  baseline_confidence_threshold: number;
  baseline_multiple_person_threshold: number;
  rows: { timestamp: string; object_id: string; confidence: number; baseline: Decision[]; proposed: Decision[] }[];
};

function Decisions({ items }: { items: Decision[] }) {
  if (!items.length) return <p>No rule triggered.</p>;
  return <ul>{items.map(item => <li key={item.event_type}>
    <strong>{item.event_type.replaceAll('_', ' ')} · {item.severity}</strong>
    <div>{item.reason}</div>
  </li>)}</ul>;
}

export default function IncidentReplay({ propertyId, cameras }: { propertyId: number; cameras: Camera[] }) {
  const [cameraId, setCameraId] = useState('');
  const [confidence, setConfidence] = useState('70');
  const [personCount, setPersonCount] = useState('3');
  const [error, setError] = useState('');
  const [result, setResult] = useState<ReplayResult | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const controller = new AbortController();
    pending.current?.abort();
    pending.current = controller;
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const response = await request<ReplayResult>(`/properties/${propertyId}/incident-replay`, {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          camera_id: cameraId ? Number(cameraId) : null,
          confidence_threshold: Number(confidence) / 100,
          multiple_person_threshold: Number(personCount),
        }),
      });
      if (!controller.signal.aborted) setResult(response);
    } catch (error) {
      if (!controller.signal.aborted) setError(error instanceof Error ? error.message : 'Replay failed.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="incident-panel" aria-labelledby="replay-title">
    <h3 id="replay-title">Compare camera rules</h3>
    <p>Try the sample or the latest 100 observations from a camera. Replay compares against default rules without saving settings, sending alerts, or creating assignments.</p>
    <form className="replay-form" onSubmit={run}>
      <label>Source <select value={cameraId} onChange={event => setCameraId(event.target.value)}>
        <option value="">Sample people detections</option>
        {cameras.map(camera => <option key={camera.id} value={camera.id}>{camera.name}</option>)}
      </select></label>
      <label>Proposed confidence (%) <input type="number" min={0} max={100} required value={confidence} onChange={event => setConfidence(event.target.value)} /></label>
      <label>Proposed people threshold <input type="number" min={2} max={20} required value={personCount} onChange={event => setPersonCount(event.target.value)} /></label>
      <button type="submit" disabled={busy}>{busy ? 'Running replay…' : 'Run replay'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <div aria-live="polite">
      <p>Default policy: {Math.round(result.baseline_confidence_threshold * 100)}% confidence, {result.baseline_multiple_person_threshold} people.</p>
      {result.truncated && <p>Only the latest 100 observations are included. Earlier tracks may affect live results.</p>}
      {result.skipped > 0 && <p>{result.skipped} unrecognized observation(s) skipped.</p>}
      {result.rows.length ? <ol className="history-list">
        {result.rows.map((row, index) => <li key={index}>
          <strong>{new Date(row.timestamp).toLocaleString()} · {Math.round(row.confidence * 100)}% confidence</strong>
          <div className="replay-comparison">
            <div><h4>Default</h4><Decisions items={row.baseline} /></div>
            <div><h4>Proposed</h4><Decisions items={row.proposed} /></div>
          </div>
        </li>)}
      </ol> : <p>No valid observations were found. Try the sample or check the camera's MQTT connection.</p>}
    </div>}
  </section>;
}
