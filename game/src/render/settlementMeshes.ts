import { Mesh, MeshBuilder, Scene, VertexBuffer, VertexData } from '@babylonjs/core';
import { DOOR_POINTED_R, archCurve, archRiseFrac, curveYAt, doorArch, type ArchKind, type DoorStyle } from './castleDoors';

/**
 * Unit meshes for the settlement kit.
 *
 * Two families, and the difference is load-bearing:
 *
 * - SURFACE sources (roof pyramid, tympanum, batter prism, eaved cone, the
 *   drums) are drawn with the kit's arch materials, whose texture
 *   coordinates are derived in the shader from the instance's centre and
 *   scaled axes (archSurface.ts). That derivation assumes the mesh's local
 *   bounds are EXACTLY the unit cube centred on the origin, so every one of
 *   them is authored to it. Round ones carry `metadata.archCyl`.
 * - DETAIL sources (windows, doors, gate arches) are vertex-coloured and
 *   textureless, sized in their own frame: the wall face is z = 0 and the
 *   front is +Z, so an instance is placed at the face point and turned to
 *   the face's outward normal.
 *
 * Every triangle is wound for Babylon's front face, which is the opposite
 * of the right-hand rule on the outward normal (read off the stock box: its
 * +Z face's first triangle crosses to -Z). Winding is decided per triangle
 * against the outward normal the caller names, so nothing here depends on
 * getting an index order right by hand.
 */

type V3 = [number, number, number];
type RGB = [number, number, number];

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: V3, b: V3): V3 => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};

/** +1 when Babylon's front face follows the right-hand rule, -1 when it is
 *  the reverse — measured from the stock box once. (Exported for the
 *  interior's open roofs, render/openRoof.ts.) */
let windSign = 0;
export function frontWinding(): number {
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

class Geo {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly uv: number[] = [];
  readonly idx: number[] = [];
  constructor(private readonly colored = false) {}

  private vert(p: V3, n: V3, c?: RGB, uv?: [number, number]): number {
    const k = this.pos.length / 3;
    this.pos.push(p[0], p[1], p[2]);
    this.nrm.push(n[0], n[1], n[2]);
    if (this.colored) {
      const cc = c ?? [1, 1, 1];
      this.col.push(cc[0], cc[1], cc[2], 1);
    }
    this.uv.push(uv ? uv[0] : 0, uv ? uv[1] : 0);
    return k;
  }

  /** Emit indices for (a,b,c) wound front-facing toward `n`. */
  private wind(a: number, b: number, c: number, pa: V3, pb: V3, pc: V3, n: V3): void {
    const g = dot(cross(sub(pb, pa), sub(pc, pa)), n) * frontWinding();
    if (g >= 0) this.idx.push(a, b, c);
    else this.idx.push(a, c, b);
  }

  /** A flat polygon (convex, or fanned from its first vertex) facing `out`. */
  poly(pts: V3[], out: V3, c?: RGB, uvs?: [number, number][]): void {
    let n = norm(cross(sub(pts[1], pts[0]), sub(pts[2], pts[0])));
    if (dot(n, out) < 0) n = [-n[0], -n[1], -n[2]];
    const ids = pts.map((p, i) => this.vert(p, n, c, uvs?.[i]));
    for (let i = 1; i + 1 < pts.length; i++) {
      this.wind(ids[0], ids[i], ids[i + 1], pts[0], pts[i], pts[i + 1], n);
    }
  }

  /** A triangle with explicit per-vertex normals and uvs (lathes). */
  triN(p: [V3, V3, V3], n: [V3, V3, V3], uv: [[number, number], [number, number], [number, number]], out: V3): void {
    const a = this.vert(p[0], n[0], undefined, uv[0]);
    const b = this.vert(p[1], n[1], undefined, uv[1]);
    const c = this.vert(p[2], n[2], undefined, uv[2]);
    this.wind(a, b, c, p[0], p[1], p[2], out);
  }

  /** An axis-aligned box from its min/max corners. */
  box(min: V3, max: V3, c?: RGB, skipBack = false): void {
    const [x0, y0, z0] = min;
    const [x1, y1, z1] = max;
    this.poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], c);
    if (!skipBack) this.poly([[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]], [0, 0, -1], c);
    this.poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], [1, 0, 0], c);
    this.poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], c);
    this.poly([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], [0, 1, 0], c);
    this.poly([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], [0, -1, 0], c);
  }

  mesh(name: string, scene: Scene): Mesh {
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.indices = this.idx;
    vd.uvs = this.uv;
    if (this.colored) vd.colors = this.col;
    vd.applyToMesh(m);
    return m;
  }
}

// ---------------------------------------------------------------------------
// Surface sources (unit cube bounds)
// ---------------------------------------------------------------------------

/** A hipped pavilion roof on a square: a shallow vertical fascia at the
 *  eave, four flat-shaded slopes to an apex, a soffit underneath. */
export function createRoofPyramid(scene: Scene, name: string): Mesh {
  const g = new Geo();
  const b = -0.5;
  const f = -0.44; // top of the fascia
  const apex: V3 = [0, 0.5, 0];
  const c: V3[] = [[-0.5, 0, -0.5], [0.5, 0, -0.5], [0.5, 0, 0.5], [-0.5, 0, 0.5]];
  for (let i = 0; i < 4; i++) {
    const p = c[i];
    const q = c[(i + 1) % 4];
    const mid: V3 = [(p[0] + q[0]) / 2, 0, (p[2] + q[2]) / 2];
    const out = norm([mid[0], 0, mid[2]]);
    g.poly([[p[0], b, p[2]], [q[0], b, q[2]], [q[0], f, q[2]], [p[0], f, p[2]]], out);
    g.poly([[p[0], f, p[2]], [q[0], f, q[2]], apex], [out[0], 0.7, out[2]]);
  }
  g.poly(c.map((p) => [p[0], b, p[2]] as V3), [0, -1, 0]);
  return g.mesh(name, scene);
}

