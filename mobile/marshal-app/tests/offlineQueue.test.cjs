const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

function harness() {
  const store = new Map();
  const mocks = {
    'expo-secure-store': {
      getItemAsync: async (key) => store.get(key) ?? null,
      setItemAsync: async (key, value) => { store.set(key, value); },
      deleteItemAsync: async (key) => { store.delete(key); },
    },
  };
  const exports = {};
  const source = ts.transpileModule(
    fs.readFileSync(require.resolve('../offlineQueue.ts'), 'utf8'),
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } },
  ).outputText;
  vm.runInNewContext(source, { exports, require: (id) => mocks[id], Date, Math, Error, JSON, Promise });
  return { api: exports, store };
}

test('enqueues offline actions, respects backoff, and flushes on reconnect', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  await h.api.enqueueOfflineAction({
    origin,
    path: 'dispatch/offers/7/progress',
    method: 'POST',
    body: { expected_version: 1, status: 'ON_SCENE' },
    label: 'Confirm arrival',
    now: 1000,
  });

  // Too early without force -> skipped
  const sent = [];
  const early = await h.api.flushOfflineQueue({
    origin,
    now: 1500,
    send: async (path, body, method) => { sent.push({ path, body, method }); },
  });
  assert.equal(early.flushed, 0);
  assert.equal(early.remaining, 1);
  assert.equal(sent.length, 0);

  // Retryable network error increments attempts and schedules backoff
  const failed = await h.api.flushOfflineQueue({
    origin,
    now: 4000,
    send: async () => { throw new h.api.RetryableRequestError('Connection lost'); },
  });
  assert.equal(failed.flushed, 0);
  assert.equal(failed.remaining, 1);
  const queued = await h.api.loadOfflineQueue(origin);
  assert.equal(queued[0].attempts, 1);
  assert.equal(queued[0].nextRetryAt, 6000);

  // Force flush succeeds when reconnected
  const ok = await h.api.flushOfflineQueue({
    origin,
    now: 4500,
    force: true,
    send: async (path, body, method) => { sent.push({ path, body, method }); },
  });
  assert.equal(ok.flushed, 1);
  assert.equal(ok.remaining, 0);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].path, 'dispatch/offers/7/progress');
  assert.equal(h.store.size, 0);
});

test('drops non-retryable 409 conflicts and pauses without dropping on 401', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  await h.api.enqueueOfflineAction({
    origin,
    path: 'marshal/assignments/9/notes',
    method: 'POST',
    body: { text: 'Checked lock', expected_version: 2 },
    label: 'Save note',
    now: 1000,
  });
  await h.api.enqueueOfflineAction({
    origin,
    path: 'marshal/assignments/9/messages',
    method: 'POST',
    body: { body: 'On scene', client_message_id: 'msg-1' },
    label: 'Send message',
    now: 1001,
  });

  // 401 pauses flush and preserves both items
  const unauth = await h.api.flushOfflineQueue({
    origin,
    force: true,
    send: async () => { throw new h.api.ApiResponseError('Please sign in again.', 401); },
  });
  assert.equal(unauth.unauthorized, true);
  assert.equal(unauth.remaining, 2);

  // 409 drops the conflicting note while allowing the idempotent chat message to succeed
  let call = 0;
  const mixed = await h.api.flushOfflineQueue({
    origin,
    force: true,
    send: async () => {
      call += 1;
      if (call === 1) throw new h.api.ApiResponseError('Assignment updated by another operator.', 409);
      return { ok: true };
    },
  });
  assert.equal(mixed.flushed, 1);
  assert.equal(mixed.remaining, 0);
  assert.equal(mixed.dropped.length, 1);
  assert.match(mixed.dropped[0].reason, /Assignment updated/);
});

test('clearOfflineQueue wipes stored actions on sign-out', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  await h.api.enqueueOfflineAction({
    origin,
    path: 'dispatch/offers/3/accept',
    method: 'POST',
    body: { expected_version: 1 },
    label: 'Accept response',
    now: 1000,
  });
  assert.equal((await h.api.loadOfflineQueue(origin)).length, 1);
  await h.api.clearOfflineQueue();
  assert.equal((await h.api.loadOfflineQueue(origin)).length, 0);
});
