import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, ShaderLanguage } from '@babylonjs/core';
import { IconBuilder } from '../../mapMarkers';

/**
 * THE COUNTY'S TREES, CLOSE AND FAR — the shapes the county woods
 * (countyWoods.ts) draw. The atlas's two-cone "diamonds" read as octahedra on
 * sticks once the camera is within forty units, so the county has its own:
 *
 *   conifer   spruce (four star-cut tiers, drooping), fir (three broad
 *             tiers), Scots pine (a bare red trunk under an umbrella crown);
 *   broadleaf oak (a broad crown of five lumps on a stout trunk), lime (a
 *             tall egg of three lumps), birch (a slender pale trunk, a narrow
 *             crown of small lumps);
 *   bush      a low cluster of three lumps.
 *
 * Faceted, never smooth (the atlas's low-poly paint), but organic: every lump
 * and tier is jittered by a fixed seed, a face's tone follows its normal (lit
 * crowns, darker sides, a dark under-canopy), and the vertex colour carries
 * an occlusion that darkens the crown toward its heart and its underside.
 * Each variant has a CLOSE model (~60-130 triangles) and a FAR one (~20-30)
 * of the same silhouette: the woods swap by distance and nothing jumps.
 *
 * Model units are the atlas's (conifer ~1.4 tall, broadleaf ~1.25, the base
 * at y = 0, the trunk running on to -0.3 under the ground).
 */

export type TreeSpecies = 0 | 1 | 2; // conifer, broadleaf, bush (atlas order)

export interface TreeVariant {
  name: string;
  species: TreeSpecies;
  /** Share of its species (the shares of a species sum to 1). */
  share: number;
  close: () => IconBuilder;
  far: () => IconBuilder;
}

type V3 = [number, number, number];

/** mulberry32: a fixed stream per model, so every session builds the same tree. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const C = (r: number, g: number, b: number) => new Color3(r, g, b);
const lerpC = (a: Color3, b: Color3, t: number) => new Color3(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t);

export interface Palette {
  top: Color3;
  side: Color3;
  low: Color3;
}

/** A face's tone from its normal: lit from above, dark beneath. */
function toneOf(p: Palette, ny: number, k: number): Color3 {
  const c = ny >= 0 ? lerpC(p.side, p.top, Math.min(1, ny * 1.25)) : lerpC(p.side, p.low, Math.min(1, -ny * 1.6));
  return c.scale(k);
}

function faceNormal(a: V3, b: V3, c: V3): V3 {
  const u: V3 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
  const v: V3 = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
  const n: V3 = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
  const l = Math.hypot(n[0], n[1], n[2]) || 1;
  return [n[0] / l, n[1] / l, n[2] / l];
}

/** A tri whose outward side faces away from `centre`, toned by its normal. */
function shell(b: IconBuilder, a: V3, p: V3, c: V3, centre: V3, pal: Palette, k: number): void {
  const m: V3 = [(a[0] + p[0] + c[0]) / 3 - centre[0], (a[1] + p[1] + c[1]) / 3 - centre[1], (a[2] + p[2] + c[2]) / 3 - centre[2]];
  let n = faceNormal(a, p, c);
  if (n[0] * m[0] + n[1] * m[1] + n[2] * m[2] < 0) n = [-n[0], -n[1], -n[2]];
  b.tri(a, p, c, toneOf(pal, n[1], k), m);
}

/**
 * A faceted lump of foliage: a bottom point, two staggered rings, a top
 * point (4n triangles), each vertex pushed in or out by the stream.
 */
