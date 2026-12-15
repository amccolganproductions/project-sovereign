/**
 * Geometry probe: does the UI hold its shape across screen sizes and UI scales?
 *
 * This one is DOM, not pulse — so unlike much of the suite it genuinely proves
 * something. The client idle-pulse gate (navigator.webdriver) never touches a
 * CSS box, so what Playwright measures here is what a player sees. It still
 * cannot judge whether the framing looks GOOD; that remains a hand-test.
 *
 * What it guards:
 *   - the intro portrait plate keeps the render's true 1024x1408 shape rather
 *     than stretching to its column and letting `cover` eat the face;
 *   - the intro frame actually widens on a wide screen instead of stopping at
 *     a px cap that was reached at 1445px;
 *   - nothing overflows its own box at either extreme;
 *   - the HUD bar's contents stay on screen at 200% UI scale, and stay within
 *     a glance on an ultrawide. No media query would catch either: CSS `zoom`
 *     does not move a breakpoint, and there is no aspect-ratio query anywhere.
 *
 * Needs the backend serving the active world:
 *   npx playwright test ultrawide-layout --reporter=list
 */
import { test, expect, type Page } from '@playwright/test';
import { BACKEND } from './helpers';

const PORTRAIT_ASPECT = 1024 / 1408; // backend/db/portrait.py CANVAS_W/H

/** The sizes worth caring about, and why each one is here. */
const SIZES = [
  { name: '1280x720 (the config default, and the narrowest desktop)', w: 1280, h: 720 },
  { name: '1920x1080 (the common case)', w: 1920, h: 1080 },
  { name: '3440x1440 (21:9 ultrawide)', w: 3440, h: 1440 },
  { name: '5120x2160 (the 5K ultrawide this was reported on)', w: 5120, h: 2160 },
];

/** Dress as a human: the chronicle refuses to play for robots. */
async function asHuman(page: Page, uiScale?: number): Promise<string> {
  const worlds = await (await fetch(`${BACKEND}/api/worlds`)).json();
  const wid: string = worlds.active_world_id;
  await page.addInitScript(() => {
    Object.defineProperty(Object.getPrototypeOf(navigator), 'webdriver', { get: () => false });
  });
  if (uiScale !== undefined) {
    await page.addInitScript((s) => {
      localStorage.setItem('sovereign:settings', JSON.stringify({ uiScale: s }));
    }, uiScale);
  }
  return wid;
}

const box = (page: Page, sel: string) => page.locator(sel).first().boundingBox();

test('the intro slide keeps the portrait honest at every screen size', async ({ page }) => {
  test.setTimeout(600_000);
  const wid = await asHuman(page);
  await page.addInitScript((id) => {
    localStorage.setItem(`sovereign:fresh:${id}`, '1');
  }, wid);

  await page.goto('/');
  await page.waitForSelector('.mm-title', { timeout: 60_000 });
  await page.click('button:has-text("Continue")');
  await page.waitForSelector('.intro-frame', { timeout: 180_000 });

  // Walk to the first slide that actually carries a painted plate — the
  // opening chronicle pages have none, and an initials placeholder is not a
  // portrait. Fail loudly rather than assert on a slide with nothing to show.
  let found = false;
  for (let i = 0; i < 24 && !found; i++) {
    await page.waitForTimeout(1200);
    if (await page.locator('.intro-plate.has-face').count()) {
      found = true;
      break;
    }
    const label = (await page.textContent('.intro-nav button:last-child')) ?? '';
    if (label.includes('Enter the Realm')) break;
    await page.click('.intro-nav button:last-child');
  }
  expect(found, 'no slide ever showed a painted plate — is this world portraited?').toBe(true);

  for (const s of SIZES) {
    await page.setViewportSize({ width: s.w, height: s.h });
    await page.waitForTimeout(400); // let the clamp()s resolve

    const plate = await box(page, '.intro-plate.has-face');
    const frame = await box(page, '.intro-frame');
    expect(plate, `${s.name}: no plate`).toBeTruthy();
    expect(frame, `${s.name}: no frame`).toBeTruthy();

    // THE BUG THIS EXISTS FOR. The plate used to stretch to its column, so on
    // a tall screen it was 220x1200 — a ratio of 0.18 against the render's
    // 0.727 — and `cover` answered by discarding three quarters of the width.
    // It may still be SHORTER than true aspect on a cramped screen: max-height
    // clamps, the ratio yields, cover crops the rest, exactly as it always
    // did. It must never again be TALLER.
    const ratio = plate!.width / plate!.height;
    expect(
      ratio,
      `${s.name}: plate is ${plate!.width.toFixed(0)}x${plate!.height.toFixed(0)} `
        + `(ratio ${ratio.toFixed(3)}), taller than the render's `
        + `${PORTRAIT_ASPECT.toFixed(3)} — cover is cropping the face away`,
    ).toBeGreaterThanOrEqual(PORTRAIT_ASPECT - 0.02);

    // And the frame must genuinely use a wider screen, not stop at a px cap.
    expect(frame!.width, `${s.name}: frame narrower than the clamp floor`)
      .toBeGreaterThanOrEqual(770);
    expect(frame!.width, `${s.name}: frame past the clamp ceiling`)
      .toBeLessThanOrEqual(1410);
    expect(frame!.width, `${s.name}: frame wider than the screen`)
      .toBeLessThanOrEqual(s.w);

    // Nothing may scroll sideways inside its own box.
    const overflow = await page
      .locator('.intro-frame')
      .first()
      .evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow, `${s.name}: the intro frame overflows horizontally`).toBeLessThanOrEqual(1);
  }

  // The widest screen must have produced a genuinely wider card than the
  // narrowest — otherwise the clamp() is a min() again and nobody noticed.
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.waitForTimeout(400);
  const narrow = (await box(page, '.intro-frame'))!.width;
  await page.setViewportSize({ width: 5120, height: 2160 });
  await page.waitForTimeout(400);
  const wide = (await box(page, '.intro-frame'))!.width;
  expect(wide, `5120 gave ${wide}px and 1280 gave ${narrow}px — the cap never moved`)
    .toBeGreaterThan(narrow);
});

