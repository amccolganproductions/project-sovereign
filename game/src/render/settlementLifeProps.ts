import { BoundingInfo, Mesh, Scene, Vector3, VertexData } from '@babylonjs/core';

/**
 * THE TOWN'S LIFE — geometry. The props of the trade yards and the common
 * places (an anvil on its stump, a quench tub, tanning pits, dye vats and a
 * tenter frame, a potter's kiln and his pots, a timber stack and a sawing
 * trestle, faggots, reed bundles and a ladder, an ale-stake, a bench, a
 * trough, a well, a market cross) and the animals in the street (hens, geese,
 * a pig, a dog, a tethered horse, sheep and a cow). Everything here is built
 * in a LOCAL frame by a `Shaper` and handed out as a `Geo` — positions,
 * normals, colours and indices — which settlementLife.ts either BAKES into
 * one merged world-space mesh (the yards: one draw for the whole town) or
 * poses every frame on the CPU (the animals: one draw for every beast).
 *
 * Why merged meshes and not thin instances. The dressing's sources are the
 * same prop repeated hundreds of times (a tree, a hurdle), which is what thin
 * instances are for. A town's yards are the opposite — thirty kinds of thing,
 * a handful of each — and thirty sources would be thirty draws plus three
 * more per shadow cascade apiece. Baked, the yards cost one draw and one per
 * cascade, whatever the town holds.
 *
 * Conventions, the dressing's (settlementProps.ts): vertex-coloured, no UVs,
 * drawn with the kit's detail material; base at y = 0; faces wound
 * front-facing toward the outward direction the caller names (measured
 * against Babylon's stock box once); normals computed from the topology —
 * smooth where vertices are shared (a blob), faceted where they are not.
 *
 * An animal's forward is local +x, its up +y, and its vertices carry a PART:
 * 0 the body, 1 the head and neck (pitched about `pivotHead`), 2 the tail
 * (swung about `pivotTail`). That is the whole rig.
 */

export type V3 = [number, number, number];
export type RGB = readonly [number, number, number];

/** A piece of geometry in its own frame. `part` per vertex (animals). */
export interface Geo {
  pos: number[];
  nrm: number[];
  col: number[];
  idx: number[];
  part: number[];
}

/** An animal's template: geometry plus the pivots its parts move about. */
export interface AnimalGeo extends Geo {
  pivotHead: V3;
  pivotTail: V3;
}

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const mul = (c: RGB, k: number): RGB => [c[0] * k, c[1] * k, c[2] * k];

let windSign = 0;
function frontWinding(): number {
  if (windSign) return windSign;
  const vd = VertexData.CreateBox({ size: 1 });
  const p = vd.positions as ArrayLike<number>;
  const n = vd.normals as ArrayLike<number>;
  const i = vd.indices as ArrayLike<number>;
  const at = (k: number): V3 => [p[k * 3], p[k * 3 + 1], p[k * 3 + 2]];
  const c = cross(sub(at(i[1]), at(i[0])), sub(at(i[2]), at(i[0])));
  windSign = dot(c, [n[i[0] * 3], n[i[0] * 3 + 1], n[i[0] * 3 + 2]]) >= 0 ? 1 : -1;
  return windSign;
}

/** Small deterministic hash for baked variation. */
export function h01(a: number, b: number): number {
  const n = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return n - Math.floor(n);
}

