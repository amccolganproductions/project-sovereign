import type { WildLayout } from './layout';
import { hash2, insidePoly, lineDist, waterLevelAt } from './layout';
import type { WildTerrain } from './terrain';

/**
 * THE RIVER'S TWO BANKS, sampled — one reading of "where is the waterline, which
 * side is the inside of the bend" that the ground (a gravel strand on the inside,
 * bare earth on the cut bank), the dressing (reeds in the shallows) and the
 * stands (alders and scrub along the bank) all share, so the three agree.
 *
 * A sample is one bank at one station of the river's centre line: `dw` is the
 * distance from the centre line out to the WATERLINE on that side (the first
 * place the ground climbs above the water), `inside` 0..1 how much this side is
 * the inside of a bend (slack water, where a river drops its gravel), `outside`
 * 0..1 how much it is the cut bank (fast water undercutting), `steep` 0..1 how
 * steeply the ground climbs from the waterline.
 */
export interface BankSample {
  x: number;
  z: number;
  /** Unit tangent of the line. */
  tx: number;
  tz: number;
  /** Unit normal toward this bank. */
  nx: number;
  nz: number;
  dw: number;
  inside: number;
  outside: number;
  steep: number;
  level: number;
  /** Half the river's width. */
  half: number;
}

export function riverBankSamples(L: WildLayout, terrain: WildTerrain, step = 2): BankSample[] {
  const out: BankSample[] = [];
  for (const w of L.water) {
    // (final review #24) an estate's dug cut or mill race has no river's bank: no reed bed, gravel bar or alder carr
    if (w.kind !== 'river' || !w.line || w.line.length < 2 || w.local) continue;
    const half = (w.width ?? 4) / 2;
    // resample the line every `step` metres
    const pts: [number, number][] = [];
    for (let i = 0; i + 1 < w.line.length; i++) {
      const [ax, az] = w.line[i];
      const [bx, bz] = w.line[i + 1];
      const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / step));
      for (let k = 0; k < n; k++) pts.push([ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n]);
    }
    pts.push(w.line[w.line.length - 1]);
    const dir = (i: number, span: number): [number, number] => {
      const a = pts[Math.max(0, i - span)];
      const b = pts[Math.min(pts.length - 1, i + span)];
      const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      return [(b[0] - a[0]) / l, (b[1] - a[1]) / l];
    };
    const far = Math.round(8 / step);
    // (ct2-braid-islands) a gravel bar standing in the channel is not the river's bank: the march passes over it
    const isles = (w.islands ?? []).map((poly) => ({ poly, ring: [...poly, poly[0]] as [number, number][], box: [Math.min(...poly.map((q) => q[0])) - 1.5, Math.min(...poly.map((q) => q[1])) - 1.5, Math.max(...poly.map((q) => q[0])) + 1.5, Math.max(...poly.map((q) => q[1])) + 1.5] }));
    const onBar = (x: number, z: number): boolean => isles.some((b) => x > b.box[0] && x < b.box[2] && z > b.box[1] && z < b.box[3] && (insidePoly(x, z, b.poly) || lineDist(x, z, b.ring) < 1.5));
    for (let i = 0; i < pts.length; i++) {
      const [px, pz] = pts[i];
      if (!terrain.onMap(px, pz)) continue;
      const lvl = waterLevelAt(w, px, pz); // (R1: a falling river's own level here)
      const [tx, tz] = dir(i, 1);
      // the turn over ~8 m either side: which way the river bends, how hard
      const t0 = dir(Math.max(0, i - far), far);
      const t1 = dir(Math.min(pts.length - 1, i + far), far);
      const turn = t0[0] * t1[1] - t0[1] * t1[0]; // sin of the turning angle
      const strength = Math.min(1, Math.abs(turn) / 0.42);
      for (const side of [1, -1]) {
        const nx = -tz * side;
        const nz = tx * side;
        // the waterline: out from the middle until the ground climbs above the water
        let dw = half;
        let found = false;
        for (let d = 0.4; d < half + 8; d += 0.4) {
          if (terrain.heightAt(px + nx * d, pz + nz * d) > lvl && !onBar(px + nx * d, pz + nz * d)) {
            dw = d;
            found = true;
            break;
          }
        }
        if (!found) dw = half + 1;
        const hOut = terrain.heightAt(px + nx * (dw + 2), pz + nz * (dw + 2));
        const steep = Math.min(1, Math.max(0, (hOut - lvl) / 2.6));
        // turning TOWARD this side's normal puts this bank on the inside
        const toward = (t1[0] - t0[0]) * nx + (t1[1] - t0[1]) * nz;
        const inside = toward > 0 ? strength : 0;
        const outside = toward < 0 ? strength : 0;
        out.push({ x: px, z: pz, tx, tz, nx, nz, dw, inside, outside, steep, level: lvl, half });
      }
    }
  }
  return out;
}

/** A stable 0..1 per bank station, so a strand or a stand of reed is a patch, not a sprinkle. */
export const bankPatch = (x: number, z: number, cell: number, salt: number): number => hash2(Math.round(x / cell), Math.round(z / cell), salt);
