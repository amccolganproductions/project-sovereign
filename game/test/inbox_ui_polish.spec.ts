import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { BACKEND, bootGame, collectConsole } from './helpers';

const MOCK_ROWS = [
  'Zedrick of Oakhaven', 'Aldric Vance', 'Beatrice of Fen', 'Cuthbert of Rye',
  'Eadric the Bold', 'Fulk de Lacy', 'Gisela of Ashby', 'Hugh FitzRoy',
  'Isolde of Thorne', 'Kenelm Ward', 'Merek the Baker',
].map((name, i) => ({
  id: `n_${i}`, name, named: true, is_noble: i < 4, roles: [i === 0 ? 'Steward' : 'Courtier'],
  relation: null, met: true, deceased: false, tier: i < 5 ? 2 : 1, home: i % 2 ? 'Thornmoor' : 'Oakhaven',
  location: { text: 'In the hall', nav: null },
}));
MOCK_ROWS.push(
  { id: 'sg', name: 'Sir Godwin', named: true, is_noble: true, roles: ['Household Knight'], relation: null, met: true, deceased: false, tier: 2, home: 'Thornmoor', location: { text: 'In the hall', nav: null } },
  { id: 'u1', name: 'A girl', named: false, is_noble: false, roles: ['Servant'], relation: null, met: false, deceased: false, tier: 0, home: 'Thornmoor', location: { text: 'In the hall', nav: null } },
  { id: 'u2', name: 'A courtier', named: false, is_noble: false, roles: ['Courtier'], relation: null, met: false, deceased: false, tier: 0, home: 'Oakhaven', location: { text: 'In the hall', nav: null } },
  { id: 'u3', name: 'An old woman', named: false, is_noble: false, roles: ['Villager'], relation: null, met: false, deceased: false, tier: 0, home: 'Oakhaven', location: { text: 'In the hall', nav: null } },
  { id: 'u4', name: 'A household knight', named: false, is_noble: false, roles: ['Household Knight'], relation: null, met: false, deceased: false, tier: 0, home: 'Thornmoor', location: { text: 'In the hall', nav: null } },
);

async function openScaled(
  browser: Browser,
  viewport: { width: number; height: number },
  uiScale: number,
): Promise<{ ctx: BrowserContext; page: Page; logs: string[]; keepId: string; npcId: string; pageCid: string | null }> {
  const ctx = await browser.newContext({ viewport });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write']);
  const page = await ctx.newPage();
  await page.addInitScript((s) => localStorage.setItem('sovereign:settings', JSON.stringify({ uiScale: s })), uiScale);
  const logs = collectConsole(page);
  await page.route('**/api/player/circle/*', async (route) => {
    await route.fulfill({ json: { ok: true, rows: MOCK_ROWS } });
  });
  await page.route('**/api/player/fort_present', async (route) => {
    await route.fulfill({ json: { ok: true, ids: MOCK_ROWS.map((r) => r.id) } });
  });
  await bootGame(page);
  const setup = await page.evaluate(async (api) => {
    const post = (p: string, b: unknown) =>
      fetch(api + p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find((l) => l.type === 'Fortification')!;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall')!;
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    const room = await (await fetch(`${api}/api/room`)).json();
    const npcs = (room.npcs as { id: string; serves_you?: boolean }[]) ?? [];
    const pg = npcs.find((n) => n.serves_you)?.id ?? null;
    return { keepId: lot.structure_id as string, npcId: npcs[0]?.id ?? '', pageCid: pg };
  }, BACKEND);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keepId);
  await page.waitForTimeout(3000);
  // Pause heavy SwiftShader 3D frames (esp. 5120x2160 Keep with 49 NPCs) so DOM/pointer tests stay responsive.
  await page.evaluate(() => (window.__sovereign.scene() as { getEngine?: () => { stopRenderLoop(): void } } | null)?.getEngine?.()?.stopRenderLoop());
  return { ctx, page, logs, ...setup };
}

