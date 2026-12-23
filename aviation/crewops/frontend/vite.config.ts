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
      auth_mode: process.env.AUTH_MODE ?? 'demo',
      oidc_authority: process.env.OIDC_AUTHORITY ?? '',
      oidc_client_id: process.env.OIDC_CLIENT_ID ?? '',
      live_url: process.env.LIVE_URL ?? '/ws/notifications',
    }));
  };
  return {
    name: 'runtime-config',
    configureServer: (server) => { server.middlewares.use(serve); },
    configurePreviewServer: (server) => { server.middlewares.use(serve); },
  };
}

// The dev server forwards API calls and the live socket to the gateway, as the gateway does in production.
const gateway = process.env.GATEWAY_URL ?? 'http://localhost:8080';
const proxy = {
  '/api/': { target: gateway, changeOrigin: true },
  '/notams': { target: gateway, changeOrigin: true },
  '/briefings': { target: gateway, changeOrigin: true },
  '/ws/': { target: gateway.replace(/^http/, 'ws'), ws: true, changeOrigin: true },
};

export default defineConfig({
  plugins: [react(), runtimeConfig()],
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
  build: {
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 1600,
    rolldownOptions: {
      output: {
        // deck.gl is large and only the map needs it, so it loads in its own file after the first screen.
        codeSplitting: { groups: [{ name: 'deckgl', test: /node_modules[\\/](@deck\.gl|@luma\.gl|@loaders\.gl|@math\.gl|@probe\.gl|mjolnir|gl-matrix)/ }] },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './tests/setup.ts',
    include: ['tests/**/*.test.{ts,tsx}'],
    restoreMocks: true,
    unstubGlobals: true,
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/main.tsx', 'src/vite-env.d.ts', 'src/api/types.ts', 'src/map/usOutline.ts', 'src/map/airports.ts'],
      reporter: ['text', 'json-summary', 'lcov', 'html'],
      thresholds: { lines: 90 },
    },
  },
});
