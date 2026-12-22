// Author: Animesh Kumar Dubey
import type { WindowMeasures } from '../api/types';
import { isAway, normalPosition, type Direction, type FaceReading } from './faceMath';
import { Sustained } from './sustained';

const CALIBRATION_READINGS = 20;
const DARK_BELOW = 45;

export type FaceNote = 'calibrating' | 'in_view' | 'not_in_view' | 'several' | 'away' | 'dark';

type CameraMeasures = Pick<WindowMeasures,
  'camera_seconds' | 'face_missing_seconds' | 'multiple_faces_seconds' | 'gaze_away_seconds' | 'low_light_seconds'>;

/** Turns face readings into seconds. The first ten seconds or so with one face teach it the normal position. */
export class FaceTracker {
  private readonly missing = new Sustained(1);
  private readonly several = new Sustained(1);
  private readonly away = new Sustained(2);
  private learning: Direction[] = [];
  private normal: Direction | null = null;

  recalibrate(): void {
    this.learning = [];
    this.normal = null;
  }

  update(reading: FaceReading, seconds: number): { measures: CameraMeasures; note: FaceNote } {
    const dark = reading.luminance < DARK_BELOW;
    const lookingAway = this.looksAway(reading);
    return {
      measures: {
        camera_seconds: seconds,
        face_missing_seconds: this.missing.update(reading.faces === 0, seconds),
        multiple_faces_seconds: this.several.update(reading.faces > 1, seconds),
        gaze_away_seconds: this.away.update(lookingAway, seconds),
        low_light_seconds: dark ? seconds : 0,
      },
      note: this.describe(reading, dark, lookingAway),
    };
  }

  private looksAway({ direction }: FaceReading): boolean {
    if (!direction) return false;
    if (this.normal) return isAway(direction, this.normal);
    this.learning.push(direction);
    if (this.learning.length >= CALIBRATION_READINGS) {
      this.normal = normalPosition(this.learning);
      this.learning = [];
    }
    return false;
  }

  private describe(reading: FaceReading, dark: boolean, lookingAway: boolean): FaceNote {
    if (dark) return 'dark';
    if (reading.faces === 0) return 'not_in_view';
    if (reading.faces > 1) return 'several';
    if (!this.normal) return 'calibrating';
    return lookingAway ? 'away' : 'in_view';
  }
}
