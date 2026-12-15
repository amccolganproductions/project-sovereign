import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, collectConsole, OUT, settleJourney, shot, standAt } from './helpers';
import fs from 'node:fs';
import path from 'node:path';

/**
 * M1 live smoke — the living map is the planner. Opens the route dock, aims
 * a destination by right-clicking the overworld, and expects the glowing
 * route ribbon + night stops + ETA. Non-destructive: cancels at the end.
 * Self-preps: grounded at the seat (a live trip or an away position blocks
 * planning with a retinue).
 */

test('the map plans a journey: aim, ribbon, stops, cancel', async ({ page, request }) => {
  await settleJourney(request);
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  await standAt(request, hud0.home.id);
  const logs = collectConsole(page);
  await bootGame(page);

  // Open the planner — the map becomes the picker, the dock the ledger.
  await page.evaluate(() => window.__sovereign.planTrip());
  await expect(page.locator('.route-dock')).toBeVisible({ timeout: 15_000 });
  await page.waitForFunction(() => window.__sovereign.tier() === 'overworld', undefined, {
    timeout: 15_000,
  });
  await page.waitForTimeout(2000); // terrain + pins settle
  await shot(page, 'route-1-dock-open');

  // Aim the camera at a far settlement, then right-click around it until the
  // targeting menu appears (terrain hits offer the county — equally valid).
  const world = await (await page.request.get(`${BACKEND}/api/world/overworld`)).json();
  const hud = await (await page.request.get(`${BACKEND}/api/player/hud`)).json();
  const chainIds = new Set(hud.location.chain.map((l: { id: string }) => l.id));
  const far = world.locations.find(
    (l: { id: string; type: string }) => l.type === 'Settlement' && !chainIds.has(l.id),
  );
  expect(far, 'a far settlement exists').toBeTruthy();
  await page.evaluate(
    ([x, y]) => window.__sovereign.view(x, y, 300),
    [far.x, far.y] as [number, number],
  );
  await page.waitForTimeout(1200); // camera glide

  let aimed = false;
  outer: for (let r = 0; r <= 200; r += 50) {
    for (const [dx, dy] of r === 0 ? [[0, 0]] : [[r, 0], [-r, 0], [0, r], [0, -r]]) {
      await page.mouse.click(640 + dx, 360 + dy, { button: 'right' });
      await page.waitForTimeout(150);
      const menu = page.locator('.ctx-menu');
      if (await menu.isVisible().catch(() => false)) {
        const text = (await menu.textContent()) ?? '';
        if (text.includes('Set destination')) {
          console.log(`[probe] targeting menu: ${text}`);
          await page.locator('.ctx-item', { hasText: 'Set destination' }).click();
          aimed = true;
          break outer;
        }
        await page.mouse.click(30, 200); // stray menu — dismiss, keep hunting
        await page.waitForTimeout(80);
      }
    }
  }
  expect(aimed, 'right-click set a destination').toBe(true);

  // The dock previews; the map draws the road.
  await expect(page.locator('.route-dock .tp-eta')).toBeVisible({ timeout: 25_000 });
  const meshes = await page.evaluate(() =>
    window.__sovereign.meshes().map((m: { name: string }) => m.name),
  );
  expect(meshes).toContain('plan:route');
  const stops = meshes.filter((n: string) => n.startsWith('plan:stop:'));
  console.log(`[probe] route drawn with ${stops.length} night stop(s); dest flag: ${meshes.includes('plan:dest')}`);
  expect(meshes).toContain('plan:dest');
  await shot(page, 'route-2-ribbon');

  // Traveller dots stand down while planning.
  expect(meshes.some((n: string) => n.startsWith('traveller:'))).toBe(false);

  // Swap a night on the map if the road is long enough to sleep on.
  if (stops.length > 0) {
    const swapped = await page.evaluate(() => {
      const btns = [...document.querySelectorAll('.route-dock .tp-stop-pick')];
      const mapBtn = btns.find((b) => b.textContent === '🗺') as HTMLButtonElement | undefined;
      mapBtn?.click();
      return !!mapBtn;
    });
    if (swapped) {
      await page.waitForTimeout(600);
      const altMeshes = await page.evaluate(() =>
        window.__sovereign.meshes().map((m: { name: string }) => m.name).filter((n: string) => n.startsWith('plan:alt:')),
      );
      console.log(`[probe] night alternatives on map: ${altMeshes.length}`);
      await shot(page, 'route-3-swap-night');
    }
  }

  // Cancel: the session clears, the road fades, the dock hides.
  await page.locator('.route-dock .tp-close').click();
  await expect(page.locator('.route-dock')).toBeHidden();
  await page.waitForTimeout(400);
  const after = await page.evaluate(() =>
    window.__sovereign.meshes().map((m: { name: string }) => m.name),
  );
  expect(after).not.toContain('plan:route');
  await shot(page, 'route-4-cancelled');

  fs.writeFileSync(path.join(OUT, 'route-console.log'), logs.join('\n'));
  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror'));
  console.log(`[probe] console errors: ${errors.length}`);
  for (const e of errors.slice(0, 5)) console.log('  ', e);
});
