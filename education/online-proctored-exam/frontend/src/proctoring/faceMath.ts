// Author: Animesh Kumar Dubey
// Pure geometry on the numbers the face model returns. No pictures here.

export interface Direction {
  /** Degrees. Positive is the person's own left. */
  horizontal: number;
  /** Degrees. Positive is up. */
  vertical: number;
}

/** What the face worker sends back for one frame. */
export interface FaceReading {
  faces: number;
  /** Mean brightness, 0 (black) to 255 (white). */
  luminance: number;
  /** Where head and eyes point together. Null unless exactly one face is in view. */
  direction: Direction | null;
}

/** Eyes turn by roughly this much when a blendshape goes from 0 to 1. */
const EYE_RANGE_HORIZONTAL = 35;
const EYE_RANGE_VERTICAL = 25;
const degrees = (radians: number) => (radians * 180) / Math.PI;
const mean = (a = 0, b = 0) => (a + b) / 2;

/** The model gives a 4x4 matrix, column by column. Its third column is where the face points. */
export function headDirection(matrix: ArrayLike<number>): Direction {
  const [x, y, z] = [matrix[8] ?? 0, matrix[9] ?? 0, matrix[10] ?? 1];
  return { horizontal: degrees(Math.atan2(x, z)), vertical: degrees(Math.atan2(y, Math.hypot(x, z))) };
}

/** Blendshape names use the person's own left and right. */
export function eyeDirection(shapes: Readonly<Record<string, number>>): Direction {
  const left = mean(shapes.eyeLookOutLeft, shapes.eyeLookInRight);
  const right = mean(shapes.eyeLookOutRight, shapes.eyeLookInLeft);
  const up = mean(shapes.eyeLookUpLeft, shapes.eyeLookUpRight);
  const down = mean(shapes.eyeLookDownLeft, shapes.eyeLookDownRight);
  return { horizontal: (left - right) * EYE_RANGE_HORIZONTAL, vertical: (up - down) * EYE_RANGE_VERTICAL };
}

/** Head and eyes add up, so turning the head while still reading the screen is not looking away. */
export const lookDirection = (matrix: ArrayLike<number>, shapes: Readonly<Record<string, number>>): Direction => {
  const head = headDirection(matrix);
  const eyes = eyeDirection(shapes);
  return { horizontal: head.horizontal + eyes.horizontal, vertical: head.vertical + eyes.vertical };
};

export function median(values: readonly number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  const upper = sorted[middle] as number;
  return sorted.length % 2 ? upper : (upper + (sorted[middle - 1] as number)) / 2;
}

/** The student's normal position: the middle of the first readings, so one glance aside doesn't matter. */
export const normalPosition = (readings: readonly Direction[]): Direction => ({
  horizontal: median(readings.map(({ horizontal }) => horizontal)),
  vertical: median(readings.map(({ vertical }) => vertical)),
});

const LIMIT_HORIZONTAL = 28;
const LIMIT_UP = 25;
/** Wider, because many people look down at the keyboard while they type. */
const LIMIT_DOWN = 38;

export function isAway(now: Direction, normal: Direction): boolean {
  const horizontal = now.horizontal - normal.horizontal;
  const vertical = now.vertical - normal.vertical;
  return Math.abs(horizontal) > LIMIT_HORIZONTAL || vertical > LIMIT_UP || vertical < -LIMIT_DOWN;
}

/** Mean brightness of RGBA pixels (Rec. 601 weights). */
export function meanLuminance(pixels: ArrayLike<number>): number {
  let sum = 0;
  for (let i = 0; i + 3 < pixels.length; i += 4) {
    sum += 0.299 * (pixels[i] as number) + 0.587 * (pixels[i + 1] as number) + 0.114 * (pixels[i + 2] as number);
  }
  return pixels.length >= 4 ? sum / Math.floor(pixels.length / 4) : 0;
}
