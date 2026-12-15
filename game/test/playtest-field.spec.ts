import { expect, test } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT, settleJourney, standAt } from './helpers';

/**
 * M6 live playtest — the player's shoes, both halves of the loop:
 *   A. the ROAD: the marshal's announce, the Ride chip, the ordinary
 *      planner pre-aimed, the journey, the eve at the front, the REAL
 *      dawn arm on the stagger day.
 *   B. the BATTLE DAY: walk the ground at dawn, the oration (typed words),
 *      the station, the clash on chips, the field after, the journal.
 * Screenshot-heavy on purpose: the screenshots ARE the review.
 * Run: $env:PROBE='1'; npx playwright test playtest-field
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

async function apiGet(page: import('@playwright/test').Page, p: string): Promise<unknown> {
  return page.evaluate(async ({ api, path: pp }) => {
    return await (await fetch(`${api}${pp}`)).json();
  }, { api: API, path: p });
}

async function tickDay(page: import('@playwright/test').Page, minutes = 1440): Promise<void> {
  await page.evaluate(async ({ api, m }) => {
    await fetch(`${api}/api/tick`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ minutes: m }),
    });
  }, { api: API, m: minutes });
}

// NOTE: journey settling uses helpers.settleJourney — plain ticking cannot
// finish a NON-auto player trip (it pauses at every dusk until someone
// answers the vignette); the helper flips autopilot, answers held road
// events, cancels pending musters and revives a dead lord.

async function dumpLog(page: import('@playwright/test').Page, tag: string): Promise<void> {
  const text = await page.locator('.dlg-log').textContent().catch(() => null);
  console.log(`--- ${tag} ---\n${(text ?? '(no log)').trim()}\n`);
}

test('A. the road to the field', async ({ page, request }) => {
  test.setTimeout(600_000);
  const logs = collectConsole(page);
  await bootGame(page);
  await settleJourney(request);
  // A prior spec may have settled its trip anywhere — the marshal's announce
  // and the retinue muster both live at the player's own seat.
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  await standAt(request, hud0.home.id);
  await apiGet(page, '/api/dev/war/clear_field'); // sweep any prior crash's leftover

  try {
    // The settled journey leaves the count at his own keep — start there.
    const setup = (await apiGet(page, '/api/dev/war/force_field?offset=3&stay=1')) as {
      ok: boolean; war_id: string; stagger_day: number; goal_fort: string;
    };
    console.log(`SETUP: ${JSON.stringify(setup)}`);
    expect(setup.ok).toBe(true);

    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(1500);

    // The War panel: YOUR PART with the marshal's reckoning + the Ride chip.
    await page.keyboard.press('x');
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(OUT, 'play-A1-warpanel.png') });
    // (military options: X opens the Military book; YOUR PART is its card)
    const yourPart = await page.locator('.mil-your-part').textContent().catch(() => '');
    console.log(`YOUR PART: ${yourPart}`);
    const ride = page.locator('.mil-your-part button', { hasText: /ride to the field/i });
    const hasRide = (await ride.count()) > 0;
    console.log(`RIDE CHIP: ${hasRide}`);
    if (!hasRide) {
      console.log('(peek read the week quiet — the announce stayed silent; riding by hand)');
    } else {
      await ride.first().click();
      await page.waitForTimeout(2500);
      await page.screenshot({ path: path.join(OUT, 'play-A2-planner.png') });
      // The planner opened pre-aimed; depart when the preview settles.
      // ("Set out at once" — the dock also offers a dawn depart.)
      const depart = page.locator('.tp-depart:not(.tp-depart-dawn)');
      await expect(depart).toBeEnabled({ timeout: 30_000 });
      await depart.click();
      await page.waitForTimeout(1500); // the muster forms
      // "Set out at once" only PLANS the mustered departure — the party
      // steps off via the same API call the muster flow makes.
      const setOut = await request.post(`${BACKEND}/api/travel/set_out`);
      expect(setOut.ok(), 'the party sets out for the field').toBe(true);
      await page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:journey')));
      await page.waitForSelector('.journey-bar', { state: 'visible', timeout: 20_000 }).catch(() => undefined);
      await page.screenshot({ path: path.join(OUT, 'play-A3-journeybar.png') });
      // Ride until the road lets go — API-side (autopilot, road events
      // answered, nights slept through); the UI clicking path is the
      // journey-probe's job, this spec is about the field.
      await settleJourney(request);
      await page.waitForTimeout(2500);
      await page.screenshot({ path: path.join(OUT, 'play-A4-arrival.png') });
    }

    // The eve: standing at the front before the day.
    await page.evaluate(() => window.__sovereign.tick(5));
    await page.waitForTimeout(5500);
    await page.screenshot({ path: path.join(OUT, 'play-A5-eve.png') });
    const eve = (await apiGet(page, '/api/war/field')) as { phase: string; banner_line?: string };
    console.log(`EVE: ${JSON.stringify(eve)}`);

    // Wait for the dawn — the REAL arm hook fires on the stagger morning.
    // Wars evaluate on a WEEKLY stagger; a long ride can miss the first
    // meet entirely, so span a full period after arrival: the next weekly
    // battle arms a dawn with the player standing at the field.
    for (let i = 0; i < 9; i++) {
      const f = (await apiGet(page, '/api/war/field')) as { phase: string };
      if (f.phase === 'dawn') break;
      await tickDay(page, 1440);
      await page.waitForTimeout(600);
    }
    await page.evaluate(() => window.__sovereign.tick(5));
    await page.waitForTimeout(5500);
    const dawn = (await apiGet(page, '/api/war/field')) as { phase: string; banner_line?: string };
    console.log(`DAWN: ${JSON.stringify(dawn)}`);
    await page.screenshot({ path: path.join(OUT, 'play-A6-dawn.png') });
    expect(['dawn', 'eve']).toContain(dawn.phase);

    const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
    console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
    expect(errors, 'no console errors').toEqual([]);
  } finally {
    await apiGet(page, '/api/dev/war/clear_field');
  }
});

test('B. the battle day', async ({ page, request }) => {
  test.setTimeout(600_000);
  const logs = collectConsole(page);
  await bootGame(page);
  await settleJourney(request);
  await apiGet(page, '/api/dev/war/clear_field'); // sweep any prior crash's leftover

  try {
    const setup = (await apiGet(page, '/api/dev/war/force_field')) as {
      ok: boolean; armed: boolean; war_id: string; goal_fort: string;
      field: { building_id?: string | null };
    };
    console.log(`SETUP: ${JSON.stringify({ ok: setup.ok, armed: setup.armed })}`);
    expect(setup.ok && setup.armed).toBe(true);

    await page.evaluate(() => window.__sovereign.tick(1));
    await page.waitForTimeout(6000);
    const bar = page.locator('.war-bar');
    await expect(bar, 'the war bar wakes').toBeVisible({ timeout: 25_000 });
    await page.screenshot({ path: path.join(OUT, 'play-B1-dawnbar.png') });

    // Walk the ground first — the line, the ranks, the mass beyond.
    const walkGround = bar.locator('.wb-btn', { hasText: /walk the ground/i });
    if ((await walkGround.count()) > 0) {
      await walkGround.first().click();
      await page.waitForTimeout(8000);
      await page.screenshot({ path: path.join(OUT, 'play-B2-field-dawn.png') });
    }

    // Take your place.
    await bar.locator('.wb-btn').first().click();
    const chips = page.locator('.dlg-chips .dlg-chip');
    await expect(chips.first()).toBeVisible({ timeout: 60_000 });
    await page.screenshot({ path: path.join(OUT, 'play-B3-oration.png') });
    await dumpLog(page, 'ORATION');

    // Add your voice by TYPING — the input row is the path.
    await page.fill('.dlg-input', 'Hold, and be remembered.');
    await page.press('.dlg-input', 'Enter');
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(OUT, 'play-B4-station.png') });
    await dumpLog(page, 'RECEPTION + STATION');

    await chips.filter({ hasText: /fight in the line/i }).first().click();
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(OUT, 'play-B5-clash1.png') });
    await dumpLog(page, 'CLASH 1');

    let tookSave = false;
    for (let i = 0; i < 10; i++) {
      const f = (await apiGet(page, '/api/war/field')) as { phase: string };
      if (['resolve', 'aftermath', 'done', 'none'].includes(f.phase)) break;
      const n = await chips.count();
      if (!n) break;
      const save = chips.filter({ hasText: /stand over|drag free/i });
      const pick =
        !tookSave && (await save.count()) > 0
          ? ((tookSave = true), (await page.screenshot({ path: path.join(OUT, 'play-B6-savechip.png') }), save.first()))
          : chips.last();
      await pick.click({ timeout: 20_000 }).catch(() => undefined);
      await page.waitForTimeout(2200);
      await dumpLog(page, `CLASH step ${i + 2}`);
    }
    await page.screenshot({ path: path.join(OUT, 'play-B7-resolve.png') });

    const walk = chips.filter({ hasText: /walk the field/i });
    if ((await walk.count()) > 0) {
      await walk.first().click();
      await page.waitForTimeout(9000);
      await page.screenshot({ path: path.join(OUT, 'play-B8-aftermath.png') });
      await dumpLog(page, 'AFTERMATH');
      const kneel = chips.filter({ hasText: /kneel beside/i });
      if ((await kneel.count()) > 0) {
        await kneel.first().click();
        await page.waitForTimeout(2000);
        await page.screenshot({ path: path.join(OUT, 'play-B9-lastwords.png') });
        await dumpLog(page, 'LAST WORDS');
      }
      const ride = chips.filter({ hasText: /ride for home/i });
      if ((await ride.count()) > 0) await ride.first().click();
      await page.waitForTimeout(1200);
    } else {
      console.log('(the enemy did not stand this week)');
      await dumpLog(page, 'NO STAND');
    }

    // The chronicle: does the day read well in the journal?
    await page.keyboard.press('j');
    await page.waitForTimeout(1500);
    await page.screenshot({ path: path.join(OUT, 'play-B10-journal.png') });
    const journal = await page.locator('.hud-panel-body').textContent().catch(() => '');
    console.log(`JOURNAL: ${(journal ?? '').slice(0, 1200)}`);

    const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
    console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
    expect(errors, 'no console errors').toEqual([]);
  } finally {
    await apiGet(page, '/api/dev/war/clear_field');
  }
});
