const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

function harness(sharedStore = new Map()) {
  const mocks = {
    'expo-secure-store': {
      getItemAsync: async (key) => sharedStore.get(key) ?? null,
      setItemAsync: async (key, value) => { sharedStore.set(key, value); },
      deleteItemAsync: async (key) => { sharedStore.delete(key); },
    },
  };
  const exports = {};
  const source = ts.transpileModule(
    fs.readFileSync(require.resolve('../offlineQueue.ts'), 'utf8'),
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } },
  ).outputText;
  vm.runInNewContext(source, { exports, require: (id) => mocks[id], Date, Math, Error, JSON, Promise });
  return { api: exports, store: sharedStore };
}

test('enqueues offline actions, respects backoff, and flushes on reconnect with stable client_request_id', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  const accountId = 'marshal:1';
  await h.api.enqueueOfflineAction({
    origin,
    accountId,
    path: 'marshal/assignments/7/notes',
    method: 'POST',
    body: { text: 'Checked gate', expected_version: 1, client_request_id: 'note-stable-1' },
    label: 'Response note',
    now: 1000,
  });

  // Duplicate enqueue with same client_request_id does not duplicate entry
  const afterDupe = await h.api.enqueueOfflineAction({
    origin,
    accountId,
    path: 'marshal/assignments/7/notes',
    method: 'POST',
    body: { text: 'Checked gate', expected_version: 1, client_request_id: 'note-stable-1' },
    label: 'Response note',
    now: 1001,
  });
  assert.equal(afterDupe.length, 1);

  // Too early without force -> skipped
  const sent = [];
  const early = await h.api.flushOfflineQueue({
    origin,
    accountId,
    now: 1500,
    send: async (path, body, method) => { sent.push({ path, body, method }); },
  });
  assert.equal(early.flushed, 0);
  assert.equal(early.remaining, 1);
  assert.equal(sent.length, 0);

  // Retryable network error increments attempts and schedules backoff
  const failed = await h.api.flushOfflineQueue({
    origin,
    accountId,
    now: 4000,
    send: async () => { throw new h.api.RetryableRequestError('Connection lost'); },
  });
  assert.equal(failed.flushed, 0);
  assert.equal(failed.remaining, 1);
  const queued = await h.api.loadOfflineQueue(origin, accountId);
  assert.equal(queued[0].attempts, 1);
  assert.equal(queued[0].nextRetryAt, 6000);

  // Force flush succeeds with exact same client_request_id
  const ok = await h.api.flushOfflineQueue({
    origin,
    accountId,
    now: 4500,
    force: true,
    send: async (path, body, method) => { sent.push({ path, body, method }); },
  });
  assert.equal(ok.flushed, 1);
  assert.equal(ok.remaining, 0);
  assert.equal(sent[0].body.client_request_id, 'note-stable-1');
  assert.equal(h.store.size, 0);
});

