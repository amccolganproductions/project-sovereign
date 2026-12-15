import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { BACKEND, bootGame, collectConsole } from './helpers';

async function openScaled(
  browser: Browser,
  viewport: { width: number; height: number },
  uiScale: number,
): Promise<{ ctx: BrowserContext; page: Page; logs: string[]; keepId: string }> {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  await page.addInitScript((s) => localStorage.setItem('sovereign:settings', JSON.stringify({ uiScale: s })), uiScale);
  const logs = collectConsole(page);
  await bootGame(page);
  const setup = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find((l) => l.type === 'Fortification')!;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = (b.rooms as { id: string; name: string }[]) ?? [];
    const hall = rooms.find((r) => r.name === 'Great Hall') ?? rooms[0];
    // Stand in whichever keep room has the player's wardrobe chest (so winter_coat is selectable in any season).
    let targetRoom = hall;
    for (const r of [hall, ...rooms.filter((x) => x.id !== hall.id)]) {
      await fetch(`${api}/api/dev/teleport/${r.id}`);
      const wd = await (await fetch(`${api}/api/wardrobe`)).json();
      const coat = (wd?.items as { gid: string; selectable: boolean }[] | undefined)?.find((c) => c.gid === 'winter_coat');
      if (coat?.selectable) {
        targetRoom = r;
        break;
      }
    }
    await fetch(`${api}/api/dev/teleport/${targetRoom.id}`);
    return { keepId: lot.structure_id as string };
  }, BACKEND);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keepId);
  await page.waitForTimeout(2500);
  await page.evaluate(() => (window.__sovereign.scene() as { getEngine?: () => { stopRenderLoop(): void } } | null)?.getEngine?.()?.stopRenderLoop());
  return { ctx, page, logs, ...setup };
}

async function verifyWeatherAndCoatUi(page: Page, viewport: { width: number; height: number }): Promise<void> {
  // 1. Sky chip renders temperature in °C and stays inside the viewport without clipping.
  const sky = page.locator('.sky-chip');
  await expect(sky).toBeVisible({ timeout: 10_000 });
  await expect(sky).toContainText(/-?\d+°C/);
  const skyTitle = (await sky.getAttribute('title')) ?? '';
  expect(skyTitle).toMatch(/-?\d+°C/);

  const skyRect = await sky.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, w: r.width, h: r.height };
  });
  expect(skyRect.w).toBeGreaterThan(20);
  expect(skyRect.right).toBeLessThanOrEqual(viewport.width);
  expect(skyRect.bottom).toBeLessThanOrEqual(viewport.height);

  // 2. Satchel displays the Winter Coat row with a working Put on / Take off action.
  await page.locator('.hud-group[data-tab="satchel"]').click();
  const card = page.locator('.char-card');
  await expect(card).toBeVisible({ timeout: 10_000 });
  const coatRow = card.locator('.cc-row', { hasText: /winter coat/i }).first();
  await expect(coatRow).toBeVisible({ timeout: 10_000 });
  const toggleBtn = coatRow.locator('button', { hasText: /^(Put on|Take off)$/ }).first();
  await expect(toggleBtn).toBeVisible();
  const initialLabel = (await toggleBtn.textContent())?.trim();
  const dressDone = page.waitForResponse((r) => r.url().includes('/api/wardrobe/dress') && r.status() === 200);
  await toggleBtn.click();
  await dressDone;
  const expectedAfter = initialLabel === 'Put on' ? 'Take off' : 'Put on';
  await expect(card.locator('.cc-row', { hasText: /winter coat/i }).first().locator('button', { hasText: expectedAfter })).toBeVisible({ timeout: 10_000 });
  // Toggle back so state is clean.
  const dressBack = page.waitForResponse((r) => r.url().includes('/api/wardrobe/dress') && r.status() === 200);
  await card.locator('.cc-row', { hasText: /winter coat/i }).first().locator('button', { hasText: expectedAfter }).click();
  await dressBack;
  await page.keyboard.press('Escape');
  await expect(card).toBeHidden();

  // 3. Settings > General exposes the "Auto winter coat" toggle, defaults ON, persists and hits /api/wardrobe/auto_coat.
  await page.keyboard.press('Escape');
  const settingsBtn = page.locator('#menu button', { hasText: /^Settings$/i }).first();
  await expect(settingsBtn).toBeVisible({ timeout: 10_000 });
  await settingsBtn.click();
  const autoCoatRow = page.locator('#menu .mm-set-row', { hasText: /Auto winter coat/i }).first();
  await expect(autoCoatRow).toBeVisible({ timeout: 10_000 });
  const autoCoatToggle = autoCoatRow.locator('button').first();
  await expect(autoCoatToggle).toContainText(/On/i);

  const offResp = page.waitForResponse((r) => r.url().includes('/api/wardrobe/auto_coat') && r.status() === 200);
  await autoCoatToggle.click();
  const offJson = await (await offResp).json();
  expect(offJson).toEqual({ enabled: false });
  await expect(autoCoatToggle).toContainText(/Off/i);
  const storedOff = await page.evaluate(() => JSON.parse(localStorage.getItem('sovereign:settings') || '{}').autoWinterCoat);
  expect(storedOff).toBe(false);

  const onResp = page.waitForResponse((r) => r.url().includes('/api/wardrobe/auto_coat') && r.status() === 200);
  await autoCoatToggle.click();
  const onJson = await (await onResp).json();
  expect(onJson).toEqual({ enabled: true });
  await expect(autoCoatToggle).toContainText(/On/i);
}

for (const [label, viewport, uiScale] of [
  ['1x (1920x1080)', { width: 1920, height: 1080 }, 1],
  ['2x (5120x2160)', { width: 5120, height: 2160 }, 2],
] as const) {
  test(`temperature UI, satchel winter coat, and auto-dress toggle at ${label}`, async ({ browser }) => {
    const { ctx, page, logs } = await openScaled(browser, viewport, uiScale);
    try {
      await verifyWeatherAndCoatUi(page, viewport);
      expect(logs.filter((l) => /TypeError|ReferenceError|Uncaught/i.test(l))).toEqual([]);
    } finally {
      await ctx.close();
    }
  });
}
