import { rngOf } from '../layout';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { vary } from './kit';
import type { MasonryLook, WallResult } from './masonry';
import { layIvy, layRing, layTumble, vn1 } from './masonry';
import type { VegSet } from './veg';

/**
 * THE TOWER STUMP ("Tower Stump", on the server's `site.knoll` when it has
 * one): a round watchtower of coursed rubble on the knoll's crown, broken off
 * at 4-8 m with a ragged, stepped head grassed over; its foot battered out a
 * hand; a doorway on the side the lord comes up (jambs of bigger dressed
 * stones and a lintel over), a slit window or two higher up; one side gone —
 * a BREACH dropping to head height — and that fallen section lies in a spill
 * of tumbled stones and bonded lumps down the knoll's flank. Ivy climbs the
 * sheltered side; inside, the floor is a heap of fallen core.
 *
 * `door` and `spill` are unit (x, z) directions from the centre. The drum is a
 * solid to the walk but for its doorway: a lord can walk in and stand inside.
 */
export function layTowerStump(
  kit: SetPieceKit,
  veg: VegSet,
  x: number,
  z: number,
  rOut: number,
  look: MasonryLook,
  door: [number, number],
  spill: [number, number],
  groundAt: (x: number, z: number) => number,
  seed: number,
  month: number,
): SetPieceObstacle[] {
  const r = rngOf(seed * 19 + 77);
  const t = 1.2 + r() * 0.2;
  const H0 = 4.2 + r() * 3.6;
  const aD = Math.atan2(door[1], door[0]);
  const aB = Math.atan2(spill[1], spill[0]);
  const angD = (p: number, q: number) => Math.atan2(Math.sin(p - q), Math.cos(p - q));
  const breachW = 0.55 + r() * 0.25;
  const breachLow = 0.9 + r() * 1.2;
  const top = (a: number): number => {
    // the head: broken unevenly all round, a tooth or two standing higher
    let h = H0 * (0.84 + 0.16 * vn1(a * 2.2, seed)) + (vn1(a * 9, seed + 5) - 0.5) * 0.9;
    const tooth = Math.max(0, 1 - Math.abs(angD(a, aB + Math.PI * 0.8)) / 0.25);
    h += tooth * 1.1;
    // the breach: a V down to head height where the drum fell
    const d = Math.abs(angD(a, aB));
    if (d < breachW * 1.8) {
      const k = Math.min(1, Math.max(0, (d - breachW * 0.35) / (breachW * 1.45)));
      const s = k * k * (3 - 2 * k);
      h = breachLow + (h - breachLow) * s + (vn1(a * 14, seed + 9) - 0.5) * 0.35;
    }
    return h;
  };
  const doorHalf = 0.55 / rOut;
  const doorTop = 2.1;
  const lintel = 0.34;
  const wall: WallResult = layRing(kit, x, z, rOut, t, top, look, groundAt, seed, {
    gaps: [{ a0: aD - doorHalf, a1: aD + doorHalf, top: doorTop + lintel }],
    batter: 0.14,
  });
  const P = (a: number, rad: number): [number, number] => [x + Math.cos(a) * rad, z + Math.sin(a) * rad];
  const gDoor = groundAt(...P(aD, rOut - t / 2));
  const quoin: RGB = vary(look.stone, 0.7, 0.05);
  const UP: V3 = [0, 1, 0];
  // the jambs: bigger dressed stones through the wall's thickness, course by course
  for (const sd of [-1, 1]) {
    const aj = aD + sd * (doorHalf + 0.17 / rOut);
    const [jx, jz] = P(aj, rOut - t / 2);
    const R: V3 = [Math.cos(aj), 0, Math.sin(aj)];
    for (let y = gDoor - 0.25, k = 0; y < gDoor + doorTop; k++) {
      const h = 0.3 + r() * 0.08;
      const l = k % 2 ? 0.3 : 0.42;
      kit.box([jx, y + h / 2, jz], R, UP, t + 0.02, h - 0.015, l, vary(quoin, r(), 0.08));
      y += h;
    }
  }
  // the lintel: one long stone through the wall over the doorway
  {
    const [lx, lz] = P(aD, rOut - t / 2);
    const T: V3 = [-Math.sin(aD), 0, Math.cos(aD)];
    kit.box([lx, gDoor + doorTop + lintel / 2, lz], T, UP, 1.1 + 0.75, lintel, t + 0.06, vary(quoin, 0.3, 0.05));
    // a dark threshold of trodden earth through the doorway
    kit.box([lx, gDoor - 0.12, lz], T, UP, 1.05, 0.28, t + 0.3, [0.22, 0.19, 0.15]);
  }
  // slit windows: dark slots in the outer face, where the head is high enough
  for (const off of [Math.PI * 0.55, -Math.PI * 0.6]) {
    const a = aD + off;
    if (top(a) < 4.4 || Math.abs(angD(a, aB)) < breachW * 2) continue;
    const [sx, sz] = P(a, rOut - 0.03);
    const g = groundAt(...P(a, rOut));
    const T: V3 = [-Math.sin(a), 0, Math.cos(a)];
    kit.box([sx, g + 3.3, sz], T, UP, 0.16, 0.95, 0.09, [0.05, 0.045, 0.04]);
  }
  // inside: the fallen core, heaped against the walls and in the middle
  const rIn = rOut - t;
  layTumble(kit, x, z, rIn * 0.85, 70, look, groundAt, seed + 3);
  // the fallen section: a spill down the knoll from the breach
  {
    const [bx, bz] = P(aB, rOut + 0.6);
    layTumble(kit, bx, bz, 5.5, 190, look, groundAt, seed + 11, spill);
    layTumble(kit, bx, bz, 2.2, 60, look, groundAt, seed + 13);
    // bonded lumps: courses that came down whole
    for (let i = 0; i < 4; i++) {
      const d = 1.2 + r() * 4.5;
      const a = aB + (r() - 0.5) * 0.9;
      const [px, pz] = P(a, rOut + d);
      const g = groundAt(px, pz);
      const yaw = r() * Math.PI;
      const ax: V3 = [Math.cos(yaw), 0, Math.sin(yaw)];
      const tip = (r() - 0.5) * 0.7;
      const ay: V3 = [Math.sin(tip) * ax[2], Math.cos(tip), -Math.sin(tip) * ax[0]];
      const w = 0.9 + r() * 0.8;
      const h = 0.55 + r() * 0.4;
      kit.box([px, g + h * 0.25, pz], ax, ay, w, h, 0.7 + r() * 0.4, vary(look.stone, r(), 0.12));
      // its face still shows its courses: a band of stones on it
      kit.box([px, g + h * 0.25 + h * 0.18, pz], ax, ay, w * 1.02, 0.05, 0.72, look.core);
    }
  }
  // ivy up the sheltered side (away from the breach), a patch or two
  const faces = wall.faces.filter((f) => f.top - f.foot > 2.2 && Math.abs(angD(Math.atan2(f.z - z, f.x - x), aB)) > 1.2 && Math.abs(angD(Math.atan2(f.z - z, f.x - x), aD)) > 0.5);
  for (let i = 0; i < Math.min(3, faces.length); i++) {
    const f = faces[Math.floor(r() * faces.length)];
    layIvy(kit, f.x, f.z, f.nx, f.nz, f.foot, 1.4 + r() * 1.6, Math.min(f.top - f.foot - 0.2, 2.5 + r() * 2.5), seed + i * 13, month);
    veg.put('bramble', f.x + f.nx * 0.6, f.foot - 0.1, f.z + f.nz * 0.6, 1.2 + r() * 0.6, 0.6 + r() * 0.3);
  }
  // nettles and bramble at the foot of the breach
  for (let i = 0; i < 3; i++) {
    const [px, pz] = P(aB + (r() - 0.5) * 1.2, rOut + 0.8 + r() * 2.5);
    veg.put('bramble', px, groundAt(px, pz) - 0.1, pz, 1.0 + r() * 0.8, 0.5 + r() * 0.4);
  }
  return wall.obstacles;
}
