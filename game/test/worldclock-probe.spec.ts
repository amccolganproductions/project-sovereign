import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, settleJourney, shot } from './helpers';

/**
 * The world clock, in a real browser: minutes are spent WHILE you walk, the
 * walk is billed by the path it actually took, and between minutes the room
 * genuinely stops.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test worldclock-probe --config playwright.movement.config.ts
 *
 * Note: the idle pulse is OFF under navigator.webdriver (InteriorTier), which
 * is exactly what makes "standing still costs nothing" cleanly assertable —
 * nothing else in the world can move the clock behind our backs.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

interface Stage {
  keep: string;
  hall: string;
  rooms: { id: string; name: string }[];
  staged_time: string;
}

async function stageKeep(page: import('@playwright/test').Page): Promise<Stage> {
  return await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    const hall = rooms.find((r) => r.name === 'Great Hall') ?? rooms[0];
    // Mid-morning: peopled rosters, unbarred doors. The suite shares one world,
    // so whatever ran before may have left the clock at midnight — normalize,
    // then CHECK it landed and report, rather than assuming (it did not, once,
    // and the night keep quietly failed a check that had nothing to do with
    // the night).
    let t = await (await post('/api/tick', { minutes: 1 })).json();
    for (let i = 0; i < 3; i++) {
      const [hh, mm] = String(t.time).split(':').map(Number);
      const now = hh * 60 + mm;
      const delta = (10 * 60 + 15 - now + 1440) % 1440;
      if (delta === 0 || Number.isNaN(now)) break;
      t = await (await post('/api/tick', { minutes: delta })).json();
    }
    return {
      keep: lot.structure_id as string, hall: hall.id, rooms,
      staged_time: String(t.time),
    };
  }, API);
}

/**
 * Minute of day from the server's clock text.
 *
 * /api/room reports a 12-hour string ("10:15 AM"), so a bare split on ':'
 * yields NaN for the minute — mirror timeBus.noteClock's parse instead.
 */
const clockMin = async (page: import('@playwright/test').Page): Promise<number> =>
  await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const m = /(\d{1,2}):(\d{2})\s*(AM|PM)?/i.exec(String(r.current_time));
    if (!m) return -1;
    let h = parseInt(m[1], 10);
    const ap = m[3]?.toUpperCase();
    if (ap === 'AM') h = h % 12;
    else if (ap === 'PM') h = (h % 12) + 12;
    return ((h % 24) + 24) % 24 * 60 + parseInt(m[2], 10);
  }, API);

async function enter(page: import('@playwright/test').Page, stage: Stage): Promise<void> {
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
  await page.waitForFunction(() => !!window.__sovereignWalkMeter, undefined, { timeout: 10_000 });
}

