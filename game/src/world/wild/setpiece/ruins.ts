import type { XZ } from '../layout';
import { insidePoly, rngOf, segDist } from '../layout';
import type { SetPieceKit, SetPieceObstacle } from './kit';
import type { MasonryLook, WallResult } from './masonry';
import { layIvy, layRun, layTumble, vn1 } from './masonry';
import type { VegSet } from './veg';

/**
 * THE OVERGROWN RUINS (on the server's `site.footprint`): a fallen stone
 * building — a hall and, sometimes, a chamber built on to its end — laid
 * course by course along the wall lines whose turf banks the heightmap
 * already raises. The walls stand 0.4-1.6 m, broken unevenly and gone
 * altogether in places (the bank alone marks them there), their heads
 * grassed over; one GABLE END stands tall, its apex broken; the front wall has
 * its doorway gap where the server left the bank open; the dividing wall
 * between hall and chamber has its own. Tumbled stone lies at the walls' feet,
 * ivy climbs the gable and the taller stretches, bramble grows in the
 * corners; a young tree grows inside (the stands draw it: ruinTreeSpot).
 *
 * The walk: a stretch knee-high or more is a wall; a course or two in the
 * turf is stepped up on and over (the caller turns `low` into walk surfaces).
 */

export interface RuinResult {
  obstacles: SetPieceObstacle[];
  low: WallResult['low'];
  /** The wall lines as laid: segments, for a "Ruined Wall" prop's spill to find. */
  lines: [XZ, XZ][];
}

/** Where the young tree inside the ruin stands (the stands draw it; set-piece and stands agree). */
export function ruinTreeSpot(fp: XZ[][]): XZ | null {
  const ring = fp[0];
  if (!ring || ring.length < 4) return null;
  // a third of the way from the centre to the corner away from the door wall's start
  const c: XZ = [(ring[0][0] + ring[1][0] + ring[2][0] + ring[3][0]) / 4, (ring[0][1] + ring[1][1] + ring[2][1] + ring[3][1]) / 4];
  const k = ring[2];
  return [c[0] + (k[0] - c[0]) * 0.45, c[1] + (k[1] - c[1]) * 0.45];
}

