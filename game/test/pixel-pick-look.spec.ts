/**
 * Pixel-exact picking, looked at: a right-click ON a soul's drawn body opens
 * HER menu; a right-click on the floor a hand's breadth beside her does not.
 * Babylon GUI + DOM, no pulse — Playwright can hold it.
 */
import { test, expect } from '@playwright/test';
import path from 'node:path';
import { OUT, bootGame, collectConsole } from './helpers';

interface Target { id: string; name: string; torso: { x: number; y: number }; feet: { x: number; y: number } }

const findTargets = (page: import('@playwright/test').Page) =>
  page.evaluate(() => {
    const scene = (window as unknown as { __sovereign: { scene: () => any } }).__sovereign.scene();
    const vp = scene.getEngine().getRenderingCanvas().getBoundingClientRect();
    const out: Target[] = [];
    const seen = new Set<string>();
    for (const m of scene.meshes) {
      const md = m.metadata as { liveNpc?: { id: string; name: string }; crown?: () => any } | null;
      if (!md?.liveNpc || !m.isEnabled() || !m.name.endsWith(':pick')) continue;
      if (seen.has(md.liveNpc.id)) continue;
      seen.add(md.liveNpc.id);
      const crown = md.crown?.();
      if (!crown) continue;
      const head = crown.getAbsolutePosition();
      const root = m.getAbsolutePosition();
      const V = head.constructor;
      const M = scene.getTransformMatrix().constructor;
      const project = (p: any) => {
        const s = V.Project(p, M.Identity(), scene.getTransformMatrix(),
          { x: 0, y: 0, width: vp.width, height: vp.height });
        return { x: s.x, y: s.y };
      };
      const torsoW = head.add(root).scale(0.5);
      out.push({ id: md.liveNpc.id, name: md.liveNpc.name, torso: project(torsoW), feet: project(root) });
    }
    return out.filter((t) => t.torso.x > 80 && t.torso.x < vp.width - 80 && t.torso.y > 80 && t.torso.y < vp.height - 80);
  });

test('a soul is picked by her pixels, the floor beside her by its own', async ({ page }) => {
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
    const hall = (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall') ?? (b.rooms as { id: string }[])[0];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return lot.structure_id as string;
  });
  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
  await page.waitForTimeout(8000);
  await page.screenshot({ path: path.join(OUT, 'pixel-pick-scene.png') });

  const targets = await findTargets(page);
  console.log('TARGETS ' + JSON.stringify(targets));
  expect(targets.length, 'no live soul with a body on screen').toBeGreaterThan(0);
  const t = targets[0];

  const rightClick = async (x: number, y: number) => {
    await page.mouse.move(x, y);
    await page.waitForTimeout(150);
    await page.mouse.down({ button: 'right' });
    await page.mouse.up({ button: 'right' });
    await page.waitForTimeout(1200);
    // Only a VISIBLE menu: a hidden one still holds its last list in the DOM.
    const titles = await page.locator('.ctx-menu:visible .ctx-title').allTextContents();
    const items = await page.locator('.ctx-menu:visible .ctx-item').allTextContents();
    return { title: titles[0] ?? null, items };
  };

  const onBody = await rightClick(t.torso.x, t.torso.y);
  console.log('ON BODY ' + JSON.stringify(onBody));
  await page.screenshot({ path: path.join(OUT, 'pixel-pick-on-body.png') });
  await page.mouse.click(12, 12);
  await page.waitForTimeout(200);

  const beside = await rightClick(t.feet.x + 48, t.feet.y + 6);
  console.log('BESIDE ' + JSON.stringify(beside));
  await page.screenshot({ path: path.join(OUT, 'pixel-pick-beside.png') });
  await page.mouse.click(12, 12);

  const errors = logs.filter((l) => /pageerror|\[error\]/.test(l));
  console.log('ERRORS ' + JSON.stringify(errors.slice(0, 10)));

  expect(onBody.title?.trim().toLowerCase(), 'a right-click on her body did not open her menu')
    .toBe(t.name.trim().toLowerCase());
  expect(beside.title?.trim().toLowerCase() ?? '', 'a right-click on the floor beside her still opened HER menu')
    .not.toBe(t.name.trim().toLowerCase());
  expect(beside.items.join('|'), 'the floor beside her did not offer Move here').toContain('Move here');
  expect(errors.filter((e) => /pageerror/.test(e))).toEqual([]);
});
