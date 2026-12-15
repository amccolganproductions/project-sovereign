import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { bootGame, gotoTier } from './helpers';

/**
 * Grade tuning sweep. Shoots one real settlement across a grid of exposure
 * and vignette values so the numbers can be READ off a real frame instead of
 * argued about from the ACES curve.
 *
 *   $env:PROBE='1'
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts grade-sweep
 *
 * The two numbers that matter are the SKY (scene.clearColor, which no
 * material-stage grade can reach) and the terrain just below the horizon
 * (which the grade does reach). They must not diverge, or the fog line
 * becomes a visible seam.
 */

test.skip(process.env.PROBE !== '1', 'sweep runs only with PROBE=1');

const OUT = path.resolve('test/out/sweep');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

test('exposure x vignette over a real settlement', async ({ page }) => {
  for (const exposure of ['1.0', '1.3', '1.7', '2.0']) {
    for (const vignette of ['0', '0.35']) {
      await bootGame(page, { exposure, vignette });
      await gotoTier(page, 'settlement');
      await page.waitForTimeout(1200);
      await page.screenshot({ path: path.join(OUT, `e${exposure}-v${vignette}.png`) });
    }
  }
  // And the ungraded reference, for the same frame.
  await bootGame(page, { grade: '0' });
  await gotoTier(page, 'settlement');
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(OUT, 'ungraded.png') });
});
