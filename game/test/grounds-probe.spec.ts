import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole } from './helpers';

/**
 * Look-dev bench for THE CASTLE GROUNDS — the plain outside the walls
 * (`render/grounds.ts`).
 *
 * It exists because the first build of that layer was invisible, and the
 * screenshot could not say why: a wall you cannot see because it was never
 * drawn and a wall you cannot see because it is sitting at 96% fog look
 * identical in a still. So this bench reports the four numbers that separate
 * those cases — camera radius, the fog band, each layer's instance count, and
 * the actual contrast of the ground OUTSIDE the building's own footprint —
 * before it takes a single picture.
 *
 * The contrast number is the one that matters. The layer's whole job is to
 * put readable detail on ground that was a flat wash, so a flat wash is
 * exactly the failure to test for: sample the surround, take the spread
 * between its bright and dark fifths, and an empty plain scores ~1.0 whatever
 * colour it happens to be.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'; $env:PROBE='1'
 *   npx playwright test --config playwright.atmos.config.ts grounds-probe
 */

test.skip(process.env.PROBE !== '1', 'look-dev bench runs only with PROBE=1');

const OUT = process.env.LOOK_SHOT_DIR ?? path.resolve('test/out/look');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

/** The biggest fortification in the world carries the quadrangle plan. */
async function quadrangleKeep(request: import('@playwright/test').APIRequestContext) {
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const forts = (world.locations as { id: string; name: string; type: string }[]).filter(
    (l) => l.type === 'Fortification',
  );
  let best: { id: string; name: string; count: number } | null = null;
  for (const f of forts.slice(0, 40)) {
    const s = await (await request.get(`${BACKEND}/api/world/settlement/${f.id}`)).json();
    const n = (s.layout?.buildings ?? []).length;
    if (!best || n > best.count) best = { id: f.id, name: f.name, count: n };
    if (n >= 24) break;
  }
  const s = await (await request.get(`${BACKEND}/api/world/settlement/${best!.id}`)).json();
  const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
  const lot = await (
    await request.get(`${BACKEND}/api/world/settlement/${best!.id}/lot/${idx}`, {
      timeout: 300_000,
    })
  ).json();
  return { fort: best!, structure: lot.structure_id as string };
}

