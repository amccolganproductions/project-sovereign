import { Color3, Matrix, Mesh, Quaternion, Vector3 } from '@babylonjs/core';
import type { Material, Scene } from '@babylonjs/core';
import type { WorldLocation } from '../../net/BackendAPI';
import { PALETTE } from '../../render/palette';
import type { Heightfield } from '../Heightfield';
import { IconBuilder, markerFootprint } from '../mapMarkers';
import type { RiverCrossing } from '../mapMarkers';
import type { RoadClass, RouteField } from './routes';
import { ROAD_HW } from './routes';

/**
 * BRIDGES — wherever a road crosses a river. Nothing in the world graph
 * models a bridge; they are derived here on the client from the road and
 * river polylines (so every world has them): each road segment against each
 * river segment near it, deduplicated (HAS_ROAD comes in both directions,
 * and roads meet at the same fords), each bridge turned along its road and
 * long enough to clear the river where the road crosses it.
 *
 * Two thin-instanced sources: a stone arch bridge on the King's Road, a
 * timber one elsewhere. Map-sized — a bridge reads at the close and castle
 * views and is a pixel or two at the whole-map survey.
 *
 * A crossing inside a town's, a village's or a castle's marker is NOT drawn
 * here: towns stand on their rivers, and a bridge there would fight the
 * marker. It goes to the markers instead (`merged`), and the marker wears a
 * bridge piece as part of its own icon (mapMarkers.ts, the composite icons).
 */

export interface Bridge {
  x: number;
  z: number;
  /** Turn about Y: the model's +Z runs along the road. */
  yaw: number;
  /** Deck length along the road, and width across it. */
  span: number;
  width: number;
  /** Deck height. */
  deck: number;
  stone: boolean;
  /** The river's half-width where the road crosses it, and the road's class
   *  (the county map tells a ford from a bridge by them). */
  hw?: number;
  cls?: RoadClass;
}

/** Two crossings closer than this (map units) are one: a road that follows
 *  a valley may cross its river twice within a few units. */
const DEDUPE = 3;
/** Deck length past the river's edge on each side. */
const BANK = 0.55;
const CELL = 24;

export interface Crossings {
  /** Free-standing bridges, drawn here. */
  bridges: Bridge[];
  /** Crossings inside a marker's footprint, handed to the markers. */
  merged: RiverCrossing[];
}

export function findBridges(routes: RouteField, ground: Heightfield, places: readonly WorldLocation[]): Crossings {
  const hosts = places.map((l) => ({ x: l.x, z: l.y, r: markerFootprint(l) })).filter((h) => h.r > 0);
  const inHost = (x: number, z: number) => hosts.some((h) => Math.hypot(h.x - x, h.z - z) < h.r);
  const merged: RiverCrossing[] = [];
  // River segments, bucketed.
  interface Seg {
    ax: number;
    az: number;
    bx: number;
    bz: number;
    ha: number;
    hb: number;
  }
  const buckets = new Map<number, Seg[]>();
  const key = (i: number, j: number) => i * 4096 + j;
  for (const rv of routes.rivers) {
    for (let k = 1; k < rv.path.length; k++) {
      const s: Seg = {
        ax: rv.path[k - 1][0],
        az: rv.path[k - 1][1],
        bx: rv.path[k][0],
        bz: rv.path[k][1],
        ha: rv.hw[k - 1],
        hb: rv.hw[k],
      };
      const i0 = Math.floor(Math.min(s.ax, s.bx) / CELL);
      const i1 = Math.floor(Math.max(s.ax, s.bx) / CELL);
      const j0 = Math.floor(Math.min(s.az, s.bz) / CELL);
      const j1 = Math.floor(Math.max(s.az, s.bz) / CELL);
      for (let i = i0; i <= i1; i++) {
        for (let j = j0; j <= j1; j++) {
          const b = buckets.get(key(i, j)) ?? [];
          b.push(s);
          buckets.set(key(i, j), b);
        }
      }
    }
  }
  const out: Bridge[] = [];
  const near = (x: number, z: number) =>
    out.some((b) => Math.hypot(b.x - x, b.z - z) < DEDUPE) || merged.some((b) => Math.hypot(b.x - x, b.z - z) < DEDUPE);
  // The King's Road first: where a local road crosses at the same place the
  // stone bridge wins.
  const roads = [...routes.roads].sort((a, b) => (a.cls === 'kings' ? 0 : 1) - (b.cls === 'kings' ? 0 : 1));
  for (const road of roads) {
    const p = road.path;
    for (let k = 1; k < p.length; k++) {
      const ax = p[k - 1][0];
      const az = p[k - 1][1];
      const bx = p[k][0];
      const bz = p[k][1];
      const rx = bx - ax;
      const rz = bz - az;
      const rl = Math.hypot(rx, rz);
      if (rl < 1e-6) continue;
      const seen = new Set<Seg>();
      const i0 = Math.floor(Math.min(ax, bx) / CELL);
      const i1 = Math.floor(Math.max(ax, bx) / CELL);
      const j0 = Math.floor(Math.min(az, bz) / CELL);
      const j1 = Math.floor(Math.max(az, bz) / CELL);
      for (let i = i0; i <= i1; i++) {
        for (let j = j0; j <= j1; j++) {
          for (const s of buckets.get(key(i, j)) ?? []) {
            if (seen.has(s)) continue;
            seen.add(s);
            const sx = s.bx - s.ax;
            const sz = s.bz - s.az;
            const den = rx * sz - rz * sx;
            if (Math.abs(den) < 1e-9) continue;
            const t = ((s.ax - ax) * sz - (s.az - az) * sx) / den;
            const u = ((s.ax - ax) * rz - (s.az - az) * rx) / den;
            if (t < 0 || t > 1 || u < 0 || u > 1) continue;
            const x = ax + rx * t;
            const z = az + rz * t;
            if (near(x, z)) continue;
            const hw = s.ha + (s.hb - s.ha) * u;
            // The river's width measured along the road.
            const sl = Math.hypot(sx, sz) || 1;
            const sin = Math.abs(den) / (rl * sl);
            const span = Math.min(3 * hw + 1.5, (2 * hw) / Math.max(sin, 0.35)) + 2 * BANK;
            const dx = rx / rl;
            const dz = rz / rl;
            if (inHost(x, z)) {
              merged.push({ x, z, yaw: Math.atan2(dx, dz) });
              continue;
            }
            const bankA = ground.sample(x - dx * span * 0.5, z - dz * span * 0.5);
            const bankB = ground.sample(x + dx * span * 0.5, z + dz * span * 0.5);
            out.push({
              x,
              z,
              yaw: Math.atan2(dx, dz),
              span,
              width: 2 * ROAD_HW[road.cls] * (road.cls === 'kings' ? 1.7 : 2.1) + 0.2,
              deck: Math.max(bankA, bankB, ground.sample(x, z)) + 0.14,
              stone: road.cls === 'kings',
              hw,
              cls: road.cls,
            });
          }
        }
      }
    }
  }
  return { bridges: out, merged };
}

