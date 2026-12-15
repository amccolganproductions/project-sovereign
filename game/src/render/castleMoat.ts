import {
  Color3,
  DynamicTexture,
  FresnelParameters,
  type Material,
  Mesh,
  type Scene,
  StandardMaterial,
  Texture,
  VertexData,
} from '@babylonjs/core';
import type { LayoutMoat, SettlementLayout } from '../net/BackendAPI';
import type { Heightfield } from '../world/Heightfield';
import { type AtmosState, atmosphereOf } from './atmosphere';
import { rectDistance } from './settlementGround';
import { selfHealMips } from './textureHeal';

/**
 * A CASTLE'S MOAT — water that reads as water, out beyond the curtain.
 *
 * The user, 2026-09-25, of Far Mere Keep: "there is a grey/blue rectangle
 * around the castle … it's a plain solid colour, it doesn't look much like
 * water … I think the moat should really be outside the castle walls". It
 * was four opaque boxes round the KEEP, laid a hand's breadth proud of the
 * grass. The backend now serves the moat as a STROKE out beyond the curtain
 * (db/castle_moat.py: `layout.moat` — a closed centreline and a width, less
 * dry banks round any outbuilding in the way), and this module draws it:
 *
 * - THE GROUND IS DUG. `carveMoat` lowers the heightfield along the stroke:
 *   the grass rounds over at the lip, a sloped earth bank runs down to a bed
 *   a metre under grade. Heights follow the stroke's SIGNED DISTANCE, which
 *   is linear across a straight bank, so the terrain's triangles carry the
 *   shoreline straight on a diagonal too. Both tiers dig the same trench
 *   (SettlementTier, and the interior's castle backdrop).
 * - THE WATER FLOATS IN IT, recessed MOAT.water below grade: a flat grid
 *   over the band, wider than the water, the terrain hiding every part of it
 *   the bank stands above. Its vertex colour darkens toward the bank.
 * - ONE SHARED MATERIAL per scene (`moatWater`): the sea's family of blue
 *   in the vertex colour, a 256² tileable ripple normal map painted once into
 *   a DynamicTexture (trilinear mips, healed like the kit's own textures)
 *   and scrolled slowly on the flags' wind, a fresnel sheen of the sky's own
 *   horizon and zenith (emissiveFresnelParameters) that greys under cloud as
 *   the atmosphere does, and a little alpha so the dug bed darkens it. No
 *   render target, no reflection, no refraction, no new pipeline: position,
 *   normal, uv and colour — four vertex buffers. After dark the sheen goes
 *   to a faint glint of the night sky and the water is dark.
 *
 * `moatSdf` is the one reading of the stroke — the carve, the water, the
 * ground field's mud and the dressing's clearances all ask it, and the
 * backend's shapely geometry (castle_moat.water_shape) is the same shape.
 */

/** The trench and the water, metres. */
export const MOAT = {
  /** The bed's depth under grade. */
  depth: 1.05,
  /** The water's surface under grade. */
  water: 0.42,
  /** How far inside the water band the bank reaches the bed. */
  bank: 2.3,
  /** How far OUTSIDE the band the grass begins to round over the lip. The
   *  bank was 2.1 m from lip to bed (0.4 + 1.7): a cut a metre deep at a
   *  slope the terrain's metre grid drew as a hard brown step, and against
   *  a curtain's foot as a ledge (player, 2026-10-18). 3.2 m now, a soft
   *  slope; the waterline stays where it was, ~0.5 m into the band. */
  lip: 0.9,
  /** The water grid's cell. */
  cell: 1.25,
} as const;

/** (PLAN_CT2 T10) A town's FULL wet moat (carveMoat's `full`), metres: the waterline this far into the band all
 *  round, the bed this far under the water (backend castle_moat.MOAT_DEPTH), reached this far past the waterline. */
export const FULL_MOAT = { edge: 0.5, depth: 1.5, run: 1.8 } as const;

/** (PLAN_CT2 T11) A weir between two pounds, metres: its stone sill this thick along the moat, its crest this far under
 *  the upper pound's water (which spills over it), and the earth shoulders past its foot falling to the lower pound's
 *  banks over this run. */
export const WEIR = { thick: 1.6, sill: 0.05, shoulder: 2.5 } as const;

/** (E2 moat, the user 11-19: "the water will taper ... pretty shallow before it becomes dry") A partly wet estate moat
 *  (`moat.dig_max`): its floor rises out of the water over this run along the ring to each dry pound (backend
 *  town_castle.ESTATE_SHORE_M); past the join the dry ditch, never dug under the water beside it (no dam holds it). */
export const ESTATE_SHORE = 8;
/** ... the floor this far over the water at the join (backend ESTATE_SHORE_LIFT_M), so the shoreline lies 2 m short of
 *  it, past the water's clip (a 1.25 m cell, 1.77 m on a diagonal: review 11-19). */
const ESTATE_SHORE_LIFT = 0.5;

/** (T11) A pounded moat's levels at (x, z), by the ring's nearest point: its pound's water (`level`), the level its
 *  banks are dug to (`bank`: the upper pound's on a weir and eased down its shoulders), and the sheet's (`sheet`: the
 *  upper water on to the sill's downstream face, so the next cell falls as the spill). Null for one level. */
export function moatPounds(sh: MoatShape): ((x: number, z: number) => { level: number; bank: number; sheet: number; dry: boolean; join: number }) | null {
  const ps = sh.moat.pounds;
  const ws = sh.moat.weirs ?? [];
  if (sh.dry || sh.open || !ps || ps.length < 2) return null;
  const s = sh.segs;
  const cum = new Float64Array(sh.n + 1);
  for (let i = 0; i < sh.n; i++) cum[i + 1] = cum[i] + Math.hypot(s[i * 4 + 2] - s[i * 4], s[i * 4 + 3] - s[i * 4 + 1]);
  const L = cum[sh.n];
  const inArc = (t: number, a: number, b: number) => (a < b ? t >= a && t < b : t >= a || t < b);
  // (E2 moat) where a dry pound meets the water: `join` the ring's distance to the nearest of a pound's OWN ends on a
  // dry pound (Infinity: none; never across a weir, review 11-19)
  const n = ps.length;
  const joins = ps.map((p, k) => (p.dry ? [] : [...(ps[(k + n - 1) % n].dry ? [p.t[0]] : []), ...(ps[(k + 1) % n].dry ? [p.t[1]] : [])]));
  return (x, z) => {
    let d2 = Infinity;
    let t = 0;
    for (let i = 0; i < sh.n; i++) {
      const ax = s[i * 4];
      const az = s[i * 4 + 1];
      const ex = s[i * 4 + 2] - ax;
      const ez = s[i * 4 + 3] - az;
      const l2 = ex * ex + ez * ez || 1e-12;
      const u = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / l2));
      const dd = (x - ax - ex * u) ** 2 + (z - az - ez * u) ** 2;
      if (dd < d2) {
        d2 = dd;
        t = cum[i] + u * (cum[i + 1] - cum[i]);
      }
    }
    const k = Math.max(0, ps.findIndex((p) => inArc(t, p.t[0], p.t[1])));
    const pd = ps[k];
    const level = pd.level;
    let join = Infinity;
    for (const j of joins[k]) join = Math.min(join, Math.abs(t - j), L - Math.abs(t - j));
    let bank = level;
    let sheet = level;
    for (const w of ws) {
      // along the ring from the weir, toward its lower pound
      let d = t - w.t;
      if (d > L / 2) d -= L;
      if (d < -L / 2) d += L;
      d *= w.flow;
      if (d < 0 || d > WEIR.thick / 2 + WEIR.shoulder) continue;
      if (d <= WEIR.thick / 2) sheet = w.upper;
      bank = Math.max(bank, w.upper + (level - w.upper) * smooth((d - WEIR.thick / 2) / WEIR.shoulder));
    }
    return { level, bank, sheet, dry: !!pd.dry, join };
  };
}