/** The two triangular gable ends of a pitched roof: eave line at y = -0.5
 *  across z, ridge at y = +0.5 along x. Only the triangles — the slopes are
 *  roof slabs, and a face under a slab would only z-fight it. */
export function createTympanum(scene: Scene, name: string): Mesh {
  const g = new Geo();
  for (const x of [-0.5, 0.5]) {
    g.poly([[x, -0.5, -0.5], [x, -0.5, 0.5], [x, 0.5, 0]], [Math.sign(x), 0, 0]);
  }
  return g.mesh(name, scene);
}

/** A wall's battered foot: full width at the bottom, the long sides raked
 *  in to 0.6 of it at the top; the ends stay square to butt into towers. */
export function createBatterPrism(scene: Scene, name: string): Mesh {
  const g = new Geo();
  const t = 0.3; // top half-depth
  const lo = -0.5;
  const hi = 0.5;
  for (const s of [-1, 1]) {
    g.poly([[lo, lo, 0.5 * s], [hi, lo, 0.5 * s], [hi, hi, t * s], [lo, hi, t * s]], [0, 0.4, s]);
  }
  for (const x of [lo, hi]) {
    g.poly([[x, lo, -0.5], [x, lo, 0.5], [x, hi, t], [x, hi, -t]], [Math.sign(x), 0, 0]);
  }
  g.poly([[lo, hi, -t], [lo, hi, t], [hi, hi, t], [hi, hi, -t]], [0, 1, 0]);
  return g.mesh(name, scene);
}

/**
 * A tower's conical roof with a BELLCAST eave: a short, shallow flare at the
 * foot, then the steep cone, then a thin fascia under the eave. Smooth round
 * the circumference, creased between the flare and the cone.
 */
export function createEavedCone(scene: Scene, name: string, seg = 24): Mesh {
  const g = new Geo();
  // profile (radius, y), bottom to top
  const prof: [number, number][] = [[0.5, -0.5], [0.5, -0.47], [0.4, -0.4], [0.0, 0.5]];
  for (let s = 0; s + 1 < prof.length; s++) {
    const [r0, y0] = prof[s];
    const [r1, y1] = prof[s + 1];
    // outward normal of this band in the (r, y) plane
    const nr = y1 - y0;
    const ny = r0 - r1;
    const nl = Math.hypot(nr, ny) || 1;
    for (let i = 0; i < seg; i++) {
      const a0 = (i / seg) * Math.PI * 2;
      const a1 = ((i + 1) / seg) * Math.PI * 2;
      const P = (r: number, y: number, a: number): V3 => [Math.cos(a) * r, y, Math.sin(a) * r];
      const N = (a: number): V3 => [(Math.cos(a) * nr) / nl, ny / nl, (Math.sin(a) * nr) / nl];
      const u0 = i / seg;
      const u1 = (i + 1) / seg;
      const v0 = y0 + 0.5;
      const v1 = y1 + 0.5;
      const am = (a0 + a1) / 2;
      const out = N(am);
      const p00 = P(r0, y0, a0);
      const p01 = P(r0, y0, a1);
      const p10 = P(r1, y1, a0);
      const p11 = P(r1, y1, a1);
      g.triN([p00, p01, p11], [N(a0), N(a1), N(a1)], [[u0, v0], [u1, v0], [u1, v1]], out);
      if (r1 > 1e-6) g.triN([p00, p11, p10], [N(a0), N(a1), N(a0)], [[u0, v0], [u1, v1], [u0, v1]], out);
    }
  }
  // soffit
  const ring: V3[] = [];
  for (let i = 0; i < seg; i++) {
    const a = (i / seg) * Math.PI * 2;
    ring.push([Math.cos(a) * 0.5, -0.5, Math.sin(a) * 0.5]);
  }
  g.poly(ring, [0, -1, 0]);
  const m = g.mesh(name, scene);
  m.metadata = { archCyl: true };
  return m;
}

/** A drum: a plain cylinder with enough sides to read round at 30 m. */
export function createDrum(scene: Scene, name: string, seg = 20, top = 1): Mesh {
  const m = MeshBuilder.CreateCylinder(
    name,
    { diameterTop: top, diameterBottom: 1, height: 1, tessellation: seg },
    scene,
  );
  m.metadata = { archCyl: true };
  return m;
}

// ---------------------------------------------------------------------------
// Detail sources (vertex-coloured; face at z = 0, front +Z)
// ---------------------------------------------------------------------------

const FRAME: RGB = [0.27, 0.2, 0.14];
const PANE: RGB = [0.055, 0.055, 0.065];
const SILL: RGB = [0.64, 0.61, 0.55];
const LEAF: RGB = [0.36, 0.25, 0.16];
const LEAF_DARK: RGB = [0.3, 0.2, 0.13];
const IRON: RGB = [0.16, 0.16, 0.17];
/** A door's boards, a shade apart, and the dark seam between two. */
const LEAF_SHADES: RGB[] = [LEAF, [0.33, 0.23, 0.15], [0.38, 0.265, 0.17], LEAF_DARK, [0.35, 0.245, 0.16]];
const SEAM: RGB = [0.15, 0.1, 0.07];
/** The dressed stone of an arch ring, where nothing else tints it: the ring
 *  source (createArchRing) takes it as an instance colour in a town, and a
 *  castle's own dressing stone in the grounds. */
