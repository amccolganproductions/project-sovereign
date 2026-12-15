import { Matrix, type Mesh, type Scene } from '@babylonjs/core';
import type { LayoutBuilding, SettlementLayout, SettlementPayload } from '../../net/BackendAPI';
import { type MoatShape, moatShape } from '../../render/castleMoat';
import { settlementKit } from '../../render/settlementKit';
import type { Heightfield } from '../Heightfield';
import type { BuiltGround } from './groundField';
import type { WildLandmark, WildMass, WildWater, XZ } from './layout';
import { hash2, insidePoly, lineDist, rngOf, segDist } from './layout';
import { BoxGeo } from './mill';
import { type LeatWork, townWater, townWaterInto } from './fromSettlement';

/**
 * WHAT THE ESTATE BUILT ROUND ITS FIELDS (estates-scene2): the served pieces of an estate layout (kind 'estate',
 * backend db/estate.py) the estate scene had not drawn - each read here into the shapes the scene's existing builders
 * take, so it is drawn by the look already in the game:
 *   the hamlet   lay['hamlet'].lots, cottages as a village's (foldHamlet: lots before the castle's, each door its
 *                structure's); their gardens are the dressing's (settlementDressing), the lane a worn track already
 *   fishponds    each pond wild's still water (a lake at its `level` in its dug bowl), its feed and outfall 1.2 m
 *                channels at their levels (wild rivers); feet kept off each pond's shore (pondShapes)
 *   the mill     wild's watermill (a landmark: the mill house and its wheel, wild/works.ts layWheel): an undershot
 *                wheel in the stream at its bank; a leat mill's head race and tail race dug as a castle's leats
 *                (castleMoat.carveLeat: banked where the ground is lower), a sluice at the race's head
 *   deer park    a cleft-oak pale round `pale` (one paling bay thin-instanced), open at each stile, no trunk on its line
 *   dovecote     a round tower or a square house of stone at its served ground (the landmark's second block)
 *   orchard      fruit trees in loose rows, wobbling, gapped, of mixed age (wild's trees)
 *   quarry       its pit dug into the ground, deepest at its face
 */

type Poly = [number, number][];
interface Cut { line: Poly; levels: number[]; w: number }
interface Pond { poly: Poly; level: number; feed?: Cut | null; outfall?: Cut | null }
interface Mill { x: number; z: number; mode: string; w: number; fall?: number; flow_deg: number; levels: number[]; leat: Poly; tail: Poly }
interface Feature { kind: string; [k: string]: unknown }
interface HamletLot { x: number; z: number; w: number; l: number; angle: number; door?: [number, number]; garden?: Poly; structure_id?: string | null }
/** The hamlet as served (db/estate.hamlet; its lots' gardens drawn by the dressing). */
export interface EstateHamlet { lots?: HamletLot[]; lane?: { pts: Poly }; /** its place (db/estate.hamlet_people) */ place_id?: string }

const feats = (L: SettlementLayout): Feature[] => (L.kind === 'estate' ? ((L as { features?: Feature[] }).features ?? []) : []);
const feat = <T>(L: SettlementLayout, kind: string): T | null => (feats(L).find((f) => f.kind === kind) as T | undefined) ?? null;
export const hamletOf = (L: SettlementLayout): EstateHamlet | null => (L.kind === 'estate' ? ((L as { hamlet?: EstateHamlet }).hamlet ?? null) : null);
const millOf = (L: SettlementLayout): Mill | null => {
  const m = L.kind === 'estate' ? (L as { mill?: Mill }).mill : null;
  return m && Number.isFinite(m.x) && Number.isFinite(m.z) ? m : null;
};
const pondsOf = (L: SettlementLayout): Pond[] =>
  feats(L).filter((f) => f.kind === 'fishponds').flatMap((f) => ((f.ponds as Pond[] | undefined) ?? []).filter((p) => p.poly?.length >= 3));
const ring = (p: Poly): Poly => [...p, p[0]];

