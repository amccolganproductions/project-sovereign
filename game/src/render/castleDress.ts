/**
 * THE CASTLE'S DRESSING — what both of a keep's pipelines must agree on.
 *
 * A keep is drawn twice. The settlement tier and the keep's roof view build it
 * from the plan's massing boxes (render/settlementBuildings.ts, through
 * render/keepShell.ts); the keep's storey views build it from the plan's real
 * rooms (tiers/InteriorTier.ts). Where the two meet — a window's opening, the
 * dressed stone round it — the numbers live HERE, once, so neither can drift
 * from the other.
 *
 * The shared half draws nothing. The constants are the geometry; the emitters
 * write unit-box instance matrices into a caller's buffer (the same row layout
 * the settlement builder's buckets write, and Babylon's Matrix: three scaled
 * axes and the translation), so each pipeline keeps its own sources,
 * materials and colours. The second half (THE STOREYS' DRESSING) is the
 * storey views' own: it fits that dressing to walls built from rooms.
 */

import { Mesh, MeshBuilder, VertexData, type Scene, type StandardMaterial } from '@babylonjs/core';
import { distToRing, pointInRing } from '../world/geometry';
import { frontWinding } from './settlementMeshes';

/** A window's kind, as the plan serves it (backend db/castle_plan.py
 *  choose_window_kind). */
export type WindowKind = 'arrow_slit' | 'square_light' | 'lancet' | 'mullioned';

// ---------------------------------------------------------------------------
// The opening
// ---------------------------------------------------------------------------

/** Top of the masonry under every window: the opening starts here, measured
 *  up from its storey's floor. */
export const WIN_SILL = 0.9;

/** Top of the opening — where the masonry over it starts — by kind, above
 *  its storey's floor. */
export const WIN_HEADS: Record<WindowKind, number> = {
  arrow_slit: 2.4,
  square_light: 2.0,
  lancet: 2.9,
  mullioned: 2.3,
};

/** MIRROR: backend db/castle_plan.py emit_interior — every window is served
 *  as a 1.5 m quad along its wall (0.24 across it), whatever its kind. */
export const WIN_PLAN_LEN = 1.5;

/** The share of a window's long side the interior cuts its wall for: the
 *  hole is a hand's width narrower than the quad the plan serves. */
export const WIN_CUT_FRACTION = 0.9;

/**
 * The width of the HOLE each kind opens in its wall. The kind dresses the
 * hole — the interior's frame (winFrame) sets two slots, a square light, a
 * lancet or a pair of mullioned lights INSIDE it — but never sizes it: the
 * wall is cut for the plan's quad, and the plan serves every kind at one
 * length. So every kind opens the same 1.35 m, and a surround, which frames
 * the hole, is the same width on all of them.
 */
export const WIN_OPENING_W: Record<WindowKind, number> = {
  arrow_slit: WIN_PLAN_LEN * WIN_CUT_FRACTION,
  square_light: WIN_PLAN_LEN * WIN_CUT_FRACTION,
  lancet: WIN_PLAN_LEN * WIN_CUT_FRACTION,
  mullioned: WIN_PLAN_LEN * WIN_CUT_FRACTION,
};

// ---------------------------------------------------------------------------
// The surround
// ---------------------------------------------------------------------------

/**
 * A DRESSED SURROUND: two jambs and a head of dressed stone round a window,
 * on the wall's outward face (the settlement builder's `surround`).
 *
 *   band   the jambs' width and the head's height
 *   depth  the stone's depth, centred ON the face plane: 5 cm proud of it and
 *          5 cm into it, so no face of it lies in the wall's
 *   lap    how far a jamb overlaps the opening it frames
 *
 * The jambs ABUT the head, they do not run up inside it: a jamb stops at the
 * head's soffit and the head spans both jambs. They used to rise the full
 * band into the head, one depth, one face plane — three coplanar faces
 * (front, top, outer end) per corner, a flicker at every dressed window of a
 * castle seen close (zfight bench, 2026-09-23, commit 170cd0c). The union is
 * the same stone.
 */
export const SURROUND = { band: 0.18, depth: 0.1, lap: 0.02 } as const;

/** An arrow slit is a slot in the masonry: it has no surround (as the
 *  settlement tier draws it). */
export const hasSurround = (kind: WindowKind): boolean => kind !== 'arrow_slit';

/** One unit-box instance from its horizontal axis `(ux, uz)` (along the face)
 *  and outward normal `(nx, nz)`: x along, y up, z out — a right-handed basis
 *  (along x up = out), never a mirror. */
function pushBox(
  out: number[],
  ux: number, uz: number, nx: number, nz: number,
  sx: number, sy: number, sz: number,
  cx: number, cy: number, cz: number,
): void {
  out.push(
    ux * sx, 0, uz * sx, 0,
    0, sy, 0, 0,
    nx * sz, 0, nz * sz, 0,
    cx, cy, cz, 1,
  );
}

/** One stone of a surround in the face's own plane: a0..a1 along the face
 *  from the opening's centre, y0..y1 up from the storey's floor. */
export interface SurroundRect {
  a0: number;
  a1: number;
  y0: number;
  y1: number;
}

/**
 * A surround's stones, in the face's plane: the two jambs (sill to head,
 * lapping the opening by `lap`) and the head (a band over the opening, across
 * both jambs). Empty for a kind with none.
 */
export function surroundRects(kind: WindowKind, sill: number, head: number, width: number = WIN_OPENING_W[kind]): SurroundRect[] {
  if (!hasSurround(kind) || head - sill < 0.05) return [];
  const { band, lap } = SURROUND;
  const out: SurroundRect[] = [];
  for (const s of [-1, 1]) {
    const a = s * (width / 2 + band / 2 - lap);
    out.push({ a0: a - band / 2, a1: a + band / 2, y0: sill, y1: head });
  }
  const half = width / 2 + band - lap;
  out.push({ a0: -half, a1: half, y0: head, y1: head + band });
  return out;
}

/**
 * Write a window's surround into `out` as unit-box instance matrices (its
 * surroundRects, `SURROUND.depth` deep, centred on the face). Returns how many
 * it wrote (0 for a kind with none).
 *
 *   (px, pz)   the opening's centre ON the wall's outward face plane
 *   (nx, nz)   the face's outward normal (unit, horizontal)
 *   floorY     the storey's floor; `sill` and `head` are measured from it
 *   width      the opening's width (default: the kind's WIN_OPENING_W)
 */
export function pushSurround(
  out: number[],
  px: number, pz: number, nx: number, nz: number,
  floorY: number, sill: number, head: number, kind: WindowKind,
  width: number = WIN_OPENING_W[kind],
): number {
  // Along the face: cross(UP, N) — so that along x UP = N.
  const ux = nz;
  const uz = -nx;
  const rects = surroundRects(kind, sill, head, width);
  for (const r of rects) {
    const a = (r.a0 + r.a1) / 2;
    pushBox(
      out, ux, uz, nx, nz, r.a1 - r.a0, r.y1 - r.y0, SURROUND.depth,
      px + ux * a, floorY + (r.y0 + r.y1) / 2, pz + uz * a,
    );
  }
  return rects.length;
}

// ===========================================================================
// THE WALLS (tiers/InteriorTier.ts builds them; backend db/keep_dims.py mirrors)
// ===========================================================================

