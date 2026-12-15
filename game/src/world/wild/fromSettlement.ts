import type { AbstractMesh, DirectionalLight, Scene } from '@babylonjs/core';
import type { LayoutBuilding, LayoutMoat, LayoutRoad, PalisadeRun, Postern, SettlementLayout, SettlementPayload } from '../../net/BackendAPI';
import { atmosphereOf } from '../../render/atmosphere';
import { type MoatShape, moatSdf, moatShape } from '../../render/castleMoat';
import { sceneSnow } from '../../render/snowCover';
import type { GroundField } from '../../render/settlementGround';
import { roadWidth } from '../../render/settlementLand';
import { Heightfield } from '../Heightfield';
import { buildChains, junctionStops } from '../roads';
import { BUILT_FLOOR, type BuiltGround } from './groundField';
import { estateLandmark, estateWater, foldHamlet, orchardTrees, paleKeep } from './estateWorks';
import { buildWildScene, type WildScene } from './index';
import type { WildCover, WildLandmark, WildLayout, WildMass, WildPath, WildRoad, WildSilhouette, WildStand, WildWater, XZ } from './layout';
import { hash2, insidePoly, lineDist, rngOf, segDist } from './layout';
import { layHull } from './setpiece/hull';
import { type RGB, SetPieceKit } from './setpiece/kit';

/**
 * A SETTLEMENT ON THE OPEN-COUNTRY RENDERER (PLAN_WILD W2: castle grounds).
 *
 * The settlement payload turned into what buildWildScene draws: the COMPOSITE
 * map (the served square pasted, sample for sample, inside the server's
 * surround, so the castle sits on exactly the ground the server levelled and
 * the land runs on to the horizon), a WildLayout from the payload's `dress`,
 * and the settlement's GroundField as BUILT GROUND (field U, W1's seam). The
 * settlement stack still builds and owns every building, door and walk;
 * wild draws the land, the air and the water's look.
 */

/** The payload's dress (backend db/settlement_dress.py; absent on an older server). */
export interface SettlementDress {
  biome?: string;
  cover?: WildCover;
  snow_line?: number | null;
  silhouettes?: WildSilhouette[];
  far?: { y0: number; grad: [number, number] };
  surround?: { side: number; cell: number; origin: [number, number]; url: string };
  /** (PLAN_CT2 R1) A lone castle's river in the grounds' frame, run on to the surround's rim (whose ground has its
   *  channel cut past the square): its line, width, the water's surface at each vertex (and their mean), its flow. */
  river?: { line: XZ[]; width: number; levels: number[]; level: number; flow: XZ };
  /** (PLAN_CT2 R2) The woods in the surround, outside the square (none for a town castle; absent on an older server). */
  stands?: WildStand[];
  /** (PLAN_CT2 R4) A lone castle's king's road past the square, ROUTED over the surround: from its end on the square's
   *  edge to the map's rim (settlement_dress.kings_run). Absent or no match: the straight run of old. */
  kings_run?: { from: XZ; pts: XZ[] }[];
  /** (PLAN_CT2 R4) The fields' hedges: lines, each vertex's hedge width (m); set thick with thorn by hedgeTrees.
   *  (R7) A ONE-vertex entry is a dot of shrubs: `n` bushes within radius w[0], `k` 'bush' or 'bramble'. */
  hedges?: { pts: XZ[]; w: number[]; n?: number; k?: 'bush' | 'bramble' }[];
}

/**
 * (PLAN_CT2 R4; the user, round 7: "the straight lines of shrubs", then "make lines bendy and change the width as
 * they go") A hedge as thorn set CLOSE along its line: a bush every ~2 m (crowns touching) in one to three rows by its width
 * there, thin and gappy where it narrows, a bramble's bulge where it swells. The standards are the dress's stands.
 */
export function hedgeTrees(hedges: SettlementDress['hedges']): BuiltGround['trees'][number][] {
  const out: BuiltGround['trees'][number][] = [];
  (hedges ?? []).forEach((h, hi) => {
    const r = rngOf(9301 + hi * 17);
    // (R7, the user: "Maybe just dot them around") a ONE-vertex entry is a dot: a lone bush, a clump of `n` within
    // its radius, or a bramble patch (low, close, spread wide), never a line
    if (h.pts.length === 1) {
      const [cx, cz] = h.pts[0];
      const R = h.w[0] ?? 1;
      const n = Math.max(1, h.n ?? 1);
      const bramble = h.k === 'bramble';
      for (let j = 0; j < n; j++) {
        // (sunflower spread, jittered: the clump's middle full, its edge ragged)
        const a = j * 2.39996 + r() * 0.8;
        const d = n === 1 ? 0 : R * Math.sqrt((j + 0.5) / n) * (0.75 + r() * 0.4);
        const hgt = bramble ? 0.9 + r() * 0.7 : (n === 1 ? 2.6 : 1.9) + r() * 1.3 - (d / Math.max(1, R)) * 0.5;
        out.push({ sp: 'bush', x: cx + Math.cos(a) * d, z: cz + Math.sin(a) * d, h: hgt });
      }
      return;
    }
    for (let i = 0; i + 1 < h.pts.length; i++) {
      const [ax, az] = h.pts[i];
      const [bx, bz] = h.pts[i + 1];
      const l = Math.hypot(bx - ax, bz - az);
      if (l < 1e-3) continue;
      const [tx, tz] = [(bx - ax) / l, (bz - az) / l];
      for (let u = r() * 2; u < l; u += 1.7 + r() * 0.6) {
        const k = u / l;
        const w = h.w[i] + (h.w[i + 1] - h.w[i]) * k;
        if (w < 1.1 && hash2(Math.floor((ax + tx * u) * 1.3), Math.floor((az + tz * u) * 1.3), 9303) < (1.1 - w) * 0.9) continue;
        const rows = w < 1.9 ? 1 : w < 3.2 ? 2 : 3;
        for (let j = 0; j < rows; j++) {
          const o = (j - (rows - 1) / 2) * (w / rows) + (r() - 0.5) * 0.5;
          out.push({ sp: 'bush', x: ax + tx * u - tz * o, z: az + tz * u + tx * o, h: 2.0 + 0.5 * Math.min(w, 3.5) + r() * 0.8 });
        }
      }
    }
  });
  return out;
}

/** (PLAN_CT2 R4) Where the king's road is setts (BuiltGround.pave): a castle's forecourt and its last ~40 m to the gate
 *  (the road's point nearest the square's centre); a town's built heart (a village paves nothing). With the road's way
 *  through the disc (the principal axis of its vertices there), across which the setts' courses are laid. */
export function paveOf(layout: SettlementLayout, roads: LayoutRoad[], town?: { rural: boolean }): BuiltGround['pave'] {
  const S = layout.size;
  const estate = layout.kind === 'estate';
  // (PLAN_ESTATES E6) an estate's road in is a worn earth way of the county's (townWaysOf): setts only in the last ~25 m
  // to its gate's mouth, laid across the road's own way there
  const kings = roads.filter((r) => (estate ? !r.castle && !isCrossing(r.type) : r.type === 'kings_road')).flatMap((r) => [[r.x1, r.z1], [r.x2, r.z2]] as XZ[]);
  let c: [number, number, number] | null = null;
  if (estate) {
    const g = layout.town_castle?.gate;
    if (!g) return null;
    c = [g[0], g[1], 24];
  } else if (town) {
    if (town.rural || !layout.buildings.length) return null;
    const d = layout.buildings.map((b) => Math.hypot(b.x - S / 2, b.z - S / 2)).sort((a, b) => a - b);
    c = [S / 2, S / 2, Math.max(60, d[Math.floor(d.length * 0.85)] + 12)];
  } else {
    for (const [x, z] of kings) if (!c || Math.hypot(x - S / 2, z - S / 2) < Math.hypot(c[0] - S / 2, c[1] - S / 2)) c = [x, z, 38];
  }
  if (!c) return null;
  const near = kings.filter(([x, z]) => Math.hypot(x - c![0], z - c![1]) < c![2] + 10);
  const mx = near.reduce((a, p) => a + p[0], 0) / (near.length || 1);
  const mz = near.reduce((a, p) => a + p[1], 0) / (near.length || 1);
  let sxx = 0, szz = 0, sxz = 0;
  for (const [x, z] of near) {
    sxx += (x - mx) ** 2;
    szz += (z - mz) ** 2;
    sxz += (x - mx) * (z - mz);
  }
  const th = 0.5 * Math.atan2(2 * sxz, sxx - szz);
  return [c[0], c[1], c[2], Math.cos(th), Math.sin(th)];
}

/** (PLAN_CT2 R1) The dress's river as a keep-out for the grounds' own trees and bushes (its channel to the bank's lip). */
export function riverWet(dress: SettlementDress | null | undefined): ((x: number, z: number) => boolean) | undefined {
  const rv = dress?.river;
  if (!rv || rv.line.length < 2) return undefined;
  const reach = rv.width / 2 + 3;
  return (x, z) => lineDist(x, z, rv.line) < reach;
}

export interface Surround {
  data: Float32Array;
  side: number;
  cell: number;
  origin: [number, number];
}

/** The map wild meshes: the served square inside the surround at 1 m (or the square alone). */
export function compositeMap(hf: Heightfield, sur: Surround | null): { hf: Heightfield; origin: [number, number] } {
  if (!sur || sur.data.length !== sur.side * sur.side) return { hf, origin: [0, 0] };
  const [ox, oz] = sur.origin;
  const n = Math.round((sur.side - 1) * sur.cell) + 1;
  const out = new Float32Array(n * n);
  const S = sur.side;
  const at = (i: number, j: number) => sur.data[Math.min(S - 1, Math.max(0, j)) * S + Math.min(S - 1, Math.max(0, i))];
  for (let j = 0; j < n; j++) {
    const z = oz + j;
    for (let i = 0; i < n; i++) {
      const x = ox + i;
      let h: number;
      if (x >= 0 && z >= 0 && x <= hf.width - 1 && z <= hf.height - 1) {
        // inside the square: the served (stamped, dug) ground itself, to the centimetre
        h = hf.data[z * hf.width + x];
      } else {
        const u = i / sur.cell;
        const v = j / sur.cell;
        const i0 = Math.floor(u);
        const j0 = Math.floor(v);
        const fu = u - i0;
        const fv = v - j0;
        h = (at(i0, j0) * (1 - fu) + at(i0 + 1, j0) * fu) * (1 - fv) + (at(i0, j0 + 1) * (1 - fu) + at(i0 + 1, j0 + 1) * fu) * fv;
      }
      out[j * n + i] = h;
    }
  }
  return { hf: new Heightfield(out, n, n), origin: [ox, oz] };
}

