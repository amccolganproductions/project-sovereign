import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Battle probe (war epic M6) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test battle-probe
 * Proves the witnessed-field rails in the real client: the WarBar wakes on
 * an armed dawn, the scene walks oration → station → clash → aftermath on
 * chips, phase state survives a reload, and no numbers cross the UI. The
 * mechanical truth is asserted headlessly in backend/db/war_probe.py
 * (sections Q/R/S/T/U); this spec proves the surfaces.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

test('the field of harrow: dawn, station, clash, aftermath', async ({ page }) => {
  test.setTimeout(420_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // ---- fabricate an armed field through the real machinery -------------
  const setup = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/dev/war/force_field`)).json();
    return r as { ok: boolean; armed: boolean; war_id: string; goal_fort: string | null };
  }, API);
  console.log(`FIELD: ${JSON.stringify({ ok: setup.ok, armed: setup.armed, war: setup.war_id })}`);
  expect(setup.ok, 'force_field staged').toBe(true);
  expect(setup.armed, 'the stagger day armed the field').toBe(true);

  try {
    // One UI tick so the WarBar's poll fires with fresh state.
    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(6500);

    const bar = page.locator('.war-bar');
    await expect(bar, 'the war bar wakes at dawn').toBeVisible({ timeout: 25_000 });
    const barText = (await bar.textContent()) ?? '';
    console.log(`WAR BAR: ${barText}`);
    expect(/\d/.test(barText), 'no numbers cross the war bar').toBe(false);
    await page.screenshot({ path: path.join(OUT, 'battle-dawn-bar.png') });

    // ---- take your place: the oration ---------------------------------
    await bar.locator('.wb-btn').first().click();
    const chips = page.locator('.dlg-chips .dlg-chip');
    await expect(chips.first(), 'the oration offers its chips').toBeVisible({
      timeout: 60_000,
    });
    await page.screenshot({ path: path.join(OUT, 'battle-oration.png') });

    // ---- the host stands WITH you: the field is peopled from the graph
    // (the M6 "1 PRESENT" gap — cast placed by LOCATED_IN now mirror into
    // the live roster while you stand on the field).
    const roster = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/room`)).json();
      return {
        room: r.player_room as string,
        n: ((r.npcs ?? []) as { name: string }[]).length,
        names: ((r.npcs ?? []) as { name: string }[]).slice(0, 6).map((x) => x.name),
      };
    }, API);
    console.log(`FIELD ROSTER (${roster.room}): ${roster.n} — ${roster.names.join(', ')}`);
    expect(roster.room.startsWith('loc_war_field_'), 'the player stands on the field').toBe(true);
    expect(roster.n, 'the host stands on the field with you').toBeGreaterThan(0);

    // The wisp pulse is webdriver-gated, so the cast paints at BUILD time:
    // reload mid-scene (the resume rail), walk back onto the ground, and
    // the fresh build finds the cast already standing in the roster.
    await page.reload();
    await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
      timeout: 60_000,
    });
    await page.evaluate(
      (fid) => window.__sovereign.goto('interior', { id: fid }),
      `loc_war_field_${setup.war_id}`,
    );
    await page.waitForTimeout(6000);
    await page.screenshot({ path: path.join(OUT, 'battle-peopled.png') });
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:warfield')));
    await expect(bar, 'the bar offers the way back in').toBeVisible({ timeout: 25_000 });
    await bar.locator('.wb-btn').first().click();
    await expect(chips.first(), 'the resumed card returns where it stood').toBeVisible({
      timeout: 30_000,
    });

    await chips.filter({ hasText: /silence/i }).first().click();

    // ---- the station: three ways to stand ------------------------------
    await expect(chips.filter({ hasText: /line/i }).first(), 'station chips').toBeVisible({
      timeout: 30_000,
    });
    const stationLabels = await chips.allTextContents();
    console.log(`STATIONS: ${stationLabels.join(' | ')}`);
    expect(stationLabels.length, 'three stations offered').toBe(3);
    await page.screenshot({ path: path.join(OUT, 'battle-station.png') });
    await chips.filter({ hasText: /fight in the line/i }).first().click();
    await page.waitForTimeout(2500);

    // ---- the clash (or the enemy declining to stand) --------------------
    // Walk the scene on its own chips until the day resolves; the reactive
    // chip (if a man goes down within reach) is taken once when offered.
    let phase = await page.evaluate(() => window.__sovereignFieldPhase?.() ?? null);
    let tookReactive = false;
    for (let i = 0; i < 10; i++) {
      const state = await page.evaluate(async (api) => {
        const r = await (await fetch(`${api}/api/war/field`)).json();
        return r as { phase: string };
      }, API);
      phase = state.phase;
      console.log(`PHASE: ${phase}`);
      if (['resolve', 'aftermath', 'done', 'none'].includes(phase ?? '')) break;
      const n = await chips.count();
      if (n === 0) break;
      if (i === 1) await page.screenshot({ path: path.join(OUT, 'battle-clash.png') });
      const save = chips.filter({ hasText: /stand over|drag free/i });
      if (!tookReactive && (await save.count()) > 0) {
        tookReactive = true;
        await save.first().click();
      } else {
        await chips.last().click();
      }
      await page.waitForTimeout(2200);
    }

    // ---- the day ends: aftermath (or the quiet week's single card) ------
    const walk = chips.filter({ hasText: /walk the field/i });
    if ((await walk.count()) > 0) {
      await walk.first().click();
      // The aftermath re-enters the 3D field (a full tier rebuild) before
      // the card returns — wait for its chips, not a fixed beat.
      const ride = chips.filter({ hasText: /ride for home/i });
      await expect(ride.first(), 'the aftermath card returns over the field').toBeVisible({
        timeout: 45_000,
      });
      await page.screenshot({ path: path.join(OUT, 'battle-aftermath.png') });
      // Phase survives a reload: the session is the server's.
      const before = await page.evaluate(async (api) => {
        const r = await (await fetch(`${api}/api/war/field`)).json();
        return (r as { phase: string }).phase;
      }, API);
      expect(before).toBe('aftermath');
      const kneel = chips.filter({ hasText: /kneel beside/i });
      if ((await kneel.count()) > 0) {
        await kneel.first().click();
        await page.waitForTimeout(1500);
        await page.screenshot({ path: path.join(OUT, 'battle-lastwords.png') });
      }
      await ride.first().click();
      await page.waitForTimeout(1500);
    } else {
      // The enemy did not stand — one compressed card, honestly closed.
      await page.screenshot({ path: path.join(OUT, 'battle-nostand.png') });
    }
    const final = await page.evaluate(async (api) => {
      const r = await (await fetch(`${api}/api/war/field`)).json();
      return r as { phase: string; live: boolean };
    }, API);
    console.log(`FINAL: ${JSON.stringify(final)}`);
    // A played day ends done/none — or falls to the EVE of the next meet
    // (the war goes on; the hosts still stand near the goal).
    expect(['done', 'none', 'eve']).toContain(final.phase);

    const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
    console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
    expect(errors, 'no console errors').toEqual([]);
  } finally {
    await page.evaluate(async (api) => {
      await fetch(`${api}/api/dev/war/clear_field`);
    }, API);
  }
});