/**
 * A TALL CASTLE'S WALLS: how thick, and where they stand.
 *
 * The user, 2026-09-24, after the A/B of the one-castle work: the towers and
 * walls looked TOO FAT — the storey views' outer walls were 1.6 m thick and
 * grew wholly OUTWARD from the room outline (outward face 1.43 m out, inner
 * face 0.17 in), and the outside had been made to follow them. The decision:
 * "a mix of thinner walls and to have walls grow inward and outward
 * (compromise, 50% each way) — just need to make sure they are still
 * functional rooms". So every OUTER wall (open air beyond it) and every COURT
 * wall (a court, or open air over one) of a tall castle stands CENTRED on its
 * room's outline, half its thickness outside the room and half inside:
 *
 *   outer          the castle's outer walls
 *   court          a wall onto a court
 *   turret         either, in a TURRET ROOM (isTurretRoom): a stair room, or a
 *                  small round or polygon room — a 1.4 m-apothem stair turret
 *                  must keep room inside for its 0.9 m spiral treads
 *   turretApothem  a round or polygon room whose inscribed circle is smaller
 *                  than this is a turret room
 *
 * A shared partition is untouched (WALL_THICKNESS, half each side), and so is
 * every building that is not a tall castle.
 *
 * THE ONE PLACE these numbers live on the client: InteriorTier builds its
 * walls from them (and the doors, windows, furniture, people and stairs that
 * meet them), castleBackdrop grows the worn apron round the keep by the outer
 * face, and backend db/keep_dims.py mirrors them — pinned by
 * castle_shell_sweep.parity, as keep_dims_probe pins LEVEL_HEIGHT — so the
 * settlement tier's and the roof view's keep grow each block face to the
 * storeys' outward face. Derive from these; never write a face distance down.
 */
export const CASTLE_WALL = { outer: 1.0, court: 0.6, turret: 0.6, turretApothem: 2.0 } as const;

/** How far a castle wall's OUTWARD face stands outside its room's outline:
 *  centred, half its thickness (keep_dims.wall_face). */
export const wallFaceOut = (thickness: number): number => thickness / 2;

/** How far a castle wall's INWARD face stands inside its room's outline: the
 *  rest of it. */
export const wallFaceIn = (thickness: number): number => thickness - wallFaceOut(thickness);

/**
 * The radius of the largest circle a ring holds (keep_dims.inscribed_radius,
 * shapely's maximum_inscribed_circle): a regular polygon's apothem, a cut
 * drum's widest clear. A grid over the ring's bounds finds the deepest point,
 * then a shrinking pattern search walks it to the millimetre.
 */
export function inscribedRadius(ring: [number, number][]): number {
  return inscribedCircle(ring).r;
}

/** inscribedRadius's circle: its radius and its centre (the ring's deepest
 *  point — where a spiral stair has the most room to turn). */
export function inscribedCircle(ring: [number, number][]): { r: number; x: number; z: number } {
  if (ring.length < 3) return { r: 0, x: ring[0]?.[0] ?? 0, z: ring[0]?.[1] ?? 0 };
  let x0 = Infinity;
  let x1 = -Infinity;
  let z0 = Infinity;
  let z1 = -Infinity;
  for (const [x, z] of ring) {
    x0 = Math.min(x0, x);
    x1 = Math.max(x1, x);
    z0 = Math.min(z0, z);
    z1 = Math.max(z1, z);
  }
  const step = Math.max(x1 - x0, z1 - z0) / 40;
  if (!(step > 0)) return { r: 0, x: x0, z: z0 };
  let best = 0;
  let bx = (x0 + x1) / 2;
  let bz = (z0 + z1) / 2;
  const at = (x: number, z: number): number => (pointInRing(x, z, ring) ? distToRing(x, z, ring) : -1);
  for (let x = x0 + step / 2; x < x1; x += step) {
    for (let z = z0 + step / 2; z < z1; z += step) {
      const d = at(x, z);
      if (d > best) {
        best = d;
        bx = x;
        bz = z;
      }
    }
  }
  for (let h = step; h > 0.0005; ) {
    let moved = false;
    for (const [dx, dz] of [[h, 0], [-h, 0], [0, h], [0, -h], [h, h], [h, -h], [-h, h], [-h, -h]]) {
      const d = at(bx + dx, bz + dz);
      if (d > best) {
        best = d;
        bx += dx;
        bz += dz;
        moved = true;
        break;
      }
    }
    if (!moved) h /= 2;
  }
  return { r: best, x: bx, z: bz };
}

/**
 * A TURRET ROOM, whose outer and court walls are CASTLE_WALL.turret
 * (keep_dims.is_turret_room): a SMALL stair room — its plan role, or a stair
 * kind — or a SMALL round or polygon room (more than four corners): its
 * inscribed circle under CASTLE_WALL.turretApothem. A stair cell, a stair
 * turret, a small drum, an oriel bay; not a tower storey that is one great
 * stair hall, whose facade would step in from the storeys over and under it.
 * The radius is read to the centimetre on both sides of the mirror, so a
 * room of exactly the apothem (a 4 m stair) is never a turret on one side and
 * not on the other. The caller leaves out open-air rooms (a court, a walk).
 */
export function isTurretRoom(ring: [number, number][], role: unknown, stairKind: unknown): boolean {
  const stair = role === 'stairs' || (typeof stairKind === 'string' && stairKind !== '');
  if (!stair && ring.length <= 4) return false;
  return Math.round(inscribedRadius(ring) * 100) / 100 < CASTLE_WALL.turretApothem;
}

// ===========================================================================
// THE STOREYS' DRESSING (tiers/InteriorTier.ts)
// ===========================================================================
//
// The keep's storey views build their walls from the plan's rooms, and a
// keep's outer and court walls wear the castle's stone outside (shellSkin.ts)
// but none of the dressing the settlement tier's keep wears round them. This
// is that dressing, fitted to walls that are boxes posed by a cutaway rather
// than one box per massing block:
//
// - a dressed SURROUND at every window on an outer or court wall (above);
// - a STRING COURSE at each floor line over grade, as the settlement keep
//   lays one at each of its floor lines;
// - a BATTERED PLINTH along the foot of the grade storey.
//
// All of it is laid along the storey's OUTWARD FACES, read off its wall boxes
// rather than its room rings: a face is the outward side of an outer or court
// wall box where no other wall stands in front of it and no room lies beyond
// it, found by probing along it (the boxes abut and never overlap —
// InteriorTier's resolveOverlaps), and coplanar faces are merged into runs
// across the pieces a wall is chunked into. Where two runs meet is a CORNER:
// convex (the facade turns away), re-entrant (it turns in) or a drum's shallow
// joint — and every piece of dressing is cut, stopped or stepped there so that
// no two ever share a plane.
//
// It FOLLOWS THE CUTAWAY: a wall the cutaway lowers to its sill drops the
// surrounds on it and cuts its plinth down under the lowered top; the courses
// sit at the floor line, under any cut, and never move. It is the storey's own
// (tracked with its walls), unpickable, and stands out of doors.

/** A string course: 0.24 tall and 0.11 proud, centred on the floor line.
 *  MIRROR: settlementBuildings keepBlock (`W + 0.22, 0.24, L + 0.22`). It is
 *  laid 5 cm into the wall behind it (`embed`) so no face of it lies in the
 *  wall's. */
export const COURSE = { h: 0.24, proud: 0.11, embed: 0.05 } as const;

/**
 * The battered plinth along the grade storey's foot: a raked prism
 * (createBatterRake) laid so that only its OUTER rake shows — 28 cm proud at
 * its foot, which is 20 cm into the earth (the grade floor stands 6 cm over
 * it), raked back to an 8 cm ledge at 0.85 m, under every window's sill.
 *
 * Its back is SQUARE, `embed` behind the face, inside the wall it dresses.
 * It used to be the settlement kit's batter prism, raked on both sides, whose
 * inner rake ran 0.72 m into the wall behind it — hidden in the 1.6 m walls
 * of the time, and through the inner face of a 0.6 m court or turret wall
 * since the walls were thinned and centred (CASTLE_WALL).
 *
 *   foot   proud of the face at its foot
 *   top    proud at its top (the ledge)
 *   sink   its foot below the storey's floor
 *   rise   its top above the floor: under WIN_SILL, so no opening is filled
 *   low    its top when the cutaway cuts its wall down to the sill (0.55):
 *          under the cut wall's top, every hDrop included, or the two tops
 *          would share a plane
 *   short  how far short of a run's end it stops (the settlement curtain's
 *          batter does the same: flush, its end faces lay over the wall's)
 *   embed  how far behind the face its back stands: inside the thinnest wall
 *          that carries one (CASTLE_WALL.court and .turret, 0.6), deep enough
 *          that where two runs' prisms run on past a drum's joint to cross,
 *          the back of each stays in the other's wall — and NOT half of that
 *          wall: resolveOverlaps' fillers split a 0.6 wall at 0.3, and the
 *          back lay in their faces (zfight bench, 2026-09-24)
 */