/** The hamlet's cottages as lots of the scene (before the castle's: withTownCastle), each door its structure's. */
export function foldHamlet(p: SettlementPayload): void {
  for (const q of hamletOf(p.layout)?.lots ?? []) {
    const i = p.layout.buildings.length;
    const b: LayoutBuilding = {
      x: q.x, z: q.z, w: q.w, l: q.l, angle: q.angle, name: 'Cottage', district: 'Residential', shape: 'rect', structure_id: q.structure_id || '',
      kind: 'Cottage', hamlet_lot: true,
    };
    p.layout.buildings.push(b);
    // (review B1) a door only to a raised cottage: one still unraised is never asked of the fort's lots by index
    if (Array.isArray(q.door) && b.structure_id) p.doors[b.structure_id] = [q.door[0], q.door[1]];
    else if (!b.structure_id) console.warn(`[settlement] estate: hamlet cottage ${i} not raised yet - its door shut`);
  }
}

/** Metres along an open line of its nearest point, as a share of its length. */
function alongOf(line: Poly, x: number, z: number): number {
  let best = Infinity;
  let at = 0;
  let acc = 0;
  for (let i = 0; i + 1 < line.length; i++) {
    const [[ax, az], [bx, bz]] = [line[i], line[i + 1]];
    const q = segDist(x, z, ax, az, bx, bz);
    const l = Math.hypot(bx - ax, bz - az);
    if (q.d < best) [best, at] = [q.d, acc + q.t * l];
    acc += l;
  }
  return acc > 0 ? at / acc : 0;
}

/** A mill race as drawn: its line, its water (head -> foot), its dug channel, the sluice at a head race's head. */
export interface Race { line: Poly; l0: number; l1: number; sh: MoatShape; levelAt(x: number, z: number): number; works: LeatWork[] }
const RACE_W = 2.4;

/** A leat mill's head race (bank -> wheel, at its served levels) and its tail race (wheel -> the water, at the tail
 *  water: the head's less the mill's fall). None for an undershot mill. */
export function estateRaces(L: SettlementLayout): Race[] {
  const m = millOf(L);
  if (!m || m.mode !== 'leat' || (m.leat?.length ?? 0) < 2 || (m.levels?.length ?? 0) < 2) return [];
  const tw = m.levels[0] - Math.max(0.8, m.fall ?? 1);
  const out: Race[] = [];
  // (review B5) the head race stopped at the wheel's rim and dug first, the tail race dug last: the wheel stands in the
  // tail race's pit (the water it turns in, estateWater lists it first), the head race's water falling on to it
  // (final review #13) each race stops 2.6 m short of the stream's band, where its dig stops (SettlementTier, the bank
  // left whole, as a town's leat's, fromSettlement.townLeats): dug, drawn and walked to there, its sluice at its intake
  const into = townWaterInto(L);
  const trim = (line: Poly, wetFirst: boolean): Poly => {
    const p = wetFirst ? line.slice() : line.slice().reverse();
    const dry = (q: XZ) => into(q[0], q[1]) <= -2.6;
    if (dry(p[0])) return line;
    let i = 0;
    while (i + 1 < p.length && !dry(p[i + 1])) i++;
    if (i + 1 >= p.length) return line;
    let [lo, hi] = [0, 1];
    const at = (t: number): XZ => [p[i][0] + (p[i + 1][0] - p[i][0]) * t, p[i][1] + (p[i + 1][1] - p[i][1]) * t];
    for (let k = 0; k < 20; k++) [lo, hi] = dry(at((lo + hi) / 2)) ? [lo, (lo + hi) / 2] : [(lo + hi) / 2, hi];
    const out = [at(hi), ...p.slice(i + 1)];
    return wetFirst ? out : out.reverse();
  };
  const head = trim(m.leat, true).slice();
  const [[ax, az], [bx, bz]] = [head[head.length - 2], head[head.length - 1]];
  const hl = Math.hypot(bx - ax, bz - az);
  if (hl > 3) head[head.length - 1] = [bx - ((bx - ax) / hl) * 2.2, bz - ((bz - az) / hl) * 2.2];
  const tail = (m.tail?.length ?? 0) >= 2 ? trim(m.tail!, false) : [];
  for (const [line, l0, l1] of [[head, m.levels[0], m.levels[1]], [tail, tw, tw]] as [Poly, number, number][]) {
    if (line.length < 2) continue;
    const sh = moatShape({ ...L, moat: { source: 'leat', wet: true, closed: false, line, width: RACE_W, cuts: [], bridges: [], grade: l1 } });
    if (!sh) continue;
    const works: LeatWork[] = [];
    if (line === head) {
      const [[ax, az], [bx, bz]] = [line[0], line[1]];
      const l = Math.hypot(bx - ax, bz - az) || 1;
      const [ux, uz] = [(bx - ax) / l, (bz - az) / l];
      works.push({ kind: 'sluice', x: ax + ux * 0.6, z: az + uz * 0.6, ux, uz, w: RACE_W, level: l0, step: 0.12, top: l0 + 0.3 });
    }
    out.push({ line, l0, l1, sh, levelAt: (x, z) => l0 + (l1 - l0) * alongOf(line, x, z), works });
  }
  return out;
}

