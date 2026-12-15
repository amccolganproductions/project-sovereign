import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Ghost-figure probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test ghost-probe
 * M1 scope: the PLAYER wears the ghost figure (hooded robed silhouette,
 * custom shader, glow) in the settlement. Frames the player up close and
 * takes three screenshots ~600ms apart so the robe billow and arm sway can
 * be judged between frames. Asserts the figure mesh exists, the flame core
 * is retired but alive (visibility 0 — the label/debug contract), and the
 * draw-call budget holds.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the player wears the ghost figure', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Presence mode (walkable streets + player wisp) only exists where the
  // player actually IS — an arbitrary settlement is spyglass-only.
  const sid = await page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    const chain = hud.location.chain as { id: string; kind?: string; type?: string }[];
    const world = await (await fetch('http://127.0.0.1:8000/api/world/overworld')).json();
    const locIds = new Set((world.locations as { id: string }[]).map((l) => l.id));
    const here = chain.find((l) => locIds.has(l.id));
    return here?.id ?? null;
  });
  expect(sid, 'player stands in a mapped settlement').not.toBeNull();
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id: id!, focusPlayer: true }),
    sid,
  );
  await page.waitForTimeout(6000);

  // Frame the player up close (figure fills a good part of the frame).
  const dbg = await page.evaluate(() => ({
    tier: window.__sovereign.tier(),
    wisps: window.__sovereign
      .meshes()
      .filter((m: { name: string }) => m.name.includes('wisp'))
      .map((m: { name: string; enabled: boolean }) => `${m.name}:${m.enabled}`),
  }));
  console.log('DBG:', JSON.stringify(dbg));
  console.log('CONSOLE SO FAR:\n' + logs.join('\n'));
  const pos = await page.evaluate(() => window.__sovereign.follow.worldOf('player'));
  expect(pos, 'player wisp resolves via debug follow').not.toBeNull();
  await page.evaluate(
    ({ x, z }) => window.__sovereign.view(x, z, 11),
    { x: pos!.x, z: pos!.z },
  );
  await page.waitForTimeout(1500);

  for (let i = 0; i < 3; i++) {
    await page.screenshot({ path: path.join(OUT, `ghost-player-${i}.png`) });
    await page.waitForTimeout(600);
  }

  const check = await page.evaluate(() => {
    const ms = window.__sovereign.meshes();
    const figure = ms.find((m: { name: string }) => m.name === 'wisp:player:figure');
    const core = ms.find((m: { name: string }) => m.name === 'wisp:player:core');
    const stats = window.__sovereign.stats();
    return {
      figure: figure ? { verts: figure.verts, enabled: figure.enabled, material: figure.material } : null,
      core: core ? { enabled: core.enabled } : null,
      drawCalls: stats.drawCalls as number,
    };
  });
  console.log('GHOST CHECK:', JSON.stringify(check));

  expect(check.figure, 'player figure mesh exists').not.toBeNull();
  expect(check.figure!.enabled, 'figure enabled').toBe(true);
  expect(check.figure!.verts, 'figure has real geometry').toBeGreaterThan(500);
  expect(check.figure!.material, 'ghost shader material bound').toContain('ghost');
  expect(check.core, 'flame core survives (label/debug contract)').not.toBeNull();
  expect(check.core!.enabled, 'flame core stays enabled').toBe(true);
  expect(check.drawCalls, 'draw budget holds').toBeLessThan(400);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('the ghostgrid lineup — silhouettes differ, arms sway', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await page.goto('/?ghostgrid=1');
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 60_000,
  });

  const sid = await page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    const chain = hud.location.chain as { id: string }[];
    const world = await (await fetch('http://127.0.0.1:8000/api/world/overworld')).json();
    const locIds = new Set((world.locations as { id: string }[]).map((l) => l.id));
    return chain.find((l) => locIds.has(l.id))?.id ?? null;
  });
  expect(sid, 'player stands in a mapped settlement').not.toBeNull();
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id: id!, focusPlayer: true }),
    sid,
  );
  await page.waitForTimeout(6000);

  const pos = await page.evaluate(() => window.__sovereign.follow.worldOf('player'));
  expect(pos).not.toBeNull();
  // The lineup stands 5 units in front of the player; frame it wide.
  await page.evaluate(
    ({ x, z }) => window.__sovereign.view(x, z + 5, 22),
    { x: pos!.x, z: pos!.z },
  );
  await page.waitForTimeout(1500);

  for (let i = 0; i < 3; i++) {
    await page.screenshot({ path: path.join(OUT, `ghostgrid-${i}.png`) });
    await page.waitForTimeout(700);
  }

  // Close-up on three figures for judging weave, hood, and arm sway.
  await page.evaluate(
    ({ x, z }) => window.__sovereign.view(x - 4.8, z + 5, 9),
    { x: pos!.x, z: pos!.z },
  );
  await page.waitForTimeout(1200);
  for (let i = 0; i < 3; i++) {
    await page.screenshot({ path: path.join(OUT, `ghostgrid-close-${i}.png`) });
    await page.waitForTimeout(700);
  }

  const figures = await page.evaluate(
    () =>
      window.__sovereign
        .meshes()
        .filter((m: { name: string }) => m.name.startsWith('wisp:ghostgrid:') && m.name.endsWith(':figure'))
        .length,
  );
  console.log(`GRID FIGURES: ${figures}`);
  expect(figures, 'all nine lineup figures exist (incl. the reformed)').toBe(9);

  // The reform demo soul: flame at t≈0, staged reform at t≈3s. The waits
  // above put us well past it — verify the transition completed and the
  // core mesh survived (label/debug contract). The frames below re-run it
  // visually by reloading fresh and catching the window.
  const reformed = await page.evaluate(() => {
    const ms = window.__sovereign.meshes();
    return {
      figure: ms.some((m: { name: string }) => m.name === 'wisp:ghostgrid:reform:figure'),
      core: ms.find((m: { name: string }) => m.name === 'wisp:ghostgrid:reform:core')?.enabled ?? false,
      logDone: true,
    };
  });
  expect(reformed.figure, 'reform demo produced a figure').toBe(true);
  expect(reformed.core, 'reform demo kept its flame core enabled').toBe(true);
  expect(
    logs.some((l) => l.includes('[ghostgrid] reform complete')),
    'reform promise resolved',
  ).toBe(true);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('the dinner hall full of figures holds the draw budget', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  const setup = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const hud = await (await fetch(`${api}/api/player/hud`)).json();
    const chain = hud.location.chain as { id: string }[];
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const locIds = new Set((world.locations as { id: string }[]).map((l) => l.id));
    const fortId = chain.find((l) => locIds.has(l.id))!.id;
    await (await fetch(`${api}/api/dev/plan_audit/${fortId}`)).json();
    const s = await (await fetch(`${api}/api/world/settlement/${fortId}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fortId}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall')!;
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return lot.structure_id as string;
  });

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup);
  await page.waitForTimeout(6000);
  await page.screenshot({ path: path.join(OUT, 'ghost-dinner-hall.png') });

  const stats = await page.evaluate(() => {
    const figures = window.__sovereign
      .meshes()
      .filter((m: { name: string }) => m.name.endsWith(':figure')).length;
    return { figures, drawCalls: window.__sovereign.stats().drawCalls as number };
  });
  console.log(`DINNER: ${stats.figures} figures, ${stats.drawCalls} draw calls`);
  // Where the player currently stands may be a FOREIGN keep (probes move
  // them) — then the hall is rightly all stranger-flames and only the player
  // wears a figure. At home, the whole known household does (44+ verified).
  expect(stats.figures, 'at least the player dines as a figure').toBeGreaterThanOrEqual(1);
  expect(stats.drawCalls, 'the hall holds the budget').toBeLessThan(400);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});

test('the reform moment — flame draws up, figure burns in', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await page.goto('/?ghostgrid=1');
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 60_000,
  });

  const sid = await page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    const chain = hud.location.chain as { id: string }[];
    const world = await (await fetch('http://127.0.0.1:8000/api/world/overworld')).json();
    const locIds = new Set((world.locations as { id: string }[]).map((l) => l.id));
    return chain.find((l) => locIds.has(l.id))?.id ?? null;
  });
  await page.evaluate(
    (id) => window.__sovereign.goto('settlement', { id: id!, focusPlayer: true }),
    sid,
  );
  // The demo soul ignites its reform 6s after the street builds. Land the
  // camera on IT (side angle, past the player's pennant) with time to spare,
  // then film: before / phase A / phase B / settled.
  await page.waitForTimeout(1500);
  const pos = await page.evaluate(() => window.__sovereign.follow.worldOf('player'));
  expect(pos).not.toBeNull();
  await page.evaluate(
    ({ x, z }) => window.__sovereign.view(x, z + 8, 7, 1.9),
    { x: pos!.x, z: pos!.z },
  );
  await page.waitForTimeout(3200); // camera settled; flame still burning
  for (const [i, wait] of [[0, 0], [1, 1700], [2, 700], [3, 700], [4, 900]] as [number, number][]) {
    await page.waitForTimeout(wait);
    await page.screenshot({ path: path.join(OUT, `ghost-reform-${i}.png`) });
  }

  await page.waitForTimeout(800);
  const after = await page.evaluate(() => ({
    figure: window.__sovereign
      .meshes()
      .some((m: { name: string }) => m.name === 'wisp:ghostgrid:reform:figure'),
    done: true,
  }));
  expect(after.figure, 'the reformed figure stands').toBe(true);
  expect(
    logs.some((l) => l.includes('[ghostgrid] reform complete')),
    'reform resolved',
  ).toBe(true);

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
