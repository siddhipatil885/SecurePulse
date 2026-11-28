import { useEffect, useState } from 'react';
import { Switch, Text, TextInput, View } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';
import { randomUUID } from 'expo-crypto';
import { useMutation } from '@tanstack/react-query';
import { useCameras, useDetail } from '../api/queries';
import { categories, type ReportInput } from '../api/types';
import { normalizeError } from '../api/client';
import { api, queryClient, useAuth } from '../auth/AuthProvider';
import { Screen } from '../components/Screen';
import { PrimaryButton } from '../components/PrimaryButton';
import { Notice, PropertyBanner, QueryState, ui } from '../components/Content';

export function ReportScreen() {
  const { eventId } = useLocalSearchParams<{ eventId?: string }>();
  const { state, propertyId } = useAuth();
  return <ReportForm key={`${state.profile?.id}:${propertyId}:${eventId}`} eventId={eventId} />;
}

function ReportForm({ eventId }: { eventId?: string }) {
  const { state, propertyId, online } = useAuth();
  const owner = state.profile?.properties.find(item => item.id === propertyId)?.role === 'owner';
  const cameras = useCameras();
  const id = eventId && /^[1-9]\d*$/.test(eventId) ? Number(eventId) : NaN;
  const detail = useDetail('event', id);
  const event = detail.data && 'event_type' in detail.data ? detail.data : null;
  const [selectedCamera, setSelectedCamera] = useState<number | null>(null);
  const cameraId = eventId ? event?.camera_id : selectedCamera;
  const [category, setCategory] = useState<ReportInput['category']>('other');
  const [description, setDescription] = useState('');
  const [location, setLocation] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [submitted, setSubmitted] = useState<ReportInput | null>(null);
  const mutation = useMutation({ mutationFn: (body: ReportInput) => api.report(propertyId!, body),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: ['events'] }); void queryClient.invalidateQueries({ queryKey: ['event'] }); void queryClient.invalidateQueries({ queryKey: ['summary'] }); } });
  useEffect(() => {
    const known = cameras.data?.find(camera => camera.id === cameraId)?.location;
    if (known) setLocation(current => current || known);
  }, [cameraId, cameras.data]);
  const valid = !!propertyId && !!cameraId && owner && confirmed && description.trim().length >= 10 && location.trim().length >= 3 && (!eventId || (!!event && event.can_verify));
  const locked = submitted !== null;
  const submit = () => {
    const body = submitted ?? { request_id: randomUUID(), ...(eventId ? { event_id: id } : {}), camera_id: cameraId!, category, description: description.trim(), location: location.trim(), confirmed: true as const };
    setSubmitted(body); mutation.mutate(body);
  };
  return <Screen><Text style={ui.title}>Report an incident</Text><PropertyBanner />
    {!owner ? <Notice>Only a property owner can confirm or submit an incident.</Notice> : mutation.isSuccess ? <>
      <Text style={ui.heading}>Incident #{mutation.data.incident_id}</Text>
      <Notice>Server status: {mutation.data.status}</Notice>
      <Notice>Confirmed {new Date(mutation.data.confirmed_at).toLocaleString()}. No marshal has been dispatched by this app.</Notice>
      <PrimaryButton label="View incident" onPress={() => router.replace({ pathname: '/alerts/[id]', params: { id: mutation.data.incident_id } })} />
    </> : <>
      {eventId && (!Number.isSafeInteger(id) ? <Notice>Invalid detection link.</Notice> : <><QueryState query={detail} /><Notice>Reviewing detection #{id}. Its original record will be preserved.</Notice></>)}
      <QueryState query={cameras} empty={!cameras.data?.length} />
      <Text style={ui.label}>Associated camera</Text>
      {eventId ? <Notice>{event?.camera_name ?? 'Loading camera…'}</Notice> : cameras.data?.map(camera => <PrimaryButton key={camera.id} label={`${selectedCamera === camera.id ? 'Selected: ' : ''}${camera.name}`} variant="secondary" disabled={locked} onPress={() => { setSelectedCamera(camera.id); setLocation(camera.location ?? ''); }} />)}
      <Text style={ui.label}>Incident category</Text>
      {categories.map(item => <PrimaryButton key={item} variant={category === item ? 'primary' : 'secondary'} label={item.replaceAll('_', ' ')} disabled={locked} onPress={() => setCategory(item)} />)}
      <Text style={ui.label}>What happened?</Text>
      <TextInput accessibilityLabel="Incident description" style={ui.input} multiline maxLength={2000} value={description} onChangeText={setDescription} editable={!locked} placeholder="Describe what you observed (at least 10 characters)" />
      <Text style={ui.label}>Confirm the location</Text>
      <TextInput accessibilityLabel="Incident location" style={ui.input} maxLength={500} value={location} onChangeText={setLocation} editable={!locked} placeholder="Building, entrance, or area" />
      <View style={ui.card}><Notice>I have reviewed these details and explicitly confirm this incident. Backend dispatch rules apply after confirmation.</Notice><Switch accessibilityLabel="Confirm incident details" value={confirmed} disabled={locked} onValueChange={setConfirmed} /></View>
      {mutation.isError && <Text accessibilityRole="alert" style={ui.error}>{normalizeError(mutation.error).message} Retry submits the same request to avoid duplicates.</Text>}
      <PrimaryButton label={mutation.isPending ? 'Submitting…' : locked ? 'Retry same report' : 'Confirm and submit incident'} disabled={(!valid && !locked) || !online || mutation.isPending} onPress={submit} />
    </>}
  </Screen>;
}