/** Field U from the settlement's GroundField and its pack (packLandField: R setts, G dirt, B wear, A wall foot). */
export function builtGroundOf(field: GroundField, packed: Uint8Array, layout: SettlementLayout, datumY: number, trees: BuiltGround['trees'] = []): BuiltGround {
  const n = Math.max(field.W, field.H);
  const data = new Uint8Array(n * n * 4);
  for (let w = 0; w < field.H; w++) {
    for (let c = 0; c < field.W; c++) {
      const i = w * field.W + c;
      const s = i * 4;
      const o = (w * n + c) * 4;
      data[o] = packed[s];
      data[o + 1] = packed[s + 2];
      data[o + 2] = packed[s + 3];
      // the floor kind: setts where R paves, a keep's court's stone in its courts (W6), under a roof for the CPU only
      data[o + 3] = field.foot[i] <= 0 ? BUILT_FLOOR.roof : field.court?.[i] ? BUILT_FLOOR.court : BUILT_FLOOR.setts;
    }
  }
  let x0 = Infinity;
  let z0 = Infinity;
  let x1 = -Infinity;
  let z1 = -Infinity;
  for (const b of layout.buildings) {
    const r = Math.max(b.w, b.l) / 2;
    x0 = Math.min(x0, b.x - r);
    z0 = Math.min(z0, b.z - r);
    x1 = Math.max(x1, b.x + r);
    z1 = Math.max(z1, b.z + r);
  }
  if (!Number.isFinite(x0)) [x0, z0, x1, z1] = [0, 0, layout.size, layout.size];
  return {
    field: { data, n, x0: 0, z0: 0, span: n * field.texel },
    // (the field covers the square; out in the surround nothing is built)
    keepOut: (x, z) => (x < 0 || z < 0 || x > field.spanX || z > field.spanZ ? 99 : field.footAt(x, z)),
    extent: { x0: x0 - 40, z0: z0 - 40, x1: x1 + 40, z1: z1 + 40 },
    // (T5b) a town's yard, garden and hedgerow trees, drawn by wild's kit in their season
    trees,
    datumY,
    fields: arableOf(layout),
  };
}

/** (PLAN_ESTATES E6; the user's look rules: "hedges bendy, width varying, irregular fields") The hedge round each of an
 *  estate's fields, pastures and orchards (ground.patches): its outline resampled every ~9 m and wandering up to ~1.5 m
 *  either side, its width drifting 0.7-3.4 m (thin and gappy, then a bramble's bulge), a field gate's gap every ~150 m,
 *  never twice where two patches share a side, nothing within 4 m of the map's edge (the far ring runs on there). A
 *  hedgerow oak or lime stands in it now and then. -> hedge lines for hedgeTrees, and the standards. */
export function estateHedges(layout: SettlementLayout, roads: LayoutRoad[] = layout.roads): { hedges: NonNullable<SettlementDress['hedges']>; standards: BuiltGround['trees'][number][] } {
  const hedges: NonNullable<SettlementDress['hedges']> = [];
  const standards: BuiltGround['trees'][number][] = [];
  if (layout.kind !== 'estate') return { hedges, standards };
  const S = layout.size;
  const seed = layout.seed | 0;
  const taken = new Set<number>();
  const cell = (x: number, z: number) => Math.floor(x / 3.5) * 4096 + Math.floor(z / 3.5);
  const near = (x: number, z: number) => {
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) if (taken.has(cell(x + a * 3.5, z + b * 3.5))) return true;
    return false;
  };
  // (E6 review) never on a way (its verge and a hedge's crown clear of it: the gap where a way crosses is its gate), in
  // the water (a river, a stream, a leat: townWet) or on the moat's bank
  const wet = townWet(layout);
  const moat = moatShape(layout);
  const clear = (x: number, z: number): boolean => {
    if (wet?.(x, z) || (moat && moatSdf(moat, x, z) > -7)) return false;
    for (const r of roads) {
      const vx = r.x2 - r.x1;
      const vz = r.z2 - r.z1;
      const l2 = vx * vx + vz * vz || 1;
      const t = Math.max(0, Math.min(1, ((x - r.x1) * vx + (z - r.z1) * vz) / l2));
      if (Math.hypot(r.x1 + vx * t - x, r.z1 + vz * t - z) < (r.width ?? roadWidth(r.type)) / 2 + 3) return false;
    }
    return true;
  };
  (layout.ground?.patches ?? []).forEach((p, pi) => {
    if (!['fields', 'pasture', 'orchard'].includes(p.kind) || p.poly.length < 3) return;
    const ring = [...p.poly, p.poly[0]];
    const pts: XZ[] = [];
    for (let i = 0; i + 1 < ring.length; i++) {
      const [ax, az] = ring[i];
      const [bx, bz] = ring[i + 1];
      const l = Math.hypot(bx - ax, bz - az);
      for (let u = 0; u < l; u += 9) pts.push([ax + ((bx - ax) * u) / l, az + ((bz - az) * u) / l]);
    }
    let run: { pts: XZ[]; w: number[] } = { pts: [], w: [] };
    const mine: number[] = [];
    const flush = () => {
      if (run.pts.length > 1) hedges.push({ pts: run.pts, w: run.w });
      run = { pts: [], w: [] };
    };
    let walked = 0;
    let gateAt = 60 + hash2(pi, 1, seed) * 120;
    // (round to the first sample again: the ring closed)
    for (let i = 0; i <= pts.length; i++) {
      const [x, z] = pts[i % pts.length];
      const [nx, nz] = pts[(i + 1) % pts.length];
      const l = Math.hypot(nx - x, nz - z) || 1;
      walked += l;
      // (the wander: smooth along the line, so the hedge bends rather than zig-zags)
      const o = (Math.sin(walked / 23 + pi) * 0.6 + Math.sin(walked / 9.7 + pi * 3) * 0.4) * 1.5;
      const hx = x - ((nz - z) / l) * o;
      const hz = z + ((nx - x) / l) * o;
      if (Math.min(hx, hz, S - hx, S - hz) < 4 || near(hx, hz) || !clear(hx, hz)) {
        flush();
        continue;
      }
      const w = 0.7 + 2.7 * (0.5 + 0.5 * Math.sin(walked / 31 + pi * 1.7)) * (0.6 + 0.4 * hash2(Math.round(hx), Math.round(hz), seed + 2));
      mine.push(cell(hx, hz));
      run.pts.push([hx, hz]);
      run.w.push(w);
      if (walked > gateAt && i < pts.length) {
        // a field gate: a cart's width (~3.5 m) open, the hedge going on past it
        gateAt = walked + 110 + hash2(pi, i, seed + 1) * 90;
        flush();
        const k = Math.min(0.5, 3.5 / l);
        run.pts.push([hx + (nx - x) * k, hz + (nz - z) * k]);
        run.w.push(w);
      }
      if (i < pts.length && hash2(Math.round(hx), Math.round(hz), seed + 3) < 0.06) standards.push({ sp: hash2(i, pi, seed) < 0.7 ? 'oak' : 'lime', x: hx, z: hz, h: 9 + hash2(i, pi, seed + 4) * 7 });
    }
    flush();
    // (its own line is never "taken" from itself: a diagonal side's next sample lies in a neighbouring cell)
    for (const k of mine) taken.add(k);
  });
  return { hedges, standards };
}

/** (PLAN_ESTATES E6) An estate's ploughland (ground.patches 'fields', E3): each field's outline and the way its strips
 *  run, as wild paints it (groundField T). About one field in three lies FALLOW this year (by the estate's seed and the
 *  field's place, never the same pattern twice): grazed turf, left as wild's own meadow, as the pasture is. */
function arableOf(layout: SettlementLayout): BuiltGround['fields'] {
  if (layout.kind !== 'estate') return undefined;
  const all = (layout.ground?.patches ?? []).filter((p) => p.kind === 'fields' && p.poly.length >= 3);
  // (E6 review) the fallow a SHARE of the estate's fields, a third (the three-field round; one of two), never the only
  // one: which by the estate's seed and each field's place
  const key = (p: (typeof all)[number]) => hash2(Math.round(p.poly[0][0]), Math.round(p.poly[0][1]), layout.seed | 0);
  const fallow = new Set([...all].sort((a, b) => key(a) - key(b)).slice(0, Math.min(all.length - 1, Math.round(all.length / 3))));
  return all.filter((p) => !fallow.has(p)).map((p) => {
    const [x, z] = p.poly[0];
    return { poly: p.poly, deg: Number.isFinite(p.strip_deg) ? (p.strip_deg as number) : hash2(Math.round(z), Math.round(x), 7) * 180 };
  });
}

/** A castle's earth track as wild draws it: wide enough for a cart's ruts and its crown, and clear of the lots the
 *  server routes it 1.2 m off (castle_grounds _site_roads). */
const TRACK_W = 2.0;

/**
 * The castle's ways as wild's: the king's road (paved by field U inside the
 * square) run on from the square's edge to the map's, so wild carries it
 * out into the fog; every earth track a POI's cart track.
 */
