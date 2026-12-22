// Author: Animesh Kumar Dubey
import { useCallback, useEffect, useRef, useState } from 'react';
import { errorText } from '../api/http';

export interface Loaded<T> {
  data: T | undefined;
  error: string;
  loading: boolean;
  reload: () => Promise<void>;
}

/** Loads something when `key` changes and ignores answers that arrive after the view moved on. */
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> {
  const [state, setState] = useState<{ key: string; data?: T; error: string; loading: boolean }>(
    { key, error: '', loading: true });
  const latest = useRef(0);
  const loader = useRef(load);
  loader.current = load;

  const reload = useCallback(async () => {
    const turn = ++latest.current;
    setState((now) => (now.key === key ? { ...now, loading: true, error: '' } : { key, error: '', loading: true }));
    try {
      const data = await loader.current();
      if (turn === latest.current) setState({ key, data, error: '', loading: false });
    } catch (error) {
      if (turn === latest.current) setState((now) => ({ ...now, error: errorText(error), loading: false }));
    }
  }, [key]);

  useEffect(() => {
    void reload();
    return () => { latest.current += 1; };
  }, [reload]);

  return { data: state.key === key ? state.data : undefined, error: state.error, loading: state.loading, reload };
}
