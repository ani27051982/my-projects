// Author: Animesh Kumar Dubey

const FIRST_DELAY_MS = 1_000;
const LONGEST_DELAY_MS = 30_000;

/** 1 s, 2 s, 4 s ... up to 30 s, spread by up to a quarter so clients don't all return at once. */
export function backoffDelay(failures: number, random = Math.random): number {
  const delay = Math.min(LONGEST_DELAY_MS, FIRST_DELAY_MS * 2 ** (Math.max(1, failures) - 1));
  return Math.round(delay * (0.75 + random() / 4));
}

/** A wait that can be cut short, for example when the connection returns. */
export class Pause {
  private finish: () => void = () => undefined;

  wait(ms: number): Promise<void> {
    return new Promise((resolve) => {
      const timer = setTimeout(resolve, ms);
      this.finish = () => { clearTimeout(timer); resolve(); };
    });
  }

  cut(): void {
    this.finish();
  }
}
