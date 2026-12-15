import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * THE FACE OVER THE HEAD, AT EVERY ZOOM.
 *
 *   # a world copy with painted faces in it, then:
 *   $env:SOVEREIGN_WORLD_DIR='<copy>'; $env:SOVEREIGN_NO_LLM='1'
 *   backend\.venv\Scripts\python.exe -m uvicorn main:app --port 8333
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8333'
 *   npx playwright test --config playwright.pips.config.ts pip-zoom-probe
 *
 * Three complaints, one probe. The pip hung too far off the head and drifted
 * further the closer the camera came (a gap measured in metres); it never grew
 * when a body filled the screen (a hard 26px); and in a full hall, painted
 * souls kept a text nameplate because the crowd cap was spent on CANDIDATES
 * before anyone knew who had a face.
 *
 * SOVEREIGN_NO_LLM is right here and only here: nothing in this probe asks a
 * soul to speak. It is the geometry of the overlay under a live roster.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

interface PipRead {
  count: number;
  sizes: number[];
  /** Pip bottom edge → that soul's own wisp on screen, in CSS pixels. */
  lifts: Record<string, number>;
  /** How many screen pixels a metre of world covers at this zoom. */
  ppm: number;
  radius: number;
}

/**
 * Read every drawn pip, its size, and how far it floats over the body it
 * belongs to — plus the scale of the world at this zoom.
 *
 * Measuring the LIFT rather than the clearance is what makes the reading
 * honest. A lift is two things added together: a fixed climb up the body to
 * the crown, which is world-space and so scales with the zoom, and the
 * clearance held back over the hood, which must NOT. One reading cannot tell
 * them apart; two readings at different zooms can, and the spec solves for the
 * clearance rather than asserting on a number the code hands it.
 */
const readPips = async (page: import('@playwright/test').Page): Promise<PipRead> =>
  page.evaluate(() => {
    const sizes: number[] = [];
    const lifts: Record<string, number> = {};
    for (const el of document.querySelectorAll<HTMLElement>('.avatar-pip')) {
      if (getComputedStyle(el).visibility === 'hidden') continue;
      const face = el.querySelector<HTMLElement>('.hud-portrait');
      const cid = el.dataset.cid;
      if (!face || !cid) continue;
      const r = face.getBoundingClientRect();
      if (r.width === 0) continue;
      sizes.push(Math.round(r.width));
      const body = window.__sovereign.follow.screenOf(cid);
      if (body) lifts[cid] = body.y - r.bottom;
    }
    // A metre, in pixels, taken at the player's own feet.
    const p = window.__sovereign.player.world();
    let ppm = 0;
    if (p) {
      const a = window.__sovereign.project(p.x, 0, p.z);
      const b = window.__sovereign.project(p.x, 1, p.z);
      if (a && b) ppm = Math.abs(a.y - b.y);
    }
    return {
      count: sizes.length,
      sizes,
      lifts,
      ppm,
      radius: window.__sovereign.camera()?.radius ?? -1,
    };
  });

/**
 * Zoom with the WHEEL, which is the only honest way to do it.
 *
 * `view()` re-aims the camera at floor level, and the council hall is three
 * storeys up — from inside the keep that parks it in stone. Writing
 * `camera.radius` is no better: CameraRig eases the live radius back to its
 * own goal every frame, so a direct write is undone before the next read. The
 * wheel moves the GOAL, which is what a player's hand moves.
 */
const zoom = async (
  page: import('@playwright/test').Page,
  dir: 'in' | 'out',
  steps: number,
): Promise<void> => {
  const canvas = page.locator('canvas').first();
  const box = await canvas.boundingBox();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  for (let i = 0; i < steps; i++) {
    await page.mouse.wheel(0, dir === 'in' ? -240 : 240);
    await page.waitForTimeout(60);
  }
  // The rig eases; let it arrive, and let the faces fade in behind it.
  await page.waitForTimeout(1200);
};