export const STONE: RGB = [0.66, 0.63, 0.57];
const PASSAGE: RGB = [0.04, 0.035, 0.035];
const GRILLE: RGB = [0.24, 0.23, 0.24];

/**
 * A casement: frame, dark pane, mullion and transom, a stone sill. Unit
 * width and height centred on the origin; depth is in METRES (instances
 * scale z by 1). Scaled narrow and tall it is an arrow slit.
 */
export function createWindow(scene: Scene, name: string): Mesh {
  // ~34 triangles: there are a couple of thousand of these in a town, so the
  // frame is a front ring with an outer reveal (no inner faces, which no one
  // sees at this range) rather than four closed boxes.
  const g = new Geo(true);
  const f = 0.12;
  const o = 0.5 + f / 2; // outer edge of the frame
  const i = 0.5 - f / 2; // inner edge
  const z = 0.07;
  g.poly([[-0.5, -0.5, 0.02], [0.5, -0.5, 0.02], [0.5, 0.5, 0.02], [-0.5, 0.5, 0.02]], [0, 0, 1], PANE);
  // front ring
  g.poly([[-o, -o, z], [o, -o, z], [o, -i, z], [-o, -i, z]], [0, 0, 1], FRAME);
  g.poly([[-o, i, z], [o, i, z], [o, o, z], [-o, o, z]], [0, 0, 1], FRAME);
  g.poly([[-o, -i, z], [-i, -i, z], [-i, i, z], [-o, i, z]], [0, 0, 1], FRAME);
  g.poly([[i, -i, z], [o, -i, z], [o, i, z], [i, i, z]], [0, 0, 1], FRAME);
  // outer reveal
  g.poly([[-o, o, 0], [o, o, 0], [o, o, z], [-o, o, z]], [0, 1, 0], FRAME);
  g.poly([[-o, -o, 0], [-o, o, 0], [-o, o, z], [-o, -o, z]], [-1, 0, 0], FRAME);
  g.poly([[o, -o, 0], [o, -o, z], [o, o, z], [o, o, 0]], [1, 0, 0], FRAME);
  // mullion and transom, front faces only
  g.poly([[-0.035, -i, 0.05], [0.035, -i, 0.05], [0.035, i, 0.05], [-0.035, i, 0.05]], [0, 0, 1], FRAME);
  g.poly([[-i, 0.12, 0.05], [i, 0.12, 0.05], [i, 0.18, 0.05], [-i, 0.18, 0.05]], [0, 0, 1], FRAME);
  // sill
  g.box([-0.64, -o - 0.07, 0], [0.64, -o, 0.14], SILL, true);
  return g.mesh(name, scene);
}

/**
 * A plank door in a timber frame with a lintel, iron straps and a stone
 * step. Unit width, unit height from the threshold (y = 0) up; the leaf
 * stands 0.14 m proud of the face so it clears a plinth, and the frame is
 * deeper still so no gap shows at its edges. Five boards with dark seams
 * between them (tiled, never overlaid: no coplanar faces), two strap
 * hinges with broad tips, and a ring on its plate at the latch side.
 */
export function createDoor(scene: Scene, name: string): Mesh {
  const g = new Geo(true);
  const z = 0.14;
  const n = 5;
  const seam = 0.008;
  for (let i = 0; i < n; i++) {
    const x0 = -0.5 + i / n + (i > 0 ? seam : 0);
    const x1 = -0.5 + (i + 1) / n - (i < n - 1 ? seam : 0);
    g.poly([[x0, 0, z], [x1, 0, z], [x1, 1, z], [x0, 1, z]], [0, 0, 1], LEAF_SHADES[i % LEAF_SHADES.length]);
    if (i < n - 1) {
      const sx = -0.5 + (i + 1) / n;
      g.poly([[x1, 0, z], [sx + seam, 0, z], [sx + seam, 1, z], [x1, 1, z]], [0, 0, 1], SEAM);
    }
  }
  for (const y of [0.22, 0.74]) {
    g.box([-0.47, y, z], [0.3, y + 0.05, z + 0.02], IRON, true);
    g.box([0.3, y - 0.012, z], [0.38, y + 0.062, z + 0.02], IRON, true);
  }
  g.box([0.3, 0.47, z], [0.38, 0.53, z + 0.015], IRON, true);
  g.box([0.315, 0.4, z + 0.015], [0.365, 0.47, z + 0.025], IRON, true);
  g.box([-0.62, 0, 0], [-0.5, 1.08, 0.18], FRAME, true);
  g.box([0.5, 0, 0], [0.62, 1.08, 0.18], FRAME, true);
  g.box([-0.7, 1.0, 0], [0.7, 1.12, 0.2], FRAME, true);
  g.box([-0.78, -0.02, 0], [0.78, 0.05, 0.62], SILL, true);
  return g.mesh(name, scene);
}

/** The round-headed outline of an arch: jambs from y = 0 up to the
 *  springing, then a semicircle whose unit-space radius makes it circular
 *  at a 0.7 width:height instance. `grow` pads it outward. A POINTED head
 *  (castleDoors' archCurve, a door's DOOR_POINTED_R) keeps the crown at 1
 *  and springs lower; the same point count, so two outlines still pair. */
