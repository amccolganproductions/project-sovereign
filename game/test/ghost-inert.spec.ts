import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/**
 * Fully-parked ghost shots, for proving a shader edit changed nothing.
 *
 *   $env:GHOST_SHOT_DIR='...\before'; npx playwright test --config playwright.figure.config.ts ghost-inert
 *
 * Parked TWICE OVER, and both are needed:
 *   wind=0  kills the deformation AMPLITUDE
 *   t=<sec> parks the shader CLOCK
 * figure-view.spec.ts freezes only the wind, which is enough for a human
 * comparing beauty shots but NOT enough for byte equality — the fragment's
 * gauze term wanders on `- uTime * 0.28`, so those shots differ run to run
 * with no code change at all. (That distinction is the same one that let a
 * hood-inflation bug hide: an effect visible only mid-cycle is invisible to a
 * wind-frozen shot.)
 */

const OUT = process.env.GHOST_SHOT_DIR ?? path.resolve('test/out/ghost');

const SHOTS: Array<[string, string]> = [
  ['front', 'body=slight_lady&angle=0'],
  ['three-quarter', 'body=slight_lady&angle=40'],
  ['head', 'body=slight_lady&angle=25&zoom=head'],
  ['hem', 'body=slight_lady&angle=25&zoom=hem'],
  ['light-bg', 'body=slight_lady&angle=40&bg=light'],
  ['mood-angry', 'body=mean_man&angle=25&moodname=angry'],
  ['station-ruler', 'body=mean_man&angle=25&station=ruler'],
  ['dissolving', 'body=slight_lady&angle=25&dissolve=0.35'],
  ['broad', 'body=broad_smith&angle=40'],
  ['child', 'body=child&angle=40'],
];

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

test('parked ghost sheet', async ({ page }) => {
  for (const [name, q] of SHOTS) {
    // t=3 parks the clock; several instants would be better still, but the
    // gauze/fold cycle is fully exercised within one parked frame per angle.
    await page.goto(`/figureview.html?wind=0&t=3&${q}`);
    await page.waitForFunction(
      () => (window as unknown as { __ready?: boolean }).__ready === true,
      undefined,
      { timeout: 60_000 },
    );
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  }
});