test('a face sits on the head at every zoom, and every painted soul in the hall gets one', async ({
  page,
}) => {
  fs.mkdirSync(OUT, { recursive: true });
  const logs = collectConsole(page);
  await bootGame(page, { gfx: 'medium' });

  // Into his own keep. `goto('interior')` with no id is the canned demo jump —
  // the id is the thing that puts him under his OWN roof, where the council he
  // is already sitting in has filled the hall.
  const keep = await page.evaluate(async (api) => {
    const hud = (await (await fetch(`${api}/api/player/hud`)).json()) as {
      home?: { id: string; name: string };
    };
    const fort = hud.home?.id;
    if (!fort) return null;
    const s = (await (await fetch(`${api}/api/world/settlement/${fort}`)).json()) as {
      layout: { buildings: { name: string }[] };
    };
    const idx = s.layout.buildings.findIndex((b) => b.name === 'Keep');
    const lot = (await (
      await fetch(`${api}/api/world/settlement/${fort}/lot/${idx}`)
    ).json()) as { structure_id: string };
    return lot.structure_id;
  }, process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000');
  expect(keep, 'the HUD knows his seat').toBeTruthy();
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!);

  // The hall fills as the council gathers; wait for faces, not for a timer.
  await page.waitForFunction(
    () => document.querySelectorAll('.avatar-pip').length > 0,
    undefined,
    { timeout: 120_000 },
  );
  await page.waitForTimeout(2_000); // let the slower portraits land

  const room = await page.evaluate(
    async (api) =>
      (await (await fetch(`${api}/api/room`)).json()) as {
        npcs: { id: string; name: string; met: boolean }[];
      },
    process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000',
  );
  const met = room.npcs.filter((n) => n.met);

  // WHO IS ACTUALLY PAINTED. A hall's population turns over minute by minute
  // as souls walk in and out, so "this room holds more than fourteen" is not
  // a fact a spec can rest on. Ask the thing that actually decides whether a
  // face can be drawn — the portrait route — and hold the drawn count against
  // THAT. 404 is the honest answer for an unpainted soul and costs nothing.
  const painted = await page.evaluate(
    async ([api, ids]) => {
      const out: string[] = [];
      for (const cid of ids as string[]) {
        const r = await fetch(`${api}/api/character/${encodeURIComponent(cid)}/portrait`);
        if (r.ok) out.push(cid);
      }
      return out;
    },
    [process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000', met.map((n) => n.id)] as const,
  );
  console.log(
    `[hall] ${room.npcs.length} souls, ${met.length} met, ${painted.length} of them painted`,
  );

  const far = await zoom(page, 'out', 8).then(() => readPips(page));
  await page.screenshot({ path: path.join(OUT, 'pip-zoom-far.png') });
  const mid = await zoom(page, 'in', 4).then(() => readPips(page));
  await page.screenshot({ path: path.join(OUT, 'pip-zoom-mid.png') });
  const near = await zoom(page, 'in', 10).then(() => readPips(page));
  await page.screenshot({ path: path.join(OUT, 'pip-zoom-near.png') });

  for (const [label, r] of [['far', far], ['mid', mid], ['near', near]] as const) {
    console.log(
      `[${label}] radius=${r.radius.toFixed(1)} ppm=${r.ppm.toFixed(1)} pips=${r.count} ` +
        `sizes=${r.sizes.join(',')}`,
    );
  }

  // THE CAP IS ON FACES, NOT CANDIDATES.
  //
  // The old rule trimmed the LABELLED roster to fourteen before anyone knew
  // who owned a portrait, so unpainted souls held slots that showed nothing
  // and painted souls past the cut kept a text nameplate. Whatever the hall's
  // population happens to be this minute, every painted soul in it must be
  // wearing their face at the wide zoom, where the whole room is in frame.
  expect(painted.length, 'some souls in this hall have been painted').toBeGreaterThan(2);
  expect(
    far.count,
    'every painted soul in the room wears their face (up to the crowd cap)',
  ).toBeGreaterThanOrEqual(Math.min(14, painted.length));

  // THE CLEARANCE IS IN PIXELS, AND THE CLIMB IS TO THE CROWN.
  //
  // For each soul seen at both zooms: lift = climb_m × ppm + clearance_px.
  // Two readings, two unknowns. The old code would solve to climb ≈ 0.95m (a
  // grounded body's chest) with a clearance of zero; the crown of a standing
  // soul is far higher, and the clearance is a handful of pixels that does not
  // move when the camera does.
  const shared = Object.keys(far.lifts).filter((cid) => cid in near.lifts);
  expect(shared.length, 'some souls are visible at both zooms').toBeGreaterThan(2);
  const climbs: number[] = [];
  const clearances: number[] = [];
  for (const cid of shared) {
    const climb = (near.lifts[cid] - far.lifts[cid]) / (near.ppm - far.ppm);
    climbs.push(climb);
    clearances.push(far.lifts[cid] - climb * far.ppm);
  }
  const avg = (xs: number[]): number => xs.reduce((a, b) => a + b, 0) / (xs.length || 1);
  console.log(
    `[solve] climb=${avg(climbs).toFixed(2)}m clearance=${avg(clearances).toFixed(1)}px ` +
      `(n=${shared.length})`,
  );
  expect(avg(climbs), 'the pip climbs to the crown, not the chest').toBeGreaterThan(1.2);
  expect(avg(clearances), 'and the clearance over the hood is a few pixels, not metres')
    .toBeLessThan(24);

  // THE FACE GROWS WITH THE BODY. Leaning in must buy a bigger circle.
  expect(avg(near.sizes), 'a close body earns a bigger face').toBeGreaterThan(avg(far.sizes) + 4);
  expect(Math.max(...near.sizes), 'and never a badge').toBeLessThanOrEqual(96);
  expect(Math.min(...far.sizes), 'nor smaller than the floor').toBeGreaterThanOrEqual(26);

  fs.writeFileSync(path.join(OUT, 'console.log'), logs.join('\n'));
  expect(logs.filter((l) => l.startsWith('[pageerror]'))).toEqual([]);
});
