/**
 * ONE RULE FOR NAMES: you learn a thing's name by pointing at it.
 *
 * Room plates used to be permanent, and only on `rooms.slice(0, 20)` -- so
 * which rooms were ever named came down to build order, and a keep with more
 * rooms than that had some that stayed anonymous forever. Sleeping souls had
 * the same shape of bug at a cap of 14.
 *
 * This is DOM-free but still not pulse-driven, so Playwright can hold it: the
 * labels are Babylon GUI blocks read straight off the scene graph.
 */
import { test, expect } from '@playwright/test';
import path from 'node:path';
import { OUT, bootGame } from './helpers';

/** Every world-label TextBlock that is currently VISIBLE, with its text. */
const visibleLabels = (page: import('@playwright/test').Page) =>
  page.evaluate(() => {
    const sc = (window as unknown as { __sovereign?: { scene?: () => {
      textures: unknown[];
    } } }).__sovereign?.scene?.();
    const out: { name: string; text: string }[] = [];
    const walk = (c: { name?: string; text?: string; isVisible?: boolean;
                       children?: unknown[] }) => {
      if (c && typeof c.text === 'string' && c.name && c.isVisible !== false && c.text)
        out.push({ name: c.name, text: c.text });
      for (const k of (c?.children ?? []) as typeof c[]) walk(k);
    };
    for (const t of sc?.textures ?? []) {
      const root = (t as { _rootContainer?: unknown })._rootContainer;
      if (root) walk(root as Parameters<typeof walk>[0]);
    }
    return out;
  });

test('room names appear only under the cursor', async ({ page }) => {
  test.setTimeout(300_000);
  await bootGame(page);

  const keep = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[])
      .find((l) => l.type === 'Fortification')!;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[])
      .find((r) => r.name === 'Great Hall') ?? (b.rooms as { id: string }[])[0];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return lot.structure_id as string;
  });

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
  await page.waitForTimeout(5000);

  // NOTHING should be named before the pointer goes anywhere near a room.
  const idle = await visibleLabels(page);
  const idleRooms = idle.filter((l) => /^label:room:|^roomHover$/.test(l.name) && l.text);
  console.log('IDLE ' + JSON.stringify(idle.map((l) => `${l.name}=${l.text}`)));
  expect(idleRooms, 'a room is named with the cursor nowhere near it').toEqual([]);

  // Sweep the pointer across the middle of the view until a room answers.
  let hovered: string | null = null;
  const vp = page.viewportSize()!;
  for (let i = 2; i <= 8 && !hovered; i++) {
    for (let j = 3; j <= 7 && !hovered; j++) {
      await page.mouse.move((vp.width * i) / 10, (vp.height * j) / 10);
      await page.waitForTimeout(160);
      const now = await visibleLabels(page);
      const hit = now.find((l) => l.name === 'roomHover' && l.text);
      if (hit) hovered = hit.text;
    }
  }
  console.log('HOVERED ' + hovered);
  expect(hovered, 'no room ever named itself under the cursor').toBeTruthy();
  await page.screenshot({ path: path.join(OUT, 'room-hover.png') });

  // And it must let go: point at the sky.
  await page.mouse.move(vp.width * 0.5, 8);
  await page.waitForTimeout(300);
  const after = await visibleLabels(page);
  expect(
    after.find((l) => l.name === 'roomHover' && l.text),
    'the room name stayed up after the cursor left the floor',
  ).toBeFalsy();
});
