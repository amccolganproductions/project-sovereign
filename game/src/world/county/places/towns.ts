import { Color3 } from '@babylonjs/core';
import { FOUND, Kit, PC, geoOf, hashStr, hashXY, mix } from './kit';
import type { Batch, P2 } from './kit';
import { cogModel, modelDef } from './models';

/**
 * TOWNS, CITIES AND VILLAGES on the county map (design C).
 *
 * Drawn from what world-gen kept for every one of them (the county payload,
 * backend world_api.world_county): the town's BOUNDARY rings — where a city
 * raises a stone curtain with drum towers and gatehouses, a town a ditch and
 * palisade, a village nothing — its VISUAL BUILDINGS (a scatter of house
 * spots with their facings) and VISUAL ROADS (its lanes from the market
 * outward). A town is filled out past that scatter along its lanes and over
 * its ground, so it reads as a town and not as five houses in a field; a
 * market square opens at its heart with the church on it (a city's minster
 * and spire, a town's red-capped tower, a village's chapel and bellcote, the
 * world map's own vocabulary); a coastal town gets its harbour — a quay, a
 * jetty out to sea, a cog moored along it — and a village its mill, a
 * watermill on its river or a windmill on its rise.
 *
 * A place seen only on the overworld payload (a neighbouring county's, where
 * no county payload is loaded) has none of that data: it gets a ring of the
 * world map icon's size and its lanes from the roads that reach it.
 *
 * Every house stands on LAND: a spot whose ground is the sea (the old
 * scatter put some of Great Mont Town's in it) is dropped.
 */

export interface TownInput {
  id: string;
  name: string;
  type: 'Settlement' | 'Village';
  /** The place's stored kind ('City' | 'Town' | 'Village'; a new world's),
   *  read before the name; absent in an old world, whose name decides. */
  kind?: string;
  x: number;
  z: number;
  /** World-coordinate boundary rings; null for a place seen only from afar. */
  rings: P2[][] | null;
  /** [x, z, size class 0-3, facing radians]. */
  buildings: [number, number, number, number][] | null;
  lanes: P2[][] | null;
  coastal: boolean;
  river: boolean;
}

export interface TownEnv {
  heightAt: (x: number, z: number) => number;
  /** Signed distance to the shore, + on land (the atlas coast); null: heightAt alone. */
  shore: ((x: number, z: number) => number) | null;
  /** The world roads that end at this place, and those that pass through it
   *  (their paths, world coords): the houses keep clear of them all. */
  roads: P2[][];
  /** Rendered rivers near the place (the atlas's), for a village's watermill. */
  rivers: { path: P2[]; hw: number[] }[];
  /** Ride & Talk: a mounted column rides the roads through the place. Its
   *  gates are drawn wide and high enough to ride through (the county map's
   *  are tokens, ~1 across and 1.2 high). */
  ride?: boolean;
}

export interface MillPart {
  kind: 'windmill' | 'watermill';
  x: number;
  z: number;
  y: number;
  yaw: number;
  /** The model's scale (a village's mill is a little smaller than a lone one). */
  s: number;
}

export interface TownOut {
  /** The footprint's reach from the centre, and its tallest point. */
  radius: number;
  height: number;
  /** Is (x, z) inside the town (its rings, or its reach)? */
  contains(x: number, z: number): boolean;
  mills: MillPart[];
  houses: number;
  /** The keep-out the land should hold for it (trees, sheep): centre and reach. */
  pad: { x: number; z: number; r: number };
}

type Rank = 'city' | 'town' | 'village';

const RANK = {
  city: { R: 7.2, lane: 0.4, square: [2.0, 1.6], cap: 150, laneStep: 1.0 },
  town: { R: 5.4, lane: 0.34, square: [1.6, 1.25], cap: 80, laneStep: 1.05 },
  village: { R: 2.9, lane: 0.24, square: [0, 0], cap: 10, laneStep: 1.15 },
} as const;
/** The church's token scale (authored at the world map icon's size). */
const CHURCH_S = { city: 0.72, town: 0.8, village: 0.85 } as const;

function segDist(px: number, pz: number, a: P2, b: P2): { d: number; t: number } {
  const dx = b[0] - a[0];
  const dz = b[1] - a[1];
  const l2 = dx * dx + dz * dz || 1e-9;
  const t = Math.max(0, Math.min(1, ((px - a[0]) * dx + (pz - a[1]) * dz) / l2));
  return { d: Math.hypot(px - (a[0] + dx * t), pz - (a[1] + dz * t)), t };
}

function inRings(x: number, z: number, rings: P2[][]): boolean {
  let inside = false;
  for (const ring of rings) {
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, zi] = ring[i];
      const [xj, zj] = ring[j];
      if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi || 1e-12) + xi) inside = !inside;
    }
  }
  return inside;
}

function ringEdgeDist(x: number, z: number, rings: P2[][]): number {
  let best = Infinity;
  for (const ring of rings) {
    for (let i = 0; i < ring.length; i++) best = Math.min(best, segDist(x, z, ring[i], ring[(i + 1) % ring.length]).d);
  }
  return best;
}

/** Segment-segment intersection parameter on the first, or null. */
function cross(a: P2, b: P2, c: P2, d: P2): number | null {
  const r = [b[0] - a[0], b[1] - a[1]];
  const s = [d[0] - c[0], d[1] - c[1]];
  const den = r[0] * s[1] - r[1] * s[0];
  if (Math.abs(den) < 1e-9) return null;
  const t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den;
  const u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den;
  return t >= 0 && t <= 1 && u >= 0 && u <= 1 ? t : null;
}

