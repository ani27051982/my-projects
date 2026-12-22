// Author: Animesh Kumar Dubey
import { useEffect, useState } from 'react';

const readHash = () => window.location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);

/** Goes to a view such as `['room', examId]`. The browser's Back button and a refresh both keep working. */
export function goTo(...parts: string[]): void {
  window.location.hash = `/${parts.map(encodeURIComponent).join('/')}`;
}

export function useHashRoute(): string[] {
  const [route, setRoute] = useState(readHash);
  useEffect(() => {
    const update = () => { setRoute(readHash()); window.scrollTo?.(0, 0); };
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  return route;
}