function waysOf(roads: LayoutRoad[], size: number, map: { x0: number; x1: number }, runs: SettlementDress['kings_run'] = []): { roads: WildRoad[]; paths: WildPath[] } {
  const out: { roads: WildRoad[]; paths: WildPath[] } = { roads: [], paths: [] };
  const onEdge = (p: XZ) => Math.min(p[0], p[1], size - p[0], size - p[1]) < 3;
  // (the map is square: x0..x1 on both axes)
  const run = (a: XZ, b: XZ): XZ | null => {
    const dx = b[0] - a[0];
    const dz = b[1] - a[1];
    const l = Math.hypot(dx, dz) || 1;
    // to within a few metres of the map's edge: wild's own run past it takes over there
    let t = Infinity;
    for (const [d, p] of [[dx, b[0]], [dz, b[1]]] as const) {
      if (Math.abs(d / l) > 1e-3) t = Math.min(t, ((d > 0 ? map.x1 : map.x0) - p) / (d / l));
    }
    const k = (Number.isFinite(t) ? t : 0) - 3;
    return k > 1 ? [b[0] + (dx / l) * k, b[1] + (dz / l) * k] : null;
  };
  for (const ch of buildChains(roads, junctionStops(roads))) {
    const pts = ch.pts.map(([x, z]) => [x, z] as XZ);
    if (pts.length < 2) continue;
    if (ch.type === 'kings_road') {
      // (R4) the server's route over the surround where it has one for this end, else the straight run of old
      const routed = (p: XZ) => (runs ?? []).find((r) => Math.hypot(r.from[0] - p[0], r.from[1] - p[1]) < 4)?.pts.slice(1) ?? null;
      const rb = onEdge(pts[pts.length - 1]) ? routed(pts[pts.length - 1]) : null;
      const ra = onEdge(pts[0]) ? routed(pts[0]) : null;
      const b = !rb && onEdge(pts[pts.length - 1]) ? run(pts[pts.length - 2], pts[pts.length - 1]) : null;
      const a = !ra && onEdge(pts[0]) ? run(pts[1], pts[0]) : null;
      if (rb) pts.push(...rb);
      if (ra) pts.unshift(...[...ra].reverse());
      if (b) pts.push(b);
      if (a) pts.unshift(a);
      out.roads.push({ cls: 'kings', w: roadWidth(ch.type), pts });
    } else if (ch.type !== 'street') {
      // (PLAN_WILD W5) an earth way is a POI's cart track - ruts, a grass crown, verges - drawn as it is served
      // (urban: no run past the map, no dead end's fade); a 'street' is the setts field U lays to the keep's door
      out.roads.push({ cls: 'track', w: TRACK_W, pts, urban: true });
    }
  }
  return out;
}

const PLAINS: WildCover = { grass: 0.95, bracken: 0.05, heather: 0, marram: 0, reed: 0 };

/** The WildLayout of castle grounds: its biome and cover from the dress, its ways, the dress's woods beyond the square. */
export function castleWildLayout(layout: SettlementLayout, dress: SettlementDress | null, roads: LayoutRoad[], map: { x0: number; x1: number }): WildLayout {
  const S = layout.size;
  const ways = waysOf(roads, S, map, dress?.kings_run);
  const biome = dress?.biome ?? (/hill|upland|moor/i.test(layout.elevation_type ?? '') ? 'Hills' : 'Plains');
  const rv = dress?.river;
  const river: WildWater[] = rv && rv.line.length > 1 && rv.levels.length === rv.line.length
    ? [{ kind: 'river', level: rv.level, poly: null, line: rv.line, width: rv.width, flow: rv.flow, levels: rv.levels }]
    : [];
  return {
    version: 1,
    biome,
    kind: 'castle_grounds',
    center: [S / 2, S / 2],
    // the whole square is the heart: its chunks are meshed at 1 m (a moat's bank saw-tooths at 2 m)
    heart: S * 0.72,
    sea_level: layout.has_coast ? 0.25 : null,
    roads: ways.roads,
    paths: ways.paths,
    water: river,
    cliff: null,
    // (PLAN_CT2 R2) the woods beyond the square, from the setting (db/settlement_dress.castle_stands)
    stands: dress?.stands ?? [],
    rocks: [],
    landmark: null,
    silhouettes: dress?.silhouettes ?? [],
    cover: dress?.cover ?? PLAINS,
    far: dress?.far ? { y0: dress.far.y0, grad: dress.far.grad, raster_elev: null, v_scale: 1, h_scale: 1 } : undefined,
    site: null,
    snow_line: dress?.snow_line ?? null,
  };
}

// ---------------------------------------------------------------------------
// TOWNS AND VILLAGES (PLAN_CT2 T5a = PLAN_WILD W9 + W10, brought forward)
// ---------------------------------------------------------------------------
// A town is its own map (~500-1700 m at 1 m, no surround is served for one): wild meshes it and its far ring runs on
// from the map's edge. The streets the town paves (arterials, streets, the market) are field U's setts as on the old
// ground; the king's road is wild's (R3's setts, run on past the edge); lanes are a POI's local road, tracks its cart
// track, a door's spur a worn path. The river, the streams and the sea are the layout's own water (town_plan).

const CROSSINGS = new Set(['bridge', 'ford', 'ferry']);
/** A way over water (town_plan CROSSING_TYPES): never stamped as a roadbed (it would dam the channel), never a wild road. */
export const isCrossing = (type: string): boolean => CROSSINGS.has(type);

/** town_plan._brg's compass bearing (0 = -z, 90 = +x) as a unit xz. */
const bearingXZ = (deg: number): XZ => [Math.sin((deg * Math.PI) / 180), -Math.cos((deg * Math.PI) / 180)];

/** The town's water as wild's: the river with its served levels, each stream a small river standing a hand over its
 *  bed (the server gives streams no level), a lake's still water; `sea` the open water's level (a v1 coast: the old
 *  sea quad's 0.25). */
export function townWater(layout: SettlementLayout, hf: Heightfield): { water: WildWater[]; sea: number | null } {
  const w = layout.water;
  const water: WildWater[] = [];
  const rv = w?.river;
  if (rv && rv.line.length > 1) {
    const fords = (layout.crossings ?? []).filter((c) => c.kind === 'ford').map((c): XZ => [(c.a[0] + c.b[0]) / 2, (c.a[1] + c.b[1]) / 2]);
    water.push({
      kind: 'river', level: rv.level, poly: null, line: rv.line, width: rv.width, flow: bearingXZ(rv.flow_bearing_deg),
      levels: rv.levels.length === rv.line.length ? rv.levels : undefined, fords,
    });
  }
  for (const s of w?.streams ?? []) {
    if (s.line.length < 2) continue;
    const levels = s.line.map(([x, z]) => hf.sample(x, z) + 0.3);
    water.push({ kind: 'river', level: levels.reduce((a, b) => a + b, 0) / levels.length, poly: null, line: s.line, width: s.width, flow: null, levels });
  }
  // (E2b) a flowing moat's two mouths (its line's ends on the water's centreline): the cut's side of the bank, where
  // wild's ribbon reads it (its width / 2 + 1.5 out), is dug under the water
  const fm = layout.moat;
  if (fm?.flowing && fm.wet !== false && fm.line.length >= 2) {
    const mouth = (a: [number, number], b: [number, number], ww: number) => {
      const L = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      const k = Math.min(1, (ww / 2 + 1.5) / L);
      return { x: a[0] + (b[0] - a[0]) * k, z: a[1] + (b[1] - a[1]) * k, r: fm.width / 2 + 1.5 };
    };
    const n = fm.line.length;
    const mouths = [mouth(fm.line[0], fm.line[1], fm.take_off?.water_w ?? 6), mouth(fm.line[n - 1], fm.line[n - 2], fm.rejoin?.water_w ?? 6)];
    for (const lw of water) lw.mouths = mouths;
  }
  let sea: number | null = !w && layout.has_coast ? 0.25 : null;
  if (w?.coast) {
    // (sea_level is any open water's level, a lake's too: water.ts gives only a sea the ocean)
    sea = w.coast.level;
    if (w.coast.lake) water.push({ kind: 'lake', level: w.coast.level, poly: w.coast.poly, line: null, width: null, flow: null });
  }
  return { water, sea };
}

/** In the town's river or a stream (its channel to the bank's lip): no tree or bush of the dressing's own. */
export function townWet(layout: SettlementLayout): ((x: number, z: number) => boolean) | undefined {
  // (C1) a town castle's feed and overflow too: no tree in a leat
  const ch = layout.town_castle && layout.moat?.wet !== false ? layout.moat?.channel_to_river : null;
  const leats = [ch?.feed, ch?.overflow].flatMap((lg) => (lg && Array.isArray(lg.line) ? [{ line: lg.line, width: Math.min(LEAT_W_MAX, lg.w) }] : []));
  const lines = [...(layout.water?.river ? [layout.water.river] : []), ...(layout.water?.streams ?? []), ...leats].filter((l) => l.line.length > 1);
  if (!lines.length) return undefined;
  return (x, z) => lines.some((l) => lineDist(x, z, l.line) < l.width / 2 + 3);
}

/** T4b's castle feature on a town's layout (world_api._town_castle_view), town metres: what withTownCastle reads. */
interface TownCastleFeature {
  kind: string;
  fort_id: string;
  keep?: LayoutBuilding | null;
  lots?: (LayoutBuilding & { door?: [number, number] | null })[];
  keep_door?: { sill: [number, number]; stand: [number, number] } | null;
  moat?: LayoutMoat | null;
  ways?: { kind: string; pts: [number, number][] }[];
  revetments?: { line: [number, number][]; top_m: number[]; foot_m: number[] }[];
  floor?: { benches?: { key: string; z_m: number; fall_m: number }[] } & SettlementLayout['floor'];
  poly?: [number, number][];
  /** (PLAN_FIT D3) the fit's walled flag and its ward (polygons of rings, town metres). */
  walled?: boolean;
  ward?: [number, number][][][];
  /** (PLAN_CT2 PAL) the palisade line as served (world_api._with_palisade: db/palisade.py), town metres. */
  palisade?: PalisadeRun[];
  /** (PLAN_SALLY S2a) its postern in that line. */
  postern?: Postern;
  /** The gate's mouth (where the castle's stem meets its gate) and the stem's end before the bridge (town_castle). */
  street_end?: [number, number] | null;
  gate?: [number, number] | null;
  curtain_level?: number;
  walls_build_stage?: number;
  walls_condition?: number;
}

/**
 * THE CASTLE IN ITS TOWN (PLAN_CT2 T6b; the user, 11-18: "two tiers, the interior of the castle, and then the whole
 * town including the castle grounds"). A town whose layout carries a T2 castle (features[kind=castle] with its `keep`
 * and `lots`, T4b) has that castle folded into its own layout here, once, before anything is built or walked: the
 * Keep (its served massing: the ranges, the towers, the curtain with the shared arc, the gatehouse; its style,
 * windows, lights and courts) and the outbuildings become lots tagged `fort_lot` at the end of `buildings`, each
 * door at its town position; the bailey ways become roads tagged `castle` (never stamped: they lie on the graded
 * floor); the moat, the revetments and the floor's keep-door flights take the fields the castle grounds serve them
 * in. The tier then draws the castle by the castle grounds' own paths (settlementBuildings' castleSlot, the moat's
 * carve and water, the courts). Old worlds, rule 1, a skipped or `apart`-less feature: no `keep`, nothing folded.
 * Returns whether the layout carries a castle now.
 */
