import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, bootToMenu, collectConsole, OUT } from './helpers';

/**
 * Menu system visual probe (menus epic) — run explicitly with:
 *   $env:PROBE='1'; npx playwright test menu-probe
 * Walks the start screen, settings, world list, the wizard rite to its
 * review (never forging — that would start a real generation), a mocked
 * generation screen, and the in-game pause menu with its input fences.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

test('the start screen answers before the world', async ({ page }) => {
  const logs = collectConsole(page);
  await bootToMenu(page);
  await page.waitForTimeout(1200); // worlds list fetch settles the buttons
  await page.screenshot({ path: path.join(OUT, 'menu-a-start.png') });

  // The world must be deaf while a menu is up: HUD hotkeys swallowed.
  // (The dossier veil exists hidden from boot — visibility is the tell.)
  await page.keyboard.press('c');
  await page.waitForTimeout(600);
  expect(await cardVisible(page), 'no dossier through the menu').toBeFalsy();
  expect(
    await page
      .locator('.hud-panel')
      .evaluate((n) => (n as HTMLElement).style.display !== 'none')
      .catch(() => false),
    'no HUD panel through the menu',
  ).toBeFalsy();

  // Settings, there and back.
  await page.click('.mm-settings');
  await page.waitForSelector('.mm-set-row');
  await page.screenshot({ path: path.join(OUT, 'menu-b-settings.png') });
  await page.getByRole('button', { name: 'Return' }).click();
  await page.waitForSelector('.mm-continue');

  // The world ledger.
  await page.click('.mm-load');
  await page.waitForSelector('.mm-row', { timeout: 15_000 });
  await page.screenshot({ path: path.join(OUT, 'menu-c-worlds.png') });
  await page.getByRole('button', { name: 'Return' }).click();
  await page.waitForSelector('.mm-continue');

  // The wizard book, page by page to the Seal. Nothing may forge: count every
  // POST /api/worlds (answered 409 should one ever slip through).
  let forges = 0;
  await page.route('**/api/worlds', (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    forges++;
    return route.fulfill({ status: 409, contentType: 'application/json', body: '{"detail":"probe"}' });
  });
  await page.click('.mm-new');
  await page.waitForSelector('.bk-book', { timeout: 15_000 });
  await page.screenshot({ path: path.join(OUT, 'menu-d-wizard-world.png') });
  const next = page.locator('.bk-foot').getByRole('button', { name: /next|forge/i });
  // Roll the Dice sits at the foot of the LEFT page; it is aria-disabled on
  // pages with nothing empty for fate to fill.
  const dice = page.locator('.bk-pl').getByRole('button', { name: /roll the dice/i });
  const title = page.locator('.bk-ttl');
  expect(
    await page.locator('.bk-foot').getByRole('button', { name: 'Next', exact: true }).isVisible(),
    'the first page turns with Next',
  ).toBeTruthy();
  expect(await dice.textContent(), 'the left page offers Roll the Dice').toMatch(/roll the dice/i);

  // All eleven chapters, in order. A faith that keeps further wives and
  // concubines (Sunni Islam) opens the Household, which hides under a one-wife
  // faith — so the walk picks one on the Faith page.
  const CHAPTERS = [
    /the realm/i, /your faith/i, /the lord/i, /the consort/i, /the household/i, /the family/i,
    /the kin/i, /the soul/i, /the body/i, /the tastes/i, /the seal/i,
  ];
  for (let turn = 0; turn < CHAPTERS.length; turn++) {
    const t = (await title.textContent()) ?? '';
    expect(t, `chapter ${turn + 1} of eleven`).toMatch(CHAPTERS[turn]);
    if (/your faith/i.test(t)) {
      await page.getByRole('radiogroup', { name: 'Your faith' }).getByRole('radio', { name: 'Sunni Islam' }).click();
      await page.waitForTimeout(120);
    }
    if (/the consort/i.test(t)) {
      // The old Ruler step's marital chips: Widowed, then Unwed.
      const widowed = page.getByRole('radio', { name: 'Widowed', exact: true });
      const unwed = page.getByRole('radio', { name: 'Unwed', exact: true });
      await widowed.click();
      await page.waitForTimeout(120);
      expect(await widowed.getAttribute('aria-checked'), 'Widowed takes').toBe('true');
      await unwed.click();
      await page.waitForTimeout(120);
      expect(await unwed.getAttribute('aria-checked'), 'Unwed takes').toBe('true');
      expect(await widowed.getAttribute('aria-checked'), 'and lets Widowed go').toBe('false');
    }
    if (turn === CHAPTERS.length - 1) break;
    if (await dice.isEnabled()) await dice.click(); // fills only what is empty
    await page.waitForTimeout(200);
    await next.click();
    await page.waitForTimeout(300);
  }
  expect(await title.textContent(), 'the walk reaches the Seal').toMatch(/seal/i);
  await page.screenshot({ path: path.join(OUT, 'menu-e-wizard-review.png') });
  const forgeVisible = await page
    .locator('.bk-foot')
    .getByRole('button', { name: /forge the world/i })
    .isVisible();
  expect(forgeVisible, 'the Seal offers to forge').toBeTruthy();
  expect(await dice.getAttribute('aria-disabled'), 'Roll the Dice rests on the Seal').toBe('true');

  // The old Review's two world switches, On by default; each flips Off.
  for (const name of ['Painted portraits', 'Kin married at the start']) {
    const sw = page.getByRole('switch', { name });
    expect(await sw.getAttribute('aria-checked'), `${name} starts On`).toBe('true');
    await sw.click();
    await page.waitForTimeout(120);
    expect(await page.getByRole('switch', { name }).getAttribute('aria-checked'), `${name} turns Off`).toBe('false');
  }
  await page.screenshot({ path: path.join(OUT, 'menu-e2-wizard-seal-switches.png') });

  // Escape backs out of the wizard without forging anything.
  await page.keyboard.press('Escape');
  await page.waitForSelector('.mm-continue');
  expect(forges, 'nothing was forged').toBe(0);
  await page.unroute('**/api/worlds');

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  console.log(`console errors: ${errors.length}`);
  for (const e of errors) console.log(`  ${e}`);
  expect(errors, 'menu walk stays error-free').toHaveLength(0);
});

