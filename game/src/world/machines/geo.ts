import type { Material, Scene } from '@babylonjs/core';
import { Color3, DynamicTexture, Mesh, StandardMaterial, Texture, VertexData } from '@babylonjs/core';
import { HOUSE_AMBIENT } from '../../render/palette';
import { frontWinding } from '../../render/settlementMeshes';
import { selfHealMips } from '../../render/textureHeal';

/**
 * Geometry and materials for a mill's machinery (world/machines): faces
 * merged into one vertex-coloured mesh per part, with UVs in METRES along the
 * grain, so one small greyscale grain texture reads as oak on a shaft eight
 * metres long and on a cog a hand across alike.
 */

export type V3 = [number, number, number];
export type RGB = readonly [number, number, number];

export const add = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const mul = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a: V3, b: V3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const len = (a: V3): number => Math.hypot(a[0], a[1], a[2]);
export const norm = (a: V3): V3 => {
  const l = len(a) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
/** A unit vector square to `a`. */
export const perp = (a: V3): V3 => norm(Math.abs(a[1]) < 0.9 ? cross(a, [0, 1, 0]) : cross(a, [1, 0, 0]));

/** Deterministic 0..1 hash of two integers and a seed. */
export function hash3(a: number, b: number, s: number): number {
  let h = Math.imul(a | 0, 374761393) ^ Math.imul(b | 0, 668265263) ^ Math.imul(s | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

export class PartGeo {
  readonly pos: number[] = [];
  readonly nrm: number[] = [];
  readonly col: number[] = [];
  readonly uv: number[] = [];
  readonly idx: number[] = [];
  private readonly w = frontWinding();

  get empty(): boolean {
    return this.idx.length === 0;
  }

  /** A flat quad (4 points in order round it), its outward normal `n`, UVs per corner. */
  quad(q: V3[], n: V3, col: RGB | readonly number[], uvs: [number, number][], shade: number[] = [1, 1, 1, 1]): void {
    const b0 = this.pos.length / 3;
    for (let i = 0; i < 4; i++) {
      const p = q[i];
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0], n[1], n[2]);
      const k = shade[i];
      this.col.push(col[0] * k, col[1] * k, col[2] * k, 1);
      this.uv.push(uvs[i][0], uvs[i][1]);
    }
    const e1 = sub(q[1], q[0]);
    const e2 = sub(q[2], q[0]);
    const s = dot(cross(e1, e2), n) * this.w >= 0;
    if (s) this.idx.push(b0, b0 + 1, b0 + 2, b0, b0 + 2, b0 + 3);
    else this.idx.push(b0, b0 + 2, b0 + 1, b0, b0 + 3, b0 + 2);
  }

  /**
   * A box at `c` with unit axes a, b (and c3 = a x b), full sizes sa, sb, sc.
   * The grain (u) runs along `a`; v across. `ends` darkens the two end faces (end grain).
   */
  box(c: V3, a: V3, b: V3, sa: number, sb: number, sc: number, col: RGB, ends = 0.78): void {
    const n3 = cross(a, b);
    const A = mul(a, sa / 2);
    const B = mul(b, sb / 2);
    const C = mul(n3, sc / 2);
    const P = (i: number, j: number, k: number): V3 => [
      c[0] + A[0] * i + B[0] * j + C[0] * k,
      c[1] + A[1] * i + B[1] * j + C[1] * k,
      c[2] + A[2] * i + B[2] * j + C[2] * k,
    ];
    const u = sa;
    // faces along the grain: u = metres along a
    this.quad([P(-1, 1, -1), P(1, 1, -1), P(1, 1, 1), P(-1, 1, 1)], b, col, [[0, 0], [u, 0], [u, sc], [0, sc]]);
    this.quad([P(-1, -1, -1), P(-1, -1, 1), P(1, -1, 1), P(1, -1, -1)], mul(b, -1), col, [[0, 0], [0, sc], [u, sc], [u, 0]], [0.86, 0.86, 0.86, 0.86]);
    this.quad([P(-1, -1, 1), P(1, -1, 1), P(1, 1, 1), P(-1, 1, 1)], n3, col, [[0, 0], [u, 0], [u, sb], [0, sb]], [0.94, 0.94, 0.94, 0.94]);
    this.quad([P(-1, -1, -1), P(-1, 1, -1), P(1, 1, -1), P(1, -1, -1)], mul(n3, -1), col, [[0, 0], [0, sb], [u, sb], [u, 0]], [0.9, 0.9, 0.9, 0.9]);
    // the end grain
    this.quad([P(1, -1, -1), P(1, 1, -1), P(1, 1, 1), P(1, -1, 1)], a, col, [[0, 0], [0.05, 0], [0.05, 0.05], [0, 0.05]], [ends, ends, ends, ends]);
    this.quad([P(-1, -1, -1), P(-1, -1, 1), P(-1, 1, 1), P(-1, 1, -1)], mul(a, -1), col, [[0, 0], [0, 0.05], [0.05, 0.05], [0.05, 0]], [ends, ends, ends, ends]);
  }

  /** A bar from p to q, t1 x t2 in section, its first section axis near `hint`. */
  bar(p: V3, q: V3, t1: number, t2: number, hint: V3, col: RGB): void {
    const d = sub(q, p);
    const l = len(d);
    if (l < 1e-4) return;
    const a = mul(d, 1 / l);
    let b = sub(hint, mul(a, dot(hint, a)));
    b = len(b) < 1e-4 ? perp(a) : norm(b);
    this.box(mul(add(p, q), 0.5), a, b, l, t1, t2, col);
  }

  /**
   * A prism of `sides` round axis `ax` from `p0` to `p1` (along ax) at radius r
   * (a shaft, a stone, a lantern's disc), capped. `rot` turns the facets.
   * `topCol` colours the cap at p1 (default `col`).
   */
  prism(p0: V3, p1: V3, r: number, sides: number, col: RGB, opts: { rot?: number; caps?: boolean; topCol?: RGB; capShade?: number } = {}): void {
    const ax = norm(sub(p1, p0));
    const e1 = perp(ax);
    const e2 = cross(ax, e1);
    const h = len(sub(p1, p0));
    const rot = opts.rot ?? 0;
    const ring = (i: number): V3 => {
      const a = rot + (i / sides) * Math.PI * 2;
      return add(mul(e1, Math.cos(a) * r), mul(e2, Math.sin(a) * r));
    };
    const circ = 2 * Math.PI * r;
    for (let i = 0; i < sides; i++) {
      const o0 = ring(i);
      const o1 = ring(i + 1);
      const n = norm(add(o0, o1));
      const u0 = (i / sides) * circ;
      const u1 = ((i + 1) / sides) * circ;
      // grain runs along the axis: u = metres along it
      const tone = 0.9 + 0.1 * Math.cos(rot + ((i + 0.5) / sides) * Math.PI * 2 - 0.8);
      this.quad([add(p0, o0), add(p0, o1), add(p1, o1), add(p1, o0)], n, col, [[0, u0], [0, u1], [h, u1], [h, u0]], [tone, tone, tone, tone]);
    }
    if (opts.caps !== false) {
      const k = opts.capShade ?? 0.85;
      for (const [c, s, cc] of [[p1, 1, opts.topCol ?? col], [p0, -1, col]] as [V3, number, RGB][]) {
        for (let i = 0; i < sides; i++) {
          const o0 = ring(i);
          const o1 = ring(i + 1);
          this.quad([c, add(c, o0), add(c, o1), c], mul(ax, s), cc, [[0, 0], [o0[0], o0[2]], [o1[0], o1[2]], [0, 0]], [k, k, k, k]);
        }
      }
    }
  }

  mesh(name: string, scene: Scene, mat: Material): Mesh {
    const m = new Mesh(name, scene);
    const vd = new VertexData();
    vd.positions = this.pos;
    vd.normals = this.nrm;
    vd.colors = this.col;
    vd.uvs = this.uv;
    vd.indices = this.idx;
    vd.applyToMesh(m);
    m.material = mat;
    m.isPickable = false;
    m.receiveShadows = true;
    return m;
  }
}

// ---------------------------------------------------------------------------
// Materials: one wood (grain texture x the vertex colour), one plain (stone,
// iron, flour, sacking: the vertex colour alone). Made like the prop kit's
// (interiorProps `mat:props`): ambient, not emissive, eight lights; the room's
// darkness attaches itself to both at birth (render/roomDark.ts).
// ---------------------------------------------------------------------------

/** A 256 px greyscale grain (tiles: periodic noise), mipped and self-healing like the floors. */
function grainTexture(scene: Scene): DynamicTexture {
  const name = 'tex:machine:grain';
  const had = scene.getTextureByName(name);
  if (had) return had as DynamicTexture;
  const S = 256;
  const tex = new DynamicTexture(name, { width: S, height: S }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(S, S);
  // Value noise periodic on the tile: streaks along u (the grain), a few rings.
  const vn = (x: number, y: number, px: number, py: number, seed: number): number => {
    const fx = x * px;
    const fy = y * py;
    const x0 = Math.floor(fx);
    const y0 = Math.floor(fy);
    const tx = fx - x0;
    const ty = fy - y0;
    const sx = tx * tx * (3 - 2 * tx);
    const sy = ty * ty * (3 - 2 * ty);
    const h = (i: number, j: number) => hash3(((i % px) + px) % px, ((j % py) + py) % py, seed);
    const a = h(x0, y0);
    const b = h(x0 + 1, y0);
    const c = h(x0, y0 + 1);
    const d = h(x0 + 1, y0 + 1);
    return a + (b - a) * sx + (c - a) * sy + (a - b - c + d) * sx * sy;
  };
  for (let y = 0; y < S; y++) {
    for (let x = 0; x < S; x++) {
      const u = x / S;
      const v = y / S;
      const warp = vn(u, v, 3, 4, 7) * 0.08;
      const streak = vn(u + warp, v, 2, 70, 11) - 0.5;
      const fine = vn(u, v + warp * 0.3, 8, 140, 13) - 0.5;
      const ring = Math.sin((v + vn(u, v, 4, 3, 17) * 0.35) * Math.PI * 22) * 0.5 + 0.5;
      const val = 200 + streak * 54 + fine * 22 - ring * ring * 16;
      const i = (y * S + x) * 4;
      const c = Math.max(0, Math.min(255, Math.round(val)));
      img.data[i] = c;
      img.data[i + 1] = c;
      img.data[i + 2] = c;
      img.data[i + 3] = 255;
    }
  }
  g.putImageData(img, 0, 0);
  tex.update();
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  // metres along the grain: a tile is ~1.6 m of oak, ~0.5 m across it
  tex.uScale = 1 / 1.6;
  tex.vScale = 1 / 0.5;
  tex.anisotropicFilteringLevel = 4;
  selfHealMips(scene, tex);
  return tex;
}

export interface MachineMats {
  wood: StandardMaterial;
  plain: StandardMaterial;
}

export function machineMats(scene: Scene): MachineMats {
  const had = scene.getMaterialByName('mat:machine:wood') as StandardMaterial | null;
  const hadPlain = scene.getMaterialByName('mat:machine:plain') as StandardMaterial | null;
  if (had && hadPlain) return { wood: had, plain: hadPlain };
  const make = (name: string): StandardMaterial => {
    const m = new StandardMaterial(name, scene);
    m.diffuseColor = Color3.White();
    m.specularColor = new Color3(0.07, 0.065, 0.06);
    m.specularPower = 12;
    m.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
    m.maxSimultaneousLights = 8;
    return m;
  };
  const wood = make('mat:machine:wood');
  wood.diffuseTexture = grainTexture(scene);
  const plain = make('mat:machine:plain');
  return { wood, plain };
}
