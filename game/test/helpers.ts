import type { APIRequestContext, ConsoleMessage, Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/** Everything the harness produces lands here for the agent to inspect. */
export const OUT = path.resolve('test/out');

/** Override with SOVEREIGN_TEST_BACKEND to run specs against a side-boot
 *  (e.g. port 8010 on a non-active world) while the REAL game holds 8000 —
 *  otherwise `reuseExistingServer` would aim the suite at a live save. */
export const BACKEND = process.env.SOVEREIGN_TEST_BACKEND ?? 'http://127.0.0.1:8000';

/**
 * Settle any live player journey (autopilot + server ticks) so a spec starts
 * — or leaves — the world grounded. Journey specs strand real trips when
 * they stop early; without this, suite order decides who passes.
 */
export async function settleJourney(request: APIRequestContext): Promise<void> {
  try {
    await settleJourneyInner(request);
  } catch (err) {
    // In a finally-block after a failed test the request context may already
    // be torn down — swallow that; the next spec's own settle will catch up.
    if (!String(err).includes('has been closed')) throw err;
  }
}

async function settleJourneyInner(request: APIRequestContext): Promise<void> {
  // A dead player advances no clocks at all — a war spec may have marched
  // the lord onto a losing field. On the disposable dev world, stand him up.
  let hud = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  if (hud.game_over) {
    console.log('[prep] the player lies dead (a war spec?) — dev revive');
    await request.get(`${BACKEND}/api/dev/revive`).catch(() => undefined);
    hud = await (await request.get(`${BACKEND}/api/player/hud`)).json();
  }
  // A planned-but-not-departed muster also blocks new plans — cancel it
  // (refunds provisions; a no-op when nothing is pending).
  await request.post(`${BACKEND}/api/travel/pending/cancel`).catch(() => undefined);
  if (!hud.journey) return;
  await request
    .post(`${BACKEND}/api/travel/autopilot`, { data: { on: true } })
    .catch(() => undefined);
  // 60 × 480min = a 20-day ceiling — long rides (4+ riding days) stretch to
  // ~2 calendar weeks once nightly halts and road events truncate the ticks.
  for (let i = 0; i < 60; i++) {
    // A road event raised BEFORE autopilot holds the party until answered —
    // take the first course offered (the steward's shrug), then ride on.
    const ev = await request.get(`${BACKEND}/api/travel/event`);
    if (ev.ok()) {
      const e = await ev.json();
      const choice = e.event?.choices?.[0]?.id ?? 'ride_on';
      await request
        .post(`${BACKEND}/api/travel/event/resolve`, { data: { choice } })
        .catch(() => undefined);
    }
    await request.post(`${BACKEND}/api/tick`, { data: { minutes: 480 } });
    const h = await (await request.get(`${BACKEND}/api/player/hud`)).json();
    if (!h.journey) return;
  }
  throw new Error('a live journey would not settle after 60 ticks');
}

/** Stand the player at a location node (dev hook) — e.g. a settlement for
 *  outdoor specs. The world saves position, so specs must place themselves
 *  rather than trust whatever the last run left behind. */
export async function standAt(request: APIRequestContext, locId: string): Promise<void> {
  await request.get(`${BACKEND}/api/dev/teleport/${locId}`);
}

export function freshOutDir(): void {
  fs.rmSync(OUT, { recursive: true, force: true });
  fs.mkdirSync(OUT, { recursive: true });
}

/** Collect console + page errors; the spec dumps them to test/out/console.log. */
export function collectConsole(page: Page): string[] {
  const logs: string[] = [];
  page.on('console', (msg: ConsoleMessage) => logs.push(`[${msg.type()}] ${msg.text()}`));
  page.on('pageerror', (err) => logs.push(`[pageerror] ${err.message}`));
  return logs;
}

/** Boot the app and wait until the debug API reports ready. The page's
 *  BackendAPI honours `?backend=` — point it wherever BACKEND points. */
export async function bootGame(page: Page, extra?: Record<string, string>): Promise<void> {
  const params = new URLSearchParams(extra ?? {});
  // Shadows OFF unless a spec asks for them. Percentage-closer filtering on
  // SwiftShader — which is what headless CI actually rasterises with — drops
  // a settlement to single-digit fps, and world-shell.spec.ts asserts
  // `fps > 5`. Look-dev specs opt in with `bootGame(page, { gfx: 'medium' })`;
  // everything else measures a scene it can actually draw.
  if (!params.has('gfx')) params.set('gfx', 'low');
  if (process.env.SOVEREIGN_TEST_BACKEND) {
    params.set('backend', process.env.SOVEREIGN_TEST_BACKEND);
  }
  const qs = params.toString();
  await page.goto(qs ? `/?${qs}` : '/');
  await page.waitForFunction(() => window.__sovereign?.ready === true, undefined, {
    timeout: 60_000,
  });
}

/** Boot into the start screen (menus epic): ?menu=1 beats the webdriver
 *  auto-continue, so probes can see the menus a human sees. */
export async function bootToMenu(page: Page): Promise<void> {
  // It honours `?backend=` for the same reason bootGame does, and this was
  // missing: without it a menu spec talks to whatever is on :8000 — which is
  // the LIVE game, holding the real world's lock. The visible symptom is
  // subtler than that sounds: the start screen's buttons stay DISABLED until
  // the worlds fetch resolves, so a spec pointed at a dead port simply waits
  // forever on a greyed-out Settings button.
  const params = new URLSearchParams({ menu: '1' });
  if (process.env.SOVEREIGN_TEST_BACKEND) {
    params.set('backend', process.env.SOVEREIGN_TEST_BACKEND);
  }
  await page.goto(`/?${params.toString()}`);
  await page.waitForSelector('.mm-title', { timeout: 60_000 });
}

/** Switch tiers through the debug API; resolves after the first visible frame. */
export async function gotoTier(
  page: Page,
  tier: 'overworld' | 'county' | 'settlement' | 'interior',
): Promise<void> {
  await page.evaluate((t) => window.__sovereign.goto(t), tier);
}

export async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
}
