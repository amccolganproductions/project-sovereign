import { expect, test } from '@playwright/test';
import path from 'node:path';
import { collectConsole, OUT } from './helpers';

/**
 * Black-floor regression probe — run explicitly with:
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'
 *   npx playwright test floor-black-mips
 *
 * VRAM churn (llama/painters trading the GPU) can zero the upper mip levels
 * of the procedural floor textures while mip 0 survives: floors render lit
 * near the camera and pitch black beyond. This probe simulates that exact
 * corruption via GL, confirms the black state appears, then waits for the
 * selfHealMips heartbeat to re-upload the canvas and verifies the floors
 * come back on their own.
 */

const BACKEND = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';
const FRONTEND = process.env.SOVEREIGN_TEST_FRONTEND ?? 'http://localhost:5173';

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

/* eslint-disable @typescript-eslint/no-explicit-any */

test('zeroed floor mips self-heal within the heartbeat', async ({ page }) => {
  test.setTimeout(240_000);
  const logs = collectConsole(page);
  await page.goto(`${FRONTEND}/?backend=${encodeURIComponent(BACKEND)}`);
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 60_000,
  });

  const fortId = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    return (
      (world.locations as { id: string; type: string }[]).find(
        (l) => l.type === 'Fortification',
      )?.id ?? null
    );
  }, BACKEND);
  const keepId = await page.evaluate(
    async ([api, id]) => {
      const s = await (await fetch(`${api}/api/world/settlement/${id}`)).json();
      const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
      if (idx < 0) return null;
      const lot = await (await fetch(`${api}/api/world/settlement/${id}/lot/${idx}`)).json();
      return lot.structure_id as string;
    },
    [BACKEND, fortId] as [string, string],
  );
  if (!keepId) throw new Error('keep lot did not materialize');
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keepId);
  await page.waitForTimeout(3000);

  const cam = await page.evaluate(() => window.__sovereign.camera());
  const t = cam?.target ?? [0, 0, 0];
  await page.evaluate(
    ([x, z]) => window.__sovereign.view(x, z, 55, -Math.PI / 2),
    [t[0], t[2]] as [number, number],
  );
  await page.waitForTimeout(1200);

  // Average framebuffer brightness over screen points that pick a floor.
  const measure = async () =>
    page.evaluate(async () => {
      const sov = window.__sovereign as any;
      const scene = sov.scene();
      const engine = scene.getEngine();
      const canvas: HTMLCanvasElement = engine.getRenderingCanvas();
      const pts: { x: number; y: number }[] = [];
      for (let y = 120; y <= 680; y += 40) {
        for (let x = 60; x <= 1240; x += 40) {
          const m = sov.pickAt(x, y)?.mesh as string | null;
          if (m && m.startsWith('floors:')) pts.push({ x, y });
        }
      }
      if (pts.length === 0) return null;
      const sx = engine.getRenderWidth() / canvas.clientWidth;
      const sy = engine.getRenderHeight() / canvas.clientHeight;
      return await new Promise<number>((resolve) => {
        scene.onAfterRenderObservable.addOnce(() => {
          const gl = engine._gl as WebGL2RenderingContext;
          let sum = 0;
          for (const p of pts) {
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
            sum += (px[0] + px[1] + px[2]) / 3;
          }
          resolve(Math.round((sum / pts.length) * 10) / 10);
        });
      });
    });

  const healthy = await measure();
  console.log('HEALTHY BRIGHTNESS:', healthy);
  await page.screenshot({ path: path.join(OUT, 'mips-a-healthy.png') });
  expect(healthy, 'floors visible before corruption').toBeGreaterThan(60);

  // Simulate the VRAM corruption: zero mips 1..8 of every floor texture.
  const zeroed = await page.evaluate(() => {
    const scene = (window.__sovereign as any).scene();
    const gl = scene.getEngine()._gl as WebGL2RenderingContext;
    const done: string[] = [];
    for (const tex of scene.textures) {
      if (!/^tex:floor:/.test(tex.name)) continue;
      const hw = tex._texture?._hardwareTexture?.underlyingResource as WebGLTexture | null;
      if (!hw) continue;
      gl.bindTexture(gl.TEXTURE_2D, hw);
      let w = 128;
      for (let level = 1; level <= 8 && w >= 1; level++, w = Math.max(1, w >> 1)) {
        const zeros = new Uint8Array(w * w * 4);
        gl.texSubImage2D(gl.TEXTURE_2D, level, 0, 0, w, w, gl.RGBA, gl.UNSIGNED_BYTE, zeros);
      }
      done.push(tex.name);
    }
    gl.bindTexture(gl.TEXTURE_2D, null);
    return done;
  });
  console.log('ZEROED:', JSON.stringify(zeroed));
  expect(zeroed.length, 'floor textures found to corrupt').toBeGreaterThan(0);
  await page.waitForTimeout(700);
  const black = await measure();
  console.log('CORRUPTED BRIGHTNESS:', black);
  await page.screenshot({ path: path.join(OUT, 'mips-b-zeroed.png') });
  expect(black, 'corruption darkens the floors').toBeLessThan(60);

  // No manual cure: the selfHealMips heartbeat (every 600 frames) must
  // re-upload the canvases on its own.
  let healed: number | null = null;
  for (let waited = 0; waited < 40_000; waited += 4000) {
    await page.waitForTimeout(4000);
    healed = await measure();
    if (healed !== null && healed > 100) break;
  }
  console.log('SELF-HEALED BRIGHTNESS:', healed);
  await page.screenshot({ path: path.join(OUT, 'mips-c-selfhealed.png') });
  expect(healed, 'floors self-heal within the heartbeat').toBeGreaterThan(100);

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'))) {
    console.log(' ', l);
  }
});
