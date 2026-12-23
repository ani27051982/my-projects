// Author: Animesh Kumar Dubey
import react from '@vitejs/plugin-react';
import type { Connect, Plugin } from 'vite';
import { defineConfig } from 'vitest/config';

/** In production nginx renders /config.json from its environment; this does the same for the dev server. */
function runtimeConfig(): Plugin {
  const serve: Connect.NextHandleFunction = (request, response, next) => {
    if (request.url?.split('?')[0] !== '/config.json') return next();
    response.setHeader('Content-Type', 'application/json');
    response.setHeader('Cache-Control', 'no-store');
    response.end(JSON.stringify({
      auth_mode: process.env.AUTH_MODE ?? 'local',
      oidc_authority: process.env.OIDC_AUTHORITY ?? '',
      oidc_client_id: process.env.OIDC_CLIENT_ID ?? '',
    }));
  };
  return {
    name: 'runtime-config',
    configureServer: (server) => { server.middlewares.use(serve); },
    configurePreviewServer: (server) => { server.middlewares.use(serve); },
  };
}

const apiProxy = {
  '/api/v1/': {
    // The gateway of the running platform.
    target: process.env.GATEWAY_URL ?? 'http://localhost:5173',
    changeOrigin: true,
  },
};

export default defineConfig({
  plugins: [react(), runtimeConfig()],
  server: { port: 5174, proxy: apiProxy },
  preview: { port: 4173, proxy: apiProxy },
  worker: { format: 'es' },
  // The content security policy allows fonts and scripts from files only, never from data: URLs.
  build: { assetsInlineLimit: 0 },
  test: {
    environment: 'jsdom',
    setupFiles: './tests/setup.ts',
    include: ['tests/**/*.test.{ts,tsx}'],
    restoreMocks: true,
    unstubGlobals: true,
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/main.tsx', 'src/vite-env.d.ts', 'src/api/types.ts'],
      reporter: ['text', 'json-summary', 'json', 'html'],
      thresholds: { lines: 99, branches: 99, statements: 99, functions: 99 },
    },
  },
});