export function lump(b: IconBuilder, cx: number, cy: number, cz: number, rx: number, ry: number, n: number, r: () => number, pal: Palette): void {
  const j = () => 0.86 + 0.28 * r();
  const ph = r() * Math.PI * 2;
  const ring = (y: number, rad: number, off: number): V3[] => {
    const out: V3[] = [];
    for (let i = 0; i < n; i++) {
      const a = ph + ((i + off) / n) * Math.PI * 2;
      const q = rad * j();
      out.push([cx + Math.cos(a) * rx * q, cy + y * ry + (r() - 0.5) * 0.12 * ry, cz + Math.sin(a) * rx * q]);
    }
    return out;
  };
  const bot: V3 = [cx + (r() - 0.5) * 0.2 * rx, cy - ry * (0.78 + 0.1 * r()), cz + (r() - 0.5) * 0.2 * rx];
  const top: V3 = [cx + (r() - 0.5) * 0.25 * rx, cy + ry * (0.92 + 0.12 * r()), cz + (r() - 0.5) * 0.25 * rx];
  const r1 = ring(-0.3, 0.92, 0);
  const r2 = ring(0.32, 0.86, 0.5);
  const ctr: V3 = [cx, cy, cz];
  const tk = () => 0.94 + 0.12 * r();
  for (let i = 0; i < n; i++) {
    const i1 = (i + 1) % n;
    shell(b, r1[i], r1[i1], bot, ctr, pal, tk());
    shell(b, r1[i], r1[i1], r2[i], ctr, pal, tk());
    shell(b, r1[i1], r2[i1], r2[i], ctr, pal, tk());
    shell(b, r2[i], r2[i1], top, ctr, pal, tk());
  }
}

/** A star-cut conifer tier: a jittered cone whose rim droops, with its dark underside. */
function tier(b: IconBuilder, y: number, h: number, rad: number, n: number, r: () => number, pal: Palette, under: Color3, cut = 0.74): void {
  const ph = r() * Math.PI * 2;
  const apex: V3 = [(r() - 0.5) * 0.04, y + h, (r() - 0.5) * 0.04];
  const rim: V3[] = [];
  const m = n * 2;
  for (let i = 0; i < m; i++) {
    const a = ph + (i / m) * Math.PI * 2;
    const tip = i % 2 === 0;
    const q = rad * (tip ? 0.92 + 0.18 * r() : cut * (0.9 + 0.15 * r()));
    // the branch tips droop below the tier's line, the notches ride higher
    const dy = tip ? -0.05 - 0.04 * r() : 0.03;
    rim.push([Math.cos(a) * q, y + dy, Math.sin(a) * q]);
  }
  const ctr: V3 = [0, y + h * 0.3, 0];
  const inner: V3 = [0, y + h * 0.18, 0];
  for (let i = 0; i < m; i++) {
    const p0 = rim[i];
    const p1 = rim[(i + 1) % m];
    shell(b, p0, p1, apex, ctr, pal, 0.95 + 0.1 * r());
    // the underside, facing down and in
    const mm: V3 = [(p0[0] + p1[0]) * 0.5, -1, (p0[2] + p1[2]) * 0.5];
    b.tri(p0, p1, inner, under, mm);
  }
}

/** A tapered n-sided trunk from y0 to y1 (no caps: never seen). */
function trunk(b: IconBuilder, x: number, z: number, y0: number, y1: number, r0: number, r1: number, n: number, bark: Color3, barkLit: Color3): void {
  for (let i = 0; i < n; i++) {
    const a0 = (i / n) * Math.PI * 2;
    const a1 = ((i + 1) / n) * Math.PI * 2;
    const am = (a0 + a1) / 2;
    const c = Math.cos(am) > 0 ? barkLit : bark;
    b.quad(
      [x + Math.cos(a0) * r0, y0, z + Math.sin(a0) * r0],
      [x + Math.cos(a1) * r0, y0, z + Math.sin(a1) * r0],
      [x + Math.cos(a1) * r1, y1, z + Math.sin(a1) * r1],
      [x + Math.cos(a0) * r1, y1, z + Math.sin(a0) * r1],
      c,
      [Math.cos(am), 0, Math.sin(am)],
    );
  }
}

