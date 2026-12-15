import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Pages & errands probe (travel epic M5) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test page-probe
 *
 * Stands the player in the Great Hall at the dinner sitting (the page's
 * @family schedule puts them in the same room), right-clicks the page's
 * real wisp, sends them to fetch someone off the real picker, and ticks
 * the world until the errand reports home.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

// Env-aware, NEVER hardcoded: a side-boot suite (8010, non-active world)
// must not reach into the REAL game holding 8000.
const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

test('the page: fetch someone through the real menu', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Find the page, tick to the solar hour (13:15 — a QUIET room, so the
  // right-click lands on the page, not a feaster), and stand the player
  // exactly where the page attends.
  const setup = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const pgInfo = await (await fetch(`${api}/api/errand/page`)).json();
    if (!pgInfo.page) return null;
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const home = hud.home as { id: string; name: string } | null;
    if (home) await (await fetch(`${api}/api/dev/plan_audit/${home.id}`)).json();
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    // Any waking hour serves (the page attends the family's rooms all
    // day); only tick out of the night — never spin a whole day.
    const delta = hh >= 21 || hh < 6 ? (8 * 60 - (hh * 60 + mm) + 1440) % 1440 : 0;
    if (delta) await post('/api/tick', { minutes: delta });
    const where = await (
      await fetch(`${api}/api/character/${pgInfo.page.cid}/room`)
    ).json();
    await fetch(`${api}/api/dev/teleport/${where.room_id}`);
    await post('/api/tick', { minutes: 1 });
    return {
      keep: where.structure_id as string,
      fort: home?.name ?? 'their keep',
      pageCid: pgInfo.page.cid as string,
      pageName: pgInfo.page.name as string,
    };
  }, API);
  expect(setup, "the lord keeps a page (the boot backfill ran)").not.toBeNull();
  console.log(`CASTLE: ${setup!.fort} — page ${setup!.pageName}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup!.keep);
  await page.waitForTimeout(4500);
  // Surface the interior loader's own error early — "Backend offline or
  // building unavailable" without this line is a riddle.
  console.log(
    'EARLY LOGS:',
    logs.filter((l) => /\[interior\]|error/i.test(l)).slice(-4).join(' | ') || '(clean)',
  );

  // The lord's page stands the roster, NAMED (KNOWS_NAME honours the bond).
  const pg = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const me = (r.npcs as { id: string; name: string; met?: boolean; serves_you?: boolean }[]).find(
      (n) => n.serves_you,
    );
    return me ? { cid: me.id, name: me.name, met: me.met } : null;
  }, API);
  console.log(`PAGE: ${pg?.name} (met=${pg?.met})`);
  expect(pg, 'the lord keeps a page, and they attend the hall').not.toBeNull();
  expect(pg!.met, 'the lord knows his own page by name').toBeTruthy();
  expect(pg!.name.startsWith('A '), 'the page is not a nameless stranger').toBeFalsy();

  // Walk over to the page first (M4's follow driver closes the gap), so the
  // right-click ray lands on THEM and not on a feaster at the same table.
  await page.evaluate((m) => window.__sovereign.follow.start(m.cid, m.name), pg!);
  await page.waitForTimeout(3500);
  await page.evaluate(() => window.__sovereign.follow.stop());

  // A REAL right-click on the page's wisp. A packed hall shoulders
  // neighbours into the ray — so ask the ENGINE which pixel picks the page
  // (a grid scan around the projection, the same scene.pick the pointer
  // path uses) and land the one real click there.
  let menuOn: string | null = null;
  for (let attempt = 0; attempt < 8 && menuOn !== pg!.name; attempt++) {
    await page.keyboard.press('Escape');
    await page.waitForTimeout(300);
    if (attempt > 0) {
      // The hall drifts — souls walk between the pixel scan and the click.
      // Close the gap again so the ray has a near, fat target.
      await page.evaluate((m) => window.__sovereign.follow.start(m.cid, m.name), pg!);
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
    }, pg!.cid);
    if (!spot) {
      console.log(`menu try ${attempt}: no clickable pixel this frame`);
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
    console.log(`menu try ${attempt} @(${spot.x},${spot.y}): ${menuOn}`);
  }
  await page.screenshot({ path: path.join(OUT, 'page-menu.png') });
  expect(menuOn, 'the menu opened on the page').toBe(pg!.name);
  const fetchItem = page.locator('.ctx-menu >> text=Send to fetch someone…');
  await expect(fetchItem, 'the page menu offers the fetch errand').toBeVisible();
  await expect(page.locator('.ctx-menu >> text=Send with a word…')).toBeVisible();

  // Open the picker and send them after the first named soul.
  await fetchItem.click();
  await page.waitForTimeout(1200);
  await expect(page.locator('.page-picker'), 'the person picker opens').toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'page-picker.png') });
  const firstRow = page.locator('.page-picker .ctx-item').first();
  const targetName = await firstRow.textContent();
  console.log(`TARGET: ${targetName}`);
  await firstRow.click();
  await page.waitForTimeout(800);

  // The errand stands server-side and the page is on the hunt.
  const state0 = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/errand/state`)).json();
    return r.errand as { kind: string; stage: string; outcome: string | null } | null;
  }, API);
  console.log(`ERRAND: ${JSON.stringify(state0)}`);
  expect(state0, 'the errand was minted').not.toBeNull();
  expect(state0!.kind).toBe('fetch');

  // Tick the world forward until the errand reports (hunts can cross an
  // hour boundary and chase the household's reshuffle — give them room).
  let done: { stage: string; outcome: string | null } | null = null;
  for (let i = 0; i < 60 && !done; i++) {
    done = await page.evaluate(async (api) => {
      await fetch(`${api}/api/tick`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ minutes: 5 }),
      });
      const r = await (await fetch(`${api}/api/errand/state`)).json();
      const e = r.errand as { stage: string; outcome: string | null } | null;
      return e && e.stage === 'done' ? e : null;
    }, API);
  }
  console.log(`ERRAND DONE: ${JSON.stringify(done)}`);
  expect(done, 'the errand ran to its end').not.toBeNull();
  expect(['accepted', 'refused', 'strayed', 'not_found']).toContain(done!.outcome);

  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(OUT, 'page-errand-done.png') });

  // 409s are part of the errand/travel API vocabulary (busy page, standing
  // plan) — the client handles them; the browser still logs the response.
  const errors = logs.filter(
    (l) =>
      (l.startsWith('[error]') || l.startsWith('[pageerror]')) && !l.includes('409 (Conflict)'),
  );
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
