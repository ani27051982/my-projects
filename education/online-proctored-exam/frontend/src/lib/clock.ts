// Author: Animesh Kumar Dubey

/** The server's time, kept on the browser's monotonic timer so a wrong or changed computer clock has no effect. */
export class ServerClock {
  private offset = 0;

  constructor(serverTime: string) {
    this.sync(serverTime);
  }

  sync(serverTime: string): void {
    this.offset = Date.parse(serverTime) - performance.now();
  }

  now(): number {
    return performance.now() + this.offset;
  }

  /** Converts a `performance.now()` reading to an ISO time on the server's clock. */
  toIso(monotonicMs: number): string {
    return new Date(monotonicMs + this.offset).toISOString();
  }
}
