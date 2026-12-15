/**
 * ui_village_green.mjs - Living Towns P8 (night run 11-12), a VILLAGE'S GREEN in a real client:
 *   the lord in his county's village on an ordinary evening at 18:40 (state `village`), or at the ale
 *   of a feast of its faith at 15:20 (state `village-feast`). The settlement page is opened, the green
 *   (reported by /life: `green` {x, z, r}) is viewed from above and then closer, and what /life says
 *   (activities, the green) is written beside the stills at UI scale 1 (1920x1080).
 * Driven by look_bench (staging village / village-feast, look_bench_states._stage_village):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state village \
 *     --script game/tools/ui_village_green.mjs --out <dir> --show-ui --backend-port 8016 --vite-port 5180
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, `village_${info.which}.json`), JSON.stringify(notes, null, 2));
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
  notes.green = life.green;
  notes.drawn = people.length;
  notes.byActivity = byActivity;
  write();

  // the green: from /life, seen from above and then closer
  let gp = life.green ? [life.green.x, life.green.z] : null;
  if (!gp && people.length) gp = [people[0].x, people[0].z];
  notes.viewed = gp;
  if (gp) {
    await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 70), gp);
    await sleep(1800);
    await snap(g, `${info.which}_green_high`);
    await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 26), gp);
    await sleep(1500);
    await snap(g, `${info.which}_green_close`);
  }
  // one soul on the green, looked at: hover it and shoot
  const pick = people.find((p) => /ale on the green|evening air|Playing on the green|After the office/i.test(p.activity || ''));
  if (pick) {
    notes.picked = { id: pick.id, activity: pick.activity };
    const w = await page.evaluate((id) => window.__sovereign.follow.worldOf(id), pick.id);
    if (w) {
      await page.evaluate(([x, z]) => window.__sovereign.view(x, z, 18), [w.x, w.z]);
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
  log(`[village_green] ${info.which}: ${JSON.stringify({ drawn: notes.drawn, byActivity, errors: notes.errors })}`);
  await g.context.close();
}
