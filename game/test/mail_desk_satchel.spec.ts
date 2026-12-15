import { expect, test, type Page } from '@playwright/test';

const BOOK = {
  scope: 'desk' as const,
  here_room_id: 'rm_solar',
  desk_id: 'desk_main',
  at_own_desk: true,
  carried_count: 1,
  carry_cap: 10,
  me: 'p1',
  me_name: 'Lord Rowan',
  pending: [],
  on_the_road: [],
  threads: [{
    cid: 'c_aldred',
    name: 'Aldred of Moor',
    title_name: 'Steward',
    portrait: null,
    unread: 1,
    letters: [
      {
        id: 'ltr_1', dir: 'in' as const, day: 730001, intent: 'news', body: 'Grain tally stands full.',
        unread: false, signed: true, carried: true, on_desk: false, folder: 'incoming',
      },
      {
        id: 'ltr_2', dir: 'in' as const, day: 730002, intent: 'news', body: 'Sealed border report.',
        unread: true, signed: true, carried: false, on_desk: true, folder: 'incoming', desk_id: 'desk_main',
      },
    ],
  }],
};

async function setupMocked(page: Page, uiScale: number): Promise<{ gatherCalls: number; readCalls: number; bookUrls: string[] }> {
  const counts = { gatherCalls: 0, readCalls: 0, bookUrls: [] as string[] };
  await page.addInitScript((scale) => {
    localStorage.setItem('sovereign:settings', JSON.stringify({ uiScale: scale, graphics: 'low' }));
    (window as Window & { __roomChangedCount?: number }).__roomChangedCount = 0;
    window.addEventListener('sovereign:room-changed', () => {
      (window as Window & { __roomChangedCount?: number }).__roomChangedCount!++;
    });
  }, uiScale);
  await page.route('**/api/**', async (route) => {
    const url = route.request().url();
    const json = (b: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(b) });
    if (url.includes('/api/worlds/w1/activate')) return json({ ok: true, restarting: false });
    if (url.includes('/api/worlds')) return json({ active_world_id: 'w1', worlds: [{ id: 'w1', name: 'Test', status: 'ready' }] });
    if (url.includes('/api/player/hud')) {
      return json({
        ok: true,
        player: { id: 'p1', name: 'Lord Rowan', role: 'Lord', gold: 240, is_noble: true },
        titles: [],
        location: { chain: [{ id: 'loc1', name: 'Thornmoor', type: 'Keep' }] },
        time: { day: 730002, minute: 540, date_s: '2nd of January, 1066' },
        home: { id: 'loc1', name: 'Thornmoor', away: false },
      });
    }
    if (url.includes('/api/inventory/player')) {
      return json({
        ok: true, gold: 240,
        items: [{
          id: 'ltr_1', name: 'A sealed letter', value: 1, bonus: '',
          letter_meta: { sender: 'Aldred of Moor', recipient: 'Lord Rowan', date: '1st of January', sealed: false, dir: 'in', folder: 'incoming' },
        }],
      });
    }
    if (url.includes('/api/books')) return json({ ok: true, books: [] });
    if (url.includes('/api/letters/betray_views')) return json({ views: {} });
    if (url.includes('/api/letters/gather_desk')) {
      counts.gatherCalls++;
      return json({ ok: true, gathered: ['ltr_2'], count: 1, carried: 2, cap: 10 });
    }
    if (url.includes('/api/letters/store_desk')) return json({ ok: true, stored: ['ltr_1'], count: 1, carried: 0, cap: 10 });
    if (url.includes('/api/letters/organize')) return json({ ok: true, folder: 'diplomacy', count: 1 });
    if (url.includes('/api/letters/book')) {
      counts.bookUrls.push(url);
      return json(BOOK);
    }
    if (url.includes('/api/letter/ltr_')) {
      counts.readCalls++;
      return json({
        id: 'ltr_2', body: 'Sealed border report.', sender: 'Aldred of Moor', recipient: 'Lord Rowan',
        signed: true, intent: 'news', state: 'read', returned: false, yours: true, date: '2nd of January',
      });
    }
    if (url.includes('/api/health')) return json({ ok: true });
    return json({ detail: 'mock-offline' }, 404);
  });
  await page.goto('/?gfx=low');
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, { timeout: 30_000 });
  return counts;
}

