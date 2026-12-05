import * as Location from 'expo-location';
import * as SecureStore from 'expo-secure-store';
import * as TaskManager from 'expo-task-manager';
import Constants from 'expo-constants';

const TASK = 'securepulse-marshal-active-response-location';
const STATE_KEY = 'securepulse.marshal.active-location.v1';
const DUTY_TASK = 'securepulse-marshal-duty-location';
const DUTY_STATE_KEY = 'securepulse.marshal.duty-location.v1';

type TrackingState = { origin: string; token: string; assignmentId: number };

TaskManager.defineTask(TASK, async ({ data, error }) => {
  if (error || !data) return;
  const locations = (data as { locations?: Location.LocationObject[] }).locations;
  const location = locations?.at(-1);
  if (!location) return;
  const stateText = await SecureStore.getItemAsync(STATE_KEY);
  if (!stateText) return;
  let state: TrackingState;
  try { state = JSON.parse(stateText) as TrackingState; } catch { return; }
  // Ignore delayed batches: server timestamps must not make old fixes look live.
  if (Date.now() - location.timestamp > 30000 || location.timestamp > Date.now() + 5000) return;
  const { latitude, longitude, accuracy, heading, speed } = location.coords;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  const response = await fetch(`${state.origin}/api/v1/marshal/assignments/${state.assignmentId}/location`, {
    method: 'POST', signal: controller.signal,
    headers: { Authorization: `Bearer ${state.token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      latitude, longitude, accuracy_m: accuracy, captured_at: new Date(location.timestamp).toISOString(),
      heading: heading !== null && heading >= 0 ? heading : null,
      speed_mps: speed !== null && speed >= 0 ? speed : null,
    }),
  }).catch(() => undefined).finally(() => clearTimeout(timeout));
  if (response && [401, 403, 404, 409].includes(response.status)) {
    await stopActiveLocationTracking(stateText);
  }
});

TaskManager.defineTask(DUTY_TASK, async ({ data, error }) => {
  if (error || !data) return;
  const locations = (data as { locations?: Location.LocationObject[] }).locations;
  const location = locations?.at(-1);
  if (!location || Date.now() - location.timestamp > 30000 || location.timestamp > Date.now() + 5000) return;
  const stateText = await SecureStore.getItemAsync(DUTY_STATE_KEY);
  if (!stateText) return;
  let state: { origin: string; token: string; propertyId: number };
  try { state = JSON.parse(stateText) as typeof state; } catch { return; }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  const response = await fetch(`${state.origin}/api/v1/dispatch/marshal/availability`, {
    method: 'PUT', signal: controller.signal,
    headers: { Authorization: `Bearer ${state.token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ property_id: state.propertyId, on_duty: true, available: true,
      latitude: location.coords.latitude, longitude: location.coords.longitude,
      accuracy_m: location.coords.accuracy,
      captured_at: new Date(location.timestamp).toISOString() }),
  }).catch(() => undefined).finally(() => clearTimeout(timeout));
  if (response && [401, 403].includes(response.status)) await stopDutyLocationTracking(stateText);
});

async function startTracking(state: TrackingState) {
  const foreground = await Location.requestForegroundPermissionsAsync();
  if (!foreground.granted) throw new Error('Allow location while using the app to share your position during an active response.');
  await SecureStore.setItemAsync(STATE_KEY, JSON.stringify(state));
  if (Constants.appOwnership === 'expo') {
    return { background: false };
  }
  const background = await Location.requestBackgroundPermissionsAsync();
  if (!background.granted) {
    if (await Location.hasStartedLocationUpdatesAsync(TASK)) await Location.stopLocationUpdatesAsync(TASK);
    return { background: false };
  }
  const options: Location.LocationTaskOptions = {
    accuracy: Location.Accuracy.High,
    timeInterval: 5000,
    distanceInterval: 0,
    deferredUpdatesInterval: 5000,
    pausesUpdatesAutomatically: false,
    showsBackgroundLocationIndicator: true,
    foregroundService: {
      notificationTitle: 'SecurePulse response active',
      notificationBody: 'Sharing your live position with your dispatcher.',
      notificationColor: '#E65324',
      killServiceOnDestroy: false,
    },
  };
  if (await Location.hasStartedLocationUpdatesAsync(TASK)) await Location.stopLocationUpdatesAsync(TASK);
  await Location.startLocationUpdatesAsync(TASK, options);
  return { background: true };
}

async function stopTracking() {
  await SecureStore.deleteItemAsync(STATE_KEY);
  if (Constants.appOwnership !== 'expo' && await Location.hasStartedLocationUpdatesAsync(TASK)) await Location.stopLocationUpdatesAsync(TASK);
}

// Serialize permission/start/stop operations across React effect transitions.
let lifecycle: Promise<unknown> = Promise.resolve();
export function startActiveLocationTracking(state: TrackingState) {
  const next = lifecycle.then(() => startTracking(state));
  lifecycle = next.catch(() => undefined);
  return next;
}
export function stopActiveLocationTracking(expectedState?: string) {
  const next = lifecycle.then(async () => {
    if (expectedState && await SecureStore.getItemAsync(STATE_KEY) !== expectedState) return;
    await stopTracking();
  });
  lifecycle = next.catch(() => undefined);
  return next;
}

async function startDutyTracking(state: { origin: string; token: string; propertyId: number }) {
  const foreground = await Location.requestForegroundPermissionsAsync();
  if (!foreground.granted || Constants.appOwnership === 'expo') return false;
  const background = await Location.requestBackgroundPermissionsAsync();
  if (!background.granted) return false;
  await SecureStore.setItemAsync(DUTY_STATE_KEY, JSON.stringify(state));
  if (await Location.hasStartedLocationUpdatesAsync(DUTY_TASK)) await Location.stopLocationUpdatesAsync(DUTY_TASK);
  await Location.startLocationUpdatesAsync(DUTY_TASK, {
    accuracy: Location.Accuracy.Balanced, timeInterval: 30000, distanceInterval: 25,
    deferredUpdatesInterval: 30000, pausesUpdatesAutomatically: false,
    showsBackgroundLocationIndicator: true,
    foregroundService: { notificationTitle: 'SecurePulse on duty',
      notificationBody: 'Sharing your current location for nearby emergency dispatch.',
      notificationColor: '#E65324', killServiceOnDestroy: false },
  });
  return true;
}

async function stopDutyTracking(expectedState?: string) {
  if (expectedState && await SecureStore.getItemAsync(DUTY_STATE_KEY) !== expectedState) return;
  await SecureStore.deleteItemAsync(DUTY_STATE_KEY);
  if (Constants.appOwnership !== 'expo' && await Location.hasStartedLocationUpdatesAsync(DUTY_TASK)) {
    await Location.stopLocationUpdatesAsync(DUTY_TASK);
  }
}

export function startDutyLocationTracking(state: { origin: string; token: string; propertyId: number }) {
  const next = lifecycle.then(() => startDutyTracking(state));
  lifecycle = next.catch(() => undefined);
  return next;
}

export function stopDutyLocationTracking(expectedState?: string) {
  const next = lifecycle.then(() => stopDutyTracking(expectedState));
  lifecycle = next.catch(() => undefined);
  return next;
}
