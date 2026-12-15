import type { OverworldPayload, WorldLocation } from '../../net/BackendAPI';
import type { FieldGrid } from './fields';
import { boxBlur, forDisc, forSegment, hashString, now, sampleField, smooth01 } from './fields';
import type { RouteRiver } from './routes';

/**
 * THE RIVERS' VALLEYS — the land shaped round its water, before the coast.
 *
 * What was wrong. The terrain exporter (backend/db/export_terrain.py) carves
 * every river as a TRENCH: it rasterises the path 5 px wide, blurs it
 * (sigma 3) and pulls the height 85% of the way to sea level (0.05 x 30). In
 * the hills that is a canyon tens of units deep and a few wide; the towns,
 * generated within ~15 units of their rivers, stood in it, and the atlas's
 * relief lift deepened it. Nor can the routes simply be draped on unshaped
 * land: they were routed on the county graph, not down the heightfield, so a
 * draped river would climb over ridges.
 *
 * What this does, on a COPY of the heights, in the exporter's own units:
 *  1. UN-CARVE. Every texel within the carve's reach of a river path is
 *     refilled from the land round it — a normalised masked blur, the land
 *     outside the corridor spread over it — feathered into the land at the
 *     corridor's edge. No backend trench survives.
 *  2. THE NETWORK. Each HAS_RIVER path is a reach between two nodes; reaches
 *     sharing an end are joined into a drainage tree, turned toward its
 *     mouths (a Sea or Lake end, or the coast), and drawn as STROKES — the
 *     main stem runs on through a confluence, a tributary ends on it — each
 *     smoothed through the route's own vertices (centripetal Catmull-Rom).
 *  3. A FLOOR THAT ONLY DESCENDS. Along each stroke, source to mouth, the
 *     restored land is sampled, a little incised, made monotone (a running
 *     minimum) and smoothed. A tributary's floor comes down to the main
 *     stem's at the confluence; a mouth's reaches 0 at the waterline.
 *  4. VALLEYS, NEVER TRENCHES. The land is only ever LOWERED, toward a
 *     valley surface: flat on a FLOODPLAIN band at the floor (widening
 *     downstream and toward the sea), rising (smoothstep) to the untouched
 *     land at the valley's half-width — a few units in the mountains, 20-30
 *     in the lowlands, broadest toward the sea.
 *  5. THE WATER ON THE FLOOR. Its width grows with the river's upstream
 *     length (tributaries joined, distance run), flaring to an ESTUARY over
 *     the last stretch before the sea; its bed is a flat water level a
 *     little below the banks, not a groove.
 *  6. MEANDERS on the plains and near the sea: the RENDERED line swings
 *     about the route (a deterministic sinuous offset from a hash of the
 *     stroke's ends) by up to a few units, never beyond the floodplain; none
 *     in the mountains. The route data is never changed — but every consumer
 *     that must agree with the drawn water (the route field, the bridges and
 *     the markers' crossings, the landcover's river margin, the trees'
 *     clearance) is handed this same rendered line (`rivers`).
 *  7. LEVEL PADS under every town, village and castle: the ground within a
 *     few units flattened to its local median, feathered, so no marker
 *     stands on a slope or in a hole — and dry: the water never covers a
 *     pad, narrowing and bending round each (PAD_WATER).
 *
 * SIGN-PRESERVING like the coast (coast.ts): a land texel stays above
 * LAND_MIN and a sea texel is never touched, so the coast's land mask is the
 * exporter's. Region-parameterised: everything runs on the `grid` given (the
 * heightfield's own samples for the overworld; a county's rectangle at a
 * finer texel for a future county map) in world units.
 */

/** Centreline and rendered-line sample spacing, world units. */
const STEP = 0.8;
/** River ends nearer than this are one node. */
const SNAP = 1.5;
/** A free river end this near another river's line joins it there. */
const JOIN = 2.5;
/** A sea texel within this of a river end makes the end a mouth. */
const MOUTH_SEA_R = 3;
/** How far a mouth's rendered line may run on past the route's end to reach
 *  the open water, and how far past the waterline it goes — far enough that
 *  a coast road crossing the estuary crosses the line, and gets its bridge. */
const MOUTH_RUN = { max: 14, past: 6 };

/** The exporter's carve (a 5-px line blurred sigma 3, x0.85): refilled in
 *  full inside `full` units of a path, feathered out by `edge`; the land
 *  beyond `src` feeds the refill (a blur of `blur` units, three passes). */
const CARVE = { full: 6.5, edge: 11.5, src: 7.5, blur: 6 };
/** Lowest a land texel may be left, exporter units (coast.ts lifts it to
 *  LAND_EPS): positive, so the coast's land mask never changes. */
const LAND_MIN = 0.03;

/** Water half-width (world units) at a source, and at full flow. */
export const RIVER_HW = { source: 0.3, full: 1.5 };
/** Upstream length (map units: the river's own run plus every tributary's)
 *  at which a river reaches its full width. */
const FLOW_FULL = 320;
/** The estuary: the width flares up to `flare` x over the last
 *  `len + lenK * hw` units before the waterline. */
export const ESTUARY = { flare: 3.5, len: 12, lenK: 10 };
/** The floor's fall toward a mouth (exporter units a map unit): it meets 0
 *  at the waterline. And a tributary's toward its confluence. */
const MOUTH_SLOPE = 0.045;
const JOIN_SLOPE = 0.06;
/** How far the floor sits under the land it runs through, source to full flow. */
const INCISE = { source: 0.15, full: 0.6 };
/** Valley half-width (world units): at least `mtn` in the mountains, `low`
 *  in the lowlands, `sea` more near the sea. Beyond the floodplain, the
 *  valley's side runs as wide as the depth needs at the steepest slope
 *  allowed (exporter rise a unit; the smoothstep's steepest is 1.5x its
 *  mean) — gentle in the lowlands, so a deep lowland cut opens into a vale
 *  rather than a slot — but no wider than `wallMtn` in the mountains and
 *  `wallLow` in the lowlands: a mountain river keeps a narrow gorge, where a
 *  broad one carved the ranges it crossed into green downs (atlas-rivers-1).
 *  The rim, the land the valley must climb back to, is read on both banks at
 *  RIM units out. */
const VALLEY = { mtn: 5, low: 20, sea: 8, slopeMtn: 2.4, slopeLow: 0.35, wallMtn: 9, wallLow: 26, max: 34 };
const RIM = [10, 16, 22];
/** Floodplain half-width beyond the water (world units, x lowland-ness):
 *  a base, more with the flow, more near the sea. */
const FLOOD = { base: 0.5, down: 2, sea: 4.5 };
/** Meanders: the largest swing (world units) and the wavelength, a base plus
 *  a multiple of the water's half-width. */
