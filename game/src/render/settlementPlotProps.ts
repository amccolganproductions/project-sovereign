import { Mesh, Scene, VertexData } from '@babylonjs/core';

/**
 * Unit meshes for the tofts and crofts (render/settlementPlots.ts): the plot
 * boundaries — a long wattle fence, a laid hedge, a drystone wall — and the
 * garden land's own pieces: a raised bed of furrowed earth, a row of greens,
 * a pent-roofed shed (hen house, pigsty, lean-to) and a plain stick (a post,
 * a line, a plank, a cloth on the line). Each is ONE thin-instanced source,
 * vertex-coloured and textureless, drawn with the settlement kit's detail
 * material, exactly as settlementProps.ts's are — and under the same vertex
 * budget: position, normal, colour, four matrix columns and the instance
 * colour are eight buffers, WebGPU's limit. No UVs, nothing more.
 *
 * Triangle counts are what a whole town's boundaries cost: a town runs to a
 * few kilometres of fence and hedge, and the three boundary pieces are also
 * drawn into every shadow cascade. The fence is a third of a hurdle's
 * triangles per metre (the weave is colour bands, which is all it is at the
 * settlement camera's distance); a hedge is one long lumpy prism per three
 * metres rather than a bush every metre.
 *
 * Winding: every triangle is emitted front-facing toward the outward
 * direction the caller names, measured against Babylon's stock box once (the
 * rule settlementProps.ts and settlementMeshes.ts follow).
 */

type V3 = [number, number, number];
type RGB = [number, number, number];

const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const grey = (k: number): RGB => [k, k, k];
const scale = (c: RGB, k: number): RGB => [c[0] * k, c[1] * k, c[2] * k];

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
function h01(a: number, b: number): number {
  const n = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return n - Math.floor(n);
}

class Build {
  readonly pos: number[] = [];
  readonly col: number[] = [];
  readonly idx: number[] = [];

