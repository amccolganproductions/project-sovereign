import { rngOf } from '../layout';
import { fbm2 } from '../terrain';
import type { SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './kit';
import { groupBase, rectAlong, vary, wind } from './kit';

/**
 * A SALT PAN ("Salt Pan"): a shallow tank of puddled clay where the sea is
 * let in and left to the sun and wind — banks of clay a hand high round a
 * floor of grey clay, BRINE in it (real water: the still-water shader, so it
 * holds the sky), and as it dries a white CRUST forming at its edges. Each pan
 * is at its own stage: fresh brine, crusting, or drawn down to salt with the
 * salt raked into a heap. The pans of a place lie square to one another
 * (`along`: the place's one bearing), as a worked set does.
 *
 * Built level: the floor is at the highest ground under it, and the banks
 * run down to the lowest, so on a slope the downhill bank is the taller
 * (built up) and nothing floats. The pan is a solid to the walk (wading
 * through brine is not walking).
 */
export function laySaltPan(
  kit: SetPieceKit,
  groups: { brine: ShapeGroup; crust: ShapeGroup; heap: ShapeGroup },
  x: number,
  z: number,
  along: [number, number],
  groundAt: (x: number, z: number) => number,
  seed: number,
): SetPieceObstacle[] {
  const r = rngOf(seed * 53 + 11);
  const L = 3.6;
  const W = 2.6;
  const wall = 0.3;
  const A: V3 = [along[0], 0, along[1]];
  const S: V3 = [-along[1], 0, along[0]];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  let gMax = -Infinity;
  let gMin = Infinity;
  for (let i = -2; i <= 2; i++) {
    for (let j = -1; j <= 1; j++) {
      const p = P((i * L) / 4, (j * W) / 2, 0);
      const g = groundAt(p[0], p[2]);
      gMax = Math.max(gMax, g);
      gMin = Math.min(gMin, g);
    }
  }
  const floorY = gMax + 0.03;
  const top = floorY + 0.24;
  const bot = gMin - 0.2;
  const up: V3 = [0, 1, 0];
  const dryClay = [0.55, 0.51, 0.45] as const;
  const wetClay = [0.4, 0.38, 0.35] as const;
  // the floor, and the banks round it
  const iL = L - wall * 2;
  const iW = W - wall * 2;
  kit.clay(P(0, 0, floorY - 0.07), A, up, iL + 0.06, 0.14, iW + 0.06, vary(wetClay, r(), 0.08));
  const h = top - bot;
  for (const sd of [-1, 1]) {
    kit.clay(P(0, sd * (W / 2 - wall / 2), bot + h / 2), A, up, L, h, wall, vary(dryClay, r(), 0.1));
    kit.clay(P(sd * (L / 2 - wall / 2), 0, bot + h / 2), A, up, wall, h, iW, vary(dryClay, r(), 0.1));
  }
  // the bank tops are trodden and rounded: a cap a little wider than the bank
  for (const sd of [-1, 1]) {
    kit.clay(P(0, sd * (W / 2 - wall / 2), top + 0.015), A, up, L + 0.04, 0.05, wall + 0.08, vary(dryClay, r(), 0.1));
    kit.clay(P(sd * (L / 2 - wall / 2), 0, top + 0.015), A, up, wall + 0.08, 0.05, iW, vary(dryClay, r(), 0.1));
  }
  const stage = r() < 0.4 ? 0 : r() < 0.6 ? 1 : 2;
  const brineY = floorY + 0.1;
  // the brine: a sheet over the floor (its own still-water material)
  if (stage < 2) {
    const g = groups.brine;
    const b0 = groupBase(g);
    const nu = 6;
    const nv = 4;
    for (let j = 0; j <= nv; j++) {
      for (let i = 0; i <= nu; i++) {
        const p = P(-iL / 2 + (iL * i) / nu, -iW / 2 + (iW * j) / nv, brineY);
        g.pos.push(p[0], p[1], p[2]);
        g.col.push(1, 1, 1, 1);
      }
    }
    for (let j = 0; j < nv; j++) {
      for (let i = 0; i < nu; i++) {
        const a = b0 + j * (nu + 1) + i;
        wind(g.pos, g.idx, a, a + 1, a + nu + 2, up);
        wind(g.pos, g.idx, a, a + nu + 2, a + nu + 1, up);
      }
    }
  }
  // the crust: white at the edges as it dries (stage 1), or over the whole floor (stage 2)
  if (stage > 0) {
    const g = groups.crust;
    const b0 = groupBase(g);
    const nu = 16;
    const nv = 10;
    const keep: boolean[] = [];
    for (let j = 0; j <= nv; j++) {
      for (let i = 0; i <= nu; i++) {
        const u = -iL / 2 + (iL * i) / nu;
        const v = -iW / 2 + (iW * j) / nv;
        const p = P(u, v, brineY + 0.012);
        g.pos.push(p[0], p[1], p[2]);
        const n = fbm2(p[0] * 0.9, p[2] * 0.9, 61, 2);
        const t = 0.9 + 0.08 * n;
        g.col.push(t, t * 0.99, t * 0.95, 1);
        // distance in from the bank, against a ragged reach of crust
        const edge = Math.min(iL / 2 - Math.abs(u), iW / 2 - Math.abs(v));
        keep.push(stage === 2 ? n > 0.18 || edge < 0.5 : edge < 0.18 + 0.55 * n);
      }
    }
    for (let j = 0; j < nv; j++) {
      for (let i = 0; i < nu; i++) {
        const a = j * (nu + 1) + i;
        if (!(keep[a] && keep[a + 1] && keep[a + nu + 1] && keep[a + nu + 2])) continue;
        wind(g.pos, g.idx, b0 + a, b0 + a + 1, b0 + a + nu + 2, up);
        wind(g.pos, g.idx, b0 + a, b0 + a + nu + 2, b0 + a + nu + 1, up);
      }
    }
  }
  // a heap of raked salt: on the floor of a drawn pan, or beside the bank of a crusting one
  if (stage > 0 || r() < 0.3) {
    const inside = stage === 2;
    const hx = inside ? (r() < 0.5 ? -1 : 1) * (iL / 2 - 0.55) : (r() - 0.5) * L * 0.6;
    const hz = inside ? (r() - 0.5) * 0.4 : (r() < 0.5 ? -1 : 1) * (W / 2 + 0.75);
    const c = P(hx, hz, 0);
    const gy = inside ? brineY : groundAt(c[0], c[2]) - 0.03;
    saltHeap(groups.heap, c[0], gy, c[2], 0.48 + r() * 0.22, 0.42 + r() * 0.24, seed);
  }
  // the salter's rake leaning on a bank
  if (r() < 0.6) {
    const sd = r() < 0.5 ? -1 : 1;
    const foot = P((r() - 0.5) * L * 0.5, sd * (W / 2 + 1.05), 0);
    foot[1] = groundAt(foot[0], foot[2]);
    const head = P((r() - 0.5) * L * 0.3, sd * (W / 2 - 0.1), top + 0.05);
    const wood = [0.42, 0.33, 0.24] as const;
    kit.pole(foot, head, 0.045, vary(wood, r()));
    const hA = P(-0.3, sd * (W / 2 - 0.1), 0);
    const hB = P(0.3, sd * (W / 2 - 0.1), 0);
    kit.beam([hA[0], top + 0.08, hA[2]], [hB[0], top + 0.08, hB[2]], 0.08, 0.05, up, vary(wood, r()));
  }
  return [rectAlong(x, z, along[0], along[1], L / 2 + 0.05, W / 2 + 0.05)];
}

/** A heap of salt: a lumpy cone, white, sullied at the foot. */
function saltHeap(g: ShapeGroup, x: number, y: number, z: number, rad: number, h: number, seed: number): void {
  const b0 = groupBase(g);
  const SEG = 14;
  const RINGS = 4;
  for (let k = 0; k < RINGS; k++) {
    const f = k / RINGS;
    for (let s = 0; s < SEG; s++) {
      const a = (s / SEG) * Math.PI * 2;
      const n = fbm2(Math.cos(a) * 1.7 + seed, Math.sin(a) * 1.7 + k, 63, 2);
      const rr = rad * (1 - f) * (0.85 + 0.3 * n);
      g.pos.push(x + Math.cos(a) * rr, y + h * (1 - Math.pow(1 - f, 1.6)) - (k === 0 ? 0.05 : 0), z + Math.sin(a) * rr);
      const t = k === 0 ? 0.72 : 0.9 + 0.06 * n;
      g.col.push(t, t * 0.98, t * 0.93, 1);
    }
  }
  const apex = g.pos.length / 3;
  g.pos.push(x, y + h, z);
  g.col.push(0.96, 0.95, 0.92, 1);
  for (let k = 0; k + 1 < RINGS; k++) {
    for (let s = 0; s < SEG; s++) {
      const s1 = (s + 1) % SEG;
      const a = b0 + k * SEG + s;
      const b = b0 + k * SEG + s1;
      const c = b0 + (k + 1) * SEG + s1;
      const d = b0 + (k + 1) * SEG + s;
      const am = ((s + 0.5) / SEG) * Math.PI * 2;
      const out: V3 = [Math.cos(am), 0.6, Math.sin(am)];
      wind(g.pos, g.idx, a, b, c, out);
      wind(g.pos, g.idx, a, c, d, out);
    }
  }
  for (let s = 0; s < SEG; s++) {
    const s1 = (s + 1) % SEG;
    wind(g.pos, g.idx, b0 + (RINGS - 1) * SEG + s, b0 + (RINGS - 1) * SEG + s1, apex, [0, 1, 0]);
  }
}
