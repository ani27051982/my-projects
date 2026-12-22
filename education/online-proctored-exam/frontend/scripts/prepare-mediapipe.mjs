// Author: Animesh Kumar Dubey
// Puts the face landmark runtime and model under public/mediapipe, so the browser never calls a third party.
import { createHash } from 'node:crypto';
import { copyFile, mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const MODEL_URL =
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';
const MODEL_SHA256 = '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff';
const RUNTIME_FILES = ['vision_wasm_module_internal.js', 'vision_wasm_module_internal.wasm'];
// Releases from 1.0.0 on report usage metrics to Google. An exam page must not, so the build refuses them.
const METRICS_HOST = 'odml.pa.googleapis.com';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const packageDir = join(root, 'node_modules/@mediapipe/tasks-vision');
const targetDir = join(root, 'public/mediapipe');
const modelPath = join(targetDir, 'face_landmarker.task');

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function refuseMetrics() {
  const bundle = await readFile(join(packageDir, 'vision_bundle.mjs'), 'utf8');
  if (bundle.includes(METRICS_HOST)) {
    throw new Error(`This @mediapipe/tasks-vision release sends metrics to ${METRICS_HOST}. Stay on 0.10.35.`);
  }
}

async function copyRuntime() {
  await mkdir(targetDir, { recursive: true });
  await Promise.all(RUNTIME_FILES.map((name) => copyFile(join(packageDir, 'wasm', name), join(targetDir, name))));
}

async function hasGoodModel() {
  try {
    return sha256(await readFile(modelPath)) === MODEL_SHA256;
  } catch {
    return false;
  }
}

async function downloadModel() {
  const response = await fetch(MODEL_URL);
  if (!response.ok) throw new Error(`Model download failed with status ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  const actual = sha256(bytes);
  if (actual !== MODEL_SHA256) throw new Error(`Model checksum is ${actual}, expected ${MODEL_SHA256}`);
  await writeFile(`${modelPath}.part`, bytes);
  await rename(`${modelPath}.part`, modelPath);
}

await refuseMetrics();
await copyRuntime();
if (await hasGoodModel()) {
  console.log('MediaPipe runtime copied, model already present and verified.');
} else {
  await downloadModel();
  console.log('MediaPipe runtime copied, model downloaded and verified.');
}
