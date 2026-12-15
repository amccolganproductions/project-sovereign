import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, settleJourney, shot } from './helpers';

/**
 * No body inside the furniture. The user's screenshot: a soul standing
 * THROUGH the middle of a games table, torso out of the tabletop — because
 * the drawn prop and its stations lived in two different yaw frames
 * (InteriorTier resolves a null yaw to a wall-normal/room-centre guess for
 * the MESH, while SpotManager fell back to the raw yaw — the exact bug the
 * yawById parameter was built for and the call site never passed).
 *
 * Screenshots can't police this (a body at a table EDGE is legitimate and
 * pixels don't know the difference), so the client exposes
 * __sovereignBodies(): every live body plus any body standing >12cm inside
 * a footprint it did not claim, judged in the drawn-yaw frame.
 *
 * Staged in the KEEP both times: village houses hold only unmaterialized
 * placeholders in a fresh probe world, so their rooms prove nothing.
 *
 * NOTE: it MUTATES its world (ticks the clock). Probe worlds only.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.movement.config.ts -g "inside the furniture"
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

interface BodiesDump {
  bodies: Array<{
    id: string; x: number; y: number; z: number; pose: string;
    h: number; form: string;
    station: { id: string; kind: string; name: string } | null;
  }>;
  intrusions: Array<{
    id: string; pose: string; prop: string; assetId: string; depth: number;
    station: string | null;
  }>;
}

/** Find the fort's keep, tick the clock to hh:mm, stand in the busiest room. */
async function stageKeepAt(page: import('@playwright/test').Page, hour: number, minute: number) {
  return page.evaluate(async ({ api, hour, minute }) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[])
      .find((l) => l.type === 'Fortification')!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];

    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = String(t.time).split(':').map(Number);
    const delta = (hour * 60 + minute - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });

    let best: { id: string; name: string; n: number } | null = null;
    for (const rm of rooms) {
      await fetch(`${api}/api/dev/teleport/${rm.id}`);
      const r = await (await fetch(`${api}/api/room`)).json();
      const n = (r.npcs ?? []).length;
      if (!best || n > best.n) best = { id: rm.id, name: rm.name, n };
    }
    if (best) await fetch(`${api}/api/dev/teleport/${best.id}`);
    return { keep: lot.structure_id as string, room: best?.name ?? '?', n: best?.n ?? 0 };
  }, { api: API, hour, minute });
}

async function enterAndSettle(page: import('@playwright/test').Page, structureId: string) {
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, structureId);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined,
    { timeout: 30_000 });
  await page.waitForTimeout(3000); // the settle is 0.55s; drift lands on the tick
}

function report(tag: string, d: BodiesDump) {
  console.log(`${tag}: ${d.bodies.length} bodies, ${d.intrusions.length} intrusions`);
  for (const b of d.bodies) {
    const st = b.station ? `${b.station.kind}@${b.station.name}` : 'free';
    const h = b.h ? `${b.h.toFixed(2)}m` : '-';
    console.log(`   ${b.id.slice(0, 12).padEnd(13)} ${String(b.pose).padEnd(5)} `
      + `${String(b.form).padEnd(7)} ${st.padEnd(24)} h=${h}`);
  }
  for (const i of d.intrusions) {
    console.log(`   INTRUSION: ${i.id.slice(0, 12)} (${i.pose}, ${i.station ?? 'free'}) `
      + `${i.depth}m inside ${i.prop}`);
  }
}

async function checkAt(
  page: import('@playwright/test').Page,
  tag: string, hour: number, minute: number, snap: string,
): Promise<BodiesDump> {
  const stage = await stageKeepAt(page, hour, minute);
  console.log(`${tag}: "${stage.room}" — ${stage.n} souls`);
  await enterAndSettle(page, stage.keep);
  const dump = await page.evaluate(() => window.__sovereignBodies!());
  report(tag, dump);
  await page.evaluate(() => {
    const p = window.__sovereign.player.world();
    if (p) window.__sovereign.view(p.x, p.z, 13, 0.9);
  });
  await page.waitForTimeout(1000);
  await shot(page, snap);
  return dump;
}

test('no body inside the furniture — the hall at meal', async ({ page, request }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  // THE PLACEMENT LAW (the table through the throne): every room the run
  // touches must de-clip FULLY — a give-up warn means two furnishings still
  // interpenetrate somewhere, even if no body happens to sit there today.
  const giveUps: string[] = [];
  page.on('console', (m) => {
    if (m.type() === 'warning' && m.text().includes('de-clip gave up')) giveUps.push(m.text());
  });
  await settleJourney(request);
  await bootGame(page);

  const meal = await checkAt(page, 'MEAL 10:15', 10, 15, 'pose-intrusion-meal');
  expect(meal.bodies.length).toBeGreaterThan(3);

  console.log(errors.length ? `PAGE ERRORS: ${errors.slice(0, 4).join(' | ')}` : 'no page errors');
  expect(errors).toEqual([]);
  // THE LAW: nobody stands inside a furnishing they did not claim.
  expect(meal.intrusions).toEqual([]);
  expect(giveUps).toEqual([]);
});

test('no body inside the furniture — the small hours', async ({ page, request }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await settleJourney(request);
  await bootGame(page);

  const night = await checkAt(page, 'NIGHT 01:00', 1, 0, 'pose-intrusion-night');

  console.log(errors.length ? `PAGE ERRORS: ${errors.slice(0, 4).join(' | ')}` : 'no page errors');
  expect(errors).toEqual([]);
  expect(night.intrusions).toEqual([]);
});