/** The estate's waters for wild after its natural ones (`natural`): each pond still water in its bowl, its cuts and
 *  the mill's races running water (local: never carried to the horizon); an undershot mill's own water runs the way
 *  the server says it does (flow_deg: its wheel turns with it). */
export function estateWater(L: SettlementLayout, natural: WildWater[]): WildWater[] {
  const out: WildWater[] = [];
  const run = (line: Poly, l0: number, l1: number, w: number, local: 'cut' | 'race'): WildWater => ({
    kind: 'river', level: (l0 + l1) / 2, poly: null, line, width: w, flow: null, local,
    levels: line.map(([x, z]) => l0 + (l1 - l0) * alongOf(line, x, z)),
  });
  for (const p of pondsOf(L)) {
    out.push({ kind: 'lake', level: p.level, poly: p.poly, line: null, width: null, flow: null, local: 'cut' });
    for (const c of [p.feed, p.outfall]) if (c && c.line?.length >= 2 && c.levels?.length >= 2) out.push(run(c.line, c.levels[0], c.levels[1], Math.max(1.2, c.w), 'cut'));
  }
  for (const r of estateRaces(L).reverse()) out.push(run(r.line, r.l0, r.l1, RACE_W, 'race'));
  const m = millOf(L);
  if (!m || m.mode === 'leat' || !Number.isFinite(m.flow_deg)) return [...natural, ...out];
  const b = (m.flow_deg * Math.PI) / 180;
  let near: WildWater | null = null;
  for (const w of natural) if (w.kind === 'river' && w.line && w.line.length > 1 && (!near || lineDist(m.x, m.z, w.line) < lineDist(m.x, m.z, near.line!))) near = w;
  return [...natural.map((w) => (w === near && !w.flow ? { ...w, flow: [Math.sin(b), -Math.cos(b)] as XZ } : w)), ...out];
}

type P = { x: number; z: number };
/** FEET ON AN ESTATE (review B4, S): never in a fishpond - a walk that would wade one goes round its shore, 1.6 m out,
 *  the shorter way - and through the deer park's pale only at a stile: a walk from one side of it to the other goes by
 *  the stile nearest its way (`leg`: the scene's own walk between two points). Null without ponds or a pale. */
