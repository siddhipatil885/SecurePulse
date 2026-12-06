import { theme } from './theme';
import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, AppState, BackHandler, Linking, Platform, Pressable, RefreshControl, ScrollView, StyleSheet, Switch, View } from 'react-native';
import { LocalizedText as Text, LocalizedTextInput as TextInput } from './localization';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import * as SecureStore from 'expo-secure-store';
import * as Location from 'expo-location';
import * as ImagePicker from 'expo-image-picker';
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import { isRunningInExpoGo } from 'expo';
import { IncomingAlarm } from './IncomingAlarm';
import { Onboarding } from './Onboarding';
import { EvidencePhoto, type Evidence } from './EvidencePhoto';
import { registerMarshalPush, unregisterMarshalPush } from './push';
import { startActiveLocationTracking, stopActiveLocationTracking, startDutyLocationTracking, stopDutyLocationTracking } from './activeLocation';
import { LanguageBoot, LanguagePicker, speakEmergency, useLanguage } from './localization';
import { ApiResponseError, clearOfflineQueue, enqueueOfflineAction, flushOfflineQueue, isRetryableError, loadOfflineQueue, QueueFullError, RetryableRequestError } from './offlineQueue';

type Workspace = { property_id: number; property_name: string; service_area: string | null; on_duty: boolean; available: boolean; verification_status: string; onboarding_required?: boolean; territory?: { property_id: number; property_name: string; primary: boolean }[] };
type TeamMember = { assignment_id: number; marshal_profile_id: number; name: string | null; status: string; role: string | null };
type NearbyMarshal = { marshal_profile_id: number; name: string | null; distance_m: number | null };
type Job = { id: number; property_name: string; cross_property?: boolean; distance_m?: number | null; eta_seconds?: number | null; status: string; version: number; incident_type: string; severity: string | null; description: string | null; address: string | null; latitude: number | null; longitude: number | null; expires_at: string; required_capabilities?: string[]; team_key?: string | null; team_role?: string | null; team?: TeamMember[]; evidence?: Evidence[]; timeline?: { id: number; status: string; note: string | null; at: string }[] };
type ChatMessage = { id: number; sender: string; body: string; created_at: string; mine: boolean };
type Session = { access_token: string; expires_at: string; account_id?: string };
const origin = process.env.EXPO_PUBLIC_SERVER_URL?.trim().replace(/\/+$/, '');
const storageKey = 'securepulse.marshal.session.v1';

function jwtSubject(token: string | null | undefined): string | null {
  if (!token) return null;
  try {
    const parts = token.split('.');
    if (parts.length < 2 || !parts[1]) return null;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    if (typeof atob !== 'function') return null;
    const payload = JSON.parse(atob(padded));
    return typeof payload?.sub === 'string' && payload.sub ? payload.sub : null;
  } catch {
    return null;
  }
}

function sessionAccountId(session: Session | null | undefined, fallbackEmail?: string | null): string | null {
  if (!session) return null;
  return session.account_id || jwtSubject(session.access_token) || (fallbackEmail ? fallbackEmail.trim().toLowerCase() : null);
}
const names: Record<string, string> = { OFFERED: 'New assignment', ACCEPTED: 'Accepted', EN_ROUTE: 'On the way', ON_SCENE: 'Arrived', INVESTIGATING: 'Investigation', PENDING_REVIEW: 'Supervisor review', COMPLETED: 'Closed', DECLINED: 'Declined', EXPIRED: 'Offer expired', CANCELLED: 'Cancelled' };
const steps = ['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW', 'COMPLETED'];
const readable = (value: string) => value.toLowerCase().replace(/_/g, ' ');

function Button({ label, onPress, secondary = false, disabled = false }: { label: string; onPress: () => void; secondary?: boolean; disabled?: boolean }) {
  return <Pressable accessibilityRole="button" accessibilityState={{ disabled }} disabled={disabled} onPress={onPress} style={({ pressed }) => [s.button, secondary && s.secondary, (disabled || pressed) && { opacity: .5 }]}><Text style={[s.buttonText, secondary && { color: theme.text }]}>{label}</Text></Pressable>;
}

export default function App() {
  return <SafeAreaProvider><LanguageBoot /><SafeAreaView style={s.safe}><StatusBar style="dark" /><Marshal /></SafeAreaView></SafeAreaProvider>;
}