/** A DRY ditch (`wet: false`, castle_moat._ditch): a rock-cut trench, no
 *  water. Its sides drop steeply from a short rounded lip to a flat floor:
 *  the terrain itself, painted as cut rock by the ground shader where it
 *  stands steep (settlementGround), trodden earth on the floor. */
export const DITCH = {
  /** The floor's depth under grade (backend castle_moat.DITCH_DEPTH), less
   *  in a narrow ditch (never deeper than 0.6 x its width). */
  depth: 3.0,
  /** Outside the band, where the grass starts to round over. */
  lip: 0.6,
  /** Where the rock face begins (stroke value): just outside the band. */
  top: -0.2,
  /** How far into the band the face reaches the floor (capped at 0.7 x half). */
  scarp: 1.9,
} as const;

/** The deck of a bridge over the moat, over grade (settlementBuildings). */
export const BRIDGE_DECK_TOP = 0.14;

export interface MoatShape {
  moat: LayoutMoat;
  half: number;
  /** A dry ditch (moat.wet === false): dug, faced in rock, no water. */
  dry: boolean;
  /** An open line (moat.closed === false): n segments over n + 1 points,
   *  no closing chord, no inside. */
  open: boolean;
  /** The trench's floor under grade, and (dry) the stroke value where the
   *  rock face meets the floor. */
  depth: number;
  scarp: number;
  /** The centreline's points (x, z pairs) and its segments: ax, az, bx, bz
   *  per segment. */
  pts: Float64Array;
  segs: Float64Array;
  n: number;
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
  /** (E2b) A flowing cut's waters (the layout's river and streams): the cut leaves their channels alone. */
  streams?: { line: [number, number][]; width: number }[];
}

/** Does this layout's served heightmap already carry its building benches
 *  (castle_site.scene_ground, PLAN_T T2: the REAL ground, each building on
 *  its own bench)? Then the client levels no lot of its own and seats each
 *  block on the ground under it. An older cache serves no `benches`. */
export function servedBenches(layout: SettlementLayout | null | undefined): boolean {
  return layout?.kind === 'castle_grounds' && Array.isArray(layout.terrace?.benches);
}

/** A wet moat's water level: the served `grade` (castle_moat: the lowest
 *  bank less MOAT_DEPTH, world metres) when the scene stands on the served
 *  benched ground (`benched`: the settlement tier's call, never the layout's
 *  alone — a flat backdrop has the benches but not the ground), else
 *  `ground` (the keep's) less MOAT.water as ever. */
export function moatLevel(sh: MoatShape, benched: boolean, ground: number): number {
  const g = sh.moat.grade;
  return !sh.dry && benched && typeof g === 'number' && Number.isFinite(g) ? g : ground - MOAT.water;
}

/** The served moat of a layout as a shape to query, or null. */
export function moatShape(layout: SettlementLayout | null | undefined): MoatShape | null {
  const m = layout?.moat;
  // An open ditch (closed: false) is served as 2+ points and draws n - 1
  // segments: closing it drew a chord of trench (water, before) straight
  // across the castle (diff reviews 11-16). A ring needs 3.
  const open = m?.closed === false;
  if (!m || !Array.isArray(m.line) || m.line.length < (open ? 2 : 3) || !(m.width > 0)) return null;
  const np = m.line.length;
  const n = open ? np - 1 : np;
  const segs = new Float64Array(n * 4);
  const pts = new Float64Array(np * 2);
  let minX = Infinity;
  let maxX = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;
  for (let i = 0; i < np; i++) {
    const [ax, az] = m.line[i];
    pts[i * 2] = ax;
    pts[i * 2 + 1] = az;
    if (i < n) {
      const [bx, bz] = m.line[(i + 1) % np];
      segs.set([ax, az, bx, bz], i * 4);
    }
    minX = Math.min(minX, ax);
    maxX = Math.max(maxX, ax);
    minZ = Math.min(minZ, az);
    maxZ = Math.max(maxZ, az);
  }
  const half = m.width / 2;
  const dry = m.wet === false;
  const depth = dry ? Math.min(DITCH.depth, 0.6 * m.width) : MOAT.depth;
  const scarp = dry ? Math.min(DITCH.scarp, 0.7 * half) : MOAT.bank;
  const streams = m.flowing && !dry
    ? [...(layout?.water?.river ? [layout.water.river] : []), ...(layout?.water?.streams ?? [])].filter((l) => l.line.length > 1) : undefined;
  return { moat: m, half, dry, open, depth, scarp, pts, segs, n, minX: minX - half, maxX: maxX + half, minZ: minZ - half, maxZ: maxZ + half, streams };
}

/** (x, z) -> metres along the stroke's centreline of its nearest point (t, as `pounds`); `cum` the metres at each
 *  point of the line (the last its length). */
