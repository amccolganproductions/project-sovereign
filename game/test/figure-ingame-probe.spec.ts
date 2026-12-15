import { test } from '@playwright/test';
import { BACKEND, bootGame, shot } from './helpers';

/**
 * Figures as they actually render IN GAME, close up — and with the mood aura
 * bisected on and off.
 *
 * The look-dev harness (playwright.figure.config) builds a figure alone on
 * black, at a fixed distance, with no halo billboard and no room around it —
 * so an artefact that only appears in the live scene is invisible there. That
 * is exactly what happened: a hard-edged box around every figure, reported
 * from play, which the hero sheets showed no sign of. This probe reproduced it
 * in one run and the runtime layer-toggle named the culprit in the next.
 *
 * NOTE: it MUTATES its world — it speaks to four souls to make them met (a
 * soul is only a hooded figure once you know them). Probe worlds only.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = BACKEND;

test('figures in the live room, close up', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);

  const stage = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[])
      .find((l) => l.type === 'Fortification')!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json().catch(() => null);
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    // Mid-morning, and stand where the most souls are.
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = String(t.time).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    let best: { id: string; n: number } | null = null;
    for (const rm of rooms) {
      await fetch(`${api}/api/dev/teleport/${rm.id}`);
      const r = await (await fetch(`${api}/api/room`)).json();
      const n = (r.npcs ?? []).length;
      const met = (r.npcs ?? []).filter((x: { met?: boolean }) => x.met === true).length;
      if (!best || met * 10 + n > best.n) best = { id: rm.id, n: met * 10 + n };
      if (met >= 2) break;
    }
    if (best) await fetch(`${api}/api/dev/teleport/${best.id}`);
    // Make them FIGURES. A soul is a hooded figure only once met, and a fresh
    // probe world has met nobody — so speak to a few (canned under NO_LLM;
    // ensure_has_met fires on the first turn) and leave the parley.
    const here = await (await fetch(`${api}/api/room`)).json();
    for (const n of (here.npcs ?? []).slice(0, 4)) {
      await post('/api/chat', { message: 'Well met.', to_npc: n.id });
      await post('/api/parley/leave', {});
    }
    const room = await (await fetch(`${api}/api/room`)).json();
    return {
      keep: lot.structure_id as string,
      npcs: (room.npcs ?? []).length,
      met: (room.npcs ?? []).filter((x: { met?: boolean }) => x.met === true).length,
    };
  }, API);
  console.log(`STAGE: ${stage.npcs} present, ${stage.met} of them MET (figures)`);

  await page.evaluate((id) => {
    window.__sovereignRosterReady = false;
    return window.__sovereign.goto('interior', { id });
  }, stage.keep);
  await page.waitForFunction(() => window.__sovereignRosterReady === true, undefined,
    { timeout: 30_000 });
  await page.waitForTimeout(2500);

  // Point the camera at a body and come in close — the player's own view.
  const aimed = await page.evaluate(() => {
    const names = window.__sovereign.meshes()
      .filter((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))
      .map((m) => m.name);
    const target = names[0];
    if (!target) return null;
    const p = window.__sovereign.meshWorld(target);
    if (!p) return null;
    window.__sovereign.view(p.x, p.z, 6, 0.9);
    return { target, count: names.length };
  });
  console.log(`AIMED: ${aimed ? `${aimed.count} bodies, at ${aimed.target}` : 'no body found'}`);
  await page.waitForTimeout(1500);
  await shot(page, 'ingame-figures-close');

  // FOUR FRAMES, ONE CAMERA. The two earlier one-at-a-time bisects each
  // seemed to clear the boxes, which cannot both be true — so shoot every
  // combination from the identical viewpoint and let the images decide.
  const setAura = (on: boolean) => page.evaluate((v) => {
    const sc = window.__sovereign.scene() as unknown as {
      effectLayers?: { name: string; isEnabled: boolean }[];
    };
    for (const l of sc.effectLayers ?? []) if (l.name === 'wispAura') l.isEnabled = v;
  }, on);
  const setHalos = (on: boolean) => page.evaluate((v) => {
    const sc = window.__sovereign.scene() as unknown as {
      meshes: { name: string; visibility: number }[];
    };
    for (const m of sc.meshes) if (/:halo$/.test(m.name)) m.visibility = v ? 1 : 0;
  }, on);

  for (const [aura, halo, name] of [
    [true, true, 'bisect-a-both'],
    [false, true, 'bisect-b-no-aura'],
    [true, false, 'bisect-c-no-halo'],
    [false, false, 'bisect-d-neither'],
  ] as [boolean, boolean, string][]) {
    await setAura(aura);
    await setHalos(halo);
    await page.waitForTimeout(700);
    await shot(page, name);
  }
  await setAura(true);
  await setHalos(true);

  // A wider read of the same room, for context.
  await page.evaluate(() => {
    const n = window.__sovereign.meshes()
      .find((m) => m.enabled && /^wisp:live:.*:core$/.test(m.name))?.name;
    const p = n ? window.__sovereign.meshWorld(n) : null;
    if (p) window.__sovereign.view(p.x, p.z, 14, 0.9);
  });
  await page.waitForTimeout(1200);
  await shot(page, 'ingame-figures-wide');
});
