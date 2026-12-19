import { Vector3 } from '@babylonjs/core';

/**
 * Interior navigation: makes wisps route AROUND furniture and keep off walls,
 * hugging open floor instead of beelining through tables. It is the single
 * static-collision authority, injected into WispKit so every walkTo inherits
 * obstacle-aware routing with no call-site churn.
 *
 * Design: a lazily-built, cached, coarse occupancy grid per room (rooms are a
 * few metres, so grids are tiny and A* is sub-millisecond). Walls (the room
 * polygon) and furniture footprints are inflated by a wisp radius; doorways are
 * forced open so inflation can never seal a threshold. Paths are per-room-leg
 * grid A* with a clearance-weighted cost (stick to the middle) and string-pull
 * smoothing (no robotic zig-zag). Anything it can't solve degrades to a
 * straight line — never worse than before. Cross-level legs (stairs) pass
 * through untouched; the floor-transition code owns those.
 *
 * OPEN COUNTRY ON REAL TERRAIN (`setTerrain`). A wild host's open-air room is
 * 180 m of hill, shore and cliff, not a floor: its grid is coarse (C2 — 1.5 to
 * 3 m cells, so the whole heart fits under MAX_CELLS), water and cliff faces
 * and the landmark's own walls are not standable (the host says which), and
 * every path through it is laid ON the ground — densified and draped on
 * `groundAt`, so a body walks up the hill instead of through it. Its legs are
 * never the stair bypass (C3): out of doors a metre of rise is a slope, not a
 * storey. A point is "out of doors" when the host says so (in the wild room,
 * inside no other room); everything else — the landmark's rooms, every walled
 * interior in the game — is exactly as it was.
 */

/** A wild host's ground, as the nav needs it (InteriorTier supplies it). */
export interface NavTerrain {
  /** The level the open-air room stands on. */
  level: number;
  /** The terrain rooms (the wild room). */
  rooms: ReadonlySet<string>;
  /** Out of doors on the terrain: in a terrain room and inside no other room. */
  outdoorAt(x: number, z: number): boolean;
  /** Ground height, metres (datum: the host's pad, y = 0). */
  groundAt(x: number, z: number): number;
  /** Can a body stand here? False on water (but a ford), a cliff face, a rock,
   *  or inside the landmark's walls. Only asked of out-of-doors points. */
  standable(x: number, z: number): boolean;
  /** How far above its feet a body's anchor rides (the tier's figure float). */
  float: number;
}

/** An axis-aligned-in-local-frame furniture footprint, placed with a yaw. */
export interface OrientedRect {
  x: number;
  z: number;
  hw: number;
  hl: number;
  yaw: number;
  /** Optional circular radius (m) for round furniture (e.g. Round Table). */
  radius?: number;
  /** Optional group label so a family of obstacles (the night's laid-out
   *  pallets) can be cleared and re-added as the hour turns. */
  tag?: string;
}

export interface StandNearOpts {
  minDist?: number; maxDist?: number; roomId?: string;
  taken?: readonly { x: number; z: number }[]; preferFaceYaw?: number;
}
export interface NearestFreeOpts { roomId?: string; minClear?: number; from?: Vector3; }

/** A walkable room polygon on a given floor. */
export interface NavRoom {
  id: string;
  level: number;
  poly: [number, number][];
}

/** The narrow seam WispKit consumes — keeps the render layer tier-agnostic. */
export interface NavField {
  /** Expand a coarse waypoint list into a smooth, obstacle-aware path. */
  refine(from: Vector3, targets: Vector3[], roomId?: string): Vector3[];
  /** Furthest point from→to that stays on walkable floor (slides on contact). */
  slide(from: Vector3, to: Vector3): Vector3;
  /** True when `pos` stands inside a known doorway opening on its storey. */
  inDoorway?(pos: Vector3): boolean;
  /** Nearest clear floor point to `pos` within `maxR` metres. */
  nearestFree?(pos: Vector3, maxR?: number): Vector3 | null;
  /** True when `pos` clears every non-wall obstacle on its storey by `minClear`. */
  isObstacleClear?(pos: Vector3, minClear?: number): boolean;
}

interface RoomGrid {
  minX: number;
  minZ: number;
  nx: number;
  nz: number;
  cell: number;
  blocked: Uint8Array;
  clear: Float32Array; // distance to nearest blocked cell, in cells
  comp?: Int32Array;   // lazy 8-connected walkable component ids (1-based; 0 = blocked)
}

type GridMode = 'normal' | 'tight' | 'seatless';

type Cell = { ix: number; iz: number };

const CELL_SIZES = [0.3, 0.4, 0.5, 0.6, 0.8]; // candidate resolutions (metres), smallest under MAX_CELLS
const WISP_R = 0.36; // how far a wisp keeps off walls/props
const WISP_R_TIGHT = 0.16; // tight-aisle clearance (keeps all seats/tables solid before seatless)
const STAND_CLEAR = 0.28; // minimum continuous furniture edge clearance for standing stops
const DOOR_R = 0.7; // doorway cells forced walkable so gaps never seal
const DESIRED_CLEAR = 0.8; // clearance distance (metres) the centre-bias aims for
const MAX_POPS = 6000; // A* node cap → fall back to a straight leg
const MAX_CELLS = 20000; // room too big to grid → straight lines
/** A terrain room's resolutions (C2): coarse, so 180 m of country grids. */
const TERRAIN_CELL_SIZES = [1.5, 2.0, 2.5, 3.0];
/** Out of doors a route may cross the whole heart round the sea or a cliff. */
const TERRAIN_MAX_POPS = 40000;
/** The longest straight run of a draped path (metres) — a hill's crest is
 *  never cut by a long chord. */
const DRAPE_STEP = 1.5;

/** A tiny binary min-heap of (cellIndex, priority) for A*. */
class MinHeap {
  private readonly ix: number[] = [];
  private readonly pri: number[] = [];
  get size(): number {
    return this.ix.length;
  }
  push(i: number, p: number): void {
    this.ix.push(i);
    this.pri.push(p);
    let c = this.ix.length - 1;
    while (c > 0) {
      const par = (c - 1) >> 1;
      if (this.pri[par] <= this.pri[c]) break;
      this.swap(par, c);
      c = par;
    }
  }
  pop(): number {
    const top = this.ix[0];
    const last = this.ix.length - 1;
    this.swap(0, last);
    this.ix.pop();
    this.pri.pop();
    let c = 0;
    const n = this.ix.length;
    for (;;) {
      let s = c;
      const l = 2 * c + 1;
      const r = 2 * c + 2;
      if (l < n && this.pri[l] < this.pri[s]) s = l;
      if (r < n && this.pri[r] < this.pri[s]) s = r;
      if (s === c) break;
      this.swap(s, c);
      c = s;
    }
    return top;
  }
  private swap(a: number, b: number): void {
    const ti = this.ix[a];
    this.ix[a] = this.ix[b];
    this.ix[b] = ti;
    const tp = this.pri[a];
    this.pri[a] = this.pri[b];
    this.pri[b] = tp;
  }
}

