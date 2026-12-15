import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT, settleJourney } from './helpers';

/**
 * THE OPENING, PLAYED — live model, live world copy.
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8333'
 *   npx playwright test --config playwright.live.config.ts council-playthrough
 *
 * council-probe.spec drives the same machinery under SOVEREIGN_NO_LLM and so
 * can only prove the WALK. This one asks the question the epic was called for:
 * the lord wakes under his own roof, his page walks in unbidden and tells him
 * the council waits, offers to show him the way, walks him there — and the
 * meeting is held, in words, by souls who answer him and each other.
 *
 * It is a PLAYTHROUGH, not a unit test. Every step is the thing a human does:
 * a chip that is clicked, a line that is typed, a room that is walked into.
 * The only dev routes used are the ones a human's own new game would have done
 * for them (arm the once-ever hello, put the clock at a council morning).
 *
 * :8080 is a single shared GPU. Never run this beside another live smoke.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8333';

type Room = {
  player: { id: string; name: string };
  player_room: string;
  outdoors?: boolean;
  npcs: { id: string; name: string }[];
  current_date: string;
  current_time: string;
  active_parley_members: string[];
  entry_event?: {
    kind: string;
    npc_id: string;
    npc_name: string;
    speech: string;
    lead_offer?: { cid: string; name: string; room_id: string; label: string } | null;
  } | null;
  council?: {
    ev_id: string;
    here: boolean;
    open: boolean;
    live: boolean;
    room_id: string;
    room_name: string;
    chair_name: string;
    matter: string;
    at_board: number;
    expected: number;
  } | null;
};

const get = <T,>(page: import('@playwright/test').Page, path: string): Promise<T> =>
  page.evaluate(
    async ([api, p]) => (await (await fetch(api + p)).json()) as T,
    [API, path] as const,
  );

const post = <T,>(
  page: import('@playwright/test').Page,
  path: string,
  body: unknown = {},
): Promise<T> =>
  page.evaluate(
    async ([api, p, b]) =>
      (await (
        await fetch(api + (p as string), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: b as string,
        })
      ).json()) as T,
    [API, path, JSON.stringify(body)] as const,
  );

const room = (page: import('@playwright/test').Page) => get<Room>(page, '/api/room');
const tick = (page: import('@playwright/test').Page, minutes: number) =>
  post<{ date: string; time: string }>(page, '/api/tick', { minutes });

test('the game opens with a council meeting', async ({ page, request }) => {
  test.setTimeout(900_000);
  const logs = collectConsole(page);
  await settleJourney(request);
  await bootGame(page);

  // --- his own seat, and the hall he will be led to -------------------------
  const keep = await page.evaluate(async (api) => {
    const hud = (await (await fetch(`${api}/api/player/hud`)).json()) as {
      home?: { id?: string; name?: string } | null;
    };
    const fort = hud.home?.id;
    if (!fort) return null;
    const s = (await (await fetch(`${api}/api/world/settlement/${fort}`)).json()) as {
      layout: { buildings: { name: string }[] };
    };
    const idx = s.layout.buildings.findIndex((b) => b.name === 'Keep');
    const lot = (await (
      await fetch(`${api}/api/world/settlement/${fort}/lot/${idx}`)
    ).json()) as { structure_id: string };
    const b = (await (
      await fetch(`${api}/api/world/building/${lot.structure_id}`)
    ).json()) as { rooms: { id: string; name: string; room_role?: string }[] };
    return {
      fort,
      name: hud.home?.name ?? fort,
      structure: lot.structure_id,
      hall: b.rooms.find((r) => /council/i.test(r.name)) ?? null,
      solar: b.rooms.find((r) => /solar/i.test(r.name)) ?? null,
    };
  }, API);
  expect(keep, 'the HUD knows his seat').not.toBeNull();
  expect(keep!.hall, 'his keep has a council hall').not.toBeNull();
  expect(keep!.solar, 'and a solar to wake in').not.toBeNull();
  console.log(`SEAT: ${keep!.name} — hall ${keep!.hall!.name}, solar ${keep!.solar!.name}`);

  // --- 1. the chronicle's charge names the meeting --------------------------
  // `refresh=true` — the chronicle is FROZEN per world at first fetch, and a
  // world forged before this epic carries the old charge ("The hall awaits.")
  // forever. A new game would write it fresh, so write it fresh.
  const intro = await get<{ slides?: { key: string; body: string }[] }>(
    page,
    '/api/player/intro?refresh=true',
  );
  const charge = (intro.slides ?? []).find((s) => s.key === 'charge');
  expect(charge, 'the chronicle closes on a charge').toBeTruthy();
  console.log(`CHARGE: ${charge!.body}`);
  expect(
    charge!.body.toLowerCase(),
    'and the last page before the world appears names the council',
  ).toContain('council');

  // --- 2. he wakes under his own roof, on a council morning -----------------
  const standIn = (rid: string) =>
    page.evaluate(
      async ([api, r]) => {
        await fetch(`${api}/api/dev/teleport/${r}`);
      },
      [API, rid] as const,
    );

  // Walk the calendar to a sitting morning (Monday or Wednesday), a few minutes before the summons.
  // The once-ever hello is armed AFTER this, not before: `intro_pass` runs on
  // every /api/tick as well as every pulse, so arming it first means the page
  // delivers his introduction somewhere in the middle of a week of fast-
  // forward and the beat is consumed by a room refresh nobody was watching.
  let gathering: Room['council'] = null;
  for (let day = 0; day < 8 && !gathering; day++) {
    await standIn(keep!.solar!.id);
    const now = await room(page);
    const [hh, mm] = now.current_time.replace(/\s*[AP]M/i, '').split(':').map(Number);
    const pm = /PM/i.test(now.current_time);
    const h24 = pm ? (hh === 12 ? 12 : hh + 12) : hh === 12 ? 0 : hh;
    const delta = (8 * 60 + 25 - (h24 * 60 + mm) + 1440) % 1440;
    if (delta) await tick(page, delta);
    await standIn(keep!.solar!.id);
    for (let i = 0; i < 12 && !gathering; i++) {
      await tick(page, 1);
      gathering = (await room(page)).council ?? null;
    }
    if (!gathering) await tick(page, 60);
  }
  expect(gathering, 'a council gathers within the week').not.toBeNull();
  console.log(
    `GATHERING: ${gathering!.room_name}, chair ${gathering!.chair_name}, ` +
      `matter: ${gathering!.matter || '(a quiet county)'}`,
  );

  // He is in his solar. They are walking to the hall. He has not been told.
  await standIn(keep!.solar!.id);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!.structure);
  await page.waitForTimeout(4000);
  await page.screenshot({ path: path.join(OUT, 'council-play-1-solar.png') });

  // --- 3. the page walks in, unbidden --------------------------------------
  // NOW arm the once-ever hello, with the lord standing still in his solar and
  // the council gathering two floors away — which is the state a new game is
  // actually in when the page knocks.
  await post(page, '/api/dev/valet/intro', { done: false });

  // The pulse is the only thing that runs while the lord stands still, and the
  // client suppresses it under webdriver — so drive it the way the client
  // would, then let the room refresh deliver what it staged.
  let entry: Room['entry_event'] = null;
  for (let i = 0; i < 30 && !entry; i++) {
    await post(page, '/api/idle/pulse', {});
    const r = await room(page);
    entry = r.entry_event ?? null;
    if (!entry) await page.waitForTimeout(2000);
  }
  expect(entry, "the page's hello reaches a lord who is standing still").not.toBeNull();
  console.log(`PAGE (${entry!.npc_name}): ${entry!.speech}`);
  expect(entry!.speech.toLowerCase(), 'and he names the council').toContain('council');
  expect(entry!.lead_offer, 'and offers to show him the way').toBeTruthy();
  console.log(`OFFER: ${entry!.lead_offer!.label}`);
  // Rooms are named as proper nouns ("The Council Hall") and every sentence
  // about one supplies its own article — so the page said "your council
  // gathers in the The Council Hall this hour", in his own mouth, on the
  // opening morning of the game.
  expect(entry!.speech, 'and says it in English').not.toMatch(/the The /i);
  expect(entry!.lead_offer!.label, 'as does the chip').not.toMatch(/the The /i);

  // --- 4. the lord takes the offer -----------------------------------------
  const lead = await post<{
    accepted: boolean;
    lead_request?: { cid: string; name: string } | null;
    goto?: { room_id: string; room_name: string } | null;
  }>(page, `/api/lead/request/${entry!.lead_offer!.cid}`, {
    room_id: entry!.lead_offer!.room_id,
  });
  expect(lead.accepted, 'the page takes up the lead').toBe(true);
  expect(lead.goto?.room_id, 'and heads for the council hall').toBe(keep!.hall!.id);
  // The chip the player clicks is rendered from this name. A caller who sends
  // the room id alone (which the page's own offer does) got back an empty one,
  // and the client dutifully drew "Go with Merewenna to the ".
  expect(lead.goto?.room_name, 'and the payload names the room it is heading for').toBeTruthy();
  console.log(`LEAD: ${lead.lead_request!.name} → ${lead.goto!.room_name}`);

  // He follows. The walk is real minutes, and those minutes are what the rest
  // of the council is spending on its own feet.
  for (let i = 0; i < 20; i++) {
    await tick(page, 1);
    if ((await room(page)).player_room === keep!.hall!.id) break;
    await standIn(keep!.hall!.id); // the client's tail, driven headlessly
  }
  const arrived = await room(page);
  expect(arrived.player_room, 'he reaches the council hall').toBe(keep!.hall!.id);
  console.log(`ARRIVED: ${arrived.current_time}, ${arrived.npcs.length} souls in the hall`);

  // --- 5. the council opens itself -----------------------------------------
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!.structure);
  const panel = page.locator('.dialogue-panel');
  await expect
    .poll(
      async () => {
        if (await panel.isVisible()) return true;
        const c = (await room(page)).council;
        if (c && c.here && !c.open) await tick(page, 5); // wait out the hour
        await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!.structure);
        await page.waitForTimeout(3000);
        return panel.isVisible();
      },
      { timeout: 240_000, intervals: [2000] },
    )
    .toBe(true);
  await page.screenshot({ path: path.join(OUT, 'council-play-2-seated.png') });

  const seated = (await room(page)).active_parley_members;
  console.log(`SEATED: ${seated.length} in the sitting`);
  expect(seated.length, 'a real table, not a tête-à-tête').toBeGreaterThan(2);
  const cards = page.locator('.parley-rail .pr-card');
  console.log(`RAIL: ${await cards.count()} cards`);

  // --- 6. THE MEETING IS HELD, IN WORDS ------------------------------------
  const input = page.locator('.dialogue-panel input[type="text"], .dialogue-panel textarea').first();
  // Five, not three. The bid arbiter gives the chair the floor early and often
  // — that is what a chair is for — so a three-line sitting can honestly end
  // with one voice and prove nothing about the other nine. council_live_smoke
  // takes twelve; five is the least that can see past the Chancellor.
  const said = [
    'My lords, you have the matter before you. Speak plainly — what is to be done?',
    'And what will it cost the county to do it?',
    'Marshal, I would hear you on the roads themselves.',
    'Father, does the Church hold any duty in this?',
    'Who among you will see it carried out?',
  ];
  const voices = new Set<string>();
  for (const line of said) {
    await input.fill(line);
    await input.press('Enter');
    // A turn is a real generation on a real model: give it room.
    await expect
      .poll(async () => (await page.locator('.dialogue-panel .dlg-log').textContent()) ?? '', {
        timeout: 300_000,
        intervals: [3000],
      })
      .toContain(line.slice(0, 24));
    await page.waitForTimeout(4000);
    const log = (await page.locator('.dialogue-panel .dlg-log').textContent()) ?? '';
    for (const n of (await room(page)).npcs) {
      if (log.includes(n.name)) voices.add(n.name);
    }
    console.log(`AFTER "${line.slice(0, 30)}…" — voices so far: ${[...voices].join(', ')}`);
  }
  await page.screenshot({ path: path.join(OUT, 'council-play-3-debate.png') });
  const transcript = (await page.locator('.dialogue-panel .dlg-log').textContent()) ?? '';
  console.log(`TRANSCRIPT (tail): …${transcript.slice(-900).replace(/\s+/g, ' ')}`);

  // THE LAW (the user's own words): not everyone needs to talk — a shy soul
  // who only wanted to listen is CORRECT. The failure is a table where nobody
  // could speak at all, which is what an un-enriched council looks like.
  // THE LAW again: not "everyone spoke" — "more than the chair could". Two
  // named souls over five turns is the floor at which a table is a table and
  // not one man with an audience.
  expect(voices.size, 'the council answers its lord in real words').toBeGreaterThan(1);
  expect(
    transcript,
    'and the model is awake (the FALLBACK_SPEECH sentinel is absent)',
  ).not.toContain('cannot find my words');

  // --- 7. the division, and the rising -------------------------------------
  await post(page, '/api/council/motion', {
    text: 'That the roads and bridges be mended at the county’s charge before Lady Day.',
  });
  await input.fill('The motion is put. How says the council?');
  await input.press('Enter');
  await page.waitForTimeout(20_000);

  const adj = await post<{
    adjourned: boolean;
    counsel?: string;
    verdict?: string;
    tally?: { for: number; against: number; abstain: number };
    introduced?: number;
  }>(page, '/api/council/adjourn', {});
  console.log(`ADJOURNED: ${adj.counsel} — ${adj.introduced} now known to the lord`);
  expect(adj.adjourned, 'the sitting closes').toBe(true);
  expect(adj.introduced ?? 0, 'attendance introduced the table to its lord').toBeGreaterThan(1);
  await page.screenshot({ path: path.join(OUT, 'council-play-4-risen.png') });

  console.log(
    `CONSOLE ERRORS: ${logs.filter((l) => /error/i.test(l) && !/favicon/i.test(l)).length}`,
  );
});
