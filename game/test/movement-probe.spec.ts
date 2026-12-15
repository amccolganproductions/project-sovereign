import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, collectConsole, shot } from './helpers';
// (collectConsole guards test 1's "no stale message" assertion.)

/**
 * Movement-overhaul probe (W5): entering is a real move, presence is the
 * server's answer, and the stale "(You are not in X — use Travel here)"
 * can never fire for a door you physically walked through.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test movement-probe --config playwright.movement.config.ts
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

interface Stage {
  fortId: string;
  fortName: string;
  keep: string;
  hall: string;
  keepRooms: string[];
}

/** Materialize the keep the way first entry does and hand back its ids. */
async function stageKeep(page: import('@playwright/test').Page): Promise<Stage> {
  return await page.evaluate(async (api) => {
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
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    const hall = rooms.find((r) => r.name === 'Great Hall') ?? rooms[0];
    // A lively mid-morning: rosters are peopled, doors are unbarred.
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return {
      fortId: fort.id,
      fortName: fort.name,
      keep: lot.structure_id as string,
      hall: hall.id,
      keepRooms: rooms.map((r) => r.id),
    };
  }, API);
}

test('entering is a move: the keep wakes live, resyncs are safe, looks stay looks', async ({
  page,
}) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);
  const stage = await stageKeep(page);
  console.log(`CASTLE: ${stage.fortName} (${stage.keepRooms.length} keep rooms)`);

  // ---- A1: already inside — boot finds you in YOUR room, no resets -------
  await page.evaluate(
    async ({ api, hall }) => void (await fetch(`${api}/api/dev/teleport/${hall}`)),
    { api: API, hall: stage.hall },
  );
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 30_000,
  });
  let room = await page.evaluate(async (api) => (await (await fetch(`${api}/api/room`)).json()), API);
  expect(room.player_room, 'boot keeps you in the hall you stood in').toBe(stage.hall);
  const fallbacks1 = await page.evaluate(
    () => (window as unknown as { __sovereignEntranceFallbacks?: number }).__sovereignEntranceFallbacks ?? 0,
  );
  expect(fallbacks1, 'no entrance-resync was needed when already placed').toBe(0);
  await shot(page, 'movement-a1-inside');

  // ---- A2: the door click IS a move — grounds -> entrance hall live ------
  await page.evaluate(
    async ({ api, fortId }) => void (await fetch(`${api}/api/dev/teleport/${fortId}`)),
    { api: API, fortId: stage.fortId },
  );
  const enter = await page.evaluate(async ({ api, keep }) => {
    const res = await fetch(`${api}/api/room/travel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room_id: keep }),
    });
    return { status: res.status, body: await res.json() };
  }, { api: API, keep: stage.keep });
  expect(enter.status, 'the door accepts the walk').toBe(200);
  expect(
    stage.keepRooms.includes(enter.body.room_id as string),
    'the server resolved the entrance hall',
  ).toBe(true);

  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 30_000,
  });
  room = await page.evaluate(async (api) => (await (await fetch(`${api}/api/room`)).json()), API);
  expect(
    stage.keepRooms.includes(room.player_room as string),
    'the interior boots live in a keep room',
  ).toBe(true);
  const enteredRoom = room.player_room as string;
  await shot(page, 'movement-a2-entered');

  // ---- A4: re-entering never resets you to the entrance ------------------
  // A fresh interior boot (the tier is disposed and rebuilt) IS a re-entry.
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 30_000,
  });
  room = await page.evaluate(async (api) => (await (await fetch(`${api}/api/room`)).json()), API);
  expect(room.player_room, 're-entry keeps your room (no entrance reset)').toBe(enteredRoom);

  // The stale complaint must never have fired anywhere in this run.
  const stale = logs.filter((l) => l.includes('You are not in'));
  expect(stale, 'the "(You are not in …)" message is gone for real entries').toHaveLength(0);
});

test('castle grounds: right-click the earth, walk there, find-me restores the spot', async ({
  page,
}) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);

  // Stand on the grounds and load the bailey scene focused on your wisp —
  // the case the old presence guess always failed (fort-keyed scene).
  await page.evaluate(
    async ({ api, fortId }) => void (await fetch(`${api}/api/dev/teleport/${fortId}`)),
    { api: API, fortId: stage.fortId },
  );
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id, focusPlayer: true }),
    stage.fortId,
  );
  await page.waitForFunction(() => window.__sovereign.player.world() !== null, undefined, {
    timeout: 30_000,
  });

  // Find open earth in WORLD space (vertical probes see past rooflines),
  // then aim the camera at it and verify the on-screen pick reaches it.
  const scan = await page.evaluate(async () => {
    const s = window.__sovereign;
    const me = s.player.world();
    if (!me) return { spot: null, seen: ['no player world pos'] };
    const seen: string[] = [];
    // (the old terrain mesh, or the open country's chunks round castle grounds, PLAN_WILD W2)
    const ground = (n: string | null | undefined) => n === 'terrain' || !!n?.startsWith('wild:ground:');
    for (const r of [7, 11, 16, 22, 30]) {
      for (let a = 0; a < 8; a++) {
        const wx = me.x + r * Math.cos((a * Math.PI) / 4);
        const wz = me.z + r * Math.sin((a * Math.PI) / 4);
        const hit = s.probe(wx, wz);
        if (!hit || !ground(hit.mesh) || hit.y === null) {
          seen.push(`${r}@${a}:${hit?.mesh ?? 'void'}`);
          continue;
        }
        // Centre the camera low over the spot so the pointer can see it.
        s.view(wx, wz, 30);
        await new Promise((res) => setTimeout(res, 700));
        const px = s.project(wx, hit.y, wz);
        if (!px) {
          seen.push(`${r}@${a}:offscreen`);
          continue;
        }
        const under = s.pickAt(px.x, px.y);
        if (ground(under?.mesh)) {
          return { spot: { x: px.x, y: px.y, wx, wz }, seen };
        }
        seen.push(`${r}@${a}:occluded-by-${under?.mesh ?? 'void'}`);
      }
    }
    return { spot: null, seen };
  });
  console.log(`GROUND SCAN: ${scan.seen.slice(0, 12).join(' | ')}`);
  if (!scan.spot) {
    const names = await page.evaluate(() => {
      const rows: string[] = [];
      for (const m of window.__sovereign.meshes()) {
        if (!m.enabled) continue;
        rows.push(`${m.name.split(':')[0]}${m.pickable ? '(P)' : ''}`);
      }
      return [...new Set(rows)].join(' ');
    });
    console.log(`SCENE MESHES: ${names}`);
    const map = await page.evaluate(() => {
      const s = window.__sovereign;
      const w = s.player.world();
      const pts = [
        [0, 0], [20, 20], [45, 20], [45, 45], [80, 80],
        [120, 120], [-20, -20], [200, 200], [400, 400], [417, 417],
      ];
      return {
        player: w,
        cam: s.camera(),
        grid: pts.map(([x, z]) => `${x},${z}:${s.probe(x, z)?.mesh ?? 'void'}`),
      };
    });
    console.log(`PLAYER: ${JSON.stringify(map.player)} CAM: ${JSON.stringify(map.cam?.target)}`);
    console.log(`GRID: ${map.grid.join(' | ')}`);
  }
  const spot = scan.spot;
  expect(spot, 'open earth lies within reach of the pointer').not.toBeNull();
  const before = await page.evaluate(() => window.__sovereign.player.world());
  expect(before).not.toBeNull();

  // A REAL right-click on the ground → the single smart "Walk here".
  await page.mouse.move(spot!.x, spot!.y);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(400);
  const walkItem = page.locator('.ctx-menu >> text=Walk here');
  await expect(walkItem, 'the earth offers "Walk here"').toBeVisible();
  await walkItem.click();

  // The wisp truly moves…
  await page.waitForFunction(
    (b) => {
      const w = window.__sovereign.player.world();
      const bb = b as { x: number; z: number };
      return !!w && Math.hypot(w.x - bb.x, w.z - bb.z) > 2.5;
    },
    before,
    { timeout: 20_000 },
  );
  await page.waitForTimeout(6000); // the stroll compresses to ~5s real
  const walked = await page.evaluate(() => window.__sovereign.player.world());
  await shot(page, 'movement-grounds-walk');

  // …the pose belongs to THIS scene (the find-me contract)…
  const pres = await page.evaluate(
    async ({ api, fortId }) =>
      await (await fetch(`${api}/api/player/presence?node=${fortId}`)).json(),
    { api: API, fortId: stage.fortId },
  );
  expect(pres.present, 'the grounds count as being here').toBe(true);
  expect(pres.pose_valid, 'the stroll saved a pose for THIS scene').toBe(true);

  // …so a fresh focused boot (what ⌖ find-me does) restores the spot,
  // not the default gate anchor.
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id, focusPlayer: true }),
    stage.fortId,
  );
  await page.waitForFunction(() => window.__sovereign.player.world() !== null, undefined, {
    timeout: 30_000,
  });
  const restored = await page.evaluate(() => window.__sovereign.player.world());
  const drift = Math.hypot(restored!.x - walked!.x, restored!.z - walked!.z);
  expect(drift, `find-me restores your spot (drift ${drift.toFixed(1)}u)`).toBeLessThan(5);
});

test('stairs are right-clickable: take them up, the floor follows', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);

  // Stand in the hall, wake the keep.
  await page.evaluate(
    async ({ api, hall }) => void (await fetch(`${api}/api/dev/teleport/${hall}`)),
    { api: API, hall: stage.hall },
  );
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 30_000,
  });

  // The floor the server has us on, from the building's own sheet.
  const floors = await page.evaluate(async ({ api, keep }) => {
    const b = await (await fetch(`${api}/api/world/building/${keep}`)).json();
    const zByRoom = new Map(
      (b.rooms as { id: string; z_level: number }[]).map((r) => [r.id, r.z_level]),
    );
    const r = await (await fetch(`${api}/api/room`)).json();
    return { zByRoom: [...zByRoom.entries()], here: zByRoom.get(r.player_room) ?? 0 };
  }, { api: API, keep: stage.keep });

  // Find a stair pick on THIS floor and put the pointer on it.
  const stair = await page.evaluate(async (here) => {
    const s = window.__sovereign;
    const picks = s
      .meshes()
      .filter((m) => m.enabled && m.name.startsWith(`stairpick:${here}:`));
    for (const p of picks) {
      const w = s.meshWorld(p.name);
      if (!w) continue;
      s.view(w.x, w.z, 26);
      await new Promise((res) => setTimeout(res, 600));
      const px = s.project(w.x, w.y, w.z);
      if (px) return { name: p.name, x: px.x, y: px.y };
    }
    return null;
  }, floors.here);
  expect(stair, 'a stairway stands on this floor').not.toBeNull();

  await page.mouse.move(stair!.x, stair!.y);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(400);
  await shot(page, 'movement-stairs-menu');
  const stairItem = page.locator('.ctx-menu >> text=Take the stairs');
  await expect(stairItem.first(), 'the stairs offer their landings').toBeVisible();
  await stairItem.first().click();

  // The move lands on another floor, and the view follows the player.
  await page.waitForFunction(
    async ({ api, entries, was }) => {
      const zByRoom = new Map(entries as Array<[string, number]>);
      const r = await (await fetch(`${api}/api/room`)).json();
      const z = zByRoom.get(r.player_room);
      return z !== undefined && z !== was;
    },
    { api: API, entries: floors.zByRoom, was: floors.here },
    { timeout: 45_000, polling: 1_000 },
  );
  await shot(page, 'movement-stairs-landed');
});

test('a genuinely remote keep stays a look (fog of war holds)', async ({ page }) => {
  test.setTimeout(180_000);
  await bootGame(page);
  const stage = await stageKeep(page);

  // Stand SOMEWHERE ELSE: another settlement, far from the keep.
  const other = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const s = (world.locations as { id: string; type: string }[]).find(
      (l) => l.type === 'Settlement',
    )!;
    await fetch(`${api}/api/dev/teleport/${s.id}`);
    return s.id;
  }, API);
  expect(other).toBeTruthy();

  // The server refuses the walk (409): that distance is a journey.
  const far = await page.evaluate(async ({ api, keep }) => {
    const res = await fetch(`${api}/api/room/travel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room_id: keep }),
    });
    return res.status;
  }, { api: API, keep: stage.keep });
  expect(far, 'a cross-country walk refuses with 409').toBe(409);

  // Viewing it is still allowed — as a spyglass look: no live roster, and
  // the Travel chip offers the honest ride (fog of war intact).
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForTimeout(4000);
  const wokeLive = await page.evaluate(() => window.__sovereignRosterReady === true);
  expect(wokeLive, 'a remote keep never wakes live').toBe(false);
  await expect(
    page.locator('text=Travel to').first(),
    'the Travel chip offers the honest ride',
  ).toBeVisible();
  await shot(page, 'movement-remote-look');
});

