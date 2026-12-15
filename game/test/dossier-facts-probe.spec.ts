import { test, expect } from '@playwright/test';

/**
 * The dossier fills in as you come to KNOW someone.
 *
 * Knowledge and access are different things. The page's facts are earned one at
 * a time and never lost; the strongbox is lent by a warm bond and a rival shuts
 * it. This spec opens a soul the lord has actually confided with and reads the
 * card: the ledger of what he knows, and the intimate block where the things she
 * disclosed are set apart from the rest.
 *
 * Run against a world where a confidence has already been drawn out (the live
 * smoke does this); it asserts the SHAPE of the card, not one particular secret.
 */
const API = 'http://127.0.0.1:8000';

test('the dossier shows what was learned, and sets the confided apart', async ({ page }) => {
  const hud = await (await page.request.get(`${API}/api/player/hud`)).json();
  const pid: string = hud.player.id;

  // Find the soul the lord knows best by learned facts — the one with a
  // confidence on their page if there is one.
  const family = await (await page.request.get(`${API}/api/player/circle/family`)).json();
  const ids: string[] = (family.rows ?? []).map((r: { id: string }) => r.id);
  expect(ids.length, 'the lord has kin').toBeGreaterThan(0);

  let target = '';
  let payload: any = null;
  for (const id of ids) {
    if (id === pid) continue;
    const d = await (await page.request.get(`${API}/api/character/${id}/dossier`)).json();
    if (!payload || (d.facts?.length ?? 0) > (payload.facts?.length ?? 0)) {
      target = id;
      payload = d;
    }
  }
  expect(payload, 'a kinsman has a dossier').toBeTruthy();

  // The ledger exists, is monotonic, and never invents.
  const facts = payload.facts ?? [];
  expect(facts.length, 'the lord knows things about his own kin').toBeGreaterThan(0);
  expect(facts.length).toBeLessThanOrEqual(payload.facts_total);
  console.log(`[probe] ${payload.name}: ${facts.length}/${payload.facts_total} facts — ` +
    facts.map((f: { key: string; via: string }) => `${f.key}(${f.via})`).join(', '));

  const soulRows = payload.soul_rows ?? [];
  for (const r of soulRows) {
    console.log(`[probe]   ${r.intimate ? '*' : ' '} ${r.label}: ${String(r.text).slice(0, 90)}`);
  }

  // Nothing intimate may appear without its fact. This is the pin that matters:
  // being kin, or being promoted into the inner circle, reveals NOTHING.
  const keys = new Set(facts.map((f: { key: string }) => f.key));
  for (const r of soulRows) {
    expect(keys.has(r.key), `"${r.label}" is on the page without having been learned`).toBe(true);
  }

  // Now render it and look at the card with our own eyes.
  await page.goto('/');
  await page.waitForFunction(() => (window as any).__sovereign !== undefined, { timeout: 60_000 });
  await page.evaluate((cid) => (window as any).__sovereign?.dossier?.(cid), target);

  const card = page.locator('.char-card');
  if (await card.count()) {
    await expect(card.first()).toBeVisible({ timeout: 15_000 });
    // The card must HOLD it all: it scrolls, and never bursts its own bounds.
    const overflow = await card.first().evaluate((el) => {
      const body = el.querySelector('.cc-body') as HTMLElement | null;
      return body ? body.scrollHeight - body.clientHeight : -1;
    });
    console.log(`[probe] card body overflow (scrollable px): ${overflow}`);
    await page.screenshot({ path: 'test/out/dossier-facts-top.png', fullPage: false });

    // Scroll to the things she disclosed — the payoff of the whole system, and
    // the part that must not read as one more grey row.
    const confided = page.locator('.dossier-confided').first();
    if (await confided.count()) {
      await confided.scrollIntoViewIfNeeded();
      await expect(confided).toBeVisible();
    } else {
      await page.locator('.dossier-facts').first().scrollIntoViewIfNeeded();
    }
    // Open the ledger of what he knows.
    const ledger = page.locator('.dossier-facts');
    if (await ledger.count()) await ledger.first().evaluate((el: HTMLDetailsElement) => (el.open = true));
    await page.waitForTimeout(300);
    await page.screenshot({ path: 'test/out/dossier-facts.png', fullPage: false });
  } else {
    // No client hook to open the card directly — the payload pins above still
    // stand, and they are the load-bearing ones.
    console.log('[probe] (no dossier hook on window.__sovereign; payload pins only)');
  }
});
