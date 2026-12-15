import type { Material, Mesh, Scene } from '@babylonjs/core';
import { Matrix, Mesh as BMesh, Quaternion, Vector3, VertexData } from '@babylonjs/core';
import { settlementKit } from '../../../render/settlementKit';
import { rngOf } from '../layout';
import { wind } from './kit';

/**
 * THE LOW GROWTH OF THE OLD PLACES AND THE LOWLAND — what the ground cover's
 * grass, bracken and heather (which only grow about the camera) cannot be:
 * the plants that stand as SHAPES from the road, each kind one thin-instanced
 * draw for the whole place, on the scene's NATURE material (the trees' and
 * bushes': leaf sprays, back-light, cloud shade, lying snow; VegSet.useMaterial),
 * smooth-shaded so they read as the same family as the hawthorn beside them:
 *
 *   gorse    a dense dark hump of spines, flecked yellow with flower from
 *            late winter to early summer (and a little all year: "when gorse
 *            is out of bloom, kissing is out of fashion")
 *   broom    taller, upright green whips, gold in May and June
 *   bramble  a low arching tangle, dark leaves, red-brown canes; the ruins'
 *            and the wood edge's thicket
 *   fern     a shuttlecock of arching fronds (the ravine's and the wood
 *            floor's); bracken-brown from November
 *
 * Every model is unit size (1 m across, 1 m high, its foot at y = 0, sunk a
 * little below); `put` scales it.
 */

export type VegKind = 'gorse' | 'broom' | 'bramble' | 'fern';

type V3 = [number, number, number];

/** A double-sided mesh from one-sided triangles. */
function twoSided(scene: Scene, name: string, pos: number[], col: number[], idx: number[]): Mesh {
  const n = pos.length / 3;
  const P = [...pos, ...pos];
  // alpha 0: foliage for the nature material (see VegSet.useMaterial)
  const C = [...col, ...col].map((v, i) => (i % 4 === 3 ? 0 : v));
  const I: number[] = [];
  for (let i = 0; i < idx.length; i += 3) I.push(idx[i], idx[i + 1], idx[i + 2]);
  for (let i = 0; i < idx.length; i += 3) I.push(idx[i] + n, idx[i + 2] + n, idx[i + 1] + n);
  const N: number[] = new Array(P.length).fill(0);
  VertexData.ComputeNormals(P, I, N);
  const m = new BMesh(name, scene);
  const vd = new VertexData();
  vd.positions = P;
  vd.normals = N;
  vd.colors = C;
  vd.indices = I;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  return m;
}

/**
 * A closed lumpy mound (an icosphere pushed about), vertex-coloured by `tone(p, r)`.
 *
 * SMOOTH, like every other bush (bug 10-30, "these bushes seem artistically different"): the
 * vertices are SHARED, so the hump shades as one rounded mass, and the normals are bent
 * toward the mound's own ellipsoid (natureTrees' softLump does the same to a crown). The
 * colour is per vertex, so a flower is a soft fleck blended into the green, not a whole
 * yellow facet. The lumps and the rough skin still break the silhouette.
 */