export const MEANDER = { amp: 3, wave: 16, waveK: 10 };
/** A river is a LOWLAND river (broad floodplain and valley, meanders) by its
 *  floor, and by its rim: a floor over f0..f1 (exporter units) or a rim over
 *  r0..r1 makes it a mountain river — one that has cut low through a range
 *  is still in the mountains. */
const LOWLAND = { f0: 4, f1: 16, r0: 16, r1: 26 };
/** A town, village or castle this near a river's line (beyond its pad) is a
 *  RIVER TOWN: the floodplain widens round it to hold its pad and a margin,
 *  over `reach` units up and down the river. */
const TOWN_FLOOR = { near: 4, margin: 1.2, reach: 10 };
/** Downstream distance to the sea over which "near the sea" fades out. */
const SEA_NEAR = 80;
/** Level pads: radius (world units) by location type; the feather is
 *  PAD_FEATHER x the radius (at least 2.5 units). */
const PAD_R: Record<string, number> = { Settlement: 5, Fortification: 3.5, Village: 3 };
const PAD_FEATHER = 0.8;
/** WATER NEVER COVERS A PAD (a village stood in its estuary, a town in its
 *  river — atlas-rivers-final estuary_west). Near a pad the water keeps
 *  `margin` units outside the pad's radius: its half-width is held to at
 *  most `hw` within `reach` units of the pad, and its line bends away (to the
 *  lower bank when the pad sits on the line), the bend easing out over `ramp`
 *  units up and down the river. The water-bed pass never touches a pad, and a
 *  pad by the water stands at least `dry` (exporter units) above its floor. A
 *  marker whose road crosses there still wears its bridge piece: the river
 *  runs beside the icon, not under it. */
const PAD_WATER = { margin: 0.6, hw: 1, reach: 10, ramp: 6, dry: 0.25 };
/** The bed: the water level this far below the floodplain, the bank's run. */
const BED = { dip: 0.1, bank: 1 };

export interface RiverValleyInput {
  world: OverworldPayload;
  /** The exporter's heights (with their river trenches) on `grid`. */
  heights: Float32Array;
  grid: FieldGrid;
}

export interface RiverValleys {
  /** The shaped COPY: same grid, same (exporter) units. */
  heights: Float32Array;
  /** The RENDERED rivers, source to mouth: meandered, flaring into their
   *  estuaries, run on to the open sea. The one line every consumer uses. */
  rivers: RouteRiver[];
  /** Bake ms by pass. */
  ms: Record<string, number>;
  /** Summary numbers for the bake log. */
  stats: { strokes: number; mouths: number; maxHw: number; maxAmp: number; maxW: number };
}

// ---------------------------------------------------------------------------
// The paths
// ---------------------------------------------------------------------------

interface RawPath {
  pts: [number, number][];
  fromType: string;
  toType: string;
  key: string;
}

/**
 * Every distinct river path, in a stable order. Keyed by its GEOMETRY (the
 * two ends, rounded, and the vertex count), never by the pair of places it
 * joins: HAS_RIVER may come in both directions (one path, drawn once), but a
 * world can also hold two DIFFERENT rivers between the same two places — a
 * place-pair key dropped the second (farrowdalefell lost the lower reach of
 * a river that way: it ended in mid-valley).
 */
function distinctPaths(world: OverworldPayload): RawPath[] {
  const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));
  const byKey = new Map<string, RawPath>();
  const k = (p: [number, number]) => `${Math.round(p[0] * 4)},${Math.round(p[1] * 4)}`;
  for (const r of world.rivers) {
    const p = r.path;
    if (!p || p.length < 2) continue;
    const ka = k(p[0]);
    const kb = k(p[p.length - 1]);
    const key = ka < kb ? `${ka}|${kb}|${p.length}` : `${kb}|${ka}|${p.length}`;
    if (byKey.has(key)) continue;
    byKey.set(key, {
      pts: p.map((q) => [q[0], q[1]] as [number, number]),
      fromType: typeOf.get(r.from) ?? '',
      toType: typeOf.get(r.to) ?? '',
      key,
    });
  }
  return [...byKey.values()].sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}

// ---------------------------------------------------------------------------
// 1. Un-carve
// ---------------------------------------------------------------------------

