import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, settleJourney, shot } from './helpers';

/**
 * The bodies as they actually render in a room — the one thing neither the
 * look-dev bench nor the backend probes can show.
 *
 * The bench builds a figure alone on black at a fixed distance; the probes
 * prove the ledger. Neither can answer the questions this epic is actually
 * about: does a hall of grounded people read as a hall of people, is a
 * seated soul ON the bench the prompt says they are, and does the dorter at
 * one in the morning look like somewhere anyone is sleeping.
 *
 * NOTE: it MUTATES its world (it speaks to a few souls). Probe worlds only.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.movement.config.ts -g "in the live room"
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

/** One soul as the room payload describes them — the shape crosses the
 *  page.evaluate boundary as plain JSON, so it is declared here. */
interface StagedNpc {
  id: string;
  name: string;
  met: boolean;
  posture: string | null;
  activity: string | null;
  pose: {
    station_id: string | null;
    kind: string | null;
    furniture_name: string | null;
    source: string;
  } | null;
}

/** Walk the world down to a keep and stand in its busiest room at `hhmm`. */
async function stageKeep(page: import('@playwright/test').Page, hour: number, minute: number) {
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

    // Stand where the most bodies are — an empty room proves nothing.
    let best: { id: string; name: string; n: number } | null = null;
    for (const rm of rooms) {
      await fetch(`${api}/api/dev/teleport/${rm.id}`);
      const r = await (await fetch(`${api}/api/room`)).json();
      const n = (r.npcs ?? []).length;
      if (!best || n > best.n) best = { id: rm.id, name: rm.name, n };
    }
    if (best) await fetch(`${api}/api/dev/teleport/${best.id}`);

    // A couple of acquaintances, so the room shows dyed cloth beside grey.
    const here = await (await fetch(`${api}/api/room`)).json();
    for (const n of (here.npcs ?? []).slice(0, 3)) {
      await post('/api/chat', { message: 'Well met.', to_npc: n.id });
      await post('/api/parley/leave', {});
    }
    const room = await (await fetch(`${api}/api/room`)).json();
    return {
      keep: lot.structure_id as string,
      room: best?.name ?? '?',
      npcs: (room.npcs ?? []).map((x: Record<string, unknown>) => ({
        id: x.id as string, name: x.name as string, met: x.met as boolean,
        posture: x.posture as string | null,
        activity: x.activity as string | null,
        pose: x.pose as {
          station_id: string | null; kind: string | null;
          furniture_name: string | null; source: string;
        } | null,
      })),
      playerPose: room.player?.pose ?? null,
      furniture: (room.furniture ?? []).length,
    };
  }, { api: API, hour, minute });
}

async function enterAndSettle(page: import('@playwright/test').Page, keep: string) {
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined,
    { timeout: 30_000 });
  // The settle is 0.55s; give the poses time to fold and the aura to resolve.
  await page.waitForTimeout(3000);
}