export interface EstateWalk {
  /** (final review #10) ...and round the deer park's pale, 1.6 m out, a walk from outside it that would cross it. */
  ponds(from: P, path: P[] | null, to: P): P[] | null;
  pale(from: P, to: P, leg: (a: P, b: P) => P[] | null): P[] | null;
  /** In a fishpond or within 0.8 m of its edge (a click there walks him to its bank). */
  wet(q: P): boolean;
}
export function estateWalk(L: SettlementLayout): EstateWalk | null {
  const pl = paleOf(L);
  const skirt = (poly: Poly) => {
    const n = poly.length;
    let ar = 0;
    poly.forEach(([ax, az], i) => { ar += ax * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * az; });
    const shore = poly.map(([x, z], i): P => {
      const [[px, pz], [qx, qz]] = [poly[(i + n - 1) % n], poly[(i + 1) % n]];
      const [nx, nz] = [(qz - pz) * Math.sign(ar), -(qx - px) * Math.sign(ar)];
      const l = Math.hypot(nx, nz) || 1;
      return { x: x + (nx / l) * 1.6, z: z + (nz / l) * 1.6 };
    });
    return { poly, edge: ring(poly), shore };
  };
  const ponds = pondsOf(L).map((p) => skirt(p.poly));
  // (final review #10) the pale skirted as a pond is, by a walk from outside it (in or out is pale()'s, by a stile)
  const paleOb = pl ? skirt(pl.pts.slice(0, -1)) : null;
  const wetOf = (pd: { poly: Poly; edge: Poly }) => (q: P) => insidePoly(q.x, q.z, pd.poly) || lineDist(q.x, q.z, pd.edge) < 0.8;
  if (!ponds.length && !pl) return null;
  const nearest = (s: P[], q: P) => s.reduce((b, v, i) => (Math.hypot(v.x - q.x, v.z - q.z) < Math.hypot(s[b].x - q.x, s[b].z - q.z) ? i : b), 0);
  return {
    ponds(from, path, to) {
      let pts = [from, ...(path ?? []), to];
      const obs = paleOb && !insidePoly(from.x, from.z, paleOb.poly) ? [...ponds, paleOb] : ponds;
      for (const pd of obs) {
        const wet = wetOf(pd);
        // the walk sampled every 0.6 m, each sample knowing the waypoint it follows
        const smp: { q: P; k: number }[] = [];
        for (let k = 0; k + 1 < pts.length; k++) {
          const s = Math.max(1, Math.ceil(Math.hypot(pts[k + 1].x - pts[k].x, pts[k + 1].z - pts[k].z) / 0.6));
          for (let j = 0; j < s; j++) smp.push({ q: { x: pts[k].x + ((pts[k + 1].x - pts[k].x) * j) / s, z: pts[k].z + ((pts[k + 1].z - pts[k].z) * j) / s }, k });
        }
        smp.push({ q: to, k: pts.length - 2 });
        // (final review #10) a walk starting on the bank (or at a stile) is judged from where it first stands dry
        let s0 = 0;
        while (s0 < smp.length && wet(smp[s0].q)) s0++;
        const a = smp.findIndex((s, i) => i > s0 && wet(s.q));
        const b = a > 0 ? smp.findIndex((s, i) => i > a && !wet(s.q)) : -1;
        if (b < 0) continue;
        const [i0, i1, n] = [nearest(pd.shore, smp[a - 1].q), nearest(pd.shore, smp[b].q), pd.shore.length];
        const arc = (dir: number) => { const o: P[] = []; for (let i = i0; ; i = (i + dir + n) % n) { o.push(pd.shore[i]); if (i === i1) return o; } };
        const len = (o: P[]) => o.reduce((s, v, i) => s + (i ? Math.hypot(v.x - o[i - 1].x, v.z - o[i - 1].z) : 0), 0);
        const [cw, ccw] = [arc(1), arc(-1)];
        pts = [...pts.slice(0, smp[a - 1].k + 1), smp[a - 1].q, ...(len(cw) < len(ccw) ? cw : ccw), smp[b].q, ...pts.slice(smp[b].k + 1)];
      }
      return pts.length > 2 ? pts.slice(1, -1) : path;
    },
    wet: (q) => ponds.some((pd) => wetOf(pd)(q)),
    pale(from, to, leg) {
      if (!pl?.stiles.length || insidePoly(from.x, from.z, pl.pts) === insidePoly(to.x, to.z, pl.pts)) return null;
      const via = (g: XZ) => Math.hypot(from.x - g[0], from.z - g[1]) + Math.hypot(to.x - g[0], to.z - g[1]);
      const g = pl.stiles.reduce((b, s) => (via(s) < via(b) ? s : b));
      const s = { x: g[0], z: g[1] };
      return [...(leg(from, s) ?? []), s, ...(leg(s, to) ?? [])];
    },
  };
}

/**
 * The landmark wild draws for an estate: its MILL (the house of stone on the bank and its wheel - an undershot wheel
 * in the stream at the bank; a leat mill's at its head race's foot) and its DOVECOTE (a round tower or a square house
 * on its own ground), or null with neither. `water` is the layout's natural water as wild has it.
 */
