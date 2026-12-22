// Author: Animesh Kumar Dubey
import { useEffect, useRef, useState } from 'react';
import type { ServerClock } from '../lib/clock';
import { plural } from '../lib/format';

const ANNOUNCE_AT_MINUTES = [10, 5, 1];
const LAST_SAVE_SECONDS = 3;

/** The minute mark passed between two readings, if any. Starting below a mark does not count as passing it. */
export function markPassed(before: number, now: number): number | null {
  return ANNOUNCE_AT_MINUTES.find((minutes) => before > minutes * 60 && now <= minutes * 60) ?? null;
}

interface Options {
  clock: ServerClock;
  expiresAt: string;
  running: boolean;
  /** A little before the end, so text typed in the last seconds arrives in time. */
  onLastSeconds: () => void;
  onZero: () => void;
}

export function useCountdown(options: Options) {
  const latest = useRef(options);
  latest.current = options;
  const { clock, expiresAt, running } = options;
  const secondsLeft = () => (Date.parse(expiresAt) - clock.now()) / 1000;
  const [seconds, setSeconds] = useState(secondsLeft);
  const [announcement, setAnnouncement] = useState('');

  useEffect(() => {
    if (!running) return;
    let before = secondsLeft();
    let lastSaveAsked = false;
    const tick = () => {
      const now = secondsLeft();
      const mark = markPassed(before, now);
      if (mark) setAnnouncement(`${plural(mark, 'minute')} left.`);
      if (now <= LAST_SAVE_SECONDS && !lastSaveAsked) {
        lastSaveAsked = true;
        latest.current.onLastSeconds();
      }
      if (now <= 0) {
        clearInterval(timer);
        latest.current.onZero();
      }
      before = now;
      setSeconds(now);
    };
    const timer = setInterval(tick, 500);
    return () => clearInterval(timer);
    // `secondsLeft` only reads the clock and the end time, both listed here.
  }, [clock, expiresAt, running]);

  return { seconds: Math.max(0, seconds), announcement };
}
