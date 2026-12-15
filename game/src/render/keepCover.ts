import type { Mesh, Scene } from '@babylonjs/core';
import { addPickOccluders } from '../core/pixelPick';
import type { KeepDims, KeepLotPayload } from '../net/BackendAPI';
import { pointInRing } from '../world/geometry';
import { buildKeepShell, type KeepShell } from './keepShell';

/**
 * THE LOWER WINGS' ROOFS IN THE STOREY VIEWS (user, 2026-11-21: "I should be
 * seeing the roof on lower floors! If we had the shell on up until that
 * floor, I wouldn't see any of these missing floors and roofs below me").
 *
 * Looking at a keep's upper storey, every wing whose rooms end on a LOWER
 * storey stood as an open-topped box of the interior's own walls. A wing that
 * stops below the storey on show is, from up there, the outside of the castle:
 * so it is drawn as the roof view draws it — the settlement tier's builder,
 * from the same lot (render/keepShell.ts) — one shell per distinct height
 * (keep_dims `top_z`), shown while its top lies under the storey on show.
 *
 * What the interior draws for the rooms inside a shown wing then goes (the
 * shell's faces sit a few centimetres inside the interior's outer faces and
 * would be pierced by them). A room is covered only by its OWNING block
 * (keep_dims `rooms`, the server's assign_rooms), on a storey at or under
 * that block's top; a point in no room by the owning block's UNGROWN
 * footprint. The tier computes its per-storey masks from `coveredAt` /
 * `isCovered` once per storey change (InteriorTier applyLevel).
 *
 * `setStorey` alone owns the shells' visibility: a shell never hides while
 * the interior under it is stripped (no sight test: the camera stands over
 * the storey on show, so a wing under it is never in the way at the usual
 * pitch). Wall walks and curtain blocks keep the interior's own path. A
 * group shell is built with `only`, so it casts nothing (the whole keep's
 * hidden shell already throws every wing's shadow); its silhouettes stop
 * clicks and hovers (`occluders`, core/pixelPick.ts) but are never picked.
 *
 * AND EVERY OTHER BLOCK, CUT AT THE FLOOR ON SHOW (Phase S; user 11-21: "it
 * still doesn't always use the real exterior? I can still see the horizontal
 * floor lines between floors"). Over grade, a block reaching the storey on
 * show — the top storey's, a tower keep's walk-topped main block — stands
 * under it as the same exterior cut at that storey's floor (buildKeepShell
 * `cutTop`: a flat dark section cap, nothing over it), and a lower walk-topped
 * block as itself cut at its walk's floor (the walk and its merlons stay the
 * interior's). Their rooms under the cut are covered by the same ownership
 * rule. Built lazily, one shell per (cut storey, blocks), on a storey's
 * first visit and kept; their silhouettes join the occluders as they are
 * built (pixelPick addPickOccluders). The storey on show keeps its own walls.
 */

export interface CoverRoom {
  id: string;
  /** Its plan key (blob.plan_key), which keep_dims `rooms` names. */
  key: string | null;
  level: number;
  ring: [number, number][];
  /** A court or a walk open to the sky: never covered. */
  open: boolean;
}

/** A block's footprint as its rooms laid it out (ungrown): a convex ring, or
 *  a drum's circle. */
interface Foot {
  hull: [number, number][] | null;
  cx: number;
  cz: number;
  r: number;
}

interface CoverGroup {
  top: number;
  shell: KeepShell;
  idx: number[];
  shown: boolean;
}

/** (Phase S) Blocks `idx` cut at storey `at`'s floor: they cover their rooms
 *  on the storeys under it. */
interface CutShell {
  at: number;
  idx: number[];
  shell: KeepShell;
}

interface BucketRoom {
  room: CoverRoom;
  /** The block that owns it (-1: none a shell stands for, or open). */
  block: number;
  x0: number;
  z0: number;
  x1: number;
  z1: number;
}

/** How far outside its block a point in no room may stand and still be the
 *  block's (an outer face's plinth, a corner fill). */
const FOOT_MARGIN = 0.15;

