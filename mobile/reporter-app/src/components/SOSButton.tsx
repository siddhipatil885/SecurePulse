import { useRef, useState } from 'react';
import { Text } from 'react-native';
import { router } from 'expo-router';
import { api, useAuth } from '../auth/AuthProvider';
import { PrimaryButton } from './PrimaryButton';
import { ui } from './Content';

export function SOSButton() {
  const { propertyId, state } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const key = useRef<{ property: number; value: string } | null>(null);
  const locked = useRef(false);
  if (!state.profile?.properties.some(p => p.id === propertyId && p.role === 'owner')) return null;
  async function press() {
    if (!propertyId || locked.current) return;
    locked.current = true; setBusy(true); setError('');
    if (key.current?.property !== propertyId) key.current = { property: propertyId, value: `sos-${Date.now()}-${Math.random().toString(36).slice(2)}` };
    try {
      const receipt = await api.triggerSOS(propertyId, key.current.value);
      key.current = null;
      router.push({ pathname: '/incidents/[id]', params: { id: String(receipt.id) } });
    } catch (error) { setError(error instanceof Error ? error.message : 'SOS could not be confirmed. Retry.'); }
    finally { locked.current = false; setBusy(false); }
  }
  return <><PrimaryButton label={busy ? 'Sending SOS…' : 'SOS — dispatch to saved shop location'} disabled={busy || !propertyId} onPress={() => void press()} />
    {error ? <Text accessibilityRole="alert" style={ui.error}>{error}</Text> : null}</>;
}
