import { test, expect } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT, settleJourney, standAt } from './helpers';

/**
 * Travel-epic M2 probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test journey-probe
 *
 * MUTATES WORLD STATE (departs a real trip, ticks days forward) — the world
 * is the disposable dev world; the spec settles any stray journey first.
 *
 * Drives the whole M2 loop in the browser: planner stop-picker -> depart ->
 * Ride on -> dusk interrupt -> camp vignette -> firelit night camp interior
 * -> retire -> arrival.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('a planned journey rides, camps for the night, and arrives', async ({ page, request }) => {
  test.setTimeout(420_000);
  await settleJourney(request); // a live trip blocks planning a new one
  // Retinues muster from your own castle — stand at the seat before planning
  // with guards (a previous spec may have left the player anywhere).
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  await standAt(request, hud0.home.id);
  const logs = collectConsole(page);
  await bootGame(page);

  // A short trip whose first night offers a real choice of halts.
  const pick = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const px = (hud.location?.nav?.x as number) ?? 0;
    const py = (hud.location?.nav?.y as number) ?? 0;
    const setts = (world.locations as { id: string; name: string; type: string; x: number; y: number }[])
      .filter((l) => l.type === 'Settlement')
      .sort((a, b) => Math.hypot(a.x - px, a.y - py) - Math.hypot(b.x - px, b.y - py));
    for (const s of setts) {
      const r = await fetch(`${api}/api/travel/plan/preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_id: s.id, mode: 'horse', companions: [], guards: 2, provision_days: 3 }),
      });
      if (!r.ok) continue;
      const p = await r.json();
      const legs = p.legs ?? [];
      if (!p.trivial && !(p.errors ?? []).length && legs.length >= 2 && legs.length <= 3 && (legs[0].alternatives ?? []).length >= 2) {
        return { id: s.id, name: s.name as string, legs: legs.length, alts: legs[0].alternatives.length };
      }
    }
    return null;
  });
  console.log('probe target:', JSON.stringify(pick));
  expect(pick, 'need a 2-3 day route with a choosable first night').not.toBeNull();

  // Plan it on the living map. The dock accepts a pre-aimed destination
  // (the War panel's "Ride to the field" path) — humans aim by right-click,
  // probes hand the id straight in.
  await page.evaluate(
    (d) =>
      window.dispatchEvent(
        new CustomEvent('sovereign:plan-journey', {
          detail: { destinationId: d.id, destinationName: d.name },
        }),
      ),
    { id: pick!.id, name: pick!.name },
  );
  await page.waitForSelector('.route-dock', { state: 'visible', timeout: 15_000 });
  await page.waitForSelector('.tp-eta', { timeout: 25_000 });
  await page.waitForTimeout(1000);

  // Two guards ride along so the evening fire is peopled.
  await page.locator('.tp-step').nth(1).click();
  await page.locator('.tp-step').nth(1).click();
  await page.waitForTimeout(1500);

  // The stop-picker: open night 1's chooser, pick a non-camp halt, verify it
  // lands, then choose the camp so tonight's vignette is the firelit one.
  const picker = page.locator('.tp-stop-pick').first();
  expect(await picker.count(), 'night 1 must offer a halt choice').toBeGreaterThan(0);
  await picker.click();
  await page.waitForSelector('.tp-alt', { timeout: 5_000 });
  await page.screenshot({ path: path.join(OUT, 'journey-stop-chooser.png') });
  const altTexts = await page.locator('.tp-alt').allInnerTexts();
  console.log('night-1 alternatives:', JSON.stringify(altTexts));
  const nonCamp = page.locator('.tp-alt').filter({ hasText: /🛏|🏘/ }).first();
  if ((await nonCamp.count()) > 0) {
    const label = (await nonCamp.innerText()).split('\n')[0];
    await nonCamp.click();
    await page.waitForTimeout(1500); // debounce + re-preview
    const legsText = await page.locator('.tp-legs').innerText();
    console.log('after pick, legs:', legsText.replace(/\n/g, ' | '));
    expect(legsText, 'chosen halt must appear in the itinerary').toContain(label.replace(/^[^ ]+ /, ''));
    await page.screenshot({ path: path.join(OUT, 'journey-stop-picked.png') });
    // Back to the camp for tonight's vignette.
    await page.locator('.tp-stop-pick').first().click();
    await page.waitForSelector('.tp-alt', { timeout: 5_000 });
    await page.locator('.tp-alt').filter({ hasText: '🏕' }).first().click();
    await page.waitForTimeout(1500);
  }

  // Depart. "Set out at once" PLANS a mustered departure (travel M1); the
  // party then sets out from the gate — the probe takes that step via the
  // API (the same call the muster flow makes) and wakes the journey bar.
  const depart = page.locator('.tp-depart:not(.tp-depart-dawn)');
  await expect(depart).toBeEnabled({ timeout: 10_000 });
  await depart.click();
  await page.waitForTimeout(1500); // confirm round-trip; the muster forms
  const setOut = await request.post(`${BACKEND}/api/travel/set_out`);
  expect(setOut.ok(), 'the party sets out from the muster').toBe(true);
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('sovereign:journey')));
  await page.waitForSelector('.journey-bar', { state: 'visible', timeout: 20_000 });
  await page.waitForTimeout(2500); // overworld rebuild settles
  await page.screenshot({ path: path.join(OUT, 'journey-departed.png') });

  // Ride to dusk — the runner ticks until an interrupt opens a scene. Road
  // events (M3) may fire first: face each with its first choice, ride on.
  await page.locator('.jb-btn', { hasText: 'Ride on' }).click();
  let dusk = false;
  for (let round = 0; round < 4 && !dusk; round++) {
    await page.waitForSelector('.dlg-chip', { timeout: 180_000 });
    const title = (await page.locator('.dlg-title').innerText()).trim();
    console.log('scene:', title);
    if (/^Dusk/i.test(title)) {
      dusk = true;
      break;
    }
    await page.screenshot({ path: path.join(OUT, `journey-event-${round}.png`) });
    await page.locator('.dlg-chip').first().click();
    await page.waitForSelector('.dlg-chip >> text=/ride on/i', { timeout: 30_000 });
    await page.screenshot({ path: path.join(OUT, `journey-event-${round}-outcome.png`) });
    await page.locator('.dlg-chip', { hasText: /ride on/i }).first().click();
  }
  expect(dusk, 'the dusk vignette must arrive').toBe(true);
  await page.screenshot({ path: path.join(OUT, 'journey-dusk-choice.png') });
  const chips = await page.locator('.dlg-chip').allInnerTexts();
  console.log('vignette chips:', JSON.stringify(chips));

  // Sit by the fire — the evening is a fire-circle vignette now (word of
  // the road: the companions talk across the flames), not a separate camp
  // interior. Assert the circle really peopled itself.
  await page.locator('.dlg-chip', { hasText: /Sit by the fire|Go inside/ }).click();
  await page.waitForTimeout(4000); // the fire talk streams in
  await page.screenshot({ path: path.join(OUT, 'journey-camp-night.png') });
  const fireText = await page.locator('.dlg-log, .dialogue-panel').first().innerText();
  console.log('FIRE CIRCLE:\n' + fireText.slice(0, 400));
  expect(fireText.length, 'the fire circle carries talk').toBeGreaterThan(40);

  // Dawn and the rest of the road. The bar offers Skip to arrival in most
  // states — but not all (mid-vignette it can withdraw it), so treat it as
  // an accelerator, not a requirement: the chip loop below always finishes
  // the road, and a stranded trip here poisons every later spec.
  const skip = page.locator('.jb-btn', { hasText: /Skip to arrival/i });
  const deadline = Date.now() + 300_000;
  let arrived = false;
  while (Date.now() < deadline) {
    arrived = await page.evaluate(() => !document.body.classList.contains('journey-party'));
    if (arrived) break;
    if (await skip.isVisible().catch(() => false)) {
      await skip.click().catch(() => undefined);
    } else {
      // At the camped fire the bar's ONLY action is Retire for the night
      // (no Skip until morning); when riding, Ride on advances to the next
      // interrupt. Either click un-wedges the night.
      const advance = page
        .locator('.jb-btn', { hasText: /Retire for the night|Ride on|The evening/i })
        .first();
      if (await advance.isVisible().catch(() => false)) {
        await advance.click().catch(() => undefined);
      }
    }
    // A lingering vignette chip (retire / ride on) still wants an answer.
    const chipRow = page.locator('.dlg-chip');
    if ((await chipRow.count()) > 0 && (await chipRow.first().isVisible().catch(() => false))) {
      const retire = page.locator('.dlg-chip', { hasText: /Retire straight away|Buy beds|ride on/i });
      await ((await retire.count()) > 0 ? retire.first() : chipRow.first()).click();
    }
    await page.waitForTimeout(1500);
  }
  expect(arrived, 'the journey must complete').toBe(true);
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.join(OUT, 'journey-arrived.png') });
  const where = await page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    return (hud.location?.chain ?? []).map((l: { name: string }) => l.name).join(' · ') || '?';
  });
  console.log('ARRIVED, player location:', where);

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror'))) {
    console.log(' ', l);
  }
});