function alongLine(sh: MoatShape): { at: (x: number, z: number) => number; cum: Float64Array } {
  const s = sh.segs;
  const cum = new Float64Array(sh.n + 1);
  for (let i = 0; i < sh.n; i++) cum[i + 1] = cum[i] + Math.hypot(s[i * 4 + 2] - s[i * 4], s[i * 4 + 3] - s[i * 4 + 1]);
  const at = (x: number, z: number): number => {
    let d2 = Infinity;
    let t = 0;
    for (let i = 0; i < sh.n; i++) {
      const [ax, az, ex, ez] = [s[i * 4], s[i * 4 + 1], s[i * 4 + 2] - s[i * 4], s[i * 4 + 3] - s[i * 4 + 1]];
      const u = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / (ex * ex + ez * ez || 1e-12)));
      const dd = (x - ax - ex * u) ** 2 + (z - az - ez * u) ** 2;
      if (dd < d2) [d2, t] = [dd, cum[i] + u * (cum[i + 1] - cum[i])];
    }
    return t;
  };
  return { at, cum };
}

/** (E2b-fix) How far a closed ring's arcs over a stream (`stream_arcs`) ease the dig in, metres along the ring. */
const ARC_EASE = 6;

/** (E2b-fix, `moat.stream_arcs`) (x, z) -> metres along the ring from its nearest stream arc (0 inside one: the
 *  stream's own channel is the moat there, never dug nor watered); null without arcs. */
export function moatStreamArc(sh: MoatShape): ((x: number, z: number) => number) | null {
  const arcs = sh.moat.stream_arcs;
  if (sh.open || !arcs?.length) return null;
  const { at, cum } = alongLine(sh);
  const L = cum[sh.n];
  return (x, z) => {
    const t = at(x, z);
    let best = Infinity;
    for (const [a, b] of arcs) {
      if (a < b ? t >= a && t <= b : t >= a || t <= b) return 0;
      for (const e of [a, b]) best = Math.min(best, Math.abs(t - e), L - Math.abs(t - e));
    }
    return best;
  };
}

/** (E2b, `moat.flowing`) A flowing cut's water: `level` the surface at (x, z) (its served `levels` by arc length, a
 *  sloping surface as a river's), `off` metres off the water's edge of the stream or river its ends open into
 *  (negative inside its channel; `ends`: none by the water's own ends). Null for any other moat. */
export function moatFlow(sh: MoatShape): {
  level: (x: number, z: number) => number; off: (x: number, z: number, ends?: boolean) => number;
} | null {
  const lv = sh.moat.levels;
  if (!sh.moat.flowing || !sh.open || sh.dry || !lv || lv.length !== sh.n + 1) return null;
  const { at, cum } = alongLine(sh);
  const ws = (sh.streams ?? []).map((w) => {
    const c = [0];
    for (let i = 1; i < w.line.length; i++) c.push(c[i - 1] + Math.hypot(w.line[i][0] - w.line[i - 1][0], w.line[i][1] - w.line[i - 1][1]));
    return { ...w, c };
  });
  return {
    level: (x, z) => {
      const t = at(x, z);
      let i = 0;
      while (i < sh.n - 1 && cum[i + 1] < t) i++;
      const k = cum[i + 1] > cum[i] ? (t - cum[i]) / (cum[i + 1] - cum[i]) : 0;
      return lv[i] + (lv[i + 1] - lv[i]) * Math.max(0, Math.min(1, k));
    },
    off: (x, z, ends = false) => {
      let o = Infinity;
      for (const w of ws) {
        for (let i = 0; i + 1 < w.line.length; i++) {
          const [[ax, az], [bx, bz]] = [w.line[i], w.line[i + 1]];
          const [ex, ez] = [bx - ax, bz - az];
          const u = Math.max(0, Math.min(1, ((x - ax) * ex + (z - az) * ez) / (ex * ex + ez * ez || 1e-12)));
          // (by the water's own end - a fen channel the cut closes - its channel is the cut's: watered by the cut
          // (`ends`), dug to the stream's own depth at most, so its centreline still reads the stream's level)
          const s = w.c[i] + u * (w.c[i + 1] - w.c[i]);
          const end = s < w.width || s > w.c[w.c.length - 1] - w.width;
          if (end && ends) continue;
          const d = Math.hypot(x - ax - ex * u, z - az - ez * u) - w.width / 2;
          o = Math.min(o, end ? Math.max(0.5, d) : d);
        }
      }
      return o;
    },
  };
}

function insideLine(sh: MoatShape, x: number, z: number): boolean {
  if (sh.open) return false; // an open line has no inside
  let inside = false;
  const s = sh.segs;
  for (let i = 0; i < sh.n; i++) {
    const ax = s[i * 4];
    const az = s[i * 4 + 1];
    const bx = s[i * 4 + 2];
    const bz = s[i * 4 + 3];
    if (az > z !== bz > z && x < ax + ((z - az) * (bx - ax)) / (bz - az || 1e-12)) inside = !inside;
  }
  return inside;
}

/** The stroke's value from a centreline distance: min(band, max(outside the
 *  cuts, in the channel)) — castle_moat.water_shape, point for point. */
function composeSdf(sh: MoatShape, x: number, z: number, dc: number): number {
  const band = sh.half - dc;
  const cuts = sh.moat.cuts;
  if (!cuts || cuts.length === 0) return band;
  let c = Infinity;
  for (const q of cuts) c = Math.min(c, rectDistance(q, x, z) - q.r);
  if (c >= band) return band;
  const ch = sh.moat.channel ?? 0;
  let chan = -Infinity;
  if (ch > 0 && band > 0 && insideLine(sh, x, z)) chan = ch - band;
  return Math.min(band, Math.max(c, chan));
}

/** Metres INTO the water at (x, z): positive in the water, negative on dry
 *  ground (its distance from the nearest lip). Brute force over the line —
 *  for the odd point (a door spur, a tree). */
/** Is (x, z) inside the moat's closed centreline — the castle's side of
 *  the water? */
export function moatInside(sh: MoatShape, x: number, z: number): boolean {
  return insideLine(sh, x, z);
}

export function moatSdf(sh: MoatShape, x: number, z: number): number {
  if (x < sh.minX - 20 || x > sh.maxX + 20 || z < sh.minZ - 20 || z > sh.maxZ + 20) return -20;
  let d2 = Infinity;
  const s = sh.segs;
  for (let i = 0; i < sh.n; i++) {
    const ax = s[i * 4];
    const az = s[i * 4 + 1];
    const ex = s[i * 4 + 2] - ax;
    const ez = s[i * 4 + 3] - az;
    const l2 = ex * ex + ez * ez || 1e-12;
    let t = ((x - ax) * ex + (z - az) * ez) / l2;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const qx = x - (ax + ex * t);
    const qz = z - (az + ez * t);
    const dd = qx * qx + qz * qz;
    if (dd < d2) d2 = dd;
  }
  return composeSdf(sh, x, z, Math.sqrt(d2));
}

