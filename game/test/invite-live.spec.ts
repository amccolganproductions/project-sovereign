import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * LLM-live invitation probe (travel epic M6) — run explicitly, with the
 * backend booted WITHOUT SOVEREIGN_NO_LLM and a staged departing guest
 * (stage_invite.py):
 *   $env:PROBE='1'; npx playwright test invite-live --workers=1
 *
 * 1. Ticks past midnight: the guest holds a day and asks the player's
 *    company — the HUD invite chip appears; answer buttons; ACCEPT plans
 *    the player's own dawn road (screenshots of all three states).
 * 2. Sends the page to fetch an enriched soul and reads the MODEL's
 *    in-character summons answer off the feed and the idle decision log.
 * 3. Plans a trip with two named companions and reads the model's ride
 *    answers ("will ride with you" / "begs off").
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');
// The whole spec reads the MODEL's answers — without llama loaded it can
// only fail. Same gate as dialogue.spec.ts.
test.skip(process.env.LLM !== '1', 'invite-live needs the local LLM (set LLM=1)');

const API = 'http://127.0.0.1:8000';

test('the road shared, with the model awake', async ({ page }) => {
  test.setTimeout(900_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // --- 1. The guest's ask: cross midnight, let the daily pass fire. -------
  const askEvents = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }).then((r) => r.json());
    const all: string[] = [];
    for (let i = 0; i < 4; i++) {
      const t = await post('/api/tick', { minutes: 30 });
      all.push(...((t.events as string[]) ?? []));
      const inv = await (await fetch(`${api}/api/travel/invite`)).json();
      if (inv.invite) break;
    }
    return all;
  }, API);
  console.log('MIDNIGHT EVENTS:\n  ' + askEvents.join('\n  '));

  const invite = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/travel/invite`)).json()).invite,
    API,
  );
  console.log(`INVITE: ${JSON.stringify(invite)}`);
  expect(invite, 'the departing guest asks').not.toBeNull();

  // The HUD hears of it on the next client tick.
  await page.evaluate(() => window.__sovereign.tick(1));
  await page.waitForTimeout(2500);
  await expect(page.locator('.hud-invite').first(), 'the invite chip stands').toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'invite-chip.png') });

  await page.locator('.hud-travel.hud-invite:not(.hud-invite-yes):not(.hud-invite-no)').click();
  await page.waitForTimeout(400);
  await expect(page.locator('.hud-invite-yes')).toBeVisible();
  await expect(page.locator('.hud-invite-no')).toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'invite-answer.png') });

  await page.locator('.hud-invite-yes').click();
  await page.waitForTimeout(4000); // plan_confirm routes the dawn road
  const pending = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/travel/pending`)).json()).pending,
    API,
  );
  console.log(`PENDING AFTER ACCEPT: ${JSON.stringify(pending)}`);
  expect(pending, 'accepting plans the dawn road').not.toBeNull();
  await page.evaluate(() => window.__sovereign.tick(1));
  await page.waitForTimeout(2000);
  await page.screenshot({ path: path.join(OUT, 'invite-accepted.png') });

  // --- 2. The page's summons, answered by the MODEL. ----------------------
  // It is half past midnight: set the accepted plan aside (its dawn muster
  // would seize the page as reminder-bearer), tick to morning, then stand
  // with the page and send them to fetch a named soul.
  const setup = await page.evaluate(async (api) => {
    await fetch(`${api}/api/travel/pending/cancel`, { method: 'POST' }).catch(() => null);
    for (let i = 0; i < 3; i++) {
      await fetch(`${api}/api/tick`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ minutes: 150 }),
      });
    }
    const pg = (await (await fetch(`${api}/api/errand/page`)).json()).page;
    if (!pg) return null;
    const where = await (await fetch(`${api}/api/character/${pg.cid}/room`)).json();
    await fetch(`${api}/api/dev/teleport/${where.room_id}`);
    return { pageCid: pg.cid as string, keep: where.structure_id as string };
  }, API);
  expect(setup, 'the page stands somewhere reachable').not.toBeNull();
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup!.keep);
  await page.waitForTimeout(4500);

  const target = await page.evaluate(
    async ({ api, pageCid }) => {
      const r = await (await fetch(`${api}/api/room`)).json();
      const named = (r.npcs as { id: string; name: string; met?: boolean }[]).filter(
        (n) => n.met && n.id !== pageCid && !n.name.startsWith('A '),
      );
      if (!named.length) return null;
      const t = named[0];
      const res = await fetch(`${api}/api/errand/fetch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_cid: t.id }),
      });
      return res.ok ? { cid: t.id, name: t.name } : { cid: t.id, name: t.name, err: res.status };
    },
    { api: API, pageCid: setup!.pageCid },
  );
  console.log(`FETCH TARGET: ${JSON.stringify(target)}`);
  expect(target, 'a named soul shares the room').not.toBeNull();
  expect((target as { err?: number }).err, 'the errand was accepted').toBeUndefined();

  const errandRun = await page.evaluate(async (api) => {
    const all: string[] = [];
    let done: unknown = null;
    for (let i = 0; i < 50 && !done; i++) {
      const t = await (
        await fetch(`${api}/api/tick`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes: 5 }),
        })
      ).json();
      all.push(...((t.events as string[]) ?? []));
      const e = (await (await fetch(`${api}/api/errand/state`)).json()).errand;
      if (e && e.stage === 'done') done = e;
    }
    const log = await (await fetch(`${api}/api/idle/log?since=0`)).json();
    const answers = (log.entries as { intent: string; name: string; reasoning?: string; doing?: string }[])
      .filter((e) => e.intent === 'summons_react');
    return { events: all, done, answers };
  }, API);
  console.log('ERRAND EVENTS:\n  ' + errandRun.events.join('\n  '));
  console.log(`ERRAND DONE: ${JSON.stringify(errandRun.done)}`);
  console.log('MODEL ANSWERS (idle log):\n  ' + errandRun.answers.map((a) => `${a.name}: ${a.reasoning ?? ''} → ${a.doing ?? ''}`).join('\n  '));
  expect(errandRun.done, 'the errand ran to its end').not.toBeNull();
  expect(errandRun.answers.length, 'the model answered the summons in character').toBeGreaterThan(0);
  await page.screenshot({ path: path.join(OUT, 'invite-errand-llm.png') });

  // --- 3. Companion ride invitations, answered by the MODEL. ---------------
  const rideSetup = await page.evaluate(async (api) => {
    await fetch(`${api}/api/travel/pending/cancel`, { method: 'POST' }).catch(() => null);
    const r = await (await fetch(`${api}/api/room`)).json();
    const named = (r.npcs as { id: string; name: string; met?: boolean; is_noble?: boolean }[])
      .filter((n) => n.met && !n.name.startsWith('A '))
      .slice(0, 2);
    if (named.length < 1) return null;
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const forts = (world.locations as { id: string; type: string }[]).filter(
      (l) => l.type === 'Fortification',
    );
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const homeId = hud.home?.id;
    const targetFort = forts.find((f) => f.id !== homeId);
    if (!targetFort) return null;
    const res = await fetch(`${api}/api/travel/plan/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        target_id: targetFort.id,
        companions: named.map((n) => n.id),
        guards: 2,
        depart: 'dawn',
      }),
    });
    return { ok: res.ok, status: res.status, invited: named.map((n) => n.name) };
  }, API);
  console.log(`RIDE SETUP: ${JSON.stringify(rideSetup)}`);
  expect(rideSetup?.ok, 'a companioned dawn plan stands').toBeTruthy();

  const rideRun = await page.evaluate(async (api) => {
    const all: string[] = [];
    for (let i = 0; i < 30; i++) {
      const t = await (
        await fetch(`${api}/api/tick`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes: 5 }),
        })
      ).json();
      all.push(...((t.events as string[]) ?? []));
      if (
        all.some((e) => e.includes('will ride with you') || e.includes('begs off the journey'))
      )
        break;
    }
    const log = await (await fetch(`${api}/api/idle/log?since=0`)).json();
    const rides = (log.entries as { intent: string; name: string; reasoning?: string; doing?: string }[])
      .filter((e) => e.intent === 'summons_react' && (e.doing ?? '').includes('journey'));
    return { events: all, rides };
  }, API);
  console.log('RIDE EVENTS:\n  ' + rideRun.events.join('\n  '));
  console.log('RIDE ANSWERS (idle log):\n  ' + rideRun.rides.map((a) => `${a.name}: ${a.reasoning ?? ''} → ${a.doing ?? ''}`).join('\n  '));
  expect(
    rideRun.events.some(
      (e) => e.includes('will ride with you') || e.includes('begs off the journey'),
    ),
    'a companion answered the ride ask aloud',
  ).toBeTruthy();
  await page.screenshot({ path: path.join(OUT, 'invite-ride-llm.png') });

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) &&
      !l.includes('409 (Conflict)') &&
      !l.includes('404 (Not Found)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
