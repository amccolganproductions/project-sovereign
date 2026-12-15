import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/**
 * Render-layer look-dev: comparable images of the atmosphere work, judged by
 * a human. Runs on the backend-free figure config beside figure-view.spec.ts.
 *
 *   npx playwright test --config playwright.figure.config.ts effects-view
 *
 * Not an assertion suite — grade-probe.spec.ts does the asserting. This one
 * exists so a change to the grade can be SEEN, side by side, without booting
 * a world.
 */

const OUT = path.resolve('test/out/effects');

/** Parked twice over: `wind=0` kills the amplitude, `t=` parks the clock. */
const PARKED = 'wind=0&t=3';

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

async function shoot(page: import('@playwright/test').Page, query: string, name: string) {
  await page.goto(`/figureview.html?${PARKED}&${query}`);
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined,
    { timeout: 60_000 },
  );
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
}

test('house grade — before and after', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 900 });
  // The contact sheet is the fairest read: four bodies, a ground disc to
  // carry the tone curve, and enough empty frame to show the vignette.
  for (const bg of ['dark', 'mid', 'light']) {
    await shoot(page, `grid=1&angle=25&bg=${bg}&grade=0`, `grade-${bg}-before`);
    await shoot(page, `grid=1&angle=25&bg=${bg}&grade=1`, `grade-${bg}-after`);
  }
});
