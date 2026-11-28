import { afterEach, describe, expect, it, vi } from 'vitest';
import { startStream, type Peer } from '../src/streaming/session';

class FakePeer implements Peer {
  iceGatheringState = 'complete'; connectionState = 'new'; localDescription = { sdp: 'v=0\r\noffer' };
  handlers = new Map<string, Set<() => void>>();
  addTransceiver = vi.fn(); createOffer = vi.fn(async () => ({ type: 'offer', sdp: this.localDescription.sdp }));
  setLocalDescription = vi.fn(async () => {}); setRemoteDescription = vi.fn(async () => {}); close = vi.fn();
  addEventListener(type: string, handler: () => void) { if (!this.handlers.has(type)) this.handlers.set(type, new Set()); this.handlers.get(type)!.add(handler); }
  removeEventListener(type: string, handler: () => void) { this.handlers.get(type)?.delete(handler); }
  emit(state: string) { this.connectionState = state; this.handlers.get('connectionstatechange')?.forEach(handler => handler()); }
}
afterEach(() => { vi.useRealTimers(); });
describe('WebRTC session lifecycle (mocked native transport)', () => {
  it('negotiates a recvonly stream and closes on leaving the screen', async () => {
    vi.useFakeTimers(); const peer = new FakePeer(); const negotiate = vi.fn(async () => 'v=0\r\nanswer'); const status = vi.fn();
    const stop = startStream(() => peer, negotiate, status);
    await vi.advanceTimersByTimeAsync(0);
    expect(peer.addTransceiver).toHaveBeenCalledWith('video', { direction: 'recvonly' });
    expect(peer.setRemoteDescription).toHaveBeenCalledWith({ type: 'answer', sdp: 'v=0\r\nanswer' });
    peer.emit('connected'); expect(status).toHaveBeenLastCalledWith('connected');
    stop(); expect(peer.close).toHaveBeenCalled(); expect(status).toHaveBeenLastCalledWith('stopped');
    await vi.advanceTimersByTimeAsync(90_000); expect(negotiate).toHaveBeenCalledTimes(1);
  });
  it('reconnects a failed peer with a fresh offer and bounds retries', async () => {
    vi.useFakeTimers(); const peers: FakePeer[] = []; const factory = vi.fn(() => { const value = new FakePeer(); peers.push(value); return value; });
    const status = vi.fn(); const stop = startStream(factory, vi.fn().mockRejectedValue(new Error('offline')), status);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(factory).toHaveBeenCalledTimes(4); expect(peers.every(peer => peer.close.mock.calls.length === 1)).toBe(true);
    expect(status).toHaveBeenLastCalledWith('failed'); stop();
  });
  it('does not retry unauthorized negotiation and ignores late responses after cancellation', async () => {
    vi.useFakeTimers(); const factory = vi.fn(() => new FakePeer()); const status = vi.fn();
    const stop = startStream(factory, vi.fn().mockRejectedValue({ status: 403 }), status);
    await vi.advanceTimersByTimeAsync(90_000); expect(factory).toHaveBeenCalledTimes(1); expect(status).toHaveBeenLastCalledWith('failed'); stop();
    const peer = new FakePeer(); let answer!: (value: string) => void;
    const cancel = startStream(() => peer, () => new Promise(resolve => { answer = resolve; }), vi.fn());
    await vi.advanceTimersByTimeAsync(0); cancel(); answer('v=0\r\nlate'); await vi.advanceTimersByTimeAsync(0);
    expect(peer.setRemoteDescription).not.toHaveBeenCalled();
  });
  it('times out silent connections and renews authorization for an active session', async () => {
    vi.useFakeTimers(); const peers: FakePeer[] = [];
    const factory = () => { const peer = new FakePeer(); peers.push(peer); return peer; };
    const negotiate = vi.fn(async () => 'v=0\r\nanswer'); const stop = startStream(factory, negotiate, vi.fn());
    await vi.advanceTimersByTimeAsync(26_000); expect(peers).toHaveLength(2);
    peers[1]!.emit('connected'); await vi.advanceTimersByTimeAsync(60_000);
    expect(peers).toHaveLength(3); expect(peers[1]!.close).toHaveBeenCalled(); stop();
  });
});
