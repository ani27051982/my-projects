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
  /** Other versions of an answer that are kept here for the student to choose from, by question. */
  others: Record<string, readonly string[]>;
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
 *
 * Text from here must not replace an answer that was written on another computer or in another tab meanwhile. The
 * server's answer then stays, and the text goes to `others`, where the student can take it back.
 */
export class AnswerSaver {
  private readonly pending = new Map<string, string>();
  /** What the server can have for a pending text: the answer it was typed over, and every text sent since. */
  private readonly expected = new Map<string, readonly string[]>();
  private readonly others = new Map<string, readonly string[]>();
  private readonly due = new Set<string>();
  private readonly rejected = new Map<string, { text: string; reason: string }>();
  private readonly pause = new Pause();
  private waiting: ((allSaved: boolean) => void)[] = [];
  /** The last number used here. It is ahead of the server while a request got no answer. */
  private sequence: number;
  /** The newest state of the server that arrived here. */
  private server: Attempt;
  private phase: SaverState['phase'] = 'idle';
  private savedAt: Date | null = null;
  private timer?: ReturnType<typeof setTimeout>;
  private firstEditAt: number | null = null;
  private running = false;
  private closed = false;

  constructor(private readonly options: Options) {
    this.sequence = options.attempt.sequence;
    this.server = options.attempt;
    for (const [questionId, { text, expected, others }] of Object.entries(options.drafts.read())) {
      if (others.length > 0) this.others.set(questionId, others);
      if (text === null) continue;
      this.pending.set(questionId, text);
      this.expected.set(questionId, expected);
    }
    this.compare();
    if (this.others.size > 0) this.publish(this.phase);
  }

  /** The text the student typed that the server does not have, or undefined. */
  unsavedText(questionId: string): string | undefined {
    return this.pending.get(questionId) ?? this.rejected.get(questionId)?.text;
  }

  get unsavedTexts(): Record<string, string> {
    return Object.fromEntries([...[...this.rejected].map(([questionId, { text }]) => [questionId, text] as const), ...this.pending]);
  }

  get hasUnsaved(): boolean {
    return this.pending.size > 0 || this.hasOthers;
  }

  /** The student still has to choose between two versions of an answer. */
  get hasOthers(): boolean {
    return this.others.size > 0;
  }

  /**
   * Every state of the server has to come through here before it is shown. False for one that must not be: it is
   * older than what is known already, or it comes after the page was closed.
   */
  take(attempt: Attempt): boolean {
    if (this.closed || attempt.sequence < this.server.sequence) return false;
    this.server = attempt;
    this.sequence = Math.max(this.sequence, attempt.sequence);
    this.compare();
    return true;
  }

  /** Makes a kept version the answer. The one it replaces is kept in its place, so a wrong press loses nothing. */
  use(questionId: string, text: string): void {
    if (this.closed) return;
    const shown = this.shown(questionId);
    this.keepOthers(questionId, [...this.othersOf(questionId).filter((other) => other !== text), ...(shown ? [shown] : [])]);
    this.edit(questionId, text);
    this.publish('editing');
  }

  discard(questionId: string, text: string): void {
    this.keepOthers(questionId, this.othersOf(questionId).filter((other) => other !== text));
    this.storeDrafts();
    this.publish(this.phase);
  }

  edit(questionId: string, text: string): void {
    if (this.closed) return;
    if (this.unsavedText(questionId) === undefined) this.expected.set(questionId, [this.answerOf(questionId)]);
    this.pending.set(questionId, text);
    this.rejected.delete(questionId);
    this.due.delete(questionId);
    this.storeDrafts();
    if (!this.running) this.publish('editing');
    this.schedule();
  }

