import { defineConfig } from '@playwright/test';

/**
 * Side-boot for perf probes that want the ALREADY-WARM live backend on :8000
 * (llama loaded) instead of standing up a second backend + a second llama
 * fighting for port 8080. Only boots vite; reuses whatever backend is running.
 * Handy for the room-load SLA bench (room-load-timing.spec.ts).
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8000'
 *   npx playwright test room-load-timing --config playwright.reuse8000.config.ts
 */
export default defineConfig({
  testDir: './test',
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 180_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5183',
    viewport: { width: 1280, height: 720 },
    screenshot: 'only-on-failure',
    video: 'off',
    trace: 'off',
  },
  webServer: [
    {
      command: 'npm run dev -- --port 5183 --strictPort',
      url: 'http://localhost:5183',
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
