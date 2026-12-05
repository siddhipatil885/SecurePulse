import { ActivityIndicator, StyleSheet, View } from 'react-native';
import { LocalizedText as Text } from '../localization';
import { router } from 'expo-router';
import { useAuth } from '../auth/AuthProvider';
import { normalizeError } from '../api/client';
import type { SecurityEvent } from '../api/types';
import { PrimaryButton } from './PrimaryButton';
import { theme } from '../theme';

export const ui = StyleSheet.create({
  eyebrow: { color: theme.primary, fontSize: 12, fontWeight: '800', letterSpacing: 1.5, lineHeight: 18 },
  title: { color: theme.text, fontSize: 30, lineHeight: 38, letterSpacing: -0.8, fontWeight: '800' },
  heading: { color: theme.text, fontSize: 20, fontWeight: '700' },
  text: { color: theme.muted, fontSize: 16, lineHeight: 24 },
  link: { color: theme.primary, fontSize: 16, fontWeight: '700', textDecorationLine: 'underline' },
  card: { backgroundColor: theme.surface, borderColor: theme.border, borderWidth: 1, borderRadius: 18, padding: 20, gap: 12 },
  label: { color: theme.text, fontSize: 15, fontWeight: '600' },
  input: { backgroundColor: theme.surface, borderWidth: 1, borderColor: theme.inputBorder, borderRadius: 12, color: theme.text, padding: 16, minHeight: 54, fontSize: 16 },
  error: { color: theme.danger, backgroundColor: theme.dangerSoft, padding: 12, borderRadius: 8 },
});
export function Notice({ children }: { children: React.ReactNode }) { return <Text style={ui.text}>{children}</Text>; }
export function PropertyBanner() {
  const { state, propertyId, online } = useAuth();
  const property = state.profile?.properties.find(item => item.id === propertyId);
  return <View style={[ui.card, { backgroundColor: theme.navy, borderColor: theme.navy }]}>
    <Text style={[ui.eyebrow, { color: '#A8DFD6' }]}>YOUR PROPERTY</Text>
    <Text style={[ui.heading, { color: theme.surface }]}>{property?.name ?? 'No property assigned'}</Text>
    <Text style={[ui.text, { color: '#C3D2E4' }]}>{property ? 'Access: ' + property.role : 'Ask your administrator to assign a property.'}</Text>
    {!online && <Text accessibilityRole="alert" style={ui.error}>You are offline. Displayed data may be out of date.</Text>}
  </View>;
}
export function QueryState({ query, empty }: { query: { isPending: boolean; isError: boolean; error: unknown; fetchStatus: string; refetch: () => unknown }; empty?: boolean }) {
  const { propertyId } = useAuth();
  if (!propertyId) return null;
  if (query.isError) return <View style={ui.card}><Text accessibilityRole="alert" style={ui.error}>{normalizeError(query.error).message}</Text><PrimaryButton label="Retry" onPress={() => { query.refetch(); }} /></View>;
  if (query.fetchStatus === 'paused') return <Notice>Waiting for a network connection.</Notice>;
  if (query.isPending) return <ActivityIndicator accessibilityLabel="Loading" color="#0f766e" />;
  if (empty) return <Notice>No records are available for this property yet.</Notice>;
  return null;
}
export function EventCard({ event, cameraName }: { event: SecurityEvent; cameraName?: string }) {
  return <View style={ui.card}>
    <Text style={ui.heading}>{event.event_type.replaceAll('_', ' ')}</Text>
    <Notice>{cameraName ?? 'Camera #' + event.camera_id} · {event.severity}</Notice>
    <Notice>{new Date(event.timestamp).toLocaleString()} · {event.status}</Notice>
    <PrimaryButton variant="secondary" label="Review alert" onPress={() => router.push({ pathname: '/alerts/[id]', params: { id: event.id } })} />
  </View>;
}
