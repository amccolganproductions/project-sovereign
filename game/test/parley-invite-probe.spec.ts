import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Parley-invite probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test parley-invite-probe
 *
 * A conversation is a thing you ADD to. Right-clicking a second person while
 * a parley was open used to offer "Speak with them", which opened a fresh box
 * over the first talk: new title, transcript wiped, and the SERVER none the
 * wiser — so the previous partner went on answering under the new name. This
 * drives the REAL right-click (a projected wisp, a real mouse event, the real
 * menu) and asserts the offer changes with the state of the talk:
 *
 *   no parley  → "Speak with them"
 *   in parley  → "Bring them into the talk", and taking it grows the roster
 *
 * LLM-free: opening the box and calling someone over are both server state,
 * not model turns.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

/**
 * Screen coords of a wisp — Babylon's own projection, driven without an
 * import: the `Project`/`Identity` statics hang off the constructors of the
 * Vector3 and Matrix the scene hands back. The wisp carries its metadata on
 * both the core mesh and a fatter invisible pick volume; aim at the fattest,
 * which is exactly what a player's cursor lands on.
 */
async function wispAt(
  page: import('@playwright/test').Page,
  cid: string,
): Promise<{ x: number; y: number } | null> {
  return page.evaluate((id) => {
    type Vec = {
      constructor: {
        Project(v: unknown, w: unknown, t: unknown, vp: unknown): { x: number; y: number };
      };
    };
    type Mesh = {
      metadata?: { liveNpc?: { id: string } };
      getBoundingInfo(): { boundingSphere: { centerWorld: Vec; radiusWorld: number } };
    };
    const scene = window.__sovereign.scene() as unknown as {
      meshes: Mesh[];
      getEngine(): { getRenderWidth(): number; getRenderHeight(): number };
      getTransformMatrix(): { constructor: { Identity(): unknown } };
      activeCamera: { viewport: { toGlobal(w: number, h: number): unknown } } | null;
    };
    if (!scene?.activeCamera) return null;
    const hits = scene.meshes.filter((m) => m.metadata?.liveNpc?.id === id);
    if (hits.length === 0) return null;
    const mesh = hits.reduce((a, b) =>
      a.getBoundingInfo().boundingSphere.radiusWorld >=
      b.getBoundingInfo().boundingSphere.radiusWorld
        ? a
        : b,
    );
    const centre = mesh.getBoundingInfo().boundingSphere.centerWorld;
    const eng = scene.getEngine();
    const view = scene.getTransformMatrix();
    const vp = scene.activeCamera.viewport.toGlobal(eng.getRenderWidth(), eng.getRenderHeight());
    const p = centre.constructor.Project(centre, view.constructor.Identity(), view, vp);
    return { x: Math.round(p.x), y: Math.round(p.y) };
  }, cid);
}

async function rightClick(page: import('@playwright/test').Page, at: { x: number; y: number }) {
  await page.mouse.move(at.x, at.y);
  await page.mouse.down({ button: 'right' });
  await page.mouse.up({ button: 'right' });
  await page.waitForTimeout(250);
}

/** Dismiss the context menu with a click away from it. NOT Escape — that
 *  key belongs to the pause menu, whose dim layer then eats every click. */
async function dismissMenu(page: import('@playwright/test').Page) {
  await page.mouse.click(12, 12);
  await page.waitForTimeout(200);
}

