// Author: Animesh Kumar Dubey
import { describe, expect, it } from 'vitest';
import {
  eyeDirection, headDirection, isAway, lookDirection, meanLuminance, median, normalPosition, type FaceReading,
} from '../src/proctoring/faceMath';
import { FaceTracker } from '../src/proctoring/faceTracker';
import { Sustained } from '../src/proctoring/sustained';
import { robustShift, TypingRhythm } from '../src/proctoring/typingRhythm';
import { soundLevel, VoiceDetector } from '../src/proctoring/voiceDetector';
import { WindowAggregator } from '../src/proctoring/windowAggregator';

/** A head turned by `yaw` to its own left and raised by `pitch`, as the model's column-major matrix. */
function pose(yaw: number, pitch = 0): number[] {
  const [y, p] = [(yaw * Math.PI) / 180, (pitch * Math.PI) / 180];
  return [1, 0, 0, 0, 0, 1, 0, 0, Math.sin(y) * Math.cos(p), Math.sin(p), Math.cos(y) * Math.cos(p), 0, 0, 0, -50, 1];
}
const face = (horizontal = 0, vertical = 0, luminance = 120): FaceReading => ({ faces: 1, luminance, direction: { horizontal, vertical } });

describe('face geometry', () => {
  it('reads yaw and pitch from the matrix', () => {
    const direction = headDirection(pose(30, -10));
    expect(direction.horizontal).toBeCloseTo(30);
    expect(direction.vertical).toBeCloseTo(-10);
  });

  it('agrees with a real reading of a person facing the camera from above its axis', () => {
    // Taken from the model's answer for the public-domain astronaut picture of scikit-image.
    const matrix = [0.998, -0.061, -0.011, 0, 0.062, 0.964, 0.257, 0, -0.005, -0.257, 0.966, 0, -5.013, 22.734, -70.047, 1];
    const direction = headDirection(matrix);
    expect(Math.abs(direction.horizontal)).toBeLessThan(2);
    expect(direction.vertical).toBeCloseTo(-14.9, 0);
  });

  it('takes an empty matrix as looking straight ahead', () => {
    expect(headDirection([])).toEqual({ horizontal: 0, vertical: 0 });
  });

  it('adds the eyes, so a turned head with eyes on the screen is not away', () => {
    const eyesLeft = { eyeLookOutLeft: 0.8, eyeLookInRight: 0.8 };
    const eyesRight = { eyeLookOutRight: 0.8, eyeLookInLeft: 0.8 };
    expect(eyeDirection(eyesLeft).horizontal).toBeGreaterThan(20);
    expect(eyeDirection({ eyeLookUpLeft: 1, eyeLookUpRight: 1 }).vertical).toBeGreaterThan(20);
    const straight = { horizontal: 0, vertical: 0 };
    expect(isAway(lookDirection(pose(30), {}), straight)).toBe(true);
    expect(isAway(lookDirection(pose(30), eyesRight), straight)).toBe(false);
    expect(isAway(lookDirection(pose(10), eyesLeft), straight)).toBe(true);
  });

  it('allows a wider look down, at the keyboard, than up', () => {
    const normal = { horizontal: 0, vertical: 0 };
    expect(isAway({ horizontal: 0, vertical: -30 }, normal)).toBe(false);
    expect(isAway({ horizontal: 0, vertical: -40 }, normal)).toBe(true);
    expect(isAway({ horizontal: 0, vertical: 30 }, normal)).toBe(true);
  });

  it('takes medians and brightness', () => {
    expect([median([]), median([3, 1, 2]), median([4, 1, 2, 3])]).toEqual([0, 2, 2.5]);
    expect(normalPosition([{ horizontal: 5, vertical: 1 }, { horizontal: 6, vertical: 2 }, { horizontal: 90, vertical: 3 }])).toEqual({ horizontal: 6, vertical: 2 });
    expect(meanLuminance([255, 255, 255, 255, 0, 0, 0, 255])).toBeCloseTo(127.5);
    expect(meanLuminance([])).toBe(0);
  });
});

describe('sustained', () => {
  it('counts from the start once something lasted long enough', () => {
    const sustained = new Sustained(2);
    expect([true, true, true, true, true, false, true].map((on) => sustained.update(on, 0.8))).toEqual([0, 0, expect.closeTo(2.4), 0.8, 0.8, 0, 0]);
  });
});