export const BATTER = { foot: 0.28, top: 0.08, sink: 0.26, rise: 0.85, low: 0.5, short: 0.02, embed: 0.27 } as const;

/** How far over the masonry's soffit a surround's head starts when the
 *  opening is a real hole in the wall (the storeys'): at the soffit, the
 *  head's underside would lie in it for the 5 cm it sits in the wall. */
export const SURROUND_HOLE_LIFT = 0.01;

/** One wall box of a storey, as the dressing sees it. */
export interface DressWall {
  /** The box's centre in plan. */
  cx: number;
  cz: number;
  /** Unit direction along its length. */
  ux: number;
  uz: number;
  /** Unit outward normal (away from its room). */
  nx: number;
  nz: number;
  /** Half its length and half its depth. */
  hl: number;
  hd: number;
  /** Its bottom and top above the storey's floor (the masonry over an
   *  opening starts off the floor). */
  y0: number;
  y1: number;
  cls: 'outer' | 'court' | 'shared';
  /** A corner fill: a square one's far end is outward too (it is the notch
   *  at a convex corner); a drum joint's is not. */
  fill?: 'square' | 'shallow';
}

/** A window of the storey, for its surround. */
export interface DressWindow {
  /** The opening's centre ON the wall's outward face plane. */
  x: number;
  z: number;
  /** Unit outward normal. */
  nx: number;
  nz: number;
  kind: WindowKind;
  /** The opening's width. */
  width: number;
}

/** A stretch of one wall's outward face that nothing covers, s0..s1 along
 *  its run. */
interface FacePiece {
  wall: number;
  s0: number;
  s1: number;
}

type EndKind = 'free' | 'square' | 'shallow' | 'inner';

/**
 * A straight run of outward face: the plane N·p = d, from s0 to s1 along
 * A = (N.z, -N.x) — cross(UP, N), so (A, UP, N) is never a mirror.
 */
export interface FaceRun {
  nx: number;
  nz: number;
  d: number;
  s0: number;
  s1: number;
  cls: 'outer' | 'court';
  pieces: FacePiece[];
  /** What each end (0 at s0, 1 at s1) meets, and the cosine of the turn
   *  there (N·N' of the run it meets). */
  end: [EndKind, EndKind];
  endCos: [number, number];
}

/** A unit-box instance in a face's frame: x along A, y up, z out along N. */
function pushFrame(
  out: number[],
  nx: number, nz: number,
  sx: number, sy: number, sz: number,
  cx: number, cy: number, cz: number,
): void {
  pushBox(out, nz, -nx, nx, nz, sx, sy, sz, cx, cy, cz);
}

/** A uniform grid over a storey's wall boxes, to ask what stands where. */
class WallGrid {
  private static readonly CELL = 2;
  private readonly cells = new Map<number, number[]>();

  constructor(private readonly walls: DressWall[], use: (w: DressWall) => boolean) {
    const C = WallGrid.CELL;
    walls.forEach((w, i) => {
      if (!use(w)) return;
      const ex = Math.abs(w.ux) * w.hl + Math.abs(w.nx) * w.hd;
      const ez = Math.abs(w.uz) * w.hl + Math.abs(w.nz) * w.hd;
      for (let gx = Math.floor((w.cx - ex) / C); gx <= Math.floor((w.cx + ex) / C); gx++) {
        for (let gz = Math.floor((w.cz - ez) / C); gz <= Math.floor((w.cz + ez) / C); gz++) {
          const key = gx * 100003 + gz;
          const list = this.cells.get(key);
          if (list) list.push(i);
          else this.cells.set(key, [i]);
        }
      }
    });
  }

  /** Is (x, z) inside a box — by more than 2 mm — other than `self`? */
  covered(x: number, z: number, self: number): boolean {
    const C = WallGrid.CELL;
    const list = this.cells.get(Math.floor(x / C) * 100003 + Math.floor(z / C));
    if (!list) return false;
    for (const i of list) {
      if (i === self) continue;
      const w = this.walls[i];
      const dx = x - w.cx;
      const dz = z - w.cz;
      if (
        Math.abs(dx * w.ux + dz * w.uz) < w.hl - 0.002
        && Math.abs(dx * w.nx + dz * w.nz) < w.hd - 0.002
      ) {
        return true;
      }
    }
    return false;
  }
}

/** A wall that stands on the storey's floor, full enough to carry a course
 *  and a plinth (a sill under a window is 0.9 m). */
const onFloor = (w: DressWall) => w.y0 < 0.01 && w.y1 > 0.3 && w.hl > 0.005 && w.hd > 0.005;

/** A wall that rises to the storey's head — over a door or a window too:
 *  what carries the facade on up to the floor line above (a sill does not). */
const toHead = (w: DressWall) => w.y1 > 2 && w.hl > 0.005 && w.hd > 0.005;

/**
 * The storey's outward face runs: the outward faces of its outer and court
 * wall boxes that stand on its floor (or, with `use` = 'head', that rise to its
 * wall head), where no other such box stands in front and no room of the
 * storey lies beyond (`inRoom`), merged across coplanar pieces, with what
 * each run's ends meet.
 */
