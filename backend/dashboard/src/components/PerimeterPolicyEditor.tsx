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
  external_id: 'demo-restricted', name: 'Restricted perimeter',
  polygon: [{ x: .2, y: .2 }, { x: .8, y: .2 }, { x: .8, y: .9 }, { x: .2, y: .9 }],
  active: true, sensitivity: 3, high_security: false, minimum_confidence: .5,
  minimum_dwell_seconds: 0, repeated_approach_threshold: 3,
  repeated_approach_window_seconds: 600, restricted_hours: [], timezone: 'Asia/Kolkata',
}];

export default function PerimeterPolicyEditor({ propertyId, camera }: {
  propertyId: number; camera: Camera;
}) {
  const [value, setValue] = useState(JSON.stringify(example, null, 2));
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState('');
  const path = `/properties/${propertyId}/cameras/${camera.id}/perimeter-zones`;

  useEffect(() => {
    let active = true;
    request<{ zones: (Zone & { id: number })[] }>(path)
      .then(result => { if (active && result.zones.length) setValue(JSON.stringify(result.zones.map(({ id: _id, ...zone }) => zone), null, 2)); })
      .catch(error => { if (active) setMessage(error instanceof Error ? error.message : 'Could not load perimeter policy.'); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [path]);

  async function save(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setMessage('');
    try {
      const zones = JSON.parse(value) as Zone[];
      await request(path, { method: 'PUT', body: JSON.stringify({ zones }) });
      setMessage('Perimeter policy saved for this camera.');
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Check the zone JSON and try again.');
    } finally { setBusy(false); }
  }

  return <section className="incident-panel" aria-label="Perimeter policy editor">
    <h2>Perimeter policy · {camera.name}</h2>
    <p>Configure zones for this demo camera. Polygon points use normalized frame coordinates from 0 to 1; (0,0) is the top-left. Save one or more zones as a JSON array.</p>
    <p>Only Frigate person tracks inside an active restricted polygon create perimeter incidents. Keep this camera selected for the single-camera demo.</p>
    <form onSubmit={event => void save(event)}>
      <label htmlFor="perimeter-zones-json">Camera zones</label>
      <textarea id="perimeter-zones-json" value={value} onChange={event => setValue(event.target.value)} rows={20} spellCheck={false} style={{ width: '100%', fontFamily: 'monospace' }} />
      <p>Optional restricted_hours use weekday numbers 0-6 and 24-hour local times, for example {`{"weekdays":[0,1,2,3,4],"start":"20:00","end":"06:00"}`}.</p>
      <button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save perimeter zones'}</button>
      {message && <p role="status">{message}</p>}
    </form>
  </section>;
}