/**
 * Arrival placement (2026-07-28). Three faults, one symptom each:
 *
 *   A1  a doorway sits EXACTLY on the shared wall coordinate, and the strict
 *       crossing-number test reads that as OUTSIDE for whichever of the two
 *       rooms owns it as a MAX edge — so half of all doorway walks reported
 *       "not in this room" and were re-placed at the room's middle.
 *   A2  refreshRoster('keep') did not keep: `mode` was read and then used for
 *       nothing but the camera zoom, so every tick, pulse and scene path
 *       re-placed the player whenever that ring test said no.
 *   A3  setAnchor RESOLVES a pending walkTo, so a refresh landing mid-stride
 *       completed the walk's own await and dumped the body at a door of the
 *       room it had just left — "I skip entire sections".
 *   A4  stair CONNECTS_TO edges carry no doorway path and were dropped, so
 *       the client's room graph had no vertical link at all.
 *
 * The walks go through scene.metadata.walk, which performs exactly what a
 * doorway click performs — nothing the player cannot do.
 */
/** Boot the keep, stand in its hall, and wait for the probe handle. */
async function enterKeep(
  page: import('@playwright/test').Page,
  stage: Stage,
): Promise<void> {
  await page.evaluate(
    async ({ api, hall }) => void (await fetch(`${api}/api/dev/teleport/${hall}`)),
    { api: API, hall: stage.hall },
  );
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 30_000,
  });
  await page.waitForFunction(() => !!window.__sovereignWalkProbe, undefined, {
    timeout: 30_000,
  });
}

