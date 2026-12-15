/**
 * ui_towns_fortune.mjs - the Towns book's FORTUNE line (user 11-15) in a real client, at UI scale 1
 * and 2 (a true 2x needs a 2560-wide window). The world copy may not have reached its first month
 * since boot, so the live payload's places are given a fortune each through the fixture door
 * (window.__townsFixture): a thriving, a holding and a failing town, on the live places otherwise
 * as they are. The live payload's own fortunes (if any) are noted in towns_fortune.json.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_towns_fortune.mjs --out <dir> --show-ui \
 *     --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

const FORTUNES = [
  { state: 'THRIVING', reasons: ['fed', 'quiet', 'purse', 'comforts', 'trade_road', 'market'], day: 0 },
  { state: 'HOLDING', reasons: ['lean', 'grumbling', 'purse', 'no_comforts', 'river'], day: 0 },
  { state: 'FAILING', reasons: ['fed', 'thieving', 'poor', 'bandits', 'refused_liberty'], day: 0 },
];

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'towns_fortune.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const live = await api('GET', '/api/towns/book');
  notes.liveFortunes = (live.places ?? []).map((p) => ({ id: p.id, name: p.name, fortune: p.fortune ?? null }));
  write();
  const fx = JSON.parse(JSON.stringify(live));
  fx.places.forEach((p, i) => { p.fortune = FORTUNES[i % FORTUNES.length]; });

  for (const scale of [1, 2]) {
    const settings = { ...job.settings, uiScale: scale };
    const [w0, h0] = [job.width, job.height];
    if (scale === 2) [job.width, job.height] = [2560, 1440];
    const g = await openGame(browser, { settings, tag: `f${scale}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(2500);
    const out = { shots: [] };
    for (let i = 0; i < Math.min(3, fx.places.length); i++) {
      const p = fx.places[i];
      await page.evaluate(([v, id]) => window.__townsFixture?.(v, id, {}, 'town'), [fx, p.id]);
      await sleep(700);
      const seen = await page.evaluate(() => {
        const r = document.querySelector('.fw-panel.towns-panel');
        const sec = [...(r?.querySelectorAll('.cw-sec') ?? [])].find((s) => s.querySelector('.tw-fort'));
        return {
          underUi: !!r?.closest('#ui'),
          zoom: getComputedStyle(document.querySelector('#ui')).zoom,
          line: sec?.textContent?.trim() ?? null,
          rows: [...(r?.querySelectorAll('.tw-row .lw-role') ?? [])].map((e) => e.textContent?.trim()),
        };
      });
      out.shots.push({ place: p.name, fortune: p.fortune, seen });
      await snap(g, `F${scale}${i}_${p.fortune.state.toLowerCase()}`);
    }
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[f${scale}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`scale${scale}`] = out;
    write();
    log(`[fortune] scale ${scale}: ${JSON.stringify(out.shots.map((s) => s.seen.line))}`);
    await g.context.close();
  }
  write();
}