function mound(scene: Scene, name: string, seed: number, lumps: number, tone: (p: V3, r: () => number) => [number, number, number]): Mesh {
  // icosahedron, subdivided twice
  const t = (1 + Math.sqrt(5)) / 2;
  let verts: V3[] = [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]];
  let faces: [number, number, number][] = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]];
  verts = verts.map((v) => {
    const l = Math.hypot(v[0], v[1], v[2]);
    return [v[0] / l, v[1] / l, v[2] / l];
  });
  for (let s = 0; s < 2; s++) {
    const cache = new Map<string, number>();
    const mid = (a: number, b: number) => {
      const k = a < b ? `${a}_${b}` : `${b}_${a}`;
      const had = cache.get(k);
      if (had !== undefined) return had;
      const p = verts[a];
      const q = verts[b];
      const m: V3 = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, (p[2] + q[2]) / 2];
      const l = Math.hypot(m[0], m[1], m[2]);
      verts.push([m[0] / l, m[1] / l, m[2] / l]);
      cache.set(k, verts.length - 1);
      return verts.length - 1;
    };
    const nf: [number, number, number][] = [];
    for (const [a, b, c] of faces) {
      const ab = mid(a, b);
      const bc = mid(b, c);
      const ca = mid(c, a);
      nf.push([a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]);
    }
    faces = nf;
  }
  const r = rngOf(seed);
  // lump centres on the surface
  const L: V3[] = [];
  for (let i = 0; i < lumps; i++) {
    const a = r() * Math.PI * 2;
    const y = r() * 0.9;
    const c = Math.sqrt(1 - y * y);
    L.push([Math.cos(a) * c, y, Math.sin(a) * c]);
  }
  // the surface: lumps, and a rough skin (a gentler push in and out than the old facets had)
  const P: V3[] = verts.map((v) => {
    let k = 0.8;
    for (const c of L) {
      const d = Math.hypot(v[0] - c[0], v[1] - c[1], v[2] - c[2]);
      k += 0.26 * Math.max(0, 1 - d / 0.65);
    }
    k += (r() - 0.5) * 0.16;
    let y = v[1] * k;
    // the foot: flattened and tucked in, a little below the ground
    if (y < 0) y *= 0.25;
    return [v[0] * k * 0.5, (y + 0.06) * 0.9, v[2] * k * 0.5];
  });
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  for (const p of P) {
    pos.push(p[0], p[1], p[2]);
    const tc = tone(p, r);
    // the heart and the underside sit in the hump's own shade (natureTrees' crownShade)
    const up = Math.min(1, Math.max(0, p[1] / 0.9));
    const out = Math.min(1, Math.hypot(p[0], p[2]) / 0.5);
    const ao = 0.6 + 0.4 * Math.min(1, 0.35 + 0.5 * up + 0.3 * out);
    // alpha 0 marks foliage for the nature material (its leaf sprays and back-light); the
    // detail material ignores it (no vertex alpha)
    col.push(tc[0] * ao, tc[1] * ao, tc[2] * ao, 0);
  }
  for (const [a, b, c] of faces) {
    const cen: V3 = [(P[a][0] + P[b][0] + P[c][0]) / 3, (P[a][1] + P[b][1] + P[c][1]) / 3, (P[a][2] + P[b][2] + P[c][2]) / 3];
    wind(pos, idx, a, b, c, [cen[0], cen[1] - 0.1, cen[2]]);
  }
  const nrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, nrm);
  // bend each normal 70% toward the mound's ellipsoid: a rounded mass of shoots, not a cut gem
  const soft = 0.7;
  for (let v = 0; v < P.length; v++) {
    // (the gradient of the ellipsoid of radii 0.45 across, 0.65 up, centred 0.3 above the foot)
    const ex = P[v][0] / 0.2;
    const ey = (P[v][1] - 0.3) / 0.42;
    const ez = P[v][2] / 0.2;
    const el = Math.hypot(ex, ey, ez) || 1;
    // ComputeNormals follows the winding: keep its side
    const sgn = nrm[v * 3] * ex + nrm[v * 3 + 1] * ey + nrm[v * 3 + 2] * ez >= 0 ? 1 : -1;
    const nx = nrm[v * 3] * (1 - soft) + sgn * (ex / el) * soft;
    const ny = nrm[v * 3 + 1] * (1 - soft) + sgn * (ey / el) * soft;
    const nz = nrm[v * 3 + 2] * (1 - soft) + sgn * (ez / el) * soft;
    const l = Math.hypot(nx, ny, nz) || 1;
    nrm[v * 3] = nx / l;
    nrm[v * 3 + 1] = ny / l;
    nrm[v * 3 + 2] = nz / l;
  }
  const m = new BMesh(name, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = col;
  vd.indices = idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  return m;
}

/** How much gorse is in flower in a month (0..1), and broom. */
const gorseBloom = (m: number) => (m >= 2 && m <= 5 ? 1 : m === 1 || m === 6 ? 0.5 : 0.12);
const broomBloom = (m: number) => (m === 5 || m === 6 ? 1 : m === 4 || m === 7 ? 0.3 : 0);

