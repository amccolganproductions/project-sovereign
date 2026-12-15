/**
 * A bed seats as well as beds: right-click a bed, take "Sit here", and the
 * player perches on the foot edge. DOM + Babylon GUI, no pulse.
 */
import { test, expect } from '@playwright/test';
import path from 'node:path';
import { OUT, bootGame, collectConsole } from './helpers';

test('a bed offers Sit here and seats the player', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page, { gfx: 'medium' });

  const keep = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find((l) => l.type === 'Fortification')!;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    const room = rooms.find((r) => /solar/i.test(r.name))
      ?? rooms.find((r) => /chamber|bed/i.test(r.name)) ?? rooms[0];
    await fetch(`${api}/api/dev/teleport/${room.id}`);
    return { id: lot.structure_id as string, room: room.name };
  });
  console.log('ROOM ' + keep.room);
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep.id);
  await page.waitForTimeout(8000);

  await page.mouse.move(640, 360);
  for (let i = 0; i < 6; i++) { await page.mouse.wheel(0, 400); await page.waitForTimeout(120); }
  await page.waitForTimeout(1500);
  const playerRoom = await page.evaluate(async () =>
    (await (await fetch('http://127.0.0.1:8000/api/room')).json()).player_room as string);
  const bed = await page.evaluate((roomId) => {
    const scene = (window as unknown as { __sovereign: { scene: () => any } }).__sovereign.scene();
    const vp = scene.getEngine().getRenderingCanvas().getBoundingClientRect();
    for (const m of scene.meshes) {
      const st = (m.metadata as { station?: { kind: string; name: string; roomId: string } } | null)?.station;
      if (!st || st.kind !== 'rest' || !m.isEnabled() || st.roomId !== roomId) continue;
      const c = m.getBoundingInfo().boundingSphere.centerWorld;
      const V = c.constructor;
      const M = scene.getTransformMatrix().constructor;
      const p = V.Project(c, M.Identity(), scene.getTransformMatrix(), { x: 0, y: 0, width: vp.width, height: vp.height });
      if (p.x > 40 && p.x < vp.width - 40 && p.y > 40 && p.y < vp.height - 40) return { name: st.name, x: p.x, y: p.y };
    }
    return null;
  }, playerRoom);
  const diag = await page.evaluate((roomId) => {
    const scene = (window as unknown as { __sovereign: { scene: () => any } }).__sovereign.scene();
    const out: string[] = [`player_room=${roomId}`];
    for (const m of scene.meshes) {
      const st = (m.metadata as { station?: { kind: string; name: string; roomId: string } } | null)?.station;
      if (st?.kind === 'rest' && st.roomId === roomId) {
        const c = m.getBoundingInfo().boundingSphere.centerWorld;
        const V = c.constructor; const M = scene.getTransformMatrix().constructor;
        const vp = scene.getEngine().getRenderingCanvas().getBoundingClientRect();
        const q = V.Project(c, M.Identity(), scene.getTransformMatrix(), { x: 0, y: 0, width: vp.width, height: vp.height });
        out.push(`${st.name} en=${m.isEnabled()} at ${q.x.toFixed(0)},${q.y.toFixed(0)} vp=${vp.width}x${vp.height}`);
      }
    }
    return out.slice(0, 12);
  }, playerRoom);
  console.log('DIAG ' + JSON.stringify(diag));
  console.log('BED ' + JSON.stringify(bed));
  expect(bed, 'no bed station on screen').toBeTruthy();

  await page.mouse.move(bed!.x, bed!.y);
  await page.waitForTimeout(150);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(1200);
  const items = await page.locator('.radial-menu .radial-label').allTextContents();
  console.log('ITEMS ' + JSON.stringify(items));
  await page.screenshot({ path: path.join(OUT, 'bed-sit-menu.png') });
  expect(items.join('|').toLowerCase()).toContain('sit here');

  await page.locator('.radial-menu .radial-label', { hasText: /sit here/i }).first().click({ force: true });
  const readPose = () => page.evaluate(async () => {
    const hud = await (await fetch('http://127.0.0.1:8000/api/player/hud')).json();
    return (hud.pose ?? null) as { verb?: string; station?: string } | null;
  });
  await expect.poll(async () => (await readPose())?.verb ?? null, { timeout: 60_000 }).toBe('sit');
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.join(OUT, 'bed-sit-seated.png') });
  const posture = await readPose();
  console.log('POSTURE ' + JSON.stringify(posture));
  const errors = logs.filter((l) => /pageerror/.test(l));
  expect(errors).toEqual([]);
});
