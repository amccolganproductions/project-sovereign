import { test, expect } from '@playwright/test';

/**
 * The family chart, looked at with our own eyes.
 *
 * Opens a kinsman's dossier, presses the Family tool, and photographs the
 * pedigree — then the lord's own. The payload is pinned by tree_probe.py; this
 * spec exists for the thing no probe can judge: whether it LOOKS right.
 * Run with PROBE=1 against any forged world (the live smoke does this).
 *
 * The chart is a LIGHTBOX over the dossier now, not a page swap inside it, so
 * every locator here hangs off the page and not off `.char-card`.
 */
const API = 'http://127.0.0.1:8000';

test('the family chart renders over a dossier, and the lord’s own', async ({ page }) => {
  const hud = await (await page.request.get(`${API}/api/player/hud`)).json();
  const pid: string = hud.player.id;

  const family = await (await page.request.get(`${API}/api/player/circle/family`)).json();
  const rows: { id: string; relation: string; deceased: boolean }[] = family.rows ?? [];
  const kin = rows.find((r) => !r.deceased && r.id !== pid);
  expect(kin, 'the lord has living kin').toBeTruthy();

  // The endpoint first: a kinsman's tree is open to the lord.
  const tree = await (await page.request.get(`${API}/api/character/${kin!.id}/tree`)).json();
  expect(tree.veiled, 'kin are never veiled to their own lord').toBe(false);
  expect(tree.nodes.length, 'a kinsman has faces on his chart').toBeGreaterThan(0);
  const unions: { a: string; b: string; status: string }[] = tree.unions ?? [];
  console.log(`[look] ${tree.root.name}: ${tree.nodes.length} faces — ` +
    tree.nodes.map((n: { rel: string; name: string }) => `${n.rel}:${n.name}`).join(', '));
  console.log(`[look] ${unions.length} unions — ` +
    unions.map((u) => u.status).join(', '));

  await page.goto('/');
  await page.waitForFunction(() => (window as any).__sovereign !== undefined, { timeout: 60_000 });
  await page.evaluate((cid) => (window as any).__sovereign?.dossier?.(cid), kin!.id);

  const card = page.locator('.char-card');
  await expect(card.first()).toBeVisible({ timeout: 15_000 });
  const tool = card.locator('button[title="Family tree"]');
  expect(await tool.count(), 'the dossier carries a Family tool').toBeGreaterThan(0);
  await tool.first().click();

  // The chart lives on document.body, over the dossier — never inside it.
  const box = page.locator('.cc-treebox');
  const drawn = box.locator('.hud-tree');
  await expect(drawn.first()).toBeVisible({ timeout: 15_000 });
  expect(await card.locator('.hud-tree').count(), 'the chart is not inside the card').toBe(0);
  const faces = await box.locator('.hud-tree-card').count();
  console.log(`[look] rendered ${faces} faces in the dossier chart`);
  expect(faces).toBeGreaterThan(0);
  await page.waitForTimeout(500); // faces settle
  await page.screenshot({ path: 'test/out/family-tree-dossier.png', fullPage: false });

  // Escape peels the chart off and leaves the dossier exactly as it was.
  await page.keyboard.press('Escape');
  await expect(box.first()).toBeHidden({ timeout: 5_000 });
  await expect(card.first()).toBeVisible();
  await expect(card.locator('.cc-body').first()).toBeVisible();

  // The lord's own chart, drawn INLINE in the HUD's House panel.
  await page.keyboard.press('Escape'); // close the dossier
  const house = page.locator('button[data-panel="family"]');
  expect(await house.count(), 'the HUD carries a House button').toBeGreaterThan(0);
  await house.first().click();
  const panelChart = page.locator('.hud-panel .hud-tree');
  await expect(panelChart.first()).toBeVisible({ timeout: 15_000 });
  const mine = await (await page.request.get(`${API}/api/character/${pid}/tree`)).json();
  console.log(`[look] the lord's own chart: ${await page.locator('.hud-panel .hud-tree-card').count()} faces, ` +
    `${(mine.unions ?? []).length} unions`);
  await page.waitForTimeout(500);
  await page.screenshot({ path: 'test/out/family-tree-self.png', fullPage: false });
});