export function estateLandmark(L: SettlementLayout, groundAt: (x: number, z: number) => number, water: WildWater[]): WildLandmark | null {
  const m = millOf(L);
  const dc = feat<{ x: number; z: number; r: number; y: number; shape: string }>(L, 'dovecote');
  const massing: WildMass[] = [];
  let lm: Omit<WildLandmark, 'massing' | 'material'> | null = null;
  const streams = water.filter((w) => w.kind === 'river' && w.line && w.line.length > 1 && w.width);
  const nearest = (x: number, z: number) => {
    let best: { p: XZ; d: number; hw: number } | null = null;
    for (const w of streams) {
      for (let i = 0; i + 1 < w.line!.length; i++) {
        const [[ax, az], [bx, bz]] = [w.line![i], w.line![i + 1]];
        const q = segDist(x, z, ax, az, bx, bz);
        if (!best || q.d < best.d) best = { p: [ax + (bx - ax) * q.t, az + (bz - az) * q.t], d: q.d, hw: w.width! / 2 };
      }
    }
    return best;
  };
  if (m) {
    const WW = 1.2;
    let [wx, wz] = [m.x, m.z];
    let n: XZ = [1, 0];
    const s = nearest(m.x, m.z);
    if (m.mode === 'leat' && m.leat.length >= 2) {
      // the wheel at its race's foot, the house beside it on the side away from the stream
      const [[ax, az], [bx, bz]] = [m.leat[m.leat.length - 2], m.leat[m.leat.length - 1]];
      const l = Math.hypot(bx - ax, bz - az) || 1;
      n = [-(bz - az) / l, (bx - ax) / l];
      if (s && (s.p[0] - wx) * n[0] + (s.p[1] - wz) * n[1] > 0) n = [-n[0], -n[1]];
    } else if (s) {
      // undershot: the wheel in the stream by its bank, the house on the bank behind it
      const d = Math.max(0.01, s.d);
      n = [(m.x - s.p[0]) / d, (m.z - s.p[1]) / d];
      [wx, wz] = [s.p[0] + n[0] * Math.max(0.4, s.hw - WW / 2 - 0.35), s.p[1] + n[1] * Math.max(0.4, s.hw - WW / 2 - 0.35)];
    }
    const yaw = (Math.atan2(n[1], n[0]) * 180) / Math.PI;
    const [hw, hd] = [3.3, 4.6];
    const [hx, hz] = [wx + n[0] * (WW / 2 + 0.3 + hw), wz + n[1] * (WW / 2 + 0.3 + hw)];
    const t: XZ = [-n[1], n[0]];
    const foot: XZ[] = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [hx + n[0] * a * hw + t[0] * b * hd, hz + n[1] * a * hw + t[1] * b * hd]);
    massing.push({ shape: 'box', x: hx, z: hz, w: hw * 2, d: hd * 2, h: 4.8, roof: 'thatch', yaw, ridge: 'd', material: 'rubble' });
    massing.push({ shape: 'wheel', x: wx, z: wz, w: WW, d: 0, h: 0, roof: 'none', r: 2.4, yaw });
    lm = {
      kind: 'Watermill', yaw: (Math.atan2(n[0], -n[1]) * 180) / Math.PI, door: [hx + n[0] * hw, hz + n[1] * hw], door_dir: n, footprint: foot,
      pad_y: groundAt(hx + n[0] * hw * 0.5, hz + n[1] * hw * 0.5),
    };
  }
  if (dc && Number.isFinite(dc.x) && Number.isFinite(dc.z) && Number.isFinite(dc.y)) { // (final review: z guarded too)
    const r = Math.max(2, dc.r || 3);
    const keep = L.buildings.find((b) => b.fort_lot && b.name === 'Keep');
    const a = keep ? Math.atan2(keep.z - dc.z, keep.x - dc.x) : 0;
    // (look review: the square form, a box with a gable, read as a little stone house - every dovecote is drawn as the
    // round tower under its low cone, no door or window of a house)
    massing.push({ shape: 'tower', x: dc.x, z: dc.z, w: r * 2, d: r * 2, h: 4.4 + r * 0.45, roof: 'slate', r_base: r, r_top: r * 0.93, cap_h: r * 1.05, material: 'stone', pad_y: dc.y });
    if (!lm) {
      const dd: XZ = [Math.cos(a), Math.sin(a)];
      lm = {
        kind: 'Dovecote', yaw: (Math.atan2(dd[0], -dd[1]) * 180) / Math.PI, door: [dc.x + dd[0] * r, dc.z + dd[1] * r], door_dir: dd,
        footprint: [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([u, v]) => [dc.x + u * r, dc.z + v * r]), pad_y: dc.y,
      };
    }
  }
  return lm ? { ...lm, massing, material: 'stone' } : null;
}