export function layRuins(kit: SetPieceKit, veg: VegSet, fp: XZ[][], look: MasonryLook, groundAt: (x: number, z: number) => number, seed: number, month: number): RuinResult {
  const r = rngOf(seed * 23 + 41);
  const res: RuinResult = { obstacles: [], low: [], lines: [] };
  const t = 0.78 + r() * 0.12;
  const gableEdge = r() < 0.5 ? 1 : 3;
  const tall: WallResult['faces'] = [];
  const allFaces: WallResult['faces'] = [];
  fp.forEach((ring, ri) => {
    if (ring.length < 3) return;
    for (let e = 0; e < ring.length; e++) {
      const a = ring[e];
      const b = ring[(e + 1) % ring.length];
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const mid: XZ = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      // the chamber's wall that would stand inside the hall is the hall's own end wall
      if (ri > 0 && insidePoly(mid[0], mid[1], fp[0])) continue;
      const sd = seed + ri * 97 + e * 13;
      const gable = ri === 0 && e === gableEdge;
      const gaps: [number, number][] = [];
      if (ri === 0 && e === 0) gaps.push([len / 2 - 1.05, len / 2 + 1.05]);
      // a doorway through into the chamber
      if (ri === 0 && fp.length > 1) {
        const other = fp[1];
        const inOther = insidePoly(mid[0] + (b[1] - a[1]) * 0.02, mid[1] - (b[0] - a[0]) * 0.02, other) || insidePoly(mid[0] - (b[1] - a[1]) * 0.02, mid[1] + (b[0] - a[0]) * 0.02, other);
        if (inOther) {
          // where the walls overlap: the opening is in the middle of their shared stretch
          let s0 = Infinity;
          let s1 = -Infinity;
          for (let s = 0; s <= len; s += 0.25) {
            const px = a[0] + ((b[0] - a[0]) * s) / len;
            const pz = a[1] + ((b[1] - a[1]) * s) / len;
            let near = false;
            for (let q = 0; q < other.length; q++) if (segDist(px, pz, other[q][0], other[q][1], other[(q + 1) % other.length][0], other[(q + 1) % other.length][1]).d < 0.5) near = true;
            if (insidePoly(px, pz, other) || near) {
              s0 = Math.min(s0, s);
              s1 = Math.max(s1, s);
            }
          }
          if (s1 > s0 + 2) gaps.push([(s0 + s1) / 2 - 0.55, (s0 + s1) / 2 + 0.55]);
        }
      }
      const gH = 4.3 + r() * 1.6;
      const top = (s: number): number => {
        const u = s / Math.max(0.1, len);
        // corners stand: the quoins were bonded best
        const corner = Math.max(0, 1 - Math.min(s, len - s) / 1.3) * 0.55;
        if (gable) {
          // the gable: eaves high at the corners, rising to a broken apex
          const tri = 1 - Math.abs(u - 0.5) * 2;
          let h = 1.9 + (gH - 1.9) * tri + (vn1(s * 2.3, sd) - 0.5) * 0.5;
          // the apex broken off, a ragged notch to one side
          const cut = gH - 0.6 - vn1(s * 0.9, sd + 3) * 0.9;
          h = Math.min(h, cut);
          return h;
        }
        const gone = vn1(s / 3.1, sd + 7);
        if (gone < 0.2 && corner === 0) return 0;
        const v = vn1(s / 2.2, sd);
        return 0.32 + 1.3 * Math.pow(v, 1.4) + corner + (vn1(s * 1.7, sd + 1) - 0.5) * 0.2;
      };
      const w = layRun(kit, a, b, t, top, look, groundAt, sd, { gaps, ext: [t / 2, -t / 2] });
      res.obstacles.push(...w.obstacles);
      res.low.push(...w.low);
      res.lines.push([a, b]);
      allFaces.push(...w.faces);
      for (const f of w.faces) if (f.top - f.foot > 1.4) tall.push(f);
    }
  });
  // ivy up the gable and the taller stretches
  const nIvy = Math.min(5, tall.length);
  for (let i = 0; i < nIvy; i++) {
    const f = tall[Math.floor(r() * tall.length)];
    layIvy(kit, f.x, f.z, f.nx, f.nz, f.foot, 1.2 + r() * 1.8, Math.min(f.top - f.foot - 0.1, 1.2 + r() * 3), seed + i * 31, month);
  }
  // tumble at the feet of the walls, and bramble in the angles
  for (let i = 0; i < allFaces.length; i++) {
    const f = allFaces[i];
    if (r() < 0.45) layTumble(kit, f.x + f.nx * 0.7, f.z + f.nz * 0.7, 1.3, 6 + Math.floor(r() * 8), look, groundAt, seed + i * 5, [f.nx, f.nz]);
    if (r() < 0.12) veg.put('bramble', f.x + f.nx * 0.8, groundAt(f.x + f.nx * 0.8, f.z + f.nz * 0.8) - 0.1, f.z + f.nz * 0.8, 1.1 + r() * 1.1, 0.55 + r() * 0.45);
  }
  for (const ring of fp) {
    for (const k of ring) {
      // a bramble in the corner, inside or out
      if (r() < 0.6) {
        const c = ring.reduce((acc, p) => [acc[0] + p[0] / ring.length, acc[1] + p[1] / ring.length], [0, 0] as XZ);
        const dx = c[0] - k[0];
        const dz = c[1] - k[1];
        const l = Math.hypot(dx, dz) || 1;
        const off = (r() < 0.6 ? 1.3 : -1.6) / l;
        const px = k[0] + dx * off;
        const pz = k[1] + dz * off;
        veg.put('bramble', px, groundAt(px, pz) - 0.1, pz, 1.4 + r() * 1.2, 0.7 + r() * 0.5);
      }
    }
  }
  // the young tree's foot: a fern or two, the ground broken
  const tree = ruinTreeSpot(fp);
  if (tree) {
    for (let i = 0; i < 3; i++) {
      const a = r() * 6.28;
      const px = tree[0] + Math.cos(a) * 1.1;
      const pz = tree[1] + Math.sin(a) * 1.1;
      veg.put('fern', px, groundAt(px, pz) - 0.05, pz, 0.8 + r() * 0.4, 0.55 + r() * 0.3);
    }
    res.obstacles.push({ x: tree[0], z: tree[1], hw: 0.35, hl: 0.35, yaw: 0 });
  }
  return res;
}
