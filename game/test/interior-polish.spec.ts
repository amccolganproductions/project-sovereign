import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * Close oblique interior shots — the angle play is actually at, where the
 * depth buffer is tightest and the dollhouse's missing underside shows.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts interior-polish
 *
 * Two things are being judged here and neither shows from the default
 * top-down framing:
 *   - z-tearing on door leaves against their frames (near-plane starvation)
 *   - the black void under and between rooms (floors are zero-thickness fans)
 */

const OUT = process.env.INTERIOR_SHOT_DIR ?? path.resolve('test/out/interior');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

test('close oblique — doors and the ground beneath', async ({ page, request }) => {
  await bootGame(page);

  // Pick a building with rooms and doors rather than whichever structure
  // happens to be first — an open-air market has neither.
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const sid = world.locations.find((l: { type: string }) => l.type === 'Settlement')?.id;
  const settlement = await (await request.get(`${BACKEND}/api/world/settlement/${sid}`)).json();
  let structures: Array<{ id: string; name?: string }> = settlement.structures ?? [];
  console.log('[structures]', structures.map((s) => `${s.name ?? '?'}=${s.id}`).join(', '));

  // A lazily-generated world has NO materialized structures — the first
  // visit to a lot is what raises the building. Walk a few lots until one
  // yields a real structure with rooms and doors.
  if (structures.length === 0) {
    const raised: Array<{ id: string; name?: string }> = [];
    for (let i = 0; i < 10 && raised.length < 8; i++) {
      const r = await request.get(
        `${BACKEND}/api/world/settlement/${sid}/lot/${i}`, { timeout: 90_000 },
      );
      if (!r.ok()) continue;
      const lot = await r.json();
      if (lot.structure_id) raised.push({ id: lot.structure_id, name: `lot${i}` });
    }
    structures = raised;
    console.log('[raised]', raised.map((s) => `${s.name}=${s.id}`).join(', '));
  }

  // Pick by SHAPE, not by name: the thing worth judging is a building with
  // real rooms, inner walls and windows. An open-air market has none of
  // those and is exactly what a naive structures[0] keeps handing back.
  let preferred = structures[0];
  let best = -1;
  for (const s of structures) {
    const r = await request.get(`${BACKEND}/api/world/building/${s.id}`, { timeout: 90_000 });
    if (!r.ok()) continue;
    const b = await r.json();
    const score = (b.rooms?.length ?? 0) * 2 + (b.windows?.length ?? 0) * 3 + (b.doors?.length ?? 0);
    console.log(
      `[cand] ${s.name} rooms=${b.rooms?.length ?? 0} windows=${b.windows?.length ?? 0}`
      + ` doors=${b.doors?.length ?? 0} score=${score}`,
    );
    if (score > best) { best = score; preferred = s; }
  }

  for (const [label, target] of [['default', undefined], ['picked', preferred]] as const) {
    if (label === 'picked' && !target) continue;
    await page.evaluate(
      (id) => window.__sovereign.goto('interior', id ? { id } : {}),
      (target as { id: string } | undefined)?.id,
    );
    await page.waitForTimeout(2500);

    // Drop to the closest the rig allows: that is where betaClose bites and
    // the camera sits among the doors rather than above the roofline.
    // NOTE: camera().target is a TUPLE [x, y, z], not a Vector3-shaped object.
    const cam = await page.evaluate(() => window.__sovereign.camera());
    if (cam) {
      // Room scale, not nose-against-a-cupboard. Radius 7 put the camera
      // inside the furniture and judged a view nobody plays at.
      await page.evaluate(
        (c) => window.__sovereign.view(c.target[0], c.target[2], 18, c.alpha + 0.5),
        cam,
      );
      await page.waitForTimeout(1400);
    }
    await page.screenshot({ path: path.join(OUT, `${label}.png`) });
  }

  // --- the two fixes, asserted rather than eyeballed ----------------------

  // Depth range. The far plane used to be `Math.max(4000, maxRadius * 4)` on
  // EVERY tier, so a room whose camera never leaves 24 units got a 4000 far
  // plane against a 0.3 near plane: a 13,333:1 range in the depth buffer.
  // Precision is dominated by the near plane, and coplanar surfaces a few
  // metres out — a door leaf against its frame — tore apart. Anything under
  // ~1000:1 in here is comfortable.
  const cam = await page.evaluate(() => window.__sovereign.camera());
  console.log('[depth]', JSON.stringify(cam));
  expect(cam, 'an interior has an ArcRotate rig').not.toBeNull();
  expect(cam!.minZ, 'interior near plane pushed out').toBeGreaterThanOrEqual(0.6);
  expect(cam!.maxZ, 'interior far plane pulled in').toBeLessThan(1000);
  expect(cam!.depthRatio, 'depth range is not starved').toBeLessThan(1000);

  // The ground under the dollhouse. Floors are zero-thickness fans over their
  // own room polygons, so without this every gap between ranges — and the
  // whole underside at an oblique angle — showed scene.clearColor as a black
  // void the building floated over.
  // ONE slab at the bottom of the building, never tracked to a level — a
  // per-level one covered the open-air courtyard from the floor above.
  const under = await page.evaluate(() =>
    window.__sovereign.meshes().filter((m: { name: string }) => m.name.startsWith('understory')),
  );
  expect(under.length, 'the building stands on ground').toBe(1);
  expect(under[0].enabled, 'and that ground is never level-toggled off').toBe(true);
});
