// Author: Animesh Kumar Dubey
import { useEffect, useState } from 'react';
import type { ExamSummary } from '../api/types';
import { ServerClock } from '../lib/clock';

const LONGEST_TIMER_MS = 60 * 60 * 1000;

/** Whether an exam can be started now by the server's time. It changes by itself while the page stays open. */
export function useStartWindow({ opens_at, closes_at, server_time }: ExamSummary): 'early' | 'open' | 'late' {
  const [clock] = useState(() => new ServerClock(server_time));
  const [now, setNow] = useState(() => clock.now());
  const opens = opens_at === null ? -Infinity : Date.parse(opens_at);
  const closes = closes_at === null ? Infinity : Date.parse(closes_at);
  const next = now < opens ? opens : closes + 1;

  useEffect(() => {
    if (now >= next || next === Infinity) return;
    const timer = setTimeout(() => setNow(clock.now()), Math.min(LONGEST_TIMER_MS, Math.ceil(next - clock.now())));
    return () => clearTimeout(timer);
  }, [clock, now, next]);

  if (now < opens) return 'early';
  return now > closes ? 'late' : 'open';
}
