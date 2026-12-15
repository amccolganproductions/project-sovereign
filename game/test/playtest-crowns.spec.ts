import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Crowns & chains playtest driver (war epic M9/M10) — run explicitly:
 *   $env:PROBE='1'; npx playwright test playtest-crowns
 * Drives the War panel's new statecraft surfaces in the real client
 * (council, church, prisoners, ransom/grace) and the LLM-performed
 * oration (the model must be loaded — this is the policy's LLM smoke).
 * Screenshots land in test/out for reading.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

test('the war panel: council, church, prisoners — and the oration performed', async ({
  page,
}) => {
  test.setTimeout(480_000);
  const logs = collectConsole(page);
  await bootGame(page);

  try {
    // ---- a captive under the player's roof, through the real machinery
    const pr = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/dev/war/force_prisoner`)).json();
      return r as { ok: boolean; captive: string; prisoners: { line: string }[] };
    }, API);
    console.log(`PRISONER: ${JSON.stringify(pr)}`);
    expect(pr.ok, 'force_prisoner staged').toBe(true);
    expect(pr.prisoners.length, 'the ledger lists him').toBeGreaterThan(0);

    // ---- the Military book (military options): YOUR PART / church / prisoners
    // (The War tab and X open the book now; the old slide-out is unreachable.)
    await page.locator('button[data-tab="military"]').click();
    const panel = page.locator('.military-panel');
    await expect(panel, 'the war panel opens').toBeVisible({ timeout: 15_000 });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(OUT, 'crowns-war-panel.png') });
    const panelText = (await panel.textContent()) ?? '';
    console.log(`PANEL: ${panelText.slice(0, 600)}`);
    expect(/held under your roof/i.test(panelText), 'the prisoner row reads').toBe(true);
    expect(
      /Demand the ransom/i.test(panelText) && /Set him free/i.test(panelText),
      'the coin and the grace both offered',
    ).toBe(true);

    // ---- the grace, live: set him free and hear the line in the feed
    await panel.getByRole('button', { name: 'Set him free' }).first().click();
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(OUT, 'crowns-set-free.png') });
    const panelText2 = (await panel.textContent()) ?? '';
    expect(/held under your roof/i.test(panelText2), 'the row clears with the door').toBe(false);

    // ---- the oration, PERFORMED (the LLM leg): stage a field, take the
    // place, add words, and wait for the model's reply to land as speech.
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/dev/war/clear_field`);
    }, API);
    const setup = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/dev/war/force_field`)).json();
      return r as { ok: boolean; armed: boolean };
    }, API);
    expect(setup.ok && setup.armed, 'force_field staged and armed').toBe(true);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:warfield')));
    const bar = page.locator('.war-bar');
    await expect(bar).toBeVisible({ timeout: 25_000 });
    await bar.locator('.wb-btn').first().click();
    const chips = page.locator('.dlg-chips .dlg-chip');
    await expect(chips.first(), 'the oration card opens').toBeVisible({ timeout: 60_000 });

    const input = page.locator('.dlg-input');
    await expect(input, 'the card keeps its pen for your words').toBeVisible();
    await input.fill('Hold the line for your homes, and I will hold it with you.');
    await page.locator('.dlg-send').click();
    // The model performs the band — narration/speech lands when it's done.
    await expect(
      chips.filter({ hasText: /line|reserve|rear/i }).first(),
      'the station chips follow the performed word',
    ).toBeVisible({ timeout: 240_000 });
    await page.screenshot({ path: path.join(OUT, 'crowns-oration-performed.png') });
    const log = (await page.locator('.dlg-log').textContent()) ?? '';
    console.log(`ORATION LOG: ${log.slice(0, 800)}`);
    expect(log.length, 'the performed oration left words on the card').toBeGreaterThan(40);

    const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
    console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
    expect(errors, 'no console errors').toEqual([]);
  } finally {
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/dev/war/clear_field`);
    }, API);
  }
});
