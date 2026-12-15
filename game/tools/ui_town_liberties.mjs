/**
 * ui_town_liberties.mjs - Living Towns, the Towns book's LIBERTIES section (11-12):
 *   the live payload (the world copy is undealt: every liberty held by old custom, the fair for a
 *   town), then a fixture on the same payload showing a dealt place: a liberty granted for a
 *   price, a farm, one refused, one asked of the lord. At UI scale 1 and 2.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_town_liberties.mjs --out <dir> --show-ui \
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
      fs.writeFileSync(path.join(job.outDir, 'town_liberties.json'), JSON.stringify(notes, null, 2));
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
    await page.click(TAB);
    out.opened = await waitUntil(page, () => document.querySelectorAll('.towns-panel .tw-row').length > 0, undefined, 20000);
    await sleep(500);
    out.liveLines = await page.evaluate(() => [...document.querySelectorAll('.towns-panel .tw-lib')]
      .map((e) => e.textContent?.trim()));
    out.zoom = await page.evaluate(() => getComputedStyle(document.querySelector('#ui')).zoom);
    out.underUi = await page.evaluate(() => !!document.querySelector('.towns-panel')?.closest('#ui'));
    await snap(g, `L${scale}0_live`);

    // a dealt place: granted for a price, a farm, one refused, one asked
    const fx = JSON.parse(JSON.stringify(live));
    const p0 = fx.places[0];
    if (p0) {
      p0.liberties = [
        { key: 'market', label: 'Market charter', held: true, note: 'by old custom' },
        { key: 'fair', label: 'Fair charter', held: true, note: 'granted 2 March 1066, for £8; held 14-16 July' },
        { key: 'election', label: 'Free election of its reeve', held: false, note: 'refused 9 May 1065' },
        { key: 'farm', label: 'Farm of the render', held: false, note: 'asked of you, awaiting your word' },
      ];
    }
    const p1 = fx.places[1];
    if (p1) {
      p1.liberties = [
        { key: 'market', label: 'Market charter', held: true, note: 'granted 11 June 1066, for £5' },
        { key: 'fair', label: 'Fair charter', held: false, note: '' },
        { key: 'election', label: 'Free election of its reeve', held: true, note: 'by old custom' },
        { key: 'farm', label: 'Farm of the render', held: true, note: 'granted 1 September 1066: £54 a year' },
      ];
    }
    await page.evaluate(([v, id]) => window.__townsFixture?.(v, id), [fx, p0?.id]);
    await sleep(600);
    out.fixtureLines = await page.evaluate(() => [...document.querySelectorAll('.towns-panel .tw-lib')]
      .map((e) => e.textContent?.trim()));
    await snap(g, `L${scale}1_fixture_a`);
    if (p1) {
      await page.click(`.towns-panel .tw-row[data-id="${p1.id}"]`);
      await sleep(400);
      out.fixtureLinesB = await page.evaluate(() => [...document.querySelectorAll('.towns-panel .tw-lib')]
        .map((e) => e.textContent?.trim()));
      await snap(g, `L${scale}2_fixture_b`);
    }
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[t${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`scale${scale}`] = out;
    write();
    log(`[liberties] scale ${scale}: ${JSON.stringify(out)}`);
    await g.context.close();
  }
  write();
}
