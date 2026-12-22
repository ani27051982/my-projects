// Author: Animesh Kumar Dubey
import { useCallback, useEffect, useRef, useState } from 'react';
import { errorText, isStatus } from '../api/http';
import type { Attempt } from '../api/types';
import { backoffDelay, Pause } from '../lib/backoff';
import { ServerClock } from '../lib/clock';
import { useApi } from '../session';
import { AnswerSaver, type SaverState } from './answerSaver';
import { draftStore } from './browserStore';
import { useCountdown } from './countdown';

const START: SaverState = { phase: 'idle', savedAt: null, rejected: {} };

export const UNSAVED_TEXT =
  'Some answers are not saved yet, so nothing was submitted. They are kept on this device. Check your connection and try again.';
const REFUSED_TEXT = 'The server did not accept one of your answers. Close this, change the marked answer and try again.';

interface Options {
  initial: Attempt;
  /** `lostText` is true when time ran out before the last typed text could be saved. */
  onSubmitted: (attempt: Attempt, lostText: boolean) => void;
  /** Called right before the attempt is submitted, while the server still accepts measurements. */
  onBeforeSubmit: () => void;
}

/** Everything about one open attempt: answers, saving, the timer and submitting. */
export function useAttempt({ initial, onSubmitted, onBeforeSubmit }: Options) {
  const api = useApi();
  const [attempt, setAttempt] = useState(initial);
  const [answers, setAnswers] = useState(initial.answers);
  const [saving, setSaving] = useState(START);
  const [stage, setStage] = useState<'open' | 'submitting' | 'time_over'>('open');
  const [clock] = useState(() => new ServerClock(initial.server_time));
  const saver = useRef<AnswerSaver | null>(null);
  const callbacks = useRef({ onSubmitted, onBeforeSubmit });
  callbacks.current = { onSubmitted, onBeforeSubmit };
  const attemptId = initial.attempt_id;

  const receive = useCallback((next: Attempt) => {
    clock.sync(next.server_time);
    setAttempt(next);
    if (next.status === 'submitted') {
      const lostText = saver.current?.hasUnsaved ?? false;
      saver.current?.close();
      draftStore(next.attempt_id).write({});
      callbacks.current.onSubmitted(next, lostText);
      return;
    }
    setAnswers((shown) => {
      const merged = { ...shown };
      for (const [questionId, text] of Object.entries(next.answers)) {
        merged[questionId] = saver.current?.unsavedText(questionId) ?? text;
      }
      return merged;
    });
  }, [clock]);

  useEffect(() => {
    const drafts = draftStore(attemptId);
    const typed = drafts.read();
    const current = new AnswerSaver({
      attempt: initial,
      drafts,
      save: (questionId, answer, sequence) => api.saveAnswer(attemptId, questionId, answer, sequence),
      reload: () => api.getAttempt(attemptId),
      onState: setSaving,
      onAttempt: receive,
    });
    saver.current = current;
    setAnswers((shown) => ({ ...shown, ...typed }));
    current.sendNow();

    const refresh = () => void api.getAttempt(attemptId).then(receive).catch(() => undefined);
    const onOnline = () => { current.sendNow(); refresh(); };
    const onVisibility = () => (document.hidden ? current.sendNow() : refresh());
    const onLeave = (event: BeforeUnloadEvent) => {
      if (current.hasUnsaved) event.preventDefault();
    };
    window.addEventListener('online', onOnline);
    window.addEventListener('beforeunload', onLeave);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      current.sendNow();
      current.close();
      window.removeEventListener('online', onOnline);
      window.removeEventListener('beforeunload', onLeave);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [api, attemptId, initial, receive]);

  const answer = useCallback((questionId: string, text: string) => {
    setAnswers((shown) => ({ ...shown, [questionId]: text }));
    saver.current?.edit(questionId, text);
  }, []);

  const send = useCallback(async () => {
    try {
      receive(await api.submitAttempt(attemptId));
    } catch (error) {
      if (!isStatus(error, 409)) throw error;
      const now = await api.getAttempt(attemptId);
      receive(now);
      if (now.status !== 'submitted') throw error;
    }
  }, [api, attemptId, receive]);

  /** Submits after every typed answer is saved. Returns an error to show, or '' when it worked. */
  const submit = useCallback(async (): Promise<string> => {
    setStage('submitting');
    const allSaved = (await saver.current?.flush()) ?? false;
    try {
      if (!allSaved) {
        const unsent = saver.current?.hasUnsaved ?? true;
        setStage('open');
        return unsent ? UNSAVED_TEXT : REFUSED_TEXT;
      }
      callbacks.current.onBeforeSubmit();
      await send();
      return '';
    } catch (error) {
      setStage('open');
      return errorText(error);
    }
  }, [send]);

  const unmounted = useRef(new Pause());
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const pause = unmounted.current;
    return () => { alive.current = false; pause.cut(); };
  }, []);

  /** At zero nobody can press a button any more, so this keeps trying until the server confirms. */
  const finishAtZero = useCallback(async () => {
    setStage('time_over');
    callbacks.current.onBeforeSubmit();
    await saver.current?.flush();
    for (let failures = 1; alive.current; failures += 1) {
      try {
        await send();
        return;
      } catch {
        await unmounted.current.wait(backoffDelay(failures));
      }
    }
  }, [send]);

  const { seconds, announcement } = useCountdown({
    clock,
    expiresAt: attempt.expires_at,
    running: stage !== 'time_over' && attempt.status === 'in_progress',
    onLastSeconds: () => saver.current?.sendNow(),
    onZero: () => void finishAtZero(),
  });

  return { attempt, answers, answer, saving, stage, submit, seconds, announcement, clock };
}
