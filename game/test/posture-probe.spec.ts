import { expect, test } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT } from './helpers';

/**
 * Posture probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test posture-probe
 * Stands the player in the Great Hall at the midday board (the ruler-branch
 * dining window, 12-14) and checks the plumbing the dialogue prompt relies
 * on: /api/room carries a server-computed `posture` for every soul, diners
 * carry 'seat', and the client renders the hall without errors while
 * preferring that stance. The prompt WORDING is pinned by the backend
 * probe (backend/db/posture_probe.py); this spec pins the wire.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the hall knows who sits at the board', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  const setup = await page.evaluate(async (api) => {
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
    // Tick to 10:15 — the dinner sitting, when the household staff fill
    // the hall ("Dining in the hall") and must carry posture 'seat'.
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return { keep: lot.structure_id as string, fort: fort.name };
  }, BACKEND);

  console.log(`CASTLE: ${setup.fort}`);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4500);
  await page.screenshot({ path: path.join(OUT, 'posture-hall-midday.png') });

  const room = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    return (r.npcs ?? []).map(
      (n: { name: string; activity?: string | null; posture?: string | null }) => ({
        name: n.name,
        activity: n.activity ?? null,
        posture: n.posture ?? null,
      }),
    );
  }, BACKEND);

  const diners = room.filter((n: { activity: string | null }) =>
    /dining|supper|at table|breaking their fast/i.test(n.activity ?? ''),
  );
  console.log(
    'ROOM:',
    room.map((n: { name: string; activity: string | null; posture: string | null }) =>
      `${n.name} [${n.activity ?? '—'} → ${n.posture ?? '—'}]`,
    ).join('; '),
  );
  expect(diners.length, 'someone dines in the hall at the sitting').toBeGreaterThan(0);
  for (const d of diners) {
    expect(d.posture, `${d.name} dines seated`).toBe('seat');
  }
  // The wire never invents a stance: no activity, no posture.
  for (const n of room) {
    if (!n.activity) expect(n.posture, `${n.name} idle ⇒ stanceless`).toBeNull();
  }

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
