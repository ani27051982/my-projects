// Author: Animesh Kumar Dubey
import { isTemporary } from '../api/http';
import type { MeasuredWindow, ProctorWindow } from '../api/types';
import { backoffDelay, Pause } from '../lib/backoff';

/** One hour of windows. Beyond that the oldest go first. */
const LONGEST_QUEUE = 240;

/** Sends windows in order, one at a time, on its own. Answers never wait for it. */
export class WindowSender {
  private readonly queue: ProctorWindow[] = [];
  private readonly pause = new Pause();
  private readonly onOnline = () => this.pause.cut();
  private sending = false;
  private stopped = false;

  constructor(private sequence: number, private readonly send: (window: ProctorWindow) => Promise<unknown>) {
    window.addEventListener('online', this.onOnline);
  }

  add(measured: MeasuredWindow): void {
    this.queue.push({ sequence: this.sequence, ...measured });
    this.sequence += 1;
    if (this.queue.length > LONGEST_QUEUE) this.queue.shift();
    void this.run();
  }

  /** Tries what is queued once more and gives up on the first failure: the attempt is over. */
  finish(): void {
    this.stopped = true;
    this.pause.cut();
    window.removeEventListener('online', this.onOnline);
  }

  private async run(): Promise<void> {
    if (this.sending) return;
    this.sending = true;
    let failures = 0;
    while (this.queue.length > 0) {
      const next = this.queue[0] as ProctorWindow;
      try {
        await this.send(next);
      } catch (error) {
        if (isTemporary(error)) {
          if (this.stopped) break;
          failures += 1;
          await this.pause.wait(backoffDelay(failures));
          continue;
        }
        // The server refused this window for good. The next one may still be fine.
      }
      failures = 0;
      if (this.queue[0] === next) this.queue.shift();
    }
    this.sending = false;
  }
}