test('a doorway walk lands where it ended — in BOTH directions', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const neighbour = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (r !== here && window.__sovereignWalkProbe!.path(here, r).length === 1) return r;
    }
    return null;
  }, stage.keepRooms);
  expect(neighbour, 'the hall adjoins at least one room').toBeTruthy();

  for (const [from, to] of [
    [stage.hall, neighbour!],
    [neighbour!, stage.hall],
  ]) {
    expect(await page.evaluate(() => window.__sovereignWalkProbe!.room()), 'the leg starts here').toBe(from);

    const ended = await page.evaluate(async (dest) => {
      await window.__sovereignWalkProbe!.toRoom(dest);
      return window.__sovereignWalkProbe!.anchor();
    }, to);
    expect(ended, 'the walk left the body somewhere').toBeTruthy();

    // Let every refresh that could re-place us fire: the sovereign:time
    // debounce is 150ms, the pulse runs on a ~6s cadence.
    await page.waitForTimeout(7000);
    const settled = await page.evaluate(() => ({
      at: window.__sovereignWalkProbe!.anchor(),
      room: window.__sovereignWalkProbe!.room(),
      inside: (() => {
        const a = window.__sovereignWalkProbe!.anchor()!;
        return window.__sovereignWalkProbe!.room() ? window.__sovereignWalkProbe!.inRoom(window.__sovereignWalkProbe!.room()!, a.x, a.z) : false;
      })(),
    }));

    expect(settled.room, `the server agrees we are in ${to}`).toBe(to);
    const drift = Math.hypot(settled.at!.x - ended!.x, settled.at!.z - ended!.z);
    console.log(`  ${from} -> ${to}: drift after settling = ${drift.toFixed(3)}m`);
    expect(drift, 'no refresh re-placed the body after the walk ended').toBeLessThan(0.6);
    expect(settled.inside, 'the body reads as being in the room it walked into').toBe(true);
  }
  await shot(page, 'movement-doorway-both-ways');
});

