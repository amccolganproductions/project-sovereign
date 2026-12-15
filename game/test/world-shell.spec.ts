import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, bootGame, collectConsole, freshOutDir, gotoTier, shot } from './helpers';

/**
 * The observability walk: boot the client, visit every tier, and leave
 * screenshots + stats + console output in test/out/ for inspection.
 * `npm run see` = this file. It is the cheap "eyes" replacing the Godot MCP.
 */

const TIERS = ['overworld', 'county', 'settlement', 'interior'] as const;

test('walk the world shell across all four tiers', async ({ page }) => {
  freshOutDir();
  const logs = collectConsole(page);
  await bootGame(page);

  const allStats: Record<string, unknown> = {};
  for (const [i, tier] of TIERS.entries()) {
    if (tier !== 'overworld') await gotoTier(page, tier);
    expect(await page.evaluate(() => window.__sovereign.tier())).toBe(tier);
    await page.waitForTimeout(700); // let a few capped frames pass so FPS settles
    await shot(page, `0${i + 1}-${tier}`);
    allStats[tier] = await page.evaluate(() => window.__sovereign.stats());

    if (tier === 'overworld') {
      // Capture every political map mode, then return to terrain.
      for (const mode of ['kingdom', 'duchy', 'county'] as const) {
        await page.evaluate((m) => window.__sovereign.mapMode(m), mode);
        await page.waitForTimeout(450);
        await shot(page, `01-overworld-${mode}`);
      }
      await page.evaluate(() => window.__sovereign.mapMode('terrain'));
      await page.waitForTimeout(300);
    }
  }

  fs.writeFileSync(path.join(OUT, 'stats.json'), JSON.stringify(allStats, null, 2));
  fs.writeFileSync(path.join(OUT, 'console.log'), logs.join('\n'));

  // Frugality gate: every tier stays within the draw-call budget and renders.
  for (const [tier, s] of Object.entries(allStats) as Array<
    [string, { drawCalls: number; triangles: number; fps: number }]
  >) {
    expect(s.drawCalls, `${tier} draw calls`).toBeLessThan(400);
    expect(s.triangles, `${tier} triangles`).toBeGreaterThan(0);
    expect(s.fps, `${tier} fps`).toBeGreaterThan(5);
    // Frame pacing is vsync by default now (?fps=30 restores the hard cap);
    // just guard against a runaway uncapped loop.
    expect(s.fps, `${tier} fps sanity`).toBeLessThan(250);
  }

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  expect(errors, `console errors:\n${errors.join('\n')}`).toEqual([]);
});
