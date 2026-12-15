import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { OUT, bootGame, collectConsole, settleJourney, shot } from './helpers';

/**
 * Finances epic — the played-through smoke ("The Sovereign's Purse").
 * Runs on the ACTIVE world (standing playtest permission; the save is
 * disposable): the M0 redenomination fires on backend boot, so the purse
 * should already read in £sd when the HUD wakes.
 *
 * Beats: coin chip → satchel formatting → the Coffers (draw from the
 * treasury) → tick to the 1st (the steward strikes the month's account) →
 * walk into a shop and buy against a finite till.
 */

const BACKEND = 'http://127.0.0.1:8000';

const note = (line: string): void => {
  fs.appendFileSync(path.join(OUT, 'finance-notes.log'), line + '\n');
  console.log(`[finance-playtest] ${line}`);
};

/** Right-click a grid of screen points until a menu with the marker shows. */
async function findMenuWith(
  page: import('@playwright/test').Page,
  marker: string,
): Promise<boolean> {
  for (let y = 200; y <= 640; y += 70) {
    for (let x = 220; x <= 1100; x += 70) {
      await page.mouse.click(x, y, { button: 'right' });
      await page.waitForTimeout(110);
      const menu = page.locator('.ctx-menu');
      if (await menu.isVisible().catch(() => false)) {
        const text = (await menu.textContent()) ?? '';
        if (text.includes(marker)) return true;
        await page.mouse.click(30, 120);
        await page.waitForTimeout(70);
      }
    }
  }
  return false;
}

