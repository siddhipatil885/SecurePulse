// Native transport is injected so cancellation/retry policy can be tested without a camera.
export type StreamState = 'connecting' | 'connected' | 'reconnecting' | 'failed' | 'stopped';
export interface Peer {
  iceGatheringState: string;
  connectionState: string;
  localDescription: { sdp: string } | null;
  addTransceiver(kind: string, options: { direction: string }): unknown;
  createOffer(): Promise<{ type: string; sdp: string }>;
  setLocalDescription(value: { type: string; sdp: string }): Promise<void>;
  setRemoteDescription(value: { type: string; sdp: string }): Promise<void>;
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
  close(): void;
}

export function startStream(factory: () => Peer, negotiate: (sdp: string, signal: AbortSignal) => Promise<string>, onState: (state: StreamState) => void) {
  let stopped = false, attempts = 0;
  let peer: Peer | undefined, controller: AbortController | undefined;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let deadline: ReturnType<typeof setTimeout> | undefined;
  let renewal: ReturnType<typeof setTimeout> | undefined;
  const release = () => {
    clearTimeout(deadline); clearTimeout(renewal);
    controller?.abort(); peer?.close(); peer = undefined;
  };
  const failed = (error?: unknown) => {
    if (stopped || retry) return;
    // Invalidate callbacks before closing (native close may emit a state change).
    const old = peer; peer = undefined;
    controller?.abort(); old?.close(); clearTimeout(deadline); clearTimeout(renewal);
    const status = (error as { status?: number } | undefined)?.status;
    if ((status && [400, 401, 403, 404, 409, 415].includes(status)) || attempts >= 3) { onState('failed'); return; }
    onState('reconnecting');
    retry = setTimeout(() => { retry = undefined; void connect(); }, 1000 * 2 ** attempts++);
  };
  async function connect() {
    if (stopped) return;
    onState('connecting');
    controller = new AbortController(); const signal = controller.signal;
    try {
      const connection = factory(); peer = connection;
      const current = () => !stopped && !signal.aborted && peer === connection;
      connection.addEventListener('connectionstatechange', () => {
        if (!current()) return;
        if (connection.connectionState === 'connected') {
          clearTimeout(deadline); onState('connected');
          // Renew signaling authorization regularly; stop promptly on local logout/background.
          clearTimeout(renewal);
          renewal = setTimeout(() => { release(); attempts = 0; void connect(); }, 60_000);
        } else if (['failed', 'disconnected', 'closed'].includes(connection.connectionState)) failed();
      });
      deadline = setTimeout(() => failed(), 25_000);
      connection.addTransceiver('video', { direction: 'recvonly' });
      await connection.setLocalDescription(await connection.createOffer());
      if (connection.iceGatheringState !== 'complete') await new Promise<void>(resolve => {
        const done = () => { clearTimeout(timer); connection.removeEventListener('icegatheringstatechange', check); signal.removeEventListener('abort', abort); resolve(); };
        const check = () => { if (connection.iceGatheringState === 'complete') done(); };
        const abort = () => { done(); };
        const timer = setTimeout(done, 8000);
        connection.addEventListener('icegatheringstatechange', check); signal.addEventListener('abort', abort); check();
        if (signal.aborted) abort();
      });
      if (!current()) return;
      const answer = await negotiate(connection.localDescription?.sdp ?? '', signal);
      if (current()) await connection.setRemoteDescription({ type: 'answer', sdp: answer });
    } catch (error) { if (!signal.aborted && !stopped) failed(error); }
  }
  void connect();
  return () => { stopped = true; clearTimeout(retry); release(); onState('stopped'); };
}