  v(p: V3, c: RGB): number {
    this.pos.push(p[0], p[1], p[2]);
    this.col.push(c[0], c[1], c[2], 1);
    return this.pos.length / 3 - 1;
  }
  private at(k: number): V3 {
    return [this.pos[k * 3], this.pos[k * 3 + 1], this.pos[k * 3 + 2]];
  }
  /** A triangle of existing vertices, wound front-facing toward `out`. */
  tri(a: number, b: number, c: number, out: V3): void {
    const pa = this.at(a);
    const g = dot(cross(sub(this.at(b), pa), sub(this.at(c), pa)), out) * frontWinding();
    if (g >= 0) this.idx.push(a, b, c);
    else this.idx.push(a, c, b);
  }
  /** A flat polygon of fresh vertices (faceted), facing `out`. */
  poly(pts: V3[], out: V3, c: RGB | RGB[]): void {
    const ids = pts.map((p, i) => this.v(p, Array.isArray(c[0]) ? (c as RGB[])[i] : (c as RGB)));
    for (let i = 1; i + 1 < ids.length; i++) this.tri(ids[0], ids[i], ids[i + 1], out);
  }
  /** An axis-aligned box, no bottom; the sides a shade under the top. */
  box(min: V3, max: V3, c: RGB): void {
    const [x0, y0, z0] = min;
    const [x1, y1, z1] = max;
    const cs = scale(c, 0.9);
    this.poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], cs);
    this.poly([[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]], [0, 0, -1], cs);
    this.poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], [1, 0, 0], cs);
    this.poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], cs);
    this.poly([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], [0, 1, 0], c);
  }
  /**
   * A profile swept along x: `prof` is a cross-section in (z, y), bottom
   * left round the top to bottom right, placed at each of `xs`. `jit(k, i)`
   * nudges station k's profile point i (a lump, a bump in a coping); colour
   * per profile point and station. Shared vertices along each face strip,
   * so a lumpy hedge shades as one mass; the ends are capped.
   */
  sweep(
    prof: [number, number][],
    xs: number[],
    colour: (k: number, i: number) => RGB,
    jit: (k: number, i: number) => [number, number] = () => [0, 0],
  ): void {
    const rings: number[][] = [];
    const pts: V3[][] = [];
    for (let k = 0; k < xs.length; k++) {
      const ring: number[] = [];
      const pr: V3[] = [];
      for (let i = 0; i < prof.length; i++) {
        const [dz, dy] = jit(k, i);
        const p: V3 = [xs[k], prof[i][1] + dy, prof[i][0] + dz];
        pr.push(p);
        ring.push(this.v(p, colour(k, i)));
      }
      rings.push(ring);
      pts.push(pr);
    }
    // the profile's centroid, for "outward"
    const cz = prof.reduce((a, p) => a + p[0], 0) / prof.length;
    const cy = prof.reduce((a, p) => a + p[1], 0) / prof.length;
    for (let k = 0; k + 1 < xs.length; k++) {
      for (let i = 0; i + 1 < prof.length; i++) {
        const mz = (prof[i][0] + prof[i + 1][0]) / 2 - cz;
        const my = (prof[i][1] + prof[i + 1][1]) / 2 - cy;
        const out: V3 = [0, my, mz];
        this.tri(rings[k][i], rings[k + 1][i], rings[k + 1][i + 1], out);
        this.tri(rings[k][i], rings[k + 1][i + 1], rings[k][i + 1], out);
      }
    }
    // end caps (fresh vertices: a flat end)
    for (const [k, sgn] of [[0, -1], [xs.length - 1, 1]] as const) {
      const cap = pts[k].map((p, i) => this.v(p, scale(colour(k, i), 0.85)));
      for (let i = 1; i + 1 < cap.length; i++) this.tri(cap[0], cap[i], cap[i + 1], [sgn, 0, 0]);
    }
  }

  /**
   * A lumpy ellipsoid clump (an icosahedron, 20 faces) at `c` with radii
   * `r`, its vertices pushed in and out by a smooth hash so it reads as
   * foliage; coloured by `shade(localPoint)`. Shared vertices (smooth).
   */
  clump(c: V3, r: V3, seed: number, lump: number, shade: (p: V3) => RGB): void {
    const t = (1 + Math.sqrt(5)) / 2;
    const verts: V3[] = [
      [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0],
      [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
      [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
    ].map((p) => norm(p as V3));
    const faces: [number, number, number][] = [
      [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
      [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
      [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
      [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
    ];
    const ids = verts.map((d) => {
      const n = h01(d[0] * 3.1 + seed, d[1] * 2.7 + d[2] * 1.9 + seed * 0.37);
      const k = 1 + lump * (n - 0.5) * 2;
      const p: V3 = [d[0] * r[0] * k, d[1] * r[1] * k, d[2] * r[2] * k];
      return this.v([c[0] + p[0], c[1] + p[1], c[2] + p[2]], shade([c[0] + p[0], c[1] + p[1], c[2] + p[2]]));
    });
    for (const [a, b, cc] of faces) {
      const o = norm([verts[a][0] + verts[b][0] + verts[cc][0], verts[a][1] + verts[b][1] + verts[cc][1], verts[a][2] + verts[b][2] + verts[cc][2]]);
      this.tri(ids[a], ids[b], ids[cc], o);
    }
  }

  mesh(name: string, scene: Scene, bend?: { weight: number; cy: number }): Mesh {
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.indices = this.idx;
    vd.colors = this.col;
    const normals: number[] = [];
    VertexData.ComputeNormals(this.pos, this.idx, normals);
    if (bend) {
      // Foliage: bend every normal toward the direction from the hedge's
      // core line (x runs along it), so the lumps shade as one soft mass.
      for (let i = 0; i < normals.length; i += 3) {
        const d = norm([0, this.pos[i + 1] - bend.cy, this.pos[i + 2]]);
        const w = bend.weight;
        const n = norm([
          normals[i] * (1 - w) + d[0] * w,
          normals[i + 1] * (1 - w) + d[1] * w,
          normals[i + 2] * (1 - w) + d[2] * w,
        ]);
        normals[i] = n[0];
        normals[i + 1] = n[1];
        normals[i + 2] = n[2];
      }
    }
    vd.normals = normals;
    vd.applyToMesh(m);
    m.isPickable = false;
    return m;
  }
}

// ---------------------------------------------------------------------------
// Boundaries
// ---------------------------------------------------------------------------

const WITHY: RGB = [0.5, 0.39, 0.26];
const STAKE: RGB = [0.36, 0.27, 0.19];

/**
 * A run of wattle fence: one panel, 1 unit long (x, -0.5..0.5), 1 tall from
 * y = 0, a hand thick, with its stake at the -x end (panels laid end to end
 * share stakes). The weave is seven courses, each stepped a finger in or out
 * of the last and a shade lighter or darker, so the panel catches the light
 * in bands the way woven withies do. ~44 triangles — the dressing's hurdle is
 * ~90 for the same panel, and a town lays a couple of thousand of these.
 */
export function createPlotFence(scene: Scene, name: string): Mesh {
  const g = new Build();
  const t = 0.03;
  const y0 = 0.05;
  const y1 = 0.95;
  const courses = 7;
  for (let c = 0; c < courses; c++) {
    const a = y0 + ((y1 - y0) * c) / courses;
    const b = y0 + ((y1 - y0) * (c + 1)) / courses - 0.008;
    const off = c % 2 ? 0.012 : -0.012;
    const k = (c % 2 ? 0.78 : 1.0) * (0.92 + h01(c, 3) * 0.16);
    const col = scale(WITHY, k);
    g.poly([[-0.5, a, t + off], [0.5, a, t + off], [0.5, b, t + off], [-0.5, b, t + off]], [0, 0, 1], col);
    g.poly([[-0.5, a, -t + off], [-0.5, b, -t + off], [0.5, b, -t + off], [0.5, a, -t + off]], [0, 0, -1], scale(col, 0.86));
  }
  g.poly([[-0.5, y1 - 0.008, -t], [-0.5, y1 - 0.008, t], [0.5, y1 - 0.008, t], [0.5, y1 - 0.008, -t]], [0, 1, 0], scale(WITHY, 1.05));
  g.poly([[0.5, y0, -t], [0.5, y1, -t], [0.5, y1, t], [0.5, y0, t]], [1, 0, 0], scale(WITHY, 0.8));
  g.poly([[-0.5, y0, -t], [-0.5, y0, t], [-0.5, y1, t], [-0.5, y1, -t]], [-1, 0, 0], scale(WITHY, 0.8));
  g.box([-0.53, 0, -0.035], [-0.47, 1.08, 0.035], STAKE);
  return g.mesh(name, scene);
}

/**
 * A drystone field wall: 1 unit long (x), 1 tall from y = 0, 0.7 deep at the
 * foot (z), battered in to under half that, and topped with a row of coping
 * stones set on edge — each its own height, so the ridge steps along the run
 * the way a real coping does. Faceted: every face is its own stone's shade
 * of grey (the instance colour is the stone). The coping's TOP is darker than
 * the faces, because a low wall is seen from above and at the faces' albedo
 * its top reads as a chalk line across the field (the atmosphere epic's
 * lesson). ~100 triangles.
 */
export function createPlotWall(scene: Scene, name: string): Mesh {
  const g = new Build();
  const xs = [-0.5, -0.37, -0.22, -0.08, 0.07, 0.21, 0.36, 0.5];
  const zb = 0.35; // half depth at the foot
  const zt = 0.23; // at the shoulder
  const ys = 0.76; // the shoulder, under the coping
  for (let k = 0; k + 1 < xs.length; k++) {
    const x0 = xs[k];
    const x1 = xs[k + 1];
    const face = (s: number) => grey(0.74 + h01(k * 2.3 + s, 11) * 0.26);
    // the battered faces of the wall's body
    for (const s of [-1, 1]) {
      const bot = s * zb;
      const top = s * zt;
      g.poly([[x0, 0, bot], [x1, 0, bot], [x1, ys, top], [x0, ys, top]], [0, 0.3, s], face(s));
    }
    // a coping stone on edge
    const h = 0.9 + h01(k, 21) * 0.1;
    const zc = zt - 0.03;
    const cop = grey(0.7 + h01(k, 22) * 0.2);
    g.poly([[x0, ys, -zt], [x1, ys, -zt], [x1, h, -zc], [x0, h, -zc]], [0, 0.2, -1], cop);
    g.poly([[x0, ys, zt], [x0, h, zc], [x1, h, zc], [x1, ys, zt]], [0, 0.2, 1], cop);
    g.poly([[x0, h, -zc], [x1, h, -zc], [x1, h, zc], [x0, h, zc]], [0, 1, 0], grey(0.58 + h01(k, 23) * 0.12));
    for (const [x, s] of [[x0, -1], [x1, 1]] as const) {
      g.poly([[x, ys, -zt], [x, h, -zc], [x, h, zc], [x, ys, zt]], [s, 0, 0], scale(cop, 0.85));
    }
  }
  // the run's two ends
  for (const [x, s] of [[-0.5, -1], [0.5, 1]] as const) {
    g.poly([[x, 0, -zb], [x, ys, -zt], [x, ys, zt], [x, 0, zb]], [s, 0, 0], grey(0.7));
  }
  return g.mesh(name, scene);
}

/**
 * A hedge: four foliage clumps in a row, 1 unit long (x), 1 tall from y = 0,
 * 1 deep (z), each clump its own size and lift so the top and the sides go
 * in and out the way a laid hedge does. Leaf-shade grey (dark at the foot
 * and the heart, lit on top); the instance colour carries the green; the
 * normals lean out from the hedge's core so the clumps shade as one mass.
 * Laid end to end with a little overlap. ~80 triangles for three metres —
 * a third of what the dressing's bushes cost for the same run.
 */
export function createPlotHedge(scene: Scene, name: string): Mesh {
  const g = new Build();
  const n = 4;
  for (let i = 0; i < n; i++) {
    // wide, overlapping clumps (a clump narrower than its spacing stands up
    // on its own as a green tooth), each its own height and lean
    const x = -0.5 + (i + 0.5) / n + (h01(i, 64) - 0.5) * 0.05;
    const s = 0.84 + h01(i, 61) * 0.3;
    const cy = 0.46 * s;
    const shade = (p: V3): RGB => {
      const up = Math.min(1, Math.max(0, p[1] / (cy * 2)));
      const rim = Math.min(1, Math.abs(p[2]) / 0.5);
      return grey(0.46 + 0.44 * up + 0.1 * rim + 0.06 * h01(p[0] * 9, p[1] * 7));
    };
    g.clump([x, cy, (h01(i, 62) - 0.5) * 0.12], [0.3, 0.5 * s, 0.5 * (0.9 + h01(i, 63) * 0.2)], 7.1 + i * 3.3, 0.24, shade);
  }
  return g.mesh(name, scene, { weight: 0.75, cy: 0.35 });
}

// ---------------------------------------------------------------------------
// Garden land
// ---------------------------------------------------------------------------

/**
 * A raised bed: 1 unit long (x), 1 wide (z), its top 1 above its base (y,
 * scaled to a hand or two) and its skirt running on down to -2.5 (into the
 * soil). Its top is three ridges and two furrows running along x — the ridges
 * lighter, the furrows darker — the instance colour the earth. ~30
 * triangles.
 */
export function createPlotBed(scene: Scene, name: string): Mesh {
  const g = new Build();
  // (the skirt runs well below y = 0: a bed on a slope is set on the highest
  // ground under it, and its sides go down into the soil at the low end)
  const prof: [number, number][] = [
    [-0.5, -2.5],
    [-0.44, 0.84],
    [-0.3, 1.0],
    [-0.15, 0.8],
    [0, 1.0],
    [0.15, 0.8],
    [0.3, 1.0],
    [0.44, 0.84],
    [0.5, -2.5],
  ];
  const shade = [0.74, 0.86, 1.0, 0.74, 1.0, 0.74, 1.0, 0.86, 0.74];
  g.sweep(prof, [-0.5, 0.5], (_k, i) => grey(shade[i]));
  return g.mesh(name, scene);
}

/**
 * A row of greens: eight tufts in a line 1 unit long (x), each a low
 * four-sided spire, 1 tall and 1 across (z) before scaling. Dark at the foot,
 * light at the tip; the instance colour is the crop (cabbage blue-green,
 * leek grey-green, bean dark green, a herb's grey or purple). ~32 triangles.
 */
export function createPlotRow(scene: Scene, name: string): Mesh {
  const g = new Build();
  const n = 8;
  for (let k = 0; k < n; k++) {
    const x = -0.5 + (k + 0.5) / n;
    const r = 0.5 * (0.8 + h01(k, 51) * 0.3);
    const hx = (0.5 / n) * 1.25;
    const top = g.v([x + (h01(k, 52) - 0.5) * 0.04, 0.8 + h01(k, 53) * 0.2, (h01(k, 54) - 0.5) * 0.12], grey(1));
    const base: V3[] = [
      [x - hx, 0, 0],
      [x, 0, r],
      [x + hx, 0, 0],
      [x, 0, -r],
    ];
    const ids = base.map((p) => g.v(p, grey(0.5)));
    for (let i = 0; i < 4; i++) {
      const a = base[i];
      const b = base[(i + 1) % 4];
      const out: V3 = [(a[0] + b[0]) / 2 - x, 0.4, (a[2] + b[2]) / 2];
      g.tri(ids[i], ids[(i + 1) % 4], top, out);
    }
  }
  return g.mesh(name, scene);
}

/**
 * A small pent-roofed shed — a hen house, a pigsty's shelter, a lean-to:
 * 1 wide (x), 1 deep (z, open or doored side at +z), walls rising from 0.62
 * at the back to 0.8 at the front under a thatch-coloured roof that
 * overhangs all round. Wattle-and-daub walls in the vertex colour, a dark
 * doorway on the front; the instance colour is a mild variation. ~30
 * triangles.
 */
export function createPlotShed(scene: Scene, name: string): Mesh {
  const g = new Build();
  const wall: RGB = [0.66, 0.58, 0.46];
  const foot: RGB = [0.46, 0.4, 0.32];
  const roof: RGB = [0.58, 0.49, 0.32];
  const under: RGB = [0.3, 0.25, 0.18];
  const hF = 0.8;
  const hB = 0.62;
  // front (+z) and back
  g.poly([[-0.5, 0, 0.5], [0.5, 0, 0.5], [0.5, hF, 0.5], [-0.5, hF, 0.5]], [0, 0, 1], [foot, foot, wall, wall]);
  g.poly([[-0.5, 0, -0.5], [-0.5, hB, -0.5], [0.5, hB, -0.5], [0.5, 0, -0.5]], [0, 0, -1], [foot, scale(wall, 0.88), scale(wall, 0.88), foot]);
  // the sides, sloping with the roof
  for (const s of [-0.5, 0.5]) {
    g.poly([[s, 0, -0.5], [s, 0, 0.5], [s, hF, 0.5], [s, hB, -0.5]], [s, 0, 0], [foot, foot, scale(wall, 0.92), scale(wall, 0.92)]);
  }
  // the doorway: a dark opening a hair proud of the front
  g.poly([[-0.17, 0.02, 0.504], [0.17, 0.02, 0.504], [0.17, 0.56, 0.504], [-0.17, 0.56, 0.504]], [0, 0, 1], grey(0.1));
  // the roof: a slab from the front eave down to the back, overhanging
  const o = 0.1;
  const yF = hF + 0.06;
  const yB = hB + 0.02;
  const th = 0.07;
  const A: V3 = [-0.5 - o, yF, 0.5 + o];
  const B: V3 = [0.5 + o, yF, 0.5 + o];
  const C: V3 = [0.5 + o, yB, -0.5 - o];
  const D: V3 = [-0.5 - o, yB, -0.5 - o];
  const lift = (p: V3): V3 => [p[0], p[1] + th, p[2]];
  g.poly([lift(A), lift(B), lift(C), lift(D)], [0, 1, 0.15], [roof, roof, scale(roof, 0.9), scale(roof, 0.9)]);
  g.poly([A, D, C, B], [0, -1, 0], under);
  g.poly([A, B, lift(B), lift(A)], [0, 0, 1], scale(roof, 0.7));
  g.poly([D, lift(D), lift(C), C], [0, 0, -1], scale(roof, 0.7));
  g.poly([B, C, lift(C), lift(B)], [1, 0, 0], scale(roof, 0.75));
  g.poly([A, lift(A), lift(D), D], [-1, 0, 0], scale(roof, 0.75));
  return g.mesh(name, scene);
}

/** A plain stick: a unit box standing on y = 0 (no bottom face), white in
 *  the vertex colour — the instance colour is everything: a post, a rail,
 *  a clothes line, a plank for the skeps, a sheet on the line. 10 triangles. */
export function createPlotStick(scene: Scene, name: string): Mesh {
  const g = new Build();
  g.box([-0.5, 0, -0.5], [0.5, 1, 0.5], grey(1));
  return g.mesh(name, scene);
}