async function assertNoOverflow(page: Page, sel: string): Promise<void> {
  const box = await page.locator(sel).evaluate((el) => {
    const r = el.getBoundingClientRect();
    return {
      left: r.left, top: r.top, right: r.right, bottom: r.bottom,
      vw: window.innerWidth, vh: window.innerHeight,
      overX: el.scrollWidth > el.clientWidth + 2,
    };
  });
  expect(box.left).toBeGreaterThanOrEqual(-1);
  expect(box.top).toBeGreaterThanOrEqual(-1);
  expect(box.right).toBeLessThanOrEqual(box.vw + 1);
  expect(box.bottom).toBeLessThanOrEqual(box.vh + 1);
  expect(box.overX, `${sel} horizontal overflow`).toBe(false);
}

for (const cfg of [
  { label: '1x (1920x1080)', w: 1920, h: 1080, scale: 1 },
  { label: '2x (5120x2160)', w: 5120, h: 2160, scale: 2 },
]) {
  test(`Satchel Mail sub-view, Desk Org, room-changed sync & layout at ${cfg.label}`, async ({ page }) => {
    await page.setViewportSize({ width: cfg.w, height: cfg.h });
    const counts = await setupMocked(page, cfg.scale);

    await page.click('[data-tab="satchel"]');
    await expect(page.locator('.char-card .cc-title')).toHaveText('Satchel');
    await expect(page.locator('.cc-action', { hasText: /Read letter/i })).toHaveCount(0);
    const mailRow = page.locator('.cc-row', { hasText: 'Mail' });
    await expect(mailRow).toContainText('1 / 10 carried');
    await assertNoOverflow(page, '.char-card');

    await mailRow.getByRole('button', { name: 'Open' }).click();
    await expect(page.locator('.char-card .cc-title')).toHaveText('Satchel · Mail');
    await expect(page.locator('.cc-row', { hasText: 'Aldred of Moor' })).toBeVisible();
    await assertNoOverflow(page, '.char-card');
    await page.getByRole('button', { name: 'Open Mail Folio' }).click();
    await expect(page.locator('.letter-panel .tp-frame.lw')).toBeVisible();
    await page.click('.lw-close');

    await page.evaluate((b) => {
      (window as unknown as { __lettersFixture?: (p: unknown, o: unknown) => void }).__lettersFixture?.(b, {
        cid: 'c_aldred',
        desk: { roomId: 'rm_solar', deskId: 'desk_main', deskName: 'Oak Desk' },
      });
    }, BOOK);
    await expect(page.locator('.lw-org-where')).toContainText('At Oak Desk');
    await expect(page.locator('.lw-org-cap')).toContainText('Satchel: 1 / 10');
    await expect(page.locator('.lw-org [data-act="folder-filter"]')).toHaveCount(5);
    await assertNoOverflow(page, '.letter-panel .tp-frame.lw');

    await page.locator('[data-act="gather"]').click();
    await expect.poll(() => counts.gatherCalls).toBe(1);
    await expect.poll(() => page.evaluate(() => (window as Window & { __roomChangedCount?: number }).__roomChangedCount ?? 0)).toBeGreaterThanOrEqual(1);
    await page.locator('[data-act="break"]').click();
    await expect.poll(() => counts.readCalls).toBe(1);
    await expect.poll(() => page.evaluate(() => (window as Window & { __roomChangedCount?: number }).__roomChangedCount ?? 0)).toBeGreaterThanOrEqual(2);
    const zoom = await page.evaluate(() => getComputedStyle(document.getElementById('ui')!).zoom);
    expect(Number(zoom)).toBe(cfg.scale);

    // Blocker #1: foreign desk hides store-read and store-one
    await page.evaluate((b) => {
      (window as unknown as { __lettersFixture?: (p: unknown, o: unknown) => void }).__lettersFixture?.(
        { ...b, at_own_desk: false },
        { cid: 'c_aldred', desk: { roomId: 'rm_foreign', deskId: 'desk_other', deskName: 'Guest Desk' } },
      );
    }, BOOK);
    await expect(page.locator('.lw-org-where')).toContainText("Another's desk");
    await expect(page.locator('[data-act="store-read"]')).toHaveCount(0);
    await expect(page.locator('[data-act="store-one"]')).toHaveCount(0);

    // Blocker #2: closing desk panel then calling openFound does not leak stale desk_id
    await page.click('.lw-close');
    const prevBookCalls = counts.bookUrls.length;
    await page.evaluate((b) => {
      (window as unknown as { __lettersFixture?: (p: unknown, o: unknown) => void }).__lettersFixture?.(b, {
        found: { id: 'ltr_found', body: 'Found note.', sender: 'Aldred of Moor', recipient: 'Someone', signed: true, date: '2nd of January' },
      });
    }, BOOK);
    await expect.poll(() => counts.bookUrls.length).toBeGreaterThan(prevBookCalls);
    expect(counts.bookUrls[counts.bookUrls.length - 1]).not.toContain('desk_id');
  });
}