function gorse(scene: Scene, month: number): Mesh {
  const bloom = gorseBloom(month);
  return mound(scene, 'wild:veg:gorse', 4401, 7, (p, r) => {
    // the spines: a dark, dull green, paler on the top that catches the light
    const top = Math.max(0, p[1]);
    const k = 0.85 + r() * 0.25 + top * 0.2;
    const g: [number, number, number] = [0.2 * k, 0.27 * k, 0.12 * k];
    // flowers on the sunny outside of the hump, thickest on its top: a fleck of gold
    // blended into the green at a vertex (it fades out over the faces about it),
    // never a whole yellow facet
    if (r() < bloom * (0.12 + top * 0.3)) {
      const f = 0.35 + r() * 0.25;
      const y: [number, number, number] = [0.82, 0.66, 0.18];
      return [g[0] + (y[0] - g[0]) * f, g[1] + (y[1] - g[1]) * f, g[2] + (y[2] - g[2]) * f];
    }
    return g;
  });
}

function bramble(scene: Scene, month: number): Mesh {
  const winter = month <= 2 || month >= 11;
  return mound(scene, 'wild:veg:bramble', 4411, 9, (_p, r) => {
    const q = r();
    if (q < 0.14) return [0.44 + r() * 0.08, 0.26, 0.2]; // the canes, red-brown
    // bramble keeps much of its leaf in winter, dulled and purpled
    if (winter) return q < 0.7 ? [0.3, 0.34, 0.2] : [0.4, 0.3, 0.24];
    const k = 0.75 + r() * 0.45;
    return [0.26 * k, 0.36 * k, 0.14 * k];
  });
}

/** Broom: a sheaf of upright green whips, unit size, gold-tipped in bloom. */
function broom(scene: Scene, month: number): Mesh {
  const r = rngOf(4421);
  const bloom = broomBloom(month);
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const whips = 40;
  for (let w = 0; w < whips; w++) {
    const a = r() * Math.PI * 2;
    const lean = 0.15 + r() * 0.35;
    const h = 0.6 + r() * 0.4;
    const fx = Math.cos(a) * 0.06 * r();
    const fz = Math.sin(a) * 0.06 * r();
    const tx = fx + Math.cos(a) * lean * 0.6;
    const tz = fz + Math.sin(a) * lean * 0.6;
    const wd = 0.07 + r() * 0.05;
    // a whip is a narrow strip, broad enough to read as a spray of twigs
    const sx = -Math.sin(a) * wd;
    const sz = Math.cos(a) * wd;
    const b = pos.length / 3;
    const segs = 3;
    for (let k = 0; k <= segs; k++) {
      const t = k / segs;
      const x = fx + (tx - fx) * t;
      const z = fz + (tz - fz) * t;
      const y = h * t;
      const ww = 0.3 + t * 0.9;
      pos.push(x - sx * ww, y, z - sz * ww, x + sx * ww, y, z + sz * ww);
      const gold = t > 0.4 && r() < bloom * 0.8;
      const c = gold ? [0.9, 0.74, 0.12] : [0.18 + r() * 0.06, 0.28 + r() * 0.08, 0.08];
      col.push(c[0], c[1], c[2], 1, c[0], c[1], c[2], 1);
    }
    for (let k = 0; k < segs; k++) {
      const i0 = b + k * 2;
      idx.push(i0, i0 + 1, i0 + 3, i0, i0 + 3, i0 + 2);
    }
  }
  return twoSided(scene, 'wild:veg:broom', pos, col, idx);
}

