// Author: Animesh Kumar Dubey
import type { WindowAggregator } from './windowAggregator';
import { FaceReader } from './faceReader';
import { FaceTracker, type FaceNote } from './faceTracker';
import { mediaProblem, stopTracks, type Sensor, type SensorContext, type SensorReport } from './sensor';

const FRAME_EVERY_MS = 500;
const FRAME_WIDTH = 480;
const LONGEST_STEP_SECONDS = 2;
/** On a slow computer the model may use at most about a quarter of one processor core. */
const REST_PER_WORK = 3;

export const CAMERA: MediaStreamConstraints = { video: { width: 640, height: 480, facingMode: 'user' } };

const NOTES: Record<FaceNote, string> = {
  calibrating: 'Learning your normal position. Look at your screen as usual.',
  in_view: 'One face in view.',
  not_in_view: 'No face in view.',
  several: 'More than one face in view.',
  away: 'Looking away from the screen.',
  dark: 'The picture is dark, so these readings count for less.',
};

/** Looks at about two frames a second on this device. Pictures go to the local model only. */
export class CameraSensor implements Sensor {
  private stopped = false;
  private stream?: MediaStream;
  private reader?: FaceReader;
  private readonly video = document.createElement('video');
  private readonly tracker = new FaceTracker();
  private readonly aggregator: WindowAggregator;
  private readonly report: SensorReport;

  constructor(context: SensorContext) {
    this.aggregator = context.aggregator;
    this.report = context.report;
  }

  async start(): Promise<void> {
    this.report('starting', 'Waiting for permission to use the camera.');
    try {
      const stream = await navigator.mediaDevices.getUserMedia(CAMERA);
      if (this.stopped) return stopTracks(stream);
      this.stream = stream;
      stream.getVideoTracks()[0]?.addEventListener('ended', () => {
        this.fail('The camera was switched off. Your exam goes on as normal.');
      });
      this.report('starting', 'Loading the face model on this device.');
      this.video.muted = true;
      this.video.playsInline = true;
      this.video.srcObject = stream;
      await this.video.play();
      if (this.stopped) return; // Nobody would close a face model that is started now.
      this.reader = new FaceReader();
      await this.reader.ready();
    } catch (error) {
      this.fail(mediaProblem(error, 'camera'));
      return;
    }
    void this.watch(this.reader);
  }

  stop(): void {
    this.stopped = true;
    stopTracks(this.stream);
    this.reader?.close();
    this.video.srcObject = null;
  }

  recalibrate(): void {
    this.tracker.recalibrate();
  }

  private async watch(reader: FaceReader): Promise<void> {
    let last = performance.now();
    while (!this.stopped) {
      const begun = performance.now();
      try {
        const frame = await createImageBitmap(this.video, { resizeWidth: FRAME_WIDTH });
        const reading = await reader.read(frame, begun);
        if (this.stopped) return;
        const { measures, note } = this.tracker.update(reading, Math.min(LONGEST_STEP_SECONDS, (begun - last) / 1000));
        this.aggregator.add(measures);
        this.report('on', NOTES[note]);
      } catch {
        this.fail('The camera check stopped working. Your exam goes on as normal.');
        return;
      }
      last = begun;
      const worked = performance.now() - begun;
      await new Promise((resolve) => { setTimeout(resolve, Math.max(FRAME_EVERY_MS - worked, worked * REST_PER_WORK)); });
    }
  }

  private fail(note: string): void {
    if (this.stopped) return;
    this.stop();
    this.report('unavailable', note);
  }
}