test('wizard chips keep the reader’s place', async ({ page }) => {
  // A pill re-renders the page in place; it must not steal the scroll
  // position (the "clicking Unwed scrolls me to the top" bug). The book's
  // right page scrolls inside itself only when the window leaves it no room —
  // the probe viewport (1280x720) is such a window for The Realm.
  await page.setViewportSize({ width: 1280, height: 720 });
  await bootToMenu(page);
  await page.click('.mm-new');
  await page.waitForSelector('.bk-book', { timeout: 15_000 });
  const next = page.locator('.bk-foot').getByRole('button', { name: /next/i });
  const dice = page.locator('.bk-pl').getByRole('button', { name: /roll the dice/i });

  const body = page.locator('.bk-rbody');
  await body.evaluate((n) => {
    n.scrollTop = 100;
  });
  const before = await body.evaluate((n) => n.scrollTop);
  expect(before, 'the realm page scrolls at probe viewport').toBeGreaterThan(0);

  // Two clicks so at least one genuinely changes the selection.
  await page.getByRole('radio', { name: 'Sleepy' }).click();
  await page.waitForTimeout(120);
  expect(await body.evaluate((n) => n.scrollTop), 'a pill keeps the place').toBeGreaterThan(0);
  await page.getByRole('radio', { name: 'Lurid' }).click();
  await page.waitForTimeout(120);
  expect(await body.evaluate((n) => n.scrollTop), 'another pill keeps the place').toBeGreaterThan(0);

  // Real page turns still start at the head (dice first — an unnamed realm
  // fails validation and Next would refuse to turn the page).
  await dice.click();
  await page.waitForTimeout(200);
  await next.click();
  await page.waitForTimeout(300);
  expect(await body.evaluate((n) => n.scrollTop), 'a new page reads from its head').toBe(0);

  // The old spec pressed Widowed and Unwed on the Ruler step: they live on The
  // Consort now (Faith → Lord → Consort). A married lord of a faith with more
  // wives is the fullest Consort page; the check runs where the page scrolls.
  const title = page.locator('.bk-ttl');
  await page.getByRole('radiogroup', { name: 'Your faith' }).getByRole('radio', { name: 'Tengrism' }).click();
  await page.waitForTimeout(120);
  for (let turn = 0; turn < 3 && !/consort/i.test((await title.textContent()) ?? ''); turn++) {
    if (await dice.isEnabled()) await dice.click();
    await page.waitForTimeout(200);
    await next.click();
    await page.waitForTimeout(300);
  }
  expect(await title.textContent(), 'the walk reaches The Consort').toMatch(/consort/i);
  expect(await body.evaluate((n) => n.scrollTop), 'The Consort reads from its head').toBe(0);
  // Each chip redraws the page in place: the reader's place is kept (only
  // clipped when the redrawn page is shorter than it was).
  for (const name of ['Widowed', 'Unwed']) {
    const room = await body.evaluate((n) => n.scrollHeight - n.clientHeight);
    const at = Math.min(60, Math.max(0, room));
    await body.evaluate((n, y) => {
      n.scrollTop = y;
    }, at);
    await page.getByRole('radio', { name, exact: true }).click();
    await page.waitForTimeout(120);
    expect(await page.getByRole('radio', { name, exact: true }).getAttribute('aria-checked'), `${name} takes`).toBe('true');
    const [top, max] = await body.evaluate((n) => [n.scrollTop, n.scrollHeight - n.clientHeight]);
    console.log(`consort page, ${name}: overflow before ${room}px, scrolled ${at}, after ${top} of ${max}`);
    expect(Math.abs(top - Math.min(at, Math.max(0, max))), `${name} keeps the place`).toBeLessThanOrEqual(1);
  }

  await page.keyboard.press('Escape');
  await page.waitForSelector('.mm-continue');
});

