// Author: Animesh Kumar Dubey
import { plural } from '../lib/format';
import type { Sensor, SensorContext } from './sensor';

/** Leaving the page, leaving full screen, pasting into an answer and losing the connection. */
export class BrowserSensor implements Sensor {
  private away = false;
  private timesAway = 0;
  private fullscreen = false;
  private readonly listening = new AbortController();

  constructor(private readonly context: SensorContext, private readonly answers: HTMLElement) {}

  async start(): Promise<void> {
    const { signal } = this.listening;
    this.fullscreen = Boolean(document.fullscreenElement);
    // Switching tabs fires both `blur` and `visibilitychange`. Both only re-check one state, so it counts once.
    for (const type of ['blur', 'focus'] as const) window.addEventListener(type, () => this.check(), { signal });
    document.addEventListener('visibilitychange', () => this.check(), { signal });
    document.addEventListener('fullscreenchange', () => this.checkFullscreen(), { signal });
    window.addEventListener('offline', () => this.context.aggregator.add({ network_drop_count: 1 }), { signal });
    this.answers.addEventListener('paste', () => this.context.aggregator.add({ paste_count: 1 }), { signal });
    this.check();
    this.describe();
  }

  stop(): void {
    this.listening.abort();
    if (this.away) this.context.aggregator.returnToPage(performance.now());
    this.away = false;
  }

  private check(): void {
    const away = document.hidden || !document.hasFocus();
    if (away === this.away) return;
    this.away = away;
    if (away) {
      this.timesAway += 1;
      this.context.aggregator.leavePage(performance.now());
    } else {
      this.context.aggregator.returnToPage(performance.now());
    }
    this.describe();
  }

  private checkFullscreen(): void {
    const fullscreen = Boolean(document.fullscreenElement);
    if (this.fullscreen && !fullscreen) this.context.aggregator.add({ fullscreen_exit_count: 1 });
    this.fullscreen = fullscreen;
  }

  private describe(): void {
    this.context.report('on', this.timesAway === 0
      ? 'You have not left this page.'
      : `You left this page ${plural(this.timesAway, 'time')}.`);
  }
}