test('the sovereign purse — chip, coffers, the month, the counter', async ({ page, request }) => {
  test.setTimeout(420_000);
  await settleJourney(request); // grounded + alive (war specs can kill the lord)
  const logs = collectConsole(page);
  await bootGame(page);
  await page.waitForTimeout(1500);
  await shot(page, 'fin-1-boot');

  // --- 1. The coin chip reads £sd -----------------------------------
  // CODEX MARGINS: the lord card (and the purse chip inside it) folds to the
  // ring on the map tiers (body.cm-map-tier), where the margin belongs to the
  // atlas leaf. The player boots onto the overworld, so step off the map into a
  // settlement first, as a player would, before looking for the chip.
  if (await page.evaluate(() => document.body.classList.contains('cm-map-tier'))) {
    const h0 = await (await page.request.get(`${BACKEND}/api/player/hud`)).json();
    let town = (h0.location.chain as { id: string; type: string }[]).find((l) =>
      ['Village', 'Settlement'].includes(l.type),
    );
    if (!town) {
      const w0 = await (await page.request.get(`${BACKEND}/api/world/overworld`)).json();
      town = w0.locations.find((l: { type: string }) => ['Settlement', 'Village'].includes(l.type));
    }
    expect(town, 'a settlement to stand in exists').toBeTruthy();
    await page.evaluate(([id]) => window.__sovereign.goto('settlement', { id }), [town!.id]);
    await page.waitForTimeout(3500);
  }
  const chip = page.locator('.hud-coin');
  await expect(chip, 'the HUD carries a coin chip').toBeVisible({ timeout: 15_000 });
  // The chip shows '…' until the first hud poll lands — retry, don't race.
  await expect(chip, 'the chip speaks £sd, not bare integers').toContainText(/£|\ds|\dd/, {
    timeout: 15_000,
  });
  const chipText = (await chip.textContent()) ?? '';
  note(`coin chip: ${chipText}`);
  expect(chipText).toMatch(/£|\ds|\dd/);

  // --- 2. The satchel formats coin ----------------------------------
  await page.locator('.hud-group[data-tab="satchel"]').first().click();
  await expect(page.locator('.char-card-veil')).toBeVisible({ timeout: 15_000 });
  const satchel = (await page.locator('.char-card-veil').textContent()) ?? '';
  note(`satchel says: ${satchel.slice(0, 240)}`);
  expect(satchel).toContain('Coin');
  // £sd grammar, not wealth: a poor lord's purse legitimately reads "13s 3d".
  expect(satchel, 'the satchel speaks £sd').toMatch(/£\d|\d+s( \d+d)?|\d+d/);
  expect(satchel, 'no legacy deniers left').not.toContain('deniers');
  await shot(page, 'fin-2-satchel');
  await page.mouse.click(15, 15);
  await page.waitForTimeout(300);

  // --- 3. The Coffers: balances + the valve --------------------------
  await page.locator('.hud-group[data-tab="coffers"]').first().click();
  const panel = page.locator('.economy-panel.fw-panel');
  await expect(panel, 'the Coffers panel opens').toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(800);
  const coffers0 = (await panel.textContent()) ?? '';
  note(`coffers (first open): ${coffers0.slice(0, 400)}`);
  expect(coffers0).toContain('Privy purse');
  await shot(page, 'fin-3-coffers');

  const ledger0 = await (await page.request.get(`${BACKEND}/api/finance/ledger`)).json();
  note(`ledger: purse=${ledger0.purse_s} titles=${ledger0.titles
    .map((t: { name: string; treasury_s: string }) => `${t.name}:${t.treasury_s}`)
    .join(', ')}`);
  expect(ledger0.titles.length, 'the player holds a treasury').toBeGreaterThan(0);

  // Draw 5s from the first treasury and hear it in the feed.
  const purseBefore = ledger0.purse_d as number;
  await panel.locator('.lg-amt').first().fill('60');
  await panel.locator('.lg-draw').first().click();
  await page.waitForTimeout(900);
  const ledger1 = await (await page.request.get(`${BACKEND}/api/finance/ledger`)).json();
  note(`after draw: purse ${ledger0.purse_s} -> ${ledger1.purse_s}`);
  expect(ledger1.purse_d, 'the draw reached the purse').toBe(purseBefore + 60);
  await shot(page, 'fin-4-after-draw');
  await panel.locator('.lw-close').click();

  // --- 4. Tick to the 1st: the steward strikes the account ----------
  let struck = ledger1.accounts.some((a: { kind: string }) => a.kind === 'month');
  let daysTicked = 0;
  while (!struck && daysTicked < 35) {
    await page.evaluate(() => window.__sovereign.tick(1440));
    await page.waitForTimeout(350);
    daysTicked += 1;
    const l = await (await page.request.get(`${BACKEND}/api/finance/ledger`)).json();
    struck = l.accounts.some((a: { kind: string }) => a.kind === 'month');
  }
  note(`month account struck after ${daysTicked} ticked days`);
  expect(struck, 'the month strikes an account within 35 days').toBe(true);
  await page.locator('.hud-group[data-tab="coffers"]').first().click();
  await expect(panel).toBeVisible({ timeout: 15_000 });
  await page.waitForTimeout(800);
  const coffers1 = (await panel.textContent()) ?? '';
  note(`coffers (after month): ${coffers1.slice(0, 600)}`);
  expect(coffers1).toContain('📜');
  await shot(page, 'fin-5-month-account');
  await panel.locator('.lw-close').click();

  // --- 5. The counter: walk into a shop, buy against a finite till ---
  const hud = await (await page.request.get(`${BACKEND}/api/player/hud`)).json();
  const chain: { id: string; type: string; name: string }[] = hud.location.chain;
  let here = chain.find((l) => ['Village', 'Settlement'].includes(l.type));
  if (!here && hud.home) {
    // The lord is at his keep or on the road — visit the home settlement.
    const world = await (await page.request.get(`${BACKEND}/api/world/overworld`)).json();
    here = world.locations.find((l: { type: string }) =>
      ['Settlement', 'Village'].includes(l.type),
    );
  }
  expect(here, 'a settlement to trade in exists').toBeTruthy();
  await page.evaluate(([id]) => window.__sovereign.goto('settlement', { id }), [here!.id]);
  await page.waitForTimeout(3500);
  await shot(page, 'fin-6-settlement');

  const foundTrade = await findMenuWith(page, 'Trade at the counter');
  note(`trade menu found: ${foundTrade}`);
  expect(foundTrade, 'some building offers a counter').toBe(true);
  await shot(page, 'fin-7-trade-menu');
  await page.locator('.ctx-item', { hasText: 'Trade at the counter' }).click();

  const tradePanel = page.locator('.trade-panel');
  await expect(tradePanel, 'the counter opens').toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(1500); // lazy materialization + fetch
  const counter0 = (await tradePanel.textContent()) ?? '';
  note(`counter: ${counter0.slice(0, 500)}`);
  await shot(page, 'fin-8-counter');
  expect(counter0).toContain('For sale');

  const buyBtn = tradePanel.locator('.tr-buy:not([disabled])').first();
  if (await buyBtn.isVisible().catch(() => false)) {
    const pursePre = (await (await page.request.get(`${BACKEND}/api/finance/ledger`)).json())
      .purse_d as number;
    await buyBtn.click();
    await page.waitForTimeout(900);
    const pursePost = (await (await page.request.get(`${BACKEND}/api/finance/ledger`)).json())
      .purse_d as number;
    note(`bought a good: purse ${pursePre} -> ${pursePost}`);
    expect(pursePost, 'buying spends real pence').toBeLessThan(pursePre);
    await shot(page, 'fin-9-after-buy');
  } else {
    note('no affordable stock at this counter (sold out?) — noted, not failed');
  }

  fs.writeFileSync(path.join(OUT, 'finance-console.log'), logs.join('\n'));
});
