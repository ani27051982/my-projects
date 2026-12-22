// Author: Animesh Kumar Dubey
import { roundTo } from '../lib/format';
import { median } from './faceMath';

/** Longer than this between two presses is thinking, not typing. */
const PAUSE_MS = 2_000;
const BASELINE_PRESSES = 150;
const RECENT_PRESSES = 40;
const LARGEST_SHIFT = 10;
/** Keeps a very even typist's small changes from looking huge. */
const SMALLEST_SPREAD_MS = 8;

/** How far the middle of `recent` moved from `baseline`, in units of the baseline's own spread. */
export function robustShift(recent: readonly number[], baseline: readonly number[]): number {
  const middle = median(baseline);
  const spread = Math.max(SMALLEST_SPREAD_MS, 1.4826 * median(baseline.map((value) => Math.abs(value - middle))));
  return Math.abs(median(recent) - middle) / spread;
}

class Timing {
  private baseline: number[] = [];
  private recent: number[] = [];

  add(ms: number): void {
    if (this.baseline.length < BASELINE_PRESSES) {
      this.baseline.push(ms);
      return;
    }
    this.recent.push(ms);
    if (this.recent.length > RECENT_PRESSES) this.recent.shift();
  }

  get ready(): boolean {
    return this.baseline.length >= BASELINE_PRESSES;
  }

  shift(): number {
    return this.recent.length < RECENT_PRESSES ? 0 : robustShift(this.recent, this.baseline);
  }
}

/**
 * Typing rhythm from times alone: how long a key is held and how long until the next one.
 * It is never told which key was pressed; a release is matched to the oldest press still held.
 */
export class TypingRhythm {
  private readonly dwell = new Timing();
  private readonly gap = new Timing();
  private held: number[] = [];
  private lastPress: number | null = null;

  /** Returns the seconds of active typing this press adds. */
  press(atMs: number): number {
    const since = this.lastPress === null ? Infinity : atMs - this.lastPress;
    this.lastPress = atMs;
    this.held.push(atMs);
    if (since > PAUSE_MS) {
      this.held = [atMs]; // A release lost during the pause must not pair with this press.
      return 0;
    }
    this.gap.add(since);
    return since / 1000;
  }

  release(atMs: number): void {
    const pressed = this.held.shift();
    if (pressed !== undefined && atMs - pressed <= PAUSE_MS) this.dwell.add(atMs - pressed);
  }

  get learning(): boolean {
    return !this.gap.ready || !this.dwell.ready;
  }

  /** 0 while learning. Otherwise the average move of hold time and gap time, at most 10. */
  shift(): number {
    if (this.learning) return 0;
    return roundTo(Math.min(LARGEST_SHIFT, (this.dwell.shift() + this.gap.shift()) / 2), 2);
  }
}