function archOutline(grow: number, seg = 10, arch: ArchKind = 'round'): [number, number][] {
  if (arch === 'pointed') {
    const rise = 0.7 * Math.sqrt(DOOR_POINTED_R - 0.25);
    const spring = 1 - rise;
    const head = archCurve('pointed', grow, Math.max(1, Math.round(seg / 2)), DOOR_POINTED_R)
      .map(([x, y]) => [x, spring + y * 0.7] as [number, number])
      .reverse();
    return [[-(0.5 + grow), 0], ...head, [0.5 + grow, 0]];
  }
  const spring = 0.65;
  const rx = 0.5 + grow;
  const ry = 0.35 + grow * 0.7;
  const pts: [number, number][] = [[-rx, 0]];
  for (let i = 0; i <= seg; i++) {
    const a = Math.PI - (i / seg) * Math.PI;
    pts.push([Math.cos(a) * rx, spring + Math.sin(a) * ry]);
  }
  pts.push([rx, 0]);
  return pts;
}

/** A band between two arch outlines, extruded from z0 to z1: its front
 *  face, and the outer skin so it reads as stone with depth. */
function archBand(g: Geo, inner: [number, number][], outer: [number, number][], z0: number, z1: number, c: RGB): void {
  for (let i = 0; i + 1 < inner.length; i++) {
    const a = inner[i];
    const b = inner[i + 1];
    const A = outer[i];
    const B = outer[i + 1];
    g.poly([[a[0], a[1], z1], [b[0], b[1], z1], [B[0], B[1], z1], [A[0], A[1], z1]], [0, 0, 1], c);
    const ox = (A[0] + B[0]) / 2;
    const oy = (A[1] + B[1]) / 2 - 0.3;
    g.poly([[A[0], A[1], z0], [B[0], B[1], z0], [B[0], B[1], z1], [A[0], A[1], z1]], [ox, oy, 0], c);
    const ix = -(a[0] + b[0]) / 2;
    const iy = -((a[1] + b[1]) / 2 - 0.3);
    g.poly([[a[0], a[1], z0], [b[0], b[1], z0], [b[0], b[1], z1], [a[0], a[1], z1]], [ix, iy, 0], c);
  }
}

/** Fill an arch outline (jambs + head) as a fan from its base centre. */
function archFill(g: Geo, outline: [number, number][], z: number, c: RGB): void {
  const centre: V3 = [0, 0.3, z];
  for (let i = 0; i + 1 < outline.length; i++) {
    const a = outline[i];
    const b = outline[i + 1];
    g.poly([centre, [a[0], a[1], z], [b[0], b[1], z]], [0, 0, 1], c);
  }
  // close the base
  const l = outline[0];
  const r = outline[outline.length - 1];
  g.poly([centre, [r[0], r[1], z], [l[0], l[1], z]], [0, 0, 1], c);
}

/** A great door: an arched plank leaf — the keep's, a church's. Unit
 *  width, unit height to the crown; round-headed, or POINTED (a castle's
 *  door style, render/castleDoors.ts). Its dressed-stone surround is the
 *  ring source (createArchRing, the same `arch`), so a castle can build it
 *  in its own stone. Boards with dark seams, three strap hinges with broad
 *  tips, a ring on its plate. */
export function createArchDoor(scene: Scene, name: string, arch: ArchKind = 'round'): Mesh {
  const g = new Geo(true);
  const inner = archOutline(0, 10, arch);
  archFill(g, inner, 0.2, LEAF);
  const headY = (x: number) => curveYAt(inner.slice(1, -1), x);
  for (let i = 1; i < 6; i++) {
    const x = -0.5 + i / 6;
    g.box([x - 0.008, 0, 0.2], [x + 0.008, headY(x) - 0.012, 0.212], SEAM, true);
  }
  const spring = inner[1][1];
  const hi = Math.min(0.62, spring - 0.06);
  for (const y of [0.14, (0.14 + hi) / 2, hi]) {
    // the strap runs from the hinge side while the head stands clear of it
    let xe = 0.25;
    while (xe > -0.3 && headY(xe) < y + 0.08 && y + 0.08 > spring) xe -= 0.05;
    g.box([-0.47, y - 0.018, 0.2], [xe, y + 0.018, 0.222], IRON, true);
    g.box([xe, y - 0.03, 0.2], [xe + 0.05, y + 0.03, 0.222], IRON, true);
  }
  g.box([0.27, 0.36, 0.2], [0.33, 0.4, 0.218], IRON, true);
  g.box([0.285, 0.31, 0.218], [0.315, 0.36, 0.226], IRON, true);
  return g.mesh(name, scene);
}

/**
 * A gate passage: the dark mouth of the tunnel and the portcullis half
 * raised in its slot (the bars hang down from the crown to a row of teeth).
 * Unit width, unit height to the crown. Its deep voussoir ring is the ring
 * source (createArchRing, the same `arch`): round, or POINTED where a
 * castle's keep entrance takes a pointed head (render/castleDoors.ts).
 */
export function createGateArch(scene: Scene, name: string, arch: ArchKind = 'round'): Mesh {
  const g = new Geo(true);
  const inner = archOutline(0, 10, arch);
  archFill(g, inner, 0.02, PASSAGE);
  const head = inner.slice(1, -1);
  const spring = head[0][1];
  // the opening's half-width at height y (the head's right half)
  const halfAt = (y: number): number => {
    if (y <= spring) return 0.5;
    for (let i = head.length - 1; i > 0; i--) {
      const [x0, y0] = head[i];
      const [x1, y1] = head[i - 1];
      if (x1 < 0) break;
      if (y >= y0 && y <= y1) return x0 + (x1 - x0) * ((y - y0) / (y1 - y0 || 1));
    }
    return 0;
  };
  const bars = 7;
  const bottom = 0.48;
  for (let i = 1; i < bars; i++) {
    const x = -0.5 + i / bars;
    g.box([x - 0.018, bottom - 0.05, 0.08], [x + 0.018, curveYAt(head, x), 0.11], GRILLE, true);
  }
  for (let j = 0; j < 4; j++) {
    const y = bottom + 0.02 + j * 0.12;
    const hw = Math.min(0.49, halfAt(y) - 0.01);
    if (hw > 0.02) g.box([-hw, y - 0.015, 0.1], [hw, y + 0.015, 0.13], GRILLE, true);
  }
  return g.mesh(name, scene);
}