/**
 * The forge, walked through a scripted generation. The percentages below are
 * lifted from a REAL 227 s run (a world's own gen/gen.log) so the
 * screenshots show what a player actually sees, not a made-up curve.
 *
 * This is one of the few screens automation can judge honestly: it is driven
 * by a 1.5 s poll and a fetch, not by the client idle-pulse that
 * navigator.webdriver disables. Nothing here is pulse-driven.
 */
test('the forge reports progress (mocked)', async ({ page }) => {
  let mock = {
    world_id: 'probe-mock',
    status: 'generating',
    stage: 'init',
    pct: 1,
    message: 'Assembling the realm',
  };
  await page.route('**/api/worlds/probe-mock/gen-status', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(mock) }),
  );
  const step = async (
    stage: string,
    pct: number,
    message: string,
    hold = 1700,
  ): Promise<void> => {
    mock = { ...mock, stage, pct, message };
    await page.waitForTimeout(hold);
  };

  await bootToMenu(page);
  await page.evaluate(() =>
    window.__sovereign.menu.open('generating', { worldId: 'probe-mock' }),
  );
  await page.waitForSelector('.gen-bar');
  await page.waitForTimeout(1800); // one poll lands, the bar takes width

  // The ledger of great stages exists and starts on the first of them.
  expect(await page.locator('.gen-step').count(), 'eight great stages').toBe(8);
  expect(
    await page.locator('.gen-step-live').textContent(),
    'the forge opens on the Realm',
  ).toBe('Realm');

  await step('pois', 11, 'Founding towns — county 44/80');
  await step('enrich', 17, 'Enriching souls — 2/8 batches');
  await step('enrich', 23, 'Enriching souls — 4/8 batches');
  expect(
    await page.locator('.gen-step-live').textContent(),
    'the ledger has moved to the Souls',
  ).toBe('Souls');
  expect(
    await page.locator('.gen-step-done').count(),
    'the Realm and the Land are behind us',
  ).toBe(2);
  await page.screenshot({ path: path.join(OUT, 'menu-f-generating.png') });

  // The counter lines must COLLAPSE — eight enrichment batches are one row,
  // not eight, or the real stages drown under near-identical text.
  const rows = await page.locator('.gen-log-line').allTextContents();
  console.log(`log rows: ${JSON.stringify(rows)}`);
  expect(
    rows.filter((r) => r.startsWith('Enriching souls')).length,
    'the batch counter rewrites one row in place',
  ).toBe(1);
  expect(rows[rows.length - 1], 'and that row shows the LATEST count').toBe(
    'Enriching souls — 4/8 batches',
  );
  // A SUPERSEDED counter must read as finished. The poll never sees a stage's
  // own last tick — progress.json is rewritten far faster than 1.5 s and then
  // moves on — so the towns row was last SAMPLED at 44/80 and would otherwise
  // sit there for the rest of the forge looking abandoned.
  expect(
    rows.find((r) => r.startsWith('Founding towns')),
    'a stage the forge has moved past reads as complete',
  ).toBe('Founding towns — county 80/80');

  // The painter's warm-up: the stretch that used to be 42 s of a frozen 98%.
  await step('inject', 35, 'Setting every stone in its place');
  await step('chronicle', 48, 'The chronicler takes up the quill');
  await step('portraits', 55, 'Grinding pigments — lapis, verdigris, bone black');
  await page.screenshot({ path: path.join(OUT, 'menu-f2-painter-warm.png') });

  await step('portraits', 84, 'Sitting the household for their portraits (8/13)');
  await page.screenshot({ path: path.join(OUT, 'menu-f3-portraits.png') });
  const width = await page
    .locator('.gen-fill')
    .evaluate((n) => (n as HTMLElement).style.width);
  console.log(`gen-fill width: ${width}`);
  expect(width, 'the bar shows the mocked 84%').toBe('84%');
  expect(
    await page.locator('.gen-step-live').textContent(),
    'and the ledger is on the Faces',
  ).toBe('Faces');
  // The clock is the anti-frozen-screen guarantee: it must have moved.
  const clock = await page.locator('.gen-clock').textContent();
  console.log(`elapsed clock: ${clock}`);
  expect(clock, 'the elapsed clock is counting').not.toBe('0:00');

  // ---- THE HANDOVER ----------------------------------------------------
  // 'ready' is not the end: the backend restarts onto the new world and its
  // first boot runs every one-time repair pass (measured 55.8 s vs 4.4 s for
  // an ordinary boot). Killing the screen's timers at 'ready' left the whisper
  // frozen mid-fade at opacity 0 and the clock stopped — an empty plaque and a
  // dead counter for the best part of a minute, which reads as a crash.
  //
  // Held here deliberately: /api/worlds/active keeps answering with a
  // DIFFERENT world, so the screen stays in the handover and can be inspected.
  await page.route('**/api/worlds/probe-mock/activate', (route) =>
    route.fulfill({ contentType: 'application/json', body: '{"restarting":true}' }),
  );
  await page.route('**/api/worlds/active', (route) =>
    route.fulfill({ contentType: 'application/json', body: '{"world_id":"someone-else"}' }),
  );
  mock = { ...mock, status: 'ready', stage: 'done', pct: 100, message: 'The world is ready.' };
  await page.waitForTimeout(5000);

  const handoverPhase = await page.locator('.gen-phase').textContent();
  console.log(`handover phase: ${handoverPhase}`);
  expect(handoverPhase, 'the handover names what it is doing').not.toBe(
    'The world is ready.',
  );
  const whisper = (await page.locator('.gen-hint-line').textContent()) ?? '';
  expect(whisper.trim().length, 'the whispers outlive the forge').toBeGreaterThan(0);
  const clock2 = await page.locator('.gen-clock').textContent();
  console.log(`handover clock: ${clock2}`);
  expect(clock2, 'and the clock is still counting through it').not.toBe(clock);
  await page.screenshot({ path: path.join(OUT, 'menu-f4-handover.png') });
});

test('pause holds the realm and lets it go', async ({ page }) => {
  await bootGame(page); // webdriver auto-continue: straight into the world
  await page.evaluate(() => window.__sovereign.menu.pause());
  await page.waitForSelector('.mm-title-small');
  await page.screenshot({ path: path.join(OUT, 'menu-g-pause.png') });

  // Hotkeys must not reach the world through the pause scrim.
  await page.keyboard.press('c');
  await page.waitForTimeout(500);
  expect(await cardVisible(page), 'no dossier while paused').toBeFalsy();

  // Escape resumes; the world was there all along.
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => window.__sovereign.menu.screen() === null);
  expect(await page.evaluate(() => window.__sovereign.ready)).toBe(true);
  expect(await page.evaluate(() => window.__sovereign.tier())).toBe('overworld');

  // And Escape from the world (no transient UI open) pauses again — the
  // keyboard path, not just the debug hook.
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => window.__sovereign.menu.screen() === 'pause');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => window.__sovereign.menu.screen() === null);
});

async function cardVisible(page: import('@playwright/test').Page): Promise<boolean> {
  return page
    .locator('.char-card-veil')
    .evaluate((n) => (n as HTMLElement).style.display !== 'none')
    .catch(() => false);
}
