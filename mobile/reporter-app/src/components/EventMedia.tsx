import { useEffect, useMemo, useState } from 'react';
import { AppState, Image, View } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import { useEvent } from 'expo';
import { useVideoPlayer, VideoView } from 'expo-video';
import { api, useAuth } from '../auth/AuthProvider';
import type { SecurityEvent } from '../api/types';
import { Notice } from './Content';
import { PrimaryButton } from './PrimaryButton';

function Clip({ event, propertyId }: { event: SecurityEvent; propertyId: number }) {
  const { state } = useAuth();
  const source = useMemo(() => ({ ...api.mediaSource(propertyId, event.id, 'clip'), useCaching: false, contentType: 'progressive' as const }), [propertyId, event.id, state.token]);
  const player = useVideoPlayer(source);
  const { status } = useEvent(player, 'statusChange', { status: player.status });
  return <View style={{ gap: 8 }}>
    <VideoView player={player} nativeControls allowsPictureInPicture={false} style={{ height: 240 }} />
    {status === 'loading' && <Notice>Loading recorded footage…</Notice>}
    {status === 'error' && <Notice>Recorded footage is unavailable, expired, or access was revoked. Refresh the alert before retrying.</Notice>}
  </View>;
}

export function EventMedia({ event }: { event: SecurityEvent }) {
  const { propertyId, state, online } = useAuth();
  const focused = useIsFocused();
  const [active, setActive] = useState(AppState.currentState === 'active');
  const [imageError, setImageError] = useState(false);
  const [showClip, setShowClip] = useState(false);
  useEffect(() => {
    const listener = AppState.addEventListener('change', value => setActive(value === 'active'));
    return () => listener.remove();
  }, []);
  useEffect(() => { setImageError(false); setShowClip(false); }, [event.id, propertyId, state.token]);
  if (!propertyId || !state.token || !focused || !active || !online) return null;
  return <View style={{ gap: 12 }}>
    {event.has_snapshot ? imageError ? <Notice>The detection snapshot is unavailable or expired.</Notice> :
      <Image accessibilityLabel="Snapshot from this detection" source={{ ...api.mediaSource(propertyId, event.id, 'snapshot'), cache: 'reload' }} resizeMode="contain" onError={() => setImageError(true)} style={{ height: 240 }} /> : <Notice>No detection snapshot is available.</Notice>}
    {event.has_clip ? <>
      <PrimaryButton variant="secondary" label={showClip ? 'Close recorded footage' : 'Review recorded footage'} onPress={() => setShowClip(value => !value)} />
      {showClip && <Clip event={event} propertyId={propertyId} />}
    </> : <Notice>No recorded clip is available for this event.</Notice>}
  </View>;
}