/** A branch: a thin tapered prism from a to b. */
function branch(bd: IconBuilder, a: V3, e: V3, r0: number, bark: Color3): void {
  const dx = e[0] - a[0];
  const dy = e[1] - a[1];
  const dz = e[2] - a[2];
  const l = Math.hypot(dx, dy, dz) || 1;
  // a frame round the axis
  const ax: V3 = [dx / l, dy / l, dz / l];
  let px: V3 = Math.abs(ax[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];
  const u: V3 = [ax[1] * px[2] - ax[2] * px[1], ax[2] * px[0] - ax[0] * px[2], ax[0] * px[1] - ax[1] * px[0]];
  const ul = Math.hypot(u[0], u[1], u[2]) || 1;
  px = [u[0] / ul, u[1] / ul, u[2] / ul];
  const py: V3 = [ax[1] * px[2] - ax[2] * px[1], ax[2] * px[0] - ax[0] * px[2], ax[0] * px[1] - ax[1] * px[0]];
  const n = 4;
  for (let i = 0; i < n; i++) {
    const a0 = (i / n) * Math.PI * 2;
    const a1 = ((i + 1) / n) * Math.PI * 2;
    const o = (c: V3, ang: number, rr: number): V3 => [
      c[0] + (px[0] * Math.cos(ang) + py[0] * Math.sin(ang)) * rr,
      c[1] + (px[1] * Math.cos(ang) + py[1] * Math.sin(ang)) * rr,
      c[2] + (px[2] * Math.cos(ang) + py[2] * Math.sin(ang)) * rr,
    ];
    const am = (a0 + a1) / 2;
    bd.quad(o(a, a0, r0), o(a, a1, r0), o(e, a1, r0 * 0.5), o(e, a0, r0 * 0.5), bark, [
      px[0] * Math.cos(am) + py[0] * Math.sin(am),
      px[1] * Math.cos(am) + py[1] * Math.sin(am),
      px[2] * Math.cos(am) + py[2] * Math.sin(am),
    ]);
  }
}

/** Darken toward the crown's heart and its underside: vertex colours times
 *  an occlusion from the vertex's height in [y0, y1] and its distance out. */
function occlude(b: IconBuilder, y0: number, y1: number, rOut: number, floor = 0.62): IconBuilder {
  for (let v = 0; v < b.pos.length / 3; v++) {
    const x = b.pos[v * 3];
    const y = b.pos[v * 3 + 1];
    const z = b.pos[v * 3 + 2];
    if (y < y0 - 0.05) continue; // the trunk keeps its own tone
    const t = Math.min(1, Math.max(0, (y - y0) / (y1 - y0)));
    const out = Math.min(1, Math.hypot(x, z) / rOut);
    const k = floor + (1 - floor) * Math.min(1, 0.35 + 0.65 * t * t * (3 - 2 * t) + 0.25 * out);
    b.col[v * 4] *= k;
    b.col[v * 4 + 1] *= k;
    b.col[v * 4 + 2] *= k;
  }
  return b;
}

// --- palettes --------------------------------------------------------------

const BARK = C(0.3, 0.22, 0.15);
const BARK_LIT = C(0.38, 0.28, 0.19);
const PINE_BARK = C(0.5, 0.3, 0.2);
const PINE_BARK_LIT = C(0.62, 0.38, 0.24);
const BIRCH = C(0.78, 0.76, 0.7);
const BIRCH_LIT = C(0.9, 0.88, 0.82);

const SPRUCE: Palette = { top: C(0.22, 0.38, 0.24), side: C(0.15, 0.29, 0.18), low: C(0.09, 0.17, 0.11) };
const FIR: Palette = { top: C(0.25, 0.41, 0.23), side: C(0.17, 0.32, 0.18), low: C(0.1, 0.19, 0.11) };
const PINE: Palette = { top: C(0.3, 0.42, 0.26), side: C(0.21, 0.32, 0.2), low: C(0.12, 0.19, 0.12) };
const OAK: Palette = { top: C(0.38, 0.5, 0.22), side: C(0.27, 0.4, 0.16), low: C(0.15, 0.24, 0.09) };
const LIME: Palette = { top: C(0.42, 0.55, 0.24), side: C(0.3, 0.44, 0.17), low: C(0.17, 0.27, 0.1) };
const BIRCH_LEAF: Palette = { top: C(0.5, 0.58, 0.27), side: C(0.38, 0.48, 0.2), low: C(0.22, 0.3, 0.12) };
const BUSH: Palette = { top: C(0.44, 0.47, 0.25), side: C(0.34, 0.38, 0.19), low: C(0.2, 0.24, 0.11) };

// --- the variants ----------------------------------------------------------

function spruce(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(101);
  trunk(b, 0, 0, -0.3, 0.6, 0.06, 0.04, close ? 5 : 4, BARK, BARK_LIT);
  const tiers = close ? 4 : 3;
  for (let k = 0; k < tiers; k++) {
    const t = k / (tiers - 1);
    const y = 0.16 + t * (close ? 0.86 : 0.8);
    const h = close ? 0.5 - 0.1 * t : 0.62 - 0.12 * t;
    const rad = 0.47 - 0.3 * t;
    const under = SPRUCE.low.scale(0.75);
    tier(b, y, h, rad, close ? 7 : 5, r, SPRUCE, under, close ? 0.7 : 0.8);
  }
  return occlude(b, 0.1, 1.5, 0.45, 0.7);
}

function fir(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(202);
  trunk(b, 0, 0, -0.3, 0.45, 0.07, 0.05, close ? 5 : 4, BARK, BARK_LIT);
  const tiers = 3;
  for (let k = 0; k < tiers; k++) {
    const t = k / (tiers - 1);
    tier(b, 0.18 + t * 0.62, 0.62 - 0.1 * t, 0.52 - 0.22 * t, close ? 8 : 5, r, FIR, FIR.low.scale(0.75), close ? 0.78 : 0.85);
  }
  return occlude(b, 0.12, 1.35, 0.5, 0.7);
}

function pine(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(303);
  trunk(b, 0, 0, -0.3, 0.3, 0.06, 0.05, close ? 5 : 4, BARK, BARK_LIT);
  trunk(b, 0.0, 0.0, 0.3, 1.0, 0.05, 0.035, close ? 5 : 4, PINE_BARK, PINE_BARK_LIT);
  if (close) {
    branch(b, [0, 0.82, 0], [0.24, 1.0, 0.06], 0.025, PINE_BARK);
    branch(b, [0, 0.9, 0], [-0.2, 1.08, -0.1], 0.022, PINE_BARK);
    lump(b, 0.04, 1.12, 0.02, 0.36, 0.17, 7, r, PINE);
    lump(b, 0.26, 1.02, 0.08, 0.2, 0.12, 6, r, PINE);
    lump(b, -0.2, 1.12, -0.1, 0.22, 0.13, 6, r, PINE);
    lump(b, -0.02, 1.27, 0.0, 0.2, 0.11, 6, r, PINE);
  } else {
    lump(b, 0.0, 1.12, 0.0, 0.42, 0.2, 5, r, PINE);
  }
  return occlude(b, 0.9, 1.4, 0.42, 0.72);
}

function oak(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(404);
  trunk(b, 0, 0, -0.3, 0.72, 0.085, 0.05, close ? 6 : 4, BARK, BARK_LIT);
  if (close) {
    branch(b, [0, 0.42, 0], [0.26, 0.7, 0.05], 0.035, BARK);
    branch(b, [0, 0.46, 0], [-0.22, 0.72, -0.12], 0.032, BARK);
    branch(b, [0, 0.5, 0], [0.02, 0.74, 0.25], 0.03, BARK);
    lump(b, 0.0, 0.98, 0.0, 0.36, 0.3, 7, r, OAK);
    lump(b, 0.27, 0.8, 0.06, 0.27, 0.23, 6, r, OAK);
    lump(b, -0.24, 0.82, -0.12, 0.27, 0.24, 6, r, OAK);
    lump(b, 0.02, 0.8, 0.27, 0.26, 0.22, 6, r, OAK);
    lump(b, -0.06, 0.78, -0.27, 0.25, 0.21, 6, r, OAK);
  } else {
    lump(b, 0.0, 0.86, 0.0, 0.52, 0.38, 6, r, OAK);
  }
  return occlude(b, 0.55, 1.3, 0.55, 0.62);
}

function lime(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(505);
  trunk(b, 0, 0, -0.3, 0.78, 0.07, 0.04, close ? 5 : 4, BARK, BARK_LIT);
  if (close) {
    // a lumpy egg: a big core, lesser lumps sunk into it breaking its outline
    lump(b, 0.0, 0.94, 0.0, 0.42, 0.42, 7, r, LIME);
    lump(b, 0.2, 0.74, 0.08, 0.24, 0.2, 6, r, LIME);
    lump(b, -0.18, 0.78, 0.12, 0.23, 0.2, 6, r, LIME);
    lump(b, 0.03, 0.74, -0.2, 0.24, 0.2, 6, r, LIME);
    lump(b, 0.06, 1.2, 0.04, 0.24, 0.2, 6, r, LIME);
  } else {
    lump(b, 0.0, 0.92, 0.0, 0.42, 0.48, 6, r, LIME);
  }
  return occlude(b, 0.45, 1.4, 0.45, 0.64);
}

function birch(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(606);
  trunk(b, 0, 0, -0.3, 1.1, 0.045, 0.022, close ? 5 : 4, BIRCH, BIRCH_LIT);
  if (close) {
    // a narrow, ragged crown: one tall lump, lesser ones hung off its sides
    lump(b, 0.0, 0.98, 0.0, 0.21, 0.4, 6, r, BIRCH_LEAF);
    lump(b, -0.12, 0.78, 0.07, 0.14, 0.17, 5, r, BIRCH_LEAF);
    lump(b, 0.13, 0.86, -0.06, 0.13, 0.17, 5, r, BIRCH_LEAF);
    lump(b, 0.04, 1.1, 0.13, 0.12, 0.16, 5, r, BIRCH_LEAF);
  } else {
    lump(b, 0.0, 0.95, 0.0, 0.27, 0.45, 5, r, BIRCH_LEAF);
  }
  return occlude(b, 0.5, 1.4, 0.3, 0.68);
}

function bush(close: boolean): IconBuilder {
  const b = new IconBuilder();
  const r = rng(707);
  if (close) {
    lump(b, 0.0, 0.2, 0.0, 0.3, 0.22, 6, r, BUSH);
    lump(b, 0.2, 0.14, 0.1, 0.2, 0.16, 5, r, BUSH);
    lump(b, -0.16, 0.15, -0.1, 0.2, 0.15, 5, r, BUSH);
  } else {
    lump(b, 0.0, 0.18, 0.0, 0.36, 0.24, 5, r, BUSH);
  }
  return occlude(b, -0.05, 0.42, 0.35, 0.7);
}

export const TREE_VARIANTS: TreeVariant[] = [
  { name: 'spruce', species: 0, share: 0.5, close: () => spruce(true), far: () => spruce(false) },
  { name: 'fir', species: 0, share: 0.3, close: () => fir(true), far: () => fir(false) },
  { name: 'pine', species: 0, share: 0.2, close: () => pine(true), far: () => pine(false) },
  { name: 'oak', species: 1, share: 0.45, close: () => oak(true), far: () => oak(false) },
  { name: 'lime', species: 1, share: 0.35, close: () => lime(true), far: () => lime(false) },
  { name: 'birch', species: 1, share: 0.2, close: () => birch(true), far: () => birch(false) },
  { name: 'bush', species: 2, share: 1, close: () => bush(true), far: () => bush(false) },
];

/** The variant a tree of `species` takes, from a 0..1 hash of where it stands. */
export function variantOf(species: number, h: number): number {
  let acc = 0;
  let last = 0;
  for (let v = 0; v < TREE_VARIANTS.length; v++) {
    const tv = TREE_VARIANTS[v];
    if (tv.species !== species) continue;
    last = v;
    acc += tv.share;
    if (h < acc) return v;
  }
  return last;
}

/**
 * The trees' material plugin: the atlas's per-tree tint (a hash of where the
 * tree stands scales its vertex colour — no per-instance colour buffer, the
 * thin instance already binds seven vertex buffers) and a slow sway in the
 * wind, growing with the square of the height up the tree, phased by its
 * place so a wood never moves as one.
 */
export class CountyTreePlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();
  /** Sway amplitude (map units at the top of a unit-scale tree). */
  amp = 0.035;
  constructor(material: Material) {
    super(material, 'CountyTree', 240, { COUNTYTREE: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'CountyTreePlugin';
  }
  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['COUNTYTREE'] = true;
  }
  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [{ name: 'tWind', size: 4, type: 'vec4' }],
      vertex: 'uniform vec4 tWind;',
      fragment: '',
    };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const t = ((performance.now() - this.t0) / 1000) % 3600;
    ub.updateFloat4('tWind', t, this.amp, 0, 0);
  }
  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'vertex') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
    let wO: vec3f = finalWorld[3].xyz;
    let wS: f32 = max(length(finalWorld[1].xyz), 0.001);
    let wY: f32 = max(0.0, (worldPos.y - wO.y) / wS - 0.25);
    let wPh: f32 = dot(wO.xz, vec2f(0.37, 0.23));
    let wT: f32 = uniforms.tWind.x;
    let wD: vec2f = vec2f(sin(wT * 1.3 + wPh) + 0.45 * sin(wT * 3.1 + wPh * 1.7), 0.6 * cos(wT * 1.1 + wPh * 1.3));
    worldPos = vec4f(worldPos.x + wD.x * uniforms.tWind.y * wY * wY * wS, worldPos.y, worldPos.z + wD.y * uniforms.tWind.y * wY * wY * wS, worldPos.w);
  }`,
        CUSTOM_VERTEX_MAIN_END: `