/** Convex hull (monotone chain), counter-clockwise. */
function hull(pts: [number, number][]): [number, number][] {
  const p = [...pts].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cross = (o: [number, number], a: [number, number], b: [number, number]) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo: [number, number][] = [];
  for (const q of p) {
    while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop();
    lo.push(q);
  }
  const up: [number, number][] = [];
  for (let i = p.length - 1; i >= 0; i--) {
    const q = p[i];
    while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop();
    up.push(q);
  }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}

function inFoot(f: Foot, x: number, z: number, grow: number): boolean {
  if (!f.hull) return Math.hypot(x - f.cx, z - f.cz) <= f.r + grow;
  const h = f.hull;
  if (h.length < 3) return false;
  for (let i = 0; i < h.length; i++) {
    const [ax, az] = h[i];
    const [bx, bz] = h[(i + 1) % h.length];
    const len = Math.hypot(bx - ax, bz - az) || 1;
    if (((bx - ax) * (z - az) - (bz - az) * (x - ax)) / len < -grow) return false;
  }
  return true;
}

/** Massing block `i`'s ungrown footprint in the building frame (the frame
 *  blockFootprint puts the rooms in), or null. */
function ungrownFoot(keep: KeepLotPayload, i: number): Foot | null {
  const lot = keep.lot;
  const b = lot.massing?.[i];
  if (!b) return null;
  const a = (lot.angle * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  const put = (u: number, v: number): [number, number] => [lot.x + u * c - v * s, lot.z + u * s + v * c];
  const g = b.grow ?? [];
  const rect = b.plan_rect ?? [b.x1, b.y1, b.x2, b.y2];
  if (b.shape === 'cyl') {
    const [x1, y1, x2, y2] = rect;
    const centre = b.centre ?? [(x1 + x2) / 2, (y1 + y2) / 2];
    const r = b.radius_plan ?? (b.plan_rect || !b.radius ? Math.min(x2 - x1, y2 - y1) / 2 : b.radius - (g[0] ?? 0));
    const [cx, cz] = put(centre[0], centre[1]);
    return { hull: null, cx, cz, r };
  }
  let corners: [number, number][];
  if (b.centre && b.sides && b.sides >= 3 && b.radius) {
    const [cx, cy] = b.centre;
    const R = b.radius_plan ?? b.radius - (g[0] ?? 0);
    const rot = ((b.rot ?? 0) * Math.PI) / 180;
    corners = Array.from({ length: b.sides }, (_, k): [number, number] => [
      cx + R * Math.cos(rot + (2 * Math.PI * k) / b.sides!),
      cy + R * Math.sin(rot + (2 * Math.PI * k) / b.sides!),
    ]);
  } else if (b.centre && b.yaw !== undefined && b.length && b.depth) {
    // grow: +X, -X, +Y, -Y of its own frame
    const t = (b.yaw * Math.PI) / 180;
    const ux = Math.cos(t);
    const uy = Math.sin(t);
    const [cx, cy] = b.centre;
    const u0 = -b.length / 2 + (g[1] ?? 0);
    const u1 = b.length / 2 - (g[0] ?? 0);
    const v0 = -b.depth / 2 + (g[3] ?? 0);
    const v1 = b.depth / 2 - (g[2] ?? 0);
    corners = ([[u0, v0], [u1, v0], [u1, v1], [u0, v1]] as const).map(([p, q]): [number, number] => [
      cx + ux * p - uy * q,
      cy + uy * p + ux * q,
    ]);
  } else {
    const [x1, y1, x2, y2] = rect;
    corners = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]];
  }
  const ring = hull(corners.map(([u, v]) => put(u, v)));
  if (ring.length < 3) return null;
  return { hull: ring, cx: 0, cz: 0, r: 0 };
}

export class KeepCover {
  private readonly groups: CoverGroup[] = [];
  /** Every block a shell may stand for (a lower wing whole, or cut), its
   *  ungrown footprint, its top storey, and whether that top is a walk. */
  private readonly feet = new Map<number, Foot>();
  private readonly tops = new Map<number, number>();
  private readonly walks = new Set<number>();
  /** (Phase S) The cut shells built so far, by cut storey and blocks (null:
   *  its build failed, and is not tried again). */
  private readonly cuts = new Map<string, CutShell | null>();
  /** Per block, the highest storey its shown shell covers. */
  private readonly limit = new Map<number, number>();
  private readonly byLevel = new Map<number, BucketRoom[]>();
  private readonly covered = new Set<string>();
  private storey: number | null = null;
  private cutShown = false;
  /** The shells' silhouettes: they stop a click or a hover while shown. */
  readonly occluders: Mesh[] = [];