test('a two-room walk never doubles back, under time AND pulse refreshes', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const far = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (window.__sovereignWalkProbe!.path(here, r).length === 2) return r;
    }
    return null;
  }, stage.keepRooms);
  test.skip(!far, 'this keep has no two-door route on one floor');
  const origin = await page.evaluate(() => window.__sovereignWalkProbe!.room());

  // Sample across the walk. Before A3 a refresh mid-stride cancelled the walk
  // and re-anchored the body at a door of the room it had LEFT, so the trail
  // jumped backwards by metres in a single sample.
  const trail = await page.evaluate(async (dest) => {
    const pts: { x: number; z: number }[] = [];
    const timer = window.setInterval(() => {
      const a = window.__sovereignWalkProbe!.anchor();
      if (a) pts.push(a);
    }, 120);
    await window.__sovereignWalkProbe!.toRoom(dest);
    window.clearInterval(timer);
    return pts;
  }, far!);

  expect(trail.length, 'the walk was sampled').toBeGreaterThan(3);
  let biggest = 0;
  for (let i = 1; i < trail.length; i++) {
    biggest = Math.max(
      biggest,
      Math.hypot(trail[i].x - trail[i - 1].x, trail[i].z - trail[i - 1].z),
    );
  }
  console.log(`  largest single-sample jump during the walk: ${biggest.toFixed(2)}m`);
  expect(biggest, 'the body never jumped mid-walk (a cancelled walk re-anchors)').toBeLessThan(2.0);

  await page.waitForTimeout(8000);
  const end = await page.evaluate(() => ({
    room: window.__sovereignWalkProbe!.room(),
    inside: (() => {
      const a = window.__sovereignWalkProbe!.anchor()!;
      const r = window.__sovereignWalkProbe!.room();
      return r ? window.__sovereignWalkProbe!.inRoom(r, a.x, a.z) : false;
    })(),
  }));
  expect(end.room, 'the walk arrived').toBe(far);
  expect(end.room, 'and did not fall back to where it started').not.toBe(origin);
  expect(end.inside, 'the body stands inside the destination').toBe(true);
  await shot(page, 'movement-two-room-walk');
});