async function dragSelectEl(page: Page, selector: string): Promise<{ text: string; midX: number; midY: number }> {
  const box = await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let tn: Text | null = null;
    while (w.nextNode()) {
      const n = w.currentNode as Text;
      if ((n.textContent ?? '').trim().length >= 4) { tn = n; break; }
    }
    if (!tn) return null;
    const r = document.createRange();
    r.selectNodeContents(tn);
    const rect = r.getBoundingClientRect();
    return { x1: rect.left + 2, x2: Math.min(rect.right - 2, rect.left + 90), y: rect.top + rect.height / 2 };
  }, selector);
  expect(box, `selectable text found for ${selector}`).not.toBeNull();
  await page.mouse.move(box!.x1, box!.y);
  await page.mouse.down({ button: 'left' });
  await page.mouse.move(box!.x2, box!.y, { steps: 6 });
  await page.mouse.up({ button: 'left' });
  const text = await page.evaluate(() => {
    const hl = (CSS as unknown as { highlights: Map<string, { values(): Iterable<AbstractRange> }> }).highlights.get('sovereign-sel');
    const first = hl ? [...hl.values()][0] : null;
    if (!first) return '';
    const r = document.createRange();
    r.setStart(first.startContainer, first.startOffset);
    r.setEnd(first.endContainer, first.endOffset);
    return r.toString();
  });
  return { text, midX: (box!.x1 + box!.x2) / 2, midY: box!.y };
}