/**
 * (bugs-1124 L4) A PIERCED gate's vault: the soffit of its head, round or
 * pointed as the gate arch, run through the block, and the spandrels
 * between the head and the lintel's soffit (y = 1) closed at both mouths.
 * Unit width and height to the crown, exactly as the gate arch; one unit
 * deep, centred (z -0.5..0.5: the instance scales z to the block's depth).
 * The jambs under the springing are the cheek piers' own faces. Untinted:
 * the instance colour is the stone.
 */
export function createGateVault(scene: Scene, name: string, arch: ArchKind = 'round'): Mesh {
  const g = new Geo(false);
  const head = archOutline(0, 10, arch).slice(1, -1);
  const spring = head[0][1];
  for (let i = 0; i + 1 < head.length; i++) {
    const a = head[i];
    const b = head[i + 1];
    // the soffit, facing down into the passage
    const mx = (a[0] + b[0]) / 2;
    const my = (a[1] + b[1]) / 2;
    g.poly([[a[0], a[1], -0.5], [b[0], b[1], -0.5], [b[0], b[1], 0.5], [a[0], a[1], 0.5]], [-mx, spring - my, 0]);
    // the spandrel up to the lintel, at each mouth
    for (const z of [-0.5, 0.5]) {
      if (Math.max(a[1], b[1]) > 0.999) {
        if (Math.min(a[1], b[1]) > 0.999) continue;
        g.poly([[a[0], a[1], z], [b[0], b[1], z], [a[1] > b[1] ? a[0] : b[0], 1, z]], [0, 0, z]);
        continue;
      }
      g.poly([[a[0], a[1], z], [b[0], b[1], z], [b[0], 1, z], [a[0], 1, z]], [0, 0, z]);
    }
  }
  return g.mesh(name, scene);
}

/**
 * The dressed-stone ring round a round-headed opening — a great door's
 * surround, a gate's voussoirs — as its OWN source, untinted (no vertex
 * colours: the instance colour is the stone), so a castle builds it in its
 * dressing stone and a town in STONE. Unit width and height exactly as the
 * door and the gate arch, so one instance sits on the same face point with
 * the same w and h; its depth is one unit (the instance scales z to the
 * ring's depth: 0.3 m on a door, 0.45 m on a gate).
 */
export function createArchRing(scene: Scene, name: string, arch: ArchKind = 'round'): Mesh {
  const g = new Geo(false);
  archBand(g, archOutline(0, 10, arch), archOutline(0.18, 10, arch), 0, 1, [1, 1, 1]);
  return g.mesh(name, scene);
}

// ---------------------------------------------------------------------------
// The interior's doorways (tiers/InteriorTier.ts): in METRES, one source per
// style and size, thin-instanced per floor. Vertex-coloured on a white
// material; no uvs (the per-floor sources carry a matrix and nothing else).
// ---------------------------------------------------------------------------

const DOOR_WOOD: RGB = [0.42, 0.29, 0.2];
const DOOR_BOARDS: RGB[] = [DOOR_WOOD, [0.37, 0.255, 0.175], [0.45, 0.315, 0.215], [0.39, 0.27, 0.185]];
const DOOR_SEAM: RGB = [0.16, 0.105, 0.07];
const DOOR_IRON: RGB = [0.12, 0.12, 0.13];

const noUvs = (m: Mesh): Mesh => {
  m.removeVerticesData(VertexBuffer.UVKind);
  return m;
};

/**
 * A door leaf in metres: hinge edge at x = 0, latch edge at x = `w`, foot at
 * y = 0, top at `top(x)` (flat, or the arch of its opening), 0.08 thick and
 * centred on z = 0. Vertical boards with dark seams (tiled side by side, not
 * overlaid), strap hinges from the hinge edge on BOTH faces (`straps`: their
 * heights), each ending in a broad tip, and a ring pull on its plate at
 * `ring` — both faces, since a room sees a door from either side.
 */
