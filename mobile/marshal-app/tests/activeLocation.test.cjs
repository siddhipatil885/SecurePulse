const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
function harness({ granted = true, foregroundGranted = true, status = 200, ownership = 'standalone', networkFailure = false } = {}) {
  let task; let started = false; let options; let uploads = 0;
  const store = new Map(); const events = [];
  const location = { Accuracy: { High: 4 }, requestForegroundPermissionsAsync: async () => ({ granted: foregroundGranted }), requestBackgroundPermissionsAsync: async () => ({ granted }),
    hasStartedLocationUpdatesAsync: async () => started,
    startLocationUpdatesAsync: async (_, opts) => { started = true; options = opts; events.push('start'); },
    stopLocationUpdatesAsync: async () => { started = false; events.push('stop'); } };
  const mocks = { 'expo-location': location, 'expo-secure-store': { getItemAsync: async key => store.get(key), setItemAsync: async (key, value) => store.set(key, value), deleteItemAsync: async key => store.delete(key) },
    'expo-task-manager': { defineTask: (name, callback) => {
      if (name === 'securepulse-marshal-active-response-location') task = callback;
    } }, 'expo-constants': { __esModule: true, default: { appOwnership: ownership } } };
  const exports = {};
  const source = ts.transpileModule(fs.readFileSync(require.resolve('../activeLocation.ts'), 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(source, { exports, require: id => mocks[id], fetch: async () => { uploads++; if (networkFailure) throw new Error('offline'); return { status }; }, AbortController, setTimeout, clearTimeout, Date });
  return { api: exports, store, events, get options() { return options; }, get uploads() { return uploads; }, get started() { return started; }, task: (data, error) => task({ data, error }) };
}
const state = { origin: 'https://fixture.test', token: 'fixture', assignmentId: 7 };
const fix = timestamp => ({ locations: [{ timestamp, coords: { latitude: 18, longitude: 73, accuracy: 5, heading: -1, speed: -1 } }] });
test('native background requests five seconds with stationary fixes and cleans credentials on stop', async () => {
  const h = harness(); assert.equal((await h.api.startActiveLocationTracking(state)).background, true);
  assert.equal(h.options.timeInterval, 5000); assert.equal(h.options.deferredUpdatesInterval, 5000); assert.equal(h.options.distanceInterval, 0);
  await h.task(fix(Date.now())); assert.equal(h.uploads, 1);
  await h.api.stopActiveLocationTracking(); assert.equal(h.started, false); assert.equal(h.store.size, 0);
});
test('denied background and Expo Go select foreground fallback', async () => {
  for (const opts of [{ granted: false }, { ownership: 'expo' }]) {
    const h = harness(opts); assert.equal((await h.api.startActiveLocationTracking(state)).background, false); assert.equal(h.started, false);
  }
});
test('denied foreground permission prevents tracking and GPS errors or empty fixes are ignored', async () => {
  const denied = harness({ foregroundGranted: false });
  await assert.rejects(denied.api.startActiveLocationTracking(state), /Allow location while using the app/);
  assert.equal(denied.started, false); assert.equal(denied.store.size, 0);
  const noFix = harness(); await noFix.api.startActiveLocationTracking(state);
  await noFix.task(undefined); await noFix.task(fix(Date.now()), new Error('GPS unavailable'));
  assert.equal(noFix.uploads, 0); assert.equal(noFix.started, true);
});
test('late batches do not become fresh positions', async () => {
  const h = harness(); await h.api.startActiveLocationTracking(state);
  await h.task(fix(Date.now() - 60000)); await h.task(fix(Date.now() + 60000)); assert.equal(h.uploads, 0);
});
test('revoked and completed assignments stop persistent background sharing', async () => {
  for (const status of [401, 403, 404, 409]) {
    const h = harness({ status }); await h.api.startActiveLocationTracking(state); await h.task(fix(Date.now()));
    assert.equal(h.started, false); assert.equal(h.store.size, 0);
  }
});
test('network failure status preserves tracking; lifecycle start and stop serialize', async () => {
  const h = harness({ status: 503, networkFailure: true }); await h.api.startActiveLocationTracking(state); await h.task(fix(Date.now())); assert.equal(h.started, true);
  await Promise.all([h.api.startActiveLocationTracking({ ...state, assignmentId: 8 }), h.api.stopActiveLocationTracking()]);
  assert.equal(h.started, false); assert.equal(h.store.size, 0);
});
