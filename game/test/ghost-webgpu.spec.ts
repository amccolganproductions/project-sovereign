import { expect, test } from '@playwright/test';
import path from 'node:path';
import { collectConsole, OUT } from './helpers';

/**
 * WebGPU ghost-shader probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test ghost-webgpu
 * Headless Playwright rides SwiftShader (no WebGPU adapter), so this spec
 * launches a HEADED Chromium on the real GPU: a browser window appears
 * briefly. Verifies the ghost shader's GLSL→WGSL transpile path end-to-end:
 * the WebGPU engine comes up, the self-hosted glslang/twgsl toolchain loads
 * (NO cdn.babylonjs.com request), the player's figure renders, and the
 * console stays clean (a WGSL compile failure would scream here).
 */

test.use({
  launchOptions: {
    headless: false,
    args: ['--enable-unsafe-webgpu', '--enable-features=Vulkan'],
  },
});

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the ghost shader compiles and renders on WebGPU', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  const cdnHits: string[] = [];
  const notFound: string[] = [];
  page.on('request', (r) => {
    if (r.url().includes('cdn.babylonjs.com')) cdnHits.push(r.url());
  });
  page.on('response', (r) => {
    if (r.status() >= 400) notFound.push(`${r.status()} ${r.url()}`);
  });

  await page.goto('/');
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 60_000,
  });

  const engineLine = logs.find((l) => l.includes('[engine]'));
  console.log('ENGINE:', engineLine);
  expect(engineLine ?? '', 'the WebGPU engine came up (real GPU present)').toContain('WebGPU');

  // Stand in the player's settlement so the ghost shader MUST render.
  const sid = await page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    const chain = hud.location.chain as { id: string }[];
    const world = await (await fetch('http://127.0.0.1:8000/api/world/overworld')).json();
    const locIds = new Set((world.locations as { id: string }[]).map((l) => l.id));
    return chain.find((l) => locIds.has(l.id))?.id ?? null;
  });
  expect(sid, 'player stands in a mapped settlement').not.toBeNull();
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id: id!, focusPlayer: true }),
    sid,
  );
  await page.waitForTimeout(6000);

  const pos = await page.evaluate(() => window.__sovereign.follow.worldOf('player'));
  if (pos) {
    await page.evaluate(({ x, z }) => window.__sovereign.view(x, z, 11), { x: pos.x, z: pos.z });
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: path.join(OUT, 'ghost-webgpu.png') });

  const check = await page.evaluate(() => {
    const ms = window.__sovereign.meshes();
    const fig = ms.find((m: { name: string }) => m.name === 'wisp:player:figure');
    return {
      figure: !!fig && fig.enabled,
      material: fig?.material ?? null,
      drawCalls: window.__sovereign.stats().drawCalls as number,
    };
  });
  console.log('WEBGPU CHECK:', JSON.stringify(check), 'CDN HITS:', cdnHits.length);
  expect(check.figure, 'player ghost figure renders under WebGPU').toBe(true);
  expect(check.material ?? '', 'ghost material bound').toContain('ghost');
  expect(cdnHits, 'transpiler self-hosted — zero cdn.babylonjs.com fetches').toEqual([]);

  // Headed Chrome (unlike headless) requests /favicon.ico, which vite has
  // no answer for — that lone 404 is benign; anything else is a real miss
  // (a broken vendor path would land here).
  console.log('HTTP >=400:', notFound.length ? notFound.join('\n') : '(none)');
  const badHits = notFound.filter((u) => !u.includes('favicon.ico'));
  expect(badHits, 'no missing resources beyond the favicon').toEqual([]);

  const errors = logs
    .filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'))
    .filter((l) => !(l.includes('Failed to load resource') && badHits.length === 0));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors (GLSL→WGSL transpile clean)').toEqual([]);
});
