import { useRef, useState } from 'react';
import { LocalizedText as Text } from '../localization';
import * as ImagePicker from 'expo-image-picker';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../auth/AuthProvider';
import { PrimaryButton } from './PrimaryButton';
import { ui } from './Content';
export function SOSEvidence({ incidentId }: { incidentId: number }) {
  const [busy, setBusy] = useState(false); const [error, setError] = useState('');
  const pending = useRef<{ uri: string; name: string; type: string; requestId: string } | null>(null);
  const client = useQueryClient();
  async function attach() {
    if (busy) return; setBusy(true); setError('');
    try {
      if (!pending.current) {
        const result = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images', 'videos'], quality: 0.8 });
        if (result.canceled) return;
        const asset = result.assets[0];
        if (!asset) return;
        pending.current = { uri: asset.uri, name: asset.fileName ?? 'SOS evidence', type: asset.mimeType ?? 'image/jpeg', requestId: `sos-evidence-${Date.now()}-${Math.random().toString(36).slice(2)}` };
      }
      await api.uploadIncidentEvidence(incidentId, pending.current);
      pending.current = null;
      await client.invalidateQueries({ queryKey: ['reporter-incident'] });
    } catch (error) { setError(error instanceof Error ? error.message : 'Evidence failed. Retry.'); }
    finally { setBusy(false); }
  }
  return <><PrimaryButton label={busy ? 'Attaching…' : pending.current ? 'Retry SOS evidence upload' : 'Attach SOS photo or video'} disabled={busy} onPress={() => void attach()} />{error ? <Text style={ui.error}>{error}</Text> : null}</>;
}
