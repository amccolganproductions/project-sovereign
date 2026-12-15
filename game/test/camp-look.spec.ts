import { test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, standAt } from './helpers';

/**
 * Look-dev for the roadside camp (2026-09-17): the grounds' 'road' dress,
 * the campfire prop, the night latch versus the clock, and the HUD needs
 * plate. Run explicitly:
 *
 *   $env:PROBE='1'; npx playwright test camp-look
 *
 * Writes test/out/camp/camp-now.png and needs-dom.json. The suite backend
 * runs on a throwaway world copy (start-backend.ps1).
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const OUT = path.resolve('test/out/camp');

test('the roadside camp and the needs plate', async ({ page, request }) => {
  test.setTimeout(300_000);
  fs.mkdirSync(OUT, { recursive: true });
  const logs = collectConsole(page);
  await page.setViewportSize({ width: 2000, height: 900 });

  const camp = await request.get(`${BACKEND}/api/world/building/loc_travel_camp`);
  fs.writeFileSync(path.join(OUT, 'camp-status.txt'), `building fetch: ${camp.status()}\n`);

  // Stand in the camp BEFORE boot, so the first frame is the fresh-boot
  // case the playtest hit: a halted camp, no tick yet, and the plate must
  // already be fed by the HUD's own fetch.
  await standAt(request, 'loc_travel_camp_room');
  await bootGame(page, { gfx: 'medium' });
  await page.evaluate(() => window.__sovereign.goto('interior', { id: 'loc_travel_camp' }));
  await page.waitForTimeout(3000);
  await page.screenshot({ path: path.join(OUT, 'camp-boot.png') });
  // Then one game minute through the HUD's own button, the way play feeds it.
  await page.locator('.hud-bar button', { hasText: /minute/i }).first().click();
  await page.waitForTimeout(2500);

  const dom = await page.evaluate(() => {
    const q = (sel: string) => {
      const el = document.querySelector(sel) as HTMLElement | null;
      if (!el) return { sel, missing: true };
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return {
        sel,
        hidden: el.hidden,
        display: cs.display,
        visibility: cs.visibility,
        opacity: cs.opacity,
        rect: { x: r.x, y: r.y, w: r.width, h: r.height },
        children: el.children.length,
      };
    };
    return {
      col: q('.hud-needs-col'),
      plate: q('.hud-needs'),
      firstRow: q('.hud-need'),
      cards: q('.hud-needs-cards'),
      left: q('.hud-left'),
      bar: q('.hud-bar'),
    };
  });
  fs.writeFileSync(path.join(OUT, 'needs-dom.json'), JSON.stringify(dom, null, 2));
  await page.screenshot({ path: path.join(OUT, 'camp-now.png') });
  fs.writeFileSync(path.join(OUT, 'console.log'), logs.join('\n'));
});
