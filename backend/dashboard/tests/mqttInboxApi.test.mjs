import assert from 'node:assert/strict';
import test from 'node:test';

import {
  ApiError,
  fetchPropertyMqttInbox,
  fetchPropertyMqttMetrics,
  replayAllPropertyMqttDeadLetters,
  replayPropertyMqttDeadLetter,
} from '../src/api.ts';

function mockFetch(status, body) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  return calls;
}

test('fetchPropertyMqttMetrics targets owner metrics endpoint with dashboard headers', async () => {
  const calls = mockFetch(200, {
    status: 'active',
    metrics: { messages_received: 5, messages_failed: 1 },
    inbox_counts: { DEAD_LETTER: 1, PROCESSED: 4 },
  });

  const data = await fetchPropertyMqttMetrics(42);
  assert.equal(data.inbox_counts.DEAD_LETTER, 1);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/v1/dashboard/properties/42/mqtt/metrics');
  assert.equal(calls[0].init.credentials, 'include');
  assert.equal(calls[0].init.headers['X-Dashboard-Request'], '1');
});

test('fetchPropertyMqttInbox builds status, camera_name, and pagination query params', async () => {
  const calls = mockFetch(200, { items: [], total: 0, page: 2, page_size: 20 });

  await fetchPropertyMqttInbox(7, {
    status: 'DEAD_LETTER',
    camera_name: 'front_door',
    page: 2,
    page_size: 20,
  });

  assert.equal(
    calls[0].url,
    '/api/v1/dashboard/properties/7/mqtt/inbox?status=DEAD_LETTER&camera_name=front_door&page=2&page_size=20',
  );
});

test('replay endpoints send POST requests and surface ApiError on 403', async () => {
  const singleCalls = mockFetch(200, { status: 'ok', message: 'Event 9 scheduled for replay' });
  const singleResult = await replayPropertyMqttDeadLetter(3, 9);
  assert.equal(singleResult.status, 'ok');
  assert.equal(singleCalls[0].url, '/api/v1/dashboard/properties/3/mqtt/inbox/9/replay');
  assert.equal(singleCalls[0].init.method, 'POST');

  const bulkCalls = mockFetch(200, { status: 'ok', replayed_count: 4 });
  const bulkResult = await replayAllPropertyMqttDeadLetters(3);
  assert.equal(bulkResult.replayed_count, 4);
  assert.equal(bulkCalls[0].url, '/api/v1/dashboard/properties/3/mqtt/inbox/replay-dead-letters');
  assert.equal(bulkCalls[0].init.method, 'POST');

  globalThis.window = new EventTarget();
  mockFetch(403, { error: { message: 'Only the property owner may access MQTT reliability controls.' } });
  await assert.rejects(
    () => fetchPropertyMqttInbox(3, {}),
    (err) => err instanceof ApiError && err.status === 403,
  );
});
