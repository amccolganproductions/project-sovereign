import { test, expect } from '@playwright/test';
import path from 'node:path';
import { BACKEND, bootGame, collectConsole, OUT, settleJourney, standAt } from './helpers';

/**
 * Travel-epic M5 probe — the ride & talk road scene, run explicitly with:
 *   $env:PROBE='1'; npx playwright test road-probe
 *
 * MUTATES WORLD STATE (the disposable dev world). Self-preps: settles any
 * stray journey and stands the player at their seat (retinues muster from
 * your own castle), and settles its own trip afterwards.
 *
 * Departs a real trip with a kin companion, opens the road tier, and checks:
 * terrain strip + road ribbon + the column of rider wisps render; opening a
 * saddle parley works (no LLM turn is sent — the 10-min mechanics are
 * covered server-side by tmp/test_travel_m5.py).
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the riding column renders and a saddle parley opens', async ({ page, request }) => {
  test.setTimeout(240_000);
  await settleJourney(request);
  const hud0 = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  await standAt(request, hud0.home.id);
  const logs = collectConsole(page);
  await bootGame(page);

  // Ride invitations resolve at set-out and decliners stay home BY DESIGN —
  // "the column rides in silence" is a real state. Ask up to the full
  // companion cap of named souls (independent answers); on the rare muster
  // where every one begs off, settle the silent ride and muster again.
  let partner: string | null = null;
  for (let attempt = 0; attempt < 3 && !partner; attempt++) {
    if (attempt > 0) {
      console.log('(every companion begged off — settling the silent ride, mustering again)');
      await settleJourney(request);
      await standAt(request, hud0.home.id);
    }
    const departed = await page.evaluate(async () => {
      const api = 'http://127.0.0.1:8000';
      const opts = await (await fetch(`${api}/api/travel/plan/options`)).json();
      const kins = (opts.companions as { id: string; name: string; is_placeholder: boolean }[])
        .filter((c) => !c.is_placeholder)
        .slice(0, 3); // a count's companion cap
      const world = await (await fetch(`${api}/api/world/overworld`)).json();
      const hud = await (await fetch(`${api}/api/player/hud`)).json();
      const px = (hud.location?.nav?.x as number) ?? 0;
      const py = (hud.location?.nav?.y as number) ?? 0;
      const setts = (world.locations as { id: string; name: string; type: string; x: number; y: number }[])
        .filter((l) => l.type === 'Settlement')
        .sort((a, b) => Math.hypot(a.x - px, a.y - py) - Math.hypot(b.x - px, b.y - py));
      for (const s of setts) {
        const body = {
          target_id: s.id, mode: 'horse',
          companions: kins.map((k) => k.id), guards: 2, provision_days: 3,
        };
        const pr = await fetch(`${api}/api/travel/plan/preview`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!pr.ok) continue;
        const prev = await pr.json();
        if (prev.trivial || (prev.errors ?? []).length || (prev.legs ?? []).length < 2) continue;
        const cr = await fetch(`${api}/api/travel/plan/confirm`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...body, plan_token: prev.plan_token, depart: 'asap' }),
        });
        if (!cr.ok) continue;
        // Confirm PLANS the trip (mustered departures); set out from the muster.
        const so = await fetch(`${api}/api/travel/set_out`, { method: 'POST' });
        if (!so.ok) continue;
        const sj = await so.json();
        // A short shake-down ride so the column stands mid-leg.
        await fetch(`${api}/api/tick`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes: 30, skip_idle: true }),
        });
        window.dispatchEvent(new CustomEvent('sovereign:journey'));
        return {
          ok: true, target: s.name,
          asked: kins.map((k) => k.name),
          party_size: (sj.journey?.party_size as number) ?? 0,
        };
      }
      return { ok: false, target: '', asked: [], party_size: 0 };
    });
    console.log('departed:', JSON.stringify(departed));
    expect(departed.ok, 'a 2+ leg trip must be plannable').toBe(true);

    // Into the saddle.
    await page.evaluate(() => window.__sovereign.goto('road'));
    await page.waitForTimeout(3500);
    if (attempt === 0) {
      const meshes = await page.evaluate(() =>
        window.__sovereign.meshes().map((m: { name: string }) => m.name),
      );
      const riders = meshes.filter((n: string) => /^wisp:rider:.*:core$/.test(n));
      console.log('riders:', riders.length, '| road ribbon:', meshes.includes('road:column'),
        '| terrain:', meshes.some((n: string) => /terrain/i.test(n)));
      for (const l of logs.filter((l) => l.includes('[road]'))) console.log(' ', l);
      expect(riders.length, 'the column must ride as wisps').toBeGreaterThanOrEqual(2);
      expect(meshes.includes('road:column'), 'the road ribbon must render').toBe(true);
      await page.screenshot({ path: path.join(OUT, 'road-column.png') });
    }

    // Open a saddle parley with a named companion (no LLM turn sent).
    partner = await page.evaluate(() => window.__sovereignRoadTalk?.() ?? null);
    console.log('saddle parley with:', partner);
    if (!partner) {
      await page.evaluate(() => window.__sovereign.goto('overworld'));
      await page.waitForTimeout(1500);
    }
  }
  expect(partner, 'a named companion must be talkable (3 musters tried)').not.toBeNull();
  await page.waitForSelector('.dialogue-panel', { state: 'visible', timeout: 10_000 });
  const dlgText = await page.locator('.dialogue-panel').innerText();
  console.log('dialogue:', dlgText.split('\n').slice(0, 4).join(' | '));
  expect(dlgText).toContain('alongside');
  await page.screenshot({ path: path.join(OUT, 'road-parley.png') });

  // Take leave and return to the map (disposes the scene, dismounts the column).
  await page.locator('.dlg-leave').click();
  await page.evaluate(() => window.__sovereign.goto('overworld'));
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.join(OUT, 'road-back-to-map.png') });

  console.log('CONSOLE (errors):');
  for (const l of logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror'))) {
    console.log(' ', l);
  }

  // Leave the world grounded for whatever runs next.
  await settleJourney(request);
});