const STONE = PALETTE.stone;
const STONE_LIGHT = Color3.FromHexString('#B9AF98');
const INK = PALETTE.ink;
const TIMBER = PALETTE.woodLight;
const WOOD = PALETTE.wood;

/** The stone bridge, unit length along Z and unit width along X, deck top
 *  at y = 0: a solid body pierced by three dark arches, parapets on top. */
function stoneModel(b: IconBuilder): void {
  b.box(0, -1.1, 0, 1, 1.1, 1, STONE, 0, STONE_LIGHT);
  for (const sx of [-0.46, 0.46]) b.box(sx, 0, 0, 0.08, 0.2, 1, STONE_LIGHT);
  for (const side of [-1, 1]) {
    for (const cz of [-0.3, 0, 0.3]) b.box(side * 0.505, -1.1, cz, 0.02, 0.62, 0.16, INK);
  }
}

/** The timber bridge: a plank deck on trestles, a rail each side. */
function timberModel(b: IconBuilder): void {
  b.box(0, -0.12, 0, 1, 0.12, 1, TIMBER);
  for (const sx of [-0.44, 0.44]) {
    b.box(sx, 0, 0, 0.05, 0.16, 1, WOOD);
    for (const cz of [-0.45, -0.15, 0.15, 0.45]) b.box(sx, 0, cz, 0.06, 0.2, 0.06, WOOD);
    for (const cz of [-0.3, 0.3]) b.box(sx * 0.8, -1.2, cz, 0.08, 1.1, 0.08, WOOD);
  }
}

/** The two sources, one instance per bridge. */
export function buildBridges(scene: Scene, bridges: Bridge[], mat: Material): Mesh[] {
  const meshes: Mesh[] = [];
  for (const stone of [true, false]) {
    const list = bridges.filter((b) => b.stone === stone);
    if (list.length === 0) continue;
    const ib = new IconBuilder();
    (stone ? stoneModel : timberModel)(ib);
    const m = ib.toMesh(stone ? 'atlas:bridges:stone' : 'atlas:bridges:timber', scene);
    m.material = mat;
    m.isPickable = false;
    const buf = new Float32Array(list.length * 16);
    const q = new Quaternion();
    const s = new Vector3();
    const t = new Vector3();
    list.forEach((b, i) => {
      Quaternion.RotationAxisToRef(Vector3.Up(), b.yaw, q);
      s.set(b.width, stone ? 0.6 : 0.55, b.span);
      t.set(b.x, b.deck, b.z);
      Matrix.Compose(s, q, t).copyToArray(buf, i * 16);
    });
    m.thinInstanceSetBuffer('matrix', buf, 16, true);
    m.freezeWorldMatrix();
    meshes.push(m);
  }
  return meshes;
}