/** (estates-int5) The estate mill's house as a building to click (estateLandmark's own house, drawn by wild: the
 *  settlement builder only makes it pickable) and its door: entered as the county Watermill it is, by the id and the
 *  name the server serves on `lay.mill` (world_api: only for a standing mill). None without them, or on a dovecote-only
 *  estate (a dovecote has no interior to enter: its tower stays doorless). */
export function estateMillSlot(L: SettlementLayout, hf: Heightfield): { slot: LayoutBuilding; door: [number, number] } | null {
  const m = millOf(L) as (Mill & { mill_id?: string; name?: string }) | null;
  if (!m?.mill_id) return null;
  // (as townWildLayout calls it: the natural water, the house's geometry its lines' alone)
  const lm = estateLandmark(L, (x, z) => hf.sample(x, z), townWater(L, hf).water);
  const house = lm?.kind === 'Watermill' ? lm.massing.find((b) => b.shape === 'box') : undefined;
  if (!lm?.door_dir || !house) return null;
  const slot: LayoutBuilding = {
    x: house.x, z: house.z, w: house.w, l: house.d, angle: (Math.atan2(lm.door_dir[1], lm.door_dir[0]) * 180) / Math.PI,
    name: m.name || 'Watermill', title: m.name || '', kind: 'Watermill', district: 'Mill', shape: 'rect',
    structure_id: m.mill_id, estate_mill: true,
  };
  return { slot, door: [lm.door[0], lm.door[1]] };
}

/** The orchards' trees (ground.patches 'orchard'): loose rows along the orchard's longest side, each row wandering a
 *  little, a tree here and there missing, young and old together - never a grid. */
export function orchardTrees(L: SettlementLayout): BuiltGround['trees'][number][] {
  const out: BuiltGround['trees'][number][] = [];
  const dc = feat<{ x: number; z: number; r: number }>(L, 'dovecote');
  for (const p of L.kind === 'estate' ? (L.ground?.patches ?? []) : []) {
    if (p.kind !== 'orchard' || p.poly.length < 3) continue;
    let th = 0;
    let best = 0;
    p.poly.forEach(([ax, az], i) => {
      const [bx, bz] = p.poly[(i + 1) % p.poly.length];
      if (Math.hypot(bx - ax, bz - az) > best) [best, th] = [Math.hypot(bx - ax, bz - az), Math.atan2(bz - az, bx - ax)];
    });
    const [ux, uz, vx, vz] = [Math.cos(th), Math.sin(th), -Math.sin(th), Math.cos(th)];
    const a = p.poly.map(([x, z]) => x * ux + z * uz);
    const b = p.poly.map(([x, z]) => x * vx + z * vz);
    const r = rngOf(Math.round(Math.abs(p.poly[0][0] * 7.3 + p.poly[0][1] * 3.1)) + 5501);
    const edge = ring(p.poly);
    for (let v = Math.min(...b) + 3 + r() * 2; v < Math.max(...b) - 2.5; v += 6.2 + r() * 1.4) {
      const ph = r() * 6.28;
      for (let u = Math.min(...a) + r() * 5; u < Math.max(...a); u += 5.2 + r() * 1.6) {
        if (r() < 0.12) continue;
        const [uu, vv] = [u + (r() - 0.5) * 1.3, v + Math.sin(u / 21 + ph) * 1.1 + (r() - 0.5) * 1.0];
        const [x, z] = [uu * ux + vv * vx, uu * uz + vv * vz];
        if (!insidePoly(x, z, p.poly) || lineDist(x, z, edge) < 3.2 || (dc && Math.hypot(x - dc.x, z - dc.z) < dc.r + 4)) continue;
        const age = r();
        const h = 2.8 + 3.6 * age ** 1.4;
        out.push({ sp: h > 5.2 && r() < 0.5 ? 'lime' : 'oak', x, z, h });
      }
    }
  }
  return out;
}

