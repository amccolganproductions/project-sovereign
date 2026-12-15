/**
 * DOOR STYLES — which head a castle's doorways wear, and the arch they turn.
 *
 * The player (2026-10-18, after a Normandy castle): "basically none of the
 * doors were actually square". So a castle's doors MIX three heads:
 *
 *   square   a flat lintel on dressed jambs (kept, and dressed better)
 *   round    a semicircular (Romanesque) head
 *   pointed  a two-centred Gothic head
 *
 * Each castle has its own WEIGHTS over them, leaning to its window arch
 * (backend castle_style `window_arch`): a pointed-window castle is mostly
 * pointed doors, a round one mostly round, both with some square — and how
 * much square, and how much of the other arch, is the castle's own roll.
 * Each door's head is a pure hash of the castle's seed and the door's stable
 * key, so a door looks the same on every load. Never a draw from a shared
 * rng stream: an extra draw would shift every later roll in the world.
 *
 * The interior storeys (tiers/InteriorTier.ts) and the settlement tier's keep
 * (render/settlementBuildings.ts keepBlock) both call this module; the keep's
 * main entrance is one key (KEEP_ENTRANCE_KEY) in both, so the arch seen from
 * the bailey is the arch stood under inside.
 *
 * Pure: no imports. castleWindows and settlementMeshes import from here.
 */

export type ArchKind = 'round' | 'pointed';
type P2 = [number, number];

/**
 * An arch curve over a unit light (springing points at x = ±0.5, y = 0),
 * grown `grow` outward, from the right springing to the left one. Round: a
 * semicircle. Pointed: two arcs of radius `r` (1 = equilateral) meeting on
 * the axis, each centred `r` in from its own springing; a grown curve is
 * concentric with its intrados. `seg` segments a side.
 *
 * THE one arch curve: the castle windows' lights, hoods and rings
 * (castleWindows.ts, where it was born) and the doors' heads all turn on it.
 */
export function archCurve(arch: ArchKind, grow: number, seg: number, r: number): P2[] {
  const pts: P2[] = [];
  if (arch === 'round') {
    const R = 0.5 + grow;
    for (let i = 0; i <= seg * 2; i++) {
      const a = (i / (seg * 2)) * Math.PI;
      pts.push([Math.cos(a) * R, Math.sin(a) * R]);
    }
    return pts;
  }
  const c = 0.5 - r; // the right arc's centre
  const R = r + grow;
  const top = Math.acos(Math.min(1, -c / R)); // where it meets the axis
  const right: P2[] = [];
  for (let i = 0; i <= seg; i++) {
    const a = (i / seg) * top;
    right.push([c + Math.cos(a) * R, Math.sin(a) * R]);
  }
  right[right.length - 1] = [0, right[right.length - 1][1]];
  pts.push(...right);
  for (let i = seg - 1; i >= 0; i--) pts.push([-right[i][0], right[i][1]]);
  return pts;
}

export type DoorStyle = 'square' | ArchKind;

/** A door's pointed head: arcs of 0.8 span. Between the equilateral (1.0,
 *  the windows') and a drop arch — the Normandy door's proportion, and it
 *  keeps the springing above a walking head on a narrow door. */
export const DOOR_POINTED_R = 0.8;

/** The keep's main entrance: one key inside and out (module note). */
export const KEEP_ENTRANCE_KEY = 'keep-entrance';

/** FNV-1a over a string, to [0, 1). */
export function hashUnit(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967296;
}

export interface DoorWeights {
  square: number;
  round: number;
  pointed: number;
}

/** A castle's stable seed: its Keep lot's place in the grounds layout (the
 *  same numbers the settlement tier and the interior's keep_lot carry), else
 *  whatever stable id the caller has. */
export function castleDoorSeed(lot: { x?: number; z?: number } | null | undefined, fallback: string): string {
  if (lot && typeof lot.x === 'number' && typeof lot.z === 'number') {
    return `lot:${lot.x.toFixed(2)},${lot.z.toFixed(2)}`;
  }
  return `id:${fallback}`;
}