/** The heights with every backend trench refilled from the land round it. */
function uncarve(src: Float32Array, g: FieldGrid, paths: RawPath[]): Float32Array {
  const out = Float32Array.from(src);
  if (paths.length === 0) return out;
  const n = g.W * g.H;
  const dist = new Float32Array(n).fill(1e9);
  let x0 = Infinity;
  let x1 = -Infinity;
  let z0 = Infinity;
  let z1 = -Infinity;
  for (const p of paths) {
    for (let k = 0; k < p.pts.length; k++) {
      const [x, z] = p.pts[k];
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      z0 = Math.min(z0, z);
      z1 = Math.max(z1, z);
      if (k === 0) continue;
      const [ax, az] = p.pts[k - 1];
      forSegment(g, ax, az, x, z, CARVE.edge, (i, d) => {
        if (d < dist[i]) dist[i] = d;
      });
    }
  }
  // The blur runs over the corridor's bounding box only, plus its reach.
  const pad = CARVE.edge + 3 * CARVE.blur + 2;
  const c0 = Math.max(0, Math.floor((x0 - pad - g.x0) / g.texel));
  const c1 = Math.min(g.W - 1, Math.ceil((x1 + pad - g.x0) / g.texel));
  const r0 = Math.max(0, Math.floor((z0 - pad - g.z0) / g.texel));
  const r1 = Math.min(g.H - 1, Math.ceil((z1 + pad - g.z0) / g.texel));
  if (c1 < c0 || r1 < r0) return out;
  const bw = c1 - c0 + 1;
  const bh = r1 - r0 + 1;
  const num = new Float32Array(bw * bh);
  const den = new Float32Array(bw * bh);
  for (let r = 0; r < bh; r++) {
    for (let c = 0; c < bw; c++) {
      const i = (r0 + r) * g.W + c0 + c;
      const v = src[i];
      // Only land feeds the refill: the sea would drag a river's mouth under.
      if (v <= 0) continue;
      const w = smooth01(CARVE.src, CARVE.edge, dist[i]);
      num[r * bw + c] = v * w;
      den[r * bw + c] = w;
    }
  }
  const rad = Math.max(1, Math.round(CARVE.blur / g.texel));
  boxBlur(num, bw, bh, rad, 3);
  boxBlur(den, bw, bh, rad, 3);
  for (let r = 0; r < bh; r++) {
    for (let c = 0; c < bw; c++) {
      const i = (r0 + r) * g.W + c0 + c;
      const v = src[i];
      if (v <= 0 || dist[i] >= CARVE.edge) continue;
      const j = r * bw + c;
      if (den[j] < 1e-4) continue;
      const fill = num[j] / den[j];
      const k = 1 - smooth01(CARVE.full, CARVE.edge, dist[i]);
      out[i] = Math.max(LAND_MIN, v + (fill - v) * k);
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// 2. The network
// ---------------------------------------------------------------------------

interface RNode {
  x: number;
  z: number;
  /** 0 none, 1 the sea, 2 a lake. */
  mouth: 0 | 1 | 2;
  edges: number[];
}

interface REdge {
  pts: [number, number][];
  a: number;
  b: number;
  len: number;
  /** Oriented: upstream node, downstream node. */
  up: number;
  down: number;
  /** Upstream length at its downstream end (its own run plus all above it). */
  acc: number;
}

/** One drawn river: a chain of reaches through the main stem. */
interface Stroke {
  edges: number[];
  /** The smoothed centreline, and its arc length. */
  x: number[];
  z: number[];
  s: number[];
  /** Centreline index of each node the stroke passes (node id -> index). */
  at: Map<number, number>;
  kind: 'sea' | 'lake' | 'join' | 'end';
  /** For 'join': the stroke it flows into, and the index there. */
  parent: number;
  joinIdx: number;
  /** For 'sea': the first index past the waterline (the last index when the
   *  line never reaches open water). */
  water: number;
  /** Tributaries: [stroke, index on this one]. */
  tribs: [number, number][];
  /** Upstream length at the stroke's first point (0 at a source). */
  acc0: number;
  // --- the profile, per centreline index
  flow: number[];
  floor: number[];
  hw: number[];
  fp: number[];
  vw: number[];
  amp: number[];
  /** The rendered (meandered) line. */
  rx: number[];
  rz: number[];
  seed: number;
  /** The centreline's bounds. */
  bx0: number;
  bx1: number;
  bz0: number;
  bz1: number;
}

const dist2 = (ax: number, az: number, bx: number, bz: number) => (ax - bx) ** 2 + (az - bz) ** 2;

function polyLen(p: [number, number][]): number {
  let l = 0;
  for (let k = 1; k < p.length; k++) l += Math.hypot(p[k][0] - p[k - 1][0], p[k][1] - p[k - 1][1]);
  return l;
}

/** Nearest point on a polyline's interior: [distance, segment, t, x, z, arc]. */
function nearestOn(p: [number, number][], x: number, z: number): [number, number, number, number, number, number] {
  let best: [number, number, number, number, number, number] = [Infinity, 0, 0, 0, 0, 0];
  let arc = 0;
  for (let k = 1; k < p.length; k++) {
    const [ax, az] = p[k - 1];
    const [bx, bz] = p[k];
    const dx = bx - ax;
    const dz = bz - az;
    const l2 = dx * dx + dz * dz;
    let t = l2 > 1e-12 ? ((x - ax) * dx + (z - az) * dz) / l2 : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const px = ax + dx * t;
    const pz = az + dz * t;
    const d = Math.hypot(x - px, z - pz);
    const sl = Math.sqrt(l2);
    if (d < best[0]) best = [d, k - 1, t, px, pz, arc + sl * t];
    arc += sl;
  }
  return best;
}

function buildNetwork(paths: RawPath[], isSeaNear: (x: number, z: number) => boolean, heightAt: (x: number, z: number) => number) {
  const nodes: RNode[] = [];
  const edges: REdge[] = [];
  const nodeAt = (x: number, z: number): number => {
    for (let i = 0; i < nodes.length; i++) if (dist2(nodes[i].x, nodes[i].z, x, z) < SNAP * SNAP) return i;
    nodes.push({ x, z, mouth: 0, edges: [] });
    return nodes.length - 1;
  };
  const ends: { node: number; type: string }[] = [];
  for (const p of paths) {
    const a = nodeAt(p.pts[0][0], p.pts[0][1]);
    const b = nodeAt(p.pts[p.pts.length - 1][0], p.pts[p.pts.length - 1][1]);
    if (a === b) continue;
    edges.push({ pts: p.pts, a, b, len: polyLen(p.pts), up: a, down: b, acc: 0 });
    ends.push({ node: a, type: p.fromType }, { node: b, type: p.toType });
  }
  for (const e of ends) {
    if (e.type === 'Sea') nodes[e.node].mouth = 1;
    else if (e.type === 'Lake' && nodes[e.node].mouth === 0) nodes[e.node].mouth = 2;
  }
  for (const nd of nodes) if (nd.mouth === 0 && isSeaNear(nd.x, nd.z)) nd.mouth = 1;
  const relink = () => {
    for (const nd of nodes) nd.edges = [];
    edges.forEach((e, i) => {
      nodes[e.a].edges.push(i);
      nodes[e.b].edges.push(i);
    });
  };
  relink();

  // A free end lying on another river's line (not at its ends) joins it
  // there: that river is split at the point, which becomes the confluence.
  for (let ni = 0; ni < nodes.length; ni++) {
    const nd = nodes[ni];
    if (nd.edges.length !== 1 || nd.mouth) continue;
    let best: { e: number; hit: [number, number, number, number, number, number] } | null = null;
    edges.forEach((e, ei) => {
      if (e.a === ni || e.b === ni) return;
      const hit = nearestOn(e.pts, nd.x, nd.z);
      if (hit[0] >= JOIN || hit[5] < SNAP || e.len - hit[5] < SNAP) return;
      if (!best || hit[0] < best.hit[0]) best = { e: ei, hit };
    });
    if (!best) continue;
    const { e: ei, hit } = best as { e: number; hit: [number, number, number, number, number, number] };
    const e = edges[ei];
    const cut: [number, number] = [hit[3], hit[4]];
    const first = e.pts.slice(0, hit[1] + 1).concat([cut]);
    const second = ([cut] as [number, number][]).concat(e.pts.slice(hit[1] + 1));
    nd.x = cut[0];
    nd.z = cut[1];
    const tail = e.b;
    edges[ei] = { pts: first, a: e.a, b: ni, len: polyLen(first), up: e.a, down: ni, acc: 0 };
    edges.push({ pts: second, a: ni, b: tail, len: polyLen(second), up: ni, down: tail, acc: 0 });
    relink();
  }

  // Orientation: every reach runs toward its nearest mouth (Dijkstra by arc
  // length from the mouths); a network with no mouth drains to its lowest
  // node. A reach with both ends equally far keeps the data's direction.
  const dist = new Array<number>(nodes.length).fill(Infinity);
  const done = new Array<boolean>(nodes.length).fill(false);
  const relax = () => {
    for (;;) {
      let u = -1;
      for (let i = 0; i < nodes.length; i++) if (!done[i] && dist[i] < Infinity && (u < 0 || dist[i] < dist[u])) u = i;
      if (u < 0) return;
      done[u] = true;
      for (const ei of nodes[u].edges) {
        const e = edges[ei];
        const v = e.a === u ? e.b : e.a;
        if (dist[u] + e.len < dist[v]) dist[v] = dist[u] + e.len;
      }
    }
  };
  nodes.forEach((nd, i) => {
    if (nd.mouth) dist[i] = 0;
  });
  relax();
  for (;;) {
    let low = -1;
    for (let i = 0; i < nodes.length; i++) {
      if (dist[i] < Infinity) continue;
      if (low < 0 || heightAt(nodes[i].x, nodes[i].z) < heightAt(nodes[low].x, nodes[low].z)) low = i;
    }
    if (low < 0) break;
    dist[low] = 0;
    relax();
  }
  for (const e of edges) {
    if (dist[e.a] > dist[e.b]) {
      e.up = e.a;
      e.down = e.b;
    } else if (dist[e.b] > dist[e.a]) {
      e.up = e.b;
      e.down = e.a;
    }
    if (e.up !== e.a) e.pts = e.pts.slice().reverse();
    // Every reach starts and ends exactly on its nodes, so strokes and
    // tributaries meet at one point.
    e.pts = e.pts.slice();
    e.pts[0] = [nodes[e.up].x, nodes[e.up].z];
    e.pts[e.pts.length - 1] = [nodes[e.down].x, nodes[e.down].z];
  }

  // Upstream length, in topological order (upstream reaches first).
  const order = edges.map((_, i) => i).sort((i, j) => dist[edges[j].up] - dist[edges[i].up] || i - j);
  const accIn = new Array<number>(nodes.length).fill(0);
  for (const ei of order) {
    const e = edges[ei];
    e.acc = accIn[e.up] + e.len;
    accIn[e.down] += e.acc;
  }
  // Each node's main inflow (the largest) runs on into its (first) outflow.
  const mainIn = new Array<number>(nodes.length).fill(-1);
  const mainOut = new Array<number>(nodes.length).fill(-1);
  for (const ei of order) {
    const e = edges[ei];
    const m = mainIn[e.down];
    if (m < 0 || e.acc > edges[m].acc) mainIn[e.down] = ei;
    if (mainOut[e.up] < 0) mainOut[e.up] = ei;
  }
  const next = edges.map((e, ei) => (mainIn[e.down] === ei && !nodes[e.down].mouth ? mainOut[e.down] : -1));
  const hasPrev = new Array<boolean>(edges.length).fill(false);
  for (const nx of next) if (nx >= 0) hasPrev[nx] = true;
  const chains: number[][] = [];
  for (const ei of order) {
    if (hasPrev[ei]) continue;
    const chain = [ei];
    const seen = new Set([ei]);
    for (let c = next[ei]; c >= 0 && !seen.has(c); c = next[c]) {
      chain.push(c);
      seen.add(c);
    }
    chains.push(chain);
  }
  return { nodes, edges, chains, accIn, mainOut };
}

/** Centripetal Catmull-Rom through `v`, sampled about every STEP units; the
 *  index each vertex of `v` lands on is written to `idx`. */
function catmullRom(v: [number, number][], idx: number[], linear = false): { x: number[]; z: number[] } {
  const x: number[] = [];
  const z: number[] = [];
  const m = v.length;
  const P = (i: number): [number, number] => {
    if (i < 0) return [2 * v[0][0] - v[1][0], 2 * v[0][1] - v[1][1]];
    if (i >= m) return [2 * v[m - 1][0] - v[m - 2][0], 2 * v[m - 1][1] - v[m - 2][1]];
    return v[i];
  };
  const kn = (a: [number, number], b: [number, number]) => Math.max(1e-4, Math.sqrt(Math.hypot(b[0] - a[0], b[1] - a[1])));
  for (let i = 0; i < m - 1; i++) {
    idx.push(x.length);
    const p0 = P(i - 1);
    const p1 = v[i];
    const p2 = v[i + 1];
    const p3 = P(i + 2);
    const t1 = kn(p0, p1);
    const t2 = t1 + kn(p1, p2);
    const t3 = t2 + kn(p2, p3);
    const k = Math.max(1, Math.ceil(Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / STEP));
    for (let j = 0; j < k; j++) {
      const t = t1 + ((t2 - t1) * j) / k;
      const out = [0, 0];
      // (linear: on the vertices' own straight segments - a rule-2 river's server-carved line)
      for (let c = 0; c < 2 && linear; c++) out[c] = p1[c] + ((p2[c] - p1[c]) * j) / k;
      for (let c = 0; c < 2 && !linear; c++) {
        const a1 = ((t1 - t) / t1) * p0[c] + (t / t1) * p1[c];
        const a2 = ((t2 - t) / (t2 - t1)) * p1[c] + ((t - t1) / (t2 - t1)) * p2[c];
        const a3 = ((t3 - t) / (t3 - t2)) * p2[c] + ((t - t2) / (t3 - t2)) * p3[c];
        const b1 = ((t2 - t) / t2) * a1 + (t / t2) * a2;
        const b2 = ((t3 - t) / (t3 - t1)) * a2 + ((t - t1) / (t3 - t1)) * a3;
        out[c] = ((t2 - t) / (t2 - t1)) * b1 + ((t - t1) / (t2 - t1)) * b2;
      }
      x.push(out[0]);
      z.push(out[1]);
    }
  }
  idx.push(x.length);
  x.push(v[m - 1][0]);
  z.push(v[m - 1][1]);
  return { x, z };
}

/** A box blur along a profile, radius in samples, two passes, ends clamped.
 *  A monotone profile stays monotone. */
function smoothAlong(a: number[], radius: number, passes = 2): number[] {
  let cur = a.slice();
  const n = a.length;
  const r = Math.max(0, Math.round(radius));
  if (r === 0 || n < 2) return cur;
  for (let p = 0; p < passes; p++) {
    const out = new Array<number>(n);
    let acc = 0;
    for (let k = -r; k <= r; k++) acc += cur[Math.min(n - 1, Math.max(0, k))];
    for (let i = 0; i < n; i++) {
      out[i] = acc / (2 * r + 1);
      acc += cur[Math.min(n - 1, i + r + 1)] - cur[Math.max(0, i - r)];
    }
    cur = out;
  }
  return cur;
}

// ---------------------------------------------------------------------------
// The whole pass
// ---------------------------------------------------------------------------

export function shapeRiverValleys(inp: RiverValleyInput): RiverValleys {
  const { world, grid: g } = inp;
  const src = inp.heights;
  const ms: Record<string, number> = {};
  let last = now();
  const lap = (k: string) => {
    const t = now();
    ms[k] = Math.round(t - last);
    last = t;
  };
  const paths = distinctPaths(world);

  // --- 1. un-carve ------------------------------------------------------
  // (PLAN_RIVERS_I R0 & I-c) only a rule-1 world's heightfield carries the backend trench
  // and needs the client's visual lowland meander pass; rule >= 2 worlds are forged without
  // the trench and already meander geometrically from the backend.
  // Rule >= 2 (rev-4 review #1-#3): the server's heightfield already holds each river's
  // channel, so the client draws THAT ground - no second floor, valley or bed, the water on
  // the very line the server carved (no curve-smoothing, no bend round a pad), mouths only
  // where the route ends at the Sea - and pads never touch the channel.
  const riverCourseRule = world.river_course_rule ?? 1;
  const applyVisualMeander = riverCourseRule < 2;
  const serverGround = !applyVisualMeander;
  const meanderMargin = applyVisualMeander ? MEANDER.amp : 0;
  const h = riverCourseRule < 2 ? uncarve(src, g, paths) : Float32Array.from(src);
  lap('uncarve');

  // --- 2, 3, 5, 6. the network, each stroke's floor, water and meanders ---
  const srcAt = (x: number, z: number) => sampleField(src, g, x, z);
  const landAt = (x: number, z: number) => Math.max(0, sampleField(h, g, x, z));
  const isSeaNear = (x: number, z: number) => {
    let sea = false;
    if (serverGround) return false;
    forDisc(g, x, z, MOUTH_SEA_R, (i) => {
      if (src[i] <= 0) sea = true;
    });
    return sea;
  };
  const net = buildNetwork(paths, isSeaNear, landAt);
  const { nodes, edges } = net;
  const strokes: Stroke[] = net.chains.map((chain) => {
    // the chain's vertices, one copy of each shared node
    const v: [number, number][] = [];
    const nodeVertex: [number, number][] = [];
    chain.forEach((ei, k) => {
      const e = edges[ei];
      if (k === 0) {
        nodeVertex.push([e.up, 0]);
        v.push(e.pts[0]);
      }
      for (let q = 1; q < e.pts.length; q++) {
        const p = e.pts[q];
        const prev = v[v.length - 1];
        if (q < e.pts.length - 1 && dist2(p[0], p[1], prev[0], prev[1]) < 1e-6) continue;
        v.push(p);
      }
      nodeVertex.push([e.down, v.length - 1]);
    });
    const idx: number[] = [];
    const { x, z } = v.length >= 2 ? catmullRom(v, idx, serverGround) : { x: [v[0][0]], z: [v[0][1]] };
    const at = new Map<number, number>();
    for (const [node, vi] of nodeVertex) at.set(node, idx[vi] ?? x.length - 1);
    const endNode = edges[chain[chain.length - 1]].down;
    const nd = nodes[endNode];
    const kind: Stroke['kind'] = nd.mouth === 1 ? 'sea' : nd.mouth === 2 ? 'lake' : net.mainOut[endNode] >= 0 ? 'join' : 'end';
    const first = edges[chain[0]];
    const seed = hashString(`${first.pts[0][0].toFixed(1)},${first.pts[0][1].toFixed(1)}|${nd.x.toFixed(1)},${nd.z.toFixed(1)}`);
    return {
      edges: chain,
      x,
      z,
      s: [],
      at,
      kind,
      parent: -1,
      joinIdx: -1,
      water: x.length - 1,
      tribs: [],
      acc0: 0,
      flow: [],
      floor: [],
      hw: [],
      fp: [],
      vw: [],
      amp: [],
      rx: [],
      rz: [],
      seed,
      bx0: 0,
      bx1: 0,
      bz0: 0,
      bz1: 0,
    };
  });
  // Which stroke carries each reach, so a tributary finds its parent.
  const strokeOf = new Map<number, number>();
  strokes.forEach((st, si) => st.edges.forEach((ei) => strokeOf.set(ei, si)));
  strokes.forEach((st, si) => {
    if (st.kind !== 'join') return;
    const endNode = edges[st.edges[st.edges.length - 1]].down;
    const out = net.mainOut[endNode];
    const pi = strokeOf.get(out);
    if (pi === undefined || pi === si) {
      st.kind = 'end';
      return;
    }
    st.parent = pi;
    st.joinIdx = strokes[pi].at.get(endNode) ?? 0;
    strokes[pi].tribs.push([si, st.joinIdx]);
  });
  // A stroke that begins where another's reach ends (a bifurcation, or a
  // stem cut short by a cycle) starts with that river's flow.
  strokes.forEach((st) => {
    st.acc0 = net.accIn[edges[st.edges[0]].up];
  });

  // A mouth's line runs on to the open sea: past the route's end, toward
  // the nearest sea, until it is MOUTH_RUN.past beyond the waterline.
  for (const st of strokes) {
    if (st.kind !== 'sea') continue;
    const n = st.x.length;
    let lastLand = -1;
    for (let i = 0; i < n; i++) if (srcAt(st.x[i], st.z[i]) > 0) lastLand = i;
    let run = 0;
    for (let i = Math.max(1, lastLand + 1); i < n; i++) run += Math.hypot(st.x[i] - st.x[i - 1], st.z[i] - st.z[i - 1]);
    if (lastLand === n - 1 || run < MOUTH_RUN.past) {
      const k = Math.max(0, n - 4);
      let tx = st.x[n - 1] - st.x[k];
      let tz = st.z[n - 1] - st.z[k];
      const tl = Math.hypot(tx, tz) || 1;
      tx /= tl;
      tz /= tl;
      // toward the nearest sea texel, if one is near
      let bx = 0;
      let bz = 0;
      let bd = Infinity;
      forDisc(g, st.x[n - 1], st.z[n - 1], 8, (i, d, px, pz) => {
        if (src[i] <= 0 && d < bd) {
          bd = d;
          bx = px - st.x[n - 1];
          bz = pz - st.z[n - 1];
        }
      });
      if (bd < Infinity && bd > 1e-6) {
        tx += (1.5 * bx) / bd;
        tz += (1.5 * bz) / bd;
        const l2 = Math.hypot(tx, tz) || 1;
        tx /= l2;
        tz /= l2;
      }
      let px = st.x[n - 1];
      let pz = st.z[n - 1];
      let beyond = srcAt(px, pz) > 0 ? -1 : run;
      for (let k2 = 0; k2 * STEP < MOUTH_RUN.max; k2++) {
        px += tx * STEP;
        pz += tz * STEP;
        st.x.push(px);
        st.z.push(pz);
        if (srcAt(px, pz) > 0) {
          beyond = -1;
          lastLand = st.x.length - 1;
        } else {
          beyond = beyond < 0 ? 0 : beyond + STEP;
          if (beyond >= MOUTH_RUN.past) break;
        }
      }
    }
    st.water = Math.min(st.x.length - 1, lastLand + 1);
  }
  for (const st of strokes) {
    st.s = [0];
    for (let i = 1; i < st.x.length; i++) st.s.push(st.s[i - 1] + Math.hypot(st.x[i] - st.x[i - 1], st.z[i] - st.z[i - 1]));
  }

  // Tributaries before the rivers they feed (bottom-up), and the reverse.
  const upOrder: number[] = [];
  const visit = (si: number, seen: Set<number>) => {
    if (seen.has(si)) return;
    seen.add(si);
    for (const [ti] of strokes[si].tribs) visit(ti, seen);
    upOrder.push(si);
  };
  const seenUp = new Set<number>();
  strokes.forEach((_, si) => visit(si, seenUp));
  const downOrder = upOrder.slice().reverse();
  const perUnit = 1 / STEP;

  // Flow and the floor, bottom-up: a tributary's end feeds its parent.
  const endFlow: number[] = [];
  const endFloor: number[] = [];
  for (const si of upOrder) {
    const st = strokes[si];
    const n = st.x.length;
    const land = st.x.map((x, i) => landAt(x, st.z[i]));
    const landS = smoothAlong(land, 3 * perUnit);
    const joins = st.tribs.slice().sort((a, b) => a[1] - b[1]);
    let jk = 0;
    let extra = 0;
    const flow: number[] = [];
    const floor: number[] = [];
    for (let i = 0; i < n; i++) {
      let inj = Infinity;
      while (jk < joins.length && joins[jk][1] <= i) {
        extra += endFlow[joins[jk][0]];
        inj = Math.min(inj, endFloor[joins[jk][0]]);
        jk++;
      }
      flow.push(st.acc0 + st.s[i] + extra);
      const down = Math.min(1, flow[i] / FLOW_FULL);
      const raw = Math.min(landS[i] - (INCISE.source + (INCISE.full - INCISE.source) * down), inj);
      floor.push(i === 0 ? raw : Math.min(floor[i - 1], raw));
    }
    let f = smoothAlong(floor, 6 * perUnit);
    for (let i = 1; i < n; i++) f[i] = Math.min(f[i], f[i - 1]);
    if (st.kind === 'sea') {
      const sw = st.s[st.water];
      f = f.map((v, i) => Math.min(v, MOUTH_SLOPE * Math.max(0, sw - st.s[i])));
    }
    st.flow = flow;
    st.floor = serverGround ? land : f;   // rule 2: the server's own (monotone) bed
    endFlow[si] = flow[n - 1];
    endFloor[si] = f[n - 1];
  }

  // The places that get a level pad (largest first, a stable order).
  const towns = world.locations
    .filter((l): l is WorldLocation => PAD_R[l.type] != null)
    .map((l) => ({ x: l.x, z: l.y, r: PAD_R[l.type], id: l.id }))
    .sort((a, b) => b.r - a.r || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));

  // Top-down: a tributary comes down to its parent's floor at the
  // confluence; widths, floodplains, valleys and meanders; the rendered line.
  const dm: number[][] = [];
  let maxHw = 0;
  let maxAmp = 0;
  let maxW = 0;
  for (const si of downOrder) {
    const st = strokes[si];
    const n = st.x.length;
    const sEnd = st.s[n - 1];
    if (st.kind === 'join' && !serverGround) {
      const target = strokes[st.parent].floor[st.joinIdx];
      st.floor = st.floor.map((v, i) => Math.min(v, target + JOIN_SLOPE * (sEnd - st.s[i])));
    }
    // distance downstream to the sea
    const toSea = st.s.map((s) => {
      if (st.kind === 'sea') return Math.max(0, st.s[st.water] - s);
      if (st.kind === 'join') {
        const pd = dm[st.parent]?.[st.joinIdx] ?? Infinity;
        return pd + (sEnd - s);
      }
      return Infinity;
    });
    dm[si] = toSea;
    const hw0 = st.flow.map((f) => RIVER_HW.source + (RIVER_HW.full - RIVER_HW.source) * Math.pow(Math.min(1, f / FLOW_FULL), 0.65));
    const sw = st.s[st.water];
    const estLen = ESTUARY.len + ESTUARY.lenK * hw0[st.water];
    const est = st.s.map((s) => (st.kind === 'sea' ? smooth01(sw - estLen, sw, s) : 0));
    st.hw = hw0.map((w, i) => w * (1 + (ESTUARY.flare - 1) * est[i]));
    // the centreline's normals, and the rim: the restored land on both banks
    const nx: number[] = [];
    const nz: number[] = [];
    for (let i = 0; i < n; i++) {
      const a = Math.max(0, i - 2);
      const b = Math.min(n - 1, i + 2);
      const tx = st.x[b] - st.x[a];
      const tz = st.z[b] - st.z[a];
      const tl = Math.hypot(tx, tz) || 1;
      nx.push(-tz / tl);
      nz.push(tx / tl);
    }
    const rim = smoothAlong(
      st.x.map((x, i) => {
        let sum = 0;
        let cnt = 0;
        for (const o of RIM) {
          for (const sg of [-o, o]) {
            const v = sampleField(h, g, x + nx[i] * sg, st.z[i] + nz[i] * sg);
            if (v > 0) {
              sum += v;
              cnt++;
            }
          }
        }
        return cnt > 0 ? sum / cnt : st.floor[i];
      }),
      8 * perUnit,
    );
    const low = st.floor.map((f, i) => (1 - smooth01(LOWLAND.f0, LOWLAND.f1, f)) * (1 - smooth01(LOWLAND.r0, LOWLAND.r1, rim[i])));
    const near = toSea.map((d) => 1 - smooth01(0, SEA_NEAR, d));
    const down = st.flow.map((f) => Math.min(1, f / FLOW_FULL));
    const fp0 = smoothAlong(
      st.hw.map((w, i) => Math.max(w * 1.15 + 0.4, w + low[i] * (FLOOD.base + FLOOD.down * down[i] + FLOOD.sea * near[i]))),
      5 * perUnit,
    );
    // river towns: the floor widens round each to hold its pad
    const fp = fp0.slice();
    let bx0 = Infinity;
    let bx1 = -Infinity;
    let bz0 = Infinity;
    let bz1 = -Infinity;
    for (let i = 0; i < n; i++) {
      bx0 = Math.min(bx0, st.x[i]);
      bx1 = Math.max(bx1, st.x[i]);
      bz0 = Math.min(bz0, st.z[i]);
      bz1 = Math.max(bz1, st.z[i]);
    }
    for (const t of towns) {
      const m = t.r + TOWN_FLOOR.near;
      if (t.x < bx0 - m || t.x > bx1 + m || t.z < bz0 - m || t.z > bz1 + m) continue;
      let i0 = -1;
      let d0 = Infinity;
      for (let i = 0; i < n; i++) {
        const d = Math.hypot(st.x[i] - t.x, st.z[i] - t.z);
        if (d < d0) {
          d0 = d;
          i0 = i;
        }
      }
      if (i0 < 0 || d0 > t.r + TOWN_FLOOR.near) continue;
      // the pad, and the water bending round it (PAD_WATER), on the flat
      const need = d0 + t.r + PAD_WATER.margin + 2 * Math.min(st.hw[i0], PAD_WATER.hw) + TOWN_FLOOR.margin;
      for (let i = 0; i < n; i++) {
        const k = 1 - smooth01(t.r, t.r + TOWN_FLOOR.reach, Math.abs(st.s[i] - st.s[i0]));
        if (k > 0) fp[i] = Math.max(fp[i], need * k);
      }
    }
    st.fp = fp;
    st.bx0 = bx0;
    st.bx1 = bx1;
    st.bz0 = bz0;
    st.bz1 = bz1;
    const vw = st.fp.map((f, i) => {
      const depth = Math.max(0, rim[i] - st.floor[i]);
      const slope = VALLEY.slopeMtn + (VALLEY.slopeLow - VALLEY.slopeMtn) * low[i];
      const wall = Math.min(VALLEY.wallMtn + (VALLEY.wallLow - VALLEY.wallMtn) * low[i], Math.max(3, (1.5 * depth) / slope));
      const base = VALLEY.mtn + (VALLEY.low - VALLEY.mtn) * low[i] + VALLEY.sea * near[i] * low[i];
      return Math.min(VALLEY.max, Math.max(base, f + wall));
    });
    st.vw = smoothAlong(vw, 5 * perUnit);
    // meanders, inside the floodplain the river itself keeps (not a town's)
    // (PLAN_RIVERS_I I-c) skipped under rule >= 2 (backend rivers already meander).
    if (applyVisualMeander) {
      const amp = st.hw.map((w, i) => {
        let a = MEANDER.amp * low[i] * low[i] * Math.min(1, 0.3 + 0.8 * near[i] + 0.3 * down[i]);
        a *= (1 - est[i]) * smooth01(0, 10, st.s[i]);
        if (st.kind === 'join') a *= smooth01(0, 8, sEnd - st.s[i]);
        return Math.max(0, Math.min(a, fp0[i] - w - 0.5));
      });
      st.amp = smoothAlong(amp, 4 * perUnit);
      const ph1 = ((st.seed & 0xffff) / 65536) * Math.PI * 2;
      const ph2 = (((st.seed >>> 16) & 0xffff) / 65536) * Math.PI * 2;
      let phase = ph1;
      st.rx = [];
      st.rz = [];
      for (let i = 0; i < n; i++) {
        if (i > 0) phase += ((st.s[i] - st.s[i - 1]) * Math.PI * 2) / (MEANDER.wave + MEANDER.waveK * hw0[i]);
        const off = st.amp[i] * Math.sin(phase + 1.1 * Math.sin(phase / 3.3 + ph2));
        st.rx.push(st.x[i] + nx[i] * off);
        st.rz.push(st.z[i] + nz[i] * off);
      }
    } else {
      st.amp = new Array<number>(n).fill(0);
      st.rx = st.x.slice();
      st.rz = st.z.slice();
    }
    // Water never covers a pad: held narrow near each, and bent away from it.
    const padsHere = towns.filter((t) => {
      const m = t.r + PAD_WATER.reach + meanderMargin;
      return t.x >= bx0 - m && t.x <= bx1 + m && t.z >= bz0 - m && t.z <= bz1 + m;
    });
    for (const t of padsHere) {
      for (let i = 0; i < n; i++) {
        const d = Math.hypot(st.rx[i] - t.x, st.rz[i] - t.z);
        const cap = Math.max(RIVER_HW.source, Math.min(st.hw[i], PAD_WATER.hw));
        const k = smooth01(t.r + PAD_WATER.margin, t.r + PAD_WATER.reach, d);
        st.hw[i] = Math.min(st.hw[i], cap + (st.hw[i] - cap) * k);
      }
    }
    for (const t of serverGround ? [] : padsHere) {
      let i0 = -1;
      let d0 = Infinity;
      for (let i = 0; i < n; i++) {
        const d = Math.hypot(st.rx[i] - t.x, st.rz[i] - t.z);
        if (d < d0) {
          d0 = d;
          i0 = i;
        }
      }
      const clear = i0 < 0 ? 0 : t.r + PAD_WATER.margin + st.hw[i0];
      if (i0 < 0 || d0 >= clear) continue;
      // where the water lies across its line from the pad; the side it keeps
      // (or, a pad on the line, the lower bank)
      const w = (st.rx[i0] - t.x) * nx[i0] + (st.rz[i0] - t.z) * nz[i0];
      let side = w >= 0 ? 1 : -1;
      if (Math.abs(w) < 0.3 * t.r) {
        const hp = landAt(t.x + nx[i0] * clear, t.z + nz[i0] * clear);
        const hm = landAt(t.x - nx[i0] * clear, t.z - nz[i0] * clear);
        side = hp <= hm ? 1 : -1;
      }
      const shift = side * clear - w;
      for (let i = 0; i < n; i++) {
        const k = 1 - smooth01(0.6 * clear, clear + PAD_WATER.ramp, Math.abs(st.s[i] - st.s[i0]));
        if (k <= 0) continue;
        st.rx[i] += nx[i] * shift * k;
        st.rz[i] += nz[i] * shift * k;
      }
    }
    // ...and whatever a neighbouring pad's bend undid, pushed clear outright
    for (let pass = 0; pass < 2; pass++) {
      for (const t of serverGround ? [] : padsHere) {
        for (let i = 0; i < n; i++) {
          const dx = st.rx[i] - t.x;
          const dz = st.rz[i] - t.z;
          const d = Math.hypot(dx, dz);
          const c = t.r + PAD_WATER.margin + st.hw[i];
          if (d >= c || d < 1e-6) continue;
          st.rx[i] = t.x + (dx * c) / d;
          st.rz[i] = t.z + (dz * c) / d;
        }
      }
    }
    // A tributary's water ends on its parent's water, wherever that swings.
    if (st.kind === 'join') {
      const p = strokes[st.parent];
      const dx = p.rx[st.joinIdx] - p.x[st.joinIdx];
      const dz = p.rz[st.joinIdx] - p.z[st.joinIdx];
      for (let i = 0; i < n; i++) {
        const k = smooth01(sEnd - 10, sEnd, st.s[i]);
        st.rx[i] += dx * k;
        st.rz[i] += dz * k;
      }
    }
    for (let i = 0; i < n; i++) {
      maxHw = Math.max(maxHw, st.hw[i]);
      maxAmp = Math.max(maxAmp, st.amp[i]);
      maxW = Math.max(maxW, st.vw[i]);
    }
  }
  lap('rivers');

  // --- 4. valleys: only ever lower, toward the valley surface -------------
  const out = Float32Array.from(h);
  const VSTRIDE = 3;
  for (const st of serverGround ? [] : strokes) {
    const n = st.x.length;
    for (let i0 = 0; i0 < n - 1; i0 += VSTRIDE) {
      const i1 = Math.min(n - 1, i0 + VSTRIDE);
      const reach = Math.max(st.vw[i0], st.vw[i1]);
      segmentVisit(g, st.x[i0], st.z[i0], st.x[i1], st.z[i1], reach, (i, d, u) => {
        const hv = h[i];
        if (src[i] <= 0) return;
        const floor = st.floor[i0] + (st.floor[i1] - st.floor[i0]) * u;
        if (hv <= floor) return;
        const f = st.fp[i0] + (st.fp[i1] - st.fp[i0]) * u;
        const w = Math.max(f + 1, st.vw[i0] + (st.vw[i1] - st.vw[i0]) * u);
        if (d >= w) return;
        const surf = Math.max(LAND_MIN, floor + (hv - floor) * smooth01(f, w, d));
        if (surf < out[i]) out[i] = surf;
      });
    }
  }
  lap('valleys');

  // --- 7. level pads -----------------------------------------------------
  // (rule 2: never over the server's channel - its bed and first unit of bank)
  const chan = new Uint8Array(serverGround ? g.W * g.H : 0);
  for (const st of serverGround ? strokes : []) {
    for (let i = 0; i + 1 < st.x.length; i++) {
      segmentVisit(g, st.x[i], st.z[i], st.x[i + 1], st.z[i + 1], Math.max(st.hw[i], st.hw[i + 1]) + BED.bank, (k) => (chan[k] = 1));
    }
  }
  const vals: number[] = [];
  for (const p of towns) {
    vals.length = 0;
    forDisc(g, p.x, p.z, p.r, (i) => {
      if (src[i] > 0) vals.push(out[i]);
    });
    if (vals.length === 0) continue;
    vals.sort((a, b) => a - b);
    let target = vals[vals.length >> 1];
    // A pad by the water stands a little above the water's floor: dry land.
    let floorBy = Infinity;
    for (const st of strokes) {
      const m = p.r + maxHw + meanderMargin + PAD_WATER.reach;
      if (p.x < st.bx0 - m || p.x > st.bx1 + m || p.z < st.bz0 - m || p.z > st.bz1 + m) continue;
      for (let i = 0; i < st.rx.length; i++) {
        if (dist2(st.rx[i], st.rz[i], p.x, p.z) < (p.r + PAD_WATER.margin + st.hw[i] + 2) ** 2) floorBy = Math.min(floorBy, st.floor[i]);
      }
    }
    if (floorBy < Infinity) target = Math.max(target, floorBy + PAD_WATER.dry);
    target = Math.max(LAND_MIN, target);
    const feather = Math.max(2.5, PAD_FEATHER * p.r);
    forDisc(g, p.x, p.z, p.r + feather, (i, d) => {
      if (src[i] <= 0 || chan[i]) return;
      const k = 1 - smooth01(p.r, p.r + feather, d);
      out[i] = Math.max(LAND_MIN, out[i] + (target - out[i]) * k);
    });
  }
  lap('pads');

  // --- 5. the bed: the water level a little under its banks --------------
  // (never under a pad: the ground there stays dry land)
  const padMask = new Uint8Array(g.W * g.H);
  for (const p of towns) forDisc(g, p.x, p.z, p.r, (i) => (padMask[i] = 1));
  for (const st of serverGround ? [] : strokes) {
    const n = st.rx.length;
    for (let i0 = 0; i0 < n - 1; i0++) {
      const i1 = i0 + 1;
      const reach = Math.max(st.hw[i0], st.hw[i1]) + BED.bank;
      segmentVisit(g, st.rx[i0], st.rz[i0], st.rx[i1], st.rz[i1], reach, (i, d, u) => {
        if (src[i] <= 0 || padMask[i]) return;
        const hw = st.hw[i0] + (st.hw[i1] - st.hw[i0]) * u;
        const bed = st.floor[i0] + (st.floor[i1] - st.floor[i0]) * u - BED.dip;
        const k = smooth01(hw * 0.6, hw + BED.bank, d);
        const v = Math.max(LAND_MIN, bed * (1 - k) + out[i] * k);
        if (v < out[i]) out[i] = v;
      });
    }
  }
  lap('beds');

  const rivers: RouteRiver[] = strokes.map((st) => ({
    path: st.rx.map((x, i) => [x, st.rz[i]] as [number, number]),
    hw: st.hw.slice(),
  }));
  return {
    heights: out,
    rivers,
    ms,
    stats: {
      strokes: strokes.length,
      mouths: strokes.filter((st) => st.kind === 'sea').length,
      maxHw,
      maxAmp,
      maxW,
    },
  };
}

/** Visit every texel within `reach` of the segment a-b with its distance to
 *  the segment and the segment parameter (0 at a, 1 at b) of its foot. */
function segmentVisit(
  g: FieldGrid,
  ax: number,
  az: number,
  bx: number,
  bz: number,
  reach: number,
  visit: (i: number, d: number, u: number) => void,
): void {
  const dx = bx - ax;
  const dz = bz - az;
  const len2 = dx * dx + dz * dz;
  const t = g.texel;
  const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - reach - g.x0) / t));
  const c1 = Math.min(g.W - 1, Math.ceil((Math.max(ax, bx) + reach - g.x0) / t));
  const r0 = Math.max(0, Math.floor((Math.min(az, bz) - reach - g.z0) / t));
  const r1 = Math.min(g.H - 1, Math.ceil((Math.max(az, bz) + reach - g.z0) / t));
  const r2 = reach * reach;
  for (let r = r0; r <= r1; r++) {
    const pz = g.z0 + r * t;
    const row = r * g.W;
    for (let c = c0; c <= c1; c++) {
      const px = g.x0 + c * t;
      let s = len2 > 1e-12 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
      s = s < 0 ? 0 : s > 1 ? 1 : s;
      const ex = px - (ax + dx * s);
      const ez = pz - (az + dz * s);
      const d2 = ex * ex + ez * ez;
      if (d2 <= r2) visit(row + c, Math.sqrt(d2), s);
    }
  }
}
