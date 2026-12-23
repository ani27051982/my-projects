// Author: Animesh Kumar Dubey
import type { ReactNode } from 'react';

export function Message({ tone = 'info', children }: { tone?: 'info' | 'error' | 'ok' | 'warn'; children: ReactNode }) {
  return <p className={`message ${tone}`} role={tone === 'error' ? 'alert' : 'status'}>{children}</p>;
}