export function faceRuns(
  walls: DressWall[], inRoom: (x: number, z: number) => boolean, use: 'floor' | 'head' = 'floor',
): FaceRun[] {
  const pick = use === 'floor' ? onFloor : toHead;
  const grid = new WallGrid(walls, pick);
  const PROBE = 0.03;
  type Raw = FacePiece & { nx: number; nz: number; d: number; cls: 'outer' | 'court' };
  const raw: Raw[] = [];
  const addFace = (
    wi: number, ox: number, oz: number, nx: number, nz: number, half: number, cls: 'outer' | 'court',
  ) => {
    const ax = nz;
    const az = -nx;
    const free = (t: number) => {
      const px = ox + ax * t + nx * PROBE;
      const pz = oz + az * t + nz * PROBE;
      return !grid.covered(px, pz, wi) && !inRoom(px, pz);
    };
    // Bisect a change between lo (state loFree) and hi to half a millimetre.
    const edge = (lo: number, hi: number, loFree: boolean) => {
      for (let k = 0; k < 12 && hi - lo > 0.0005; k++) {
        const mid = (lo + hi) / 2;
        if (free(mid) === loFree) lo = mid;
        else hi = mid;
      }
      return (lo + hi) / 2;
    };
    const d = ox * nx + oz * nz;
    const s = ox * ax + oz * az;
    const push = (t0: number, t1: number) => {
      if (t1 - t0 >= 0.02) raw.push({ wall: wi, s0: s + t0, s1: s + t1, nx, nz, d, cls });
    };
    const n = Math.max(2, Math.ceil((2 * half) / 0.1));
    let start: number | null = null;
    let prevT = -half;
    let prevFree = false;
    for (let i = 0; i <= n; i++) {
      const t = -half + (2 * half * i) / n;
      const f = free(t);
      if (i === 0) {
        if (f) start = t;
      } else if (f !== prevFree) {
        const at = edge(prevT, t, prevFree);
        if (f) start = at;
        else if (start !== null) {
          push(start, at);
          start = null;
        }
      }
      prevT = t;
      prevFree = f;
    }
    if (start !== null) push(start, half);
  };
  walls.forEach((w, i) => {
    if (!pick(w) || (w.cls !== 'outer' && w.cls !== 'court')) return;
    addFace(i, w.cx + w.nx * w.hd, w.cz + w.nz * w.hd, w.nx, w.nz, w.hl, w.cls);
    if (w.fill === 'square') addFace(i, w.cx + w.ux * w.hl, w.cz + w.uz * w.hl, w.ux, w.uz, w.hd, w.cls);
  });
  // Merge coplanar pieces that touch: cluster by direction and plane (a
  // tolerance, not a rounded key — two coplanar walls must never straddle a
  // rounding boundary), then sweep each cluster along its line.
  const clusters: Raw[][] = [];
  for (const p of raw) {
    const c = clusters.find((k) =>
      Math.abs(k[0].nx - p.nx) < 1e-3 && Math.abs(k[0].nz - p.nz) < 1e-3 && Math.abs(k[0].d - p.d) < 0.005);
    if (c) c.push(p);
    else clusters.push([p]);
  }
  const runs: FaceRun[] = [];
  for (const c of clusters) {
    c.sort((a, b) => a.s0 - b.s0);
    let r: FaceRun | null = null;
    for (const p of c) {
      if (r && p.s0 <= r.s1 + 0.005) {
        r.s1 = Math.max(r.s1, p.s1);
        r.pieces.push({ wall: p.wall, s0: p.s0, s1: p.s1 });
        continue;
      }
      r = {
        nx: p.nx, nz: p.nz, d: p.d, s0: p.s0, s1: p.s1, cls: p.cls,
        pieces: [{ wall: p.wall, s0: p.s0, s1: p.s1 }],
        end: ['free', 'free'], endCos: [1, 1],
      };
      runs.push(r);
    }
  }
  // The corners: two run ends at one point. Going out of this run's end along
  // D, the other run's normal N' tells the turn: N'·D > 0 is a convex corner
  // (square, or a drum's shallow joint), N'·D < 0 a re-entrant one.
  const ends = runs.flatMap((r, ri) => ([0, 1] as const).map((e) => {
    const s = e === 0 ? r.s0 : r.s1;
    const sign = e === 0 ? -1 : 1;
    return { ri, e, x: r.nz * s + r.nx * r.d, z: -r.nx * s + r.nz * r.d, dx: r.nz * sign, dz: -r.nx * sign };
  }));
  for (const a of ends) {
    const ra = runs[a.ri];
    for (const b of ends) {
      if (b.ri === a.ri || Math.abs(b.x - a.x) > 0.03 || Math.abs(b.z - a.z) > 0.03) continue;
      const rb = runs[b.ri];
      const turn = rb.nx * a.dx + rb.nz * a.dz;
      const back = ra.nx * b.dx + ra.nz * b.dz;
      const cos = ra.nx * rb.nx + ra.nz * rb.nz;
      if (turn > 0.05 && back > 0.05) {
        ra.end[a.e] = Math.abs(cos) < 0.02 ? 'square' : 'shallow';
        ra.endCos[a.e] = cos;
        break;
      }
      if (turn < -0.05 && back < -0.05) {
        ra.end[a.e] = 'inner';
        ra.endCos[a.e] = cos;
      }
    }
  }
  return runs;
}

/** tan of half the turn whose cosine is `c`. */
const tanHalf = (c: number) => Math.sqrt(Math.max(0, 1 - c) / Math.max(1e-6, 1 + c));

/**
 * Which step down a face's dressing takes, by its direction. Faces square to
 * the building (`ref`, radians) take 0 or 1 by their quarter turn, so two
 * faces that meet at a right angle never share one; any other face (a
 * drum's) takes 2..4 by its twelfth. Where two faces' dressing meets without
 * being cut to one another — a re-entrant valley's two plinths, a drum's
 * joints — their ledges and courses then stand a centimetre or more apart
 * instead of in one plane.
 */
function stepOf(nx: number, nz: number, ref: number): number {
  const a = Math.atan2(nz, nx) - ref;
  const q = a / (Math.PI / 2);
  const qr = Math.round(q);
  if (Math.abs(q - qr) < 1e-3) return ((qr % 2) + 2) % 2;
  const t = Math.round(a / (Math.PI / 6));
  return 2 + (((t % 3) + 3) % 3);
}
const STEP = 0.01;

type Rect = { a0: number; a1: number; c0: number; c1: number };

/** p minus q, in up to four rects (settlementBuildings' ledgesIn cut). */
function subtract(p: Rect, q: Rect): Rect[] {
  if (q.a0 >= p.a1 || q.a1 <= p.a0 || q.c0 >= p.c1 || q.c1 <= p.c0) return [p];
  const out: Rect[] = [];
  if (q.a0 > p.a0) out.push({ a0: p.a0, a1: q.a0, c0: p.c0, c1: p.c1 });
  if (q.a1 < p.a1) out.push({ a0: q.a1, a1: p.a1, c0: p.c0, c1: p.c1 });
  const a0 = Math.max(p.a0, q.a0);
  const a1 = Math.min(p.a1, q.a1);
  if (q.c0 > p.c0) out.push({ a0, a1, c0: p.c0, c1: q.c0 });
  if (q.c1 < p.c1) out.push({ a0, a1, c0: q.c1, c1: p.c1 });
  return out;
}

/**
 * The string course at a storey's floor line, as unit-box instance matrices
 * and one run index per box (its colour's key): along every run of the
 * storey that the storey BELOW carries up to that line in the same plane
 * (`below`: its head runs, which run on over its doors and windows) — a
 * course marks a floor line on one facade; over a lower range's roof, or
 * where the upper wall stands proud of the lower, there is none. It turns every convex corner
 * (both ends run on past it, and the later is cut), and where two courses
 * would cross — a corner, a re-entrant valley — the later is cut to the
 * earlier, as settlementBuildings' ledges are. A drum's faces step instead.
 */
/** A window a string course breaks round: its face (outward normal, plane
 *  N·p = d), its centre along the face (A = cross(UP, N)), its stone's half
 *  width, and its height from sill to top (world y). */
export interface CourseHole {
  nx: number;
  nz: number;
  d: number;
  s: number;
  half: number;
  y0: number;
  y1: number;
}

