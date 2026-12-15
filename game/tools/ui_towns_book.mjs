/**
 * ui_towns_book.mjs - Living Towns, the Towns book in a real client (11-10):
 *   the book opened from its HUD tab and from its hotkey (O), the list, a place chosen, the
 *   three doors out (a head's dossier, the county's account, the calendar at the market day),
 *   at UI scale 1 and 2 (a true 2x needs a 2560-wide window). The world copy has had no account
 *   day yet, so the live book shows the empty state; one still feeds the book a REPORT through
 *   its fixture door (window.__townsFixture) on the live payload, to show the reported look.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_towns_book.mjs --out <dir> --show-ui \
 *     --backend-port 8012 --vite-port 5176
 */
import fs from 'node:fs';
import path from 'node:path';

const TAB = '.hud-group[data-tab="towns"]';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'towns_book.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const live = await api('GET', '/api/towns/book');
  notes.payload = live;
  write();

  for (const scale of [1, 2]) {
    const out = {};
    const settings = { ...job.settings, uiScale: scale };
    const [w0, h0] = [job.width, job.height];
    if (scale === 2) [job.width, job.height] = [2560, 1440];
    const g = await openGame(browser, { settings, tag: `t${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(2500);
    const bookOpen = () => page.evaluate(() => {
      const r = document.querySelector('.fw-panel.towns-panel');
      return !!r && getComputedStyle(r).display !== 'none';
    });
    const state = () => page.evaluate(() => {
      const r = document.querySelector('.fw-panel.towns-panel');
      const t = (s) => r?.querySelector(s)?.textContent?.trim() ?? null;
      return {
        open: !!r && getComputedStyle(r).display !== 'none',
        zoom: getComputedStyle(document.querySelector('#ui')).zoom,
        underUi: !!r?.closest('#ui'),
        sub: t('.fw-sub'),
        rows: [...(r?.querySelectorAll('.tw-row') ?? [])].map((b) => ({
          id: b.dataset.id, on: b.classList.contains('on'), text: b.textContent?.trim() })),
        right: t('.fw-right'),
        frame: (() => { const f = r?.querySelector('.tp-frame'); if (!f) return null; const b = f.getBoundingClientRect(); return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }; })(),
      };
    });

    // 1. the HUD tab
    out.tabFound = await page.evaluate((s) => !!document.querySelector(s), TAB);
    await page.click(TAB);
    out.byButton = await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0
      || /hold no seat|No town/.test(document.querySelector('.towns-panel .fw-left')?.textContent ?? ''), undefined, 20000);
    out.afterButton = await state();
    await snap(g, `T${scale}0_open_by_tab`);
    // 2. Escape shuts it; the hotkey opens it again
    await page.keyboard.press('Escape');
    await sleep(500);
    out.closedByEsc = !(await bookOpen());
    await page.mouse.move(5, 5);
    await page.keyboard.press('o');
    await sleep(400);
    out.byHotkey = await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);
    out.afterHotkey = await state();
    await page.keyboard.press('o');
    await sleep(400);
    out.hotkeyToggledShut = !(await bookOpen());
    await page.keyboard.press('o');
    await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);

    // 3. choose the last place in the list
    const rows = out.afterHotkey.rows;
    if (rows.length > 1) {
      const last = rows[rows.length - 1].id;
      await page.click(`.towns-panel .tw-row[data-id="${last}"]`);
      await sleep(400);
      out.picked = await state();
      out.pickedFillsRight = out.picked.rows.find((r) => r.on)?.id === last
        && (out.picked.right ?? '').includes(live.places.find((p) => p.id === last)?.name ?? '#');
      await snap(g, `T${scale}1_picked_${rows.length > 1 ? 'last' : 'only'}`);
      await page.click(`.towns-panel .tw-row[data-id="${rows[0].id}"]`);
      await sleep(300);
    }

    if (scale === 1) {
      // 4. the doors: the head's dossier
      const hasDossier = await page.evaluate(() => !!document.querySelector('.towns-panel [data-act="dossier"]'));
      if (hasDossier) {
        await page.click('.towns-panel [data-act="dossier"]');
        out.dossier = await waitUntil(page, () => {
          const v = document.querySelector('.char-card-veil');
          return !!v && v.style.display !== 'none' && (v.textContent ?? '').length > 40;
        }, undefined, 20000);
        await sleep(800);
        await snap(g, 'T12_dossier_over_book');
        await page.keyboard.press('Escape');
        await sleep(600);
        out.bookAfterDossier = await bookOpen();
      }
      // the county's account
      await page.click('.towns-panel [data-act="economy"]');
      out.economy = await waitUntil(page, () => {
        const r = document.querySelector('.fw-panel.economy-panel');
        return !!r && getComputedStyle(r).display !== 'none';
      }, undefined, 20000);
      await sleep(1200);
      await page.keyboard.press('Escape');
      await sleep(500);
      out.townsUnderEconomyStill = await bookOpen();
      // the calendar at the market day
      const day = await page.evaluate(() => document.querySelector('.towns-panel [data-act="calendar"][data-day]')?.getAttribute('data-day'));
      await page.click('.towns-panel [data-act="calendar"][data-day]');
      out.calendar = await waitUntil(page, () => document.body.classList.contains('calendar-open'), undefined, 20000);
      await sleep(1500);
      out.calendarDay = { asked: day, text: await page.evaluate(() => document.querySelector('.cal-veil')?.textContent?.slice(0, 300) ?? null) };
      await snap(g, 'T13_calendar_market_day');
      await page.keyboard.press('Escape');
      await sleep(500);
      out.calendarClosed = !(await page.evaluate(() => document.body.classList.contains('calendar-open')));
      // the foot's calendar door (no day)
      await page.keyboard.press('o');
      await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);
      await page.click('.towns-panel .tw-foot [data-act="calendar"]');
      out.footCalendar = await waitUntil(page, () => document.body.classList.contains('calendar-open'), undefined, 20000);
      await page.keyboard.press('Escape');
      await sleep(400);
    }

    // 5. the reported look, on the live payload (fixture door; the world copy has no account yet)
    const fx = JSON.parse(JSON.stringify(live));
    const [p0, p1] = fx.places;
    if (p0) {
      p0.report = { day: 0, date_s: fx.today_s, by_cid: p0.head?.cid ?? '', by_style: p0.head?.style ?? 'Reeve',
        by_name: p0.head?.name ?? '', render_d: 1093, render_s: '£4 11s 1d', prev_render_d: 1180, prev_render_s: '£4 18s 4d',
        robbed_d: 0, robbed_s: '0d' };
    }
    if (p1) {
      p1.report = { day: 0, date_s: fx.today_s, by_cid: p1.head?.cid ?? '', by_style: p1.head?.style ?? 'Reeve',
        by_name: '', render_d: 96, render_s: '8s', prev_render_d: 130, prev_render_s: '10s 10d',
        robbed_d: 40, robbed_s: '3s 4d' };
      if (p1.head) p1.head.name = '';
    }
    await page.evaluate(([v, id]) => window.__townsFixture?.(v, id), [fx, p1?.id ?? p0?.id]);
    await sleep(600);
    out.fixture = await state();
    await snap(g, `T${scale}4_reported_fixture`);
    if (p0) {
      await page.click(`.towns-panel .tw-row[data-id="${p0.id}"]`);
      await sleep(400);
      out.fixtureSeat = await state();
      if (scale === 1) await snap(g, 'T15_reported_seat_fixture');
    }
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[t${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`scale${scale}`] = out;
    write();
    log(`[towns] scale ${scale}: ${JSON.stringify({ ...out, afterButton: undefined, afterHotkey: undefined, picked: undefined, fixture: undefined, fixtureSeat: undefined })}`);
    await g.context.close();
  }
  write();
}
