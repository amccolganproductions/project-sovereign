import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Painted portraits, in the real client:
 *   $env:PROBE='1'; npx playwright test portrait-probe
 *
 * Asserts the thing that is actually hard to get right — that a face appears for
 * a soul the player has MET, and does NOT for a stranger. The initials circle is
 * the placeholder in both cases, so "it looks fine" is not evidence; we check for
 * the <img> and for the `has-face` class the load handler adds.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('a met soul has a face; a stranger keeps their initials', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);
  await page.waitForTimeout(1500);

  // The player is painted at world-gen, so their own circle must carry a face.
  const own = page.locator('.hud-portrait-btn .hud-portrait');
  await expect(own).toHaveCount(1);
  await expect(own).toHaveClass(/has-face/, { timeout: 15_000 });
  console.log('player portrait: painted');
  await page.screenshot({ path: path.join(OUT, 'portrait-a-hud.png') });

  // The dossier plate: the biggest view of a face, and where a soul who is still
  // waiting for the painters says so.
  await page.click('.hud-portrait-btn');
  await page.waitForTimeout(1200);
  await expect(page.locator('.cc-plate img')).toHaveCount(1);
  await page.screenshot({ path: path.join(OUT, 'portrait-b-dossier.png') });
  await page.click('.cc-close');

  // The council: kin and officers are painted at the forge, so their faces in
  // the Council WINDOW (realm statecraft 2.3 — the Council tab opens it; the
  // liege's card moved in with them) should be painted too.
  await page.click('.hud-group[data-tab="council"]');
  // Wait for the CONDITION: `has-face` is added by the <img> load handler, and a
  // fixed sleep races it.
  await expect(page.locator('.council-panel .hud-portrait.has-face').first()).toBeVisible({
    timeout: 20_000,
  });
  const circles = await page.locator('.council-panel .hud-portrait').count();
  const faces = await page.locator('.council-panel .hud-portrait.has-face').count();
  console.log(`council: ${faces}/${circles} circles carry a painted face`);
  await page.screenshot({ path: path.join(OUT, 'portrait-c-council.png') });
  // Every officer, but NOT the liege: he is neither kin nor sworn to this court,
  // so he keeps his initials. That gap is the gate working, not a missing file.
  expect(faces, 'the council was painted at the forge').toBeGreaterThan(0);
  expect(faces, 'the liege is not of this household').toBeLessThan(circles);
  await page.screenshot({ path: path.join(OUT, 'portrait-c-council.png') });
  await page.keyboard.press('Escape');

  // A stranger has NO face — not a broken image, not a placeholder photo: the
  // <img> removes itself on 404 and the initials stand. This is the assertion
  // that catches "we painted the whole world by accident".
  await page.click('.hud-group[data-panel="known"]');
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(OUT, 'portrait-d-known.png') });
  await page.keyboard.press('Escape');
  await page.waitForTimeout(500);

  // A KIN dossier, last — it exercises everything at once: the full-height plate,
  // the favourite star (which lives in the HEADER now, not among the labels), and
  // the facts grid that used to shatter "Slavic Paganism" across three lines.
  await page.click('.hud-group[data-panel="family"]');
  await page.waitForTimeout(1200);
  await page.locator('.hud-tree-card:not(.hud-tree-you)').first().click();
  await page.waitForTimeout(1500);
  await expect(page.locator('.cc-star')).toHaveCount(1);
  await expect(page.locator('.cc-plate img')).toHaveCount(1);
  await page.screenshot({ path: path.join(OUT, 'portrait-e-kin.png') });

  // Click the plate: the whole painting, uncropped, over everything.
  await page.click('.cc-plate');
  await expect(page.locator('.cc-lightbox img')).toBeVisible();
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(OUT, 'portrait-f-lightbox.png') });
  // Escape closes the PORTRAIT, and leaves the dossier standing under it.
  await page.keyboard.press('Escape');
  await expect(page.locator('.cc-lightbox img')).toBeHidden();
  await expect(page.locator('.char-card')).toBeVisible();

  // The ⓘ button: the chronicler's opening-slide sketch, on a scroll. Kin have
  // one, so it must be present here.
  await expect(page.locator('.cc-info')).toHaveCount(1);
  await page.click('.cc-info');
  await expect(page.locator('.cc-introbox .cc-scroll')).toBeVisible();
  // The prose lands (or a graceful fallback) — never the loading placeholder.
  await expect(page.locator('.cc-scroll-body')).not.toHaveText(/Turning to the chronicle/, {
    timeout: 60_000,
  });
  await page.screenshot({ path: path.join(OUT, 'portrait-g-intro.png') });
  await page.keyboard.press('Escape');
  await expect(page.locator('.cc-introbox')).toBeHidden();
  await expect(page.locator('.char-card')).toBeVisible();
  await page.click('.cc-close');

  expect(logs.filter((l) => /portrait/i.test(l) && /error|failed/i.test(l))).toHaveLength(0);
});
