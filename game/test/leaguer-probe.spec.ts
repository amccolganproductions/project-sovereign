import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Leaguer probe (war epic M8) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test leaguer-probe
 * Proves the besieged-defender rails in the real client: the WarBar's
 * second lane wakes for the player's own walls, the walls card carries
 * sortie/feast/parley chips, the escalade walks station → held/breach on
 * chips, and no numbers cross the UI. The mechanical truth is asserted
 * headlessly in backend/db/war_probe.py section X; this spec proves the
 * surfaces.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

test('the leaguer: the walls card and a thrown-back storm', async ({ page }) => {
  test.setTimeout(420_000);
  const logs = collectConsole(page);
  await bootGame(page);

  try {
    // ---- the walls card on an ordinary leaguer day ----------------------
    const day = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/dev/war/force_leaguer?mode=day`)).json();
      return r as { ok: boolean; war_id: string; leaguer: { phase: string } };
    }, API);
    console.log(`LEAGUER: ${JSON.stringify({ ok: day.ok, war: day.war_id, phase: day.leaguer?.phase })}`);
    expect(day.ok, 'force_leaguer staged').toBe(true);
    expect(day.leaguer?.phase, 'an invested day describes the leaguer').toBe('leaguer');

    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(6500);
    const bar = page.locator('.war-bar');
    await expect(bar, 'the war bar wakes for the walls').toBeVisible({ timeout: 25_000 });
    const barText = (await bar.textContent()) ?? '';
    console.log(`WAR BAR: ${barText}`);
    expect(/\d/.test(barText), 'no numbers cross the war bar').toBe(false);
    await page.screenshot({ path: path.join(OUT, 'leaguer-bar.png') });

    await bar.locator('.wb-btn').first().click();
    const chips = page.locator('.dlg-chips .dlg-chip');
    await expect(chips.first(), 'the walls card offers its chips').toBeVisible({
      timeout: 30_000,
    });
    const labels = await chips.allTextContents();
    console.log(`WALLS CHIPS: ${labels.join(' | ')}`);
    expect(labels.some((l) => /sortie/i.test(l)), 'a sortie stands ready').toBe(true);
    expect(labels.some((l) => /feast/i.test(l)), 'the feast stands ready').toBe(true);
    await page.screenshot({ path: path.join(OUT, 'leaguer-card.png') });

    // A sortie goes out tonight — narration lands, the card returns.
    await chips.filter({ hasText: /sortie/i }).first().click();
    await page.waitForTimeout(1800);
    await page.screenshot({ path: path.join(OUT, 'leaguer-sortie.png') });
    const back = chips.filter({ hasText: /back to the walls/i });
    if ((await back.count()) > 0) await back.first().click();
    await page.waitForTimeout(1200);

    // The gatehouse parley: the herald names his terms; we defy him.
    const parley = chips.filter({ hasText: /speak with them/i });
    if ((await parley.count()) > 0) {
      await parley.first().click();
      await page.waitForTimeout(1500);
      await page.screenshot({ path: path.join(OUT, 'leaguer-parley.png') });
      const defy = chips.filter({ hasText: /defy/i });
      if ((await defy.count()) > 0) {
        await defy.first().click();
        await page.waitForTimeout(1200);
      }
    }
    // Close the card; the strip returns as the way back in.
    const leave = page.locator('.dlg-leave');
    if (await leave.isVisible()) await leave.click();

    // ---- the escalade: ladders chosen to be thrown back -----------------
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/dev/war/clear_field`);
    }, API);
    const storm = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/dev/war/force_leaguer?mode=storm`)).json();
      return r as { ok: boolean; leaguer: { phase: string } };
    }, API);
    expect(storm.ok, 'force_leaguer storm staged').toBe(true);
    expect(storm.leaguer?.phase, 'the armed day reads escalade_dawn').toBe('escalade_dawn');

    // Force the strip past its 4s poll floor — a human can't re-stage a
    // siege between two polls, but this spec just did.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:warfield')));
    await expect(bar, 'the bar cries LADDERS').toContainText(/LADDERS/i, { timeout: 25_000 });
    console.log(`STORM BAR: ${await bar.textContent()}`);
    await page.screenshot({ path: path.join(OUT, 'leaguer-ladders.png') });
    await bar.locator('.wb-btn').first().click();

    await expect(chips.filter({ hasText: /gate/i }).first(), 'station chips').toBeVisible({
      timeout: 30_000,
    });
    const stations = await chips.allTextContents();
    console.log(`STATIONS: ${stations.join(' | ')}`);
    expect(stations.length, 'three stations offered').toBe(3);
    await page.screenshot({ path: path.join(OUT, 'leaguer-stations.png') });
    await chips.filter({ hasText: /over the gate/i }).first().click();
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(OUT, 'leaguer-held.png') });

    // mode=storm picked a war id whose keyed breach roll fails: held.
    const seeOut = chips.filter({ hasText: /see the day out/i });
    await expect(seeOut.first(), 'the held day closes with the men').toBeVisible({
      timeout: 20_000,
    });
    await seeOut.first().click();
    await page.waitForTimeout(1500);

    const final = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/war/leaguer`)).json();
      return r as { phase: string; live: boolean };
    }, API);
    console.log(`FINAL: ${JSON.stringify(final)}`);
    // The scene is done; the leaguer itself may still hold the walls.
    expect(['leaguer', 'none', 'done']).toContain(final.phase);

    const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
    console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
    expect(errors, 'no console errors').toEqual([]);
  } finally {
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/dev/war/clear_field`);
    }, API);
  }
});
