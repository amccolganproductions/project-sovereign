import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole } from './helpers';

/**
 * Weather (M9) — the particles AND the light.
 *
 * The light half is the half that is easy to ship broken, because a grey day
 * and a dim day look alike in a thumbnail and are completely different things:
 * a cloud layer is a DIFFUSER, so the key softens and cools while the fill
 * goes UP. Get that backwards and rain just reads as a late afternoon. So the
 * assertions are on the atmosphere's own numbers either side of the change.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts weather-probe
 */

const OUT = process.env.WEATHER_SHOT_DIR ?? path.resolve('test/out/weather');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

async function settlementId(request: import('@playwright/test').APIRequestContext) {
  const world = await (await request.get(`${BACKEND}/api/world/overworld`)).json();
  return (world.locations as { id: string; type: string }[]).find((l) => l.type === 'Settlement')!
    .id;
}

/** Walk to a named hour so a night run cannot pass a daylight assertion. */
async function walkToDay(page: import('@playwright/test').Page) {
  for (let i = 0; i < 24; i++) {
    const a = await page.evaluate(() => window.__sovereign.atmos());
    if (a && a.night < 0.05) return a;
    await page.evaluate(() => window.__sovereign.tick(120));
    await page.waitForTimeout(800);
  }
  return await page.evaluate(() => window.__sovereign.atmos());
}

test('a clear day and a wet one are different light, not just different particles', async ({
  page,
  request,
}) => {
  const logs = collectConsole(page);
  const sid = await settlementId(request);

  await bootGame(page, { gfx: 'medium', sky: 'clear' });
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), sid);
  await page.waitForTimeout(2500);
  const clear = (await walkToDay(page))!;
  await page.screenshot({ path: path.join(OUT, 'a-clear.png') });
  const clearDrops = await page.evaluate(
    () =>
      (window.__sovereign.scene() as unknown as { meshes: { name: string; isEnabled(): boolean }[] })
        .meshes.find((m) => m.name === 'weather')
        ?.isEnabled() ?? null,
  );
  console.log(
    `[weather] clear sunI=${clear.sunIntensity.toFixed(3)} amb=${JSON.stringify(clear.ambient)} drops=${clearDrops}`,
  );
  expect(clearDrops, 'nothing falls on a clear day').toBe(false);

  // Same town, same hour, storm forced.
  await bootGame(page, { gfx: 'medium', sky: 'rain', skyStrength: '0.9' });
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), sid);
  await page.waitForTimeout(2500);
  const wet = (await walkToDay(page))!;
  await page.screenshot({ path: path.join(OUT, 'b-rain.png') });
  const rain = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: { name: string; isEnabled(): boolean; thinInstanceCount: number }[];
    };
    const m = scene.meshes.find((x) => x.name === 'weather');
    return m ? { on: m.isEnabled(), count: m.thinInstanceCount } : null;
  });
  console.log(
    `[weather] rain sunI=${wet.sunIntensity.toFixed(3)} amb=${JSON.stringify(wet.ambient)} drops=${JSON.stringify(rain)}`,
  );

  expect(rain, 'the weather layer exists').not.toBeNull();
  expect(rain!.on, 'and it is drawing in a storm').toBe(true);
  expect(rain!.count, 'with drops in it').toBeGreaterThan(50);

  // THE LIGHT. A diffuser, not a dimmer switch.
  expect(wet.sunIntensity, 'the key softens under cloud').toBeLessThan(clear.sunIntensity * 0.85);
  expect(wet.skyIntensity, 'and the fill goes UP — the cloud IS the light now').toBeGreaterThan(
    clear.skyIntensity,
  );
  const sat = (c: [number, number, number]) => Math.max(...c) - Math.min(...c);
  expect(sat(wet.ambient), 'colour drains out of the bounce').toBeLessThanOrEqual(
    sat(clear.ambient) + 1e-3,
  );

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  expect(errors, 'no console errors under weather').toEqual([]);
});

test('snow falls, and an interior gets the storm through its windows', async ({ page, request }) => {
  const sid = await settlementId(request);
  await bootGame(page, { gfx: 'medium', sky: 'snow', skyStrength: '0.8' });
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), sid);
  await page.waitForTimeout(2500);
  await walkToDay(page);
  await page.screenshot({ path: path.join(OUT, 'c-snow.png') });
  // And from down in the streets. A strategic view is the hardest case for
  // falling weather (a flake is a handful of pixels ninety metres off) and
  // the easiest place to convince yourself something is drawing when it is
  // not — so the close shot is the one that gets read.
  const cam = await page.evaluate(() => window.__sovereign.camera());
  const t = cam?.target ?? [0, 0, 0];
  await page.evaluate(
    ([x, z]) => window.__sovereign.view(x, z, 18),
    [t[0], t[2]] as [number, number],
  );
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(OUT, 'c2-snow-close.png') });
  const snow = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: { name: string; isEnabled(): boolean; thinInstanceCount: number }[];
    };
    const m = scene.meshes.find((x) => x.name === 'weather');
    return m ? { on: m.isEnabled(), count: m.thinInstanceCount } : null;
  });
  console.log(`[weather] snow ${JSON.stringify(snow)}`);
  expect(snow?.on, 'snow falls').toBe(true);

  // Indoors: the storm light must arrive AND it must fall on the grounds —
  // but not one flake of it inside the walls.
  const lot = await (
    await request.get(`${BACKEND}/api/world/settlement/${sid}/lot/1`, { timeout: 120_000 })
  ).json();
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), lot.structure_id);
  await page.waitForTimeout(2500);
  await walkToDay(page);
  await page.screenshot({ path: path.join(OUT, 'd-indoors-in-a-storm.png') });
  const inside = await page.evaluate(() => {
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Array<{
        name: string;
        thinInstanceGetWorldMatrices: () => Array<{ m: Float32Array }>;
      }>;
    };
    const box = scene.meshes.find((m) => m.name === 'weather');
    let live = 0;
    let parked = 0;
    if (box) {
      // The exclusion is expressed as a zero scale, so a parked drop is a
      // drop the building held back — not a missing one.
      for (const w of box.thinInstanceGetWorldMatrices()) {
        if (Math.abs(w.m[5]) > 1e-4) live++;
        else parked++;
      }
    }
    return { hasBox: !!box, live, parked, atmos: window.__sovereign.atmos() };
  });
  console.log(
    `[weather] indoors box=${inside.hasBox} live=${inside.live} parked=${inside.parked}` +
      ` sunI=${inside.atmos?.sunIntensity}`,
  );
  // THIS ASSERTION USED TO READ THE OTHER WAY, and the flip is deliberate.
  // "No weather indoors" was the rule for as long as there was nothing
  // outside the walls to rain on; now the castle grounds exist, the rule is
  // what it always really was — nothing falls INSIDE the walls — and the
  // interior passes its own footprint to the rig as an exclusion rect.
  expect(inside.hasBox, 'the storm reaches the castle grounds').toBe(true);
  expect(inside.live, 'and there are flakes over the fields').toBeGreaterThan(20);
  expect(inside.parked, 'but none inside the walls').toBeGreaterThan(0);
  expect(inside.atmos, 'the interior has an atmosphere').not.toBeNull();
});
