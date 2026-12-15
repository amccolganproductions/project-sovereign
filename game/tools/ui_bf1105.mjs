/**
 * ui_bf1105.mjs - the 11-05 batch's UI: the Matters window opened from a letter (the
 * 'Answering in your letter to ...' banner, only that reader's matters). Driven by look_bench:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_bf1105.mjs \
 *     --out game/test/out/ui-bf1105 --size 1600x1000 --show-ui --engine webgl2 --backend-port 8017 --vite-port 5181
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, job } = ctx;
  const notes = [];
  const g = await openGame(browser, { tag: 'ui' });
  await g.page.waitForTimeout(1500);
  const T = 389000;
  const V = (id, label, enabled = true) => ({ id, label, enabled, why_not: '', choices: [] });
  const fixture = {
    ok: true,
    today: T,
    council: null,
    agenda: [],
    matters: [
      {
        id: 'petition:p1', kind: 'petition', source: 'statecraft', glyph: 'quill', source_label: 'A letter from your steward',
        line: 'Isabel Marsh asks leave to repair the mill race at Harrowmere',
        lede: 'Your steward writes that the mill race at Harrowmere is silting; she asks for £2 and a fortnight of the reeve’s men.',
        cost_of_ignoring: 'Left alone, the mill grinds at half its pace through the spring.',
        about: [], title_id: '', raised_day: T - 3, due_day: T + 9, stakes: [], verbs: [V('grant', 'Grant it'), V('refuse', 'Refuse'), V('defer', 'Not now')],
        motion: null, tabled: false, letter_to: { cid: 'c_isabel', name: 'Isabel Marsh' },
      },
      {
        id: 'petition:p2', kind: 'petition', source: 'statecraft', glyph: 'quill', source_label: 'A letter from your steward',
        line: 'Isabel Marsh asks a place for her nephew in your household',
        lede: 'She asks that her nephew Oswy be taken on as a page.',
        about: [], title_id: '', raised_day: T - 1, due_day: T + 20, stakes: [], verbs: [V('grant', 'Take him on'), V('refuse', 'Refuse')],
        motion: null, tabled: false, letter_to: { cid: 'c_isabel', name: 'Isabel Marsh' }, cost_of_ignoring: '',
      },
    ],
  };
  await g.page.evaluate((f) => window.__mattersFixture(f, {
    id: 'petition:p1', answering: { cid: 'c_isabel', name: 'Isabel Marsh', ids: ['petition:p1', 'petition:p2'] },
  }), fixture);
  await g.page.waitForTimeout(900);
  await snap(g, '01_matters_answering_for_letter');
  notes.push('01: Matters window opened from a letter to Isabel Marsh - banner + her two matters only');
  await g.page.setViewportSize({ width: 1280, height: 720 });
  await g.page.waitForTimeout(600);
  await snap(g, '02_matters_answering_1280');
  notes.push('02: same at 1280x720');
  try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.map((n) => `- ${n}`).join('\n') + '\n'); } catch { /* none */ }
}