export interface NavDoor {
  x: number;
  z: number;
  level: number;
  halfWidth?: number;
  ux?: number;
  uz?: number;
  /** Host wall thickness (metres) and offset along wall normal from ring edge. */
  thickness?: number;
  offset?: number;
  nx?: number;
  nz?: number;
}

export class InteriorNav implements NavField {
  private readonly levelOfFn: (y: number) => number;
  private readonly rooms: NavRoom[] = [];
  private readonly obstacles = new Map<number, OrientedRect[]>();
  private readonly doors: NavDoor[] = [];
  private readonly gridCache = new Map<string, RoomGrid | null>();
  private readonly tightGridCache = new Map<string, RoomGrid | null>();
  private readonly seatlessGridCache = new Map<string, RoomGrid | null>();
  private crowd: (() => Array<{ x: number; y: number; z: number }>) | null = null;
  private terrain: NavTerrain | null = null;

  constructor(opts: { levelY: (z: number) => number; levelOf: (y: number) => number }) {
    this.levelOfFn = opts.levelOf;
  }

  private clearGridCaches(): void {
    this.gridCache.clear();
    this.tightGridCache.clear();
    this.seatlessGridCache.clear();
  }

  private clearGridCachesForLevel(level: number): void {
    for (const rm of this.rooms) {
      if (rm.level !== level) continue;
      this.gridCache.delete(rm.id);
      this.tightGridCache.delete(rm.id);
      this.seatlessGridCache.delete(rm.id);
    }
  }

  /** Folk are SOFT obstacles (movement etiquette): paths curve politely
   *  around whoever the callback reports — and still squeeze past when a
   *  doorway leaves no choice. A bump in cost, never a wall. */
  setCrowd(fn: () => Array<{ x: number; y: number; z: number }>): void {
    this.crowd = fn;
  }

  /** A wild host's terrain (see the header); null: none, as everywhere else. */
  setTerrain(t: NavTerrain | null): void {
    this.terrain = t;
    this.clearGridCaches();
  }

  /** Out of doors on the terrain? (Never, without one.) */
  private outdoor(x: number, z: number): boolean {
    return !!this.terrain && this.terrain.outdoorAt(x, z);
  }

  /** The level a body stands on: the terrain's out of doors (a hill puts
   *  its feet metres above the pad, which is no storey), else by height. */
  private levelAt(p: { x: number; y: number; z: number }): number {
    return this.terrain && this.outdoor(p.x, p.z) ? this.terrain.level : this.levelOfFn(p.y);
  }

  /** Lay a point on the ground, when it is out of doors. */
  private drape(p: Vector3): Vector3 {
    const t = this.terrain;
    if (!t || !this.outdoor(p.x, p.z)) return p;
    return new Vector3(p.x, t.groundAt(p.x, p.z) + t.float, p.z);
  }

  private crowdOnLevel(level: number): Array<{ x: number; z: number }> {
    if (!this.crowd) return [];
    const out: Array<{ x: number; z: number }> = [];
    for (const p of this.crowd()) {
      if (this.levelAt(p) === level) out.push({ x: p.x, z: p.z });
    }
    return out;
  }

  /** Does this straight line pass through somebody's personal space?
   *  (Endpoints exempt: starting beside someone, or walking TO them, is
   *  not barging.) */
  private segCrowded(a: Vector3, b: Vector3, level: number): boolean {
    const folk = this.crowdOnLevel(level);
    if (!folk.length) return false;
    const R = 0.85;
    const len = Math.hypot(b.x - a.x, b.z - a.z);
    if (len < 1e-3) return false;
    for (const p of folk) {
      if (Math.hypot(p.x - a.x, p.z - a.z) < R + 0.3) continue;
      if (Math.hypot(p.x - b.x, p.z - b.z) < R + 0.3) continue;
      // Point-to-segment distance in the plan view.
      const t = Math.max(
        0,
        Math.min(
          1,
          ((p.x - a.x) * (b.x - a.x) + (p.z - a.z) * (b.z - a.z)) / (len * len),
        ),
      );
      const cx = a.x + (b.x - a.x) * t;
      const cz = a.z + (b.z - a.z) * t;
      if (Math.hypot(p.x - cx, p.z - cz) < R) return true;
    }
    return false;
  }

  setRooms(rooms: NavRoom[]): void {
    this.rooms.push(...rooms);
    this.clearGridCaches();
  }
  addObstacle(level: number, r: OrientedRect): void {
    const list = this.obstacles.get(level);
    if (list) list.push(r);
    else this.obstacles.set(level, [r]);
    this.clearGridCachesForLevel(level);
  }
  /** Remove every obstacle carrying this tag, on every floor. */
  clearObstacles(tag: string): void {
    for (const [level, list] of this.obstacles) {
      const kept = list.filter((r) => r.tag !== tag);
      if (kept.length !== list.length) {
        this.obstacles.set(level, kept);
        this.clearGridCachesForLevel(level);
      }
    }
  }
  addDoors(points: NavDoor[]): void {
    if (points.length === 0) return;
    this.doors.push(...points);
    const levels = new Set<number>();
    for (const d of points) levels.add(d.level);
    for (const lvl of levels) this.clearGridCachesForLevel(lvl);
  }

