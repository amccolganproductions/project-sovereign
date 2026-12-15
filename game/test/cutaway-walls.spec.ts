import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * THE WALLS IN THE WAY.
 *
 * Reported twice, the second time with the screen attached: a shot down a
 * keep's passage was two enormous slabs of masonry with the room somewhere
 * between them. Two separate reasons, and the player named the second one:
 *
 *   1. The cutaway only ever measured a wall's MIDPOINT against the eye ray,
 *      so a wall running ALONGSIDE the sight line — the ones that fill a
 *      corridor shot — was sampled at the one point furthest from the ray.
 *   2. "a lot of interior rooms have two walls, one for each room that
 *      merges. so only one wall gets removed, not EVERY wall between the
 *      scene and the camera." Exactly right: a shared edge is walled by BOTH
 *      rooms (see WALL_INSET), the two segments carry OPPOSITE normals, and
 *      the old rule required a wall to FACE the camera — which is true of
 *      precisely one of each pair. Every partition dropped its near half and
 *      kept its far half.
 *
 * Cutaway v2 (the section, 2026-11-21) keeps both answers and changes the
 * rule round them: every wall FACING the camera on the storey on show drops
 * (a partition by |n.v|, so both halves of a pair read one number, and the
 * pair is one group: they always go together), side-on walls and the far
 * shell stand, and a wall the eye-to-focus line passes through drops
 * whatever its facing (the corridor case: the whole segment is clipped
 * against the line, never its midpoint). Decisions are sticky and the walls
 * EASE, so each shot first settles them (window.cutawaySnap, DEV only).
 *
 * This is a look-dev spec: it stands the camera in a keep interior at a few
 * swings and writes the frames out to be looked at. It asserts only that the
 * tier came up — the judgement is the picture.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts cutaway-walls
 */

const OUT = process.env.CUTAWAY_SHOT_DIR ?? path.resolve('test/out/cutaway');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

test('interior partitions between the eye and the subject drop', async ({ page }) => {
  test.setTimeout(240_000);
  await bootGame(page);

  // A keep with rooms deep enough to have something BEHIND a partition.
  const spot = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    type Loc = { id: string; type: string; name: string };
    const fort = (world.locations as Loc[]).find((l) => /Castle|Fort|Keep/i.test(l.type));
    if (!fort) return null;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    if (idx < 0) return null;
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string; z_level: number }[];
    // The council hall if this keep has one — that is the room the report was
    // taken in — else any room that shares a floor with several others, which
    // is where partitions are.
    const hall =
      rooms.find((r) => /council/i.test(r.name))
      ?? rooms.find((r) => rooms.filter((o) => o.z_level === r.z_level).length >= 3)
      ?? rooms[0];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return { structure: lot.structure_id as string, room: hall.name };
  }, BACKEND);
  test.skip(!spot, 'no keep in this world');

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), spot!.structure);
  await page.waitForTimeout(5000);
  console.log(`[cutaway] standing in ${spot!.room}`);

  // Four swings: a partition is only "between" the eye at some of them, so a
  // rule that works at one angle and not another shows up here as a frame
  // with the room walled off.
  for (let i = 0; i < 4; i++) {
    await page.evaluate((turn) => {
      // No setter on the debug API — the rig owns beta, but alpha is the
      // player's to swing, so nudge it on the live camera directly.
      const sc = window.__sovereign.scene() as { activeCamera?: { alpha?: number } } | null;
      const cam = sc?.activeCamera;
      if (cam && typeof cam.alpha === 'number') cam.alpha += turn;
    }, i === 0 ? 0 : Math.PI / 2);
    await page.waitForTimeout(1200);
    await page.evaluate(() => (window as unknown as { cutawaySnap?: () => void }).cutawaySnap?.());
    await page.waitForTimeout(200);
    const shot = path.join(OUT, `swing-${i}.png`);
    await page.screenshot({ path: shot });
    console.log(`[cutaway] wrote ${shot}`);
  }

  // THE CASE THE REPORT WAS TAKEN IN: close and low, the way the cinematic
  // camera sits during a parley. A far dollhouse shot looks over most walls;
  // an eye at table height has every partition in the building edge-on to it,
  // which is precisely the geometry the old rule could not see.
  for (const [i, r] of [7, 4].entries()) {
    await page.evaluate((radius) => {
      const sc = window.__sovereign.scene() as {
        activeCamera?: { radius?: number; beta?: number };
      } | null;
      const cam = sc?.activeCamera;
      if (cam) {
        cam.radius = radius;
        cam.beta = 1.35;
      }
    }, r);
    await page.waitForTimeout(1400);
    await page.evaluate(() => (window as unknown as { cutawaySnap?: () => void }).cutawaySnap?.());
    await page.waitForTimeout(200);
    const shot = path.join(OUT, `close-${r}m.png`);
    await page.screenshot({ path: shot });
    console.log(`[cutaway] wrote ${shot} (radius ${r})`);
    void i;
  }
});