test('HTTP 401 pauses queue without deadlock, preserves actions, enforces account isolation, and resumes on reauth', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  const accountA = 'marshal:a';
  const accountB = 'marshal:b';

  await h.api.enqueueOfflineAction({
    origin,
    accountId: accountA,
    path: 'marshal/assignments/11/notes',
    method: 'POST',
    body: { text: 'Account A note', expected_version: 2, client_request_id: 'note-a-1' },
    label: 'Response note',
    now: 1000,
  });

  // Simulate realistic App.tsx request() path where 401 calls expireSession() (without clearing queue)
  let sessionExpired = false;
  const expireSession = () => { sessionExpired = true; };

  const res401 = await Promise.race([
    h.api.flushOfflineQueue({
      origin,
      accountId: accountA,
      force: true,
      send: async () => {
        expireSession();
        throw new h.api.ApiResponseError('Please sign in again.', 401);
      },
    }),
    new Promise((_, reject) => setTimeout(() => reject(new Error('Deadlock detected')), 1000)),
  ]);

  assert.equal(sessionExpired, true);
  assert.equal(res401.unauthorized, true);
  assert.equal(res401.remaining, 1);
  assert.equal((await h.api.loadOfflineQueue(origin, accountA)).length, 1);

  // Account B signing in cannot see or replay Account A's queued actions
  assert.equal((await h.api.loadOfflineQueue(origin, accountB)).length, 0);
  const replayedByB = [];
  const flushB = await h.api.flushOfflineQueue({
    origin,
    accountId: accountB,
    force: true,
    send: async (p, b) => { replayedByB.push({ p, b }); },
  });
  assert.equal(flushB.flushed, 0);
  assert.equal(replayedByB.length, 0);

  // Explicit sign-out by Account B leaves Account A's preserved queue intact
  await h.api.clearOfflineQueue(origin, accountB);
  assert.equal((await h.api.loadOfflineQueue(origin, accountA)).length, 1);

  // Account A re-authenticates and resumes syncing
  const replayedByA = [];
  const flushA = await h.api.flushOfflineQueue({
    origin,
    accountId: accountA,
    force: true,
    send: async (p, b) => { replayedByA.push({ p, b }); },
  });
  assert.equal(flushA.flushed, 1);
  assert.equal(flushA.remaining, 0);
  assert.equal(replayedByA[0].b.client_request_id, 'note-a-1');
});

test('drops non-retryable 409 conflicts while continuing remaining items', async () => {
  const h = harness();
  const origin = 'https://fixture.test';
  const accountId = 'marshal:1';
  await h.api.enqueueOfflineAction({
    origin,
    accountId,
    path: 'marshal/assignments/9/notes',
    method: 'POST',
    body: { text: 'Checked lock', expected_version: 2, client_request_id: 'note-9-1' },
    label: 'Save note',
    now: 1000,
  });
  await h.api.enqueueOfflineAction({
    origin,
    accountId,
    path: 'marshal/assignments/9/messages',
    method: 'POST',
    body: { body: 'On scene', client_message_id: 'msg-1' },
    label: 'Send message',
    now: 1001,
  });

  let call = 0;
  const mixed = await h.api.flushOfflineQueue({
    origin,
    accountId,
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

test('queue capacity limit rejects 51st item explicitly, preserves all 50 items, and survives restart', async () => {
  const sharedStore = new Map();
  const h1 = harness(sharedStore);
  const origin = 'https://fixture.test';
  const accountId = 'marshal:cap';

  for (let i = 1; i <= 49; i++) {
    await h1.api.enqueueOfflineAction({
      origin,
      accountId,
      path: 'marshal/assignments/5/notes',
      method: 'POST',
      body: { text: `Note ${i}`, expected_version: 1, client_request_id: `cap-note-${i}` },
      label: `Note ${i}`,
      now: 1000 + i,
    });
  }
  const at50 = await h1.api.enqueueOfflineAction({
    origin,
    accountId,
    path: 'marshal/assignments/5/notes',
    method: 'POST',
    body: { text: 'Note 50', expected_version: 1, client_request_id: 'cap-note-50' },
    label: 'Note 50',
    now: 1050,
  });
  assert.equal(at50.length, 50);

  await assert.rejects(
    () =>
      h1.api.enqueueOfflineAction({
        origin,
        accountId,
        path: 'marshal/assignments/5/notes',
        method: 'POST',
        body: { text: 'Note 51', expected_version: 1, client_request_id: 'cap-note-51' },
        label: 'Note 51',
        now: 1051,
      }),
    (err) => err instanceof h1.api.QueueFullError && /Offline queue is full/.test(err.message),
  );

  // Simulated app restart using same SecureStore backing
  const h2 = harness(sharedStore);
  const reloaded = await h2.api.loadOfflineQueue(origin, accountId);
  assert.equal(reloaded.length, 50);
  assert.equal(reloaded[0].body.client_request_id, 'cap-note-1');
  assert.equal(reloaded[49].body.client_request_id, 'cap-note-50');
});
