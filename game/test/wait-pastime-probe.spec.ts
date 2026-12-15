import { expect, test } from '@playwright/test';
import { bootGame, collectConsole, settleJourney, shot } from './helpers';

/**
 * Occupied-wait probe (deed epic M5) — the Wait button learns to DO things.
 * Run explicitly with:
 *   $env:PROBE='1'; npx playwright test wait-pastime-probe
 *
 * Drives a real occupied wait through the debug API: the tick button carries
 * the activity's label while the strides run, and the wait closes with the
 * vignette panel ("The hours pass" + Rise). Under SOVEREIGN_NO_LLM the
 * vignette is the canned line — presence, not prose, is what this asserts.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

// Env-aware, NEVER hardcoded: a side-boot suite (8010, non-active world)
// must not reach into the REAL game holding 8000.
const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

test('wait: an occupied wait labels the button and closes with a vignette', async ({
  page,
  request,
}) => {
  test.setTimeout(300_000);
  await settleJourney(request);
  await request.post(`${API}/api/end-scene`).catch(() => undefined);
  await request.post(`${API}/api/pastime/end`, { data: { interrupted: true } }).catch(
    () => undefined,
  );

  const logs = collectConsole(page);
  await bootGame(page);
  await page.waitForTimeout(1000);

  // Three day-strides give the label time to be seen mid-wait.
  const waitDone = page.evaluate(() => window.__sovereign.wait(4320, 'read the psalter'));
  await expect(page.locator('.tick-button:not(.hud-sneak)')).toContainText(/Read the psalter/i, {
    timeout: 60_000,
  });
  await waitDone;

  // The hours close in the scene panel, with a Rise chip.
  await expect(page.locator('.dlg-title')).toHaveText('The hours pass');
  const vignette = await page.locator('.dlg-narration').first().textContent();
  expect((vignette ?? '').length).toBeGreaterThan(10);
  await shot(page, 'pastime-vignette');
  await page.click('.dlg-chips .dlg-chip');
  await expect(page.locator('.dialogue-panel')).toBeHidden();

  const errors = logs.filter((l) => l.startsWith('[pageerror]'));
  expect(errors, errors.join('\n')).toHaveLength(0);
});
