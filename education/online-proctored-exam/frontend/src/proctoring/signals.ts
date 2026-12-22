// Author: Animesh Kumar Dubey
import type { OptionalSignal, Signal } from '../api/types';

export const OPTIONAL_SIGNALS: readonly OptionalSignal[] = ['camera', 'microphone', 'keystrokes'];

export const SIGNAL_NAMES: Record<Signal, string> = {
  browser: 'This page',
  camera: 'Camera',
  microphone: 'Microphone',
  keystrokes: 'Typing rhythm',
};
