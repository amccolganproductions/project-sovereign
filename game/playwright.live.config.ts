import { defineConfig } from '@playwright/test';

/**
 * The LIVE-LLM config: vite on 5193, and NO backend of its own.
 *
 * start-backend.ps1 sets SOVEREIGN_NO_LLM=1 unconditionally, so a council
 * booted through it settles on turn one with every soul mute — which is
 * exactly right for the deterministic suite and useless for a playthrough,
 * where the whole question is whether the meeting can be HELD. So this config
 * boots nothing: you stand up a backend yourself, with the model, on a world
 * copy, and point the suite at it.
 *
 *   # a world copy, then:
 *   $env:SOVEREIGN_WORLD_DIR='<copy>'; $env:SOVEREIGN_PROBE='1'
 *   backend\.venv\Scripts\python.exe -m uvicorn main:app --port 8333
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8333'
 *   npx playwright test --config playwright.live.config.ts council-playthrough
 *
 * :8080 is a single shared GPU. Never run this beside another live smoke.
 */
export default defineConfig({
  testDir: './test',
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 900_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5193',
    viewport: { width: 1280, height: 720 },
    screenshot: 'only-on-failure',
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
  ],
});