export function courseBoxes(
  runs: FaceRun[], below: FaceRun[], floorY: number, ref: number, holes: readonly CourseHole[] = [],
): { mats: number[]; keys: number[] } {
  const mats: number[] = [];
  const keys: number[] = [];
  const { h, proud, embed } = COURSE;
  const laid: { nx: number; nz: number; r: Rect }[] = [];
  runs.forEach((r, ri) => {
    const spans: [number, number][] = [];
    for (const b of below) {
      if (Math.abs(b.nx - r.nx) > 1e-3 || Math.abs(b.nz - r.nz) > 1e-3 || Math.abs(b.d - r.d) > 0.03) continue;
      const lo = Math.max(r.s0, b.s0);
      const hi = Math.min(r.s1, b.s1);
      if (hi - lo > 0.05) spans.push([lo, hi]);
    }
    spans.sort((p, q) => p[0] - q[0]);
    const merged: [number, number][] = [];
    for (const sp of spans) {
      const m = merged[merged.length - 1];
      if (m && sp[0] <= m[1] + 0.01) m[1] = Math.max(m[1], sp[1]);
      else merged.push([sp[0], sp[1]]);
    }
    const step = stepOf(r.nx, r.nz, ref);
    const square = step < 2;
    const drop = square ? 0 : step * STEP;
    // Past a convex corner the course runs on to meet its neighbour; at a
    // re-entrant one it stops in the other face's plane (whose face turns
    // the other way); at a free end — a doorway, the notch of a corner with
    // no fill, a step where the wall thickens — it stops a centimetre short:
    // flush, the 5 cm it is laid into the wall lay in the wall's exposed end.
    const ext = (e: 0 | 1) => {
      if (r.end[e] === 'square') return proud;
      if (r.end[e] === 'shallow') return proud * tanHalf(r.endCos[e]) + 0.01;
      if (r.end[e] === 'free') return -0.01;
      return 0;
    };
    const ax = r.nz;
    const az = -r.nx;
    for (const [lo, hi] of merged) {
      // Where the storey below stops carrying the facade, the course stops a
      // centimetre short too: that wall's end is exposed under it.
      const a0 = lo <= r.s0 + 0.03 ? lo - ext(0) : lo + 0.01;
      const a1 = hi >= r.s1 - 0.03 ? hi + ext(1) : hi - 0.01;
      if (a1 - a0 < 0.05) continue;
      const rect: Rect = { a0, a1, c0: r.d - embed, c1: r.d + proud };
      let pieces: Rect[] = [rect];
      // A window rising through the floor line (an open-roof hall's great
      // window, crowned up to 6 m over its floor) breaks the course: it
      // stops a hand's breadth clear of the window's stone either side.
      for (const w of holes) {
        if (Math.abs(w.nx - r.nx) > 1e-3 || Math.abs(w.nz - r.nz) > 1e-3 || Math.abs(w.d - r.d) > 0.3) continue;
        if (w.y1 <= floorY - h / 2 || w.y0 >= floorY + h / 2) continue;
        const q: Rect = { a0: w.s - w.half - 0.05, a1: w.s + w.half + 0.05, c0: r.d - 1, c1: r.d + 1 };
        pieces = pieces.flatMap((p) => subtract(p, q));
      }
      if (square) {
        for (const q of laid) {
          const par = Math.abs(q.nx * r.nx + q.nz * r.nz);
          if (par > 1e-3 && par < 1 - 1e-3) continue;
          // q's corners, taken into this run's frame.
          let qa0 = Infinity;
          let qa1 = -Infinity;
          let qc0 = Infinity;
          let qc1 = -Infinity;
          for (const qa of [q.r.a0, q.r.a1]) {
            for (const qc of [q.r.c0, q.r.c1]) {
              const x = q.nz * qa + q.nx * qc;
              const z = -q.nx * qa + q.nz * qc;
              const a = x * ax + z * az;
              const c = x * r.nx + z * r.nz;
              qa0 = Math.min(qa0, a);
              qa1 = Math.max(qa1, a);
              qc0 = Math.min(qc0, c);
              qc1 = Math.max(qc1, c);
            }
          }
          const qr: Rect = { a0: qa0, a1: qa1, c0: qc0, c1: qc1 };
          pieces = pieces.flatMap((p) => subtract(p, qr));
        }
        laid.push({ nx: r.nx, nz: r.nz, r: rect });
      }
      for (const p of pieces) {
        if (p.a1 - p.a0 < 0.005 || p.c1 - p.c0 < 0.005) continue;
        const am = (p.a0 + p.a1) / 2;
        const cm = (p.c0 + p.c1) / 2;
        pushFrame(
          mats, r.nx, r.nz, p.a1 - p.a0, h - 2 * drop, p.c1 - p.c0,
          ax * am + r.nx * cm, floorY, az * am + r.nz * cm,
        );
        keys.push(ri);
      }
    }
  });
  return { mats, keys };
}

/** One stretch of plinth on one wall piece, full height and cut down. */
interface BatterPiece {
  wall: number;
  run: number;
  full: number[];
  low: number[];
  /** `full` cut STEP short at its start, its end, and both (see batterPieces). */
  shortened: [number[], number[], number[]];
  /** The wall of the piece it joins along its run before and after it (-1: none). */
  prev: number;
  next: number;
}

/** A square convex corner's plinth, between the two walls it meets. */
interface BatterCorner {
  walls: [number, number];
  run: number;
  full: number[];
  low: number[];
}

/** The plinth's rake (proud of its face) at `y` above its foot. */
const rakeAt = (y: number) => BATTER.foot - (BATTER.foot - BATTER.top) * (y / (BATTER.sink + BATTER.rise));

/**
 * The battered plinth along a storey's runs: one prism per wall piece (so the
 * cutaway can cut each with its own wall), stopping short at a run's free
 * ends and re-entrant corners, running on past a drum's joints until the two
 * cross, and meeting a corner frustum (createBatterCorner) at every square
 * convex corner.
 *
 * Only the outer rake shows. The prism (createBatterRake) is `foot + embed`
 * deep, its back `embed` behind the face and its foot `foot` proud of it; its
 * rake runs to the ledge at the full height (BATTER_RAKE_TOP.full) and, cut
 * down with a lowered wall, to the rake at the cut (a second mesh, .low).
 */
function batterPieces(
  runs: FaceRun[], floorY: number, ref: number,
): { pieces: BatterPiece[]; corners: BatterCorner[] } {
  const { foot, sink, rise, low, short, embed } = BATTER;
  const pieces: BatterPiece[] = [];
  const corners: BatterCorner[] = [];
  const yb = floorY - sink;
  const prism = (r: FaceRun, a0: number, a1: number, yt: number, out: number[]) => {
    const H = yt - yb;
    const c = r.d + (foot - embed) / 2;
    const am = (a0 + a1) / 2;
    pushFrame(out, r.nx, r.nz, a1 - a0, H, foot + embed, r.nz * am + r.nx * c, yb + H / 2, -r.nx * am + r.nz * c);
  };
  runs.forEach((r, ri) => {
    const drop = stepOf(r.nx, r.nz, ref) * STEP;
    const endShift = (e: 0 | 1) => (r.end[e] === 'shallow' ? -(foot * tanHalf(r.endCos[e]) + 0.02) : short);
    const lo = r.s0 + endShift(0);
    const hi = r.s1 - endShift(1);
    // Each piece starts where the last ended: two walls whose faces share a
    // plane over a stretch would otherwise lay two identical prisms there.
    let cursor = -Infinity;
    let before: BatterPiece | null = null;
    for (const p of r.pieces) {
      const a0 = Math.max(cursor, p.s0 <= r.s0 + 1e-3 ? lo : p.s0);
      const a1 = p.s1 >= r.s1 - 1e-3 ? hi : p.s1;
      if (a1 - a0 < 0.05) continue;
      const joined = before !== null && Math.abs(a0 - cursor) < 1e-6;
      cursor = a1;
      const full: number[] = [];
      const cut: number[] = [];
      prism(r, a0, a1, floorY + rise - drop, full);
      prism(r, a0, a1, floorY + low - drop, cut);
      // Stood beside a wall the cutaway has lowered, the full prism's end
      // lay in the standing wall's end face — laid bare above the lowered
      // one's top — over the depth it is let into the wall. So it is also
      // cut a centimetre short at that end, for the pose to take.
      const shortened: [number[], number[], number[]] = [[], [], []];
      prism(r, a0 + STEP, a1, floorY + rise - drop, shortened[0]);
      prism(r, a0, a1 - STEP, floorY + rise - drop, shortened[1]);
      prism(r, a0 + STEP, a1 - STEP, floorY + rise - drop, shortened[2]);
      const piece: BatterPiece = { wall: p.wall, run: ri, full, low: cut, shortened, prev: -1, next: -1 };
      if (joined && before) {
        piece.prev = before.wall;
        before.next = p.wall;
      }
      pieces.push(piece);
      before = piece;
    }
  });
  // Square convex corners: one frustum each, built from the lower-numbered of
  // the two runs that meet there.
  const e = short;
  const size = foot + e;
  const off = (foot - e) / 2;
  runs.forEach((r, ri) => {
    for (const end of [0, 1] as const) {
      if (r.end[end] !== 'square') continue;
      const s = end === 0 ? r.s0 : r.s1;
      const dx = end === 0 ? -r.nz : r.nz;
      const dz = end === 0 ? r.nx : -r.nx;
      const cx = r.nz * s + r.nx * r.d;
      const cz = -r.nx * s + r.nz * r.d;
      const at = (o: FaceRun, os: number) =>
        Math.abs(o.nz * os + o.nx * o.d - cx) < 0.03 && Math.abs(-o.nx * os + o.nz * o.d - cz) < 0.03;
      const oi = runs.findIndex((o, k) => k !== ri && o.nx * dx + o.nz * dz > 0.99 && (at(o, o.s0) || at(o, o.s1)));
      if (oi < ri) continue; // none (-1), or the other run builds it
      const o = runs[oi];
      const wa = end === 0 ? r.pieces[0].wall : r.pieces[r.pieces.length - 1].wall;
      const wb = at(o, o.s0) ? o.pieces[0].wall : o.pieces[o.pieces.length - 1].wall;
      // The frustum's x runs out along D (the other face's normal) and its z
      // out along N — when that frame is right-handed (x cross UP = z: N is
      // (-D.z, D.x)); else the two swap, the frustum being symmetric in them.
      let X: [number, number] = [dx, dz];
      let Z: [number, number] = [r.nx, r.nz];
      if (r.nz * dx - r.nx * dz < 0) {
        X = [r.nx, r.nz];
        Z = [dx, dz];
      }
      const put = (out: number[], height: number) => {
        out.push(
          X[0] * size, 0, X[1] * size, 0,
          0, height, 0, 0,
          Z[0] * size, 0, Z[1] * size, 0,
          cx + (X[0] + Z[0]) * off, yb + height / 2, cz + (X[1] + Z[1]) * off, 1,
        );
      };
      const full: number[] = [];
      const cut: number[] = [];
      put(full, sink + rise);
      put(cut, sink + low);
      corners.push({ walls: [wa, wb], run: ri, full, low: cut });
    }
  });
  return { pieces, corners };
}

