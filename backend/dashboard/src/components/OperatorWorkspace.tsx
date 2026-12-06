import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { download, request } from '../api';
import { casePath } from '../cases';
import type { Assignment, CaseDetail, CaseEvidence, CaseSummary, Marshal, MarshalFleet, Page, TimelineItem } from '../cases';
import { t, useLanguage } from '../i18n';

const message = (error: unknown) => error instanceof Error ? error.message : 'Unable to load incident data.';
const date = (value: string) => new Date(value).toLocaleString();

function ResponseGuidance({ detail, clock }: { detail: CaseDetail; clock: number }) {
  const closed = ['CLOSED', 'RESOLVED', 'DISMISSED'].includes(detail.status);
  const priority = detail.severity === 'CRITICAL' ? 'Urgent' : detail.severity === 'HIGH' ? 'High' : 'Standard';
  const nextAction = closed ? 'Review the case timeline.' : detail.allowed_actions.includes('acknowledge')
    ? detail.source === 'camera' ? 'Review the camera evidence and acknowledge the incident.' : 'Review the report and acknowledge the incident.'
    : detail.dispatch_allowed ? 'Review the evidence and decide if a marshal is needed.'
    : 'Review the case and any active assignment.';
  const due = detail.acknowledgement_due_at ? Date.parse(detail.acknowledgement_due_at) : NaN;
  const acknowledged = detail.acknowledged_at ? Date.parse(detail.acknowledged_at) : NaN;
  return <aside aria-label="Response guidance">
    <h3>Response guidance</h3>
    <p><strong>{priority} priority.</strong> {nextAction}</p>
    {Number.isFinite(due) && (Number.isFinite(acknowledged)
      ? <p>Acknowledged {acknowledged > due ? 'after' : 'within'} the response target · {date(detail.acknowledged_at!)}</p>
      : !closed && detail.allowed_actions.includes('acknowledge') && (clock > due
        ? <p role="status"><strong>Acknowledgement overdue.</strong> Target was {date(detail.acknowledgement_due_at!)}.</p>
        : <p>Acknowledgement due in {Math.max(0, Math.ceil((due - clock) / 1000))} seconds.</p>))}
  </aside>;
}

function Pagination({ data, onPage, label }: { data: { page: number; page_size: number; total: number }; onPage: (page: number) => void; label: string }) {
  return <nav className="pagination" aria-label={`${label} pagination`}><button disabled={data.page <= 1} onClick={() => onPage(data.page - 1)}>Previous</button>
    <span>Page {data.page} of {Math.max(1, Math.ceil(data.total / data.page_size))}</span>
    <button disabled={data.page * data.page_size >= data.total} onClick={() => onPage(data.page + 1)}>Next</button></nav>;
}

