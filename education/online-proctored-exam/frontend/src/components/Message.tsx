// Author: Animesh Kumar Dubey
import type { ReactNode } from 'react';

type Tone = 'info' | 'good' | 'warning' | 'error';

/** An error interrupts a screen reader, everything else waits its turn. Renders nothing when there is nothing to say. */
export function Message({ tone = 'info', children }: { tone?: Tone; children: ReactNode }) {
  if (!children) return null;
  return <p className={`message message-${tone}`} role={tone === 'error' ? 'alert' : 'status'}>{children}</p>;
}

export function LoadState({ loading, error, onRetry }: { loading: boolean; error: string; onRetry: () => void }) {
  if (error) {
    return (
      <div className="stack">
        <Message tone="error">{error}</Message>
        <button type="button" className="button" onClick={onRetry}>Try again</button>
      </div>
    );
  }
  return loading ? <p className="muted" role="status">Loading…</p> : null;
}
