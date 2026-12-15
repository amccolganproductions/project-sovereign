import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, OUT, bootGame, collectConsole, settleJourney, shot, standAt } from './helpers';

/**
 * Live smoke for the right-click building menu + "The road home" chip.
 * Needs the player standing in a settlement AWAY from their home fort and
 * NOT on the road — the spec preps that itself (settles any stray journey,
 * then stands the player at a far settlement via the dev hook), so it no
 * longer depends on what the previous run left behind.
 */

/** Right-click a grid of screen points until the building menu appears. */
async function findBuildingMenu(
  page: import('@playwright/test').Page,
  marker: string,
): Promise<boolean> {
  for (let y = 220; y <= 620; y += 80) {
    for (let x = 260; x <= 1060; x += 80) {
      await page.mouse.click(x, y, { button: 'right' });
      await page.waitForTimeout(120);
      const menu = page.locator('.ctx-menu');
      if (await menu.isVisible().catch(() => false)) {
        const text = (await menu.textContent()) ?? '';
        if (text.includes(marker)) return true;
        // Some other menu (wisp/terrain) â€” dismiss and keep sweeping.
        await page.mouse.click(30, 120);
        await page.waitForTimeout(80);
      }
    }
  }
  return false;
}

test('buildings answer on right-click; the road home opens the planner', async ({ page, request }) => {
  // The run died on the config's 90s TEST budget, not on the 15s veil wait (the
  // report says 'Test timeout of 90000ms exceeded', and the page snapshot shows the
  // building card already open). The two right-click grid sweeps plus two scene
  // builds legitimately run past 90s on SwiftShader, so give the test room.
  test.setTimeout(240_000);
  // --- Self-prep: grounded, standing in a settlement away from home ---
  await settleJourney(request);
  const world0 = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  const chain0 = new Set(hud0.location.chain.map((l: { id: string }) => l.id));
  const spot = world0.locations.find(
    (l: { id: string; type: string }) => l.type === 'Settlement' && !chain0.has(l.id),
  );
  expect(spot, 'a settlement away from home exists').toBeTruthy();
  await standAt(request, spot.id);

  const logs = collectConsole(page);
  await bootGame(page);

  // --- Where the player now stands (their village) + a far settlement ---
  const hud = await (await page.request.get(`${BACKEND}/api/player/hud`)).json();
  const chain: { id: string; type: string; name: string }[] = hud.location.chain;
  const here = chain.find((l) => ['Village', 'Settlement'].includes(l.type));
  expect(here, 'player should stand in a settlement').toBeTruthy();
  expect(hud.journey, 'player must not be on the road').toBeNull();
  expect(hud.home, 'player should hold a keep').toBeTruthy();

  const world = await (await page.request.get(`${BACKEND}/api/world/overworld`)).json();
  const chainIds = new Set(chain.map((l) => l.id));
  const far = world.locations.find(
    (l: { id: string; type: string }) => l.type === 'Settlement' && !chainIds.has(l.id),
  );
  expect(far, 'a far settlement exists').toBeTruthy();

  // --- 1. The road home lives in the satchel's map now ---
  await page.locator('.satchel-button, .hud-group[data-tab="satchel"]').first().click();
  await expect(page.locator('.char-card-veil')).toBeVisible({ timeout: 15_000 });
  await shot(page, 'return-1-satchel');
  const unfold = page.locator('.cc-action', { hasText: 'Unfold the map' });
  await expect(unfold, 'the satchel holds a map').toBeVisible({ timeout: 10_000 });
  await unfold.click();
  await expect(page.locator('.route-dock')).toBeVisible({ timeout: 15_000 });
  const title = await page.locator('.route-dock .tp-title').textContent();
  console.log(`[probe] map unfolds to: ${title}`);
  await shot(page, 'return-2-road-home-dock');
  await page.locator('.route-dock .tp-close').click();

  // --- 2. Presence mode: the building menu walks and enters ---
  await page.evaluate(
    ([id]) => window.__sovereign.goto('settlement', { id }),
    [here!.id],
  );
  await page.waitForTimeout(2500); // scene build + presence boot
  await shot(page, 'return-3-village');
  const found = await findBuildingMenu(page, 'About this place');
  expect(found, 'building right-click menu found in presence mode').toBe(true);
  const menuText = (await page.locator('.ctx-menu').textContent()) ?? '';
  console.log(`[probe] presence building menu: ${menuText}`);
  expect(menuText).toContain('Enter');
  await shot(page, 'return-4-building-menu');
  // "About this place" opens the card.
  await page.locator('.ctx-item', { hasText: 'About this place' }).click();
  await expect(page.locator('.char-card-veil')).toBeVisible({ timeout: 15_000 });
  await shot(page, 'return-5-building-card');
  await page.mouse.click(15, 15); // the veil edge closes the card
  await page.waitForTimeout(300);

  // Left-click on a building must NOT change tier (the old tap-to-enter).
  const tierBefore = await page.evaluate(() => window.__sovereign.tier?.() ?? 'settlement');
  await page.mouse.click(640, 400); // somewhere central; building or not, no enter
  await page.waitForTimeout(800);
  const tierAfter = await page.evaluate(() => window.__sovereign.tier?.() ?? 'settlement');
  expect(tierAfter).toBe(tierBefore);

  // --- 3. Spyglass mode: look inside / plan travel ---
  await page.evaluate(
    ([id]) => window.__sovereign.goto('settlement', { id }),
    [far!.id],
  );
  await page.waitForTimeout(3500); // lazy layout generation on first visit
  await shot(page, 'return-6-spyglass');
  const foundFar = await findBuildingMenu(page, 'About this place');
  expect(foundFar, 'building right-click menu found in spyglass mode').toBe(true);
  const farMenu = (await page.locator('.ctx-menu').textContent()) ?? '';
  console.log(`[probe] spyglass building menu: ${farMenu}`);
  expect(farMenu).toContain('Look inside');
  expect(farMenu).toContain('Plan travel here');
  await shot(page, 'return-7-spyglass-menu');
  await page.locator('.ctx-item', { hasText: 'Plan travel here' }).click();
  await expect(page.locator('.route-dock')).toBeVisible({ timeout: 15_000 });
  await expect(page.locator('.route-dock .tp-title')).toHaveText('Plan a Journey');
  // The dock previews the pre-aimed destination (ribbon draws on the map).
  await expect(page.locator('.route-dock .tp-eta')).toBeVisible({ timeout: 25_000 });
  await shot(page, 'return-8-plan-travel-here');
  await page.locator('.route-dock .tp-close').click();

  fs.writeFileSync(path.join(OUT, 'return-console.log'), logs.join('\n'));
});