  constructor(
    private readonly scene: Scene,
    private readonly keep: KeepLotPayload,
    private readonly groundY: number,
    dims: KeepDims | null | undefined,
    rooms: CoverRoom[],
    private readonly grade: number,
    topLevel: number,
    /** A storey's floor in world Y (InteriorTier levelY): where a cut is. */
    private readonly levelY: (z: number) => number,
  ) {
    const massing = keep.lot.massing ?? [];
    const blocks = dims?.blocks ?? [];
    const byTop = new Map<number, number[]>();
    blocks.forEach((b, i) => {
      // Not: a porch or gate (keepBlocksStanding), a curtain (the interior's
      // own walk path), a block an older backend names no rooms for, or one
      // with no room at or over grade.
      if (b.standalone || massing[i]?.kind === 'wall' || !b.rooms) return;
      if (b.top_z === null || b.top_z < grade) return;
      const foot = ungrownFoot(keep, i);
      if (!foot) return;
      this.feet.set(i, foot);
      this.tops.set(i, b.top_z);
      if (b.walk) this.walks.add(i);
      // A lower wing WHOLE, roof and all: never a walk (its walk is the
      // interior's), nor a block reaching the top storey.
      if (b.walk || b.top_z >= topLevel) return;
      byTop.set(b.top_z, [...(byTop.get(b.top_z) ?? []), i]);
    });
    // A room is its first claimant's: the lower wings' (by height), then
    // every other block's, in order.
    const blockOfKey = new Map<string, number>();
    const claim = (i: number) => {
      for (const k of blocks[i].rooms ?? []) if (k && !blockOfKey.has(k)) blockOfKey.set(k, i);
    };
    for (const [top, idx] of [...byTop].sort((a, b) => a[0] - b[0])) {
      const shell = buildKeepShell(scene, keep, groundY, idx, { beside: this.beside(idx) });
      this.groups.push({ top, shell, idx, shown: false });
      idx.forEach(claim);
      for (const m of shell.casters) {
        if (m.hasThinInstances) m.thinInstanceEnablePicking = true;
        this.occluders.push(m);
      }
    }
    [...this.feet.keys()].forEach(claim);
    // Every room, bucketed by storey with its box (roomAt): a room no shell's
    // block owns, or open to the sky, answers "not covered".
    if (this.feet.size === 0) return;
    for (const room of rooms) {
      if (room.ring.length < 3) continue;
      const block = room.key && !room.open ? blockOfKey.get(room.key) ?? -1 : -1;
      const xs = room.ring.map((p) => p[0]);
      const zs = room.ring.map((p) => p[1]);
      const list = this.byLevel.get(room.level) ?? [];
      list.push({ room, block, x0: Math.min(...xs), z0: Math.min(...zs), x1: Math.max(...xs), z1: Math.max(...zs) });
      this.byLevel.set(room.level, list);
    }
  }

  /** No block any shell could stand for (a single-height keep has its cut
   *  shells: not empty). */
  get empty(): boolean {
    return this.feet.size === 0;
  }

  /** (Phase S) The blocks other shells may draw while a shell of `idx`
   *  shows: over grade every block a shell stands for is shown, whole or cut
   *  (setStorey), but a walk-topped one at grade or under it. Its shell's
   *  ledges stop at theirs (buildKeepShell `beside`): no coplanar plinth or
   *  course where two shells' blocks meet (the 2026-09-23 ledge rule). */
  private beside(idx: number[]): number[] {
    return [...this.tops].filter(([i, top]) => !idx.includes(i) && !(this.walks.has(i) && top <= this.grade)).map(([i]) => i);
  }

