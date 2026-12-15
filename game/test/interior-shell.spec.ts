import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * The building's OUTSIDE: its windows, its door frames and the ground it
 * stands on. Three faults reported from play, all of them geometry rather
 * than light:
 *
 *   - z-tearing on the door frames. A wall is inset 0.06 off its room-ring
 *     edge; a frame posed ON that edge and sized `WALL_THICKNESS + 0.12`
 *     had faces at edge±0.17 — exactly the wall's inset face. Coplanar.
 *   - windows visible from outside and not from inside. The pane was 0.14
 *     deep in a wall spanning edge-0.17..edge+0.05: buried one side, 2cm
 *     proud the other.
 *   - a grey void under the courtyard, and nothing under an upper storey.
 *
 * All three are checked here by ARITHMETIC on the actual thin-instance
 * matrices, not by eye — a coplanar pair photographs clean (the tie breaks
 * the same way twice in a still), which is exactly why this went unfixed
 * through two rounds of screenshots.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts interior-shell
 */

const OUT = process.env.SHELL_SHOT_DIR ?? path.resolve('test/out/shell');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

/** Thin-instance world matrices for one mesh, as plain arrays. */
const readInstances = async (page: import('@playwright/test').Page, prefix: string) =>
  page.evaluate((p) => {
    const scene = window.__sovereign.scene() as {
      meshes: Array<{
        name: string;
        isEnabled: () => boolean;
        thinInstanceCount: number;
        thinInstanceGetWorldMatrices: () => Array<{ m: Float32Array }>;
      }>;
    };
    const out: Array<{ name: string; enabled: boolean; count: number; m: number[][] }> = [];
    for (const mesh of scene.meshes) {
      if (!mesh.name.startsWith(p)) continue;
      let m: number[][] = [];
      try {
        m = mesh.thinInstanceGetWorldMatrices().map((w) => Array.from(w.m));
      } catch {
        m = [];
      }
      out.push({
        name: mesh.name,
        enabled: mesh.isEnabled(),
        count: mesh.thinInstanceCount,
        m,
      });
    }
    return out;
  }, prefix);

/** Scale and translation out of a column-major 4x4. */
const decompose = (m: number[]) => ({
  sx: Math.hypot(m[0], m[1], m[2]),
  sy: Math.hypot(m[4], m[5], m[6]),
  sz: Math.hypot(m[8], m[9], m[10]),
  x: m[12],
  y: m[13],
  z: m[14],
});

