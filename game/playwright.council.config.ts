import { defineConfig } from '@playwright/test';

/**
 * Side-boot config for the council spec: vite on 5193 and the backend on 8020
 * against a throwaway copy of a NON-active world — so it can run while the
 * real game holds port 8000 and its world lock, and while the movement suite
 * holds 8010.
 *
 *   $env:PROBE='1'
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8020'
 *   npx playwright test --config playwright.council.config.ts council-probe
 *
 * The world is named EXPLICITLY. start-backend.ps1 falls through to a copy of
 * the ACTIVE world when SOVEREIGN_TEST_WORLD names a world that does not
 * exist, silently and with no error — which is how the movement config's dead
 * `greyrock-129300` ended up pointing the suite at the live save.
 *
 * The timeout is generous because this spec drives the WORLD CLOCK: it walks
 * up to a week of game time looking for a sitting day, then steps minute by
 * minute while a summoned council actually walks across the keep.
 */
export default defineConfig({
  testDir: './test',
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 600_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5193',
    viewport: { width: 1280, height: 720 },
    screenshot: 'off',
    video: 'off',
    trace: 'off',
  },
  webServer: [
    {
      command: 'npm run dev -- --port 5193 --strictPort',
      url: 'http://localhost:5193',
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command:
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "if (-not $env:SOVEREIGN_TEST_PORT) { $env:SOVEREIGN_TEST_PORT=\'8020\' }; if (-not $env:SOVEREIGN_TEST_WORLD) { $env:SOVEREIGN_TEST_WORLD=\'zoya-land-00d9e4\' }; & \'./scripts/start-backend.ps1\'"',
      url: 'http://127.0.0.1:8020/api/health',
      reuseExistingServer: true,
      timeout: 240_000,
    },
  ],
});
