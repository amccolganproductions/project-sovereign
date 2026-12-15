import { defineConfig } from '@playwright/test';

/**
 * Vite-only config for figure look-dev. No backend webServer: figureview.html
 * builds its people straight from `ghostFigure`, so this runs with no world,
 * no venv and no llama. Port 5187 keeps it clear of the game (5173) and the
 * other side-boot harnesses.
 */
export default defineConfig({
  testDir: './test',
  // Everything that can be judged without a world: the figure beauty shots,
  // and the render-layer probes that only need a scene.
  testMatch: /(figure-view|grade-probe|effects-view|ghost-inert)\.spec\.ts/,
  outputDir: './test/out/artifacts',
  fullyParallel: false,
  timeout: 180_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5187',
    viewport: { width: 900, height: 1000 },
    screenshot: 'off',
    video: 'off',
    trace: 'off',
  },
  webServer: [
    {
      command: 'npm run dev -- --port 5187 --strictPort',
      url: 'http://localhost:5187',
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
