// Author: Animesh Kumar Dubey
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Port 3000 matches the redirect URI and web origin registered in the local Keycloak realm.
  server: { host: "0.0.0.0", port: 3000, strictPort: true },
  preview: { port: 3000, strictPort: true },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      // main.tsx only mounts the app; test files and typings hold no product logic.
      exclude: ["src/main.tsx", "src/**/*.test.tsx", "src/test-setup.ts", "src/vite-env.d.ts"],
      reporter: ["text", "lcov"],
      thresholds: { lines: 90 },
    },
  },
});