export function withTownCastle(p: SettlementPayload): boolean {
  const L = p.layout;
  if (L.town_castle) return true;
  if (L.kind === 'castle_grounds') return false;
  const cf = ((L as { features?: TownCastleFeature[] }).features ?? [])
    .find((f) => f?.kind === 'castle' && !!f.keep && Array.isArray(f.lots));
  if (!cf?.keep) return false;
  foldHamlet(p); // (estates-scene2) an estate's cottages, ahead of its castle's lots
  const first = L.buildings.length;
  [cf.keep, ...(cf.lots ?? [])].forEach((s, i) => {
    const b: LayoutBuilding = { ...s, district: s.district || 'Castle', structure_id: s.structure_id || '', fort_lot: true };
    L.buildings.push(b);
    // (the keep's: its sill, where the house's door is drawn - its stand is 1.8 m out, past a flight's foot)
    const d = i === 0 ? cf.keep_door?.sill : (s as { door?: [number, number] | null }).door;
    if (Array.isArray(d) && d.length >= 2) p.doors[b.structure_id || `lot:${first + i}`] = [d[0], d[1]];
  });
  for (const w of cf.ways ?? []) {
    const type = w.kind === 'kings_road' ? 'kings_road' : 'track';
    for (let i = 0; i + 1 < (w.pts?.length ?? 0); i++) {
      const [[x1, z1], [x2, z2]] = [w.pts[i], w.pts[i + 1]];
      if (Math.hypot(x2 - x1, z2 - z1) > 0.05) L.roads.push({ x1, z1, x2, z2, type, castle: true });
    }
  }
  if (cf.moat && Array.isArray(cf.moat.line)) L.moat = { ...cf.moat, cuts: cf.moat.cuts ?? [], bridges: cf.moat.bridges ?? [] };
  L.terrace = {
    z_m: cf.floor?.benches?.find((b) => b.key === 'Keep')?.z_m,
    benches: cf.floor?.benches ?? [],
    revetments: cf.revetments ?? [],
  };
  L.floor = { steps: cf.floor?.steps ?? [] };
  const tc: NonNullable<SettlementLayout['town_castle']> & { curtain_level?: number; walls_build_stage?: number; walls_condition?: number } = {
    first, fort_id: cf.fort_id, poly: Array.isArray(cf.poly) ? cf.poly : [],
    ...(cf.curtain_level != null ? { curtain_level: cf.curtain_level } : {}),
    ...(cf.walls_build_stage != null ? { walls_build_stage: cf.walls_build_stage } : {}),
    ...(cf.walls_condition != null ? { walls_condition: cf.walls_condition } : {}),
  };
  L.town_castle = tc;
  // (E6) the gate: the stem's end before the bridge (else the gate's mouth), where the road meets the castle
  const gt = Array.isArray(cf.gate) && cf.gate.length >= 2 ? cf.gate : cf.street_end;
  if (Array.isArray(gt) && gt.length >= 2) L.town_castle.gate = [gt[0], gt[1]];
  // (PLAN_CT2 W1) a castle with no stone curtain (the fit unwalled, no wall in its plan or its lots) is ringed by a
  // palisade on its ward's edge
  const stone = (cf.keep.massing ?? []).some((m) => m.kind === 'wall') || (cf.lots ?? []).some((s) => s.shape === 'wall');
  const ward = (cf.ward ?? []).map((p) => p?.[0]).filter((r) => Array.isArray(r) && r.length >= 3)
    .sort((a, b) => b.length - a.length)[0];
  if (cf.walled === false && !stone && ward) L.town_castle.palisade = ward;
  // (PLAN_CT2 PAL) the served line - straight where the ward's would-be curtain was a staircase, on its ditch's lip,
  // clear of the lots, the town and its wall - in place of the ward's edge
  if (cf.walled === false && !stone && cf.palisade?.length) L.town_castle.palisadeRuns = cf.palisade;
  if (cf.walled === false && !stone && cf.palisade?.length && cf.postern) L.town_castle.postern = cf.postern; // (PLAN_SALLY)
  return true;
}

/**
 * A town castle's LEAT (PLAN_CT2 T6b; ct05 "isn't the river a moat supposed to connect?"): a wet moat fed from the
 * town's river or a stream (`moat.channel_to_river`, T1) gets a channel from the moat's centreline to the water's,
 * through the served span's middle, dug and filled as the moat is (castleMoat: an open two-point line at the moat's
 * level; it steps down from the stream at the stream's bank). Null without one, or when no water lies within 40 m.
 */
export function leatShape(layout: SettlementLayout): MoatShape | null {
  const m = layout.moat;
  const lt = m && m.wet !== false ? m.channel_to_river : null;
  if (!m || !lt || m.line.length < 2) return null;
  const mid: XZ = [(lt.x1 + lt.x2) / 2, (lt.z1 + lt.z2) / 2];
  const nearestOn = (line: [number, number][], closed: boolean): { p: XZ; d: number } => {
    let best = { p: mid, d: Infinity };
    const n = closed ? line.length : line.length - 1;
    for (let i = 0; i < n; i++) {
      const [ax, az] = line[i];
      const [bx, bz] = line[(i + 1) % line.length];
      const q = (bx - ax) ** 2 + (bz - az) ** 2;
      const t = q === 0 ? 0 : Math.max(0, Math.min(1, ((mid[0] - ax) * (bx - ax) + (mid[1] - az) * (bz - az)) / q));
      const p: XZ = [ax + (bx - ax) * t, az + (bz - az) * t];
      const d = Math.hypot(p[0] - mid[0], p[1] - mid[1]);
      if (d < best.d) best = { p, d };
    }
    return best;
  };
  const a = nearestOn(m.line, m.closed !== false);
  const waters = [...(layout.water?.river ? [layout.water.river] : []), ...(layout.water?.streams ?? [])];
  const b = waters.filter((l) => l.line.length > 1).map((l) => ({ ...nearestOn(l.line, false), w: l.width }))
    .sort((x, y) => x.d - y.d)[0];
  const len = b ? Math.hypot(b.p[0] - a.p[0], b.p[1] - a.p[1]) : Infinity;
  if (!b || len > 40) return null;
  // (to the water's bank, not its middle: the leat's still water would stand in the stream's own channel)
  const k = Math.max(0, len - b.w / 2) / (len || 1);
  const end: XZ = [a.p[0] + (b.p[0] - a.p[0]) * k, a.p[1] + (b.p[1] - a.p[1]) * k];
  return moatShape({ ...layout, moat: { source: 'leat', wet: true, closed: false, line: [a.p, end], width: Math.max(2.5, lt.w), cuts: [], bridges: [], grade: m.grade } });
}

/** A town castle's leat as drawn (`townLeats`). */
export interface TownLeat {
  kind: 'feed' | 'overflow';
  /** The channel: an open line, walked over only at a street's culvert (its `bridges`: the street's width across). */
  sh: MoatShape;
  /** The water's surface at a point of the channel: the served levels along the line; past a feed's sluice the
   *  moat's own. */
  levelAt: (x: number, z: number) => number;
  /** Banked where the ground falls below the water (the served ground_min_m); else only dug. */
  fill: boolean;
  /** Where the channel is NOT dug: a culvert's street over it (the street's half-width each way along the line). */
  gaps: { t: number; half: number }[];
  /** The sluice (a feed whose head stands over the moat's water) and the culverts' mouths, for settlementBuildings. */
  works: LeatWork[];
  /** Metres along the line of a point, and its distance off it. */
  along: (x: number, z: number) => { t: number; d: number };
  /** Within `reach` (LEAT_BANK_M) of the river's or a stream's band: the bank, left whole (the leat ends at a headwall). */
  atWater: (x: number, z: number, reach?: number) => boolean;
}

/** A sluice across a leat, or a culvert's mouth (settlementBuildings draws them): (x, z) its middle, (ux, uz) along
 *  the leat (the flow's way), `w` the channel's width, `level` the water on its upstream side, `step` the fall over
 *  it (a sluice), `top` a culvert's road over it. */
export interface LeatWork {
  kind: 'sluice' | 'culvert';
  x: number;
  z: number;
  ux: number;
  uz: number;
  w: number;
  level: number;
  step: number;
  top: number;
}

/** The leat's channel: its dug bed under the water, the water's lip and the flat bank over it (castleMoat.carveLeat). */
const LEAT_W_MAX = 3.0;
/** How far off the river's or a stream's band a leat ends (wild's river ribbon reads its bank 1.5 m out). */
const LEAT_BANK_M = 2.6;

/**
 * A town castle's FEED and OVERFLOW (PLAN_CT2 C1, from T1b's `channel_to_river.feed`/`.overflow`): each a narrow
 * straight channel dug into the ground (castleMoat.carveLeat), its water at the served levels (the feed falling
 * gently from the take-off to the moat, a timber sluice at the moat where its head stands over the moat's water; the
 * overflow from the moat's level down to the water's), banked where the ground falls below the water, carried under
 * each street that crosses it in a culvert (the street's ground left, a stone mouth either side). Empty for an older
 * record (`leatShape` draws its one span) or none. `groundAt` the dug ground, for a culvert's road.
 */
