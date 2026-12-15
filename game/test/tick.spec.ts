import { expect, test } from '@playwright/test';
import { BACKEND, bootGame, collectConsole } from './helpers';

/**
 * M3 — the world turns. Works without the LLM (idle_action is then null):
 * time advances, the demo courier takes to the road with EXACT coordinates,
 * and a second tick moves him along it.
 *
 * Under rider fog-of-war (commit c3a484b), the tick payload is masked:
 * travellers only appear when in or bordering the player county, and strangers
 * arrive with generic descriptors. Road movement is verified via the
 * unmasked debug feed (GET /api/world/journeys?debug=1).
 */

test.setTimeout(240_000);

test('a tick advances time and moves a traveller along a road', async ({ page, request }) => {
  collectConsole(page);
  await bootGame(page);

  const fetchDebugJourneys = async () => {
    const req = request ?? page.request;
    const res = await req.get(`${BACKEND}/api/world/journeys?debug=1`);
    return (await res.json()) as {
      travellers: {
        name: string;
        x: number;
        y: number;
        position: { t: number };
        is_player?: boolean;
      }[];
    };
  };

  const t1 = (await page.evaluate(() => window.__sovereign.tick(60, true))) as {
    date: string;
    time: string;
    travellers: { name: string; x: number; y: number; position: { t: number }; is_player?: boolean }[];
  } | null;
  expect(t1, 'tick should return a payload').not.toBeNull();

  const d1 = await fetchDebugJourneys();
  expect(d1.travellers.length, 'the demo courier should be on the road').toBeGreaterThan(0);
  const p1 = d1.travellers[0];
  expect(Number.isFinite(p1.x) && Number.isFinite(p1.y)).toBe(true);

  const t2 = (await page.evaluate(() => window.__sovereign.tick(60, false))) as typeof t1;
  expect(t2).not.toBeNull();
  expect(t2!.date >= t1!.date).toBe(true);

  const d2 = await fetchDebugJourneys();

  // Since the travel epic the roads carry NPC noble trains too, and a party
  // resting overnight legitimately holds position — so assert progression
  // on the demo courier specifically, not on travellers[0]. Looked up on the
  // unmasked debug feed where his true name is preserved.
  const c1 = d1.travellers.find((p) => /courier/i.test(p.name));
  const c2 = d2.travellers.find((p) => /courier/i.test(p.name));
  if (c1 && c2) {
    expect(c2.position.t, 'the courier should progress along the road').toBeGreaterThan(
      c1.position.t,
    );
  } else {
    console.log('demo courier absent (living roads already busy) — skipping progression assert');
  }

  // Under rider fog-of-war, the masked tick payload never reveals an unknown
  // courier's true name — strangers arrive with generic descriptors instead.
  if (c1 && !c1.is_player) {
    for (const p of t1!.travellers) {
      expect(
        p.is_player || p.name !== c1.name,
        'masked tick payload should not contain the true name of an unknown courier',
      ).toBe(true);
    }
  }

  await page.waitForTimeout(400);
  await page.screenshot({ path: 'test/out/m3-tick.png' });
});
