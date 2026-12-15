/**
 * ui_bf1107.mjs - the 11-07 batch's letters UI (U6): the felt line under a sent letter (wraps,
 * clear of the signature and the wax seal; the debug numbers say a capped move in words) and
 * the one-way ETA words on the road. Driven by look_bench:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_bf1107.mjs \
 *     --out game/test/out/ui-bf1107 --size 1600x1000 --show-ui --engine webgl2 --backend-port 8017 --vite-port 5181
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job } = ctx;
  const notes = [];
  const g = await openGame(browser, { tag: 'ui' });
  await g.page.waitForTimeout(1500);
  let book = null;
  try { book = await api('GET', '/api/letters/book'); } catch (e) { notes.push(`letters book unread: ${e}`); }
  if (!book) {
    try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.join('\n')); } catch { /* none */ }
    return;
  }
  const T = book.today ?? 389000;
  const cid = 'c_bench_isabella';
  const thread = {
    cid, name: 'Isabella of Wraithmoor', title_name: '', portrait: null, unread: 0,
    letters: [{
      id: 'ltr_bench_out', dir: 'out', day: T - 1, unread: false, signed: true,
      greeting: 'Isabella,',
      body: 'I miss you. The castle and my bed is just not the same without you in them. When do you think you will be able to visit next? Please find an excuse, if possible, and if you feel the same way.',
      closing: 'Take care,', signature: 'Count Cuthbert of Wraithmoor',
      felt_line: 'Isabella of Wraithmoor trusts you a little less, though the warmth in her answer has not cooled.',
      felt_tone: 'bad',
      felt: { reader: cid, moves: [{ stat: 'attraction', asked: 1, moved: 0 }, { stat: 'trust', asked: -1, moved: -1 }] },
    }],
  };
  const road = [{ kind: 'letter', to_name: 'Sadb of Wraithmoor', days_left: 5 }, ...(book.on_the_road ?? [])];
  const payload = { ...book, threads: [thread, ...(book.threads ?? [])], on_the_road: road };
  const show = async () => {
    await g.page.evaluate((p) => window.__lettersFixture?.(p, { cid: 'c_bench_isabella', focus: 'ltr_bench_out' }), payload);
    await g.page.waitForTimeout(1500);
    await g.page.evaluate(() => document.querySelector('.letter-panel .lw-felt')?.scrollIntoView({ block: 'center' }));
    await g.page.waitForTimeout(500);
  };
  const measure = () => g.page.evaluate(() => {
    const f = document.querySelector('.letter-panel .lw-felt');
    const sheet = f?.closest('.lw-sheet');
    const seal = sheet?.querySelector('.lw-lseal');
    const sign = sheet?.querySelector('.lw-sign');
    const r = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return { l: Math.round(b.left), t: Math.round(b.top), r: Math.round(b.right), b: Math.round(b.bottom) }; };
    return { felt: r(f), sheet: r(sheet), seal: r(seal), sign: r(sign), text: f?.textContent ?? null,
      eta: document.querySelector('.letter-panel .lw-eta')?.textContent ?? null };
  });
  await show();
  notes.push(`plain: ${JSON.stringify(await measure())}`);
  await snap(g, '01_felt_line');
  // the debug numbers (Show rolls): the settings are read at boot, so set and reload
  await g.page.evaluate(() => {
    try {
      const k = 'sovereign:settings';
      const s = JSON.parse(localStorage.getItem(k) || '{}');
      s.showRolls = true;
      localStorage.setItem(k, JSON.stringify(s));
    } catch { /* none */ }
  });
  await g.page.reload();
  await g.page.waitForFunction(() => typeof window.__lettersFixture === 'function', null, { timeout: 120000 }).catch(() => {});
  await g.page.waitForTimeout(3000);
  await show();
  notes.push(`debug: ${JSON.stringify(await measure())}`);
  await snap(g, '02_felt_line_debug');
  await g.page.setViewportSize({ width: 1280, height: 720 });
  await g.page.waitForTimeout(600);
  await g.page.evaluate(() => document.querySelector('.letter-panel .lw-felt')?.scrollIntoView({ block: 'center' }));
  await g.page.waitForTimeout(400);
  notes.push(`1280: ${JSON.stringify(await measure())}`);
  await snap(g, '03_felt_line_1280');
  try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.map((n) => `- ${n}`).join('\n') + '\n'); } catch { /* none */ }
}
