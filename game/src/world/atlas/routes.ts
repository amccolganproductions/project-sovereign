import type { OverworldPayload, WorldRoad } from '../../net/BackendAPI';
import { pointInPolygon } from '../geometry';
import type { TerrainRegion } from '../Heightfield';
import type { FieldGrid } from './fields';
import { gridOver, sampleField } from './fields';

/**
 * ROADS AND RIVERS, DRAWN BY THE TERRAIN — the settlement ground's pattern
 * (render/settlementGround.ts) at map scale.
 *
 * The classic map drew both as one-pixel line systems floating over the
 * land. Here they are distances in a field the terrain shader reads, so a
 * road cannot float, bury or z-fight, junctions merge for free, and a road
 * takes a ragged, worn edge from the same noise as the ground.
 *
 * The field is RGBA8 at twice the heightfield's density (texel 0.5 units),
 * one channel per class, each the SIGNED distance beyond that class's edge
 * (negative inside), clamped to [NEAR, FAR] and stored so a ZEROED texel
 * reads FAR — no road, no river (VRAM pressure zeroing a mip level degrades
 * to bare ground, never to a map paved end to end):
 *   R  the King's Road        G  local and border roads
 *   B  the mountain pass      A  rivers (widening downstream)
 * The rivers are not the route data: they are the RENDERED lines the valley
 * pass laid on its valley floors (valleys.ts — meandered, flaring into their
 * estuaries), the same lines the bridges, the landcover and the trees use.
 * The shader knows each road class's half-width (ROAD_HW), so it can keep a
 * road at least a pixel or so wide far out and fade it there, rather than
 * let it shimmer into nothing.
 *
 * Road classes (roadClass):
 *  - the KING'S ROAD is a travel_cost 1 road whose two ends are both
 *    Fortifications in DIFFERENT counties (poi_generator.py: keep to keep
 *    across adjacent counties) — the generator also gives cost 1 to every
 *    intra-county road, which the classic map drew as the King's Road;
 *  - the PASS is any road touching a Mountain or a Highland Pass;
 *  - everything else (intra-county roads, the cost-2 border roads) is LOCAL.
 */

export type RoadClass = 'kings' | 'local' | 'pass';

/** Half-widths, map units. Wider than life by far — a map unit is hundreds
 *  of metres — and at least ~0.6 of a field texel, so the bilinear filter's
 *  kink at a line's centre never eats a line. */
export const ROAD_HW: Record<RoadClass, number> = { kings: 0.5, local: 0.3, pass: 0.36 };
/** Stored distances are clamped to [NEAR, FAR] map units. */
export const ROUTE_NEAR = -2;
export const ROUTE_FAR = 2.5;
/** The route field's texel, map units. */
export const ROUTE_TEXEL = 0.5;

/** What roadClass needs to know about the world, built once. */
export interface RoadContext {
  typeOf: Map<string, string>;
  countyOf: Map<string, string | null>;
}

export function roadContext(world: OverworldPayload): RoadContext {
  const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));
  const countyOf = new Map<string, string | null>();
  for (const [a, b] of world.contains) {
    if (typeOf.get(a) === 'County') countyOf.set(b, a);
  }
  const counties = world.locations.filter((l) => l.type === 'County' && l.polygon);
  for (const l of world.locations) {
    if (l.type !== 'Fortification' || countyOf.has(l.id)) continue;
    const c = counties.find((k) => pointInPolygon(l.x, l.y, k.polygon!));
    countyOf.set(l.id, c?.id ?? null);
  }
  return { typeOf, countyOf };
}

/** Which class a road is (see the header). */
export function roadClass(road: WorldRoad, ctx: RoadContext): RoadClass {
  const ta = ctx.typeOf.get(road.from);
  const tb = ctx.typeOf.get(road.to);
  if (ta === 'Mountain' || tb === 'Mountain' || ta === 'Highland Pass' || tb === 'Highland Pass') return 'pass';
  if (road.cost === 1 && ta === 'Fortification' && tb === 'Fortification') {
    const ca = ctx.countyOf.get(road.from);
    const cb = ctx.countyOf.get(road.to);
    if (ca && cb && ca !== cb) return 'kings';
  }
  return 'local';
}

/** One road, drawn once (HAS_ROAD comes in both directions). */
export interface RouteRoad {
  cls: RoadClass;
  path: [number, number][];
}

/** One river as drawn, oriented source to mouth, with its half-width at each
 *  vertex (valleys.ts). */
export interface RouteRiver {
  path: [number, number][];
  hw: number[];
}

