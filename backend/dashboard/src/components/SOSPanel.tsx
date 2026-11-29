import { useRef, useState } from 'react';
import { dashboardBase, request } from '../api';
import type { PropertyAccess } from '../api';

type Receipt = { id: number; dispatch: { status: string } | null };
type Device = { id: number; name: string };
export default function SOSPanel({ property, onChanged }: { property: PropertyAccess; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [message, setMessage] = useState('');
  const [devices, setDevices] = useState<Device[]>([]);
  const [credential, setCredential] = useState<{ token: string; press_url: string } | null>(null);
  const [name, setName] = useState('Shop panic button');
  const key = useRef<string | null>(null);
  const locked = useRef(false);
  const evidenceKey = useRef<{ file: File; key: string } | null>(null);
  const ready = property.latitude != null && property.longitude != null;
  async function run(action: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError('');
    try { await action(); } catch (error) { setError(error instanceof Error ? error.message : 'Request failed. Retry.'); }
    finally { locked.current = false; setBusy(false); }
  }
  async function sos() {
    key.current ??= crypto.randomUUID();
    const result = await request<Receipt>(`/properties/${property.id}/sos`, { method: 'POST', headers: { 'X-Idempotency-Key': key.current } });
    setReceipt(result); key.current = null; onChanged();
  }
  async function upload(file: File) {
    if (!receipt) return;
    if (evidenceKey.current?.file !== file) evidenceKey.current = { file, key: crypto.randomUUID() };
    const data = new FormData(); data.append('file', file);
    const response = await fetch(`${dashboardBase}/properties/${property.id}/sos/${receipt.id}/evidence`, {
      method: 'POST', credentials: 'include', headers: { 'X-Dashboard-Request': '1', 'X-Idempotency-Key': evidenceKey.current.key }, body: data,
    });
    if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.error?.message ?? 'Evidence upload failed. Select the file again to retry.'); }
    setMessage('Evidence attached to SOS #' + receipt.id); evidenceKey.current = null; onChanged();
  }
  if (property.role !== 'owner') return null;
  return <section className="incident-panel" aria-label="Emergency SOS">
    <h2>Emergency SOS</h2>
    <p>{ready ? `Requests urgent marshal dispatch to ${property.name} at ${property.latitude}, ${property.longitude}.` : 'Use Edit shop location to save coordinates and enable SOS.'}</p>
    <button disabled={busy || !ready} onClick={() => void run(sos)} style={{ background: '#9f2424', color: '#fff', minHeight: 54, fontWeight: 700 }}>SOS — dispatch to shop</button>
    {receipt && <div role="status"><p>SOS #{receipt.id} received. {receipt.dispatch ? `Dispatch status: ${receipt.dispatch.status}.` : 'Escalated to dispatchers; no marshal is assigned yet.'}</p>
      <label>Attach SOS evidence (JPG, PNG or MP4)<input type="file" accept="image/jpeg,image/png,video/mp4" disabled={busy} onChange={e => { const file = e.target.files?.[0]; if (file) void run(() => upload(file)); e.target.value = ''; }} /></label></div>}
    {message && <p role="status">{message}</p>}
    {error && <p role="alert">{error}</p>}
    <details onToggle={e => { if (e.currentTarget.open) void run(async () => setDevices(await request<Device[]>(`/properties/${property.id}/panic-buttons`))); }}><summary>Physical panic buttons</summary>
      <label>Button name<input value={name} maxLength={100} onChange={e => setName(e.target.value)} /></label>
      <button disabled={busy || !name.trim() || !ready} onClick={() => void run(async () => {
        const device = await request<Device & { token: string; press_url: string }>(`/properties/${property.id}/panic-buttons`, { method: 'POST', body: JSON.stringify({ name: name.trim() }) });
        setCredential(device); setDevices(items => [...items, device]);
      })}>Register panic button</button>
      {credential && <div><p>Copy this credential to the physical button over a trusted connection. It is shown once.</p><code>{credential.token}</code><p>POST {credential.press_url} with X-Panic-Token and a unique X-Idempotency-Key for each press. Retry a press with the same key. Use HTTPS.</p><button onClick={() => setCredential(null)}>Hide credential</button></div>}
      {devices.map(device => <p key={device.id}>{device.name} <button disabled={busy} onClick={() => void run(async () => { await request(`/properties/${property.id}/panic-buttons/${device.id}`, { method: 'DELETE' }); setDevices(items => items.filter(item => item.id !== device.id)); setCredential(null); })}>Revoke {device.name}</button></p>)}
    </details>
  </section>;
}