test('the grounds outside the walls are lit, detailed and hazed', async ({ page, request }) => {
  const logs = collectConsole(page);
  await bootGame(page, { gfx: 'medium' });
  const { fort, structure } = await quadrangleKeep(request);
  console.log(`[grounds] ${fort.name} — keep ${structure}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), structure);
  await page.waitForTimeout(3500);
  await page.mouse.click(80, 620);

  // WALK TO A NAMED HOUR FIRST. "The plain carries readable detail" is a
  // DAYTIME claim — after dark the grounds are correctly a flat dark wash,
  // and the folk have correctly gone in. Running this bench inside the whole
  // suite put it at whatever hour the specs before it had left behind, and it
  // failed on a night that was working exactly as designed.
  let daylight = false;
  {
    let stuck = 0;
    let last = -1;
    for (let i = 0; i < 26; i++) {
      const a = await page.evaluate(() => window.__sovereign.atmos());
      if (a && a.minute >= 660 && a.minute < 1020) {
        daylight = true;
        break;
      }
      // Give up if the clock will not move: `/api/tick` starts returning 500
      // ("Write-write conflict of updating the same row") once a run has
      // materialized a keep lot and stays wedged for the life of the backend
      // process — pre-existing, and not this branch's to fix. Better to say
      // so than to spin out the timeout.
      if (a && a.minute === last) {
        if (++stuck >= 3) {
          console.log(`[grounds] world clock stuck at ${a.minute} — see /api/tick`);
          break;
        }
      } else {
        stuck = 0;
      }
      last = a?.minute ?? -1;
      await page.evaluate(() => window.__sovereign.tick(60));
      await page.waitForTimeout(700);
    }
  }
  const hour = await page.evaluate(() => window.__sovereign.atmos());
  console.log(`[grounds] minute=${hour?.minute} night=${hour?.night} daylight=${daylight}`);

  // WHAT SKY IS IT? A murky frame is either weather working or lighting
  // broken, and until the HUD chip existed there was no way to tell them
  // apart — which is exactly what got reported ("is there weather?").
  const sky = await page.evaluate(
    () => (document.querySelector('.sky-chip') as HTMLElement | null)?.textContent ?? null,
  );
  console.log(`[grounds] HUD sky chip: ${sky ?? '(not shown)'}`);
  expect(sky, 'the HUD reports the day sky').toBeTruthy();

  // --- the four numbers ----------------------------------------------------
  const facts = await page.evaluate(() => {
    const sov = window.__sovereign;
    const scene = sov.scene() as unknown as {
      fogStart: number;
      fogEnd: number;
      fogMode: number;
      activeCamera: { radius?: number; position: { x: number; y: number; z: number } };
      meshes: Array<{
        name: string;
        isEnabled: () => boolean;
        thinInstanceCount: number;
        material: { alpha: number } | null;
      }>;
      lights: Array<{ name: string; intensity: number }>;
    };
    const layer = (n: string) => {
      const m = scene.meshes.find((x) => x.name === n);
      return m
        ? { on: m.isEnabled(), n: m.thinInstanceCount, alpha: +(m.material?.alpha ?? -1).toFixed(2) }
        : null;
    };
    const under = scene.meshes.find((x) => x.name === 'understory');
    return {
      fog: [Math.round(scene.fogStart), Math.round(scene.fogEnd)],
      camRadius: Math.round(scene.activeCamera?.radius ?? -1),
      camY: Math.round(scene.activeCamera?.position.y ?? -1),
      slabLit: !!under,
      sun: scene.lights
        .filter((l) => l.name.startsWith('grounds'))
        .map((l) => `${l.name}=${l.intensity.toFixed(2)}`),
      decal: layer('grounds:decal'),
      shadow: layer('grounds:shadow'),
      wall: layer('grounds:wall'),
      roof: layer('grounds:roof'),
      foliage: layer('grounds:foliage'),
      folk: layer('grounds:folk'),
    };
  });
  console.log(`[grounds] ${JSON.stringify(facts)}`);

  expect(facts.wall, 'the precinct wall layer exists').not.toBeNull();
  expect(facts.wall!.n, 'with wall segments in it').toBeGreaterThan(8);
  expect(facts.foliage!.n, 'and trees').toBeGreaterThan(10);
  expect(facts.folk!.n, 'and folk walking').toBeGreaterThan(4);

  /**
   * CONTRAST OF THE SURROUND. Read the frame's outer margin — which is plain
   * outside the building in every interior shot the rig frames — and take the
   * spread between the bright fifth and the dark fifth of it.
   *
   * An empty plain is a flat wash and scores ~1.0. Grass, walls, tracks and
   * the castle's own cast shadow put real structure in it.
   */
  const measure = async () =>
    await page.evaluate(async () => {
      const scene = window.__sovereign.scene() as unknown as {
        getEngine: () => {
          getRenderingCanvas: () => HTMLCanvasElement;
          getRenderWidth: () => number;
          getRenderHeight: () => number;
          _gl: WebGLRenderingContext;
        };
        onAfterRenderObservable: { addOnce: (cb: () => void) => void };
      };
      const engine = scene.getEngine();
      const w = engine.getRenderWidth();
      const h = engine.getRenderHeight();
      const gl = engine._gl;
      const px = new Uint8Array(w * h * 4);
      await new Promise<void>((res) => {
        scene.onAfterRenderObservable.addOnce(() => {
          gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
          res();
        });
      });
      // The outer margin only: a band down each side and across the top,
      // clear of the HUD chrome at the very edges and of the building in the
      // middle. gl.readPixels is bottom-up, so "top" is the high rows.
      const lum: number[] = [];
      const take = (x: number, y: number) => {
        const i = (y * w + x) * 4;
        lum.push(0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2]);
      };
      for (let y = Math.round(h * 0.28); y < h * 0.82; y += 2) {
        for (let x = Math.round(w * 0.03); x < w * 0.17; x += 2) take(x, y);
        for (let x = Math.round(w * 0.83); x < w * 0.97; x += 2) take(x, y);
      }
      for (let y = Math.round(h * 0.72); y < h * 0.9; y += 2) {
        for (let x = Math.round(w * 0.2); x < w * 0.8; x += 2) take(x, y);
      }
      // AND THE MIDDLE OF THE FRAME, which is the building. Reported from
      // play: "it's still awfully dark outside, it doesn't look like
      // day-time" — and the diagnosis underneath it was that the hall INSIDE
      // was brighter than the country OUTSIDE at four in the afternoon, which
      // is backwards. Contrast alone cannot catch that; only the two means
      // side by side can.
      const inner: number[] = [];
      for (let y = Math.round(h * 0.35); y < h * 0.75; y += 2) {
        for (let x = Math.round(w * 0.32); x < w * 0.68; x += 2) {
          const i = (y * w + x) * 4;
          inner.push(0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2]);
        }
      }
      const avg = (a: number[]) => a.reduce((s, v) => s + v, 0) / Math.max(1, a.length);
      const indoor = avg(inner);
      const outdoorMean = avg(lum);
      lum.sort((a, b) => a - b);
      const q = Math.max(1, Math.floor(lum.length / 5));
      const lo = avg(lum.slice(0, q));
      const hi = avg(lum.slice(-q));
      return {
        n: lum.length,
        lo: +lo.toFixed(1),
        hi: +hi.toFixed(1),
        spread: +(hi / Math.max(1, lo)).toFixed(2),
        outdoor: +outdoorMean.toFixed(1),
        indoor: +indoor.toFixed(1),
        outVsIn: +(outdoorMean / Math.max(1, indoor)).toFixed(2),
      };
    });

  const shoot = async (tag: string) => {
    await page.waitForTimeout(800);
    await page.screenshot({ path: path.join(OUT, `g-${tag}.png`) });
  };

  await shoot('01-default');
  const flat = await measure();
  console.log(`[grounds] surround contrast ${JSON.stringify(flat)}`);

  // Where the walkers actually ARE. A card that is drawing perfectly at a
  // position nothing is looking at is indistinguishable from a card that
  // never drew, and only one of those is a bug.
  const folkAt = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{
        name: string;
        isEnabled: () => boolean;
        thinInstanceCount: number;
        thinInstanceGetWorldMatrices: () => Array<{ m: Float32Array }>;
      }>;
      activeCamera: { position: { x: number; y: number; z: number } };
    };
    const m = scene.meshes.find((x) => x.name === 'grounds:folk');
    if (!m) return null;
    const mats = m.thinInstanceGetWorldMatrices();
    const cam = scene.activeCamera.position;
    return {
      on: m.isEnabled(),
      count: m.thinInstanceCount,
      cam: [Math.round(cam.x), Math.round(cam.y), Math.round(cam.z)],
      // translation is elements 12,13,14 of each 4x4; scale is 0 and 5.
      at: mats.slice(0, 6).map((w) => [
        Math.round(w.m[12]),
        +w.m[13].toFixed(1),
        Math.round(w.m[14]),
        `sx=${w.m[0].toFixed(2)} sy=${w.m[5].toFixed(2)}`,
      ]),
    };
  });
  console.log(`[grounds] folk ${JSON.stringify(folkAt)}`);

  // Pull the camera back and up: the framing a player uses to look at a whole
  // castle, and the one where the grounds are most of the picture.
  const cam = await page.evaluate(() => window.__sovereign.camera());
  const t = cam?.target ?? [0, 0, 0];
  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [t[0], t[2], 110, Math.PI * 0.25] as [number, number, number, number],
  );
  await shoot('02-wide');
  const wide = await measure();
  console.log(`[grounds] wide contrast ${JSON.stringify(wide)}`);

  // THE ASSERTION. By day the plain must not be a flat wash. If the clock
  // could not be walked into daylight the layer counts above are still worth
  // having, but this number means nothing — say so rather than fail on a
  // night that is behaving correctly.
  if (daylight) {
    expect(flat.spread, 'the surround carries readable detail').toBeGreaterThan(1.35);
    // The one the report actually asked for: "it's still awfully dark
    // outside, it doesn't look like day-time."
    //
    // ABSOLUTE, not a ratio against the middle of the frame. The first
    // version of this asserted the surround was brighter than the building,
    // and that is not a fact about light — a courtyard's pale flagstones
    // genuinely out-reflect grass, so the ratio was measuring ALBEDO and
    // would have been satisfied by making the fields chalk white. Exposure is
    // fixed (1.45 x the brightness setting), so an absolute floor is stable
    // and means what it says: at two in the afternoon the plain is daylit.
    // Deep night runs far below this; the gap is the whole point.
    expect(flat.outdoor, 'the plain is actually daylit at midday').toBeGreaterThan(88);
    console.log(
      `[grounds] outdoor/indoor ${flat.outVsIn} (logged, not asserted — albedo, not light)`,
    );
  } else {
    console.log('[grounds] not daylight — brightness assertions skipped');
  }

  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [t[0], t[2], 75, Math.PI * 0.9] as [number, number, number, number],
  );
  await shoot('03-other-side');

  // OUT ON THE PLAIN ITSELF. The folk are the one thing here that cannot be
  // judged from a castle-framing shot — a 1.7m card at eighty metres is a
  // dozen pixels, and "ambience is working" and "the walkers never drew" look
  // the same at that size. So put the camera where they are.
  // Aimed at a walker rather than at a guessed compass point: the first
  // attempt pointed the camera 40m north-east and photographed empty grass
  // while every soul on the plain stood south of the gate.
  const who = folkAt?.at?.[0];
  const px0 = typeof who?.[0] === 'number' ? (who[0] as number) : t[0] + 40;
  const pz0 = typeof who?.[2] === 'number' ? (who[2] as number) : t[2] + 40;
  await page.evaluate(
    ([x, z, r, a]) => window.__sovereign.view(x, z, r, a),
    [px0, pz0, 26, Math.PI * 0.25] as [number, number, number, number],
  );
  await shoot('04-on-the-plain');

  /**
   * THE CAST LIST. Every other layer off, so trees and folk stand alone on
   * bare earth.
   *
   * This exists because "the walkers are drawing but are twelve pixels in a
   * hazy field" and "the walkers never drew at all" are indistinguishable in
   * a castle-framed still, and the epic has already lost an hour to exactly
   * that class of question once (a thin-instanced mesh reporting itself
   * perfectly healthy while rendering nothing).
   */
  const soloCount = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{ name: string; setEnabled: (v: boolean) => void; thinInstanceCount: number }>;
    };
    let n = 0;
    for (const m of scene.meshes) {
      if (m.name === 'grounds:foliage' || m.name === 'grounds:folk') {
        n += m.thinInstanceCount;
      } else if (m.name.startsWith('grounds:')) {
        m.setEnabled(false);
      }
    }
    return n;
  });
  await shoot('05-cast-only');
  console.log(`[grounds] cast-only shot with ${soloCount} cards`);

  // THE MASKS THEMSELVES, blown up. A card is its texture, and a tree that
  // comes out as a pale smear could be a bad mask, a bad tint, a bad size or
  // an upside-down UV — four causes, one symptom, and no way to tell them
  // apart from a 60-pixel shape in a hazy field. So write the 64² alpha masks
  // out and look at them directly. (Alpha over black: white IS the shape.)
  const masks = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      textures: Array<{ name: string; getContext?: () => CanvasRenderingContext2D }>;
    };
    const out: Record<string, string> = {};
    for (const t of scene.textures) {
      if (!t.name.startsWith('tex:grounds:') || !t.getContext) continue;
      const src = t.getContext().canvas;
      // Upscale 8x, nearest, and composite the alpha as luminance.
      const c = document.createElement('canvas');
      c.width = src.width * 8;
      c.height = src.height * 8;
      const g = c.getContext('2d')!;
      g.imageSmoothingEnabled = false;
      g.fillStyle = '#101010';
      g.fillRect(0, 0, c.width, c.height);
      g.drawImage(src, 0, 0, c.width, c.height);
      out[t.name.replace(/[:]/g, '-')] = c.toDataURL('image/png');
    }
    return out;
  });
  for (const [name, url] of Object.entries(masks)) {
    fs.writeFileSync(path.join(OUT, `mask-${name}.png`), Buffer.from(url.split(',')[1], 'base64'));
  }
  console.log(`[grounds] masks written: ${Object.keys(masks).join(', ')}`);
  await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{ name: string; setEnabled: (v: boolean) => void }>;
    };
    for (const m of scene.meshes) if (m.name.startsWith('grounds:')) m.setEnabled(true);
  });

  // --- weather ON the grounds ---------------------------------------------
  //
  // Forced with `?sky=`, because weather rolled from the date cannot be
  // photographed on demand — you would have to wait for the right day, and a
  // look-dev pass that has to wait is one nobody does.
  //
  // The assertion that matters is the EXCLUSION: the interior tier is the one
  // place a weather box would otherwise rain into every room on every floor
  // at once, so every drop must be outside the building's own footprint.
  for (const sky of ['rain', 'snow'] as const) {
    await page.goto(`/?backend=${BACKEND}&gfx=medium&sky=${sky}&skyStrength=0.9`);
    await page.waitForFunction(() => window.__sovereign?.ready === true, { timeout: 120_000 });
    await page.evaluate((id) => window.__sovereign.goto('interior', { id }), structure);
    await page.waitForTimeout(3500);
    await page.screenshot({ path: path.join(OUT, `g-06-${sky}.png`) });

    const fall = await page.evaluate(() => {
      const scene = window.__sovereign.scene() as unknown as {
        meshes: Array<{
          name: string;
          isEnabled: () => boolean;
          thinInstanceCount: number;
          thinInstanceGetWorldMatrices: () => Array<{ m: Float32Array }>;
        }>;
      };
      const m = scene.meshes.find((x) => x.name === 'weather');
      if (!m) return null;
      const mats = m.thinInstanceGetWorldMatrices();
      // A parked instance is scaled to zero — that is how the exclusion is
      // expressed, so count them rather than treating them as drops.
      let live = 0;
      for (const w of mats) if (Math.abs(w.m[5]) > 1e-4) live++;
      return { on: m.isEnabled(), count: m.thinInstanceCount, live, parked: mats.length - live };
    });
    const chip = await page.evaluate(
      () => (document.querySelector('.sky-chip') as HTMLElement | null)?.textContent ?? null,
    );
    console.log(`[grounds] ${sky}: ${JSON.stringify(fall)} chip=${chip}`);
    expect(fall, `${sky} reaches the grounds`).not.toBeNull();
    expect(fall!.on, `${sky} is drawing`).toBe(true);
    expect(fall!.live, `${sky} has drops outside the walls`).toBeGreaterThan(20);
    expect(fall!.parked, `and drops inside the walls are held back`).toBeGreaterThan(0);
  }

  const errs = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log(`[grounds] ERRORS ${errs.length ? errs.join(' | ') : '(none)'}`);
  expect(errs, 'no console errors from the grounds layer').toEqual([]);
});
