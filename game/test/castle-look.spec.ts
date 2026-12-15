import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole } from './helpers';

/**
 * Look-dev bench for a QUADRANGLE castle — the plan tier 3+ takes
 * (castle_plan.py `_solve_quadrangle`), which is the one the reports come
 * from and the one none of the other specs ever shoots.
 *
 * Everything this epic has been told to fix lives in this building and NOT
 * in the tower keep `castle-probe` uses:
 *
 *   - a COURTYARD, so the open-air sunlight path is exercised at all
 *   - a z = -1 undercroft, so `min(levels)` is BELOW grade and the ground
 *     slab lands one whole storey under the floor you walk in on
 *   - a Great Hall at 5.6m, so the un-filled wall above a 2.5m door head is
 *     a three-metre hole rather than a slot
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'; $env:PROBE='1'
 *   npx playwright test --config playwright.atmos.config.ts castle-look
 */

test.skip(process.env.PROBE !== '1', 'look-dev bench runs only with PROBE=1');

const OUT = process.env.LOOK_SHOT_DIR ?? path.resolve('test/out/look');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

/**
 * A keep that actually IS a quadrangle — verified, not assumed.
 *
 * This used to take the fort with the most buildings and trust that its keep
 * carried the courtyard plan. That held until `castle_plan` was reworked and
 * the biggest fort's keep came out as a tower — at which point the bench
 * failed on its own PRECONDITION and reported it in the language of a
 * regression, which is the worst way for a look-dev harness to fail. Nothing
 * had broken: `interior-shell`'s courtyard test was green the whole time.
 *
 * So walk the candidates biggest-first and open each keep until one has both
 * the things this bench exists to photograph — a courtyard, and an undercroft
 * below grade. Materializing a lot is expensive, so the search is capped and
 * says so rather than grinding through the whole realm.
 */
