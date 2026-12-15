import { expect, test } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { BACKEND, bootGame } from './helpers';

/**
 * Wall overlap scan (castle grammar pass 4, 2026-09-22).
 *
 * Every wall is a thin-instanced box grown OUTWARD from its room edge, so
 * two boxes that overlap in plan with their tops in one plane z-fight from
 * above: the corner-tower flicker, the band at the end of a wall where a
 * re-entrant neighbour's outward body lay across it, the thin partition
 * buried in a thick wall's inner strip. InteriorTier resolves those by
 * cutting, filling and splitting boxes (see `resolveOverlaps`); this spec
 * measures the result rather than trusting a screenshot. It opens the three
 * biggest keeps, reads every wall box's pose straight out of the matrix
 * buffers and reports every pair of boxes whose footprints overlap while
 * their tops sit at one height. A residue of slivers under 0.3 m survives
 * by design (a window's head meeting a door's on one small wall, an arc
 * facet on a straight wall); anything larger is a regression.
 *
 *   $env:SOVEREIGN_TEST_BACKEND='http://127.0.0.1:8010'; $env:PROBE='1'
 *   npx playwright test --config playwright.atmos.config.ts wall-overlap
 */

test.skip(process.env.PROBE !== '1', 'wall overlap scan runs only with PROBE=1');

const OUT = process.env.LOOK_SHOT_DIR ?? path.resolve('test/out/wall-overlap');

test.setTimeout(420_000);

test('wall boxes do not overlap with coplanar tops', async ({ page }) => {
  fs.mkdirSync(OUT, { recursive: true });
  await bootGame(page, { gfx: 'medium' });

  const keeps = await page.evaluate(async (api) => {
    const w = await (await fetch(`${api}/api/world/overworld`)).json();
    type Loc = { id: string; name: string; type: string };
    const forts = (w.locations as Loc[]).filter((l) => /Castle|Fort|Keep/i.test(l.type));
    const out: { fort: string; id: string; count: number }[] = [];
    for (const f of forts.slice(0, 12)) {
      const s = await (await fetch(`${api}/api/world/settlement/${f.id}`)).json();
      const bs = (s.layout?.buildings ?? []) as { name: string }[];
      const idx = bs.findIndex((b) => b.name === 'Keep');
      if (idx < 0) continue;
      const lot = await (await fetch(`${api}/api/world/settlement/${f.id}/lot/${idx}`)).json();
      if (lot.structure_id) out.push({ fort: f.name, id: lot.structure_id as string, count: bs.length });
    }
    out.sort((a, b) => b.count - a.count);
    return out;
  }, BACKEND);
  console.log(`[scan] keeps: ${JSON.stringify(keeps.slice(0, 4))}`);
  test.skip(keeps.length === 0, 'no keep in this world');

  const report: unknown[] = [];
  let worst = 0;
  for (const keep of keeps.slice(0, 3)) {
    await page.evaluate((id) => window.__sovereign.goto('interior', { id }), keep.id);
    await page.waitForTimeout(6000);

    const result = await page.evaluate(() => {
      const scene = window.__sovereign.scene() as unknown as {
        meshes: Array<{
          name: string;
          isEnabled: () => boolean;
          thinInstanceCount: number;
          thinInstanceGetWorldMatrices: () => Array<{ m: Float32Array }>;
        }>;
      };
      type Box = { cx: number; cz: number; len: number; depth: number; yaw: number; top: number; bottom: number };
      const boxes: Box[] = [];
      for (const m of scene.meshes) {
        if (!/^walls:/.test(m.name) || !m.isEnabled() || m.thinInstanceCount === 0) continue;
        for (const mat of m.thinInstanceGetWorldMatrices()) {
          const a = mat.m;
          // Row-major: x-basis a[0..2], y-basis a[4..6], z-basis a[8..10], translation a[12..14].
          const sx = Math.hypot(a[0], a[1], a[2]);
          const sy = Math.hypot(a[4], a[5], a[6]);
          const sz = Math.hypot(a[8], a[9], a[10]);
          boxes.push({
            cx: a[12],
            cz: a[14],
            len: sx,
            depth: sz,
            yaw: Math.atan2(-a[2] / sx, a[0] / sx),
            top: a[13] + sy / 2,
            bottom: a[13] - sy / 2,
          });
        }
      }
      const corners = (b: Box): [number, number][] => {
        const c = Math.cos(b.yaw);
        const s = Math.sin(b.yaw);
        const ux = c, uz = -s;
        const vx = s, vz = c;
        const hl = b.len / 2, hd = b.depth / 2;
        return [
          [b.cx + ux * hl + vx * hd, b.cz + uz * hl + vz * hd],
          [b.cx - ux * hl + vx * hd, b.cz - uz * hl + vz * hd],
          [b.cx - ux * hl - vx * hd, b.cz - uz * hl - vz * hd],
          [b.cx + ux * hl - vx * hd, b.cz + uz * hl - vz * hd],
        ];
      };
      // Separating axes: the least penetration over both boxes' edge normals.
      const overlapDepth = (p: [number, number][], q: [number, number][]) => {
        let minPen = Infinity;
        for (const poly of [p, q]) {
          for (let i = 0; i < 4; i++) {
            const [x1, z1] = poly[i];
            const [x2, z2] = poly[(i + 1) % 4];
            const n = Math.hypot(z2 - z1, x2 - x1) || 1;
            const nx = -(z2 - z1) / n, nz = (x2 - x1) / n;
            let pmin = Infinity, pmax = -Infinity, qmin = Infinity, qmax = -Infinity;
            for (const [x, z] of p) { const d = x * nx + z * nz; pmin = Math.min(pmin, d); pmax = Math.max(pmax, d); }
            for (const [x, z] of q) { const d = x * nx + z * nz; qmin = Math.min(qmin, d); qmax = Math.max(qmax, d); }
            const pen = Math.min(pmax, qmax) - Math.max(pmin, qmin);
            if (pen <= 0) return 0;
            minPen = Math.min(minPen, pen);
          }
        }
        return minPen;
      };
      const hits: unknown[] = [];
      let pairs = 0;
      let worstPen = 0;
      for (let i = 0; i < boxes.length; i++) {
        const A = boxes[i];
        const ca = corners(A);
        for (let j = i + 1; j < boxes.length; j++) {
          const B = boxes[j];
          if (Math.abs(A.top - B.top) > 0.004) continue;
          if (Math.hypot(A.cx - B.cx, A.cz - B.cz) > A.len + B.len + A.depth + B.depth) continue;
          const pen = overlapDepth(ca, corners(B));
          if (pen > 0.02) {
            pairs++;
            worstPen = Math.max(worstPen, pen);
            if (hits.length < 40) hits.push({ pen: +pen.toFixed(3), a: A, b: B });
          }
        }
      }
      return { boxes: boxes.length, pairs, worstPen, hits };
    });
    console.log(
      `[scan] ${keep.fort}: ${result.boxes} wall boxes, ${result.pairs} overlapping coplanar-top pairs, worst ${result.worstPen.toFixed(2)} m`,
    );
    worst = Math.max(worst, result.worstPen);
    report.push({ keep, ...result });
    await page.screenshot({ path: path.join(OUT, `${keep.fort.replace(/\W+/g, '_')}.png`) });
  }
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 1));
  expect(worst, 'no overlapping wall boxes wider than a sliver share a top plane').toBeLessThan(0.3);
});
