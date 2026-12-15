/**
 * ui_public_justice.mjs - Living Towns P6, public justice seen in the town (11-12):
 *   the lord in his county town at 12:10 on its market day; a townsman he doomed to the stocks
 *   this morning stands on the green by the market cross (the tick's own noon), the town's
 *   watchers round him; the view framed on him, at UI scale 1 (1920x1080) and a true 2x (scale 2
 *   at 2560x1440); then the calendar (key H): the month with today's stocks and tomorrow's
 *   hanging marked, and the two days' order.
 * Driven by look_bench (staging justice, look_bench_states._stage_justice):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state justice \
 *     --script game/tools/ui_public_justice.mjs --out <dir> --show-ui \
 *     --backend-port 8014 --vite-port 5178
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'public_justice.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const out = { pass };
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `s${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    await page.waitForTimeout(1500);
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
    out.street = await waitUntil(page, (cid) => {
      const sc = window.__sovereign?.scene?.();
      return !!sc && sc.meshes.some((m) => m.name === `wisp:life:${cid}:core`);
    }, info.thief, 60000);
    await page.waitForTimeout(3500);
    const life = await api('GET', `/api/world/settlement/${info.town}/life`);
    const ppl = life.people ?? [];
    out.held = ppl.filter((p) => p.held).map((p) => ({ id: p.id, activity: p.activity, x: p.x, z: p.z, face: p.face }));
    out.watching = ppl.filter((p) => /^Watching/.test(p.activity ?? '')).length;
    out.drawn = ppl.length;
    // frame the green: the condemned in the middle of the view
    const w = await page.evaluate((id) => window.__sovereign.follow.worldOf(id), info.thief);
    out.thiefWorld = w;
    if (w) {
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 24), [w.x, w.z]);
      await sleep(2500);
    }
    await snap(g, `J${pass.key}0_stocks_on_the_green`);
    if (w) {
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 12), [w.x, w.z]);
      await sleep(2000);
      await snap(g, `J${pass.key}1_stocks_close`);
    }
    // the calendar: the month, then today's and tomorrow's order
    await page.keyboard.press('h');
    await page.waitForTimeout(1800);
    await snap(g, `J${pass.key}2_calendar_month`);
    const clickDay = (offset) => page.evaluate((k) => {
      const cells = [...document.querySelectorAll('.cal-cell')];
      const i = cells.findIndex((c) => c.classList.contains('today'));
      (cells[i + k] ?? null)?.click();
      return i;
    }, offset);
    out.todayIndex = await clickDay(0);
    await page.waitForTimeout(800);
    out.todayList = await page.evaluate(() => document.querySelector('.cal-day, .cal-list, .cal-side')?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 900) ?? null);
    await snap(g, `J${pass.key}3_calendar_today`);
    await clickDay(1);
    await page.waitForTimeout(800);
    out.tomorrowList = await page.evaluate(() => document.querySelector('.cal-day, .cal-list, .cal-side')?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 900) ?? null);
    await snap(g, `J${pass.key}4_calendar_tomorrow`);
    await page.evaluate(() => {
      const b = [...document.querySelectorAll('.cal-switch button')].find((x) => /order/i.test(x.textContent ?? ''));
      b?.click();
    });
    await page.waitForTimeout(1200);
    await snap(g, `J${pass.key}5_calendar_tomorrow_order`);
    out.calendar = await api('GET', '/api/calendar').then((c) => (c.days ?? []).slice(0, 3).map((d) => ({
      iso: d.iso, justice: (d.entries ?? []).filter((e) => e.kind === 'justice') }))).catch((e) => String(e));
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[s${pass.key}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    notes[`pass${pass.key}`] = out;
    write();
    log(`[justice] pass ${pass.key}: ${JSON.stringify({ held: out.held, watching: out.watching, drawn: out.drawn, cal: out.calendar, errors: out.errors })}`);
    await g.context.close();
  }
  write();
}