  // ---- geometry primitives ----
  private static inPoly(poly: [number, number][], x: number, z: number): boolean {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const xi = poly[i][0];
      const zi = poly[i][1];
      const xj = poly[j][0];
      const zj = poly[j][1];
      const hit = zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi;
      if (hit) inside = !inside;
    }
    return inside;
  }
  private static distToObs(r: OrientedRect, x: number, z: number): number {
    const dx = x - r.x, dz = z - r.z;
    if (r.radius !== undefined) return Math.max(0, Math.hypot(dx, dz) - r.radius);
    const c = Math.cos(-r.yaw), s = Math.sin(-r.yaw);
    return Math.hypot(Math.max(Math.abs(dx * c - dz * s) - r.hw, 0), Math.max(Math.abs(dx * s + dz * c) - r.hl, 0));
  }
  private static obsReach(r: OrientedRect): number { return r.radius ?? Math.hypot(r.hw, r.hl); }
  isObstacleClear(pos: Vector3, minClear = 0.14): boolean {
    for (const r of this.obstacles.get(this.levelAt(pos)) ?? []) {
      if (r.tag !== 'wall' && InteriorNav.distToObs(r, pos.x, pos.z) < minClear) return false;
    }
    return true;
  }
  private isPointClear(room: NavRoom, grid: RoomGrid, x: number, z: number, minClear: number): boolean {
    if (!InteriorNav.inPoly(room.poly, x, z) || this.cellBlocked(grid, x, z)) return false;
    const terrain = this.isTerrainRoom(room) ? this.terrain : null;
    if (terrain && (!terrain.outdoorAt(x, z) || !terrain.standable(x, z))) return false;
    const obs = this.obstacles.get(room.level);
    if (!obs?.length) return true;
    const atDoor = this.inDoorwayOnLevel(room.level, x, z), wallClear = Math.min(minClear, 0.24);
    for (const r of obs) {
      if (r.tag === 'wall') { if (!atDoor && InteriorNav.distToObs(r, x, z) < wallClear) return false; }
      else if (InteriorNav.distToObs(r, x, z) < minClear) return false;
    }
    return true;
  }
  private static compOf(grid: RoomGrid): Int32Array {
    if (grid.comp) return grid.comp;
    const { nx, nz, blocked } = grid, N = nx * nz, comp = new Int32Array(N), q = new Int32Array(N);
    const dirs = [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]];
    let curId = 0;
    for (let i = 0; i < N; i++) {
      if (blocked[i] || comp[i]) continue;
      comp[i] = ++curId;
      for (let h = 0, t = (q[0] = i, 1); h < t; ) {
        const cur = q[h++], cx = cur % nx, cz = (cur - cx) / nx;
        for (const [dx, dz] of dirs) {
          const jx = cx + dx, jz = cz + dz, j = jz * nx + jx;
          if (jx < 0 || jz < 0 || jx >= nx || jz >= nz || blocked[j] || comp[j]) continue;
          if (dx && dz && (blocked[cz * nx + jx] || blocked[jz * nx + cx])) continue;
          comp[j] = curId; q[t++] = j;
        }
      }
    }
    return (grid.comp = comp);
  }
  private compAt(grid: RoomGrid, x: number, z: number): number {
    const s = this.nearestWalkable(grid, x, z);
    return s ? InteriorNav.compOf(grid)[s.iz * grid.nx + s.ix] : 0;
  }

  private roomAt(level: number, x: number, z: number): NavRoom | null {
    // A terrain room is the last resort: the landmark's rooms stand INSIDE
    // the wild room's square, and a point in one of them is in that room.
    const wild = this.terrain?.rooms;
    let fallback: NavRoom | null = null;
    for (const rm of this.rooms) {
      if (rm.level === level && InteriorNav.inPoly(rm.poly, x, z)) {
        if (wild?.has(rm.id)) fallback ??= rm;
        else return rm;
      }
    }
    return fallback;
  }

  private isTerrainRoom(room: NavRoom): boolean {
    return !!this.terrain?.rooms.has(room.id);
  }

  /** Nearest clear open floor to `pos` (returns `pos` untouched if already clear). */
  nearestFree(pos: Vector3, maxR = 2.5, opts?: NearestFreeOpts): Vector3 | null {
    const level = this.levelAt(pos);
    const room = (opts?.roomId ? this.rooms.find((r) => r.id === opts.roomId && r.level === level) : null)
      ?? this.roomAt(level, pos.x, pos.z);
    const grid = room ? this.gridFor(room, 'normal') : null;
    if (!room || !grid) return this.drape(pos);
    const wild = this.isTerrainRoom(room);
    if (wild) { maxR = Math.max(maxR, grid.cell * 2); pos = this.drape(pos); }
    const minClear = opts?.minClear ?? (wild ? 0.15 : STAND_CLEAR);
    if (this.isPointClear(room, grid, pos.x, pos.z, minClear)) return pos;
    const search = (g: RoomGrid, clearReq: number): Vector3 | null => {
      const ix0 = Math.floor((pos.x - g.minX) / g.cell), iz0 = Math.floor((pos.z - g.minZ) / g.cell);
      const rCells = Math.ceil(maxR / g.cell), fromComp = opts?.from ? this.compAt(g, opts.from.x, opts.from.z) : 0;
      const comp = fromComp > 0 ? InteriorNav.compOf(g) : null;
      let best: { x: number; z: number; score: number } | null = null;
      for (let iz = iz0 - rCells; iz <= iz0 + rCells; iz++) {
        for (let ix = ix0 - rCells; ix <= ix0 + rCells; ix++) {
          if (ix < 0 || iz < 0 || ix >= g.nx || iz >= g.nz) continue;
          const idx = iz * g.nx + ix;
          if (g.blocked[idx]) continue;
          const x = g.minX + (ix + 0.5) * g.cell, z = g.minZ + (iz + 0.5) * g.cell;
          const d2 = (x - pos.x) ** 2 + (z - pos.z) ** 2;
          if (d2 > maxR * maxR || !this.isPointClear(room, g, x, z, clearReq)) continue;
          const score = d2 + (comp && comp[idx] !== fromComp ? 100 : 0) - Math.min(g.clear[idx], 3) * 0.008;
          if (!best || score < best.score) best = { x, z, score };
        }
      }
      return best ? this.drape(new Vector3(best.x, pos.y, best.z)) : null;
    };
    const hit = search(grid, minClear);
    if (hit || wild) return hit;
    const tight = this.gridFor(room, 'tight');
    return tight ? search(tight, Math.min(minClear, WISP_R_TIGHT)) : null;
  }

  /** Choose a clear standing point around `target` for a walker from `from`. */
  standNear(target: Vector3, from: Vector3, desiredDist: number, opts?: StandNearOpts): Vector3 {
    const level = this.levelAt(target);
    const minDist = opts?.minDist ?? Math.max(0.55, desiredDist * 0.6), maxDist = opts?.maxDist ?? desiredDist + 1.2;
    let dx0 = from.x - target.x, dz0 = from.z - target.z;
    const len0 = Math.hypot(dx0, dz0);
    if (len0 > 1e-3) { dx0 /= len0; dz0 /= len0; }
    else if (opts?.preferFaceYaw !== undefined) { dx0 = Math.sin(opts.preferFaceYaw); dz0 = Math.cos(opts.preferFaceYaw); }
    else { dx0 = 0; dz0 = 1; }
    const wish = new Vector3(target.x + dx0 * desiredDist, from.y, target.z + dz0 * desiredDist);
    const room = (opts?.roomId ? this.rooms.find((r) => r.id === opts.roomId && r.level === level) : null)
      ?? this.roomAt(level, target.x, target.z) ?? this.roomAt(level, from.x, from.z);
    if (!room) return this.drape(wish);
    const wild = this.isTerrainRoom(room), degs = [0, 25, -25, 50, -50, 75, -75, 105, -105, 135, -135, 165, -165, 180];
    const pfx = opts?.preferFaceYaw !== undefined ? Math.sin(opts.preferFaceYaw) : 0;
    const pfz = opts?.preferFaceYaw !== undefined ? Math.cos(opts.preferFaceYaw) : 0;
    const pickOn = (g: RoomGrid, clearReq: number, extraR: number): Vector3 | null => {
      const fromComp = this.compAt(g, from.x, from.z), comp = fromComp > 0 ? InteriorNav.compOf(g) : null, hi = maxDist + extraR;
      const radii = [...new Set([desiredDist, desiredDist * 0.8, desiredDist + 0.5, hi].map((r) => Math.max(minDist, Math.min(hi, r))))];
      let best: { x: number; z: number; score: number } | null = null;
      for (const r of radii) for (const deg of degs) {
        const a = (deg * Math.PI) / 180, ca = Math.cos(a), sa = Math.sin(a);
        const ux = dx0 * ca - dz0 * sa, uz = dx0 * sa + dz0 * ca, cx = target.x + ux * r, cz = target.z + uz * r;
        if (!this.isPointClear(room, g, cx, cz, clearReq)) continue;
        const idx = Math.floor((cz - g.minZ) / g.cell) * g.nx + Math.floor((cx - g.minX) / g.cell);
        let score = (Math.abs(deg) / 180) * 1.4 + Math.abs(r - desiredDist) * 1.1 - Math.min(g.clear[idx] * g.cell, 1) * 0.35
          - (opts?.preferFaceYaw !== undefined ? (ux * pfx + uz * pfz) * 0.25 : 0)
          + (this.inDoorwayOnLevel(level, cx, cz) ? 2.5 : 0) + (comp && comp[idx] !== fromComp ? 12 : 0);
        if (opts?.taken) for (const t of opts.taken) { const td = Math.hypot(cx - t.x, cz - t.z); if (td < 0.72) score += (0.72 - td) * 8; }
        if (!best || score < best.score) best = { x: cx, z: cz, score };
      }
      return best ? this.drape(new Vector3(best.x, from.y, best.z)) : null;
    };
    const normal = this.gridFor(room, 'normal'), hit = normal ? pickOn(normal, wild ? 0.15 : STAND_CLEAR, 0) : null;
    if (hit) return hit;
    const tight = wild ? null : this.gridFor(room, 'tight');
    return (tight ? pickOn(tight, WISP_R_TIGHT, 0.8) : null)
      ?? this.nearestFree(wish, Math.max(2.5, maxDist + 1), { roomId: room.id, from }) ?? this.drape(wish);
  }

  /** The id of the room a point stands in (by its level and the room polygons; the wild room
   *  last, as roomAt), or null outside every known room. nearestFree FAILS OPEN there (it hands
   *  the point back), so a caller choosing among candidate places asks this as well. */
  roomIdAt(pos: Vector3): string | null {
    return this.roomAt(this.levelAt(pos), pos.x, pos.z)?.id ?? null;
  }

  // ---- per-room grid (built lazily, cached until geometry changes) ----
  private gridFor(room: NavRoom, mode: GridMode = 'normal'): RoomGrid | null {
    const cache = mode === 'seatless'
      ? this.seatlessGridCache
      : mode === 'tight' ? this.tightGridCache : this.gridCache;
    const cached = cache.get(room.id);
    if (cached !== undefined) return cached;

    let minX = Infinity;
    let maxX = -Infinity;
    let minZ = Infinity;
    let maxZ = -Infinity;
    for (const [x, z] of room.poly) {
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minZ = Math.min(minZ, z);
      maxZ = Math.max(maxZ, z);
    }
    if (!Number.isFinite(minX)) {
      cache.set(room.id, null);
      return null;
    }
    let cell = 0;
    let nx = 0;
    let nz = 0;
    let gridMinX = 0;
    let gridMinZ = 0;

    const terrain = this.isTerrainRoom(room) ? this.terrain : null;
    for (const c of terrain ? TERRAIN_CELL_SIZES : CELL_SIZES) {
      const pad = c * 2;
      const x0 = minX - pad;
      const z0 = minZ - pad;
      const x1 = maxX + pad;
      const z1 = maxZ + pad;
      const curNx = Math.max(1, Math.ceil((x1 - x0) / c));
      const curNz = Math.max(1, Math.ceil((z1 - z0) / c));
      if (curNx * curNz <= MAX_CELLS) {
        cell = c;
        nx = curNx;
        nz = curNz;
        gridMinX = x0;
        gridMinZ = z0;
        break;
      }
    }

    if (!cell) {
      cache.set(room.id, null);
      return null;
    }

    minX = gridMinX;
    minZ = gridMinZ;

    // Partition walls vs furniture: doorway reopening only clears wall inflation
    // and never erases interior furniture standing near a door.
    const gx1 = minX + nx * cell, gz1 = minZ + nz * cell;
    const furnMargin = terrain ? cell * 0.5 : mode === 'tight' ? WISP_R_TIGHT : mode === 'seatless' ? 0.22 : WISP_R;
    const wallMargin = terrain ? cell * 0.5 : mode === 'tight' ? WISP_R_TIGHT : WISP_R;
    const wallObs: OrientedRect[] = [], furnObs: OrientedRect[] = [];
    for (const r of this.obstacles.get(room.level) ?? []) {
      if (mode === 'seatless' && r.tag === 'seat') continue;
      const reach = InteriorNav.obsReach(r) + Math.max(furnMargin, wallMargin);
      if (r.x + reach < minX || r.x - reach > gx1 || r.z + reach < minZ || r.z - reach > gz1) continue;
      if (r.tag === 'wall') wallObs.push(r); else furnObs.push(r);
    }

    const base = new Uint8Array(nx * nz);
    for (let iz = 0; iz < nz; iz++) {
      for (let ix = 0; ix < nx; ix++) {
        const x = minX + (ix + 0.5) * cell;
        const z = minZ + (iz + 0.5) * cell;
        let blocked = !InteriorNav.inPoly(room.poly, x, z);
        // Out of doors: the sea, the river (but a ford), a cliff face, a rock
        // and the landmark's walls are no ground to stand on (the host says).
        if (!blocked && terrain) blocked = !terrain.outdoorAt(x, z) || !terrain.standable(x, z);
        base[iz * nx + ix] = blocked ? 1 : 0;
      }
    }

    // A terrain cell is wider than a body is: inflating it by a whole cell
    // would shut every gap a body can pass, the landmark's door among them.
    const infl = terrain ? 0 : Math.max(1, Math.round(WISP_R / cell));
    const blocked = infl > 0 ? InteriorNav.dilate(base, nx, nz, infl) : base;
    const stamp = (list: OrientedRect[], margin: number, doorMask?: Uint8Array): void => {
      for (const r of list) {
        const reach = InteriorNav.obsReach(r) + margin;
        const ix0 = Math.max(0, Math.floor((r.x - reach - minX) / cell)), ix1 = Math.min(nx - 1, Math.floor((r.x + reach - minX) / cell));
        const iz0 = Math.max(0, Math.floor((r.z - reach - minZ) / cell)), iz1 = Math.min(nz - 1, Math.floor((r.z + reach - minZ) / cell));
        for (let iz = iz0; iz <= iz1; iz++) for (let ix = ix0; ix <= ix1; ix++) {
          const idx = iz * nx + ix;
          if (blocked[idx]) continue;
          const req = doorMask?.[idx] ? Math.min(margin, 0.14) : margin;
          if (InteriorNav.distToObs(r, minX + (ix + 0.5) * cell, minZ + (iz + 0.5) * cell) <= req) blocked[idx] = 1;
        }
      }
    };
    stamp(wallObs, wallMargin);
    // A doorway re-opens at least the cell it stands in, out of doors.
    const doorR = terrain ? Math.max(DOOR_R, cell) : DOOR_R;
    const doorOpened = new Uint8Array(nx * nz);

    // Re-open the doorways so inflation can never wall off a threshold.
    for (const d of this.doors) {
      if (d.level !== room.level) continue;
      if (terrain || d.ux === undefined || d.uz === undefined) {
        const dr = Math.ceil(doorR / cell);
        const cix = Math.floor((d.x - minX) / cell);
        const ciz = Math.floor((d.z - minZ) / cell);
        for (let iz = ciz - dr; iz <= ciz + dr; iz++) {
          for (let ix = cix - dr; ix <= cix + dr; ix++) {
            if (ix < 0 || iz < 0 || ix >= nx || iz >= nz) continue;
            const x = minX + (ix + 0.5) * cell;
            const z = minZ + (iz + 0.5) * cell;
            if (Math.hypot(x - d.x, z - d.z) <= doorR) { blocked[iz * nx + ix] = 0; doorOpened[iz * nx + ix] = 1; }
          }
        }
      } else {
        const ulen = Math.hypot(d.ux, d.uz);
        if (ulen < 1e-4) continue;
        const ux = d.ux / ulen;
        const uz = d.uz / ulen;
        const hw = (d.halfWidth ?? 0.75) + 0.2;
        // Scale opening depth across thick / offset walls (e.g. tall castle
        // walls with CASTLE_WALL.outer = 1.0m) so dilated wall obstacles never
        // seal a doorway mouth into an isolated pocket.
        const wallHalf = (d.thickness ?? 0) * 0.5;
        const ha = Math.max(0.7, wallHalf + Math.abs(d.offset ?? 0) + Math.max(wallMargin, infl * cell) + 0.15);
        const maxR = Math.hypot(hw, ha);
        const dr = Math.ceil(maxR / cell);
        const cix = Math.floor((d.x - minX) / cell);
        const ciz = Math.floor((d.z - minZ) / cell);
        for (let iz = ciz - dr; iz <= ciz + dr; iz++) {
          for (let ix = cix - dr; ix <= cix + dr; ix++) {
            if (ix < 0 || iz < 0 || ix >= nx || iz >= nz) continue;
            const x = minX + (ix + 0.5) * cell;
            const z = minZ + (iz + 0.5) * cell;
            const dx = x - d.x;
            const dz = z - d.z;
            const along = Math.abs(dx * ux + dz * uz);
            const across = Math.abs(-dx * uz + dz * ux);
            if (along <= hw && across <= ha) { blocked[iz * nx + ix] = 0; doorOpened[iz * nx + ix] = 1; }
          }
        }
      }
    }
    stamp(furnObs, furnMargin, doorOpened);

    const clear = InteriorNav.chamfer(blocked, nx, nz);
    const grid: RoomGrid = { minX, minZ, nx, nz, cell, blocked, clear };
    cache.set(room.id, grid);
    return grid;
  }

  private static dilate(src: Uint8Array, nx: number, nz: number, r: number): Uint8Array {
    const out = new Uint8Array(nx * nz);
    const r2 = r * r;
    for (let iz = 0; iz < nz; iz++) {
      for (let ix = 0; ix < nx; ix++) {
        if (!src[iz * nx + ix]) continue;
        for (let dz = -r; dz <= r; dz++) {
          for (let dx = -r; dx <= r; dx++) {
            if (dx * dx + dz * dz > r2) continue;
            const jx = ix + dx;
            const jz = iz + dz;
            if (jx < 0 || jz < 0 || jx >= nx || jz >= nz) continue;
            out[jz * nx + jx] = 1;
          }
        }
      }
    }
    return out;
  }

  /** Two-pass chamfer distance (in cells) from every walkable cell to a wall. */
  private static chamfer(blocked: Uint8Array, nx: number, nz: number): Float32Array {
    const BIG = 1e6;
    const d = new Float32Array(nx * nz);
    for (let i = 0; i < d.length; i++) d[i] = blocked[i] ? 0 : BIG;
    const at = (ix: number, iz: number): number =>
      ix < 0 || iz < 0 || ix >= nx || iz >= nz ? BIG : d[iz * nx + ix];
    for (let iz = 0; iz < nz; iz++) {
      for (let ix = 0; ix < nx; ix++) {
        const v = Math.min(
          d[iz * nx + ix],
          at(ix - 1, iz) + 1,
          at(ix, iz - 1) + 1,
          at(ix - 1, iz - 1) + 1.41421,
          at(ix + 1, iz - 1) + 1.41421,
        );
        d[iz * nx + ix] = v;
      }
    }
    for (let iz = nz - 1; iz >= 0; iz--) {
      for (let ix = nx - 1; ix >= 0; ix--) {
        const v = Math.min(
          d[iz * nx + ix],
          at(ix + 1, iz) + 1,
          at(ix, iz + 1) + 1,
          at(ix + 1, iz + 1) + 1.41421,
          at(ix - 1, iz + 1) + 1.41421,
        );
        d[iz * nx + ix] = v;
      }
    }
    return d;
  }

  private cellBlocked(grid: RoomGrid, x: number, z: number): boolean {
    const ix = Math.floor((x - grid.minX) / grid.cell);
    const iz = Math.floor((z - grid.minZ) / grid.cell);
    if (ix < 0 || iz < 0 || ix >= grid.nx || iz >= grid.nz) return true;
    return grid.blocked[iz * grid.nx + ix] === 1;
  }

  private segClear(grid: RoomGrid, ax: number, az: number, bx: number, bz: number): boolean {
    const steps = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / (grid.cell * 0.5)));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      if (this.cellBlocked(grid, ax + (bx - ax) * t, az + (bz - az) * t)) return false;
    }
    return true;
  }

  private nearestWalkable(grid: RoomGrid, x: number, z: number): Cell | null {
    let ix = Math.floor((x - grid.minX) / grid.cell);
    let iz = Math.floor((z - grid.minZ) / grid.cell);
    ix = Math.max(0, Math.min(grid.nx - 1, ix));
    iz = Math.max(0, Math.min(grid.nz - 1, iz));
    if (!grid.blocked[iz * grid.nx + ix]) return { ix, iz };
    for (let r = 1; r <= 10; r++) {
      for (let dz = -r; dz <= r; dz++) {
        for (let dx = -r; dx <= r; dx++) {
          if (Math.max(Math.abs(dx), Math.abs(dz)) !== r) continue;
          const jx = ix + dx;
          const jz = iz + dz;
          if (jx < 0 || jz < 0 || jx >= grid.nx || jz >= grid.nz) continue;
          if (!grid.blocked[jz * grid.nx + jx]) return { ix: jx, iz: jz };
        }
      }
    }
    return null;
  }

  private astar(
    grid: RoomGrid,
    ax: number,
    az: number,
    bx: number,
    bz: number,
    level?: number,
    maxPops = MAX_POPS,
  ): Cell[] | null {
    const start = this.nearestWalkable(grid, ax, az);
    const goal = this.nearestWalkable(grid, bx, bz);
    if (!start || !goal) return null;
    const { nx, nz, blocked, clear, cell } = grid;
    const N = nx * nz;
    const sIdx = start.iz * nx + start.ix;
    const gIdx = goal.iz * nx + goal.ix;
    if (sIdx === gIdx) return [start];

    // Folk on this floor tax the cells they stand on (and their shoulders)
    // — enough to curve around them when a lane exists, cheap enough to
    // pass through when the room leaves no choice. Never the endpoints.
    let crowdCost: Map<number, number> | null = null;
    if (level !== undefined) {
      for (const p of this.crowdOnLevel(level)) {
        const pix = Math.floor((p.x - grid.minX) / cell);
        const piz = Math.floor((p.z - grid.minZ) / cell);
        if (pix < -1 || piz < -1 || pix > nx || piz > nz) continue;
        for (let dz = -1; dz <= 1; dz++) {
          for (let dx = -1; dx <= 1; dx++) {
            const jx = pix + dx;
            const jz = piz + dz;
            if (jx < 0 || jz < 0 || jx >= nx || jz >= nz) continue;
            const idx = jz * nx + jx;
            if (idx === sIdx || idx === gIdx) continue;
            const w = dx === 0 && dz === 0 ? 6 : 3;
            crowdCost ??= new Map();
            crowdCost.set(idx, Math.max(crowdCost.get(idx) ?? 0, w));
          }
        }
      }
    }

    const g = new Float32Array(N).fill(Infinity);
    const came = new Int32Array(N).fill(-1);
    const closed = new Uint8Array(N);
    g[sIdx] = 0;
    const heap = new MinHeap();
    const h = (ix: number, iz: number): number => Math.hypot(ix - goal.ix, iz - goal.iz) * cell;
    heap.push(sIdx, h(start.ix, start.iz));
    const desiredClear = DESIRED_CLEAR / cell;
    const nb: [number, number, number][] = [
      [1, 0, 1],
      [-1, 0, 1],
      [0, 1, 1],
      [0, -1, 1],
      [1, 1, 1.41421],
      [1, -1, 1.41421],
      [-1, 1, 1.41421],
      [-1, -1, 1.41421],
    ];
    let pops = 0;
    let reached = false;
    while (heap.size > 0) {
      const cur = heap.pop();
      if (closed[cur]) continue;
      closed[cur] = 1;
      if (cur === gIdx) {
        reached = true;
        break;
      }
      if (++pops > maxPops) return null;
      const cix = cur % nx;
      const ciz = (cur - cix) / nx;
      for (const [dx, dz, w] of nb) {
        const jx = cix + dx;
        const jz = ciz + dz;
        if (jx < 0 || jz < 0 || jx >= nx || jz >= nz) continue;
        const jIdx = jz * nx + jx;
        if (blocked[jIdx]) continue;
        // No cutting a diagonal through a blocked corner.
        if (dx !== 0 && dz !== 0 && (blocked[ciz * nx + jx] || blocked[jz * nx + cix])) continue;
        const penalty = Math.max(0, desiredClear - clear[jIdx]) * cell * 0.9;
        const social = crowdCost ? (crowdCost.get(jIdx) ?? 0) * cell : 0;
        const tentative = g[cur] + w * cell + penalty + social;
        if (tentative < g[jIdx]) {
          g[jIdx] = tentative;
          came[jIdx] = cur;
          heap.push(jIdx, tentative + h(jx, jz));
        }
      }
    }
    if (!reached) return null;

    const path: Cell[] = [];
    let cur = gIdx;
    while (cur !== -1) {
      path.push({ ix: cur % nx, iz: Math.floor(cur / nx) });
      if (cur === sIdx) break;
      cur = came[cur];
    }
    path.reverse();
    return path;
  }

  private stringPull(grid: RoomGrid, cells: Cell[], y: number): Vector3[] {
    const pts = cells.map(
      (c) =>
        new Vector3(grid.minX + (c.ix + 0.5) * grid.cell, y, grid.minZ + (c.iz + 0.5) * grid.cell),
    );
    if (pts.length <= 2) return pts;
    const out: Vector3[] = [pts[0]];
    let anchor = 0;
    for (let i = 2; i < pts.length; i++) {
      if (!this.segClear(grid, pts[anchor].x, pts[anchor].z, pts[i].x, pts[i].z)) {
        out.push(pts[i - 1]);
        anchor = i - 1;
      }
    }
    out.push(pts[pts.length - 1]);
    return out;
  }

  // ---- NavField ----
  inDoorway(pos: Vector3): boolean {
    return this.inDoorwayOnLevel(this.levelAt(pos), pos.x, pos.z);
  }
  private inDoorwayOnLevel(level: number, px: number, pz: number): boolean {
    for (const d of this.doors) {
      if (d.level !== level) continue;
      if (d.ux !== undefined && d.uz !== undefined) {
        const ulen = Math.hypot(d.ux, d.uz);
        if (ulen >= 1e-4) {
          const ux = d.ux / ulen;
          const uz = d.uz / ulen;
          const hw = (d.halfWidth ?? 0.75) + 0.35;
          const ha = Math.max(0.85, (d.thickness ?? 0) * 0.5 + Math.abs(d.offset ?? 0) + WISP_R + 0.25);
          const dx = px - d.x;
          const dz = pz - d.z;
          const along = Math.abs(dx * ux + dz * uz);
          const across = Math.abs(-dx * uz + dz * ux);
          if (along <= hw && across <= ha) return true;
          continue;
        }
      }
      if (Math.hypot(px - d.x, pz - d.z) <= (d.halfWidth ?? DOOR_R) + 0.35) return true;
    }
    return false;
  }

  refine(from: Vector3, targets: Vector3[], roomId?: string): Vector3[] {
    const out: Vector3[] = [];
    let walled = false;
    let a = from;
    const legHint = targets.length === 1 ? roomId : undefined;
    for (const raw of targets) {
      const b = this.drape(raw);
      // Out of doors a rise is a slope, never a storey (C3): a leg with an
      // end on the terrain is walked on it whenever the other end stands on
      // the terrain's own level (the landmark's ground floor, the pad).
      const outdoors = this.terrain !== null
        && (this.outdoor(a.x, a.z) || this.outdoor(b.x, b.z))
        && this.levelAt(a) === this.terrain.level && this.levelAt(b) === this.terrain.level;
      if (!outdoors && Math.abs(a.y - b.y) > 0.5) {
        out.push(b); // cross-level leg (stairs) — untouched
        a = b;
        continue;
      }
      const leg = this.refineLeg(a, b, legHint);
      if (leg === null) {
        // (bug inbox 10-21 "NPCs walk through walls": no way exists on this
        // room's floor, and the straight line the old fallback drew ran
        // through the masonry. The soul walks as far as the legs that do have
        // a way, then WAITS — a body that stands is better than a ghost.)
        walled = true;
        break;
      }
      for (const p of leg) out.push(p);
      a = b;
    }
    if (walled) return out.length ? out : [this.drape(from)];
    return out.length ? out : targets.map((t) => this.drape(t));
  }

  /** Minimum distance from (px, pz) to a polygon's boundary edges, plus the
   *  unit normal of that closest edge. */
  private static polyEdgeDist(
    poly: [number, number][],
    px: number,
    pz: number,
  ): { dist: number; nx: number; nz: number } {
    let bestD2 = Infinity;
    let bestNx = 0;
    let bestNz = 0;
    const n = poly.length;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const x1 = poly[j][0];
      const z1 = poly[j][1];
      const x2 = poly[i][0];
      const z2 = poly[i][1];
      const ex = x2 - x1;
      const ez = z2 - z1;
      const len2 = ex * ex + ez * ez;
      if (len2 < 1e-8) continue;
      const t = Math.max(0, Math.min(1, ((px - x1) * ex + (pz - z1) * ez) / len2));
      const cx = x1 + ex * t;
      const cz = z1 + ez * t;
      const d2 = (px - cx) ** 2 + (pz - cz) ** 2;
      if (d2 < bestD2) {
        bestD2 = d2;
        const len = Math.sqrt(len2);
        bestNx = -ez / len;
        bestNz = ex / len;
      }
    }
    return { dist: Math.sqrt(bestD2), nx: bestNx, nz: bestNz };
  }

  /** Project a boundary/doorway endpoint slightly inward along the room's
   *  inward edge normal so A* starts and ends on interior walkable cells. */
  private nudgeInward(room: NavRoom, grid: RoomGrid, x: number, z: number): { x: number; z: number } {
    if (InteriorNav.inPoly(room.poly, x, z) && !this.cellBlocked(grid, x, z)) {
      return { x, z };
    }
    const edge = InteriorNav.polyEdgeDist(room.poly, x, z);
    if (edge.dist > 1.2 || (edge.nx === 0 && edge.nz === 0)) {
      return { x, z };
    }
    let sign = 0;
    for (const probe of [0.15, 0.35, 0.6]) {
      const posIn = InteriorNav.inPoly(room.poly, x + edge.nx * probe, z + edge.nz * probe);
      const negIn = InteriorNav.inPoly(room.poly, x - edge.nx * probe, z - edge.nz * probe);
      if (posIn && !negIn) {
        sign = 1;
        break;
      }
      if (negIn && !posIn) {
        sign = -1;
        break;
      }
    }
    if (!sign) return { x, z };
    let fallbackIn: { x: number; z: number } | null = null;
    for (const step of [0.25, 0.45, 0.7, 1.0]) {
      const qx = x + edge.nx * sign * step;
      const qz = z + edge.nz * sign * step;
      if (!InteriorNav.inPoly(room.poly, qx, qz)) continue;
      fallbackIn ??= { x: qx, z: qz };
      if (!this.cellBlocked(grid, qx, qz)) return { x: qx, z: qz };
    }
    return fallbackIn ?? { x, z };
  }

  /** A path out of doors, laid on the ground: every leg cut into short runs
   *  and each point stood on `groundAt` (points under a roof keep their own
   *  height — the landmark's threshold, its floor). */
  private drapePath(from: Vector3, pts: Vector3[]): Vector3[] {
    if (!this.terrain) return pts;
    const out: Vector3[] = [];
    let prev = from;
    for (const p of pts) {
      const len = Math.hypot(p.x - prev.x, p.z - prev.z);
      const n = Math.max(1, Math.ceil(len / DRAPE_STEP));
      for (let k = 1; k < n; k++) {
        const t = k / n;
        const q = new Vector3(prev.x + (p.x - prev.x) * t, prev.y + (p.y - prev.y) * t, prev.z + (p.z - prev.z) * t);
        out.push(this.drape(q));
      }
      out.push(this.drape(p));
      prev = p;
    }
    return out;
  }

  private solveLegInRoom(room: NavRoom, a: Vector3, b: Vector3, level: number): Vector3[] | null {
    const wild = this.isTerrainRoom(room);
    // Out of doors every answer is laid on the ground, the beeline included;
    // a leg under a roof is returned exactly as it always was.
    const out = !!this.terrain && (wild || this.outdoor(a.x, a.z) || this.outdoor(b.x, b.z));
    const lay = (pts: Vector3[]): Vector3[] => (out ? this.drapePath(a, pts) : pts);
    const grid = this.gridFor(room);
    if (!grid) return lay([b]);
    let sa = wild ? { x: a.x, z: a.z } : this.nudgeInward(room, grid, a.x, a.z);
    let sb = wild ? { x: b.x, z: b.z } : this.nudgeInward(room, grid, b.x, b.z);
    // The straight-shot shortcut must not barge THROUGH someone — a line
    // that crosses personal space runs the grid instead (etiquette).
    if (this.segClear(grid, a.x, a.z, b.x, b.z) && !this.segCrowded(a, b, level)) return lay([b]);
    const pops = wild ? TERRAIN_MAX_POPS : MAX_POPS;
    let activeGrid = grid;
    let cells = this.astar(grid, sa.x, sa.z, sb.x, sb.z, level, pops);
    if (!cells) {
      // Try tight clearance (all chairs/benches still solid!) before dropping seats.
      for (const mode of ['tight', 'seatless'] as const) {
        const alt = this.gridFor(room, mode);
        if (!alt) continue;
        const sa2 = wild ? sa : this.nudgeInward(room, alt, a.x, a.z);
        const sb2 = wild ? sb : this.nudgeInward(room, alt, b.x, b.z);
        cells = this.astar(alt, sa2.x, sa2.z, sb2.x, sb2.z, level, pops);
        if (cells) { activeGrid = alt; sa = sa2; sb = sb2; break; }
      }
    }
    if (!cells) {
      // The straight line is the old last resort and stays so while it runs
      // inside the room (the cap on a huge room, a goal in a pocket). It must
      // never leave the room polygon: that is a wall, and walking it is
      // ghosting (bug inbox 10-21).
      if (wild || this.segInsideRoom(room, a, b)) return lay([b]);
      return null;
    }
    const saNudged = Math.hypot(sa.x - a.x, sa.z - a.z) > 1e-3;
    const sbNudged = Math.hypot(sb.x - b.x, sb.z - b.z) > 1e-3;
    const smooth = this.stringPull(activeGrid, cells, b.y);
    // When `a` was nudged inward off a boundary doorway to `sa`, the wisp
    // still stands at `a` (not `smooth[0]`), so keep `smooth[0]` as an
    // interior step-in waypoint; similarly, when `b` was nudged inward to
    // `sb`, append `b` AFTER `sb` so two doorways on the SAME wall route
    // `a -> sa -> ... -> sb -> b` inside the room rather than collapsing to
    // `[b]` along the solid wall.
    const tail = saNudged ? smooth.slice() : smooth.slice(1);
    if (!tail.length) return lay([b]);
    if (sbNudged) {
      tail.push(b.clone());
    } else {
      tail[tail.length - 1] = b.clone(); // land on the exact server endpoint
    }
    return lay(tail);
  }

  /** null = no way through on this floor and the straight line would cross a wall. */
  private refineLeg(a: Vector3, b: Vector3, roomId?: string): Vector3[] | null {
    const level = this.levelAt(b);
    const hinted = roomId
      ? this.rooms.find((r) => r.id === roomId && r.level === level) ?? null
      : null;
    const primary =
      hinted ??
      this.roomAt(level, (a.x + b.x) / 2, (a.z + b.z) / 2) ??
      this.roomAt(level, b.x, b.z) ??
      this.roomAt(level, a.x, a.z);
    if (!primary) {
      const out = !!this.terrain && (this.outdoor(a.x, a.z) || this.outdoor(b.x, b.z));
      return out ? this.drapePath(a, [b]) : [b];
    }
    const res = this.solveLegInRoom(primary, a, b, level);
    if (res !== null) return res;
    // Unhinted leg between two doorways on the SAME shared wall: (a+b)/2 lies
    // on the wall line, so roomAt(mid) can pick the neighbouring room instead
    // of the room containing both doors. Retry any other room on this storey
    // whose polygon borders both endpoints.
    if (!hinted) {
      const nearRoom = (rm: NavRoom, p: Vector3): boolean =>
        InteriorNav.inPoly(rm.poly, p.x, p.z) || InteriorNav.polyEdgeDist(rm.poly, p.x, p.z).dist <= 0.85;
      for (const alt of this.rooms) {
        if (alt === primary || alt.level !== level || this.isTerrainRoom(alt)) continue;
        if (!nearRoom(alt, a) || !nearRoom(alt, b)) continue;
        const altRes = this.solveLegInRoom(alt, a, b, level);
        if (altRes !== null) return altRes;
      }
    }
    return null;
  }

  /** Does the straight run a->b stay inside the room's polygon, leaving it
   *  only through a known doorway (furniture ignored)? */
  private segInsideRoom(room: NavRoom, a: Vector3, b: Vector3): boolean {
    const len = Math.hypot(b.x - a.x, b.z - a.z);
    // Both ends may stand ON the wall line (a doorway), so only the run between
    // them is tested.
    const margin = 0.25;
    if (len <= margin * 2) return true;
    const steps = Math.ceil((len - margin * 2) / 0.25);
    for (let i = 0; i <= steps; i++) {
      const d = margin + ((len - margin * 2) * i) / steps;
      const t = d / len;
      const x = a.x + (b.x - a.x) * t;
      const z = a.z + (b.z - a.z) * t;
      if (InteriorNav.inPoly(room.poly, x, z)) continue;
      // Out of the polygon is a wall unless it is a doorway: a run that
      // passes out through a door the nav knows is a walk, not a ghost.
      const atDoor = this.doors.some((dr) => dr.level === room.level
        && Math.hypot(dr.x - x, dr.z - z) <= (dr.halfWidth ?? 0.6) + 0.35);
      if (!atDoor) return false;
    }
    return true;
  }

  slide(from: Vector3, to: Vector3): Vector3 {
    const level = this.levelAt(from);
    const room = this.roomAt(level, from.x, from.z);
    const grid = room ? this.gridFor(room, 'normal') : null;
    const steps = Math.max(1, Math.ceil(Math.hypot(to.x - from.x, to.z - from.z) / (grid ? grid.cell * 0.5 : 0.15)));
    let lastX = from.x;
    let lastZ = from.z;
    let moved = false;
    for (let i = 1; i <= steps; i++) {
      const t = i / steps;
      const x = from.x + (to.x - from.x) * t;
      const z = from.z + (to.z - from.z) * t;
      if (grid ? this.cellBlocked(grid, x, z) : !this.isObstacleClear(new Vector3(x, from.y, z), 0.2)) break;
      lastX = x;
      lastZ = z;
      moved = true;
    }
    return moved ? this.drape(new Vector3(lastX, to.y, lastZ)) : from.clone();
  }
}
