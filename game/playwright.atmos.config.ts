import { defineConfig } from '@playwright/test';

/**
 * Side-boot config for the atmosphere epic: vite on 5185 and the backend on
 * 8010 against a throwaway copy of a NON-active world — so look-dev can run
 * while the real game holds port 8000 and its world lock.
 *
 * zoya-land is the standing probe world (larkhold is dirtied, deepford is
 * usually the active save). start-backend.ps1 copies it to TEMP and runs
 * SOVEREIGN_NO_LLM, so no llama, no VRAM, and no writes to a real save.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts
 */
export default defineConfig({
  testDir: './test',
  testMatch:
    /(cutaway-walls|atmosphere-shots|grade-sweep|world-shell|interior-polish|interior-shell|day-cycle|graphics-tab|cinematic-probe|castle-look|wall-overlap|grounds-probe|weather-probe)\.spec\.ts/,
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 180_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5185',
    viewport: { width: 1280, height: 720 },
    screenshot: 'off',
    video: 'off',
    trace: 'off',
  },
  webServer: [
    {
      command: 'npm run dev -- --port 5185 --strictPort',
      url: 'http://localhost:5185',
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command:
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "if (-not $env:SOVEREIGN_TEST_PORT) { $env:SOVEREIGN_TEST_PORT=\'8010\' }; if (-not $env:SOVEREIGN_TEST_WORLD) { $env:SOVEREIGN_TEST_WORLD=\'zoya-land-00d9e4\' }; & \'./scripts/start-backend.ps1\'"',
      url: 'http://127.0.0.1:8010/api/health',
      reuseExistingServer: true,
      timeout: 180_000,
    },
  ],
});
