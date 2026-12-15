import { test, expect } from '@playwright/test';
import { bootGame } from './helpers';

// Reproduction: the right-click Dossier on an unmet noble flashes and closes.
// Drives the REAL right-click menu on the wisp and records every console
// error and page error while the card renders.
const CID = 'cada8d4a-220a-4c18-bb5d-8af10138adb2';
const API = 'http://127.0.0.1:8000';

test('a stranger dossier stays open (right-click path)', async ({ page }) => {
  test.setTimeout(300_000);
  const errs: string[] = [];
  page.on('pageerror', (e) => errs.push(`pageerror: ${e.message}\n${e.stack ?? ''}`));
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') errs.push(`${m.type()}: ${m.text()}`);
  });
  page.on('response', (r) => { if (/dossier|portrait/.test(r.url())) console.log(`[repro] net ${r.status()} ${r.url()}`); });
  page.on('requestfailed', (r) => { if (/dossier/.test(r.url())) console.log(`[repro] net FAILED ${r.url()} ${r.failure()?.errorText}`); });
  await page.addInitScript(() => {
    try {
      const k = 'sovereign:settings';
      const cur = JSON.parse(localStorage.getItem(k) || '{}');
      cur.debugDossier = true;
      localStorage.setItem(k, JSON.stringify(cur));
    } catch {}
  });
  await bootGame(page);

  const keep = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const forts = (world.locations as { id: string; type: string; name: string }[])
      .filter((l) => l.type === 'Fortification');
    const fort = forts.find((l) => /sedgemoor/i.test(l.name)) ?? forts[0];
    // (typed above; the ids below are this world's)
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const rooms = b.rooms as { id: string; name: string }[];
    const hall = rooms.find((r) => r.name === 'Great Hall') ?? rooms[0];
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    return { id: lot.structure_id as string, fort: fort.name, hall: hall.name };
  }, API);
  console.log(`[repro] keep ${JSON.stringify(keep)}`);
  await page.evaluate((id) => (window as any).__sovereign.goto('interior', { id }), keep.id);
  await page.waitForFunction(() => {
    const sc = (window as any).__sovereign?.scene?.();
    return !!sc?.meshes?.some((x: any) => x.metadata?.liveNpc);
  }, undefined, { timeout: 120_000 });
  await page.waitForTimeout(4000);
  const before = errs.length;

  const pos = await page.evaluate((cid) => {
    const scene = (window as any).__sovereign.scene();
    const all = scene.meshes.filter((x: any) => x.metadata?.liveNpc && x.isEnabled() && x.isVisible);
    const m = all.find((x: any) => x.metadata.liveNpc.id === cid)
      ?? all.find((x: any) => /^A noble lady$/i.test(x.metadata.liveNpc.name)) ?? all[0];
    if (!m) return { err: 'no mesh' };
    const eng = scene.getEngine();
    const c = m.getBoundingInfo().boundingBox.centerWorld;
    // Project by hand: clip = view*proj applied to the world point.
    const tm = scene.getTransformMatrix();
    const mm = tm.m as Float32Array;
    const px = c.x * mm[0] + c.y * mm[4] + c.z * mm[8] + mm[12];
    const py = c.x * mm[1] + c.y * mm[5] + c.z * mm[9] + mm[13];
    const pw = c.x * mm[3] + c.y * mm[7] + c.z * mm[11] + mm[15];
    const nx = px / pw, ny = py / pw;
    const r = eng.getRenderingCanvas().getBoundingClientRect();
    return {
      name: m.name, id: m.metadata.liveNpc.id, npc: m.metadata.liveNpc.name, meta: JSON.stringify(m.metadata.liveNpc),
      x: r.left + (nx * 0.5 + 0.5) * r.width,
      y: r.top + (1 - (ny * 0.5 + 0.5)) * r.height,
      candidates: all.map((x: any) => x.metadata.liveNpc.name),
    };
  }, CID);
  console.log(`[repro] target ${JSON.stringify(pos)}`);
  expect((pos as any).x, 'the wisp projects on screen').toBeDefined();
  const { x, y } = pos as { x: number; y: number };
  await page.mouse.move(x, y);
  await page.waitForTimeout(300);
  await page.mouse.click(x, y, { button: 'right' });
  const menu = page.locator('.ctx-menu');
  await expect(menu).toBeVisible({ timeout: 5000 });
  console.log(`[repro] menu title: ${await page.locator('.ctx-title').first().textContent().catch(() => '?')}`);
  await page.screenshot({ path: 'test/out/dossier-stranger-menu.png' });
  const item = page.locator('.ctx-item', { hasText: 'Dossier' });
  await expect(item).toBeVisible({ timeout: 2000 });
  await item.click();
  const card = page.locator('.char-card');
  await page.waitForTimeout(300);
  const vis0 = await card.first().isVisible().catch(() => false);
  await page.waitForTimeout(2500);
  const vis1 = await card.first().isVisible().catch(() => false);
  const title = await page.locator('.cc-title').first().textContent().catch(() => '?');
  console.log(`[repro] card visible at +0.3s=${vis0} at +2.8s=${vis1} title=${title}`);
  for (const e of errs.slice(before)) console.log(`[repro] ${e}`);
  await page.screenshot({ path: 'test/out/dossier-stranger-repro.png' });
  expect(vis1).toBe(true);
});

test('juliana dossier with debug on via the probe door', async ({ page }) => {
  test.setTimeout(300_000);
  const errs: string[] = [];
  page.on('pageerror', (e) => errs.push(`pageerror: ${e.message}\n${e.stack ?? ''}`));
  page.on('console', (m) => { if (m.type() === 'error') errs.push(`error: ${m.text()}`); });
  page.on('response', (r) => { if (/dossier/.test(r.url())) console.log(`[repro2] net ${r.status()} ${r.url()}`); });
  await page.addInitScript(() => {
    try {
      const k = 'sovereign:settings';
      const cur = JSON.parse(localStorage.getItem(k) || '{}');
      cur.debugDossier = true;
      localStorage.setItem(k, JSON.stringify(cur));
    } catch {}
  });
  await bootGame(page);
  await page.waitForTimeout(3000);
  const outcome = await page.evaluate(async (cid) => {
    try { await (window as any).__sovereign.dossier(cid); return 'ok'; }
    catch (e: any) { return `threw: ${e?.message}\n${e?.stack}`; }
  }, CID);
  console.log(`[repro2] dossier() -> ${outcome}`);
  await page.waitForTimeout(2500);
  const vis = await page.locator('.char-card').first().isVisible().catch(() => false);
  console.log(`[repro2] visible=${vis} title=${await page.locator('.cc-title').first().textContent().catch(() => '?')}`);
  for (const e of errs) console.log(`[repro2] ${e}`);
  expect(outcome).toBe('ok');
  expect(vis).toBe(true);
});