describe('face tracker', () => {
  const calibrate = (tracker: FaceTracker, horizontal: number) => {
    for (let i = 0; i < 20; i += 1) tracker.update(face(horizontal), 0.5);
  };
  const total = (tracker: FaceTracker, reading: FaceReading, times: number) => {
    const sum = { gaze: 0, missing: 0, several: 0, dark: 0, camera: 0 };
    for (let i = 0; i < times; i += 1) {
      const { measures } = tracker.update(reading, 0.5);
      sum.gaze += measures.gaze_away_seconds;
      sum.missing += measures.face_missing_seconds;
      sum.several += measures.multiple_faces_seconds;
      sum.dark += measures.low_light_seconds;
      sum.camera += measures.camera_seconds;
    }
    return sum;
  };

  it('learns a natural tilt first and compares with it', () => {
    const tracker = new FaceTracker();
    expect(tracker.update(face(25), 0.5).note).toBe('calibrating');
    calibrate(tracker, 25);
    expect(tracker.update(face(27), 0.5).note).toBe('in_view');
    expect(total(tracker, face(27), 20).gaze).toBe(0);
    expect(total(tracker, face(-10), 10).gaze).toBe(5);
    expect(tracker.update(face(-10), 0.5).note).toBe('away');
  });

  it('ignores a glance of two seconds or less', () => {
    const tracker = new FaceTracker();
    calibrate(tracker, 0);
    expect(total(tracker, face(50), 4).gaze).toBe(0);
  });

  it('can learn again', () => {
    const tracker = new FaceTracker();
    calibrate(tracker, 0);
    tracker.recalibrate();
    calibrate(tracker, 50);
    expect(total(tracker, face(50), 10).gaze).toBe(0);
  });

  it('separates missing, several and dark', () => {
    const tracker = new FaceTracker();
    expect(total(tracker, { faces: 0, luminance: 100, direction: null }, 4)).toMatchObject({ missing: 2, several: 0, gaze: 0, camera: 2 });
    expect(total(tracker, { faces: 2, luminance: 100, direction: null }, 4)).toMatchObject({ missing: 0, several: 2 });
    expect(total(tracker, face(0, 0, 20), 4)).toMatchObject({ dark: 2, missing: 0 });
    expect(tracker.update({ faces: 0, luminance: 100, direction: null }, 0.5).note).toBe('not_in_view');
    expect(tracker.update({ faces: 2, luminance: 100, direction: null }, 0.5).note).toBe('several');
    expect(tracker.update(face(0, 0, 20), 0.5).note).toBe('dark');
  });
});

describe('voice detector', () => {
  const RATE = 48_000;
  const spectrum = (inBand: number, outside: number) => Float32Array.from({ length: 1024 }, (_, index) => {
    const hertz = index * (RATE / 2 / 1024);
    return hertz >= 300 && hertz <= 3400 ? inBand : outside;
  });
  const seconds = (levels: number[], share = 0.9) => {
    const detector = new VoiceDetector();
    for (let i = 0; i < 20; i += 1) detector.update({ speechDb: -80, speechShare: 0.3 }, 0.1);
    return levels.filter((speechDb) => detector.update({ speechDb, speechShare: share }, 0.1)).length / 10;
  };

  it('measures loudness in the speech band', () => {
    const speech = soundLevel(spectrum(-40, -100), RATE);
    expect(speech.speechShare).toBeGreaterThan(0.95);
    expect(soundLevel(spectrum(-100, -40), RATE).speechShare).toBeLessThan(0.05);
    expect(soundLevel(new Float32Array(8).fill(-Infinity), RATE)).toEqual({ speechDb: -120, speechShare: 0 });
  });

  it('hears speech, with its syllables and short gaps', () => {
    const speech = Array.from({ length: 50 }, (_, i) => (i % 5 === 4 ? -75 : -45 - (i % 3) * 4));
    expect(seconds(speech)).toBeGreaterThan(3.5);
  });

  it('ignores a click, a steady fan and sound outside the speech band', () => {
    expect(seconds(Array.from({ length: 50 }, (_, i) => (i % 10 === 0 ? -40 : -80)))).toBe(0);
    expect(seconds(new Array(100).fill(-55))).toBeLessThanOrEqual(1.5);
    expect(seconds(Array.from({ length: 50 }, (_, i) => (i % 2 ? -40 : -50)), 0.1)).toBe(0);
  });
});

