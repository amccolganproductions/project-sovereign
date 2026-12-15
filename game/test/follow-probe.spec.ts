import { expect, test } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT } from './helpers';

/**
 * Follow-mode probe (travel epic M4) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test follow-probe
 *
 * Interior: stands the player in the Great Hall at a lively hour, RIGHT-CLICKS
 * a real wisp, picks "Follow them" off the real menu, and asserts the chip
 * stands, the driver closes the gap, and a parley RIDES WITH the tail
 * (walk-and-talk C7: talking while walking is the point now).
 * Street: teleports to the fort grounds, follows a street soul, asserts the
 * chip + the chip-click way out.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

// NOT a hardcoded :8000 — that is the LIVE game's port, and a spec that
// pokes it plays the player's own save. BACKEND honours
// SOVEREIGN_TEST_BACKEND so this runs on the side-boot like everything else.
const API = BACKEND;

test('the tail: follow a soul through the keep', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Stand the player in their keep's Great Hall at a lively hour (10:15).
  const setup = await page.evaluate(async (api) => {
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
    const hall = (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall')!;
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    // TELEPORT LAST. Winding the clock forward runs a castle pass for every
    // minute of it, and a pass may re-home the player — so a teleport taken
    // BEFORE the ticks left goto('interior') pointed at a keep the player was
    // no longer standing in, and the roster never landed at all.
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return { keep: lot.structure_id as string, fortId: fort.id as string, fort: fort.name };
  }, API);
  console.log(`CASTLE: ${setup.fort}`);

  // Wait on the ROSTER, not a stopwatch: a cold side-boot builds the keep
  // for the first time here, and 4.5s of hope read as "nobody shares the
  // hall" when the payload simply had not landed.
  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, setup.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined, {
    timeout: 60_000,
  });
  await page.waitForTimeout(2500);

  // Pick the nearest visible co-present soul — the easiest honest mark.
  const target = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const cands = (r.npcs as { id: string; name: string }[]) ?? [];
    let best: { cid: string; name: string; gap: number } | null = null;
    for (const n of cands) {
      const gap = window.__sovereign.follow.gap(n.id);
      if (gap === null) continue;
      if (!best || gap < best.gap) best = { cid: n.id, name: n.name, gap };
    }
    return best;
  }, API);
  console.log(`MARK: ${target?.name} (gap ${target?.gap.toFixed(1)})`);
  expect(target, 'someone shares the hall').not.toBeNull();

  // A REAL right-click on their wisp → the real menu offers the tail.
  const pos = await page.evaluate((cid) => window.__sovereign.follow.screenOf(cid), target!.cid);
  expect(pos, 'the wisp projects on screen').not.toBeNull();
  await page.mouse.move(pos!.x, pos!.y);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, 'follow-menu.png') });
  const followItem = page.locator('.ctx-menu >> text=Follow them');
  await expect(followItem, 'the wisp menu offers "Follow them"').toBeVisible();
  await followItem.click();
  await page.waitForTimeout(800);

  // The chip stands; the module knows the mark.
  await expect(page.getByTitle('Stop following'), 'the follow chip stands').toBeVisible();
  const tracked = await page.evaluate(() => window.__sovereign.follow.target());
  expect(tracked?.cid).toBe(target!.cid);

  // The driver closes the gap toward the mark.
  await page.waitForTimeout(4000);
  const gapAfter = await page.evaluate((cid) => window.__sovereign.follow.gap(cid), target!.cid);
  console.log(`GAP: ${target!.gap.toFixed(1)} -> ${gapAfter?.toFixed(1)}`);
  await page.screenshot({ path: path.join(OUT, 'follow-trailing.png') });
  expect(gapAfter, 'the player trails close behind the mark').not.toBeNull();
  expect(gapAfter! <= Math.max(3.6, target!.gap + 0.1), 'the gap closed (or was already close)').toBeTruthy();

  // A parley RIDES WITH the tail now (walk-and-talk C7): opening a talk
  // while following must NOT break the follow — walking behind someone
  // while talking with them is the whole point of the overhaul.
  const talked = await page.evaluate((cid) => window.__sovereignTalk?.(cid), target!.cid);
  console.log(`TALK OPENED: ${talked}`);
  await page.waitForTimeout(1200);
  const afterParley = await page.evaluate(() => window.__sovereign.follow.target());
  expect(afterParley?.cid, 'a parley keeps the tail (walk-and-talk)').toBe(target!.cid);
  await expect(page.locator('.dialogue-panel')).toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'follow-survives-parley.png') });
  // Escape leaves the talk; the follow may keep or break on its own terms —
  // the epoch teardown just must not error.
  await page.keyboard.press('Escape');
  await page.waitForTimeout(600);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('the street tail: follow through the lanes', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Stand the player in the open air of their fort's grounds at midday.
  const setup = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await fetch(`${api}/api/dev/teleport/${fort.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (12 * 60 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    const life = await (await fetch(`${api}/api/world/settlement/${fort.id}/life`)).json();
    const first = (life.people as { id: string; name: string | null; descriptor?: string }[])[0];
    return {
      fortId: fort.id as string,
      mark: first ? { cid: first.id, name: first.name ?? first.descriptor ?? 'A stranger' } : null,
    };
  }, API);
  expect(setup.mark, 'someone walks the grounds at midday').not.toBeNull();

  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id, focusPlayer: true }),
    setup.fortId,
  );
  await page.waitForTimeout(4000);

  // Follow them (the menu path is proven in the interior test — here the
  // debug hook stands in so a distant wisp can't flake the run).
  await page.evaluate(
    (m) => window.__sovereign.follow.start(m.cid, m.name),
    setup.mark!,
  );
  await page.waitForTimeout(500);
  await expect(page.getByTitle('Stop following'), 'the follow chip stands').toBeVisible();

  // The driver strolls after the mark — the gap must not grow unbounded.
  const gap0 = await page.evaluate((cid) => window.__sovereign.follow.gap(cid), setup.mark!.cid);
  await page.waitForTimeout(6000);
  const gap1 = await page.evaluate((cid) => window.__sovereign.follow.gap(cid), setup.mark!.cid);
  console.log(`STREET GAP: ${gap0?.toFixed(1)} -> ${gap1?.toFixed(1)}`);
  await page.screenshot({ path: path.join(OUT, 'follow-street.png') });
  // Either we've pulled close, or at least we haven't lost ground while the
  // tail stands (a still mark means a still tail).
  expect(gap1, 'the mark is still on the streets').not.toBeNull();
  expect(gap1! <= Math.max(8, (gap0 ?? 8) + 2)).toBeTruthy();

  // The chip is the way out: one click lets them go.
  await page.getByTitle('Stop following').click();
  await page.waitForTimeout(300);
  const after = await page.evaluate(() => window.__sovereign.follow.target());
  expect(after, 'the chip click ends the tail').toBeNull();
  await expect(page.getByTitle('Stop following')).toBeHidden();
  await page.screenshot({ path: path.join(OUT, 'follow-street-released.png') });

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