async function verifyRegressions(page: Page): Promise<void> {
  const ctxMenu = page.locator('.ctx-menu.ctx-text-menu');
  const hlInfo = () => page.evaluate(() => {
    const hl = (CSS as unknown as { highlights: Map<string, { size: number; values(): Iterable<AbstractRange> }> }).highlights.get('sovereign-sel');
    const first = hl ? [...hl.values()][0] : null;
    const r = document.createRange();
    if (first) { r.setStart(first.startContainer, first.startOffset); r.setEnd(first.endContainer, first.endOffset); }
    return { size: hl?.size ?? 0, text: first ? r.toString() : '', native: window.getSelection()?.toString() ?? '' };
  });

  // MattersWindow + New matter (.pmw-nm-find): typing keeps focus across async /api/claims paint() & filters pills
  let releaseClaims!: () => void;
  const claimsGate = new Promise<void>((r) => { releaseClaims = r; });
  await page.route('**/api/claims*', async (route) => { await claimsGate; await route.continue(); });
  const claimsResp = page.waitForResponse((r) => r.url().includes('/api/claims') && r.request().method() === 'GET');
  await page.locator('.hud-group[data-tab="matters"]').click();
  await expect(page.locator('.matters-panel')).toBeVisible();
  await page.locator('.matters-panel [data-act="pick"][data-id="mynew"]').click();
  const nmFind = page.locator('.matters-panel .pmw-nm-find');
  await expect(nmFind).toBeVisible();
  await nmFind.click();
  await nmFind.pressSequentially('Be');
  expect(await page.evaluate(() => document.activeElement?.classList.contains('pmw-nm-find'))).toBe(true);
  releaseClaims();
  await Promise.all([claimsResp, page.unroute('**/api/claims*')]);
  await page.waitForTimeout(80);
  expect(await page.evaluate(() => document.activeElement?.classList.contains('pmw-nm-find'))).toBe(true);
  await expect(nmFind).toHaveValue('Be');
  await nmFind.pressSequentially('at');
  expect(await page.evaluate(() => document.activeElement?.classList.contains('pmw-nm-find'))).toBe(true);
  await expect(nmFind).toHaveValue('Beat');
  expect(await page.locator('.matters-panel [data-act="nm-who"]').allTextContents()).toEqual(['Beatrice of Fen']);
  await page.locator('.matters-panel [data-act="nm-who"]').first().click();
  await page.locator('.matters-panel [data-act="nm-kind"][data-v="theft"]').click();
  await nmFind.click();
  await nmFind.pressSequentially('Godwin');
  expect(await page.evaluate(() => document.activeElement?.classList.contains('pmw-nm-find'))).toBe(true);
  await expect(nmFind).toHaveValue('Godwin');
  expect(await page.locator('.matters-panel [data-act="nm-partner"]').allTextContents()).toEqual(['No one named', 'Sir Godwin']);
  await page.keyboard.press('Escape');
  await expect(page.locator('.matters-panel')).toBeHidden();

  // Double-click word & triple-click block in CharacterCard dossier + Escape yields to ctx-text-menu
  await page.locator('.hud-portrait-btn').click();
  await expect(page.locator('.char-card .dossier-prose').first()).toBeVisible({ timeout: 10_000 });
  const prosePt = await page.evaluate(() => {
    const p = [...document.querySelectorAll<HTMLElement>('.char-card .dossier-prose')].find((el) => el.offsetParent !== null && (el.textContent ?? '').trim().split(/\s+/).length >= 3);
    const tn = p ? document.createTreeWalker(p, NodeFilter.SHOW_TEXT).nextNode() as Text | null : null;
    if (!p || !tn) return null;
    const r = document.createRange();
    r.setStart(tn, 0); r.setEnd(tn, Math.min(4, (tn.textContent ?? '').length));
    const rect = r.getBoundingClientRect();
    return { x: rect.left + Math.max(2, rect.width / 2), y: rect.top + rect.height / 2, block: (p.textContent ?? '').trim() };
  });
  expect(prosePt).not.toBeNull();
  await page.mouse.dblclick(prosePt!.x, prosePt!.y);
  const dbl = await hlInfo();
  expect(dbl.size === 1 && dbl.text.length >= 2 && !/\s/.test(dbl.text) && dbl.native === '').toBe(true);
  for (let i = 0; i < 3; i++) await page.mouse.click(prosePt!.x, prosePt!.y);
  const tri = await hlInfo();
  expect({ size: tri.size, text: tri.text.trim(), native: tri.native }).toEqual({ size: 1, text: prosePt!.block, native: '' });
  await page.mouse.click(prosePt!.x, prosePt!.y, { button: 'right' });
  await expect(ctxMenu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(ctxMenu).toBeHidden();
  await expect(page.locator('.char-card')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.char-card')).toBeHidden();

  // Escape yields to ctx-text-menu over LetterPanel & reopen resets .lw-thread-find
  const lp = { ok: true, pending: [], on_the_road: [], threads: MOCK_ROWS.slice(0, 8).map((r, i) => ({
    cid: i === 0 ? 'sg' : r.id, name: i === 0 ? 'Sir Godwin' : r.name, title_name: '', title_id: '', unread: 0,
    letters: [{ id: `l${i + 1}`, dir: 'in', day: 1, date: '1 Jan 1066', body: 'My lord.\n\nThe border watches hold steady.', unread: false }],
  })) };
  await page.evaluate((p) => (window as unknown as { __lettersFixture?: (p: unknown, o: unknown) => void }).__lettersFixture?.(p, { cid: 'sg', focus: 'l1' }), lp);
  await expect(page.locator('.letter-panel .lw-hand p:last-child')).toBeVisible();
  const lSel = await dragSelectEl(page, '.letter-panel .lw-hand p:last-child');
  await page.mouse.click(lSel.midX, lSel.midY, { button: 'right' });
  await expect(ctxMenu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(ctxMenu).toBeHidden();
  await expect(page.locator('.letter-panel')).toBeVisible();
  await page.locator('.letter-panel .lw-thread-find').fill('Godwin');
  await expect(page.locator('.letter-panel .lw-thread')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(page.locator('.letter-panel')).toBeHidden();
  await page.evaluate((p) => (window as unknown as { __lettersFixture?: (p: unknown, o: unknown) => void }).__lettersFixture?.(p, { cid: 'sg', focus: 'l1' }), lp);
  await expect(page.locator('.letter-panel .lw-thread-find')).toHaveValue('');
  await expect(page.locator('.letter-panel .lw-thread')).toHaveCount(8);
  await page.keyboard.press('Escape');
  await expect(page.locator('.letter-panel')).toBeHidden();
}

test.describe('M6 UI polish (#13 + #21) at 1x and 2x scale', () => {
  test('1x scale (1920x1080): unnamed exclusion, sorted/searchable menus, copy/paste highlight', async ({ browser }) => {
    test.setTimeout(180_000);
    const { ctx, page, logs, npcId } = await openScaled(browser, { width: 1920, height: 1080 }, 1.0);
    try {
      expect(npcId).toBeTruthy();
      expect(await page.evaluate(() => getComputedStyle(document.getElementById('ui')!).getPropertyValue('--ui-scale').trim())).toBe('1');

      // #13 DialoguePanel: Fetch whom?
      await page.evaluate((cid) => window.__sovereignTalk?.(cid), npcId);
      await expect(page.locator('.dialogue-panel')).toBeVisible();
      await page.locator('.dlg-tab-command').click();
      await page.locator('.dlg-drawer .dlg-tile', { hasText: 'Fetch…' }).click();
      await expect(page.locator('.dlg-drawer-ask .dlg-pill').first()).toBeVisible();
      if ((await page.locator('.dlg-drawer-caption').last().textContent())?.includes('Who is to fetch')) {
        await page.locator('.dlg-drawer-ask .dlg-pill').first().click();
      }
      await expect(page.locator('.dlg-drawer-caption').last()).toContainText('Fetch whom?');
      await expect(page.locator('.dlg-ask-bar')).toBeVisible();
      const labels = await page.locator('.dlg-drawer-ask .dlg-pill').allTextContents();
      expect(labels.some((l) => /^(A|An) [a-z]/.test(l))).toBeFalsy();
      expect(labels).toContain('Sir Godwin');
      const castlePills = await page.locator('.dlg-ask-list .dlg-drawer-ask').last().locator('.dlg-pill').allTextContents();
      expect(castlePills).toEqual([...castlePills].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })));

      const askSearch = page.locator('.dlg-ask-bar input[type="search"]');
      await expect(askSearch).toBeVisible();
      await askSearch.click();
      await askSearch.fill('Beat');
      expect(await page.evaluate(() => document.activeElement?.closest('.dlg-ask-bar') !== null)).toBeTruthy();
      expect(await page.locator('.dlg-drawer-ask .dlg-pill').allTextContents()).toEqual(['Beatrice of Fen']);
      await askSearch.fill('');
      if ((await page.locator('.dlg-ask-bar [data-sort="az"]').count()) > 0) {
        await page.locator('.dlg-ask-bar [data-sort="az"]').click();
        const flatLabels = await page.locator('.dlg-drawer-ask .dlg-pill').allTextContents();
        expect(flatLabels).toEqual([...flatLabels].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })));
      }

      // #21 Prose highlight + Copy + Ctrl+C + Escape yield over CouncilPanel (z-index 70)
      await page.locator('.hud-group[data-tab="council"]').click();
      await expect(page.locator('.council-panel')).toBeVisible();
      await expect(page.locator('.council-panel .lw-tname, .council-panel .cw-seatname').first()).toBeVisible({ timeout: 15_000 });
      const sel = await dragSelectEl(page, '.council-panel .lw-tname, .council-panel .cw-seatname');
      expect(sel.text.length).toBeGreaterThanOrEqual(2);
      expect(await page.evaluate(() => window.getSelection()?.rangeCount ?? 0)).toBe(0);
      await page.mouse.click(sel.midX, sel.midY, { button: 'right' });
      const ctxMenu = page.locator('.ctx-menu.ctx-text-menu');
      await expect(ctxMenu).toBeVisible();
      expect(await ctxMenu.locator('.ctx-item').allTextContents()).toEqual(['Copy']);
      expect(await ctxMenu.evaluate((el) => Number(getComputedStyle(el).zIndex))).toBe(950);

      // Escape closes ctx-text-menu without closing CouncilPanel
      await page.keyboard.press('Escape');
      await expect(ctxMenu).toBeHidden();
      await expect(page.locator('.council-panel')).toBeVisible();

      // Right-click Copy + Ctrl+C
      await page.mouse.click(sel.midX, sel.midY, { button: 'right' });
      await ctxMenu.locator('.ctx-item', { hasText: 'Copy' }).click();
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(sel.text);
      await page.evaluate(() => navigator.clipboard.writeText('cleared'));
      await page.keyboard.press('Control+c');
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(sel.text);
      await page.keyboard.press('Escape');
      await expect(page.locator('.council-panel')).toBeHidden();

      // #21 Input Cut/Copy/Paste/Select all
      const dlgIn = page.locator('.dlg-input');
      await dlgIn.fill('Aldric');
      await dlgIn.selectText();
      const inBox = (await dlgIn.boundingBox())!;
      await page.mouse.click(inBox.x + 20, inBox.y + 12, { button: 'right' });
      await expect(ctxMenu).toBeVisible();
      expect(await ctxMenu.locator('.ctx-item').allTextContents()).toEqual(['Cut', 'Copy', 'Paste', 'Select all']);
      await ctxMenu.locator('.ctx-item', { hasText: 'Copy' }).click();
      await dlgIn.evaluate((el: HTMLTextAreaElement) => { el.focus(); el.setSelectionRange(el.value.length, el.value.length); });
      await page.mouse.click(inBox.x + 200, inBox.y + 12, { button: 'right' });
      await ctxMenu.locator('.ctx-item', { hasText: 'Paste' }).click();
      await expect(dlgIn).toHaveValue('AldricAldric');

      // #renderCanvas drag creates no highlight
      await page.mouse.move(120, 300);
      await page.mouse.down({ button: 'left' });
      await page.mouse.move(220, 340, { steps: 4 });
      await page.mouse.up({ button: 'left' });
      expect(await page.evaluate(() => (CSS as unknown as { highlights: Map<string, unknown> }).highlights.has('sovereign-sel'))).toBe(false);

      // #13 Docked MattersWindow: 'b' hotkey does not clobber docked mode into free mode
      await page.locator('.dlg-tab-matters').click();
      await expect(page.locator('.matters-panel.pmw-docked')).toBeVisible();
      await page.keyboard.press('b');
      await expect(page.locator('.matters-panel.pmw-docked')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.locator('.matters-panel')).toBeHidden();

      // #13 HUDBar court & known sorted + keeps !r.named
      await page.locator('.dlg-leave').click();
      await page.locator('.hud-group[data-panel="court"]').click();
      await expect(page.locator('.hud-panel')).toBeVisible();
      await expect(page.locator('.hud-panel .hud-row-name').first()).toBeVisible({ timeout: 10_000 });
      const courtNames = await page.locator('.hud-panel .hud-row-name').evaluateAll((els) => els.map((e) => e.firstChild?.textContent ?? ''));
      expect(courtNames).toContain('A girl');
      expect(courtNames).toEqual([...courtNames].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })));
      await page.locator('.hud-circle-bar input[type="search"]').fill('Beatrice');
      expect(await page.locator('.hud-panel .hud-row-name').count()).toBe(1);

      // #13 PagePicker: unnamed exclusion, sorted groups, search & A–Z toggle, .ctx-item only on people
      await page.evaluate(async (apiBase) => {
        const [{ PagePicker }, { BackendAPI }] = await Promise.all([
          import('/src/ui/PagePicker.ts' as string),
          import('/src/net/BackendAPI.ts' as string),
        ]);
        const picker = new PagePicker();
        picker.open(new BackendAPI(apiBase), { x: 300, y: 180 }, 'fetch', () => {}, [
          { id: 'l0', name: 'A guard' },
          { id: 'l2', name: 'Wulfric of Fen' },
          { id: 'l1', name: 'Edith Thorne' },
        ]);
      }, BACKEND);
      await expect(page.locator('.page-picker .ctx-item').first()).toBeVisible();
      const ppItems = await page.locator('.page-picker .ctx-item').allTextContents();
      expect(ppItems.some((l) => /^(A|An) [a-z]/.test(l))).toBeFalsy();
      expect(ppItems.slice(0, 2)).toEqual(['Edith Thorne', 'Wulfric of Fen']);
      await page.locator('.page-picker .pp-find').fill('Godwin');
      expect(await page.locator('.page-picker .ctx-item').allTextContents()).toEqual(['Sir Godwin']);
      await page.locator('.page-picker .pp-find').fill('');
      await page.locator('.page-picker .pp-sort[data-sort="az"]').click();
      const ppFlat = await page.locator('.page-picker .ctx-item').allTextContents();
      expect(ppFlat).toEqual([...ppFlat].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' })));
      await page.keyboard.press('Escape');
      await expect(page.locator('.hud-panel')).toBeHidden();
      await verifyRegressions(page);
      expect(logs.filter((l) => l.startsWith('[pageerror]'))).toEqual([]);
    } finally { await ctx.close(); }
  });

  test('2x scale (5120x2160): UI scaling law on copy menu & ask bar', async ({ browser }) => {
    test.setTimeout(180_000);
    const { ctx, page, logs, npcId } = await openScaled(browser, { width: 5120, height: 2160 }, 2.0);
    try {
      expect(await page.evaluate(() => getComputedStyle(document.getElementById('ui')!).getPropertyValue('--ui-scale').trim())).toBe('2');
      await page.evaluate((cid) => window.__sovereignTalk?.(cid), npcId);
      await expect(page.locator('.dialogue-panel')).toBeVisible();
      await page.locator('.dlg-tab-command').click();
      await page.locator('.dlg-drawer .dlg-tile', { hasText: 'Fetch…' }).click();
      await expect(page.locator('.dlg-drawer-ask .dlg-pill').first()).toBeVisible();
      if ((await page.locator('.dlg-drawer-caption').last().textContent())?.includes('Who is to fetch')) {
        await page.locator('.dlg-drawer-ask .dlg-pill').first().click();
      }
      await expect(page.locator('.dlg-ask-bar')).toBeVisible();
      const drawerOk = await page.evaluate(() => {
        const d = document.querySelector('.dlg-drawer') as HTMLElement;
        const r = d.getBoundingClientRect();
        return d.scrollWidth <= d.clientWidth + 2 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1;
      });
      expect(drawerOk).toBeTruthy();

      await page.locator('.hud-group[data-tab="council"]').click();
      await expect(page.locator('.council-panel')).toBeVisible();
      await expect(page.locator('.council-panel .lw-tname, .council-panel .cw-seatname').first()).toBeVisible({ timeout: 15_000 });
      const sel = await dragSelectEl(page, '.council-panel .lw-tname, .council-panel .cw-seatname');
      await page.mouse.click(sel.midX, sel.midY, { button: 'right' });
      const ctxMenu = page.locator('.ctx-menu.ctx-text-menu');
      await expect(ctxMenu).toBeVisible();
      expect(await ctxMenu.evaluate((el) => getComputedStyle(el).zoom)).toBe('2');
      const box = (await ctxMenu.boundingBox())!;
      expect(Math.abs(box.x - sel.midX)).toBeLessThanOrEqual(40);
      expect(Math.abs(box.y - sel.midY)).toBeLessThanOrEqual(40);
      expect(box.x + box.width).toBeLessThanOrEqual(5121);
      expect(box.y + box.height).toBeLessThanOrEqual(2161);
      expect(box.width).toBeGreaterThan(360);
      await page.keyboard.press('Escape');
      await page.keyboard.press('Escape');
      await page.locator('.dlg-leave').click();
      await verifyRegressions(page);
      expect(logs.filter((l) => l.startsWith('[pageerror]'))).toEqual([]);
    } finally { await ctx.close(); }
  });
});