/** The deer park's pale ring (closed, inside on its left) and its stiles. */
function paleOf(L: SettlementLayout): { pts: Poly; stiles: XZ[] } | null {
  const f = feat<{ pale?: Poly; stiles?: { x: number; z: number }[] }>(L, 'deer_park');
  if (!f?.pale || f.pale.length < 4) return null;
  let pts = f.pale.slice();
  const [f0, fl] = [pts[0], pts[pts.length - 1]];
  if (Math.hypot(f0[0] - fl[0], f0[1] - fl[1]) > 0.05) pts.push([f0[0], f0[1]]);
  let area = 0;
  for (let i = 0; i + 1 < pts.length; i++) area += pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1];
  if (area < 0) pts = pts.reverse();
  return { pts, stiles: (f.stiles ?? []).map((s): XZ => [s.x, s.z]) };
}

/** Metres to the pale's line beyond the first 0.8 (built ground's keepOut: a stand's trunk keeps ~1.5 m off it, the
 *  turf grows to it), or null without one. Bucketed by 16 m cells: the cover asks it of every texel. */
export function paleKeep(L: SettlementLayout): ((x: number, z: number) => number) | null {
  const pl = paleOf(L);
  if (!pl) return null;
  const C = 16;
  const grid = new Map<number, number[]>();
  const key = (i: number, j: number) => i * 4096 + j;
  for (let s = 0; s + 1 < pl.pts.length; s++) {
    const [[ax, az], [bx, bz]] = [pl.pts[s], pl.pts[s + 1]];
    for (let i = Math.floor((Math.min(ax, bx) - 4) / C); i <= Math.floor((Math.max(ax, bx) + 4) / C); i++) {
      for (let j = Math.floor((Math.min(az, bz) - 4) / C); j <= Math.floor((Math.max(az, bz) + 4) / C); j++) {
        const k = key(i, j);
        if (!grid.has(k)) grid.set(k, []);
        grid.get(k)!.push(s);
      }
    }
  }
  return (x, z) => {
    const segs = grid.get(key(Math.floor(x / C), Math.floor(z / C)));
    if (!segs) return 99;
    let d = 99;
    for (const s of segs) d = Math.min(d, segDist(x, z, pl.pts[s][0], pl.pts[s][1], pl.pts[s + 1][0], pl.pts[s + 1][1]).d);
    return d + 0.8;
  };
}

const BAY = 2.7;
const OAK = [0.44, 0.4, 0.34] as const;

/** A DEER PARK'S PALE: cleft oak pales, close-set and each its own height, nailed to two rails on the park's side
 *  between oak posts; three bays of it thin-instanced along the ring (sheared to the ground: the pales stand plumb as
 *  the rails follow the slope), open at each stile, where a step of oak crosses between two posts. */
