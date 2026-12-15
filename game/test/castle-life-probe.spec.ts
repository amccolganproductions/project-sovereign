import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Castle life probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test castle-life-probe
 * Stands the player in their castle's Great Hall, ticks the clock to the
 * dinner sitting, and screenshots the living scene: the household at table.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the living castle at dinner', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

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
    const lot = await (
      await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)
    ).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[]).find(
      (r) => r.name === 'Great Hall',
    )!;
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return { keep: lot.structure_id as string, fort: fort.name };
  });

  console.log(`CASTLE: ${setup.fort}`);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4500);
  await page.screenshot({ path: path.join(OUT, 'castle-life-dinner.png') });

  const roster = await page.evaluate(async () => {
    const r = await (await fetch('http://127.0.0.1:8000/api/room')).json();
    return (r.npcs ?? []).length as number;
  });
  console.log(`DINNER ROSTER: ${roster}`);
  // The room law (max 20 souls in a room at any given time — sittings and
  // overflow handle the rest) makes >25 impossible BY DESIGN; a full hall
  // now means "at or near the cap", not "the whole household at once".
  expect(roster, 'the hall is busy at dinner').toBeGreaterThan(10);
  expect(roster, 'no room outgrows the law (max 20)').toBeLessThanOrEqual(20);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
