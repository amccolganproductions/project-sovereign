/**
 * ui_town_services_q.mjs - the town services batch (plan Q, 11-14), its client surfaces in a real
 *   client at UI scale 1 and 2: the parley's "Fetch my order…" command and its order list, the
 *   Asks drawer's "Ask the way…" row and the armed chip, the satchel's books with Read and a
 *   sitting's line, and the Towns book's "Its character" section.
 *   The keep staging has no strange town, no open order and no book, so the chip menu's two new
 *   lists and the book shelf are FIXTURES fed through Playwright routes (the real chip menu is
 *   fetched and only `ask_way` / `fetch_order` are set). The rows' text is BENCH TEXT only.
 * Driven by look_bench (staging keep):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state parley-open \
 *     --script game/tools/ui_town_services_q.mjs --out <dir> --show-ui \
 *     --backend-port 8023 --vite-port 5187
 */
import fs from 'node:fs';
import path from 'node:path';

const BOOKS = [
  { item_id: 'bk_bench_1', book_key: 'book_herbal', name: 'Book of Simples and Herbs', skill: 'learning',
    subject: 'physick and simples', sittings: 4, done: 1, state: 'started', can_read: true, reason: '' },
  { item_id: 'bk_bench_2', book_key: 'book_laws', name: 'Book of Dooms and Shire-Law, with the Customs of the Hundred Courts Set Down at Length',
    skill: 'stewardship', subject: 'the dooms and customs of the shire', sittings: 6, done: 0, state: 'unread',
    can_read: true, reason: '' },
  { item_id: 'bk_bench_3', book_key: 'book_psalter', name: 'Psalter', skill: 'learning', subject: 'the Psalms in Latin',
    sittings: 2, done: 2, state: 'read', can_read: false,
    reason: 'You have read this through; it has nothing more to teach you.' },
];