/**
 * A castle's weights over the three heads. Its lean (the window arch) takes
 * ~60%; square doors ~15-45% by the castle's roll; the other arch ~3-15%.
 */
export function castleDoorWeights(seed: string, lean: ArchKind): DoorWeights {
  const sq = 0.3 * (0.5 + hashUnit(`${seed}|w:square`)); // 0.15 .. 0.45
  const other = 0.09 * (0.3 + 1.4 * hashUnit(`${seed}|w:other`)); // ~0.03 .. 0.15
  const main = 0.62;
  const sum = sq + other + main;
  return lean === 'pointed'
    ? { square: sq / sum, round: other / sum, pointed: main / sum }
    : { square: sq / sum, round: main / sum, pointed: other / sum };
}

/** One door's head: a pure hash of the castle seed and the door's key.
 *  `arched` (a keep's great entrance) never draws square. */
export function pickDoorStyle(seed: string, w: DoorWeights, key: string, arched = false): DoorStyle {
  const sq = arched ? 0 : w.square;
  const sum = sq + w.round + w.pointed;
  const u = hashUnit(`${seed}|door:${key}`) * sum;
  if (u < sq) return 'square';
  return u < sq + w.round ? 'round' : 'pointed';
}

/**
 * DOOR RUNS — a corridor's doors are one style (player, 2026-10-18: "along a
 * wing they are the same type? I just don't want it arbitrary"). So an
 * ordinary door's head is not hashed from the door itself but from its RUN:
 * the circulation room it opens off, on its level. Different corridors still
 * hash differently, and every run draws through the castle's own weights, so
 * the castle's lean still shows across the keep.
 *
 * Circulation, by rank (room_role from the plan, else the room's name):
 *   3  passages, corridors, landings, galleries (not a chapel's gallery),
 *      the gate passage, the screens passage
 *   2  wall-walks (battlements)
 *   1  open courts (the doors round a court are a run per SIDE of it, so each
 *      range facing the court reads as its own wing), stairs, an antechamber
 * Rank-3 and rank-2 rooms joined by a door on the same level are ONE run (the
 * keep's Passage and its Landing are one bent corridor).
 *
 * A door takes the run of its higher-ranked side. Between two rooms that are
 * not circulation at all (a chamber into a hall, a solar into its closet, a
 * cell into the gaol) it takes the run of the LARGER room by floor area —
 * the more public room, whose wall the doors line — ties broken by the
 * smaller room id, so the rule is stable. The run is then keyed by that
 * room's id alone (`runKey`), so every chamber door lining a hall matches.
 */
export interface RunRoom {
  id: string;
  name: string;
  level: number;
  /** blob.room_role (the plan's room kind), when the payload carries it. */
  role?: string | null;
  /** Floor area, m². */
  area: number;
  /** Axis-aligned bounds, for the side of a court a door stands on. */
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
}

const COURT_ROLES = new Set(['courtyard', 'inner_court', 'kitchen_court', 'pleasance']);

/** An open court by name ("Courtyard", "Inner Court", "Bailey"; never a
 *  "Courtier's ..." room). `n` lower-cased. */
function isCourtName(n: string): boolean {
  return /(^|\s)court(yard)?($|\s)|bailey/.test(n);
}

/** A room's circulation rank (above): 0 = not circulation. */
export function circulationRank(role: string | null | undefined, name: string): number {
  const r = role ?? '';
  const n = name.toLowerCase();
  if (/chapel/.test(n)) return 0;
  if (r === 'mural_passage' || r === 'long_gallery' || r === 'gate_passage'
    || /passage|corridor|landing|gallery|screens/.test(n)) return 3;
  if (r === 'battlements' || /wall-?walk/.test(n)) return 2;
  if (COURT_ROLES.has(r) || isCourtName(n)) return 1;
  if (r === 'stairs' || r === 'antechamber' || /^stairs?$|stair|antechamber/.test(n)) return 1;
  return 0;
}

/**
 * Builds the door → run resolver for one building. `doors` are its room
 * pairs (each CONNECTS_TO direction may appear; order does not matter).
 * The resolver returns the run's stable key, or null when neither room is
 * known (the caller then falls back to the door's own key).
 */
