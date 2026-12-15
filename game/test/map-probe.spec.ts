import { test } from '@playwright/test';
import { bootGame, collectConsole, shot } from './helpers';

/**
 * Overworld map probe — roads + political boldness. Run explicitly with:
 *   $env:PROBE='1'; npx playwright test map-probe
 * Screenshots the world map in terrain / kingdom / duchy modes so the road
 * network (King's Road, mountain pass, county roads) can be eyeballed.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('overworld roads render in every map mode', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);
  await page.evaluate(() => window.__sovereign.goto('overworld'));
  await page.waitForTimeout(2500); // terrain + paint + rig settle

  const roadMeshes = await page.evaluate(() =>
    window.__sovereign
      .meshes()
      .filter((m: { name: string }) => m.name.startsWith('roads:') || m.name === 'rivers'),
  );
  console.log('ROAD/RIVER SYSTEMS:');
  for (const m of roadMeshes) console.log(' ', JSON.stringify(m));

  await shot(page, 'map-terrain');
  await page.getByText('Kingdoms', { exact: true }).click();
  await page.waitForTimeout(600);
  await shot(page, 'map-kingdom');
  await page.getByText('Duchies', { exact: true }).click();
  await page.waitForTimeout(600);
  await shot(page, 'map-duchy');

  console.log('CONSOLE (errors/warnings):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror'))) {
    console.log(' ', l);
  }
});