describe('typing rhythm', () => {
  function type(rhythm: TypingRhythm, presses: number, gap: number, dwell: number, from: number): number {
    let at = from;
    for (let i = 0; i < presses; i += 1) {
      at += gap + (i % 5) * 6;
      rhythm.press(at);
      rhythm.release(at + dwell + (i % 3) * 5);
    }
    return at;
  }

  it('stays near 0 for the same person and rises for another rhythm, capped at 10', () => {
    const rhythm = new TypingRhythm();
    let at = type(rhythm, 100, 180, 90, 0);
    expect(rhythm.learning).toBe(true);
    expect(rhythm.shift()).toBe(0);
    at = type(rhythm, 120, 180, 90, at);
    expect(rhythm.learning).toBe(false);
    expect(rhythm.shift()).toBeLessThan(0.5);
    at = type(rhythm, 60, 100, 40, at);
    expect(rhythm.shift()).toBeGreaterThan(3);
    type(rhythm, 60, 1_500, 900, at);
    expect(rhythm.shift()).toBe(10);
  });

  it('says nothing about a change until enough new presses are in', () => {
    const rhythm = new TypingRhythm();
    const at = type(rhythm, 160, 180, 90, 0);
    type(rhythm, 25, 1_500, 900, at);
    expect(rhythm.learning).toBe(false);
    expect(rhythm.shift()).toBe(0);
  });

  it('counts active typing but not pauses, and forgets releases lost in a pause', () => {
    const rhythm = new TypingRhythm();
    expect([0, 200, 400, 9_000, 9_100].map((at) => rhythm.press(at))).toEqual([0, 0.2, 0.2, 0, 0.1]);
    expect(() => { for (let i = 0; i < 9; i += 1) rhythm.release(9_200); }).not.toThrow();
  });

  it('uses the baseline spread as its unit', () => {
    expect(robustShift([120], [100, 100, 100])).toBeCloseTo(20 / 8);
    expect(robustShift([200], [80, 90, 100, 110, 120])).toBeCloseTo(100 / 14.826);
  });
});

describe('window aggregator', () => {
  const start = () => new WindowAggregator(0, (at) => new Date(at).toISOString());

  it('adds amounts, keeps the highest shift and starts afresh', () => {
    const windows = start();
    windows.add({ paste_count: 1, camera_seconds: 7.04 });
    windows.add({ paste_count: 2, camera_seconds: 7.04 });
    windows.noteRhythmShift(2);
    windows.noteRhythmShift(1);
    expect(windows.close(15_020)).toEqual([expect.objectContaining({
      started_at: '1970-01-01T00:00:00.000Z', duration_seconds: 15, paste_count: 3, camera_seconds: 14.1, typing_rhythm_shift: 2,
    })]);
    expect(windows.close(30_000)[0]).toMatchObject({ paste_count: 0, camera_seconds: 0, typing_rhythm_shift: 0 });
  });

  it('never goes over the limits of the contract', () => {
    const windows = start();
    windows.add({ camera_seconds: 99, voice_seconds: 15.4, paste_count: 500 });
    windows.noteRhythmShift(50);
    expect(windows.close(15_400)[0]).toMatchObject({ duration_seconds: 15, camera_seconds: 15, voice_seconds: 15, paste_count: 100, typing_rhythm_shift: 10 });
  });

  it('splits time away across windows and counts the loss once', () => {
    const windows = start();
    windows.leavePage(10_000);
    expect(windows.close(15_000)[0]).toMatchObject({ focus_loss_count: 1, focus_away_seconds: 5 });
    windows.returnToPage(18_000);
    expect(windows.close(30_000)[0]).toMatchObject({ focus_loss_count: 0, focus_away_seconds: 3 });
    expect(windows.close(45_000)[0]).toMatchObject({ focus_away_seconds: 0 });
  });

  it('ignores a return without a leave', () => {
    const windows = start();
    windows.returnToPage(5_000);
    windows.leavePage(10_000);
    windows.returnToPage(12_000);
    windows.returnToPage(14_000);
    expect(windows.close(15_000)[0]).toMatchObject({ focus_loss_count: 1, focus_away_seconds: 2 });
  });

  it('reports a long sleep in pieces of at most a minute, and not for ever', () => {
    const windows = start();
    windows.leavePage(5_000);
    const pieces = windows.close(155_000);
    expect(pieces.map(({ duration_seconds }) => duration_seconds)).toEqual([52, 52, 52]);
    expect(pieces.reduce((sum, { focus_away_seconds }) => sum + focus_away_seconds, 0)).toBeCloseTo(150, 0);
    expect(pieces.map(({ focus_loss_count }) => focus_loss_count)).toEqual([0, 0, 1]);
    expect(windows.close(10 * 3_600_000)).toHaveLength(10);
  });

  it('skips a window shorter than a second and keeps what it holds', () => {
    const windows = start();
    windows.add({ paste_count: 1 });
    expect(windows.close(900)).toEqual([]);
    expect(windows.close(2_000)[0]).toMatchObject({ paste_count: 1, duration_seconds: 2 });
  });
});