/**
 * The plinth's corner at a square convex corner: the quadrant between the
 * two prisms' stopped ends, raked on its two outer faces as they are, from
 * the full square at its foot to a square `top` of it at its head (both
 * anchored at the corner's inner edge). Unit-cube bounds, as every source the
 * kit's wall material textures must be (archSurface.ts); x and z are the two
 * outward directions, so it is symmetric in them. Flat-shaded, wound for
 * Babylon's front face as the kit's meshes are (settlementMeshes).
 */
export function createBatterCorner(scene: Scene, name: string, top: number): Mesh {
  type V3 = [number, number, number];
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const idx: number[] = [];
  const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const norm = (a: V3): V3 => {
    const l = Math.hypot(a[0], a[1], a[2]) || 1;
    return [a[0] / l, a[1] / l, a[2] / l];
  };
  const poly = (pts: V3[], out: V3) => {
    let n = norm(cross(sub(pts[1], pts[0]), sub(pts[2], pts[0])));
    if (dot(n, out) < 0) n = [-n[0], -n[1], -n[2]];
    const base = pos.length / 3;
    for (const p of pts) {
      pos.push(p[0], p[1], p[2]);
      nrm.push(n[0], n[1], n[2]);
      uv.push(0, 0);
    }
    for (let i = 1; i + 1 < pts.length; i++) {
      const g = dot(cross(sub(pts[i], pts[0]), sub(pts[i + 1], pts[0])), n) * frontWinding();
      if (g >= 0) idx.push(base, base + i, base + i + 1);
      else idx.push(base, base + i + 1, base + i);
    }
  };
  const lo = -0.5;
  const hi = 0.5;
  const t = -0.5 + Math.max(0, Math.min(1, top));
  const k = 1 - (t - lo);
  poly([[hi, lo, lo], [hi, lo, hi], [t, hi, t], [t, hi, lo]], [1, k, 0]);
  poly([[lo, lo, hi], [hi, lo, hi], [t, hi, t], [lo, hi, t]], [0, k, 1]);
  poly([[lo, lo, lo], [lo, lo, hi], [lo, hi, t], [lo, hi, lo]], [-1, 0, 0]);
  poly([[lo, lo, lo], [hi, lo, lo], [t, hi, lo], [lo, hi, lo]], [0, 0, -1]);
  if (t - lo > 1e-3) poly([[lo, hi, lo], [t, hi, lo], [t, hi, t], [lo, hi, t]], [0, 1, 0]);
  poly([[lo, lo, lo], [hi, lo, lo], [hi, lo, hi], [lo, lo, hi]], [0, -1, 0]);
  const m = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.indices = idx;
  vd.applyToMesh(m);
  return m;
}

/**
 * The plinth's prism along a run: a unit cube whose back (-z) is square and
 * whose front (+z, out along the face's normal) rakes from the full depth at
 * its foot to `top` of it at its head. x runs along the face, y up. Unit-cube
 * bounds, as every source the kit's wall material textures must be
 * (archSurface.ts); flat-shaded, wound for Babylon's front face as the kit's
 * meshes are (settlementMeshes).
 */
export function createBatterRake(scene: Scene, name: string, top: number): Mesh {
  type V3 = [number, number, number];
  const pos: number[] = [];
  const nrm: number[] = [];
  const uv: number[] = [];
  const idx: number[] = [];
  const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const norm = (a: V3): V3 => {
    const l = Math.hypot(a[0], a[1], a[2]) || 1;
    return [a[0] / l, a[1] / l, a[2] / l];
  };
  const poly = (pts: V3[], out: V3) => {
    let n = norm(cross(sub(pts[1], pts[0]), sub(pts[2], pts[0])));
    if (dot(n, out) < 0) n = [-n[0], -n[1], -n[2]];
    const base = pos.length / 3;
    for (const p of pts) {
      pos.push(p[0], p[1], p[2]);
      nrm.push(n[0], n[1], n[2]);
      uv.push(0, 0);
    }
    for (let i = 1; i + 1 < pts.length; i++) {
      const g = dot(cross(sub(pts[i], pts[0]), sub(pts[i + 1], pts[0])), n) * frontWinding();
      if (g >= 0) idx.push(base, base + i, base + i + 1);
      else idx.push(base, base + i + 1, base + i);
    }
  };
  const lo = -0.5;
  const hi = 0.5;
  const t = -0.5 + Math.max(0, Math.min(1, top));
  const k = 1 - (t - lo);
  poly([[lo, lo, hi], [hi, lo, hi], [hi, hi, t], [lo, hi, t]], [0, k, 1]);
  poly([[lo, lo, lo], [hi, lo, lo], [hi, hi, lo], [lo, hi, lo]], [0, 0, -1]);
  for (const x of [lo, hi]) poly([[x, lo, lo], [x, lo, hi], [x, hi, t], [x, hi, lo]], [Math.sign(x), 0, 0]);
  if (t - lo > 1e-3) poly([[lo, hi, lo], [hi, hi, lo], [hi, hi, t], [lo, hi, t]], [0, 1, 0]);
  poly([[lo, lo, lo], [hi, lo, lo], [hi, lo, hi], [lo, lo, hi]], [0, -1, 0]);
  const m = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.uvs = uv;
  vd.indices = idx;
  vd.applyToMesh(m);
  return m;
}

