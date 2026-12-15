import { test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Tier-4 visual iteration probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test tier4-probe
 * Screenshots the interior from four compass angles (wall cutaway), plus
 * the upper floor (wisps at their bedroom). Skipped in normal walks.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('interior from all sides and floors', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);

  await page.evaluate(() => window.__sovereign.goto('interior'));
  await page.waitForTimeout(2500); // roster attempt + rig settle

  const cam = await page.evaluate(() => window.__sovereign.camera());
  const target = cam?.target ?? [0, 0, 0];
  const radius = cam?.radius ?? 14;

  const angles: [string, number][] = [
    ['a-south', -Math.PI / 2],
    ['b-east', 0],
    ['c-north', Math.PI / 2],
    ['d-west', Math.PI],
  ];
  for (const [name, alpha] of angles) {
    await page.evaluate(
      ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
      [target[0], target[2], radius, alpha] as [number, number, number, number],
    );
    await page.waitForTimeout(1400);
    await page.screenshot({ path: path.join(OUT, `tier4-${name}.png`) });
  }

  // Upper floor, if the house has one (click dead space first: the canvas
  // needs focus before Babylon sees keyboard events).
  await page.mouse.click(80, 640);
  await page.keyboard.press('PageUp');
  await page.waitForTimeout(700);
  await page.screenshot({ path: path.join(OUT, 'tier4-e-floor2.png') });

  // A prop-dense trade building, materialized FRESH through the lazy-lot
  // endpoint so it carries the current generator's furnishings.
  const tradeId = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const cities = (world.locations as { id: string; name: string; type: string }[]).filter(
      (l) => l.type === 'Settlement' && /City/.test(l.name),
    );
    const layouts: { id: string; lots: { name: string; structure_id: string }[] }[] = [];
    for (const c of cities.slice(0, 8)) {
      const s = await (await fetch(`${api}/api/world/settlement/${c.id}`)).json();
      layouts.push({ id: c.id, lots: s.layout.buildings });
    }
    for (const re of [/tavern/i, /small house/i, /./]) {
      for (const { id, lots } of layouts) {
        const idx = lots.findIndex((b) => !b.structure_id && re.test(b.name));
        if (idx >= 0) {
          const lot = await (await fetch(`${api}/api/world/settlement/${id}/lot/${idx}`)).json();
          return lot.structure_id as string;
        }
      }
    }
    return null;
  });
  if (tradeId) {
    await page.evaluate((id) => window.__sovereign.goto('interior', { id }), tradeId);
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(OUT, 'tier4-f-trade.png') });
    const cam2 = await page.evaluate(() => window.__sovereign.camera());
    const t2 = cam2?.target ?? [0, 0, 0];
    await page.evaluate(
      ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
      [t2[0], t2[2], (cam2?.radius ?? 14) * 0.75, Math.PI / 4] as [number, number, number, number],
    );
    await page.waitForTimeout(1400);
    await page.screenshot({ path: path.join(OUT, 'tier4-g-trade-close.png') });
  }

  const stats = await page.evaluate(() => window.__sovereign.stats());
  console.log('STATS:', JSON.stringify(stats));
  console.log('CONSOLE (errors/warnings):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'))) {
    console.log(' ', l);
  }
});