export function doorRuns(
  rooms: RunRoom[],
  doors: { from?: string; to?: string }[],
): (from: string | undefined, to: string | undefined, x: number, z: number) => string | null {
  const byId = new Map(rooms.map((r) => [r.id, r]));
  const rank = new Map(rooms.map((r) => [r.id, circulationRank(r.role, r.name)]));
  // Union the corridor-class rooms (rank >= 2) a door joins on one level.
  const parent = new Map<string, string>();
  const find = (id: string): string => {
    let p = parent.get(id) ?? id;
    while (p !== (parent.get(p) ?? p)) p = parent.get(p) ?? p;
    parent.set(id, p);
    return p;
  };
  for (const d of doors) {
    const a = d.from ? byId.get(d.from) : undefined;
    const b = d.to ? byId.get(d.to) : undefined;
    if (!a || !b || a.level !== b.level) continue;
    if ((rank.get(a.id) ?? 0) < 2 || (rank.get(b.id) ?? 0) < 2) continue;
    const ra = find(a.id);
    const rb = find(b.id);
    if (ra !== rb) {
      // The smaller id roots the run: stable whatever order doors arrive in.
      if (ra < rb) parent.set(rb, ra);
      else parent.set(ra, rb);
    }
  }
  return (from, to, x, z) => {
    const a = from ? byId.get(from) : undefined;
    const b = to ? byId.get(to) : undefined;
    if (!a && !b) return null;
    let pick: RunRoom;
    if (!a || !b) pick = (a ?? b) as RunRoom;
    else {
      const ka = rank.get(a.id) ?? 0;
      const kb = rank.get(b.id) ?? 0;
      if (ka !== kb) pick = ka > kb ? a : b;
      else if (ka > 0 || Math.abs(a.area - b.area) < 1e-6) pick = a.id < b.id ? a : b;
      else pick = a.area > b.area ? a : b;
    }
    const k = rank.get(pick.id) ?? 0;
    if (k >= 2) return `run:${pick.level}:${find(pick.id)}`;
    if (k === 1 && (COURT_ROLES.has(pick.role ?? '') || isCourtName(pick.name.toLowerCase()))) {
      // A court: the side of it the door stands on (its nearest edge).
      const dW = Math.abs(x - pick.minX);
      const dE = Math.abs(pick.maxX - x);
      const dS = Math.abs(z - pick.minZ);
      const dN = Math.abs(pick.maxZ - z);
      const m = Math.min(dW, dE, dS, dN);
      const side = m === dW ? 'w' : m === dE ? 'e' : m === dS ? 's' : 'n';
      return `run:${pick.level}:${pick.id}#${side}`;
    }
    return `run:${pick.level}:${pick.id}`;
  };
}

/** The rise of a door head over its springing, as a fraction of its span. */
export function archRiseFrac(style: DoorStyle): number {
  if (style === 'round') return 0.5;
  if (style === 'pointed') return Math.sqrt(DOOR_POINTED_R - 0.25);
  return 0;
}

/**
 * A door head's curve in METRES over a clear span `span`: springing at
 * y = 0, x centred, from the right springing to the left, grown `grow`
 * metres outward (concentric). Empty for a square head.
 */
export function doorArch(style: DoorStyle, span: number, grow: number, seg: number): P2[] {
  if (style === 'square') return [];
  const r = style === 'pointed' ? DOOR_POINTED_R : 0.5;
  return archCurve(style, grow / span, seg, r).map(([x, y]) => [x * span, y * span] as P2);
}

/** Height of a curve (as doorArch returns it) over x; 0 beyond its feet.
 *  Each half is monotonic in x, so a linear search finds the segment. */
export function curveYAt(pts: P2[], x: number): number {
  for (let i = 0; i + 1 < pts.length; i++) {
    const [x0, y0] = pts[i];
    const [x1, y1] = pts[i + 1];
    if ((x <= x0 && x >= x1) || (x >= x0 && x <= x1)) {
      const t = x0 === x1 ? 0 : (x - x0) / (x1 - x0);
      return y0 + (y1 - y0) * t;
    }
  }
  return 0;
}