// CODEX MARGINS: .hud-bar is now a zero-height, click-through anchor at the foot
// of the page, and Playwright counts a zero-size box as hidden, so waiting for
// it timed out. The HUD is up when the lord card's ring portrait is visible: it
// is the one piece that shows in every state (the card folds to it on map tiers,
// in a parley, or by hand). The geometry checks below still measure .hud-left
// and .hud-right (the margin pieces that carry --hud-inset), unchanged.
const HUD_UP = '.hud-portrait-btn';

test('the HUD bar stays on screen and within a glance, 80% to 200%', async ({ browser }) => {
  test.setTimeout(300_000);

  // A fresh context per scale: uiScale is seeded into localStorage before the
  // page boots, and settings are read once at boot.
  for (const scale of [0.8, 1.0, 1.3, 2.0]) {
    const context = await browser.newContext({
      viewport: { width: SIZES[1].w, height: SIZES[1].h },
    });
    const page = await context.newPage();
    try {
      await asHuman(page, scale);
      await page.goto('/');
      await page.waitForSelector(HUD_UP, { timeout: 180_000 });
      await page.waitForTimeout(800);

      for (const s of [SIZES[0], SIZES[3]]) {
        await page.setViewportSize({ width: s.w, height: s.h });
        await page.waitForTimeout(400);

        const left = await box(page, '.hud-left');
        const right = await box(page, '.hud-right');
        // Some tiers show no HUD groups at all — not this test's business.
        if (!left || !right) continue;

        expect(left.x, `${scale} @ ${s.name}: the left group starts off-screen`)
          .toBeGreaterThanOrEqual(-1);
        expect(
          right.x + right.width,
          `${scale} @ ${s.name}: the right group runs off the right edge`,
        ).toBeLessThanOrEqual(s.w + 1);

        // On a wide screen the two groups must NOT be a head-turn apart — that
        // is the whole purpose of --hud-inset. Skipped where the screen is too
        // narrow for the cap to bite (the inset floors at 14px and the bar
        // simply fills, which is correct).
        if (s.w >= 3000) {
          const span = right.x + right.width - left.x;
          expect(
            span,
            `${scale} @ ${s.name}: HUD content spans ${span.toFixed(0)}px of `
              + `${s.w} — the cap did not bite`,
          ).toBeLessThanOrEqual(s.w * 0.85);
        }
      }
    } finally {
      await context.close();
    }
  }
});

