import { useRef, useState } from 'react';
import { Alert, View } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import { LocalizedText as Text, LocalizedTextInput as TextInput } from '../localization';
import * as Location from 'expo-location';
import { router } from 'expo-router';
import { api, useAuth } from '../auth/AuthProvider';
import { PrimaryButton } from './PrimaryButton';
import { ui } from './Content';
import { speakEmergency, useLanguage } from '../localization';

type SOSPayload = Parameters<typeof api.triggerSOS>[2];

function ask(title: string, message: string, confirmLabel: string): Promise<boolean> {
  return new Promise(resolve => Alert.alert(title, message, [
    { text: 'Go back', style: 'cancel', onPress: () => resolve(false) },
    { text: confirmLabel, style: 'destructive', onPress: () => resolve(true) },
  ], { cancelable: true, onDismiss: () => resolve(false) }));
}

export function SOSButton() {
  const { propertyId, state } = useAuth();
  const [language] = useLanguage();
  const property = state.profile?.properties.find(item => item.id === propertyId);
  const propertyName = property?.name ?? 'your property';
  const hasSavedLocation = property?.latitude != null && property.longitude != null;
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState('');
  const [error, setError] = useState('');
  const [retryable, setRetryable] = useState(false);
  const [description, setDescription] = useState('');
  const key = useRef<{ property: number; value: string } | null>(null);
  const payload = useRef<SOSPayload | null>(null);
  const locked = useRef(false);
  if (!property || property.role !== 'owner') return null;

  async function captureLocation(): Promise<SOSPayload> {
    setPhase('Checking your current location…');
    try {
      let permission = await Location.getForegroundPermissionsAsync();
      if (!permission.granted) permission = await Location.requestForegroundPermissionsAsync();
      if (!permission.granted) throw new Error('Location permission was not granted.');
      const enabled = await Location.hasServicesEnabledAsync();
      if (!enabled) throw new Error('Location services are turned off.');
      let timeout: ReturnType<typeof setTimeout> | undefined;
      let fix: Location.LocationObject;
      try {
        fix = await Promise.race([
          Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High, mayShowUserSettingsDialog: true }),
          new Promise<never>((_, reject) => { timeout = setTimeout(() => reject(new Error('GPS timeout')), 12000); }),
        ]);
      } finally { if (timeout) clearTimeout(timeout); }
      if (Date.now() - fix.timestamp > 120000 || fix.timestamp > Date.now() + 300000) {
        throw new Error('A fresh GPS fix is unavailable.');
      }
      return {
        device_latitude: fix.coords.latitude,
        device_longitude: fix.coords.longitude,
        ...(fix.coords.accuracy != null ? { device_location_accuracy: fix.coords.accuracy } : {}),
        device_location_recorded_at: new Date(fix.timestamp).toISOString(),
      };
    } catch {
      throw new Error('Your current GPS position is unavailable.');
    }
  }

  async function submit(useSavedLocationOnly = false) {
    if (!propertyId || locked.current) return;
    if (key.current && key.current.property !== propertyId) {
      setError('An earlier SOS request is still awaiting confirmation for another selected property. Switch back to that property and retry it first.');
      return;
    }
    locked.current = true; setBusy(true); setError('');
    if (!key.current) {
      key.current = { property: propertyId, value: `sos-${Date.now()}-${Math.random().toString(36).slice(2)}` };
      payload.current = null;
    }
    try {
      if (!payload.current) {
        if (useSavedLocationOnly) payload.current = { dispatch_location_source: 'property', ...(description.trim() ? { description: description.trim() } : {}) };
        else {
          let gps: SOSPayload | null = null;
          try { gps = await captureLocation(); }
          catch {
            setPhase('');
            if (!hasSavedLocation) {
              key.current = null;
              setError('No saved property location is available, and current GPS could not be obtained. SOS was not sent. Enable location or ask an administrator to save the shop location.');
              setRetryable(false);
              return;
            }
            const proceed = await ask('Current location unavailable',
              'The SOS will use the saved property/shop location only. Continue?', 'Send to saved shop');
            if (!proceed) { key.current = null; return; }
            payload.current = { dispatch_location_source: 'property', ...(description.trim() ? { description: description.trim() } : {}) };
          }
          if (gps) {
            const details = description.trim() ? { description: description.trim() } : {};
            if (hasSavedLocation) payload.current = { ...gps, ...details, dispatch_location_source: 'property' };
            else {
              const accuracy = gps.device_location_accuracy == null ? '' : ` Accuracy is approximately ±${Math.round(gps.device_location_accuracy)} metres.`;
              const proceed = await ask('No saved shop coordinates',
                `Dispatch can use your current GPS position (${gps.device_latitude!.toFixed(5)}, ${gps.device_longitude!.toFixed(5)}) for ${propertyName}.${accuracy} This is your current position, not the shop address.`,
                'Use current GPS');
              if (!proceed) { key.current = null; return; }
              payload.current = { ...gps, ...details, dispatch_location_source: 'reporter' };
            }
          }
        }
      }
      setPhase('Sending emergency request…');
      let deviceId: string | null = null;
      try { deviceId = await SecureStore.getItemAsync('securepulse.device.id'); } catch { /* device bucket is supplemental; account bucket remains active */ }
      const receipt = await api.triggerSOS(propertyId, key.current.value, payload.current ?? undefined, deviceId);
      key.current = null; payload.current = null; setRetryable(false); setPhase('Emergency request received.');
      void speakEmergency('emergency_activated', language);
      router.push({ pathname: '/incidents/[id]', params: { id: String(receipt.id) } });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'SOS could not be confirmed. Retry safely.');
      setRetryable(true); setPhase('Request not confirmed.');
    } finally { locked.current = false; setBusy(false); }
  }

  async function activate() {
    if (!propertyId || locked.current) return;
    const confirmed = await ask('Send emergency SOS?',
      hasSavedLocation
        ? `SecurePulse will create an emergency incident and request dispatch to the saved property/shop location for ${propertyName}.`
        : `No shop coordinates are saved for ${propertyName}. If current GPS is available, you will be asked whether to use it as the dispatch destination.`,
      'Send SOS');
    if (confirmed) await submit();
  }

  return <View style={ui.card} accessibilityLiveRegion="polite">
    <Text style={ui.heading}>Emergency SOS</Text>
    <Text style={ui.text}>{hasSavedLocation
      ? `Dispatch destination: saved property/shop location for ${propertyName}. Your current GPS position is attached separately when available.`
      : `No property/shop coordinates are saved for ${propertyName}. If GPS is available, you must explicitly choose to dispatch to your current position.`}</Text>
    <TextInput accessibilityLabel="Emergency details" accessibilityHint="Optional details for dispatchers and responders" placeholder="Optional: what is happening?" placeholderTextColor="#64748b" multiline maxLength={4000} editable={!busy} value={description} onChangeText={setDescription} style={[ui.input, { minHeight: 72, textAlignVertical: 'top' }]} />
    <PrimaryButton variant="danger" label={busy ? (phase || 'Sending SOS…') : 'EMERGENCY SOS'} disabled={busy || !propertyId} onPress={() => void activate()} />
    {phase ? <Text accessibilityRole="status" style={ui.text}>{phase}</Text> : null}
    {error ? <Text accessibilityRole="alert" style={ui.error}>{error}</Text> : null}
    {retryable && <PrimaryButton label="Retry SOS submission" disabled={busy} onPress={() => void submit(true)} />}
  </View>;
}
