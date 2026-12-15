import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT, settleJourney } from './helpers';

/**
 * LLM-live valet smoke (page/valet epic) — run explicitly, with the backend
 * booted WITHOUT SOVEREIGN_NO_LLM on a world copy:
 *   $env:PROBE='1'; $env:LLM='1'; npx playwright test valet-live --workers=1
 *
 * 1. THE MORNING — sleep to 6:30 through the real UI; the page wakes the
 *    lord (washing water, the good-morrow); "What news?" reads the MODEL's
 *    in-character answer off the dialogue.
 * 2. THE SUPPER CALL — tick toward 17:00; the meal pass sends the page
 *    walking; the walk-in auto-opens the parley with the supper line.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');
test.skip(process.env.LLM !== '1', 'valet-live needs the local LLM (set LLM=1)');

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

test('the valet, with the model awake', async ({ page, request }) => {
  test.setTimeout(900_000);
  await settleJourney(request);
  // The once-ever introduction has its own deterministic spec; keep it out
  // of the morning/supper scenario's way.
  await request.post(`${API}/api/dev/valet/intro`, { data: { done: true } });
  await request.post(`${API}/api/parley/leave`).catch(() => undefined);
  await request
    .post(`${API}/api/pastime/end`, { data: { interrupted: true } })
    .catch(() => undefined);

  const logs = collectConsole(page);
  await bootGame(page);

  const setup = await page.evaluate(async (api) => {
    const st = await (await fetch(`${api}/api/page/state`)).json();
    return st.page
      ? {
          pageCid: st.page.cid as string,
          pageName: st.page.name as string,
          bed: st.bed as { room_id: string; structure_id: string } | null,
        }
      : null;
  }, API);
  expect(setup).not.toBeNull();
  expect(setup!.bed).not.toBeNull();
  console.log(`PAGE: ${setup!.pageName}`);

  // --- 1. THE MORNING -------------------------------------------------------
  await page.evaluate(
    async ({ api, room }) => {
      const post = (p: string, body: unknown) =>
        fetch(api + p, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }).then((r) => r.json());
      const t = await post('/api/tick', { minutes: 1 });
      const [hh, mm] = (t.time as string).split(':').map(Number);
      const delta = (21 * 60 + 30 - (hh * 60 + mm) + 1440) % 1440;
      if (delta) await post('/api/tick', { minutes: delta });
      await fetch(`${api}/api/dev/teleport/${room}`);
    },
    { api: API, room: setup!.bed!.room_id },
  );
  await page.evaluate(
    (id) => window.__sovereign.goto('interior', { id }),
    setup!.bed!.structure_id,
  );
  await page.waitForTimeout(3500);

  await page.evaluate(() => window.__sovereign.wait(540, 'sleep until morning'));
  await page.waitForTimeout(800);
  const title = await page.evaluate(
    () => document.querySelector('.dlg-title')?.textContent ?? '',
  );
  console.log(`AFTER WAIT: "${title}"`);
  if (/hours pass/i.test(title)) await page.click('.dlg-chips .dlg-chip');
  for (let i = 0; i < 10; i++) {
    const seen = await page
      .locator('.dlg-chips >> text=What news?')
      .isVisible()
      .catch(() => false);
    if (seen) break;
    await page.evaluate(() => window.dispatchEvent(new Event('sovereign:time')));
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: path.join(OUT, 'valet-live-morning.png') });
  await expect(page.locator('.dlg-chips >> text=What news?')).toBeVisible();

  // The denial fix, proven at the PROMPT level: ask him point-blank, then
  // read the system prompt this very turn was generated under — the post
  // must be stated there whatever words the model chooses.
  const asked = await page.evaluate(async (api) => {
    const r = await fetch(`${api}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: 'Tell me — are you my page?' }),
    });
    return r.json().catch(() => null);
  }, API);
  const askedBlob = JSON.stringify(asked ?? {});
  const spoken = askedBlob.match(/"speech"\s*:\s*"([^"]{0,240})/)?.[1] ?? '(none)';
  console.log(`ASKED IF HE IS THE PAGE: ${spoken}`);
  expect(
    /YOUR POST: You are the bound (page|handmaid)/.test(askedBlob),
    'the bound post is stated in the dialogue prompt',
  ).toBe(true);
  await page.waitForTimeout(1500);

  // The MODEL answers "What news of the morning?" in the page's own voice.
  // First generation after a night can be SLOW (the painters hand the GPU
  // back, llama reloads) and a shy page may [farewell] right after his
  // answer, closing the box 1.8s later — so snapshot every beat, keep the
  // freshest npc line, and accept a close as the end of the capture.
  const npcBefore = await page.locator('.dlg-line.dlg-npc').count();
  await page.click('.dlg-chips >> text=What news?');
  let newsLine = '';
  let stable = 0;
  for (let i = 0; i < 300; i++) {
    await page.waitForTimeout(800);
    const snap = await page.evaluate((before) => {
      const els = Array.from(document.querySelectorAll('.dlg-line.dlg-npc'));
      return {
        open: !!document.querySelector('.dialogue-panel'),
        last:
          els.length > before ? (els[els.length - 1].textContent ?? '').trim() : '',
      };
    }, npcBefore);
    if (snap.last && snap.last === newsLine) {
      if (++stable >= 3) break; // the reply settled on screen
    } else {
      stable = 0;
      if (snap.last) newsLine = snap.last;
    }
    if (!snap.open && newsLine) break; // spoke, then closed — we heard it
    if (!snap.open && i > 240) break; // closed and silent: give up
  }
  console.log(`THE PAGE'S NEWS: ${newsLine}`);
  await page.screenshot({ path: path.join(OUT, 'valet-live-news.png') });
  expect(newsLine.trim().length, 'the model spoke the morning news').toBeGreaterThan(10);
  await page.evaluate(async (api) => {
    await fetch(`${api}/api/parley/leave`, { method: 'POST' }).catch(() => undefined);
  }, API);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(1000);

  // --- 2. THE SUPPER CALL ----------------------------------------------------
  // Stand where the morning left the lord (his chamber — NOT the hall),
  // walk the clock into the supper hour, and wait for the page's approach
  // to stand staged; then let the TIER's own refresh deliver the walk-in.
  const staged = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }).then((r) => r.json());
    const t = await post('/api/tick', { minutes: 1 });
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (16 * 60 + 55 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    // Into the hour, a stride at a time — the page needs walking minutes.
    const events: string[] = [];
    for (let i = 0; i < 30; i++) {
      const tt = await post('/api/tick', { minutes: 5 });
      events.push(...((tt.events as string[]) ?? []));
      const st = await (await fetch(`${api}/api/page/state`)).json();
      if (st.morning_pending) return { staged: true, events }; // an approach stands
    }
    return { staged: false, events };
  }, API);
  console.log('SUPPER EVENTS:\n  ' + staged.events.slice(0, 12).join('\n  '));
  expect(staged.staged, 'the page set out and reached the lord').toBe(true);

  // The tier's own refresh consumes the approach — the parley auto-opens.
  let supperSeen = false;
  for (let i = 0; i < 10 && !supperSeen; i++) {
    await page.evaluate(() => window.dispatchEvent(new Event('sovereign:time')));
    await page.waitForTimeout(1500);
    const body = await page.evaluate(() => document.body.innerText);
    supperSeen = /supper is served/i.test(body);
  }
  await page.screenshot({ path: path.join(OUT, 'valet-live-supper.png') });
  expect(supperSeen, 'the supper call is spoken to your face').toBe(true);
  const dlgTitle = await page.evaluate(
    () => document.querySelector('.dlg-title')?.textContent ?? '',
  );
  expect(dlgTitle, 'the parley auto-opened with the page').toBe(setup!.pageName);

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