export function townLeats(layout: SettlementLayout, groundAt: (x: number, z: number) => number): TownLeat[] {
  const m = layout.moat;
  const ch = m && m.wet !== false ? m.channel_to_river : null;
  if (!m || !ch || m.line.length < 2) return [];
  const out: TownLeat[] = [];
  for (const kind of ['feed', 'overflow'] as const) {
    const lg = ch[kind];
    if (!lg || !Array.isArray(lg.line) || lg.line.length < 2 || !Array.isArray(lg.levels) || lg.levels.length < 2) continue;
    // (E2b-fix) a ROUTED leat is a polyline (`routed`, laid round the roads): every point of it is drawn, its levels
    // the two ends' by arc length; t below is metres along it
    const pl = lg.line;
    const cum = [0];
    for (let i = 1; i < pl.length; i++) cum.push(cum[i - 1] + Math.hypot(pl[i][0] - pl[i - 1][0], pl[i][1] - pl[i - 1][1]));
    const len = cum[cum.length - 1];
    // (the ring meets the water: the moat opens into it, no channel between)
    if (len < 0.5) continue;
    /** The point t metres along the leat, and its way there. */
    const at = (t: number): { x: number; z: number; ux: number; uz: number } => {
      let i = 0;
      while (i < pl.length - 2 && cum[i + 1] < t) i++;
      const sg = cum[i + 1] - cum[i] || 1e-9;
      const k = Math.max(0, Math.min(1, (t - cum[i]) / sg));
      const [ex, ez] = [pl[i + 1][0] - pl[i][0], pl[i + 1][1] - pl[i][1]];
      return { x: pl[i][0] + ex * k, z: pl[i][1] + ez * k, ux: ex / sg, uz: ez / sg };
    };
    const along = (x: number, z: number) => {
      let best = { t: 0, d: Infinity };
      for (let i = 0; i + 1 < pl.length; i++) {
        const [ax, az, ex, ez] = [pl[i][0], pl[i][1], pl[i + 1][0] - pl[i][0], pl[i + 1][1] - pl[i][1]];
        const u = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / (ex * ex + ez * ez || 1e-12)));
        const d = Math.hypot(x - ax - ex * u, z - az - ez * u);
        if (d < best.d) best = { t: cum[i] + u * (cum[i + 1] - cum[i]), d };
      }
      return best;
    };
    /** The leat from t0 to t1, its own corners between. */
    const sub = (t0: number, t1: number): [number, number][] => {
      const [p0, p1] = [at(t0), at(t1)];
      return [[p0.x, p0.z], ...pl.filter((_, i) => cum[i] > t0 && cum[i] < t1), [p1.x, p1.z]];
    };
    const w = Math.min(LEAT_W_MAX, Math.max(2.0, lg.w));
    const [l0, l1] = lg.levels;
    // a feed's sluice, a metre short of the moat's dug lip (MOAT.lip): the head held behind it, the moat's water past it
    const step = kind === 'feed' ? Math.max(0, lg.step_m || 0) : 0;
    const sl = step > 0.05 ? Math.max(len / 2, len - 2.2) : Infinity;
    // An overflow's water FOLLOWS ITS GROUND down to the water (wild's rivers' rule: it stands no higher than its bank,
    // 0.15 m under the lowest ground met so far from the moat): it spills, it is held by no bank. A feed keeps its
    // served fall (its head must reach the moat) and is banked where the ground dips under it (carveLeat).
    const n = Math.max(1, Math.ceil(len));
    const prof = Array.from({ length: n + 1 }, (_, i) => l0 + ((l1 - l0) * i) / n);
    if (kind === 'overflow') {
      let lo = Infinity;
      for (let i = 0; i <= n; i++) {
        const p = at((len * i) / n);
        lo = Math.min(lo, groundAt(p.x, p.z) - 0.15);
        prof[i] = Math.max(l1, Math.min(prof[i], lo));
      }
    }
    const levelAt = (x: number, z: number) => {
      const { t } = along(x, z);
      if (t >= sl) return l1 - step;
      const f = (Math.max(0, Math.min(len, t)) / len) * n;
      const i = Math.min(n - 1, Math.floor(f));
      return prof[i] + (prof[i + 1] - prof[i]) * (f - i);
    };
    const gaps: { t: number; half: number }[] = [];
    const bridges: LayoutMoat['bridges'] = [];
    const works: LeatWork[] = [];
    const reach = w / 2 + 2.5;
    // THE WATER'S END (T6b: "a small pale square of water where the leat meets the stream"): wild's river ribbon
    // stands over its banks and reads its bank 1.5 m out - a channel dug there sank the river's surface into a pale
    // shallow in the hole. So the leat stops LEAT_BANK_M short of the water's band at a stone headwall, carried on
    // under the bank (a culvert's mouth), the bank left whole.
    const into = townWaterInto(layout);
    const [a, b] = [pl[0], pl[pl.length - 1]];
    const wetEnd = into(a[0], a[1]) > into(b[0], b[1]) ? 0 : len;
    let tw = wetEnd;
    for (let k = 0; k < 4 * len && into(at(tw).x, at(tw).z) > -LEAT_BANK_M; k++) tw += wetEnd === 0 ? 0.25 : -0.25;
    // (the channel - dug, filled and walked round - ends at the headwall)
    let line: [number, number][] = pl;
    if (tw > 0.5 && tw < len - 0.5) {
      const s = wetEnd === 0 ? 1 : -1;
      const { x: hx, z: hz, ux, uz } = at(tw);
      works.push({ kind: 'culvert', x: hx, z: hz, ux: ux * s, uz: uz * s, w, level: levelAt(hx, hz), step: 0, top: groundAt(hx, hz) });
      line = wetEnd === 0 ? sub(tw, len) : sub(0, tw);
    }
    const atWater = (x: number, z: number, reach = LEAT_BANK_M) => into(x, z) > -reach;
    for (const c of lg.culverts ?? []) {
      const { t } = along(c.x, c.z);
      if (!(t > 0 && t < len)) continue;
      const half = c.on === 'wall' ? 1.8 : roadWidth(c.on) / 2 + 0.5;
      gaps.push({ t, half });
      const { x: cx, z: cz, ux, uz } = at(t);
      const lv = levelAt(cx, cz);
      const top = groundAt(cx, cz);
      for (const s of [-1, 1]) {
        works.push({ kind: 'culvert', x: cx + ux * s * half, z: cz + uz * s * half, ux: ux * s, uz: uz * s, w, level: lv, step: 0, top });
      }
      // (a street's: walked over on the street's own ground, the leat's band either side of it)
      if (c.on !== 'wall') {
        bridges.push({ x1: cx + uz * reach, z1: cz - ux * reach, x2: cx - uz * reach, z2: cz + ux * reach, w: half * 2 });
      }
    }
    if (Number.isFinite(sl)) {
      const { x: sx, z: sz, ux, uz } = at(sl);
      works.push({ kind: 'sluice', x: sx, z: sz, ux, uz, w, level: l1, step, top: l1 + 0.3 });
    }
    const sh = moatShape({ ...layout, moat: { source: 'leat', wet: true, closed: false, line, width: w, cuts: [], bridges, grade: m.grade } });
    if (!sh) continue;
    const gmin = lg.ground_min_m;
    out.push({ kind, sh, levelAt, fill: typeof gmin !== 'number' || gmin < Math.max(l0, l1) + 0.3, gaps, works, along, atWater });
  }
  return out;
}

/** Metres INTO the town's river or a stream at (x, z) (negative: off its band, how far). */
export function townWaterInto(layout: SettlementLayout): (x: number, z: number) => number {
  const lines = [...(layout.water?.river ? [layout.water.river] : []), ...(layout.water?.streams ?? [])].filter((l) => l.line.length > 1);
  return (x, z) => Math.max(-99, ...lines.map((l) => l.width / 2 - lineDist(x, z, l.line)));
}

/** The woods less every stand whose crown would reach within 12 m of the town castle's reserve. */
function clearOfCastle(stands: WildStand[], layout: SettlementLayout): WildStand[] {
  if (!layout.town_castle) return stands;
  const inside = inTownCastle(layout);
  const ring = layout.town_castle.poly;
  return stands.filter((s) => {
    const r = s.r + 12;
    if (inside(s.x, s.z) || ring.some(([x, z]) => Math.hypot(x - s.x, z - s.z) < r)) return false;
    for (let k = 0; k < 12; k++) {
      const a = (k * Math.PI) / 6;
      if (inside(s.x + Math.cos(a) * r, s.z + Math.sin(a) * r)) return false;
    }
    return true;
  });
}

/** Within the town castle's ground (its feature's `poly`, the reserve the town planner kept for it)? Always false
 *  for a layout carrying no castle. */
export function inTownCastle(layout: SettlementLayout): (x: number, z: number) => boolean {
  const ring = layout.town_castle?.poly ?? [];
  if (ring.length < 3) return () => false;
  return (x, z) => {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [ax, az] = ring[i];
      const [bx, bz] = ring[j];
      if (az > z !== bz > z && x < ax + ((z - az) * (bx - ax)) / (bz - az || 1e-12)) inside = !inside;
    }
    return inside;
  };
}

/** A river bridge as drawn and walked: its span run BRIDGE_ABUT on to each bank, its deck's top at either end.
 *  (PLAN_CT2 B1) `arches` set: a STONE bridge (stoneArches) whose deck rises `hump` over the straight line between
 *  its ends at the middle (riverDeckAt), over water standing at `water`; unset, the timber bridge, deck straight. */
export interface RiverBridge {
  x1: number; z1: number; x2: number; z2: number; w: number; y1: number; y2: number;
  arches?: StoneArches; hump?: number; water?: number;
}

/** (B1) A stone bridge's arcade along its length `len` (end to end): `abut` of solid abutment at each end, then
 *  `n` arches of span `span` with `n - 1` piers `pier` thick between them. */
export interface StoneArches { n: number; span: number; pier: number; abut: number }

/** (B1) A crossing becomes a STONE bridge where its water is wider than this (bank to bank, metres), or in a city
 *  (STONE_TOWN_BUILDINGS) where it is at least STONE_MIN_SPAN; else timber, as before. */
const STONE_SPAN = 25;
const STONE_MIN_SPAN = 8;
const STONE_TOWN_BUILDINGS = 250;
/** (B1) From an arch's crown (its soffit's top) up to the deck's top: the ring and the fill under the paving. */
export const STONE_DECK_OVER_CROWN = 1.2;

export function stoneArches(len: number): StoneArches {
  const abut = BRIDGE_ABUT + 0.9;
  const S = Math.max(4, len - 2 * abut);
  const pier = Math.min(3, Math.max(2, 1.6 + S * 0.01));
  // arches of ~13 m, held within 8..16 m
  let n = Math.max(1, Math.round((S + pier) / (13 + pier)));
  const spanOf = (k: number) => (S - (k - 1) * pier) / k;
  if (spanOf(n) > 16) n++;
  if (n > 1 && spanOf(n) < 8) n--;
  return { n, span: spanOf(n), pier, abut };
}

/** (B1) The deck's top `t` metres along a river bridge from its first end: straight between the ends, plus a
 *  stone bridge's hump (a parabola, nothing at either end). The one profile settlementBuildings draws and the walk
 *  stands on (TownCrossings.deckAt). */
export function riverDeckAt(b: RiverBridge, t: number): number {
  const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1) || 1;
  const u = Math.min(1, Math.max(0, t / len));
  const base = b.y1 + (b.y2 - b.y1) * u;
  return b.hump ? base + b.hump * 4 * u * (1 - u) : base;
}

