/**
 * WebGPU click check — the one lane the Playwright suite cannot reach.
 *
 * Playwright's bundled Chromium has no dxil.dll, so `pixel-pick-look.spec.ts`
 * always rasterises on WebGL2 and PASSED while every click was dead on the
 * engine the game actually prefers (2026-09-20: GPUPicker on WebGPU threw
 * "offset is out of bounds" on the near-miss ring and read the mirror row).
 * This script drives the installed Chrome (`channel: 'chrome'`), which does
 * have WebGPU, against an already-running stack (vite on :5173, backend on
 * :8000 — `npm run see` starts both, or start them by hand), and prints what
 * a right-click on a soul's body, the floor beside her, and bare floor gave.
 *
 *   node test/tools/webgpu-pick-check.mjs          # WebGPU via Chrome
 *   GL=1 node test/tools/webgpu-pick-check.mjs     # same clicks on WebGL2
 *   HEADED=1 ...                                   # watch it
 *
 * Expected: ENGINE says WebGPU; BODY's title is her name; BESIDE has
 * "Move here" and no name. Anything else is a regression.
 */
import { chromium } from 'playwright';

const browser = await chromium.launch({
  channel: process.env.CHANNEL ?? 'chrome',
  headless: process.env.HEADED !== '1',
  args: ['--enable-unsafe-webgpu', '--ignore-gpu-blocklist', '--use-angle=d3d11'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`));
await page.goto('http://localhost:5173/?gfx=medium' + (process.env.GL ? '&gl=1' : ''));
await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, { timeout: 90000 });
console.log('ENGINE', logs.filter((l) => l.includes('[engine]')).map((l) => l.slice(0, 80)).join(' | '));

const keep = await page.evaluate(async () => {
  const api = 'http://127.0.0.1:8000';
  const world = await (await fetch(`${api}/api/world/overworld`)).json();
  const fort = world.locations.find((l) => l.type === 'Fortification');
  const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
  const idx = s.layout.buildings.findIndex((b) => b.name === 'Keep');
  const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
  const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
  const hall = b.rooms.find((r) => r.name === 'Great Hall') ?? b.rooms[0];
  await fetch(`${api}/api/dev/teleport/${hall.id}`);
  return lot.structure_id;
});
await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
await page.waitForTimeout(9000);

const targets = await page.evaluate(() => {
  const scene = window.__sovereign.scene();
  const vp = scene.getEngine().getRenderingCanvas().getBoundingClientRect();
  const out = [];
  const seen = new Set();
  for (const m of scene.meshes) {
    const md = m.metadata;
    if (!md?.liveNpc || !m.isEnabled() || !m.name.endsWith(':pick')) continue;
    if (seen.has(md.liveNpc.id)) continue;
    seen.add(md.liveNpc.id);
    const crown = md.crown?.();
    if (!crown) continue;
    const head = crown.getAbsolutePosition();
    const root = m.getAbsolutePosition();
    const V = head.constructor;
    const M = scene.getTransformMatrix().constructor;
    const project = (p) => {
      const s = V.Project(p, M.Identity(), scene.getTransformMatrix(), { x: 0, y: 0, width: vp.width, height: vp.height });
      return { x: s.x, y: s.y };
    };
    out.push({ name: md.liveNpc.name, torso: project(head.add(root).scale(0.5)), feet: project(root) });
  }
  return out.filter((t) => t.torso.x > 80 && t.torso.x < vp.width - 80 && t.torso.y > 80 && t.torso.y < vp.height - 80);
});
if (!targets.length) {
  console.log('NO SOUL ON SCREEN — nothing to click');
  await browser.close();
  process.exit(2);
}
const t = targets[0];
console.log('TARGET', t.name);

const rightClick = async (label, x, y) => {
  await page.mouse.move(x, y);
  await page.waitForTimeout(150);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(2500);
  // Only a VISIBLE menu counts: a hidden one keeps its last list in the DOM,
  // and reading that once made a click on nothing look like it re-opened
  // the previous soul's menu.
  const titles = await page.locator('.ctx-menu:visible .ctx-title').allTextContents();
  const items = await page.locator('.ctx-menu:visible .ctx-item').allTextContents();
  console.log(label, JSON.stringify({ title: titles[0] ?? null, items: items.slice(0, 4) }));
  await page.mouse.click(12, 12);
  await page.waitForTimeout(300);
  return { title: titles[0] ?? null, items };
};
const body = await rightClick('BODY', t.torso.x, t.torso.y);
const beside = await rightClick('BESIDE', t.feet.x + 48, t.feet.y + 6);
await rightClick('BODY-AGAIN', t.torso.x, t.torso.y);
// A click on NOTHING interactable (a screen spot where the ray finds no
// mesh) must leave no menu on screen — and must close one that was open.
const nowhere = await page.evaluate(() => {
  const scene = window.__sovereign.scene();
  const vp = scene.getEngine().getRenderingCanvas().getBoundingClientRect();
  for (let y = vp.height - 40; y > 40; y -= 40) for (let x = 40; x < vp.width - 40; x += 80) {
    if (!scene.pick(x, y, (m) => m.isEnabled() && m.isPickable)?.hit) return { x, y };
  }
  return null;
});
let nothing = { title: null, items: [] };
if (nowhere) {
  await page.mouse.move(t.torso.x, t.torso.y); await page.mouse.down({ button: 'right' }); await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(1500); // her menu is open now...
  await page.mouse.move(nowhere.x, nowhere.y); await page.mouse.down({ button: 'right' }); await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(1500);
  nothing.title = (await page.locator('.ctx-menu:visible .ctx-title').allTextContents())[0] ?? null;
  nothing.items = await page.locator('.ctx-menu:visible .ctx-item').allTextContents();
  console.log('NOTHING', JSON.stringify({ at: nowhere, ...nothing }));
} else console.log('NOTHING: no empty spot on screen to click');
const bad = logs.filter((l) => /pageerror|pixelPick\]/.test(l)).map((l) => l.slice(0, 200));
console.log('PICKER WARNINGS / PAGE ERRORS', JSON.stringify(bad));
await browser.close();

const ok = body.title?.trim().toLowerCase() === t.name.trim().toLowerCase()
  && beside.title === null && beside.items.join('|').includes('Move here') && bad.length === 0
  && nothing.title === null && nothing.items.length === 0;
console.log(ok ? 'OK' : 'REGRESSION');
process.exit(ok ? 0 : 1);
