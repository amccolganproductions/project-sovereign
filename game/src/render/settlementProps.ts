import { Mesh, Scene, VertexData } from '@babylonjs/core';

/**
 * Unit meshes for the settlement's dressing — trees, bushes, hurdles,
 * woodpiles, barrels, carts, haystacks and the market's stalls. Each is ONE
 * thin-instanced source (settlementDressing.ts), vertex-coloured and
 * textureless, drawn with the kit's detail material.
 *
 * Vertex budget: a source that also takes a per-instance colour binds
 * position, normal, colour, the four matrix columns and the instance colour
 * — eight buffers, WebGPU's limit exactly. Nothing here may bind a UV (no
 * texture reads them) and nothing may add a ninth buffer.
 *
 * Shading is baked where the eye needs it at 60 m: a crown darkens toward
 * its underside and its heart, a haystack toward its foot, a barrel at its
 * hoops. Triangle counts are kept small on purpose — a town plants a few
 * hundred trees, and every one of them is also drawn into each shadow
 * cascade.
 *
 * Winding: every triangle is emitted front-facing toward the outward
 * direction the caller names (measured against Babylon's stock box once,
 * exactly as settlementMeshes.ts does), then normals are computed — smooth
 * where vertices are shared (a crown's lobes), faceted where they are not.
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
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const smooth01 = (a: number, b: number, x: number) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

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
  /** A flat quad or polygon of fresh vertices (faceted), facing `out`. */
  poly(pts: V3[], out: V3, c: RGB | RGB[]): void {
    const ids = pts.map((p, i) => this.v(p, Array.isArray(c[0]) ? (c as RGB[])[i] : (c as RGB)));
    for (let i = 1; i + 1 < ids.length; i++) this.tri(ids[0], ids[i], ids[i + 1], out);
  }
  /** Both faces of a polygon (cloth): the underside a shade darker. */
  poly2(pts: V3[], up: V3, c: RGB, under = 0.72): void {
    this.poly(pts, up, c);
    this.poly(pts, [-up[0], -up[1], -up[2]], [c[0] * under, c[1] * under, c[2] * under]);
  }
  /** An axis-aligned box; `faces` skips the bottom unless asked. */
  box(min: V3, max: V3, c: RGB, bottom = false): void {
    const [x0, y0, z0] = min;
    const [x1, y1, z1] = max;
    const cs: RGB = [c[0] * 0.92, c[1] * 0.92, c[2] * 0.92];
    this.poly([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], cs);
    this.poly([[x0, y0, z0], [x0, y1, z0], [x1, y1, z0], [x1, y0, z0]], [0, 0, -1], cs);
    this.poly([[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], [1, 0, 0], cs);
    this.poly([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], cs);
    this.poly([[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0]], [0, 1, 0], c);
    if (bottom) this.poly([[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], [0, -1, 0], cs);
  }
  /** A box between two points with a square section (a post, a shaft). */
  beam(a: V3, b: V3, t: number, c: RGB): void {
    const d = norm(sub(b, a));
    const ref: V3 = Math.abs(d[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0];
    const u = norm(cross(d, ref));
    const w = norm(cross(d, u));
    const hs = t / 2;
    const corner = (p: V3, su: number, sw: number): V3 => [
      p[0] + (u[0] * su + w[0] * sw) * hs,
      p[1] + (u[1] * su + w[1] * sw) * hs,
      p[2] + (u[2] * su + w[2] * sw) * hs,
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
      this.poly([corner(a, su0, sw0), corner(a, su1, sw1), corner(b, su1, sw1), corner(b, su0, sw0)], out, c);
    }
    this.poly([corner(b, 1, 1), corner(b, -1, 1), corner(b, -1, -1), corner(b, 1, -1)], d, c);
  }
  /**
   * A lathe round the Y axis from a (radius, y, colour) profile, bottom to
   * top, `seg` sides. Smooth round the circumference; `crease` duplicates
   * each ring so bands can take hard colour edges (a barrel's hoops).
   */
  lathe(prof: [number, number, RGB][], seg: number, cx = 0, cz = 0, crease = false, phase = 0): void {
    const rings: number[][] = [];
    const ringPos = (r: number, y: number, i: number): V3 => {
      const a = ((i + phase) / seg) * Math.PI * 2;
      return [cx + Math.cos(a) * r, y, cz + Math.sin(a) * r];
    };
    for (let k = 0; k < prof.length; k++) {
      const [r, y, c] = prof[k];
      const ring: number[] = [];
      for (let i = 0; i < seg; i++) ring.push(this.v(ringPos(r, y, i), c));
      rings.push(ring);
    }
    for (let k = 0; k + 1 < prof.length; k++) {
      let lo = rings[k];
      const hi = rings[k + 1];
      if (crease && k > 0) {
        // fresh vertices at the band's foot, carrying the band's own colour
        const [r, y] = prof[k];
        lo = [];
        for (let i = 0; i < seg; i++) lo.push(this.v(ringPos(r, y, i), prof[k + 1][2]));
      }
      for (let i = 0; i < seg; i++) {
        const j = (i + 1) % seg;
        const a = (((i + 0.5 + phase) / seg) * Math.PI * 2);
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
  /** A cap (disc fan) at the top of a ring of fresh vertices. */
  disc(cx: number, y: number, cz: number, r: number, seg: number, up: boolean, c: RGB): void {
    const mid = this.v([cx, y, cz], c);
    const ring: number[] = [];
    for (let i = 0; i < seg; i++) {
      const a = (i / seg) * Math.PI * 2;
      ring.push(this.v([cx + Math.cos(a) * r, y, cz + Math.sin(a) * r], c));
    }
    for (let i = 0; i < seg; i++) this.tri(mid, ring[i], ring[(i + 1) % seg], [0, up ? 1 : -1, 0]);
  }
  /**
   * A lumpy blob: an icosphere (subdivided `sub` times) at `c`, radius r,
   * its vertices pushed in and out by a smooth hash so it reads as foliage,
   * coloured by `shade(localPoint)`. Smooth-shaded (shared vertices).
   */
  blob(c: V3, r: number, subdiv: number, seed: number, lump: number, shade: (p: V3) => RGB, squash = 1): void {
    const t = (1 + Math.sqrt(5)) / 2;
    const verts: V3[] = [
      [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0],
      [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
      [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
    ].map((p) => norm(p as V3));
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
      const n = h01(d[0] * 3.1 + seed, d[1] * 2.7 + d[2] * 1.9 + seed * 0.37);
      const n2 = h01(Math.round(d[0] * 2) + seed, Math.round(d[2] * 2) + Math.round(d[1] * 2) * 5.3);
      const k = r * (1 + lump * (n * 0.6 + n2 * 0.4 - 0.5) * 2);
      const p: V3 = [c[0] + d[0] * k, c[1] + d[1] * k * squash, c[2] + d[2] * k];
      return this.v(p, shade([d[0] * k, d[1] * k * squash, d[2] * k]));
    });
    for (const [a, b, cc] of faces) {
      const o = norm([
        verts[a][0] + verts[b][0] + verts[cc][0],
        verts[a][1] + verts[b][1] + verts[cc][1],
        verts[a][2] + verts[b][2] + verts[cc][2],
      ]);
      this.tri(ids[a], ids[b], ids[cc], o);
    }
  }

  /**
   * `sphere` bends every normal toward the direction from a centre — the
   * foliage trick: a cloud of clumps then shades as ONE soft mass (lit side,
   * shade side) instead of a heap of facets, while its silhouette stays
   * lumpy. `weight` is how far toward the spherical normal (0..1).
   */
  mesh(name: string, scene: Scene, sphere?: { c: V3; weight: number; squash?: number }): Mesh {
    const d = this.data(sphere);
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = d.positions;
    vd.indices = d.indices;
    vd.colors = d.colors;
    vd.normals = d.normals;
    vd.applyToMesh(m);
    m.isPickable = false;
    return m;
  }

  /** The same geometry as plain arrays — no scene needed (see `PropData`). */
  data(sphere?: { c: V3; weight: number; squash?: number }): PropData {
    const normals: number[] = [];
    VertexData.ComputeNormals(this.pos, this.idx, normals);
    if (sphere) {
      const sq = sphere.squash ?? 1;
      for (let i = 0; i < normals.length; i += 3) {
        const d = norm([this.pos[i] - sphere.c[0], (this.pos[i + 1] - sphere.c[1]) / sq, this.pos[i + 2] - sphere.c[2]]);
        const w = sphere.weight;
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
    return { positions: this.pos, colors: this.col, indices: this.idx, normals };
  }
}

/**
 * A unit mesh as plain arrays, for a consumer that merges it into geometry of
 * its own and wants no Mesh in between (the wild scene's trees, built as prop
 * geometry in tiers/interiorProps via render/wildProps). Positions, normals
 * and RGBA colours in the mesh's own units; the colours are the GREYS the
 * kit's instance tint multiplies.
 */
export interface PropData {
  positions: number[];
  colors: number[];
  indices: number[];
  normals: number[];
}

const grey = (k: number): RGB => [k, k, k];

// ---------------------------------------------------------------------------
// Trees and bushes
// ---------------------------------------------------------------------------

/** Foliage shade for a lobe centred at `base`: dark at the heart and the
 *  underside, lit on top and at the rim. A GREY — the instance colour
 *  carries the green. */
const leafShade = (base: V3, top: number) => (p: V3): RGB => {
  const y = base[1] + p[1];
  const up = smooth01(0, top, y);
  const rim = Math.min(1, Math.hypot(base[0] + p[0], base[2] + p[2]) / 1.0);
  const out = Math.max(0, (p[0] * base[0] + p[2] * base[2] + p[1] * (base[1] - top * 0.45)) / (Math.hypot(...p) * Math.hypot(base[0], base[1] - top * 0.45, base[2]) + 1e-6));
  return grey(0.42 + 0.46 * up + 0.08 * rim + 0.14 * out);
};

/**
 * A broadleaf crown: a cloud of seven foliage clumps (a heart and six round
 * it at staggered heights), about 2 units across and 1.85 tall with its base
 * at y = 0. ~140 triangles. Its shadow is cast by createCrownShadow, not by
 * this: seven clumps in every cascade was most of a town's triangle bill.
 */
export function createCrown(scene: Scene, name: string): Mesh {
  return crownBuild().mesh(name, scene, CROWN_SPHERE);
}

function crownBuild(): Build {
  const g = new Build();
  const lobes: [V3, number][] = [
    [[0, 0.95, 0], 0.62],
    [[0.55, 0.72, 0.2], 0.46],
    [[-0.5, 0.78, 0.32], 0.48],
    [[-0.15, 0.7, -0.58], 0.46],
    [[0.42, 0.8, -0.42], 0.44],
    [[0.2, 1.38, 0.18], 0.44],
    [[-0.3, 1.32, -0.2], 0.42],
  ];
  lobes.forEach(([c, r], i) => g.blob(c, r, 0, 3.3 + i * 2.9, 0.2, leafShade(c, 1.8)));
  return g;
}
const CROWN_SPHERE = { c: [0, 0.95, 0] as V3, weight: 0.72, squash: 0.85 };

/** The crown as plain arrays (see `PropData`): the wild scene's broadleaf. */
export function crownData(): PropData {
  return crownBuild().data(CROWN_SPHERE);
}

/** A bush: three clumps, low and wide, 1 unit across. ~60 triangles. */
export function createBush(scene: Scene, name: string): Mesh {
  return bushBuild().mesh(name, scene, BUSH_SPHERE);
}

function bushBuild(): Build {
  const g = new Build();
  const lobes: [V3, number][] = [
    [[0, 0.3, 0], 0.42],
    [[0.34, 0.24, 0.12], 0.32],
    [[-0.3, 0.26, -0.14], 0.33],
  ];
  lobes.forEach(([c, r], i) => g.blob(c, r, 0, 9.1 + i * 4.3, 0.2, leafShade(c, 0.7)));
  return g;
}
const BUSH_SPHERE = { c: [0, 0.1, 0] as V3, weight: 0.65, squash: 0.6 };

/** The bush as plain arrays (see `PropData`): the wild scene's scrub. */
export function bushData(): PropData {
  return bushBuild().data(BUSH_SPHERE);
}

/**
 * The crown's SHADOW CASTER: one 20-triangle blob inside the crown's cloud.
 * It never draws in the main view (settlementDressing gives it a layer mask
 * the camera does not have — a shadow generator with an explicit render list
 * ignores layer masks); it only fills the shadow map, where a crown is a
 * soft blot at 0.5-1 m a texel and the clumps would be wasted.
 */
export function createCrownShadow(scene: Scene, name: string): Mesh {
  const g = new Build();
  g.blob([0, 0.98, 0], 0.8, 0, 5.5, 0.08, () => grey(1), 0.95);
  return g.mesh(name, scene);
}

/** A conifer: four stacked tiers with ragged, drooping rims, 1 unit tall
 *  from y = 0, radius ~0.34 at the foot. Grey shade; ~64 triangles. */
export function createConifer(scene: Scene, name: string): Mesh {
  return coniferBuild().mesh(name, scene);
}

/** The conifer as plain arrays (see `PropData`): the wild scene's spruce. */
export function coniferData(): PropData {
  return coniferBuild().data();
}

function coniferBuild(): Build {
  const g = new Build();
  const tiers = 4;
  const seg = 8;
  for (let t = 0; t < tiers; t++) {
    const f = t / tiers;
    const y0 = 0.12 + f * 0.66;
    const r = lerp(0.36, 0.16, f);
    const apex = y0 + lerp(0.36, 0.3, f) + (t === tiers - 1 ? 0.12 : 0);
    const top = g.v([0, apex, 0], grey(0.95));
    const ring: number[] = [];
    for (let i = 0; i < seg; i++) {
      const a = ((i + t * 0.5) / seg) * Math.PI * 2;
      const rr = r * (i % 2 ? 0.82 : 1.0);
      const droop = i % 2 ? 0.02 : -0.03;
      ring.push(g.v([Math.cos(a) * rr, y0 + droop, Math.sin(a) * rr], grey(0.5 + 0.1 * f)));
    }
    for (let i = 0; i < seg; i++) {
      const a = ((i + 0.5 + t * 0.5) / seg) * Math.PI * 2;
      g.tri(ring[i], ring[(i + 1) % seg], top, [Math.cos(a), 0.6, Math.sin(a)]);
    }
  }
  return g;
}

/** A tapered six-sided trunk, 1 unit tall, radius 0.5 at the foot. Bark
 *  brown in the vertex colour (no instance colour). 12 triangles. */
export function createTrunk(scene: Scene, name: string): Mesh {
  return trunkBuild().mesh(name, scene);
}

function trunkBuild(): Build {
  const g = new Build();
  g.lathe([[0.5, -0.05, [0.3, 0.23, 0.17]], [0.34, 1, [0.38, 0.3, 0.22]]], 6);
  return g;
}

/** The trunk as plain arrays (see `PropData`): bark brown in the colours. */
export function trunkData(): PropData {
  return trunkBuild().data();
}

// ---------------------------------------------------------------------------
// Yard and field props
// ---------------------------------------------------------------------------

const WITHY: RGB = [0.5, 0.39, 0.26];
const STAKE: RGB = [0.36, 0.27, 0.19];

/**
 * A wattle hurdle: three stakes and five woven courses, the courses bowing
 * in and out between the stakes the way withies do. 1 unit long (x), 1 unit
 * tall from y = 0, a few cm thick. Faces both ways; ~90 triangles.
 */
export function createHurdle(scene: Scene, name: string): Mesh {
  const g = new Build();
  const stakes = [-0.47, 0, 0.47];
  for (const x of stakes) g.box([x - 0.022, 0, -0.022], [x + 0.022, 1.06, 0.022], STAKE);
  const courses = 5;
  for (let c = 0; c < courses; c++) {
    const y0 = 0.08 + (c / courses) * 0.9;
    const y1 = y0 + 0.9 / courses - 0.012;
    for (let s = 0; s < 2; s++) {
      const x0 = stakes[s] - (s === 0 ? 0.03 : 0);
      const x1 = stakes[s + 1] + (s === 1 ? 0.03 : 0);
      const z = (c + s) % 2 ? 0.028 : -0.028;
      const k = 0.9 + h01(c, s) * 0.2;
      const col: RGB = [WITHY[0] * k, WITHY[1] * k, WITHY[2] * k];
      g.poly([[x0, y0, z + 0.02], [x1, y0, z + 0.02], [x1, y1, z + 0.02], [x0, y1, z + 0.02]], [0, 0, 1], col);
      g.poly([[x0, y0, z - 0.02], [x0, y1, z - 0.02], [x1, y1, z - 0.02], [x1, y0, z - 0.02]], [0, 0, -1], [col[0] * 0.85, col[1] * 0.85, col[2] * 0.85]);
      g.poly([[x0, y1, z - 0.02], [x0, y1, z + 0.02], [x1, y1, z + 0.02], [x1, y1, z - 0.02]], [0, 1, 0], col);
    }
  }
  return g.mesh(name, scene);
}

/**
 * A woodpile: split logs stacked against a wall, 1 unit long (x), 1 tall
 * (y from 0), 1 deep (z, the wall at -z). Cut ends pale, bark dark. ~170
 * triangles.
 */
export function createWoodpile(scene: Scene, name: string): Mesh {
  return woodpileBuild().mesh(name, scene);
}

/** The woodpile as plain arrays (see `PropData`): the wild scene's timber. */
export function woodpileData(): PropData {
  return woodpileBuild().data();
}

function woodpileBuild(): Build {
  const g = new Build();
  const rows = [4, 4, 3];
  const r = 0.13;
  const bark: RGB = [0.33, 0.25, 0.18];
  for (let row = 0; row < rows.length; row++) {
    const n = rows[row];
    const y = r + row * r * 1.72;
    for (let i = 0; i < n; i++) {
      const z = -0.5 + r + ((i + (row % 2) * 0.5) / 4) * 0.96 + (h01(row, i) - 0.5) * 0.03;
      if (z + r > 0.5) continue;
      const len = 0.96 + h01(i, row + 3) * 0.08;
      const x0 = -len / 2;
      const x1 = len / 2;
      const seg = 5;
      const ring = (x: number): V3[] => Array.from({ length: seg }, (_, k) => {
        const a = (k / seg) * Math.PI * 2 + row;
        return [x, y + Math.sin(a) * r, z + Math.cos(a) * r] as V3;
      });
      const A = ring(x0);
      const B = ring(x1);
      const bk = 0.85 + h01(row * 7, i) * 0.3;
      for (let k = 0; k < seg; k++) {
        const k2 = (k + 1) % seg;
        const a = ((k + 0.5) / seg) * Math.PI * 2 + row;
        g.poly([A[k], A[k2], B[k2], B[k]], [0, Math.sin(a), Math.cos(a)], [bark[0] * bk, bark[1] * bk, bark[2] * bk]);
      }
      const end: RGB = [0.72 * bk, 0.6 * bk, 0.43 * bk];
      g.poly(B, [1, 0, 0], end);
      g.poly(A, [-1, 0, 0], end);
    }
  }
  return g;
}

/** A barrel: staves bulging to the waist, two dark hoops each end, a lid.
 *  Unit height from y = 0, radius 0.5 at the bilge. ~90 triangles. */
export function createBarrel(scene: Scene, name: string): Mesh {
  const g = new Build();
  const oak: RGB = [0.46, 0.33, 0.21];
  const hoop: RGB = [0.2, 0.19, 0.18];
  g.lathe([
    [0.41, 0.0, oak],
    [0.43, 0.08, hoop],
    [0.45, 0.16, oak],
    [0.5, 0.5, oak],
    [0.45, 0.84, oak],
    [0.43, 0.92, hoop],
    [0.41, 1.0, oak],
  ], 10, 0, 0, true);
  g.disc(0, 0.985, 0, 0.405, 10, true, [0.38, 0.27, 0.18]);
  return g.mesh(name, scene);
}

/**
 * A two-wheeled cart, shafts down on the ground in front: 3.2 units long
 * overall (x, the shafts toward +x), bed 1.9 x 1.2, wheels 1.1 across.
 * Base at y = 0. ~200 triangles. `hitched` (the road's carriage, on-foot P3.9): the shafts
 * rise to a horse's flanks instead of resting on the ground.
 */
export function createCart(scene: Scene, name: string, hitched = false): Mesh {
  const g = new Build();
  const wood: RGB = [0.5, 0.38, 0.26];
  const dark: RGB = [0.3, 0.23, 0.17];
  // bed and its side boards
  g.box([-1.05, 0.62, -0.6], [0.85, 0.7, 0.6], wood, true);
  for (const s of [-1, 1]) g.box([-1.05, 0.7, s * 0.6 - 0.035], [0.85, 1.02, s * 0.6 + 0.035], [wood[0] * 0.95, wood[1] * 0.95, wood[2] * 0.95]);
  g.box([-1.08, 0.7, -0.6], [-1.02, 0.98, 0.6], wood);
  g.box([0.82, 0.7, -0.6], [0.88, 0.9, 0.6], wood);
  // axle and wheels
  g.beam([-0.1, 0.55, -0.78], [-0.1, 0.55, 0.78], 0.09, dark);
  for (const s of [-1, 1]) {
    const z = s * 0.74;
    const seg = 10;
    const R = 0.55;
    const rim: V3[] = [];
    const rimIn: V3[] = [];
    for (let k = 0; k < seg; k++) {
      const a = (k / seg) * Math.PI * 2;
      rim.push([-0.1 + Math.cos(a) * R, 0.55 + Math.sin(a) * R, z]);
      rimIn.push([-0.1 + Math.cos(a) * (R - 0.09), 0.55 + Math.sin(a) * (R - 0.09), z]);
    }
    for (let k = 0; k < seg; k++) {
      const k2 = (k + 1) % seg;
      const a = ((k + 0.5) / seg) * Math.PI * 2;
      const out: V3 = [Math.cos(a), Math.sin(a), 0];
      const dz: V3 = [0, 0, 0.05];
      const o = (p: V3, sgn: number): V3 => [p[0], p[1], p[2] + dz[2] * sgn];
      g.poly([o(rim[k], -1), o(rim[k2], -1), o(rim[k2], 1), o(rim[k], 1)], out, dark);
      for (const sg of [-1, 1]) {
        g.poly([o(rim[k], sg), o(rim[k2], sg), o(rimIn[k2], sg), o(rimIn[k], sg)], [0, 0, sg], wood);
      }
    }
    for (let k = 0; k < 5; k++) {
      const a = (k / 5) * Math.PI * 2 + 0.3;
      g.beam([-0.1, 0.55, z], [-0.1 + Math.cos(a) * (R - 0.08), 0.55 + Math.sin(a) * (R - 0.08), z], 0.05, wood);
    }
  }
  // shafts, resting on the ground
  for (const s of [-1, 1]) g.beam([0.6, 0.64, s * 0.42], [2.15, hitched ? 0.95 : 0.06, s * 0.5], 0.08, dark);
  return g.mesh(name, scene);
}

/** A haystack: a domed rick on a slightly spread foot. Unit radius, ~1.45
 *  tall from y = 0. Grey-gold shade (instance tint). ~110 triangles. */
export function createHaystack(scene: Scene, name: string): Mesh {
  const g = new Build();
  const s = (k: number): RGB => [k, k * 0.97, k * 0.9];
  // a round rick: straight-sided stack, a slight swell under the eave of
  // its thatched cap, the cap a steep cone
  g.lathe([
    [0.96, 0.0, s(0.55)],
    [1.0, 0.25, s(0.72)],
    [1.04, 0.72, s(0.86)],
    [1.08, 0.86, s(0.8)],
    [0.62, 1.2, s(0.95)],
    [0.0, 1.52, s(1.0)],
  ], 12);
  return g.mesh(name, scene);
}

// ---------------------------------------------------------------------------
// Market
// ---------------------------------------------------------------------------

/**
 * A market stall's frame: four posts (the back pair taller, so the awning
 * sheds to the front), a counter across the front with a skirt board, a low
 * shelf behind. Local frame: customers on +z, x across, base at y = 0.
 * ~130 triangles.
 */
export function createStallFrame(scene: Scene, name: string): Mesh {
  const g = new Build();
  const post: RGB = [0.36, 0.27, 0.19];
  const board: RGB = [0.55, 0.43, 0.3];
  for (const [x, z, h] of [[-1.08, 0.86, 2.2], [1.08, 0.86, 2.2], [-1.08, -0.86, 2.45], [1.08, -0.86, 2.45]] as const) {
    g.box([x - 0.05, 0, z - 0.05], [x + 0.05, h, z + 0.05], post);
  }
  g.box([-1.03, 0.82, 0.3], [1.03, 0.9, 0.92], board);
  g.box([-1.03, 0.08, 0.86], [1.03, 0.82, 0.9], [board[0] * 0.85, board[1] * 0.85, board[2] * 0.85]);
  g.box([-0.95, 0.42, -0.84], [0.95, 0.5, -0.4], board);
  g.box([-1.08, 2.14, 0.82], [1.08, 2.22, 0.9], post);
  g.box([-1.08, 2.39, -0.9], [1.08, 2.47, -0.82], post);
  return g.mesh(name, scene);
}

/**
 * The stall's awning: a cloth sloping from the back beam down to the
 * front, sagging between the posts, in broad stripes of two shades of its
 * one colour (the instance tint), with a scalloped valance along the front.
 * Both faces are built — the underside darker — so it needs no two-sided
 * material. ~220 triangles.
 */
export function createAwning(scene: Scene, name: string): Mesh {
  const g = new Build();
  const x0 = -1.3;
  const x1 = 1.3;
  const z0 = -0.98;
  const z1 = 1.12;
  const stripes = 6;
  const nz = 4;
  const yAt = (x: number, z: number) => {
    const t = (z - z0) / (z1 - z0);
    const base = lerp(2.5, 2.2, t);
    const sagX = Math.sin(((x - x0) / (x1 - x0)) * Math.PI) * 0.09;
    const sagZ = Math.sin(t * Math.PI) * 0.05;
    return base - sagX * (0.4 + 0.6 * t) - sagZ;
  };
  for (let s = 0; s < stripes; s++) {
    const xa = lerp(x0, x1, s / stripes);
    const xb = lerp(x0, x1, (s + 1) / stripes);
    const c = grey(s % 2 ? 1.0 : 0.66);
    for (let k = 0; k < nz; k++) {
      const za = lerp(z0, z1, k / nz);
      const zb = lerp(z0, z1, (k + 1) / nz);
      for (const [xs, xe] of [[xa, (xa + xb) / 2], [(xa + xb) / 2, xb]] as const) {
        const p: V3[] = [[xs, yAt(xs, za), za], [xe, yAt(xe, za), za], [xe, yAt(xe, zb), zb], [xs, yAt(xs, zb), zb]];
        g.poly2(p, [0, 1, 0.3], c);
      }
    }
    // valance: a scallop hanging from the front edge
    const xm = (xa + xb) / 2;
    const yTop = (x: number) => yAt(x, z1);
    const drop = 0.24;
    const val: V3[] = [[xa, yTop(xa), z1], [xb, yTop(xb), z1], [xb, yTop(xb) - drop * 0.55, z1], [xm, yTop(xm) - drop, z1], [xa, yTop(xa) - drop * 0.55, z1]];
    g.poly2(val, [0, 0, 1], c, 0.78);
  }
  return g.mesh(name, scene);
}

/** A heap of produce (apples, cabbages, onions, loaves), or one cabbage in
 *  a garden row: a low dome, darker at its foot; the instance tint colours
 *  it. Unit radius, ~0.74 tall. ~70 triangles. */
export function createProduce(scene: Scene, name: string): Mesh {
  const g = new Build();
  g.lathe([[1.0, 0.0, grey(0.6)], [0.86, 0.38, grey(0.9)], [0.46, 0.64, grey(1)], [0, 0.74, grey(0.95)]], 7);
  return g.mesh(name, scene);
}