function EvidencePreview({ item, path }: { item: CaseEvidence; path: string }) {
  const [url, setUrl] = useState(''); const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  async function open() {
    setBusy(true); setError(''); setUrl('');
    try { const query = item.source === 'marshal' ? `?media_source=marshal&assignment_id=${item.assignment_id}` : ''; const grant = await request<{ url: string }>(`${path}/evidence/${item.id}/access${query}`, { method: 'POST' }); setUrl(grant.url); }
    catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  const failed = () => { setUrl(''); setError('Evidence is unavailable or access has expired. Request it again.'); };
  const video = item.media_type?.startsWith('video/') || /clip|video/i.test(item.kind);
  return <li><p>{item.original_filename || item.kind} · {date(item.occurred_at)}</p>
    <button onClick={() => void open()} disabled={busy}>{busy ? 'Opening…' : 'View evidence'}</button>
    {error && <p role="alert">{error}</p>}
    {url && (video ? <video className="evidence-media" controls src={url} onError={failed} />
      : <img className="evidence-media" alt={`Incident evidence ${item.id}`} src={url} onError={failed} />)}</li>;
}

/** Show an authorized case's response data and bind pending exports to that case. */
function OperatorDetail({ propertyId, selected, refreshVersion, onChanged }: {
  propertyId: number; selected: Pick<CaseSummary, 'source' | 'source_id'>; refreshVersion: number; onChanged: () => void;
}) {
  const [language] = useLanguage();
  const path = casePath(propertyId, selected);
  const [data, setData] = useState<{ detail: CaseDetail; timeline: Page<TimelineItem>; evidence: Page<CaseEvidence>; assignments: Page<Assignment>; marshals: Marshal[] } | null>(null);
  const [error, setError] = useState(''); const [actionError, setActionError] = useState(''); const [success, setSuccess] = useState('');
  const [clock, setClock] = useState(Date.now);
  const [reportBusy, setReportBusy] = useState(false);
  const reportRequest = useRef<AbortController | null>(null);
  const mounted = useRef(false);
  const [busy, setBusy] = useState(false); const [revision, setRevision] = useState(0);
  const [timelinePage, setTimelinePage] = useState(1); const [evidencePage, setEvidencePage] = useState(1); const [assignmentPage, setAssignmentPage] = useState(1);
  const [action, setAction] = useState(''); const [reason, setReason] = useState(''); const [marshalId, setMarshalId] = useState('');
  const [expiry, setExpiry] = useState(300);
  const [reviewReason, setReviewReason] = useState(''); const [chatDraft, setChatDraft] = useState('');
  const [requiredCapabilities, setRequiredCapabilities] = useState<string[]>([]);
  const [chatMessages, setChatMessages] = useState<{ id: number; sender: string; body: string; created_at: string }[]>([]);
  const actionRequest = useRef<{ signature: string; key: string } | null>(null);
  const offerRequest = useRef<{ signature: string; key: string } | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    Promise.all([
      request<CaseDetail>(path, { signal: abort.signal }),
      request<Page<TimelineItem>>(`${path}/timeline?page=${timelinePage}&page_size=20`, { signal: abort.signal }),
      request<Page<CaseEvidence>>(`${path}/evidence?page=${evidencePage}&page_size=20`, { signal: abort.signal }),
      request<Page<Assignment>>(`${path}/assignments?page=${assignmentPage}&page_size=20`, { signal: abort.signal }),
      request<Marshal[]>(`/properties/${propertyId}/cases/eligible-marshals`, { signal: abort.signal }),
    ]).then(([detail, timeline, evidence, assignments, marshals]) => {
      if (abort.signal.aborted) return;
      setData({ detail, timeline, evidence, assignments, marshals }); setError('');
      setAction(current => detail.allowed_actions.includes(current) ? current : detail.allowed_actions[0] ?? '');
      setMarshalId(current => marshals.some(item => String(item.id) === current) ? current : String(marshals[0]?.id ?? ''));
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); });
    return () => abort.abort();
  }, [path, propertyId, timelinePage, evidencePage, assignmentPage, revision, refreshVersion]);
  useEffect(() => {
    mounted.current = true;
    const timer = window.setInterval(() => setClock(Date.now()), 5000);
    return () => { mounted.current = false; window.clearInterval(timer); reportRequest.current?.abort(); };
  }, []);
  function requestKey(ref: typeof actionRequest, signature: string) {
    if (ref.current?.signature !== signature) ref.current = { signature, key: crypto.randomUUID() };
    return ref.current.key;
  }
  /** Apply a versioned case or dispatch change and reload after success or conflict. */
  async function mutate(kind: 'action' | 'offer' | 'ranked' | 'cancel', event?: FormEvent) {
    event?.preventDefault();
    if (busy || !data) return;
    setBusy(true); setActionError(''); setSuccess('');
    try {
      if (kind === 'action') {
        const intent = { command: action, expected_status: data.detail.status, reason: reason.trim() };
        const result = await request<CaseDetail>(`${path}/commands`, { method: 'POST', body: JSON.stringify({ ...intent,
          correlation_id: requestKey(actionRequest, JSON.stringify(intent)) }) });
        setSuccess(`Incident updated to ${result.status}.`); setReason(''); actionRequest.current = null;
      } else if (kind === 'offer' || kind === 'ranked') {
        if (!Number.isInteger(expiry) || expiry < 10 || expiry > 300) throw new Error('Choose an offer timeout between 10 and 300 seconds.');
        const intent = { expires_in_seconds: expiry, required_capabilities: [...requiredCapabilities].sort(),
          ...(kind === 'offer' ? { marshal_profile_id: Number(marshalId) } : {}) };
        const target = kind === 'ranked' ? 'ranked-offer' : 'offers';
        const outcome = await request<{ status: string; reason?: string }>(`${path}/${target}`, {
          method: 'POST', body: JSON.stringify({ ...intent,
            idempotency_key: requestKey(offerRequest, JSON.stringify({ target, intent })) }),
        });
        setSuccess(kind === 'ranked' && outcome.status === 'ESCALATED'
          ? outcome.reason || 'No eligible marshal could be offered the assignment.'
          : 'Assignment offered.');
        offerRequest.current = null;
      } else {
        const assignment = data.detail.latest_assignment;
        if (!assignment) return;
        await request(`${path}/assignments/${assignment.id}/cancel`, { method: 'POST', body: JSON.stringify({ expected_version: assignment.version }) });
        setSuccess('Assignment cancelled.');
      }
      onChanged();
    } catch (error) { setActionError(message(error)); }
    finally { setBusy(false); setRevision(value => value + 1); }
  }
  /** Export case JSON with a bounded request that cleanup cancels on navigation. */
  async function downloadReport(format: 'json' | 'html' | 'zip' = 'json') {
    if (!data || reportRequest.current) return;
    const controller = new AbortController();
    reportRequest.current = controller;
    setReportBusy(true); setActionError('');
    const timeout = window.setTimeout(() => controller.abort(), format === 'zip' ? 60000 : 30000);
    try {
      const options = { signal: controller.signal };
      const blob = format === 'json'
        ? new Blob([JSON.stringify(await request<unknown>(`${path}/report`, options), null, 2)], { type: 'application/json' })
        : await download(`${path}/report/export?format=${format}`, options);
      if (controller.signal.aborted || !mounted.current) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = `property-${propertyId}-${selected.source}-incident-${selected.source_id}-report.${format}`;
      document.body.append(link);
      try { link.click(); }
      finally { link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
    } catch (error) {
      if (mounted.current) setActionError(controller.signal.aborted ? 'Report download timed out. Please try again.' : message(error));
    } finally {
      window.clearTimeout(timeout); reportRequest.current = null;
      if (mounted.current) setReportBusy(false);
    }
  }
  const detail = data?.detail;
  const capabilityOptions = [...new Set(data?.marshals.flatMap(item => item.capabilities ?? []) ?? [])].sort();
  const dispatchMarshals = data?.marshals.filter(item => requiredCapabilities.every(capability => item.capabilities?.includes(capability))) ?? [];
  const assignment = detail?.latest_assignment;
  const active = assignment && ['OFFERED', 'ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(assignment.status);
  const tracking = assignment && ['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(assignment.status);
  const position = tracking ? assignment.responder_location : null;
  const validPosition = position && Number.isFinite(position.latitude) && Math.abs(position.latitude) <= 90 && Number.isFinite(position.longitude) && Math.abs(position.longitude) <= 180;
  const locationAge = position ? clock - Date.parse(position.updated_at) : NaN;
  const recentPosition = clock > 0 && Number.isFinite(locationAge) && locationAge >= -5000 && locationAge <= 30000;
  const chatAssignmentId = assignment && ['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(assignment.status)
    ? assignment.id
    : null;
  useEffect(() => {
    if (chatAssignmentId === null) return;
    let alive = true;
    const load = async () => { try { const result = await request<{ items: typeof chatMessages }>(`${path}/assignments/${chatAssignmentId}/messages`); if (alive) setChatMessages(result.items); } catch { /* The incident panel reports access errors separately. */ } };
    void load(); const timer = window.setInterval(() => void load(), 3000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [path, chatAssignmentId]);
  return <section className="incident-panel incident-detail" aria-label="Incident details">
    <h2>{t(selected.source === 'camera' ? 'Camera incident' : 'Reported incident', language)} #{selected.source_id}</h2>
    {!data && !error && <p role="status">Loading incident…</p>}
    {error && <><p role="alert">{error}</p><button onClick={() => setRevision(value => value + 1)}>Retry details</button></>}
    {detail && data && !error && <>
      <ResponseGuidance detail={detail} clock={clock} />
      <dl><dt>Reference</dt><dd>{detail.key}</dd>{detail.source === 'reporter' && <><dt>Property</dt><dd>{detail.property_name || `Property #${detail.property_id}`}{detail.property_address ? ` · ${detail.property_address}` : ''}</dd></>}<dt>Type</dt><dd>{detail.incident_type.replaceAll('_', ' ')}</dd>
        <dt>Status</dt><dd>{detail.status}</dd><dt>Severity</dt><dd>{detail.severity || 'Not assigned'}</dd>
        <dt>Operator priority</dt><dd>{detail.priority}</dd><dt>Recommended action</dt><dd>{detail.recommended_action}</dd>
        <dt>Reported</dt><dd>{date(detail.occurred_at)}</dd><dt>Location</dt><dd>{detail.location.address || 'Address not provided'}</dd>
        {detail.location.latitude !== null && <><dt>{detail.location.source === 'reporter' ? 'Dispatch destination (reporter current GPS)' : 'Dispatch destination (property/shop)'}</dt><dd>{detail.location.latitude}, {detail.location.longitude}{detail.location.accuracy_metres != null ? ` · accuracy ±${Math.round(detail.location.accuracy_metres)} m` : ''}</dd></>}
        {detail.source === 'reporter' && <><dt>Reporter</dt><dd>{detail.reporter_name || 'Name unavailable'}{detail.reporter_email ? ` · ${detail.reporter_email}` : ''}</dd></>}
        {detail.location.reporter_latitude !== null && detail.location.reporter_latitude !== undefined && <><dt>Reporter GPS {detail.location.source === 'reporter' ? '(dispatch destination)' : '(supplemental)'}</dt><dd>{detail.location.reporter_latitude}, {detail.location.reporter_longitude}{detail.location.reporter_accuracy_metres != null ? ` · accuracy ±${Math.round(detail.location.reporter_accuracy_metres)} m` : ''}{detail.location.reporter_recorded_at ? ` · captured ${date(detail.location.reporter_recorded_at)}` : ''}</dd></>}
        {detail.camera_id !== null && <><dt>Camera</dt><dd>#{detail.camera_id}</dd></>}
        {detail.confidence !== null && <><dt>Confidence</dt><dd>{Math.round(detail.confidence * 100)}%</dd></>}
        <dt>Details</dt><dd>{detail.description || 'No additional details'}</dd></dl>
      {tracking && <aside aria-label={t('Responder location', language)}>
        <h3>{t('Responder location', language)}</h3>
        {position && validPosition ? <>
          <p role="status">{t(recentPosition ? 'Location updated recently' : 'Location is stale or its update time is unavailable. Showing the last reported position.', language)}</p>
          <p>{position.latitude.toFixed(5)}, {position.longitude.toFixed(5)}</p>
          <p>Last update: {Number.isFinite(Date.parse(position.updated_at)) ? date(position.updated_at) : 'Unavailable'}</p>
          {position.accuracy_m != null && <p>Reported accuracy: ±{Math.round(position.accuracy_m)} metres</p>}
          <p>{!recentPosition || position.speed_mps == null ? 'Movement status unavailable' : position.speed_mps >= 1 ? 'Reported as moving' : 'Reported as stationary'}</p>
          {recentPosition && position.eta_seconds != null && <>
            <p>{t('Estimated arrival:', language)} {position.eta_seconds < 60 ? t('Under 1 min', language) : `${Math.ceil(position.eta_seconds / 60)} min`}
              {position.distance_m != null ? ` · ${(position.distance_m / 1000).toFixed(2)} km` : ''}</p>
            <p>{position.eta_source === 'road_route' ? 'Road routing estimate; live traffic is not included.' : 'Approximate straight-line estimate; road routing is unavailable.'}</p>
          </>}
          {position.eta_seconds == null && position.accuracy_m != null && position.accuracy_m > 100 && <p>ETA unavailable because this GPS fix is too imprecise.</p>}
          {detail.location.latitude !== null && detail.location.longitude !== null && <a href={`https://www.google.com/maps/dir/?api=1&origin=${position.latitude},${position.longitude}&destination=${detail.location.latitude},${detail.location.longitude}&travelmode=driving`} target="_blank" rel="noopener noreferrer">View incident and responder route in Maps</a>}
        </> : <p role="status">Waiting for the responder to share a location.</p>}
      </aside>}
      {detail.allowed_actions.length > 0 && <form onSubmit={event => void mutate('action', event)} aria-label="Incident actions"><fieldset disabled={busy}>
        <h3>Update incident</h3><label>Action<select aria-label="Action" value={action} onChange={e => setAction(e.target.value)}>
          {detail.allowed_actions.map(item => <option key={item} value={item}>{item === 'dismiss' ? 'Dismiss as false alarm' : item.charAt(0).toUpperCase() + item.slice(1)}</option>)}
        </select></label><label>Reason<textarea aria-label="Reason" required maxLength={1000} value={reason} onChange={e => setReason(e.target.value)} /></label>
        <button disabled={busy || !reason.trim()} type="submit">{busy ? 'Saving…' : 'Confirm action'}</button>
      </fieldset></form>}
      <h3>Dispatch</h3>{assignment ? <p>Assignment #{assignment.id} · {assignment.status} · Marshal #{assignment.marshal_profile_id}</p> : <p>No assignment exists for this incident.</p>}
      {assignment?.status === 'PENDING_REVIEW' && <form onSubmit={async event => {
        event.preventDefault(); if (busy || reviewReason.trim().length < 5) return;
        setBusy(true); setActionError('');
        try { await request(`${path}/assignments/${assignment.id}/review`, { method: 'POST', body: JSON.stringify({ expected_version: assignment.version, approved: true, reason: reviewReason.trim() }) }); setReviewReason(''); setSuccess('Investigation approved and incident closed.'); onChanged(); }
        catch (error) { setActionError(message(error)); }
        finally { setBusy(false); setRevision(value => value + 1); }
      }}><fieldset disabled={busy}><label>Supervisor review notes<textarea required minLength={5} maxLength={2000} value={reviewReason} onChange={event => setReviewReason(event.target.value)} /></label>
        <button disabled={busy || reviewReason.trim().length < 5} type="submit">Approve and close</button>
        <button type="button" disabled={busy || reviewReason.trim().length < 5} onClick={async () => {
          setBusy(true); setActionError('');
          try { await request(`${path}/assignments/${assignment.id}/review`, { method: 'POST', body: JSON.stringify({ expected_version: assignment.version, approved: false, reason: reviewReason.trim() }) }); setReviewReason(''); setSuccess('Returned to marshal for further investigation.'); onChanged(); }
          catch (error) { setActionError(message(error)); }
          finally { setBusy(false); setRevision(value => value + 1); }
        }}>Return to investigation</button></fieldset></form>}
      {assignment && ['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(assignment.status) && <section aria-label="Incident chat"><h3>Incident chat</h3>
        {chatMessages.map(item => <p key={item.id}><strong>{item.sender}</strong> · {item.body} <small>{date(item.created_at)}</small></p>)}
        <form onSubmit={async event => { event.preventDefault(); const text = chatDraft.trim(); if (!text || busy) return; setBusy(true); setActionError('');
          try { await request(`${path}/assignments/${assignment.id}/messages`, { method: 'POST', body: JSON.stringify({ body: text, client_message_id: `web-${crypto.randomUUID()}` }) }); setChatDraft(''); const result = await request<{ items: typeof chatMessages }>(`${path}/assignments/${assignment.id}/messages`); setChatMessages(result.items); }
          catch (error) { setActionError(message(error)); }
          finally { setBusy(false); }
        }}><label>Message response team<input value={chatDraft} maxLength={2000} onChange={event => setChatDraft(event.target.value)} /></label><button disabled={busy || !chatDraft.trim()}>Send message</button></form></section>}
      <button disabled={busy || reportBusy} onClick={() => void downloadReport()}>{reportBusy ? 'Preparing report…' : 'Download incident report'}</button>
      <button disabled={busy || reportBusy} onClick={() => void downloadReport('html')}>Download printable report</button>
      <button disabled={busy || reportBusy} onClick={() => void downloadReport('zip')}>Download evidence bundle</button>
      {active && <button disabled={busy} onClick={() => void mutate('cancel')}>Cancel assignment</button>}
      {detail.dispatch_allowed && (data.marshals.length ? <form onSubmit={event => void mutate('offer', event)} aria-label="Dispatch assignment"><fieldset disabled={busy}>
        {capabilityOptions.length > 0 && <fieldset><legend>Required certified capabilities</legend>{capabilityOptions.map(capability => <label key={capability}>
          <input type="checkbox" checked={requiredCapabilities.includes(capability)} onChange={event => {
            const next = event.target.checked ? [...requiredCapabilities, capability] : requiredCapabilities.filter(item => item !== capability);
            setRequiredCapabilities(next);
            const nextMarshal = data.marshals.find(item => next.every(value => item.capabilities?.includes(value)));
            setMarshalId(nextMarshal ? String(nextMarshal.id) : '');
          }} /> {capability}
        </label>)}</fieldset>}
        <label>Marshal<select aria-label="Marshal" required value={marshalId} onChange={e => setMarshalId(e.target.value)}>
          {dispatchMarshals.map(item => <option key={item.id} value={item.id}>{item.name || `Marshal #${item.id}`} · {item.service_area || 'Shared fleet'} · {item.capabilities?.length ? item.capabilities.join(', ') : 'No certified capabilities'}</option>)}
        </select></label><label>Offer timeout (seconds)<input aria-label="Offer timeout (seconds)" required type="number" min={10} max={300} step={1} value={expiry} onChange={e => setExpiry(Number(e.target.value))} /></label>
        {dispatchMarshals.length === 0 && <p role="status">No available marshal has all selected capabilities.</p>}
        <button disabled={busy || !marshalId || !dispatchMarshals.some(item => String(item.id) === marshalId)} type="submit">Offer assignment</button>
        {detail.source === 'camera' && ['ACKNOWLEDGED', 'ESCALATED', 'DISPATCHING'].includes(detail.source_status) &&
          detail.location.latitude !== null && detail.location.longitude !== null &&
          <button type="button" disabled={busy} onClick={() => void mutate('ranked')}>Offer to best available marshal</button>}
      </fieldset></form> : <p>No eligible marshal is currently available. Availability must be current and capacity free.</p>)}
      <h3>History</h3>{data.timeline.items.length ? <ol className="history-list">{data.timeline.items.map(item => <li key={item.key}>
        <strong>{item.previous_status ? `${item.previous_status} → ` : ''}{item.status}</strong>
        <p>{item.reason}</p><small>{date(item.occurred_at)} · {item.actor_subject}{item.assignment_id ? ` · Assignment #${item.assignment_id}` : ''}</small>
      </li>)}</ol> : <p>No status changes recorded.</p>}
      <Pagination data={data.timeline} onPage={setTimelinePage} label="Timeline" />
      <h3>Evidence</h3>{data.evidence.items.length ? <ul className="history-list">{data.evidence.items.map(item => <EvidencePreview key={`${item.source || 'incident'}-${item.assignment_id || ''}-${item.id}`} item={item} path={path} />)}</ul> : <p>No evidence has been stored for this incident.</p>}
      <Pagination data={data.evidence} onPage={setEvidencePage} label="Evidence" />
      <h3>Assignment history</h3><ul className="history-list">{data.assignments.items.map(item => <li key={item.id}>#{item.id} · {item.status} · {item.team_role || `Marshal #${item.marshal_profile_id}`} · {date(item.offered_at)}
        {item.required_capabilities?.length ? <p>Required: {item.required_capabilities.join(', ')}</p> : null}
        {item.team_members?.length ? <ul>{item.team_members.map(member => <li key={member.assignment_id}>{member.name || `Marshal #${member.marshal_profile_id}`} · {member.status}{member.role ? ` · ${member.role}` : ''}</li>)}</ul> : null}
      </li>)}</ul>
      <Pagination data={data.assignments} onPage={setAssignmentPage} label="Assignments" />
    </>}
    {success && <p role="status">{success}</p>}{actionError && <p role="alert">{actionError}</p>}
  </section>;
}

export default function OperatorWorkspace({ propertyId, selected, onSelect, refreshVersion, onChanged }: {
  propertyId: number; selected: Pick<CaseSummary, 'source' | 'source_id'> | null;
  onSelect: (incident: Pick<CaseSummary, 'source' | 'source_id'> | null) => void;
  refreshVersion: number; onChanged: () => void;
}) {
  const [language] = useLanguage();
  const [page, setPage] = useState(1); const [source, setSource] = useState(''); const [status, setStatus] = useState(''); const [severity, setSeverity] = useState('');
  const [data, setData] = useState<Page<CaseSummary> | null>(null); const [error, setError] = useState('');
  const [fleet, setFleet] = useState<MarshalFleet[] | null>(null); const [fleetError, setFleetError] = useState('');
  const [loading, setLoading] = useState(true); const [revision, setRevision] = useState(0);
  const [opsPolicy, setOpsPolicy] = useState<{ severity_routes: Record<string, string[]>; breach_recipients: string[]; camera_auto_dispatch_enabled: boolean; camera_auto_dispatch_min_severity: string; camera_auto_dispatch_required_capabilities: string[]; response_deadline_seconds: number } | null>(null);
  const [opsRecipients, setOpsRecipients] = useState(''); const [criticalRecipients, setCriticalRecipients] = useState('');
  const [dispatchCapabilities, setDispatchCapabilities] = useState('');
  const [breachRecipients, setBreachRecipients] = useState(''); const [policySaving, setPolicySaving] = useState(false); const [policyMessage, setPolicyMessage] = useState('');
  const [responseAnalytics, setResponseAnalytics] = useState<{ window_days: number; acknowledgement: { count: number; average_seconds: number | null; median_seconds: number | null }; marshal_acceptance: { count: number; average_seconds: number | null; median_seconds: number | null }; sla_breaches: number } | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    const query = new URLSearchParams({ page: String(page), page_size: '20' });
    if (source) query.set('source', source); if (status) query.set('status', status); if (severity) query.set('severity', severity);
    request<Page<CaseSummary>>(`/properties/${propertyId}/cases?${query}`, { signal: abort.signal }).then(result => {
      if (abort.signal.aborted) return;
      setData(result); setError('');
      const last = Math.max(1, Math.ceil(result.total / result.page_size)); if (page > last) setPage(last);
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [propertyId, page, source, status, severity, revision, refreshVersion]);
  useEffect(() => {
    const abort = new AbortController();
    request<MarshalFleet[]>(`/properties/${propertyId}/cases/marshal-fleet`, { signal: abort.signal })
      .then(result => { if (!abort.signal.aborted) { setFleet(result); setFleetError(''); } })
      .catch(error => { if (!abort.signal.aborted) setFleetError(message(error)); });
    return () => abort.abort();
  }, [propertyId, revision, refreshVersion]);
  useEffect(() => {
    const abort = new AbortController();
    request<typeof opsPolicy>(`/properties/${propertyId}/cases/operations-policy`, { signal: abort.signal })
      .then(value => { if (!abort.signal.aborted && value) { setOpsPolicy(value); setOpsRecipients((value.severity_routes.HIGH || []).join(', ')); setCriticalRecipients((value.severity_routes.CRITICAL || []).join(', ')); setBreachRecipients(value.breach_recipients.join(', ')); setDispatchCapabilities(value.camera_auto_dispatch_required_capabilities.join(', ')); } })
      .catch(error => { if (!abort.signal.aborted) setPolicyMessage(message(error)); });
    return () => abort.abort();
  }, [propertyId, refreshVersion]);
  useEffect(() => {
    const abort = new AbortController();
    request<typeof responseAnalytics>(`/properties/${propertyId}/cases/analytics/response-times`, { signal: abort.signal })
      .then(value => { if (!abort.signal.aborted && value) setResponseAnalytics(value); })
      .catch(() => { if (!abort.signal.aborted) setResponseAnalytics(null); });
    return () => abort.abort();
  }, [propertyId, revision, refreshVersion]);
  async function saveOperationsPolicy(event: FormEvent) {
    event.preventDefault(); if (!opsPolicy || policySaving) return;
    const split = (value: string) => value.split(',').map(item => item.trim()).filter(Boolean);
    setPolicySaving(true); setPolicyMessage('');
    try {
      const updated = await request<typeof opsPolicy>(`/properties/${propertyId}/cases/operations-policy`, { method: 'PUT', body: JSON.stringify({
        ...opsPolicy, severity_routes: { HIGH: split(opsRecipients), CRITICAL: split(criticalRecipients) },
        breach_recipients: split(breachRecipients), camera_auto_dispatch_required_capabilities: split(dispatchCapabilities),
      }) });
      if (updated) { setOpsPolicy(updated); setPolicyMessage('Operations policy saved.'); }
    } catch (error) { setPolicyMessage(message(error)); }
    finally { setPolicySaving(false); }
  }
  const changed = () => { setRevision(value => value + 1); onChanged(); };
  const filterChanged = () => { setPage(1); setLoading(true); };
  return <><section className="incident-panel" aria-label="Response analytics"><h2>Response analytics</h2>
    {responseAnalytics ? <p>Last {responseAnalytics.window_days} days · Acknowledgement average {responseAnalytics.acknowledgement.average_seconds === null ? 'n/a' : `${responseAnalytics.acknowledgement.average_seconds}s`} ({responseAnalytics.acknowledgement.count}) · Marshal acceptance average {responseAnalytics.marshal_acceptance.average_seconds === null ? 'n/a' : `${responseAnalytics.marshal_acceptance.average_seconds}s`} ({responseAnalytics.marshal_acceptance.count}) · SLA breaches {responseAnalytics.sla_breaches}</p> : <p role="status">Response analytics are unavailable.</p>}
  </section><section className="incident-panel" aria-label="Property operations policy"><h2>Alerting, dispatch and response targets</h2>
    {opsPolicy ? <form className="incident-filters" onSubmit={saveOperationsPolicy}>
      <label>HIGH alert recipients<input value={opsRecipients} onChange={event => setOpsRecipients(event.target.value)} placeholder="email:ops@example.com, sms:+15551234567" /></label>
      <label>Additional CRITICAL recipients<input value={criticalRecipients} onChange={event => setCriticalRecipients(event.target.value)} placeholder="voice:+15551234567" /></label>
      <label>SLA breach recipients<input value={breachRecipients} onChange={event => setBreachRecipients(event.target.value)} placeholder="email:supervisor@example.com" /></label>
      <label>Response deadline (seconds)<input type="number" min={30} max={86400} value={opsPolicy.response_deadline_seconds} onChange={event => setOpsPolicy({ ...opsPolicy, response_deadline_seconds: Number(event.target.value) })} /></label>
      <label>Camera auto-dispatch severity<select value={opsPolicy.camera_auto_dispatch_min_severity} onChange={event => setOpsPolicy({ ...opsPolicy, camera_auto_dispatch_min_severity: event.target.value })}>{['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].map(value => <option key={value}>{value}</option>)}</select></label>
      <label>Required responder capabilities<input value={dispatchCapabilities} onChange={event => setDispatchCapabilities(event.target.value)} placeholder="first-aid, fire-response" /></label>
      <label><input type="checkbox" checked={opsPolicy.camera_auto_dispatch_enabled} onChange={event => setOpsPolicy({ ...opsPolicy, camera_auto_dispatch_enabled: event.target.checked })} /> Enable camera auto-dispatch (requires property coordinates)</label>
      <button disabled={policySaving}>{policySaving ? 'Saving…' : 'Save operations policy'}</button>
    </form> : <p role="status">Loading operations policy…</p>}
    {policyMessage && <p role="status">{policyMessage}</p>}
    <p>Recipients use explicit channel prefixes: sms:, voice:, whatsapp:, email:, or emergency:. Live delivery requires configured providers.</p>
  </section><section className="incident-panel" aria-label={t('Marshal fleet', language)}><h2>{t('Marshal fleet', language)}</h2>
    {fleetError && <p role="alert">{fleetError}</p>}{fleet === null && !fleetError && <p role="status">Loading property marshals…</p>}
    {fleet?.length === 0 && <p>No marshal memberships are active for this property.</p>}
    {fleet && <ul className="history-list">{fleet.map(item => <li key={item.marshal_profile_id}>
      <strong>{item.name || `Marshal #${item.marshal_profile_id}`}</strong> · {item.active ? item.available ? 'Available' : item.on_duty ? 'On duty · unavailable or at capacity' : 'Off duty' : 'Inactive'} · {item.verification_status}
      {item.capabilities.length > 0 && <p>Certified here: {item.capabilities.join(', ')}</p>}
      {item.assignments.map(assignment => <p key={assignment.id}>Assignment #{assignment.id} · {assignment.status}{assignment.team_key ? ` · Team ${assignment.team_key.slice(0, 8)}` : ''}</p>)}
      {item.current_location && <small>Last reported: {item.current_location.latitude.toFixed(5)}, {item.current_location.longitude.toFixed(5)} · {date(item.current_location.updated_at)}</small>}
    </li>)}</ul>}
  </section><div className="incident-layout"><section className="incident-panel"><h2>{t('Incident history', language)}</h2>
    <div className="incident-filters"><label>Source<select aria-label="Source" value={source} onChange={e => { setSource(e.target.value); filterChanged(); }}>
      <option value="">All sources</option><option value="camera">Camera detections</option><option value="reporter">Manual reports</option></select></label>
      <label>Status<select aria-label="Status" value={status} onChange={e => { setStatus(e.target.value); filterChanged(); }}><option value="">All statuses</option>
        {['OPEN', 'ACKNOWLEDGED', 'UNCLASSIFIED', 'RESOLVED', 'DISMISSED', 'CLOSED'].map(item => <option key={item}>{item}</option>)}</select></label>
      <label>Severity<select aria-label="Severity" value={severity} onChange={e => { setSeverity(e.target.value); filterChanged(); }}><option value="">All severities</option>
        {['INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].map(item => <option key={item}>{item}</option>)}</select></label>
      <button onClick={() => { setLoading(true); setRevision(value => value + 1); }}>Refresh incidents</button></div>
    {loading && <p role="status">Loading incidents…</p>}{error && <p role="alert">{error}</p>}
    {!loading && !error && data && <><p>{data.total} matching incidents</p>{!data.items.length && <p>No incidents match these filters.</p>}
      <ul className="incident-list">{data.items.map(item => <li key={item.key}><button aria-pressed={selected?.source === item.source && selected?.source_id === item.source_id} onClick={() => onSelect(item)}>
        <strong>#{item.source_id} · {item.incident_type.replaceAll('_', ' ')}</strong>
        <span className="incident-status">{item.source === 'camera' ? 'Camera detection' : 'Manual report'} · {item.status} · {item.priority}</span>
        <small>{item.recommended_action}</small>
        <small>{date(item.occurred_at)}</small></button></li>)}</ul>
      <Pagination data={data} label="Incidents" onPage={value => { setPage(value); setLoading(true); }} /></>}
  </section>{selected ? <div><button onClick={() => onSelect(null)}>Close incident details</button><OperatorDetail key={`${propertyId}:${selected.source}:${selected.source_id}`} propertyId={propertyId} selected={selected} refreshVersion={refreshVersion + revision} onChanged={changed} /></div>
    : <section className="incident-panel"><p>{t('Select an incident to review its details, evidence, and response.', language)}</p></section>}</div></>;
}
