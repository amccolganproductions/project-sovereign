import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, OUT, bootGame } from './helpers';

/**
 * ROOM-CHURN TOUR (2026-10-04, the "rooms take seconds to pop in" report).
 *
 * The playtest of 2026-10-03 slowed as it went on: /api/room's median grew
 * from 0.5 s to 5 s over a session, because every room read, pose tick,
 * HUD read and idle pulse queued on one shared Kuzu connection and the
 * client fired a room read from many sites with no single-flight.
 *
 * This walks back and forth between neighbouring rooms WITH THE IDLE PULSE
 * RUNNING — navigator.webdriver is lifted after boot (the boot keeps its
 * automation path; the pulse gate is read on every schedule, and the first
 * walk's clock tick re-arms it) — lingering a few seconds in each, then reads
 * the server's own perf ring. It reports how many room reads the client
 * fired per leg and the server-side latency of the reads that matter.
 *
 *   $env:PROBE='1'; $env:CHURN='1'; npx playwright test room-churn-tour
 *   (CHURN_LEGS, default 20; CHURN_LINGER_MS, default 4000)
 */

test.skip(process.env.PROBE !== '1' || process.env.CHURN !== '1',
  'churn tour runs only with PROBE=1 CHURN=1 (it is long and needs the pulse)');

const API = BACKEND;
const LEGS = Number(process.env.CHURN_LEGS ?? 20);
const LINGER_MS = Number(process.env.CHURN_LINGER_MS ?? 4000);

test('room churn: a long tour with the pulse running keeps room reads fast', async ({ page }) => {
  test.setTimeout(30 * 60_000);
  const counts: Record<string, number> = { room: 0, pulse: 0, pose: 0, travel: 0 };
  // CHURN_TRACE=1: a timeline of every /api request per leg (sent/answered).
  const TRACE = process.env.CHURN_TRACE === '1';
  let legT0 = Date.now();
  if (TRACE) {
    page.on('request', (r) => {
      if (r.url().includes('/api/')) console.log(`  +${Date.now() - legT0}ms > ${r.method()} ${r.url().replace(/^.*\/api/, '/api').slice(0, 70)}`);
    });
    page.on('response', (r) => {
      if (r.url().includes('/api/')) console.log(`  +${Date.now() - legT0}ms < ${r.status()} ${r.url().replace(/^.*\/api/, '/api').slice(0, 70)}`);
    });
  }
  page.on('request', (r) => {
    const u = r.url();
    if (/\/api\/room(\?|$)/.test(u)) counts.room++;
    else if (u.includes('/api/idle/pulse')) counts.pulse++;
    else if (u.includes('/api/pose')) counts.pose++;
    else if (u.includes('/api/room/travel')) counts.travel++;
  });
  await bootGame(page);

  // The lord's keep, entered at its first room (entry-preload-probe's recipe).
  const stage = await page.evaluate(async (api) => {
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const forts = (world.locations as { id: string; type: string }[])
      .filter((l) => l.type === 'Fortification')
      .sort((a, b) => (a.id < b.id ? -1 : 1));
    const home = (hud.home?.id as string | undefined) ?? null;
    const fort = forts.find((f) => f.id === home) ?? forts[0];
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const keep = lot.structure_id as string;
    await fetch(`${api}/api/dev/teleport/${fort.id}`);
    const tr = await (await fetch(`${api}/api/room/travel`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room_id: keep }),
    })).json();
    return { keep, entered: tr.room_id as string };
  }, API);
  await page.evaluate(({ keep, entered }) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id: keep, enteredRoomId: entered });
  }, stage);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, { timeout: 90_000 });

  // Lift the automation gate: from here the household lives as it does for a player.
  await page.evaluate(() => {
    Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false, configurable: true });
  });

  // Two same-storey rooms to walk between: here, and its first peopled (or any) neighbour.
  const start = await page.evaluate(async (api) => (await (await fetch(`${api}/api/room`)).json()), API);
  const here = start.player_room as string;
  const adj = ((start.adjacent_presence ?? []) as { room_id: string; occupants?: unknown[]; preload?: unknown[] }[]);
  const there = (adj.find((a) => (a.preload?.length ?? 0) > 0) ?? adj[0])?.room_id;
  expect(there, 'the starting room has a neighbour').toBeTruthy();
  const base = { ...counts };

  const legs: { to: string; ms: number }[] = [];
  for (let i = 0; i < LEGS; i++) {
    const to = i % 2 === 0 ? there! : here;
    const t0 = Date.now();
    legT0 = t0;
    if (TRACE) console.log(`LEG ${i} -> ${to}`);
    await page.evaluate((rid) => window.__sovereignEnterRoom!(rid), to);
    if (TRACE) console.log(`LEG ${i} resolved +${Date.now() - t0}ms`);
    legs.push({ to, ms: Date.now() - t0 });
    await page.waitForTimeout(LINGER_MS);
  }

  const perf = await page.evaluate(async (api) => (await (await fetch(`${api}/api/dev/perf?n=512`)).json()), API);
  const t = perf.timings as Record<string, { n: number; p50: number; p95: number; max: number }>;
  const pick = (k: string) => t[k] ?? { n: 0, p50: 0, p95: 0, max: 0 };
  const report = {
    legs: legs.length,
    leg_ms: legs.map((l) => l.ms),
    client_requests_per_leg: Object.fromEntries(
      Object.entries(counts).map(([k, v]) => [k, +((v - (base[k] ?? 0)) / LEGS).toFixed(2)])),
    pulses_total: counts.pulse - base.pulse,
    server: {
      room: pick('/api/room'), pulse: pick('/api/idle/pulse'),
      pose: pick('/api/pose'), travel: pick('/api/room/travel'), hud: pick('/api/player/hud'),
    },
  };
  fs.mkdirSync(path.join(OUT, 'room-churn'), { recursive: true });
  fs.writeFileSync(path.join(OUT, 'room-churn', 'report.json'), JSON.stringify(report, null, 2));
  console.log('CHURN REPORT ' + JSON.stringify(report));

  expect(report.pulses_total, 'the idle pulse ran during the tour').toBeGreaterThan(0);
  expect(report.server.room.p95, 'room reads stay fast under the pulse').toBeLessThan(1500);
});
