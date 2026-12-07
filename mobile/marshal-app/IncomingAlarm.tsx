import { useEffect, useState } from 'react';
import { AppState, Pressable, Vibration, View } from 'react-native';
import { LocalizedText as Text } from './localization';
import { setAudioModeAsync, useAudioPlayer, useAudioPlayerStatus } from 'expo-audio';
import { SpeakEmergencyButton } from './localization';
import { theme } from './theme';

export function IncomingAlarm({ offerIds }: { offerIds: number[] }) {
  const player = useAudioPlayer(require('./assets/assignment-alarm.wav'));
  const status = useAudioPlayerStatus(player);
  const [foreground, setForeground] = useState(AppState.currentState === 'active');
  const [muted, setMuted] = useState<number[]>([]);
  const [soundError, setSoundError] = useState(false);
  const audible = foreground && offerIds.some(id => !muted.includes(id));
  useEffect(() => { const sub = AppState.addEventListener('change', value => setForeground(value === 'active')); return () => sub.remove(); }, []);
  useEffect(() => {
    if (!status.isLoaded) return;
    let active = true;
    if (audible) {
      void setAudioModeAsync({ playsInSilentMode: true, shouldPlayInBackground: false, interruptionMode: 'doNotMix' }).then(() => {
        if (!active) return;
        try { player.loop = true; player.volume = 1; player.play(); setSoundError(false); }
        catch { setSoundError(true); }
      }).catch(() => { if (active) setSoundError(true); });
      Vibration.vibrate([0, 450, 250, 450], false);
    } else {
      player.pause();
      Vibration.cancel();
    }
    return () => { active = false; player.pause(); Vibration.cancel(); };
  }, [audible, status.isLoaded, player]);
  if (!offerIds.length) return null;
  return <View accessibilityLiveRegion="assertive" style={{ backgroundColor: '#FFF5DF', borderWidth: 1, borderColor: '#DDC493', padding: 20, borderRadius: 18, gap: 12 }}>
    <Text style={{ color: '#785000', fontSize: 18, fontWeight: '800' }}>New response requested</Text>
    <Text>Acknowledging silences this phone's alarm; it does not accept the assignment. Accept or decline within 5 minutes. Another marshal may accept first.</Text>
    <SpeakEmergencyButton announcement="new_assignment" />
    {soundError && <Text>Audio could not start. Check your phone’s media volume.</Text>}
    <Pressable accessibilityRole="button" accessibilityLabel={audible ? 'Acknowledge and silence assignment alarm' : 'Sound assignment alarm again'} onPress={() => setMuted(audible ? [...new Set([...muted, ...offerIds])] : [])} style={({ pressed }) => ({ padding: 16, minHeight: 52, backgroundColor: theme.surface, borderRadius: 10, opacity: pressed ? .65 : 1 })}><Text style={{ fontWeight: '800' }}>{audible ? 'Acknowledge & silence' : 'Sound alert again'}</Text></Pressable>
  </View>;
}
