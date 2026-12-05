import { LocalizedText as Text } from '../localization';
import { StyleSheet, View } from 'react-native';
import { SOSButton } from '../components/SOSButton';
import { router } from 'expo-router';
import { useCameras, useEvents, useSummary } from '../api/queries';
import { useAuth } from '../auth/AuthProvider';
import { Screen } from '../components/Screen';
import { InfoCard } from '../components/InfoCard';
import { PrimaryButton } from '../components/PrimaryButton';
import { EventCard, Notice, PropertyBanner, QueryState, ui } from '../components/Content';

export function HomeScreen() {
  const { propertyId } = useAuth();
  const cameras = useCameras(); const events = useEvents(); const summary = useSummary();
  const recent = events.data?.pages[0]?.items.slice(0, 3) ?? [];
  const refreshing = summary.isRefetching || events.isRefetching || cameras.isRefetching;
  const refresh = () => { void Promise.all([summary.refetch(), events.refetch(), cameras.refetch()]); };
  return <Screen refreshing={refreshing} onRefresh={refresh}>
    <Text style={ui.eyebrow}>PROPERTY OPERATIONS</Text>
    <Text style={ui.title}>Your security overview</Text>
    <PropertyBanner />
    <SOSButton />
    <Notice>{summary.data?.security_status === 'attention_required' ? 'Active alerts or incident records need review.'
      : summary.data?.security_status === 'camera_issue' ? 'A camera is offline or disabled.'
      : summary.data?.security_status === 'no_active_incidents' ? 'No active incident records. Camera health is currently verified.'
      : 'Camera monitoring cannot currently be verified.'} An automated detection does not confirm an incident.</Notice>
    <Text style={ui.heading}>Quick actions</Text>
    <View style={styles.actions}>
    <View style={styles.action}><PrimaryButton label="Report incident" onPress={() => router.push('/report')} disabled={!propertyId} /></View>
    <View style={styles.action}>
    <PrimaryButton variant="secondary" label="Alerts" onPress={() => router.push('/alerts')} />
    </View><View style={styles.action}>
    <PrimaryButton variant="secondary" label="My incident reports" onPress={() => router.push('/incidents')} />
    </View>{propertyId !== null && <View style={styles.action}><PrimaryButton variant="secondary" label="Cameras" onPress={() => router.push('/cameras')} /></View>}
    </View>
    <Text style={ui.heading}>At a glance</Text>
    <QueryState query={summary} />
    <View style={styles.metrics}>
    {!summary.isError && summary.data && <>
      <InfoCard label="Registered cameras" value={String(summary.data.camera_count)} detail="Registration does not verify a live connection." />
      <InfoCard label="Connected cameras" value={summary.data.connected_camera_count === null ? 'Unavailable' : String(summary.data.connected_camera_count)} />
      <InfoCard label="Active alerts" value={String(summary.data.active_alert_count)} detail="Operator alerts recorded by the backend." />
      <InfoCard label="Open incident records" value={summary.data.active_incident_count === null ? 'Unverified' : String(summary.data.active_incident_count)} detail="Actionable camera records and your own open reports." />
    </>}
    </View>
    <Text style={ui.heading}>Recent security alerts</Text>
    <QueryState query={events} empty={!recent.length} />
    {!events.isError && recent.map(event => <EventCard key={event.id} event={event} cameraName={cameras.data?.find(c => c.id === event.camera_id)?.name} />)}
    <Text style={ui.heading}>Your workspace</Text>
    <PrimaryButton variant="secondary" label="Profile and properties" onPress={() => router.push('/profile')} />
    <PrimaryButton variant="secondary" label="Settings" onPress={() => router.push('/settings')} />
    <PrimaryButton variant="secondary" label="Refresh overview" disabled={!propertyId || refreshing} onPress={refresh} />
  </Screen>;
}

const styles = StyleSheet.create({
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  action: { flexGrow: 1, flexBasis: '44%', minWidth: 140 },
  metrics: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
});
