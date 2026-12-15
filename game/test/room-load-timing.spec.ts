import { expect, test } from '@playwright/test';
import { BACKEND, bootGame } from './helpers';

/**
 * The ≤1s room-load SLA, measured from the CLIENT — the "enter a room and the
 * characters load" case the player feels (regression guard for the 2026-07-24
 * fix that took the blocking NPC-scene/intro LLM off the room-entry path).
 * Each iteration re-enters the keep fresh (a full scene build + roster read,
 * the heaviest load path, no walk-animation to conflate the number) and times:
 *   • body    — your wisp stands (optimistic placement, should be ~instant)
 *   • chars   — the first live NPC wisp renders (characters appear)
 *   • ready   — __sovereignRosterReady: the roster landed, you can act
 * Proves the blocking NPC-scene/intro LLM is off the room-entry path.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8000'
 *   npx playwright test room-load-timing --config playwright.reuse8000.config.ts
 */
test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

test('entering a room loads its characters in under one second', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);

  const stage = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const keep = lot.structure_id as string;
    const post = (p: string, body: unknown) =>
      fetch(api + p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return { fortId: fort.id, keep };
  }, API);

  const results: { i: number; body: number; chars: number; ready: number; wisps: number }[] = [];
  for (let i = 0; i < 6; i++) {
    // Stand outside, then enter the keep — the settlement-tier door click.
    await page.evaluate(async ({ api, fortId, keep }) => {
      await fetch(`${api}/api/dev/teleport/${fortId}`);
      await fetch(`${api}/api/room/travel`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ room_id: keep }),
      });
    }, { api: API, fortId: stage.fortId, keep: stage.keep });
    const entered = await page.evaluate(async (api) =>
      (await (await fetch(`${api}/api/room`)).json()).player_room as string, API);

    const timing = await page.evaluate(async ({ keep, entered }) => {
      const liveCount = () =>
        window.__sovereign.meshes().filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name)).length;
      window.__sovereignRosterReady = false;
      const t0 = performance.now();
      void window.__sovereign.goto('interior', { id: keep, enteredRoomId: entered });
      let body = -1, chars = -1;
      while (performance.now() - t0 < 8000) {
        if (body < 0 && window.__sovereign.player.world() !== null) body = performance.now() - t0;
        if (chars < 0 && liveCount() > 0) chars = performance.now() - t0;
        // Read through a widening cast: the `= false` seed above narrows the
        // property to `false`, so a bare `=== true` reads as unreachable.
        if ((window.__sovereignRosterReady as boolean | undefined) && chars >= 0) break;
        await new Promise((r) => requestAnimationFrame(() => r(null)));
      }
      return { body, chars, ready: performance.now() - t0, wisps: liveCount() };
    }, { keep: stage.keep, entered });

    results.push({ i, body: Math.round(timing.body), chars: Math.round(timing.chars), ready: Math.round(timing.ready), wisps: timing.wisps });
    console.log(`entry ${i}: body ${Math.round(timing.body)}ms, characters ${Math.round(timing.chars)}ms, actionable ${Math.round(timing.ready)}ms (${timing.wisps} wisps)`);

    // Step back out so the next iteration is a fresh build.
    await page.evaluate((settlement) => window.__sovereign.goto('settlement', { id: settlement }), stage.fortId);
    await page.waitForTimeout(400);
  }

  const warm = results.slice(1); // first entry pays one-time scene/nav warmup
  const maxReady = Math.max(...warm.map((r) => r.ready));
  const maxChars = Math.max(...warm.map((r) => r.chars));
  console.log(`\nSLA (warm entries): slowest characters-appear ${maxChars}ms, slowest actionable ${maxReady}ms (target < 1000ms)`);
  expect(warm.every((r) => r.wisps > 0), 'characters rendered on every entry').toBe(true);
  expect(maxReady, 'every room becomes actionable within one second').toBeLessThan(1000);
});
