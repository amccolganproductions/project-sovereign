import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { bootGame, collectConsole, gotoTier } from './helpers';

/**
 * The world's look-dev bench: the same tier, shot with and without the
 * atmosphere work, so the change can be JUDGED rather than asserted.
 *
 * figureview.html does this for a single figure with no world at all. This
 * is its counterpart for everything a figure stands in — terrain, buildings,
 * fog, the sky behind them — which no bench can fake.
 *
 * Side-boot so the REAL game keeps port 8000 and its live save:
 *
 *   $env:SOVEREIGN_TEST_PORT='8010'
 *   $env:SOVEREIGN_TEST_WORLD='zoya-land-00d9e4'
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test atmosphere-shots
 *
 * Writes pairs into test/out/atmos/ as <tier>-before.png / <tier>-after.png.
 * Deliberately does NOT call freshOutDir(): these accumulate across a session
 * so successive milestones can be compared against each other.
 */

const OUT = path.resolve('test/out/atmos');
const TIERS = ['county', 'settlement', 'interior'] as const;

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

/** Walk to a tier and let the scene settle before grabbing. */
async function visit(page: import('@playwright/test').Page, tier: (typeof TIERS)[number]) {
  await gotoTier(page, tier);
  // Long enough for the tier's own settle-in ease (the rig's ~575ms) plus a
  // few capped frames, so the shot is of a rested camera.
  await page.waitForTimeout(1200);
}

test('every tier, graded and ungraded', async ({ page }) => {
  const logs = collectConsole(page);

  for (const grade of ['0', '1'] as const) {
    const label = grade === '1' ? 'after' : 'before';
    await bootGame(page, { grade, gfx: 'medium' }); // look-dev: shadows ON
    for (const tier of TIERS) {
      await visit(page, tier);
      await page.screenshot({ path: path.join(OUT, `${tier}-${label}.png`) });
    }
    const stats = await page.evaluate(() => window.__sovereign.stats());
    fs.writeFileSync(
      path.join(OUT, `stats-${label}.json`),
      JSON.stringify(stats, null, 2),
    );
  }

  fs.writeFileSync(path.join(OUT, 'console.log'), logs.join('\n'));
});
