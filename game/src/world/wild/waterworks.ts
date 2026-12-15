import type { WildLandmark, WildLayout, WildMass, XZ } from './layout';
import { hash2, insidePoly, lineDist } from './layout';
import { layFishRacks } from './fishRacks';
import { polyDist } from './groundField';
import type { RGB, SetPieceKit, SetPieceObstacle, V3 } from './setpiece/kit';
import { cross, norm, rectAlong, vary } from './setpiece/kit';

/**
 * THE WATER WORKS (S1b) — the timber a water landmark stands in the water,
 * drawn on the SET-PIECE KIT (the settlement kit's detail material: the same
 * grade, cloud shade, lying snow and shadows as the wreck and the boats):
 *
 *   jetty   a deck of planks on joists and headstocks, carried on PAIRED
 *           PILES at `pile_step`, cross-braced where they stand tall, a
 *           kerb along each edge, two bollards and a ladder at the outer end;
 *           every pile dark and weed-green below the water's mark and grey,
 *           weathered timber above it. The deck's top is `deck_y` over the
 *           water (the Ferry Crossing's and a shore Fishing Shack's jetty, the
 *           Swamp Witch's plank walkway over her pool). Steps down where its
 *           foot stands proud of the bank.
 *   slip    a beach Fishing Shack's slipway: two runners on cross-sleepers
 *           lying ON the sand and running on down into the sea, rollers
 *           between them, a capstan at its head with its rope down the slip.
 *   raft    the cable ferry: lashed logs under a plank deck riding `deck_y`
 *           on the river, a rail along each long side (the ends open for the
 *           carts), a traveller block over its middle on a bridle from the
 *           rails, and THE FERRY ROPE (`ferry_rope`) sagging from a stout post
 *           on each bank through that block. A gangplank across the gap from
 *           the jetty's end.
 *   stilts  a box with `stilts_h`: its floor frame (sills and joists) on
 *           timber stilts with braces between them; a landing at the door
 *           and steps down to the walkway (or the ground).
 *
 * The WALK: every deck is a walk surface (`surfaces`) — the wild scene's
 * groundAt answers the deck's height over it, so the lord walks out along a
 * jetty, down onto the raft, up the witch's steps — with a SKIRT round a deck
 * over water: just off its edge the bed answers half a metre under the water
 * (too deep to stand: the walk's water test refuses it) and level, so the
 * walk's slope test sees a step, never a cliff, from the deck's own cells.
 * Posts, bollards and the capstan are rects the walk keeps out of.
 */

/** A raised surface the lord walks on: an oriented rect, a ramp along its axis. */
export interface WalkSurface {
  x: number;
  z: number;
  /** Unit axis (its length runs along it). */
  ax: number;
  az: number;
  hl: number;
  hw: number;
  /** Heights at l = -hl and l = +hl. */
  y0: number;
  y1: number;
  /** The water round it, for the skirt (null: on land, no skirt). */
  skirt: number | null;
  /** True: the surface REPLACES the terrain (a cave's floor under the cliff), not max(). */
  replace?: boolean;
}

/** The walk's height over (x, z) from one surface (null: not on it, nor in its skirt). */
export function walkHeight(s: WalkSurface, x: number, z: number, terrainY: number): number | null {
  const dx = x - s.x;
  const dz = z - s.z;
  const l = dx * s.ax + dz * s.az;
  const c = -dx * s.az + dz * s.ax;
  const el = Math.max(0, Math.abs(l) - s.hl);
  const ec = Math.max(0, Math.abs(c) - s.hw);
  const e = Math.hypot(el, ec);
  const t = Math.min(1, Math.max(0, (l + s.hl) / (2 * s.hl || 1)));
  const y = s.y0 + (s.y1 - s.y0) * t;
  if (e <= 0) return s.replace ? y : Math.max(terrainY, y);
  if (s.skirt === null || e > 1.9) return null;
  const low = s.skirt - 0.5;
  if (terrainY >= low) return null;
  let v: number;
  if (e < 0.35) v = y + ((low - y) * e) / 0.35;
  else if (e < 1.4) v = low;
  else v = low + ((terrainY - low) * (e - 1.4)) / 0.5;
  return Math.max(terrainY, v);
}

export interface WaterWorks {
  surfaces: WalkSurface[];
  obstacles: SetPieceObstacle[];
  /** Where nothing of the ground cover may grow up through the timber (decks, the slip, the steps). */
  clears: SetPieceObstacle[];
}