#ifdef VERTEXCOLOR
  {
    let tP: vec3f = finalWorld[3].xyz;
    let tH: f32 = fract(sin(dot(tP.xz, vec2f(12.9898, 78.233))) * 43758.5453);
    let tH2: f32 = fract(sin(dot(tP.xz, vec2f(39.3468, 11.135))) * 24634.6345);
    vertexOutputs.vColor = vec4f(vertexOutputs.vColor.rgb * vec3f(0.84 + 0.3 * tH, 0.88 + 0.2 * tH, 0.8 + 0.26 * tH2), vertexOutputs.vColor.a);
  }
#endif`,
      };
    }
    return {
      CUSTOM_VERTEX_UPDATE_WORLDPOS: `
  {
    vec3 wO = finalWorld[3].xyz;
    float wS = max(length(finalWorld[1].xyz), 0.001);
    float wY = max(0.0, (worldPos.y - wO.y) / wS - 0.25);
    float wPh = dot(wO.xz, vec2(0.37, 0.23));
    float wT = tWind.x;
    vec2 wD = vec2(sin(wT * 1.3 + wPh) + 0.45 * sin(wT * 3.1 + wPh * 1.7), 0.6 * cos(wT * 1.1 + wPh * 1.3));
    worldPos.xz += wD * tWind.y * wY * wY * wS;
  }`,
      CUSTOM_VERTEX_MAIN_END: `
#ifdef VERTEXCOLOR
  {
    vec3 tP = finalWorld[3].xyz;
    float tH = fract(sin(dot(tP.xz, vec2(12.9898, 78.233))) * 43758.5453);
    float tH2 = fract(sin(dot(tP.xz, vec2(39.3468, 11.135))) * 24634.6345);
    vColor.rgb *= vec3(0.84 + 0.3 * tH, 0.88 + 0.2 * tH, 0.8 + 0.26 * tH2);
  }
#endif`,
    };
  }
}