test('walking spends minutes mid-stride, and the still world truly stops', async ({
  page,
  request,
}) => {
  test.setTimeout(300_000);
  // GROUND THE WORLD FIRST. The suite shares one backend and one world copy,
  // and a live journey left by another spec rides its autopilot in
  // 480-minute strides — seventeen hours went by inside one three-second idle
  // window, which is not a clock the player moved. settleJourney is the house
  // answer; every clock assertion below depends on it.
  await settleJourney(request);
  await bootGame(page);
  const stage = await stageKeep(page);
  console.log(`KEEP: ${stage.rooms.length} rooms, staged at ${stage.staged_time}`);
  await enter(page, stage);

  // ---- 1: standing still costs NOTHING ----------------------------------
  // Measured as a DELTA, not against the odometer's lifetime total: arriving
  // is itself a walk (the entry walks the player in from the door), and those
  // metres are legitimately billed. Let the arrival settle first.
  await page.waitForFunction(
    () => window.__sovereignWalkMeter?.moving() === false
       && window.__sovereignWalkMeter?.pending() === false,
    undefined,
    { timeout: 30_000 },
  );
  // Establish QUIESCENCE first. "The clock does not move while you stand still"
  // is only measurable from a settled baseline, and entering a keep has a tail
  // (the arrival walk's own minute, an entry beat, whatever the previous spec
  // left in flight in this shared world). Wait for two consecutive equal reads
  // before starting the window, or the baseline is a moving target — it read
  // 20:17 then 10:15 once, and the check failed on the settling, not on any
  // clock the player had moved.
  // THREE consecutive equal reads, half a second apart. One match was not
  // enough: entering can fire an entry beat (a page's hello, an approach) and
  // an NPC acting on you legitimately spends minutes, so the clock can sit
  // still for 400ms and then jump. Verified separately that the world really
  // is frozen with no actor at all — eight room reads, five idle seconds and
  // eight idle pulses all left the clock exactly where it stood.
  // Up to three attempts at a clean three-second window. Entering a keep can
  // fire an ENTRY BEAT — a page's hello, someone crossing to greet the lord —
  // and an NPC acting on you legitimately spends minutes, so one window can be
  // eaten by a real world event that has nothing to do with standing still.
  // Those beats are one-shot; the next window is quiet. What must never happen
  // is time passing with nobody acting at all, and that is what a clean window
  // proves. (Verified separately with no client in the loop: eight room reads,
  // five idle seconds and eight idle pulses left the clock exactly where it
  // stood — the world really is frozen when nothing acts.)
  let idleBefore = -1;
  let idleAfter = -1;
  let idleWalk = 0;
  let clean = false;
  for (let attempt = 0; attempt < 3 && !clean; attempt++) {
    let stable = 0;
    idleBefore = await clockMin(page);
    for (let i = 0; i < 30 && stable < 2; i++) {
      await page.waitForTimeout(500);
      const again = await clockMin(page);
      stable = again === idleBefore ? stable + 1 : 0;
      idleBefore = again;
    }
    const m0 = await page.evaluate(() => window.__sovereignWalkMeter!.metres());
    await page.waitForTimeout(3000);
    idleAfter = await clockMin(page);
    const m1 = await page.evaluate(() => window.__sovereignWalkMeter!.metres());
    idleWalk = m1 - m0;
    clean = idleAfter === idleBefore;
    console.log(
      `IDLE attempt ${attempt + 1}: clock ${idleBefore} -> ${idleAfter}, ` +
      `odometer +${idleWalk.toFixed(4)}m over 3s (lifetime ${m1.toFixed(2)}m)` +
      (clean ? '' : ' — something acted; retrying'),
    );
  }
  expect(idleBefore, 'the clock parsed').toBeGreaterThanOrEqual(0);
  expect(idleAfter, 'a standing player, with nobody acting, spends no time')
    .toBe(idleBefore);
  expect(idleWalk, 'and accrues no distance').toBeLessThan(0.1);

  // ---- 2: the frozen world — a still room does not mill about -----------
  const stirIdle = await page.evaluate(() => window.__sovereignBlinks!.stir());
  const drift = await page.evaluate(async () => {
    const name = window.__sovereign
      .meshes()
      .find((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))?.name;
    if (!name) return null;
    const a = window.__sovereign.meshWorld(name);
    await new Promise((r) => setTimeout(r, 700));
    const b = window.__sovereign.meshWorld(name);
    if (!a || !b) return null;
    return Math.hypot(b.x - a.x, b.y - a.y, b.z - a.z);
  });
  console.log(
    `FROZEN: stir=${stirIdle.toFixed(3)}, ` +
    `drift=${drift === null ? 'n/a (no live wisp)' : drift.toFixed(4) + 'm'}`,
  );
  expect(stirIdle, 'with the clock stopped, stir stays at full').toBeGreaterThanOrEqual(0.9);
  await shot(page, 'worldclock-1-frozen');

  // ---- 4: bodies WALK on a tick (the Blink is retired), never double-start -----
  // NOTE: it must be the CLIENT's tick, not a raw fetch to /api/tick. Only
  // the client path calls announceTimeAdvance, and it is sovereign:time that
  // debounces the roster apply which does the walking. A raw fetch moves the
  // server's clock and the screen never hears about it.
  const blinks = await page.evaluate(async () => {
    const b = window.__sovereignBlinks!;
    const started = b.started();
    await window.__sovereign.tick(45);
    // The debounce applies the roster ~150ms later; the idempotent retarget
    // (Wisp.amble) must stop a second apply from restarting a walk the first
    // began.
    await new Promise((r) => setTimeout(r, 400));
    const mid = b.started();
    const active = b.walking();
    await new Promise((r) => setTimeout(r, 1200));
    return { started, mid, active, done: b.active() };
  });
  console.log(
    `WALK: blinks ${blinks.started} -> ${blinks.mid} ` +
    `(${blinks.active} walking mid-tick), blinks in flight at the end ${blinks.done}`,
  );
  expect(blinks.mid, 'no move is ever a blink').toBe(blinks.started);
  expect(blinks.done, 'nothing is left blinking').toBe(0);

  // ---- 4b: SEE the arrival walk. The visual IS the feature, so it gets looked at
  // and not merely counted.
  //
  // A plain tick is NOT a reliable stage: souls settled at a station are held
  // by placeLive's own "leave them be" gates and correctly do not move at all,
  // so a hall of seated people walks nobody. Force an honest arrival instead —
  // bring a soul from elsewhere in the keep and they walk in through the door,
  // which is exactly the tick-driven move we want to photograph.
  const before = await page.evaluate(() => window.__sovereignBlinks!.started());
  const brought = await page.evaluate(async ({ api, keep }) => {
    const room = await (await fetch(`${api}/api/room`)).json();
    const here = new Set((room.npcs as { id: string }[]).map((n) => n.id));
    const b = await (await fetch(`${api}/api/world/building/${keep}`)).json();
    const occ = (b.occupants ?? []) as { id: string; name: string }[];
    const away = occ.find((o) => !here.has(o.id));
    if (!away) return null;
    await fetch(`${api}/api/dev/bring/${away.id}`);
    return away.name ?? away.id;
  }, { api: API, keep: stage.keep });
  console.log(`STREAK STAGE: brought ${brought ?? '(nobody spare)'} into the room`);
  // Refresh the roster WITHOUT advancing the clock. A tick would run the
  // castle pass, which re-homes the brought soul to their scheduled post
  // before /api/room is ever read — the arrival would be undone before it
  // could be seen. onTime only needs the event, not real minutes.
  void page.evaluate(() => {
    window.dispatchEvent(new CustomEvent('sovereign:time', { detail: {} }));
  });
  let caught = 0;
  for (let i = 0; i < 160; i++) {
    caught = await page.evaluate(() => window.__sovereignBlinks!.walking());
    if (caught > 0) break;
    await page.waitForTimeout(25);
  }
  // A short sequence, not one frame: a 420ms effect needs to be seen at the
  // burn, the streak's peak and the re-form to be judged at all.
  await shot(page, 'worldclock-4a-streak-burn');
  await page.waitForTimeout(90);
  await shot(page, 'worldclock-4b-streak-peak');
  await page.waitForTimeout(90);
  await shot(page, 'worldclock-4c-streak-late');
  const fired = (await page.evaluate(() => window.__sovereignBlinks!.started())) - before;
  console.log(`STREAK SHOT: ${fired} blinks fired (must be 0), ${caught} walking when caught`);
  expect(fired, 'the Blink is retired: no move fires one').toBe(0);
  // INFORMATIONAL for the staging, deliberately — this section exists to
  // PHOTOGRAPH the arrival, and whether a given refresh produces one depends on things that are all
  // correct: a soul settled at a station is held by placeLive's own gates and
  // does not move, a sleeping keep has nobody spare, and an arrival only walks
  // in from a door when the refresh can resolve which door that is. The LAW is
  // asserted elsewhere and unconditionally — no blink ever fires (asserted above), the
  // freeze is pinned in world_clock_probe, and nobody ends a walk inside
  // anyone else. Failing the suite on staging luck would teach us nothing.
  if (fired === 0) {
    console.log(
      'STREAK SHOT: no walk to photograph this run ' +
      `(brought=${brought ?? 'nobody'}) — the room had nobody who needed to move`,
    );
  }
  await page.waitForFunction(() => window.__sovereignBlinks!.walking() === 0, undefined, {
    timeout: 15_000,
  });

  // ---- 3: THE REGRESSION — minutes land DURING the walk, not after ------
  // A LONG in-room stride, fired without awaiting, polled while the meter
  // says the feet are moving. Before this change the whole animated walk
  // played out with the world frozen and the clock lurched at the very end,
  // so `advancedWhileMoving` would be 0 here however far the player walked.
  const t0 = await clockMin(page);
  const m0 = await page.evaluate(() => window.__sovereignWalkMeter!.metres());
  const probe = await page.evaluate(
    async ({ api, t0 }) => {
      const meter = window.__sovereignWalkMeter!;
      const walkTo = window.__sovereignWalkTo!;
      const readClock = async (): Promise<number> => {
        const r = await (await fetch(`${api}/api/room`)).json();
        const m = /(\d{1,2}):(\d{2})\s*(AM|PM)?/i.exec(String(r.current_time));
        if (!m) return -1;
        let h = parseInt(m[1], 10);
        const ap = m[3]?.toUpperCase();
        if (ap === 'AM') h = h % 12;
        else if (ap === 'PM') h = (h % 12) + 12;
        return (((h % 24) + 24) % 24) * 60 + parseInt(m[2], 10);
      };
      // Pace back and forth across the room. Pacing costing real time is
      // correct and intended — and it is the only way to guarantee a stride
      // long enough to cross several 5m quanta.
      const me = window.__sovereign.meshWorld('wisp:player:core');
      if (!me) return { sawMoving: false, advancedWhileMoving: 0, legs: 0, legLog: [] as string[] };
      let sawMoving = false;
      let advancedWhileMoving = 0;
      let legs = 0;
      const legLog: string[] = [];
      const targets: [number, number][] = [
        [me.x + 7, me.z], [me.x - 7, me.z], [me.x, me.z + 7], [me.x, me.z - 7],
      ];
      for (const [tx, tz] of targets) {
        const legClock = await readClock();
        const legMetres = meter.metres();
        walkTo(tx, tz);
        legs++;
        for (let i = 0; i < 60; i++) {
          await new Promise((r) => setTimeout(r, 120));
          if (meter.moving()) {
            sawMoving = true;
            const now = await readClock();
            if (now >= 0) {
              const delta = (now - t0 + 1440) % 1440;
              if (delta > 0 && delta < 240) {
                advancedWhileMoving = Math.max(advancedWhileMoving, delta);
              }
            }
          } else if (i > 3) {
            break;   // this leg is done
          }
        }
        const spent = ((await readClock()) - legClock + 1440) % 1440;
        legLog.push(`leg ${legs}: ${(meter.metres() - legMetres).toFixed(1)}m`
                    + ` -> ${spent} min`);
      }
      return { sawMoving, advancedWhileMoving, legs, legLog };
    },
    { api: API, t0 },
  );
  await page.waitForFunction(() => window.__sovereignWalkMeter?.pending() === false, undefined, {
    timeout: 30_000,
  });
  const t1 = await clockMin(page);
  const m1 = await page.evaluate(() => window.__sovereignWalkMeter!.metres());
  const walked = m1 - m0;
  const spent = (t1 - t0 + 1440) % 1440;
  console.log(
    `WALK: ${walked.toFixed(2)}m over ${probe.legs} legs, ${spent} minutes spent; ` +
    `saw feet moving: ${probe.sawMoving}; ` +
    `clock advanced MID-STRIDE by ${probe.advancedWhileMoving}`,
  );
  for (const l of probe.legLog ?? []) console.log(`  ${l}`);
  expect(probe.sawMoving, 'the probe caught the player mid-stride').toBeTruthy();
  expect(walked, 'the walk was measured by the odometer, not guessed').toBeGreaterThan(5);
  expect(spent, 'and it cost real world time').toBeGreaterThan(0);
  expect(
    probe.advancedWhileMoving,
    'THE FIX: the clock advanced while the feet were still moving',
  ).toBeGreaterThan(0);
  await shot(page, 'worldclock-2-after-walk');

  // ---- 5: bodies rest apart, exactly where they were placed ------------
  const settled = await page.evaluate(() => {
    const pts = window.__sovereign
      .meshes()
      .filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))
      .map((m) => window.__sovereign.meshWorld(m.name))
      .filter((p): p is { x: number; y: number; z: number } => p !== null);
    let worst = 99;
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        const a = pts[i], b = pts[j];
        if (Math.abs(a.y - b.y) > 1.5) continue;
        worst = Math.min(worst, Math.hypot(b.x - a.x, b.z - a.z));
      }
    }
    return { n: pts.length, worst };
  });
  console.log(
    `SETTLED: ${settled.n} bodies, closest pair ` +
    `${settled.worst === 99 ? 'n/a' : settled.worst.toFixed(2) + 'm'}`,
  );
  if (settled.n >= 2) {
    expect(settled.worst, 'nobody ends a walk standing inside someone else')
      .toBeGreaterThan(0.3);
  }
  await shot(page, 'worldclock-3-blinked');

  // ---- 6: a working servant RANGES, and still nobody overlaps ----------
  // The 3m work drift is the one that can break the room: at 0.28m nothing
  // could reach a neighbour's spot (freeSpot keeps bodies 0.75m apart), but a
  // three-metre stride easily can. Go back to the crowded hall, move the
  // clock a few times, and watch the closest pair every tick.
  await page.evaluate(
    async ({ api, hall }) => void (await fetch(`${api}/api/dev/teleport/${hall}`)),
    { api: API, hall: stage.hall },
  );
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined,
    { timeout: 30_000 });

  const spacing = async (): Promise<{ n: number; worst: number }> =>
    await page.evaluate(() => {
      const pts = window.__sovereign
        .meshes()
        .filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))
        .map((m) => window.__sovereign.meshWorld(m.name))
        .filter((p): p is { x: number; y: number; z: number } => p !== null);
      let worst = 99;
      for (let i = 0; i < pts.length; i++) {
        for (let j = i + 1; j < pts.length; j++) {
          const a = pts[i], b = pts[j];
          if (Math.abs(a.y - b.y) > 1.5) continue;
          worst = Math.min(worst, Math.hypot(b.x - a.x, b.z - a.z));
        }
      }
      return { n: pts.length, worst };
    });

  let tightest = 99;
  let crowd = 0;
  for (let round = 0; round < 4; round++) {
    await page.evaluate(async () => { await window.__sovereign.tick(20); });
    // Wait for the room to SETTLE, not a fixed guess. Two souls arriving on
    // the same tick both start at the doorway before they walk to their
    // places, so a snapshot taken mid-flight reads them as 0.00m apart —
    // which is a doorway they are both standing in, not a servant who ranged
    // into someone.
    await page.waitForFunction(
      () => (window.__sovereignBlinks?.walking() ?? 0) === 0,
      undefined,
      { timeout: 15_000 },
    ).catch(() => undefined);
    await page.waitForTimeout(500);
    const s = await spacing();
    crowd = Math.max(crowd, s.n);
    if (s.n >= 2) tightest = Math.min(tightest, s.worst);
    console.log(`  crowd round ${round + 1}: ${s.n} bodies, closest `
                + `${s.worst === 99 ? 'n/a' : s.worst.toFixed(2) + 'm'}`);
  }
  console.log(`CROWD: up to ${crowd} bodies, tightest pair over 4 ticks `
              + `${tightest === 99 ? 'n/a' : tightest.toFixed(2) + 'm'}`);
  await shot(page, 'worldclock-5-crowded-hall');
  if (tightest < 99) {
    expect(tightest, 'a ranging servant never ends a tick inside a neighbour')
      .toBeGreaterThan(0.3);
  }

  // LEAVE THE WORLD AS WE FOUND IT. The suite reuses one backend and one world
  // copy, so this spec's pacing and its half-filled walk accumulator would
  // otherwise ride into whatever runs next — movement-probe's find-me check
  // reads the saved pose and failed by 13 units purely because this spec had
  // walked the lord somewhere else first. (It passes alone; that is the tell.)
  await page.evaluate(async ({ api, hall }) => {
    await fetch(`${api}/api/dev/teleport/${hall}`);
    await fetch(`${api}/api/pose`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ x: 0, z: 0, walked: 0 }),
    });
  }, { api: API, hall: stage.hall });
});
