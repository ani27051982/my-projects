// Author: Animesh Kumar Dubey
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { isTemporary } from '../api/http';
import type { ConsentChoices, ProctorSession, Signal } from '../api/types';
import { backoffDelay, Pause } from '../lib/backoff';
import type { ServerClock } from '../lib/clock';
import { useApi } from '../session';
import { ProctorMonitor, type Readings } from './monitor';

/** Remembers a withdrawal the server may not have heard of, so a refresh never switches a camera back on. */
const withdrawnKey = (attemptId: string) => `northstar.withdrawn.${attemptId}`;
const onlyBrowser = (signals: readonly Signal[]) => signals.filter((signal) => signal === 'browser');

export interface Proctoring {
  /** undefined while loading, null when the student has not chosen yet. */
  session: ProctorSession | null | undefined;
  readings: Readings;
  /** The student stopped everything here, and the server may not know yet. */
  withdrawing: boolean;
  choose: (noticeVersion: string, choices: ConsentChoices) => Promise<void>;
  withdraw: () => Promise<void>;
  recalibrate: () => void;
  closeWindow: () => void;
}

interface Options {
  attemptId: string;
  /** False for exams without proctoring, and as soon as the attempt is over. */
  enabled: boolean;
  clock: ServerClock;
  answers: RefObject<HTMLElement | null>;
}

export function useProctoring({ attemptId, enabled, clock, answers }: Options): Proctoring {
  const api = useApi();
  const [session, setSession] = useState<ProctorSession | null>();
  const [readings, setReadings] = useState<Readings>({});
  const [withdrawing, setWithdrawing] = useState(false);
  const monitor = useRef<ProctorMonitor | null>(null);
  const life = useRef<{ over: boolean; pause: Pause }>({ over: true, pause: new Pause() });

  /** An accommodation can switch a signal off during the exam. Nothing is ever switched on this way. */
  const keepOnly = useCallback((allowed: readonly Signal[]) => {
    monitor.current?.limitTo(allowed);
    setSession((now) => now && { ...now, active_signals: now.active_signals.filter((signal) => allowed.includes(signal)) });
  }, []);

  const begin = useCallback((next: ProctorSession) => {
    setSession(next);
    if (!answers.current) return;
    monitor.current = new ProctorMonitor({
      session: next,
      answers: answers.current,
      toIso: (at) => clock.toIso(at),
      send: async (measured) => {
        const taken = await api.sendWindow(attemptId, measured);
        if (taken) keepOnly(taken.active_signals);
      },
      onReadings: setReadings,
    });
    void monitor.current.start();
  }, [answers, api, attemptId, clock, keepOnly]);

  /** Sensors stop first. Telling the server can take as long as it needs. */
  const withdraw = useCallback(async () => {
    const mine = life.current;
    sessionStorage.setItem(withdrawnKey(attemptId), 'yes');
    monitor.current?.limitTo(['browser']);
    setWithdrawing(true);
    await retry(mine, () => api.withdrawConsent(attemptId));
    const next = await retry(mine, () => api.getProctorSession(attemptId));
    if (mine.over || !next) return;
    monitor.current?.limitTo(onlyBrowser(next.active_signals));
    setSession(next);
    setWithdrawing(false);
  }, [api, attemptId]);

  useEffect(() => {
    if (!enabled) return;
    const mine = { over: false, pause: new Pause() };
    life.current = mine;
    void retry(mine, () => api.getProctorSession(attemptId)).then((found) => {
      if (mine.over || found === undefined) return;
      if (!found) return setSession(null);
      const unheard = !found.withdrawn && sessionStorage.getItem(withdrawnKey(attemptId)) !== null;
      begin(unheard ? { ...found, active_signals: onlyBrowser(found.active_signals) } : found);
      if (unheard) void withdraw();
    });
    return () => {
      mine.over = true;
      mine.pause.cut();
      monitor.current?.stop();
      monitor.current = null;
    };
  }, [api, attemptId, begin, enabled, withdraw]);

  const choose = useCallback(async (noticeVersion: string, choices: ConsentChoices) => {
    const mine = life.current;
    const chosen = await api.giveConsent(attemptId, noticeVersion, choices);
    if (!mine.over) begin(chosen);
  }, [api, attemptId, begin]);

  return {
    session,
    readings,
    withdrawing,
    choose,
    withdraw,
    recalibrate: () => monitor.current?.recalibrateCamera(),
    closeWindow: () => monitor.current?.closeWindow(),
  };
}

/** Repeats until it works, the server refuses for good, or the attempt ends. Undefined in the last two cases. */
async function retry<T>(life: { over: boolean; pause: Pause }, request: () => Promise<T>): Promise<T | undefined> {
  for (let failures = 1; !life.over; failures += 1) {
    try {
      return await request();
    } catch (error) {
      if (!isTemporary(error)) return undefined;
      await life.pause.wait(backoffDelay(failures));
    }
  }
  return undefined;
}
