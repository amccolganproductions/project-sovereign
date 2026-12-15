import type { WildLandmark, WildLayout } from './layout';
import { hash2, lineDist } from './layout';
import type { RGB, SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './setpiece/kit';
import { groupBase, rectAlong, vary, wind } from './setpiece/kit';

/**
 * FISH-DRYING RACKS by a fishing shack (user 10-18: "maybe have some fishes
 * drying outside?"). A timber frame of two H-ends carrying two tiers of rails,
 * split fish hung over each rail in PAIRS by the tail (a cod split and opened
 * flat: a long kite, silver-grey when new, browning as it dries), and a
 * smoke-blackened barrel beside it where the fish are cured.
 *
 * Where: the shack's LANDWARD side, off to one flank - clear of the door and
 * the line out from it, of every path and road, of the jetty and the slip,
 * and on dry level ground. Each rack is a solid to the walk (a rect) and
 * clears the cover under it. The fish are ONE mesh for every rack (the kit's
 * shape group, on the detail material: the lying snow and the cloud shade
 * land on them as on the timber).
 */

const POST: RGB = [0.4, 0.33, 0.25];
const RAIL: RGB = [0.46, 0.39, 0.3];
const BARREL: RGB = [0.1, 0.085, 0.07];
const HOOP: RGB = [0.07, 0.06, 0.05];
const LID: RGB = [0.2, 0.17, 0.13];
const ROPE: RGB = [0.46, 0.4, 0.3];

/** A split fish's outline (u across its width, v down from the tail), for unit length. */
const FISH: [number, number][] = [
  [-0.07, 0],
  [0, 0.045],
  [0.07, 0],
  [0.05, 0.1],
  [0.085, 0.2],
  [0.115, 0.34],
  [0.105, 0.5],
  [0.07, 0.64],
  [0, 0.7],
  [-0.07, 0.64],
  [-0.105, 0.5],
  [-0.115, 0.34],
  [-0.085, 0.2],
  [-0.05, 0.1],
];

const HL = 1.45; // half the rack's length (along the shack's front)
const HW = 0.45;

export function layFishRacks(
  kit: SetPieceKit,
  L: WildLayout,
  lm: WildLandmark,
  groundAt: (x: number, z: number) => number,
  waterAt: (x: number, z: number) => { kind: string; level: number } | null,
): { obstacles: SetPieceObstacle[]; clears: SetPieceObstacle[] } {
  const out = { obstacles: [] as SetPieceObstacle[], clears: [] as SetPieceObstacle[] };
  // the shack itself: the largest plain box
  const boxes = lm.massing.filter((m) => m.shape === 'box');
  if (!boxes.length) return out;
  const hut = boxes.reduce((a, b) => (a.w * a.d >= b.w * b.d ? a : b));
  const t = ((hut.yaw ?? lm.yaw) * Math.PI) / 180;
  const X: V3 = [Math.cos(t), 0, Math.sin(t)]; // across the front
  const O: V3 = [Math.sin(t), 0, -Math.cos(t)]; // out the door, toward the water
  const hw = hut.w / 2;
  const hd = hut.d / 2;
  const door = lm.door;
  const dd: [number, number] = lm.door_dir ?? [O[0], O[2]];

  // everything a rack must keep clear of, as oriented rects (the massing's own frame)
  const keep = lm.massing.map((m) => {
    const mt = ((m.yaw ?? lm.yaw) * Math.PI) / 180;
    const grow = m.shape === 'jetty' || m.shape === 'slip' || m.shape === 'raft' ? 2.2 : 1.8;
    return { x: m.x, z: m.z, ax: Math.cos(mt), az: Math.sin(mt), hl: m.w / 2 + grow, hw: m.d / 2 + grow };
  });
  const inKeep = (x: number, z: number): boolean => keep.some((k) => Math.abs((x - k.x) * k.ax + (z - k.z) * k.az) < k.hl && Math.abs(-(x - k.x) * k.az + (z - k.z) * k.ax) < k.hw);
  const lines = [...L.paths.map((p) => p.pts), ...L.roads.map((r) => r.pts)].filter((p) => p.length > 1);
  const nearLine = (x: number, z: number, d: number): boolean => lines.some((p) => lineDist(x, z, p) < d);
  const wet = (x: number, z: number): boolean => !!waterAt(x, z) || (L.sea_level !== null && groundAt(x, z) < L.sea_level + 0.7);

  const ok = (cx: number, cz: number): boolean => {
    for (const [u, v] of [[-HL, -HW], [HL, -HW], [HL, HW], [-HL, HW], [0, 0], [-HL - 1.2, 0], [HL + 1.2, 0]] as [number, number][]) {
      const x = cx + X[0] * u + O[0] * v;
      const z = cz + X[2] * u + O[2] * v;
      if (wet(x, z) || inKeep(x, z) || nearLine(x, z, 2.7)) return false;
      // not in the door's way: the door itself, and the line out from it
      const dx = x - door[0];
      const dz = z - door[1];
      if (Math.hypot(dx, dz) < 4.5) return false;
      if (dx * dd[0] + dz * dd[1] > -1 && Math.abs(-dx * dd[1] + dz * dd[0]) < 2.2) return false;
    }
    // level enough that a frame stands true
    return Math.abs(groundAt(cx - X[0] * HL, cz - X[2] * HL) - groundAt(cx + X[0] * HL, cz + X[2] * HL)) <= 0.55;
  };

  // candidates: the landward half, each flank, near to far; the first two that fit and keep apart
  const cands: { x: number; z: number; cost: number }[] = [];
  for (const side of [1, -1]) {
    for (const back of [-1.2, -3.5, -6, -8.5, 0.5]) {
      for (const off of [3.2, 5, 7, 9.5]) {
        const x = hut.x + X[0] * side * (hw + off) + O[0] * back;
        const z = hut.z + X[2] * side * (hw + off) + O[2] * back;
        cands.push({ x, z, cost: off + Math.abs(back + 2) * 0.5 + (side < 0 ? 0.15 : 0) + hash2(Math.round(x), Math.round(z), 6401) * 0.4 });
      }
    }
  }
  // and straight behind the shack, landward
  for (const back of [-hd - 4, -hd - 6.5, -hd - 9]) cands.push({ x: hut.x + O[0] * back, z: hut.z + O[2] * back, cost: 6 - back * 0.3 });
  cands.sort((a, b) => a.cost - b.cost);
  const picks: { x: number; z: number }[] = [];
  for (const c of cands) {
    if (picks.length >= 2) break;
    if (!ok(c.x, c.z)) continue;
    if (picks.some((p) => Math.hypot(p.x - c.x, p.z - c.z) < 7)) continue;
    picks.push({ x: c.x, z: c.z });
  }
  if (!picks.length) return out;

  const fishG = kit.group('fish', { casts: false });
  picks.forEach((pk, ri) => {
    const seed = ri * 97 + Math.round(Math.abs(pk.x) * 7 + Math.abs(pk.z) * 11);
    const rnd = (a: number, b = 0) => hash2(seed * 31 + a, b * 13 + 5, 6411);
    const P = (u: number, v: number, y: number): V3 => [pk.x + X[0] * u + O[0] * v, y, pk.z + X[2] * u + O[2] * v];
    const gAt = (u: number, v: number) => {
      const p = P(u, v, 0);
      return groundAt(p[0], p[2]);
    };
    // the frame: an H at each end (two posts, a crossbar, a brace) and two rails per tier
    const gMax = Math.max(gAt(-HL, 0), gAt(HL, 0));
    const yTop = gMax + 1.95;
    const yMid = gMax + 1.3;
    for (const u of [-HL, HL]) {
      for (const v of [-0.3, 0.3]) kit.pole(P(u, v, gAt(u, v) - 0.25), P(u, v, yTop + 0.1), 0.085, vary(POST, rnd(1, Math.round(u * 3 + v * 7))));
      kit.pole(P(u, -0.34, yMid - 0.18), P(u, 0.34, yMid - 0.18), 0.06, vary(POST, rnd(2, Math.round(u))));
      kit.pole(P(u, -0.3, gAt(u, -0.3) + 0.3), P(u, 0.3, yMid - 0.18), 0.045, vary(POST, rnd(3, Math.round(u))));
    }
    for (const [y, d, k] of [[yTop, 0.07, 4], [yMid, 0.06, 6]] as [number, number, number][]) {
      for (const v of [-0.3, 0.3]) kit.pole(P(-HL - 0.25, v, y), P(HL + 0.25, v, y), d, vary(RAIL, rnd(k, v > 0 ? 1 : 0)));
    }
    // the fish, in pairs, tail over the rail
    let n = 0;
    for (const [yRail, tier] of [[yTop, 0], [yMid, 1]] as [number, number][]) {
      for (const vr of [-0.3, 0.3]) {
        for (let u = -HL + 0.22; u < HL - 0.12; u += 0.3) {
          // the lower tier is thinner, some pairs not yet hung
          if (rnd(10 + tier, Math.round(u * 10 + vr * 20)) < 0.1 + 0.12 * tier) continue;
          for (const sd of [-1, 1]) {
            const k = rnd(20 + n, tier);
            const len = 0.46 * (0.85 + 0.3 * rnd(50 + n));
            // dried: new ones silver-grey, old ones brown
            const age = Math.min(1, Math.max(0, rnd(60 + n) * 0.7 + (tier === 0 ? 0.3 : 0)));
            hangFish(fishG, P, u + sd * 0.07 + (rnd(30 + n) - 0.5) * 0.03, vr, yRail - 0.02, len, (rnd(40 + n) - 0.5) * 0.18, age, k);
            n++;
          }
          // the cord a pair hangs by
          kit.pole(P(u - 0.07, vr, yRail - 0.012), P(u + 0.07, vr, yRail - 0.012), 0.012, ROPE);
        }
      }
    }
    // the smoke-blackened barrel by the end of the rack, with its hoops and a lid
    const bu = (ri % 2 === 0 ? 1 : -1) * (HL + 1.0);
    const bp = P(bu, 0.1, 0);
    const bg = groundAt(bp[0], bp[2]);
    if (!wet(bp[0], bp[2]) && !inKeep(bp[0], bp[2]) && !nearLine(bp[0], bp[2], 2.2)) {
      kit.pole([bp[0], bg - 0.05, bp[2]], [bp[0], bg + 0.82, bp[2]], 0.56, vary(BARREL, rnd(80), 0.18));
      for (const hy of [0.12, 0.7]) kit.pole([bp[0], bg + hy, bp[2]], [bp[0], bg + hy + 0.05, bp[2]], 0.6, vary(HOOP, rnd(81, Math.round(hy * 10))));
      kit.pole([bp[0], bg + 0.82, bp[2]], [bp[0], bg + 0.86, bp[2]], 0.5, vary(LID, rnd(83)));
      out.obstacles.push({ x: bp[0], z: bp[2], hw: 0.34, hl: 0.34, yaw: 0 });
      out.clears.push({ x: bp[0], z: bp[2], hw: 0.4, hl: 0.4, yaw: 0 });
    }
    // the rack is a solid to the walk, and nothing grows through it
    out.obstacles.push(rectAlong(pk.x, pk.z, X[0], X[2], HL + 0.3, 0.55));
    out.clears.push(rectAlong(pk.x, pk.z, X[0], X[2], HL + 0.5, 0.9));
  });
  return out;
}

/**
 * One split fish hung by the tail from (u, v) at height y: a flat kite with a
 * little belly to it, drawn on both faces (each its own vertices, so the two
 * sides light on their own), swung a little out of the rack's plane.
 */
function hangFish(g: ShapeGroup, P: (u: number, v: number, y: number) => V3, u: number, v: number, y: number, len: number, swing: number, age: number, k: number): void {
  // silver-grey new, browning and darkening as it dries
  const fresh: RGB = [0.66, 0.67, 0.62];
  const dry: RGB = [0.5, 0.35, 0.21];
  const base: RGB = [fresh[0] + (dry[0] - fresh[0]) * age, fresh[1] + (dry[1] - fresh[1]) * age, fresh[2] + (dry[2] - fresh[2]) * age];
  const cs = Math.cos(swing);
  const sn = Math.sin(swing);
  const ring: V3[] = FISH.map(([fu, fv]) => P(u + fu * len, v + sn * fv * len, y - fv * len * cs));
  const mid = P(u, v + sn * 0.34 * len, y - 0.34 * len * cs);
  // the face normal: the rack's v axis (the fish hangs across it)
  const o = P(0, 0, 0);
  const f = P(0, 1, 0);
  const N: V3 = [f[0] - o[0], 0, f[2] - o[2]];
  const bulge = 0.02 * (len / 0.46);
  for (const face of [1, -1]) {
    const c0 = groupBase(g);
    for (let i = 0; i < ring.length; i++) {
      g.pos.push(ring[i][0], ring[i][1], ring[i][2]);
      // the tail and head tips darkest, a little mottling
      const tip = i === 1 || i === 8 ? 0.8 : 1;
      const vv = (0.86 + 0.2 * ((k * 7 + i * 0.37) % 1)) * tip * (face > 0 ? 1 : 0.94);
      g.col.push(base[0] * vv, base[1] * vv, base[2] * vv, 1);
    }
    // the belly, lifted toward this face
    g.pos.push(mid[0] + N[0] * bulge * face, mid[1], mid[2] + N[2] * bulge * face);
    g.col.push(Math.min(1, base[0] * 1.14), Math.min(1, base[1] * 1.1), Math.min(1, base[2] * 1.08), 1);
    const ci = c0 + ring.length;
    for (let i = 0; i < ring.length; i++) wind(g.pos, g.idx, ci, c0 + i, c0 + ((i + 1) % ring.length), [N[0] * face, 0, N[2] * face]);
  }
  if (g.uvs) for (let i = 0; i < (ring.length + 1) * 2; i++) g.uvs.push(0, 0);
}
