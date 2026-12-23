// Author: Animesh Kumar Dubey
import { useCallback, useEffect, useState } from 'react';

export interface AsyncState<T> {
  data: T | undefined;
  error: string | undefined;
  loading: boolean;
  reload: () => void;
}

export const messageOf = (error: unknown): string =>
  error instanceof Error ? error.message : 'Something went wrong. Try again.';

/** Runs a loader on mount and whenever `reload` is called or a key changes; keeps the last good data on error. */
export function useAsync<T>(load: () => Promise<T>, keys: readonly unknown[] = []): AsyncState<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let current = true;
    load().then(
      (value) => { if (current) { setData(value); setError(undefined); } },
      (failure: unknown) => { if (current) setError(messageOf(failure)); },
    ).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
    // The loader is a new function on every render; the keys say when its answer can change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...keys]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return { data, error, loading, reload };
}
