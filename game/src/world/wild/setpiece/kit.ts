import type { Scene, StandardMaterial } from '@babylonjs/core';
import { Mesh, MeshBuilder, VertexData } from '@babylonjs/core';
import { WX, archAlpha } from '../../../render/archSurface';
import { WALL, settlementKit } from '../../../render/settlementKit';
import { frontWinding } from '../../../render/settlementMeshes';

/**
 * THE SET-PIECE KIT — the shared vocabulary of Open Country's set-pieces (a
 * wreck on the sand, salt pans, a boat drawn up, a net rack, peat stacks and
 * the banks they were cut from), built on the SETTLEMENT KIT's own materials
 * (render/settlementKit.ts) so a wreck's timbers, a salt pan's clay and a
 * town's houses are one family: the same grade, the same cloud shade, the
 * same lying snow (sceneSnow), the same shadows.
 *
 *   box    the kit's DETAIL material, a unit box thin-instanced with a colour
 *          per instance — every plank, rib, keel piece, thwart, turf of peat
 *          and rake handle in a place is ONE draw call
 *   pole   the same, a 10-sided unit cylinder (poles, the mast stump, oars)
 *   clay   the kit's WALL material in its RENDER layer (the painted daub,
 *          tinted to puddled clay): a salt pan's walls and floor
 *   meshes built shapes (a heap of salt, a bank of peat, nets) on the detail
 *          material or their own, listed so the scene can cast, show and
 *          dispose them
 *
 * Geometry helpers work in world space: `beam(a, b, w, t, n)` lays a box
 * from a to b, `w` wide across and `t` thick along the face normal `n`.
 */

export type V3 = [number, number, number];
export const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
export const add = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scl = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a: V3, b: V3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export type RGB = readonly [number, number, number];

/** Built geometry gathered into one mesh (SetPieceKit.group). */
export interface ShapeGroup {
  key: string;
  pos: number[];
  col: number[];
  idx: number[];
  uvs: number[] | null;
  mat: StandardMaterial;
  casts: boolean;
  mesh: Mesh | null;
  dirty: boolean;
}

/** Start a run of vertices in a group; returns its first index. Mark it dirty. */
export function groupBase(g: ShapeGroup): number {
  g.dirty = true;
  return g.pos.length / 3;
}

/** A thin-instanced source: matrices and (when coloured) an instance colour each. */
class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(readonly mesh: Mesh) {
    mesh.isPickable = false;
    mesh.receiveShadows = true;
  }
  put(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void {
    const az = cross(ax, ay);
    this.mats.push(ax[0] * sx, ax[1] * sx, ax[2] * sx, 0, ay[0] * sy, ay[1] * sy, ay[2] * sy, 0, az[0] * sz, az[1] * sz, az[2] * sz, 0, p[0], p[1], p[2], 1);
    this.cols.push(col[0], col[1], col[2], col[3] ?? 1);
  }
  commit(): boolean {
    if (!this.mats.length) {
      this.mesh.setEnabled(false);
      return false;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16, true);
    this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4, true);
    this.mesh.thinInstanceRefreshBoundingInfo(false);
    return true;
  }
}

export class SetPieceKit {
  readonly detail: StandardMaterial;
  private readonly boxB: Bucket;
  private readonly poleB: Bucket;
  private readonly clayB: Bucket;
  /** Built shapes, each its own mesh. */
  readonly built: Mesh[] = [];
  /** Built shapes that are not to cast (nets, brine, salt crust). */
  private readonly quiet = new Set<Mesh>();
  private dirty = false;

  constructor(readonly scene: Scene) {
    const kit = settlementKit(scene);
    this.detail = kit.detailMat;
    const box = MeshBuilder.CreateBox('wild:sp:box', { size: 1 }, scene);
    box.material = kit.detailMat;
    this.boxB = new Bucket(box);
    const pole = MeshBuilder.CreateCylinder('wild:sp:pole', { height: 1, diameter: 1, tessellation: 10 }, scene);
    pole.material = kit.detailMat;
    this.poleB = new Bucket(pole);
    const clay = MeshBuilder.CreateBox('wild:sp:clay', { size: 1 }, scene);
    clay.material = kit.wallMat;
    this.clayB = new Bucket(clay);
    for (const b of [this.boxB, this.poleB, this.clayB]) b.mesh.setEnabled(false);
  }

