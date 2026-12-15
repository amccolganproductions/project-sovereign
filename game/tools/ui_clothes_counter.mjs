/**
 * ui_clothes_counter.mjs - the shop panel at a clothier's in a real client (Living Towns WP-C;
 *   redrawn 11-11, the shop redesign): the staged Tailor's Wares (one list, short names, the whole
 *   phrase on hover), Your orders (one ready: Collect, double-clicked = one collect), Made to
 *   measure step by step (the piece, the cloth, the colour, the finish, confirm; a changed cloth
 *   re-quoted, Place order DOUBLE-clicked: exactly one order), a Mercer's showpiece refused by the
 *   law (its reason on hover) and the picker's barred line opened, the smith's better grade, a
 *   bench with no master and a full bench - at UI scale 1 (1920x1080), UI scale 2 in a 1280x720
 *   window and a true 2x (2560x1440).
 * SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): the server refuses the counter to a lord standing
 *   elsewhere, so the lord is stood in each staged shop (/api/dev/teleport) before it is opened;
 *   the first thing checked is that the counter REFUSES while he stands in his keep.
 * Driven by look_bench (staging clothes, look_bench_states._stage_clothes):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state clothes \
 *     --script game/tools/ui_clothes_counter.mjs --out <dir> --show-ui \
 *     --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const shops = info.shops;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'clothes_counter.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const standIn = async (sid) => api('GET', `/api/dev/teleport/${sid}_floor`);
  // the gate: from the keep, every counter refuses
  notes.fromKeep = await api('GET', `/api/trade/shop/${shops.tailor}`);
  for (const [k, sid] of Object.entries(shops)) {
    await standIn(sid);
    notes[`view_${k}`] = await api('GET', `/api/trade/shop/${sid}`);
  }
  write();

  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [1280, 720] },
    { key: '3', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const scale = pass.key === '1' ? 1 : 2;
    const out = { pass };
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `c${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(2500);
    const state = () => page.evaluate(() => {
      const f = document.querySelector('.tp-frame.sp');
      const rect = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }; };
      const body = f?.querySelector('.sp-body');
      const place = f?.querySelector('.sp-place');
      return {
        open: !!f && getComputedStyle(f.parentElement).display !== 'none',
        underUi: !!f?.closest('#ui'),
        zoom: getComputedStyle(document.querySelector('#ui')).zoom,
        viewport: [window.innerWidth, window.innerHeight],
        frame: rect(f), foot: rect(f?.querySelector('.sp-foot')), quote: rect(f?.querySelector('.sp-quote:not([hidden])')),
        bodyScroll: body ? { top: body.scrollTop, h: body.scrollHeight, client: body.clientHeight } : null,
        title: f?.querySelector('.sp-sign')?.textContent ?? null,
        sub: f?.querySelector('.sp-sub')?.textContent ?? null,
        tabs: [...(f?.querySelectorAll('.sp-tab') ?? [])].map((x) => x.textContent.trim()),
        rows: [...(f?.querySelectorAll('.sp-row') ?? [])].map((x) => x.textContent.replace(/\s+/g, ' ').trim()).slice(0, 30),
        steps: [...(f?.querySelectorAll('.sp-step') ?? [])].map((x) => x.textContent.trim()),
        quoteText: f?.querySelector('.sp-quote')?.textContent?.replace(/\s+/g, ' ').trim() ?? null,
        note: f?.querySelector('.sp-note')?.textContent ?? null,
        place: place ? { disabled: place.disabled, text: place.textContent, title: place.title } : null,
        tip: (() => { const t = document.querySelector('.sp-tip.on'); return t ? { text: t.textContent, rect: rect(t) } : null; })(),
      };
    });
    const openShop = async (sid) => {
      await standIn(sid);
      await page.evaluate((id) => window.__sovereign.trade(id), sid);
      return waitUntil(page, () => !!document.querySelector('.tp-frame.sp .sp-body .sp-intro, .tp-frame.sp .lw-blank'), undefined, 20000);
    };
    const closeShop = async () => {
      await page.evaluate(() => document.querySelector('.tp-frame.sp .sp-close')?.click());
      await sleep(300);
    };
    const tab = async (t) => {
      await page.click(`.tp-frame.sp .sp-tab[data-tab="${t}"]`);
      await sleep(350);
    };
    const quoted = () => waitUntil(page, () => {
      const q = document.querySelector('.tp-frame.sp .sp-quote:not([hidden])');
      return !!q && !q.querySelector('.sp-dim');
    }, undefined, 15000);
    const hover = async (sel) => {
      const el = await page.$(sel);
      if (!el) return null;
      await el.hover();
      await sleep(300);
      return (await state()).tip;
    };

    // 1. the Tailor: it opens at Your orders (one is ready), then the Wares
    out.tailorOpen = await openShop(shops.tailor);
    await sleep(500);
    out.tailorFirst = await state();
    await snap(g, `C${pass.key}0_tailor_orders`);
    if (await page.$('.tp-frame.sp .sp-tab[data-tab="wares"]')) await tab('wares');
    out.tailorWares = await state();
    out.tailorHover = await hover('.tp-frame.sp .sp-row[data-tip]');
    await snap(g, `C${pass.key}1_tailor_wares_hover`);

    // 2. made to measure, step by step
    await tab('make');
    out.pieceQuoted = await quoted();
    out.piece = await state();
    await snap(g, `C${pass.key}2_step_piece`);
    const kinds = notes.view_tailor?.commission?.kinds ?? [];
    const rich = kinds.find((k) => k.patterns.length > 1 && k.trims.length && k.dyeable)
      ?? kinds.find((k) => k.fabrics.length > 1) ?? kinds[0];
    if (rich) {
      await page.click(`.tp-frame.sp .sp-opt[data-ax="g"][data-v="${rich.g}"]`).catch(() => undefined);
      await quoted();
      await page.click('.tp-frame.sp .sp-step[data-step="cloth"]');
      await sleep(300);
      const fab = rich.fabrics[rich.fabrics.length - 1];
      await page.click(`.tp-frame.sp .sp-opt[data-ax="fabric"][data-v="${fab}"]`);
      out.placeWhileQuoting = (await state()).quoteText;
      if (rich.patterns.includes('striped')) await page.click('.tp-frame.sp .sp-opt[data-ax="pattern"][data-v="striped"]');
      await quoted();
      out.cloth = await state();
      await snap(g, `C${pass.key}3_step_cloth`);
      if (await page.$('.tp-frame.sp .sp-step[data-step="colour"]')) {
        await page.click('.tp-frame.sp .sp-step[data-step="colour"]');
        await sleep(300);
        const dyes = rich.dyes[fab] ?? [];
        if (dyes.length) await page.click(`.tp-frame.sp .sp-opt[data-ax="dye"][data-v="${dyes[Math.min(2, dyes.length - 1)]}"]`);
        await quoted();
        out.colour = await state();
        await snap(g, `C${pass.key}4_step_colour`);
      }
      if (await page.$('.tp-frame.sp .sp-step[data-step="finish"]')) {
        await page.click('.tp-frame.sp .sp-step[data-step="finish"]');
        await sleep(300);
        if (rich.trims.length) await page.click(`.tp-frame.sp .sp-opt[data-ax="trim"][data-v="${rich.trims[0]}"]`);
        await quoted();
        if (await page.$('.tp-frame.sp .sp-barred-t')) {
          await page.click('.tp-frame.sp .sp-barred-t');
          await sleep(250);
        }
        out.finish = await state();
        await snap(g, `C${pass.key}5_step_finish_barred_open`);
      }
      await page.click('.tp-frame.sp .sp-step[data-step="confirm"]');
      await quoted();
      await sleep(400);
      out.confirm = await state();
      await snap(g, `C${pass.key}6_step_confirm`);
    }
    if (scale === 1) {
      // 3. Place order, double-clicked: exactly one order
      const before = (await api('GET', `/api/trade/shop/${shops.tailor}`)).orders.length;
      await page.dblclick('.tp-frame.sp .sp-place');
      await waitUntil(page, () => !!document.querySelector('.tp-frame.sp .sp-tab.active[data-tab="orders"]'), undefined, 20000);
      await sleep(600);
      const after = (await api('GET', `/api/trade/shop/${shops.tailor}`)).orders.length;
      out.doubleClick = { before, after, exactlyOne: after === before + 1 };
      out.afterPlace = await state();
      await snap(g, `C${pass.key}7_after_place`);
    } else {
      // 3b. Collect the ready order, double-clicked: one collect
      await tab('orders');
      const purse0 = (await api('GET', `/api/trade/shop/${shops.tailor}`)).purse_d;
      if (await page.$('.tp-frame.sp .sp-collect')) {
        await page.dblclick('.tp-frame.sp .sp-collect');
        await sleep(1500);
        const v = await api('GET', `/api/trade/shop/${shops.tailor}`);
        out.collect = { purse0, purse1: v.purse_d, orders: v.orders.map((o) => [o.short, o.ready]) };
        out.afterCollect = await state();
        await snap(g, `C${pass.key}7_after_collect`);
      } else out.collect = 'no Collect button';
    }
    await closeShop();

    // 4. the Mercer: a showpiece refused by the law, its reason on hover
    out.mercerOpen = await openShop(shops.mercer);
    await sleep(400);
    if (await page.$('.tp-frame.sp .sp-tab[data-tab="wares"]')) await tab('wares');
    out.mercer = await state();
    out.mercerHover = await hover('.tp-frame.sp .sp-row.sp-off[data-tip]');
    await snap(g, `C${pass.key}8_mercer_refused_hover`);
    await closeShop();

    // 5. the smith's better grade; the empty bench; the full bench
    out.smithOpen = await openShop(shops.smith);
    await sleep(300);
    if (await page.$('.tp-frame.sp .sp-tab[data-tab="make"]')) {
      await tab('make');
      await quoted();
      out.smithPicker = await state();
      await snap(g, `C${pass.key}9_smith_piece`);
    }
    await closeShop();
    if (scale === 1) {
      await openShop(shops.empty);
      await sleep(300);
      if (await page.$('.tp-frame.sp .sp-tab[data-tab="make"]')) await tab('make');
      out.empty = await state();
      await snap(g, 'C1a_no_maker');
      await closeShop();
      await openShop(shops.full);
      await sleep(300);
      if (await page.$('.tp-frame.sp .sp-tab[data-tab="make"]')) await tab('make');
      out.full = await state();
      await snap(g, 'C1b_bench_full');
      await closeShop();
    }

    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[c${pass.key}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`pass${pass.key}`] = out;
    write();
    log(`[clothes] pass ${pass.key}: ${JSON.stringify({ doubleClick: out.doubleClick, collect: out.collect, frame: out.tailorWares?.frame, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