async function quadrangleKeep(request: import('@playwright/test').APIRequestContext) {
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const forts = (world.locations as { id: string; name: string; type: string }[]).filter(
    (l) => l.type === 'Fortification',
  );
  const sized: { id: string; name: string; count: number }[] = [];
  for (const f of forts.slice(0, 40)) {
    const s = await (await request.get(`${BACKEND}/api/world/settlement/${f.id}`)).json();
    sized.push({ id: f.id, name: f.name, count: (s.layout?.buildings ?? []).length });
  }
  sized.sort((a, b) => b.count - a.count);

  for (const fort of sized.slice(0, 3)) {
    const s = await (await request.get(`${BACKEND}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    if (idx < 0) continue;
    const lot = await (
      await request.get(`${BACKEND}/api/world/settlement/${fort.id}/lot/${idx}`, {
        timeout: 300_000,
      })
    ).json();
    const structure = lot.structure_id as string;
    const building = await (await request.get(`${BACKEND}/api/world/building/${structure}`)).json();
    const rooms = (building.rooms ?? []) as { name: string; z_level: number }[];
    const levels = [...new Set(rooms.map((r) => r.z_level))].sort((a, b) => a - b);
    const court = rooms.find((r) => r.name === 'Courtyard');
    console.log(
      `[look] ${fort.name} (${fort.count} bldgs) keep ${structure}: levels ${levels.join(',')}` +
        ` courtyard=${court ? 'yes' : 'no'}`,
    );
    if (court && levels[0] < 0) return { fort, structure, building, levels, court };
  }
  throw new Error('no quadrangle keep with an undercroft in the four biggest forts of this world');
}

// Materializing a keep lot is 30-60s of castle generation, and this bench may
// have to open several before it finds a real quadrangle — then it walks the
// clock twice and shoots seven frames. The suite's 180s default is not enough
// and was being hit mid-screenshot, which reports as a crash in `shootFloor`
// rather than as "this takes longer than you budgeted".
test.setTimeout(420_000);

test('a quadrangle castle, floor by floor, at three hours', async ({ page, request }) => {
  const logs = collectConsole(page);
  await bootGame(page, { gfx: 'medium' });
  const { fort, structure, building, levels, court } = await quadrangleKeep(request);
  console.log(
    `[look] ${fort.name} — keep ${structure} · levels ${levels.join(',')}` +
      ` · courtyard on z=${court.z_level}`,
  );

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), structure);
  await page.waitForTimeout(3000);
  await page.mouse.click(80, 620); // canvas focus for PageUp/PageDown

  // Walk to a NAMED hour rather than trusting whatever the world left behind.
  const walkTo = async (want: (n: number) => boolean) => {
    let stuck = 0;
    let last = -1;
    for (let i = 0; i < 24; i++) {
      const a = await page.evaluate(() => window.__sovereign.atmos());
      if (a && want(a.minute)) return a;
      // GIVE UP IF THE CLOCK WILL NOT MOVE. `/api/tick` starts returning 500
      // ("Write-write conflict of updating the same row" out of
      // world_clock.write_clock) once a run has materialized a keep lot, and
      // stays wedged for the life of the backend process — a pre-existing
      // fault this branch does not touch. Without this the bench spins for
      // the whole three-minute timeout and reports a timeout instead of the
      // one useful fact, which is that the world clock is stuck.
      if (a && a.minute === last) {
        if (++stuck >= 3) {
          console.log(`[look] the world clock will not advance (stuck at ${a.minute}) — see /api/tick`);
          return a;
        }
      } else {
        stuck = 0;
      }
      last = a?.minute ?? -1;
      // The tick can THROW, not merely fail to advance: `/api/tick` 500s
      // ("write-write conflict of updating the same row") once a run has
      // materialized a keep lot, and this bench now opens several looking for
      // a real quadrangle. Pre-existing and not this branch's to fix — but an
      // unguarded evaluate turns a known-stuck clock into a spec crash, which
      // hides the one useful fact underneath it.
      try {
        await page.evaluate(() => window.__sovereign.tick(60));
      } catch {
        stuck++;
      }
      await page.waitForTimeout(700);
    }
    return await page.evaluate(() => window.__sovereign.atmos());
  };
  const noon = await walkTo((m) => m >= 720 && m < 800);
  console.log(`[look] midday minute=${noon?.minute} night=${noon?.night}`);

  // The sun patch is one additive quad and it is easy for it to be present,
  // enabled and invisible — so read its actual pose rather than trusting the
  // screenshot to show a soft edge on a pale floor.
  const patch = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{
        name: string;
        isEnabled: () => boolean;
        thinInstanceCount: number;
        material: { alpha: number } | null;
      }>;
    };
    const m = scene.meshes.find((x) => x.name === 'sunpatch');
    if (!m) return null;
    return {
      on: m.isEnabled(),
      count: m.thinInstanceCount,
      alpha: m.material?.alpha ?? -1,
    };
  });
  console.log(`[look] sunpatch ${JSON.stringify(patch)}`);
  expect(patch, 'the courtyard has a sun patch layer').not.toBeNull();
  expect(patch!.on, 'and it is drawing at midday').toBe(true);
  expect(patch!.count, 'with one quad per open-air room').toBeGreaterThan(0);

  // The whole floor, from the angle the reports were shot at.
  const shootFloor = async (tag: string) => {
    await page.waitForTimeout(900);
    await page.screenshot({ path: path.join(OUT, `${tag}.png`) });
  };
  await shootFloor('a-ground-midday');

  // Down into the undercroft: below grade, and the one view where a black
  // surround is the correct answer rather than a missing one.
  await page.keyboard.press('PageDown');
  await shootFloor('b-undercroft');
  await page.keyboard.press('PageUp');
  await page.waitForTimeout(600);

  // Up through the galleries — this is where the downstairs walls show.
  for (const up of [1, 2]) {
    await page.keyboard.press('PageUp');
    await shootFloor(`c-upper-z${up}`);
  }
  await page.keyboard.press('PageDown');
  await page.keyboard.press('PageDown');
  await page.waitForTimeout(800);

  // Close on the service range — the pantry/buttery/larder the door report
  // came from — from low down, where the gaps above the heads show.
  const cam = await page.evaluate(() => window.__sovereign.camera());
  const t = cam?.target ?? [55, 0, 55];
  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [44, 62, 16, Math.PI * 0.05] as [number, number, number, number],
  );
  await shootFloor('d-service-range-close');
  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [t[0], t[2], 34, Math.PI * 0.5] as [number, number, number, number],
  );
  await shootFloor('e-courtyard-midday');

  // MID-AFTERNOON is the diagnostic hour, not noon. At noon the sun clears
  // the ranges and lights most of the yard, so a working sun patch and a
  // plain uniform lift look nearly the same; by four the shadow of the west
  // range has crossed half the court and the two are impossible to confuse.
  await walkTo((m) => m >= 940 && m < 1000);
  await shootFloor('e2-courtyard-afternoon');

  // AND MEASURE IT, because "does the courtyard read as sunlit" is exactly
  // the kind of question a screenshot answers badly — a 6% spread and a 60%
  // spread both look like "a grey yard" in a compressed still, and the first
  // attempt at this patch was on, drawing, one instance, correct alpha, and
  // completely invisible.
  //
  // So: sample the courtyard's own pixels off the framebuffer and take the
  // spread between its bright fifth and its dark fifth. A uniform lift, of
  // any strength whatsoever, scores ~1.0 here. Only a bounded patch scores.
  const spread = await page.evaluate(async () => {
    const sov = window.__sovereign;
    const scene = sov.scene() as unknown as {
      getEngine: () => {
        getRenderingCanvas: () => HTMLCanvasElement;
        getRenderWidth: () => number;
        getRenderHeight: () => number;
        _gl: WebGLRenderingContext;
      };
      onAfterRenderObservable: { addOnce: (cb: () => void) => void };
    };
    const engine = scene.getEngine();
    const canvas = engine.getRenderingCanvas();
    // Open-air floors are the only meshes whose name carries ':open:'.
    const pts: { x: number; y: number }[] = [];
    for (let y = 150; y <= 600; y += 12) {
      for (let x = 120; x <= 1160; x += 12) {
        if (sov.pickAt(x, y)?.mesh?.includes(':open:')) pts.push({ x, y });
      }
    }
    if (pts.length < 40) return null;
    const sx = engine.getRenderWidth() / canvas.clientWidth;
    const sy = engine.getRenderHeight() / canvas.clientHeight;
    return await new Promise<{ n: number; lo: number; hi: number }>((resolve) => {
      scene.onAfterRenderObservable.addOnce(() => {
        const gl = engine._gl;
        const lum: number[] = [];
        for (const p of pts) {
          const px = new Uint8Array(4);
          gl.readPixels(
            Math.round(p.x * sx),
            gl.drawingBufferHeight - Math.round(p.y * sy),
            1,
            1,
            gl.RGBA,
            gl.UNSIGNED_BYTE,
            px,
          );
          lum.push(0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]);
        }
        lum.sort((a, b) => a - b);
        const at = (q: number) => lum[Math.min(lum.length - 1, Math.floor(lum.length * q))];
        resolve({ n: lum.length, lo: at(0.2), hi: at(0.8) });
      });
    });
  });
  console.log(`[look] courtyard luminance ${JSON.stringify(spread)}`);
  expect(spread, 'sampled the courtyard floor').not.toBeNull();
  expect(
    spread!.hi / Math.max(1, spread!.lo),
    'the yard is plainly lighter where the sun reaches it than where its own ranges shade it',
  ).toBeGreaterThan(1.15);

  // And the same courtyard at dusk and after dark: if the open-air light is
  // doing its job the difference is obvious, and if it is not, that is
  // obvious too.
  await walkTo((m) => m >= 1020 && m < 1080);
  await shootFloor('f-courtyard-dusk');
  await walkTo((m) => m >= 1320 || m < 240);
  await shootFloor('g-courtyard-night');

  // THE HEARTH AT NIGHT, close. A pool of firelight and a column of smoke
  // are two draw calls for the whole building and easy to ship inert — the
  // instance counts say whether they exist, the screenshot says whether they
  // are worth having.
  const quads = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{ name: string; isEnabled: () => boolean; thinInstanceCount: number }>;
    };
    const read = (n: string) => {
      const m = scene.meshes.find((x) => x.name === n);
      return m ? { on: m.isEnabled(), count: m.thinInstanceCount } : null;
    };
    return { pools: read('atmos:pools'), motes: read('atmos:motes') };
  });
  console.log(`[look] quads ${JSON.stringify(quads)}`);
  expect(quads.pools, 'the firelight pool layer exists').not.toBeNull();
  expect(quads.pools!.count, 'and a lit castle has fires in it').toBeGreaterThan(0);

  // Frame the hall's hearth from low down.
  const hearth = (building.asset_points as { name: string; local_x: number; local_y: number; z_level: number }[])
    .find((a) => /hearth|brazier|oven/i.test(a.name) && a.z_level === 0);
  if (hearth) {
    await page.evaluate(
      ([x, z]) => window.__sovereign.view(x, z, 15, Math.PI * 0.5),
      [hearth.local_x, hearth.local_y] as [number, number],
    );
    await shootFloor('h-hearth-night');
    // And the same fire by day, so smoke and pool can be told apart from a
    // window pool and from the general dark.
    await walkTo((m) => m >= 660 && m < 780);
    await shootFloor('i-hearth-day');
    const quadsDay = await page.evaluate(() => {
      const scene = window.__sovereign.scene() as unknown as {
        meshes: Array<{ name: string; thinInstanceCount: number }>;
      };
      const read = (n: string) => scene.meshes.find((x) => x.name === n)?.thinInstanceCount ?? 0;
      return { pools: read('atmos:pools'), motes: read('atmos:motes') };
    });
    console.log(`[look] quads @day ${JSON.stringify(quadsDay)}`);
    // Dust needs a sunbeam to turn in: many more motes by day than at night,
    // when only the smoke is left. This is the assertion that catches a
    // `daylight` that stopped tracking the clock.
    expect(quadsDay.motes, 'dust turns in the window light by day').toBeGreaterThan(
      quads.motes!.count,
    );
  }

  const stats = await page.evaluate(() => window.__sovereign.stats());
  console.log('[look] STATS', JSON.stringify(stats));
  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('[look] ERRORS', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors while shooting the castle').toEqual([]);
});
