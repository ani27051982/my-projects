// Author: Animesh Kumar Dubey
import { ApiError, errorText, isStatus, isTemporary } from '../api/http';
import type { Attempt } from '../api/types';
import { backoffDelay, Pause } from '../lib/backoff';
import type { DraftStore } from './browserStore';

export interface SaverState {
  phase: 'idle' | 'editing' | 'saving' | 'saved' | 'retrying';
  savedAt: Date | null;
  /** Answers the server refused for good, by question, with its reason. */
  rejected: Record<string, string>;
}

interface Options {
  attempt: Attempt;
  drafts: DraftStore;
  save: (questionId: string, answer: string, sequence: number) => Promise<Attempt>;
  reload: () => Promise<Attempt>;
  onState: (state: SaverState) => void;
  /** Every attempt the server sends back, so time and other tabs' answers stay current. */
  onAttempt: (attempt: Attempt) => void;
  debounceMs?: number;
  maxWaitMs?: number;
}

const MAX_CONFLICTS_IN_A_ROW = 3;

/**
 * Saves answers one at a time, in order.
 *
 * `pending` holds the newest text the server has not confirmed. Every request, a retry included, uses a new and
 * higher sequence, so a delayed older request can never replace newer text: the server refuses it.
 */
export class AnswerSaver {
  private readonly pending = new Map<string, string>();
  private readonly due = new Set<string>();
  private readonly rejected = new Map<string, { text: string; reason: string }>();
  private readonly pause = new Pause();
  private waiting: ((allSaved: boolean) => void)[] = [];
  private sequence: number;
  private savedAt: Date | null = null;
  private timer?: ReturnType<typeof setTimeout>;
  private firstEditAt: number | null = null;
  private running = false;
  private closed = false;

  constructor(private readonly options: Options) {
    this.sequence = options.attempt.sequence;
    for (const [questionId, text] of Object.entries(options.drafts.read())) {
      if (options.attempt.answers[questionId] !== text) this.pending.set(questionId, text);
    }
    this.storeDrafts();
  }

  /** The text the student typed that the server does not have, or undefined. */
  unsavedText(questionId: string): string | undefined {
    return this.pending.get(questionId) ?? this.rejected.get(questionId)?.text;
  }

  get hasUnsaved(): boolean {
    return this.pending.size > 0;
  }

  edit(questionId: string, text: string): void {
    if (this.closed) return;
    this.pending.set(questionId, text);
    this.rejected.delete(questionId);
    this.due.delete(questionId);
    this.storeDrafts();
    if (!this.running) this.publish('editing');
    this.schedule();
  }

  /** Sends everything now. False when something could not be saved; it stays pending and is retried. */
  flush(): Promise<boolean> {
    if (this.pending.size === 0) return Promise.resolve(this.rejected.size === 0);
    if (this.closed) return Promise.resolve(false);
    const done = new Promise<boolean>((resolve) => { this.waiting.push(resolve); });
    this.sendNow();
    return done;
  }

  /** Starts sending without waiting: after a refresh, when the tab is hidden, when the connection is back. */
  sendNow(): void {
    this.pause.cut();
    this.sendDue();
  }

  /** The attempt is over or the page is closing. Unsaved text stays in the draft store. */
  close(): void {
    this.closed = true;
    clearTimeout(this.timer);
    this.pause.cut();
    this.settle(false);
  }

  private sendDue(): void {
    clearTimeout(this.timer);
    this.firstEditAt = null;
    for (const questionId of this.pending.keys()) this.due.add(questionId);
    void this.run();
  }

  private schedule(): void {
    const { debounceMs = 800, maxWaitMs = 5_000 } = this.options;
    const now = Date.now();
    this.firstEditAt ??= now;
    const wait = Math.min(debounceMs, Math.max(0, this.firstEditAt + maxWaitMs - now));
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.sendDue(), wait);
  }

  private async run(): Promise<void> {
    if (this.running) return;
    this.running = true;
    let failures = 0;
    let conflicts = 0;
    while (!this.closed && this.due.size > 0) {
      const questionId = this.due.values().next().value as string;
      const text = this.pending.get(questionId) as string;
      this.publish(failures ? 'retrying' : 'saving');
      try {
        this.confirm(questionId, text, await this.options.save(questionId, text, ++this.sequence));
        failures = 0;
        conflicts = 0;
      } catch (error) {
        const stale = isStatus(error, 409) && ++conflicts <= MAX_CONFLICTS_IN_A_ROW;
        if (stale && (await this.catchUp())) continue;
        if (!stale && error instanceof ApiError && !isStatus(error, 409) && !isTemporary(error)) {
          this.reject(questionId, text, error);
          continue;
        }
        failures += 1;
        conflicts = 0;
        if (this.closed) break;
        this.publish('retrying');
        this.settle(false);
        await this.pause.wait(backoffDelay(failures));
      }
    }
    this.running = false;
    if (this.closed) return;
    this.publish(this.pending.size > 0 ? 'editing' : 'saved');
    if (this.pending.size === 0) this.settle(this.rejected.size === 0);
  }

  private confirm(questionId: string, text: string, attempt: Attempt): void {
    if (this.closed) return; // A newer saver may own the draft store by now.
    this.sequence = Math.max(this.sequence, attempt.sequence);
    this.savedAt = new Date();
    if (this.pending.get(questionId) === text) {
      this.pending.delete(questionId);
      this.due.delete(questionId);
      this.storeDrafts();
    }
    this.options.onAttempt(attempt);
  }

  /** After a stale sequence: take the server's sequence and keep what the student typed. */
  private async catchUp(): Promise<boolean> {
    try {
      const attempt = await this.options.reload();
      this.sequence = Math.max(this.sequence, attempt.sequence);
      if (attempt.status !== 'in_progress') this.close();
      this.options.onAttempt(attempt);
      return true;
    } catch {
      return false;
    }
  }

  /** The text stays on screen and in the draft store; only sending it again unchanged would be pointless. */
  private reject(questionId: string, text: string, error: ApiError): void {
    this.due.delete(questionId);
    if (this.pending.get(questionId) !== text) return;
    this.pending.delete(questionId);
    this.rejected.set(questionId, { text, reason: errorText(error) });
  }

  private storeDrafts(): void {
    const refused = [...this.rejected].map(([questionId, { text }]) => [questionId, text]);
    this.options.drafts.write({ ...Object.fromEntries(refused), ...Object.fromEntries(this.pending) });
  }

  private settle(allSaved: boolean): void {
    const waiting = this.waiting;
    this.waiting = [];
    for (const resolve of waiting) resolve(allSaved);
  }

  private publish(phase: SaverState['phase']): void {
    const rejected = Object.fromEntries([...this.rejected].map(([questionId, { reason }]) => [questionId, reason]));
    this.options.onState({ phase, savedAt: this.savedAt, rejected });
  }
}