  /** (Phase S) Blocks `idx` cut at storey `at`'s floor: built on first use
   *  (a storey's first visit), then kept. Its silhouettes stop clicks as
   *  the lower wings' do; nothing in it is picked. */
  private cutShell(at: number, idx: number[]): CutShell | null {
    const key = `${at}|${idx.join(',')}`;
    if (this.cuts.has(key)) return this.cuts.get(key) ?? null;
    let cut: CutShell | null = null;
    try {
      const t0 = performance.now();
      const shell = buildKeepShell(this.scene, this.keep, this.groundY, idx, { cutTop: this.levelY(at), beside: this.beside(idx) });
      const occ = [...new Set([...shell.casters, ...shell.receivers])];
      for (const m of occ) if (m.hasThinInstances) m.thinInstanceEnablePicking = true;
      this.occluders.push(...occ);
      addPickOccluders(this.scene, occ);
      cut = { at, idx, shell };
      console.info(`[interior] the shell cut at storey ${at} (${idx.length} blocks): ${shell.meshes.length} meshes, ` +
        `built in ${Math.round(performance.now() - t0)} ms`);
    } catch (err) {
      console.warn(`[interior] the shell cut at storey ${at} failed; its storeys stand as before:`, err);
    }
    this.cuts.set(key, cut);
    return cut;
  }

  /** The storey on show (null: the roof view, or none). Shows the wings
   *  under it and the blocks reaching it cut at its floor, and decides
   *  which rooms they cover. */
  setStorey(level: number | null): void {
    const s = level !== null && level >= this.grade ? level : null;
    this.storey = s;
    this.covered.clear();
    this.limit.clear();
    for (const g of this.groups) {
      g.shown = s !== null && g.top < s;
      g.shell.setShown(g.shown);
      if (g.shown) for (const i of g.idx) this.limit.set(i, g.top);
    }
    // (Phase S) Over grade, every other block reaching storey s stands cut
    // at its floor, and a walk-topped block under s cut at its walk's floor.
    const want: CutShell[] = [];
    if (s !== null && s > this.grade) {
      const atS: number[] = [];
      const walksAt = new Map<number, number[]>();
      for (const [i, top] of this.tops) {
        if (top >= s) atS.push(i);
        else if (this.walks.has(i) && top > this.grade) walksAt.set(top, [...(walksAt.get(top) ?? []), i]);
      }
      for (const [at, idx] of [[s, atS] as [number, number[]], ...walksAt]) {
        const c = idx.length > 0 ? this.cutShell(at, idx) : null;
        if (c) want.push(c);
      }
    }
    for (const c of this.cuts.values()) c?.shell.setShown(want.includes(c));
    for (const c of want) for (const i of c.idx) this.limit.set(i, c.at - 1);
    this.cutShown = want.length > 0;
    if (s === null) return;
    for (const [lv, list] of this.byLevel) {
      if (lv < this.grade || lv >= s) continue;
      for (const b of list) {
        if (b.block >= 0 && lv <= (this.limit.get(b.block) ?? -Infinity)) this.covered.add(b.room.id);
      }
    }
  }

  /** Is anything covered at all (a storey with no shell under it: no). */
  get active(): boolean {
    return this.cutShown || this.groups.some((g) => g.shown);
  }

  isCovered(id: string | undefined): boolean {
    return id !== undefined && this.covered.has(id);
  }

  /** The room (x, z) stands in on storey `level`, or null. */
  roomAt(level: number, x: number, z: number): CoverRoom | null {
    for (const b of this.byLevel.get(level) ?? []) {
      if (x < b.x0 || x > b.x1 || z < b.z0 || z > b.z1) continue;
      if (pointInRing(x, z, b.room.ring)) return b.room;
    }
    return null;
  }

  /** Is (x, z) on storey `level` under a shown shell? By the room it stands
   *  in; a point in no room by the shown blocks' ungrown footprints (a drum's
   *  circle), FOOT_MARGIN out, on the storeys their shells cover. */
  coveredAt(level: number, x: number, z: number): boolean {
    const s = this.storey;
    if (s === null || level >= s || level < this.grade) return false;
    const r = this.roomAt(level, x, z);
    if (r) return this.covered.has(r.id);
    for (const [i, lim] of this.limit) {
      if (level <= lim && inFoot(this.feet.get(i)!, x, z, FOOT_MARGIN)) return true;
    }
    return false;
  }
}