test('viewport units survive the UI zoom, and panels stay on screen at 200%', async ({ browser }) => {
  test.setTimeout(300_000);
  const context = await browser.newContext({ viewport: { width: SIZES[3].w, height: SIZES[3].h } });
  const page = await context.newPage();
  try {
    await asHuman(page, 2.0);
    await page.goto('/');
    await page.waitForSelector('.mm-title', { timeout: 120_000 });
    await page.click('button:has-text("Continue")');
    await page.waitForSelector(HUD_UP, { timeout: 180_000 });
    await page.waitForTimeout(4000);

    // THE ONE THAT BIT. Chromium does not scale viewport units to a zoomed
    // box: at 200% a raw `100vh` inside #ui measured 4320px on a 2160px
    // screen, so every `max-height: NNvh` was asking for twice the display and
    // the dossier ran off both edges with no scroll. --vh/--vw divide it back
    // out; this proves they still do.
    const units = await page.evaluate(() => {
      const ui = document.getElementById('ui')!;
      const mk = (css: string, host: Element) => {
        const d = document.createElement('div');
        d.style.cssText = `position:absolute;left:0;top:0;visibility:hidden;${css}`;
        host.appendChild(d);
        const r = d.getBoundingClientRect();
        d.remove();
        return { w: Math.round(r.width), h: Math.round(r.height) };
      };
      return {
        raw: mk('width:100vw;height:100vh', ui),
        token: mk('width:calc(100 * var(--vw));height:calc(100 * var(--vh))', ui),
        screen: { w: window.innerWidth, h: window.innerHeight },
      };
    });
    expect(
      units.token.h,
      `calc(100 * var(--vh)) came out ${units.token.h}px on a ${units.screen.h}px screen `
        + `(a raw 100vh gives ${units.raw.h}) — the zoom correction is gone`,
    ).toBeCloseTo(units.screen.h, -1);
    expect(units.token.w, 'calc(100 * var(--vw)) is not a screen width')
      .toBeCloseTo(units.screen.w, -1);

    // And the panel that made it visible: the dossier must fit, and scroll.
    await page.click('.hud-portrait-btn');
    await page.waitForSelector('.char-card', { timeout: 60_000 });
    await page.waitForTimeout(2000);
    const card = await page.evaluate(() => {
      const c = document.querySelector('.char-card') as HTMLElement;
      const b = c.getBoundingClientRect();
      const body = document.querySelector('.cc-body') as HTMLElement | null;
      return {
        top: Math.round(b.top), bottom: Math.round(b.bottom),
        vh: window.innerHeight,
        scrolls: body ? getComputedStyle(body).overflowY : null,
      };
    });
    expect(card.top, `the card starts ${card.top}px above the screen`).toBeGreaterThanOrEqual(-1);
    expect(
      card.bottom,
      `the card ends at ${card.bottom} on a ${card.vh}px screen — content is cut off, not scrolled`,
    ).toBeLessThanOrEqual(card.vh + 1);
    expect(card.scrolls, 'the card body must scroll rather than clip').toBe('auto');
  } finally {
    await context.close();
  }
});

test('the text no CSS can reach scales too: world labels and tooltips', async ({ browser }) => {
  test.setTimeout(300_000);
  const read = async (scale: number) => {
    const context = await browser.newContext({ viewport: { width: 3440, height: 1440 } });
    const page = await context.newPage();
    try {
      await asHuman(page, scale);
      await page.goto('/');
      await page.waitForSelector('.mm-title', { timeout: 120_000 });
      await page.click('button:has-text("Continue")');
      await page.waitForSelector(HUD_UP, { timeout: 180_000 });
      await page.waitForTimeout(4000);

      // Babylon GUI lives inside the canvas, so read it off the scene graph.
      const label = await page.evaluate(() => {
        const sc = (window as unknown as { __sovereign?: { scene?: () => {
          textures: unknown[];
        } } }).__sovereign?.scene?.();
        const out: { name: string; font: string }[] = [];
        const walk = (c: { name?: string; fontSize?: unknown; children?: unknown[] }) => {
          if (c?.name && typeof c.fontSize !== 'undefined')
            out.push({ name: c.name, font: String(c.fontSize) });
          for (const k of (c?.children ?? []) as typeof c[]) walk(k);
        };
        for (const t of sc?.textures ?? []) {
          const root = (t as { _rootContainer?: unknown })._rootContainer;
          if (root) walk(root as Parameters<typeof walk>[0]);
        }
        const hit = out.find((x) => /^label:/.test(x.name));
        return hit ? parseFloat(hit.font) : null;
      });

      await page.locator('.hud-group').first().hover();
      await page.waitForTimeout(400);
      const tip = await page.evaluate(() => {
        const t = document.querySelector('.ui-tip') as HTMLElement | null;
        return t && !t.hidden ? Math.round(t.getBoundingClientRect().height) : null;
      });
      return { label, tip };
    } finally {
      await context.close();
    }
  };

  const one = await read(1.0);
  const two = await read(2.0);

  // Both of these sit where CSS cannot reach — a Babylon TextBlock inside the
  // canvas, and (before ui/tooltips.ts) the browser's own `title` popup. They
  // are the two things a UI scale silently missed, so they are worth a test.
  expect(one.label, 'no world label found to measure').toBeTruthy();
  expect(one.tip, 'no tooltip appeared at 100%').toBeTruthy();
  expect(two.label, 'no world label found at 200%').toBeTruthy();
  expect(two.tip, 'no tooltip appeared at 200%').toBeTruthy();
  expect(
    two.label! / one.label!,
    `world label went ${one.label} -> ${two.label} across a doubled UI scale`,
  ).toBeCloseTo(2, 1);
  expect(
    two.tip! / one.tip!,
    `tooltip height went ${one.tip} -> ${two.tip} across a doubled UI scale`,
  ).toBeCloseTo(2, 1);
});