export function createDoorLeaf(
  scene: Scene,
  name: string,
  spec: { w: number; top: (x: number) => number; apex?: number; straps: number[]; ring: [number, number] },
): Mesh {
  const g = new Geo(true);
  const T = 0.04;
  const { w, top } = spec;
  const n = Math.max(3, Math.round(w / 0.19));
  const pw = w / n;
  const seam = 0.006;
  // columns: boards and the seams between them, cut finer where the head curves
  const cols: { a: number; b: number; c: RGB }[] = [];
  const cut = (a: number, b: number, c: RGB) => {
    const stops = [a, b];
    if (spec.apex !== undefined && spec.apex > a && spec.apex < b) stops.splice(1, 0, spec.apex);
    for (let k = 0; k + 1 < stops.length; k++) {
      const s0 = stops[k];
      const s1 = stops[k + 1];
      const m = Math.max(1, Math.ceil((s1 - s0) / 0.09));
      for (let j = 0; j < m; j++) cols.push({ a: s0 + ((s1 - s0) * j) / m, b: s0 + ((s1 - s0) * (j + 1)) / m, c });
    }
  };
  for (let i = 0; i < n; i++) {
    const a = i * pw + (i > 0 ? seam : 0);
    const b = (i + 1) * pw - (i < n - 1 ? seam : 0);
    cut(a, b, DOOR_BOARDS[i % DOOR_BOARDS.length]);
    if (i < n - 1) cut(b, b + 2 * seam, DOOR_SEAM);
  }
  for (const { a, b, c } of cols) {
    const ta = top(a);
    const tb = top(b);
    for (const s of [1, -1]) {
      g.poly([[a, 0, s * T], [b, 0, s * T], [b, tb, s * T], [a, ta, s * T]], [0, 0, s], c);
    }
    g.poly([[a, ta, -T], [b, tb, -T], [b, tb, T], [a, ta, T]], [-(tb - ta), b - a, 0], c);
    g.poly([[a, 0, -T], [b, 0, -T], [b, 0, T], [a, 0, T]], [0, -1, 0], c);
  }
  g.poly([[0, 0, -T], [0, top(0), -T], [0, top(0), T], [0, 0, T]], [-1, 0, 0], DOOR_WOOD);
  g.poly([[w, 0, -T], [w, top(w), -T], [w, top(w), T], [w, 0, T]], [1, 0, 0], DOOR_WOOD);
  // iron: straps, their tips, the ring's plate and the ring (both faces)
  const iron = (x0: number, y0: number, x1: number, y1: number, d0: number, d1: number) => {
    g.box([x0, y0, T + d0], [x1, y1, T + d1], DOOR_IRON, true);
    g.box([x0, y0, -T - d1], [x1, y1, -T - d0], DOOR_IRON);
  };
  for (const y of spec.straps) {
    // a strap runs from the hinge while the head stands clear over it
    let xe = w * 0.78;
    while (xe > 0.15 && Math.min(top(xe), top(Math.min(w, xe + 0.07))) < y + 0.1) xe -= 0.02;
    iron(0.01, y - 0.028, xe, y + 0.028, 0, 0.012);
    iron(xe, y - 0.05, xe + 0.07, y + 0.05, 0, 0.012);
  }
  const [rx, ry] = spec.ring;
  iron(rx - 0.045, ry - 0.045, rx + 0.045, ry + 0.045, 0, 0.008);
  const R0 = 0.038;
  const R1 = 0.052;
  const cy = ry - 0.05;
  for (const s of [1, -1]) {
    const zf = s * (T + 0.016);
    const zb = s * (T + 0.008);
    for (let k = 0; k < 10; k++) {
      const a0 = (k / 10) * Math.PI * 2;
      const a1 = ((k + 1) / 10) * Math.PI * 2;
      const p = (r: number, a: number, z: number): V3 => [rx + Math.cos(a) * r, cy + Math.sin(a) * r, z];
      g.poly([p(R0, a0, zf), p(R1, a0, zf), p(R1, a1, zf), p(R0, a1, zf)], [0, 0, s], DOOR_IRON);
      const am = (a0 + a1) / 2;
      g.poly([p(R1, a0, zb), p(R1, a1, zb), p(R1, a1, zf), p(R1, a0, zf)], [Math.cos(am), Math.sin(am), 0], DOOR_IRON);
    }
  }
  return noUvs(g.mesh(name, scene));
}

/**
 * A doorway's surround in door space: x along the wall (centred), y up from
 * the floor, z across the wall from -0.5 to 0.5 (the instance scales z to
 * the frame's depth, thickness + 0.08, which stands 4 cm proud of both faces
 * as the old box frame did). Jambs out to hw + 0.14 from a clear opening of
 * hw - 0.04 a side; the head up to `headY`.
 *
 *   square, wood    two posts and a lintel (a house's, as the boxes were)
 *   square, stone   dressed jambs in long-and-short courses, a chamfer shown
 *                   as a shaded band along the opening, and one long lintel
 *   round/pointed   the same jambs to the springing, then a ring of
 *                   voussoirs (alternate shades) round the arch, and the
 *                   spandrels filled solid to the head: the rectangular hole
 *                   in the wall turned into an arched one
 */