/**
 * The stroke rasterised over a grid (cell (i, j) centred on x0 + i * step,
 * z0 + j * step): each segment writes its distance into the cells within
 * `reach` of the water, then each written cell composes its value. Cells
 * farther than `reach` from the water read -reach. Cheap enough for the
 * ground field's quarter-metre texels: only the band's own cells are touched.
 */
export function moatGrid(sh: MoatShape, x0: number, z0: number, step: number, W: number, H: number, reach: number): Float32Array {
  const dc = new Float32Array(W * H).fill(Infinity);
  const R = sh.half + reach;
  const s = sh.segs;
  const col = (x: number) => Math.max(0, Math.min(W - 1, Math.floor((x - x0) / step + 0.5)));
  const row = (z: number) => Math.max(0, Math.min(H - 1, Math.floor((z - z0) / step + 0.5)));
  for (let i = 0; i < sh.n; i++) {
    const ax = s[i * 4];
    const az = s[i * 4 + 1];
    const bx = s[i * 4 + 2];
    const bz = s[i * 4 + 3];
    const ex = bx - ax;
    const ez = bz - az;
    const l2 = ex * ex + ez * ez || 1e-12;
    const c0 = col(Math.min(ax, bx) - R);
    const c1 = col(Math.max(ax, bx) + R);
    const r0 = row(Math.min(az, bz) - R);
    const r1 = row(Math.max(az, bz) + R);
    for (let r = r0; r <= r1; r++) {
      const pz = z0 + r * step;
      const base = r * W;
      for (let c = c0; c <= c1; c++) {
        const px = x0 + c * step;
        let t = ((px - ax) * ex + (pz - az) * ez) / l2;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        const qx = px - (ax + ex * t);
        const qz = pz - (az + ez * t);
        const d = Math.sqrt(qx * qx + qz * qz);
        if (d < dc[base + c]) dc[base + c] = d;
      }
    }
  }
  const out = new Float32Array(W * H).fill(-reach);
  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) {
      const i = r * W + c;
      const d = dc[i];
      if (d > R) continue;
      const v = composeSdf(sh, x0 + c * step, z0 + r * step, d);
      out[i] = v < -reach ? -reach : v;
    }
  }
  return out;
}

const smooth = (t: number) => (t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t));

/** How far under grade the dug ground lies at stroke value `s`. A dry
 *  ditch (`sh` given and dry) rounds over a short lip and drops straight
 *  (linear, so the rock face laid over it lies on the ground) to its floor. */
export function moatDepthAt(s: number, sh?: MoatShape | null): number {
  if (sh?.dry) {
    if (s <= -DITCH.lip) return 0;
    const brim = 0.15;
    if (s < DITCH.top) return brim * smooth((s + DITCH.lip) / (DITCH.lip + DITCH.top));
    return brim + (sh.depth - brim) * Math.min(1, (s - DITCH.top) / (sh.scarp - DITCH.top));
  }
  if (s <= -MOAT.lip) return 0;
  return MOAT.depth * smooth((s + MOAT.lip) / (MOAT.bank + MOAT.lip));
}

/**
 * Dig the moat into a heightfield (one sample per world metre, as every
 * tier's heightfield is): each sample the stroke reaches is lowered by
 * `moatDepthAt`. `origin` is where the layout's (0, 0) lies in the field.
 */
export function carveMoat(
  hf: Heightfield, sh: MoatShape | null, origin: [number, number] = [0, 0], level?: number, full = false,
): void {
  if (!sh) return;
  const g = moatGrid(sh, -origin[0], -origin[1], 1, hf.width, hf.height, Math.max(MOAT.lip, DITCH.lip) + 0.5);
  const data = hf.data;
  // A wet moat on REAL ground with a served water `level`: the bed lies as
  // deep under the water all round, so the profile is stretched where the
  // bank stands high (the lip natural, a steeper scarp) — never a trench
  // whose bed stands over the water on the high side.
  const bed = level === undefined || sh.dry ? null : level - (MOAT.depth - MOAT.water);
  // (PLAN_CT2 T10; ct05 "a deep dry trench with a thin strip of water", the user four times: "No water in the
  // moat?") A town's FULL moat (`full`: town_castle._full serves its level FULL_MOAT.freeboard under the low bank):
  // the stretched profile above put the waterline where the bank's own slope met it, so where the bank stood
  // metres over the water (a ring falling 3 m) the water was a strip down the middle of a trench. Here the bank
  // falls from its own ground at the lip to the water at FULL_MOAT.edge into the band, however high it stands (a
  // steeper face where it is higher, the lip where it always was), and under the water a bed FULL_MOAT.depth down.
  const fullBed = full && bed !== null && level !== undefined;
  // (T11) a moat held in pounds (served at its own level): each sample dug to its pound's water, its shoulders by a weir
  const pounds = fullBed && level === sh.moat.grade ? moatPounds(sh) : null;
  // (E2 moat) an estate's: its cut at most dig_max under the ground, its dry pounds dug as the dry ditch
  const dm = sh.moat.dig_max;
  const ditch = dm !== undefined
    ? { ...sh, dry: true, depth: Math.min(DITCH.depth, 0.6 * sh.moat.width), scarp: Math.min(DITCH.scarp, 0.7 * sh.half) } : null;
  // (E2b-fix) a ring's stretch over a stream is the stream's channel: not dug, the cut eased in over ARC_EASE either side
  const arc = moatStreamArc(sh);
  // (E2b) a flowing cut: its water falling along it; its mouths open into the stream, whose channel is left whole
  const flow = fullBed ? moatFlow(sh) : null;
  let dug = 0;
  for (let i = 0; i < g.length; i++) {
    const d = moatDepthAt(g[i], sh);
    if (d > 0) {
      const [x, z] = [(i % hf.width) - origin[0], Math.floor(i / hf.width) - origin[1]];
      const ease = arc ? smooth(arc(x, z) / ARC_EASE) : 1;
      if (ease <= 0) continue;
      const off = flow ? flow.off(x, z) : Infinity;
      if (off < 0.5) continue;
      const h0 = data[i];
      if (fullBed) {
        const s = g[i];
        const h = data[i];
        const p = pounds ? pounds(x, z) : null;
        const lv = flow ? flow.level(x, z) : p ? p.bank : level!;
        if (p?.dry && ditch) {
          // the dry ditch; no dam holds the water, so never dug under it: its floor no lower than the water beside it
          data[i] = Math.min(h, Math.max(h - moatDepthAt(s, ditch), p.level + ESTATE_SHORE_LIFT));
        } else {
          const t = s < FULL_MOAT.edge
            ? h - Math.max(0, h - lv) * smooth((s + MOAT.lip) / (FULL_MOAT.edge + MOAT.lip))
            : lv - FULL_MOAT.depth * smooth((s - FULL_MOAT.edge) / FULL_MOAT.run);
          // (E2 moat) never deeper than dig_max under the ground, and the shore rising to each dry pound
          // (E6 look: a shore, never a ramp - shallower by the banks than down the middle, so the waterline curves in a
          // tongue toward the dry pound rather than lying straight across the cut)
          const jn = p ? p.join * (0.35 + 0.65 * Math.min(1, Math.max(0, s / sh.half))) : Infinity;
          const shore = p && dm !== undefined ? lv + ESTATE_SHORE_LIFT - (FULL_MOAT.depth + ESTATE_SHORE_LIFT) * Math.min(1, jn / ESTATE_SHORE) : -Infinity;
          // (E2b) a flowing cut's floor rising to the stream's own depth (its drawn water 0.3 m over its bed) at its mouth
          const mouth = off < 4 ? lv - 0.3 - (FULL_MOAT.depth - 0.3) * smooth((off - 0.5) / 3.5) : -Infinity;
          data[i] = Math.min(h, dm === undefined ? Math.max(t, mouth) : Math.max(t, h - dm, shore, mouth));
        }
      } else data[i] -= bed === null ? d : (d / MOAT.depth) * Math.max(MOAT.depth, data[i] - bed);
      if (ease < 1) data[i] = h0 - (h0 - data[i]) * ease;
      dug++;
    }
  }
  console.info(`[moat] ${sh.moat.source} ${sh.dry ? 'dry ' : ''}${sh.open ? 'open ' : ''}moat dug: ${dug} samples, ${sh.moat.width.toFixed(1)} m wide, ${sh.moat.cuts.length} dry banks, ${sh.moat.bridges.length} bridge(s)`);
}