/** What a storey's dressing is built from. */
export interface StoreyDressOpts {
  scene: Scene;
  /** Mesh name prefix (`castledress:z1`). */
  name: string;
  /** The settlement kit's wall material: the dressing is ITS stone. */
  material: StandardMaterial;
  floorY: number;
  /** The storey's wall boxes, index for index with the walls the cutaway
   *  poses (its `lowered` flags are read by the same index). */
  walls: DressWall[];
  /** Is (x, z) inside one of the storey's rooms (not an open-air one)? */
  inRoom: (x: number, z: number) => boolean;
  /** The windows that take a surround. */
  windows: DressWindow[];
  /** The storey below's HEAD runs (its `headRuns`: its facades as they rise
   *  to this storey's floor line, over its doors and windows): the courses
   *  are laid where it carries a facade on. Null: no courses (the grade
   *  storey, or a style without). */
  below: FaceRun[] | null;
  /** Windows the courses break round (a great window rising through a
   *  floor line). */
  holes?: readonly CourseHole[];
  /** Lay the battered plinth (the grade storey). */
  batter: boolean;
  /** The building's own quarter turn (radians): its faces square to it. */
  ref: number;
  /** The instance colour of a piece: tint and the kit's layer/weather alpha. */
  colour: (part: 'course' | 'surround' | 'batter', key: number) => readonly number[];
}

/**
 * ONE STOREY'S DRESSING: its courses, surrounds and plinth, in the kit's wall
 * stone, posed with its walls by the cutaway. Nothing of it is pickable and
 * nothing carries a room item, so the GPU picker's ID pass never draws it.
 * Sources are unit meshes with thin instances: one box source for the courses
 * and surrounds, and on the grade storey the kit's batter prism and the two
 * corner frusta.
 */
export class StoreyDress {
  /** Its facades at its floor: the plinth's and its own course's runs. */
  readonly runs: FaceRun[];
  /** Its facades at its wall head, for the course of the storey above. */
  readonly headRuns: FaceRun[];
  readonly meshes: Mesh[] = [];
  private readonly trim: Mesh;
  private readonly batter: Mesh | null = null;
  private readonly batterLow: Mesh | null = null;
  private readonly cornerFull: Mesh | null = null;
  private readonly cornerLow: Mesh | null = null;
  private courseMats: number[] = [];
  /** Each course box's run (courseBoxes `keys`). */
  private courseRuns: number[] = [];
  private courseCols: number[] = [];
  private readonly floorY: number;
  private readonly ref: number;
  private readonly courseCol: (key: number) => readonly number[];
  /** Each surround GROUP (shown together, or neither, while the cutaway
   *  lowers) and each window's own stones in it (`parts`: a window whose
   *  wall a lower wing's shell covers goes alone, render/keepCover.ts). */
  private readonly surrounds: {
    hosts: number[]; mats: number[]; col: readonly number[]; parts: { hosts: number[]; n: number }[];
  }[] = [];
  private readonly walls: DressWall[];
  private readonly plinth: { pieces: BatterPiece[]; corners: BatterCorner[] } = { pieces: [], corners: [] };

  constructor(o: StoreyDressOpts) {
    this.walls = o.walls;
    this.floorY = o.floorY;
    this.ref = o.ref;
    this.courseCol = (k: number) => o.colour('course', k);
    this.runs = faceRuns(o.walls, o.inRoom);
    this.headRuns = faceRuns(o.walls, o.inRoom, 'head');
    const mk = (m: Mesh) => {
      m.material = o.material;
      m.isPickable = false;
      m.setEnabled(false);
      this.meshes.push(m);
      return m;
    };
    this.trim = mk(MeshBuilder.CreateBox(`${o.name}:trim`, { size: 1 }, o.scene));
    this.setCourses(o.below, o.holes);
    // Surrounds, each with the walls it stands on, so it goes when any of
    // them is lowered. Two windows close together on one face (two rooms'
    // windows either side of a partition) share their stone: their jambs and
    // heads overlapped in the face's one plane, a flicker down the pier
    // between them. So such windows are one GROUP — shown together, or
    // neither — and each stone is cut to the stones already laid, in the
    // face's plane, as settlementBuildings cuts its ledges.
    const { band, depth } = SURROUND;
    type Win = { w: DressWindow; wi: number; s: number; d: number; head: number; hosts: number[] };
    const wins: Win[] = [];
    o.windows.forEach((w, wi) => {
      if (!hasSurround(w.kind)) return;
      const head = WIN_HEADS[w.kind] + SURROUND_HOLE_LIFT;
      const ax = w.nz;
      const az = -w.nx;
      const s = w.x * ax + w.z * az;
      const d = w.x * w.nx + w.z * w.nz;
      const reach = w.width / 2 + band;
      const hosts: number[] = [];
      o.walls.forEach((wl, i) => {
        if (wl.hl < 0.005 || wl.nx * w.nx + wl.nz * w.nz < 0.99) return;
        const fd = (wl.cx + wl.nx * wl.hd) * w.nx + (wl.cz + wl.nz * wl.hd) * w.nz;
        if (Math.abs(fd - d) > 0.05) return;
        if (Math.abs(wl.cx * ax + wl.cz * az - s) >= wl.hl + reach - 0.001) return;
        if (wl.y1 <= WIN_SILL + 0.01 || wl.y0 >= head + band) return;
        hosts.push(i);
      });
      wins.push({ w, wi, s, d, head, hosts });
    });
    // Group: one face (direction and plane), stones within reach of touching.
    const group = wins.map((_, i) => i);
    const root = (i: number): number => (group[i] === i ? i : (group[i] = root(group[i])));
    for (let i = 0; i < wins.length; i++) {
      for (let j = i + 1; j < wins.length; j++) {
        const a = wins[i];
        const b = wins[j];
        if (Math.abs(a.w.nx - b.w.nx) > 1e-3 || Math.abs(a.w.nz - b.w.nz) > 1e-3 || Math.abs(a.d - b.d) > 0.01) continue;
        if (Math.abs(a.s - b.s) < (a.w.width + b.w.width) / 2 + 2 * band + 0.01) group[root(i)] = root(j);
      }
    }
    const groups = new Map<number, Win[]>();
    wins.forEach((w, i) => {
      const g = groups.get(root(i));
      if (g) g.push(w);
      else groups.set(root(i), [w]);
    });
    for (const g of groups.values()) {
      g.sort((a, b) => a.s - b.s);
      const { nx, nz } = g[0].w;
      const d = g[0].d;
      type R = { a0: number; a1: number; y0: number; y1: number };
      const laid: R[] = [];
      const mats: number[] = [];
      const parts: { hosts: number[]; n: number }[] = [];
      for (const win of g) {
        const from = mats.length;
        for (const r of surroundRects(win.w.kind, WIN_SILL, win.head, win.w.width)) {
          let pieces: R[] = [{ a0: win.s + r.a0, a1: win.s + r.a1, y0: r.y0, y1: r.y1 }];
          for (const q of laid) {
            pieces = pieces.flatMap((p) =>
              subtract({ a0: p.a0, a1: p.a1, c0: p.y0, c1: p.y1 }, { a0: q.a0, a1: q.a1, c0: q.y0, c1: q.y1 })
                .map((x) => ({ a0: x.a0, a1: x.a1, y0: x.c0, y1: x.c1 })));
          }
          laid.push({ a0: win.s + r.a0, a1: win.s + r.a1, y0: r.y0, y1: r.y1 });
          for (const p of pieces) {
            if (p.a1 - p.a0 < 0.005 || p.y1 - p.y0 < 0.005) continue;
            const am = (p.a0 + p.a1) / 2;
            pushFrame(
              mats, nx, nz, p.a1 - p.a0, p.y1 - p.y0, depth,
              nz * am + nx * d, o.floorY + (p.y0 + p.y1) / 2, -nx * am + nz * d,
            );
          }
        }
        parts.push({ hosts: win.hosts, n: (mats.length - from) / 16 });
      }
      if (mats.length > 0) {
        this.surrounds.push({
          hosts: [...new Set(g.flatMap((w) => w.hosts))],
          mats,
          col: o.colour('surround', g[0].wi),
          parts,
        });
      }
    }
    if (o.batter) {
      this.plinth = batterPieces(this.runs, o.floorY, o.ref);
      this.batter = mk(createBatterRake(o.scene, `${o.name}:batter`, BATTER_RAKE_TOP.full));
      this.batterLow = mk(createBatterRake(o.scene, `${o.name}:batterLow`, BATTER_RAKE_TOP.low));
      this.cornerFull = mk(createBatterCorner(o.scene, `${o.name}:cornerFull`, BATTER_CORNER_TOP.full));
      this.cornerLow = mk(createBatterCorner(o.scene, `${o.name}:cornerLow`, BATTER_CORNER_TOP.low));
      this.batterCol = (ri: number) => o.colour('batter', ri);
    }
  }

