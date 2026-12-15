import { defineConfig } from '@playwright/test';

/**
 * The pip probe's config: vite on 5194, and NO backend of its own.
 *
 * 5193 is the live suite's port and 8000 is the REAL game — a probe that
 * reused either would be aimed at whatever the player is doing right now.
 * Stand a backend up yourself on a world COPY and point the suite at it (see
 * the header of pip-zoom-probe.spec.ts).
 */
export default defineConfig({
  testDir: './test',
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 600_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5194',
    viewport: { width: 1280, height: 720 },
    screenshot: 'only-on-failure',
    video: 'off',
    trace: 'off',
  },
  webServer: [
    {
      command: 'npm run dev -- --port 5194 --strictPort',
      url: 'http://localhost:5194',
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
