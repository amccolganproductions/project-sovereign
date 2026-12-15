import { hash2, rngOf } from '../layout';
import { layHull } from './hull';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './kit';
import { cross, norm, rectAlong, vary } from './kit';

/**
 * THE WRECK ("Wreck Ribs"): a trading ship of 15-19 m, double-ended and
 * clinker-built, driven up the beach and left there — lying along the shore,
 * laid over toward the sea, her stern sunk deep in the sand. The seaward
 * (low) side keeps most of its planking; the landward side is stove in
 * amidships, so her RIBS stand bare against the sky with the keel under
 * them; the stem still rises at the bow, a broken mast stands in her, and
 * her planks lie strewn along the tideline.
 *
 * `toSea`: the unit direction to the water (the layout's water_bearing, or
 * downhill). The hull is a solid to the walk (one rect): there is sand in
 * her to the gunwale on the low side and no floor to stand on.
 */
export function layWreck(kit: SetPieceKit, x: number, z: number, toSea: [number, number], groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 131 + 17);
  const len = 15 + r() * 4;
  const beam = len * 0.25;
  const depth = len * 0.115;
  // along the shore, skewed a little (a ship comes ashore as the sea leaves her)
  const skew = (r() - 0.5) * 0.7;
  const along0: [number, number] = [-toSea[1], toSea[0]];
  const a: [number, number] = [along0[0] * Math.cos(skew) - along0[1] * Math.sin(skew), along0[0] * Math.sin(skew) + along0[1] * Math.cos(skew)];
  // which side is seaward (+s of the hull frame is (-a.z, a.x))
  const sSea = -a[1] * toSea[0] + a[0] * toSea[1] > 0 ? 1 : -1;
  // lay her over toward the sea: the hull's +s goes down, so flip `a` if the sea is on -s
  const A: [number, number] = sSea > 0 ? a : [-a[0], -a[1]];
  // ... and the bow: the end that is the less buried (by a hash)
  const heel = 0.36 + r() * 0.12;
  const bow: V3 = [x + (A[0] * len) / 2, 0, z + (A[1] * len) / 2];
  const stern: V3 = [x - (A[0] * len) / 2, 0, z - (A[1] * len) / 2];
  let yb = groundAt(bow[0], bow[2]) - 0.5;
  let ys = groundAt(stern[0], stern[2]) - 1.7;
  const ym = groundAt(x, z) - 1.0;
  // the middle of the keel never floats over the sand
  const sag = ym - (yb + ys) / 2;
  if (sag < 0) {
    yb += sag;
    ys += sag;
  }
  const keelY = (t: number) => ys + ((yb - ys) * (t + 1)) / 2;
  const pitch = 0.85;
  const n = Math.max(4, Math.round(len / pitch));
  // the breach: a stretch of the landward side, a third of her length, stove in
  const b0 = Math.floor(n * (0.3 + r() * 0.15));
  const b1 = b0 + Math.floor(n * (0.3 + r() * 0.1));
  const strakes = 9;
  const hs = (p: number, q: number) => hash2(p, q, seed);
  const hull = layHull(kit, {
    o: [x, z],
    a: A,
    len,
    beam,
    depth,
    heel,
    keelY,
    strakes,
    pitch,
    plankT: 0.055,
    ribW: 0.2,
    colours: { strake: [0.66, 0.61, 0.53], rib: [0.55, 0.48, 0.4], keel: [0.38, 0.33, 0.27] },
    groundAt,
    seed,
    damage: {
      strake(sd, k, i) {
        const hRnd = hs(k * 31 + i, sd > 0 ? 7 : 9);
        if (sd > 0) {
          // the low side: whole but for a few sprung planks and the top strakes at the stern
          if (k >= strakes - 2 && i < n * 0.25) return false;
          return hRnd > 0.08;
        }
        // the high side: stove in over the breach (only the garboards left), ragged beyond it
        if (i >= b0 && i <= b1) return k < 1 + Math.floor(hs(i, 3) * 2);
        const edge = Math.min(Math.abs(i - b0), Math.abs(i - b1));
        if (edge < 3 && k > 3 + edge + Math.floor(hRnd * 2)) return false;
        if (k >= strakes - 1 && hRnd < 0.5) return false;
        return hRnd > 0.1;
      },
      rib(sd, i) {
        if (sd > 0) return 1;
        if (i >= b0 && i <= b1) {
          // bare ribs: most stand to the sheer, some broken off, one or two gone
          const h = hs(i, 41);
          return h < 0.12 ? 0 : h < 0.4 ? 0.45 + h : 1;
        }
        return 1;
      },
      rail(sd, i) {
        if (sd > 0) return !(i < n * 0.25);
        return !(i >= b0 - 1 && i <= b1 + 1) && hs(i, 13) > 0.2;
      },
    },
  });
  const C = { wood: [0.64, 0.59, 0.51] as RGB, dark: [0.46, 0.4, 0.33] as RGB };

  // beams across her: two surviving thwarts/cross-beams, one sprung
  for (const tt of [-0.45, 0.4]) {
    const hh = hull.sheer(tt) * 0.72;
    const w = hull.halfBeam(tt) * 0.82;
    kit.beam(hull.at(tt, -w, hh), hull.at(tt, w, hh), 0.22, 0.18, [0, 1, 0], vary(C.dark, r()));
  }
  // the mast: its step on the keel a little forward of the middle, broken off at a ragged top —
  // tall enough to break the skyline from the road (S1 round 2: she read small from the approach)
  {
    const tm = 0.08;
    const foot = hull.at(tm, 0, 0);
    const mh = 4.4 + r() * 1.8;
    const top = hull.at(tm, -0.35, mh);
    kit.pole(foot, top, 0.34, [0.52, 0.46, 0.38]);
    // the splintered top: two thin slivers
    const up = norm([top[0] - foot[0], top[1] - foot[1], top[2] - foot[2]]);
    for (const [ox, h] of [[0.08, 0.55], [-0.07, 0.35]] as [number, number][]) {
      const side = norm(cross(up, [0, 0, 1]));
      const p0: V3 = [top[0] + side[0] * ox, top[1] + side[1] * ox, top[2] + side[2] * ox];
      const p1: V3 = [p0[0] + up[0] * h, p0[1] + up[1] * h, p0[2] + up[2] * h];
      kit.pole(p0, p1, 0.1, [0.58, 0.51, 0.42]);
    }
    // the mast partner: a heavy block across the keel at the step
    kit.beam(hull.at(tm - 0.04, 0, 0.15), hull.at(tm + 0.04, 0, 0.15), 0.9, 0.3, [0, 1, 0], C.dark);
  }

  // FUTTOCKS standing proud: over the breach the frames' upper timbers stand on
  // past the sheer, bare and black against the sky — the silhouette of a wreck
  {
    const n = hull.stations;
    const tOf = (i: number) => -0.97 + (1.94 * i) / n;
    for (let i = b0; i <= b1; i++) {
      const hh = hs(i, 57);
      // only on a frame that still stands whole to the sheer (damage.rib above)
      if (hh < 0.35 || hs(i, 41) < 0.4) continue;
      const t = tOf(i);
      const hb = hull.halfBeam(t);
      if (hb < 0.3) continue;
      const sh = hull.sheer(t);
      const ext = 0.7 + hh * 1.5;
      const p0 = hull.at(t, -hb * 0.97, sh - 0.1);
      const p1 = hull.at(t, -hb * (1.02 + 0.06 * hh), sh + ext);
      kit.beam(p0, p1, 0.2, 0.17, norm([A[0], 0, A[1]]), vary([0.4, 0.34, 0.28], hh));
    }
  }

  // her planking strewn along the tideline: long boards half in the sand, a broken rib or two
  const strewn = 12 + Math.floor(r() * 6);
  for (let i = 0; i < strewn; i++) {
    // along the shore either side of her, a few toward the sea
    const along = (r() - 0.5) * (len + 14);
    const out = (r() - 0.3) * 9 * (r() < 0.5 ? 1 : 0.5);
    const px = x + A[0] * along + toSea[0] * (out + beam * 0.8);
    const pz = z + A[1] * along + toSea[1] * (out + beam * 0.8);
    const l = 1.6 + r() * 3.2;
    const yaw = Math.atan2(A[1], A[0]) + (r() - 0.5) * 1.4;
    const dx = Math.cos(yaw) * (l / 2);
    const dz = Math.sin(yaw) * (l / 2);
    const ga = groundAt(px - dx, pz - dz);
    const gb = groundAt(px + dx, pz + dz);
    const t = 0.05;
    if (r() < 0.2) {
      // a rib: a curved timber lying on its side, one end in the sand
      kit.beam([px - dx, ga - 0.05, pz - dz], [px, Math.max(ga, gb) + 0.25, pz], 0.18, 0.16, [0, 1, 0], vary(C.dark, r()));
      kit.beam([px, Math.max(ga, gb) + 0.25, pz], [px + dx * 0.8, gb + 0.15, pz + dz * 0.8], 0.18, 0.16, [0, 1, 0], vary(C.dark, r()));
      continue;
    }
    const tilt = (r() - 0.5) * 0.25;
    kit.beam([px - dx, ga + t * 0.3 - 0.02, pz - dz], [px + dx, gb + t * 0.3 + tilt * 0.3 - 0.06, pz + dz], 0.22 + r() * 0.12, t, [tilt, 1, 0], vary(C.wood, r(), 0.2));
  }
  // a block for the walk over the whole hull
  return [rectAlong(x, z, A[0], A[1], len / 2 + 0.3, beam / 2 + 0.4)];
}