export function buildPale(scene: Scene, L: SettlementLayout, groundAt: (x: number, z: number) => number): Mesh[] | null {
  const pl = paleOf(L);
  if (!pl) return null;
  const mat = settlementKit(scene).detailMat;
  const tone = (k: number, j: number): [number, number, number, number] => {
    const f = 0.82 + hash2(k, j, 9417) * 0.3;
    return [OAK[0] * f, OAK[1] * f, OAK[2] * f * 0.97, 1];
  };
  const bays = [0, 1, 2].map((v) => {
    const g = new BoxGeo();
    const n = 18;
    for (let i = 0; i < n; i++) {
      const h = 1.62 + ((Math.sin((i + 1) * (v + 3) * 7.13) + 1) / 2) * 0.32;
      g.box([((i + 0.5) / n) * BAY, (h - 0.3) / 2, 0], [1, 0, 0], [0, 1, 0], 0.12 + (i % 3) * 0.015, h + 0.3, 0.028, tone(v, i));
    }
    for (const y of [0.38, 1.3]) g.box([BAY / 2, y, 0.06], [1, 0, 0], [0, 1, 0], BAY + 0.05, 0.1, 0.08, tone(v, 40));
    g.box([0, 0.75, 0.1], [1, 0, 0], [0, 1, 0], 0.15, 2.5, 0.15, tone(v, 41));
    return { g, mats: [] as number[] };
  });
  const stile = new BoxGeo();
  const bayList: [number, number, number, number, number, number, number][] = [];
  for (let s = 0; s + 1 < pl.pts.length; s++) {
    const [[ax, az], [bx, bz]] = [pl.pts[s], pl.pts[s + 1]];
    const len = Math.hypot(bx - ax, bz - az);
    if (len < 0.3) continue;
    const k = Math.max(1, Math.round(len / BAY));
    for (let j = 0; j < k; j++) {
      bayList.push([s, ax + ((bx - ax) * j) / k, az + ((bz - az) * j) / k, ax + ((bx - ax) * (j + 1)) / k, az + ((bz - az) * (j + 1)) / k, (bx - ax) / len, (bz - az) / len]);
    }
  }
  if (!bayList.length) return null;
  // (review: each stile opens the ONE bay nearest it - never two bays for one stile)
  const open = new Set(pl.stiles.map(([sx, sz]) => bayList.reduce((b, q, i) =>
    (segDist(sx, sz, q[1], q[2], q[3], q[4]).d < segDist(sx, sz, bayList[b][1], bayList[b][2], bayList[b][3], bayList[b][4]).d ? i : b), 0)));
  let edges = 0;
  bayList.forEach(([s, x0, z0, x1, z1, ux, uz], bi) => {
    if (open.has(bi)) {
      // the stile: the bay's two posts and a step board across the gap between them
      const [cx, cz, half] = [(x0 + x1) / 2, (z0 + z1) / 2, Math.hypot(x1 - x0, z1 - z0) / 2 - 0.08];
      const g0 = groundAt(cx, cz);
      for (const sd of [-half, half]) stile.box([cx + ux * sd, groundAt(cx + ux * sd, cz + uz * sd) + 0.7, cz + uz * sd], [ux, 0, uz], [0, 1, 0], 0.16, 2.2, 0.16, tone(s, 50));
      stile.box([cx, g0 + 0.45, cz], [ux, 0, uz], [0, 1, 0], half * 2, 0.07, 0.32, tone(s, 51));
      return;
    }
    const [g0, g1] = [groundAt(x0, z0), groundAt(x1, z1)];
    const sx = (x1 - x0) / BAY;
    const sz = (z1 - z0) / BAY;
    const m = Matrix.FromValues(sx, (g1 - g0) / BAY, sz, 0, 0, 1, 0, 0, -uz, 0, ux, 0, x0, g0 - 0.02, z0, 1);
    const v = (s * 7 + bi * 3) % 3;
    m.copyToArray(bays[v].mats, bays[v].mats.length);
    edges++;
  });
  const meshes: Mesh[] = [];
  bays.forEach((b, v) => {
    if (!b.mats.length) return;
    const mesh = b.g.mesh(`estate:pale${v}`, scene, mat);
    mesh.thinInstanceSetBuffer('matrix', new Float32Array(b.mats), 16, true);
    mesh.alwaysSelectAsActiveMesh = true;
    meshes.push(mesh);
  });
  if (stile.pos.length) meshes.push(stile.mesh('estate:stiles', scene, mat));
  console.info(`[settlement] estate: the deer park's pale, ${edges} bays, ${pl.stiles.length} stile(s)`);
  return meshes;
}

/** A quarry's pit (features 'quarry', E4a): dug into the ground inside its outline, deepest at its face. */
export function carveQuarry(hf: Heightfield, L: SettlementLayout): void {
  for (const q of feats(L)) {
    const poly = q.kind === 'quarry' ? (q.poly as Poly | undefined) : undefined;
    if (!poly || poly.length < 3) continue;
    const b = (((q.face_deg as number) ?? 0) * Math.PI) / 180;
    const [dx, dz] = [Math.sin(b), -Math.cos(b)];
    const t = poly.map(([x, z]) => x * dx + z * dz);
    const [t0, t1] = [Math.min(...t), Math.max(...t)];
    const edge = ring(poly);
    const xs = poly.map((p) => p[0]);
    const zs = poly.map((p) => p[1]);
    for (let z = Math.max(0, Math.floor(Math.min(...zs))); z <= Math.min(hf.height - 1, Math.ceil(Math.max(...zs))); z++) {
      for (let x = Math.max(0, Math.floor(Math.min(...xs))); x <= Math.min(hf.width - 1, Math.ceil(Math.max(...xs))); x++) {
        if (!insidePoly(x, z, poly)) continue;
        const along = (x * dx + z * dz - t0) / Math.max(1, t1 - t0);
        hf.data[z * hf.width + x] -= Math.min(1, lineDist(x, z, edge) / 3) * (1.0 + 3.6 * along ** 1.6);
      }
    }
  }
}