/** The river's surface at the point of its line nearest (x, z) (the served level at each vertex, interpolated). */
export function riverLevelAt(river: { line: [number, number][]; level: number; levels?: number[] }, x: number, z: number): number {
  const { line, levels } = river;
  if (!levels || levels.length !== line.length || line.length < 2) return river.level;
  let best = Infinity;
  let lv = river.level;
  for (let i = 0; i + 1 < line.length; i++) {
    const [ax, az] = line[i];
    const [bx, bz] = line[i + 1];
    const dx = bx - ax;
    const dz = bz - az;
    const L2 = dx * dx + dz * dz || 1e-9;
    const t = Math.min(1, Math.max(0, ((x - ax) * dx + (z - az) * dz) / L2));
    const d = Math.hypot(x - ax - dx * t, z - az - dz * t);
    if (d < best) [best, lv] = [d, levels[i] + (levels[i + 1] - levels[i]) * t];
  }
  return lv;
}

export interface TownCrossings {
  /** The river and the wider streams as moat strokes (castleMoat's shape, open lines): the walk keeps off them but on
   *  a bridge or a ford (keepOffMoat), as off a moat. */
  shapes: MoatShape[];
  /** The bridges settlementBuildings draws (a river span of moatBridge), each with the stroke it spans. */
  bridges: { sh: MoatShape; b: RiverBridge }[];
  /** A bridge's deck under (x, z), else null (a ford is waded on the ground). */
  deckAt(x: number, z: number): number | null;
}

const BRIDGE_ABUT = 1.8; // as castle_moat's: a span reaches this far on to each bank
/** A stream narrower than this is stepped over, not walked round. */
const WADE_W = 3;

/** (USER-1, 11-20: "that bridge doesn't properly connect with the bank") An estate's bridge over its stream: from each
 *  served end out along the road until the ground stands at the deck (or the bank's own top within 14 m, whichever is
 *  lower): the cut channel and its banks all spanned, the abutment past that on solid ground, the deck's end flush
 *  with the road there. Metres out from `p` (along `s` times the unit way). */
function bankOut(groundAt: (x: number, z: number) => number, p: readonly number[], ux: number, uz: number, s: number, y: number): number {
  const at = (d: number) => groundAt(p[0] + s * ux * d, p[1] + s * uz * d);
  let top = -Infinity;
  for (let d = 0; d <= 14; d += 0.5) top = Math.max(top, at(d));
  const want = Math.min(y, top) - 0.15;
  let d = 0;
  while (d < 14 && at(d) < want) d += 0.25;
  return d;
}

export function townCrossings(layout: SettlementLayout, groundAt?: (x: number, z: number) => number): TownCrossings {
  const estate = layout.kind === 'estate' && !!groundAt;
  const w = layout.water;
  const lines = [...(w?.river ? [w.river] : []), ...(w?.streams ?? []).filter((s) => s.width >= WADE_W)].filter((l) => l.line.length > 1);
  const spans = lines.map(() => [] as (RiverBridge & { kind: string })[]);
  for (const c of layout.crossings ?? []) {
    // (a ferry is no walk: its water is kept off like any other)
    if (c.kind === 'ferry' || !lines.length) continue;
    const mx = (c.a[0] + c.b[0]) / 2;
    const mz = (c.a[1] + c.b[1]) / 2;
    let k = 0;
    lines.forEach((l, i) => { if (lineDist(mx, mz, l.line) < lineDist(mx, mz, lines[k].line)) k = i; });
    const len = Math.hypot(c.b[0] - c.a[0], c.b[1] - c.a[1]) || 1;
    const ux = (c.b[0] - c.a[0]) / len;
    const uz = (c.b[1] - c.a[1]) / len;
    if (estate) {
      const da = bankOut(groundAt!, c.a, ux, uz, -1, c.levels?.[0] ?? c.level) + BRIDGE_ABUT;
      const db = bankOut(groundAt!, c.b, ux, uz, 1, c.levels?.[1] ?? c.level) + BRIDGE_ABUT;
      const [x1, z1, x2, z2] = [c.a[0] - ux * da, c.a[1] - uz * da, c.b[0] + ux * db, c.b[1] + uz * db];
      spans[k].push({ kind: c.kind, x1, z1, x2, z2, w: c.width, y1: groundAt!(x1, z1), y2: groundAt!(x2, z2) });
      continue;
    }
    spans[k].push({
      kind: c.kind, x1: c.a[0] - ux * BRIDGE_ABUT, z1: c.a[1] - uz * BRIDGE_ABUT, x2: c.b[0] + ux * BRIDGE_ABUT, z2: c.b[1] + uz * BRIDGE_ABUT,
      w: c.width, y1: c.levels?.[0] ?? c.level, y2: c.levels?.[1] ?? c.level,
    });
  }
  const shapes: MoatShape[] = [];
  const bridges: { sh: MoatShape; b: RiverBridge }[] = [];
  lines.forEach((l, i) => {
    const moat: LayoutMoat = {
      source: 'river', wet: true, closed: false, line: l.line, width: l.width, cuts: [],
      bridges: spans[i].map(({ x1, z1, x2, z2, w: bw }) => ({ x1, z1, x2, z2, w: bw })),
    };
    const sh = moatShape({ moat } as SettlementLayout);
    if (!sh) return;
    shapes.push(sh);
    for (const b of spans[i]) {
      if (b.kind !== 'bridge') continue;
      // (PLAN_CT2 B1) a wide water (or a city's) is crossed in STONE: arches on piers, the deck humped so the middle
      // arch stands ~0.45 of its span over the water and clears it by 2 m at least (gentle: at most 4.5% of the length)
      const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1);
      const water = len - 2 * BRIDGE_ABUT;
      if (water > STONE_SPAN || (water >= STONE_MIN_SPAN && layout.buildings.length >= STONE_TOWN_BUILDINGS)) {
        stoneBridgeOf(b, w?.river && l === w.river ? riverLevelAt(w.river, (b.x1 + b.x2) / 2, (b.z1 + b.z2) / 2) : Math.min(b.y1, b.y2) - 1.5);
      }
      bridges.push({ sh, b });
    }
  });
  return { shapes, bridges, deckAt: riverDecksAt(bridges.map(({ b }) => b)) };
}

/** (B1) Make `b` a STONE bridge over water standing at `wl`: its arcade (stoneArches) and its deck humped so the
 *  middle arch stands ~0.45 of its span over the water and clears it by 2 m at least (gentle: at most 4.5% of the
 *  length). Shared by a town's crossings and (X3) a wild scene's bridges. */
export function stoneBridgeOf(b: RiverBridge, wl: number): void {
  const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1);
  const arches = stoneArches(len);
  const base = (b.y1 + b.y2) / 2;
  const want = wl + 0.3 + 0.45 * arches.span + STONE_DECK_OVER_CROWN - base;
  const clear = Math.min(wl + 2 + STONE_DECK_OVER_CROWN - base, 0.08 * len);
  b.hump = Math.max(0.3, Math.min(want, 0.045 * len), clear);
  b.arches = arches;
  b.water = wl;
}

/** The deck under (x, z) of any of these river bridges (riverDeckAt), else null (a ford is waded on the ground). */
export function riverDecksAt(bridges: RiverBridge[]): (x: number, z: number) => number | null {
  const decks = bridges.map((b) => {
    const len = Math.hypot(b.x2 - b.x1, b.z2 - b.z1) || 1;
    return { b, len, ux: (b.x2 - b.x1) / len, uz: (b.z2 - b.z1) / len };
  });
  return (x, z) => {
    for (const { b, len, ux, uz } of decks) {
      const t = (x - b.x1) * ux + (z - b.z1) * uz;
      if (t < 0 || t > len || Math.abs(-(x - b.x1) * uz + (z - b.z1) * ux) > b.w / 2) continue;
      return riverDeckAt(b, t);
    }
    return null;
  };
}

/** The town's yards and gardens worn (field G: a yard's trodden earth, a row's back garden only lightly), and a
 *  market whose square no building paves laid in setts from its green. */
export function layTownGround(field: GroundField, layout: SettlementLayout, plazas: number): void {
  for (const p of layout.plots ?? []) {
    if (p.poly.length < 3) continue;
    if (p.state === 'built') field.wearPolygon(p.poly, p.kind === 'yard' ? 0.42 : 0.16, 2);
    else if (p.state === 'building') field.wearPolygon(p.poly, 0.34, 2);
  }
  if (plazas > 0) return;
  for (const g of layout.greens ?? []) {
    if (g.kind !== 'market' || g.poly.length < 4) continue;
    // the square's corners (served closed): its centre, its axes and half sides
    const [a, b, , d] = g.poly;
    const cx = g.poly.slice(0, 4).reduce((s, p) => s + p[0], 0) / 4;
    const cz = g.poly.slice(0, 4).reduce((s, p) => s + p[1], 0) / 4;
    const lu = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const lv = Math.hypot(d[0] - a[0], d[1] - a[1]) || 1;
    const q = { x: cx, z: cz, ux: (b[0] - a[0]) / lu, uz: (b[1] - a[1]) / lu, vx: (d[0] - a[0]) / lv, vz: (d[1] - a[1]) / lv, hw: lu / 2, hl: lv / 2 };
    field.rect(field.cob, q, 6);
    field.wearRect(q, 0.55, 3);
  }
}

/**
 * The town's ways as wild's (the network welded with the door spurs, settlementRoads): the king's road in R3's look,
 * run on 90 m past the map's edge where it leaves (the field's margin), so it goes on into the far ring's fog; a lane
 * (and every street of a village, which paves nothing) a local road; a track a cart track; a door's spur a worn path.
 * The streets a town paves are field U's; a crossing is its bridge.
 */
function townWaysOf(roads: LayoutRoad[], rural: boolean, S: number, estate = false): { roads: WildRoad[]; paths: WildPath[] } {
  if (estate) return estateWaysOf(roads, S);
  const out: { roads: WildRoad[]; paths: WildPath[] } = { roads: [], paths: [] };
  const ways = roads.filter((r) => !isCrossing(r.type));
  const onEdge = (p: XZ) => Math.min(p[0], p[1], S - p[0], S - p[1]) < 4;
  const past = (a: XZ, b: XZ): XZ => {
    const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [b[0] + ((b[0] - a[0]) / l) * 90, b[1] + ((b[1] - a[1]) / l) * 90];
  };
  for (const ch of buildChains(ways, junctionStops(ways))) {
    const pts = ch.pts.map(([x, z]) => [x, z] as XZ);
    if (pts.length < 2) continue;
    let len = 0;
    for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    if (ch.type === 'kings_road') {
      if (onEdge(pts[pts.length - 1])) pts.push(past(pts[pts.length - 2], pts[pts.length - 1]));
      if (onEdge(pts[0])) pts.unshift(past(pts[1], pts[0]));
      out.roads.push({ cls: 'kings', w: roadWidth(ch.type), pts, urban: true });
    } else if (ch.type === 'track') {
      if (len < 14) out.paths.push({ w: 1.3, pts, urban: true, to: 'door' });
      else out.roads.push({ cls: 'track', w: TRACK_W, pts, urban: true });
    } else if (rural || ch.type === 'lane') {
      out.roads.push({ cls: 'local', w: ch.type === 'lane' ? 2.6 : 3.4, pts, urban: true });
    }
  }
  return out;
}