/** A local-frame builder (settlementProps' Build, plus parts and tubes). */
export class Shaper {
  readonly pos: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];
  readonly part: number[] = [];
  /** The part new vertices belong to. */
  p = 0;

  v(q: V3, c: RGB): number {
    this.pos.push(q[0], q[1], q[2]);
    this.col.push(c[0], c[1], c[2], 1);
    this.part.push(this.p);
    return this.pos.length / 3 - 1;
  }
  private at(k: number): V3 {
    return [this.pos[k * 3], this.pos[k * 3 + 1], this.pos[k * 3 + 2]];
  }
  tri(a: number, b: number, c: number, out: V3): void {
    const pa = this.at(a);
    const g = dot(cross(sub(this.at(b), pa), sub(this.at(c), pa)), out) * frontWinding();
    if (g >= 0) this.idx.push(a, b, c);
    else this.idx.push(a, c, b);
  }
  poly(pts: V3[], out: V3, c: RGB): void {
    const ids = pts.map((q) => this.v(q, c));
    for (let i = 1; i + 1 < ids.length; i++) this.tri(ids[0], ids[i], ids[i + 1], out);
  }
  /** Both faces (cloth, a hide): the back a shade darker. */
  poly2(pts: V3[], out: V3, c: RGB, back = 0.72): void {
    this.poly(pts, out, c);
    this.poly(pts, [-out[0], -out[1], -out[2]], mul(c, back));
  }
  box(min: V3, max: V3, c: RGB, bottom = false): void {
    const [x0, y0, z0] = min;
    const [x1, y1, z1] = max;
    const cs = mul(c, 0.9);
    this.poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], cs);
    this.poly([[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]], [0, 0, -1], cs);
    this.poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], [1, 0, 0], cs);
    this.poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], cs);
    this.poly([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], [0, 1, 0], c);
    if (bottom) this.poly([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], [0, -1, 0], cs);
  }
  /** A square-section bar between two points; `t1` tapers the far end. */
  beam(a: V3, b: V3, t: number, c: RGB, t1 = t): void {
    const d = norm(sub(b, a));
    const ref: V3 = Math.abs(d[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0];
    const u = norm(cross(d, ref));
    const w = norm(cross(d, u));
    const corner = (q: V3, su: number, sw: number, hs: number): V3 => [
      q[0] + (u[0] * su + w[0] * sw) * hs,
      q[1] + (u[1] * su + w[1] * sw) * hs,
      q[2] + (u[2] * su + w[2] * sw) * hs,
    ];
    const sides: [number, number][] = [[1, 1], [-1, 1], [-1, -1], [1, -1]];
    for (let i = 0; i < 4; i++) {
      const [su0, sw0] = sides[i];
      const [su1, sw1] = sides[(i + 1) % 4];
      const out = norm([
        u[0] * (su0 + su1) + w[0] * (sw0 + sw1),
        u[1] * (su0 + su1) + w[1] * (sw0 + sw1),
        u[2] * (su0 + su1) + w[2] * (sw0 + sw1),
      ]);
      this.poly([corner(a, su0, sw0, t / 2), corner(a, su1, sw1, t / 2), corner(b, su1, sw1, t1 / 2), corner(b, su0, sw0, t1 / 2)], out, c);
    }
    if (t1 > 1e-4) this.poly([corner(b, 1, 1, t1 / 2), corner(b, -1, 1, t1 / 2), corner(b, -1, -1, t1 / 2), corner(b, 1, -1, t1 / 2)], d, c);
  }
  /** A round bar (a log, a bundle) with flat end caps in `cEnd`. */
  tube(a: V3, b: V3, r: number, seg: number, c: RGB, cEnd: RGB = c, bands: { at: number; c: RGB }[] = []): void {
    const d = norm(sub(b, a));
    const ref: V3 = Math.abs(d[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0];
    const u = norm(cross(d, ref));
    const w = norm(cross(d, u));
    const ringAt = (q: V3): V3[] => Array.from({ length: seg }, (_, k) => {
      const ang = (k / seg) * Math.PI * 2;
      const cs = Math.cos(ang) * r;
      const sn = Math.sin(ang) * r;
      return [q[0] + u[0] * cs + w[0] * sn, q[1] + u[1] * cs + w[1] * sn, q[2] + u[2] * cs + w[2] * sn] as V3;
    });
    // split the length at each band so a tie reads as a hard ring of colour
    const stops = [0, ...bands.flatMap((bd) => [bd.at - 0.03, bd.at + 0.03]).filter((s) => s > 0 && s < 1), 1].sort((x, y) => x - y);
    for (let s = 0; s + 1 < stops.length; s++) {
      const t0 = stops[s];
      const t1 = stops[s + 1];
      const mid = (t0 + t1) / 2;
      const band = bands.find((bd) => Math.abs(bd.at - mid) < 0.031);
      const colr = band ? band.c : c;
      const A = ringAt([a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0, a[2] + (b[2] - a[2]) * t0]);
      const B = ringAt([a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1, a[2] + (b[2] - a[2]) * t1]);
      for (let k = 0; k < seg; k++) {
        const k2 = (k + 1) % seg;
        const ang = ((k + 0.5) / seg) * Math.PI * 2;
        const out: V3 = [u[0] * Math.cos(ang) + w[0] * Math.sin(ang), u[1] * Math.cos(ang) + w[1] * Math.sin(ang), u[2] * Math.cos(ang) + w[2] * Math.sin(ang)];
        this.poly([A[k], A[k2], B[k2], B[k]], out, colr);
      }
    }
    this.poly(ringAt(b), d, cEnd);
    this.poly(ringAt(a), [-d[0], -d[1], -d[2]], cEnd);
  }
  /** A lathe round Y from (radius, y, colour) rows, bottom to top. */
  lathe(prof: [number, number, RGB][], seg: number, cx = 0, cz = 0, crease = false, phase = 0): void {
    const ringPos = (r: number, y: number, i: number): V3 => {
      const a = ((i + phase) / seg) * Math.PI * 2;
      return [cx + Math.cos(a) * r, y, cz + Math.sin(a) * r];
    };
    const rings: number[][] = [];
    for (const [r, y, c] of prof) {
      const ring: number[] = [];
      for (let i = 0; i < seg; i++) ring.push(this.v(ringPos(r, y, i), c));
      rings.push(ring);
    }
    for (let k = 0; k + 1 < prof.length; k++) {
      let lo = rings[k];
      const hi = rings[k + 1];
      if (crease && k > 0) {
        const [r, y] = prof[k];
        lo = [];
        for (let i = 0; i < seg; i++) lo.push(this.v(ringPos(r, y, i), prof[k + 1][2]));
      }
      for (let i = 0; i < seg; i++) {
        const j = (i + 1) % seg;
        const a = ((i + 0.5 + phase) / seg) * Math.PI * 2;
        const out: V3 = [Math.cos(a), (prof[k][0] - prof[k + 1][0]) * 2, Math.sin(a)];
        if (prof[k + 1][0] < 1e-4) {
          this.tri(lo[i], lo[j], hi[i], out);
        } else {
          this.tri(lo[i], lo[j], hi[j], out);
          this.tri(lo[i], hi[j], hi[i], out);
        }
      }
    }
  }
  /** A flat disc (a liquid's surface, a lid), facing up or down. */
  disc(cx: number, y: number, cz: number, r: number, seg: number, up: boolean, c: RGB, rz = r): void {
    const mid = this.v([cx, y, cz], c);
    const ring: number[] = [];
    for (let i = 0; i < seg; i++) {
      const a = (i / seg) * Math.PI * 2;
      ring.push(this.v([cx + Math.cos(a) * r, y, cz + Math.sin(a) * rz], c));
    }
    for (let i = 0; i < seg; i++) this.tri(mid, ring[i], ring[(i + 1) % seg], [0, up ? 1 : -1, 0]);
  }
  /** A flat ring between two radii, facing up (a well's coping, a tub's rim). */
  annulus(cx: number, y: number, cz: number, r0: number, r1: number, seg: number, c: RGB): void {
    for (let i = 0; i < seg; i++) {
      const a = (i / seg) * Math.PI * 2;
      const b = ((i + 1) / seg) * Math.PI * 2;
      this.poly([
        [cx + Math.cos(a) * r0, y, cz + Math.sin(a) * r0],
        [cx + Math.cos(a) * r1, y, cz + Math.sin(a) * r1],
        [cx + Math.cos(b) * r1, y, cz + Math.sin(b) * r1],
        [cx + Math.cos(b) * r0, y, cz + Math.sin(b) * r0],
      ], [0, 1, 0], c);
    }
  }
  /**
   * An ellipsoid (an icosahedron, subdivided `subdiv` times) centred at `c`
   * with radii `r`, its vertices pushed in and out by `lump` (wool, a bush,
   * a sack), coloured by `shade(unit direction)`. Shared vertices: smooth.
   */
  ell(c: V3, r: V3, shade: RGB | ((d: V3) => RGB), subdiv = 0, lump = 0, seed = 1): void {
    const t = (1 + Math.sqrt(5)) / 2;
    const verts: V3[] = [
      [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0],
      [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
      [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
    ].map((q) => norm(q as V3));
    let faces: [number, number, number][] = [
      [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
      [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
      [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
      [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
    ];
    for (let s = 0; s < subdiv; s++) {
      const mids = new Map<string, number>();
      const mid = (a: number, b: number) => {
        const k = a < b ? `${a}:${b}` : `${b}:${a}`;
        let m = mids.get(k);
        if (m === undefined) {
          m = verts.length;
          verts.push(norm([(verts[a][0] + verts[b][0]) / 2, (verts[a][1] + verts[b][1]) / 2, (verts[a][2] + verts[b][2]) / 2]));
          mids.set(k, m);
        }
        return m;
      };
      const next: [number, number, number][] = [];
      for (const [a, b, cc] of faces) {
        const ab = mid(a, b);
        const bc = mid(b, cc);
        const ca = mid(cc, a);
        next.push([a, ab, ca], [b, bc, ab], [cc, ca, bc], [ab, bc, ca]);
      }
      faces = next;
    }
    const ids = verts.map((d) => {
      const k = lump > 0 ? 1 + lump * (h01(d[0] * 3.1 + seed, d[1] * 2.7 + d[2] * 1.9 + seed * 0.37) - 0.5) * 2 : 1;
      const col = typeof shade === 'function' ? shade(d) : shade;
      return this.v([c[0] + d[0] * r[0] * k, c[1] + d[1] * r[1] * k, c[2] + d[2] * r[2] * k], col);
    });
    for (const [a, b, cc] of faces) {
      const o = norm([verts[a][0] + verts[b][0] + verts[cc][0], verts[a][1] + verts[b][1] + verts[cc][1], verts[a][2] + verts[b][2] + verts[cc][2]]);
      this.tri(ids[a], ids[b], ids[cc], o);
    }
  }

  geo(): Geo {
    const nrm: number[] = [];
    VertexData.ComputeNormals(this.pos, this.idx, nrm);
    return { pos: this.pos, nrm, col: this.col, idx: this.idx, part: this.part };
  }
}

/** Read a mesh's vertex data back as a Geo (a dressing prop reused), then
 *  dispose the mesh: the yards bake it, they never draw it. */
export function geoOfMesh(m: Mesh): Geo {
  const pos = Array.from(m.getVerticesData('position') ?? []);
  const nrm = Array.from(m.getVerticesData('normal') ?? []);
  const n = pos.length / 3;
  const colRaw = m.getVerticesData('color');
  const col = colRaw ? Array.from(colRaw) : new Array(n * 4).fill(1);
  const idx = Array.from(m.getIndices() ?? []);
  m.dispose();
  return { pos, nrm, col, idx, part: new Array(n).fill(0) };
}

// ---------------------------------------------------------------------------
// Placement matrices: 3x4, rotation*scale then translation.
// ---------------------------------------------------------------------------

/** A placement: yaw turns local +x to (cos yaw, 0, -sin yaw) — the dressing's
 *  own convention (settlementDressing Bucket.put). `pitch` raises the local
 *  +x end (about local z) and `roll` tips local +y toward +z (about local x),
 *  both applied before the yaw. Scale is per axis. */
export type M34 = [number, number, number, number, number, number, number, number, number, number, number, number];

export function place(x: number, y: number, z: number, yaw = 0, sx = 1, sy = sx, sz = sx, pitch = 0, roll = 0): M34 {
  const c = Math.cos(yaw);
  const s = Math.sin(yaw);
  const cp = Math.cos(pitch);
  const sp = Math.sin(pitch);
  const cr = Math.cos(roll);
  const sr = Math.sin(roll);
  // R = Ry * Rz(pitch) * Rx(roll), columns are the images of local x, y, z.
  // Rz*Rx: x -> (cp, sp, 0); y -> (-sp*cr, cp*cr, sr); z -> (sp*sr, -cp*sr, cr)
  const lx: V3 = [cp, sp, 0];
  const ly: V3 = [-sp * cr, cp * cr, sr];
  const lz: V3 = [sp * sr, -cp * sr, cr];
  const ry = (v: V3): V3 => [c * v[0] + s * v[2], v[1], -s * v[0] + c * v[2]];
  const X = ry(lx);
  const Y = ry(ly);
  const Z = ry(lz);
  // row-major 3x4: world = [X Y Z] * diag(sx, sy, sz) * p + t
  return [
    X[0] * sx, Y[0] * sy, Z[0] * sz, x,
    X[1] * sx, Y[1] * sy, Z[1] * sz, y,
    X[2] * sx, Y[2] * sy, Z[2] * sz, z,
  ];
}

/** World-space merge of many placed Geos into one mesh. */
export class Baker {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];
  readonly min: V3 = [Infinity, Infinity, Infinity];
  readonly max: V3 = [-Infinity, -Infinity, -Infinity];

  get empty(): boolean {
    return this.idx.length === 0;
  }
  get triangles(): number {
    return this.idx.length / 3;
  }

  add(g: Geo, m: M34, tint?: RGB): void {
    const base = this.pos.length / 3;
    const n = g.pos.length / 3;
    // inverse-transpose for the normals: columns divided by their squared
    // lengths (rotation * diagonal scale), then normalised
    const cx: V3 = [m[0], m[4], m[8]];
    const cy: V3 = [m[1], m[5], m[9]];
    const cz: V3 = [m[2], m[6], m[10]];
    const lx2 = dot(cx, cx) || 1;
    const ly2 = dot(cy, cy) || 1;
    const lz2 = dot(cz, cz) || 1;
    for (let i = 0; i < n; i++) {
      const px = g.pos[i * 3];
      const py = g.pos[i * 3 + 1];
      const pz = g.pos[i * 3 + 2];
      const wx = m[0] * px + m[1] * py + m[2] * pz + m[3];
      const wy = m[4] * px + m[5] * py + m[6] * pz + m[7];
      const wz = m[8] * px + m[9] * py + m[10] * pz + m[11];
      this.pos.push(wx, wy, wz);
      if (wx < this.min[0]) this.min[0] = wx;
      if (wy < this.min[1]) this.min[1] = wy;
      if (wz < this.min[2]) this.min[2] = wz;
      if (wx > this.max[0]) this.max[0] = wx;
      if (wy > this.max[1]) this.max[1] = wy;
      if (wz > this.max[2]) this.max[2] = wz;
      const nx = g.nrm[i * 3];
      const ny = g.nrm[i * 3 + 1];
      const nz = g.nrm[i * 3 + 2];
      const ax = (cx[0] * nx) / lx2 + (cy[0] * ny) / ly2 + (cz[0] * nz) / lz2;
      const ay = (cx[1] * nx) / lx2 + (cy[1] * ny) / ly2 + (cz[1] * nz) / lz2;
      const az = (cx[2] * nx) / lx2 + (cy[2] * ny) / ly2 + (cz[2] * nz) / lz2;
      const l = Math.hypot(ax, ay, az) || 1;
      this.nrm.push(ax / l, ay / l, az / l);
      const k = tint ?? [1, 1, 1];
      this.col.push(g.col[i * 4] * k[0], g.col[i * 4 + 1] * k[1], g.col[i * 4 + 2] * k[2], 1);
    }
    for (const j of g.idx) this.idx.push(base + j);
  }

  mesh(name: string, scene: Scene): Mesh | null {
    if (this.empty) return null;
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = new Float32Array(this.pos);
    vd.normals = new Float32Array(this.nrm);
    vd.colors = new Float32Array(this.col);
    vd.indices = this.pos.length / 3 > 65535 ? new Uint32Array(this.idx) : new Uint16Array(this.idx);
    vd.applyToMesh(m, false);
    m.isPickable = false;
    m.setBoundingInfo(new BoundingInfo(new Vector3(...this.min), new Vector3(...this.max)));
    return m;
  }
}

// ---------------------------------------------------------------------------
// Colours — albedo-like, tuned under the house grade like the dressing's.
// ---------------------------------------------------------------------------

export const WOOD: RGB = [0.46, 0.35, 0.24];
export const WOOD_DARK: RGB = [0.3, 0.23, 0.17];
export const WOOD_PALE: RGB = [0.62, 0.5, 0.35];
export const IRON: RGB = [0.19, 0.19, 0.2];
export const STONE: RGB = [0.66, 0.63, 0.57];
export const STONE_DARK: RGB = [0.5, 0.48, 0.44];
export const STRAW: RGB = [0.72, 0.62, 0.38];
export const BRUSH: RGB = [0.42, 0.33, 0.22];
export const WATER: RGB = [0.13, 0.15, 0.16];
export const LEAF: RGB = [0.27, 0.36, 0.14];
export const CLAY: RGB = [0.62, 0.38, 0.25];
export const HESSIAN: RGB = [0.63, 0.53, 0.37];
/** Dyes of the period: woad, madder, weld, and the brown of walnut hulls. */
export const DYES: RGB[] = [
  [0.2, 0.28, 0.5],
  [0.58, 0.16, 0.12],
  [0.74, 0.62, 0.2],
  [0.47, 0.32, 0.2],
  [0.3, 0.4, 0.22],
];
export const DYE_LIQUOR: RGB[] = [
  [0.1, 0.14, 0.3],
  [0.34, 0.07, 0.06],
  [0.46, 0.38, 0.08],
  [0.24, 0.15, 0.08],
  [0.14, 0.2, 0.1],
];

// ---------------------------------------------------------------------------
// The yards' props (local frame, base at y = 0)
// ---------------------------------------------------------------------------

/** An anvil on its elm stump: horn toward +x. ~110 triangles. */
export function anvilGeo(): Geo {
  const g = new Shaper();
  g.lathe([[0.27, 0, WOOD_DARK], [0.25, 0.25, WOOD], [0.24, 0.5, WOOD]], 8);
  g.disc(0, 0.5, 0, 0.24, 8, true, WOOD_PALE);
  g.box([-0.09, 0.5, -0.07], [0.09, 0.6, 0.07], IRON); // waist
  g.box([-0.21, 0.6, -0.085], [0.2, 0.72, 0.085], IRON); // face
  g.beam([0.2, 0.67, 0], [0.43, 0.69, 0], 0.13, IRON, 0.01); // horn
  g.box([-0.27, 0.64, -0.06], [-0.2, 0.72, 0.06], IRON); // heel
  return g.geo();
}

/** A grindstone: a stone wheel on its axle in a low frame, a crank. */
export function grindstoneGeo(): Geo {
  const g = new Shaper();
  for (const x of [-0.3, 0.3]) {
    for (const z of [-0.18, 0.18]) g.beam([x, 0, z], [x * 0.8, 0.55, z * 0.9], 0.06, WOOD_DARK);
  }
  g.box([-0.34, 0.5, -0.2], [0.34, 0.56, 0.2], WOOD);
  g.tube([0, 0.78, -0.08], [0, 0.78, 0.08], 0.42, 12, [0.58, 0.56, 0.52], [0.52, 0.5, 0.46]);
  g.beam([0, 0.78, -0.3], [0, 0.78, 0.3], 0.05, IRON);
  g.beam([0, 0.78, 0.3], [0, 0.6, 0.34], 0.035, IRON);
  return g.geo();
}

/** A cart's wheel standing on its rim (in the xy plane), to lean on a wall. */
export function wheelGeo(): Geo {
  const g = new Shaper();
  const R = 0.56;
  const c: V3 = [0, R, 0];
  const n = 12;
  for (let i = 0; i < n; i++) {
    const a0 = (i / n) * Math.PI * 2;
    const a1 = ((i + 1) / n) * Math.PI * 2;
    g.beam([c[0] + Math.cos(a0) * R, c[1] + Math.sin(a0) * R, 0], [c[0] + Math.cos(a1) * R, c[1] + Math.sin(a1) * R, 0], 0.08, WOOD_DARK);
  }
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2;
    g.beam(c, [c[0] + Math.cos(a) * (R - 0.04), c[1] + Math.sin(a) * (R - 0.04), 0], 0.04, WOOD);
  }
  g.tube([0, R, -0.1], [0, R, 0.1], 0.09, 8, WOOD, WOOD_PALE);
  return g.geo();
}

/** A stave tub (quench tub, dye vat): its liquor near the brim. */
export function tubGeo(r: number, h: number, liquid: RGB, hoops = true): Geo {
  const g = new Shaper();
  const hoop = mul(WOOD_DARK, 0.7);
  g.lathe(hoops
    ? [[r * 0.9, 0, WOOD_DARK], [r * 0.93, h * 0.18, hoop], [r * 0.95, h * 0.3, WOOD], [r, h * 0.78, WOOD], [r * 1.0, h * 0.88, hoop], [r * 1.02, h, WOOD]]
    : [[r * 0.9, 0, WOOD_DARK], [r, h * 0.6, WOOD], [r * 1.02, h, WOOD]], 10, 0, 0, hoops);
  g.annulus(0, h, 0, r * 0.9, r * 1.02, 10, WOOD_PALE);
  g.disc(0, h * 0.93, 0, r * 0.91, 10, true, liquid);
  return g.geo();
}

/** A bucket with a rope bail. */
export function bucketGeo(): Geo {
  const g = new Shaper();
  g.lathe([[0.13, 0, WOOD_DARK], [0.14, 0.05, IRON], [0.15, 0.1, WOOD], [0.17, 0.25, WOOD], [0.175, 0.28, IRON]], 8, 0, 0, true);
  g.disc(0, 0.25, 0, 0.16, 8, true, WATER);
  g.beam([-0.16, 0.28, 0], [0, 0.42, 0], 0.02, WOOD_DARK);
  g.beam([0, 0.42, 0], [0.16, 0.28, 0], 0.02, WOOD_DARK);
  return g.geo();
}

/** A tanning pit sunk in the yard: a plank kerb round its dark liquor.
 *  `w` along x, `l` along z. */
export function pitGeo(w: number, l: number, liquor: RGB): Geo {
  const g = new Shaper();
  const t = 0.12;
  const hgt = 0.12;
  g.box([-w / 2 - t, -0.05, -l / 2 - t], [w / 2 + t, hgt, -l / 2], WOOD_DARK);
  g.box([-w / 2 - t, -0.05, l / 2], [w / 2 + t, hgt, l / 2 + t], WOOD_DARK);
  g.box([-w / 2 - t, -0.05, -l / 2], [-w / 2, hgt, l / 2], WOOD_DARK);
  g.box([w / 2, -0.05, -l / 2], [w / 2 + t, hgt, l / 2], WOOD_DARK);
  g.poly([[-w / 2, 0.03, -l / 2], [w / 2, 0.03, -l / 2], [w / 2, 0.03, l / 2], [-w / 2, 0.03, l / 2]], [0, 1, 0], liquor);
  return g.geo();
}

/**
 * A frame of two posts and two rails with a cloth (or a hide) stretched on
 * it — the dyer's TENTER, or the tanner's hide frame. `len` along x.
 */
export function frameGeo(len: number, hgt: number, cloth: RGB, clothDrop = 0.9): Geo {
  const g = new Shaper();
  const post = WOOD_DARK;
  const n = len > 2.4 ? 3 : 2;
  for (let i = 0; i < n; i++) {
    const x = -len / 2 + (i / (n - 1)) * len;
    g.box([x - 0.05, 0, -0.05], [x + 0.05, hgt + 0.1, 0.05], post);
  }
  g.beam([-len / 2 - 0.1, hgt, 0], [len / 2 + 0.1, hgt, 0], 0.07, WOOD);
  const lo = hgt - clothDrop - 0.08;
  g.beam([-len / 2 - 0.1, lo, 0], [len / 2 + 0.1, lo, 0], 0.07, WOOD);
  const x0 = -len / 2 + 0.08;
  const x1 = len / 2 - 0.08;
  g.poly2([[x0, lo + 0.04, 0.045], [x1, lo + 0.04, 0.045], [x1, hgt - 0.04, 0.045], [x0, hgt - 0.04, 0.045]], [0, 0, 1], cloth, 0.8);
  return g.geo();
}

/** A potter's kiln: a clay dome on a fired foot, its flue at the top and
 *  its stoke-hole (dark) toward +x. ~140 triangles. */
export function kilnGeo(): Geo {
  const g = new Shaper();
  // daubed clay over a stone foot, blackened toward the flue
  const clay: RGB = [0.58, 0.45, 0.34];
  const foot: RGB = [0.46, 0.42, 0.37];
  const burnt: RGB = [0.27, 0.23, 0.2];
  g.lathe([
    [1.04, 0, mul(foot, 0.85)],
    [1.06, 0.32, foot],
    [0.98, 0.75, clay],
    [0.72, 1.12, mul(clay, 0.92)],
    [0.36, 1.36, burnt],
    [0.3, 1.52, burnt],
  ], 12);
  g.disc(0, 1.52, 0, 0.3, 12, true, [0.08, 0.07, 0.07]);
  // the stoke-hole: a dark arch-ish opening proud of the foot
  g.box([0.92, 0, -0.26], [1.18, 0.5, 0.26], [0.36, 0.26, 0.2]);
  g.poly([[1.185, 0.02, -0.17], [1.185, 0.02, 0.17], [1.185, 0.38, 0.17], [1.185, 0.38, -0.17]], [1, 0, 0], [0.06, 0.05, 0.05]);
  return g.geo();
}

/** A pot (a crock, a jug, a pitcher by `k`): terracotta or grey ware. */
export function potGeo(r: number, h: number, ware: RGB, k = 0): Geo {
  const g = new Shaper();
  const dk = mul(ware, 0.82);
  const neck = k % 3 === 0 ? 0.62 : k % 3 === 1 ? 0.5 : 0.8;
  g.lathe([[r * 0.62, 0, dk], [r, h * 0.42, ware], [r * 0.9, h * 0.7, ware], [r * neck, h * 0.9, dk], [r * (neck + 0.1), h, ware]], 8);
  g.disc(0, h * 0.97, 0, r * neck, 8, true, [0.1, 0.08, 0.07]);
  return g.geo();
}

/** Squared timbers in a stack along x, `layers` high, with spacers. */
export function timberGeo(len: number, layers: number, seed: number): Geo {
  const g = new Shaper();
  const s = 0.24;
  for (let L = 0; L < layers; L++) {
    const y = L * (s + 0.06);
    const n = 4 - (L % 2);
    for (let i = 0; i < n; i++) {
      const z = (i - (n - 1) / 2) * (s + 0.05) + (L % 2) * 0.02;
      const k = 0.88 + h01(seed + L, i) * 0.24;
      const dl = (h01(i, seed + L * 3) - 0.5) * 0.4;
      g.box([-len / 2 + dl, y + 0.06, z - s / 2], [len / 2 + dl, y + 0.06 + s, z + s / 2], mul(WOOD_PALE, k));
    }
    // spacers (stickers) under each layer
    for (const x of [-len * 0.35, 0, len * 0.35]) g.box([x - 0.05, y, -0.55], [x + 0.05, y + 0.06, 0.55], WOOD_DARK);
  }
  return g.geo();
}

/** A pair of sawing trestles with a log across them, the saw's cut begun. */
export function sawTrestleGeo(seed: number): Geo {
  const g = new Shaper();
  for (const x of [-0.8, 0.8]) {
    for (const s of [-1, 1]) {
      g.beam([x - 0.1, 0, s * 0.35], [x, 0.85, s * 0.05], 0.07, WOOD_DARK);
      g.beam([x + 0.1, 0, s * 0.35], [x, 0.85, s * 0.05], 0.07, WOOD_DARK);
    }
    g.beam([x, 0.86, -0.3], [x, 0.86, 0.3], 0.1, WOOD);
  }
  const bark: RGB = [0.33, 0.26, 0.19];
  const end: RGB = [0.72, 0.6, 0.43];
  g.tube([-1.5, 1.08, 0], [1.4, 1.1, 0], 0.2 + h01(seed, 3) * 0.04, 7, bark, end);
  // a pale sawn board already off it, leaning on the trestle
  g.box([-1.3, 0.95, 0.28], [0.9, 1.0, 0.52], WOOD_PALE);
  return g.geo();
}

/** Round logs piled in a pyramid along x (a woodcutter's). */
export function logPileGeo(len: number, seed: number): Geo {
  const g = new Shaper();
  const bark: RGB = [0.32, 0.25, 0.18];
  const end: RGB = [0.7, 0.58, 0.41];
  const rows = [4, 3, 2];
  const r = 0.16;
  for (let row = 0; row < rows.length; row++) {
    for (let i = 0; i < rows[row]; i++) {
      const z = (i - (rows[row] - 1) / 2) * r * 2.05;
      const y = r + row * r * 1.75;
      const dl = (h01(seed + row, i) - 0.5) * 0.3;
      const k = 0.85 + h01(i, seed + row) * 0.3;
      g.tube([-len / 2 + dl, y, z], [len / 2 + dl, y, z], r * (0.9 + h01(row, i + seed) * 0.2), 6, mul(bark, k), mul(end, k));
    }
  }
  return g.geo();
}

/** A chopping block with the axe left in it. */
export function chopBlockGeo(): Geo {
  const g = new Shaper();
  g.lathe([[0.3, 0, WOOD_DARK], [0.28, 0.45, WOOD]], 8);
  g.disc(0, 0.45, 0, 0.28, 8, true, WOOD_PALE);
  g.beam([0.02, 0.44, 0], [0.42, 0.95, 0.05], 0.045, WOOD);
  g.box([-0.04, 0.4, -0.02], [0.1, 0.5, 0.02], IRON);
  return g.geo();
}

/** A bundle (a faggot of brushwood, a sheaf of reed) lying along x, bound
 *  twice, resting on y = 0. `standing`: its axis runs from the origin out
 *  along +x instead (pitch it up to stand it on its end). */
export function bundleGeo(len: number, r: number, c: RGB, tie: RGB, standing = false): Geo {
  const g = new Shaper();
  const a: V3 = standing ? [0, 0, 0] : [-len / 2, r, 0];
  const b: V3 = standing ? [len, 0, 0] : [len / 2, r, 0];
  g.tube(a, b, r, 7, c, mul(c, 0.8), [
    { at: 0.25, c: tie },
    { at: 0.75, c: tie },
  ]);
  return g.geo();
}

/** An ale-stake: a pole out from the wall above the door with a bush of
 *  greenery hung at its end — the alehouse's sign. The wall is at z = 0, the
 *  pole runs out along +z, `y0` is where it leaves the wall. */
export function aleStakeGeo(y0: number, reach: number): Geo {
  const g = new Shaper();
  g.box([-0.09, y0 - 0.22, 0], [0.09, y0 + 0.12, 0.05], IRON); // wall plate
  g.beam([0, y0, 0.02], [0, y0 + 0.28, reach], 0.08, WOOD_DARK);
  g.beam([0, y0 - 0.2, 0.03], [0, y0 + 0.16, reach * 0.45], 0.04, IRON); // stay
  const tip: V3 = [0, y0 + 0.28, reach];
  g.beam(tip, [0, y0 - 0.02, reach], 0.02, WOOD_DARK); // the hanger
  g.ell([0, y0 - 0.3, reach], [0.5, 0.44, 0.5], (d) => mul(LEAF, 0.7 + 0.35 * (d[1] * 0.5 + 0.5)), 1, 0.3, 4.7);
  return g.geo();
}

/** A plank bench on two trestle feet, `len` along x. */
export function benchGeo(len: number): Geo {
  const g = new Shaper();
  g.box([-len / 2, 0.4, -0.15], [len / 2, 0.46, 0.15], WOOD);
  for (const x of [-len / 2 + 0.18, len / 2 - 0.18]) g.box([x - 0.04, 0, -0.13], [x + 0.04, 0.4, 0.13], WOOD_DARK);
  return g.geo();
}

/** A hitching rail: two posts and a rail, `len` along x (posts sunk below 0 for slopes). */
export function railGeo(len: number): Geo {
  const g = new Shaper();
  for (const x of [-len / 2, len / 2]) g.box([x - 0.06, -0.15, -0.06], [x + 0.06, 1.05, 0.06], WOOD_DARK);
  g.beam([-len / 2 - 0.1, 0.95, 0], [len / 2 + 0.1, 0.97, 0], 0.08, WOOD);
  return g.geo();
}

/** A trough (a hollowed log in a village, a stone one by a wellhouse). */
export function troughGeo(len: number, stone: boolean): Geo {
  const g = new Shaper();
  const c = stone ? STONE_DARK : WOOD;
  const w = 0.55;
  const h = 0.45;
  const t = 0.08;
  g.box([-len / 2, 0, -w / 2], [len / 2, h, -w / 2 + t], c);
  g.box([-len / 2, 0, w / 2 - t], [len / 2, h, w / 2], c);
  g.box([-len / 2, 0, -w / 2 + t], [-len / 2 + t, h, w / 2 - t], c);
  g.box([len / 2 - t, 0, -w / 2 + t], [len / 2, h, w / 2 - t], c);
  g.poly([[-len / 2 + t, h - 0.06, -w / 2 + t], [len / 2 - t, h - 0.06, -w / 2 + t], [len / 2 - t, h - 0.06, w / 2 - t], [-len / 2 + t, h - 0.06, w / 2 - t]], [0, 1, 0], WATER);
  return g.geo();
}

/** An open well: a rubble drum and its coping, the water down in it, a
 *  windlass on two posts under a little pent roof, the rope, and a bucket
 *  stood on the kerb. ~300 triangles. */
export function wellGeo(): Geo {
  const g = new Shaper();
  const r = 0.72;
  g.lathe([[r + 0.04, -0.05, STONE_DARK], [r, 0.4, STONE], [r, 0.72, STONE]], 12);
  g.annulus(0, 0.72, 0, r - 0.16, r + 0.04, 12, [0.72, 0.69, 0.62]);
  g.disc(0, 0.5, 0, r - 0.16, 12, true, [0.06, 0.07, 0.08]);
  for (const s of [-1, 1]) g.box([s * (r + 0.02) - 0.07, 0.3, -0.07], [s * (r + 0.02) + 0.07, 1.75, 0.07], WOOD_DARK);
  g.tube([-(r + 0.12), 1.35, 0], [r + 0.12, 1.35, 0], 0.07, 6, WOOD, WOOD_PALE);
  g.beam([r + 0.12, 1.35, 0], [r + 0.3, 1.15, 0], 0.035, IRON); // crank
  g.beam([0, 1.3, 0.02], [0, 0.78, 0.02], 0.02, [0.5, 0.42, 0.3]); // rope
  // pent roof: two boarded slopes
  const ry = 1.95;
  const e = 0.6;
  const L = r + 0.3;
  g.poly2([[-L, ry, 0], [L, ry, 0], [L, ry - 0.3, e], [-L, ry - 0.3, e]], [0, 1, 0.8], [0.4, 0.31, 0.22]);
  g.poly2([[-L, ry, 0], [-L, ry - 0.3, -e], [L, ry - 0.3, -e], [L, ry, 0]], [0, 1, -0.8], [0.4, 0.31, 0.22]);
  return g.geo();
}

/** A market cross: three square steps, a shaft, and the cross. */
export function marketCrossGeo(): Geo {
  const g = new Shaper();
  const st = STONE;
  g.box([-1.1, -0.1, -1.1], [1.1, 0.24, 1.1], mul(st, 0.92));
  g.box([-0.78, 0.24, -0.78], [0.78, 0.5, 0.78], mul(st, 0.97));
  g.box([-0.48, 0.5, -0.48], [0.48, 0.76, 0.48], st);
  g.box([-0.2, 0.76, -0.2], [0.2, 1.0, 0.2], mul(st, 1.03));
  g.beam([0, 1.0, 0], [0, 3.7, 0], 0.22, st, 0.16);
  g.beam([0, 3.66, 0], [0, 4.15, 0], 0.13, st);
  g.beam([-0.3, 3.9, 0], [0.3, 3.9, 0], 0.12, st);
  return g.geo();
}

/** A ladder leaning on a wall: rails along local +y, rungs across x. */
export function ladderGeo(len: number): Geo {
  const g = new Shaper();
  for (const x of [-0.22, 0.22]) g.beam([x, 0, 0], [x, len, 0], 0.06, WOOD);
  for (let y = 0.3; y < len - 0.1; y += 0.32) g.beam([-0.22, y, 0], [0.22, y, 0], 0.035, WOOD_DARK);
  return g.geo();
}

/** A tied sack of grain, meal or wool. */
export function sackGeo(seed: number, c: RGB = HESSIAN): Geo {
  const g = new Shaper();
  g.ell([0, 0.3, 0], [0.24, 0.3, 0.2], (d) => mul(c, 0.8 + 0.2 * (d[1] * 0.5 + 0.5)), 1, 0.12, seed);
  g.ell([0, 0.62, 0], [0.07, 0.06, 0.07], mul(c, 0.85), 0);
  return g.geo();
}

/** A round wicker basket heaped with `ware`. */
export function basketGeo(ware: RGB): Geo {
  const g = new Shaper();
  const wicker: RGB = [0.56, 0.44, 0.28];
  g.lathe([[0.2, 0, mul(wicker, 0.8)], [0.27, 0.22, wicker], [0.29, 0.3, mul(wicker, 1.05)]], 9);
  g.ell([0, 0.3, 0], [0.26, 0.11, 0.26], (d) => mul(ware, 0.8 + 0.25 * d[1]), 0);
  return g.geo();
}

/** A slatted crate. */
export function crateGeo(): Geo {
  const g = new Shaper();
  g.box([-0.3, 0, -0.25], [0.3, 0.45, 0.25], WOOD_PALE);
  for (const y of [0.1, 0.3]) g.box([-0.31, y, -0.26], [0.31, y + 0.05, 0.26], mul(WOOD_PALE, 0.8));
  return g.geo();
}

/** A dressed block of stone. */
export function stoneBlockGeo(w: number, h: number, d: number, c: RGB = STONE): Geo {
  const g = new Shaper();
  g.box([-w / 2, 0, -d / 2], [w / 2, h, d / 2], c);
  return g.geo();
}

/** A charcoal burner's clamp: a squat turfed mound, sooty at its vents. */
export function clampGeo(seed: number): Geo {
  const g = new Shaper();
  // a turfed and earthed dome over the stacked cordwood, charred at its
  // vents and round its foot where the burner has banked it
  const turf: RGB = [0.48, 0.42, 0.32];
  const char: RGB = [0.16, 0.14, 0.12];
  g.lathe([
    [1.75, -0.1, mul(char, 1.3)],
    [1.7, 0.25, mul(turf, 0.8)],
    [1.45, 0.7, turf],
    [1.0, 1.08, mul(turf, 1.05)],
    [0.45, 1.3, mul(turf, 0.9)],
    [0.18, 1.36, char],
  ], 14, 0, 0, false, h01(seed, 1));
  // the vents: charred patches pushed in round its shoulder
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 + h01(seed, i) * 0.8;
    g.ell([Math.cos(a) * 1.3, 0.72, Math.sin(a) * 1.3], [0.22, 0.14, 0.22], char, 0);
  }
  return g.geo();
}

/** A penfold of wattle hurdles (w x l), a gap for the gate on its -z side. */
export function foldGeo(w: number, l: number): Geo {
  const g = new Shaper();
  const withy: RGB = [0.5, 0.39, 0.26];
  const stake: RGB = [0.36, 0.27, 0.19];
  const run = (ax: number, az: number, bx: number, bz: number, gap: boolean) => {
    const len = Math.hypot(bx - ax, bz - az);
    const n = Math.max(1, Math.round(len / 1.8));
    for (let i = 0; i < n; i++) {
      if (gap && i === Math.floor(n / 2)) continue;
      const t0 = i / n;
      const t1 = (i + 1) / n;
      const x0 = ax + (bx - ax) * t0;
      const z0 = az + (bz - az) * t0;
      const x1 = ax + (bx - ax) * t1;
      const z1 = az + (bz - az) * t1;
      const nx = -(z1 - z0) / len;
      const nz = (x1 - x0) / len;
      g.box([x0 - 0.03, 0, z0 - 0.03], [x0 + 0.03, 1.02, z0 + 0.03], stake);
      for (let c = 0; c < 4; c++) {
        const y0 = 0.1 + c * 0.22;
        const col = mul(withy, 0.9 + h01(i, c) * 0.2);
        g.poly2([[x0, y0, z0], [x1, y0, z1], [x1, y0 + 0.2, z1], [x0, y0 + 0.2, z0]], [nx, 0, nz], col, 0.85);
      }
    }
  };
  run(-w / 2, -l / 2, w / 2, -l / 2, true);
  run(w / 2, -l / 2, w / 2, l / 2, false);
  run(w / 2, l / 2, -w / 2, l / 2, false);
  run(-w / 2, l / 2, -w / 2, -l / 2, false);
  return g.geo();
}

// ---------------------------------------------------------------------------
// Public justice props (local frame: subject at origin facing +z, ground y = 0)
// ---------------------------------------------------------------------------

/** The stocks' plank seat top above ground (prisoner seated at origin). */
export const STOCKS_SEAT_Y = 0.42;
/** The gallows' scaffold deck top above ground (condemned standing at origin). */
export const GALLOWS_DECK_Y = 1.15;

const JUSTICE_OAK: RGB = [0.34, 0.25, 0.17];
const JUSTICE_DARK: RGB = [0.23, 0.17, 0.12];
const JUSTICE_ROPE: RGB = [0.62, 0.52, 0.34];

/** Public stocks: seated oak bench at origin + notched two-board ankle frame at +z = 0.62. */
export function stocksGeo(): Geo {
  const g = new Shaper();
  g.box([-0.58, STOCKS_SEAT_Y - 0.06, -0.22], [0.58, STOCKS_SEAT_Y, 0.12], JUSTICE_OAK);
  for (const sx of [-0.46, 0.46]) g.box([sx - 0.05, -0.15, -0.18], [sx + 0.05, STOCKS_SEAT_Y - 0.06, 0.08], JUSTICE_DARK);
  g.box([-0.46, 0.12, -0.09], [0.46, 0.18, -0.01], JUSTICE_DARK);
  for (const sx of [-0.68, 0.68]) {
    g.box([sx - 0.065, -0.15, 0.555], [sx + 0.065, 0.78, 0.685], JUSTICE_DARK);
    g.box([sx - 0.075, -0.12, 0.36], [sx + 0.075, 0.06, 0.88], JUSTICE_DARK);
    g.box([sx - 0.08, 0.78, 0.54], [sx + 0.08, 0.83, 0.7], JUSTICE_OAK);
  }
  // Lower and upper stock boards leaving two open ankle holes centred at x = +/-0.22.
  g.box([-0.64, 0.1, 0.575], [0.64, 0.22, 0.665], JUSTICE_OAK);
  g.box([-0.64, 0.4, 0.575], [0.64, 0.52, 0.665], JUSTICE_OAK);
  for (const [x0, x1] of [[-0.64, -0.32], [-0.12, 0.12], [0.32, 0.64]] as const) {
    g.box([x0, 0.22, 0.575], [x1, 0.3, 0.665], JUSTICE_OAK);
    g.box([x0, 0.32, 0.575], [x1, 0.4, 0.665], JUSTICE_OAK);
  }
  g.box([-0.63, 0.27, 0.665], [-0.51, 0.35, 0.69], IRON); // iron hinge
  g.box([0.5, 0.24, 0.665], [0.6, 0.38, 0.695], IRON);   // iron hasp
  return g.geo();
}

/** Pillory: standing timber post at +z = 0.36 with hinged neck/wrist yoke at y ~ 1.32m. */
export function pilloryGeo(): Geo {
  const g = new Shaper();
  g.box([-0.34, -0.15, 0.08], [0.34, 0.08, 0.64], JUSTICE_DARK); // plinth (clear of standing feet at origin)
  g.box([-0.1, -0.15, 0.26], [0.1, 1.18, 0.46], JUSTICE_DARK);   // main upright post
  for (const s of [-1, 1]) {
    g.beam([s * 0.28, 0.06, 0.36], [s * 0.08, 0.52, 0.36], 0.065, JUSTICE_DARK); // base struts
    g.beam([s * 0.08, 0.94, 0.36], [s * 0.46, 1.18, 0.36], 0.07, JUSTICE_DARK);  // yoke brackets
  }
  g.beam([0, 0.06, 0.58], [0, 0.52, 0.44], 0.065, JUSTICE_DARK);
  // Two-board hinged yoke at y ~ 1.32m with central neck hole and flanking wrist holes.
  g.box([-0.58, 1.18, 0.31], [0.58, 1.25, 0.41], JUSTICE_OAK);
  g.box([-0.58, 1.4, 0.31], [0.58, 1.47, 0.41], JUSTICE_OAK);
  for (const [x0, x1] of [[-0.58, -0.42], [-0.3, -0.09], [0.09, 0.3], [0.42, 0.58]] as const) {
    g.box([x0, 1.25, 0.31], [x1, 1.32, 0.41], JUSTICE_OAK);
    g.box([x0, 1.33, 0.31], [x1, 1.4, 0.41], JUSTICE_OAK);
  }
  g.box([-0.57, 1.28, 0.41], [-0.47, 1.37, 0.435], IRON); // hinge
  g.box([0.47, 1.26, 0.41], [0.57, 1.39, 0.44], IRON);    // hasp
  for (const y of [0.68, 1.06]) g.box([-0.11, y, 0.25], [0.11, y + 0.05, 0.47], IRON);
  return g.geo();
}

/** Whipping post: stout oak post on crossed timber base with iron manacle ring at +z = 0.60. */
export function whippingPostGeo(): Geo {
  const g = new Shaper();
  g.box([-0.42, -0.14, 0.48], [0.42, 0.08, 0.72], JUSTICE_DARK); // cross sill X
  g.box([-0.14, -0.14, 0.24], [0.14, 0.08, 0.48], JUSTICE_DARK); // front cross sill Z (clear of kneeling subject)
  g.box([-0.14, -0.14, 0.72], [0.14, 0.08, 0.96], JUSTICE_DARK); // rear cross sill Z
  for (const [bx, bz] of [[-0.36, 0.6], [0.36, 0.6], [0, 0.3], [0, 0.9]] as const) {
    g.beam([bx, 0.06, bz], [bx * 0.25, 0.56, 0.6 + (bz - 0.6) * 0.25], 0.065, JUSTICE_DARK);
  }
  g.box([-0.11, -0.2, 0.49], [0.11, 2.28, 0.71], JUSTICE_OAK);
  g.box([-0.15, 2.28, 0.45], [0.15, 2.35, 0.75], JUSTICE_DARK);
  g.box([-0.12, 1.24, 0.48], [0.12, 1.34, 0.72], IRON);
  g.box([-0.12, 2.02, 0.48], [0.12, 2.08, 0.72], IRON);
  // Forged iron staple + octagonal manacle ring on the prisoner-facing (-z) face.
  g.box([-0.03, 1.26, 0.42], [0.03, 1.32, 0.48], IRON);
  const ringPts: V3[] = [
    [0, 1.28, 0.43], [0.065, 1.23, 0.43], [0.065, 1.14, 0.43],
    [0, 1.09, 0.43], [-0.065, 1.14, 0.43], [-0.065, 1.23, 0.43],
  ];
  for (let i = 0; i < ringPts.length; i++) g.beam(ringPts[i], ringPts[(i + 1) % ringPts.length], 0.024, IRON);
  g.box([-0.04, 0.44, 0.43], [0.04, 0.52, 0.49], IRON); // lower iron shackle staple
  return g.geo();
}

/** Gallows: timber scaffold deck at GALLOWS_DECK_Y, 3-step rear stair, uprights, crossbeam, braces & rope. */
export function gallowsGeo(): Geo {
  const g = new Shaper();
  const D = GALLOWS_DECK_Y;
  // Deck planks around a distinct central trapdoor beneath the noose (zero coplanar overlap).
  g.box([-1.55, D - 0.1, -1.25], [-0.44, D, 1.25], JUSTICE_OAK);
  g.box([0.44, D - 0.1, -1.25], [1.55, D, 1.25], JUSTICE_OAK);
  g.box([-0.44, D - 0.1, -1.25], [0.44, D, -0.44], JUSTICE_OAK);
  g.box([-0.44, D - 0.1, 0.44], [0.44, D, 1.25], JUSTICE_OAK);
  g.box([-0.42, D - 0.1, -0.42], [0.42, D, 0.42], JUSTICE_DARK); // trapdoor leaf
  for (const hx of [-0.26, 0.26]) g.box([hx - 0.03, D, -0.46], [hx + 0.03, D + 0.018, -0.36], IRON);
  // Rim joists, corner posts & under-deck diagonal bracing.
  for (const sz of [-1.18, 1.18]) g.box([-1.52, D - 0.24, sz - 0.06], [1.52, D - 0.1, sz + 0.06], JUSTICE_DARK);
  for (const sx of [-1.46, 1.46]) g.box([sx - 0.06, D - 0.24, -1.12], [sx + 0.06, D - 0.1, 1.12], JUSTICE_DARK);
  for (const sx of [-1.4, 1.4]) {
    for (const sz of [-1.1, 1.1]) g.box([sx - 0.08, -0.2, sz - 0.08], [sx + 0.08, D - 0.1, sz + 0.08], JUSTICE_DARK);
    g.beam([sx, 0.05, -1.08], [sx, D - 0.2, 1.08], 0.08, JUSTICE_DARK);
    g.beam([sx, 0.05, 1.08], [sx, D - 0.2, -1.08], 0.08, JUSTICE_DARK);
  }
  g.beam([-1.38, 0.05, 1.1], [1.38, D - 0.2, 1.1], 0.08, JUSTICE_DARK);
  g.beam([1.38, 0.05, 1.1], [-1.38, D - 0.2, 1.1], 0.08, JUSTICE_DARK);
  // 3-step timber stair rising at the rear (-z) onto the deck.
  for (const sx of [-0.52, 0.52]) g.beam([sx, -0.1, -2.28], [sx, D - 0.08, -1.18], 0.1, JUSTICE_DARK);
  for (let i = 0; i < 3; i++) {
    const sy = (i + 1) * (D / 4);
    const sz = -2.18 + i * 0.31;
    g.box([-0.55, sy - 0.06, sz], [0.55, sy, sz + 0.3], JUSTICE_OAK);
  }
  // Heavy gallows uprights, overhanging crossbeam, knee braces & iron straps.
  for (const sx of [-1.35, 1.35]) {
    g.box([sx - 0.11, -0.2, -0.11], [sx + 0.11, 3.85, 0.11], JUSTICE_DARK);
    g.beam([sx * 0.94, 2.92, 0], [sx * 0.42, 3.68, 0], 0.11, JUSTICE_DARK);
    g.box([sx - 0.125, 3.62, -0.13], [sx + 0.125, 3.91, 0.13], IRON);
  }
  g.box([-1.65, 3.65, -0.12], [1.65, 3.89, 0.12], JUSTICE_OAK);
  // Hanging rope: crossbeam coil, vertical drop, hangman's knot & noose loop.
  g.box([-0.065, 3.63, -0.135], [0.065, 3.91, 0.135], JUSTICE_ROPE);
  g.tube([0, 3.65, 0.02], [0, 2.82, 0.02], 0.022, 6, JUSTICE_ROPE);
  g.tube([0, 2.82, 0.02], [0, 2.66, 0.02], 0.036, 6, mul(JUSTICE_ROPE, 0.88));
  const noose: V3[] = [
    [0, 2.66, 0.02], [0.08, 2.58, 0.02], [0.07, 2.44, 0.02],
    [0, 2.38, 0.02], [-0.07, 2.44, 0.02], [-0.08, 2.58, 0.02],
  ];
  for (let i = 0; i < noose.length; i++) g.beam(noose[i], noose[(i + 1) % noose.length], 0.02, JUSTICE_ROPE);
  return g.geo();
}

// ---------------------------------------------------------------------------
// The animals (forward +x; part 0 body, 1 head, 2 tail)
// ---------------------------------------------------------------------------

const legs = (g: Shaper, xs: number[], zs: number[], top: number, t: number, c: RGB, hoof?: RGB) => {
  for (const x of xs) {
    for (const z of zs) {
      g.beam([x, top, z], [x, hoof ? 0.08 : 0, z], t, c, t * 0.85);
      if (hoof) g.beam([x, 0.08, z], [x, 0, z], t * 0.9, hoof);
    }
  }
};

export function henGeo(body: RGB): AnimalGeo {
  const g = new Shaper();
  const leg: RGB = [0.72, 0.58, 0.24];
  g.ell([0, 0.21, 0], [0.16, 0.12, 0.105], (d) => mul(body, 0.78 + 0.22 * (d[1] * 0.5 + 0.5)));
  g.poly2([[-0.12, 0.22, 0], [-0.22, 0.36, 0], [-0.1, 0.32, 0]], [0, 0, 1], mul(body, 0.8));
  legs(g, [0.01], [-0.04, 0.04], 0.13, 0.02, leg);
  g.p = 1;
  g.ell([0.13, 0.32, 0], [0.055, 0.06, 0.045], body);
  g.box([0.1, 0.36, -0.01], [0.16, 0.4, 0.01], [0.62, 0.12, 0.1]); // comb
  g.beam([0.17, 0.32, 0], [0.22, 0.31, 0], 0.025, leg, 0.004); // beak
  return { ...g.geo(), pivotHead: [0.1, 0.26, 0], pivotTail: [-0.12, 0.24, 0] };
}

export function gooseGeo(body: RGB): AnimalGeo {
  const g = new Shaper();
  const bill: RGB = [0.82, 0.48, 0.16];
  g.ell([0, 0.3, 0], [0.26, 0.14, 0.14], (d) => mul(body, 0.8 + 0.2 * (d[1] * 0.5 + 0.5)));
  g.poly2([[-0.2, 0.3, 0], [-0.32, 0.38, 0], [-0.2, 0.37, 0]], [0, 0, 1], mul(body, 0.85));
  legs(g, [0.02], [-0.05, 0.05], 0.2, 0.025, bill);
  g.p = 1;
  g.beam([0.16, 0.32, 0], [0.27, 0.58, 0], 0.07, body, 0.055);
  g.ell([0.3, 0.6, 0], [0.07, 0.05, 0.045], body);
  g.beam([0.35, 0.6, 0], [0.43, 0.58, 0], 0.035, bill, 0.012);
  return { ...g.geo(), pivotHead: [0.16, 0.33, 0], pivotTail: [-0.2, 0.33, 0] };
}

export function pigGeo(hide: RGB): AnimalGeo {
  const g = new Shaper();
  const dk = mul(hide, 0.7);
  g.ell([0, 0.4, 0], [0.46, 0.24, 0.22], (d) => mul(hide, 0.8 + 0.2 * (d[1] * 0.5 + 0.5)), 1, 0.04, 2.2);
  legs(g, [-0.28, 0.28], [-0.12, 0.12], 0.3, 0.08, dk);
  g.p = 2;
  g.beam([-0.45, 0.46, 0], [-0.52, 0.4, 0.03], 0.03, dk);
  g.p = 1;
  g.ell([0.48, 0.38, 0], [0.17, 0.14, 0.13], hide);
  g.beam([0.6, 0.34, 0], [0.7, 0.32, 0], 0.1, mul(hide, 1.1));
  g.poly2([[0.46, 0.48, 0.07], [0.52, 0.58, 0.12], [0.56, 0.47, 0.1]], [0.3, 0.2, 1], dk);
  g.poly2([[0.46, 0.48, -0.07], [0.52, 0.58, -0.12], [0.56, 0.47, -0.1]], [0.3, 0.2, -1], dk);
  return { ...g.geo(), pivotHead: [0.36, 0.4, 0], pivotTail: [-0.45, 0.46, 0] };
}

/** A dog lying down, head up, forepaws out. */
export function dogLyingGeo(coat: RGB, patch: RGB): AnimalGeo {
  const g = new Shaper();
  g.ell([0, 0.15, 0], [0.34, 0.14, 0.15], (d) => (d[2] > 0.35 && d[1] > 0 ? patch : mul(coat, 0.8 + 0.2 * (d[1] * 0.5 + 0.5))));
  g.ell([-0.14, 0.12, 0.1], [0.16, 0.1, 0.1], mul(coat, 0.85)); // haunch
  for (const z of [-0.07, 0.07]) g.beam([0.2, 0.05, z], [0.46, 0.04, z], 0.06, mul(coat, 0.9));
  g.p = 2;
  g.beam([-0.32, 0.14, 0], [-0.46, 0.06, 0.2], 0.05, coat, 0.02);
  g.p = 1;
  g.ell([0.36, 0.26, 0], [0.12, 0.1, 0.09], coat);
  g.beam([0.44, 0.24, 0], [0.54, 0.22, 0], 0.07, mul(patch, 0.9));
  g.poly2([[0.32, 0.33, 0.05], [0.3, 0.4, 0.09], [0.37, 0.34, 0.08]], [0, 0.3, 1], mul(coat, 0.7));
  g.poly2([[0.32, 0.33, -0.05], [0.3, 0.4, -0.09], [0.37, 0.34, -0.08]], [0, 0.3, -1], mul(coat, 0.7));
  return { ...g.geo(), pivotHead: [0.26, 0.2, 0], pivotTail: [-0.32, 0.14, 0] };
}

/** A dog on its feet, nosing about. */
export function dogStandGeo(coat: RGB, patch: RGB): AnimalGeo {
  const g = new Shaper();
  g.ell([0, 0.42, 0], [0.3, 0.13, 0.11], (d) => (d[2] > 0.3 && d[1] < 0 ? patch : mul(coat, 0.8 + 0.2 * (d[1] * 0.5 + 0.5))));
  legs(g, [-0.2, 0.2], [-0.07, 0.07], 0.36, 0.05, mul(coat, 0.85));
  g.p = 2;
  g.beam([-0.28, 0.46, 0], [-0.42, 0.6, 0], 0.045, coat, 0.02);
  g.p = 1;
  g.beam([0.22, 0.46, 0], [0.32, 0.55, 0], 0.1, coat);
  g.ell([0.36, 0.56, 0], [0.11, 0.09, 0.08], coat);
  g.beam([0.44, 0.54, 0], [0.54, 0.52, 0], 0.065, mul(patch, 0.9));
  g.poly2([[0.33, 0.62, 0.04], [0.31, 0.7, 0.07], [0.38, 0.63, 0.07]], [0, 0.3, 1], mul(coat, 0.7));
  g.poly2([[0.33, 0.62, -0.04], [0.31, 0.7, -0.07], [0.38, 0.63, -0.07]], [0, 0.3, -1], mul(coat, 0.7));
  return { ...g.geo(), pivotHead: [0.22, 0.46, 0], pivotTail: [-0.28, 0.46, 0] };
}

/**
 * THE HORSE's frame — for whatever tacks it and walks its legs
 * (world/road/roadHorse.ts reads every number here rather than keeping its
 * own copy). A riding horse of the period, a palfrey or a rouncey: withers
 * about 1.5 over the soles, a deep round barrel whose belly is at about
 * half that, legs that are half the height, a crested neck rising out of the
 * chest. Forward +x, up +y, soles at y 0.
 *
 * Vertex layout (the walking gait finds the legs by index, and checks them
 * by position): the barrel first, an ell(subdiv 1) of `bodyVerts` vertices;
 * then the four legs, `legVerts` each, hind before fore and near (-z) before
 * far — each leg is three beams (forearm or gaskin, cannon, hoof) of twenty
 * vertices, its top at `hipY` and every vertex within `legReach` of its hip
 * in x (the hind leg's hock sits behind it); then everything else.
 */
export const HORSE = {
  bodyVerts: 42,
  legVerts: 60,
  /** The leg tops: the hip and shoulder pivots, inside the body. */
  hipY: 1.0,
  /** Hips along the body: hind, fore. */
  legX: [-0.44, 0.42] as const,
  /** Hips across the body: near, far. */
  legZ: [-0.15, 0.15] as const,
  /** How far in x a leg's vertices stray from its hip (the hock). */
  legReach: 0.16,
  /** The middle of the saddle along the back: where a rider sits. */
  saddleX: -0.05,
  /** The saddle-cloth's fore and aft edges. */
  clothX: [-0.32, 0.16] as const,
  /** The head's axis, poll to muzzle, and the head's thickness at each end. */
  headA: [0.84, 1.92] as const,
  headB: [1.16, 1.5] as const,
  headT: [0.21, 0.13] as const,
};

/** The body's rounds: barrel (built first), chest, quarters, withers. Centred on z 0. */
const HORSE_BODY: readonly { c: V3; r: V3 }[] = [
  { c: [0, 1.07, 0], r: [0.62, 0.35, 0.29] },
  { c: [0.4, 1.1, 0], r: [0.34, 0.36, 0.27] },
  { c: [-0.4, 1.13, 0], r: [0.36, 0.35, 0.28] },
  { c: [0.3, 1.37, 0], r: [0.26, 0.13, 0.14] },
];
/** The height the cross-section rays start from (the barrel's axis). */
const HORSE_AXIS_Y = 1.07;

const insideHorse = (x: number, y: number, z: number): boolean => {
  for (const e of HORSE_BODY) {
    const a = (x - e.c[0]) / e.r[0];
    const b = (y - e.c[1]) / e.r[1];
    const d = z / e.r[2];
    if (a * a + b * b + d * d < 1) return true;
  }
  return false;
};

/**
 * Where the body's surface is, across it at `x`: a ray from the barrel's
 * axis at `phi` from straight up toward +z (pi is straight down), `pad`
 * beyond the surface. Returns [y, z]. Lays the saddle-cloth and the girth
 * on the body rather than floating them at guessed heights.
 */
export function horseSurface(x: number, phi: number, pad = 0): [number, number] {
  const sy = Math.cos(phi);
  const sz = Math.sin(phi);
  let t = 0;
  while (t < 1 && insideHorse(x, HORSE_AXIS_Y + sy * t, sz * t)) t += 0.0025;
  return [HORSE_AXIS_Y + sy * (t + pad), sz * (t + pad)];
}

/** How far the saddle-cloth stands off the coat. */
const CLOTH_PAD = 0.025;
/** The saddle-cloth's top at the saddle's middle: what a saddle sits on. */
export const HORSE_CLOTH_TOP = horseSurface(HORSE.saddleX, 0, CLOTH_PAD)[0];

/** A horse, tacked or not: `cloth` lays a saddle-cloth over its back. */
export function horseGeo(coat: RGB, mane: RGB, cloth: RGB | null): AnimalGeo {
  const g = new Shaper();
  const hoof: RGB = [0.14, 0.12, 0.11];
  // Shaded by height over the whole body (so the rounds agree where they meet):
  // the belly a shade darker than the back.
  const shadeAt = (cy: number, ry: number) => (d: V3): RGB =>
    mul(coat, 0.74 + 0.26 * Math.min(1, Math.max(0, (cy + d[1] * ry - 0.72) / 0.78)));
  const [barrel, chest, quarters, withers] = HORSE_BODY;
  g.ell(barrel.c, barrel.r, shadeAt(barrel.c[1], barrel.r[1]), 1, 0.015, 3.1);

  // The legs (see HORSE): forearm to the knee and gaskin to the hock, tapering;
  // the cannon in the darker "points"; the hoof flared a little at the sole.
  const upper = mul(coat, 0.9);
  const points: RGB = [(coat[0] + mane[0]) * 0.42, (coat[1] + mane[1]) * 0.42, (coat[2] + mane[2]) * 0.42];
  for (let li = 0; li < 2; li++) {
    const x = HORSE.legX[li];
    const fore = li === 1;
    for (const z of HORSE.legZ) {
      const joint: V3 = fore ? [x + 0.01, 0.46, z] : [x - 0.08, 0.52, z];
      const fet: V3 = fore ? [x + 0.025, 0.08, z] : [x - 0.05, 0.08, z];
      g.beam([x, HORSE.hipY, z], joint, fore ? 0.16 : 0.18, upper, 0.1);
      g.beam(joint, fet, 0.088, points, 0.078);
      g.beam(fet, [fet[0], 0, z], 0.1, hoof, 0.118);
    }
  }

  g.ell(chest.c, chest.r, shadeAt(chest.c[1], chest.r[1]), 1);
  g.ell(quarters.c, quarters.r, shadeAt(quarters.c[1], quarters.r[1]), 1);
  g.ell(withers.c, withers.r, shadeAt(withers.c[1], withers.r[1]), 1);

  if (cloth) {
    // A saddle-cloth laid over the back and hanging down the sides: rows of
    // the body's own cross-section a little off the coat, then a flap.
    const xs = [HORSE.clothX[0], -0.14, 0.02, HORSE.clothX[1]];
    const phis = [0, 0.42, 0.84, 1.22, Math.PI / 2];
    const FLAP_Y = 0.97;
    const row = (x: number): V3[] => {
      const half = phis.map((p) => horseSurface(x, p, CLOTH_PAD));
      const out: V3[] = [];
      const last = half[half.length - 1];
      out.push([x, FLAP_Y, -(last[1] + 0.012)]);
      for (let i = half.length - 1; i >= 0; i--) out.push([x, half[i][0], -half[i][1]]);
      for (let i = 1; i < half.length; i++) out.push([x, half[i][0], half[i][1]]);
      out.push([x, FLAP_Y, last[1] + 0.012]);
      return out;
    };
    const rows = xs.map(row);
    for (let k = 0; k + 1 < rows.length; k++) {
      const a = rows[k];
      const b = rows[k + 1];
      for (let i = 0; i + 1 < a.length; i++) {
        const my = (a[i][1] + a[i + 1][1]) / 2 - HORSE_AXIS_Y;
        const mz = (a[i][2] + a[i + 1][2]) / 2;
        g.poly2([a[i], a[i + 1], b[i + 1], b[i]], norm([0, my, mz]), cloth, 0.6);
      }
    }
  }

  g.p = 2;
  // The tail: the dock off the top of the quarters, the hair falling from it.
  g.beam([-0.7, 1.36, 0], [-0.82, 1.18, 0], 0.07, mane, 0.085);
  g.beam([-0.81, 1.21, 0], [-0.86, 0.58, 0], 0.08, mane, 0.13);

  g.p = 1;
  // The neck: a deep crested round tilted up out of the chest (its throat meets
  // the breast's front); the head on it, its jowl, muzzle, eyes and ears.
  const tilted = (c: V3, r: V3, ang: number, shade: (d: V3) => RGB, subdiv: number) => {
    const n0 = g.pos.length / 3;
    g.ell([0, 0, 0], r, shade, subdiv);
    const cs = Math.cos(ang);
    const sn = Math.sin(ang);
    for (let i = n0; i < g.pos.length / 3; i++) {
      const x = g.pos[i * 3];
      const y = g.pos[i * 3 + 1];
      g.pos[i * 3] = c[0] + x * cs - y * sn;
      g.pos[i * 3 + 1] = c[1] + x * sn + y * cs;
      g.pos[i * 3 + 2] += c[2];
    }
  };
  const NECK_C: V3 = [0.62, 1.55, 0];
  const NECK_R: V3 = [0.48, 0.21, 0.14];
  const NECK_ANG = Math.atan2(0.62, 0.38);
  tilted(NECK_C, NECK_R, NECK_ANG, (d) => mul(coat, 0.9 + 0.1 * d[1]), 1);
  // The mane along the crest.
  const ax = Math.cos(NECK_ANG);
  const ay = Math.sin(NECK_ANG);
  const crest = (u: number): V3 => {
    const off = NECK_R[1] * Math.sqrt(Math.max(0, 1 - (u / NECK_R[0]) ** 2)) + 0.012;
    return [NECK_C[0] + ax * u - ay * off, NECK_C[1] + ay * u + ax * off, 0];
  };
  const us = [-0.26, -0.06, 0.14, 0.33, 0.43];
  for (let i = 0; i + 1 < us.length; i++) g.beam(crest(us[i]), crest(us[i + 1]), 0.075, mane, 0.07);

  const [hax, hay] = HORSE.headA;
  const [hbx, hby] = HORSE.headB;
  const hl = Math.hypot(hbx - hax, hby - hay);
  const dx = (hbx - hax) / hl;
  const dy = (hby - hay) / hl;
  // the face side of the head (forward and up of its axis)
  const fx = -dy;
  const fy = dx;
  const at = (s: number, f: number, z = 0): V3 => [hax + dx * hl * s + fx * f, hay + dy * hl * s + fy * f, z];
  g.beam([hax, hay, 0], [hbx, hby, 0], HORSE.headT[0], coat, HORSE.headT[1]);
  g.ell(at(0.3, -0.05), [0.12, 0.11, 0.1], coat, 0); // the jowl
  g.beam(at(0.83, 0), at(1.01, 0), 0.15, mul(coat, 0.62), 0.142); // the muzzle
  g.beam(at(-0.02, 0.1), at(0.24, 0.115), 0.05, mane, 0.03); // the forelock
  const eye: RGB = [0.05, 0.04, 0.035];
  for (const s of [-1, 1]) {
    const [ex, ey] = at(0.3, 0.035);
    const ez = s * ((HORSE.headT[0] + (HORSE.headT[1] - HORSE.headT[0]) * 0.3) / 2 + 0.004);
    g.poly([[ex - 0.022, ey - 0.018, ez], [ex + 0.022, ey - 0.018, ez], [ex + 0.022, ey + 0.018, ez], [ex - 0.022, ey + 0.018, ez]], [0, 0, s], eye);
    g.poly2([[hax - 0.02, hay + 0.03, s * 0.055], [hax - 0.05, hay + 0.19, s * 0.075], [hax + 0.04, hay + 0.05, s * 0.065]], [0, 0.2, s], mul(coat, 0.8));
  }
  return { ...g.geo(), pivotHead: [0.46, 1.32, 0], pivotTail: [-0.7, 1.36, 0] };
}

/** A sheep: a woolly barrel on dark legs, a dark face (the old breeds). */
export function sheepGeo(wool: RGB, face: RGB): AnimalGeo {
  const g = new Shaper();
  g.ell([0, 0.52, 0], [0.4, 0.25, 0.24], (d) => mul(wool, 0.8 + 0.22 * (d[1] * 0.5 + 0.5)), 1, 0.16, 7.7);
  legs(g, [-0.24, 0.24], [-0.1, 0.1], 0.36, 0.045, face);
  g.p = 1;
  g.ell([0.42, 0.56, 0], [0.13, 0.1, 0.085], face);
  g.ell([0.34, 0.62, 0], [0.09, 0.08, 0.1], mul(wool, 0.95)); // poll
  g.poly2([[0.38, 0.6, 0.07], [0.36, 0.6, 0.16], [0.42, 0.58, 0.08]], [0, 1, 0], face);
  g.poly2([[0.38, 0.6, -0.07], [0.36, 0.6, -0.16], [0.42, 0.58, -0.08]], [0, 1, 0], face);
  return { ...g.geo(), pivotHead: [0.3, 0.56, 0], pivotTail: [-0.38, 0.55, 0] };
}

/** A cow: a deep body on straight legs, horns, a switch of a tail. */
export function cowGeo(hide: RGB): AnimalGeo {
  const g = new Shaper();
  const horn: RGB = [0.78, 0.74, 0.62];
  const hoof: RGB = [0.14, 0.12, 0.11];
  g.ell([0, 1.0, 0], [0.72, 0.34, 0.3], (d) => mul(hide, 0.8 + 0.2 * (d[1] * 0.5 + 0.5)), 1, 0.02, 5.3);
  legs(g, [-0.46, 0.44], [-0.16, 0.16], 0.82, 0.12, mul(hide, 0.85), hoof);
  g.p = 2;
  g.beam([-0.7, 1.18, 0], [-0.76, 0.5, 0], 0.05, mul(hide, 0.8), 0.07);
  g.p = 1;
  g.beam([0.6, 1.08, 0], [0.82, 1.1, 0], 0.3, hide, 0.26);
  g.ell([0.92, 1.02, 0], [0.2, 0.17, 0.14], hide);
  g.beam([1.06, 0.96, 0], [1.14, 0.92, 0], 0.16, mul(hide, 0.75));
  for (const s of [-1, 1]) {
    g.beam([0.84, 1.18, s * 0.08], [0.86, 1.3, s * 0.24], 0.045, horn, 0.012);
    g.poly2([[0.84, 1.1, s * 0.12], [0.8, 1.12, s * 0.25], [0.88, 1.08, s * 0.14]], [0, 1, 0], mul(hide, 0.8));
  }
  return { ...g.geo(), pivotHead: [0.56, 1.1, 0], pivotTail: [-0.7, 1.18, 0] };
}
