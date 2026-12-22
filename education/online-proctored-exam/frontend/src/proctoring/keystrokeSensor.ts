// Author: Animesh Kumar Dubey
import type { Sensor, SensorContext } from './sensor';
import { TypingRhythm } from './typingRhythm';

/** Passes on only the moment of each press and release. It never looks at which key it was. */
export class KeystrokeSensor implements Sensor {
  private readonly rhythm = new TypingRhythm();
  private readonly listening = new AbortController();

  constructor(private readonly context: SensorContext, private readonly answers: HTMLElement) {}

  async start(): Promise<void> {
    const { signal } = this.listening;
    this.answers.addEventListener('keydown', (event) => this.pressed(event), { signal });
    this.answers.addEventListener('keyup', (event) => {
      if (isWriting(event)) this.rhythm.release(event.timeStamp);
    }, { signal });
    this.describe();
  }

  stop(): void {
    this.listening.abort();
  }

  private pressed(event: KeyboardEvent): void {
    if (event.repeat || !isWriting(event)) return;
    const { aggregator } = this.context;
    aggregator.add({ typing_seconds: this.rhythm.press(event.timeStamp) });
    aggregator.noteRhythmShift(this.rhythm.shift());
    this.describe();
  }

  private describe(): void {
    this.context.report('on', this.rhythm.learning
      ? 'Learning your usual typing rhythm. Only times, never keys.'
      : 'Comparing your typing rhythm with your own start. Only times, never keys.');
  }
}

const isWriting = (event: Event) => event.target instanceof HTMLTextAreaElement;
