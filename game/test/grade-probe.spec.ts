import { expect, test } from '@playwright/test';

/**
 * Guard rails for the house colour grade (render/palette.ts).
 *
 *   npx playwright test --config playwright.figure.config.ts grade-probe
 *
 * Fast and deterministic: vite only, no backend, no venv, no llama. Unlike
 * figure-view.spec.ts (beauty shots for a human to judge) this one asserts,
 * because all three properties below fail SILENTLY — the picture still
 * renders, it just renders wrong, and nobody notices for weeks.
 *
 * Every shot is parked twice over: `wind=0` kills the deformation amplitude
 * and `t=` parks the shader clock. Both are needed — a cycle that only shows
 * mid-swing is invisible to a wind-frozen shot, which is how the hood
 * inflation bug once hid.
 */

const PARKED = 'wind=0&t=3';

async function shoot(page: import('@playwright/test').Page, query: string): Promise<Buffer> {
  await page.goto(`/figureview.html?${PARKED}&${query}`);
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined,
    { timeout: 60_000 },
  );
  // Let any shader compile settle before the grab.
  await page.waitForTimeout(500);
  return page.screenshot();
}

test('the grade is applied INLINE, never through a post-process', async ({ page }) => {
  await page.goto(`/figureview.html?${PARKED}&body=slight_lady`);
  await page.waitForFunction(
    () => (window as unknown as { __ready?: boolean }).__ready === true,
    undefined,
    { timeout: 60_000 },
  );
  const ip = await page.evaluate(() => {
    const s = (window as unknown as { __fig: { scene: {
      imageProcessingConfiguration: {
        isEnabled: boolean; applyByPostProcess: boolean;
        toneMappingEnabled: boolean; toneMappingType: number; exposure: number;
      };
    } } }).__fig.scene;
    const c = s.imageProcessingConfiguration;
    return {
      isEnabled: c.isEnabled,
      applyByPostProcess: c.applyByPostProcess,
      toneMappingEnabled: c.toneMappingEnabled,
      toneMappingType: c.toneMappingType,
      exposure: c.exposure,
    };
  });

  // The grade is on at all — without this the two shots below would match
  // for the boring reason and the whole file would pass vacuously.
  //
  // `isEnabled` is a WEAK check and is here only for completeness: Babylon
  // defaults it to true, so it passes whether or not applyHouseGrade ever
  // ran. The load-bearing checks are the ones below, whose Babylon defaults
  // are false / 1.0 / 1.0 — they can only hold if the grade was applied.
  // (This distinction is not academic: a stale reused vite dev server served
  // pre-edit modules and only the toneMapping assertion noticed.)
  expect(ip.isEnabled, 'grade is enabled').toBe(true);
  expect(ip.toneMappingEnabled, 'tone mapping is on').toBe(true);
  expect(ip.toneMappingType, 'ACES').toBe(1);
  // A range, not a constant: exposure is a tuning knob and this file should
  // not need editing every time it moves. The bound is there to catch it
  // being zeroed or left at Babylon's default 1.0, which would silently undo
  // the compensation ACES needs to deepen without dimming.
  expect(ip.exposure).toBeGreaterThan(1.2);
  expect(ip.exposure).toBeLessThan(1.8);

  // THE line that matters. `applyByPostProcess: true` inserts an
  // ImageProcessingPostProcess, which flips every StandardMaterial to emit
  // LINEAR while the ghost shader keeps writing gamma — and the ghosts are
  // alpha-blended INTO that buffer, so the blend itself lands in the wrong
  // space and no later conversion can undo it. Attaching a
  // DefaultRenderingPipeline with hdr:true sets this flag as a side effect,
  // which is exactly how this regresses.
  expect(ip.applyByPostProcess, 'grade must stay inline, not post-process').toBe(false);
});

test('the grade never reaches the ghost shader', async ({ page }) => {
  // `floor=0` drops the ground disc, the one StandardMaterial in the bench,
  // leaving only ShaderMaterial figures over a cleared background. Image
  // processing is a material-level define; a ShaderMaterial has no such
  // plumbing, so grading the scene must not move a single figure pixel.
  const graded = await shoot(page, 'body=slight_lady&angle=40&floor=0&grade=1');
  const raw = await shoot(page, 'body=slight_lady&angle=40&floor=0&grade=0');
  expect(
    graded.equals(raw),
    'figure pixels must be identical graded vs ungraded — the ghost shader is untouched',
  ).toBe(true);
});

test('the grade does reach the world', async ({ page }) => {
  // The positive control for the test above. The ground disc IS a
  // StandardMaterial, so with it in frame the two shots must DIFFER. If this
  // ever passes-as-equal, the grade has silently stopped applying and the
  // inertness test above is proving nothing.
  const graded = await shoot(page, 'body=slight_lady&angle=40&grade=1');
  const raw = await shoot(page, 'body=slight_lady&angle=40&grade=0');
  expect(
    graded.equals(raw),
    'the graded world must differ from the ungraded one, or the grade is a no-op',
  ).toBe(false);
});
