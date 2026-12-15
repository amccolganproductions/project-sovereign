import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * The clock finally does something.
 *
 * This spec exists because of a failure mode with precedent in this codebase:
 * the world clock is plumbed through ~15 announce sites and, until this epic,
 * had FOUR consumers — all of which only decided whether sleeping pallets were
 * rolled up. A day/night system that silently stopped tracking the hour would
 * look exactly like the flat, hourless world it replaced. So the assertions
 * are on the light's own numbers, not on "a screenshot rendered".
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts day-cycle
 */

const OUT = process.env.DAY_SHOT_DIR ?? path.resolve('test/out/day');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

type Atmos = NonNullable<ReturnType<Window['__sovereign']['atmos']>>;

/** Advance the world clock and let the light finish easing onto it. */
async function advance(page: import('@playwright/test').Page, minutes: number): Promise<Atmos> {
  await page.evaluate((m) => window.__sovereign.tick(m), minutes);
  // The dress targets a WORLD minute but eases on REAL time — a walk across
  // town has to slide the light, not step it. ~1s covers the settle.
  await page.waitForTimeout(1500);
  const a = await page.evaluate(() => window.__sovereign.atmos());
  expect(a, 'the scene has an atmosphere (a metadata clobber returns null here)').not.toBeNull();
  return a!;
}

const dist = (a: [number, number, number], b: [number, number, number]) =>
  Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

test('a day passes over a town and the light moves with it', async ({ page, request }) => {
  await bootGame(page, { gfx: 'medium' }); // look-dev: shadows ON
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const sid = world.locations.find((l: { type: string }) => l.type === 'Settlement')?.id;
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), sid);
  await page.waitForTimeout(2500);

  // --- shadows: the generator AND its receivers -------------------------
  //
  // `receiveShadows` defaults to FALSE and this repo set it nowhere before
  // now. A generator with a perfect caster list and no receivers renders
  // absolutely nothing, and it reads as "the shadow map is broken" rather
  // than as one missing line — so both halves are asserted, not just the
  // generator's existence.
  const shadows = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as {
      lights: Array<{ name: string; getShadowGenerator?: () => unknown }>;
      meshes: Array<{ name: string; receiveShadows: boolean }>;
    };
    const sun = scene.lights.find((l) => l.name === 'sun');
    return {
      gen: !!sun?.getShadowGenerator?.(),
      receivers: scene.meshes.filter((m) => m.receiveShadows).map((m) => m.name),
    };
  });
  console.log(`[shadows] gen=${shadows.gen} receivers=${shadows.receivers.join(', ')}`);
  expect(shadows.gen, 'the sun has a cascaded shadow generator at gfx=medium').toBe(true);
  expect(shadows.receivers.length, 'and something is set to RECEIVE them').toBeGreaterThan(0);
  // (the old terrain mesh, or the open country's chunks round castle grounds, PLAN_WILD W2)
  expect(shadows.receivers.some((n) => n === 'terrain' || n.startsWith('wild:ground:')), 'the ground above all').toBe(true);

  // START FROM DAYLIGHT. Six samples four hours apart cover a day from
  // wherever they begin, but the ambient RATIO below compares the brightest
  // sample to the darkest, and where the walk begins decides whether it ever
  // reaches full noon. Pinning the start makes the whole spec independent of
  // what ran before it — which is how it first failed.
  for (let i = 0; i < 24; i++) {
    const a = await page.evaluate(() => window.__sovereign.atmos());
    if (a && a.night < 0.05) break;
    await page.evaluate(() => window.__sovereign.tick(120));
    await page.waitForTimeout(900);
  }

  const seen: Atmos[] = [];
  // Four hours apart, six times: a whole day and a bit, so dawn, noon, dusk
  // and deep night all land in the sample.
  for (let i = 0; i < 6; i++) {
    const a = i === 0
      ? (await page.evaluate(() => window.__sovereign.atmos()))!
      : await advance(page, 240);
    seen.push(a);
    console.log(
      `[hour] min=${a.minute} night=${a.night} sunI=${a.sunIntensity}`
      + ` sunDir=${JSON.stringify(a.sunDir)} amb=${JSON.stringify(a.ambient)}`,
    );
    await page.screenshot({ path: path.join(OUT, `town-${String(a.minute).padStart(4, '0')}.png`) });
  }

  // The world clock actually reached the light.
  const minutes = new Set(seen.map((s) => s.minute));
  expect(minutes.size, 'the hour advanced (tick reached worldMinute)').toBeGreaterThan(3);

  // The SUN MOVED. This is the assertion the whole milestone rests on: a
  // system that quietly stopped consuming the clock would still render, still
  // screenshot, and still pass every other test in the suite.
  const swing = Math.max(...seen.map((s) => dist(s.sunDir, seen[0].sunDir)));
  console.log(`[swing] max sunDir travel across the day = ${swing.toFixed(3)}`);
  expect(swing, 'the sun swings across the sky over a day').toBeGreaterThan(0.5);

  // And it got DARK. The ambient floor is the one dial every flatMat surface
  // reads, so this is the number that decides whether night is night.
  const lum = (c: [number, number, number]) => (c[0] + c[1] + c[2]) / 3;
  const brightest = Math.max(...seen.map((s) => lum(s.ambient)));
  const darkest = Math.min(...seen.map((s) => lum(s.ambient)));
  console.log(`[ambient] ${darkest.toFixed(3)} .. ${brightest.toFixed(3)}`);
  expect(brightest / Math.max(1e-4, darkest), 'night is meaningfully darker than noon')
    .toBeGreaterThan(1.8);
  // ...and never so dark that a flatMat surface is arithmetically black. The
  // brightness slider is the escape hatch, but the floor still has a floor.
  expect(darkest, 'never true black — that is unnavigable, not atmospheric').toBeGreaterThan(0.02);

  // The sky behind the world tracks it too. clearColor is written straight to
  // the framebuffer WITHOUT the grade, so this is a raw authored value and a
  // stuck one is plainly visible as "the sky never changed".
  const skySwing = Math.max(...seen.map((s) => dist(s.clearColor, seen[0].clearColor)));
  console.log(`[sky] max clearColor travel = ${skySwing.toFixed(3)}`);
  expect(skySwing, 'the horizon colour tracks the hour').toBeGreaterThan(0.15);
});

