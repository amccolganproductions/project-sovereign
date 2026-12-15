import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT, settleJourney } from './helpers';

/**
 * Council probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test council-probe
 *
 * WHAT THIS CAN AND CANNOT TEST.
 *
 * It cannot test the DEBATE. start-backend.ps1 sets SOVEREIGN_NO_LLM=1, so a
 * council here would settle on turn one — every soul mute, every bid zero.
 * The conversation is council_live_smoke.py's job, against a real model.
 *
 * What it tests is everything around the conversation, and all of it is state
 * the server owns rather than prose a model produced:
 *
 *   1. The council hall exists and the lord can stand in it.
 *   2. The sitting is on the CALENDAR — nobody asked for it.
 *   3. The table WALKS. This is the load-bearing one. Convening used to write
 *      ten souls' locations straight into the hall; the summons is now an
 *      order_engine hold plus a real goto lane, so the assertion is that the
 *      hall FILLS UP over successive minutes and that convening while they are
 *      still on the stairs is REFUSED.
 *   4. The lord walking in opens the sitting, without a chip to press — until
 *      this epic /api/council/convene had exactly one caller in the whole
 *      repo, and it was a live smoke.
 *   5. The rail shows the table, and the chair's opening line is mechanical
 *      (council_session.opening_words), so it survives NO_LLM intact.
 *
 * Escape is never used to dismiss anything: it opens the pause menu, whose dim
 * layer then eats every click.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

type Room = {
  player: { id: string; name: string };
  player_room: string;
  outdoors?: boolean;
  npcs: { id: string; name: string }[];
  current_date: string;
  current_time: string;
  council?: {
    ev_id: string;
    here: boolean;
    open: boolean;
    live: boolean;
    room_id: string;
    room_name: string;
    chair_name: string;
    matter: string;
    opens_abs: number;
    at_board: number;
    expected: number;
  } | null;
};

const room = (page: import('@playwright/test').Page): Promise<Room> =>
  page.evaluate(async (api) => (await (await fetch(`${api}/api/room`)).json()) as Room, API);

const tick = (page: import('@playwright/test').Page, minutes: number) =>
  page.evaluate(
    async ([api, m]) =>
      (await (
        await fetch(`${api}/api/tick`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes: Number(m) }),
        })
      ).json()) as { date: string; time: string },
    [API, String(minutes)] as const,
  );

test('the council sits itself, and its table walks there', async ({ page, request }) => {
  test.setTimeout(900_000);
  const logs = collectConsole(page);
  // A stranded trip from an earlier suite completes on the first long tick and
  // sets the lord down OUTDOORS on some settlement node — out of his own keep,
  // out of the castle bubble, and out of every council he holds a seat at.
  await settleJourney(request);
  await bootGame(page);

  // --- 1. the lord's OWN keep ----------------------------------------------
  // Deliberately NOT `world.locations.find(type === 'Fortification')`, the
  // idiom every other spec uses: that is whichever fort the overworld lists
  // first, which is a stranger's castle whose council the lord holds no seat
  // at — the first run of this spec drove a foreign keep's meeting for forty
  // minutes and reported it as his. He begins in his own solar (the boot
  // doctor puts him there), so ask the world where he actually is.
  const start = await room(page);
  console.log(`START: ${start.current_date} ${start.current_time}, room ${start.player_room}`);
  expect(start.player_room, 'the lord begins somewhere').toBeTruthy();

  // HIS keep, from the HUD's own "Your keep" shortcut — the only answer in the
  // API that means *his seat* rather than *wherever he is standing*. Settling a
  // stranded journey leaves him out on the grass, so "the structure he is in"
  // is not available, and the first fort in the overworld is a stranger's.
  const keep = await page.evaluate(async (api) => {
    const hud = (await (await fetch(`${api}/api/player/hud`)).json()) as {
      home?: { id?: string; fort_id?: string; name?: string } | null;
    };
    const fort = hud.home?.fort_id ?? hud.home?.id ?? null;
    if (!fort) return null;
    const s = (await (await fetch(`${api}/api/world/settlement/${fort}`)).json()) as {
      layout: { buildings: { name: string }[] };
    };
    const idx = s.layout.buildings.findIndex((b) => b.name === 'Keep');
    if (idx < 0) return null;
    const lot = (await (
      await fetch(`${api}/api/world/settlement/${fort}/lot/${idx}`)
    ).json()) as { structure_id: string };
    const b = (await (
      await fetch(`${api}/api/world/building/${lot.structure_id}`)
    ).json()) as { rooms: { id: string; name: string }[] };
    const c = b.rooms.find((r) => /council/i.test(r.name));
    return {
      fort,
      name: hud.home?.name ?? fort,
      structure: lot.structure_id,
      hall: c ?? null,
    };
  }, API);
  expect(keep, 'the HUD knows which castle is his').not.toBeNull();
  console.log(`HIS SEAT: ${keep!.name} (${keep!.fort})`);
  expect(keep!.hall, "the lord's own keep has a council hall").not.toBeNull();
  const hall = keep!.hall!;
  console.log(`HALL: ${hall.name} (${hall.id}) in ${keep!.structure}`);

  /** Put him back under his own roof — long ticks land a stranded trip. */
  const standInside = async (roomId: string) => {
    await page.evaluate(
      async ([api, rid]) => {
        await fetch(`${api}/api/dev/teleport/${rid}`);
      },
      [API, roomId] as const,
    );
  };

  // --- 2. the sitting is on the calendar -----------------------------------
  // The council sits Mon/Wed at nine and is summoned half an hour early.
  // Walk the clock forward until a gathering is announced anywhere in the keep
  // — at most a week of world, since two days in seven are sitting days.
  let gathering: Room['council'] = null;
  for (let day = 0; day < 8 && !gathering; day++) {
    await standInside(hall.id);
    const now = await room(page);
    const [hh, mm] = now.current_time.replace(/\s*[AP]M/i, '').split(':').map(Number);
    const pm = /PM/i.test(now.current_time);
    const h24 = pm ? (hh === 12 ? 12 : hh + 12) : hh === 12 ? 0 : hh;
    // Land on 08:25 — five minutes before the summons.
    const delta = (8 * 60 + 25 - (h24 * 60 + mm) + 1440) % 1440;
    if (delta) await tick(page, delta);
    await standInside(hall.id);
    // Minute by minute across the call, so on_tick fires ON the summons minute
    // rather than striding past it.
    for (let i = 0; i < 12 && !gathering; i++) {
      await tick(page, 1);
      gathering = (await room(page)).council ?? null;
    }
    if (!gathering) await tick(page, 60); // not a sitting day — on to the next
  }
  expect(gathering, 'a council gathers within the week, unasked').not.toBeNull();
  expect(gathering!.room_id, "and it is HIS council, in HIS hall").toBe(hall.id);
  console.log(
    `GATHERING: ${gathering!.room_name}, chair ${gathering!.chair_name || '(unnamed)'}, ` +
      `${gathering!.at_board}/${gathering!.expected} at the board, matter: ${gathering!.matter}`,
  );
  expect(gathering!.expected, 'a real table was summoned').toBeGreaterThan(1);

  // --- 3. THE TABLE WALKS --------------------------------------------------
  // Nobody was moved by the summons: the hall is not full the instant they
  // are called. This is the whole of the teleport fix.
  expect(
    gathering!.at_board,
    'the hall is not instantly full — they were summoned, not placed',
  ).toBeLessThan(gathering!.expected);

  // And convening while they are on the stairs is refused, by name.
  const early = await page.evaluate(
    async (api) =>
      (await (
        await fetch(`${api}/api/council/convene`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        })
      ).json()) as { convened: boolean; gathering?: boolean; walking?: { name: string }[] },
    API,
  );
  if (!early.convened) {
    console.log(`STILL COMING: ${(early.walking ?? []).map((w) => w.name).join(', ')}`);
    expect(early.gathering, 'the refusal says they are still gathering').toBe(true);
  } else {
    console.log('(enough had already arrived to open — acceptable, they walk fast)');
  }

  // Now give them the minutes. Each game minute steps every goto lane one
  // room; the hall must fill up rather than jump.
  const filled: number[] = [gathering!.at_board];
  for (let i = 0; i < 45; i++) {
    await tick(page, 1);
    await standInside(hall.id);
    const c = (await room(page)).council;
    if (!c) break;
    filled.push(c.at_board);
    if (c.open && c.at_board >= 2) break;
  }
  console.log(`THE HALL FILLS: ${filled.join(' → ')}`);
  expect(Math.max(...filled), 'more of them arrive on their own feet').toBeGreaterThan(filled[0]);

  // --- 4. the lord walking in opens the sitting ----------------------------
  // No chip is pressed. The client's room refresh sees a live sitting in the
  // room the lord is standing in, and convenes. The lord walks in AFTER them,
  // which is the ordinary case: they were called half an hour early.
  await standInside(hall.id);
  const structure = keep!.structure;
  const panel = page.locator('.dialogue-panel');
  await expect
    .poll(
      async () => {
        if ((await room(page)).council?.live) return true;
        // Re-enter the interior the way walking through a door does — that is
        // what drives refreshRoster, which is where handleCouncil hangs.
        if (structure) {
          await page.evaluate((id) => window.__sovereign.goto('interior', { id }), structure);
        }
        await page.waitForTimeout(3000);
        return ((await room(page)).council?.live ?? false) || (await panel.isVisible());
      },
      { timeout: 180_000, intervals: [2000] },
    )
    .toBe(true);

  await expect(panel, 'the council opens itself — no chip pressed').toBeVisible({
    timeout: 30_000,
  });
  await page.screenshot({ path: path.join(OUT, 'council-seated.png') });

  // --- 5. the rail shows the table, and the chair opens --------------------
  const cards = page.locator('.parley-rail .pr-card');
  await expect
    .poll(async () => cards.count(), { timeout: 30_000 })
    .toBeGreaterThan(1);
  console.log(`RAIL: ${await cards.count()} cards`);

  const members = await page.evaluate(
    async (api) =>
      ((await (await fetch(`${api}/api/room`)).json()) as { active_parley_members: string[] })
        .active_parley_members,
    API,
  );
  console.log(`SERVER ROSTER: ${members.length} in the sitting`);
  expect(members.length, 'the server seated a real table').toBeGreaterThan(1);

  // The opening is MECHANICAL (council_session.opening_words) — the first line
  // of a meeting is procedure, and procedure must not depend on whether a
  // small model remembers it is chairing. So it survives NO_LLM intact. It is
  // the narrator's beat, not the chair's speech (no canned voice, 2026-11-03).
  const log = (await page.locator('.dialogue-panel .dlg-log').textContent()) ?? '';
  expect(log, 'the chair calls the council to order').toContain('calls the council to order');
  if (gathering!.matter) {
    expect(log, "and opens on the county's own trouble").toContain(
      gathering!.matter.slice(0, 24),
    );
  }
  console.log(`OPENING: ${log.slice(0, 220).replace(/\s+/g, ' ')}`);

  // --- 6. adjourning introduces the table to its lord ----------------------
  const adj = await page.evaluate(
    async (api) =>
      (await (
        await fetch(`${api}/api/council/adjourn`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({}),
        })
      ).json()) as { adjourned: boolean; introduced?: number; counsel?: string },
    API,
  );
  console.log(`ADJOURNED: ${adj.counsel} (${adj.introduced} now known to the lord)`);
  expect(adj.adjourned, 'the sitting can be closed').toBe(true);
  expect(adj.introduced ?? 0, 'attendance is an introduction').toBeGreaterThan(1);

  expect(
    logs.filter((l) => /error/i.test(l) && !/favicon/i.test(l)),
    'no console errors',
  ).toEqual([]);
});
