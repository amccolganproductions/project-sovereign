/**
 * ui_town_fair.mjs - Living Towns (night run 11-12), the town's FAIR and FEAST in a real client:
 *   the lord in his county's chartered town on the second day of its fair at 12:30 (state `fair`),
 *   or on a feast of its faith in the procession's hour (state `feast`). The settlement page is
 *   opened, the square viewed from above (the Market lot), and what /life says (activities, the
 *   day) is written beside the stills at UI scale 1 (1920x1080).
 * Driven by look_bench (staging fair / feast, look_bench_states._stage_townday):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state fair \
 *     --script game/tools/ui_town_fair.mjs --out <dir> --show-ui --backend-port 8014 --vite-port 5178
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, `town_${info.which}.json`), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const settings = { ...job.settings, uiScale: 1 };
  const [w0, h0] = [job.width, job.height];
  [job.width, job.height] = [1920, 1080];
  const g = await openGame(browser, { settings, tag: 's1' });
  [job.width, job.height] = [w0, h0];
  const page = g.page;
  await page.waitForTimeout(1500);
  await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), info.town);
  notes.street = await waitUntil(page, () => {
    const sc = window.__sovereign?.scene?.();
    return !!sc && sc.meshes.some((m) => /^wisp:life:.*:core$/.test(m.name));
  }, undefined, 60000);
  await page.waitForTimeout(3000);

  const life = await api('GET', `/api/world/settlement/${info.town}/life`);
  const people = life.people ?? [];
  const byActivity = {};
  for (const p of people) byActivity[p.activity] = (byActivity[p.activity] ?? 0) + 1;
  notes.townDay = life.town_day;
  notes.drawn = people.length;
  notes.byActivity = byActivity;
  write();

  // the square: the Market lot's middle from the layout, seen from above and then closer
  let sq = null;
  try {
    const lay = await api('GET', `/api/world/settlement/${info.town}`);
    const blds = ((lay.layout || {}).buildings) || lay.buildings || [];
    const m = blds.find((b) => (b.name || b.kind) === 'Market');
    if (m) sq = [m.x, m.z];
  } catch { /* the view falls back to the lord */ }
  if (!sq && people.length) sq = [people[0].x, people[0].z];
  notes.square = sq;
  if (sq) {
    await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 70), sq);
    await sleep(1800);
    await snap(g, `${info.which}_square_high`);
    await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 28), sq);
    await sleep(1500);
    await snap(g, `${info.which}_square_close`);
  }
  // a stranger / performer / keeper / procession walker, looked at: hover it and shoot
  const pick = people.find((p) => /fair|Playing|Juggling|Keeping the contests|procession|ale on the green/i.test(p.activity || ''));
  if (pick) {
    notes.picked = { id: pick.id, activity: pick.activity };
    const w = await page.evaluate((id) => window.__sovereign.follow.worldOf(id), pick.id);
    if (w) {
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 20), [w.x, w.z]);
      await sleep(1200);
      const s = await page.evaluate((id) => window.__sovereign.follow.screenOf(id), pick.id);
      if (s) {
        await page.mouse.move(Math.round(s.x), Math.round(s.y + 6));
        await sleep(700);
      }
      await snap(g, `${info.which}_picked`);
    }
  }
  notes.errors = ctx.consoleLines.filter((l) => l.startsWith('[s1]') && /\[pageerror\]|\[error\]/.test(l)
    && !/Outdated Optimize/.test(l)).slice(-20);
  write();
  log(`[town_fair] ${info.which}: ${JSON.stringify({ drawn: notes.drawn, byActivity, errors: notes.errors })}`);
  await g.context.close();
}
