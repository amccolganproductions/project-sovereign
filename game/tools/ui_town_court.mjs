/**
 * ui_town_court.mjs - THE LORD HOLDS COURT IN TOWN in a real client (Living Towns 7c, 11-12): the lord in the
 *   Hall of a town of his county at the reeve's office hours (13:30), the reeve, two parties and a bystander
 *   stood there, two matters of the town waiting on the docket.
 *     T*0  the Hall with the offer on the margin ("You may hold your court in the Hall at ... Hold court here");
 *     T*1  "Hold court here" clicked: the court sits (the moot's strip, the reeve in the chair, the first
 *          matter called) in the Hall with its dais.
 * Shot at UI scale 1 (1920x1080) and a true 2x (scale 2 at 2560x1440).
 * Driven by look_bench (staging towncourt, look_bench_states._stage_towncourt):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state towncourt \
 *     --script game/tools/ui_town_court.mjs --out <dir> --show-ui --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = { info };
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'town_court.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  write();
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const out = { pass };
    notes[`pass${pass.key}`] = out;
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `t${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    const K = pass.key;
    const step = async (name, fn) => {
      try {
        out[name] = await fn();
      } catch (e) {
        out[name] = { error: String(e).slice(0, 400) };
      }
      write();
    };
    await page.waitForTimeout(2500);
    await step('enter', async () => {
      await api('GET', `/api/dev/teleport/${info.hall_room}`);
      for (const cid of [info.reeve, ...Object.values(info.cast)]) {
        await api('GET', `/api/dev/place/${cid}/${info.hall_room}`);
      }
      await page.evaluate(([id, rid]) => window.__sovereign.goto('interior', { id, enteredRoomId: rid }),
        [info.hall_struct, info.hall_room]);
      const ok = await waitUntil(page, () => (window.__sovereign.wheelTargets()?.npcs ?? []).length > 0
        || (window.__sovereign.wheelTargets()?.stations ?? []).length > 0, undefined, 60000);
      await sleep(3000);
      return { ok };
    });
    await step('offer', async () => {
      const up = await waitUntil(page, () => !!document.querySelector('.event-prompt[data-prompt-key="town-court-join"]'),
        undefined, 30000);
      const text = await page.evaluate(() => document.querySelector('.event-prompt[data-prompt-key="town-court-join"] .prompt-text')?.textContent ?? null);
      const buttons = await page.evaluate(() => [...document.querySelectorAll('.event-prompt[data-prompt-key="town-court-join"] .prompt-act')].map((b) => b.textContent));
      await snap(g, `T${K}0_offer_in_the_hall`);
      return { up, text, buttons };
    });
    await step('hold', async () => {
      const clicked = await page.evaluate(() => {
        const b = [...document.querySelectorAll('.event-prompt[data-prompt-key="town-court-join"] .prompt-act')]
          .find((x) => /Hold court here/.test(x.textContent ?? ''));
        b?.click();
        return !!b;
      });
      const open = await waitUntil(page, () => !!document.querySelector('.dialogue-panel, .dlg-panel, .parley-window, [class*="dialogue"]'),
        undefined, 90000);
      await sleep(4000);
      const state = await api('GET', '/api/moot/state');
      await snap(g, `T${K}1_court_sits`);
      return { clicked, open, state };
    });
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[t${pass.key}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[towncourt] pass ${pass.key}: ${JSON.stringify({ offer: out.offer?.text, hold: out.hold?.state?.live, errors: out.errors })}`);
    // let the court rise before the next pass (the server is shared)
    try { await api('POST', '/api/moot/adjourn', {}); } catch { /* none */ }
    await g.context.close();
  }
  write();
}