  /** A box from `a` to `b` (its length), `w` wide, `t` thick along the face normal `n`. */
  beam(a: V3, b: V3, w: number, t: number, n: V3, col: RGB): void {
    const d = sub(b, a);
    const len = Math.hypot(d[0], d[1], d[2]);
    if (len < 1e-4) return;
    const ay = scl(d, 1 / len);
    let ax = cross(n, ay);
    if (Math.hypot(ax[0], ax[1], ax[2]) < 1e-4) ax = cross([0.31, 0.9, 0.3], ay);
    ax = norm(ax);
    this.boxB.put(ax, ay, w, len, t, scl(add(a, b), 0.5), [col[0], col[1], col[2], 1]);
    this.dirty = true;
  }

  /** A box at `p` with its own axes (unit, x and y; z follows) and size. */
  box(p: V3, ax: V3, ay: V3, sx: number, sy: number, sz: number, col: RGB): void {
    this.boxB.put(ax, ay, sx, sy, sz, p, [col[0], col[1], col[2], 1]);
    this.dirty = true;
  }

  /** A round pole from `a` to `b`, `d` thick. */
  pole(a: V3, b: V3, d: number, col: RGB): void {
    const v = sub(b, a);
    const len = Math.hypot(v[0], v[1], v[2]);
    if (len < 1e-4) return;
    const ay = scl(v, 1 / len);
    const ax = norm(Math.abs(ay[1]) > 0.9 ? cross([1, 0, 0], ay) : cross([0, 1, 0], ay));
    this.poleB.put(ax, ay, d, len, d, scl(add(a, b), 0.5), [col[0], col[1], col[2], 1]);
    this.dirty = true;
  }

  /** A block of puddled clay (the settlement kit's daub, tinted), axis-aligned to (ax, ay). */
  clay(p: V3, ax: V3, ay: V3, sx: number, sy: number, sz: number, tint: RGB): void {
    this.clayB.put(ax, ay, sx, sy, sz, p, [tint[0], tint[1], tint[2], archAlpha(WALL.RENDER, WX.NONE)]);
    this.dirty = true;
  }

  /** A built shape: positions, vertex colours and triangles wound toward `outOf(centroid)`. */
  shape(name: string, pos: number[], col: number[], idx: number[], opts: { mat?: StandardMaterial; casts?: boolean; uvs?: number[] } = {}): Mesh {
    const nrm: number[] = new Array(pos.length).fill(0);
    VertexData.ComputeNormals(pos, idx, nrm);
    const m = new Mesh(name, this.scene);
    const vd = new VertexData();
    vd.positions = pos;
    vd.normals = nrm;
    vd.colors = col;
    if (opts.uvs) vd.uvs = opts.uvs;
    vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
    vd.applyToMesh(m);
    m.material = opts.mat ?? this.detail;
    m.isPickable = false;
    m.receiveShadows = true;
    this.built.push(m);
    if (opts.casts === false) this.quiet.add(m);
    return m;
  }

  /**
   * A GROUP: built geometry of one kind (every salt heap, every pan's brine,
   * every peat bank in the place) gathered into ONE mesh, rebuilt on commit,
   * so a kind of shape costs one draw however many set-pieces lay it.
   */
  group(key: string, opts: { mat?: StandardMaterial; casts?: boolean; uvs?: boolean } = {}): ShapeGroup {
    let g = this.groups.get(key);
    if (!g) {
      g = { key, pos: [], col: [], idx: [], uvs: opts.uvs ? [] : null, mat: opts.mat ?? this.detail, casts: opts.casts !== false, mesh: null, dirty: false };
      this.groups.set(key, g);
    }
    return g;
  }

