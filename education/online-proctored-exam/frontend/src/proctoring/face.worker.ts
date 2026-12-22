// Author: Animesh Kumar Dubey
// Runs the face model away from the page, so typing never waits for it. Only numbers go back.
import { FaceLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import { lookDirection, meanLuminance, type FaceReading } from './faceMath';

export interface WorkerRequest {
  frame: ImageBitmap;
  atMs: number;
}

export type WorkerReply = { type: 'ready' } | { type: 'reading'; reading: FaceReading } | { type: 'failed' };

const SAMPLE_WIDTH = 32;
const SAMPLE_HEIGHT = 24;

const reply = (message: WorkerReply) => self.postMessage(message);

async function loadModel(): Promise<FaceLandmarker> {
  const files = await FilesetResolver.forVisionTasks('/mediapipe', true);
  return FaceLandmarker.createFromOptions(files, {
    baseOptions: { modelAssetPath: '/mediapipe/face_landmarker.task', delegate: 'CPU' },
    runningMode: 'VIDEO',
    numFaces: 2,
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: true,
  });
}

function brightness(frame: ImageBitmap): number {
  const canvas = new OffscreenCanvas(SAMPLE_WIDTH, SAMPLE_HEIGHT).getContext('2d', { willReadFrequently: true });
  if (!canvas) return 255;
  canvas.drawImage(frame, 0, 0, SAMPLE_WIDTH, SAMPLE_HEIGHT);
  return meanLuminance(canvas.getImageData(0, 0, SAMPLE_WIDTH, SAMPLE_HEIGHT).data);
}

export function readFace(model: FaceLandmarker, { frame, atMs }: WorkerRequest): FaceReading {
  const result = model.detectForVideo(frame, atMs);
  const matrix = result.facialTransformationMatrixes[0]?.data;
  const shapes = result.faceBlendshapes[0]?.categories;
  const faces = result.faceLandmarks.length;
  return {
    faces,
    luminance: brightness(frame),
    direction: faces === 1 && matrix && shapes
      ? lookDirection(matrix, Object.fromEntries(shapes.map(({ categoryName, score }) => [categoryName, score])))
      : null,
  };
}

const model = loadModel();
model.then(() => reply({ type: 'ready' }), () => reply({ type: 'failed' }));

self.onmessage = async ({ data }: MessageEvent<WorkerRequest>) => {
  try {
    reply({ type: 'reading', reading: readFace(await model, data) });
  } catch {
    reply({ type: 'failed' });
  } finally {
    data.frame.close();
  }
};
