// Author: Animesh Kumar Dubey
import type { ProctorSession, ProctorWindow, Signal } from '../api/types';
import { BrowserSensor } from './browserSensor';
import { CameraSensor } from './cameraSensor';
import { KeystrokeSensor } from './keystrokeSensor';
import { MicrophoneSensor } from './microphoneSensor';
import type { Sensor, SensorContext, SensorStatus } from './sensor';
import { WindowAggregator } from './windowAggregator';
import { WindowSender } from './windowSender';

export const WINDOW_SECONDS = 15;
/** Someone who leaves the permission question open still gets the page signal after this. */
const PERMISSION_WAIT_MS = 30_000;

export type Readings = Partial<Record<Signal, { status: SensorStatus; note: string }>>;

interface Options {
  session: ProctorSession;
  /** The element that holds the answer fields. Typing and pasting are noticed only inside it. */
  answers: HTMLElement;
  toIso: (monotonicMs: number) => string;
  send: (window: ProctorWindow) => Promise<unknown>;
  onReadings: (readings: Readings) => void;
}

/** Runs the sensors the server lists as active, and nothing else, and sends one window every 15 seconds. */
export class ProctorMonitor {
  private readonly aggregator: WindowAggregator;
  private readonly sender: WindowSender;
  private readonly sensors = new Map<Signal, Sensor>();
  private readings: Readings = {};
  private timer?: ReturnType<typeof setInterval>;

  constructor(private readonly options: Options) {
    this.aggregator = new WindowAggregator(performance.now(), options.toIso);
    this.sender = new WindowSender(options.session.windows_received + 1, options.send);
  }

  async start(): Promise<void> {
    this.timer = setInterval(() => this.closeWindow(), WINDOW_SECONDS * 1000);
    const active = new Set(this.options.session.active_signals);
    const media = (['camera', 'microphone', 'keystrokes'] as const).filter((signal) => active.has(signal));
    for (const signal of media) this.sensors.set(signal, this.create(signal));
    if (active.has('browser')) this.sensors.set('browser', this.create('browser'));
    // A permission question takes the focus away from the page. That must not count as leaving it.
    const started = Promise.all(media.map((signal) => this.sensors.get(signal)?.start()));
    await Promise.race([started, new Promise((resolve) => { setTimeout(resolve, PERMISSION_WAIT_MS); })]);
    await this.sensors.get('browser')?.start();
  }

  /** Ends the current window early, so nothing measured is lost when the attempt is submitted. */
  closeWindow(): void {
    for (const measured of this.aggregator.close(performance.now())) this.sender.add(measured);
  }

  /** Switches off everything that is not in `signals`, at once. */
  limitTo(signals: readonly Signal[]): void {
    for (const [signal, sensor] of this.sensors) {
      if (signals.includes(signal)) continue;
      sensor.stop();
      this.sensors.delete(signal);
      const { [signal]: _stopped, ...others } = this.readings;
      this.readings = others;
    }
    this.options.onReadings(this.readings);
  }

  recalibrateCamera(): void {
    const camera = this.sensors.get('camera');
    if (camera instanceof CameraSensor) camera.recalibrate();
  }

  stop(): void {
    clearInterval(this.timer);
    this.closeWindow();
    this.limitTo([]);
    this.sender.finish();
  }

  private create(signal: Signal): Sensor {
    const context: SensorContext = {
      aggregator: this.aggregator,
      report: (status, note) => this.receive(signal, status, note),
    };
    switch (signal) {
      case 'camera': return new CameraSensor(context);
      case 'microphone': return new MicrophoneSensor(context);
      case 'keystrokes': return new KeystrokeSensor(context, this.options.answers);
      case 'browser': return new BrowserSensor(context, this.options.answers);
    }
  }

  private receive(signal: Signal, status: SensorStatus, note: string): void {
    if (!this.sensors.has(signal)) return;
    const now = this.readings[signal];
    if (now?.status === status && now.note === note) return;
    this.readings = { ...this.readings, [signal]: { status, note } };
    this.options.onReadings(this.readings);
  }
}