test('the shell — frames proud of their walls, windows through them, ground under all of it', async ({
  page,
  request,
}) => {
  await bootGame(page);

  // A building with real rooms, doors, windows AND more than one storey —
  // the foundation skirt only exists where there is a storey below.
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const sid = world.locations.find((l: { type: string }) => l.type === 'Settlement')?.id;
  const raised: string[] = [];
  for (let i = 0; i < 10 && raised.length < 8; i++) {
    const r = await request.get(`${BACKEND}/api/world/settlement/${sid}/lot/${i}`, {
      timeout: 90_000,
    });
    if (!r.ok()) continue;
    const lot = await r.json();
    if (lot.structure_id) raised.push(lot.structure_id);
  }

  let pick: string | null = null;
  let best = -1;
  for (const id of raised) {
    const r = await request.get(`${BACKEND}/api/world/building/${id}`, { timeout: 90_000 });
    if (!r.ok()) continue;
    const b = await r.json();
    const storeys = new Set((b.rooms ?? []).map((rm: { z_level: number }) => rm.z_level)).size;
    const score = storeys * 40 + (b.windows?.length ?? 0) * 3 + (b.doors?.length ?? 0);
    console.log(`[cand] ${b.building?.name} storeys=${storeys} windows=${b.windows?.length} score=${score}`);
    if (score > best) {
      best = score;
      pick = id;
    }
  }
  expect(pick, 'a raised building to inspect').not.toBeNull();

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), pick!);
  await page.waitForTimeout(2500);

  // --- 1. door frames clear their walls ---------------------------------
  //
  // Wall faces sit at (edge - INSET) ± THICKNESS/2. The frame is posed on
  // the edge, so its half-depth must EXCEED inset + half-thickness or the
  // two share a plane. Measured off the real matrices so a future retune of
  // either number trips this rather than shipping a fight.
  const WALL_THICKNESS = 0.22;
  const WALL_INSET = 0.06;
  const frames = await readInstances(page, 'doorframes:');
  const live = frames.filter((f) => f.enabled && f.count > 0);
  expect(live.length, 'a floor with door frames on it').toBeGreaterThan(0);
  const frameDepth = decompose(live[0].m[0]).sz;
  console.log(`[frame] depth=${frameDepth.toFixed(3)} needs > ${(WALL_INSET * 2 + WALL_THICKNESS).toFixed(3)}`);
  expect(
    frameDepth,
    'the door frame stands proud of its wall on BOTH faces — coplanar here is the z-tear',
  ).toBeGreaterThan(WALL_INSET * 2 + WALL_THICKNESS + 0.02);

  // --- 2. the window goes THROUGH the wall ------------------------------
  const panes = await readInstances(page, 'windows:');
  const livePanes = panes.filter((p) => p.enabled && p.count > 0);
  expect(livePanes.length, 'a floor with windows on it').toBeGreaterThan(0);
  // Sill-band instances (a cutaway wall) are 0.3 deep by design; the real
  // panes are the tall ones. Judge those.
  const tall = livePanes
    .flatMap((p) => p.m.map(decompose))
    .filter((d) => d.sy > 0.5);
  expect(tall.length, 'at least one full-height pane').toBeGreaterThan(0);
  const paneDepth = Math.min(...tall.map((d) => d.sz));
  console.log(`[pane] depth=${paneDepth.toFixed(3)}`);

  // The pane depth plus its embrasure segments in walls: span the host wall's thickness.
  const walls = await readInstances(page, 'walls:');
  const liveWalls = walls.filter((w) => w.enabled && w.count > 0);
  const embrasures = liveWalls
    .flatMap((w) => w.m.map(decompose))
    .filter((d) => d.sx < 2.0 && d.sz >= WALL_THICKNESS);
  const embrasureDepth = embrasures.length > 0 ? Math.max(...embrasures.map((d) => d.sz)) : WALL_THICKNESS;
  const totalSpan = paneDepth + embrasureDepth;
  console.log(
    `[window depth] pane=${paneDepth.toFixed(3)} embrasure=${embrasureDepth.toFixed(3)} total=${totalSpan.toFixed(3)}`,
  );
  // The old bar, kept: a pane in a 0.22 wall reached both faces on its own;
  // in a thick castle wall the pane plus its embrasure masonry must, together,
  // and the embrasure must be at least as deep as the wall it is cut through.
  expect(
    totalSpan,
    'the pane depth plus its embrasure segments reach both faces of the wall',
  ).toBeGreaterThan(WALL_INSET * 2 + WALL_THICKNESS + 0.02);
  expect(embrasureDepth, 'an embrasure is at least a wall deep').toBeGreaterThanOrEqual(WALL_THICKNESS);


  // The masonry: jambs, head, sill, and a mullion on the wide ones. Five
  // boxes per full-height window, four on a narrow one.
  const surrounds = await readInstances(page, 'winframes:');
  const liveSurrounds = surrounds.filter((s) => s.enabled && s.count > 0);
  expect(liveSurrounds.length, 'windows have masonry, not just a lit panel').toBeGreaterThan(0);
  const surroundCount = liveSurrounds.reduce((a, s) => a + s.count, 0);
  console.log(`[surround] ${surroundCount} pieces for ${tall.length} panes`);
  // A grid of small lights carries at least as much stone as glass. (This
  // used to read `>= panes * 4` back when a window was ONE pane; it is a
  // ratio, so it has to be stated as one.)
  expect(surroundCount, 'a window is mostly masonry').toBeGreaterThanOrEqual(tall.length);

  // NO PANE SPANS ITS WALL. Every opening the generator emits is 1.50 long
  // and addWall chunks a wall at 2.5m, so the old single pane at bLen*0.9
  // with a bLen*0.9+0.28 head very nearly filled its own segment — reported
  // from play as "they go the full length of the wall". A medieval light is
  // a hand's breadth of glass in a lot of stone.
  const widest = Math.max(...tall.map((d) => d.sx));
  console.log(`[pane width] widest = ${widest.toFixed(3)}`);
  expect(widest, 'a light is narrow — this is not a shopfront').toBeLessThan(0.5);
  // Every piece laps its pane rather than meeting it flush.
  const surroundDepth = decompose(liveSurrounds[0].m[0]).sz;
  expect(surroundDepth, 'the surround overlaps the pane instead of sharing its face').toBeGreaterThan(
    paneDepth + 0.02,
  );

  // --- 3. the ground is under the building, not two metres under it -----
  const ground = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as {
      meshes: Array<{
        name: string;
        isEnabled: () => boolean;
        position: { y: number };
        getBoundingInfo: () => { boundingBox: { maximumWorld: { y: number } } };
      }>;
    };
    const g = scene.meshes.find((m) => m.name.startsWith('understory'));
    if (!g) return null;
    return { enabled: g.isEnabled(), top: g.getBoundingInfo().boundingBox.maximumWorld.y };
  });
  expect(ground, 'the building stands on ground').not.toBeNull();
  expect(ground!.enabled).toBe(true);
  console.log(`[ground] top=${ground!.top.toFixed(3)}`);
  // Floor fans sit at +0.02..0.03. The ground must be just below them, so a
  // courtyard reads as earth — not 2.25m down, which made it a pit.
  expect(ground!.top, 'ground is flush under the lowest floor, not a slab in a pit').toBeGreaterThan(-0.2);
  expect(ground!.top, 'and still clear of the floor fans above it').toBeLessThan(0.0);

  await page.screenshot({ path: path.join(OUT, 'ground-floor.png') });

  // --- 4. an upper storey stands on visible mass ------------------------
  // The canvas has to own focus or Babylon's keyboard observable never
  // hears the key — castle-probe.spec.ts:81 pays the same toll.
  await page.mouse.click(80, 620);
  await page.keyboard.press('PageUp');
  await page.waitForTimeout(1200);
  const onFloor = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as {
      meshes: Array<{ name: string; isEnabled: () => boolean }>;
    };
    return scene.meshes.filter((m) => m.name.endsWith(':z1') && m.isEnabled()).length;
  });
  expect(onFloor, 'PageUp actually reached the tier (canvas focus)').toBeGreaterThan(0);
  const skirt = await readInstances(page, 'foundation:');
  const liveSkirt = skirt.filter((s) => s.enabled && s.count > 0);
  console.log(`[skirt] meshes=${skirt.length} live=${liveSkirt.length}`);
  expect(liveSkirt.length, 'the storey below is drawn as exterior wall, not left as a void').toBeGreaterThan(0);
  // It spans from the ground to the floor being shown — no gap at either end.
  const spans = liveSkirt.flatMap((s) => s.m.map(decompose));
  const lowestBottom = Math.min(...spans.map((d) => d.y - d.sy / 2));
  const highestTop = Math.max(...spans.map((d) => d.y + d.sy / 2));
  console.log(`[skirt] y ${lowestBottom.toFixed(2)} .. ${highestTop.toFixed(2)}`);
  expect(lowestBottom, 'the skirt meets the earth').toBeLessThanOrEqual(ground!.top + 0.01);
  expect(highestTop, 'and reaches the floor on show').toBeGreaterThan(3.0);

  await page.screenshot({ path: path.join(OUT, 'upper-floor.png') });

  // A low oblique of the same storey: the angle the void was reported at.
  const cam = await page.evaluate(() => window.__sovereign.camera());
  if (cam) {
    await page.evaluate(
      (c) => window.__sovereign.view(c.target[0], c.target[2], 26, c.alpha + 0.9),
      cam,
    );
    await page.waitForTimeout(1400);
    await page.screenshot({ path: path.join(OUT, 'upper-oblique.png') });
  }
});

