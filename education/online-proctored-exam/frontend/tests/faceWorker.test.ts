// Author: Animesh Kumar Dubey
import { beforeEach, expect, it, vi } from 'vitest';

const detectForVideo = vi.fn();
const createFromOptions = vi.fn(async (_files: unknown, _options: object) => ({ detectForVideo }));
const forVisionTasks = vi.fn(async (_path: string, _modules: boolean) => 'files');
vi.mock('@mediapipe/tasks-vision', () => ({
  FaceLandmarker: { createFromOptions: (files: unknown, options: object) => createFromOptions(files, options) },
  FilesetResolver: { forVisionTasks: (path: string, modules: boolean) => forVisionTasks(path, modules) },
}));

const postMessage = vi.fn();
const pixels = (value: number) => ({ data: new Uint8ClampedArray(32 * 24 * 4).fill(value) });

async function loadWorker() {
  vi.resetModules();
  await import('../src/proctoring/face.worker');
  await vi.waitFor(() => expect(postMessage).toHaveBeenCalled());
}
async function send() {
  const frame = { close: vi.fn() };
  await self.onmessage?.call(window, { data: { frame, atMs: 5 } } as unknown as MessageEvent);
  return frame;
}

beforeEach(() => {
  postMessage.mockReset();
  vi.stubGlobal('postMessage', postMessage);
  vi.stubGlobal('OffscreenCanvas', class {
    getContext() { return { drawImage: vi.fn(), getImageData: () => pixels(100) }; }
  });
});

it('loads the model from this site and answers with numbers only', async () => {
  await loadWorker();
  expect(postMessage).toHaveBeenCalledWith({ type: 'ready' });
  expect(forVisionTasks).toHaveBeenCalledWith('/mediapipe', true);
  expect(createFromOptions.mock.calls[0]?.[1]).toMatchObject({ baseOptions: { modelAssetPath: '/mediapipe/face_landmarker.task' } });

  detectForVideo.mockReturnValue({
    faceLandmarks: [[{ x: 0.1, y: 0.1 }]],
    faceBlendshapes: [{ categories: [{ categoryName: 'eyeLookUpLeft', score: 0 }] }],
    facialTransformationMatrixes: [{ data: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] }],
  });
  const frame = await send();
  expect(postMessage).toHaveBeenLastCalledWith({
    type: 'reading', reading: { faces: 1, luminance: expect.closeTo(100), direction: { horizontal: 0, vertical: 0 } },
  });
  expect(frame.close).toHaveBeenCalled();

  detectForVideo.mockReturnValue({ faceLandmarks: [[], []], faceBlendshapes: [], facialTransformationMatrixes: [] });
  await send();
  expect(postMessage.mock.lastCall?.[0].reading).toMatchObject({ faces: 2, direction: null });
});

it('does not call the picture dark when its brightness cannot be read', async () => {
  vi.stubGlobal('OffscreenCanvas', class { getContext() { return null; } });
  detectForVideo.mockReturnValue({ faceLandmarks: [], faceBlendshapes: [], facialTransformationMatrixes: [] });
  await loadWorker();
  await send();
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'reading', reading: { faces: 0, luminance: 255, direction: null } });
});

it('reports a model that fails to load or to read', async () => {
  detectForVideo.mockImplementation(() => { throw new Error('graph'); });
  await loadWorker();
  await send();
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'failed' });
  postMessage.mockReset();
  createFromOptions.mockRejectedValueOnce(new Error('no model'));
  await loadWorker();
  expect(postMessage).toHaveBeenCalledWith({ type: 'failed' });
});
