// Author: Animesh Kumar Dubey
import { mediaProblem, stopTracks, type Sensor, type SensorContext } from './sensor';
import { soundLevel, VoiceDetector } from './voiceDetector';

const SAMPLE_EVERY_MS = 100;
/** A slowed background timer must not turn one sample into a minute. */
const LONGEST_STEP_SECONDS = 1;

/** Reads loudness by frequency ten times a second. The sound itself is never recorded. */
export class MicrophoneSensor implements Sensor {
  private stopped = false;
  private stream?: MediaStream;
  private audio?: AudioContext;
  private timer?: ReturnType<typeof setInterval>;
  private readonly listening = new AbortController();

  constructor(private readonly context: SensorContext) {}

  async start(): Promise<void> {
    this.context.report('starting', 'Waiting for permission to use the microphone.');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        // Automatic gain would keep moving the quiet level that speech is compared with.
        audio: { autoGainControl: false, noiseSuppression: false, echoCancellation: true },
      });
      if (this.stopped) return stopTracks(stream);
      this.stream = stream;
      this.listen(stream);
    } catch (error) {
      if (!this.stopped) this.context.report('unavailable', mediaProblem(error, 'microphone'));
    }
  }

  stop(): void {
    this.stopped = true;
    this.listening.abort();
    clearInterval(this.timer);
    stopTracks(this.stream);
    void this.audio?.close();
    this.audio = undefined;
  }

  private listen(stream: MediaStream): void {
    const audio = new AudioContext();
    this.audio = audio;
    const analyser = audio.createAnalyser();
    analyser.fftSize = 2048;
    analyser.smoothingTimeConstant = 0;
    audio.createMediaStreamSource(stream).connect(analyser);
    this.resumeWithNextAction(audio);
    stream.getAudioTracks()[0]?.addEventListener('ended', () => {
      clearInterval(this.timer);
      this.context.report('unavailable', 'The microphone was switched off. Your exam goes on as normal.');
    }, { signal: this.listening.signal });

    const spectrum = new Float32Array(analyser.frequencyBinCount);
    const detector = new VoiceDetector();
    let last = performance.now();
    this.timer = setInterval(() => {
      const now = performance.now();
      const seconds = Math.min(LONGEST_STEP_SECONDS, (now - last) / 1000);
      last = now;
      if (audio.state !== 'running') return;
      analyser.getFloatFrequencyData(spectrum);
      const voice = detector.update(soundLevel(spectrum, audio.sampleRate), seconds);
      this.context.aggregator.add({ microphone_seconds: seconds, voice_seconds: voice ? seconds : 0 });
      this.context.report('on', voice ? 'A voice can be heard.' : 'No voice heard.');
    }, SAMPLE_EVERY_MS);
  }

  /** After a refresh, browsers keep audio paused until the person clicks or types. */
  private resumeWithNextAction(audio: AudioContext): void {
    if (audio.state === 'running') return;
    this.context.report('starting', 'The microphone starts with your next click or key press.');
    const resume = () => void audio.resume();
    for (const type of ['pointerdown', 'keydown']) {
      document.addEventListener(type, resume, { signal: this.listening.signal });
    }
    resume();
  }
}
