/**
 * ui_visits.mjs - the visits epic's UI (11-05): the letter composer's "A visit…" section
 * (bid them come / ask to go, the day, the stay, the purpose) and the calendar day order's
 * "Invite someone on this day". Driven by look_bench:
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state w3ui --script game/tools/ui_visits.mjs \
 *     --out game/test/out/ui-visits --size 1600x1000 --show-ui --engine webgl2 --backend-port 8019 --vite-port 5183
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job } = ctx;
  const notes = [];
  const g = await openGame(browser, { tag: 'ui' });
  await g.page.waitForTimeout(1500);
  const write = () => {
    try { fs.writeFileSync(path.join(job.out, 'index.md'), notes.map((n) => `- ${n}`).join('\n') + '\n'); } catch { /* none */ }
  };
  let book = null;
  let recips = [];
  try { book = await api('GET', '/api/letters/book'); } catch (e) { notes.push(`book unread: ${e}`); }
  try { recips = (await api('GET', '/api/letter/recipients')).recipients ?? []; } catch (e) { notes.push(`recipients unread: ${e}`); }
  // the first recipient a visit can be named with
  let pick = null;
  for (const r of recips.slice(0, 25)) {
    try {
      const o = await api('GET', `/api/visits/options?cid=${encodeURIComponent(r.cid)}`);
      if (o?.modes?.invite?.ok || o?.modes?.ask?.ok) { pick = { r, o }; break; }
    } catch { /* next */ }
  }
  notes.push(`recipient: ${pick ? `${pick.r.name} (${pick.r.role}); invite ${pick.o.modes.invite.ok} ask ${pick.o.modes.ask.ok}` : 'none could be visited'}`);
  if (book && pick) {
    await g.page.evaluate(([p, cid]) => window.__lettersFixture?.(p, { compose: true, cid }), [book, pick.r.cid]);
    await g.page.waitForTimeout(1500);
    await g.page.evaluate(() => {
      document.querySelector('.letter-panel textarea.lw-pen')?.focus();
    });
    await g.page.keyboard.type('Brother, the hall is quiet without you. Come to us before the spring rains, and bring your boy.');
    await g.page.click('.letter-panel button[data-act="visit"]').catch((e) => notes.push(`visit button: ${e}`));
    await g.page.waitForTimeout(2000);
    const seen = await g.page.evaluate(() => ({
      block: !!document.querySelector('.letter-panel .lw-visit'),
      rows: [...document.querySelectorAll('.letter-panel .lw-visit-row')].map((r) => r.textContent?.trim()),
      warn: document.querySelector('.letter-panel .lw-visit-warn')?.textContent?.trim() ?? null,
      sealDisabled: document.querySelector('.letter-panel .lw-sealbtn')?.disabled ?? null,
    }));
    notes.push(`composer: ${JSON.stringify(seen)}`);
    await g.page.evaluate(() => document.querySelector('.letter-panel .lw-visit')?.scrollIntoView({ block: 'center' }));
    await g.page.waitForTimeout(400);
    await snap(g, '01_composer_visit');
    await g.page.click('.letter-panel button[data-act="visit-day"][data-id="7"]').catch(() => {});
    await g.page.click('.letter-panel button[data-act="visit-stay"][data-id="1"]').catch(() => {});
    await g.page.waitForTimeout(800);
    await snap(g, '02_composer_visit_stepped');
    await g.page.keyboard.press('Escape');
    await g.page.waitForTimeout(800);
  }
  // the calendar: the day's order of a day ahead
  await g.page.keyboard.press('h');
  await g.page.waitForTimeout(1500);
  await g.page.evaluate(() => {
    const cells = [...document.querySelectorAll('.cal-cell')];
    const future = cells.filter((c) => !c.classList.contains('past') && !c.disabled);
    (future[5] ?? cells[cells.length - 3])?.click();
  });
  await g.page.waitForTimeout(600);
  await g.page.evaluate(() => {
    const b = [...document.querySelectorAll('.cal-switch button')].find((x) => /order/i.test(x.textContent ?? ""));
    b?.click();
  });
  await g.page.waitForTimeout(1200);
  const cal = await g.page.evaluate(() => ({
    invite: document.querySelector('.cal-invite')?.textContent?.trim() ?? null,
    inviteHidden: document.querySelector('.cal-invite')?.hidden ?? null,
    arrange: document.querySelector('.cal-arrange:not(.cal-invite)')?.textContent?.trim() ?? null,
  }));
  notes.push(`calendar: ${JSON.stringify(cal)}`);
  await g.page.evaluate(() => document.querySelector('.cal-foot')?.scrollIntoView({ block: 'center' }));
  await g.page.waitForTimeout(400);
  await snap(g, '03_calendar_day_invite');
  await g.page.click('.cal-invite').catch((e) => notes.push(`invite click: ${e}`));
  await g.page.waitForTimeout(1500);
  const after = await g.page.evaluate(() => ({
    composeOpen: !!document.querySelector('.letter-panel .lw-pen'),
    wait: [...document.querySelectorAll('.letter-panel .lw-wait')].map((w) => w.textContent?.trim()),
  }));
  notes.push(`after invite click: ${JSON.stringify(after)}`);
  await snap(g, '04_compose_from_calendar');
  write();
}
