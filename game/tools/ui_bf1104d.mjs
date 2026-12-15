/**
 * ui_bf1104d.mjs - the 11-04 late batch's letters UI: a letter that brings a matter (the mark on
 * its row and its head, the matter block in the parchment's ink, "See it in Before You") and the
 * thread's Reply button. Driven by look_bench:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_bf1104d.mjs \
 *     --out game/test/out/ui-bf1104d --size 1600x1000 --show-ui --engine webgl2 --backend-port 8017 --vite-port 5181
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
  // a fixture thread: the steward writes in, with a matter that waits on the lord
  const T = book.today ?? 389000;
  const cid = 'c_bench_steward';
  const thread = {
    cid, name: 'Isabel Marsh', title_name: 'Steward of Wraithmoor', portrait: null, unread: 0,
    letters: [{
      id: 'ltr_bench_1', dir: 'in', day: T - 1, unread: false, on_desk: true, signed: true,
      greeting: 'My lord Count,',
      body: 'The mill race at Harrowmere is silting, and the grinding is half what it was. I would set the reeve’s men to it for a fortnight.\n\nI await your word.',
      closing: 'Your servant,', signature: 'Isabel Marsh',
      matters: [{
        id: 'petition:bench1', line: 'Isabel Marsh asks leave to repair the mill race at Harrowmere',
        lede: 'She asks for two pounds and a fortnight of the reeve’s men.',
        kind: 'petition', source: 'statecraft', verbs: [
          { id: 'grant', label: 'Grant it', enabled: true, choices: [] },
          { id: 'refuse', label: 'Refuse', enabled: true, choices: [] },
        ], letter_to: { cid, name: 'Isabel Marsh' }, on_road: null,
      }],
    }],
  };
  const payload = { ...book, threads: [thread, ...(book.threads ?? [])] };
  await g.page.evaluate((p) => window.__lettersFixture?.(p, { cid: 'c_bench_steward', focus: 'ltr_bench_1' }), payload);
  await g.page.waitForTimeout(1500);
  const seen = await g.page.evaluate(() => ({
    reply: document.querySelector('.letter-panel .lw-reply')?.textContent?.trim() ?? null,
    rowMarks: document.querySelectorAll('.letter-panel .lw-mattertag').length,
    headMark: document.querySelector('.letter-panel .lw-mattermark')?.textContent?.trim() ?? null,
    seeIt: document.querySelector('.letter-panel .lw-ans-open')?.textContent?.trim() ?? null,
    lineColour: (() => { const el = document.querySelector('.letter-panel .lw-ltr-matters .lw-ans-line'); return el ? getComputedStyle(el).color : null; })(),
  }));
  notes.push(`letter: ${JSON.stringify(seen)}`);
  await snap(g, '01_letter_with_matter');
  await g.page.evaluate(() => {
    const el = document.querySelector('.letter-panel .lw-ltr-matters');
    el?.scrollIntoView({ block: 'center' });
  });
  await g.page.waitForTimeout(500);
  await snap(g, '02_letter_matter_block');
  try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.map((n) => `- ${n}`).join('\n') + '\n'); } catch { /* none */ }
}