test('a room entered after dark is dark on its FIRST frame', async ({ page, request }) => {
  // The regression this exists for: 'sovereign:time' fires when time
  // ADVANCES, so a scene built before the first clock payload landed took
  // dressForMinute's noon fallback and then sat there waiting for an advance
  // that never came. A keep entered at ten at night rendered in full
  // daylight, sunlight on the floorboards, with its own clock plaque reading
  // 10:13 PM three inches above it. Nothing ticks in this test on purpose.
  await bootGame(page, { gfx: 'medium' });
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const sid = world.locations.find((l: { type: string }) => l.type === 'Settlement')?.id;
  const lot = await (await request.get(`${BACKEND}/api/world/settlement/${sid}/lot/1`, {
    timeout: 90_000,
  })).json();

  // Put the world at a known hour BEFORE entering anything. The boot tier
  // needs a moment to exist before it has an atmosphere to read.
  await page.waitForTimeout(2000);
  await page.evaluate(() => window.__sovereign.tick(1));
  await page.waitForTimeout(1200);
  const before = await page.evaluate(() => window.__sovereign.atmos());
  expect(before, 'the boot tier has an atmosphere').not.toBeNull();
  const toNight = (1320 - before!.minute + 1440) % 1440;
  if (toNight > 0) await page.evaluate((m) => window.__sovereign.tick(m), toNight);
  await page.waitForTimeout(1200);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), lot.structure_id);
  // Deliberately SHORT: this is about the first frames, not about an ease.
  await page.waitForTimeout(1200);
  const a = (await page.evaluate(() => window.__sovereign.atmos()))!;
  console.log(`[first frame] minute=${a.minute} night=${a.night}`);
  await page.screenshot({ path: path.join(OUT, 'entered-at-night.png') });
  expect(a.minute, 'the new scene took the clock it was built under').toBeGreaterThan(1200);
  expect(a.night, 'and it is night in there, not noon').toBeGreaterThan(0.7);
});

test('a keep at midnight is darker than a keep at noon', async ({ page, request }) => {
  await bootGame(page, { gfx: 'medium' }); // look-dev: shadows ON
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  const sid = world.locations.find((l: { type: string }) => l.type === 'Settlement')?.id;
  const lot = await (await request.get(`${BACKEND}/api/world/settlement/${sid}/lot/1`, {
    timeout: 90_000,
  })).json();
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), lot.structure_id);
  await page.waitForTimeout(2500);

  // Two NAMED hours, walked to explicitly. Sampling every four hours from
  // wherever the clock happened to be made this order-dependent: run it after
  // a test that leaves the world at ten at night and the six samples land
  // somewhere else entirely. What is being asserted is noon versus midnight,
  // so the test should say noon and midnight.
  const lum = (a: Atmos) => (a.ambient[0] + a.ambient[1] + a.ambient[2]) / 3;
  // Walk toward a CONDITION, not to a number. `tick(n)` is not exact — a tick
  // also bills whatever the world did during it — so asking for minute 1320
  // and asserting you arrived is a test about the clock's arithmetic, not
  // about the light. Step until it is properly day, then until it is properly
  // night, and read what is actually there.
  const walkUntil = async (want: (a: Atmos) => boolean): Promise<Atmos> => {
    let a = (await page.evaluate(() => window.__sovereign.atmos()))!;
    for (let i = 0; i < 24 && !want(a); i++) a = await advance(page, 120);
    return a;
  };
  const readings: Array<{ min: number; amb: number; night: number }> = [];
  for (const want of [(a: Atmos) => a.night < 0.05, (a: Atmos) => a.night > 0.9]) {
    const a = await walkUntil(want);
    readings.push({ min: a.minute, amb: lum(a), night: a.night });
    await page.screenshot({ path: path.join(OUT, `room-${String(a.minute).padStart(4, '0')}.png`) });
  }
  console.log(`[room] ${JSON.stringify(readings)}`);

  const day = readings.filter((r) => r.night < 0.2);
  const dark = readings.filter((r) => r.night > 0.5);
  expect(day.length, 'the sample caught daylight').toBeGreaterThan(0);
  expect(dark.length, 'the sample caught night').toBeGreaterThan(0);
  const dayAmb = Math.max(...day.map((r) => r.amb));
  const nightAmb = Math.min(...dark.map((r) => r.amb));
  console.log(`[room ambient] day=${dayAmb.toFixed(3)} night=${nightAmb.toFixed(3)}`);
  expect(dayAmb / Math.max(1e-4, nightAmb), 'a room goes dark after dark').toBeGreaterThan(1.8);
});