/** (PLAN_ESTATES E6) An estate's ways as wild's: the county's roads in (its lanes, E2's estate_ways) at their served
 *  width, a worn earth road (ruts, crown, worn verges: under built ground a king's-width road is earth but where paveOf
 *  lays the gate's setts) that wanders as open country's roads do and runs on past the map's edge into the fog; the
 *  castle's own ways (withTownCastle: `castle`) as a town castle's. */
function estateWaysOf(roads: LayoutRoad[], S: number): { roads: WildRoad[]; paths: WildPath[] } {
  const own = roads.filter((r) => !r.castle && !isCrossing(r.type));
  // (the castle's 'street' to the keep's door is field U's setts, as on castle grounds: never an earth road over them)
  const out = townWaysOf(roads.filter((r) => r.castle && r.type !== 'street'), true, S);
  const edge = (p: XZ) => Math.min(p[0], p[1], S - p[0], S - p[1]) < 4;
  const past = (a: XZ, b: XZ): XZ => {
    const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [b[0] + ((b[0] - a[0]) / l) * 90, b[1] + ((b[1] - a[1]) / l) * 90];
  };
  for (const ch of buildChains(own, junctionStops(own))) {
    const pts = ch.pts.map(([x, z]) => [x, z] as XZ);
    if (pts.length < 2) continue;
    // (E6 review) its own served width (a lane's 5.2 m: wide enough for the gate's setts to lie full), held to a
    // county road's; run on past the map's edge where it leaves (as townWaysOf's king's road), and `urban` so its
    // gate or bridge end never fades as a dead end does
    const ws = own.filter((r) => r.type === ch.type).map((r) => r.width ?? 0);
    if (ch.type === 'track') {
      // (final review #11) the hamlet's lane (estate.py: a 'track' at its served 3.2 m) a cart track with its grass
      // crown, a cottage's doorstep spur a footpath, as townWaysOf's: the county roads' 5 m floor only for those
      let len = 0;
      for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      if (len < 14) out.paths.push({ w: 1.3, pts, urban: true, to: 'door' });
      else out.roads.push({ cls: 'track', w: Math.min(4, Math.max(TRACK_W, ...ws)), pts, urban: true });
      continue;
    }
    const w = Math.min(6, Math.max(5, ...ws));
    if (edge(pts[pts.length - 1])) pts.push(past(pts[pts.length - 2], pts[pts.length - 1]));
    if (edge(pts[0])) pts.unshift(past(pts[1], pts[0]));
    out.roads.push({ cls: 'local', w, pts, urban: true });
  }
  return out;
}

/** (PLAN_CT2 X1) A town's or a village's FERRY (a crossing the one rule, db/crossings, sends over water too wide to
 *  bridge or ford) as the wild Ferry Crossing's cable ferry (waterworks.ts): a jetty out from each bank, the raft
 *  moored off the near one, the rope bank to bank. It is the scene's landmark (a town has none of its own); its
 *  footprint is the trodden landing at the near jetty's foot. The first ferry only. */
function townFerry(layout: SettlementLayout): { landmark: WildLandmark; rope: [XZ, XZ] } | null {
  const c = (layout.crossings ?? []).find((k) => k.kind === 'ferry');
  const len = c ? Math.hypot(c.b[0] - c.a[0], c.b[1] - c.a[1]) : 0;
  if (!c || len < 12) return null;
  const [ux, uz] = [(c.b[0] - c.a[0]) / len, (c.b[1] - c.a[1]) / len];
  const at = (s: number): XZ => [c.a[0] + ux * s, c.a[1] + uz * s];
  // waterworks' frame: a mass's `d` runs along (sin yaw, -cos yaw), out over the water
  const yaw = (Math.atan2(ux, -uz) * 180) / Math.PI;
  const jd = Math.min(11, Math.max(6, len * 0.25));
  const jetty = (s: number, y: number): WildMass => ({ shape: 'jetty', x: at(s)[0], z: at(s)[1], w: 2.6, d: jd, h: 0.7, roof: 'none', deck_y: 0.7, pile_step: 2.2, yaw: y });
  const raft = at(jd - 1.5 + 0.5 + 3);
  const [fx, fz] = at(-3);
  const foot: XZ[] = [[fx - uz * 1.5, fz + ux * 1.5], [fx + uz * 1.5, fz - ux * 1.5], [fx + uz * 1.5 - ux * 2, fz - ux * 1.5 - uz * 2], [fx - uz * 1.5 - ux * 2, fz + ux * 1.5 - uz * 2]];
  return {
    landmark: {
      kind: 'Town ferry', yaw, door: at(-2), door_dir: [ux, uz], footprint: foot, pad_y: 0, material: 'timber',
      massing: [jetty(jd / 2 - 1.5, yaw), jetty(len - jd / 2 + 1.5, yaw + 180),
        { shape: 'raft', x: raft[0], z: raft[1], w: 3.6, d: 6, h: 0.2, roof: 'none', deck_y: 0.2 }],
    },
    rope: [at(-2.5), at(len + 2.5)],
  };
}

interface PortDockPlan {
  shore: XZ; out: XZ; yaw: number; level: number; seed: number; masses: WildMass[];
  building: { build_stage: number; abandoned?: boolean; pos: XZ } | null;
  berths: { id: string; pos: XZ }[];
}

/** (Epic 3 W2B) Port-dock slipway, quay jetties & cog hulls on a coastal settlement carrying `port_cogs`. */
function portDockPlan(layout: SettlementLayout): PortDockPlan | null {
  const pc = layout.port_cogs;
  const coast = layout.water?.coast;
  if (!pc || (!pc.building && !(pc.moored?.length)) || !coast || coast.lake || coast.line.length < 2) return null;
  const ctr = (p: XZ[]): XZ => [p.reduce((a, v) => a + v[0], 0) / p.length, p.reduce((a, v) => a + v[1], 0) / p.length];
  const nearCoast = (p: XZ, maxD: number) => lineDist(p[0], p[1], coast.line) < maxD;
  const feats = ((layout as { features?: { kind: string; poly?: XZ[] }[] }).features ?? []);
  const featCtr = (k: string): XZ | null => {
    const f = feats.find((e) => e?.kind === k && (e.poly?.length ?? 0) >= 3 && nearCoast(ctr(e.poly!), 35));
    return f?.poly ? ctr(f.poly) : null;
  };
  const jFeat = featCtr('jetty'), sFeat = featCtr('slip');
  const quay = layout.buildings.find((b) => /dock|boathouse|pier|port authority|customs/i.test(b.name) && nearCoast([b.x, b.z], 70));
  const [qx, qz] = jFeat ?? (quay ? [quay.x, quay.z] : [layout.size / 2, layout.size / 2]);
  let shore: XZ = coast.line[0], bestD = Infinity;
  for (let i = 0; i + 1 < coast.line.length; i++) {
    const [[ax, az], [bx, bz]] = [coast.line[i], coast.line[i + 1]];
    const q = segDist(qx, qz, ax, az, bx, bz);
    if (q.d < bestD) { bestD = q.d; shore = [ax + (bx - ax) * q.t, az + (bz - az) * q.t]; }
  }
  const out = bearingXZ(coast.bearing_deg), tan: XZ = [-out[1], out[0]], yaw = coast.bearing_deg;
  const pt = (base: XZ, seaM: number, shM: number): XZ => [base[0] + out[0] * seaM + tan[0] * shM, base[1] + out[1] * seaM + tan[1] * shM];
  const masses: WildMass[] = [], moored = (pc.moored ?? []).slice(0, 3), berths: { id: string; pos: XZ }[] = [];
  if (moored.length) {
    const jCtr = jFeat ?? pt(shore, 5.5, 0);
    const seaOff = Math.max(4.5, 9.5 - ((jCtr[0] - shore[0]) * out[0] + (jCtr[1] - shore[1]) * out[1]));
    masses.push({ shape: 'jetty', x: jCtr[0], z: jCtr[1], w: 3.2, d: 15, h: 0.9, roof: 'none', deck_y: 0.9, pile_step: 2.2, yaw });
    berths.push({ id: moored[0].id, pos: pt(jCtr, seaOff, -4.2) });
    if (moored[1]) berths.push({ id: moored[1].id, pos: pt(jCtr, seaOff + 0.5, 4.2) });
    if (moored[2]) {
      const j2 = pt(jCtr, 0, -16);
      masses.push({ shape: 'jetty', x: j2[0], z: j2[1], w: 3.2, d: 15, h: 0.9, roof: 'none', deck_y: 0.9, pile_step: 2.2, yaw });
      berths.push({ id: moored[2].id, pos: pt(j2, seaOff, -4.2) });
    }
  }
  let building: PortDockPlan['building'] = null;
  if (pc.building) {
    const sCtr = sFeat ?? pt(shore, -2.0, 15.0);
    masses.push({ shape: 'slip', x: sCtr[0], z: sCtr[1], w: 5.4, d: 14, h: 0.2, roof: 'none', deck_y: 0, yaw });
    building = { ...pc.building, pos: pt(sCtr, -1.2, 0) };
  }
  return { shore, out, yaw, level: coast.level, seed: layout.seed | 0, masses, building, berths };
}