/** A leat's channel (carveLeat), metres about its water: the bed under it (deep enough that wild's water reads it as
 *  water, not a wet sheen), the flat bank (a towpath's width) over it, and the slopes past the bank: a cut's (1:1)
 *  and an embankment's (1:2). */
export const LEAT = { bed: 0.8, crest: 0.3, towpath: 1.0, cut: 1.0, fill: 0.5, reach: 9 } as const;

/**
 * Dig a LEAT into a heightfield (PLAN_CT2 C1; one sample a metre, (0, 0) the layout's origin): a narrow channel
 * along the open line `sh`, its bed LEAT.bed under the water `levelAt` gives there (a feed falls along its length),
 * its sides rising to a flat bank LEAT.crest over the water, past that the ground's own: cut down to it where the
 * ground stands higher, and BANKED up to it where the ground falls below the water (a leat runs on an embankment
 * there, never a sheet of water over the fields) as far as `bank` allows. `bank(x, z)`: null leaves the sample (the
 * moat's own water, a stream's, a street's culvert), else how much of the embankment stands there, 0 (only dug: by
 * the moat's lip and the stream's bank, no dam) to 1, eased between so a bank never ends in a step.
 */
export function carveLeat(
  hf: Heightfield, sh: MoatShape, levelAt: (x: number, z: number) => number, bank: (x: number, z: number) => number | null,
): void {
  const g = moatGrid(sh, 0, 0, 1, hf.width, hf.height, LEAT.reach);
  const data = hf.data;
  const half = sh.half;
  let dug = 0;
  let banked = 0;
  for (let i = 0; i < g.length; i++) {
    if (g[i] <= -LEAT.reach) continue;
    const x = i % hf.width;
    const z = Math.floor(i / hf.width);
    const k = bank(x, z);
    if (k === null) continue;
    const d = half - g[i];
    const L = levelAt(x, z);
    const h0 = data[i];
    const off = Math.max(0, d - half - LEAT.towpath);
    // the made ground (the channel's bed and sides, the bank and its slope): where it stands over the ground, only k
    // of it; where under, dug (the bank's cut slope past the towpath)
    const made = d < half ? L - LEAT.bed + (LEAT.bed + LEAT.crest) * smooth((d - 0.35 * half) / (0.65 * half)) : L + LEAT.crest - off * LEAT.fill;
    const cut = d < half ? made : L + LEAT.crest + off * LEAT.cut;
    const h = made > h0 ? h0 + (made - h0) * k : Math.min(h0, cut);
    if (h < h0 - 1e-3) dug++;
    else if (h > h0 + 1e-3) banked++;
    data[i] = h;
  }
  console.info(`[moat] leat dug: ${dug} samples dug, ${banked} banked, ${sh.moat.width.toFixed(1)} m wide, ${sh.moat.bridges.length} culvert(s)`);
}

/** The terrain's segments for a layout: a moated castle's ground is meshed
 *  finer (its banks are the moat's whole shape), everything else as ever. */
export function terrainSegments(layout: SettlementLayout): number {
  const size = layout.size;
  const base = Math.min(320, Math.max(96, Math.round(size / 4)));
  if (!moatShape(layout)) return base;
  // A vertex on every heightfield sample (one a metre, the field `size + 1`
  // samples across where the tiers make it so): a grid of 1.3 m cells
  // resampled the carved bank between samples, and the curved shoreline
  // came out in saw-teeth.
  return Math.min(320, Math.max(base, Math.ceil(size) + 1));
}

/** A bridge deck's top where (x, z) stands on one of the moat's bridges
 *  (walking the king's road over the water), else null. `grade` is the
 *  ground's level (the water's rim) — or, on real ground, `endAt` gives the
 *  ground under each end (the field before the dig): the deck runs straight
 *  from bank to bank, seated on both. */
export function bridgeDeckAt(
  sh: MoatShape | null, grade: number, endAt?: (x: number, z: number) => number,
): (x: number, z: number) => number | null {
  if (!sh || !sh.moat.bridges.length) return () => null;
  const spans = sh.moat.bridges.map((b) => {
    const dx = b.x2 - b.x1;
    const dz = b.z2 - b.z1;
    const len = Math.hypot(dx, dz) || 1;
    const y1 = endAt ? endAt(b.x1, b.z1) : grade;
    const y2 = endAt ? endAt(b.x2, b.z2) : grade;
    return { x: b.x1, z: b.z1, ux: dx / len, uz: dz / len, len, hw: b.w / 2, y1, rise: (y2 - y1) / len };
  });
  return (x, z) => {
    for (const b of spans) {
      const t = (x - b.x) * b.ux + (z - b.z) * b.uz;
      if (t < 0 || t > b.len) continue;
      if (Math.abs(-(x - b.x) * b.uz + (z - b.z) * b.ux) > b.hw) continue;
      return b.y1 + b.rise * t + BRIDGE_DECK_TOP;
    }
    return null;
  };
}