export function createDoorSurround(
  scene: Scene,
  name: string,
  spec: { style: DoorStyle; hw: number; jambH: number; headY: number; stone: RGB; wood: boolean },
): Mesh {
  const g = new Geo(true);
  const { style, hw, jambH, headY, stone } = spec;
  const Z = 0.5;
  const X = hw + 0.14;
  const c = hw - 0.04;
  const mul = (k: number): RGB => [stone[0] * k, stone[1] * k, stone[2] * k];
  const face = (x0: number, y0: number, x1: number, y1: number, col: RGB) => {
    for (const s of [1, -1]) g.poly([[x0, y0, s * Z], [x1, y0, s * Z], [x1, y1, s * Z], [x0, y1, s * Z]], [0, 0, s], col);
  };
  if (spec.wood && style !== 'square') {
    // AN ARCHED HEAD IN TIMBER (a town shop's open arch, P8): the posts to
    // the springing, then the head board cut to the arch -- its spandrels
    // filled to `headY` and a soffit under the curve -- so the rectangular
    // hole in a timber wall reads as an arched one.
    const wood: RGB = [0.243, 0.169, 0.122];
    const soffit: RGB = [0.2, 0.14, 0.1];
    const spring = jambH - archRiseFrac(style) * 2 * c;
    for (const sx of [-1, 1]) g.box([sx > 0 ? c : -X, 0, -Z], [sx > 0 ? X : -c, spring, Z], wood);
    const I = doorArch(style, 2 * c, 0, 8).map(([x, y]) => [x, spring + y] as [number, number]);
    const L = hw + 0.17;
    for (let k = 0; k + 1 < I.length; k++) {
      const [xa, ya] = I[k];
      const [xb, yb] = I[k + 1];
      for (const s of [1, -1]) g.poly([[xa, ya, s * Z], [xb, yb, s * Z], [xb, headY, s * Z], [xa, headY, s * Z]], [0, 0, s], wood);
      g.poly([[xa, ya, -Z], [xb, yb, -Z], [xb, yb, Z], [xa, ya, Z]], [-(xa + xb) / 2, -((ya + yb) / 2 - spring) - 0.05, 0], soffit);
    }
    face(-L, spring, -c, headY, wood);
    face(c, spring, L, headY, wood);
    g.poly([[-L, headY, -Z], [L, headY, -Z], [L, headY, Z], [-L, headY, Z]], [0, 1, 0], wood);
    for (const sx of [-1, 1]) {
      g.poly([[sx * L, spring, -Z], [sx * L, headY, -Z], [sx * L, headY, Z], [sx * L, spring, Z]], [sx, 0, 0], wood);
    }
    return noUvs(g.mesh(name, scene));
  }
  if (spec.wood) {
    const wood: RGB = [0.243, 0.169, 0.122];
    for (const sx of [-1, 1]) g.box([sx > 0 ? c : -X, 0, -Z], [sx > 0 ? X : -c, jambH, Z], wood);
    g.box([-(hw + 0.17), jambH, -Z], [hw + 0.17, headY, Z], wood);
    return noUvs(g.mesh(name, scene));
  }
  const arched = style !== 'square';
  const span = 2 * c;
  const rise = arched ? archRiseFrac(style) * span : 0;
  const spring = jambH - rise;
  // --- jambs, in courses, to the springing (or the lintel) ---------------
  const joint = mul(0.6);
  const chamfer = mul(0.78);
  const CH = 0.045;
  for (const sx of [-1, 1]) {
    let y = 0;
    let k = 0;
    while (y < spring - 0.01) {
      const h = Math.min(k % 2 ? 0.3 : 0.44, spring - y);
      const last = y + h >= spring - 0.01;
      const y1 = y + h - (last ? 0 : 0.012);
      const xin = sx * c;
      const xch = sx * (c + CH);
      const xo = sx * X;
      face(Math.min(xin, xch), y, Math.max(xin, xch), y1, chamfer);
      face(Math.min(xch, xo), y, Math.max(xch, xo), y1, mul([1.03, 0.93, 1.0, 0.96][k % 4]));
      g.poly([[xin, y, -Z], [xin, y1, -Z], [xin, y1, Z], [xin, y, Z]], [-sx, 0, 0], mul(0.88));
      if (!last) {
        face(Math.min(xin, xo), y1, Math.max(xin, xo), y + h, joint);
        g.poly([[xin, y1, -Z], [xin, y + h, -Z], [xin, y + h, Z], [xin, y1, Z]], [-sx, 0, 0], joint);
      }
      y += h;
      k++;
    }
  }
  if (!arched) {
    // the lintel: one long stone, its chamfer along the underside
    const L = hw + 0.17;
    face(-c, jambH, c, jambH + CH, chamfer);
    face(-L, jambH, -c, jambH + CH, mul(1.02));
    face(c, jambH, L, jambH + CH, mul(1.02));
    face(-L, jambH + CH, L, headY, mul(1.02));
    g.poly([[-c, jambH, -Z], [c, jambH, -Z], [c, jambH, Z], [-c, jambH, Z]], [0, -1, 0], mul(0.85));
    g.poly([[-L, headY, -Z], [L, headY, -Z], [L, headY, Z], [-L, headY, Z]], [0, 1, 0], mul(1.02));
    for (const sx of [-1, 1]) {
      g.poly([[sx * L, jambH, -Z], [sx * L, headY, -Z], [sx * L, headY, Z], [sx * L, jambH, Z]], [sx, 0, 0], mul(1.02));
    }
    return noUvs(g.mesh(name, scene));
  }
  // --- the arch: chamfer, voussoirs, soffit, spandrels ---------------------
  const seg = 6;
  const RING = 0.17;
  const at = (pts: [number, number][]) => pts.map(([x, y]) => [x, spring + y] as [number, number]);
  const I = at(doorArch(style, span, 0, seg));
  const M = at(doorArch(style, span, CH, seg));
  const E = at(doorArch(style, span, RING, seg));
  for (let k = 0; k + 1 < I.length; k++) {
    const v = mul(k % 2 ? 0.97 : 1.07);
    for (const s of [1, -1]) {
      const z = s * Z;
      g.poly([[I[k][0], I[k][1], z], [I[k + 1][0], I[k + 1][1], z], [M[k + 1][0], M[k + 1][1], z], [M[k][0], M[k][1], z]], [0, 0, s], chamfer);
      g.poly([[M[k][0], M[k][1], z], [M[k + 1][0], M[k + 1][1], z], [E[k + 1][0], E[k + 1][1], z], [E[k][0], E[k][1], z]], [0, 0, s], v);
    }
    const mx = (I[k][0] + I[k + 1][0]) / 2;
    const my = (I[k][1] + I[k + 1][1]) / 2;
    g.poly(
      [[I[k][0], I[k][1], -Z], [I[k + 1][0], I[k + 1][1], -Z], [I[k + 1][0], I[k + 1][1], Z], [I[k][0], I[k][1], Z]],
      [-mx, -(my - spring) - 0.05, 0],
      mul(0.86),
    );
  }
  // spandrels: from the extrados up to the head, out to the jambs' width
  // (the ring's crown may stand a little over headY: the head rises to it)
  const head = mul(0.94);
  const top = Math.max(headY, ...E.map((p) => p[1]));
  for (let k = 0; k + 1 < E.length; k++) {
    const [xa, ya] = E[k];
    const [xb, yb] = E[k + 1];
    for (const s of [1, -1]) {
      g.poly([[xa, ya, s * Z], [xb, yb, s * Z], [xb, top, s * Z], [xa, top, s * Z]], [0, 0, s], head);
    }
  }
  const eFoot = c + RING;
  face(-X, spring, -eFoot, top, head);
  face(eFoot, spring, X, top, head);
  g.poly([[-X, top, -Z], [X, top, -Z], [X, top, Z], [-X, top, Z]], [0, 1, 0], head);
  return noUvs(g.mesh(name, scene));
}