  private batterCol: (run: number) => readonly number[] = () => [1, 1, 1, 1];

  /** Rebuild string courses when the storey below builds out of order (progressive slicing). */
  setCourses(below: FaceRun[] | null, holes?: readonly CourseHole[]): void {
    const courses = below ? courseBoxes(this.runs, below, this.floorY, this.ref, holes ?? []) : { mats: [], keys: [] };
    this.courseMats = courses.mats;
    this.courseRuns = courses.keys;
    this.courseCols = [];
    for (const k of courses.keys) this.courseCols.push(...this.courseCol(k));
  }

  /** Pose it for the walls as the cutaway has them: `lowered[i]` for wall i
   *  (null or all false: every wall standing, as the storeys below the one
   *  on show are). `covered[i]`: wall i is inside a lower wing standing as
   *  its shell (render/keepCover.ts) — not lowered but GONE: what stands on
   *  it is not drawn, a course is cut back to the wall's ends, and nothing
   *  beside it changes. */
  pose(lowered: ArrayLike<boolean | number> | null, covered?: ArrayLike<number> | null): void {
    const down = (i: number) => !!lowered && !!lowered[i];
    const gone = (i: number) => !!covered && !!covered[i];
    let anyGone = false;
    for (let i = 0; covered && i < covered.length && !anyGone; i++) anyGone = !!covered[i];
    let mats = this.courseMats.slice();
    let cols = this.courseCols.slice();
    if (anyGone) {
      mats = [];
      cols = [];
      for (let k = 0; k * 16 < this.courseMats.length; k++) {
        const c = this.courseCols.slice(k * 4, k * 4 + 4);
        // (Phase S) a course whose whole run is gone goes whole: its turn
        // past a convex corner (COURSE.proud) included
        const run = this.runs[this.courseRuns[k]];
        if (run && run.pieces.length > 0 && run.pieces.every((p) => gone(p.wall))) continue;
        for (const piece of this.trimCourse(this.courseMats.slice(k * 16, k * 16 + 16), gone, run)) {
          mats.push(...piece);
          cols.push(...c);
        }
      }
    }
    for (const sr of this.surrounds) {
      if (sr.hosts.some(down)) continue;
      let at = 0;
      for (const part of sr.parts) {
        const n = part.n * 16;
        if (!part.hosts.some(gone)) {
          for (let j = at; j < at + n; j++) mats.push(sr.mats[j]);
          for (let k = 0; k < part.n; k++) cols.push(...sr.col);
        }
        at += n;
      }
    }
    set(this.trim, mats, cols);
    if (this.batter && this.batterLow && this.cornerFull && this.cornerLow) {
      const bm: number[] = [];
      const bc: number[] = [];
      const bl: number[] = [];
      const blc: number[] = [];
      for (const p of this.plinth.pieces) {
        if (gone(p.wall)) continue;
        const cut = down(p.wall);
        const s = !cut && p.prev >= 0 && down(p.prev) ? 1 : 0;
        const e = !cut && p.next >= 0 && down(p.next) ? 2 : 0;
        const src = cut ? p.low : s + e > 0 ? p.shortened[s + e - 1] : p.full;
        for (const v of src) (cut ? bl : bm).push(v);
        (cut ? blc : bc).push(...this.batterCol(p.run));
      }
      set(this.batter, bm, bc);
      set(this.batterLow, bl, blc);
      const fm: number[] = [];
      const fc: number[] = [];
      const lm: number[] = [];
      const lc: number[] = [];
      for (const c of this.plinth.corners) {
        if (gone(c.walls[0]) || gone(c.walls[1])) continue;
        const cut = down(c.walls[0]) || down(c.walls[1]);
        for (const v of cut ? c.low : c.full) (cut ? lm : fm).push(v);
        (cut ? lc : fc).push(...this.batterCol(c.run));
      }
      set(this.cornerFull, fm, fc);
      set(this.cornerLow, lm, lc);
    }
  }

  /** A course box (pushBox's layout: its length along row 0) less the
   *  stretches of the gone walls on its face: the pieces left. */
  private trimCourse(m: number[], gone: (i: number) => boolean, run?: FaceRun): number[][] {
    const len = Math.hypot(m[0], m[2]);
    if (len < 1e-6) return [m];
    const ux = m[0] / len;
    const uz = m[2] / len;
    const s0 = m[12] * ux + m[14] * uz;
    let spans: [number, number][] = [[s0 - len / 2, s0 + len / 2]];
    let cut = false;
    this.walls.forEach((w, i) => {
      if (!gone(i) || Math.abs(w.ux * ux + w.uz * uz) < 0.99) return;
      // on this face (the course stands proud of the wall's outer face)
      if (Math.abs((m[12] - w.cx) * w.nx + (m[14] - w.cz) * w.nz) > w.hd + 0.6) return;
      const c = w.cx * ux + w.cz * uz;
      // (Phase S) a gone stretch at its run's end takes the course's turn
      // past the corner with it (COURSE.proud, and a margin)
      const pad = COURSE.proud + 0.05;
      const a = c - w.hl - (run && c - w.hl <= run.s0 + 0.05 ? pad : 0);
      const b = c + w.hl + (run && c + w.hl >= run.s1 - 0.05 ? pad : 0);
      spans = spans.flatMap(([p, q]): [number, number][] => {
        if (b <= p || a >= q) return [[p, q]];
        cut = true;
        return ([[p, Math.min(a, q)], [Math.max(b, p), q]] as [number, number][]).filter(([x, y]) => y - x > 0.02);
      });
    });
    if (!cut) return [m];
    return spans.map(([p, q]) => {
      const out = m.slice();
      const shift = (p + q) / 2 - s0;
      out[0] = ux * (q - p);
      out[2] = uz * (q - p);
      out[12] = m[12] + ux * shift;
      out[14] = m[14] + uz * shift;
      return out;
    });
  }
}

/** The corner frusta's tops, as shares of their foot: the full plinth's
 *  ledge, and its rake where the cutaway cuts it (BATTER.low). */
export const BATTER_CORNER_TOP = {
  full: (BATTER.top + BATTER.short) / (BATTER.foot + BATTER.short),
  low: (rakeAt(BATTER.sink + BATTER.low) + BATTER.short) / (BATTER.foot + BATTER.short),
} as const;

/** The run prisms' tops (createBatterRake), as shares of their depth
 *  (`foot + embed`, from the back): the full plinth's ledge, and its rake
 *  where the cutaway cuts it. */
export const BATTER_RAKE_TOP = {
  full: (BATTER.top + BATTER.embed) / (BATTER.foot + BATTER.embed),
  low: (rakeAt(BATTER.sink + BATTER.low) + BATTER.embed) / (BATTER.foot + BATTER.embed),
} as const;

/** Upload a source's instances, or switch it off with none (an enabled
 *  thin-instance source with no instances draws its unit mesh at the
 *  origin). */
function set(m: Mesh, mats: number[], cols: number[]): void {
  if (mats.length === 0) {
    m.setEnabled(false);
    return;
  }
  m.setEnabled(true);
  m.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
  m.thinInstanceSetBuffer('color', new Float32Array(cols), 4);
}
