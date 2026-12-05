import * as SecureStore from 'expo-secure-store';

const QUEUE_KEY = 'securepulse.marshal.offline_queue.v1';
export const MAX_QUEUE_SIZE = 50;
const MAX_ATTEMPTS = 8;
const BASE_BACKOFF_MS = 2000;
const MAX_BACKOFF_MS = 60000;

export interface QueuedAction {
  id: string;
  origin: string;
  accountId: string;
  path: string;
  method: 'POST' | 'PUT';
  body: unknown;
  label: string;
  createdAt: string;
  attempts: number;
  nextRetryAt: number;
  lastError: string | null;
}

export interface FlushResult {
  flushed: number;
  remaining: number;
  dropped: Array<{ label: string; reason: string }>;
  unauthorized: boolean;
}

export class RetryableRequestError extends Error {
  readonly retryable = true;
  constructor(message: string) {
    super(message);
    this.name = 'RetryableRequestError';
  }
}

export class QueueFullError extends Error {
  readonly code = 'QUEUE_FULL';
  constructor(
    message = 'Offline queue is full. Your new action has not been saved. Please reconnect and synchronize pending actions before trying again.',
  ) {
    super(message);
    this.name = 'QueueFullError';
  }
}

export class ApiResponseError extends Error {
  readonly status: number;
  readonly retryable: boolean;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiResponseError';
    this.status = status;
    this.retryable = status === 429 || status >= 500;
  }
}

export function isRetryableError(error: unknown): boolean {
  if (error instanceof RetryableRequestError) return true;
  if (error instanceof ApiResponseError) return error.retryable;
  if (error instanceof Error) {
    return (
      error.name === 'AbortError' ||
      error.message === 'Network request failed' ||
      error.message === 'Failed to fetch'
    );
  }
  return false;
}

let queueLock: Promise<unknown> = Promise.resolve();

function serialized<T>(fn: () => Promise<T>): Promise<T> {
  const next = queueLock.then(fn, fn);
  queueLock = next.catch(() => undefined);
  return next;
}

function belongsTo(item: QueuedAction, origin: string, accountId: string): boolean {
  return item.origin === origin && item.accountId === accountId;
}

function extractRequestId(body: unknown): string | null {
  if (!body || typeof body !== 'object') return null;
  const record = body as Record<string, unknown>;
  if (typeof record.client_request_id === 'string' && record.client_request_id) {
    return record.client_request_id;
  }
  if (typeof record.client_message_id === 'string' && record.client_message_id) {
    return record.client_message_id;
  }
  return null;
}

async function readAll(): Promise<QueuedAction[]> {
  try {
    const raw = await SecureStore.getItemAsync(QUEUE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

async function writeAll(items: QueuedAction[]): Promise<void> {
  if (items.length === 0) {
    await SecureStore.deleteItemAsync(QUEUE_KEY);
    return;
  }
  await SecureStore.setItemAsync(QUEUE_KEY, JSON.stringify(items));
}

async function writeForAccount(
  origin: string,
  accountId: string,
  accountItems: QueuedAction[],
): Promise<void> {
  const others = (await readAll()).filter((item) => !belongsTo(item, origin, accountId));
  await writeAll([...others, ...accountItems]);
}

export function loadOfflineQueue(origin: string, accountId: string): Promise<QueuedAction[]> {
  return serialized(async () => {
    if (!origin || !accountId) return [];
    return (await readAll()).filter((item) => belongsTo(item, origin, accountId));
  });
}

export function clearOfflineQueue(origin?: string, accountId?: string): Promise<void> {
  return serialized(async () => {
    if (!origin || !accountId) {
      await SecureStore.deleteItemAsync(QUEUE_KEY);
      return;
    }
    const others = (await readAll()).filter((item) => !belongsTo(item, origin, accountId));
    await writeAll(others);
  });
}

export function enqueueOfflineAction(input: {
  origin: string;
  accountId: string;
  path: string;
  method: 'POST' | 'PUT';
  body: unknown;
  label: string;
  now?: number;
}): Promise<QueuedAction[]> {
  return serialized(async () => {
    if (!input.origin || !input.accountId) {
      throw new Error('Cannot queue offline action without an authenticated account.');
    }
    const now = input.now ?? Date.now();
    const accountItems = (await readAll()).filter((item) =>
      belongsTo(item, input.origin, input.accountId),
    );
    const requestId = extractRequestId(input.body);
    if (
      requestId &&
      accountItems.some(
        (existing) =>
          existing.path === input.path &&
          existing.method === input.method &&
          extractRequestId(existing.body) === requestId,
      )
    ) {
      return accountItems;
    }
    if (accountItems.length >= MAX_QUEUE_SIZE) {
      throw new QueueFullError();
    }
    const entry: QueuedAction = {
      id: `q-${now}-${Math.random().toString(36).slice(2, 10)}`,
      origin: input.origin,
      accountId: input.accountId,
      path: input.path,
      method: input.method,
      body: input.body,
      label: input.label,
      createdAt: new Date(now).toISOString(),
      attempts: 0,
      nextRetryAt: now + BASE_BACKOFF_MS,
      lastError: null,
    };
    const next = [...accountItems, entry];
    await writeForAccount(input.origin, input.accountId, next);
    return next;
  });
}

export function flushOfflineQueue(options: {
  origin: string;
  accountId: string;
  send: (path: string, body: unknown, method: 'POST' | 'PUT') => Promise<unknown>;
  now?: number;
  force?: boolean;
}): Promise<FlushResult> {
  return serialized(async () => {
    if (!options.origin || !options.accountId) {
      return { flushed: 0, remaining: 0, dropped: [], unauthorized: false };
    }
    const now = options.now ?? Date.now();
    const items = (await readAll()).filter((item) =>
      belongsTo(item, options.origin, options.accountId),
    );
    if (items.length === 0) {
      return { flushed: 0, remaining: 0, dropped: [], unauthorized: false };
    }

    let flushed = 0;
    let unauthorized = false;
    const dropped: Array<{ label: string; reason: string }> = [];
    const remaining: QueuedAction[] = [];

    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      if (!item) continue;
      if (!options.force && item.nextRetryAt > now) {
        remaining.push(item);
        continue;
      }
      try {
        await options.send(item.path, item.body, item.method);
        flushed += 1;
      } catch (error) {
        if (error instanceof ApiResponseError && error.status === 401) {
          unauthorized = true;
          remaining.push(...items.slice(i));
          break;
        }
        if (isRetryableError(error)) {
          const attempts = item.attempts + 1;
          if (attempts >= MAX_ATTEMPTS) {
            dropped.push({
              label: item.label,
              reason: `${item.label} failed after ${MAX_ATTEMPTS} retries.`,
            });
          } else {
            const delay = Math.min(BASE_BACKOFF_MS * 2 ** (attempts - 1), MAX_BACKOFF_MS);
            remaining.push({
              ...item,
              attempts,
              nextRetryAt: now + delay,
              lastError: error instanceof Error ? error.message : 'Network error',
            });
          }
          continue;
        }
        dropped.push({
          label: item.label,
          reason: error instanceof Error ? error.message : `${item.label} could not be replayed.`,
        });
      }
    }

    await writeForAccount(options.origin, options.accountId, remaining);
    return { flushed, remaining: remaining.length, dropped, unauthorized };
  });
}
