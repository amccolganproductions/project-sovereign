import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * The conversation camera.
 *
 * The blocking finding this was built against: `beta` could not be set from
 * outside at all. It is a pure function of radius (CameraRig.betaFor) and is
 * RE-IMPOSED in update() every frame, so an external write was erased within
 * two frames. The rig's most oblique setting is betaClose — 1.24 indoors,
 * about 19 degrees above the horizon — and eye level is PI/2. So the numbers
 * here are the point: beta has to cross well past 1.24, and it has to come
 * back when the camera is handed over.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test --config playwright.atmos.config.ts cinematic-probe
 */

const OUT = process.env.CINE_SHOT_DIR ?? path.resolve('test/out/cinema');

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

test('a conversation drops the camera to eye level, and the chip hands it back', async ({
  page,
}) => {
  test.setTimeout(240_000);
  await bootGame(page);

  // Stand in a keep's hall, where there are people to talk to.
  const keep = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    type Loc = { id: string; type: string; name: string };
    const fort = (world.locations as Loc[]).find((l) => /Castle|Fort|Keep/i.test(l.type));
    if (!fort) return null;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    if (idx < 0) return null;
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall =
      (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall')
      ?? (b.rooms as { id: string }[])[0];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return lot.structure_id as string;
  }, BACKEND);
  test.skip(!keep, 'no keep in this world');

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!);
  await page.waitForTimeout(4000);

  const before = await page.evaluate(() => window.__sovereign.camera());
  expect(before, 'an interior has an ArcRotate rig').not.toBeNull();
  console.log(`[before] beta=${before!.beta.toFixed(3)} radius=${before!.radius.toFixed(1)}`);
  await page.screenshot({ path: path.join(OUT, 'a-strategy.png') });

  const mark = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    return ((r.npcs as { id: string; name: string }[]) ?? [])[0] ?? null;
  }, BACKEND);
  test.skip(!mark, 'nobody shares the hall at this hour');
  console.log(`[mark] ${mark!.name}`);

  await page.evaluate((cid) => window.__sovereignTalk?.(cid), mark!.id);
  await expect(page.locator('.dialogue-panel'), 'the parley opens').toBeVisible();
  // The rig eases; the house smoother is ~95% in 575ms.
  await page.waitForTimeout(2200);

  const during = await page.evaluate(() => window.__sovereign.camera());
  console.log(
    `[during] beta=${during!.beta.toFixed(3)} radius=${during!.radius.toFixed(1)}`
    + ` alpha=${during!.alpha.toFixed(3)}`,
  );
  await page.screenshot({ path: path.join(OUT, 'b-two-shot.png') });

  // betaClose indoors is 1.24 — the rig's most oblique setting. Anything past
  // it is a pitch the rig could not previously reach at all.
  expect(during!.beta, 'the camera dropped toward eye level').toBeGreaterThan(1.35);
  expect(during!.beta, 'but is still looking slightly down, not up').toBeLessThan(Math.PI / 2);
  expect(during!.radius, 'and moved in to a two-shot').toBeLessThan(before!.radius);

  // The chip is the affordance that always works — Alt+C needs the canvas or
  // the dialogue input, and this is the same code path either way.
  const chip = page.locator('.hud-cinema');
  await expect(chip, 'the chip appears with the conversation').toBeVisible();
  await chip.click();
  await page.waitForTimeout(1600);
  const off = await page.evaluate(() => window.__sovereign.camera());
  console.log(`[toggled off] beta=${off!.beta.toFixed(3)}`);
  await page.screenshot({ path: path.join(OUT, 'c-toggled-off.png') });
  expect(off!.beta, 'the toggle hands the pitch back to the rig').toBeLessThan(1.32);

  await chip.click();
  await page.waitForTimeout(1600);
  const back = await page.evaluate(() => window.__sovereign.camera());
  console.log(`[toggled on] beta=${back!.beta.toFixed(3)}`);
  expect(back!.beta, 'and takes it again').toBeGreaterThan(1.35);

  // --- the exit ----------------------------------------------------------
  // closeParley is the ONE reliable way out: all seven documented exits funnel
  // through it. hooks.onEnded() is NOT (it is tier-owned, and the road tier
  // passes `() => undefined`).
  // Focus is on the chip — a DOM button — after those clicks, and the parley's
  // Escape lives on Babylon's scene keyboard observable, which only hears the
  // canvas. Same toll castle-probe.spec.ts:81 pays.
  await page.mouse.click(300, 300);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(1800);
  const after = await page.evaluate(() => window.__sovereign.camera());
  console.log(`[after] beta=${after!.beta.toFixed(3)}`);
  await page.screenshot({ path: path.join(OUT, 'd-released.png') });
  expect(after!.beta, 'the conversation ending releases the pitch').toBeLessThan(1.32);
  await expect(chip, 'and the chip goes with it').toBeHidden();
});
