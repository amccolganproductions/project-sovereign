/**
 * ui_towns_drill.mjs - the Towns book's leaves (Towns missing pieces B10, 2026-11-12) in a real client:
 *   the book opened by its hotkey (O), the seat chosen, each leaf in turn (the town, people, places,
 *   matters, works), a face opening its dossier, a matter opening the Matters window on it (a fixture
 *   matter when the world copy has none), a village's works leaf, and a work ordered from the book
 *   (the two-step chip, the real call), at UI scale 1 and 2.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_towns_drill.mjs --out <dir> --show-ui \
 *     --backend-port 8016 --vite-port 5180
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'towns_drill.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const book = await api('GET', '/api/towns/book');
  const seat = book.places?.[0];
  const village = (book.places ?? []).find((p) => p.kind === 'Village');
  notes.book = { county: book.county, places: (book.places ?? []).map((p) => [p.id, p.name, p.kind]) };
  if (!seat) { log('[drill] no seat county'); write(); return; }
  const t0 = Date.now();
  const drillSeat = await api('GET', `/api/towns/place/${encodeURIComponent(seat.id)}`);
  notes.seatMs = Date.now() - t0;
  notes.seat = drillSeat;
  write();

  const leafState = (page) => page.evaluate(() => {
    const r = document.querySelector('.fw-panel.towns-panel');
    return {
      open: !!r && getComputedStyle(r).display !== 'none',
      underUi: !!r?.closest('#ui'),
      zoom: getComputedStyle(document.querySelector('#ui')).zoom,
      tabs: [...(r?.querySelectorAll('.tw-tabs .fo-copt') ?? [])].map((b) => b.textContent?.trim()),
      on: r?.querySelector('.tw-tabs .fo-copt.on')?.textContent?.trim() ?? null,
      leaf: r?.querySelector('.tw-leaf')?.textContent?.trim().slice(0, 600) ?? null,
      souls: r?.querySelectorAll('.tw-soul').length ?? 0,
      places: r?.querySelectorAll('.tw-place').length ?? 0,
      works: r?.querySelectorAll('.tw-work').length ?? 0,
    };
  });

  for (const scale of [1, 2]) {
    const out = {};
    const settings = { ...job.settings, uiScale: scale };
    const [w0, h0] = [job.width, job.height];
    if (scale === 2) [job.width, job.height] = [2560, 1440];
    const g = await openGame(browser, { settings, tag: `d${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(2500);
    await page.mouse.move(5, 5);
    await page.keyboard.press('o');
    out.opened = await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);
    await page.click(`.towns-panel .tw-row[data-id="${seat.id}"]`);
    await sleep(300);
    for (const leaf of ['town', 'people', 'places', 'matters', 'works']) {
      await page.click(`.towns-panel .tw-tabs [data-leaf="${leaf}"]`);
      if (leaf !== 'town') {
        await waitUntil(page, () => !document.querySelector('.towns-panel .tw-leaf .lw-wait'), undefined, 30000);
      }
      await sleep(500);
      out[leaf] = await leafState(page);
      if (scale === 1 || leaf === 'people' || leaf === 'works') await snap(g, `D${scale}_${leaf}`);
    }

    if (scale === 1) {
      // a face opens its dossier over the book
      await page.click('.towns-panel .tw-tabs [data-leaf="people"]');
      await sleep(300);
      const face = await page.evaluate(() => !!document.querySelector('.towns-panel .tw-soul[data-act="dossier"]'));
      if (face) {
        await page.click('.towns-panel .tw-soul[data-act="dossier"]');
        out.dossier = await waitUntil(page, () => {
          const v = document.querySelector('.char-card-veil');
          return !!v && v.style.display !== 'none' && (v.textContent ?? '').length > 40;
        }, undefined, 20000);
        await sleep(800);
        await snap(g, 'D1_dossier_from_face');
        await page.keyboard.press('Escape');
        await sleep(600);
      }
      // a matter opens the Matters window on it: live when the seat has one, else a fixture card
      let matterId = drillSeat.matters?.[0]?.id ?? '';
      if (!matterId) {
        const docket = await api('GET', '/api/matters').catch(() => null);
        const m = docket?.matters?.[0] ?? null;
        out.docketCount = docket?.matters?.length ?? null;
        if (!m) {
          // the world copy has no matter at all: the look only, on made-up cards (no click)
          const fx = JSON.parse(JSON.stringify(drillSeat));
          fx.matters = [
            { id: 'fx1', line: `The choosing of ${seat.name}'s ${seat.head?.style?.toLowerCase() ?? 'reeve'}`, source_label: "The town's choosing", glyph: 'seal', band: 'week', due_day: 1, due_s: '29 October 1066' },
            { id: 'fx2', line: 'A petition: leave to fell timber in the lord’s wood', source_label: 'A petition', glyph: 'scroll', band: 'month', due_day: 1, due_s: '14 November 1066' },
          ];
          await page.evaluate(([v, id, d]) => window.__townsFixture?.(v, id, { [id]: d }, 'matters'), [book, seat.id, fx]);
          await sleep(500);
          out.matterFixture = 'made-up';
          await snap(g, 'D1_matters_fixture');
        }
        if (m) {
          const fx = JSON.parse(JSON.stringify(drillSeat));
          fx.matters = [{ id: m.id, line: m.line, source_label: m.source_label || 'A matter', glyph: m.glyph || 'scroll',
            band: m.band || '', due_day: 0, due_s: '' }];
          await page.evaluate(([v, id, d]) => window.__townsFixture?.(v, id, { [id]: d }, 'matters'), [book, seat.id, fx]);
          await sleep(500);
          matterId = m.id;
          out.matterFixture = true;
          await snap(g, 'D1_matters_fixture');
        }
      }
      if (matterId) {
        await page.click(`.towns-panel .tw-matter[data-id="${matterId}"]`);
        out.matterOpened = await waitUntil(page, () => {
          const r = document.querySelector('.fw-panel.matters-panel');
          return !!r && getComputedStyle(r).display !== 'none';
        }, undefined, 20000);
        await sleep(1200);
        await snap(g, 'D1_matter_window');
        await page.keyboard.press('Escape');
        await sleep(500);
      }
      // reopen the live book for the village and the order
      await page.keyboard.press('Escape');
      await sleep(300);
      await page.mouse.move(5, 5);
      await page.keyboard.press('o');
      await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);
      if (village) {
        await page.click(`.towns-panel .tw-row[data-id="${village.id}"]`);
        await page.click('.towns-panel .tw-tabs [data-leaf="works"]');
        await waitUntil(page, () => !document.querySelector('.towns-panel .tw-leaf .lw-wait'), undefined, 30000);
        await sleep(500);
        out.villageWorks = await leafState(page);
        await snap(g, 'D1_village_works');
        await page.click('.towns-panel .tw-tabs [data-leaf="places"]');
        await waitUntil(page, () => !document.querySelector('.towns-panel .tw-leaf .lw-wait'), undefined, 30000);
        await sleep(400);
        await snap(g, 'D1_village_places');
      }
      // order a work from the seat's works leaf: arm, then pay
      await page.click(`.towns-panel .tw-row[data-id="${seat.id}"]`);
      await page.click('.towns-panel .tw-tabs [data-leaf="works"]');
      await waitUntil(page, () => !document.querySelector('.towns-panel .tw-leaf .lw-wait'), undefined, 30000);
      await sleep(400);
      const go = await page.evaluate(() => {
        const b = document.querySelector('.towns-panel .tw-wgo:not([disabled])');
        return b ? b.getAttribute('data-key') : null;
      });
      out.orderable = go;
      if (go) {
        await page.click(`.towns-panel .tw-wgo[data-key="${go}"]`);
        await sleep(300);
        out.armedText = await page.evaluate((k) => document.querySelector(`.towns-panel .tw-wgo[data-key="${k}"]`)?.textContent, go);
        await snap(g, 'D1_order_armed');
        await page.click(`.towns-panel .tw-wgo[data-key="${go}"]`);
        await waitUntil(page, () => !!document.querySelector('.towns-panel .tw-leaf .lw-note'), undefined, 30000);
        // the page reads the place again after the order (a city's read is a second or two)
        out.inHandShown = await waitUntil(page,
          () => /Building: the/.test(document.querySelector('.towns-panel .tw-leaf')?.textContent ?? ''), undefined, 30000);
        await sleep(500);
        out.afterOrder = await leafState(page);
        await snap(g, 'D1_after_order');
        out.serverAfter = (await api('GET', `/api/towns/place/${encodeURIComponent(seat.id)}`)).works;
        if (village) {
          // the village's page now: the county's builders are at the town's work
          await page.click(`.towns-panel .tw-row[data-id="${village.id}"]`);
          await waitUntil(page, () => /builders/.test(document.querySelector('.towns-panel .tw-leaf')?.textContent ?? ''), undefined, 30000);
          await sleep(400);
          out.villageElsewhere = await leafState(page);
          await snap(g, 'D1_village_builders_elsewhere');
        }
      }
    }
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[d${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`scale${scale}`] = out;
    write();
    log(`[drill] scale ${scale}: opened=${out.opened} errors=${out.errors.length}`);
    await g.context.close();
  }
  write();
}
