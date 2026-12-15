import { expect, test } from '@playwright/test';
import { bootGame, collectConsole } from './helpers';

/**
 * M2 end-to-end: enter a building, meet a REAL resident (materialized by the
 * local Gemma), open a parley and exchange words. Needs the full backend with
 * llama-server loaded, so it only runs when explicitly asked:
 *
 *   $env:LLM='1'; npx playwright test dialogue
 *
 * (Start the backend WITHOUT SOVEREIGN_NO_LLM first and wait for the model.)
 */

test.skip(process.env.LLM !== '1', 'dialogue spec needs the local LLM (set LLM=1)');
test.setTimeout(600_000);

test('meet a resident and exchange words', async ({ page }) => {
  const logs = collectConsole(page);
  await bootGame(page);
  await page.evaluate(() => window.__sovereign.goto('interior'));

  // Roster appears once travel + /api/room complete (first visit may
  // materialize the household through the LLM — give it time).
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 420_000,
  });

  const opened = await page.evaluate(() => window.__sovereignTalk!());
  expect(opened, 'someone should be present to talk to').toBe(true);
  await page.waitForTimeout(800);
  await page.screenshot({ path: 'test/out/m2-dialogue-open.png' });

  const reply = await page.evaluate(() =>
    window.__sovereignSay!('Good morrow, friend. How fares the household?'),
  );
  console.log('NPC replied:', reply);
  expect(reply.trim().length, 'the NPC should say something').toBeGreaterThan(1);
  await page.screenshot({ path: 'test/out/m2-dialogue-reply.png' });

  console.log(logs.filter((l) => l.includes('[interior]')).join('\n'));
});
