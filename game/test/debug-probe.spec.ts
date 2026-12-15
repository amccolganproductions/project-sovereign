import { test } from '@playwright/test';
import { bootGame, collectConsole } from './helpers';

/**
 * Ad-hoc scene interrogation — run explicitly with:
 *   $env:PROBE='1'; npx playwright test debug-probe
 * Skipped in normal walks. Prints mesh/texture state and terrain probes.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('probe the live overworld scene', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);

  const meshes = await page.evaluate(() => window.__sovereign.meshes());
  console.log('MESHES:');
  for (const m of meshes) console.log(' ', JSON.stringify(m));

  const textures = await page.evaluate(() => window.__sovereign.textures());
  console.log('TEXTURES:');
  for (const t of textures) console.log(' ', JSON.stringify(t));

  const points: [number, number][] = [
    [800, 450],
    [400, 300],
    [1260, 508],
    [233, 222],
    [80, 80],
  ];
  for (const [x, z] of points) {
    const hit = await page.evaluate(([px, pz]) => window.__sovereign.probe(px, pz), [x, z]);
    console.log(`PROBE (${x}, ${z}):`, JSON.stringify(hit));
  }

  console.log('CONSOLE (errors/warnings):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[warn'))) {
    console.log(' ', l);
  }

  // Close-up of the settlement for visual iteration on buildings/roads.
  await page.evaluate(() => window.__sovereign.goto('settlement'));
  await page.evaluate(() => window.__sovereign.view(660, 640, 110));
  await page.waitForTimeout(1800); // let the rig glide in and settle
  await page.screenshot({ path: 'test/out/probe-settlement-close.png' });
});