test('the person menu offers the talk you are in, not a second one', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Stand in the keep at a lively hour, exactly as the dock probe does.
  const keep = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[]).find(
      (l) => l.type === 'Fortification',
    )!;
    await (await fetch(`${api}/api/dev/plan_audit/${fort.id}`)).json();
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[]).findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    const hall = (b.rooms as { id: string; name: string }[]).find((r) => r.name === 'Great Hall')!;
    await fetch(`${api}/api/dev/teleport/${hall.id}`);
    const t = await (await post('/api/tick', { minutes: 1 })).json();
    const [hh, mm] = (t.time as string).split(':').map(Number);
    const delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440;
    if (delta) await post('/api/tick', { minutes: delta });
    return lot.structure_id as string;
  }, API);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep);
  await page.waitForTimeout(4500);

  const room = await page.evaluate(
    async (api) => (await (await fetch(`${api}/api/room`)).json()) as {
      npcs: { id: string; name: string }[];
    },
    API,
  );
  expect(room.npcs.length, 'at least two souls share the hall').toBeGreaterThan(1);
  const [first, second] = room.npcs;
  console.log(`HALL: ${room.npcs.length} present — talking to ${first.name}, calling ${second.name}`);

  // --- solo: the menu offers a conversation --------------------------------
  const spot = await wispAt(page, second.id);
  expect(spot, `${second.name} has a wisp on screen`).not.toBeNull();
  await rightClick(page, spot!);
  const menu = page.locator('.ctx-menu');
  await expect(menu, 'the person menu opens').toBeVisible();
  const soloLabels = await menu.locator('.ctx-item').allTextContents();
  console.log(`MENU (solo): ${soloLabels.join(' | ')}`);
  expect(soloLabels.some((l) => l.includes('Speak with them'))).toBe(true);
  expect(soloLabels.some((l) => l.includes('Bring them into the talk'))).toBe(false);
  await dismissMenu(page);

  // --- in a parley: the menu offers to call them OVER ----------------------
  await page.evaluate((cid) => window.__sovereignTalk?.(cid), first.id);
  await expect(page.locator('.dialogue-panel'), 'the parley window opens').toBeVisible();

  // The column is docked over half the screen and would swallow the click.
  // Set the talk aside — minimized is still live (the chip counts what you
  // miss), which is exactly the state the menu keys off.
  await page.locator('.dlg-min').click();
  await page.waitForTimeout(300);
  await expect(page.locator('.parley-chip'), 'the talk waits in its chip').toBeVisible();

  const spot2 = await wispAt(page, second.id);
  await rightClick(page, spot2 ?? spot!);
  await expect(menu, 'the person menu opens mid-parley').toBeVisible();
  const parleyLabels = await menu.locator('.ctx-item').allTextContents();
  console.log(`MENU (in parley): ${parleyLabels.join(' | ')}`);
  await page.screenshot({ path: path.join(OUT, 'parley-invite-menu.png') });
  expect(
    parleyLabels.some((l) => l.includes('Bring them into the talk')),
    'mid-parley the offer is to call them over',
  ).toBe(true);
  expect(
    parleyLabels.some((l) => l.includes('Speak with them')),
    'and NOT to open a second conversation',
  ).toBe(false);

  // --- taking it grows the conversation ------------------------------------
  await menu.locator('.ctx-item', { hasText: 'Bring them into the talk' }).click();

  // Being called over MINTS an unminted soul's sheet on the way in — a hall
  // is mostly LOD staff — so this is a real round trip, not a flag flip.
  const roster = async () =>
    page.evaluate(
      async (api) =>
        ((await (await fetch(`${api}/api/room`)).json()) as { active_parley_members: string[] })
          .active_parley_members,
      API,
    );
  await expect
    .poll(async () => (await roster()).length, { timeout: 90_000 })
    .toBeGreaterThan(1);
  const members = await roster();
  console.log(`SERVER ROSTER: ${members.length} in the talk`);
  expect(members, 'the first partner is still in it').toContain(first.id);
  expect(members, 'and the newcomer joined').toContain(second.id);

  // Take the talk back out of its chip — the rail hangs off the open column.
  await page.locator('.parley-chip').click();
  await page.waitForTimeout(400);
  const cards = page.locator('.parley-rail .pr-card');
  await expect(cards, 'the rail shows both of them').toHaveCount(2);
  // Scoped: the overheard feed carries a .dlg-log of its own.
  const log = await page.locator('.dialogue-panel .dlg-log').textContent();
  expect(log ?? '', 'the join is narrated in the transcript').toContain('joins the conversation');
  await page.screenshot({ path: path.join(OUT, 'parley-invite-rail.png') });

  // --- and they are not offered a second invitation ------------------------
  await page.locator('.dlg-min').click();
  await page.waitForTimeout(300);
  const spot3 = await wispAt(page, second.id);
  await rightClick(page, spot3 ?? spot!);
  const againLabels = await menu.locator('.ctx-item').allTextContents();
  console.log(`MENU (already in it): ${againLabels.join(' | ')}`);
  expect(
    againLabels.some((l) => l.includes('Bring them into the talk')),
    'someone already in the talk is not offered a way into it',
  ).toBe(false);
  await dismissMenu(page);

  // Leave cleanly so the next spec starts in solo.
  await page.evaluate(async (api) => {
    await fetch(`${api}/api/parley/leave`, { method: 'POST' });
  }, API);

  const errors = logs.filter((l) => l.startsWith('error:'));
  console.log(`CONSOLE ERRORS: ${errors.length}`);
  expect(errors.filter((e) => e.includes('parley'))).toHaveLength(0);
});
