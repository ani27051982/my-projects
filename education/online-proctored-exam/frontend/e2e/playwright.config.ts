// Author: Animesh Kumar Dubey
import { defineConfig } from '@playwright/test';

/**
 * BASE_URL     where the built app runs (default http://localhost:8080)
 * MOCK_URL     the mock API's own address. Leave it out against the real stack: each spec says which of the two it needs.
 * AUTH_MODE    set to `oidc` when the app under test runs in that mode: with MOCK_URL against the mock sign-in
 *              service, without it against the Keycloak of docker-compose.auth.yml
 * FAKE_CAMERA  a .y4m or .mjpeg file with one face, so that the face model has something to find
 * EXAM_TITLE, SIGNAL_WINDOWS  see journey.spec.ts
 * EXAM_DEMO_PASSWORD          see keycloak.spec.ts
 */
const fakeCamera = process.env.FAKE_CAMERA;

export default defineConfig({
  testDir: '.',
  outputDir: './artifacts/results',
  workers: 1,
  timeout: 90_000,
  reporter: [['list']],
  use: {
    baseURL: process.env.BASE_URL ?? 'http://localhost:8080',
    browserName: 'chromium',
    viewport: { width: 1280, height: 900 },
    permissions: ['camera', 'microphone'],
    trace: 'retain-on-failure',
    launchOptions: {
      args: [
        '--use-fake-device-for-media-stream',
        '--use-fake-ui-for-media-stream',
        ...(fakeCamera ? [`--use-file-for-fake-video-capture=${fakeCamera}`] : []),
      ],
    },
  },
});
