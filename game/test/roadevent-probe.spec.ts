import { test, expect } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT, settleJourney, standAt } from './helpers';

/**
 * Travel-epic M3 probe — the road-event choice scene, run explicitly with:
 *   $env:PROBE='1'; npx playwright test roadevent-probe
 *
 * MUTATES WORLD STATE (the disposable dev world). The spec settles any stray
 * journey before departing and settles its own trip afterwards, so it leaves
 * the world grounded for whatever runs next.
 *
 * Rolls are deterministic per (plan, day), so on any given world/day the
 * event MAY not fire on leg 1 — the probe then reports and passes without
 * screenshots rather than failing. (It used to hardcode 'Dorisle Town' from
 * an older world; the target is now picked from the live world.)
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('a road event stops the party and offers real choices', async ({ page, request }) => {
  test.setTimeout(300_000);
  await settleJourney(request); // a live trip blocks planning a new one
  // Retinues muster from your own castle — stand at the seat before planning
  // with guards (a previous spec may have left the player anywhere).
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  await standAt(request, hud0.home.id);
  const logs = collectConsole(page);
  await bootGame(page);
  try {

  const departed = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const px = (hud.location?.nav?.x as number) ?? 0;
    const py = (hud.location?.nav?.y as number) ?? 0;
    const setts = (world.locations as { id: string; name: string; type: string; x: number; y: number }[])
      .filter((l) => l.type === 'Settlement')
      .sort((a, b) => Math.hypot(a.x - px, a.y - py) - Math.hypot(b.x - px, b.y - py));
    for (const target of setts) {
      const body = {
        target_id: target.id, mode: 'horse', companions: [] as string[],
        guards: 2, provision_days: 3,
      };
      const pr = await fetch(`${api}/api/travel/plan/preview`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!pr.ok) continue;
      const prev = await pr.json();
      if (!prev.ok || prev.trivial || (prev.legs ?? []).length < 1) continue;
      const cr = await fetch(`${api}/api/travel/plan/confirm`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, plan_token: prev.plan_token, depart: 'asap' }),
      });
      if (!cr.ok) continue;
      // Confirm PLANS the trip (mustered departures); set out from the muster.
      const so = await fetch(`${api}/api/travel/set_out`, { method: 'POST' });
      if (!so.ok) return { ok: false, why: `set_out ${so.status}: ${await so.text()}` };
      window.dispatchEvent(new CustomEvent('sovereign:journey'));
      return { ok: true, why: `to ${target.name}` };
    }
    return { ok: false, why: 'no plannable settlement found from here' };
  });
  console.log('departed:', JSON.stringify(departed));
  expect(departed.ok, departed.why).toBe(true);

  await page.waitForSelector('.journey-bar', { state: 'visible', timeout: 20_000 });
  await page.locator('.jb-btn', { hasText: 'Ride on' }).click();
  await page.waitForSelector('.dlg-chip', { timeout: 180_000 });
  const title = (await page.locator('.dlg-title').innerText()).trim();
  console.log('scene:', title);

  if (/^Dusk/i.test(title)) {
    console.log('NO EVENT fired on this world/day — rolls have moved; probe ends soft.');
    return; // finally-block settles the trip
  }

  // The event scene: title, narration, choice chips.
  await page.screenshot({ path: path.join(OUT, 'roadevent-scene.png') });
  const chips = await page.locator('.dlg-chip').allInnerTexts();
  console.log('event chips:', JSON.stringify(chips));
  expect(chips.length, 'an event must offer choices').toBeGreaterThan(0);

  // Prefer the news chip when it's the trader; otherwise first choice.
  const news = page.locator('.dlg-chip', { hasText: /news/i });
  await ((await news.count()) > 0 ? news.first() : page.locator('.dlg-chip').first()).click();
  await page.waitForSelector('.dlg-chip >> text=/ride on/i', { timeout: 30_000 });
  await page.screenshot({ path: path.join(OUT, 'roadevent-outcome.png') });
  const outcome = await page.locator('.dlg-log, .dialogue-panel').first().innerText();
  console.log('OUTCOME TEXT:\n' + outcome.slice(0, 600));
  await page.locator('.dlg-chip', { hasText: /ride on/i }).first().click();
  await page.waitForTimeout(1500);

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror'))) {
    console.log(' ', l);
  }
  } finally {
    // Leave the world grounded — a stranded mid-ride trip breaks the next spec.
    await settleJourney(request);
  }
});
