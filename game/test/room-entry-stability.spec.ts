import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, OUT, bootGame, collectConsole } from './helpers';

/**
 * ROOM-ENTRY STABILITY (the room-entry epic).
 *
 * The user's ask: "entering a room shows the people in the room in the right
 * place as soon as the player crosses the threshold … when entering rooms,
 * everyone either wobbles violently or suddenly moves around as they try to
 * find their starting location."
 *
 * A short tour, room to room on one storey (up to ROOM_ENTRY_LEGS legs,
 * default 3; each leg the first peopled neighbour by room id, so every build
 * walks the same tour on the same world). Every body in the scene is sampled
 * on EVERY frame from the moment the leg's travel is sent until ~3 s after
 * the walk has settled. Each body is read through its probe accessor
 * (wisps.ts `wispProbe`: the PLACED anchor, the held yaw, the pose and its
 * vertical set-down) — never the root, which carries the idle drift and
 * breath on purpose.
 *
 * Asserts, for every soul the room's own read lists at the end of a leg
 * (the lord's own party excepted — they walk in at his heels):
 *   1. it is present (drawn) no later than one frame after the leg's travel
 *      returns — or before it, at the threshold;
 *   2. from the frame it appears, it never moves more than 5 cm, turns more
 *      than 5°, or sinks/rises more than 5 cm (a posture easing in) — unless
 *      its station binding changed between the preload and the room's read.
 *
 * navigator.webdriver stops the client pulse, so pulse-driven drift is not
 * exercised here; what is, is placement at entry and its stability across
 * the refreshes the walk itself triggers (threshold, /api/pose ticks, the
 * settle read).
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8016'
 *   npx playwright test room-entry-stability --config <a config on your vite port>
 *   (ROOM_ENTRY_LABEL names the JSON + PNGs under test/out/room-entry/.)
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;
const LABEL = process.env.ROOM_ENTRY_LABEL ?? 'run';
const DIR = path.join(OUT, 'room-entry', LABEL);
const FRAME_MS = 50;      // "one frame", generously: headless frames run 16-40 ms
const MOVE_M = 0.05;
const TURN_DEG = 5;

type Sample = { t: number; x: number; y: number; z: number; yaw: number; pose: string; bias: number };
type Pick = {
  from: string; roomId: string; name: string; door?: string; cue: string;
  preloaded: number; bind: Record<string, string | null>; party: string[];
};
type ReState = {
  on: boolean; travelSent: number; travelBack: number; frames: number;
  samples: Record<string, Sample[]>;
};

test('room to room: everyone in place at the threshold, and nobody moves', async ({ page }) => {
  test.setTimeout(600_000);
  fs.mkdirSync(DIR, { recursive: true });
  const logs = collectConsole(page);
  await bootGame(page);

  // ---- stage: the fort, its keep, the household at dinner (entry-preload-probe's recipe)
  const stage = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const forts = (world.locations as { id: string; type: string }[])
      .filter((l) => l.type === 'Fortification')
      .sort((a, b) => (a.id < b.id ? -1 : 1));
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const home = (hud.home?.id as string | undefined) ?? null;
    const fort = forts.find((f) => f.id === home) ?? forts[0];
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const keep = lot.structure_id as string;
    const post = (p: string, body: unknown) =>
      fetch(api + p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (12 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    await fetch(`${api}/api/dev/teleport/${fort.id}`);
    const tr = await (await post('/api/room/travel', { room_id: keep })).json();
    const b = await (await fetch(`${api}/api/world/building/${keep}`)).json();
    const z: Record<string, number> = {};
    for (const r of b.rooms ?? []) z[r.id] = r.z_level ?? 0;
    return { keep, entered: tr.room_id as string, z };
  }, API);
  await page.evaluate(({ keep, entered }) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id: keep, enteredRoomId: entered });
  }, stage);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, { timeout: 90_000 });
  await page.waitForTimeout(2500);

  // ---- the sampler: every body, every frame; the travel call timestamped
  await page.evaluate(() => {
    const st = { travelSent: 0, travelBack: 0, frames: 0, samples: {} as Record<string, unknown[]>, on: false };
    (window as unknown as { __re: unknown }).__re = st;
    const of = window.fetch.bind(window);
    window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const travel = st.on && url.includes('/api/room/travel');
      if (travel && !st.travelSent) st.travelSent = performance.now();
      const res = await of(input, init);
      if (travel && !st.travelBack) st.travelBack = performance.now();
      return res;
    }) as typeof window.fetch;
    const scene = (window.__sovereign as unknown as {
      scene: () => {
        transformNodes: { name: string; metadata: unknown }[];
        onAfterRenderObservable: { add: (f: () => void) => void };
      };
    }).scene();
    scene.onAfterRenderObservable.add(() => {
      if (!st.on) return;
      const t = performance.now();
      st.frames++;
      for (const n of scene.transformNodes) {
        const m = /^wisp:(?:live|thru):(.+)$/.exec(n.name);
        if (!m) continue;
        const probe = (n.metadata as { wispProbe?: () => Record<string, number | string | boolean> } | null)
          ?.wispProbe;
        if (!probe) continue;
        const p = probe();
        if (!p.enabled) continue;
        (st.samples[m[1]] ??= []).push({ t, x: p.x, y: p.y, z: p.z, yaw: p.yaw, pose: p.pose, bias: p.bias });
      }
    });
  });

  const LEGS = Number(process.env.ROOM_ENTRY_LEGS ?? 3);
  const visited: string[] = [];
  const legs: unknown[] = [];
  const failures: string[] = [];
  for (let leg = 0; leg < LEGS; leg++) {
    // ---- a same-storey neighbour with people in it, chosen the same way on any build
    const pick: Pick | null = await page.evaluate(async ({ api, z, visited }) => {
      const r = await (await fetch(`${api}/api/room`)).json();
      const here = r.player_room as string;
      const rows = (r.adjacent_presence as {
        room_id: string; room_name: string; cue: string; door?: string;
        via_room?: string | null; hops?: number;
        preload?: { id: string; pose?: { station_id?: string | null } | null }[] | null;
      }[])
        .filter((a) => !a.via_room && a.cue !== 'none' && a.door !== 'locked' && a.door !== 'barred'
          && !visited.includes(a.room_id) && (z[a.room_id] ?? 0) === (z[here] ?? 0))
        // The busiest first (voices, then movement, then sleepers), ties by id.
        .sort((a, b) => {
          const rank = (c: string) => (c === 'voices' ? 0 : c === 'movement' ? 1 : 2);
          return rank(a.cue) - rank(b.cue) || (a.room_id < b.room_id ? -1 : 1);
        });
      const a = rows[0];
      if (!a) return null;
      // Who already stands with him: his party walks in at his heels and is
      // placed by the follow logic, not by the room he enters.
      const party = (r.npcs as { id: string }[]).map((n) => n.id);
      const bind: Record<string, string | null> = {};
      for (const p of a.preload ?? []) bind[p.id] = p.pose?.station_id ?? null;
      return { from: here, roomId: a.room_id, name: a.room_name, door: a.door, cue: a.cue,
               preloaded: (a.preload ?? []).length, bind, party };
    }, { api: API, z: stage.z, visited });
    if (!pick) break;
    // The tour never re-enters a room it entered, but may walk back into
    // the room it started in (from a side room, that is often the hall).
    visited.push(pick.roomId);
    if (process.env.ROOM_ENTRY_CLOSE === '1' && pick.door === 'open') {
      // A CLOSED door's room: nothing is drawn through the wood, so every
      // body must be BUILT at the threshold. Shut it, and let the room re-read.
      await page.evaluate(async ({ api, roomId }) => {
        await fetch(`${api}/api/act`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ act: 'close_door', door_to: roomId }),
        });
        window.dispatchEvent(new Event('sovereign:dismiss'));
      }, { api: API, roomId: pick.roomId });
      await page.waitForTimeout(3000);
      pick.door = 'closed (by the spec)';
    }
    console.log(`LEG ${leg}: ENTER ${pick.name} (${pick.roomId}) door=${pick.door} cue=${pick.cue} preload=${pick.preloaded}`);
    const legDir = path.join(DIR, `leg${leg}-${pick.name.replace(/[^\w]+/g, '_')}`);
    fs.mkdirSync(legDir, { recursive: true });
    await page.evaluate(() => {
      const st = (window as unknown as { __re: ReState }).__re;
      st.travelSent = 0;
      st.travelBack = 0;
      st.frames = 0;
      st.samples = {};
      st.on = true;
    });

    // ---- walk in, shooting the crossing as it happens
    await page.evaluate((roomId) => {
      (window as unknown as { __reWalk?: Promise<boolean> }).__reWalk = window.__sovereignEnterRoom!(roomId);
    }, pick.roomId);
    await page.waitForFunction(() => (window as unknown as { __re: ReState }).__re.travelSent > 0,
      undefined, { timeout: 60_000, polling: 'raf' });
    const shots: [string, number][] = [
      ['0-threshold', 0], ['1-150ms', 150], ['2-700ms', 700], ['3-1500ms', 1500], ['4-3000ms', 3000],
    ];
    const t0 = Date.now();
    for (const [name, at] of shots) {
      const wait = at - (Date.now() - t0);
      if (wait > 0) await page.waitForTimeout(wait);
      await page.screenshot({ path: path.join(legDir, `${name}.png`) });
    }
    await page.evaluate(() => (window as unknown as { __reWalk: Promise<boolean> }).__reWalk);
    await page.waitForTimeout(3000);

    const res = await page.evaluate(async (api) => {
      const st = (window as unknown as { __re: ReState }).__re;
      st.on = false;
      const r = await (await fetch(`${api}/api/room`)).json();
      return {
        travelSent: st.travelSent, travelBack: st.travelBack, frames: st.frames, samples: st.samples,
        room: r.player_room as string,
        npcs: (r.npcs as { id: string; name: string; pose?: { station_id?: string | null } | null }[])
          .map((n) => ({ id: n.id, name: n.name, station: n.pose?.station_id ?? null })),
        stats: (window as unknown as { __sovereignEntryStats?: unknown[] }).__sovereignEntryStats?.slice(-1) ?? null,
      };
    }, API);
    if (res.room !== pick.roomId) failures.push(`leg ${leg}: the walk ended in ${res.room}, not ${pick.roomId}`);

    const report = res.npcs.filter((n) => !pick.party.includes(n.id)).map((n) => {
      const s = res.samples[n.id] ?? [];
      const first = s.find((x) => x.t >= res.travelSent) ?? s[0];
      const appear = first ? first.t - res.travelBack : null;
      let move = 0;
      let turn = 0;
      let sink = 0;
      const poses = new Set<string>();
      if (first) {
        for (const x of s) {
          if (x.t < first.t) continue;
          move = Math.max(move, Math.hypot(x.x - first.x, x.z - first.z));
          let d = x.yaw - first.yaw;
          while (d > Math.PI) d -= 2 * Math.PI;
          while (d < -Math.PI) d += 2 * Math.PI;
          turn = Math.max(turn, Math.abs(d));
          sink = Math.max(sink, Math.abs(x.bias - first.bias));
          poses.add(x.pose);
        }
      }
      const preBind = n.id in pick.bind ? pick.bind[n.id] : undefined;
      const bindingChanged = preBind !== undefined && preBind !== n.station;
      // The trajectory, thinned to the frames where something changed.
      const track: string[] = [];
      let last: Sample | null = null;
      for (const x of s) {
        if (last && Math.hypot(x.x - last.x, x.z - last.z) < 0.01 && Math.abs(x.yaw - last.yaw) < 0.02
            && Math.abs(x.bias - last.bias) < 0.01 && x.pose === last.pose) continue;
        track.push(`${Math.round(x.t - res.travelBack)}ms (${x.x.toFixed(2)},${x.z.toFixed(2)}) `
          + `yaw ${x.yaw.toFixed(2)} ${x.pose} ${x.bias.toFixed(2)}`);
        last = x;
      }
      return {
        id: n.id, name: n.name, appearMs: appear === null ? null : Math.round(appear),
        moveM: +move.toFixed(3), turnDeg: +((turn * 180) / Math.PI).toFixed(1), sinkM: +sink.toFixed(3),
        poses: [...poses], preloaded: preBind !== undefined, bindingChanged, track: track.slice(0, 40),
      };
    });
    legs.push({ leg, room: pick, travelMs: Math.round(res.travelBack - res.travelSent), frames: res.frames,
                entryStats: res.stats, souls: report });
    for (const s of report) {
      if (s.appearMs === null) {
        failures.push(`leg ${leg} ${s.name}: never drawn`);
        continue;
      }
      if (s.appearMs > FRAME_MS) failures.push(`leg ${leg} ${s.name}: drawn ${s.appearMs} ms after the travel returned`);
      if (s.bindingChanged) continue;
      if (s.moveM > MOVE_M) failures.push(`leg ${leg} ${s.name}: moved ${s.moveM} m`);
      if (s.turnDeg > TURN_DEG) failures.push(`leg ${leg} ${s.name}: turned ${s.turnDeg} deg`);
      if (s.sinkM > MOVE_M) failures.push(`leg ${leg} ${s.name}: settled ${s.sinkM} m in view`);
    }
  }
  const summary = { label: LABEL, legs, failures };
  fs.writeFileSync(path.join(DIR, 'report.json'), JSON.stringify(summary, null, 2));
  fs.writeFileSync(path.join(DIR, 'console.log'), logs.join('\n'));
  console.log(`FAILURES ${failures.length}\n${failures.join('\n')}`);
  expect(legs.length, 'at least one peopled room was entered').toBeGreaterThan(0);
  expect(failures, 'every soul in place at the threshold, and still').toEqual([]);
});
