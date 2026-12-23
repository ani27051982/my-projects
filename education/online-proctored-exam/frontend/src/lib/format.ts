// Author: Animesh Kumar Dubey

/** 5405 becomes "1:30:05", 65 becomes "1:05". */
export function clockText(totalSeconds: number): string {
  const seconds = Math.max(0, Math.ceil(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const pad = (value: number) => String(value).padStart(2, '0');
  return hours ? `${hours}:${pad(minutes)}:${pad(seconds % 60)}` : `${minutes}:${pad(seconds % 60)}`;
}

export const timeText = (date: Date): string =>
  date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

export const dateTimeText = (iso: string): string =>
  new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

export const fromLocalInput = (text: string): string | null => (text ? new Date(text).toISOString() : null);

/** "Can be started from ... to ...", or nothing when it can be started at any time. */
export function windowText(opens: string | null, closes: string | null): string {
  if (opens && closes) return `Can be started from ${dateTimeText(opens)} to ${dateTimeText(closes)}`;
  if (opens) return `Can be started from ${dateTimeText(opens)}`;
  return closes ? `Can be started until ${dateTimeText(closes)}` : '';
}

export const plural = (count: number, one: string, many = `${one}s`): string => `${count} ${count === 1 ? one : many}`;

export const roundTo = (value: number, digits: number): number => {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
};
