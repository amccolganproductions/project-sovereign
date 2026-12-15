import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT, settleJourney, standAt } from './helpers';

/**
 * Sneak system probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test sneak-probe
 *
 * Exercises the whole chain: HUD toggle → hud payload + ashen player wisp;
 * server-authoritative hiding (a dev-hidden NPC leaves /api/room and their
 * wisp melts); the detected-skulker violet variant; presence cues; and the
 * wardrobe endpoint. Screenshots land in game/test/out/.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

test('sneak: toggle, wisp variants, server-side roster omission', async ({ page, request }) => {
  // Known-clean baseline: grounded (findme hides while on the road), no
  // open parley, sneak explicitly OFF (the HUD button is a relative toggle —
  // a leftover engaged state would make every click a disengage).
  await settleJourney(request);
  await request.post(`${API}/api/end-scene`).catch(() => undefined);
  await request.post(`${API}/api/player/sneak`, { data: { on: false } }).catch(() => undefined);
  // Stand INSIDE the keep: findme only rosters (interior flag) from a room;
  // a fort node boots the grounds and a foreign arrival never rosters at all.
  const hudHome = (await (await request.get(`${API}/api/player/hud`)).json()) as {
    home: { id: string };
  };
  const poi = (await (
    await request.get(`${API}/api/world/poi/${hudHome.home.id}`)
  ).json()) as { structures?: { id: string; name?: string }[] };
  const keep =
    (poi.structures ?? []).find((s) => /keep/i.test(s.name ?? '')) ?? (poi.structures ?? [])[0];
  if (keep) {
    const bld = (await (
      await request.get(`${API}/api/world/building/${keep.id}`)
    ).json()) as { rooms?: { id: string }[] };
    const rid = bld.rooms?.[0]?.id;
    if (rid) await standAt(request, rid);
  }

  const logs = collectConsole(page);
  await bootGame(page);
  await page.waitForTimeout(1200);

  // Land in the player's interior, roster live.
  await page.click('.hud-findme');
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 60_000,
  });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(OUT, 'sneak-a-before.png') });

  // Remember a co-resident for the hiding legs, then find somewhere truly
  // EMPTY to engage: a watched sneaker is refused or caught — that is the
  // mechanic, not a flake — so the toggle assertion needs an empty room.
  const preRoom = (await (await request.get(`${API}/api/room`)).json()) as {
    npcs: { id: string }[];
  };
  const victimId = preRoom.npcs[0]?.id ?? null;
  const hud0 = (await (await request.get(`${API}/api/player/hud`)).json()) as {
    location: { nav: { interior?: string } };
  };
  const structId = hud0.location?.nav?.interior;
  if (structId) {
    const bld = (await (
      await request.get(`${API}/api/world/building/${structId}`)
    ).json()) as { rooms?: { id: string; name?: string }[] };
    for (const room of (bld.rooms ?? []).slice(0, 24)) {
      await request.get(`${API}/api/dev/teleport/${room.id}`);
      const r = (await (await request.get(`${API}/api/room`)).json()) as {
        npcs: { id: string }[];
      };
      if ((r.npcs ?? []).length === 0) {
        console.log(`engaging from an empty room: ${room.name ?? room.id}`);
        break;
      }
    }
  }

  // 1. Toggle on via the HUD button: pressed styling + HUD payload agree.
  //    (May softly refuse if someone watches — or if a drama beat opened a
  //    parley with the player during the tick: you cannot skulk face to
  //    face. Close any open scene, then try.)
  let engaged = false;
  for (let attempt = 0; attempt < 3 && !engaged; attempt++) {
    await request.post(`${API}/api/end-scene`).catch(() => undefined);
    await page.click('.hud-sneak');
    // The toggle's round-trip can run several seconds (senses pass over the
    // room) — poll rather than race it, or a retry's own toggle flips the
    // first one straight back off.
    for (let w = 0; w < 8 && !engaged; w++) {
      await page.waitForTimeout(1000);
      const hud = (await (await request.get(`${API}/api/player/hud`)).json()) as {
        sneaking?: boolean;
      };
      engaged = hud.sneaking === true;
    }
    if (!engaged) console.log(`sneak toggle attempt ${attempt + 1} refused — waiting`);
  }
  if (!engaged) {
    // Being refused while watched is a real mechanic, not a bug — but the
    // legs below still deserve their run. Force the state via the dev hook
    // (the click path was exercised above; toggle-off exercises it again).
    const hudP = (await (await request.get(`${API}/api/player/hud`)).json()) as {
      player: { id: string };
    };
    console.log('watched wherever we stand — forcing sneak via the dev hook');
    await request.get(`${API}/api/dev/sneak/${hudP.player.id}/on`);
    await page.waitForTimeout(1500); // no tick here: a senses pass would catch us
  }
  const hud1 = (await (await request.get(`${API}/api/player/hud`)).json()) as {
    sneaking?: boolean;
  };
  expect(hud1.sneaking, 'hud reports sneaking').toBe(true);
  await expect(page.locator('.hud-sneak')).toHaveClass(/hud-sneak-on/);

  // 2. The player's silhouette takes the skulk look. A flame-form wisp swaps
  //    its core to the ashen material; the ghost-figure player (post-ghost
  //    epic) keeps the retired core untouched — there the feed line is the
  //    stable user-visible signal.
  const mat = await page.evaluate(
    () => window.__sovereign.meshes().find((m) => m.name === 'wisp:player:core')?.material ?? '',
  );
  const feedText = await page.locator('body').innerText();
  console.log(`player core material while sneaking: ${mat}`);
  expect(
    mat.toLowerCase().includes('8fa3c8') || /draw into the quiet places/i.test(feedText),
    'ashen core (flame form) or the skulk feed line (figure form)',
  ).toBe(true);
  await page.screenshot({ path: path.join(OUT, 'sneak-b-player-on.png') });

  // 3. Room payload: player flagged, entry reactions suppressed by design.
  //    (Fetched BEFORE conjuring a witness — a fresh arrival's senses can
  //    catch the skulker and break the sneak.)
  const room1 = (await (await request.get(`${API}/api/room`)).json()) as {
    player: { sneaking?: boolean };
    npcs: { id: string; name: string }[];
    adjacent_presence?: { room_id: string; cue: string; odd: boolean }[];
  };
  expect(room1.player.sneaking, 'room payload flags sneaking player').toBe(true);
  console.log(
    `adjacent presence cues: ${JSON.stringify(room1.adjacent_presence ?? [])} | ` +
      `${room1.npcs.length} visible in room`,
  );

  // The night hall is empty — conjure the daytime witness back for the
  // hiding legs (the justice epic's smoke hook: co-locate + materialize).
  // Their arrival may catch the player; fine — these legs test the VICTIM.
  if (victimId) {
    await request.get(`${API}/api/dev/bring/${victimId}`);
    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(1500);
  }
  const roomV = (await (await request.get(`${API}/api/room`)).json()) as {
    npcs: { id: string; name: string }[];
  };

  // 4. Server-authoritative hiding: force an NPC hidden via the dev hook —
  //    /api/room omits them and their wisp melts on the next poll.
  const victim = roomV.npcs.find((n) => n.id === victimId) ?? roomV.npcs[0];
  if (victim) {
    await request.get(`${API}/api/dev/sneak/${victim.id}/on`);
    const room2 = (await (await request.get(`${API}/api/room`)).json()) as {
      npcs: { id: string }[];
    };
    expect(
      room2.npcs.map((n) => n.id),
      'hidden NPC omitted from /api/room',
    ).not.toContain(victim.id);
    await page.evaluate(() => window.__sovereign.tick(1)); // sovereign:time → re-poll
    // Departure is choreography now (walk to the door, then the figure's
    // dissolve) — poll up to 15s rather than trust a fixed debounce.
    let stillThere = true;
    for (let w = 0; w < 15 && stillThere; w++) {
      await page.waitForTimeout(1000);
      stillThere = await page.evaluate(
        (id) => window.__sovereign.meshes().some((m) => m.name === `wisp:live:${id}:core`),
        victim.id,
      );
    }
    expect(stillThere, 'hidden NPC wisp melted').toBe(false);
    await page.screenshot({ path: path.join(OUT, 'sneak-c-npc-hidden.png') });

    // 5. Detected: back in the roster; a flame-form skulker wears the violet
    //    core, a figure-form one keeps the retired core (presence is the
    //    assertable part there).
    await request.get(`${API}/api/dev/sneak/${victim.id}/detected`);
    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(2400);
    const vmat = await page.evaluate(
      (id) =>
        window.__sovereign.meshes().find((m) => m.name === `wisp:live:${id}:core`)?.material ?? '',
      victim.id,
    );
    console.log(`detected skulker material: ${vmat}`);
    expect(vmat, 'detected skulker back in the scene').not.toBe('');
    if (!vmat.toLowerCase().includes('f6f0de')) {
      expect(vmat.toLowerCase()).toContain('9b7fd4'); // flame-form violet
    }
    await page.screenshot({ path: path.join(OUT, 'sneak-d-npc-detected.png') });
    await request.get(`${API}/api/dev/sneak/${victim.id}/off`);
  } else {
    console.log('no NPC co-present to hide — hiding leg skipped');
  }

  // 6. Toggle off restores the button and the ivory flame.
  await page.click('.hud-sneak');
  await page.waitForTimeout(900);
  await expect(page.locator('.hud-sneak')).not.toHaveClass(/hud-sneak-on/);
  const matOff = await page.evaluate(
    () => window.__sovereign.meshes().find((m) => m.name === 'wisp:player:core')?.material ?? '',
  );
  expect(matOff.toLowerCase()).toContain('f6f0de');
  await page.screenshot({ path: path.join(OUT, 'sneak-e-off.png') });

  // 7. Long waits break sneak server-side and the HUD follows.
  await page.click('.hud-sneak');
  await page.waitForTimeout(900);
  await page.evaluate(() => window.__sovereign.tick(240));
  await page.waitForTimeout(1500);
  const hud2 = (await (await request.get(`${API}/api/player/hud`)).json()) as {
    sneaking?: boolean;
  };
  expect(hud2.sneaking, 'a four-hour wait stands you up straight').toBe(false);
  await expect(page.locator('.hud-sneak')).not.toHaveClass(/hud-sneak-on/);

  // 8. The wardrobe (clothes-values phase 2): the player's own garments, by
  //    reach. Undress and dress again round-trip what he wears.
  const wd = (await (await request.get(`${API}/api/wardrobe`)).json()) as {
    ok: boolean;
    worn: Record<string, string>;
    items: { item_id: string }[];
  };
  expect(wd.ok).toBe(true);
  expect(wd.items.length).toBeGreaterThanOrEqual(Object.keys(wd.worn).length);
  const off = await request.post(`${API}/api/wardrobe/undress`, { data: {} });
  console.log(`undress: HTTP ${off.status()}`);
  if (off.ok()) {
    const back = await request.post(`${API}/api/wardrobe/redress`, { data: {} });
    expect(back.ok()).toBe(true);
    const again = (await back.json()) as { worn: Record<string, string> };
    expect(again.worn).toEqual(wd.worn);
  }

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'))) {
    console.log(' ', l);
  }
});