/**
 * A WALK KEEPS OUT OF THE MOAT (FIX1 C3): nobody wades the water or climbs
 * down one side of a ditch and up the other — they cross on a bridge. The
 * road router follows roads where they help and beelines where they don't,
 * and either leg can run through the band. Given the walk's waypoints, this
 * hands back waypoints that stay dry: unchanged when no leg enters the band
 * off a bridge; else over the served bridge that makes the shortest walk
 * (`via` routes the legs to and from it, the road router's job), the WHOLE
 * routed walk tested; and where no bridge walk stays dry (an unbridged open
 * ditch, the same bank round a bend, a road that snaps back over the band)
 * a 2 m grid walk round the band (gridRound). The player and every NPC walk
 * through here (SettlementTier.dryRoute).
 */
export function keepOffMoat<P extends { x: number; z: number }>(
  sh: MoatShape | null,
  from: { x: number; z: number },
  path: P[] | null,
  to: { x: number; z: number },
  via: (ax: number, az: number, bx: number, bz: number) => { x: number; z: number }[] | null,
): { x: number; z: number }[] | null {
  if (!sh) return path;
  const deck = bridgeDeckAt(sh, 0);
  const wades = (ax: number, az: number, bx: number, bz: number): boolean => {
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.6));
    for (let k = 1; k < n; k++) {
      const x = ax + ((bx - ax) * k) / n;
      const z = az + ((bz - az) * k) / n;
      // well into the band (a road's edge may graze the lip) and off a deck
      if (moatSdf(sh, x, z) > 0.6 && deck(x, z) === null) return true;
    }
    return false;
  };
  /** Does a walk through these waypoints (from first to last) wade, and how long is it? */
  const walk = (pts: { x: number; z: number }[]) => {
    let len = 0;
    let wet = false;
    for (let i = 0; i + 1 < pts.length; i++) {
      len += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].z - pts[i].z);
      wet = wet || wades(pts[i].x, pts[i].z, pts[i + 1].x, pts[i + 1].z);
    }
    return { len, wet };
  };
  if (!walk([from, ...(path ?? []), to]).wet) return path;
  let best: { len: number; pts: { x: number; z: number }[] } | null = null;
  for (const br of sh.moat.bridges) {
    for (const [a, b] of [[[br.x1, br.z1], [br.x2, br.z2]], [[br.x2, br.z2], [br.x1, br.z1]]] as [number, number][][]) {
      const pts = [...(via(from.x, from.z, a[0], a[1]) ?? []), { x: a[0], z: a[1] }, { x: b[0], z: b[1] }, ...(via(b[0], b[1], to.x, to.z) ?? [])];
      const w = walk([from, ...pts, to]);
      if (!w.wet && (!best || w.len < best.len)) best = { len: w.len, pts };
    }
  }
  // (a dry walk over a bridge keeps to the roads; the grid only where none is)
  if (best) return best.pts;
  return gridRound(sh, from, to) ?? path;
}

/**
 * A walk ROUND the band on a 2 m grid (A*, 8 neighbours): cells within
 * half a metre of the band are shut (castleMoat.moatGrid, the cuts left
 * open) but on a deck's middle (never over its rail), the grid covers the
 * band and both ends with 12 m to spare, and the found cells are pulled
 * taut (a corner dropped wherever the leg past it stays as clear). The
 * decks are open, so a walk into a closed ring with no road to its bridge
 * still finds the bridge. Null when the band shuts `to` off. Run only for a
 * walk that wades with no dry bridge walk.
 */
function gridRound(
  sh: MoatShape,
  from: { x: number; z: number },
  to: { x: number; z: number },
): { x: number; z: number }[] | null {
  const S = 2;
  const CLEAR = -0.5;
  const mid = bridgeDeckAt({ ...sh, moat: { ...sh.moat, bridges: sh.moat.bridges.map((b) => ({ ...b, w: Math.max(1, b.w - 1.6) })) } }, 0);
  const wades = (ax: number, az: number, bx: number, bz: number): boolean => {
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.3));
    for (let k = 1; k < n; k++) {
      const x = ax + ((bx - ax) * k) / n;
      const z = az + ((bz - az) * k) / n;
      if (moatSdf(sh, x, z) > CLEAR && mid(x, z) === null) return true;
    }
    return false;
  };
  const x0 = Math.min(sh.minX, from.x, to.x) - 12;
  const z0 = Math.min(sh.minZ, from.z, to.z) - 12;
  const W = Math.ceil((Math.max(sh.maxX, from.x, to.x) + 12 - x0) / S) + 1;
  const H = Math.ceil((Math.max(sh.maxZ, from.z, to.z) + 12 - z0) / S) + 1;
  const sdf = moatGrid(sh, x0, z0, S, W, H, 1);
  const cell = (x: number, z: number) => Math.min(H - 1, Math.max(0, Math.round((z - z0) / S))) * W + Math.min(W - 1, Math.max(0, Math.round((x - x0) / S)));
  const s0 = cell(from.x, from.z);
  const g0 = cell(to.x, to.z);
  const open = (i: number) => i === s0 || i === g0 || !(sdf[i] > CLEAR && mid(x0 + (i % W) * S, z0 + Math.floor(i / W) * S) === null);
  const gx = g0 % W;
  const gz = Math.floor(g0 / W);
  const h = (i: number) => Math.hypot((i % W) - gx, Math.floor(i / W) - gz);
  const cost = new Float32Array(W * H).fill(Infinity);
  const prev = new Int32Array(W * H).fill(-1);
  // a binary heap of [f, cell]
  const heap: [number, number][] = [];
  const push = (f: number, i: number) => {
    heap.push([f, i]);
    for (let k = heap.length - 1; k > 0;) {
      const p = (k - 1) >> 1;
      if (heap[p][0] <= heap[k][0]) break;
      [heap[p], heap[k]] = [heap[k], heap[p]];
      k = p;
    }
  };
  const pop = (): number => {
    const top = heap[0][1];
    const last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      for (let k = 0; ;) {
        const l = 2 * k + 1;
        const r = l + 1;
        let m = k;
        if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
        if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
        if (m === k) break;
        [heap[m], heap[k]] = [heap[k], heap[m]];
        k = m;
      }
    }
    return top;
  };
  cost[s0] = 0;
  push(h(s0), s0);
  while (heap.length) {
    const i = pop();
    if (i === g0) break;
    const ix = i % W;
    const iz = Math.floor(i / W);
    for (let dz = -1; dz <= 1; dz++) {
      for (let dx = -1; dx <= 1; dx++) {
        const nx = ix + dx;
        const nz = iz + dz;
        if ((!dx && !dz) || nx < 0 || nz < 0 || nx >= W || nz >= H) continue;
        const j = nz * W + nx;
        if (!open(j)) continue;
        const c = cost[i] + (dx && dz ? Math.SQRT2 : 1);
        if (c < cost[j]) {
          cost[j] = c;
          prev[j] = i;
          push(c + h(j), j);
        }
      }
    }
  }
  if (!Number.isFinite(cost[g0])) return null;
  const cells: { x: number; z: number }[] = [];
  for (let i = prev[g0]; i >= 0 && i !== s0; i = prev[i]) cells.unshift({ x: x0 + (i % W) * S, z: z0 + Math.floor(i / W) * S });
  // pulled taut: from each kept point, on to the farthest that leg stays dry for
  const pts = [from, ...cells, to];
  const out: { x: number; z: number }[] = [];
  for (let a = 0; a < pts.length - 1;) {
    let b = a + 1;
    while (b + 1 < pts.length && !wades(pts[a].x, pts[a].z, pts[b + 1].x, pts[b + 1].z)) b++;
    if (b < pts.length - 1) out.push(pts[b]);
    a = b;
  }
  return out;
}