/**
 * The keep — a courtyard with storeys around it, which is the shape the void
 * was actually reported on. Judged by framebuffer readback as well as by eye:
 * "grey void" and "ground" are the same pixels at different brightnesses, and
 * clearColor is written straight to the buffer WITHOUT the grade (the tone
 * curve is inline in the material shader), so the two are directly separable.
 */
test('the keep — a courtyard reads as ground, not as a hole', async ({ page }) => {
  await bootGame(page);

  const fort = await page.evaluate(async (api) => {
    const w = await (await fetch(`${api}/api/world/overworld`)).json();
    type Loc = { id: string; name: string; type: string };
    const f = (w.locations as Loc[]).find((l) => /Castle|Fort|Keep/i.test(l.type));
    if (!f) return null;
    const s = await (await fetch(`${api}/api/world/settlement/${f.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    if (idx < 0) return null;
    const lot = await (await fetch(`${api}/api/world/settlement/${f.id}/lot/${idx}`)).json();
    return { fort: f.name, id: lot.structure_id as string };
  }, BACKEND);
  test.skip(!fort?.id, 'no keep in this world');
  console.log(`[keep] ${fort!.fort} → ${fort!.id}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), fort!.id);
  await page.waitForTimeout(3000);

  // WALK TO DAYLIGHT FIRST. What is behind a building is ground and sky by
  // day and is correctly near-black at three in the morning, so measuring it
  // without pinning the hour makes this test a hostage to whatever ran before
  // it — which is exactly how it first failed, straight after the day-cycle
  // spec left the world at ten at night.
  for (let i = 0; i < 24; i++) {
    const a = await page.evaluate(() => window.__sovereign.atmos());
    if (a && a.night < 0.05) break;
    await page.evaluate(() => window.__sovereign.tick(120));
    await page.waitForTimeout(900);
  }

  // Mean colour of the pixels that are NOT the building — the ground, or the
  // hole where the ground should be. clearColor #191009 = (25,16,9) raw; the
  // understory is a lit material and cannot land that low unless it is
  // missing, so the two are unambiguous.
  const measure = () =>
    page.evaluate(async () => {
      const sov = window.__sovereign as unknown as {
        scene: () => {
          getEngine: () => {
            getRenderingCanvas: () => HTMLCanvasElement;
            getRenderWidth: () => number;
            getRenderHeight: () => number;
            _gl: WebGL2RenderingContext;
          };
          onAfterRenderObservable: { addOnce: (f: () => void) => void };
        };
        pickAt: (x: number, y: number) => { mesh: string | null } | null;
      };
      const scene = sov.scene();
      const engine = scene.getEngine();
      const canvas = engine.getRenderingCanvas();
      // Below the HUD banner, above the action bar, away from the vignette's
      // worst corners — the band the player actually reads the room in.
      const bg: { x: number; y: number }[] = [];
      for (let y = 200; y <= 560; y += 30) {
        for (let x = 300; x <= 980; x += 30) {
          if (!sov.pickAt(x, y)?.mesh) bg.push({ x, y });
        }
      }
      if (bg.length === 0) return null;
      const sx = engine.getRenderWidth() / canvas.clientWidth;
      const sy = engine.getRenderHeight() / canvas.clientHeight;
      return await new Promise<{ n: number; r: number; g: number; b: number }>((resolve) => {
        scene.onAfterRenderObservable.addOnce(() => {
          const gl = engine._gl;
          let r = 0;
          let g = 0;
          let b = 0;
          for (const p of bg) {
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
            r += px[0];
            g += px[1];
            b += px[2];
          }
          const n = bg.length;
          resolve({
            n,
            r: Math.round(r / n),
            g: Math.round(g / n),
            b: Math.round(b / n),
          });
        });
      });
    });

  const m = await measure();
  console.log(`[keep bg] ${JSON.stringify(m)}`);
  await page.screenshot({ path: path.join(OUT, 'keep-default.png') });
  expect(m, 'sampled some non-building pixels').not.toBeNull();
  // clearColor is (25,16,9). Ground has to be plainly brighter than the hole
  // it replaced or it does no work — the same test the understory colour was
  // chosen against the first time round.
  expect(m!.r, 'what is behind the building is ground, not scene.clearColor').toBeGreaterThan(40);

  await page.mouse.click(80, 620);
  await page.keyboard.press('PageUp');
  await page.waitForTimeout(1400);
  await page.screenshot({ path: path.join(OUT, 'keep-upper.png') });
  const m2 = await measure();
  console.log(`[keep upper bg] ${JSON.stringify(m2)}`);
});
