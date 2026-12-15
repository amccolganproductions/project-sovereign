import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Castle visual probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test castle-probe
 * Screenshots the walkable castle grounds from two angles, then the Norman
 * keep interior floor by floor.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('castle grounds and the norman keep', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);

  // Fortifications are first-class overworld locations — grab one directly.
  // (Scanning county members is fragile: the DB carries stale memberless
  // duplicate County rows that type-filtered scans surface first.)
  const fort = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const f = (world.locations as { id: string; name: string; type: string }[]).find(
      (l) => l.type === 'Fortification',
    );
    return f ? { id: f.id, name: f.name } : null;
  });
  expect(fort, 'a fortification exists').toBeTruthy();
  console.log(`CASTLE: ${fort!.name} (${fort!.id})`);

  // The walkable grounds.
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), fort!.id);
  await page.waitForTimeout(2800);
  await page.screenshot({ path: path.join(OUT, 'castle-a-grounds.png') });
  const cam = await page.evaluate(() => window.__sovereign.camera());
  const t = cam?.target ?? [50, 0, 50];
  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [t[0], t[2], (cam?.radius ?? 90) * 0.8, Math.PI / 2] as [number, number, number, number],
  );
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(OUT, 'castle-b-grounds-north.png') });

  // The keep: materialize its lot, then walk the floors.
  const keepId = await page.evaluate(async (id) => {
    const api = 'http://127.0.0.1:8000';
    const s = await (await fetch(`${api}/api/world/settlement/${id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    if (idx < 0) return null;
    const lot = await (await fetch(`${api}/api/world/settlement/${id}/lot/${idx}`)).json();
    return lot.structure_id as string;
  }, fort!.id);
  expect(keepId, 'keep lot materializes').toBeTruthy();

  // Data-level assertions: the hall is the entrance floor, the gaol is the
  // cellar, and the barred gate carries a backend-authored facing.
  const building = await page.evaluate(async (id) => {
    const api = 'http://127.0.0.1:8000';
    return await (await fetch(`${api}/api/world/building/${id}`)).json();
  }, keepId!);
  type ProbeRoom = { id: string; name: string; z_level: number };
  const bRooms = building.rooms as ProbeRoom[];
  const entranceRoom = bRooms.find((r) => r.id === building.entrances?.[0]?.room);
  // Tower keeps enter at the Great Hall; quadrangles through the Gate Passage; walled castles at Outer Gate.
  expect(['Great Hall', 'Gate Passage', 'Outer Gate'], 'front door opens at the entrance room').toContain(
    entranceRoom?.name,
  );
  expect(entranceRoom?.z_level, 'the entrance is the ground floor').toBe(0);
  const gaol = bRooms.find((r) => r.name === 'Gaol');
  // Tower keeps gaol in the undercroft (z -1); quadrangles in the gatehouse (z 0).
  expect([-1, 0], 'the gaol sits below or in the gatehouse').toContain(gaol?.z_level);
  const gate = (building.asset_points as { name: string; yaw?: number | null }[]).find(
    (a) => a.name === 'Prison Cell Door',
  );
  expect(typeof gate?.yaw, 'the gaol gate has a persisted facing').toBe('number');

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keepId!);
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.join(OUT, 'castle-c-keep-hall-z0.png') });
  await page.mouse.click(80, 620); // canvas focus for keyboard
  await page.keyboard.press('PageDown'); // down into the undercroft
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(OUT, 'castle-c-keep-undercroft-z-1.png') });
  for (const floor of [0, 1, 2]) {
    await page.keyboard.press('PageUp');
    await page.waitForTimeout(800);
    await page.screenshot({ path: path.join(OUT, `castle-c-keep-z${floor}.png`) });
  }

  const stats = await page.evaluate(() => window.__sovereign.stats());
  console.log('STATS:', JSON.stringify(stats));
  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors during the castle probe').toEqual([]);
});
