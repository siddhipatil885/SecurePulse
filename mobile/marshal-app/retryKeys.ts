/** Keeps mutation IDs stable while a user retries an unconfirmed request. */
export class RetryKeyRegistry {
  private readonly entries = new Map<string, string>();
  private readonly createKey: () => string;

  constructor(createKey: () => string = () => `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`) {
    this.createKey = createKey;
  }

  get(channel: string, fingerprint: string): string {
    const operation = JSON.stringify([channel, fingerprint]);
    const existing = this.entries.get(operation);
    if (existing) return existing;
    const key = this.createKey();
    this.entries.set(operation, key);
    return key;
  }

  complete(channel: string, fingerprint: string): void {
    this.entries.delete(JSON.stringify([channel, fingerprint]));
  }

  clear(): void {
    this.entries.clear();
  }
}