  /** Sends everything now. False when something could not be saved; it stays pending and is retried. */
  flush(): Promise<boolean> {
    if (this.pending.size === 0) return Promise.resolve(this.rejected.size === 0 && !this.hasOthers);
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
      let text: string | null = null;
      this.publish(failures ? 'retrying' : 'saving');
      try {
        // Ahead of the server, a save would be accepted whatever was saved elsewhere. So look there first.
        if (this.sequence > this.server.sequence) await this.look();
        if (this.closed || !this.due.has(questionId)) continue;
        text = this.pending.get(questionId) as string;
        this.expected.set(questionId, [...(this.expected.get(questionId) as string[]), text]);
        this.storeDrafts();
        this.confirm(questionId, text, await this.options.save(questionId, text, ++this.sequence));
        failures = 0;
        conflicts = 0;
      } catch (error) {
        if (isStatus(error, 409) && ++conflicts <= MAX_CONFLICTS_IN_A_ROW) continue;
        if (text !== null && error instanceof ApiError && !isStatus(error, 409) && !isTemporary(error)) {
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
    if (this.pending.size === 0) this.settle(this.rejected.size === 0 && !this.hasOthers);
  }

  private confirm(questionId: string, text: string, attempt: Attempt): void {
    if (this.closed) return; // A newer saver may own the draft store by now.
    this.savedAt = new Date();
    if (attempt.sequence < this.server.sequence) return; // A newer state came first, and it is on screen.
    this.expected.set(questionId, [text]);
    this.take({ ...attempt, answers: { ...attempt.answers, [questionId]: text } });
    this.options.onAttempt(attempt);
  }

  /** Reads the server's sequence and answers. What the student typed is kept. */
  private async look(): Promise<void> {
    const attempt = await this.options.reload();
    if (this.closed) return;
    if (attempt.status !== 'in_progress') this.close();
    else if (!this.take(attempt)) return;
    this.options.onAttempt(attempt);
  }

  /** Drops what the server has already, and sets aside what would replace an answer from elsewhere. */
  private compare(): void {
    const before = this.others.size;
    let setAside = false;
    for (const [questionId, text] of this.pending) {
      const answer = this.answerOf(questionId);
      const saved = answer === text;
      // While a request got no answer, older text can still arrive at the server. The newest has to follow it.
      if (saved ? this.sequence > this.server.sequence : this.expected.get(questionId)?.includes(answer)) continue;
      this.pending.delete(questionId);
      this.due.delete(questionId);
      if (saved) continue;
      this.keepOthers(questionId, [...this.othersOf(questionId), text]);
      setAside = true;
    }
    for (const [questionId, versions] of this.others) {
      this.keepOthers(questionId, versions.filter((version) => version !== this.shown(questionId)));
    }
    this.storeDrafts();
    if (setAside || this.others.size !== before) this.publish(this.phase);
  }

  private answerOf(questionId: string): string {
    return this.server.answers[questionId] ?? '';
  }

  /** The text in the field. */
  private shown(questionId: string): string {
    return this.unsavedText(questionId) ?? this.answerOf(questionId);
  }

  private othersOf(questionId: string): readonly string[] {
    return this.others.get(questionId) ?? [];
  }

  private keepOthers(questionId: string, versions: readonly string[]): void {
    if (versions.length > 0) this.others.set(questionId, versions);
    else this.others.delete(questionId);
  }

  /** The text stays on screen and in the draft store; only sending it again unchanged would be pointless. */
  private reject(questionId: string, text: string, error: ApiError): void {
    this.due.delete(questionId);
    if (this.pending.get(questionId) !== text) return;
    this.pending.delete(questionId);
    this.rejected.set(questionId, { text, reason: errorText(error) });
  }

  private storeDrafts(): void {
    const questions = new Set([...this.rejected.keys(), ...this.pending.keys(), ...this.others.keys()]);
    this.options.drafts.write(Object.fromEntries([...questions].map((questionId) => [questionId, {
      text: this.unsavedText(questionId) ?? null,
      expected: this.expected.get(questionId) ?? [],
      others: this.othersOf(questionId),
    }])));
  }

  private settle(allSaved: boolean): void {
    const waiting = this.waiting;
    this.waiting = [];
    for (const resolve of waiting) resolve(allSaved);
  }

  private publish(phase: SaverState['phase']): void {
    this.phase = phase;
    const rejected = Object.fromEntries([...this.rejected].map(([questionId, { reason }]) => [questionId, reason]));
    this.options.onState({ phase, savedAt: this.savedAt, rejected, others: Object.fromEntries(this.others) });
  }
}
