import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Parley dock probe (walk-and-talk overhaul C1-C6) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test parley-dock-probe
 *
 * Asserts the WINDOW itself, LLM-free: the docked full-height column, the
 * mini-dossier rail (click → dossier ABOVE the parley — the z-order used to
 * invert; right-click → "Request they follow"), minimize to the chip (Escape
 * restores before anything closes), the ⇄ side flip, the latched whisper
 * toggle, and the explicit interject hook.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

const API = 'http://127.0.0.1:8000';

test('the dock: column, rail, z-order, minimize, side, latch', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  // Stand the player in their keep's Great Hall at a lively hour (10:15).
  const setup = await page.evaluate(async (api) => {
    const post = (p: string, body: unknown) =>
      fetch(api + p, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string; name: string }[]).find(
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
    return { keep: lot.structure_id as string, fort: fort.name };
  }, API);
  console.log(`CASTLE: ${setup.fort}`);

  await page.evaluate((id) => window.__sovereign.goto('interior', { id }), setup.keep);
  await page.waitForTimeout(4500);

  const mark = await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    const first = ((r.npcs as { id: string; name: string }[]) ?? [])[0];
    return first ?? null;
  }, API);
  expect(mark, 'someone shares the hall').not.toBeNull();

  const talked = await page.evaluate((cid) => window.__sovereignTalk?.(cid), mark!.id);
  console.log(`TALK OPENED: ${talked}`);
  const panel = page.locator('.dialogue-panel');
  await expect(panel, 'the parley window opens').toBeVisible();

  // --- the docked column -------------------------------------------------
  const vp = page.viewportSize()!;
  const box = (await panel.boundingBox())!;
  console.log(`DOCK: x=${box.x.toFixed(0)} w=${box.width.toFixed(0)} h=${box.height.toFixed(0)} (vp ${vp.width}x${vp.height})`);
  expect(box.x, 'docked to the right edge').toBeGreaterThan(vp.width * 0.55);
  expect(box.height, 'runs the height of the screen').toBeGreaterThan(vp.height * 0.7);

  // --- the mini-dossier rail ----------------------------------------------
  const card = page.locator('.parley-rail .pr-card').first();
  await expect(card, 'the rail holds a card for the partner').toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'parley-dock.png') });

  // Click → the full dossier, ABOVE the parley (the z-order used to invert).
  await card.click();
  const veil = page.locator('.char-card-veil');
  await expect(veil, 'the dossier opens from the rail').toBeVisible();
  // Let the chronicles finish answering before Escape — a payload landing
  // after the close used to resurrect the veil over the whole screen.
  await expect(veil.locator('.cc-loading')).toBeHidden({ timeout: 30_000 });
  const [zVeil, zPanel] = await page.evaluate(() => [
    +getComputedStyle(document.querySelector('.char-card-veil')!).zIndex,
    +getComputedStyle(document.querySelector('.dialogue-panel')!).zIndex,
  ]);
  console.log(`Z: veil=${zVeil} panel=${zPanel}`);
  expect(zVeil, 'the newest window sits on top').toBeGreaterThan(zPanel);
  await page.screenshot({ path: path.join(OUT, 'zorder-card.png') });
  await page.keyboard.press('Escape');
  await expect(veil).toBeHidden();
  await expect(panel, 'Escape peeled the card, not the parley').toBeVisible();

  // Right-click → the walk verbs.
  await card.click({ button: 'right' });
  await expect(
    page.locator('.ctx-menu >> text=Request they follow'),
    'the rail menu offers the walk',
  ).toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'rail-menu.png') });
  await page.keyboard.press('Escape');

  // --- minimize: the talk set aside, not ended ---------------------------
  await page.locator('.dlg-min').click();
  await expect(panel).toBeHidden();
  const chip = page.locator('.parley-chip');
  await expect(chip, 'the talk collapses to the dock chip').toBeVisible();
  await page.screenshot({ path: path.join(OUT, 'parley-min-chip.png') });
  await page.keyboard.press('Escape'); // Escape peels the chip first…
  await expect(panel, '…restoring, never closing').toBeVisible();
  await expect(chip).toBeHidden();

  // --- the ⇄ side flip ----------------------------------------------------
  await page.locator('.dlg-side').click();
  const boxLeft = (await panel.boundingBox())!;
  expect(boxLeft.x, 'flipped to the left edge').toBeLessThan(vp.width * 0.45);
  const bodyClass = await page.evaluate(() => document.body.className);
  expect(bodyClass).toContain('parley-dock-left');
  await page.screenshot({ path: path.join(OUT, 'parley-left.png') });
  await page.locator('.dlg-side').click(); // back to the right for the rest

  // --- the ✕ on a rail card (field report #2) -----------------------------
  // Presence says they walk with you; the ✕ must fire the release AND
  // clear the chip at once (optimistic — mid-parley the next roster can
  // lag many seconds, and a lingering chip read as the ✕ doing nothing).
  await page.evaluate((cid) => {
    window.dispatchEvent(
      new CustomEvent('sovereign:presence', {
        detail: {
          npcs: [{ id: cid, name: 'A ruler', met: true, mood: 'calm', following_you: true }],
        },
      }),
    );
  }, mark!.id);
  const followRow = page.locator('.parley-rail .pr-follow');
  await expect(followRow, 'the with-you chip shows').toBeVisible();
  const relReq = page.waitForRequest((r) => r.url().includes('/api/follow/release/'));
  await page.locator('.pr-unfollow').click();
  await relReq;
  await expect(followRow, 'the chip clears at once (optimistic)').toBeHidden();
  await expect(panel, 'the talk goes on').toBeVisible();
  await expect(veil, 'the ✕ never opens the dossier').toBeHidden();

  // --- the whisper LATCH --------------------------------------------------
  const toggle = page.locator('.dlg-whisper-toggle');
  await toggle.click();
  await expect(toggle).toHaveClass(/on/);
  // A turn (even one the headless mind engine fumbles) must NOT reset it —
  // the old code mirrored the NPC's voice into the toggle every reply.
  await page.evaluate(() => window.__sovereignSay?.('We speak softly of the steward.'));
  await page.waitForTimeout(2500);
  await expect(toggle, 'the whisper latch holds through turns').toHaveClass(/on/);

  // --- the interject hook (cadence is webdriver-off; the hook is explicit) --
  const spoke = await page.evaluate(() => window.__sovereignInterject?.());
  console.log(`INTERJECT: ${spoke}`);
  expect(typeof spoke, 'the interject hook answers').toBe('boolean');

  // Escape closes the talk itself (the one true path).
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log('ERRORS:', errors.length ? errors.join('\n') : '(none)');
  expect(errors, 'no console errors').toEqual([]);
});