/** Drop points that crowd their neighbour, and a closing duplicate. */
function cleanRing(ring: P2[]): P2[] {
  const out: P2[] = [];
  for (const p of ring) {
    if (!Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
    const q = out[out.length - 1];
    if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > 0.55) out.push([p[0], p[1]]);
  }
  while (out.length > 2 && Math.hypot(out[0][0] - out[out.length - 1][0], out[0][1] - out[out.length - 1][1]) < 0.55) out.pop();
  return out;
}

/** A ring of the world map icon's size for a place seen only from afar. */
function synthRing(id: string, x: number, z: number, R: number): P2[] {
  const n = 11;
  const out: P2[] = [];
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    const r = R * (0.82 + hashStr(id, i) * 0.3);
    out.push([x + Math.cos(a) * r, z + Math.sin(a) * r]);
  }
  return out;
}

/** World-coordinate kit: pieces authored where they stand (lanes, walls,
 *  plates). Merged into the batch untransformed. */
function worldKit(): Kit {
  return new Kit();
}

/** One house into the batch, authored in its own frame. */
function addHouse(batch: Batch, x: number, y: number, z: number, yaw: number, w: number, d: number, h: number, rise: number, wall: Color3, roof: Color3, frame?: Color3, chimney = false): void {
  const k = new Kit();
  k.home(0, 0, w, d, h, rise, wall, roof, 0, frame, 0.1);
  k.box(0, 0, -d / 2 - 0.012, Math.min(0.26, w * 0.2), Math.min(0.5, h * 0.55), 0.03, PC.ink);
  if (chimney) k.box(w * 0.32, h + rise * 0.35, d * 0.18, 0.16, rise * 0.85, 0.16, PC.stoneDark);
  batch.add(geoOf(k), x, y, z, yaw);
}

const pick = <T>(list: readonly T[], r: number): T => list[Math.min(list.length - 1, Math.floor(r * list.length))];

/** The runs of a polyline inside a circle (the points that are, and where it
 *  crosses in and out): a road passing through a town, as its lane. */
function clipRuns(path: P2[], cx: number, cz: number, R: number): P2[][] {
  const runs: P2[][] = [];
  let run: P2[] = [];
  const inside = (p: P2) => Math.hypot(p[0] - cx, p[1] - cz) <= R;
  for (let i = 0; i < path.length; i++) {
    const p = path[i];
    if (i > 0) {
      const q = path[i - 1];
      const pi = inside(p);
      const qi = inside(q);
      if (pi !== qi) {
        const dx = p[0] - q[0];
        const dz = p[1] - q[1];
        const a = dx * dx + dz * dz || 1e-9;
        const b = 2 * (dx * (q[0] - cx) + dz * (q[1] - cz));
        const c = (q[0] - cx) ** 2 + (q[1] - cz) ** 2 - R * R;
        const sq = Math.sqrt(Math.max(0, b * b - 4 * a * c));
        const t = Math.max(0, Math.min(1, qi ? (-b + sq) / (2 * a) : (-b - sq) / (2 * a)));
        const x: P2 = [q[0] + dx * t, q[1] + dz * t];
        if (qi) {
          run.push(x);
          if (run.length >= 2) runs.push(run);
          run = [];
        } else {
          run = [x];
        }
      }
    }
    if (inside(p)) run.push(p);
  }
  if (run.length >= 2) runs.push(run);
  return runs;
}

/** The nearest a house's middle may stand to a world road: the drawn road is
 *  up to 0.9 a side (the King's causeway) and a mounted pair rides on it. */
const ROAD_KEEP = 0.9;
/** A road-lined frontage stands this much further from the road's line. */
const ROAD_FRONT = 0.8;

