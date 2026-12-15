// Screenshots of Settings > Model in a RUNNING dist (http://127.0.0.1:8000/index.html): the cards,
// NanoGPT with Advanced closed, then open, then closed again. Prints one JSON line.
//   node tools/dist_model_tab_shots.cjs <out dir> [<path to the main checkout's game/node_modules/playwright>]
// A worktree has no node_modules: the playwright path defaults to <repo>/game/node_modules/playwright,
// and failing that, the main checkout above a .claude/worktrees/<name> folder.
const fs = require('fs');
const path = require('path');
const outDir = process.argv[2];
if (!outDir) { console.error('usage: node dist_model_tab_shots.cjs <out dir> [playwright path]'); process.exit(2); }
fs.mkdirSync(outDir, { recursive: true });
const repo = path.resolve(__dirname, '..');
const cands = [process.argv[3],
  path.join(repo, 'game', 'node_modules', 'playwright'),
  path.resolve(repo, '..', '..', '..', 'game', 'node_modules', 'playwright')].filter(Boolean);
const pwPath = cands.find((c) => fs.existsSync(c));
if (!pwPath) { console.error('playwright not found; tried: ' + cands.join(' | ')); process.exit(2); }
const { chromium } = require(pwPath);
const shot = (n) => path.join(outDir, n);
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1491, height: 1100 } });
  // The client skips the start screen under webdriver (MenuManager.ts:70): hide it.
  await ctx.addInitScript(() => Object.defineProperty(navigator, 'webdriver', { get: () => false }));
  const page = await ctx.newPage();
  await page.goto('http://127.0.0.1:8000/index.html', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('.mm-settings:not([disabled])', { timeout: 120000 });
  await page.click('.mm-settings');
  await page.locator('.mm-set-tabs').getByText('Model', { exact: true }).first().click();
  await page.waitForSelector('.mt-cards', { timeout: 20000 });
  await page.waitForTimeout(800);
  await page.screenshot({ path: shot('model_1_cards.png') });
  const nano = page.locator('.mt-card', { hasText: 'NanoGPT' }).first();
  await nano.click();
  await page.waitForTimeout(800);
  const adv = page.locator('.mt-adv-toggle').first();
  const panel = page.locator('.mt-adv-panel').first();
  const r = { closedVisible: await panel.isVisible() };
  await page.screenshot({ path: shot('model_2_nano_closed.png') });
  await adv.click(); await page.waitForTimeout(400);
  r.openVisible = await panel.isVisible();
  await page.screenshot({ path: shot('model_3_nano_open.png') });
  await adv.click(); await page.waitForTimeout(400);
  r.closedAgainVisible = await panel.isVisible();
  r.options = await page.locator('select option').allTextContents();
  console.log(JSON.stringify(r));
  await browser.close();
})().catch((e) => { console.error('SHOTS FAILED', e); process.exit(1); });
