import { useState } from 'react';
import { Text } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';
import { randomUUID } from 'expo-crypto';
import { useMutation } from '@tanstack/react-query';
import { useDetail } from '../api/queries';
import { api, queryClient, session, useAuth } from '../auth/AuthProvider';
import { normalizeError } from '../api/client';
import { Screen } from '../components/Screen';
import { PrimaryButton } from '../components/PrimaryButton';
import { Notice, PropertyBanner, QueryState, ui } from '../components/Content';
import { LiveCamera } from '../components/LiveCamera';
import { EventMedia } from '../components/EventMedia';

function useId() { const { id } = useLocalSearchParams<{ id: string }>(); return typeof id === 'string' && /^[1-9]\d*$/.test(id) ? Number(id) : NaN; }
export function AlertDetailScreen() {
  const id = useId();
  const { propertyId, state } = useAuth();
  return <AlertDetail key={`${state.profile?.id}:${propertyId}:${id}`} id={id} />;
}
function AlertDetail({ id }: { id: number }) {
  const { propertyId, state, online } = useAuth();
  const query = useDetail('event', id);
  const event = query.data && 'event_type' in query.data ? query.data : null;
  const [confirmDismiss, setConfirmDismiss] = useState(false);
  const [requestId] = useState(randomUUID);
  const mutation = useMutation({ mutationFn: () => api.falseAlarm(propertyId!, id, requestId),
    onSuccess: result => {
      if (session.snapshot().profile?.id !== state.profile?.id || session.snapshot().token !== state.token) return;
      queryClient.setQueryData(['event', state.profile?.id, propertyId, id], result);
      void queryClient.invalidateQueries({ queryKey: ['events'] });
      void queryClient.invalidateQueries({ queryKey: ['summary'] });
      setConfirmDismiss(false);
    } });
  return <Screen><PropertyBanner />
    {!Number.isSafeInteger(id) ? <Notice>Invalid alert link.</Notice> : <QueryState query={query} />}
    {!query.isError && event && <>
      <Text style={ui.title}>{event.event_type.replaceAll('_', ' ')}</Text>
      <Notice>{event.property_name} · {event.camera_name ?? `Camera #${event.camera_id}`}</Notice>
      <Notice>{new Date(event.timestamp).toLocaleString()}</Notice>
      <Notice>Severity: {event.severity} · Status: {event.status}</Notice>
      <Notice>{event.reason ?? 'No additional details provided.'}</Notice>
      {event.zone && <Notice>Zone: {event.zone}</Notice>}
      <EventMedia event={event} />
      {event.verified_at && <Notice>Decision recorded {new Date(event.verified_at).toLocaleString()} by {event.verified_by}.</Notice>}
      <Notice>Reviewing or dismissing this detection does not notify or dispatch marshals.</Notice>
      {mutation.isError && <Text accessibilityRole="alert" style={ui.error}>{normalizeError(mutation.error).message}</Text>}
      {event.can_verify && <>
        {confirmDismiss ? <>
          <Notice>Confirm this was a false alarm? The original detection will be retained with your decision.</Notice>
          <PrimaryButton label={mutation.isPending ? 'Saving decision…' : 'Confirm false alarm'} disabled={!online || mutation.isPending} onPress={() => mutation.mutate()} />
          <PrimaryButton label="Cancel" variant="secondary" disabled={mutation.isPending} onPress={() => setConfirmDismiss(false)} />
        </> : <PrimaryButton label="False alarm" variant="secondary" disabled={!online || mutation.isPending} onPress={() => setConfirmDismiss(true)} />}
        <PrimaryButton label="Report incident" disabled={!online || mutation.isPending} onPress={() => router.push({ pathname: '/report', params: { eventId: event.id } })} />
      </>}
      <PrimaryButton label="Refresh alert" variant="secondary" disabled={query.isFetching || mutation.isPending} onPress={() => void query.refetch()} />
    </>}
  </Screen>;
}
export function CameraDetailScreen() {
  const id = useId(); const query = useDetail('camera', id);
  const camera = query.data && 'enabled' in query.data ? query.data : null;
  return <Screen><PropertyBanner />
    {!Number.isSafeInteger(id) ? <Notice>Invalid camera link.</Notice> : <QueryState query={query} />}
    {!query.isError && camera && <>
      <Text style={ui.title}>{camera.name}</Text><Notice>{camera.location ?? 'No location provided'}</Notice>
      <Notice>Connection: {camera.connection_status}</Notice>
      {camera.status_observed_at && <Notice>Observed {new Date(camera.status_observed_at).toLocaleTimeString()}</Notice>}
      <LiveCamera camera={camera} />
      <PrimaryButton label="Refresh camera" variant="secondary" disabled={query.isFetching} onPress={() => void query.refetch()} />
    </>}
  </Screen>;
}