export function composeTown(batch: Batch, glow: Batch, t: TownInput, env: TownEnv): TownOut {
  const isCity = t.kind ? t.kind === 'City' : t.name.includes('City');
  const rank: Rank = t.type === 'Village' ? 'village' : isCity ? 'city' : 'town';
  const P = RANK[rank];
  const H = env.heightAt;
  const land = (x: number, z: number, m = 0.25) => (env.shore ? env.shore(x, z) > m : true) && H(x, z) > 0.04;

  // --- the rings ---------------------------------------------------------------
  let rings = (t.rings ?? []).map(cleanRing).filter((r) => r.length >= 3);
  const synthetic = rings.length === 0;
  if (synthetic) rings = [synthRing(t.id, t.x, t.z, P.R)];
  let reach = 0;
  for (const r of rings) for (const p of r) reach = Math.max(reach, Math.hypot(p[0] - t.x, p[1] - t.z));
  const inside = (x: number, z: number) => inRings(x, z, rings);
  const margin = (x: number, z: number) => (inside(x, z) ? ringEdgeDist(x, z, rings) : -ringEdgeDist(x, z, rings));

  // --- the lanes ---------------------------------------------------------------
  let lanes: P2[][] = (t.lanes ?? []).filter((l) => l.length >= 2).map((l) => l.map((p) => [p[0], p[1]] as P2));
  /** Are the lanes the world roads themselves (no streets of its own)? Then the
   *  frontage stands back from them, for the road is a road to ride. */
  const roadLanes = lanes.length === 0;
  if (lanes.length === 0) {
    // from the roads that reach it, clipped to its reach — and those that pass through
    for (const road of env.roads) {
      const ends = Math.min(
        Math.hypot(road[0][0] - t.x, road[0][1] - t.z),
        Math.hypot(road[road.length - 1][0] - t.x, road[road.length - 1][1] - t.z),
      );
      if (ends > 1.0) {
        for (const run of clipRuns(road, t.x, t.z, reach * 0.95)) lanes.push(run);
        continue;
      }
      const pts = road[0] && Math.hypot(road[0][0] - t.x, road[0][1] - t.z) < Math.hypot(road[road.length - 1][0] - t.x, road[road.length - 1][1] - t.z) ? road : [...road].reverse();
      const lane: P2[] = [[t.x, t.z]];
      for (const p of pts) {
        const d = Math.hypot(p[0] - t.x, p[1] - t.z);
        if (d > reach * 0.95) {
          const q = lane[lane.length - 1];
          const k = (reach * 0.95 - Math.hypot(q[0] - t.x, q[1] - t.z)) / Math.max(1e-6, d - Math.hypot(q[0] - t.x, q[1] - t.z));
          lane.push([q[0] + (p[0] - q[0]) * Math.max(0, Math.min(1, k)), q[1] + (p[1] - q[1]) * Math.max(0, Math.min(1, k))]);
          break;
        }
        if (d > 0.6) lane.push([p[0], p[1]]);
      }
      if (lane.length >= 2) lanes.push(lane);
    }
    if (lanes.length === 0) {
      const a = hashStr(t.id, 7) * Math.PI;
      lanes = [[[t.x - Math.cos(a) * reach * 0.8, t.z - Math.sin(a) * reach * 0.8], [t.x + Math.cos(a) * reach * 0.8, t.z + Math.sin(a) * reach * 0.8]]];
    }
  }
  const laneSegs: [P2, P2][] = [];
  for (const l of lanes) for (let i = 1; i < l.length; i++) laneSegs.push([l[i - 1], l[i]]);
  const laneDist = (x: number, z: number) => {
    let best = Infinity;
    let dir: P2 = [1, 0];
    for (const [a, b] of laneSegs) {
      const { d } = segDist(x, z, a, b);
      if (d < best) {
        best = d;
        const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
        dir = [(b[0] - a[0]) / l, (b[1] - a[1]) / l];
      }
    }
    return { d: best, dir };
  };
  const yawAlong = (dir: P2) => Math.atan2(-dir[1], dir[0]);
  /** The distance to the nearest world road (a house keeps off every one). */
  const roadNear = (x: number, z: number): number => {
    let best = Infinity;
    for (const road of env.roads) for (let k = 1; k < road.length; k++) best = Math.min(best, segDist(x, z, road[k - 1], road[k]).d);
    return best;
  };

  const wk = worldKit();
  const obstacles: { x: number; z: number; r: number }[] = [];
  const free = (x: number, z: number, r: number) => obstacles.every((o) => Math.hypot(o.x - x, o.z - z) > o.r + r);

  // --- the market square and the church --------------------------------------------
  let cx = t.x;
  let cz = t.z;
  if (!inside(cx, cz) || !land(cx, cz)) {
    // the town's own middle: its ring's mean, nudged onto land
    let sx = 0;
    let sz = 0;
    let n = 0;
    for (const r of rings) for (const p of r) {
      sx += p[0];
      sz += p[1];
      n++;
    }
    cx = sx / n;
    cz = sz / n;
  }
  const mainDir = laneDist(cx, cz).dir;
  const sqYaw = yawAlong(mainDir);
  let height = 2;
  if (rank !== 'village') {
    const [sw, sd] = P.square;
    const y = H(cx, cz);
    const sq = new Kit();
    sq.rect(0, 0, sw, sd, 0.05, PC.setts);
    sq.rect(0, 0, sw * 0.86, sd * 0.86, 0.055, mix(PC.setts, PC.gravel, 0.5));
    // the market cross and a few stalls
    // (Ride & Talk: a road ends at the square's middle — the cross stands at its edge)
    const cxz = env.ride ? sd * 0.5 + 0.55 : 0;
    sq.lathe(0, cxz, [[0.18, 0.05], [0.18, 0.2], [0.07, 0.2], [0.06, 0.95]], 6, PC.stoneLight);
    sq.box(0, 0.85, cxz, 0.32, 0.06, 0.06, PC.stoneLight);
    const stalls: [number, number, Color3][] = [[-sw * 0.3, sd * 0.25, PC.red], [sw * 0.3, -sd * 0.22, PC.canvas], [sw * 0.28, sd * 0.3, PC.ochre]];
    for (const [x, z, c] of stalls) {
      for (const sx of [-0.18, 0.18]) sq.box(x + sx, 0.05, z - 0.12, 0.03, 0.35, 0.03, PC.woodDark);
      sq.tent(x, z, 0.5, 0.36, 0.14, c, 0, c, 0.4);
    }
    batch.add(geoOf(sq), cx, y, cz, sqYaw);
    obstacles.push({ x: cx, z: cz, r: Math.hypot(sw, sd) / 2 });
  }
  {
    // the church on the square's best side: inside, on land, clear of the lanes
    const dist = rank === 'city' ? 2.4 : rank === 'town' ? 1.95 : 1.15;
    let best: { x: number; z: number; score: number; a: number } | null = null;
    // (the roads end at the square's middle: a church is set clear of every
    // one of them, further out if it must be — a rider rides the road)
    for (const k of [1, 1.45, 1.9]) {
      for (let i = 0; i < 16; i++) {
        const a = (i / 16) * Math.PI * 2 + hashStr(t.id, 3) * 0.3;
        const x = cx + Math.cos(a) * dist * k;
        const z = cz + Math.sin(a) * dist * k;
        if (!land(x, z, 0.6)) continue;
        const m = margin(x, z);
        const ld = Math.min(laneDist(x, z).d, roadNear(x, z) - 0.6);
        const score = Math.min(ld, 2.5) * 2 + Math.min(m, 2) + (synthetic ? 0 : m < 0.3 ? -3 : 0) - (k - 1) * 0.8;
        if (!best || score > best.score) best = { x, z, score, a };
      }
    }
    if (best) {
      const y = H(best.x, best.z);
      const k = new Kit();
      if (rank === 'city') {
        // the minster: nave, transepts, the crossing tower and its spire
        k.home(0, 0, 3.7, 1.45, 1.85, 0.95, PC.stoneWhite, PC.slate, 0, undefined, 0.1);
        k.home(0.35, 0, 1.05, 2.9, 1.75, 0.9, PC.stoneWhite, PC.slate, 0, undefined, 0.1);
        k.box(-1.95, FOUND, 0, 1.0, 2.6 - FOUND, 1.3, PC.stoneWhite); // the west front
        k.box(0.35, FOUND, 0, 1.2, 3.2 - FOUND, 1.2, PC.stoneWhite);
        k.pyramid(0.35, 3.2, 0, 1.25, 1.25, 3.4, PC.slate);
        k.box(0.35, 6.55, 0, 0.1, 0.4, 0.1, PC.gold);
        k.lathe(2.05, 0, [[0.72, FOUND], [0.72, 1.6], [0, 2.35]], 8, (i) => (i === 0 ? PC.stoneWhite : PC.slate), 1, 1, 0, false);
        k.box(-2.47, 0, 0, 0.04, 1.0, 0.5, PC.ink);
        height = 7 * CHURCH_S.city;
      } else if (rank === 'town') {
        k.home(0.25, 0, 2.6, 1.15, 1.35, 0.75, PC.stoneLight, PC.tile, 0, undefined, 0.1);
        k.box(-1.35, FOUND, 0, 1.0, 2.7 - FOUND, 1.0, PC.stoneLight);
        k.pyramid(-1.35, 2.7, 0, 1.15, 1.15, 1.15, PC.tile);
        k.box(-1.86, 0, 0, 0.04, 0.75, 0.38, PC.ink);
        k.box(-1.86, 1.85, 0, 0.04, 0.3, 0.14, PC.ink);
        height = 4.2 * CHURCH_S.town;
      } else {
        // the chapel and its bellcote
        k.home(0.1, 0, 1.55, 0.85, 0.9, 0.6, PC.stoneLight, PC.thatch, 0, undefined, 0.1);
        k.box(-0.62, 1.2, 0, 0.26, 0.42, 0.26, PC.stoneLight);
        k.pyramid(-0.62, 1.62, 0, 0.32, 0.32, 0.3, PC.slate);
        k.box(-0.69, 0, 0, 0.04, 0.5, 0.26, PC.ink);
        height = 2.2 * CHURCH_S.village;
      }
      // the tower (local -X) faces the square
      const toSq: P2 = [cx - best.x, cz - best.z];
      const l = Math.hypot(toSq[0], toSq[1]) || 1;
      const yaw = Math.atan2(toSq[1] / l, -toSq[0] / l);
      batch.add(geoOf(k), best.x, y, best.z, yaw, CHURCH_S[rank]);
      obstacles.push({ x: best.x, z: best.z, r: (rank === 'city' ? 2.35 : rank === 'town' ? 1.7 : 1.0) * CHURCH_S[rank] });
    }
  }

  // --- the lanes, as low worn strips on the ground --------------------------------------
  // (a town's streets inside its walls; a village's lanes are the land's
  // own tracks, and its cottages simply line them)
  const laneCol = mix(PC.setts, PC.earth, 0.5);
  for (const [a, b] of rank === 'village' ? [] : laneSegs) {
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const n = Math.max(1, Math.ceil(len / 0.45));
    const ux = (b[0] - a[0]) / (len || 1);
    const uz = (b[1] - a[1]) / (len || 1);
    const hw = P.lane / 2;
    for (let i = 0; i < n; i++) {
      const t0 = i / n;
      const t1 = (i + 1) / n;
      const x0 = a[0] + (b[0] - a[0]) * t0;
      const z0 = a[1] + (b[1] - a[1]) * t0;
      const x1 = a[0] + (b[0] - a[0]) * t1;
      const z1 = a[1] + (b[1] - a[1]) * t1;
      if (!land(x0, z0, 0.1) || !land(x1, z1, 0.1)) continue;
      if (!synthetic && !inside((x0 + x1) / 2, (z0 + z1) / 2)) continue;
      const y0 = H(x0, z0) + 0.03;
      const y1 = H(x1, z1) + 0.03;
      wk.quad([x0 - uz * hw, y0, z0 + ux * hw], [x0 + uz * hw, y0, z0 - ux * hw], [x1 + uz * hw, y1, z1 - ux * hw], [x1 - uz * hw, y1, z1 + ux * hw], laneCol, [0, 1, 0]);
    }
  }

  // --- the walls -----------------------------------------------------------------------
  const gates: P2[] = [];
  if (rank !== 'village') {
    // the gates: where its roads (and its lanes run on) cross the ring
    const roadsIn: P2[][] = [...env.roads];
    for (const l of lanes) {
      const a = l[l.length - 2];
      const b = l[l.length - 1];
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      roadsIn.push([b, [b[0] + ((b[0] - a[0]) / len) * reach, b[1] + ((b[1] - a[1]) / len) * reach]]);
    }
    for (const ring of rings) {
      for (let i = 0; i < ring.length; i++) {
        const a = ring[i];
        const b = ring[(i + 1) % ring.length];
        for (const road of roadsIn) {
          for (let k = 1; k < road.length; k++) {
            const tt = cross(a, b, road[k - 1], road[k]);
            if (tt === null) continue;
            const g: P2 = [a[0] + (b[0] - a[0]) * tt, a[1] + (b[1] - a[1]) * tt];
            if (gates.every((q) => Math.hypot(q[0] - g[0], q[1] - g[1]) > 2.2)) gates.push(g);
          }
        }
      }
    }
    const city = rank === 'city';
    const wallH = city ? 1.0 : 0.55;
    const wallT = city ? 0.3 : 0.1;
    const wallCol = city ? PC.stoneLight : mix(PC.wood, PC.timber, 0.45);
    const topCol = city ? PC.stoneWhite : PC.timber;
    const wide = !!env.ride;
    const gateGap = wide ? (city ? 1.5 : 1.3) : city ? 0.8 : 0.6;
    for (const ring of rings) {
      // the runs, cut at the gates, each piece on its own ground
      let lastTower: P2 | null = null;
      const tower = (p: P2) => {
        if (!city) return;
        if (!land(p[0], p[1], 0.3)) return;
        if (lastTower && Math.hypot(p[0] - lastTower[0], p[1] - lastTower[1]) < 1.8) return;
        if (gates.some((g) => Math.hypot(g[0] - p[0], g[1] - p[1]) < 1.4)) return;
        lastTower = p;
        const y = H(p[0], p[1]);
        wk.frustum(p[0], y + FOUND, p[1], 0.38, 0.35, 1.5 - FOUND, 9, PC.stoneLight, PC.stoneWhite);
        wk.lathe(p[0], p[1], [[0.45, y + 1.5], [0, y + 2.15]], 9, PC.tile);
      };
      for (let i = 0; i < ring.length; i++) {
        const a = ring[i];
        const b = ring[(i + 1) % ring.length];
        tower(a);
        const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
        const ux = (b[0] - a[0]) / (len || 1);
        const uz = (b[1] - a[1]) / (len || 1);
        // cut points: the gates on this run
        const cuts: number[] = [];
        for (const g of gates) {
          const { d, t: tt } = segDist(g[0], g[1], a, b);
          if (d < 0.05) cuts.push(tt * len);
        }
        cuts.sort((p, q) => p - q);
        const pieces: [number, number][] = [];
        let s0 = 0;
        for (const c of cuts) {
          if (c - gateGap > s0) pieces.push([s0, c - gateGap]);
          s0 = c + gateGap;
        }
        if (len > s0) pieces.push([s0, len]);
        for (const [p0, p1] of pieces) {
          const step = 1.1;
          const n = Math.max(1, Math.ceil((p1 - p0) / step));
          for (let k = 0; k < n; k++) {
            const q0 = p0 + ((p1 - p0) * k) / n;
            const q1 = p0 + ((p1 - p0) * (k + 1)) / n;
            const A: P2 = [a[0] + ux * q0, a[1] + uz * q0];
            const B: P2 = [a[0] + ux * q1, a[1] + uz * q1];
            const mx = (A[0] + B[0]) / 2;
            const mz = (A[1] + B[1]) / 2;
            if (!land(mx, mz, 0.15)) continue;
            const y = Math.min(H(A[0], A[1]), H(B[0], B[1]), H(mx, mz));
            wk.slab(A, B, wallT, y + FOUND, wallH - FOUND + (H(mx, mz) - y), wallCol, topCol);
            if (!city) {
              // the stakes' points along the palisade's top
              const m = Math.max(1, Math.round((q1 - q0) / 0.22));
              for (let j = 0; j < m; j++) {
                const s = (j + 0.5) / m;
                const px = A[0] + (B[0] - A[0]) * s;
                const pz = A[1] + (B[1] - A[1]) * s;
                const top = H(mx, mz) + wallH;
                wk.tri([px - ux * 0.09, top, pz - uz * 0.09], [px + ux * 0.09, top, pz + uz * 0.09], [px, top + 0.18, pz], PC.timber, [-uz, 0, ux]);
                wk.tri([px - ux * 0.09, top, pz - uz * 0.09], [px + ux * 0.09, top, pz + uz * 0.09], [px, top + 0.18, pz], PC.timber, [uz, 0, -ux]);
              }
            } else if (k % 2 === 0) {
              // merlons on the city wall
              const y2 = H(mx, mz) + wallH;
              for (const s of [0.25, 0.75]) wk.box(A[0] + (B[0] - A[0]) * s, y2, A[1] + (B[1] - A[1]) * s, 0.2, 0.18, wallT * 0.9, PC.stoneWhite, Math.atan2(-uz, ux));
            }
          }
        }
      }
    }
    // the gatehouses, square across the run they cut
    for (const g of gates) {
      if (!land(g[0], g[1], 0.2)) continue;
      let dir: P2 = [1, 0];
      let bestD = Infinity;
      for (const ring of rings) {
        for (let i = 0; i < ring.length; i++) {
          const a = ring[i];
          const b = ring[(i + 1) % ring.length];
          const { d } = segDist(g[0], g[1], a, b);
          if (d < bestD) {
            bestD = d;
            const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
            dir = [(b[0] - a[0]) / l, (b[1] - a[1]) / l];
          }
        }
      }
      const yaw = Math.atan2(-dir[1], dir[0]);
      const k = new Kit();
      if (wide && city) {
        // Ride & Talk: a mounted pair rides through — towers well apart, the
        // arch over a rider's head
        for (const sx of [-1.45, 1.45]) {
          k.frustum(sx, FOUND, 0, 0.5, 0.46, 3.3 - FOUND, 9, PC.stoneLight, PC.stoneWhite);
          k.lathe(sx, 0, [[0.6, 3.3], [0, 4.2]], 9, PC.tile);
        }
        k.box(0, 2.7, 0, 2.9, 0.5, 0.7, PC.stoneLight, 0, PC.stoneWhite);
        for (let i = 0; i < 6; i++) k.box(-1.15 + i * 0.46, 3.2, -0.25, 0.26, 0.22, 0.2, PC.stoneWhite);
      } else if (wide) {
        for (const sx of [-1.15, 1.15]) {
          k.box(sx, FOUND, 0, 0.36, 2.55 - FOUND, 0.46, PC.wood);
          k.tent(sx, 0, 0.7, 0.62, 0.34, PC.thatchOld, 0, PC.wood, 2.55);
        }
        k.box(0, 2.5, 0, 2.7, 0.14, 0.5, PC.timber);
      } else if (city) {
        for (const sx of [-0.62, 0.62]) {
          k.frustum(sx, FOUND, 0, 0.36, 0.34, 1.7 - FOUND, 9, PC.stoneLight, PC.stoneWhite);
          k.lathe(sx, 0, [[0.43, 1.7], [0, 2.32]], 9, PC.tile);
        }
        k.box(0, FOUND, 0, 0.85, 1.4 - FOUND, 0.7, PC.stoneLight, 0, PC.stoneWhite);
        k.box(0, 0, -0.39, 0.42, 0.72, 0.04, PC.ink);
        k.box(0, 0, 0.39, 0.42, 0.72, 0.04, PC.ink);
      } else {
        for (const sx of [-0.45, 0.45]) k.box(sx, FOUND, 0, 0.32, 1.25 - FOUND, 0.42, PC.wood);
        k.box(0, 1.0, 0, 1.25, 0.12, 0.5, PC.timber);
        k.tent(0, 0, 1.3, 0.62, 0.32, PC.thatchOld, 0, PC.wood, 1.12);
      }
      batch.add(geoOf(k), g[0], H(g[0], g[1]), g[1], yaw);
      obstacles.push({ x: g[0], z: g[1], r: 0.9 });
    }
  }

  // --- the houses -----------------------------------------------------------------------
  let houses = 0;
  const placed: { x: number; z: number; r: number }[] = [];
  const village = rank === 'village';
  const walls = village ? [PC.plasterWarm, PC.ochre, PC.timber, PC.plasterWarm] : [PC.plaster, PC.plasterWarm, PC.limewash, PC.ochre, PC.plaster, PC.rose];
  const roofs = village
    ? [PC.thatch, PC.thatch, PC.thatchOld, PC.thatch, PC.tileOld]
    : rank === 'city'
      ? [PC.tile, PC.tile, PC.tileDark, PC.slate, PC.tileOld, PC.thatch, PC.slateDark]
      : [PC.tile, PC.thatch, PC.tileDark, PC.thatchOld, PC.slate, PC.tile];
  const tryHouse = (x: number, z: number, yaw: number, cls: number, seed: number, strict: boolean): boolean => {
    if (houses >= P.cap + (t.buildings?.length ?? 0)) return false;
    const r1 = hashXY(x, z, seed);
    const r2 = hashXY(x, z, seed + 1);
    const r3 = hashXY(x, z, seed + 2);
    const s = village ? 0.8 + cls * 0.06 : 0.9 + cls * 0.07;
    const w = (village ? 0.82 : 0.95) * s * (0.9 + r1 * 0.3);
    const d = (village ? 0.6 : 0.68) * s * (0.92 + r2 * 0.16);
    const rr = Math.max(w, d) * 0.5;
    if (!land(x, z, 0.35)) return false;
    if (!free(x, z, rr * 0.9)) return false;
    if (placed.some((p) => Math.hypot(p.x - x, p.z - z) < (p.r + rr) * 0.92)) return false;
    if (laneDist(x, z).d < P.lane / 2 + d * 0.42) return false;
    if (roadNear(x, z) < ROAD_KEEP + rr) return false;
    if (strict) {
      const m = margin(x, z);
      if (m < (village ? -0.4 : 0.55)) return false;
    }
    // no house on a slope a token house cannot stand on
    const y0 = H(x, z);
    const slope = Math.max(Math.abs(H(x + 0.6, z) - y0), Math.abs(H(x, z + 0.6) - y0));
    if (slope > 0.45) return false;
    const twoStorey = !village && r3 > (rank === 'city' ? 0.55 : 0.8);
    const h = (village ? 0.52 : 0.68) * s * (twoStorey ? 1.45 : 1) * (0.92 + r3 * 0.16);
    const rise = (village ? 0.56 : 0.46) * s * (0.9 + r2 * 0.25);
    const wall = pick(walls, r1);
    const roof = pick(roofs, r2);
    const framed = !village && r3 < 0.55 ? PC.woodDark : village && r3 < 0.3 ? PC.wood : undefined;
    addHouse(batch, x, y0, z, yaw, w, d, h, rise, wall, roof, framed, r1 > 0.6);
    placed.push({ x, z, r: rr });
    houses++;
    height = Math.max(height, h + rise);
    return true;
  };
  // the scatter world-gen kept, first
  for (const [bx, bz, cls, rot] of t.buildings ?? []) tryHouse(bx, bz, -rot, cls, 11, false);
  // then the lanes' frontages, both sides, one row (a city two)
  const rows = rank === 'city' ? [0.6, 1.45] : rank === 'town' ? [0.58, 1.4] : [0.55];
  for (const [a, b] of laneSegs) {
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (len < 0.5) continue;
    const ux = (b[0] - a[0]) / len;
    const uz = (b[1] - a[1]) / len;
    const yaw = Math.atan2(-uz, ux);
    for (const off of rows) {
      for (let s = 0.7; s < len; s += P.laneStep) {
        for (const side of [-1, 1]) {
          const j = (hashXY(a[0] + s, a[1], 5) - 0.5) * 0.35;
          const back = P.lane / 2 + off * (village ? 0.8 : 1) + (roadLanes ? ROAD_FRONT : 0);
          const x = a[0] + ux * (s + j) - uz * side * back;
          const z = a[1] + uz * (s + j) + ux * side * back;
          if (village && Math.hypot(x - t.x, z - t.z) > reach * 1.05) continue;
          tryHouse(x, z, yaw + (side > 0 ? Math.PI : 0), hashXY(x, z, 9) > 0.5 ? 2 : 1, 21, !village);
        }
      }
    }
  }
  // and the ground between, for a town or a city (a loose grid, aligned to
  // the nearest lane)
  if (!village) {
    const step = rank === 'city' ? 1.12 : 1.3;
    for (let gx = -reach; gx <= reach; gx += step) {
      for (let gz = -reach; gz <= reach; gz += step) {
        const x = t.x + gx + (hashXY(gx, gz, 31) - 0.5) * 0.6;
        const z = t.z + gz + (hashXY(gx, gz, 32) - 0.5) * 0.6;
        if (!inside(x, z)) continue;
        const { dir } = laneDist(x, z);
        tryHouse(x, z, yawAlong(dir) + (hashXY(x, z, 33) > 0.5 ? Math.PI / 2 : 0), 1, 41, true);
      }
    }
  }

  // --- the harbour -----------------------------------------------------------------------
  if (t.coastal && env.shore) {
    const sh = env.shore;
    let best: P2 | null = null;
    let bestD = Infinity;
    for (let r = 1; r <= 16; r += 0.5) {
      for (let i = 0; i < 48; i++) {
        const a = (i / 48) * Math.PI * 2;
        const x = cx + Math.cos(a) * r;
        const z = cz + Math.sin(a) * r;
        const v = sh(x, z);
        if (v > -0.5 || v < -1.6) continue;
        if (r < bestD) {
          bestD = r;
          best = [x, z];
        }
      }
      if (best) break;
    }
    if (best) {
      const [sx, sz] = best;
      const gx = sh(sx + 0.5, sz) - sh(sx - 0.5, sz);
      const gz = sh(sx, sz + 0.5) - sh(sx, sz - 0.5);
      const gl = Math.hypot(gx, gz) || 1;
      const ox = -gx / gl;
      const oz = -gz / gl;
      // the root: back up onto the beach
      let rx = sx;
      let rz = sz;
      for (let k = 0; k < 24 && sh(rx, rz) < 0.35; k++) {
        rx -= ox * 0.2;
        rz -= oz * 0.2;
      }
      // the jetty's own frame: local +Z out to sea
      const yaw = Math.atan2(ox, oz);
      const big = rank !== 'village';
      const L = rank === 'city' ? 4.2 : rank === 'town' ? 3.4 : 2.0;
      const k = new Kit();
      k.box(0, -0.9, -0.1, big ? 1.5 : 0.9, 1.12, big ? 0.8 : 0.55, PC.stone, 0, PC.stoneDark);
      k.box(0, 0.16, L / 2 + 0.3, big ? 0.62 : 0.45, 0.07, L, PC.timber);
      for (let z = 0.6; z < L + 0.4; z += 0.8) for (const x of [-0.24, 0.24]) k.box(x, -0.9, z, 0.08, 1.08, 0.08, PC.woodDark);
      if (big) {
        k.box(-0.75, 0.22, -0.05, 0.14, 0.18, 0.14, PC.woodDark);
        k.lathe(0.6, -0.3, [[0.13, 0.22], [0.16, 0.38], [0.13, 0.52]], 6, PC.wood);
        k.lathe(0.85, -0.25, [[0.13, 0.22], [0.16, 0.38], [0.13, 0.52]], 6, PC.wood);
      }
      const y = Math.max(0, H(rx, rz)) * 0.5;
      batch.add(geoOf(k), rx, y, rz, yaw);
      if (big) {
        // the cog alongside the jetty's end, pushed out until it floats clear
        let along = L * 0.65;
        const side = 0.85;
        let bx = rx + ox * along + oz * side;
        let bz = rz + oz * along - ox * side;
        for (let i = 0; i < 10 && sh(bx, bz) > -1.0; i++) {
          along += 0.4;
          bx = rx + ox * along + oz * side;
          bz = rz + oz * along - ox * side;
        }
        const cog = new Kit();
        cogModel(cog);
        batch.add(geoOf(cog), bx, 0, bz, yaw + 0.05, 0.95);
        if (rank === 'city') {
          const bx2 = rx + ox * (along + 0.5) - oz * side * 1.4;
          const bz2 = rz + oz * (along + 0.5) + ox * side * 1.4;
          if (sh(bx2, bz2) < -1.0) batch.add(geoOf(cog), bx2, 0, bz2, yaw + Math.PI - 0.1, 0.85);
        }
        // a warehouse on the quay
        const wx = rx - ox * 1.1 + oz * 1.2;
        const wz = rz - oz * 1.1 - ox * 1.2;
        if (land(wx, wz, 0.3)) addHouse(batch, wx, H(wx, wz), wz, yaw + Math.PI / 2, 1.6, 0.95, 0.95, 0.55, PC.stoneLight, PC.tileDark);
      } else {
        const b = new Kit();
        b.box(0, -0.05, 0, 0.32, 0.15, 0.85, PC.hull);
        batch.add(geoOf(b), rx + ox * L * 0.7 + oz * 0.45, 0, rz + oz * L * 0.7 - ox * 0.45, yaw);
      }
    }
  }

  // --- a village's mill ------------------------------------------------------------------
  const mills: MillPart[] = [];
  if (village) {
    let placedMill = false;
    if (t.river && env.rivers.length) {
      let best: { x: number; z: number; d: number; nx: number; nz: number; hw: number } | null = null;
      for (const rv of env.rivers) {
        for (let i = 1; i < rv.path.length; i++) {
          const a = rv.path[i - 1];
          const b = rv.path[i];
          const { d, t: tt } = segDist(t.x, t.z, a, b);
          if (d > 10 || (best && d >= best.d)) continue;
          const px = a[0] + (b[0] - a[0]) * tt;
          const pz = a[1] + (b[1] - a[1]) * tt;
          best = { x: px, z: pz, d, nx: t.x - px, nz: t.z - pz, hw: Math.max(rv.hw[i - 1] ?? 0.5, rv.hw[i] ?? 0.5) };
        }
      }
      if (best) {
        const l = Math.hypot(best.nx, best.nz) || 1;
        const off = best.hw + 1.25;
        const x = best.x + (best.nx / l) * off;
        const z = best.z + (best.nz / l) * off;
        if (land(x, z, 0.2)) {
          // the wheel side (+X) toward the water
          const dx = -best.nx / l;
          const dz = -best.nz / l;
          mills.push({ kind: 'watermill', x, z, y: H(x, z), yaw: Math.atan2(-dz, dx), s: 0.85 });
          placedMill = true;
        }
      }
    }
    if (!placedMill) {
      // a windmill on the village's rise — if the ground round it is open
      let lo = Infinity;
      let hi = -Infinity;
      for (let i = 0; i < 8; i++) {
        const a = (i / 8) * Math.PI * 2;
        const h = H(t.x + Math.cos(a) * 4, t.z + Math.sin(a) * 4);
        lo = Math.min(lo, h);
        hi = Math.max(hi, h);
      }
      if (hi - lo < 1.2 && hashStr(t.id, 17) < 0.75) {
        let best: { x: number; z: number; h: number } | null = null;
        for (let i = 0; i < 12; i++) {
          const a = (i / 12) * Math.PI * 2;
          const r = reach + 1.6;
          const x = t.x + Math.cos(a) * r;
          const z = t.z + Math.sin(a) * r;
          if (!land(x, z, 0.8) || laneDist(x, z).d < 1.0 || !free(x, z, 1.0)) continue;
          if (env.roads.some((road) => road.some((p, k) => k > 0 && segDist(x, z, road[k - 1], p).d < 1.1))) continue;
          const h = H(x, z);
          if (!best || h > best.h) best = { x, z, h };
        }
        if (best) mills.push({ kind: 'windmill', x: best.x, z: best.z, y: best.h, yaw: (hashStr(t.id, 19) - 0.5) * 0.8, s: 0.85 });
      }
    }
    for (const m of mills) batch.add(modelDef(m.kind).body, m.x, m.y, m.z, m.yaw, m.s);
  }

  batch.add(geoOf(wk), 0, 0, 0);
  void glow;
  const padR = Math.max(reach, 2.5) + 1.2;
  return {
    radius: Math.max(reach, village ? 2.6 : 4),
    height,
    contains: (x, z) => inside(x, z) || Math.hypot(x - t.x, z - t.z) < (village ? 2.2 : 3.2),
    mills,
    houses,
    pad: { x: t.x, z: t.z, r: padR },
  };
}
