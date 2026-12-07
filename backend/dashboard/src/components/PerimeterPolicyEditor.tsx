import { useEffect, useState } from 'react';
import { request } from '../api';
import type { Camera } from '../types';

type Zone = {
  external_id: string;
  name: string;
  polygon: { x: number; y: number }[];
  active: boolean;
  sensitivity: number;
  high_security: boolean;
  minimum_confidence: number;
  minimum_dwell_seconds: number;
  repeated_approach_threshold: number;
  repeated_approach_window_seconds: number;
  restricted_hours: { weekdays: number[]; start: string; end: string }[];
  timezone: string;
};

const example: Zone[] = [{
  external_id: 'demo-corner-restricted', name: 'Corner Restricted Zone',
  polygon: [{ x: .6, y: .2 }, { x: .9, y: .2 }, { x: .9, y: .6 }, { x: .6, y: .6 }],
  active: true, sensitivity: 3, high_security: false, minimum_confidence: .5,
  minimum_dwell_seconds: 0, repeated_approach_threshold: 3,
  repeated_approach_window_seconds: 600, restricted_hours: [], timezone: 'Asia/Kolkata',
}];

export default function PerimeterPolicyEditor({ propertyId, camera }: {
  propertyId: number; camera: Camera;
}) {
  const [value, setValue] = useState('[]');
  const [busy, setBusy] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [loadVersion, setLoadVersion] = useState(0);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const path = `/properties/${propertyId}/cameras/${camera.id}/perimeter-zones`;

  useEffect(() => {
    let active = true;
    request<{ zones: (Zone & { id: number })[] }>(path)
      .then(result => { if (active) { setValue(JSON.stringify(result.zones.map(({ id: _id, ...zone }) => zone), null, 2)); setLoaded(true); } })
      .catch(error => { if (active) setError(error instanceof Error ? error.message : 'Could not load perimeter policy.'); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [path, loadVersion]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !loaded) return;
    setBusy(true); setMessage(''); setError('');
    try {
      const zones = JSON.parse(value) as Zone[];
      await request(path, { method: 'PUT', body: JSON.stringify({ zones }) });
      setMessage('Perimeter policy saved for this camera.');
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Check the zone JSON and try again.');
    } finally { setBusy(false); }
  }

  return <section className="incident-panel" aria-label="Perimeter policy editor">
    <h2>Perimeter policy · {camera.name}</h2>
    <p>Configure zones for this camera. Polygon points use normalized frame coordinates from 0 to 1; (0,0) is the top-left. Save zones as a JSON array. An empty array removes this camera's perimeter zones.</p>
    <p>Person tracks inside an active polygon are evaluated against its confidence, dwell, and restricted-hours policy. Validate the polygon against the camera view before enabling it.</p>
    {error && <p role="alert">{error}</p>}
    {!loaded && !busy && <button type="button" onClick={() => { setBusy(true); setLoaded(false); setError(''); setMessage(''); setLoadVersion(value => value + 1); }}>Retry loading perimeter policy</button>}
    <form onSubmit={event => void save(event)}>
      <fieldset disabled={busy || !loaded}>
      <label htmlFor="perimeter-zones-json">Camera zones</label>
      <textarea id="perimeter-zones-json" value={value} onChange={event => setValue(event.target.value)} rows={20} spellCheck={false} style={{ width: '100%', fontFamily: 'monospace' }} />
      <p>Optional restricted_hours use weekday numbers 0-6 and 24-hour local times, for example {`{"weekdays":[0,1,2,3,4],"start":"20:00","end":"06:00"}`}.</p>
      <button type="button" onClick={() => setValue(JSON.stringify(example, null, 2))}>Use example polygon</button>
      <button type="submit">{busy ? (loaded ? 'Saving…' : 'Loading…') : 'Save perimeter zones'}</button>
      </fieldset>
      {message && <p role="status">{message}</p>}
    </form>
  </section>;
}
