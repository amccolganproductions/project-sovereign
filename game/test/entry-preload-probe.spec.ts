import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, collectConsole, shot } from './helpers';

/**
 * Entry-honesty + through-door continuity probe.
 *
 * 1) Entering a keep with `enteredRoomId` stands the PLAYER's wisp the very
 *    frame the scene resolves — your body never waits on the roster
 *    round-trip (the 2026-07-20 freeze left the player invisible ~3min).
 * 2) Walking into an adjacent room you could see into PROMOTES the dimmed
 *    through-door wisps in place — the same souls persist (no dispose→pop).
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test entry-preload-probe --config playwright.movement.config.ts
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

test('a body on arrival, and the kitchen watchers persist', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // ---- stage: the fort, its keep, a lively mid-morning ------------------
  // ENTRY_PROBE_MINUTE (minute of the day, default 10:15) picks another hour
  // on a world whose household is elsewhere at mid-morning.
  const atMinute = Number(process.env.ENTRY_PROBE_MINUTE ?? 10 * 60 + 15);
  const stage = await page.evaluate(async ({ api, atMinute }) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string; name: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    // Materialize the keep the way first entry does (links the Keep lot).
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const keep = lot.structure_id as string;
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (atMinute - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return { fortId: fort.id, keep };
  }, { api: API, atMinute });

  // ---- the door click, as the settlement tier does it -------------------
  const enterRes = await page.evaluate(async ({ api, fortId, keep }) => {
    const tp = await fetch(`${api}/api/dev/teleport/${fortId}`);
    const res = await fetch(`${api}/api/room/travel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room_id: keep }),
    });
    return { tp: tp.status, status: res.status, body: await res.json() };
  }, { api: API, fortId: stage.fortId, keep: stage.keep });
  console.log(`ENTER: teleport ${enterRes.tp}, travel ${enterRes.status} ${JSON.stringify(enterRes.body).slice(0, 300)}`);
  const entered = enterRes.body.room_id as string | undefined;
  expect(entered, 'the door answered with a room').toBeTruthy();

  await page.evaluate(({ keep, entered }) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id: keep, enteredRoomId: entered });
  }, { keep: stage.keep, entered });

  // The player's body exists THE MOMENT the scene resolves — before any
  // roster wait. This is the whole point of the optimistic placement.
  const bodyAtOnce = await page.evaluate(() => window.__sovereign.player.world() !== null);
  expect(bodyAtOnce, 'your wisp stands in the hall before the roster lands').toBe(true);
  await shot(page, 'entry-optimistic-body');

  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 60_000,
  });

  // ---- an adjacent open room with visible occupants ---------------------
  const adj = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const open = (r.adjacent_presence as {
      room_id: string;
      room_name: string;
      door: string;
      occupants: { id: string }[];
    }[]).find((a) => a.door === 'open' && (a.occupants?.length ?? 0) > 0);
    return open ? { roomId: open.room_id, name: open.room_name, occ: open.occupants.map((o) => o.id) } : null;
  }, API);
  test.skip(!adj, 'no open adjacent room with occupants at this hour');
  console.log(`ADJACENT: ${adj!.name} (${adj!.occ.length} visible through the door)`);

  // The through-door wisps stand in their room already.
  const thruBefore = await page.evaluate(() =>
    window.__sovereign
      .meshes()
      .filter((m) => m.enabled && /^wisp:thru:.*:core$/.test(m.name))
      .map((m) => m.name),
  );
  expect(thruBefore.length, 'souls show through the open door').toBeGreaterThan(0);
  await shot(page, 'entry-through-door-before');

  // ---- walk in: the same wisps persist (promotion, not dispose→pop) -----
  const ok = await page.evaluate((roomId) => window.__sovereignEnterRoom!(roomId), adj!.roomId);
  expect(ok, 'the walk-in succeeded').toBe(true);
  await page.waitForFunction(
    async ({ api, roomId }) => {
      const r = await (await fetch(`${api}/api/room`)).json();
      return r.player_room === roomId;
    },
    { api: API, roomId: adj!.roomId },
    { timeout: 30_000, polling: 800 },
  );
  await page.waitForTimeout(1200); // let the roster settle the room

  const after = await page.evaluate(() => ({
    thru: window.__sovereign
      .meshes()
      .filter((m) => m.enabled && /^wisp:thru:.*:core$/.test(m.name))
      .map((m) => m.name),
    live: window.__sovereign
      .meshes()
      .filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))
      .map((m) => m.name),
  }));
  // At least one promoted wisp persists under its birth name, now live —
  // and no soul stands twice (a thru mesh AND a live mesh for the same cid).
  const promoted = thruBefore.filter((n) => after.thru.includes(n));
  expect(promoted.length, 'a seen-through-the-door soul persisted the crossing').toBeGreaterThan(0);
  for (const n of after.thru) {
    const cid = n.replace(/^wisp:thru:/, '').replace(/:core$/, '');
    expect(
      after.live.some((l) => l.includes(cid)),
      `${cid} stands only once (no thru+live double)`,
    ).toBe(false);
  }
  await shot(page, 'entry-through-door-after');

  // The stale complaint must never fire anywhere in this flow.
  const stale = logs.filter((l) => l.includes('You are not in'));
  expect(stale, 'no "(You are not in …)" during real entries').toHaveLength(0);
});
