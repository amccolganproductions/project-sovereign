import { expect, test } from '@playwright/test';
import path from 'node:path';
import { bootGame, collectConsole, OUT } from './helpers';

/**
 * Castle tiers probe — run explicitly with:
 *   $env:PROBE='1'; npx playwright test castle-tiers-probe
 * Audits CastlePlans across several forts (staffing their households
 * server-side as needed), asserts every plan validates, that more than one
 * architecture tier exists in the world, and screenshots the grounds of a
 * tower keep and a quadrangle for eyeball review.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

interface PlanAudit {
  fort_id: string;
  tier: number;
  arch_tier: number;
  width: number;
  length: number;
  rooms: number;
  levels: number[];
  beds: number;
  sleepers: number;
  issues: string[];
}

test('castle plans validate across tiers', async ({ page }) => {
  test.setTimeout(300_000);
  const logs = collectConsole(page);
  await bootGame(page);

  const audits = await page.evaluate(async () => {
    const api = 'http://127.0.0.1:8000';
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const forts = (world.locations as { id: string; type: string }[])
      .filter((l) => l.type === 'Fortification')
      .slice(0, 6);
    const out: unknown[] = [];
    for (const f of forts) {
      const res = await fetch(`${api}/api/dev/plan_audit/${f.id}`);
      if (res.ok) out.push(await res.json());
    }
    return out as never[];
  });

  const plans = audits as PlanAudit[];
  expect(plans.length, 'plans audited').toBeGreaterThanOrEqual(4);
  for (const p of plans) {
    expect(p.issues, `${p.fort_id} validates`).toEqual([]);
    expect(p.sleepers, `${p.fort_id} houses its roster`).toBeGreaterThan(0);
  }
  const archTiers = new Set(plans.map((p) => p.arch_tier));
  console.log(
    'PLANS:',
    plans
      .map((p) => `T${p.tier}/a${p.arch_tier} ${p.width}x${p.length} ${p.rooms}r`)
      .join(' | '),
  );
  expect(archTiers.size, 'more than one architecture tier in the world').toBeGreaterThan(1);

  // Same-architecture castles must still differ (roster-driven sizing).
  const quads = plans.filter((p) => p.arch_tier >= 3);
  if (quads.length >= 2) {
    const distinct = new Set(quads.map((p) => `${p.width}x${p.length}:${p.rooms}`));
    expect(distinct.size, 'quadrangles are not clones').toBeGreaterThan(1);
  }

  // Eyeball shots: one tower keep, one quadrangle.
  const tower = plans.find((p) => p.arch_tier <= 2);
  const quad = plans.find((p) => p.arch_tier >= 3);
  for (const [tag, p] of [['tower', tower], ['quad', quad]] as const) {
    if (!p) continue;
    await page.evaluate((id) => window.__sovereign.goto('settlement', { id }), p.fort_id);
    await page.waitForTimeout(2600);
    await page.screenshot({ path: path.join(OUT, `tiers-${tag}-grounds.png`) });
  }

  const errors = logs.filter((l) => l.startsWith('[error]') || l.startsWith('[pageerror]'));
  expect(errors, 'no console errors').toEqual([]);
});
