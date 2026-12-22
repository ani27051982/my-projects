// Author: Animesh Kumar Dubey
import type { WindowAggregator } from './windowAggregator';

export type SensorStatus = 'starting' | 'on' | 'unavailable';

/** What a sensor tells the panel: its state and one short sentence in plain words. */
export type SensorReport = (status: SensorStatus, note: string) => void;

export interface Sensor {
  start(): Promise<void>;
  stop(): void;
}

export interface SensorContext {
  aggregator: WindowAggregator;
  report: SensorReport;
}

/** A sentence for the student. Nothing here blocks the exam or counts against them. */
export function mediaProblem(error: unknown, device: 'camera' | 'microphone'): string {
  const name = error instanceof Error || error instanceof DOMException ? error.name : '';
  if (name === 'NotAllowedError') return `The browser has no permission to use the ${device}. Your exam goes on as normal.`;
  if (name === 'NotFoundError') return `No ${device} was found. Your exam goes on as normal.`;
  return `The ${device} could not be started. Your exam goes on as normal.`;
}

export function stopTracks(stream: MediaStream | null | undefined): void {
  for (const track of stream?.getTracks() ?? []) track.stop();
}