// ---------------------------------------------------------------------------
// The water
// ---------------------------------------------------------------------------

/** Metres of water per repeat of the ripple tile. */
const RIPPLE_TILE = 7.5;
/** How fast the ripples drift on the wind, tile repeats per second. */
const RIPPLE_DRIFT = 0.006;
/** The water's tone: the settlement sea's family (palette `sea` #57728B),
 *  deeper in the middle, darker and browner at the bank. */
const DEEP = new Color3(0.26, 0.35, 0.42);
const BANK = new Color3(0.14, 0.16, 0.15);

function paintRipples(): Uint8ClampedArray {
  const N = 256;
  const out = new Uint8ClampedArray(N * N * 4);
  // Integer wave vectors: every wave repeats across the tile, so it tiles.
  const waves: [number, number, number, number][] = [
    [3, 1, 0.5, 0.3],
    [-2, 4, 0.38, 1.7],
    [5, -3, 0.26, 4.1],
    [1, 7, 0.2, 2.6],
    [-7, -2, 0.16, 5.3],
    [9, 5, 0.07, 0.9],
    [-4, 11, 0.05, 3.3],
    [13, -6, 0.03, 1.2],
  ];
  const TAU = Math.PI * 2;
  const k = 1.3; // slope scale: a light chop
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const u = i / N;
      const v = j / N;
      let dx = 0;
      let dy = 0;
      for (const [a, b, amp, ph] of waves) {
        const c = Math.cos(TAU * (a * u + b * v) + ph) * amp * TAU;
        dx += c * a;
        dy += c * b;
      }
      let nx = -dx * k * 0.02;
      let ny = -dy * k * 0.02;
      let nz = 1;
      const l = Math.hypot(nx, ny, nz);
      nx /= l;
      ny /= l;
      nz /= l;
      const o = (j * N + i) * 4;
      out[o] = Math.round((nx * 0.5 + 0.5) * 255);
      out[o + 1] = Math.round((ny * 0.5 + 0.5) * 255);
      out[o + 2] = Math.round((nz * 0.5 + 0.5) * 255);
      out[o + 3] = 255;
    }
  }
  return out;
}
let ripplePixels: Uint8ClampedArray | null = null;

/** The scene's one water material and how its sky is set. */
export interface MoatWater {
  mat: StandardMaterial;
  /** Lay the sky over the water: the fresnel sheen from this state's
   *  horizon and zenith (already under the day's cloud). Called by whoever
   *  owns the outdoor light — the interior's castle backdrop hands it the
   *  outdoor dress; otherwise the scene's atmosphere is followed. */
  setSky(s: AtmosState, moonlit?: number): void;
  /** true once someone calls setSky: the scene's own atmosphere is then not
   *  followed (the interior's is the INDOOR dress). */
  manual: boolean;
}

const waters = new WeakMap<Scene, MoatWater>();

/** The scene's water material, made on first use (one per scene). `wind`
 *  is the direction the ripples drift (the flags' wind). */
