// Author: Animesh Kumar Dubey
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useAction } from '../lib/useAction';
import type { DraftErrors } from './examDraft';

/** A form that marks its mistakes after the first try to save, and then each one until it is fixed. */
export function useDraftForm<Draft>(start: Draft, check: (draft: Draft) => DraftErrors, save: (draft: Draft) => Promise<void>) {
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(start);
  const [tries, setTries] = useState(0);
  const { busy, error, run } = useAction();
  const errors = tries > 0 ? check(draft) : {};

  useEffect(() => {
    if (tries > 0) form.current?.querySelector<HTMLElement>('[aria-invalid]')?.focus();
  }, [tries]);

  function submit(event: FormEvent) {
    event.preventDefault();
    setTries((now) => now + 1);
    if (Object.keys(check(draft)).length === 0) void run(() => save(draft));
  }

  const change = (changes: Partial<Draft>) => setDraft((now) => ({ ...now, ...changes }));
  const problem = errors.questions ?? (Object.keys(errors).length > 0 && 'Some fields need your attention. They are marked above.');
  return { form, draft, setDraft, change, errors, problem, busy, error, submit };
}
