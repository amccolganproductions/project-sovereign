/**
 * ui_bf1104c.mjs - the 11-04 evening batch's UI: the Council's docket button (it was cut off at
 * the left, report 20261104-172229) and a letter opened over the Council (it opened UNDER it,
 * reports 172324/172441). Driven by look_bench:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_bf1104c.mjs \
 *     --out game/test/out/ui-bf1104c --size 1600x1000 --show-ui --engine webgl2 --backend-port 8017 --vite-port 5181
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job } = ctx;
  const notes = [];
  const g = await openGame(browser, { tag: 'ui' });
  await g.page.waitForTimeout(1500);
  let book = null;
  try { book = await api('GET', '/api/council/book'); } catch (e) { notes.push(`council book unread: ${e}`); }
  if (book) {
    await g.page.evaluate((b) => window.__councilFixture?.(b, {}), book);
    await g.page.waitForTimeout(900);
    const btn = await g.page.evaluate(() => {
      const b = document.querySelector('.council-panel .cw-docket');
      if (!b) return null;
      const r = b.getBoundingClientRect();
      const col = b.parentElement?.getBoundingClientRect();
      return { text: b.textContent, left: r.left, right: r.right, colLeft: col?.left, colRight: col?.right };
    });
    notes.push(`docket button: ${JSON.stringify(btn)}`);
    await snap(g, '01_council_docket_1600');
    await g.page.setViewportSize({ width: 1280, height: 720 });
    await g.page.waitForTimeout(700);
    await snap(g, '02_council_docket_1280');
    await g.page.setViewportSize({ width: 1600, height: 1000 });
    // a letter over the Council: Letters must be the top book
    let letters = null;
    try { letters = await api('GET', '/api/letters/book'); } catch (e) { notes.push(`letters book unread: ${e}`); }
    if (letters) await g.page.evaluate((p) => window.__lettersFixture?.(p, { compose: true }), letters);
    await g.page.waitForTimeout(1200);
    const top = await g.page.evaluate(() => [[800, 300], [800, 600]].map(([x, y]) => {
      const el = document.elementFromPoint(x, y);
      return el?.closest('.letter-panel') ? 'letters' : el?.closest('.council-panel') ? 'council'
        : String(el?.className || el?.tagName || '?');
    }));
    notes.push(`top book at centre: ${JSON.stringify(top)}`);
    await snap(g, '03_letter_over_council');
  }
  try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.map((n) => `- ${n}`).join('\n') + '\n'); } catch { /* none */ }
}
