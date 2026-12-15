/**
 * Live probe: the new-game chronicle (intro slideshow), driven like a human.
 *
 * The chronicle refuses to play for robots (navigator.webdriver) — this spec
 * dresses as a human, marks the active world fresh, walks every slide with
 * Next, and screenshots the lot into test/out for the agent to read.
 *
 * Run with the LLM-enabled backend already serving the freshly-forged world:
 *   npx playwright test intro-probe --reporter=list
 */
import { test, expect } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, freshOutDir, collectConsole } from './helpers';

test('intro chronicle — full walkthrough', async ({ page }) => {
  test.setTimeout(600_000);
  freshOutDir();
  const logs = collectConsole(page);

  const worlds = await (await fetch('http://127.0.0.1:8000/api/worlds')).json();
  const wid: string = worlds.active_world_id;

  await page.addInitScript(() => {
    Object.defineProperty(Object.getPrototypeOf(navigator), 'webdriver', {
      get: () => false,
    });
  });
  await page.addInitScript((id) => {
    localStorage.setItem(`sovereign:fresh:${id}`, '1');
  }, wid);

  await page.goto('/');
  // Full HD, as ultrawide-layout.spec does: at 1280x720 the chronicle frame
  // clamps to its floor and the house band under the columns gets cramped —
  // the shot must show the chart as a player would see it.
  await page.setViewportSize({ width: 1920, height: 1080 });
  // A "human" boot lands on the start screen — continue into the world.
  await page.waitForSelector('.mm-title', { timeout: 60_000 });
  await page.click('button:has-text("Continue")');

  // The chronicle takes the quill (LLM writes the whole thing on first call).
  await page.waitForSelector('.intro-frame', { timeout: 180_000 });

  const headings: string[] = [];
  const bodies: string[] = [];
  for (let i = 0; i < 24; i++) {
    // Let the typewriter and the async dossier/tree settle, then record.
    await page.waitForTimeout(2500);
    const heading = (await page.textContent('.intro-heading')) ?? '';
    headings.push(heading);
    bodies.push((await page.textContent('.intro-body')) ?? '');
    const slideNo = String(i + 1).padStart(2, '0');
    await page.screenshot({ path: path.join(OUT, `intro-${slideNo}.png`) });

    // Location line must be gone: at most the "Born ..." line remains.
    const whereLines = await page.locator('.intro-dossier-where').count();
    expect(whereLines, `slide ${heading} shows a location line`).toBeLessThanOrEqual(1);

    const nextLabel = (await page.textContent('.intro-nav button:last-child')) ?? '';
    if (nextLabel.includes('Enter the Realm')) break;
    // First click completes a still-typing reveal; only click again if the
    // slide did not change (clicking twice blind would skip finished slides).
    const t0 = Date.now();
    await page.click('.intro-nav button:last-child');
    await page.waitForTimeout(150);
    const after = (await page.textContent('.intro-heading')) ?? '';
    if (after === heading) await page.click('.intro-nav button:last-child');
    logs.push(`[probe] advance from "${heading}" took ${Date.now() - t0}ms`);
  }

  fs.writeFileSync(path.join(OUT, 'intro-headings.txt'), headings.join('\n'));
  fs.writeFileSync(path.join(OUT, 'intro-bodies.txt'), bodies.join('\n\n---\n\n'));

  // No spotlight heading may present a masked officer ("A Marshal · ...").
  for (const h of headings) {
    expect(h, `masked officer heading: ${h}`).not.toMatch(/·\s+A\s+[A-Z]/);
  }

  // Enter the realm and let the world settle for a final HUD shot (clock).
  await page.click('.intro-nav button:last-child');
  await page.waitForTimeout(6000);
  await page.screenshot({ path: path.join(OUT, 'world-after-intro.png') });

  fs.writeFileSync(path.join(OUT, 'console.log'), logs.join('\n'));
});
