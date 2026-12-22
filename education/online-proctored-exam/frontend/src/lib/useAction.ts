// Author: Animesh Kumar Dubey
import { useCallback, useState } from 'react';
import { errorText } from '../api/http';

/** Runs one server action at a time and keeps its error next to the button that caused it. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, setError };
}
