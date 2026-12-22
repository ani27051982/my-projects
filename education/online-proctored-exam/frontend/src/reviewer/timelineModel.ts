// Author: Animesh Kumar Dubey
import type { ProctorWindow } from '../api/types';
import { clockText, plural, roundTo } from '../lib/format';

const MOST_COLUMNS = 48;
export const LEVELS = 4;

type CoveredBy = 'duration_seconds' | 'camera_seconds' | 'microphone_seconds';
type SecondsField = 'focus_away_seconds' | 'face_missing_seconds' | 'multiple_faces_seconds' | 'gaze_away_seconds'
  | 'low_light_seconds' | 'voice_seconds';

interface Lane {
  name: string;
  /** Null when there is nothing to read from, because the signal was off or nobody typed. */
  read: (windows: readonly ProctorWindow[]) => { strength: number; text: string } | null;
}

const total = (windows: readonly ProctorWindow[], field: keyof Omit<ProctorWindow, 'started_at'>) =>
  windows.reduce((sum, item) => sum + item[field], 0);

const share = (name: string, field: SecondsField, coveredBy: CoveredBy): Lane => ({
  name,
  read: (windows) => {
    const covered = total(windows, coveredBy);
    const seconds = total(windows, field);
    return covered > 0 ? { strength: seconds / covered, text: `${roundTo(seconds, 1)} s` } : null;
  },
});

const FULL_STRENGTH_PASTES = 4;
/** A shift up to 1 is ordinary variation, so the picture leaves it dark. The table shows every value. */
const ORDINARY_SHIFT = 1;
const FULL_STRENGTH_SHIFT = 5;

export const LANES: readonly Lane[] = [
  share('Away from the page', 'focus_away_seconds', 'duration_seconds'),
  share('No face in view', 'face_missing_seconds', 'camera_seconds'),
  share('Several faces', 'multiple_faces_seconds', 'camera_seconds'),
  share('Looking away', 'gaze_away_seconds', 'camera_seconds'),
  share('Poor light', 'low_light_seconds', 'camera_seconds'),
  share('Voice heard', 'voice_seconds', 'microphone_seconds'),
  {
    name: 'Pasting',
    read: (windows) => {
      const count = total(windows, 'paste_count');
      return { strength: count / FULL_STRENGTH_PASTES, text: plural(count, 'time') };
    },
  },
  {
    name: 'Typing rhythm change',
    read: (windows) => {
      if (total(windows, 'typing_seconds') === 0) return null;
      const shift = Math.max(...windows.map((item) => item.typing_rhythm_shift));
      return { strength: (shift - ORDINARY_SHIFT) / (FULL_STRENGTH_SHIFT - ORDINARY_SHIFT), text: String(roundTo(shift, 1)) };
    },
  },
];

export const NO_READING = 'No reading';

export interface Column {
  /** Time into the attempt's measurements, for example "3:15 to 3:30". */
  when: string;
  cells: { level: number | null; text: string }[];
}

/** 0 is nothing, 1 to 4 grow with the share of time. Null means no reading. */
export const levelOf = (strength: number): number =>
  (strength <= 0 ? 0 : Math.min(LEVELS, Math.max(1, Math.ceil(strength * LEVELS))));

/** Long exams are drawn with several windows to a column, so the chart always fits. The table keeps every window. */
export function toColumns(windows: readonly ProctorWindow[], most = MOST_COLUMNS): Column[] {
  const first = windows[0];
  if (!first) return [];
  const origin = Date.parse(first.started_at);
  const perColumn = Math.ceil(windows.length / most);
  const columns: Column[] = [];
  for (let at = 0; at < windows.length; at += perColumn) {
    const group = windows.slice(at, at + perColumn);
    columns.push({
      when: span(group, origin),
      cells: LANES.map((lane) => {
        const reading = lane.read(group);
        return reading ? { level: levelOf(reading.strength), text: reading.text } : { level: null, text: NO_READING };
      }),
    });
  }
  return columns;
}

export function span(group: readonly ProctorWindow[], origin: number): string {
  const first = group[0] as ProctorWindow;
  const last = group.at(-1) as ProctorWindow;
  const seconds = (iso: string) => Math.round((Date.parse(iso) - origin) / 1000);
  return `${clockText(seconds(first.started_at))} to ${clockText(seconds(last.started_at) + last.duration_seconds)}`;
}