/**
 * A flag, double-sided, in two sources that share one shape: `field` is the
 * whole cloth, a swallow-tailed banner; `charge` a band across its middle
 * standing a hair proud of it on both sides. Hoist at x = 0 (the pole), the
 * fly to x = 1; y from -0.5 to 0.5; the cloth ripples in z, more toward the
 * fly, so an instance scales z with its length. Untinted: the instance colour
 * is the realm's colour (castle_style's banner).
 */
export interface FlagOpts {
  /** Atlas UV sub-rect (defaults to full 0..1 planar UVs). */
  uvRect?: { u0: number; v0: number; u1: number; v1: number };
  /** True when the flag hangs vertically (hoist at top rod, fly down): maps u across y, v down x. */
  vertical?: boolean;
}

export function createFlag(scene: Scene, name: string, part: 'field' | 'charge', opts?: FlagOpts): Mesh {
  const g = new Geo(false);
  const r = opts?.uvRect ?? { u0: 0, v0: 0, u1: 1, v1: 1 };
  const du = r.u1 - r.u0;
  const dv = r.v1 - r.v0;
  const uvAt = (x: number, y: number): [number, number] =>
    opts?.vertical ? [r.u0 + (0.5 - y) * du, r.v0 + (1 - x) * dv] : [r.u0 + x * du, r.v0 + (y + 0.5) * dv];
  const wave = (x: number) => 0.07 * Math.sin(x * 5.2) * (0.3 + 0.7 * x);
  const slope = (x: number) => 0.07 * (5.2 * Math.cos(x * 5.2) * (0.3 + 0.7 * x) + 0.7 * Math.sin(x * 5.2));
  const quad = (x0: number, x1: number, ya0: number, ya1: number, yb0: number, yb1: number, lift: number) => {
    // ya: the y span at x0, yb: at x1 (a tail tapers)
    const uvs: [number, number][] = [uvAt(x0, ya0), uvAt(x1, yb0), uvAt(x1, yb1), uvAt(x0, ya1)];
    for (const side of [1, -1]) {
      const z0 = wave(x0) + side * lift;
      const z1 = wave(x1) + side * lift;
      const s = slope((x0 + x1) / 2);
      const n: V3 = norm([-s * side, 0, side]);
      g.poly([[x0, ya0, z0], [x1, yb0, z1], [x1, yb1, z1], [x0, ya1, z0]], n, undefined, uvs);
    }
  };
  const SEG = 8;
  if (part === 'field') {
    const notch = 0.8;
    for (let i = 0; i < SEG; i++) {
      const x0 = (i / SEG) * notch;
      const x1 = ((i + 1) / SEG) * notch;
      quad(x0, x1, -0.5, 0.5, -0.5, 0.5, 0);
    }
    // the swallow tail: two tongues from the notch to the fly
    quad(notch, 1, 0, 0.5, 0.3, 0.5, 0);
    quad(notch, 1, -0.5, 0, -0.5, -0.3, 0);
  } else {
    // The charge rides the FIELD's own folds: its breaks fall on the field's
    // (0.1 apart over the fly's first 0.8) and it lies on the field's chord
    // lifted by `lift`, never on the curve itself. Sampling the curve at its
    // own breaks put some of it within a millimetre of the field, and the two
    // cloths fought at every castle's flags (zfight bench, 2026-09-23).
    const notch = 0.8;
    const chord = (x: number) => {
      const i = Math.min(SEG - 1, Math.floor((x / notch) * SEG));
      const a = (i / SEG) * notch;
      const b = ((i + 1) / SEG) * notch;
      return wave(a) + ((x - a) / (b - a)) * (wave(b) - wave(a));
    };
    const breaks = [0.02];
    for (let i = 1; i < SEG; i++) if ((i / SEG) * notch > 0.02 && (i / SEG) * notch < 0.78) breaks.push((i / SEG) * notch);
    breaks.push(0.78);
    const lift = 0.006;
    for (let i = 0; i + 1 < breaks.length; i++) {
      const x0 = breaks[i];
      const x1 = breaks[i + 1];
      const z0 = chord(x0);
      const z1 = chord(x1);
      // Shaded as the field's segment under it is (its mid-slope), so the
      // charge takes the light exactly as the cloth it is sewn on.
      const j = Math.min(SEG - 1, Math.floor((((x0 + x1) / 2) / notch) * SEG));
      const s = slope(((j + 0.5) / SEG) * notch);
      const uvs: [number, number][] = [uvAt(x0, -0.16), uvAt(x1, -0.16), uvAt(x1, 0.16), uvAt(x0, 0.16)];
      for (const side of [1, -1]) {
        const n: V3 = norm([-s * side, 0, side]);
        g.poly([[x0, -0.16, z0 + side * lift], [x1, -0.16, z1 + side * lift], [x1, 0.16, z1 + side * lift], [x0, 0.16, z0 + side * lift]], n, undefined, uvs);
      }
    }
  }
  return g.mesh(name, scene);
}

