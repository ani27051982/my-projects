// Author: Animesh Kumar Dubey
import type { MeasuredWindow, WindowMeasures } from '../api/types';
import { roundTo } from '../lib/format';

const LONGEST_WINDOW = 60;
const LARGEST_COUNT = 100;
const LARGEST_SHIFT = 10;
/** After a computer sleeps for hours there is no point in reporting every minute of it. */
const MOST_WINDOWS_AT_ONCE = 10;

const nothing = (): WindowMeasures => ({
  focus_loss_count: 0, focus_away_seconds: 0, fullscreen_exit_count: 0, paste_count: 0, network_drop_count: 0,
  camera_seconds: 0, face_missing_seconds: 0, multiple_faces_seconds: 0, gaze_away_seconds: 0, low_light_seconds: 0,
  microphone_seconds: 0, voice_seconds: 0,
  typing_seconds: 0, typing_rhythm_shift: 0,
});

type Additive = Exclude<keyof WindowMeasures, 'focus_away_seconds' | 'typing_rhythm_shift'>;

/** Adds up what the sensors report until the window is closed. All times are `performance.now()` readings. */
export class WindowAggregator {
  private measures = nothing();
  private absences: { from: number; to: number | null }[] = [];

  constructor(private startedAt: number, private readonly toIso: (monotonicMs: number) => string) {}

  add(amounts: Partial<Record<Additive, number>>): void {
    for (const [field, amount] of Object.entries(amounts)) this.measures[field as Additive] += amount;
  }

  /** The rhythm shift is a level, not an amount: a window keeps its highest one. */
  noteRhythmShift(shift: number): void {
    this.measures.typing_rhythm_shift = Math.max(this.measures.typing_rhythm_shift, shift);
  }

  leavePage(at: number): void {
    this.absences.push({ from: at, to: null });
    this.measures.focus_loss_count += 1;
  }

  returnToPage(at: number): void {
    const open = this.absences.at(-1);
    if (open?.to === null) open.to = at;
  }

  /**
   * Ends the window. Usually one comes back. When the browser slept or slowed its timers there can be several of up
   * to 60 s, so time away is reported in full; everything counted sits in the last one.
   */
  close(at: number): MeasuredWindow[] {
    const elapsed = (at - this.startedAt) / 1000;
    if (elapsed < 1) return [];
    const windows: MeasuredWindow[] = [];
    const pieces = Math.ceil(elapsed / LONGEST_WINDOW);
    for (let left = Math.min(pieces, MOST_WINDOWS_AT_ONCE); left > 0; left -= 1) {
      const to = at - ((left - 1) * elapsed * 1000) / pieces;
      const from = to - (elapsed * 1000) / pieces;
      windows.push(this.describe(from, to, left === 1 ? this.measures : nothing()));
    }
    this.startedAt = at;
    this.measures = nothing();
    this.absences = this.absences.filter(({ to }) => to === null);
    return windows;
  }

  private describe(from: number, to: number, measures: WindowMeasures): MeasuredWindow {
    const duration = Math.max(1, Math.round((to - from) / 1000));
    const seconds = (value: number) => roundTo(Math.min(duration, value), 1);
    const count = (value: number) => Math.min(LARGEST_COUNT, Math.round(value));
    return {
      started_at: this.toIso(from),
      duration_seconds: duration,
      focus_loss_count: count(measures.focus_loss_count),
      focus_away_seconds: seconds(this.secondsAway(from, to)),
      fullscreen_exit_count: count(measures.fullscreen_exit_count),
      paste_count: count(measures.paste_count),
      network_drop_count: count(measures.network_drop_count),
      camera_seconds: seconds(measures.camera_seconds),
      face_missing_seconds: seconds(measures.face_missing_seconds),
      multiple_faces_seconds: seconds(measures.multiple_faces_seconds),
      gaze_away_seconds: seconds(measures.gaze_away_seconds),
      low_light_seconds: seconds(measures.low_light_seconds),
      microphone_seconds: seconds(measures.microphone_seconds),
      voice_seconds: seconds(measures.voice_seconds),
      typing_seconds: seconds(measures.typing_seconds),
      typing_rhythm_shift: roundTo(Math.min(LARGEST_SHIFT, measures.typing_rhythm_shift), 2),
    };
  }

  private secondsAway(from: number, to: number): number {
    return this.absences.reduce((sum, absence) => {
      const overlap = Math.min(to, absence.to ?? to) - Math.max(from, absence.from);
      return sum + Math.max(0, overlap) / 1000;
    }, 0);
  }
}
