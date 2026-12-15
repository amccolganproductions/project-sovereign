import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/**
 * Figure look-dev beauty shots. Not an assertion suite — its whole job is to
 * put comparable images on disk so the garment can be judged (and shown to the
 * user) without booting the game.
 *
 *   npx playwright test --config playwright.figure.config.ts
 *
 * FIG_ONLY=hero  shoots just the hero sheet, for fast iteration.
 */

const OUT = path.resolve('test/out/figures');
const ONLY = process.env.FIG_ONLY ?? '';

const BODIES = ['child', 'slight_lady', 'mean_man', 'broad_smith'];

/** Every shot is wind-frozen so successive runs differ only where the geometry
 *  or the shader actually changed. */
const FROZEN = 'wind=0';

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

async function shoot(page: import('@playwright/test').Page, query: string, name: string) {
  await page.goto(`/figureview.html?${FROZEN}&${query}`);
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined,
    { timeout: 60_000 },
  );
  // Let the glow RTT and any shader compile settle before the grab.
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
}

/** The widest lit span of the head region, in canvas pixels — the face opening
 *  plus its brim, measured off the canvas itself. Crude on purpose: a hood that
 *  is inflating and deflating changes this by tens of pixels. */
async function hoodWidth(page: import('@playwright/test').Page): Promise<number> {
  return page.evaluate(() => {
    const c = document.getElementById('c') as HTMLCanvasElement;
    const off = document.createElement('canvas');
    off.width = c.width;
    off.height = c.height;
    const ctx = off.getContext('2d')!;
    ctx.drawImage(c, 0, 0);
    const d = ctx.getImageData(0, 0, c.width, c.height).data;
    const lit = (x: number, y: number): boolean => {
      const i = (y * c.width + x) * 4;
      return d[i] * 0.3 + d[i + 1] * 0.6 + d[i + 2] * 0.1 > 60;
    };
    let crown = -1;
    for (let y = 0; y < c.height && crown < 0; y++) {
      for (let x = 0; x < c.width; x++) if (lit(x, y)) { crown = y; break; }
    }
    if (crown < 0) return -1;
    let widest = 0;
    for (let y = crown + 20; y < crown + 150 && y < c.height; y++) {
      let lo = -1;
      let hi = -1;
      for (let x = 0; x < c.width; x++) if (lit(x, y)) { if (lo < 0) lo = x; hi = x; }
      if (lo >= 0) widest = Math.max(widest, hi - lo);
    }
    return widest;
  });
}

/** The whole lit silhouette, same luma threshold as hoodWidth. A pose changes
 *  the SHAPE of the figure, so a shape is what has to be measured. */
async function litBox(page: import('@playwright/test').Page): Promise<{
  w: number; h: number; lit: number;
}> {
  return page.evaluate(() => {
    const c = document.getElementById('c') as HTMLCanvasElement;
    const off = document.createElement('canvas');
    off.width = c.width;
    off.height = c.height;
    const ctx = off.getContext('2d')!;
    ctx.drawImage(c, 0, 0);
    const d = ctx.getImageData(0, 0, c.width, c.height).data;
    let x0 = 1e9; let x1 = -1; let y0 = 1e9; let y1 = -1; let lit = 0;
    for (let y = 0; y < c.height; y++) {
      for (let x = 0; x < c.width; x++) {
        const i = (y * c.width + x) * 4;
        if (d[i] * 0.3 + d[i + 1] * 0.6 + d[i + 2] * 0.1 > 60) {
          lit++;
          if (x < x0) x0 = x;
          if (x > x1) x1 = x;
          if (y < y0) y0 = y;
          if (y > y1) y1 = y;
        }
      }
    }
    return lit === 0 ? { w: 0, h: 0, lit: 0 } : { w: x1 - x0 + 1, h: y1 - y0 + 1, lit };
  });
}

async function poseBox(page: import('@playwright/test').Page, query: string) {
  await page.goto(`/figureview.html?wind=0&floor=0&${query}`);
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined, { timeout: 60_000 },
  );
  await page.waitForTimeout(400);
  return litBox(page);
}

test('a seated body is shorter and wider than a standing one', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  // Profile, because the lap projects along Z and is foreshortened head-on.
  // Both grounded, so the two are measured from the same floor.
  const stand = await poseBox(page, 'pose=stand&ground=1&angle=90&pitch=4');
  const seat = await poseBox(page, 'pose=seat&ground=1&angle=90&pitch=4');
  console.log('[pose] stand', JSON.stringify(stand), 'seat', JSON.stringify(seat));
  // Measured 0.845 and 1.136; the margins are for driver/AA drift, not slack.
  expect(seat.h).toBeLessThan(stand.h * 0.92);
  expect(seat.w).toBeGreaterThan(stand.w * 1.06);
});

