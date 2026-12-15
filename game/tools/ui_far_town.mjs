/**
 * ui_far_town.mjs - Living Towns, the far towns in a real client (11-10):
 *   B  the lord stood in a far town nobody has built (the bench's own teleport,
 *      as its town scenes stand him) and the settlement page opened on it;
 *   A  a ride planned to another far, unbuilt town and set out (the planner's
 *      own calls, then what MusterPanel.setOut does), the journey bar's Ride on
 *      clicked, the "road ahead" line watched, Halt pressed halfway and Ride on
 *      again, the pause menu opened mid-raise, the ride run to arrival;
 *   C  the seat town's market on its market day at 14:00, at UI scale 1 and 2:
 *      the market's souls, their labels, a hover and a right click on one.
 * Driven by look_bench (staging home):
 *   backend/.venv/Scripts/python.exe game/tools/look_bench.py --state wait-turning \
 *     --script game/tools/ui_far_town.mjs --label far-town --show-ui \
 *     --backend-port 8011 --vite-port 5175
 */
import fs from 'node:fs';
import path from 'node:path';

const HEAD = '.journey-bar .jb-head';

function crc32(str) {
  let c;
  let crc = 0xffffffff;
  const bytes = Buffer.from(str, 'utf8');
  for (const b of bytes) {
    c = (crc ^ b) & 0xff;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crc = (crc >>> 8) ^ c;
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/** schedule_model._is_market_day, in JS. */
function isMarketDay(sid, ymd) {
  const wd = Math.floor(((crc32(`mkt|${sid}`) % 100000) / 100000) * 7);
  const [y, m, d] = ymd.split('-').map(Number);
  const ordinal = Math.round(Date.UTC(y, m - 1, d) / 86400000) + 719163;
  return ordinal % 7 === wd;
}

export async function run(ctx) {
  const { browser, openGame, snap, api, job, log, sleep, waitUntil, info } = ctx;
  const notes = {};
  const write = () => {
    try {
      fs.writeFileSync(path.join(job.outDir, 'far_town.json'), JSON.stringify(notes, null, 2));
    } catch { /* none */ }
  };
  const g = await openGame(browser, { tag: 'far' });
  await g.page.waitForTimeout(2000);
  const page = g.page;
  const tier = () => page.evaluate(() => window.__sovereign.tier());
  const head = () => page.evaluate((s) => document.querySelector(s)?.textContent ?? null, HEAD);
  const feed = () => page.evaluate(() =>
    [...document.querySelectorAll('.events-feed *')].map((e) => e.textContent?.trim()).filter(Boolean).slice(-8));
  const barButtons = () => page.evaluate(() =>
    [...document.querySelectorAll('.journey-bar .jb-btn')].map((b) => b.textContent?.trim()));
  const clickBar = (text) => page.evaluate((t) => {
    const b = [...document.querySelectorAll('.journey-bar .jb-btn')].find((x) => (x.textContent ?? '').includes(t));
    if (b) b.click();
    return !!b;
  }, text);

  // --- the far, unbuilt towns, nearest the seat first ---------------------
  const hud = await api('GET', '/api/player/hud');
  const nav = hud?.location?.nav ?? {};
  const world = await api('GET', '/api/world/overworld');
  const locs = world.locations ?? [];
  // Distances from the seat itself (the HUD's nav is not always there).
  const fortLoc = locs.find((l) => l.id === info.fort);
  const px = Number(fortLoc?.x ?? nav.x ?? 0);
  const py = Number(fortLoc?.y ?? nav.y ?? 0);
  notes.from = { fort: !!fortLoc, px, py };
  const types = {};
  for (const l of locs) types[l.type] = (types[l.type] ?? 0) + 1;
  notes.types = types;
  notes.sample = locs.filter((l) => /Settlement|Town|City|Village/.test(l.type)).slice(0, 3);
  const setts = locs
    .filter((l) => l.type === 'Settlement' || l.type === 'Town')
    .sort((a, b) => Math.hypot(a.x - px, a.y - py) - Math.hypot(b.x - px, b.y - py));
  const unbuilt = [];
  const built = [];
  for (const s of setts.slice(0, 80)) {
    let p;
    try { p = await api('GET', `/api/world/settlement/${encodeURIComponent(s.id)}`); } catch (e) { continue; }
    const n = (p?.structures ?? []).length;
    const kind = p?.layout?.kind ?? p?.settlement?.kind ?? null;
    (n === 0 ? unbuilt : built).push({ id: s.id, name: s.name, type: s.type, kind, n,
      d: Math.round(Math.hypot(s.x - px, s.y - py)) });
    const wantCity = !!process.env.FT_A_CITY && !unbuilt.some((u) => / City$/.test(u.name));
    if (unbuilt.length >= 4 && built.length >= 1 && !wantCity) break;
  }
  notes.unbuilt = unbuilt;
  notes.built = built;
  log(`[far] unbuilt ${JSON.stringify(unbuilt)} built ${JSON.stringify(built)}`);
  write();
  if (unbuilt.length < 2) throw new Error('fewer than two unbuilt towns near the seat');
  // FT_A_CITY=1: ride to the nearest unbuilt CITY (a minute and more of raise:
  // room to Halt halfway and open the pause menu mid-raise).
  const cityA = process.env.FT_A_CITY ? unbuilt.find((u) => / City$/.test(u.name)) : null;
  const townA = cityA ?? unbuilt[0];
  const townB = unbuilt.find((u) => u !== townA && / Town$/.test(u.name)) ?? unbuilt[1];

  // ======================= B: standing in an unraised town ================
  if (!process.env.FT_SKIP_B) {
    const out = { town: townB };
    await snap(g, 'B00_before');
    out.teleport = await api('GET', `/api/dev/teleport/${encodeURIComponent(townB.id)}`).catch((e) => String(e));
    const t0 = Date.now();
    await page.evaluate((id) => { window.__bGoto = window.__sovereign.goto('settlement', { id }).then(() => 'ok', (e) => String(e)); }, townB.id);
    await sleep(1500);
    await snap(g, 'B01_raising_1s');
    await sleep(2500);
    out.feedAt4s = await feed();
    await snap(g, 'B02_raising_4s');
    await sleep(5000);
    out.tierAt9s = await tier();
    await snap(g, 'B03_raising_9s');
    const ok = await waitUntil(page, () => window.__sovereign.tier() === 'settlement', undefined, 240000);
    out.gotoResult = await page.evaluate(() => window.__bGoto);
    out.secondsToTier = (Date.now() - t0) / 1000;
    out.reachedTier = ok;
    await g.quiet(1500, 30000);
    await sleep(4000);
    const p = await api('GET', `/api/world/settlement/${encodeURIComponent(townB.id)}`);
    out.structuresAfter = (p?.structures ?? []).length;
    out.buildingsAfter = (p?.layout?.buildings ?? []).length;
    out.feed = await feed();
    await snap(g, 'B04_drawn');
    // leaving and coming straight back
    const t1 = Date.now();
    await page.evaluate(() => window.__sovereign.goto('overworld', {}));
    await sleep(2000);
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), townB.id);
    out.secondsBackIn = (Date.now() - t1) / 1000;
    await g.quiet(1500, 30000);
    await sleep(3000);
    await snap(g, 'B05_back_in');
    notes.B = out;
    write();
  }

  // ======================= A: the journey to a far town ====================
  {
    const out = { town: townA, heads: [] };
    const home = info.home ?? info.fort;
    await api('GET', `/api/dev/teleport/${encodeURIComponent(home)}`);
    await page.evaluate(() => window.__sovereign.goto('overworld', {}));
    await sleep(2500);
    const body = { target_id: townA.id, mode: 'horse', companions: [], knights: [], guards: 0, depart: 'asap' };
    const pv = await api('POST', '/api/travel/plan/preview', body);
    out.preview = { ok: pv?.ok, trivial: pv?.trivial, days: pv?.days ?? pv?.summary?.days ?? null };
    const conf = await api('POST', '/api/travel/plan/confirm', { ...body, plan_token: pv?.plan_token });
    const muster = conf?.pending?.muster?.node;
    if (muster) await api('GET', `/api/dev/teleport/${encodeURIComponent(muster)}`);
    const so = await api('POST', '/api/travel/set_out', {});
    out.setOut = { ok: so?.ok, to: so?.journey?.to_name, days: so?.journey?.days };
    // What MusterPanel.setOut does once the server says go.
    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
      window.dispatchEvent(new CustomEvent('sovereign:journey'));
      return window.__sovereign.goto('overworld');
    });
    out.barUp = await waitUntil(page, () => {
      const jb = document.querySelector('.journey-bar');
      return !!jb && getComputedStyle(jb).display !== 'none'
        && [...jb.querySelectorAll('.jb-btn')].some((b) => (b.textContent ?? '').includes('Ride on'));
    }, undefined, 30000);
    await sleep(1500);
    await snap(g, 'A00_set_out');
    // Ride on: the raise runs first.
    await clickBar('Ride on');
    const t0 = Date.now();
    let lastHead = null;
    let shots = 0;
    let halted = false;
    let paused = false;
    const record = async () => {
      const h = await head();
      if (h !== lastHead) {
        out.heads.push({ t: +((Date.now() - t0) / 1000).toFixed(1), head: h, buttons: await barButtons() });
        lastHead = h;
        return true;
      }
      return false;
    };
    let raiseSeen = false;
    while (Date.now() - t0 < 240000) {
      const changed = await record();
      const h = lastHead ?? '';
      const raising = h.includes('the road ahead');
      if (raising) raiseSeen = true;
      if (changed && raising && shots < 6) {
        shots += 1;
        await snap(g, `A0${shots}_raise`);
      }
      // Halt halfway: once a percentage has shown twice.
      const pcts = out.heads.filter((x) => /\d+%/.test(x.head ?? '')).length;
      if (!halted && pcts >= 2) {
        halted = true;
        await clickBar('Halt');
        const ok = await waitUntil(page, () =>
          [...document.querySelectorAll('.journey-bar .jb-btn')].some((b) => (b.textContent ?? '').includes('Ride on')),
        undefined, 30000);
        await record();
        out.halt = { backToRideOn: ok, after: (Date.now() - t0) / 1000, tick: await api('GET', '/api/travel/status').then((s) => s?.journey?.minutes_done) };
        await snap(g, 'A10_halted');
        await clickBar('Ride on');
        out.halt.resumedAt = (Date.now() - t0) / 1000;
        continue;
      }
      // The pause menu, mid-raise, after the resume.
      if (halted && !paused && raising && !process.env.FT_NO_PAUSE) {
        paused = true;
        await page.keyboard.press('Escape');
        await sleep(1200);
        out.pause = { menuShown: await page.evaluate(() => {
          const m = document.querySelector('#menu');
          return !!m && getComputedStyle(m).display !== 'none' && m.getBoundingClientRect().height > 0;
        }) };
        await snap(g, 'A11_pause_mid_raise');
        await sleep(3500);
        await record();
        out.pause.headAfter = lastHead;
        await page.keyboard.press('Escape');
        await sleep(800);
      }
      if (halted && raising && out.halt) out.halt.raiseShownAgain = true;
      const resumeWaited = !out.halt || out.halt.raiseShownAgain
        || (Date.now() - t0) / 1000 - out.halt.resumedAt > 12;
      if (raiseSeen && !raising && resumeWaited) break;
      if (!raiseSeen && Date.now() - t0 > 20000) break;
      await sleep(200);
    }
    out.raiseSeconds = (Date.now() - t0) / 1000;
    const after = await api('GET', `/api/world/settlement/${encodeURIComponent(townA.id)}`);
    out.structuresAfterRaise = (after?.structures ?? []).length;
    notes.A = out;
    write();
    // The ride itself: night halts retired through, events answered.
    let midShot = false;
    const tr = Date.now();
    while (Date.now() - tr < 600000) {
      await record();
      const t = await tier();
      const barShown = await page.evaluate(() => {
        const jb = document.querySelector('.journey-bar');
        return !!jb && getComputedStyle(jb).display !== 'none';
      });
      if (t === 'settlement' && !barShown) break;
      if (!midShot && (lastHead ?? '').includes('day 2')) {
        midShot = true;
        await snap(g, 'A20_mid_ride');
      }
      const chip = await page.evaluate(() => {
        const d = document.querySelector('.dialogue-panel');
        if (!d || getComputedStyle(d).display === 'none') return null;
        const chips = [...d.querySelectorAll('.dlg-chip')];
        const pick = chips.find((c) => /Retire/.test(c.textContent ?? ''))
          ?? chips.find((c) => !/Speak|Go inside|Sit by the fire/.test(c.textContent ?? ''));
        if (!pick) return null;
        const txt = pick.textContent?.trim();
        pick.click();
        return txt;
      });
      if (chip) {
        (out.chips ??= []).push(chip);
        if (!midShot) { midShot = true; await snap(g, 'A20_mid_ride_halt'); }
      } else {
        const btns = await barButtons();
        if (barShown && btns.some((b) => b.includes('Ride on'))) {
          await sleep(1500);
          const again = await barButtons();
          if (again.some((b) => b.includes('Ride on'))) {
            (out.rideOnClicks ??= []).push(lastHead);
            await clickBar('Ride on');
          }
        } else if (barShown && btns.some((b) => b.includes('Face what waits'))) {
          await clickBar('Face what waits');
        } else if (barShown && btns.some((b) => b.includes('The evening'))) {
          await clickBar('The evening');
        }
      }
      await sleep(700);
    }
    out.rideSeconds = (Date.now() - tr) / 1000;
    out.arrivedTier = await tier();
    out.status = await api('GET', '/api/travel/status').then((s) => s?.journey ?? null);
    out.presence = await api('GET', `/api/player/presence?node=${encodeURIComponent(townA.id)}`).catch((e) => String(e));
    await g.quiet(1500, 30000);
    await sleep(5000);
    out.clock = await api('GET', '/api/player/hud').then((h) => h?.time ?? h?.clock ?? null).catch(() => null);
    out.feed = await feed();
    await snap(g, 'A30_arrived');
    await page.evaluate(() => window.__sovereign.view?.(0, 0, 140));
    await sleep(2500);
    await snap(g, 'A31_arrived_wide');
    const life = await api('GET', `/api/world/settlement/${encodeURIComponent(townA.id)}/life`).catch(() => null);
    out.lifePeople = (life?.people ?? []).length;
    const arr = await api('GET', `/api/world/settlement/${encodeURIComponent(townA.id)}`).catch(() => null);
    out.structuresAtArrival = (arr?.structures ?? []).length;
    out.titledAtArrival = (arr?.layout?.buildings ?? []).filter((b) => String(b.title ?? '').trim()).length;
    out.drawn = await page.evaluate(() => {
      const sc = window.__sovereign.scene();
      return { meshes: sc?.meshes?.length ?? 0,
        life: (sc?.meshes ?? []).filter((m) => m.metadata?.lifeNpc).length,
        banner: document.querySelector('.banner, .tier-banner, [class*="banner"]')?.textContent?.trim().slice(0, 120) ?? null };
    });
    out.pageErrors = ctx.consoleLines.filter((l) => /\[pageerror\]|\[error\]/.test(l) && !/Outdated Optimize/.test(l)).slice(-20);
    notes.A = out;
    write();
  }
  await g.context.close();

  // ======================= C: the seat town's stall sellers ==============
  if (!process.env.FT_SKIP_C) {
    const out = {};
    const seat = built[0];
    out.seat = seat;
    // to the seat town's market day, 14:00
    let st = await api('POST', '/api/tick', { minutes: 1, demo_journey: false, skip_idle: true, part_of_long: false });
    const dateOf = (t) => {
      const d = t?.date_iso ?? t?.iso_date ?? null;
      return d;
    };
    out.firstTick = { date: st?.date, time: st?.time, keys: Object.keys(st ?? {}).slice(0, 40) };
    let gs = await api('GET', '/api/player/hud');
    out.hudKeys = Object.keys(gs ?? {});
    notes.C = out;
    write();
    // the ISO date: the tick payload's, else the calendar's
    let iso = dateOf(st);
    let calMinute = null;
    try {
      const cal = await api('GET', '/api/calendar');
      iso = iso ?? cal?.today?.iso ?? null;
      calMinute = typeof cal?.today?.minute === 'number' ? cal.today.minute % 1440 : null;
      out.calToday = cal?.today ?? null;
    } catch (e) { out.calErr = String(e); }
    out.iso0 = iso;
    let days = 0;
    if (iso && /^\d{4}-\d{2}-\d{2}/.test(iso)) {
      while (!isMarketDay(seat.id, iso.slice(0, 10)) && days < 7) {
        const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
        const nd = new Date(Date.UTC(y, m - 1, d + 1));
        iso = nd.toISOString().slice(0, 10);
        days += 1;
      }
    }
    out.marketDayIn = days;
    out.marketIso = iso;
    // minutes to that day's 14:00
    const [hh, mm] = String(st?.time ?? '00:00').split(':').map((v) => parseInt(v, 10));
    let pm = /PM/i.test(String(st?.time)) && hh < 12 ? 12 : 0;
    if (/AM/i.test(String(st?.time)) && hh === 12) pm = -12;
    const now = calMinute ?? (hh + pm) * 60 + (mm || 0);
    let need = days * 1440 + (14 * 60 - now);
    if (need < 0) need += 7 * 1440;  // (never: the day itself is past 14:00 only when days==0)
    out.minutesToTick = need;
    while (need > 0) {
      const m = Math.min(720, need);
      st = await api('POST', '/api/tick', { minutes: m, demo_journey: false, skip_idle: true, part_of_long: false });
      need -= m;
    }
    out.clock = { date: st?.date, time: st?.time };
    await api('GET', `/api/dev/teleport/${encodeURIComponent(seat.id)}`);
    const life = await api('GET', `/api/world/settlement/${encodeURIComponent(seat.id)}/life`);
    const people = life?.people ?? [];
    const acts = {};
    for (const p of people) acts[p.activity] = (acts[p.activity] ?? 0) + 1;
    out.lifeActs = acts;
    const sp = await api('GET', `/api/world/settlement/${encodeURIComponent(seat.id)}`);
    const mkt = (sp?.layout?.buildings ?? []).find((b) => /market/i.test(b.name ?? ''));
    out.market = mkt ? { name: mkt.name, x: mkt.x, z: mkt.z, w: mkt.w, l: mkt.l } : null;
    notes.C = out;
    write();
    for (const scale of [1, 2]) {
      const settings = { ...job.settings, uiScale: scale };
      // The applied scale is capped at innerWidth/1280: a true 2x needs 2560 wide.
      const [w0, h0] = [job.width, job.height];
      if (scale === 2) [job.width, job.height] = [2560, 1440];
      const gc = await openGame(browser, { settings, tag: `c${scale}` });
      [job.width, job.height] = [w0, h0];
      await gc.page.waitForTimeout(1500);
      await gc.page.evaluate((id) => window.__sovereign.goto('settlement', { id, focusPlayer: false }), seat.id);
      await gc.quiet(1500, 30000);
      await sleep(9000);   // the souls walk out of their doors to their spots
      if (mkt) await gc.page.evaluate(([x, z]) => window.__sovereign.view(x, z, 28), [mkt.x, mkt.z]);
      await sleep(3000);
      await snap(gc, `C${scale}0_market`);
      if (mkt) await gc.page.evaluate(([x, z]) => window.__sovereign.view(x, z, 14), [mkt.x, mkt.z]);
      await sleep(3000);
      await snap(gc, `C${scale}1_market_close`);
      // the market's souls: where they stand, where they are on screen, and
      // whether a pick at that point finds them
      const probe = await gc.page.evaluate(() => {
        const sc = window.__sovereign.scene();
        const canvas = sc.getEngine().getRenderingCanvas();
        const rw = sc.getEngine().getRenderWidth();
        const k = canvas.clientWidth / rw;
        const rows = [];
        const seen = new Set();
        for (const m of sc.meshes) {
          const md = m.metadata?.lifeNpc;
          if (!md || seen.has(md.id) || !m.isEnabled() || !m.isVisible) continue;
          seen.add(md.id);
          const bb = m.getBoundingInfo().boundingBox.centerWorld;
          const pr = window.__sovereign.project(bb.x, bb.y, bb.z);
          if (!pr) continue;
          const sx = pr.x * k;
          const sy = pr.y * k;
          const onScreen = sx > 0 && sy > 0 && sx < canvas.clientWidth && sy < canvas.clientHeight;
          const pick = onScreen ? window.__sovereign.pickAt(sx, sy) : null;
          rows.push({ id: md.id, act: md.activity, name: md.name, x: +bb.x.toFixed(2), z: +bb.z.toFixed(2),
            sx: Math.round(sx), sy: Math.round(sy), onScreen, pickCid: pick?.cid ?? null });
        }
        return { k, rows, zoom: getComputedStyle(document.querySelector('#ui')).zoom };
      });
      const market = probe.rows.filter((r) => /market/i.test(r.act ?? '') && r.onScreen);
      const target = market.find((r) => r.pickCid === r.id) ?? market[0] ?? probe.rows.find((r) => r.onScreen);
      const res = { zoom: probe.zoom, k: probe.k, onScreen: probe.rows.filter((r) => r.onScreen).length,
        market: market.length, marketPickHits: market.filter((r) => r.pickCid === r.id).length, target };
      if (target) {
        await gc.page.mouse.move(target.sx, target.sy);
        await sleep(1200);
        res.hover = await gc.page.evaluate(() => {
          const els = [...document.querySelectorAll('.hover-label, .hover-tip, [class*="hover"]')]
            .filter((e) => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0);
          return els.slice(0, 3).map((e) => { const r = e.getBoundingClientRect(); return { cls: e.className, x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), text: e.textContent?.trim().slice(0, 80) }; });
        });
        await snap(gc, `C${scale}2_hover`, { target });
        await gc.page.mouse.click(target.sx, target.sy, { button: 'right' });
        await sleep(1200);
        res.menu = await gc.page.evaluate(() => {
          const m = document.querySelector('.ctx-menu');
          if (!m || getComputedStyle(m).display === 'none') return null;
          const r = m.getBoundingClientRect();
          return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), text: m.textContent?.trim().slice(0, 160) };
        });
        await snap(gc, `C${scale}3_rightclick`, { target });
        await gc.page.keyboard.press('Escape');
      }
      res.rows = probe.rows.filter((r) => /market/i.test(r.act ?? ''));
      out[`scale${scale}`] = res;
      notes.C = out;
      write();
      await gc.context.close();
    }
  }
  notes.console = ctx.consoleLines.filter((l) => /error|raise|journey|settlement\]/i.test(l)).slice(-80);
  write();
}