/** Reuse `setpiece/hull.ts` (`layHull`) for staged building cog on slipway + up to 3 moored intact cogs. */
function layPortCogHulls(kit: SetPieceKit, plan: PortDockPlan, groundAt: (x: number, z: number) => number): void {
  const { out, level } = plan;
  const rig = (h: ReturnType<typeof layHull>, mastC: RGB, beamC: RGB) => {
    for (const tt of [-0.35, 0.35]) {
      const w = h.halfBeam(tt) * 0.86;
      kit.beam(h.at(tt, -w, h.sheer(tt) * 0.72), h.at(tt, w, h.sheer(tt) * 0.72), 0.24, 0.16, [0, 1, 0], beamC);
    }
    kit.pole(h.at(0.05, 0, 0.08), h.at(0.05, 0, 9.0), 0.24, mastC);
    kit.pole(h.at(0.05, -2.5, 7.2), h.at(0.05, 2.5, 7.2), 0.12, mastC);
  };
  if (plan.building) {
    const stg = Math.max(0, Math.min(3, Math.floor(plan.building.build_stage ?? 0)));
    let seed = (plan.seed ^ 0x51a7) | 0;
    while (hash2(901, 3, seed) < 0.5) seed++;
    const [bx, bz] = plan.building.pos;
    const len = 13.5;
    const ys = Math.max(level + 0.18, groundAt(bx - out[0] * (len / 2), bz - out[1] * (len / 2)) + 0.34);
    const yb = Math.max(level + 0.04, groundAt(bx + out[0] * (len / 2), bz + out[1] * (len / 2)) + 0.34);
    const colours: { strake: RGB; rib: RGB; keel: RGB } = plan.building.abandoned
      ? { strake: [0.48, 0.44, 0.39], rib: [0.42, 0.38, 0.34], keel: [0.32, 0.29, 0.26] }
      : { strake: [0.58, 0.44, 0.28], rib: [0.5, 0.38, 0.24], keel: [0.36, 0.27, 0.18] };
    const damage = stg === 0
      ? { strake: () => false, rib: () => 0, rail: () => false }
      : stg === 1
        ? { strake: (_sd: number, k: number) => k === 0, rib: () => 1, rail: () => false }
        : stg === 2
          ? { strake: (_sd: number, k: number) => k < 4, rib: () => 1, rail: () => false }
          : undefined;
    const hull = layHull(kit, {
      o: [bx, bz], a: out, len, beam: 3.6, depth: 1.65, heel: 0, keelY: (t) => ys + ((yb - ys) * (t + 1)) / 2,
      strakes: 8, pitch: 0.85, plankT: 0.055, ribW: 0.18, colours, groundAt, seed, damage,
    });
    if (stg >= 3) rig(hull, [0.5, 0.39, 0.26], colours.rib);
  }
  plan.berths.forEach((b, i) => {
    const h = layHull(kit, {
      o: b.pos, a: out, len: 14, beam: 3.8, depth: 1.75, heel: 0, keelY: () => level - 0.35,
      strakes: 8, pitch: 0.85, plankT: 0.055, ribW: 0.18,
      colours: { strake: [0.42, 0.33, 0.24], rib: [0.54, 0.44, 0.32], keel: [0.28, 0.22, 0.17] },
      groundAt, seed: plan.seed + 31 * (i + 1) + b.id.length * 7,
    });
    rig(h, [0.48, 0.38, 0.27], [0.46, 0.37, 0.27]);
  });
}

/** The WildLayout of a town or a village on its own map: its biome and cover from the dress, its ways, its water. */
export function townWildLayout(layout: SettlementLayout, dress: SettlementDress | null, roads: LayoutRoad[], hf: Heightfield, rural: boolean): WildLayout {
  const S = hf.width - 1;
  const { water, sea } = townWater(layout, hf);
  const ways = townWaysOf(roads, rural, S, layout.kind === 'estate');
  // a bridge's span and its approaches as a way of wild's (under the deck, out of sight): the bank's alders and reeds
  // keep off it as off a road coming down to the water, so nothing grows through the deck or hides the bridge
  for (const c of layout.crossings ?? []) {
    if (c.kind !== 'bridge') continue;
    const l = Math.hypot(c.b[0] - c.a[0], c.b[1] - c.a[1]) || 1;
    const [ux, uz] = [(c.b[0] - c.a[0]) / l, (c.b[1] - c.a[1]) / l];
    ways.roads.push({ cls: 'local', w: c.width + 2, pts: [[c.a[0] - ux * 6, c.a[1] - uz * 6], [c.b[0] + ux * 6, c.b[1] + uz * 6]], urban: true });
  }
  // the built heart meshed at 1 m (and its water's banks with it): the farthest building from the centre, and a margin
  let reach = 120;
  for (const b of layout.buildings) reach = Math.max(reach, Math.hypot(b.x - S / 2, b.z - S / 2) + Math.max(b.w, b.l) / 2 + 30);
  const ferry = townFerry(layout);
  const baseLm = ferry?.landmark ?? estateLandmark(layout, (x, z) => hf.sample(x, z), water);
  const dock = portDockPlan(layout);
  const landmark: WildLandmark | null = dock
    ? (baseLm
        ? { ...baseLm, massing: [...baseLm.massing, ...dock.masses] }
        : { kind: 'Port harbour', yaw: dock.yaw, door: dock.shore, door_dir: dock.out, footprint: [], pad_y: dock.level, material: 'timber', massing: dock.masses })
    : baseLm;
  return {
    version: 1,
    biome: dress?.biome ?? (/hill|upland|moor/i.test(layout.elevation_type ?? '') ? 'Hills' : 'Plains'),
    kind: layout.kind ?? 'town',
    center: [S / 2, S / 2],
    heart: Math.min(S * 0.72, reach),
    sea_level: sea,
    roads: ways.roads,
    paths: ways.paths,
    // (estates-scene2) an estate's fishponds, their cuts and its mill's races too
    water: estateWater(layout, water),
    cliff: null,
    // (PLAN_CT2 T5b) its lordship outside the built area: fields and hedges, copses, woods (settlement_dress.town_stands)
    // (T6b) none on its castle's ground: a castle standing apart had the woods growing through its ward, and a
    // castle's field of view is kept clear (a stand reaching within 12 m of the castle's reserve is felled)
    stands: clearOfCastle(dress?.stands ?? [], layout),
    rocks: [],
    // (estates-scene2) an estate's mill and dovecote are wild's landmark (+ Epic 3 port-dock jetties/slipway)
    landmark,
    ferry_rope: ferry?.rope ?? null,
    silhouettes: dress?.silhouettes ?? [],
    cover: dress?.cover ?? PLAINS,
    far: dress?.far ? { y0: dress.far.y0, grad: dress.far.grad, raster_elev: null, v_scale: 1, h_scale: 1 } : undefined,
    site: null,
    snow_line: dress?.snow_line ?? null,
    // a coast's beach is a band the sea works (wild's form widths), not every low inch of the town: a beach a sandy
    // bay's, any other shore a shingle spit's (a headland's would strew its boulders)
    form: layout.water?.coast && !layout.water.coast.lake ? (layout.water.coast.kind === 'beach' ? 'bay' : 'shingle_spit') : null,
  };
}

export interface SettlementWild {
  view: WildScene;
  /** The map's span, metres (fog, the camera's far plane). */
  span: number;
}

/**
 * Host the open country round castle grounds: build it, keep it to the
 * scene's one sky and one lying snow, and leave only its ground pickable
 * (off until the lord is present: addPresence turns it on, as the old
 * terrain).
 */
export function buildSettlementWild(scene: Scene, o: {
  hf: Heightfield;
  surround: Surround | null;
  layout: SettlementLayout;
  dress: SettlementDress | null;
  roads: LayoutRoad[];
  built: BuiltGround;
  month: number;
  quality: 'low' | 'medium' | 'high';
  sun: DirectionalLight;
  /** (T5a) A town or a village (not castle grounds): its own map, no surround; `rural` as layLandField's. */
  town?: { rural: boolean };
}): SettlementWild {
  const map = compositeMap(o.hf, o.surround);
  if (!o.surround && !o.town) console.warn('[settlement] no surround for these castle grounds: the square alone, the far ring from its edge');
  const span = (map.hf.width - 1);
  const L = o.town
    ? townWildLayout(o.layout, o.dress, o.roads, o.hf, o.town.rural)
    : castleWildLayout(o.layout, o.dress, o.roads, { x0: map.origin[0], x1: map.origin[0] + span });
  const before = new Set<AbstractMesh>(scene.meshes);
  // (E6) an estate's fields hedged (none elsewhere)
  const eh = estateHedges(o.layout, o.roads);
  const pale = paleKeep(o.layout);
  if (eh.hedges.length) console.info(`[settlement] estate: ${eh.hedges.length} hedges, ${eh.standards.length} hedgerow trees, ${o.built.fields?.length ?? 0} fields ploughed`);
  const view = buildWildScene(scene, {
    terrain: map.hf,
    terrainOrigin: map.origin,
    terrainCell: 1,
    layout: L,
    season: { month: o.month, snow: sceneSnow(scene).cover },
    quality: o.quality,
    sun: o.sun,
    // (its casters join the tier's own list: installSunShadows comes after)
    shadows: null,
    // (R4) the hedges set thick with thorn among the dressing's trees; the king's road's setts where they belong
    // (E6 review: an estate's dressing hedges never stand in its ploughland)
    built: {
      ...o.built, pave: paveOf(o.layout, o.roads, o.town),
      trees: [...o.built.trees, ...hedgeTrees(o.dress?.hedges).filter((t) => !o.built.fields?.some((f) => insidePoly(t.x, t.z, f.poly))), ...hedgeTrees(eh.hedges), ...eh.standards,
        ...orchardTrees(o.layout)],
      // (estates-scene2) no trunk stands on a deer park's pale
      keepOut: pale ? (x, z) => Math.min(o.built.keepOut(x, z), pale(x, z)) : o.built.keepOut,
    },
  });
  const dock = o.town ? portDockPlan(o.layout) : null;
  let cogKit: SetPieceKit | null = null;
  if (dock) {
    cogKit = new SetPieceKit(scene);
    layPortCogHulls(cogKit, dock, (x, z) => view.groundAt(x, z));
    cogKit.commit();
  }
  // (the chunks carry metadata.isGround: the tier's walk menu keys on it)
  for (const m of scene.meshes) if (!before.has(m)) m.isPickable = false;
  // the one sky (fogged into its horizon) and the one lying snow: the cover's burial and the moat's ice follow it
  let ver = -1;
  let snowK = -1;
  const obs = scene.onBeforeRenderObservable.add(() => {
    const at = atmosphereOf(scene);
    if (at && at.version !== ver) {
      ver = at.version;
      view.setSky(at.foggedSky(at.state));
    }
    const k = sceneSnow(scene).cover;
    if (k !== snowK) {
      snowK = k;
      view.setSnow(k);
    }
  });
  const outView: WildScene = cogKit
    ? {
        ...view,
        shadowCasters: () => [...view.shadowCasters(), ...cogKit!.casters().filter((m) => m.isEnabled(false))],
        dispose: () => { cogKit!.dispose(); view.dispose(); },
      }
    : view;
  scene.onDisposeObservable.addOnce(() => {
    scene.onBeforeRenderObservable.remove(obs);
    outView.dispose();
  });
  return { view: outView, span };
}
