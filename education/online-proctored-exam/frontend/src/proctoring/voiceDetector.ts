// Author: Animesh Kumar Dubey
// Decides from loudness numbers whether someone is speaking. No sound is kept: only the last 1.5 s of levels.

const SPEECH_LOW_HZ = 300;
const SPEECH_HIGH_HZ = 3_400;
const SILENCE_DB = -120;

const toPower = (db: number) => (Number.isFinite(db) ? 10 ** (db / 10) : 0);
const toDb = (power: number) => (power > 0 ? 10 * Math.log10(power) : SILENCE_DB);

export interface SoundLevel {
  /** Loudness between 300 and 3400 Hz, in dB. */
  speechDb: number;
  /** How much of all sound lies in that band, 0 to 1. */
  speechShare: number;
}

/** `spectrum` holds one dB value per frequency step, from 0 Hz to half the sample rate. */
export function soundLevel(spectrum: ArrayLike<number>, sampleRate: number): SoundLevel {
  const step = sampleRate / 2 / spectrum.length;
  let speech = 0;
  let total = 0;
  for (let i = 0; i < spectrum.length; i += 1) {
    const power = toPower(spectrum[i] as number);
    const hertz = i * step;
    total += power;
    if (hertz >= SPEECH_LOW_HZ && hertz <= SPEECH_HIGH_HZ) speech += power;
  }
  return { speechDb: toDb(speech), speechShare: total > 0 ? speech / total : 0 };
}

const ABOVE_FLOOR_DB = 10;
const MINIMUM_SHARE = 0.4;
const RECENT_SECONDS = 1.5;
/** Speech rises and falls with every syllable. A fan or traffic hum does not. */
const MINIMUM_SWING_DB = 6;
const ACTIVE_SHARE = 0.5;
const FLOOR_FALL_PER_SECOND = 4;
const FLOOR_RISE_DB_PER_SECOND = 1.5;

export class VoiceDetector {
  private floorDb: number | null = null;
  private recent: { db: number; loud: boolean; seconds: number }[] = [];

  /** Returns true while speech is going on. Clicks and single knocks are too short to count. */
  update({ speechDb, speechShare }: SoundLevel, seconds: number): boolean {
    const floor = this.followFloor(speechDb, seconds);
    const loud = speechDb > floor + ABOVE_FLOOR_DB && speechShare > MINIMUM_SHARE;
    this.remember({ db: speechDb, loud, seconds });
    const covered = this.recent.reduce((sum, item) => sum + item.seconds, 0);
    if (covered < RECENT_SECONDS * 0.8) return false;
    const active = this.recent.reduce((sum, item) => sum + (item.loud ? item.seconds : 0), 0);
    const levels = this.recent.map(({ db }) => db);
    const swing = Math.max(...levels) - Math.min(...levels);
    return active / covered >= ACTIVE_SHARE && swing >= MINIMUM_SWING_DB;
  }

  /** The room's quiet level: follows drops quickly and rises slowly, so speech does not become the new normal. */
  private followFloor(db: number, seconds: number): number {
    const floor = this.floorDb ?? db;
    this.floorDb = db < floor
      ? floor + (db - floor) * Math.min(1, FLOOR_FALL_PER_SECOND * seconds)
      : Math.min(db, floor + FLOOR_RISE_DB_PER_SECOND * seconds);
    return this.floorDb;
  }

  private remember(item: { db: number; loud: boolean; seconds: number }): void {
    this.recent.push(item);
    let covered = this.recent.reduce((sum, { seconds }) => sum + seconds, 0);
    while (this.recent.length > 1 && covered - (this.recent[0]?.seconds ?? 0) >= RECENT_SECONDS) {
      covered -= this.recent.shift()?.seconds ?? 0;
    }
  }
}