export async function run(ctx) {
  const { browser, openGame, snap, keepHome, job, sleep, waitUntil, info, log } = ctx;
  const notes = { info: { keep: info.keep, npcs: (info.npcs ?? []).length } };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'town_services_q.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const target = (info.npcs ?? []).find((n) => !/^(a|an|the)\s/i.test(n.name ?? '')) ?? (info.npcs ?? [])[0];
  notes.target = target ?? null;

  for (const scale of [1, 2]) {
    const out = {};
    const settings = { ...job.settings, uiScale: scale, clickToContinue: false };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = scale === 2 ? [2560, 1440] : [1920, 1080];
    const g = await openGame(browser, { settings, tag: `q${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    const step = async (what, fn) => {
      try { await fn(); } catch (e) { out[`FAILED ${what}`] = String(e?.message ?? e).slice(0, 300); }
    };
    const drawerText = () => page.evaluate(() => (document.querySelector('.dialogue-panel .dlg-drawer')?.innerText ?? '').slice(0, 900));
    const clickText = (sel, re) => page.evaluate(({ sel, re }) => {
      const rx = new RegExp(re);
      const el = [...document.querySelectorAll(sel)].find((e) => rx.test((e.textContent ?? '').trim()));
      if (!el) return false;
      el.click();
      return true;
    }, { sel, re });
    try {
      // The fixtures: the chip menu's new lists (the servant is the soul talked to) and the shelf.
      await page.route('**/api/parley/chip_menu', async (route) => {
        let real = {};
        try { real = await (await route.fetch()).json(); } catch { real = {}; }
        const sv = target?.id ? [target.id] : [];
        await route.fulfill({ json: { ...real,
          ask_way: { settlement_id: 'bench_town', kinds: ['Bakery', 'House of worship', 'Inn', 'Smithy'] },
          fetch_order: { servants: sv, orders: [
            { order_id: 'o1', what: 'a gown of fine blue wool, lined with squirrel and trimmed at the hem with silk braid', shop: 'The Gilded Needle',
              settlement_id: 's1', settlement: 'Wexcombe-under-the-Hill', owed: 160, due_day: 0, ready: true, being_fetched: false },
            { order_id: 'o2', what: 'Book of Simples and Herbs', shop: 'the scribe', settlement_id: 's2',
              settlement: 'Ashford', owed: 72, due_day: 739000, ready: false, being_fetched: false },
            { order_id: 'o3', what: 'a silver ring', shop: 'the jeweller', settlement_id: 's2', settlement: 'Ashford',
              owed: 30, due_day: 738990, ready: true, being_fetched: true },
          ] } } });
      });
      await page.route('**/api/books', (route) => route.fulfill({ json: { ok: true, books: BOOKS } }));
      await page.route('**/api/books/read', (route) => route.fulfill({ json: {
        ok: true, item_id: 'bk_bench_1', book_key: 'book_herbal', name: 'Book of Simples and Herbs', skill: 'learning',
        sitting: 2, sittings: 4, finished: false, minutes: 120, lesson: null,
        line: 'You sit to the Book of Simples and Herbs for a space; 2 more sittings to finish it.' } }));

      await keepHome(g, info, `q${scale}`);
      out.zoom = await page.evaluate(() => getComputedStyle(document.querySelector('#ui')).zoom);

      await step('talk', async () => {
        if (!target) throw new Error('nobody in the hall');
        out.talked = await page.evaluate((cid) => window.__sovereignTalk?.(cid), target.id);
        out.up = await waitUntil(page, () => !!document.querySelector('.dialogue-panel') && !!document.querySelector('.parley-rail'), undefined, 20000);
        await page.waitForTimeout(2500);
        await g.quiet(800, 15000);
      });
      await step('command tab', async () => {
        await page.click('.dialogue-panel .dlg-tab-command');
        await page.waitForTimeout(1500);
        out.commandDrawer = await drawerText();
        await snap(g, `Q${scale}1_command_tab`);
        out.fetchTile = await clickText('.dialogue-panel .dlg-drawer .dlg-tile', '^Fetch my order');
        await page.waitForTimeout(800);
        out.orderList = await drawerText();
        out.disabledPills = await page.evaluate(() => [...document.querySelectorAll('.dialogue-panel .dlg-drawer .dlg-pill')]
          .map((b) => ({ t: (b.textContent ?? '').trim(), dis: b.disabled, w: Math.round(b.getBoundingClientRect().width) })));
        await snap(g, `Q${scale}2_fetch_order_list`);
        out.armedOrder = await clickText('.dialogue-panel .dlg-drawer .dlg-pill:not([disabled])', '^A gown');
        await page.waitForTimeout(800);
        out.chipsAfterOrder = await page.evaluate(() => (document.querySelector('.dialogue-panel')?.innerText ?? '').slice(0, 600));
        await snap(g, `Q${scale}3_order_armed`);
        // set the chip down again (its ✕), so the next deed is alone
        await page.evaluate(() => document.querySelector('.dialogue-panel .dlg-token-x, .dialogue-panel .dlg-chip-x')?.click());
      });
      await step('asks tab', async () => {
        // crime-flow G: the book docks the Matters page; the talk's asks are on it (.pmw-asks)
        await page.click('.dialogue-panel .dlg-tab-matters');
        await waitUntil(page, () => !!document.querySelector('.pmw-asks .dlg-tile'), undefined, 20000);
        await page.waitForTimeout(800);
        out.askTile = await clickText('.pmw-asks .dlg-tile', '^Ask the way');
        await page.waitForTimeout(600);
        out.askDrawer = await page.evaluate(() => (document.querySelector('.pmw-asks')?.innerText ?? '').slice(0, 900));
        await snap(g, `Q${scale}4_ask_the_way_row`);
        out.armedAsk = await clickText('.pmw-asks .dlg-stake', '^An inn$');
        await page.waitForTimeout(800);
        out.afterAsk = await page.evaluate(() => (document.querySelector('.dialogue-panel')?.innerText ?? '').slice(0, 600));
        await snap(g, `Q${scale}5_ask_the_way_armed`);
      });
      await step('leave talk', async () => {
        // the armed chip first (one Escape folds a drawer), then Take Leave ends the talk
        await page.keyboard.press('Escape');
        await sleep(300);
        if (await page.evaluate(() => document.body.classList.contains('menu-open'))) await page.keyboard.press('Escape');
        out.tookLeave = await clickText('.dialogue-panel button', '^Take Leave$');
        out.talkClosed = await waitUntil(page, () => {
          const d = document.querySelector('.dialogue-panel');
          return !d || getComputedStyle(d).display === 'none' || d.getBoundingClientRect().width === 0;
        }, undefined, 15000);
        await sleep(800);
      });
      await step('satchel', async () => {
        await page.evaluate(() => document.querySelector('[data-tab="satchel"]')?.click());
        out.satchel = await waitUntil(page, () => /Simples/.test(document.querySelector('.char-card-veil')?.textContent ?? ''), undefined, 20000);
        await page.waitForTimeout(600);
        out.satchelText = await page.evaluate(() => (document.querySelector('.char-card-veil')?.innerText ?? '').slice(0, 900));
        await snap(g, `Q${scale}6_satchel_books`);
        out.readClicked = await clickText('.char-card-veil .cc-row-btn', '^Read on$');
        await waitUntil(page, () => /2 more sittings/.test(document.querySelector('.char-card-veil')?.textContent ?? ''), undefined, 20000);
        await page.waitForTimeout(500);
        out.afterRead = await page.evaluate(() => (document.querySelector('.char-card-veil')?.innerText ?? '').slice(0, 900));
        await snap(g, `Q${scale}7_satchel_after_sitting`);
        await page.keyboard.press('Escape');
        await sleep(500);
      });
      await step('towns book', async () => {
        await page.mouse.move(5, 5);
        await page.keyboard.press('o');
        out.towns = await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0
          || /hold no seat|No town/.test(document.querySelector('.towns-panel')?.textContent ?? ''), undefined, 25000);
        await page.waitForTimeout(800);
        await page.evaluate(() => document.querySelector('.towns-panel .tw-row')?.click());
        await page.waitForTimeout(800);
        out.townsRight = await page.evaluate(() => (document.querySelector('.towns-panel .fw-right')?.innerText ?? '').slice(0, 900));
        await snap(g, `Q${scale}8_towns_character`);
      });
    } finally {
      out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[q${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
        && !/Outdated Optimize/.test(l)).slice(-20);
      notes[`scale${scale}`] = out;
      write();
      log(`[q] scale ${scale}: ${JSON.stringify(out).slice(0, 1500)}`);
      await g.context.close();
    }
  }
  write();
}