  /** Push the instance buffers and rebuild the groups (after a set-piece was laid). */
  commit(): void {
    if (this.dirty) {
      this.dirty = false;
      this.boxB.commit();
      this.poleB.commit();
      this.clayB.commit();
    }
    for (const g of this.groups.values()) {
      if (!g.dirty) continue;
      g.dirty = false;
      g.mesh?.dispose();
      g.mesh = null;
      if (!g.idx.length) continue;
      const nrm: number[] = new Array(g.pos.length).fill(0);
      VertexData.ComputeNormals(g.pos, g.idx, nrm);
      const m = new Mesh(`wild:sp:${g.key}`, this.scene);
      const vd = new VertexData();
      vd.positions = g.pos;
      vd.normals = nrm;
      vd.colors = g.col;
      if (g.uvs) vd.uvs = g.uvs;
      vd.indices = g.pos.length / 3 > 65535 ? new Uint32Array(g.idx) : g.idx.slice();
      vd.applyToMesh(m);
      m.material = g.mat;
      m.isPickable = false;
      m.receiveShadows = true;
      g.mesh = m;
      this.onBuilt?.(m, g.casts);
    }
  }

  /** Told of a group mesh as it is (re)built, and whether it casts. */
  onBuilt: ((m: Mesh, casts: boolean) => void) | null = null;

  private readonly groups = new Map<string, ShapeGroup>();

  /** Every mesh the kit draws. */
  meshes(): Mesh[] {
    const gm = [...this.groups.values()].map((g) => g.mesh).filter((m): m is Mesh => !!m);
    return [this.boxB.mesh, this.poleB.mesh, this.clayB.mesh, ...this.built, ...gm];
  }

  /** What casts a shadow (not the nets, the brine or the salt's crust). */
  casters(): Mesh[] {
    const gm = [...this.groups.values()].filter((g) => g.casts && g.mesh).map((g) => g.mesh as Mesh);
    return [this.boxB.mesh, this.poleB.mesh, this.clayB.mesh, ...this.built.filter((m) => !this.quiet.has(m)), ...gm];
  }

  dispose(): void {
    for (const m of this.meshes()) m.dispose();
  }
}

/**
 * Wind index triangles front-facing toward `out` (Babylon's measured front
 * face, settlementMeshes.frontWinding), never by hand.
 */
export function wind(pos: number[], idx: number[], a: number, b: number, c: number, out: V3): void {
  const w = frontWinding();
  const ux = pos[b * 3] - pos[a * 3];
  const uy = pos[b * 3 + 1] - pos[a * 3 + 1];
  const uz = pos[b * 3 + 2] - pos[a * 3 + 2];
  const vx = pos[c * 3] - pos[a * 3];
  const vy = pos[c * 3 + 1] - pos[a * 3 + 1];
  const vz = pos[c * 3 + 2] - pos[a * 3 + 2];
  const nx = uy * vz - uz * vy;
  const ny = uz * vx - ux * vz;
  const nz = ux * vy - uy * vx;
  if ((nx * out[0] + ny * out[1] + nz * out[2]) * w >= 0) idx.push(a, b, c);
  else idx.push(a, c, b);
}

/** A colour with a little variation (0..1 `k` from a hash), never above 1. */
export const vary = (c: RGB, k: number, amt = 0.14): RGB => {
  const f = 1 + (k - 0.5) * 2 * amt;
  return [Math.min(1, c[0] * f), Math.min(1, c[1] * f), Math.min(1, c[2] * f)];
};

/** A navigation rect along unit (ax, az): `hl` along it, `hw` across (interiorNav's frame). */
export interface SetPieceObstacle {
  x: number;
  z: number;
  hw: number;
  hl: number;
  yaw: number;
}
export const rectAlong = (x: number, z: number, ax: number, az: number, hl: number, hw: number): SetPieceObstacle => ({
  x,
  z,
  hw,
  hl,
  // interiorNav.inRect: local z runs (-sin yaw, cos yaw)
  yaw: Math.atan2(-ax, az),
});
