/**
 * ui_hair.mjs - THE WARDROBE'S HAIR ROW with a long head of hair (wardrobe variety, 12-10): up to a
 *   dozen ways at a long length. The real client and backend; the /api/wardrobe answer is widened
 *   in flight (page.route) to the twelve options a long-haired Norse woman is offered, with the
 *   covered note on, so the layout is judged whatever the staged lord's own hair. Shot at UI scale 1
 *   (1920x1080) and a true 2x (scale 2 at 2560x1440):
 *     H*0  the Hair place (two-column list, the covered note above it);  H*1 the wardrobe's places
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --script game/tools/ui_hair.mjs \
 *     --out <dir> --show-ui --backend-port 8019 --vite-port 5183
 */
import fs from 'node:fs';
import path from 'node:path';

const WIDE = [
  ['long_loose', 'Worn long and loose'], ['braids_coiled', 'Braided and coiled over the ears'],
  ['plait', 'One plait down the back'], ['plaits', 'Two plaits'], ['crown_braid', 'A braid about the crown'],
  ['chignon', 'A knot at the nape'], ['face_plaits', 'Plaits looped beside the face'],
  ['half_up', 'Drawn back, the rest falling loose'], ['norse_knot', 'A knotted tail at the back'],
  ['queue', 'Tied back at the nape'], ['collar_loose', 'Hanging straight to the collar'],
];

export async function run(ctx) {
  const { browser, openGame, snap, job, log, sleep, waitUntil } = ctx;
  const notes = {};
  const write = () => {
    try { fs.writeFileSync(path.join(job.outDir, 'hair.json'), JSON.stringify(notes, null, 2)); } catch { /* none */ }
  };
  const passes = [
    { key: '1', scale: 1, size: [1920, 1080] },
    { key: '2', scale: 2, size: [2560, 1440] },
  ];
  for (const pass of passes) {
    const out = {};
    notes[`pass${pass.key}`] = out;
    const settings = { ...job.settings, uiScale: pass.scale };
    const [w0, h0] = [job.width, job.height];
    [job.width, job.height] = pass.size;
    const g = await openGame(browser, { settings, tag: `h${pass.key}` });
    [job.width, job.height] = [w0, h0];
    const page = g.page;
    const K = pass.key;
    try {
      await page.route(/\/api\/wardrobe(\?.*)?$/, async (route) => {
        if (route.request().method() !== 'GET') return route.continue();
        const res = await route.fetch();
        let body;
        try { body = await res.json(); } catch { return route.fulfill({ response: res }); }
        if (body && typeof body === 'object') {
          body.hair = {
            length: 'long', length_words: 'long, past the shoulders', chosen: 'half_up', locked: null,
            options: WIDE.map(([id, label]) => ({ id, label })), covered: true,
          };
        }
        return route.fulfill({ response: res, json: body });
      });
      await page.evaluate(async () => {
        try { if (window.__sovereign.menu.screen()) window.__sovereign.menu.resume(); } catch { /* none */ }
        const { wardrobePanel } = await import('/src/ui/WardrobePanel.ts');
        const { BackendAPI } = await import('/src/net/BackendAPI.ts');
        wardrobePanel().open(new BackendAPI(), { mode: 'chamber' });
      });
      await waitUntil(page, () => !!document.querySelector('.wardrobe-panel .wd-place'), undefined, 30000);
      await sleep(500);
      await snap(g, `H${K}1_wardrobe_places`);
      out.atHair = await page.evaluate(() => {
        const b = [...document.querySelectorAll('.wardrobe-panel .wd-place')].find((x) => /Hair/.test(x.textContent ?? ''));
        if (b) b.click();
        return !!b;
      });
      await sleep(600);
      out.layout = await page.evaluate(() => {
        const own = document.querySelector('.wardrobe-panel .wd-owned');
        const list = own?.querySelector('.wd-hair-list');
        const opts = [...(list?.querySelectorAll('.wd-hair-opt') ?? [])].map((b) => {
          const r = b.getBoundingClientRect();
          return { t: b.textContent.trim(), x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
        });
        const o = own?.getBoundingClientRect();
        return {
          owned: o ? { y: Math.round(o.y), h: Math.round(o.height), scrollH: own.scrollHeight } : null,
          n: opts.length, opts,
          noteAbove: (() => {
            const kids = [...(own?.children ?? [])];
            const iNote = kids.findIndex((k) => /may hide/.test(k.textContent ?? ''));
            return iNote >= 0 && iNote < kids.indexOf(list);
          })(),
        };
      });
      await snap(g, `H${K}0_hair_row`);
    } catch (e) {
      out.error = String(e).slice(0, 400);
    }
    out.errors = ctx.consoleLines.filter((l) => l.startsWith(`[h${K}]`) && /\[pageerror\]|\[error\]/.test(l)
      && !/Outdated Optimize/.test(l)).slice(-20);
    write();
    log(`[hair] pass ${K}: ${JSON.stringify({ n: out.layout?.n, noteAbove: out.layout?.noteAbove, error: out.error })}`);
    await g.context.close();
  }
  write();
}