export function moatWater(scene: Scene, wind: [number, number] = [1, 0]): MoatWater {
  const had = waters.get(scene);
  if (had) return had;
  const mat = new StandardMaterial('mat:moatWater', scene);
  mat.diffuseColor = Color3.White();
  mat.ambientColor = Color3.White();
  mat.specularColor = new Color3(0.7, 0.72, 0.74);
  mat.specularPower = 80;
  mat.emissiveColor = Color3.White();
  mat.alpha = 0.84;
  mat.maxSimultaneousLights = 8;
  const name = 'tex:moat:ripples';
  ripplePixels ??= paintRipples();
  const tex = new DynamicTexture(name, { width: 256, height: 256 }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(256, 256);
  img.data.set(ripplePixels);
  g.putImageData(img, 0, 0);
  tex.update();
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 4;
  tex.hasAlpha = false;
  tex.level = 0.7;
  selfHealMips(scene, tex);
  mat.bumpTexture = tex;
  mat.emissiveFresnelParameters = new FresnelParameters({
    // left: at a grazing look — the sky; right: straight down — nothing.
    leftColor: new Color3(0.3, 0.36, 0.42),
    rightColor: Color3.Black(),
    bias: 0.1,
    power: 2.2,
  });
  const w: MoatWater = {
    mat,
    manual: false,
    setSky(s: AtmosState, moonlit = 0) {
      const day = 1 - s.night;
      // the sky a low look sees: mostly the horizon, a part of the zenith
      const sky = Color3.Lerp(s.horizon, s.zenith, 0.35);
      // by day a clear sheen; after dark a faint glint of the night sky only
      const k = 0.08 + 0.62 * day;
      const fp = mat.emissiveFresnelParameters!;
      fp.leftColor = sky.scale(k);
      fp.rightColor = s.zenith.scale(0.05 * day);
      mat.specularColor = new Color3(0.7, 0.72, 0.74).scale(0.25 + 0.75 * day);
      // 1 for every moat (moonlit is 0): the very White it was made with.
      const dim = 1 - 0.4 * moonlit;
      mat.diffuseColor.copyFromFloats(dim, dim, dim);
      if (moonlit > 0) {
        // A MOONLIT sheet (a wild scene's water under its moon, grounds.ts
        // WILD_MOON_KEY): the night sky glints at a low look, and a grey-blue
        // wash lies over the colour of the water itself, which under a cold
        // light alone read as a saturated royal blue and, lit by the moon's
        // low key through the ripple normals, as a knitted weave. The moon's
        // own light on it is cut to make room for the wash. Never passed by a moat.
        fp.leftColor = sky.scale(k + 0.35 * moonlit);
        fp.rightColor = s.zenith.scale(0.05 * day).add(new Color3(0.065, 0.078, 0.095).scale(moonlit));
      }
    },
  };
  const wl = Math.hypot(wind[0], wind[1]) || 1;
  const wx = wind[0] / wl;
  const wz = wind[1] / wl;
  let lastVersion = -1;
  const obs = scene.onBeforeRenderObservable.add(() => {
    const dt = Math.min(0.1, scene.getEngine().getDeltaTime() / 1000);
    tex.uOffset = (tex.uOffset + wx * RIPPLE_DRIFT * dt) % 1;
    tex.vOffset = (tex.vOffset + wz * RIPPLE_DRIFT * dt) % 1;
    if (w.manual) return;
    const atmos = atmosphereOf(scene);
    if (atmos && atmos.version !== lastVersion) {
      lastVersion = atmos.version;
      w.setSky(atmos.state);
    }
  });
  scene.onDisposeObservable.addOnce(() => {
    scene.onBeforeRenderObservable.remove(obs);
    waters.delete(scene);
  });
  waters.set(scene, w);
  return w;
}

/** Hand the outdoor sky to the scene's water, if it has any (the interior's
 *  castle backdrop: its own outdoor dress, not the scene's indoor one). */
export function setMoatSky(scene: Scene, s: AtmosState, moonlit = 0): void {
  const w = waters.get(scene);
  if (!w) return;
  w.manual = true;
  w.setSky(s, moonlit);
}

/**
 * The water surface over a moat: a flat grid of MOAT.cell squares at `level`
 * (grade less MOAT.water), every cell the water or its bank reaches — the
 * bank stands over the rest. UVs in world metres over RIPPLE_TILE; the
 * vertex colour runs from the bank's dark to the deep tone. Not pickable,
 * casts nothing; the settlement tier's shadows fall on it. `mat`: the
 * surface's material instead of the moat's own rippled sheet (castle grounds
 * on the open-country renderer, PLAN_WILD W2: wild's still water, which lights
 * with its sky and freezes in a hard winter; no vertex tint: its shader reads the depth).
 * (C1) `opts.levelAt`: a surface that varies along the stroke (a leat's falling water) instead of `level`;
 * `opts.clip`: points where the sheet is NOT laid (a leat's end in the moat's or the stream's own water), every
 * cell with a corner there left out.
 */
export function buildMoatWater(
  scene: Scene, sh: MoatShape, level: number, wind: [number, number], mat?: Material,
  opts?: { levelAt?: (x: number, z: number) => number; clip?: (x: number, z: number) => boolean },
): Mesh | null {
  const step = MOAT.cell;
  const x0 = Math.floor(sh.minX / step) * step - step;
  const z0 = Math.floor(sh.minZ / step) * step - step;
  const W = Math.ceil((sh.maxX - x0) / step) + 2;
  const H = Math.ceil((sh.maxZ - z0) / step) + 2;
  const g = moatGrid(sh, x0, z0, step, W, H, 2);
  const keep = -MOAT.lip;
  const idx = new Int32Array(W * H).fill(-1);
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const col: number[] = [];
  const tris: number[] = [];
  // (T11) a moat held in pounds, at its served level: each vertex at its own pound's water, falling at each weir
  const pounds = !opts?.levelAt && level === sh.moat.grade ? moatPounds(sh) : null;
  // (E2b) a flowing cut: its water falling along it (a hair under the stream's where the two meet), never laid in the
  // stream's own channel; (E2b-fix) none over a ring's stretch over a stream
  // ((final review #45) clipped 1 m off its edge, not 1.5: a 1.25 m cell on a diagonal mouth left dug bed bare)
  const flow = !opts?.levelAt && level === sh.moat.grade ? moatFlow(sh) : null;
  const arc = moatStreamArc(sh);
  const levelAt = opts?.levelAt ?? (flow ? (x: number, z: number) => flow.level(x, z) - 0.02 : undefined);
  const clip = opts?.clip ?? (flow || arc ? (x: number, z: number) => (!!flow && flow.off(x, z, true) < 1.0) || (!!arc && arc(x, z) <= 0) : undefined);
  const vert = (c: number, r: number): number => {
    const i = r * W + c;
    if (idx[i] >= 0) return idx[i];
    const x = x0 + c * step;
    const z = z0 + r * step;
    const t = smooth((g[i] - 0.35) / 2.2);
    idx[i] = pos.length / 3;
    pos.push(x, levelAt ? levelAt(x, z) : pounds ? pounds(x, z).sheet : level, z);
    nrm.push(0, 1, 0);
    uv.push(x / RIPPLE_TILE, z / RIPPLE_TILE);
    col.push(BANK.r + (DEEP.r - BANK.r) * t, BANK.g + (DEEP.g - BANK.g) * t, BANK.b + (DEEP.b - BANK.b) * t, 1);
    return idx[i];
  };
  for (let r = 0; r < H - 1; r++) {
    for (let c = 0; c < W - 1; c++) {
      const a = g[r * W + c];
      const b = g[r * W + c + 1];
      const d = g[(r + 1) * W + c];
      const e = g[(r + 1) * W + c + 1];
      if (Math.max(a, b, d, e) <= keep) continue;
      // (E2 moat) no water over a dry pound
      if (pounds && sh.moat.dig_max !== undefined) {
        const [cx, cz] = [x0 + c * step, z0 + r * step];
        if (pounds(cx, cz).dry || pounds(cx + step, cz).dry || pounds(cx, cz + step).dry || pounds(cx + step, cz + step).dry) continue;
      }
      if (clip) {
        const [cx, cz] = [x0 + c * step, z0 + r * step];
        if (clip(cx, cz) || clip(cx + step, cz) || clip(cx, cz + step) || clip(cx + step, cz + step)) continue;
      }
      const va = vert(c, r);
      const vb = vert(c + 1, r);
      const vd = vert(c, r + 1);
      const ve = vert(c + 1, r + 1);
      // clockwise from above: Babylon's front face (world/Heightfield.ts)
      tris.push(va, vb, vd, vb, ve, vd);
    }
  }
  if (!tris.length) return null;
  const mesh = new Mesh('moat:water', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.colors = col;
  vd.indices = tris;
  vd.applyToMesh(mesh);
  mesh.material = mat ?? moatWater(scene, wind).mat;
  if (mat) mesh.useVertexColors = false;
  mesh.isPickable = false;
  mesh.alphaIndex = 10;
  return mesh;
}
