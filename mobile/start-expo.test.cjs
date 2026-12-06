const { test } = require('node:test');
const assert = require('node:assert/strict');
const { startArgs } = require('./start-expo.cjs');
test('QR defaults use Expo Go and separate LAN ports', () => {
  assert.deepEqual(startArgs('reporter-app', []), ['start', '--go', '--lan', '--port', '8081']);
  assert.deepEqual(startArgs('marshal-app', []), ['start', '--go', '--lan', '--port', '8082']);
});
test('explicit development client, tunnel, port and reset options survive', () => {
  assert.deepEqual(startArgs('marshal-app', ['--dev-client', '--tunnel', '--port=9090', '--clear']),
    ['start', '--dev-client', '--tunnel', '--port=9090', '--clear']);
});
test('Expo short options and host options do not receive conflicting defaults', () => {
  assert.deepEqual(startArgs('reporter-app', ['-d', '--host', 'tunnel', '-p', '9090']),
    ['start', '-d', '--host', 'tunnel', '-p', '9090']);
});
test('offline mode does not receive an incompatible LAN flag', () => {
  assert.deepEqual(startArgs('reporter-app', ['--offline']), ['start', '--offline', '--go', '--port', '8081']);
});