export interface RouteField {
  grid: FieldGrid;
  /** RGBA8: kings, local, pass, river — see the header. */
  data: Uint8Array;
  roads: RouteRoad[];
  rivers: RouteRiver[];
  /** Distance (map units) beyond the nearest road or river edge at a point,
   *  bilinear, capped at ROUTE_FAR: the scatter keeps trees off the roads. */
  clearance(x: number, z: number): number;
  /** The same for rivers alone. */
  riverClearance(x: number, z: number): number;
}

/** The deduplicated, classified roads. */
export function routeRoads(world: OverworldPayload, ctx = roadContext(world)): RouteRoad[] {
  const seen = new Set<string>();
  const out: RouteRoad[] = [];
  for (const r of world.roads) {
    if (!r.path || r.path.length < 2) continue;
    const key = r.from < r.to ? `${r.from}|${r.to}` : `${r.to}|${r.from}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ cls: roadClass(r, ctx), path: r.path });
  }
  return out;
}

/**
 * Stamp a segment whose half-width runs from ha to hb into one channel:
 * the signed distance beyond the edge, as its byte, max'd in (the byte
 * falls as the distance grows, so max is min-distance).
 */
function stampSegment(
  g: FieldGrid,
  data: Uint8Array,
  ch: number,
  ax: number,
  az: number,
  bx: number,
  bz: number,
  ha: number,
  hb: number,
): void {
  const reach = Math.max(ha, hb) + ROUTE_FAR;
  const dx = bx - ax;
  const dz = bz - az;
  const len2 = dx * dx + dz * dz;
  const t = g.texel;
  const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - reach - g.x0) / t));
  const c1 = Math.min(g.W - 1, Math.ceil((Math.max(ax, bx) + reach - g.x0) / t));
  const r0 = Math.max(0, Math.floor((Math.min(az, bz) - reach - g.z0) / t));
  const r1 = Math.min(g.H - 1, Math.ceil((Math.max(az, bz) + reach - g.z0) / t));
  const span = ROUTE_FAR - ROUTE_NEAR;
  for (let r = r0; r <= r1; r++) {
    const pz = g.z0 + r * t;
    const row = r * g.W;
    for (let c = c0; c <= c1; c++) {
      const px = g.x0 + c * t;
      let s = len2 > 1e-12 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
      s = s < 0 ? 0 : s > 1 ? 1 : s;
      const d = Math.hypot(px - (ax + dx * s), pz - (az + dz * s)) - (ha + (hb - ha) * s);
      if (d >= ROUTE_FAR) continue;
      const v = Math.round(((ROUTE_FAR - Math.max(ROUTE_NEAR, d)) / span) * 255);
      const o = (row + c) * 4 + ch;
      if (v > data[o]) data[o] = v;
    }
  }
}

/** Build the route field over `region`: the world's roads, and the rivers
 *  as the valley pass drew them (valleys.ts `rivers`). `roadHw` overrides
 *  the map-scale half-widths (the county map's roads are drawn wider, for
 *  its closer camera — world/county/countyLand.ts); `grid` overrides the
 *  grid (a county's field grid, so every field covers the same texels). */
export function buildRouteField(
  world: OverworldPayload,
  rivers: RouteRiver[],
  region: TerrainRegion,
  texel = ROUTE_TEXEL,
  roadHw: Record<RoadClass, number> = ROAD_HW,
  grid?: FieldGrid,
): RouteField {
  const g = grid ?? gridOver(region, texel);
  const data = new Uint8Array(g.W * g.H * 4);
  const roads = routeRoads(world);
  const CH: Record<RoadClass, number> = { kings: 0, local: 1, pass: 2 };
  for (const road of roads) {
    const hw = roadHw[road.cls];
    const p = road.path;
    for (let k = 1; k < p.length; k++) stampSegment(g, data, CH[road.cls], p[k - 1][0], p[k - 1][1], p[k][0], p[k][1], hw, hw);
  }
  for (const rv of rivers) {
    const p = rv.path;
    for (let k = 1; k < p.length; k++) stampSegment(g, data, 3, p[k - 1][0], p[k - 1][1], p[k][0], p[k][1], rv.hw[k - 1], rv.hw[k]);
  }
  const span = ROUTE_FAR - ROUTE_NEAR;
  const decode = (x: number, z: number, from: number, to: number): number => {
    let best = 0;
    for (let ch = from; ch <= to; ch++) best = Math.max(best, sampleField(data, g, x, z, 4, ch));
    return ROUTE_FAR - (best / 255) * span;
  };
  return {
    grid: g,
    data,
    roads,
    rivers,
    clearance: (x, z) => decode(x, z, 0, 3),
    riverClearance: (x, z) => decode(x, z, 3, 3),
  };
}