const UP: V3 = [0, 1, 0];
// weathered oak, silver-brown in the sun; dark and wet below the water's mark; weed at it
const DRY: RGB = [0.5, 0.45, 0.38];
const DRY2: RGB = [0.42, 0.37, 0.31];
const WET: RGB = [0.16, 0.15, 0.115];
const WEED: RGB = [0.2, 0.235, 0.13];
const TAR: RGB = [0.2, 0.17, 0.14];
const ROPE: RGB = [0.46, 0.4, 0.3];

interface Frame {
  /** Across (w). */
  X: V3;
  /** Outward, toward the water (−EZ = door_dir). */
  O: V3;
  at(cx: number, cz: number, along: number, across: number, y: number): V3;
}
function frameOf(yawDeg: number): Frame {
  const t = (yawDeg * Math.PI) / 180;
  const X: V3 = [Math.cos(t), 0, Math.sin(t)];
  const O: V3 = [Math.sin(t), 0, -Math.cos(t)];
  return { X, O, at: (cx, cz, along, across, y) => [cx + O[0] * along + X[0] * across, y, cz + O[2] * along + X[2] * across] };
}

export function buildWaterWorks(
  kit: SetPieceKit,
  L: WildLayout,
  groundAt: (x: number, z: number) => number,
  waterAt: (x: number, z: number) => { kind: string; level: number } | null,
): WaterWorks {
  const out: WaterWorks = { surfaces: [], obstacles: [], clears: [] };
  const lm = L.landmark;
  if (!lm) return out;
  const pad = lm.pad_y;
  /** The water's level at (x, z): the renderer's water over it, else the nearest body's, else the sea's. */
  const levelAt = (x: number, z: number): number | null => {
    const w = waterAt(x, z);
    if (w) return w.level;
    let best: number | null = null;
    let bd = 30;
    for (const wa of L.water) {
      let d = Infinity;
      if (wa.line && wa.line.length > 1 && wa.width) d = Math.max(0, lineDist(x, z, wa.line) - wa.width / 2);
      else if (wa.poly && wa.poly.length > 2) d = insidePoly(x, z, wa.poly) ? 0 : Math.max(0, polyDist(x, z, wa.poly));
      else if (wa.kind === 'sea') d = groundAt(x, z) < wa.level ? 0 : 20;
      if (d < bd) {
        bd = d;
        best = wa.level;
      }
    }
    return best ?? L.sea_level;
  };
  const tint = (y: number, lvl: number | null, k: number): RGB => {
    if (lvl === null || y > lvl + 0.35) return vary(k < 0.3 ? DRY2 : DRY, k);
    if (y > lvl - 0.1) return vary(WEED, k, 0.1);
    return vary(WET, k, 0.1);
  };
  /** A post from y0 to y1 at p, banded wet / weed / dry by the water's mark. */
  const post = (x: number, z: number, y0: number, y1: number, d: number, lvl: number | null, k: number) => {
    if (y1 - y0 < 0.05) return;
    const cuts = lvl === null ? [] : [lvl - 0.1, lvl + 0.35].filter((c) => c > y0 + 0.02 && c < y1 - 0.02);
    const ys = [y0, ...cuts, y1];
    for (let i = 0; i + 1 < ys.length; i++) kit.pole([x, ys[i], z], [x, ys[i + 1], z], d * (0.94 + 0.12 * k), tint((ys[i] + ys[i + 1]) / 2, lvl, k));
  };
  let seed = 0;
  const h = (a: number, b = 0) => hash2(seed * 131 + a, b * 17 + 3, 919);

  const rafts = lm.massing.filter((m) => m.shape === 'raft');
  /** Deck tops, for the raft's gangplank and the witch's steps. */
  const deckOf = new Map<WildMass, number>();

  for (const m of lm.massing) {
    seed++;
    if (m.shape === 'jetty') deckOf.set(m, layJetty(m));
    else if (m.shape === 'slip') laySlip(m);
  }
  for (const m of rafts) {
    seed++;
    layRaft(m);
  }
  for (const m of lm.massing) {
    seed++;
    if (m.shape === 'box' && (m.stilts_h ?? 0) > 0) layStilts(m);
  }
  for (const s of out.surfaces) out.clears.push(rectAlong(s.x, s.z, s.ax, s.az, s.hl, s.hw));
  // a fishing shack dries its catch on racks on the landward side
  if (/fish/i.test(lm.kind)) {
    try {
      const racks = layFishRacks(kit, L, lm, groundAt, waterAt);
      out.obstacles.push(...racks.obstacles);
      out.clears.push(...racks.clears);
    } catch (err) {
      console.error('[wild] the fish racks failed:', err);
    }
  }
  return out;

  // ---------------------------------------------------------------------------

  function layJetty(m: WildMass): number {
    const F = frameOf(m.yaw ?? lm!.yaw);
    const hl = m.d / 2;
    const hw = m.w / 2;
    const P = (along: number, across: number, y: number) => F.at(m.x, m.z, along, across, y);
    const outer = P(hl, 0, 0);
    const lvl = levelAt(outer[0], outer[2]) ?? levelAt(m.x, m.z);
    const top = (lvl ?? Math.max(groundAt(outer[0], outer[2]), groundAt(m.x, m.z))) + (m.deck_y ?? 0.7);
    const step = Math.max(1.2, m.pile_step ?? 2.1);
    // the planks: across the deck, a hair apart, each a little different
    const n = Math.max(4, Math.floor(m.d / 0.255));
    for (let i = 0; i < n; i++) {
      const al = -hl + ((i + 0.5) * m.d) / n;
      const k = h(i, 1);
      const p = P(al, (h(i, 2) - 0.5) * 0.06, top - 0.028 + (h(i, 3) - 0.5) * 0.012);
      kit.box(p, F.X, UP, m.w + (h(i, 4) - 0.5) * 0.14, 0.05, (m.d / n) * 0.93, vary(k < 0.2 ? DRY2 : k > 0.9 ? [0.58, 0.53, 0.45] : DRY, h(i, 5), 0.1));
    }
    // the joists under them, the kerbs along the edges
    for (const c of [-hw + 0.18, 0, hw - 0.18]) kit.beam(P(-hl, c, top - 0.155), P(hl, c, top - 0.155), 0.12, 0.2, UP, vary(DRY2, h(7, c + 5)));
    for (const s of [-1, 1]) kit.beam(P(-hl, s * (hw - 0.04), top + 0.04), P(hl - 0.02, s * (hw - 0.04), top + 0.04), 0.1, 0.11, UP, vary(DRY2, h(8, s + 3)));
    // the pile pairs, from the outer end in to the bank
    const pairs: { al: number; y0: number[] }[] = [];
    for (let al = hl - 0.18; al > -hl - 0.01; al -= step) {
      const y0: number[] = [];
      for (const s of [-1, 1]) {
        const p = P(al, s * (hw - 0.1), 0);
        const g = groundAt(p[0], p[2]);
        y0.push(g);
        if (g > top - 0.36) continue; // the bank carries the deck here
        post(p[0], p[2], g - 0.6, top - 0.06, 0.26, lvl, h(al * 10, s + 7));
      }
      pairs.push({ al, y0 });
      if (Math.min(...y0) < top - 0.5) {
        // the headstock across the pair, under the joists
        kit.beam(P(al, -hw - 0.06, top - 0.33), P(al, hw + 0.06, top - 0.33), 0.2, 0.18, F.O, vary(DRY2, h(al * 10, 11)));
      }
    }
    // cross-braces where the piles stand tall: an X across each pair, a diagonal along each side
    pairs.forEach((pr, i) => {
      const low = Math.max(...pr.y0, lvl !== null ? lvl - 0.6 : -Infinity) + 0.15;
      if (top - 0.45 - low > 0.7) {
        const a = P(pr.al, -(hw - 0.1), top - 0.42);
        const b = P(pr.al, hw - 0.1, low);
        const c = P(pr.al, hw - 0.1, top - 0.42);
        const d = P(pr.al, -(hw - 0.1), low);
        const mid = (top - 0.42 + low) / 2;
        kit.beam(a, b, 0.07, 0.13, F.O, tint(mid, lvl, h(i, 21)));
        kit.beam(c, d, 0.07, 0.13, scl(F.O, -1), tint(mid, lvl, h(i, 22)));
      }
      const nx = pairs[i + 1];
      if (!nx) return;
      for (const s of [-1, 1]) {
        const lo = Math.max(pr.y0[s < 0 ? 0 : 1], nx.y0[s < 0 ? 0 : 1], lvl !== null ? lvl - 0.6 : -Infinity) + 0.15;
        if (top - 0.45 - lo < 0.7) continue;
        const up = (i + (s > 0 ? 1 : 0)) % 2 === 0;
        const a = P(pr.al, s * (hw - 0.02), up ? lo : top - 0.42);
        const b = P(nx.al, s * (hw - 0.02), up ? top - 0.42 : lo);
        kit.beam(a, b, 0.07, 0.13, scl(F.X, s), tint((lo + top) / 2, lvl, h(i, 23 + s)));
      }
    });
    // the bollards at the outer end, and a ladder down into the water
    for (const s of [-1, 1]) {
      const p = P(hl - 0.28, s * (hw - 0.24), 0);
      kit.pole([p[0], top - 0.3, p[2]], [p[0], top + 0.62, p[2]], 0.3, vary(TAR, h(31, s)));
      kit.pole([p[0], top + 0.62, p[2]], [p[0], top + 0.68, p[2]], 0.24, vary(TAR, h(32, s)));
      out.obstacles.push({ x: p[0], z: p[2], hw: 0.2, hl: 0.2, yaw: 0 });
    }
    if (lvl !== null && top - lvl > 0.4) {
      const side = h(33) < 0.5 ? -1 : 1;
      const lb = lvl - 0.8;
      for (const r of [-0.22, 0.22]) {
        const p = P(hl + 0.05, side * (hw * 0.4) + r, 0);
        kit.beam([p[0], lb, p[2]], [p[0], top + 0.5, p[2]], 0.05, 0.08, F.O, tint((lb + top) / 2, lvl, h(34, r * 10)));
      }
      for (let y = lb + 0.15; y < top; y += 0.3) {
        kit.pole(P(hl + 0.05, side * (hw * 0.4) - 0.22, y), P(hl + 0.05, side * (hw * 0.4) + 0.22, y), 0.04, tint(y, lvl, h(35, y * 10)));
      }
    }
    // the deck is walked on, and with steps down where its foot stands proud of the bank
    out.surfaces.push({ x: m.x, z: m.z, ax: F.O[0], az: F.O[2], hl, hw, y0: top, y1: top, skirt: lvl });
    const foot = P(-hl, 0, 0);
    const gFoot = groundAt(foot[0], foot[2]);
    const rise = top - gFoot;
    if (rise > 0.3) {
      const k = Math.min(5, Math.ceil(rise / 0.22));
      const run = k * 0.3;
      for (let i = 1; i <= k; i++) {
        const y = top - (rise * i) / (k + 1);
        kit.box(P(-hl - 0.15 - (i - 0.5) * 0.3, 0, y - 0.03), F.X, UP, m.w * 0.8, 0.06, 0.28, vary(DRY, h(41, i)));
      }
      for (const s of [-1, 1]) kit.beam(P(-hl, s * m.w * 0.38, top - 0.05), P(-hl - run - 0.1, s * m.w * 0.38, gFoot - 0.1), 0.06, 0.22, scl(F.X, s), vary(DRY2, h(42, s)));
      const c = P(-hl - run / 2, 0, 0);
      out.surfaces.push({ x: c[0], z: c[2], ax: F.O[0], az: F.O[2], hl: run / 2, hw: m.w * 0.4, y0: gFoot, y1: top, skirt: null });
    }
    return top;
  }

  function laySlip(m: WildMass): void {
    const F = frameOf(m.yaw ?? lm!.yaw);
    const hl = m.d / 2;
    const hw = m.w / 2;
    const P = (along: number, across: number, y: number) => F.at(m.x, m.z, along, across, y);
    const gAt = (along: number, across: number) => {
      const p = P(along, across, 0);
      return groundAt(p[0], p[2]);
    };
    const outer = P(hl, 0, 0);
    const lvl = levelAt(outer[0], outer[2]);
    const seg = 0.9;
    const n = Math.max(3, Math.ceil(m.d / seg));
    // the sleepers across, half bedded in the sand
    for (let i = 0; i <= n; i++) {
      const al = -hl + (i * m.d) / n;
      const g = Math.min(gAt(al, -hw * 0.45), gAt(al, hw * 0.45));
      kit.beam(P(al, -hw * 0.48, g + 0.02), P(al, hw * 0.48, g + 0.02), 0.2, 0.12, UP, tint(g, lvl, h(i, 51)));
    }
    // the runners along it, following the beach down into the water
    for (const s of [-1, 1]) {
      const c = s * hw * 0.32;
      for (let i = 0; i < n; i++) {
        const a0 = -hl + (i * m.d) / n;
        const a1 = -hl + ((i + 1) * m.d) / n;
        const y0 = gAt(a0, c) + 0.15;
        const y1 = gAt(a1, c) + 0.15;
        kit.beam(P(a0 - 0.02, c, y0), P(a1 + 0.02, c, y1), 0.18, 0.16, UP, tint((y0 + y1) / 2, lvl, h(i, 52 + s)));
      }
    }
    // the rollers a keel runs on
    for (let al = -hl + 1.4; al < hl - 0.5; al += 2.6) {
      const y = Math.max(gAt(al, -hw * 0.3), gAt(al, hw * 0.3)) + 0.26;
      kit.pole(P(al, -hw * 0.3 + 0.1, y), P(al, hw * 0.3 - 0.1, y), 0.17, tint(y, lvl, h(al * 10, 55)));
    }
    // the capstan at its head, and its rope down the slip
    const cap = P(-hl - 1.3, 0, 0);
    const g = groundAt(cap[0], cap[2]);
    kit.beam(P(-hl - 1.3, -0.7, g + 0.05), P(-hl - 1.3, 0.7, g + 0.05), 0.2, 0.14, UP, vary(DRY2, h(61)));
    kit.beam(P(-hl - 2.0, 0, g + 0.05), P(-hl - 0.6, 0, g + 0.05), 0.2, 0.14, UP, vary(DRY2, h(62)));
    kit.pole([cap[0], g - 0.3, cap[2]], [cap[0], g + 1.05, cap[2]], 0.3, vary(DRY2, h(63)));
    kit.pole([cap[0], g + 0.3, cap[2]], [cap[0], g + 0.75, cap[2]], 0.46, vary(TAR, h(64)));
    for (const a of [0, Math.PI / 2]) {
      const d: V3 = [Math.cos(a + h(65) * 3) * 0.95, 0, Math.sin(a + h(65) * 3) * 0.95];
      kit.pole([cap[0] - d[0], g + 0.95, cap[2] - d[2]], [cap[0] + d[0], g + 0.95, cap[2] + d[2]], 0.07, vary(DRY, h(66, a)));
    }
    // the rope wound on the drum runs down the slip between the runners
    const r0 = P(-hl - 1.3 + 0.2, 0, g + 0.5);
    const r1 = P(-hl + 3.5, 0, gAt(-hl + 3.5, 0) + 0.2);
    kit.pole(r0, r1, 0.04, ROPE);
    out.obstacles.push({ x: cap[0], z: cap[2], hw: 0.7, hl: 0.7, yaw: 0 });
    const mid = P(-0.65, 0, 0);
    out.clears.push(rectAlong(mid[0], mid[2], F.O[0], F.O[2], hl + 1.9, hw));
  }

  function layRaft(m: WildMass): void {
    const F = frameOf(m.yaw ?? lm!.yaw);
    const hl = m.d / 2;
    const hw = m.w / 2;
    const P = (along: number, across: number, y: number) => F.at(m.x, m.z, along, across, y);
    const lvl = levelAt(m.x, m.z) ?? groundAt(m.x, m.z);
    const top = lvl + (m.deck_y ?? 0.2);
    // the logs, lashed side by side, riding low
    const nl = Math.max(5, Math.round(m.w / 0.31));
    for (let i = 0; i < nl; i++) {
      const c = -hw + ((i + 0.5) * m.w) / nl;
      const j0 = (h(i, 71) - 0.5) * 0.3;
      const j1 = (h(i, 72) - 0.5) * 0.3;
      kit.pole(P(-hl + 0.05 + j0, c, lvl + 0.01), P(hl - 0.05 + j1, c, lvl + 0.01), 0.3, vary([0.3, 0.25, 0.19], h(i, 73), 0.12));
    }
    // the bearers at the ends and the middle, lashed down
    for (const al of [-hl + 0.35, 0, hl - 0.35]) kit.beam(P(al, -hw - 0.05, top - 0.11), P(al, hw + 0.05, top - 0.11), 0.2, 0.08, UP, vary(DRY2, h(al * 10, 74)));
    // the deck: planks along the raft's length (the carts roll over them)
    const np = Math.max(6, Math.round(m.w / 0.27));
    for (let i = 0; i < np; i++) {
      const c = -hw + 0.04 + ((i + 0.5) * (m.w - 0.08)) / np;
      kit.box(P(0, c, top - 0.025), F.O, UP, m.d - 0.1 + (h(i, 75) - 0.5) * 0.12, 0.05, ((m.w - 0.08) / np) * 0.92, vary(h(i, 76) < 0.25 ? DRY2 : DRY, h(i, 77), 0.1));
    }
    // a rail along each long side: posts, a top rail and a mid rail
    const rails: V3[] = [];
    for (const s of [-1, 1]) {
      const c = s * (hw - 0.08);
      const np2 = Math.max(3, Math.round(m.d / 1.3));
      for (let i = 0; i <= np2; i++) {
        const al = -hl + 0.15 + (i * (m.d - 0.3)) / np2;
        const b = P(al, c, top);
        kit.beam(b, [b[0], top + 1.02, b[2]], 0.09, 0.09, F.O, vary(DRY2, h(i, 78 + s)));
      }
      kit.beam(P(-hl + 0.1, c, top + 1.0), P(hl - 0.1, c, top + 1.0), 0.09, 0.07, UP, vary(DRY, h(81, s)));
      kit.beam(P(-hl + 0.1, c, top + 0.55), P(hl - 0.1, c, top + 0.55), 0.07, 0.05, UP, vary(DRY2, h(82, s)));
      rails.push(P(0, c, top + 1.02));
    }
    // the gangplank from the jetty's end, when the raft lies off one
    let jetty: { m: WildMass; top: number } | null = null;
    for (const [jm, jt] of deckOf) {
      const JF = frameOf(jm.yaw ?? lm!.yaw);
      const end = JF.at(jm.x, jm.z, jm.d / 2, 0, 0);
      const d = Math.hypot(end[0] - m.x, end[2] - m.z);
      if (d < hl + 2.5) jetty = { m: jm, top: jt };
    }
    if (jetty) {
      const JF = frameOf(jetty.m.yaw ?? lm!.yaw);
      const end = JF.at(jetty.m.x, jetty.m.z, jetty.m.d / 2 - 0.3, 0, jetty.top + 0.02);
      // the raft's own end nearest the jetty
      const sgn = (end[0] - m.x) * F.O[0] + (end[2] - m.z) * F.O[2] > 0 ? 1 : -1;
      const near = P(sgn * (hl - 0.4), 0, top + 0.02);
      const dir = norm([near[0] - end[0], 0, near[2] - end[2]]);
      const side = cross(UP, dir);
      for (const c of [-0.32, 0, 0.32]) {
        const a: V3 = [end[0] + side[0] * c, end[1], end[2] + side[2] * c];
        const b: V3 = [near[0] + side[0] * c, near[1], near[2] + side[2] * c];
        kit.beam(a, b, 0.3, 0.05, UP, vary(DRY, h(83, c * 10)));
      }
    }
    // the deck is walked on, reaching back over the gap to the jetty
    out.surfaces.push({ x: m.x, z: m.z, ax: F.O[0], az: F.O[2], hl: hl + 0.45, hw: hw - 0.12, y0: top, y1: top, skirt: lvl });
    // THE FERRY ROPE: from a GANTRY on each bank (two posts and a beam over the
    // landing, so the rope's line through the raft never stands a post in the
    // jetty's way) to the traveller block over the raft's middle, sagging
    const fr = L.ferry_rope;
    if (fr && fr.length === 2) {
      const block: V3 = [m.x, top + 2.75, m.z];
      kit.box(block, F.X, UP, 0.24, 0.34, 0.32, vary(TAR, h(85)));
      for (const r of rails) kit.pole([block[0], block[1] - 0.14, block[2]], r, 0.025, ROPE);
      // the gantry's half span: clear of the jetty's deck (or the raft's) with room to pass
      let half = hw + 0.5;
      for (const [jm] of deckOf) half = Math.max(half, jm.w / 2 + 0.6);
      for (const [x, z] of fr as XZ[]) {
        const away = norm([x - m.x, 0, z - m.z]);
        const side = cross(UP, away);
        const head = (gx: number, gz: number) => Math.max(groundAt(gx, gz), lvl + 0.3);
        const tops: number[] = [];
        for (const sd of [-1, 1]) {
          const px = x + side[0] * half * sd;
          const pz = z + side[2] * half * sd;
          const g = groundAt(px, pz);
          const baseY = Math.max(g, lvl - 0.5);
          const topY = head(x, z) + 4.1;
          tops.push(topY);
          post(px, pz, baseY - 0.6, topY + 0.1, 0.3, lvl, h(86, sd + x));
          out.obstacles.push({ x: px, z: pz, hw: 0.3, hl: 0.3, yaw: 0 });
          // a raking strut behind each post
          const st: V3 = [px + away[0] * 1.6, 0, pz + away[2] * 1.6];
          const gs = groundAt(st[0], st[2]);
          kit.beam([st[0], gs - 0.1, st[2]], [px, topY - 1.4, pz], 0.12, 0.14, side, vary(DRY2, h(87, sd + x)));
        }
        const beamY = Math.min(...tops) - 0.05;
        kit.beam([x - side[0] * (half + 0.25), beamY, z - side[2] * (half + 0.25)], [x + side[0] * (half + 0.25), beamY, z + side[2] * (half + 0.25)], 0.22, 0.24, away, vary(DRY2, h(88, x)));
        // the span, sagging; never into the water
        const a: V3 = [x, beamY - 0.1, z];
        const span = Math.hypot(block[0] - x, block[2] - z);
        const sag = Math.min(1.0, 0.03 * span);
        const N = Math.max(6, Math.ceil(span / 1.5));
        let prev = a;
        for (let i = 1; i <= N; i++) {
          const t = i / N;
          const y = Math.max(lvl + 1.6, a[1] + (block[1] - a[1]) * t - sag * 4 * t * (1 - t));
          const p: V3 = [a[0] + (block[0] - a[0]) * t, y, a[2] + (block[2] - a[2]) * t];
          kit.pole(prev, p, 0.045, ROPE);
          prev = p;
        }
      }
    }
  }

  function layStilts(m: WildMass): void {
    const t = ((m.yaw ?? lm!.yaw) * Math.PI) / 180;
    const EX: V3 = [Math.cos(t), 0, Math.sin(t)];
    const EZ: V3 = [-Math.sin(t), 0, Math.cos(t)];
    const hw = m.w / 2;
    const hd = m.d / 2;
    // the floor is at the pad, where the rooms are; the ground under a stilt hut is sunk by stilts_h (wild_map._pad)
    const floor = pad;
    const W = (lx: number, lz: number, y: number): V3 => [m.x + EX[0] * lx + EZ[0] * lz, y, m.z + EX[2] * lx + EZ[2] * lz];
    const lvl = levelAt(m.x, m.z);
    // the stilts round the edge (corners and every ~1.7 m) and down the middle
    const ring: { lx: number; lz: number }[] = [];
    const side = (ax: number, az: number, bx: number, bz: number) => {
      const len = Math.hypot(bx - ax, bz - az);
      const n = Math.max(1, Math.ceil(len / 1.7));
      for (let i = 0; i < n; i++) ring.push({ lx: ax + ((bx - ax) * i) / n, lz: az + ((bz - az) * i) / n });
    };
    const ix = hw - 0.12;
    const iz = hd - 0.12;
    side(-ix, -iz, ix, -iz);
    side(ix, -iz, ix, iz);
    side(ix, iz, -ix, iz);
    side(-ix, iz, -ix, -iz);
    const feet = ring.map((p, i) => {
      const q = W(p.lx, p.lz, 0);
      const g = groundAt(q[0], q[2]);
      post(q[0], q[2], g - 0.5, floor - 0.02, 0.24, lvl, h(i, 91));
      return { q, g };
    });
    if (Math.min(m.w, m.d) > 3.2) {
      const along = m.w >= m.d;
      const len = along ? m.w : m.d;
      const n = Math.max(1, Math.ceil(len / 1.9));
      for (let i = 1; i < n; i++) {
        const u = -len / 2 + (i * len) / n;
        const q = along ? W(u, 0, 0) : W(0, u, 0);
        post(q[0], q[2], groundAt(q[0], q[2]) - 0.5, floor - 0.02, 0.22, lvl, h(i, 92));
      }
    }
    // braces between neighbouring stilts, alternating
    feet.forEach((f, i) => {
      const nx = feet[(i + 1) % feet.length];
      const lo = Math.max(f.g, nx.g) + 0.25;
      if (floor - 0.35 - lo < 0.5) return;
      const up = i % 2 === 0;
      const a: V3 = [f.q[0], up ? lo : floor - 0.32, f.q[2]];
      const b: V3 = [nx.q[0], up ? floor - 0.32 : lo, nx.q[2]];
      const mid: V3 = [(f.q[0] + nx.q[0]) / 2 - m.x, 0, (f.q[2] + nx.q[2]) / 2 - m.z];
      kit.beam(a, b, 0.07, 0.12, norm(mid), tint((lo + floor) / 2, lvl, h(i, 93)));
    });
    // the floor frame: sills round the edge, a hair proud of the walls, and the joists across
    const sill = (a: V3, b: V3, n: V3) => kit.beam(a, b, 0.24, 0.2, n, vary(DRY2, h(a[0] * 7, b[2] * 7)));
    for (const s of [-1, 1]) {
      sill(W(-hw - 0.12, s * (hd + 0.02), floor - 0.12), W(hw + 0.12, s * (hd + 0.02), floor - 0.12), UP);
      sill(W(s * (hw + 0.02), -hd - 0.12, floor - 0.12), W(s * (hw + 0.02), hd + 0.12, floor - 0.12), UP);
    }
    // (no joists across the middle: the walls' box closes the floor from below, and the
    // rooms inside are at the pad - joists there crossed the room when the shell lifted)
    // the landing at the door and the steps down to the walkway (or the ground)
    const D: V3 = lm!.door_dir ? norm([lm!.door_dir[0], 0, lm!.door_dir[1]]) : [Math.sin(t), 0, -Math.cos(t)];
    const T = cross(UP, D);
    const door = lm!.door;
    const at = (a: number, c: number, y: number): V3 => [door[0] + D[0] * a + T[0] * c, y, door[1] + D[2] * a + T[2] * c];
    const LD = 1.1;
    const LW = 1.8;
    for (let k = 0; k < 6; k++) {
      const a = 0.05 + ((k + 0.5) * LD) / 6;
      kit.box(at(a, 0, floor - 0.025), T, UP, LW, 0.05, (LD / 6) * 0.92, vary(DRY, h(k, 95), 0.1));
    }
    for (const c of [-LW / 2 + 0.1, LW / 2 - 0.1]) {
      kit.beam(at(0, c, floor - 0.12), at(LD, c, floor - 0.12), 0.12, 0.18, UP, vary(DRY2, h(c * 10, 96)));
      const p = at(LD - 0.1, c, 0);
      post(p[0], p[2], groundAt(p[0], p[2]) - 0.5, floor + 0.95, 0.16, lvl, h(c * 10, 97));
      // a hand rail along each side of the landing
      kit.beam(at(0.1, c, floor + 0.92), at(LD - 0.1, c, floor + 0.92), 0.07, 0.07, UP, vary(DRY, h(c * 10, 98)));
    }
    out.surfaces.push({ x: at(LD / 2, 0, 0)[0], z: at(LD / 2, 0, 0)[2], ax: D[0], az: D[2], hl: LD / 2, hw: LW / 2 - 0.15, y0: floor, y1: floor, skirt: null });
    // the foot of the steps: on the walkway's deck when it runs under them, else the ground
    let bottom = groundAt(...(xz(at(LD + 1.2, 0, 0))));
    for (const s of out.surfaces) {
      const p = at(LD + 1.2, 0, 0);
      const y = walkHeight({ ...s, skirt: null }, p[0], p[2], -Infinity);
      if (y !== null && Number.isFinite(y) && s.y0 < floor - 0.2) bottom = Math.max(bottom, y);
    }
    const rise = floor - bottom;
    if (rise > 0.25) {
      const k = Math.max(2, Math.ceil(rise / 0.23));
      const run = Math.min(2.6, Math.max(0.9, rise * 0.95));
      for (const c of [-0.5, 0.5]) kit.beam(at(LD - 0.02, c, floor - 0.04), at(LD + run, c, bottom - 0.05), 0.24, 0.06, scl(T, c > 0 ? 1 : -1), vary(DRY2, h(c * 10, 99)));
      for (let i = 1; i < k; i++) {
        const f = i / k;
        kit.box(at(LD + run * f, 0, floor - rise * f - 0.025), T, UP, 1.0, 0.05, 0.26, vary(DRY, h(i, 100), 0.1));
      }
      // a hand rail down one side
      const rc = h(101) < 0.5 ? -0.55 : 0.55;
      kit.beam(at(LD - 0.05, rc, floor + 0.92), at(LD + run, rc, bottom + 0.9), 0.06, 0.06, UP, vary(DRY, h(102)));
      const bp = at(LD + run, rc, 0);
      kit.beam([bp[0], bottom - 0.3, bp[2]], [bp[0], bottom + 0.95, bp[2]], 0.09, 0.09, D, vary(DRY2, h(103)));
      const mid = at(LD + run / 2, 0, 0);
      out.surfaces.push({ x: mid[0], z: mid[2], ax: -D[0], az: -D[2], hl: run / 2, hw: 0.5, y0: bottom, y1: floor, skirt: null });
    }
  }
}

const scl = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
const xz = (p: V3): [number, number] => [p[0], p[2]];

/** Nav rects for a landmark's solid blocks that stand OUTSIDE its footprint (a cove's store, a lean-to on a jetty's bank). */
export function massRects(lm: WildLandmark): SetPieceObstacle[] {
  const out: SetPieceObstacle[] = [];
  for (const m of lm.massing) {
    // (a mine's headframe stands over its shaft: the walk keeps off the collar and the legs)
    if (m.shape !== 'box' && m.shape !== 'lean_to' && m.shape !== 'tower' && m.shape !== 'headframe') continue;
    const t = ((m.yaw ?? lm.yaw) * Math.PI) / 180;
    if (m.shape === 'tower') {
      const r = m.r_base ?? m.w / 2;
      out.push({ x: m.x, z: m.z, hw: r * 0.9, hl: r * 0.9, yaw: 0 });
      continue;
    }
    // interiorNav's frame: local x (cos yaw, sin yaw) = the block's w axis
    out.push(rectAlong(m.x, m.z, -Math.sin(t), Math.cos(t), (m.d || m.w) / 2, m.w / 2));
  }
  return out;
}
