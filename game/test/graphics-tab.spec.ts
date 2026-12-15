import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { bootToMenu } from './helpers';

/**
 * The Graphics tab, and the trap under it.
 *
 * `sanitize()` in core/settings is a whitelist REBUILD, not a merge — a key
 * missing from it is destroyed twice over: once on load, and again inside
 * `saveSettings` on the very call that sets it, before localStorage is
 * written. There is no type error and no console warning; the setting simply
 * evaporates. So the assertion that matters here is a localStorage
 * round-trip of every new key, not that a row rendered.
 *
 *   npx playwright test --config playwright.atmos.config.ts graphics-tab
 */

const OUT = process.env.GFX_SHOT_DIR ?? path.resolve('test/out/gfx');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

const stored = (page: import('@playwright/test').Page) =>
  page.evaluate(() => JSON.parse(localStorage.getItem('sovereign:settings') ?? '{}'));

test('the graphics tab keeps every key it sets', async ({ page }) => {
  await bootToMenu(page);
  await page.waitForTimeout(1000);

  await page.click('.mm-settings');
  await page.waitForSelector('.mm-set-row');

  // Two tabs, General first.
  const tabs = page.locator('.mm-set-tabs .wz-step');
  await expect(tabs).toHaveCount(2);
  await expect(tabs.nth(0)).toHaveClass(/wz-active/);
  await page.screenshot({ path: path.join(OUT, 'tab-general.png') });

  await tabs.nth(1).click();
  await expect(tabs.nth(1)).toHaveClass(/wz-active/);
  await page.waitForSelector('.mm-set-slider');
  await page.screenshot({ path: path.join(OUT, 'tab-graphics.png') });

  // --- the slider. There is no other type=range in the game -------------
  const slider = page.locator('.mm-set-slider');
  await expect(slider).toHaveCount(1);
  await slider.evaluate((n: HTMLInputElement) => {
    n.value = '1.35';
    // input paints the label, change is what SAVES — bound separately because
    // saveSettings has no diffing and would otherwise write localStorage a
    // few hundred times in one drag.
    n.dispatchEvent(new Event('input', { bubbles: true }));
    n.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await page.waitForTimeout(200);
  expect((await stored(page)).brightness, 'brightness round-trips sanitize()').toBeCloseTo(1.35, 2);

  // --- every toggle on the tab -----------------------------------------
  const before = await stored(page);
  const toggles = page.locator('.mm-settings-list .mm-set-row .mm-set-value');
  const n = await toggles.count();
  for (let i = 0; i < n; i++) {
    const t = toggles.nth(i);
    if (await t.evaluate((e) => e.tagName === 'SELECT')) continue;
    await t.click();
  }
  await page.waitForTimeout(200);
  const after = await stored(page);
  console.log('[before]', JSON.stringify(before));
  console.log('[after ]', JSON.stringify(after));

  const KEYS = [
    'dayNight',
    'shadows',
    'weather',
    'ambientEffects',
    'cinematicCamera',
    'clickToContinue',
  ] as const;
  for (const k of KEYS) {
    expect(typeof after[k], `${k} survives sanitize()`).toBe('boolean');
    expect(after[k], `${k} actually flipped and was persisted`).toBe(!before[k]);
  }

  // --- 60 EVERYWHERE, and no way to ask for less ------------------------
  //
  // The plan carried an "ease off during dialogue" toggle that halved the
  // frame rate, default off. It was then settled explicitly — "let's keep 60
  // fps everywhere; 30 fps just doesn't feel good" — and it shipped anyway,
  // wired to nothing, promising in the options menu to halve your frame rate.
  // This asserts the settings blob has no lever of that kind at all, so it
  // cannot come back by being re-added to sanitize() and forgotten.
  const keys = Object.keys(after);
  console.log('[settings keys]', keys.join(', '));
  expect(
    keys.filter((k) => /fps|throttle|framerate|frame_?rate/i.test(k)),
    'no setting offers to lower the frame rate',
  ).toEqual([]);

  // --- the quality preset ----------------------------------------------
  const quality = page.locator('.mm-set-select');
  await quality.selectOption('low');
  await page.waitForTimeout(200);
  expect((await stored(page)).graphics, 'quality preset persists').toBe('low');

  // The tab is remembered across a close/open: someone tuning brightness
  // against a dark hall opens this screen a dozen times in a row.
  await page.getByRole('button', { name: 'Return' }).click();
  await page.waitForSelector('.mm-continue');
  await page.click('.mm-settings');
  await page.waitForSelector('.mm-set-row');
  await expect(page.locator('.mm-set-tabs .wz-step').nth(1)).toHaveClass(/wz-active/);
});
