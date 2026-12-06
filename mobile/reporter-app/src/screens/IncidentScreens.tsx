import { Alert, Image, Pressable, View } from 'react-native';
import { LocalizedText as Text } from '../localization';
import { router, useLocalSearchParams } from 'expo-router';
import { useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useIncident, useIncidents } from '../api/queries';
import { api, useAuth } from '../auth/AuthProvider';
import { serverUrl } from '../config';
import { Screen } from '../components/Screen';
import { PrimaryButton } from '../components/PrimaryButton';
import { Notice, QueryState, ui } from '../components/Content';
import { EvidenceVideo } from '../components/EvidenceVideo';
import { SOSEvidence } from '../components/SOSEvidence';
import { AssignMarshal } from '../components/AssignMarshal';

function idFromRoute(value: string | string[] | undefined) {
  const raw = Array.isArray(value) ? value[0] : value;
  return raw && /^[1-9]\d*$/.test(raw) ? Number(raw) : NaN;
}

export function IncidentDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const incidentId = idFromRoute(id);
  const query = useIncident(incidentId);
  const { state } = useAuth();
  const [mediaUrls, setMediaUrls] = useState<Record<number, string>>({});
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [cancelError, setCancelError] = useState('');
  const cancelKey = useRef<string | null>(null);
  const queryClient = useQueryClient();
  const incident = query.data;
  function mediaFailed(evidenceId: number) {
    setMediaUrls(current => { const next = { ...current }; delete next[evidenceId]; return next; });
    setMediaError('Evidence access expired or the file is unavailable. Request the preview again.');
  }
  async function showEvidence(evidenceId: number) {
    setMediaError(null);
    try {
      const grant = await api.reporterEvidenceAccess(idFromRoute(id), evidenceId);
      if (!serverUrl) throw new Error('Configure the server before viewing evidence.');
      setMediaUrls(current => ({ ...current, [evidenceId]: `${serverUrl}${grant.url}` }));
    } catch (error) {
      setMediaError(error instanceof Error ? error.message : 'Unable to load evidence.');
    }
  }
  async function cancelSOS() {
    if (!incident || cancelBusy) return;
    setCancelBusy(true); setCancelError('');
    cancelKey.current ??= `sos-cancel-${incident.id}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    try {
      await api.cancelSOS(incident.id, cancelKey.current);
      cancelKey.current = null;
      await Promise.all([query.refetch(), queryClient.invalidateQueries({ queryKey: ['reporter-incidents'] })]);
    } catch (error) { setCancelError(error instanceof Error ? error.message : 'SOS cancellation could not be confirmed. Retry.'); }
    finally { setCancelBusy(false); }
  }
  return <Screen refreshing={query.isRefetching} onRefresh={() => { void query.refetch(); }}><Text style={ui.title}>Incident report</Text>
    {!Number.isSafeInteger(incidentId) ? <Notice>Invalid incident link.</Notice> : <QueryState query={query} />}
    <PrimaryButton label="Back to my reports" variant="secondary" onPress={() => router.navigate('/incidents')} />
    {!query.isError && incident && <>
      <Text style={ui.heading}>Report #{incident.id} · {incident.status.replaceAll('_', ' ')}</Text>
      <Notice>{incident.incident_type.replaceAll('_', ' ')}</Notice>
      <Notice>{incident.address ?? `${incident.latitude}, ${incident.longitude}`}</Notice>
      {incident.latitude != null && incident.longitude != null && <Notice>Dispatch destination: {incident.location_source === 'reporter' ? 'reporter current GPS position' : 'saved property/shop location'} ({incident.latitude}, {incident.longitude}){incident.location_source === 'reporter' && incident.location_accuracy != null ? ` · accuracy ±${Math.round(incident.location_accuracy)} m` : ''}.</Notice>}
      {incident.device_latitude != null && incident.device_longitude != null && <Notice>Reporter current position: {incident.device_latitude}, {incident.device_longitude}{incident.device_location_accuracy != null ? ` · accuracy ±${Math.round(incident.device_location_accuracy)} m` : ''}{incident.device_location_recorded_at ? ` · captured ${new Date(incident.device_location_recorded_at).toLocaleString()}` : ''}. {incident.location_source === 'reporter' ? 'This position was explicitly selected as the dispatch destination.' : 'This is supplemental and separate from the property dispatch destination.'}</Notice>}
      {incident.description && <Notice>{incident.description}</Notice>}
      <Notice>Submitted {new Date(incident.created_at).toLocaleString()}</Notice>
      {incident.dispatch && <>
        <Text style={ui.heading}>Response</Text>
        <Notice>Assignment #{incident.dispatch.assignment_id} · {incident.dispatch.status.replaceAll('_', ' ')}{incident.dispatch.marshal_name ? ` · ${incident.dispatch.marshal_name}` : ` · Marshal #${incident.dispatch.marshal_profile_id}`}</Notice>
        {incident.dispatch.status === 'PENDING_REVIEW' && <Notice>Investigation submitted. Waiting for a supervisor decision.</Notice>}
        {incident.dispatch.status === 'INVESTIGATING' && incident.dispatch.timeline?.some(item => item.previous_status === 'PENDING_REVIEW') && <Notice>The supervisor requested further investigation. The marshal is continuing the response.</Notice>}
        {incident.dispatch.status === 'COMPLETED' && <Notice>Supervisor approved the investigation. The response is complete.</Notice>}
        {incident.dispatch.status === 'DECLINED' && <Notice>The responder declined this assignment. Dispatch has been notified.</Notice>}
        {incident.dispatch.status === 'EXPIRED' && <Notice>The assignment offer expired. Dispatch has been notified.</Notice>}
        {incident.dispatch.status === 'CANCELLED' && <Notice>This assignment was cancelled.</Notice>}
      </>}
      {incident.incident_type === 'SOS' && ['RECEIVED', 'OPEN', 'ACKNOWLEDGED'].includes(incident.status) && (!incident.dispatch || incident.dispatch.status === 'OFFERED') && <>
        <PrimaryButton label={cancelBusy ? 'Cancelling SOS…' : 'Cancel SOS'} disabled={cancelBusy} variant="secondary" onPress={() => Alert.alert('Cancel this SOS?', 'This dismisses the SOS and cancels an offer that has not been accepted. If a marshal has accepted, contact dispatch.', [{ text: 'Keep SOS', style: 'cancel' }, { text: 'Cancel SOS', style: 'destructive', onPress: () => void cancelSOS() }])} />
        {cancelError ? <Text accessibilityRole="alert" style={ui.error}>{cancelError}</Text> : null}
      </>}
      <AssignMarshal key={`${incident.property_id}:${incident.id}`} propertyId={incident.property_id} source="reporter" incidentId={incident.id} status={incident.status} destinationLatitude={incident.latitude} destinationLongitude={incident.longitude} destinationAddress={incident.address} />
      <Text style={ui.heading}>Incident timeline</Text>
      {[...incident.timeline.map(item => ({ key: `incident-${item.id}`, occurred_at: item.occurred_at, label: item.message })),
        ...(incident.dispatch?.timeline ?? []).map(item => ({ key: `assignment-${item.id}`, occurred_at: item.occurred_at, label: `Assignment ${item.previous_status ? `${item.previous_status.replaceAll('_', ' ')} to ` : ''}${item.status.replaceAll('_', ' ')}` }))]
        .sort((a, b) => Date.parse(a.occurred_at) - Date.parse(b.occurred_at))
        .map(item => <Notice key={item.key}>{new Date(item.occurred_at).toLocaleString()} · {item.label}</Notice>)}
      <Text style={ui.heading}>Evidence · {incident.evidence.length} item{incident.evidence.length === 1 ? '' : 's'}</Text>
      {incident.incident_type === 'SOS' && <Notice>{incident.evidence.length ? 'Evidence is attached to this incident.' : 'No evidence has been submitted yet.'}</Notice>}
      {incident.incident_type === 'SOS' && <SOSEvidence key={incident.id} incidentId={incident.id} />}
      {incident.evidence.length ? incident.evidence.map(item => <View key={item.id} style={ui.card}>
        <Notice>{item.original_filename} · {Math.ceil(item.byte_size / 1024)} KB</Notice>
        <Pressable accessibilityRole="button" onPress={() => void showEvidence(item.id)}>
          <Text style={ui.text}>{mediaUrls[item.id] ? 'Refresh preview' : item.media_type.startsWith('video/') ? 'View video' : 'View image'}</Text>
        </Pressable>
        {mediaUrls[item.id] && (item.media_type.startsWith('video/')
          ? <EvidenceVideo uri={mediaUrls[item.id]!} token={state.token?.access_token ?? ''} onError={() => mediaFailed(item.id)} />
          : <Image accessibilityLabel={item.original_filename} source={{ uri: mediaUrls[item.id], headers: { Authorization: `Bearer ${state.token?.access_token ?? ''}` } }} style={{ width: '100%', height: 220, borderRadius: 8 }} resizeMode="contain" onError={() => mediaFailed(item.id)} />)}
      </View>) : <Notice>No evidence attached.</Notice>}
      {mediaError && <Text accessibilityRole="alert" style={ui.error}>{mediaError}</Text>}
      {!incident.dispatch && <Notice>No responder assignment has been confirmed.</Notice>}
    </>}
  </Screen>;
}