test('the mood aura tracks the pose', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  // THE test that justifies real bones over more pseudo-bone uniforms. The
  // aura is a HighlightLayer, and its mask is drawn by Babylon's
  // glowMapGeneration — a DIFFERENT shader, which knows nothing of anything
  // hand-rolled in ghostShader. Bend the body with bespoke uniforms and the
  // mask keeps drawing a STANDING figure, so a mood-coloured ghost hangs below
  // every seated soul. Bones are the one deformation both shaders agree on.
  //
  // So: the aura may only ever FATTEN a silhouette by its blur radius, and by
  // the same amount whatever the pose. A rest-pose mask under a seated body
  // would add ~100px of height here instead of ~50.
  const standOn = await poseBox(page, 'pose=stand&ground=1&angle=90&pitch=4');
  const standOff = await poseBox(page, 'pose=stand&ground=1&angle=90&pitch=4&aura=0');
  const seatOn = await poseBox(page, 'pose=seat&ground=1&angle=90&pitch=4');
  const seatOff = await poseBox(page, 'pose=seat&ground=1&angle=90&pitch=4&aura=0');
  const standGrew = standOn.h - standOff.h;
  const seatGrew = seatOn.h - seatOff.h;
  console.log(`[pose] aura height gain — stand +${standGrew}, seat +${seatGrew}`);
  expect(standGrew).toBeGreaterThan(0);
  // Measured +51 and +49.
  expect(Math.abs(seatGrew - standGrew)).toBeLessThanOrEqual(15);
});

test('a posed crowd costs no extra draw calls and no extra textures', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  await page.setViewportSize({ width: 1280, height: 720 });
  const read = async (q: string) => {
    await page.goto(`/figureview.html?crowd=44&angle=20&zoom=full&${q}`);
    await page.waitForFunction(
      () => (window as unknown as { __ready?: boolean }).__ready === true,
      undefined, { timeout: 90_000 },
    );
    await page.waitForTimeout(1500);
    return page.evaluate(
      () => (window as unknown as { __fig: { stats: () => Record<string, number> } }).__fig.stats(),
    );
  };
  const standing = await read('pose=stand');
  const seated = await read('pose=seat');
  console.log('[pose] crowd standing', JSON.stringify(standing), 'seated', JSON.stringify(seated));
  expect(seated.drawCalls).toBe(standing.drawCalls);
  // Skeleton.useTextureToStoreBoneMatrices defaults TRUE, which would give
  // every soul in the hall its own little bone texture. Forced off in pose.ts;
  // this is what notices if that ever regresses.
  expect(seated.textures).toBe(standing.textures);
  expect(seated.drawCalls).toBeLessThan(400);
});

test('pose sheet — every pose, at the angle the game looks from', async ({ page }) => {
  test.skip(ONLY !== '' && ONLY !== 'pose', 'FIG_ONLY set');
  for (const pose of ['stand', 'seat', 'rest', 'kneel', 'work', 'warm']) {
    // pitch 61 is betaFar: the interior camera's steepest look-down.
    await shoot(page, `pose=${pose}&angle=30&pitch=61`, `pose-${pose}-above`);
    await shoot(page, `pose=${pose}&angle=90&pitch=4&floor=0`, `pose-${pose}-profile`);
  }
  // ON the real furnishing. A figure alone can be judged for shape but never
  // for CONTACT — whether the body is on the bench or three centimetres
  // through it only shows with the bench there.
  for (const [pose, prop, view] of [
    ['seat', 'Chair', 'angle=75&pitch=12'],
    ['seat', 'Bench', 'angle=75&pitch=12'],
    ['rest', 'Bed', 'angle=40&pitch=45'],
    ['work', 'Table', 'angle=75&pitch=12'],
    ['warm', 'Hearth', 'angle=75&pitch=12'],
  ] as const) {
    await shoot(page, `pose=${pose}&prop=${prop}&${view}`, `pose-${pose}-on-${prop.toLowerCase()}`);
  }
});

test('the hood does not swell through the wind cycle', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  // THE regression this guards: the wind mask keys off drape.y, the height up
  // the piece. Applied to the brim — whose drape.y is the angle around its own
  // tube — most of the ring reads as "down at the hem" and is thrown about by
  // ten times its own thickness, so the hood swells and shrinks with the camera
  // dead still. Reported from an actual room; invisible to every check here,
  // because every shot on this bench is wind-FROZEN. Hence ?t=, which parks the
  // clock at a chosen instant with the wind still blowing.
  const widths: number[] = [];
  for (const t0 of ['0', '1.1', '2.3', '3.2', '4.8', '6.0']) {
    await page.goto(`/figureview.html?body=mean_man&angle=20&zoom=head&t=${t0}`);
    await page.waitForFunction(
      () => (window as unknown as { __ready?: boolean }).__ready === true,
      undefined, { timeout: 60_000 },
    );
    await page.waitForTimeout(250);
    widths.push(await hoodWidth(page));
  }
  console.log('[windcycle] hood widths', JSON.stringify(widths));
  expect(Math.min(...widths)).toBeGreaterThan(0);
  // The skirt may billow all it likes; the hood must hold its shape.
  expect(Math.max(...widths) - Math.min(...widths)).toBeLessThanOrEqual(3);
});

