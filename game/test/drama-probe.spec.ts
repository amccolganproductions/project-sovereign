import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Drama probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test drama-probe
 * Proves the player-facing drama rails in the real client: living-castle
 * ticks (ambient chatter channel live), a forced walk-in scene with choice
 * chips, the Rumours panel, and an evidence glint — all with zero console
 * errors. The mechanical truth behind these surfaces is asserted headlessly
 * in backend/db/drama_probe.py and the HTTP surface test.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('drama surfaces: scene, chips, rumours, glint', async ({ page }) => {
  test.setTimeout(420_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // ---- stand in the hall at a talkative hour --------------------------
  const setup = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string; name: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json();
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    const hall = rooms.find((r) => r.name === 'Great Hall')!;
    const other = rooms.find((r) => /wardrobe|stable|cellar|buttery/i.test(r.name)) ?? rooms[1];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return {
      keep: lot.structure_id as string,
      fort: fort.name,
      hall: hall.id,
      other: { id: other.id, name: other.name },
    };
  });
  console.log(`CASTLE: ${setup.fort}; scene room: ${setup.other.name}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4500);

  // A couple of UI ticks: chats run, the ambient channel gets its chances.
  for (let i = 0; i < 3; i++) {
    await page.evaluate(() => window.__sovereign.tick());
    await page.waitForTimeout(1800);
  }
  await page.screenshot({ path: path.join(OUT, 'drama-dinner-ticks.png') });

  // ---- Rumours panel ---------------------------------------------------
  await page.keyboard.press('u');
  await page.waitForTimeout(900);
  await page.screenshot({ path: path.join(OUT, 'drama-rumours-panel.png') });
  const panelTitle = await page
    .locator('.hud-panel-title, .hud-panel h3, .hud-panel-head')
    .first()
    .textContent()
    .catch(() => null);
  console.log(`RUMOURS PANEL TITLE: ${panelTitle ?? '(selector fallback)'}`);
  await page.keyboard.press('u');

  // ---- forced walk-in: tryst in the wardrobe ---------------------------
  // Secret-beat cast hide from anyone who hasn't spotted them (the sneak
  // rails): a teleport skips the entry roll, so the probe earns its sight
  // through the dev hook — 'seen' grants vision without toggling a sneak.
  const forced = await page.evaluate(async (roomId) => {
    const r = await (
      await fetch(`http://127.0.0.1:8000/api/dev/force_beat/tryst/${roomId}`)
    ).json();
    for (const cid of (r.cast_ids as string[]) ?? []) {
      await fetch(`http://127.0.0.1:8000/api/dev/sneak/${cid}/seen`);
    }
    await fetch(`http://127.0.0.1:8000/api/dev/teleport/${roomId}`);
    return r;
  }, setup.other.id);
  expect(forced.ok, 'force_beat staged').toBe(true);

  // Re-enter so the boot path serves the scene.
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4500);
  const chips = page.locator('.dlg-chips .dlg-chip');
  await expect(chips.first(), 'choice chips visible').toBeVisible({ timeout: 15_000 });
  const chipLabels = await chips.allTextContents();
  console.log(`SCENE CHIPS: ${chipLabels.join(' | ')}`);
  expect(chipLabels.some((c) => /confront/i.test(c))).toBe(true);
  expect(chipLabels.some((c) => /slip away/i.test(c))).toBe(true);
  await page.screenshot({ path: path.join(OUT, 'drama-walkin-scene.png') });

  // Slip away: non-committal by construction.
  await chips.filter({ hasText: /slip away/i }).click();
  await page.waitForTimeout(800);

  // ---- evidence glint ---------------------------------------------------
  const glint = await page.evaluate(async (roomId) => {
    const api = 'http://127.0.0.1:8000';
    await fetch(`${api}/api/dev/force_beat/drunk_cellar/${roomId}`);
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    await post('/api/tick', { minutes: 120 }); // window passes; item minted
    await fetch(`${api}/api/dev/teleport/${roomId}`);
    const r = await (await fetch(`${api}/api/room`)).json();
    return { items: (r.room_items ?? []).length as number };
  }, setup.other.id);
  console.log(`ROOM ITEMS: ${glint.items}`);
  expect(glint.items, 'evidence item lies in the room').toBeGreaterThan(0);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4000);
  await page.screenshot({ path: path.join(OUT, 'drama-evidence-glint.png') });

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
