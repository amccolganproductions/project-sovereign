import { expect, test } from '@playwright/test';
import { bootGame, collectConsole, settleJourney, shot } from './helpers';

/**
 * THE PLAYTEST FIXES, SEEN — live model, live world copy.
 *
 * Four things the player reported, each asked as the player would ask it:
 *
 *   1. THE BUBBLE OVER THE WRONG HEAD. "The parley window always gets it
 *      right, the speech bubbles are OFTEN wrong." The streaming bubble was
 *      opened on the NPC the parley started with and never re-homed onto the
 *      soul who actually won the bid, so at a council it sat over the first
 *      person the lord spoke to for the whole meeting. The bubble's own name
 *      plate and the last line in the log must name the SAME soul.
 *
 *   2. THE INVISIBLE BIDDING. There has always been a real arbiter scoring
 *      every soul's urge to speak 0–10; nothing rendered a byte of it. The
 *      floor strip must appear, and under the debug gate it must show every
 *      bid and motive.
 *
 *   3. SLEEP. Right-clicking a bed dropped the player into the free-text deed
 *      window; typing "sleep until morning" did nothing at all. The wake-hour
 *      question must open, and answering it must move the world clock to that
 *      hour.
 *
 *   4. FACES. A painted soul wears a small portrait circle over their head
 *      instead of a floating name (and only a PAINTED one — a soul with no
 *      portrait keeps their name plate exactly as before).
 *
 *   # a world copy, then:
 *   $env:SOVEREIGN_WORLD_DIR='<copy>'; $env:SOVEREIGN_PROBE='1'
 *   backend\.venv\Scripts\python.exe -m uvicorn main:app --port 8347
 *
 *   $env:PROBE='1'; $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8347'
 *   npx playwright test --config playwright.live.config.ts parley-floor-and-faces
 *
 * :8080 is a single shared GPU. Never run this beside another live smoke.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');
test.setTimeout(900_000);

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8347';

const get = <T,>(page: import('@playwright/test').Page, p: string): Promise<T> =>
  page.evaluate(
    async ([api, path]) => (await (await fetch(api + path)).json()) as T,
    [API, p] as const,
  );

test('the floor is seen, the bubble names the speaker, and a night passes', async ({
  page,
  request,
}) => {
  // GETTING THE LORD UNDER HIS OWN ROOF, which took three tries to get right.
  //
  //   * A live journey wins the tier: /api/room happily reports the room he
  //     is LOCATED_IN (mid-journey that is his DEPARTURE node), but the client
  //     boots to the OVERWORLD and shows his party on the road, so the interior
  //     roster never arrives and the wait reads as a hang.
  //   * `settleJourney` alone rides him to wherever the trip was pointed and
  //     leaves him standing in a town, not in a hall.
  //   * `gotoTier('interior')` is a debug jump that opens whatever building
  //     the tier picks — one run spent four minutes staring at "Market [I] —
  //     seen from afar".
  //
  // So: note the room he set out from, ride the journey out, and put him back
  // in it. Then the client opens indoors by itself.
  await settleJourney(request);
  const logs = collectConsole(page);
  // Debug BEFORE boot: the floor readout reads settings.current at render
  // time, and settings are loaded once from storage as the client starts.
  await page.addInitScript(() => {
    localStorage.setItem('sovereign:settings', JSON.stringify({ debugDossier: true }));
  });
  await bootGame(page);

  // HIS OWN SEAT, BY ID. `goto('interior')` with no id is a canned demo jump —
  // it opens Hillstead Town's market stall every single time, whoever the
  // player is and wherever he stands, which is four wasted minutes staring at
  // "seen from afar". The tier needs the STRUCTURE id of his keep.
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
    ).json()) as { rooms: { id: string; name: string }[] };
    return {
      structure: lot.structure_id,
      hall: b.rooms.find((r) => /council/i.test(r.name))?.id ?? null,
      solar: b.rooms.find((r) => /solar/i.test(r.name))?.id ?? null,
    };
  }, API);
  expect(keep, 'the HUD knows the lord’s seat').not.toBeNull();
  // Stand him in his own hall before the tier opens, so the council convenes
  // where he is rather than around an empty board two rooms away.
  const stand = keep!.hall ?? keep!.solar;
  if (stand) await request.get(`${API}/api/dev/teleport/${stand}`);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep!.structure);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 240_000,
  });
  await shot(page, 'fix-boot');

  // ---------------------------------------------------------------- 3. SLEEP
  // First, because it is the only step that needs no model and because it
  // moves the clock — everything after it happens on a fresh morning.
  type Clock = { current_date: string; current_time: string };
  const before = await get<Clock>(page, '/api/room');
  await page.evaluate(() => window.__sovereignSleep!('a bed'));
  const popup = page.locator('.rest-pop');
  await expect(popup, 'the wake-hour question opens').toBeVisible({ timeout: 10_000 });
  // Every option carries its SPAN, so the cost of a night is never a surprise
  // and nothing here can quietly eat a fortnight.
  const spans = await popup.locator('.rp-opts button').allTextContents();
  console.log(`[sleep] offered: ${spans.join(' | ')}`);
  expect(spans.join(' '), 'each hour shows how long it costs').toMatch(/hours?/i);
  await shot(page, 'fix-sleep-question');
  // "In the morning" — the preset a player reaching for "sleep until morning"
  // would click.
  await popup.getByRole('button', { name: /^In the morning/ }).click();
  await expect(popup).toBeHidden({ timeout: 120_000 });
  await page.waitForTimeout(3_000);
  const after = await get<Clock>(page, '/api/room');
  console.log(
    `[sleep] ${before.current_date} ${before.current_time}` +
      ` -> ${after.current_date} ${after.current_time}`,
  );
  // The DAY may or may not turn (a night begun before dawn wakes the same
  // morning), but the moment must have moved and it must be the hour asked
  // for. Comparing the pair covers both, and covers the 24-hour ceiling case
  // where 08:00 sleeps to 08:00 the next day.
  expect(
    `${after.current_date} ${after.current_time}`,
    'the night truly passed',
  ).not.toBe(`${before.current_date} ${before.current_time}`);
  expect(
    after.current_time.replace(/\s+/g, ' ').toLowerCase(),
    'and the lord wakes at the hour he named',
  ).toContain('8:00');

  // ------------------------------------------------------ a room of several
  // THE FLOOR ONLY EXISTS WHERE SEVERAL SOULS COULD SPEAK. A true one-on-one
  // bypasses the bidding round entirely and correctly so (select_speaker's
  // `one_on_one` branch) — there is no "who speaks up" question when there is
  // only one person to answer. So the room needs a company: whoever is here,
  // plus enough of the household brought in to make a table.
  // ALWAYS bring a named company, however full the room looks. A keep at
  // eight in the morning is full of MASKED servants ("A handmaid", "A page"),
  // and those are exactly the souls /api/parley/invite refuses — so a run that
  // counted heads and skipped this ended up in a tête-à-tête with the
  // handmaid and no floor to show. Named, enriched souls, brought in on
  // purpose.
  // Open the talk with whoever is at hand, and say the first line — the
  // SERVER only enters parley mode when something is actually said, so
  // nobody can be called over before this.
  const opened = await page.evaluate(() => window.__sovereignTalk!());
  expect(opened, 'someone is here to talk to').toBe(true);
  await page.waitForTimeout(500);
  const spoke: string[] = [];
  const first = await page.evaluate(() =>
    window.__sovereignSay!('I would hear you on the matter of the winter stores.'),
  );
  if (first?.trim()) spoke.push(first.trim());

  // NOW the company — brought and called over in the same breath.
  //
  // THE ROOM WILL NOT HOLD THEM. dev/bring stands a soul in the lord's room
  // truthfully, but the very next /api/room runs the household pass and sends
  // them back to their duties, so a run that brought three people and then
  // looked at the room found an empty floor and three 404s on the invites.
  // Membership is the thing that actually matters to the arbiter, and once
  // they are IN the conversation the rota cannot quietly walk them out of it
  // — so bring and invite back to back, with no room read in between.
  const who = await get<{
    souls: { cid: string; name: string; player?: boolean }[];
  }>(page, `/api/dev/who?q=${encodeURIComponent('of wessex')}`).catch(() => ({
    souls: [],
  }));
  const company = (who.souls ?? []).filter((w) => w.cid && !w.player).slice(0, 3);
  for (const w of company) {
    await request.get(`${API}/api/dev/bring/${w.cid}`).catch(() => null);
    const r = await request
      .post(`${API}/api/parley/invite`, { data: { npc_id: w.cid } })
      .catch(() => null);
    console.log(`[invite] ${w.name}: ${r ? r.status() : 'failed'}`);
  }
  const seatedNow = await get<{ active_parley_members: string[] }>(page, '/api/room');
  console.log(`[floor] parley members after inviting: ${seatedNow.active_parley_members.length}`);
  expect(
    seatedNow.active_parley_members.length,
    'a company in the conversation, not a tête-à-tête',
  ).toBeGreaterThan(2);

  for (let i = 0; i < 3 && spoke.length < 2; i++) {
    const said = await page.evaluate(() =>
      window.__sovereignSay!('Speak on — I am listening. Who else has a word?'),
    );
    if (said?.trim()) spoke.push(said.trim());
    await page.waitForTimeout(1_500);
  }
  expect(spoke.length, 'the company should answer').toBeGreaterThan(0);
  await shot(page, 'fix-floor-strip');

  // ------------------------------------------- 1. THE BUBBLE NAMES THE SPEAKER
  const bubbleName = await page
    .locator('.speech-bubble .speech-name-text')
    .last()
    .textContent()
    .catch(() => null);
  const logNames = await page.locator('.dlg-log .dlg-npc .dlg-name').allTextContents();
  const lastSpeaker = [...logNames].reverse().find((l) => l.trim());
  console.log(`[bubble] plate="${bubbleName}"  last log speaker="${lastSpeaker}"`);
  expect(bubbleName, 'a bubble is up with a name plate').toBeTruthy();
  expect(lastSpeaker, 'the transcript names a speaker').toBeTruthy();
  expect(
    (bubbleName ?? '').trim().toLowerCase(),
    'THE BUBBLE NAMES WHOEVER THE TRANSCRIPT SAYS SPOKE',
  ).toBe((lastSpeaker ?? '').trim().toLowerCase());

  // ------------------------------------------------------ 2. THE FLOOR IS SEEN
  // The roster the server believes it has, and the bids it last scored —
  // logged because "the strip is blank" has two very different causes (a
  // one-on-one, which correctly bypasses bidding, and a payload that never
  // carried the bids at all) and the DOM cannot tell them apart.
  const seen = await get<{ active_parley_members: string[] }>(page, '/api/room');
  console.log(`[floor] server parley members: ${seen.active_parley_members.length}`);
  // What the SERVER actually put on the wire. The parley lives in module
  // globals, so a direct turn on the same conversation answers the one
  // question the DOM cannot: were there bids to draw at all?
  const wire = await request
    .post(`${API}/api/chat`, {
      data: { message: 'And what else should I know?' },
      timeout: 300_000,
    })
    .then((r) => r.json())
    .catch(() => null);
  console.log(`[floor] server bids: ${JSON.stringify(wire?.turn?.bids ?? null)}`);

  const diag = await page.evaluate(() => {
    const el = document.querySelector('.dlg-floor') as HTMLElement | null;
    return {
      settings: localStorage.getItem('sovereign:settings'),
      debugOn: !!window.__sovereignDebugOn,
      exists: !!el,
      display: el?.style.display ?? '(none)',
      html: (el?.innerHTML ?? '').slice(0, 300),
      lastBids: JSON.stringify(window.__sovereignLastBids ?? null),
    };
  });
  console.log(`[floor] diag: ${JSON.stringify(diag)}`);
  const floor = page.locator('.dlg-floor');
  const floorShown = await floor.isVisible().catch(() => false);
  console.log(`[floor] visible=${floorShown}`);
  expect(floorShown, 'the floor strip is rendered under the debug gate').toBe(true);
  if (floorShown) {
    const debugRows = await page.locator('.floor-bid').allTextContents();
    console.log(`[floor] ${debugRows.length} bids shown:\n  ${debugRows.join('\n  ')}`);
    expect(debugRows.length, 'debug mode lists every soul’s bid').toBeGreaterThan(0);
    expect(debugRows.join(' '), 'and each carries its score').toMatch(/\d+\/10/);
  }

  // ------------------------------------------------------------- 4. THE FACES
  const pips = await page.locator('.avatar-pip.pip-faced').count();
  const plates = await page.locator('.speech-bubble .speech-face.has-face').count();
  console.log(`[faces] ${pips} pips over heads, ${plates} in bubbles`);
  await shot(page, 'fix-faces');

  console.log(logs.filter((l) => /\[(sleep|parley|interior)\]/.test(l)).join('\n'));
});