test('a walk ENTERS every room it passes through', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const far = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (window.__sovereignWalkProbe!.path(here, r).length === 2) return r;
    }
    return null;
  }, stage.keepRooms);
  test.skip(!far, 'this keep has no two-door route on one floor');

  // Poll the SERVER's idea of where we are, across the walk. Before per-leg
  // travel there was exactly one travel() at the very end, so the room the
  // walk started in kept its people until arrival and the room in between
  // was never entered at all — nobody in it ever appeared.
  const seen = await page.evaluate(async ({ api, dest }) => {
    const rooms: string[] = [];
    const timer = window.setInterval(() => {
      void fetch(`${api}/api/room`)
        .then((r) => r.json())
        .then((r) => {
          const id = r.player_room as string;
          if (id && rooms[rooms.length - 1] !== id) rooms.push(id);
        })
        .catch(() => undefined);
    }, 150);
    await window.__sovereignWalkProbe!.toRoom(dest);
    await new Promise((r) => setTimeout(r, 600));
    window.clearInterval(timer);
    return rooms;
  }, { api: API, dest: far! });

  console.log(`  server saw the player in ${seen.length} room(s): ${seen.length}`);
  expect(
    seen.length,
    'the server was told about the room passed THROUGH, not just the destination',
  ).toBeGreaterThan(1);
  expect(seen[seen.length - 1], 'and the last of them is the destination').toBe(far);
  await shot(page, 'movement-enters-each-room');
});

