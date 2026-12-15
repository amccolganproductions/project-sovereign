import { defineConfig } from '@playwright/test';
import base from './playwright.movement.config';

/**
 * The movement side-boot, but in a HEADED browser with WebGPU enabled — the
 * engine the real game prefers and the one path headless Playwright never
 * exercises (no adapter → silent WebGL2 fallback). A shader that binds one
 * vertex buffer too many is invisible on WebGL2 and blacks out every frame
 * on WebGPU, so any spec that judges pixels should run here too.
 *
 * Headed on purpose: Chromium's headless shell exposes navigator.gpu but
 * requestAdapter() returns null on this machine, which silently re-routes
 * the run back to WebGL2 and defeats the point.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.webgpu.config.ts -g "mealtime"
 */
export default defineConfig({
  ...base,
  use: {
    ...base.use,
    headless: false,
    launchOptions: { args: ['--enable-unsafe-webgpu'] },
  },
});
