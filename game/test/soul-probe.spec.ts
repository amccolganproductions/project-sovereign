import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, collectConsole } from './helpers';

/**
 * Soul epic (M7): the parley box tells the truth, live.
 *
 *  1. Open a real conversation (the first turn lazily writes the NPC's soul
 *     sheet server-side) and exchange words.
 *  2. One-on-one: the roster strip stays HIDDEN — the title already names
 *     the only other soul; a duplicate chip is noise.
 *  3. Escape: the box closes AND the server actually leaves parley mode —
 *     the old client hid the div and the server kept the conversation
 *     alive underneath it (the resurrection bug).
 *  4. The close fires the Reckoning (observed via the mode flip + a fresh
 *     parley opening cleanly afterwards — the referee is async).
 *
 * Needs the full backend with llama-server loaded:
 *
 *   $env:LLM='1'; npx playwright test soul-probe
 */

test.skip(process.env.LLM !== '1', 'soul probe needs the local LLM (set LLM=1)');
test.setTimeout(600_000);

test('the parley box closes truthfully and souls speak from their sheets', async ({
  page,
  request,
}) => {
  const logs = collectConsole(page);
  await bootGame(page);

  // Stand the player in their own Great Hall at a peopled hour (the
  // castle-life probe's pattern) — a spec must not depend on wherever the
  // save last left the lord standing.
  const setup = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string; name: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json();
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[]).find(
      (r) => r.name === 'Great Hall',
    )!;
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return { keep: lot.structure_id as string, fort: fort.name };
  });
  console.log(`CASTLE: ${setup.fort}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 420_000,
  });

  // --- 1. a real conversation (first turn writes the soul sheet) ----------
  const opened = await page.evaluate(() => window.__sovereignTalk!());
  expect(opened, 'someone should be present to talk to').toBe(true);
  await page.waitForTimeout(600);

  const reply = await page.evaluate(() =>
    window.__sovereignSay!('A word with you — how does this day sit with you, truly?'),
  );
  console.log('NPC replied:', reply);
  expect(reply.trim().length, 'the NPC should say something').toBeGreaterThan(1);
  await page.screenshot({ path: 'test/out/soul-parley-open.png' });

  // --- 2. one-on-one: the box is open, and the header carries no name list --
  const panelOpen = await page.evaluate(
    () => (document.querySelector('.dialogue-panel') as HTMLElement).style.display !== 'none',
  );
  expect(panelOpen, 'the dialogue box should be open').toBe(true);
  // The header chip row is GONE — it predated the mini-dossier rail and was a
  // second, faceless copy of the same names. Participants live on the rail,
  // with their portraits. What the header still owes you is the TITLE.
  const rosterStrip = await page.evaluate(
    () => document.querySelector('.dlg-roster') !== null,
  );
  expect(rosterStrip, 'the header name-chip row is gone; the rail carries them').toBe(false);
  const titled = await page.evaluate(
    () => (document.querySelector('.dlg-title') as HTMLElement).textContent?.trim() ?? '',
  );
  expect(titled.length, 'a one-on-one is titled with the other soul').toBeGreaterThan(1);

  const modeInParley = (await (await request.get(`${BACKEND}/api/room`)).json()).current_mode;
  expect(modeInParley, 'server should be mid-parley').toBe('parley');

  // --- 3. Escape = a TRUE close, server included ---------------------------
  await page.keyboard.press('Escape');
  await page.waitForTimeout(1500); // POST /api/parley/leave round-trip
  const panelClosed = await page.evaluate(
    () => (document.querySelector('.dialogue-panel') as HTMLElement).style.display === 'none',
  );
  expect(panelClosed, 'Escape should close the box').toBe(true);
  await page.screenshot({ path: 'test/out/soul-parley-closed.png' });

  const modeAfter = (await (await request.get(`${BACKEND}/api/room`)).json()).current_mode;
  expect(
    modeAfter,
    'the server must leave parley mode with the box (the old resurrection bug)',
  ).toBe('solo');

  // --- 4. a fresh conversation opens cleanly after the reckoned close ------
  await page.waitForTimeout(4000); // let the async referee finish its call
  const reopened = await page.evaluate(() => window.__sovereignTalk!());
  expect(reopened, 'a new parley should open cleanly after the close').toBe(true);
  await page.waitForTimeout(600);
  const reply2 = await page.evaluate(() =>
    window.__sovereignSay!('One more thing, then I will leave you to your day.'),
  );
  console.log('NPC replied (fresh parley):', reply2);
  expect(reply2.trim().length, 'the fresh parley should speak too').toBeGreaterThan(1);
  await page.screenshot({ path: 'test/out/soul-parley-reopened.png' });

  console.log(logs.filter((l) => l.includes('[parley]') || l.includes('[soul]')).join('\n'));
});
