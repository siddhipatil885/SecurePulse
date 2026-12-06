import assert from 'node:assert/strict';
import test from 'node:test';
import { RetryKeyRegistry } from '../retryKeys.ts';

test('reuses an idempotency key while the same mutation is retried', () => {
  let next = 0;
  const keys = new RetryKeyRegistry(() => `request-${++next}`);

  assert.equal(keys.get('chat:7', 'On my way'), 'request-1');
  assert.equal(keys.get('chat:7', 'On my way'), 'request-1');
  assert.equal(next, 1);
});

test('uses a new key when the pending mutation changes', () => {
  let next = 0;
  const keys = new RetryKeyRegistry(() => `request-${++next}`);

  const original = keys.get('chat:7', 'On my way');
  const edited = keys.get('chat:7', 'I have arrived');

  assert.notEqual(edited, original);
  assert.equal(keys.get('chat:7', 'I have arrived'), edited);
  assert.equal(keys.get('chat:7', 'On my way'), original);
});

test('starts a fresh key after a mutation is confirmed', () => {
  let next = 0;
  const keys = new RetryKeyRegistry(() => `request-${++next}`);

  const first = keys.get('backup:7', '12,18');
  keys.complete('backup:7', '12,18');

  assert.notEqual(keys.get('backup:7', '12,18'), first);
});

test('keeps retry keys isolated between operation channels', () => {
  let next = 0;
  const keys = new RetryKeyRegistry(() => `request-${++next}`);

  const chat = keys.get('chat:7', 'same payload');
  const backup = keys.get('backup:7', 'same payload');

  assert.notEqual(chat, backup);
  keys.complete('chat:7', 'same payload');
  assert.equal(keys.get('backup:7', 'same payload'), backup);
});

test('clears all pending IDs when the session ends', () => {
  let next = 0;
  const keys = new RetryKeyRegistry(() => `request-${++next}`);

  const first = keys.get('evidence:7', 'file:///photo.jpg');
  keys.clear();

  assert.notEqual(keys.get('evidence:7', 'file:///photo.jpg'), first);
});