test('bodies in the live room — a hall at mealtime', async ({ page, request }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  // A lord on the road is not seated indoors; settle the ride before we
  // teleport him, or the trip is stranded and the room is empty.
  await settleJourney(request);
  await bootGame(page);

  const stage = await stageKeep(page, 10, 15);
  console.log(`HALL: "${stage.room}" — ${stage.npcs.length} souls, ${stage.furniture} furnishings`);

  const bound = (stage.npcs as StagedNpc[]).filter((n) => n.pose?.station_id);
  console.log(`BOUND: ${bound.length} of ${stage.npcs.length} are on a named furnishing`);
  for (const n of bound.slice(0, 8)) {
    console.log(`   ${String(n.name).padEnd(24)} ${String(n.pose!.kind).padEnd(6)} `
      + `${n.pose!.furniture_name} [${n.pose!.source}]`);
  }

  // THE WIRE LAW, in a real hall: the server names a real furnishing for
  // each soul, and never the same seat twice.
  const seats = bound.map((n) => n.pose!.station_id);
  expect(new Set(seats).size).toBe(seats.length);
  for (const n of bound) expect(n.pose!.furniture_name).toBeTruthy();
  // Every soul carries a binding of some kind, even if it is 'free'.
  for (const n of stage.npcs as StagedNpc[]) expect(n.pose).toBeTruthy();
  // The player ships one now too — they never used to.
  expect(stage.playerPose).toBeTruthy();

  await enterAndSettle(page, stage.keep);

  // DID THE CLIENT HONOUR THE BINDING? The server naming a chair is only half
  // the fix; the station has to exist on the client under the same id, or
  // claimById quietly returns null and the body falls through to the floor
  // spiral — which looks exactly like the bug this epic set out to kill.
  const honoured = await page.evaluate((want: string[]) => {
    const meshes = window.__sovereign.meshes().map((m) => m.name);
    const stations = new Set(
      meshes.filter((n) => n.startsWith('station:')).map((n) => n.slice(8)));
    return {
      clientStations: stations.size,
      matched: want.filter((w) => stations.has(w)).length,
      missing: want.filter((w) => !stations.has(w)).slice(0, 4),
      sample: [...stations].slice(0, 4),
    };
  }, bound.map((n) => n.pose!.station_id as string));
  console.log(`HONOURED: ${honoured.matched}/${bound.length} server stations exist on the client `
    + `(client has ${honoured.clientStations})`);
  if (honoured.missing.length) {
    console.log(`   MISSING: ${honoured.missing.join(', ')}`);
    console.log(`   client sample: ${honoured.sample.join(', ')}`);
  }

  // Wide: the whole room, which is where "a hall of people" either reads or
  // does not.
  await page.evaluate(() => {
    const p = window.__sovereign.player.world();
    if (p) window.__sovereign.view(p.x, p.z, 14, 0.9);
  });
  await page.waitForTimeout(1200);
  await shot(page, 'pose-ingame-hall-wide');

  // Close: one body, at the angle the game actually looks from.
  const aimed = await page.evaluate(() => {
    const names = window.__sovereign.meshes()
      .filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))
      .map((m) => m.name);
    if (!names[0]) return null;
    const p = window.__sovereign.meshWorld(names[0]);
    if (!p) return null;
    window.__sovereign.view(p.x, p.z, 5, 0.75);
    return { count: names.length };
  });
  console.log(`AIMED: ${aimed ? `${aimed.count} bodies` : 'none'}`);
  await page.waitForTimeout(1200);
  await shot(page, 'pose-ingame-hall-close');

  console.log(errors.length ? `PAGE ERRORS: ${errors.slice(0, 4).join(' | ')}` : 'no page errors');
  expect(errors).toEqual([]);
});

test('bodies in the live room — the small hours', async ({ page, request }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await settleJourney(request);
  await bootGame(page);

  const stage = await stageKeep(page, 1, 0);
  console.log(`NIGHT: "${stage.room}" — ${stage.npcs.length} souls`);
  const abed = (stage.npcs as StagedNpc[]).filter((n) => n.pose?.kind === 'rest');
  console.log(`ABED: ${abed.length}`);
  for (const n of abed.slice(0, 6)) {
    console.log(`   ${String(n.name).padEnd(24)} on ${n.pose!.furniture_name}`);
  }
  // Whoever is lying down is lying on a REAL bed, not on the idea of one.
  for (const n of abed) expect(n.pose!.furniture_name).toBeTruthy();

  await enterAndSettle(page, stage.keep);
  await page.evaluate(() => {
    const p = window.__sovereign.player.world();
    if (p) window.__sovereign.view(p.x, p.z, 12, 0.85);
  });
  await page.waitForTimeout(1200);
  await shot(page, 'pose-ingame-night');

  console.log(errors.length ? `PAGE ERRORS: ${errors.slice(0, 4).join(' | ')}` : 'no page errors');
  expect(errors).toEqual([]);
});