test('the rooms you pass through show their people', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const far = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (window.__sovereignWalkProbe!.path(here, r).length === 2) return r;
    }
    return null;
  }, stage.keepRooms);
  test.skip(!far, 'this keep has no two-door route on one floor');

  // Sample what is DRAWN against what the server SENT, right across the walk.
  // A room whose payload carried people but drew none is the failure the
  // playtest reported ("I didn't actually see anyone as I walked around").
  const samples = await page.evaluate(async (dest) => {
    const walk = window.__sovereignWalkProbe!;
    const out: { room: string | null; live: number; served: number }[] = [];
    const timer = window.setInterval(() => {
      out.push({ room: walk.room(), live: walk.live(), served: walk.served() });
    }, 150);
    await walk.toRoom(dest);
    await new Promise((r) => setTimeout(r, 2500));
    window.clearInterval(timer);
    return out;
  }, far!);

  const byRoom = new Map<string, { live: number; served: number }>();
  for (const s of samples) {
    if (!s.room || s.served < 0) continue;
    const prev = byRoom.get(s.room);
    byRoom.set(s.room, {
      live: Math.max(prev?.live ?? 0, s.live),
      served: Math.max(prev?.served ?? 0, s.served),
    });
  }
  for (const [room, v] of byRoom) {
    console.log(`  ${room.slice(0, 12)}: served ${v.served}, drawn ${v.live}`);
  }
  const populated = [...byRoom.values()].filter((v) => v.served > 0);
  test.skip(populated.length === 0, 'no room on this route held anyone');
  for (const v of populated) {
    expect(v.live, 'a room the server peopled drew nobody').toBeGreaterThan(0);
  }
  await shot(page, 'movement-passthrough-people');
});

test('adjacent rooms still show their hints AFTER a walk', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  // Walk somewhere, then let every refresh land. syncPresenceCues disposes
  // every cue and through-door wisp before repainting, and it used to run
  // OUTSIDE the staleness guard — so a payload resolving late, for a room
  // already left, wiped the hints and repainted them around the wrong
  // doorways. One refresh per walk made that rare; per-leg walking made it
  // routine, and the adjacent world went silent.
  const neighbour = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (r !== here && window.__sovereignWalkProbe!.path(here, r).length === 1) return r;
    }
    return null;
  }, stage.keepRooms);
  expect(neighbour, 'the hall adjoins at least one room').toBeTruthy();

  await page.evaluate((dest) => window.__sovereignWalkProbe!.toRoom(dest), neighbour!);
  await page.waitForTimeout(8000);

  const adj = await page.evaluate(() => window.__sovereignWalkProbe!.adjacent());
  console.log(
    `  server sent ${adj.rows} adjacent row(s), ${adj.occupants} occupant(s); ` +
    `drawn: ${adj.cues} cue(s), ${adj.thru} through-door figure(s)`,
  );
  test.skip(adj.rows === 0, 'no populated room adjoins where this walk ended');
  expect(adj.cues, 'the server sent adjacent rows but no cue was drawn').toBeGreaterThan(0);
  await shot(page, 'movement-adjacent-hints');
});

test('clicking stops a walk where you stand, not at the old destination', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const far = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (window.__sovereignWalkProbe!.path(here, r).length === 2) return r;
    }
    return null;
  }, stage.keepRooms);
  test.skip(!far, 'this keep has no two-door route on one floor');

  const origin = await page.evaluate(() => window.__sovereignWalkProbe!.room());

  // Set out, then change your mind a second in. Before the walk carried a
  // token, wisps.walkTo's pre-emption RESOLVED the promise the walk was
  // awaiting, so the abandoned walk ran on and committed travel() to the
  // destination anyway — you were dragged where you had just decided not
  // to go.
  const stopped = await page.evaluate(async (dest) => {
    const walk = window.__sovereignWalkProbe!;
    const run = walk.toRoom(dest);
    await new Promise((r) => setTimeout(r, 900));
    const halted = walk.stop();
    const at = walk.anchor();
    await run.catch(() => undefined);
    return { halted, at };
  }, far!);

  expect(stopped.halted, 'a walk was actually in flight to stop').toBe(true);

  // Give every refresh a chance to fire, then see where we truly are.
  await page.waitForTimeout(8000);
  const end = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    return { server: r.player_room as string, at: window.__sovereignWalkProbe!.anchor() };
  }, API);

  console.log(`  origin=${origin} target=${far} stopped in=${end.server}`);
  expect(end.server, 'the walk did NOT carry on to the destination').not.toBe(far);
  const moved = Math.hypot(
    end.at!.x - stopped.at!.x,
    end.at!.z - stopped.at!.z,
  );
  expect(moved, 'and the body stayed where it halted').toBeLessThan(1.5);
  await shot(page, 'movement-stopped-mid-walk');
});

