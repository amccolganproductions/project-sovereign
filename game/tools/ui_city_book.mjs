/**
 * ui_city_book.mjs - Living Towns P8, the Towns book's CITY section ("Quarters and guilds") in a real
 * client: a live /api/towns/book payload whose first place is turned into a City through the book's
 * fixture door (window.__townsFixture) with a city line (quarters, guilds, masters - one named, one
 * not - the Cathedral and its bishop, the day the masters sit), at UI scale 1 and 2.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_city_book.mjs --out <dir> --show-ui --backend-port 8012 --vite-port 5176
 */
import fs from 'node:fs';
import path from 'node:path';

const TAB = '.hud-group[data-tab="towns"]';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'city_book.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const live = await api('GET', '/api/towns/book');
  const fx = JSON.parse(JSON.stringify(live));
  const p0 = fx.places[0];
  if (!p0) {
    notes.error = 'the world copy has no place in the seat county';
    write();
    return;
  }
  p0.kind = 'City';
  p0.city = {
    quarters: [
      { key: 'Commercial', name: 'the Market Quarter', guilds: [
        { key: 'bakers', name: 'Bakers', shops: 3, master: { cid: 'x1', name: 'Osric Baker', known: true } },
        { key: 'cloth', name: 'Clothworkers', shops: 5, master: { cid: 'x2', name: '', known: false } },
      ] },
      { key: 'Temple', name: 'the Temple Quarter', guilds: [
        { key: 'scribes', name: 'Scribes', shops: 1, master: { cid: 'x3', name: 'Hild Scribe', known: true } },
      ] },
      { key: 'Industrial', name: 'the Craft Quarter', guilds: [
        { key: 'smiths', name: 'Smiths', shops: 4, master: { cid: 'x4', name: 'Wulfric Smith', known: true } },
        { key: 'woodworkers', name: 'Carpenters and Coopers', shops: 6, master: { cid: 'x5', name: '', known: false } },
        { key: 'tanners', name: 'Tanners', shops: 2, master: null },
      ] },
      { key: 'Residential', name: 'the Old Streets', guilds: [] },
    ],
    cathedral: { name: 'Cathedral of Saint Edmund', bishop: { cid: 'x6', name: 'Bishop Aelfric', known: true } },
    sits: { weekday_s: 'Tuesday', hall: 'Great Merchant Guildhall' },
  };
  notes.fixturePlace = p0.name;
  write();

  for (const scale of [1, 2]) {
    const settings = { ...job.settings, uiScale: scale };
    const [w0, h0] = [job.width, job.height];
    if (scale === 2) [job.width, job.height] = [2560, 1440];
    const g = await openGame(browser, { settings, tag: `c${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(2500);
    await page.click(TAB);
    await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0
      || /hold no seat|No town/.test(document.querySelector('.towns-panel .fw-left')?.textContent ?? ''), undefined, 20000);
    await page.evaluate(([v, id]) => window.__townsFixture?.(v, id), [fx, p0.id]);
    await sleep(700);
    notes[`scale${scale}`] = await page.evaluate(() => {
      const r = document.querySelector('.fw-panel.towns-panel');
      return {
        open: !!r && getComputedStyle(r).display !== 'none',
        zoom: getComputedStyle(document.querySelector('#ui')).zoom,
        underUi: !!r?.closest('#ui'),
        right: r?.querySelector('.fw-right')?.textContent?.trim() ?? null,
        quarters: [...(r?.querySelectorAll('.tw-quarter') ?? [])].map((q) => q.textContent),
      };
    });
    await snap(g, `C${scale}0_city_quarters_guilds`);
    // scroll the right leaf to the section so the whole of it shows
    await page.evaluate(() => {
      const el = document.querySelector('.towns-panel .tw-quarter');
      el?.scrollIntoView({ block: 'center' });
    });
    await sleep(400);
    await snap(g, `C${scale}1_city_scrolled`);
    notes[`errors${scale}`] = ctx.consoleLines.filter((l) => l.startsWith(`[c${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[city-book] scale ${scale}: ${JSON.stringify(notes[`scale${scale}`]).slice(0, 300)}`);
    await g.context.close();
  }
  write();
}