export function IncidentHistoryScreen() {
  const { propertyId } = useAuth();
  const [status, setStatus] = useState<string | undefined>();
  const incidents = useIncidents(status === 'ASSIGNED' ? { has_active_assignment: 'true' } : { status });
  const items = incidents.data?.pages.flatMap(page => page.items) ?? [];
  return <Screen refreshing={incidents.isRefetching} onRefresh={() => { void incidents.refetch(); }}><Text style={ui.title}>My incident reports</Text>
    <Text style={ui.heading}>Filter by status</Text>
    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
      {[undefined, 'RECEIVED', 'ACKNOWLEDGED', 'ASSIGNED', 'RESOLVED', 'DISMISSED'].map(value => <Pressable key={value ?? 'all'} accessibilityRole="button" accessibilityState={{ selected: status === value }} onPress={() => setStatus(value)} style={ui.card}>
        <Text style={ui.text}>{value === 'ASSIGNED' ? 'With active assignment' : value ? value.replaceAll('_', ' ') : 'All'}</Text>
      </Pressable>)}
    </View>
    <QueryState query={incidents} empty={false} />
    {incidents.isSuccess && !items.length && <>
      <Notice>{status ? 'No reports match this filter.' : 'You have not submitted any reports yet.'}</Notice>
      {status ? <PrimaryButton variant="secondary" label="Clear report filter" onPress={() => setStatus(undefined)} /> :
        propertyId !== null && <PrimaryButton label="Report an incident" onPress={() => router.push('/report')} />}
    </>}
    {items.map(item => <Pressable key={item.id} accessibilityRole="button" accessibilityLabel={`Open incident ${item.id}`} onPress={() => router.push({ pathname: '/incidents/[id]', params: { id: item.id } })} style={ui.card}>
      <Text style={ui.heading}>Report #{item.id}</Text><Text style={ui.text}>{item.incident_type.replaceAll('_', ' ')} · {item.status.replaceAll('_', ' ')}</Text>
    </Pressable>)}
    {incidents.hasNextPage && <PrimaryButton label="Load more" onPress={() => void incidents.fetchNextPage()} disabled={incidents.isFetchingNextPage} />}
  </Screen>;
}