test('hero sheet — one figure, every angle', async ({ page }) => {
  test.skip(ONLY === 'sweep', 'FIG_ONLY=sweep');
  const hero = process.env.FIG_HERO ?? 'slight_lady';
  const shots: Array<[string, string]> = [
    ['front', 'angle=0'],
    ['three-quarter', 'angle=40'],
    ['profile', 'angle=90'],
    ['back', 'angle=180'],
    ['head', 'angle=25&zoom=head'],
    ['torso', 'angle=25&zoom=torso'],
    ['hem', 'angle=25&zoom=hem'],
  ];
  for (const [label, q] of shots) {
    await shoot(page, `body=${hero}&${q}`, `hero-${hero}-${label}`);
  }
  // The same figure read against a pale backdrop, the way the reference does.
  await shoot(page, `body=${hero}&angle=40&bg=light`, `hero-${hero}-light`);
  // And its topology, for diagnosing what the shading is sitting on.
  await shoot(page, `body=${hero}&angle=40&wire=1`, `hero-${hero}-wire`);
  // Arms in use: the gesture swings the cloth, since there are no sleeves.
  await shoot(page, `body=${hero}&angle=30&arms=0.55`, `hero-${hero}-arms`);
});

test('fold sweep', async ({ page }) => {
  test.skip(ONLY !== 'sweep', 'FIG_ONLY=sweep only');
  for (const f of ['0.5', '1.5', '3', '5']) {
    await shoot(page, `body=slight_lady&angle=40&zoom=torso&foldamp=${f}`, `sweep-fold-${f}`);
  }
  for (const h of ['0.25', '0.4', '0.6']) {
    await shoot(page, `body=slight_lady&angle=15&zoom=head&headtone=${h}`, `sweep-head-${h}`);
  }
});

test('crowd holds the draw budget', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.goto('/figureview.html?crowd=44&angle=20&zoom=full');
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined, { timeout: 90_000 },
  );
  // Let the render loop settle so the FPS reading means something.
  await page.waitForTimeout(2500);
  const stats = await page.evaluate(
    () => (window as unknown as { __fig: { stats: () => Record<string, number> } }).__fig.stats(),
  );
  console.log('[crowd]', JSON.stringify(stats));
  await page.screenshot({ path: path.join(OUT, 'crowd-44.png') });
  // The doctrine budget (game/src/core/PerfHUD.ts): drawCalls < 400.
  expect(stats.figures).toBe(44);
  expect(stats.drawCalls).toBeLessThan(400);
});

test('aura vs glow', async ({ page }) => {
  test.skip(ONLY !== 'aura', 'FIG_ONLY=aura only');
  for (const inner of ['0.44', '0.70', '0.95']) {
    await shoot(page, `body=slight_lady&angle=25&station=servant&moodname=sad&inner=${inner}`, `aura-inner-${inner}`);
  }
  await shoot(page, 'body=slight_lady&angle=25&station=servant&moodname=sad&glow=1&inner=0.44', 'aura-with-glow');
});

test('mood sheet', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  for (const mood of ['calm', 'happy', 'sad', 'angry', 'afraid', 'proud']) {
    await shoot(page, `body=mean_man&angle=25&moodname=${mood}`, `mood-${mood}`);
  }
});

test('station sheet', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  for (const st of ['servant', 'commoner', 'merchant', 'clergy', 'officer', 'noble', 'ruler']) {
    await shoot(page, `body=mean_man&angle=25&station=${st}`, `station-${st}`);
  }
  // Both channels at once: a furious ruler — purple cloth, red rim.
  await shoot(page, 'body=mean_man&angle=25&station=ruler&moodname=angry', 'station-ruler-angry');
  await shoot(page, 'body=slight_lady&angle=25&station=servant&moodname=sad', 'station-servant-sad');
});

test('contact sheet — all four bodies', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  await page.setViewportSize({ width: 1500, height: 900 });
  await shoot(page, 'grid=1&angle=25', 'sheet-all-dark');
  await shoot(page, 'grid=1&angle=25&bg=light', 'sheet-all-light');
  await shoot(page, 'grid=1&angle=25&bg=mid', 'sheet-all-mid');
});

test('per-body three-quarters', async ({ page }) => {
  test.skip(ONLY !== '', 'FIG_ONLY set');
  for (const b of BODIES) {
    await shoot(page, `body=${b}&angle=40`, `body-${b}`);
  }
});

test('hood from above — the angle the game actually looks from', async ({ page }) => {
  test.skip(ONLY !== 'hood', 'FIG_ONLY=hood only');
  // The hero sheet shoots at pitch 4: eye level with a standing figure. The
  // INTERIOR camera looks steeply DOWN, and from up there you see into the
  // cowl rather than at it — which is where the hood was reported as "weird".
  // Every body, every plausible elevation.
  for (const body of BODIES) {
    for (const pitch of ['4', '25', '45', '65']) {
      await shoot(page, `body=${body}&angle=20&pitch=${pitch}&zoom=head`,
                  `hood-${body}-pitch${pitch}`);
    }
  }
});
