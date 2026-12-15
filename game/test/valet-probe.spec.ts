import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT, settleJourney } from './helpers';

/**
 * Valet probe (page/valet epic) — the page as body servant, driven through
 * the real UI. Run explicitly with:
 *   $env:PROBE='1'; npx playwright test valet-probe
 *
 * 1. THE CORNER  — the shadowing page stands at a corner post in the
 *                  player's room (the harness hook), apart from the player.
 * 2. THE MENU    — right-click offers the valet commands beside the
 *                  errands; leave till the morrow lands server-side, wears
 *                  the HUD chip, and Attend me recalls him.
 * 3. THE MORNING — a night's sleep in the lord's own bed ends with the
 *                  page's entrance (washing water, the scripted good-
 *                  morrow under NO_LLM) and "Help me dress" opens the
 *                  wardrobe from the bedchamber.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

/** Tick until the game clock reads hh:mm (never spins more than a day). */
async function tickTo(page: import('@playwright/test').Page, hh: number, mm: number) {
  await page.evaluate(
    async ({ api, hh, mm }) => {
      const post = (p: string, body: unknown) =>
        fetch(api + p, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
      const t = await (await post('/api/tick', { minutes: 1 })).json();
      const [ch, cm] = (t.time as string).split(':').map(Number);
      const delta = (hh * 60 + mm - (ch * 60 + cm) + 1440) % 1440;
      if (delta) await post('/api/tick', { minutes: delta });
    },
    { api: API, hh, mm },
  );
}

test('valet: the corner post, the commands, the chip', async ({ page, request }) => {
  test.setTimeout(300_000);
  await settleJourney(request);
  // The once-ever introduction is its own test (below); keep it out of the
  // corner/menu scenario's way — and SWEEP whatever standing business an
  // earlier spec left on the page (a finished fetch's report, a meal call
  // staged mid-errand): this scenario asserts the page AT HEEL.
  await request.post(`${API}/api/dev/valet/intro`, {
    data: { done: true, sweep: true },
  });
  const logs = collectConsole(page);
  await bootGame(page);

  const setup = await page.evaluate(async (api) => {
    const st = await (await fetch(`${api}/api/page/state`)).json();
    if (!st.page) return null;
    return { pageCid: st.page.cid as string, pageName: st.page.name as string };
  }, API);
  expect(setup, 'the lord keeps a page (the boot backfill ran)').not.toBeNull();
  console.log(`PAGE: ${setup!.pageName}`);

  // The page may legitimately be mid-hunt when an earlier spec's last
  // errand is still walking — and a FINISHED errand walks its report up to
  // the lord, re-opening a parley from its staged beat until delivered.
  // Drain all of it BEFORE moving anyone: the staged beat targets the room
  // the player stands in NOW, so deliver any walk-in here, close it, tick —
  // until he is attending with nothing pending.
  let drain = { state: '', pending: true };
  for (let i = 0; i < 20; i++) {
    drain = await page.evaluate(async (api) => {
      const st = await (await fetch(`${api}/api/page/state`)).json();
      return { state: st.state as string, pending: !!st.morning_pending };
    }, API);
    if (drain.state === 'attending' && !drain.pending) break;
    const why = await page.evaluate(
      async (api) => (await (await fetch(`${api}/api/dev/valet/engagement`)).json()),
      API,
    );
    console.log(`draining the page's business: ${JSON.stringify(drain)} why=${JSON.stringify(why)}`);
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/room`).catch(() => undefined); // deliver any staged walk-in
      await fetch(`${api}/api/parley/leave`, { method: 'POST' }).catch(() => undefined);
      await fetch(`${api}/api/tick`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ minutes: 5 }),
      });
    }, API);
    await page.waitForTimeout(400);
  }
  expect(drain.state, 'the page returns to attendance').toBe('attending');
  expect(drain.pending, 'no walk-in still owed').toBe(false);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(600);

  // A quiet afternoon hour (the solar, not the packed hall), the player
  // standing where the page attends.
  await tickTo(page, 13, 10);
  const keep = await page.evaluate(
    async ({ api, cid }) => {
      const where = await (await fetch(`${api}/api/character/${cid}/room`)).json();
      await fetch(`${api}/api/dev/teleport/${where.room_id}`);
      await fetch(`${api}/api/tick`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ minutes: 2 }),
      });
      return where.structure_id as string;
    },
    { api: API, cid: setup!.pageCid },
  );
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
  await page.waitForTimeout(4500);

  // --- 1. THE CORNER -------------------------------------------------------

  const roster = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const me = (
      r.npcs as { id: string; serves_you?: boolean; page_state?: string; in_attendance?: boolean }[]
    ).find((n) => n.serves_you);
    return me ? { state: me.page_state, attending: me.in_attendance } : null;
  }, API);
  console.log(`ROSTER: ${JSON.stringify(roster)}`);
  expect(roster, 'the page shadows the lord into the room').not.toBeNull();
  expect(roster!.state, 'the roster carries the duty state').toBe('attending');

  let cornered = false;
  for (let i = 0; i < 6 && !cornered; i++) {
    cornered = await page.evaluate(
      (cid) => window.__sovereignPageCorner?.(cid) === true,
      setup!.pageCid,
    );
    if (!cornered) {
      await page.evaluate(async (api) => {
        await fetch(`${api}/api/tick`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes: 1 }),
        });
      }, API);
      await page.waitForTimeout(1200);
    }
  }
  await page.screenshot({ path: path.join(OUT, 'valet-corner.png') });
  expect(cornered, 'the page settles at a corner post').toBe(true);
  const gap = await page.evaluate((cid) => window.__sovereign.follow.gap(cid), setup!.pageCid);
  console.log(`CORNER GAP: ${gap}`);
  expect(gap, 'the corner stands apart from the player').toBeGreaterThanOrEqual(1.0);

  // --- 2. THE MENU ----------------------------------------------------------
  let menuOn: string | null = null;
  for (let attempt = 0; attempt < 8 && menuOn !== setup!.pageName; attempt++) {
    await page.keyboard.press('Escape');
    await page.waitForTimeout(300);
    if (attempt > 0) {
      await page.evaluate(
        (m) => window.__sovereign.follow.start(m.pageCid, m.pageName),
        setup!,
      );
      await page.waitForTimeout(2000);
      await page.evaluate(() => window.__sovereign.follow.stop());
    }
    const spot = await page.evaluate((cid) => {
      const pos = window.__sovereign.follow.screenOf(cid);
      if (!pos) return null;
      for (let r = 0; r <= 48; r += 6) {
        for (const [ux, uy] of [
          [0, 0], [0, -1], [0, 1], [1, 0], [-1, 0],
          [1, -1], [-1, -1], [1, 1], [-1, 1],
        ]) {
          const x = pos.x + ux * r;
          const y = pos.y + uy * r;
          if (x < 2 || y < 2 || x > 1278 || y > 718) continue;
          const hit = window.__sovereign.pickAt(x, y);
          if (hit?.cid === cid) return { x, y };
        }
      }
      return null;
    }, setup!.pageCid);
    if (!spot) {
      await page.waitForTimeout(700);
      continue;
    }
    await page.mouse.move(spot.x, spot.y);
    await page.mouse.down({ button: 'right' });
    await page.mouse.up({ button: 'right' });
    await page.waitForTimeout(550);
    menuOn = await page.evaluate(
      () => document.querySelector('.ctx-menu .ctx-title')?.textContent ?? null,
    );
    console.log(`menu try ${attempt}: ${menuOn}`);
  }
  await page.screenshot({ path: path.join(OUT, 'valet-menu.png') });
  expect(menuOn, 'the menu opened on the page').toBe(setup!.pageName);
  await expect(page.locator('.ctx-menu >> text=Send to fetch someone…')).toBeVisible();
  await expect(page.locator('.ctx-menu >> text=Bid them wait here')).toBeVisible();
  await expect(page.locator('.ctx-menu >> text=Bid them wait without')).toBeVisible();
  const leaveItem = page.locator('.ctx-menu >> text=Give them leave till the morrow');
  await expect(leaveItem, 'the menu offers leave').toBeVisible();

  // Leave till the morrow — spoken through the REAL menu.
  await leaveItem.click();
  await page.waitForTimeout(1200);
  const st1 = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/page/state`)).json()).state,
    API,
  );
  expect(st1, 'the server holds the leave').toBe('dismissed');
  await expect(page.locator('.hud-page'), 'the HUD wears the leave').toBeVisible();
  await expect(page.locator('.hud-page')).toContainText(/leave till the morrow/);
  await page.screenshot({ path: path.join(OUT, 'valet-dismissed.png') });

  // Attend me: the dismissed page's menu flips; recall him by API (the wisp
  // has walked to the yard, out of right-click reach).
  const attend = await page.evaluate(async (api) => {
    const r = await fetch(`${api}/api/page/attend`, { method: 'POST' });
    return (await r.json()).state as string;
  }, API);
  expect(attend, 'attend recalls him').toBe('attending');
  const st2 = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/page/state`)).json()).state,
    API,
  );
  expect(st2).toBe('attending');

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('valet: the morning routine — woken with washing water, dressed from the bedchamber', async ({
  page,
  request,
}) => {
  test.setTimeout(300_000);
  await settleJourney(request);
  await request.post(`${API}/api/dev/valet/intro`, { data: { done: true } });
  await request.post(`${API}/api/end-scene`).catch(() => undefined);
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
  expect(setup!.bed, 'the lord keeps a bed (the valet knows where)').not.toBeNull();

  // Night: stand the lord in his OWN bedchamber (the page sleeps at the
  // foot of the bed there — the pallet law — but may be out on a late
  // errand; the bed, not the page's feet, is the morning's anchor).
  await tickTo(page, 21, 30);
  await page.evaluate(
    async ({ api, room }) => {
      await fetch(`${api}/api/dev/teleport/${room}`);
    },
    { api: API, room: setup!.bed!.room_id },
  );
  await page.evaluate(
    (id) => window.__sovereign.goto('interior', { id }),
    setup!.bed!.structure_id,
  );
  await page.waitForTimeout(3500);

  // Sleep until half past six — a real occupied wait through the real UI.
  const waitDone = page.evaluate(() => window.__sovereign.wait(540, 'sleep until morning'));
  await waitDone;
  await page.waitForTimeout(800);

  // The vignette panel may hold the stage ("The hours pass" + Rise); the
  // page may also have slipped in already — handle both orders.
  const title = await page.evaluate(
    () => document.querySelector('.dlg-title')?.textContent ?? '',
  );
  console.log(`AFTER WAIT: dialogue title = "${title}"`);
  await page.screenshot({ path: path.join(OUT, 'valet-vignette.png') });
  if (/hours pass/i.test(title)) {
    await page.click('.dlg-chips .dlg-chip'); // Rise — nudges the refresh
  }
  // The valet's entrance: chips arrive with the parley.
  for (let i = 0; i < 10; i++) {
    const seen = await page
      .locator('.dlg-chips >> text=Help me dress')
      .isVisible()
      .catch(() => false);
    if (seen) break;
    await page.evaluate(() => window.dispatchEvent(new Event('sovereign:time')));
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: path.join(OUT, 'valet-morning.png') });
  await expect(
    page.locator('.dlg-chips >> text=Help me dress'),
    'the morning parley opened with the valet chips',
  ).toBeVisible();
  const bodyText = await page.evaluate(() => document.body.innerText);
  expect(
    /washing water/i.test(bodyText) || /good morrow/i.test(bodyText),
    'the routine is spoken: washing water, the good-morrow',
  ).toBeTruthy();

  // "Help me dress" opens the wardrobe — the bedchamber passes the gate.
  await page.click('.dlg-chips >> text=Help me dress');
  await expect(page.locator('.outfit-pop'), 'the wardrobe opens').toBeVisible({
    timeout: 15_000,
  });
  await page.screenshot({ path: path.join(OUT, 'valet-dress.png') });
  await page.keyboard.press('Escape');

  // Leave the scene properly; once a day means a second end stages nothing.
  await page.evaluate(async (api) => {
    await fetch(`${api}/api/parley/leave`, { method: 'POST' }).catch(() => undefined);
  }, API);

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('valet: the introduction, once ever', async ({ page, request }) => {
  test.setTimeout(300_000);
  await settleJourney(request);
  await request.post(`${API}/api/parley/leave`).catch(() => undefined);
  await request
    .post(`${API}/api/pastime/end`, { data: { interrupted: true } })
    .catch(() => undefined);
  const logs = collectConsole(page);
  await bootGame(page);

  const setup = await page.evaluate(async (api) => {
    const st = await (await fetch(`${api}/api/page/state`)).json();
    return st.page
      ? { pageCid: st.page.cid as string, pageName: st.page.name as string }
      : null;
  }, API);
  expect(setup).not.toBeNull();
  console.log(`PAGE: ${setup!.pageName}`);

  // Stand beside the page at a civil hour FIRST, then re-arm the once-ever
  // flag — the staged seek then finds the lord exactly where he stands.
  await tickTo(page, 9, 30);
  const keep = await page.evaluate(
    async ({ api, cid }) => {
      const where = await (await fetch(`${api}/api/character/${cid}/room`)).json();
      await fetch(`${api}/api/dev/teleport/${where.room_id}`);
      return where.structure_id as string;
    },
    { api: API, cid: setup!.pageCid },
  );
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
  await page.waitForTimeout(3500);
  await request.post(`${API}/api/dev/valet/intro`, { data: { done: false } });

  // NO TICKS: time only moves when the player acts, so the hello must not
  // depend on the clock. Entering is enough — the /api/room of the tier's
  // own refreshes stages it, and the next refresh delivers the walk-in.
  let seen = false;
  for (let i = 0; i < 15 && !seen; i++) {
    await page.evaluate(() => window.dispatchEvent(new Event('sovereign:time')));
    await page.waitForTimeout(1200);
    // the words are the model's (bf1104c): the hello is seen when it is
    // delivered, which marks the introduction done
    seen = await page.evaluate(
      async (api) => !!(await (await fetch(`${api}/api/page/state`)).json()).intro_done,
      API,
    );
  }
  await page.screenshot({ path: path.join(OUT, 'valet-intro.png') });
  expect(seen, 'the page introduces himself and his post').toBe(true);

  const after = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/page/state`)).json()).intro_done,
    API,
  );
  expect(after, 'delivered means never again').toBe(true);

  await page.evaluate(async (api) => {
    await fetch(`${api}/api/parley/leave`, { method: 'POST' }).catch(() => undefined);
  }, API);

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('valet: a painted dossier offers the repaint', async ({ page, request }) => {
  // Runs AFTER the introduction test on purpose: the parley there MEETS the
  // page (old worlds' pages predate the mint-time HAS_MET seeding), and the
  // portrait gate is met-or-nothing.
  test.setTimeout(180_000);
  await settleJourney(request);
  await request.post(`${API}/api/dev/valet/intro`, { data: { done: true, sweep: true } });
  // The suite world may have been forged portraits-off — stamp the gate on.
  await request.post(`${API}/api/dev/portraits/world`, { data: { on: true } });

  // Fake the paint: portrait state is FILE EXISTENCE, so two tiny PNGs in
  // the suite world's portraits dir make the page "painted" — no GPU, no
  // ComfyUI, just the exact state the dossier reads.
  const st = await (await request.get(`${API}/api/page/state`)).json();
  expect(st.page).not.toBeNull();
  const cid = st.page.cid as string;
  const fs = await import('node:fs');
  const port = new URL(API).port || '8000';
  const worldDir =
    process.env.SOVEREIGN_WORLD_DIR ??
    path.join(process.env.TEMP ?? '', `sovereign-suite-world-${port}`);
  const pdir = path.join(worldDir, 'assets', 'portraits');
  fs.mkdirSync(pdir, { recursive: true });
  const png = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
    'base64',
  );
  fs.writeFileSync(path.join(pdir, `${cid}.png`), png);
  fs.writeFileSync(path.join(pdir, `${cid}_avatar.png`), png);

  const logs = collectConsole(page);
  await bootGame(page);
  await page.evaluate(async (id) => {
    await window.__sovereign.dossier(id);
  }, cid);
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(OUT, 'valet-dossier-reroll.png') });
  const dump = await page.evaluate(() => ({
    plateImg: !!document.querySelector('.cc-plate img'),
    star: !!document.querySelector('.cc-star'),
    rr: !!document.querySelector('.cc-reroll'),
  }));
  console.log(`DOSSIER DUMP: ${JSON.stringify(dump)}`);
  await expect(
    page.locator('.cc-plate img'),
    'the likeness hangs on the plate',
  ).toBeVisible();
  await expect(
    page.locator('.cc-reroll'),
    'the repaint control stands beside the star',
  ).toBeVisible();

  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
