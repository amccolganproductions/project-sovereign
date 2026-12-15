import { defineConfig } from '@playwright/test';

/**
 * Side-boot config for the movement-overhaul specs: vite on 5183 and the
 * backend on 8010 against a throwaway copy of a NON-active world — so the
 * suite can run while the real game holds port 8000 and its world lock.
 *
 *   $env:PROBE='1'
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.movement.config.ts
 */
export default defineConfig({
  testDir: './test',
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 120_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5183',
    viewport: { width: 1280, height: 720 },
    screenshot: 'off',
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
    {
      command:
        // NAMED WORLDS MUST EXIST. start-backend.ps1 falls through to a copy of
        // the ACTIVE world when SOVEREIGN_TEST_WORLD names one that does not,
        // silently — so `greyrock-129300`, which has not existed for months,
        // was quietly aiming this whole suite at the live save.
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "if (-not $env:SOVEREIGN_TEST_PORT) { $env:SOVEREIGN_TEST_PORT=\'8010\' }; if (-not $env:SOVEREIGN_TEST_WORLD) { $env:SOVEREIGN_TEST_WORLD=\'zoya-land-00d9e4\' }; & \'./scripts/start-backend.ps1\'"',
      url: 'http://127.0.0.1:8010/api/health',
      reuseExistingServer: true,
      timeout: 180_000,
    },
  ],
});