function Marshal() {
  const [language] = useLanguage();
  const [session, setSession] = useState<Session | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsLoaded, setJobsLoaded] = useState(false);
  const [history, setHistory] = useState<Job[]>([]);
  const [historyPage, setHistoryPage] = useState(1);
  const [moreHistory, setMoreHistory] = useState(false);
  const [selected, setSelected] = useState<Job | null>(null);
  const [tab, setTab] = useState<'jobs' | 'history' | 'account'>('jobs');
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [drafts, setDrafts] = useState<Record<number, Partial<Record<'note' | 'reviewSummary' | 'teamRole' | 'chatDraft', string>>>>({});
  const draft = selected ? drafts[selected.id] : undefined;
  const { note = '', reviewSummary = '', teamRole = '', chatDraft = '' } = draft ?? {};
  function updateDraft(field: 'note' | 'reviewSummary' | 'teamRole' | 'chatDraft', value: string | ((previous: string) => string)) {
    if (!selected || tokenRef.current !== session?.access_token) return;
    const id = selected.id;
    setDrafts(current => ({ ...current, [id]: { ...current[id],
      [field]: typeof value === 'function' ? value(current[id]?.[field] ?? '') : value } }));
  }
  const setNote = (value: string) => updateDraft('note', value);
  const setReviewSummary = (value: string) => updateDraft('reviewSummary', value);
  const setTeamRole = (value: string) => updateDraft('teamRole', value);
  const setChatDraft = (value: string | ((previous: string) => string)) => updateDraft('chatDraft', value);
  const [nearby, setNearby] = useState<NearbyMarshal[]>([]);
  const [selectedBackups, setSelectedBackups] = useState<number[]>([]);
  const [chat, setChat] = useState<ChatMessage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [synced, setSynced] = useState<string | null>(null);
  const [trackingMessage, setTrackingMessage] = useState<string | null>(null);
  const [pushMessage, setPushMessage] = useState<string | null>(null);
  const [queuedCount, setQueuedCount] = useState(0);
  const [queueNotice, setQueueNotice] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());
  const tokenRef = useRef<string | null>(null);
  const accountIdRef = useRef<string | null>(null);
  const dutyRef = useRef(false);
  const generation = useRef(0);
  const selectedRef = useRef<number | null>(null);
  const selectionRevision = useRef(0);
  const actionInProgress = useRef(false);
  const historyPageRef = useRef(1);
  const refreshRevision = useRef(0);
  const spokenNotificationIds = useRef(new Set<string>());
  tokenRef.current = session?.access_token ?? null;
  accountIdRef.current = sessionAccountId(session);
  selectedRef.current = selected?.id ?? null;
  historyPageRef.current = historyPage;

  async function expireSession() {
    generation.current++; dutyRef.current = false;
    tokenRef.current = null;
    accountIdRef.current = null;
    selectedRef.current = null;
    setHistoryPage(1); setMoreHistory(false); setTab('jobs'); setShowOnboarding(false);
    setNearby([]); setSelectedBackups([]); setDrafts({}); setChat([]); setPushMessage(null); setSyncError(null);
    setQueuedCount(0); setQueueNotice(null);
    await stopActiveLocationTracking().catch(() => undefined);
    setSession(null); setWorkspace(null); setJobs([]); setJobsLoaded(false); setHistory([]); setSelected(null); setSynced(null);
    await SecureStore.deleteItemAsync(storageKey);
  }

  async function clearSession() {
    const currentAccountId = accountIdRef.current;
    if (origin && currentAccountId) {
      await clearOfflineQueue(origin, currentAccountId).catch(() => undefined);
    }
    await expireSession();
  }

  async function request(path: string, body?: unknown, token = tokenRef.current, method?: string) {
    if (!origin || !/^https?:\/\//.test(origin)) throw new Error('Configure the marshal app server address before signing in.');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(`${origin}/api/v1/${path}`, { method: method ?? (body === undefined ? 'GET' : 'POST'), headers: { Accept: 'application/json', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal });
      if (response.status === 401) { if (token && token === tokenRef.current) await expireSession(); throw new ApiResponseError('Please sign in again.', 401); }
      if (!response.ok) { const result = await response.json().catch(() => null); throw new ApiResponseError(result?.error?.message ?? 'Unable to complete this action. Refresh and try again.', response.status); }
      return response.status === 204 ? null : response.json();
    } catch (e) {
      if (e instanceof Error && (e.name === 'AbortError' || e.message === 'Network request failed' || e.message === 'Failed to fetch')) throw new RetryableRequestError('Connection lost. Reconnect and refresh before retrying.');
      throw e;
    } finally { clearTimeout(timeout); }
  }

  async function refresh() {
    const current = generation.current;
    const revision = ++refreshRevision.current;
    const [nextWorkspace, active, past] = await Promise.all([request('marshal/workspace'), request('marshal/assignments'), request('marshal/assignments?history=true')]);
    if (current !== generation.current || revision !== refreshRevision.current) return;
    dutyRef.current = nextWorkspace.on_duty && nextWorkspace.available;
    setWorkspace(nextWorkspace); setJobs(active.items); setJobsLoaded(true);
    setHistory(previous => historyPageRef.current > 1
      ? [...past.items, ...previous.filter(job => !past.items.some((latest: Job) => latest.id === job.id))]
      : past.items);
    if (historyPageRef.current === 1) setMoreHistory(past.items.length === 20);
    setSynced(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    const id = selectedRef.current;
    if (id !== null) {
      try {
        const detail = await request(`marshal/assignments/${id}`);
        if (current === generation.current && revision === refreshRevision.current && selectedRef.current === id) setSelected(detail);
      } catch (error) {
        if (current !== generation.current || revision !== refreshRevision.current || selectedRef.current !== id) return;
        if (!(error instanceof ApiResponseError) || ![403, 404].includes(error.status)) throw error;
        selectAssignment(null);
        setError('This assignment is no longer available. Choose another response from the list.');
      }
    }
    if (current === generation.current && revision === refreshRevision.current) setSyncError(null);
    return nextWorkspace as Workspace;
  }

  async function run(action: () => Promise<unknown>) {
    if (actionInProgress.current) return;
    actionInProgress.current = true;
    setBusy(true); setError(null);
    try { await action(); } catch (e) { setError(e instanceof Error ? e.message : 'Please try again.'); }
    finally { actionInProgress.current = false; setBusy(false); }
  }

  function selectAssignment(job: Job | null) {
    selectionRevision.current++;
    if (selectedRef.current !== job?.id) {
      setNearby([]); setSelectedBackups([]); setChat([]);
    }
    selectedRef.current = job?.id ?? null;
    setSelected(job);
  }

  useEffect(() => {
    if (!session || showOnboarding) return;
    const subscription = BackHandler.addEventListener('hardwareBackPress', () => {
      if (busy) return true;
      if (selectedRef.current !== null) { selectAssignment(null); return true; }
      if (tab !== 'jobs') { setTab('jobs'); return true; }
      return false;
    });
    return () => subscription.remove();
  }, [session, showOnboarding, busy, tab]);

  async function retryQueued(force = false) {
    const accountId = accountIdRef.current;
    const token = tokenRef.current;
    const currentGeneration = generation.current;
    if (!origin || !token || !accountId) return;
    const result = await flushOfflineQueue({
      origin,
      accountId,
      force,
      send: (path, body, method) => {
        if (generation.current !== currentGeneration || tokenRef.current !== token) {
          throw new ApiResponseError('Sign in to sync pending offline updates.', 401);
        }
        return request(path, body, token, method);
      },
    });
    if (generation.current !== currentGeneration) return;
    if (result.unauthorized) {
      setError('Session expired. Sign in with the same account to sync pending offline updates.');
      return;
    }
    setQueuedCount(result.remaining);
    if (result.dropped.length > 0) {
      setError(result.dropped.map(item => item.reason).join(' '));
    }
    if (result.flushed > 0) {
      setQueueNotice(
        result.remaining > 0
          ? `Synced ${result.flushed} queued update(s); ${result.remaining} remaining.`
          : `Synced ${result.flushed} queued update(s).`,
      );
      await refresh().catch(() => undefined);
    } else if (result.remaining === 0 && result.dropped.length === 0) {
      setQueueNotice(null);
    }
  }

  async function sendOrQueue(path: string, body: unknown, label: string, method: 'POST' | 'PUT' = 'POST') {
    const accountId = accountIdRef.current;
    const currentGeneration = generation.current;
    try {
      await request(path, body, undefined, method);
      return false;
    } catch (e) {
      if (e instanceof QueueFullError) throw e;
      if (origin && accountId && generation.current === currentGeneration && isRetryableError(e)) {
        const next = await enqueueOfflineAction({ origin, accountId, path, method, body, label });
        if (generation.current !== currentGeneration) return true;
        setQueuedCount(next.length);
        setQueueNotice(`Connection lost. Saved "${label}" to offline retry queue (${next.length} pending).`);
        return true;
      }
      throw e;
    }
  }

  useEffect(() => { void (async () => {
    try {
      const saved = await SecureStore.getItemAsync(storageKey);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed.origin === origin && Date.parse(parsed.session.expires_at) > Date.now()) {
          const fresh: Workspace = await request('marshal/workspace', undefined, parsed.session.access_token);
          dutyRef.current = fresh.on_duty && fresh.available;
          setWorkspace(fresh);
          const restoredSession: Session = {
            ...parsed.session,
            account_id: sessionAccountId(parsed.session, parsed.accountEmail) ?? undefined,
          };
          setSession(restoredSession);
          const restoredAccountId = sessionAccountId(restoredSession, parsed.accountEmail);
          if (origin && restoredAccountId) {
            const pendingQueue = await loadOfflineQueue(origin, restoredAccountId);
            setQueuedCount(pendingQueue.length);
            if (pendingQueue.length > 0) {
              setQueueNotice(`${pendingQueue.length} offline update(s) waiting to sync.`);
            }
          }
        } else await SecureStore.deleteItemAsync(storageKey);
      }
    } catch { setError('Connect to the server and sign in to restore your session.'); }
    finally { setRestoring(false); }
  })(); }, []);

  useEffect(() => {
    if (!session) return;
    let active = true;
    const poll = async () => {
      if (!active || AppState.currentState !== 'active') return;
      if (Date.parse(session.expires_at) <= Date.now()) { await expireSession(); return; }
      try {
        await retryQueued(false);
        const fresh = await refresh();
        if (active && dutyRef.current && fresh?.on_duty && fresh.available) {
          const payload: Record<string, unknown> = { property_id: fresh.property_id, on_duty: fresh.on_duty, available: fresh.available };
          try {
            const permission = await Location.getForegroundPermissionsAsync();
            if (permission.granted) {
              const point = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
              payload.latitude = point.coords.latitude; payload.longitude = point.coords.longitude;
              payload.accuracy_m = point.coords.accuracy;
              payload.captured_at = new Date(point.timestamp).toISOString();
            }
          } catch { /* Keep duty alive; fresh location is optional when the phone cannot get a fix. */ }
          await request('dispatch/marshal/availability', payload, undefined, 'PUT');
        }
      } catch (e) { if (active) setSyncError(e instanceof Error ? e.message : 'Unable to refresh assignments.'); }
    };
    void poll();
    const timer = setInterval(() => { void poll(); }, 10000);
    const listener = AppState.addEventListener('change', state => { if (state === 'active') void poll(); });
    return () => { active = false; clearInterval(timer); listener.remove(); };
  }, [session, workspace?.property_id]);

  useEffect(() => {
    if (!session || !origin) return;
    if (isRunningInExpoGo() || Constants.appOwnership === 'expo' || Constants.executionEnvironment === 'storeClient') {
      setPushMessage('Remote assignment alerts need the SecurePulse development build; Expo Go cannot receive them.');
      return;
    }
    let active = true;
    void registerMarshalPush(origin, session.access_token)
      .then(() => { if (active) setPushMessage('Urgent assignment alerts are enabled on this phone.'); })
      .catch(error => { if (active) setPushMessage(error instanceof Error ? error.message : 'Assignment alerts could not be enabled.'); });
    const refreshFromNotification = () => {
      if (active && tokenRef.current === session.access_token) void refresh().catch(() => undefined);
    };
    const tokenRefresh = Notifications.addPushTokenListener(() => {
      void registerMarshalPush(origin, session.access_token)
        .then(() => active && setPushMessage('Assignment alert registration refreshed.'))
        .catch(error => active && setPushMessage(error instanceof Error ? error.message : 'Assignment alert registration could not be refreshed.'));
    });
    const handleResponse = (response: Notifications.NotificationResponse) => {
      const assignmentId = Number(response.notification.request.content.data?.assignment_id);
      if (!Number.isSafeInteger(assignmentId) || assignmentId <= 0) { refreshFromNotification(); return; }
      void (async () => {
        const navigation = ++selectionRevision.current;
        try {
          const detail = await request(`marshal/assignments/${assignmentId}`);
          if (!active || tokenRef.current !== session.access_token || navigation !== selectionRevision.current) return;
          selectAssignment(detail); setTab('jobs'); setShowOnboarding(false);
          await refresh();
        } catch { refreshFromNotification(); }
      })();
    };
    const received = Notifications.addNotificationReceivedListener(notification => {
      refreshFromNotification();
      const data = notification.request.content.data;
      const identifier = notification.request.identifier;
      if (data?.notification_type === 'marshal_assignment' && !spokenNotificationIds.current.has(identifier)) {
        spokenNotificationIds.current.add(identifier);
        void speakEmergency('new_assignment', language);
      }
    });
    const response = Notifications.addNotificationResponseReceivedListener(handleResponse);
    void Notifications.getLastNotificationResponseAsync().then(last => {
      if (active && last) { handleResponse(last); return Notifications.clearLastNotificationResponseAsync(); }
    }).catch(() => undefined);
    return () => { active = false; tokenRefresh.remove(); received.remove(); response.remove(); };
  }, [session, language]);

  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);

  const activeJob = jobs.find(job => ['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING'].includes(job.status));
  useEffect(() => {
    let active = true;
    if (!session || !origin || !workspace?.on_duty || activeJob) {
      void stopDutyLocationTracking().catch(() => undefined);
      return () => { active = false; };
    }
    void startDutyLocationTracking({ origin, token: session.access_token, propertyId: workspace.property_id })
      .then(background => {
        if (!active) return;
        setTrackingMessage(background
          ? 'On duty. SecurePulse refreshes your dispatch location in the background.'
          : 'On duty. Location updates work while this app is open; enable background location for dispatch away from the app.');
      })
      .catch(() => { if (active) setTrackingMessage('On duty. Keep the app open to refresh your dispatch location.'); });
    return () => { active = false; void stopDutyLocationTracking().catch(() => undefined); };
  }, [session, workspace?.property_id, workspace?.on_duty, activeJob?.id]);

  useEffect(() => {
    let active = true;
    if (!session || !origin) {
      void stopActiveLocationTracking().catch(() => undefined);
      return () => { active = false; };
    }
    if (!activeJob) {
      if (jobsLoaded) void stopActiveLocationTracking().catch(() => undefined);
      return () => { active = false; };
    }
    let foregroundSubscription: Location.LocationSubscription | null = null;
    void startActiveLocationTracking({ origin, token: session.access_token, assignmentId: activeJob.id })
      .then(async result => {
        if (!active) return;
        setTrackingMessage(result.background ? 'Background location enabled. Requesting updates every five seconds; phone settings and signal can delay delivery.' : 'Foreground tracking only. Keep the app open; enable background location in phone settings for continuous sharing.');
        if (result.background) return;
        const subscription = await Location.watchPositionAsync(
          { accuracy: Location.Accuracy.High, timeInterval: 5000, distanceInterval: 0 },
          location => {
            if (!active || Date.now() - location.timestamp > 30000 || location.timestamp > Date.now() + 5000) return;
            void request(`marshal/assignments/${activeJob.id}/location`, {
              latitude: location.coords.latitude, longitude: location.coords.longitude,
              captured_at: new Date(location.timestamp).toISOString(),
              accuracy_m: location.coords.accuracy,
              heading: location.coords.heading !== null && location.coords.heading >= 0 ? location.coords.heading : null,
              speed_mps: location.coords.speed !== null && location.coords.speed >= 0 ? location.coords.speed : null,
            }).catch(() => undefined);
          },
        );
        if (active) foregroundSubscription = subscription;
        else subscription.remove();
      })
      .catch(error => { if (active) setError(error instanceof Error ? error.message : 'Unable to start assignment location sharing.'); });
    return () => { active = false; foregroundSubscription?.remove(); void stopActiveLocationTracking().catch(() => undefined); };
  }, [session, activeJob?.id, jobsLoaded]);

  useEffect(() => {
    setChat([]);
  }, [session, selected?.id]);

  useEffect(() => {
    if (!session || !selected || !['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(selected.status)) { setChat([]); return; }
    let alive = true;
    const poll = async () => {
      try {
        const result = await request(`marshal/assignments/${selected.id}/messages`);
        if (alive) setChat((current: ChatMessage[]) => {
          const byId = new Map(current.map(message => [message.id, message]));
          result.items.forEach((message: ChatMessage) => byId.set(message.id, message));
          return [...byId.values()].sort((a, b) => a.id - b.id).slice(-100);
        });
      } catch { /* the main assignment refresh reports connection issues */ }
    };
    void poll(); const timer = setInterval(() => { if (AppState.currentState === 'active') void poll(); }, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, [session, selected?.id, selected?.status]);

  async function signIn() {
    const normalizedEmail = email.trim().toLowerCase();
    const rawSession = await request('auth/login', { email: normalizedEmail, password }, null);
    const next: Session = {
      ...rawSession,
      account_id: sessionAccountId(rawSession, normalizedEmail) ?? normalizedEmail,
    };
    const nextWorkspace: Workspace = await request('marshal/workspace', undefined, next.access_token);
    await request('reporter/language', { language }, next.access_token, 'PUT').catch(() => undefined);
    await SecureStore.setItemAsync(storageKey, JSON.stringify({ origin, session: next, accountEmail: normalizedEmail }));
    generation.current++; setWorkspace(nextWorkspace); setSession(next); setPassword('');
    if (origin && next.account_id) {
      const pendingQueue = await loadOfflineQueue(origin, next.account_id);
      setQueuedCount(pendingQueue.length);
      setQueueNotice(pendingQueue.length > 0 ? `${pendingQueue.length} offline update(s) waiting to sync.` : null);
    }
  }

  async function duty(enabled: boolean) {
    if (!workspace) return;
    if (enabled) {
      const permission = await Location.requestForegroundPermissionsAsync();
      if (!permission.granted) setTrackingMessage('Location is off. You can go on duty, but dispatch distance ranking needs location access.');
      else setTrackingMessage('Location updates support distance and ETA while you are on duty.');
    }
    await request('dispatch/marshal/availability', { property_id: workspace.property_id, on_duty: enabled, available: enabled }, undefined, 'PUT');
    if (!enabled) await stopDutyLocationTracking().catch(() => undefined);
    dutyRef.current = enabled; await refresh();
  }

  async function submitInvestigation() {
    if (!selected || reviewSummary.trim().length < 10) return;
    await request(`dispatch/offers/${selected.id}/progress`, {
      expected_version: selected.version,
      status: 'PENDING_REVIEW',
      review_summary: reviewSummary.trim(),
    });
    setReviewSummary('');
    await refresh();
  }

  async function open(job: Job) {
    const navigation = ++selectionRevision.current;
    const current = generation.current;
    const detail = await request(`marshal/assignments/${job.id}`);
    if (current === generation.current && navigation === selectionRevision.current) selectAssignment(detail);
  }

  async function update(action: string) {
    if (!selected) return;
    let queued = false;
    try {
      queued = await sendOrQueue(
        `dispatch/offers/${selected.id}/${action === 'accept' || action === 'decline' ? action : 'progress'}`,
        { expected_version: selected.version, ...(!['accept', 'decline'].includes(action) ? { status: action } : {}) },
        names[action] ?? readable(action),
      );
    } finally {
      if (!queued) await refresh();
    }
  }

  async function saveNote() {
    if (!selected || !note.trim()) return;
    const clientRequestId = `note-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
    const queued = await sendOrQueue(
      `marshal/assignments/${selected.id}/notes`,
      { text: note.trim(), expected_version: selected.version, client_request_id: clientRequestId },
      'Response note',
    );
    setNote('');
    if (!queued) await refresh();
  }

  async function captureEvidence(kind: 'photo' | 'video' | 'library') {
    if (!selected || !origin) return;
    const permission = kind === 'library' ? await ImagePicker.requestMediaLibraryPermissionsAsync() : await ImagePicker.requestCameraPermissionsAsync();
    if (!permission.granted) throw new Error('Allow camera or photo-library access to attach evidence.');
    const options: ImagePicker.ImagePickerOptions = { mediaTypes: kind === 'photo' ? ['images'] : kind === 'video' ? ['videos'] : ['images', 'videos'], quality: .8, ...(kind === 'video' ? { videoMaxDuration: 60 } : {}) };
    const result = kind === 'library' ? await ImagePicker.launchImageLibraryAsync(options) : await ImagePicker.launchCameraAsync(options);
    if (result.canceled || !result.assets[0]) return;
    const asset = result.assets[0];
    const filename = asset.fileName || asset.uri.split('/').pop() || `field-${Date.now()}`;
    const type = asset.mimeType || (filename.toLowerCase().endsWith('.png') ? 'image/png' : filename.toLowerCase().match(/\.(mp4|mov)$/) ? 'video/mp4' : 'image/jpeg');
    const form = new FormData();
    form.append('file', { uri: asset.uri, name: filename, type } as any);
    const response = await fetch(`${origin}/api/v1/marshal/assignments/${selected.id}/evidence`, {
      method: 'POST', headers: { Accept: 'application/json', Authorization: `Bearer ${tokenRef.current}`, 'X-Idempotency-Key': `field-${selected.id}-${Date.now()}-${Math.random().toString(36).slice(2, 12)}` }, body: form,
    });
    if (response.status === 401) { await expireSession(); throw new Error('Please sign in again.'); }
    if (!response.ok) { const body = await response.json().catch(() => null); throw new Error(body?.error?.message || 'Evidence could not be uploaded.'); }
    await refresh();
  }

  async function sendChat() {
    if (!selected || !chatDraft.trim()) return;
    const body = chatDraft.trim();
    const queued = await sendOrQueue(
      `marshal/assignments/${selected.id}/messages`,
      { body, client_message_id: `msg-${Date.now()}-${Math.random().toString(36).slice(2, 12)}` },
      'Incident message',
    );
    setChatDraft(current => current.trim() === body ? '' : current);
    if (queued || selectedRef.current !== selected.id) return;
    const result = await request(`marshal/assignments/${selected.id}/messages`);
    if (selectedRef.current === selected.id) setChat(result.items);
  }

  async function findNearby() {
    if (!selected) return;
    const result = await request(`marshal/assignments/${selected.id}/nearby`);
    if (result.location_required) throw new Error('Wait for your active-job location to refresh, then search again.');
    if (selectedRef.current === selected.id) setNearby(result.items);
  }

  async function requestBackup() {
    if (!selected || selectedBackups.length === 0) return;
    await request(`marshal/assignments/${selected.id}/backup`, {
      marshal_profile_ids: selectedBackups,
      idempotency_key: `backup-${selected.id}-${Date.now()}`,
    });
    setNearby([]); setSelectedBackups([]); await refresh();
  }

  async function assignTeamRole(member: TeamMember) {
    if (!selected || !teamRole.trim()) return;
    await request(`marshal/assignments/${selected.id}/team/${member.assignment_id}/role`, { role: teamRole.trim() }, undefined, 'PUT');
    setTeamRole(''); await refresh();
  }

  async function navigate() {
    if (!selected) return;
    const destination = selected.latitude !== null && selected.longitude !== null ? `${selected.latitude},${selected.longitude}` : selected.address;
    if (!destination) throw new Error('No verified destination is available. Contact your dispatcher.');
    await Linking.openURL(`https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(destination)}&travelmode=driving`);
  }

  async function signOut() {
    let remoteFailed = false;
    try { if (origin && session) await unregisterMarshalPush(origin, session.access_token); } catch { remoteFailed = true; }
    try { if (workspace) await duty(false); } catch { remoteFailed = true; }
    try { await request('auth/logout', {}); } catch { remoteFailed = true; }
    finally { await clearSession(); }
    if (remoteFailed) setError('Signed out on this phone. Connect to the server to confirm remote sign-out; your duty eligibility expires after five minutes without an update.');
  }

  const serverConfigured = !!origin && /^https?:\/\//.test(origin);
  const errorNotice = error && <View accessibilityRole="alert" style={s.error}><Text style={s.errorText}>{error}</Text></View>;
  if (restoring) return <View style={s.center}><ActivityIndicator color={theme.primary} /><Text style={s.muted}>Restoring your session…</Text></View>;
  if (!session) return <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.login}>
    <View style={s.logo}><Text style={s.logoText}>SP</Text></View><Text style={s.eyebrow}>SECUREPULSE • RESPONSE PARTNER</Text>
    <LanguagePicker />
    <Text accessibilityRole="header" style={s.hero}>Marshal sign in</Text>
    <View style={s.card}><Text style={s.muted}>Use the account provided by your dispatcher.</Text>
      {!serverConfigured && <Text accessibilityRole="alert" style={s.errorText}>Configure the marshal app server address before signing in.</Text>}
      <Text style={s.label}>Email address</Text><TextInput style={s.input} accessibilityLabel="Email address" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" autoComplete="email" />
      <Text style={s.label}>Password</Text><TextInput style={s.input} accessibilityLabel="Password" value={password} onChangeText={setPassword} secureTextEntry autoComplete="current-password" />
      {errorNotice}<Button label={busy ? 'Signing in…' : 'Sign in'} disabled={!serverConfigured || busy || !email.trim() || !password} onPress={() => void run(signIn)} />
    </View>
  </ScrollView>;

  const pending = jobs.filter(job => job.status === 'OFFERED');
  const active = jobs.filter(job => job.status !== 'OFFERED');
  const needsApproval = !!workspace && workspace.onboarding_required !== false && workspace.verification_status !== 'APPROVED';
  return <View style={{ flex: 1 }}>
    <IncomingAlarm offerIds={pending.filter(job => Date.parse(job.expires_at) > now).map(job => job.id)} />
    {showOnboarding && workspace && origin ? <Onboarding status={workspace.verification_status} origin={origin} token={session.access_token}
      request={request} refresh={refresh} signOut={signOut} close={() => setShowOnboarding(false)}
      unauthorized={async failedToken => { if (failedToken === tokenRef.current) await expireSession(); }} /> : <>
    <ScrollView key={selected ? selected.id : tab} keyboardShouldPersistTaps="handled" contentContainerStyle={s.content} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => { setRefreshing(true); void run(refresh).finally(() => setRefreshing(false)); }} />}>
    <View><Text style={s.eyebrow}>SECUREPULSE MARSHAL</Text><Text accessibilityRole="header" style={s.title}>{selected ? 'Your response' : tab === 'history' ? 'Past responses' : tab === 'account' ? 'My coverage' : 'Jobs'}</Text></View>
    <Text style={s.muted}>{workspace?.service_area || workspace?.property_name || 'Connecting…'}{synced ? ` · Updated ${synced}` : ''}</Text>
    {(queuedCount > 0 || queueNotice) && (
      <View style={s.card}>
        <Text style={s.label}>OFFLINE RETRY QUEUE</Text>
        <Text style={s.body}>{queueNotice || `${queuedCount} update(s) queued for retry.`}</Text>
        {queuedCount > 0 && <Button secondary label="Retry queued updates" disabled={busy} onPress={() => void run(() => retryQueued(true))} />}
      </View>
    )}
    {errorNotice}
    {syncError && <View style={s.card}><Text accessibilityRole="alert" style={s.errorText}>{syncError}</Text>
      <Button secondary label="Retry connection" disabled={busy} onPress={() => void run(refresh)} /></View>}
    {selected ? <>
      <Button secondary label={tab === 'history' ? 'Back to history' : 'Back to jobs'} disabled={busy} onPress={() => selectAssignment(null)} />
      <View style={s.darkCard}><Text style={s.darkEyebrow}>RESPONSE #{selected.id}</Text><Text style={s.whiteTitle}>{readable(selected.incident_type)}</Text><Text style={s.white}>{selected.property_name}{selected.cross_property ? ' · Cross-property emergency' : ''}</Text><Text style={s.pill}>{names[selected.status] ?? selected.status}</Text></View>
      {selected.status === 'OFFERED' && <View style={s.card}><Text style={s.title}>{readable(selected.incident_type)} emergency offer</Text>{selected.cross_property && <Text style={s.tag}>CROSS-PROPERTY ASSIGNMENT</Text>}<Text style={s.body}>From {selected.property_name}</Text><Text style={s.muted}>{selected.address || 'Incident address not supplied'}</Text><Text style={s.muted}>{selected.distance_m == null ? 'Distance unavailable' : `${(selected.distance_m / 1000).toFixed(1)} km away`}{selected.eta_seconds == null ? '' : ` · ETA ${Math.max(1, Math.round(selected.eta_seconds / 60))} min`}</Text><Text style={s.body}>{selected.description || 'No additional incident details supplied.'}</Text><Text style={s.muted}>{Math.max(0, Math.ceil((Date.parse(selected.expires_at) - now) / 1000))} seconds left to accept</Text>
        <Button label="Accept response" disabled={busy || Date.parse(selected.expires_at) <= now} onPress={() => void run(() => update('accept'))} />
        <Button secondary label="Decline assignment" disabled={busy} onPress={() => Alert.alert('Decline this assignment?', 'Dispatch will be notified so another responder can be offered this job.', [{ text: 'Keep assignment', style: 'cancel' }, { text: 'Decline', style: 'destructive', onPress: () => void run(() => update('decline')) }])} /></View>}
      <View style={s.card}><Text style={s.label}>DESTINATION</Text><Text style={s.title}>{selected.address || 'Address not supplied'}</Text><Text style={s.muted}>{selected.description || 'No additional incident details supplied.'}</Text>
        {selected.required_capabilities?.length ? <Text style={s.label}>Required capabilities: {selected.required_capabilities.join(', ')}</Text> : null}
        <Button secondary label="Open directions ↗" disabled={busy || (!selected.address && selected.latitude === null)} onPress={() => void run(navigate)} /></View>
      {selected.status === 'ACCEPTED' && <Button label="Start journey" disabled={busy} onPress={() => void run(() => update('EN_ROUTE'))} />}
      {selected.status === 'EN_ROUTE' && <Button label="Confirm arrival" disabled={busy} onPress={() => void run(() => update('ON_SCENE'))} />}
      {selected.status === 'ON_SCENE' && <Button label="Begin investigation" disabled={busy} onPress={() => void run(() => update('INVESTIGATING'))} />}
      {['ON_SCENE', 'INVESTIGATING'].includes(selected.status) && <View style={s.card}><Text style={s.title}>Response notes</Text><Text style={s.muted}>Record observations, actions, and the outcome. Your notes are visible to the property supervisor.</Text><TextInput accessibilityLabel="Incident note" multiline maxLength={2000} value={note} onChangeText={setNote} placeholder="What did you find?" placeholderTextColor={theme.muted} style={[s.input, s.multilineInput]} /><Button secondary label={busy ? 'Please wait…' : 'Save note'} disabled={busy || !note.trim()} onPress={() => void run(saveNote)} /></View>}
      {selected.status === 'INVESTIGATING' && <View style={s.card}>
        <Text accessibilityRole="header" style={s.title}>Investigation summary</Text>
        <Text style={s.muted}>Describe the outcome in at least 10 characters before sending it to your supervisor.</Text>
        <TextInput accessibilityLabel="Investigation summary" multiline maxLength={2000} value={reviewSummary} onChangeText={setReviewSummary} editable={!busy} style={[s.input, s.multilineInput]} />
        <Button label="Submit investigation for review" disabled={busy || reviewSummary.trim().length < 10} onPress={() => void run(submitInvestigation)} />
      </View>}
      {selected.status === 'PENDING_REVIEW' && <View style={s.card}><Text style={s.title}>Submitted for supervisor review</Text><Text style={s.muted}>You’ll be notified when the supervisor approves closure or returns the investigation.</Text></View>}
      {selected.team_key && <View style={s.card}><Text style={s.title}>Response team</Text>{selected.team?.map(member => <View key={member.assignment_id} style={s.timeline}><Text style={s.body}>{member.name || `Marshal ${member.marshal_profile_id}`} · {names[member.status] ?? member.status}</Text>{member.role && <Text style={s.muted}>Task: {member.role}</Text>}</View>)}
        {selected.team?.some(member => member.assignment_id !== selected.id && ['OFFERED', 'ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING'].includes(member.status)) && <><TextInput accessibilityLabel="Teammate task" value={teamRole} onChangeText={setTeamRole} placeholder="Task, e.g. check the north entrance" placeholderTextColor={theme.muted} style={s.input} /><View style={s.gap}>{selected.team.filter(member => member.assignment_id !== selected.id && ['OFFERED', 'ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING'].includes(member.status)).map(member => <Button key={member.assignment_id} secondary label={`Assign task to ${member.name || 'teammate'}`} disabled={busy || !teamRole.trim()} onPress={() => void run(() => assignTeamRole(member))} />)}</View></>}
      </View>}
      {['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING'].includes(selected.status) && <View style={s.card}><Text style={s.title}>Need another marshal?</Text><Text style={s.muted}>Find available responders near your latest location and invite them to this incident.</Text><Button secondary label="Find nearby marshals" disabled={busy} onPress={() => void run(findNearby)} />{nearby.map(candidate => <Pressable key={candidate.marshal_profile_id} accessibilityRole="checkbox" accessibilityState={{ checked: selectedBackups.includes(candidate.marshal_profile_id) }} onPress={() => setSelectedBackups(current => current.includes(candidate.marshal_profile_id) ? current.filter(id => id !== candidate.marshal_profile_id) : [...current, candidate.marshal_profile_id])} style={s.row}><Text style={s.body}>{selectedBackups.includes(candidate.marshal_profile_id) ? '☑' : '□'}  {candidate.name || `Marshal ${candidate.marshal_profile_id}`}</Text><Text style={s.muted}>{candidate.distance_m === null ? 'Distance unavailable' : `${(candidate.distance_m / 1000).toFixed(1)} km`}</Text></Pressable>)}{selectedBackups.length > 0 && <Button label={`Request backup (${selectedBackups.length})`} disabled={busy} onPress={() => void run(requestBackup)} />}</View>}
      {['OFFERED', 'ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW', 'COMPLETED'].includes(selected.status) && <View style={s.card}><Text style={s.title}>Incident evidence</Text><Text style={s.muted}>Review the scene carefully. A person in an image is not a confirmed threat.</Text>
        {selected.evidence?.length ? selected.evidence.map(item => <EvidencePhoto key={`${item.source || 'incident'}:${selected.id}:${item.id}`} assignmentId={selected.id} item={item} origin={origin!} token={session.access_token} request={request} />) : <Text style={s.muted}>No evidence has been attached.</Text>}
        {['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING'].includes(selected.status) && <View style={s.gap}><Button secondary label="Take photo" disabled={busy} onPress={() => void run(() => captureEvidence('photo'))} /><Button secondary label="Record video" disabled={busy} onPress={() => void run(() => captureEvidence('video'))} /><Button secondary label="Choose from phone" disabled={busy} onPress={() => void run(() => captureEvidence('library'))} /></View>}
      </View>}
      {selected.status !== 'OFFERED' && <View style={s.card}><Text style={s.title}>Response progress</Text>{steps.map((step, index) => <View key={step} style={s.step}><View style={[s.dot, steps.indexOf(selected.status) >= index && s.dotDone]}><Text style={s.dotText}>{steps.indexOf(selected.status) >= index ? '✓' : index + 1}</Text></View><Text style={s.stepText}>{names[step]}</Text></View>)}</View>}
      {['ACCEPTED', 'EN_ROUTE', 'ON_SCENE', 'INVESTIGATING', 'PENDING_REVIEW'].includes(selected.status) && <View style={s.card}><Text style={s.title}>Incident chat</Text><Text style={s.muted}>Messages are shared with the response team and property operators.</Text>{chat.map(message => <View key={message.id} style={s.timeline}><Text style={s.label}>{message.mine ? 'You' : message.sender}</Text><Text style={s.body}>{message.body}</Text><Text style={s.muted}>{new Date(message.created_at).toLocaleTimeString()}</Text></View>)}<TextInput accessibilityLabel="Message response team" maxLength={2000} value={chatDraft} onChangeText={setChatDraft} placeholder="Message the team…" placeholderTextColor={theme.muted} style={s.input} /><Button label="Send message" disabled={busy || !chatDraft.trim()} onPress={() => void run(sendChat)} /></View>}
      <View style={s.card}><Text style={s.title}>Response timeline</Text>{selected.timeline?.map(event => <View key={event.id} style={s.timeline}><Text style={s.label}>{names[event.status] ?? event.status}</Text>{event.note && <Text style={s.body}>{event.note}</Text>}<Text style={s.muted}>{new Date(event.at).toLocaleString()}</Text></View>)}</View>
    </> : tab === 'jobs' ? <>
      <View style={s.darkCard}>
        <View style={s.row}><View style={{ flex: 1 }}><Text style={s.darkEyebrow}>YOUR SHIFT</Text><Text style={s.whiteTitle}>{workspace?.on_duty ? 'On duty' : 'Off duty'}</Text></View>
          <Switch accessibilityLabel="On duty" value={workspace?.on_duty ?? false} disabled={busy || !workspace || (needsApproval && !workspace.on_duty)} onValueChange={value => void run(() => duty(value))} trackColor={{ false: theme.muted, true: '#66D2BE' }} thumbColor="#FFFFFF" />
        </View>
        <Text style={s.white}>{workspace?.on_duty ? 'Allow location access to support nearby dispatch and active responses.' : needsApproval ? 'Administrator approval is required before you can go on duty.' : 'Go on duty when you are ready to respond.'}</Text>
        {needsApproval && <Button secondary label={workspace.verification_status === 'PENDING' ? 'Check verification status' : 'Open verification'} disabled={busy} onPress={() => setShowOnboarding(true)} />}
      </View>
      <View style={s.stats}><View style={s.stat}><Text style={s.number}>{pending.length}</Text><Text style={s.muted}>Incoming</Text></View><View style={s.stat}><Text style={s.number}>{active.length}</Text><Text style={s.muted}>In progress</Text></View></View>
      <Text accessibilityRole="header" style={s.title}>Your assignments</Text>
      {!jobsLoaded ? !syncError && <ActivityIndicator accessibilityLabel="Loading assignments" color={theme.primary} />
        : jobs.length === 0 ? <View style={s.card}><Text style={s.title}>No active assignments</Text>
          <Text style={s.muted}>{workspace?.on_duty ? 'New offers appear here automatically.' : needsApproval ? 'Complete verification to receive offers.' : 'Go on duty to receive offers.'}</Text>
        </View> : [...pending, ...active].map(job => <JobCard key={job.id} job={job} disabled={busy} open={() => void run(() => open(job))} />)}
      {activeJob && trackingMessage && <View style={s.card}><Text style={s.label}>LOCATION SHARING</Text><Text style={s.muted}>{trackingMessage}</Text></View>}
      {pushMessage && <View style={s.card}><Text style={s.label}>ASSIGNMENT ALERTS</Text><Text style={s.muted}>{pushMessage}</Text>
        {Platform.OS === 'android' && <Button secondary label="Open Do Not Disturb access" onPress={() => {
          void Linking.sendIntent('android.settings.NOTIFICATION_POLICY_ACCESS_SETTINGS')
            .catch(() => Alert.alert('Do Not Disturb', 'Open your phone settings and allow SecurePulse Marshal under Do Not Disturb access.'));
        }} />}
      </View>}
    </> : tab === 'history' ? <>
      <Text style={s.subtitle}>A record of your assigned responses.</Text>{history.length ? history.map(job => <JobCard key={job.id} job={job} disabled={busy} open={() => void run(() => open(job))} />) : <View style={s.card}><Text style={s.title}>No past responses yet</Text><Text style={s.muted}>Completed, declined, expired, and cancelled assignments appear here.</Text></View>}
      {moreHistory && <Button secondary label="Load older responses" disabled={busy} onPress={() => void run(async () => { const page = historyPage + 1; const result = await request(`marshal/assignments?history=true&page=${page}`); setHistory(current => [...current, ...result.items]); setHistoryPage(page); setMoreHistory(result.items.length === 20); })} />}
    </> : <View style={s.card}><Text style={s.title}>My territory</Text><Text style={s.body}>Assigned coverage</Text>{workspace?.territory?.map(shop => <View key={shop.property_id} style={s.row}><Text style={s.body}>{shop.property_name}</Text><Text style={s.tag}>{shop.primary ? 'PRIMARY' : 'COVERAGE'}</Text></View>)}<Text style={s.muted}>Availability: {workspace?.on_duty && workspace.available ? 'On duty · available' : workspace?.on_duty ? 'On duty · unavailable' : 'Off duty'}</Text><Text style={s.muted}>Coverage and property authorization are managed by authorized administrators.</Text>{workspace && <Button secondary label="Personal details and verification" disabled={busy} onPress={() => setShowOnboarding(true)} />}<LanguagePicker onChange={value => request('reporter/language', { language: value }, session?.access_token, 'PUT').then(() => undefined)} /><Button secondary label="Sign out" disabled={busy} onPress={() => void run(signOut)} /></View>}
  </ScrollView><View style={s.nav}>{([['jobs', 'Jobs'], ['history', 'History'], ['account', 'Coverage']] as const).map(([id, label]) => <Pressable accessibilityRole="tab" accessibilityState={{ selected: tab === id && !selected }} key={id} style={({ pressed }) => [s.navItem, tab === id && !selected && { backgroundColor: theme.primarySoft }, pressed && { opacity: .65 }]} disabled={busy} onPress={() => { selectAssignment(null); setTab(id); }}><View style={{ height: 3, width: 20, borderRadius: 2, backgroundColor: tab === id && !selected ? theme.primary : 'transparent' }} /><Text style={[s.navLabel, tab === id && !selected && { color: theme.primary }]}>{label}</Text></Pressable>)}</View></>}</View>;
}

function JobCard({ job, disabled, open }: { job: Job; disabled: boolean; open: () => void }) {
  const urgent = ['critical', 'high'].includes(job.severity?.toLowerCase() ?? '');
  return <View style={[s.card, job.status === 'OFFERED' && { borderLeftWidth: 4, borderLeftColor: theme.primary }]}>
    <View style={s.row}><Text style={s.tag}>{names[job.status] ?? job.status}</Text><Text style={s.muted}>RESPONSE #{job.id}</Text></View>
    <Text style={s.title}>{readable(job.incident_type)}</Text>{job.cross_property && <Text style={s.tag}>CROSS-PROPERTY EMERGENCY</Text>}
    <Text style={s.body}>{job.property_name}</Text><Text style={s.muted}>{job.address || 'Address not supplied'}</Text>
    {job.severity && <Text style={[s.tag, { alignSelf: 'flex-start' }, urgent && { color: theme.danger, backgroundColor: theme.dangerSoft }]}>Priority: {readable(job.severity)}</Text>}
    {job.status === 'OFFERED' && <Text style={s.muted}>Offer expires {new Date(job.expires_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</Text>}
    <Button label={job.status === 'OFFERED' ? 'Review assignment →' : 'View response →'} secondary={job.status !== 'OFFERED'} disabled={disabled} onPress={open} />
  </View>;
}

const s = StyleSheet.create({
  safe: { flex: 1, backgroundColor: theme.background }, content: { padding: 20, gap: 20, paddingBottom: 28, width: '100%', maxWidth: 760, alignSelf: 'center' }, login: { padding: 24, paddingTop: 48, gap: 24, width: '100%', maxWidth: 760, alignSelf: 'center' }, center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 16 },
  row: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 12 }, logo: { width: 58, height: 58, backgroundColor: theme.primary, borderRadius: 18, alignItems: 'center', justifyContent: 'center' }, logoText: { color: '#FFF', fontWeight: '900', fontSize: 24 }, eyebrow: { color: theme.muted, fontWeight: '800', fontSize: 12, letterSpacing: 1.8 }, hero: { fontSize: 38, lineHeight: 46, letterSpacing: -1.8, color: theme.text, fontWeight: '900' }, subtitle: { fontSize: 17, lineHeight: 25, color: theme.muted },
  gap: { gap: 8 }, card: { backgroundColor: '#FFF', borderRadius: 18, padding: 20, gap: 14, borderWidth: 1, borderColor: theme.border }, darkCard: { backgroundColor: theme.navy, borderRadius: 20, padding: 23, gap: 14 }, darkEyebrow: { color: '#A8DFD6', letterSpacing: 1.8, fontSize: 12, fontWeight: '800' }, whiteTitle: { fontSize: 25, lineHeight: 32, color: '#FFF', fontWeight: '800' }, white: { color: '#C3D2E4', lineHeight: 23, fontSize: 14 }, pill: { alignSelf: 'flex-start', color: theme.text, backgroundColor: theme.primarySoft, paddingVertical: 8, paddingHorizontal: 12, borderRadius: 10, fontWeight: '700' }, title: { fontSize: 21, lineHeight: 29, fontWeight: '800', color: theme.text, flexShrink: 1, textTransform: 'none' }, body: { fontSize: 16, color: theme.text, lineHeight: 24 }, muted: { color: theme.muted, fontSize: 13, lineHeight: 21 }, label: { color: theme.text, fontSize: 12, fontWeight: '700', lineHeight: 19 }, input: { borderWidth: 1, borderColor: theme.inputBorder, backgroundColor: theme.surface, borderRadius: 13, padding: 16, fontSize: 16, color: theme.text, minHeight: 54 },
  multilineInput: { minHeight: 110, textAlignVertical: 'top' },
  button: { backgroundColor: theme.primary, borderRadius: 14, paddingVertical: 17, paddingHorizontal: 18, alignItems: 'center', minHeight: 56 }, secondary: { backgroundColor: theme.primarySoft }, buttonText: { color: '#FFF', fontSize: 16, fontWeight: '800', textAlign: 'center' }, stats: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 }, stat: { flex: 1, minWidth: 130, borderWidth: 1, borderColor: theme.border, backgroundColor: theme.surface, padding: 20, borderRadius: 19, gap: 5 }, number: { fontSize: 34, color: theme.text, fontWeight: '900' }, tag: { color: '#076B65', backgroundColor: theme.primarySoft, padding: 8, borderRadius: 8, fontWeight: '700', fontSize: 12 }, error: { padding: 16, backgroundColor: theme.dangerSoft, borderRadius: 14 }, errorText: { color: theme.danger, lineHeight: 22 },
  step: { flexDirection: 'row', gap: 14, alignItems: 'center' }, dot: { width: 32, height: 32, borderRadius: 16, backgroundColor: theme.border, alignItems: 'center', justifyContent: 'center' }, dotDone: { backgroundColor: '#A8DFD6' }, dotText: { color: theme.text, fontWeight: '800' }, stepText: { fontSize: 16, color: theme.text, fontWeight: '600' }, timeline: { borderLeftWidth: 2, borderLeftColor: theme.border, paddingLeft: 14, gap: 5, paddingBottom: 12 }, nav: { flexDirection: 'row', borderTopWidth: 1, borderColor: theme.border, backgroundColor: theme.surface, padding: 8, gap: 4 }, navItem: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 6, minHeight: 52, padding: 6, borderRadius: 12 }, navLabel: { fontSize: 12, fontWeight: '800', color: theme.muted },
});
