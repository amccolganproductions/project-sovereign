import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * HUD bar visual iteration probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test hud-probe
 * Screenshots the lower bar, each slide-up panel, and the player dossier.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the lower bar answers who/where/what', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);
  await page.waitForTimeout(1200); // HUD identity fetch

  // Identity cluster populated?
  const name = await page.locator('.hud-name').textContent();
  const loc = await page.locator('.hud-loc').textContent();
  console.log(`HUD identity: "${name}" @ "${loc}"`);
  expect(name && name.length > 3, 'player name shown').toBeTruthy();
  await page.screenshot({ path: path.join(OUT, 'hud-a-bar.png') });

  // Panels (the slide-outs).
  for (const kind of ['family', 'court', 'known', 'journal'] as const) {
    await page.click(`.hud-group[data-panel="${kind}"]`);
    await page.waitForTimeout(900);
    await page.screenshot({ path: path.join(OUT, `hud-b-${kind}.png`) });
    const rows = await page.locator('.hud-row, .hud-journal-entry, .hud-tree-card').count();
    console.log(`panel ${kind}: ${rows} rows`);
  }
  await page.keyboard.press('Escape'); // close the last panel

  // The Council and Realms tabs open WINDOWS now (realm statecraft 2.3):
  // the Council window's seats, and Realms & Rulers' heralds' roll. Escape
  // closes each without pausing the game.
  for (const [tab, win, row] of [
    ['council', '.council-panel', '.council-panel .cw-seat'],
    ['rulers', '.rulers-panel', '.rulers-panel .rw-row'],
  ] as const) {
    await page.click(`.hud-group[data-tab="${tab}"]`);
    await expect(page.locator(row).first()).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(OUT, `hud-b-${tab}.png`) });
    console.log(`window ${tab}: ${await page.locator(row).count()} rows`);
    await page.keyboard.press('Escape');
    await expect(page.locator(win)).toBeHidden();
    expect(await page.evaluate(() => document.body.classList.contains('menu-open')), 'Esc closes, never pauses').toBe(false);
  }

  // Own dossier via the portrait.
  await page.click('.hud-portrait-btn');
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(OUT, 'hud-c-dossier-self.png') });
  await page.click('.cc-close');

  // Family dossier: open House, open a family member's card from the tree.
  await page.click('.hud-group[data-panel="family"]');
  await page.waitForTimeout(900);
  await page.locator('.hud-tree-card:not(.hud-tree-you)').first().click();
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(OUT, 'hud-d-dossier-spouse.png') });
  await page.click('.cc-close');

  // Find me: should navigate somewhere (tier changes or camera moves).
  // (:not(.hud-keep) — the Your-keep button shares the style class.)
  const before = await page.evaluate(() => window.__sovereign.tier());
  await page.click('.hud-findme:not(.hud-keep)');
  await page.waitForTimeout(3500);
  const after = await page.evaluate(() => window.__sovereign.tier());
  console.log(`find-me: tier ${before} -> ${after}`);
  await page.screenshot({ path: path.join(OUT, 'hud-e-findme.png') });

  // Travel: the chip now opens the MAP PLANNER pre-aimed (journeys are
  // planned and mustered — route-plan-probe covers the road itself).
  await page.evaluate(() => window.__sovereign.goto('settlement'));
  await page.waitForTimeout(2500);
  // (:not() — the homeward/pending/follow/invite chips share the style class.)
  const chip = page.locator(
    '.hud-travel:not(.hud-homeward):not(.hud-pending):not(.hud-follow):not(.hud-invite)',
  );
  const chipShown = await chip.isVisible();
  console.log(`travel chip on remote settlement: ${chipShown}`);
  if (chipShown) {
    await page.screenshot({ path: path.join(OUT, 'hud-f-travel-chip.png') });
    await chip.click(); // opens the route dock, aimed at this settlement
    await page.waitForTimeout(2500);
    const dockShown = await page.locator('.route-dock').isVisible();
    const tierNow = await page.evaluate(() => window.__sovereign.tier());
    console.log(`route dock after chip: ${dockShown} (tier=${tierNow})`);
    await page.screenshot({ path: path.join(OUT, 'hud-g-route-dock.png') });
    if (dockShown) await page.locator('.route-dock .tp-close').click();
  }

  // Right-click context menu (presence mode: expect "Move here" on ground).
  await page.evaluate(() => window.__sovereign.goto('settlement'));
  await page.waitForTimeout(2500);
  await page.mouse.click(420, 380, { button: 'right' });
  await page.waitForTimeout(400);
  const menuVisible = await page.locator('.ctx-menu').isVisible();
  const menuText = menuVisible ? await page.locator('.ctx-menu').textContent() : '';
  console.log(`context menu: ${menuVisible} [${menuText}]`);
  if (menuVisible) await page.screenshot({ path: path.join(OUT, 'hud-i-context-menu.png') });
  await page.keyboard.press('Escape');

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'))) {
    console.log(' ', l);
  }
});
