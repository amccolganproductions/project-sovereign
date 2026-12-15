/**
 * ui_ride_gate.mjs - towns-missing B5 in a real client: the ride-and-talk
 * through the gate, and his horse in the town.
 *
 *   G  a horse ride planned to the nearest town with one companion (the
 *      planner's own calls), set out, ridden by ticks to a few minutes short of
 *      the gate; the road tier opened and a saddle talk begun. The talk's ONE
 *      turn is answered by the bench (the model is off on a bench): the real
 *      server first rides the column to the gate (/api/tick, so the arrival is
 *      the server's own and the lord stands in the town), and the turn's reply
 *      carries journey_ride {arrived, arrival} the way ride_talk_advance writes
 *      it. Shots: the talk, the gate (last line, gate narration, "Enter <town>").
 *   H  the chip pressed: the town tier, his horse beside the landing; a right
 *      click on it (the menu: Set out..., Ride home), "Set out..." pressed (the
 *      planner), the planner closed and the town re-entered (the horse again).
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_ride_gate.mjs --label ride-gate --show-ui \
 *     --backend-port 8013 --vite-port 5177
 */
import fs from 'node:fs';
import path from 'node:path';

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'ride_gate.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const g = await openGame(browser, { tag: 'gate' });
  const page = g.page;
  await page.waitForTimeout(2000);
  const tier = () => page.evaluate(() => window.__sovereign.tier());

  // --- the nearest town to the seat ---------------------------------------
  const world = await api('GET', '/api/world/overworld');
  const locs = world.locations ?? [];
  const fortLoc = locs.find((l) => l.id === info.fort);
  const px = Number(fortLoc?.x ?? 0);
  const py = Number(fortLoc?.y ?? 0);
  const towns = locs
    .filter((l) => l.type === 'Settlement')
    .sort((a, b) => Math.hypot(a.x - px, a.y - py) - Math.hypot(b.x - px, b.y - py));
  const home = info.home ?? info.fort;
  await api('GET', `/api/dev/teleport/${encodeURIComponent(home)}`);
  const opts = await api('GET', '/api/travel/plan/options');
  const comp = (opts?.companions ?? []).find((c) => !c.unavailable && !c.away) ?? (opts?.companions ?? [])[0];
  notes.companion = comp ?? null;
  let town = null;
  let conf = null;
  for (const t of towns.slice(0, 6)) {
    const body = { target_id: t.id, mode: 'horse', companions: comp ? [comp.id] : [], knights: [], guards: 0, depart: 'asap' };
    const pv = await api('POST', '/api/travel/plan/preview', body);
    if (!pv || pv.trivial || pv.ok === false) {
      log(`[gate] ${t.name}: preview ${JSON.stringify({ ok: pv?.ok, trivial: pv?.trivial })}`);
      continue;
    }
    conf = await api('POST', '/api/travel/plan/confirm', { ...body, plan_token: pv?.plan_token });
    town = t;
    break;
  }
  notes.town = town;
  write();
  if (!town) throw new Error('no town near the seat takes a planned ride');
  const muster = conf?.pending?.muster?.node;
  if (muster) {
    await api('GET', `/api/dev/teleport/${encodeURIComponent(muster)}`);
    if (comp) await fetch(`${job.backendUrl}/api/dev/place/${encodeURIComponent(comp.id)}/${encodeURIComponent(muster)}`);
  }
  const so = await api('POST', '/api/travel/set_out', {});
  notes.setOut = { ok: so?.ok, to: so?.journey?.to_name, reason: so?.reason ?? so?.detail ?? null };
  log(`[gate] set out: ${JSON.stringify(notes.setOut)}`);
  write();

  // --- ride by ticks to a few minutes short of the gate --------------------
  const status = () => api('GET', '/api/travel/status').then((s) => s?.journey ?? null);
  for (let i = 0; i < 40; i++) {
    const j = await status();
    if (!j) break;
    if (j.state === 'at_stop') {
      await api('POST', '/api/travel/continue', {}).catch(() => null);
      continue;
    }
    const left = Number(j.minutes_total ?? 0) - Number(j.minutes_done ?? 0);
    notes.left = left;
    if (left <= 25) break;
    await api('POST', '/api/tick', { minutes: Math.max(10, Math.min(240, Math.floor(left - 20))), demo_journey: false, skip_idle: true, part_of_long: false });
  }
  notes.beforeTalk = await status();
  write();

  await page.evaluate(() => {
    window.dispatchEvent(new CustomEvent('sovereign:journey'));
    return window.__sovereign.goto('road');
  });
  await waitUntil(page, () => typeof window.__sovereignRoadTalk === 'function', undefined, 60000);
  await sleep(3000);
  const talked = await page.evaluate(() => window.__sovereignRoadTalk());
  notes.talkedTo = talked;
  log(`[gate] talking to ${talked}`);
  await sleep(1500);
  await snap(g, 'G00_talk_open');

  // --- the turn that rides through the gate --------------------------------
  let served = null;
  await page.route('**/api/chat/stream', async (route) => {
    // The server's own arrival first: ride the column to the gate.
    let j = await status();
    for (let i = 0; i < 6 && j; i++) {
      await api('POST', '/api/tick', { minutes: 30, demo_journey: false, skip_idle: true, part_of_long: false });
      j = await status();
    }
    const hud = await api('GET', '/api/player/hud');
    const nav = hud?.location?.nav ?? { settlement: town.id };
    const chain = hud?.location?.chain ?? [];
    const place = chain.find((l) => ['Settlement', 'Village', 'Fortification'].includes(l.type)) ?? chain[0];
    served = {
      journeyLeft: j,
      arrival: { name: place?.name ?? town.name, nav, ride_in: !!(nav.interior || nav.room) },
    };
    const payload = {
      turn: {
        winner_name: talked,
        winner_id: comp?.id ?? null,
        speech: '(bench: the companion\'s last line on the road — the model is off on the bench)',
      },
      journey_ride: {
        minutes: 10, state: 'done', frac: 1, interrupted: false, arrived: true,
        arrival: served.arrival, events: [],
      },
    };
    await route.fulfill({
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
      body: `event: done\ndata: ${JSON.stringify(payload)}\n\n`,
    });
  });
  const sent = await page.evaluate(() => {
    const input = document.querySelector('.dlg-input, .dialogue textarea, .dialogue input[type="text"]');
    if (!input) return 'no input';
    input.value = 'How far now?';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    const btn = document.querySelector('.dlg-send');
    if (!btn) return 'no send';
    btn.click();
    return 'sent';
  });
  notes.sent = sent;
  const chipUp = await waitUntil(page, () =>
    [...document.querySelectorAll('button')].some((b) => /^\s*Enter\s/.test(b.textContent ?? '') && b.offsetParent !== null),
  undefined, 30000);
  notes.served = served;
  notes.chipUp = chipUp;
  await sleep(1200);
  notes.log = await page.evaluate(() =>
    [...document.querySelectorAll('.dlg-log > *')].map((e) => e.textContent?.trim()).filter(Boolean).slice(-5));
  notes.chips = await page.evaluate(() =>
    [...document.querySelectorAll('.dlg-chips button, .dlg-chip')].map((b) => b.textContent?.trim()));
  await snap(g, 'G01_at_the_gate');
  write();
  await page.unroute('**/api/chat/stream');

  // --- through the gate -----------------------------------------------------
  await page.evaluate(() => {
    const b = [...document.querySelectorAll('button')].find((x) => /^\s*Enter\s/.test(x.textContent ?? '') && x.offsetParent !== null);
    b?.click();
  });
  const inTown = await waitUntil(page, () => window.__sovereign.tier() === 'settlement', undefined, 90000);
  notes.inTown = inTown;
  notes.tierAfter = await tier();
  await sleep(6000);
  notes.dialogueOpenAfter = await page.evaluate(() => window.__sovereign.dialogue().isOpen);
  await snap(g, 'H00_in_town');
  const horse = () => page.evaluate(() => {
    const m = window.__sovereign.scene()?.getMeshByName('lordHorse');
    if (!m) return null;
    const c = m.getBoundingInfo().boundingBox.centerWorld;
    return { x: c.x, y: c.y, z: c.z, pickable: m.isPickable };
  });
  const h = await horse();
  notes.horse = h;
  write();
  if (!h) {
    log('[gate] NO HORSE in the town');
    return;
  }
  await page.evaluate(({ x, z }) => window.__sovereign.view(x, z, 14), h);
  await sleep(2500);
  await snap(g, 'H01_his_horse');
  const scr = await page.evaluate(({ x, y, z }) => window.__sovereign.project(x, y, z), h);
  notes.horseScreen = scr;
  notes.pickAtHorse = scr ? await page.evaluate(({ x, y }) => window.__sovereign.pickAt(x, y), scr) : null;
  if (scr) {
    await page.mouse.click(scr.x, scr.y, { button: 'right' });
    await sleep(800);
    notes.menu = await page.evaluate(() =>
      [...document.querySelectorAll('.ctx-menu *, .context-menu *')].map((e) => e.textContent?.trim()).filter(Boolean).slice(0, 12));
    await snap(g, 'H02_horse_menu');
    const clicked = await page.evaluate(() => {
      const it = [...document.querySelectorAll('.ctx-menu .ctx-item')].find((e) => /^Set out/.test(e.textContent?.trim() ?? ''));
      if (!it) return false;
      it.click();
      return true;
    });
    notes.setOutClicked = clicked;
    await sleep(4000);
    notes.plannerOpen = await page.evaluate(() => !!document.querySelector('.route-dock') &&
      getComputedStyle(document.querySelector('.route-dock')).display !== 'none');
    notes.tierPlanner = await tier();
    await snap(g, 'H03_planner');
    // Closed unplanned: back to the street, and the horse is there again.
    await page.evaluate(() => (document.querySelector('.tp-close'))?.click());
    await sleep(1000);
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id, focusPlayer: true }), town.id);
    await sleep(6000);
    notes.horseAgain = await horse();
    if (notes.horseAgain) {
      await page.evaluate(({ x, z }) => window.__sovereign.view(x, z, 14), notes.horseAgain);
      await sleep(2000);
      const s2 = await page.evaluate(({ x, y, z }) => window.__sovereign.project(x, y, z), notes.horseAgain);
      notes.pickAgain = s2 ? await page.evaluate(({ x, y }) => window.__sovereign.pickAt(x, y), s2) : null;
      await snap(g, 'H04_horse_again');
    }
  }
  write();
}
