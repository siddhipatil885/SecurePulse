import { useEffect, useState } from 'react';
import { ActivityIndicator, AppState, Platform, View } from 'react-native';
import { useIsFocused } from '@react-navigation/native';
import type { Camera } from '../api/types';
import { api, useAuth } from '../auth/AuthProvider';
import { startStream, type Peer, type StreamState } from '../streaming/session';
import { Notice } from './Content';
import { PrimaryButton } from './PrimaryButton';

type NativeRtc = typeof import('react-native-webrtc');

export function LiveCamera({ camera }: { camera: Camera }) {
  const { propertyId, state, online } = useAuth();
  const focused = useIsFocused();
  const [active, setActive] = useState(AppState.currentState === 'active');
  const [rtc, setRtc] = useState<NativeRtc | null>(null);
  const [unsupported, setUnsupported] = useState(false);
  const [streamUrl, setStreamUrl] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<StreamState>('stopped');
  const [attempt, setAttempt] = useState(0);
  const allowed = camera.enabled && camera.connection_status !== 'offline' && camera.connection_status !== 'disabled';
  useEffect(() => {
    const listener = AppState.addEventListener('change', status => setActive(status === 'active'));
    try {
      if (Platform.OS === 'web') throw new Error('Native build required');
      setRtc(require('react-native-webrtc') as NativeRtc);
    } catch { setUnsupported(true); }
    return () => listener.remove();
  }, []);
  useEffect(() => {
    setStreamUrl(null);
    if (!rtc || !allowed || !online || !focused || !active || !propertyId || !state.token) return;
    let disposed = false;
    let generation = 0;
    const stop = startStream(() => {
      const currentGeneration = ++generation;
      setStreamUrl(null);
      const peer = new rtc.RTCPeerConnection({ iceServers: [] });
      const events = peer as unknown as { addEventListener(name: 'track', callback: (event: { streams: InstanceType<NativeRtc['MediaStream']>[]; track: InstanceType<NativeRtc['MediaStreamTrack']> }) => void): void };
      events.addEventListener('track', event => {
        if (!disposed && generation === currentGeneration && peer.connectionState !== 'closed') setStreamUrl((event.streams[0] ?? new rtc.MediaStream([event.track])).toURL());
      });
      return peer as unknown as Peer;
    }, (sdp, signal) => api.webrtc(propertyId, camera.id, sdp, signal), status => {
      if (!disposed) setStreamState(status);
    });
    return () => { disposed = true; stop(); };
  }, [rtc, allowed, online, focused, active, propertyId, state.token, camera.id, attempt]);
  return <View style={{ gap: 12 }}>
    {!allowed ? <Notice>This camera is {camera.connection_status === 'offline' ? 'offline' : 'disabled'}. Refresh its status to try again.</Notice> :
      unsupported ? <Notice>Live video needs the SecurePulse Android or iOS development build. Expo Go does not include WebRTC.</Notice> :
      !online ? <Notice>Live video is paused while you are offline.</Notice> : <>
        {streamUrl && rtc && focused && active && <rtc.RTCView streamURL={streamUrl} objectFit="contain" style={{ height: 240, backgroundColor: '#0f172a' }} />}
        {['connecting', 'reconnecting'].includes(streamState) && <ActivityIndicator accessibilityLabel="Connecting camera" />}
        <Notice>{streamState === 'connected' ? 'Camera connected' : streamState === 'reconnecting' ? 'Connection interrupted. Reconnecting…' : streamState === 'failed' ? 'Unable to connect. Check camera availability and network access.' : 'Connecting to camera…'}</Notice>
        {streamState === 'failed' && <PrimaryButton label="Reconnect stream" onPress={() => setAttempt(value => value + 1)} />}
      </>}
  </View>;
}
