import { rngOf } from '../layout';
import { layHull } from './hull';
import type { SetPieceKit, SetPieceObstacle } from './kit';
import { rectAlong, vary } from './kit';

/**
 * A ROWING BOAT drawn up on the shore ("Rowing Boat"): a 4.6 m clinker
 * faering — five tarred strakes a side lapped over each other, a keel, stem
 * and stern posts rising at both ends, ribs inside, two thwarts, a pair of
 * oars shipped across them and the tholes they work against. She lies with
 * her bow to the water, ready to be run down it, resting a little over on
 * her bilge. A solid to the walk.
 */
export function layBoat(kit: SetPieceKit, x: number, z: number, toSea: [number, number], groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 71 + 5);
  const len = 4.6;
  const beam = 1.45;
  const depth = 0.62;
  const skew = (r() - 0.5) * 0.5;
  const A: [number, number] = [toSea[0] * Math.cos(skew) - toSea[1] * Math.sin(skew), toSea[0] * Math.sin(skew) + toSea[1] * Math.cos(skew)];
  let yb = groundAt(x + (A[0] * len) / 2, z + (A[1] * len) / 2) - 0.06;
  let ys = groundAt(x - (A[0] * len) / 2, z - (A[1] * len) / 2) - 0.06;
  const ym = groundAt(x, z) - 0.06;
  const sag = ym - (yb + ys) / 2;
  if (sag < 0) {
    yb += sag;
    ys += sag;
  }
  const keelY = (t: number) => ys + ((yb - ys) * (t + 1)) / 2;
  const hull = layHull(kit, {
    o: [x, z],
    a: A,
    len,
    beam,
    depth,
    heel: (r() < 0.5 ? 1 : -1) * (0.1 + r() * 0.08),
    keelY,
    strakes: 5,
    pitch: 0.42,
    plankT: 0.03,
    ribW: 0.055,
    colours: { strake: [0.4, 0.33, 0.26], rib: [0.6, 0.49, 0.36], keel: [0.3, 0.25, 0.2] },
    groundAt,
    seed,
  });
  const wood = [0.66, 0.54, 0.4] as const;
  // thwarts: the seats across her
  for (const tt of [-0.32, 0.18]) {
    const hh = hull.sheer(tt) * 0.62;
    const w = hull.halfBeam(tt) * 0.9;
    kit.beam(hull.at(tt, -w, hh), hull.at(tt, w, hh), 0.24, 0.035, [0, 1, 0], vary(wood, r()));
  }
  // the tholes: pins on the gunwale the oars work against
  for (const sd of [1, -1]) {
    const tt = -0.02;
    const p = hull.at(tt, sd * hull.halfBeam(tt) * 0.98, hull.sheer(tt));
    const q = hull.at(tt, sd * hull.halfBeam(tt) * 0.98, hull.sheer(tt) + 0.16);
    kit.pole(p, q, 0.035, [0.3, 0.24, 0.18]);
  }
  // the oars, shipped: lying fore and aft along the thwarts, blades at the stern
  for (const sd of [1, -1]) {
    const c = sd * 0.28;
    const a = hull.at(0.62, c, hull.sheer(0.18) * 0.62 + 0.05);
    const b = hull.at(-0.95, c * 1.1, hull.sheer(-0.32) * 0.62 + 0.09);
    kit.pole(a, b, 0.045, vary(wood, r()));
    const bl0 = hull.at(-0.95, c * 1.1, hull.sheer(-0.32) * 0.62 + 0.09);
    const bl1 = hull.at(-1.22, c * 1.15, hull.sheer(-0.32) * 0.62 + 0.12);
    kit.beam(bl0, bl1, 0.15, 0.02, [0, 1, 0], vary(wood, r()));
  }
  return [rectAlong(x, z, A[0], A[1], len / 2 + 0.15, beam / 2 + 0.15)];
}