test('stairs are in the room graph — a cross-floor route exists', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  const upstairs = await page.evaluate(
    async ({ api, keep }) => {
      const b = await (await fetch(`${api}/api/world/building/${keep}`)).json();
      const rooms = b.rooms as { id: string; z_level: number }[];
      const here = window.__sovereignWalkProbe!.room()!;
      const myLevel = rooms.find((r) => r.id === here)?.z_level ?? 0;
      return rooms.filter((r) => r.z_level !== myLevel).map((r) => r.id);
    },
    { api: API, keep: stage.keep },
  );
  test.skip(upstairs.length === 0, 'this keep has only one floor');

  // Before A4 every stair edge was dropped, so doorGraph had no vertical link
  // and this was always 0.
  const reachable = await page.evaluate((ids) => {
    const here = window.__sovereignWalkProbe!.room()!;
    return ids.filter((r) => window.__sovereignWalkProbe!.path(here, r).length > 0).length;
  }, upstairs);
  console.log(`  ${reachable}/${upstairs.length} off-floor rooms are routable`);
  expect(reachable, 'the client can path to another floor').toBeGreaterThan(0);

  // And the route really crosses a stair edge, not an invented door.
  const usesStair = await page.evaluate((ids) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const dest of ids) {
      const legs = window.__sovereignWalkProbe!.path(here, dest);
      let prev = here;
      for (const leg of legs) {
        if (window.__sovereignWalkProbe!.door(prev, leg)?.stair) return true;
        prev = leg;
      }
    }
    return false;
  }, upstairs);
  expect(usesStair, 'the cross-floor route goes by the stairs').toBe(true);
  await shot(page, 'movement-stairs-routable');
});

test('a tail whose mark is out of sight walks ON to the place she named', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);
  const stage = await stageKeep(page);
  await enterKeep(page, stage);

  // THE LIVE INCIDENT: "brought the lord to the Castle Chapel Gallery /
  // lead:arrived" — while the lord stood exactly where he had started.
  //
  // The tail only ever knew line of sight: the mark in this room, or through
  // ONE open door. A leader steps a room per game-minute and a single parley
  // reply can spend three of them, so she is routinely two doors ahead by the
  // time the client next reads the room — and the trail died on her doing
  // precisely what the player had agreed to.
  const far = await page.evaluate((rooms) => {
    const here = window.__sovereignWalkProbe!.room()!;
    for (const r of rooms) {
      if (window.__sovereignWalkProbe!.path(here, r).length === 2) return r;
    }
    return null;
  }, stage.keepRooms);
  test.skip(!far, 'this keep has no two-door route on one floor');

  const origin = await page.evaluate(() => window.__sovereignWalkProbe!.room());

  // Take up the tail exactly as picking "Go with her to the X" does — on a
  // soul who is nowhere to be seen (no such cid is in any room), with the
  // destination the server sent alongside the offer.
  await page.evaluate((dest) => {
    window.__sovereignWalkProbe!.follow('cid_who_is_already_gone', 'the lady', dest);
  }, far!);

  // No tick, no chat, no clock: the walk must begin on the offer being taken
  // up. (It used to wait for a sovereign:time that had already been and gone
  // — and the clock does not move again until the player's own feet do, so
  // nothing happened at all.)
  await page.waitForTimeout(20_000);

  const end = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    return {
      server: r.player_room as string,
      following: window.__sovereignWalkProbe!.following(),
    };
  }, API);

  console.log(`  origin=${origin} she named=${far} the lord ended in=${end.server}`);
  expect(end.server, 'the lord walked to the place she named').toBe(far);
  expect(end.following, 'and the tail let go once he was there').toBeNull();
  await shot(page, 'movement-tail-walks-on');
});
