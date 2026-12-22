// Author: Animesh Kumar Dubey
import type { WorkerReply, WorkerRequest } from './face.worker';
import type { FaceReading } from './faceMath';

/** Talks to the face worker: one frame in, one reading out. */
export class FaceReader {
  private readonly worker = new Worker(new URL('./face.worker.ts', import.meta.url), { type: 'module' });
  private answer: { resolve: (reply: WorkerReply) => void; reject: (error: Error) => void } | null = null;

  constructor() {
    this.worker.onmessage = ({ data }: MessageEvent<WorkerReply>) => {
      if (data.type === 'failed') this.answer?.reject(new Error('The face model failed.'));
      else this.answer?.resolve(data);
    };
    this.worker.onerror = () => this.answer?.reject(new Error('The face model could not be loaded.'));
  }

  async ready(): Promise<void> {
    await this.next();
  }

  async read(frame: ImageBitmap, atMs: number): Promise<FaceReading> {
    const reply = this.next();
    this.worker.postMessage({ frame, atMs } satisfies WorkerRequest, [frame]);
    const answer = await reply;
    if (answer.type !== 'reading') throw new Error('The face model gave no reading.');
    return answer.reading;
  }

  close(): void {
    this.worker.terminate();
    this.answer?.reject(new Error('The face model was closed.'));
  }

  private next(): Promise<WorkerReply> {
    return new Promise((resolve, reject) => { this.answer = { resolve, reject }; });
  }
}