/** A fern: a shuttlecock of arching, tapering fronds, unit size. */
function fern(scene: Scene, month: number): Mesh {
  const r = rngOf(4431);
  const brown = month >= 11 || month <= 3;
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const fronds = 11;
  for (let f = 0; f < fronds; f++) {
    const a = (f / fronds) * Math.PI * 2 + r() * 0.4;
    const len = 0.5 + r() * 0.2;
    const rise = 0.55 + r() * 0.3;
    const ca = Math.cos(a);
    const sa = Math.sin(a);
    const segs = 5;
    const b = pos.length / 3;
    for (let k = 0; k <= segs; k++) {
      const t = k / segs;
      // up out of the crown, arching over and down toward its tip
      const d = len * t;
      const y = rise * Math.sin(t * Math.PI * 0.62) * (1 - t * 0.35);
      const w = 0.11 * Math.sin(Math.PI * Math.min(1, t * 1.15 + 0.05));
      const cx = ca * d;
      const cz = sa * d;
      // the pinnae fan sideways, a little cupped
      pos.push(cx + sa * w, y - w * 0.25, cz - ca * w, cx, y + 0.01, cz, cx - sa * w, y - w * 0.25, cz + ca * w);
      const g = 0.8 + r() * 0.35;
      const c = brown ? [0.42 * g, 0.26 * g, 0.12 * g] : [0.2 * g, 0.36 * g, 0.1 * g];
      for (let q = 0; q < 3; q++) col.push(c[0], c[1], c[2], 1);
    }
    for (let k = 0; k < segs; k++) {
      const i0 = b + k * 3;
      idx.push(i0, i0 + 1, i0 + 4, i0, i0 + 4, i0 + 3, i0 + 1, i0 + 2, i0 + 5, i0 + 1, i0 + 5, i0 + 4);
    }
  }
  return twoSided(scene, 'wild:veg:fern', pos, col, idx);
}

export class VegSet {
  private readonly src = new Map<VegKind, { mesh: Mesh; mats: number[] }>();
  private dirty = false;
  private readonly r = rngOf(4441);
  /** The material the plants are drawn with: the scene's nature (tree) material once the
   *  scene hands it over, so a gorse hump is lit, dappled, back-lit, snowed on and
   *  cloud-shaded exactly as the hawthorn beside it is (bug 10-30); the kit's detail
   *  material only until then. */
  private mat: Material | null = null;

  constructor(
    private readonly scene: Scene,
    private readonly month: number,
  ) {}

  /** Draw every plant (those already made and those to come) with `mat` (the nature material). */
  useMaterial(mat: Material): void {
    this.mat = mat;
    for (const s of this.src.values()) s.mesh.material = mat;
  }

  private source(k: VegKind) {
    let s = this.src.get(k);
    if (!s) {
      const m = k === 'gorse' ? gorse(this.scene, this.month) : k === 'broom' ? broom(this.scene, this.month) : k === 'bramble' ? bramble(this.scene, this.month) : fern(this.scene, this.month);
      m.material = this.mat ?? settlementKit(this.scene).detailMat;
      m.setEnabled(false);
      s = { mesh: m, mats: [] };
      this.src.set(k, s);
    }
    return s;
  }

  /** A plant of kind `k`, `w` across and `h` high, its foot at (x, y, z), turned `yaw`. */
  put(k: VegKind, x: number, y: number, z: number, w: number, h: number, yaw?: number): void {
    const s = this.source(k);
    const r = this.r;
    // a bramble is a low sprawl, never a ball (bench S3 r2)
    if (k === 'bramble') h *= 0.65;
    const ta = r() * Math.PI * 2;
    const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.12).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw ?? r() * Math.PI * 2));
    Matrix.Compose(new Vector3(w * (0.9 + r() * 0.2), h, w * (0.9 + r() * 0.2)), q, new Vector3(x, y, z)).copyToArray(s.mats, s.mats.length);
    this.dirty = true;
  }

  count(): number {
    let n = 0;
    for (const s of this.src.values()) n += s.mats.length / 16;
    return n;
  }

  commit(): void {
    if (!this.dirty) return;
    this.dirty = false;
    for (const s of this.src.values()) {
      if (!s.mats.length) continue;
      s.mesh.setEnabled(true);
      s.mesh.thinInstanceSetBuffer('matrix', new Float32Array(s.mats), 16, true);
      s.mesh.thinInstanceRefreshBoundingInfo(false);
    }
  }

  meshes(): Mesh[] {
    return [...this.src.values()].map((s) => s.mesh);
  }

  /** The humps cast (gorse, bramble, broom); a fern's fronds do not. */
  casters(): Mesh[] {
    return [...this.src.entries()].filter(([k, s]) => k !== 'fern' && s.mats.length).map(([, s]) => s.mesh);
  }

  dispose(): void {
    for (const s of this.src.values()) s.mesh.dispose();
  }
}
