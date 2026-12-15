import type { AbstractEngine, AbstractMesh, Material, MaterialDefines, Nullable, Scene, SubMesh, UniformBuffer } from '@babylonjs/core';
import { Color3, MaterialPluginBase, ShaderLanguage, StandardMaterial, Vector3 } from '@babylonjs/core';
import { IconBuilder } from '../world/mapMarkers';
import { CountyTreePlugin, lump, type Palette } from '../world/county/nature/treeModels';
import { branchSkeleton, deadTreeModel, logModel, stumpModel } from './deadTree';
import { NAT_NOISE_GLSL, bumpGlsl } from './natureGlsl';
import { SnowState, addSnow } from './snowCover';
import { addCloudShadow } from './cloudShadow';
import { pinGlslLights } from './people/gpuGate';

/**
 * TREES AT WALKING DISTANCE — the county's species (oak, lime, birch, Scots
 * pine, spruce, fir, the hawthorn bush) in the county's faceted hand, built
 * for a camera that stands under them:
 *
 *  - a broadleaf is a real frame — a leaning trunk with a root flare, limbs
 *    forking out of it (render/deadTree.ts's grower) — with its foliage hung
 *    as lumps at the limbs' ends, so the crown has holes, a silhouette and
 *    limbs showing beneath it, not one ball on a stick;
 *  - a conifer is star-cut tiers, drooping, dark beneath;
 *  - the SEASON is in the model: fresh green in spring, deep in summer,
 *    russet, gold and yellow in autumn, and in winter a broadleaf is BARE —
 *    its whole frame of limbs and twigs — while the conifers keep their needles
 *    (and catch the snow);
 *  - the material (`natureTreeMaterial`) adds per pixel what triangles cannot:
 *    leaf clusters breaking each facet into dappled light and shade with their
 *    own relief, bark streaks on the wood, and the sun glowing through the
 *    leaves when you look toward it. Wind and the per-tree hue are the
 *    county's own plugin; snow lies on top (snowCover.ts).
 *
 * Model units: height 1 (base y = 0); instances scale to metres. Vertex
 * colour ALPHA marks foliage (0) against wood (1) for the material — never
 * read as transparency (no VERTEXALPHA).
 */

export type NatureSpecies = 'oak' | 'lime' | 'birch' | 'pine' | 'spruce' | 'fir' | 'bush' | 'dead' | 'stump' | 'log';

export type TreeSeason = 'spring' | 'summer' | 'autumn' | 'winter';

export function treeSeason(month: number): TreeSeason {
  const m = ((Math.round(month) - 1 + 12) % 12) + 1;
  if (m >= 4 && m <= 5) return 'spring';
  if (m >= 6 && m <= 8) return 'summer';
  if (m >= 9 && m <= 11) return 'autumn';
  return 'winter';
}

/** Metres: [min height, max height] per species. */
export const SPECIES_HEIGHT: Record<NatureSpecies, [number, number]> = {
  oak: [13, 19],
  lime: [15, 22],
  birch: [11, 17],
  pine: [15, 22],
  spruce: [18, 27],
  fir: [16, 24],
  bush: [2.2, 3.8],
  dead: [8, 14],
  stump: [0.7, 1.1],
  log: [7, 12],
};

/** Crown diameter as a fraction of height (for spacing a stand). */
export const SPECIES_WIDTH: Record<NatureSpecies, number> = {
  oak: 0.85,
  lime: 0.55,
  birch: 0.45,
  pine: 0.45,
  spruce: 0.32,
  fir: 0.38,
  bush: 1.2,
  dead: 0.5,
  stump: 1,
  log: 0.2,
};

const C = (r: number, g: number, b: number) => new Color3(r, g, b);

const BARK = C(0.27, 0.21, 0.15);
const BARK_LIT = C(0.36, 0.28, 0.2);
const PINE_BARK = C(0.46, 0.27, 0.17);
const PINE_BARK_LIT = C(0.6, 0.36, 0.22);
const BIRCH = C(0.74, 0.72, 0.67);
const BIRCH_LIT = C(0.88, 0.86, 0.8);
const HEART = C(0.66, 0.56, 0.42);

/** Leaf palettes per species and season (top, side, under), gamma albedo. */
function leafPalette(sp: NatureSpecies, s: TreeSeason, salt = false): Palette {
  const P = (t: Color3, sd: Color3, lo: Color3): Palette => ({ top: t, side: sd, low: lo });
  // COASTAL SCRUB (Open Country S1b): gorse, blackthorn and sea buckthorn by the
  // sea keep a dark, salt-bitten grey-green the year round — the winter hawthorn's
  // brown read as black blobs on the coast at noon.
  if (sp === 'bush' && salt) {
    if (s === 'winter') return P(C(0.45, 0.49, 0.38), C(0.36, 0.4, 0.3), C(0.22, 0.25, 0.18));
    if (s === 'autumn') return P(C(0.47, 0.5, 0.36), C(0.38, 0.41, 0.28), C(0.23, 0.25, 0.17));
    return P(C(0.46, 0.52, 0.36), C(0.36, 0.42, 0.28), C(0.21, 0.26, 0.17));
  }
  switch (sp) {
    case 'oak':
      if (s === 'spring') return P(C(0.42, 0.54, 0.22), C(0.32, 0.44, 0.16), C(0.17, 0.25, 0.09));
      if (s === 'autumn') return P(C(0.55, 0.42, 0.18), C(0.45, 0.32, 0.13), C(0.24, 0.17, 0.08));
      return P(C(0.38, 0.5, 0.2), C(0.29, 0.41, 0.15), C(0.16, 0.24, 0.09));
    case 'lime':
      if (s === 'spring') return P(C(0.46, 0.58, 0.24), C(0.36, 0.48, 0.18), C(0.19, 0.27, 0.1));
      if (s === 'autumn') return P(C(0.66, 0.56, 0.2), C(0.55, 0.45, 0.15), C(0.3, 0.24, 0.09));
      return P(C(0.42, 0.54, 0.21), C(0.32, 0.45, 0.16), C(0.17, 0.26, 0.1));
    case 'birch':
      if (s === 'spring') return P(C(0.5, 0.6, 0.26), C(0.4, 0.5, 0.2), C(0.22, 0.3, 0.12));
      if (s === 'autumn') return P(C(0.72, 0.6, 0.22), C(0.6, 0.48, 0.16), C(0.33, 0.26, 0.1));
      return P(C(0.47, 0.57, 0.23), C(0.37, 0.48, 0.18), C(0.2, 0.28, 0.11));
    case 'bush':
      if (s === 'autumn') return P(C(0.46, 0.3, 0.16), C(0.38, 0.24, 0.13), C(0.2, 0.13, 0.08));
      if (s === 'winter') return P(C(0.26, 0.2, 0.14), C(0.22, 0.17, 0.12), C(0.13, 0.1, 0.07));
      return P(C(0.38, 0.47, 0.2), C(0.29, 0.38, 0.15), C(0.16, 0.22, 0.09));
    case 'pine':
      return P(C(0.29, 0.4, 0.21), C(0.21, 0.31, 0.17), C(0.12, 0.18, 0.1));
    case 'spruce':
      return P(C(0.2, 0.32, 0.19), C(0.15, 0.26, 0.15), C(0.08, 0.15, 0.09));
    default:
      return P(C(0.23, 0.36, 0.19), C(0.17, 0.29, 0.15), C(0.09, 0.16, 0.09));
  }
}

function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * A foliage mass with SOFT light: the county's faceted lump, its normals bent
 * 75% toward the mass's own ellipsoid, so a crown shades as rounded clusters
 * of leaves (lit shoulder, shaded belly) rather than as cut gems; the facets
 * still break its silhouette.
 */
// soft factor raised to 0.85 to reduce faceting ("broccoli") on foliage lumps
function softLump(b: IconBuilder, cx: number, cy: number, cz: number, rx: number, ry: number, n: number, r: () => number, pal: Palette, soft = 0.85): void {
  const from = b.pos.length / 3;
  lump(b, cx, cy, cz, rx, ry, n, r, pal);
  for (let v = from; v < b.pos.length / 3; v++) {
    const ex = (b.pos[v * 3] - cx) / (rx * rx);
    const ey = (b.pos[v * 3 + 1] - cy) / (ry * ry);
    const ez = (b.pos[v * 3 + 2] - cz) / (rx * rx);
    const el = Math.hypot(ex, ey, ez) || 1;
    let nx = b.nrm[v * 3] * (1 - soft) + (ex / el) * soft;
    let ny = b.nrm[v * 3 + 1] * (1 - soft) + (ey / el) * soft;
    let nz = b.nrm[v * 3 + 2] * (1 - soft) + (ez / el) * soft;
    const l = Math.hypot(nx, ny, nz) || 1;
    nx /= l;
    ny /= l;
    nz /= l;
    b.nrm[v * 3] = nx;
    b.nrm[v * 3 + 1] = ny;
    b.nrm[v * 3 + 2] = nz;
  }
}

/** Mark every vertex from `from` on as foliage (colour alpha 0). */
function markLeaves(b: IconBuilder, from: number): void {
  for (let v = from; v < b.pos.length / 3; v++) b.col[v * 4 + 3] = 0;
}

/** Darken toward the crown's heart and underside (vertex AO), foliage only. */
function crownShade(b: IconBuilder, from: number, cy: number, ry: number, rOut: number, floor = 0.55): void {
  for (let v = from; v < b.pos.length / 3; v++) {
    const x = b.pos[v * 3];
    const y = b.pos[v * 3 + 1];
    const z = b.pos[v * 3 + 2];
    const t = Math.min(1, Math.max(0, (y - (cy - ry)) / (2 * ry)));
    const out = Math.min(1, Math.hypot(x, z) / rOut);
    const k = floor + (1 - floor) * Math.min(1, 0.3 + 0.55 * t + 0.35 * out);
    b.col[v * 4] *= k;
    b.col[v * 4 + 1] *= k;
    b.col[v * 4 + 2] *= k;
  }
}

/** A star-cut conifer tier: drooping tips, dark under-side. */
function tier(b: IconBuilder, y: number, h: number, rad: number, n: number, r: () => number, pal: Palette, cut: number): void {
  const ph = r() * Math.PI * 2;
  const apex: [number, number, number] = [(r() - 0.5) * 0.02, y + h, (r() - 0.5) * 0.02];
  const rim: [number, number, number][] = [];
  const m = n * 2;
  for (let i = 0; i < m; i++) {
    const a = ph + (i / m) * Math.PI * 2 + (r() - 0.5) * 0.12;
    const tip = i % 2 === 0;
    const q = rad * (tip ? 0.9 + 0.22 * r() : cut * (0.88 + 0.16 * r()));
    const dy = tip ? -0.035 - 0.03 * r() : 0.02;
    rim.push([Math.cos(a) * q, y + dy, Math.sin(a) * q]);
  }
  const inner: [number, number, number] = [0, y + h * 0.22, 0];
  for (let i = 0; i < m; i++) {
    const p0 = rim[i];
    const p1 = rim[(i + 1) % m];
    const mid: [number, number, number] = [(p0[0] + p1[0]) * 0.5, 0, (p0[2] + p1[2]) * 0.5];
    const ny = Math.hypot(mid[0], mid[2]);
    const tone = 0.92 + 0.16 * r();
    // the upper face: lit by its own normal (tilt), toward top colour
    const upC = Color3.Lerp(pal.side, pal.top, Math.min(1, 0.4 + ny * 0.9)).scale(tone);
    b.tri(p0, p1, apex, upC, [mid[0], h * 0.6, mid[2]]);
    b.tri(p0, p1, inner, pal.low.scale(0.8), [mid[0] * 0.3, -1, mid[2] * 0.3]);
  }
}

export interface TreeModelOpts {
  close: boolean;
  season: TreeSeason;
  seed: number;
  /** A bush by the sea: salt-bitten evergreen scrub (its own palette). */
  salt?: boolean;
}

/** Build one species model (unit height). */
export function treeModel(sp: NatureSpecies, o: TreeModelOpts): IconBuilder {
  const r = rng(o.seed);
  const pal = leafPalette(sp, o.season, o.salt);
  const bare = o.season === 'winter' && (sp === 'oak' || sp === 'lime' || sp === 'birch');
  switch (sp) {
    case 'dead':
      return deadTreeModel(o.seed, o.close);
    case 'stump': {
      const b = stumpModel(o.seed);
      return b;
    }
    case 'log':
      return logModel(o.seed);
    case 'spruce':
    case 'fir': {
      const b = new IconBuilder();
      branchSkeleton(b, o.seed, {
        trunk: 0.3, radius: sp === 'spruce' ? 0.028 : 0.032, depth: 0, forks: [0, 0], shrink: 0.5, spread: 0.5, snap: 0,
        bark: BARK, barkLit: BARK_LIT, heart: HEART, rise: 1, sides: o.close ? 6 : 4, height: 0.32, minRadius: 1,
      });
      const from = b.pos.length / 3;
      const tiers = sp === 'spruce' ? (o.close ? 8 : 4) : o.close ? 6 : 3;
      for (let k = 0; k < tiers; k++) {
        const t = k / (tiers - 1);
        const y = 0.1 + t * (sp === 'spruce' ? 0.78 : 0.7);
        const h = (sp === 'spruce' ? 0.26 : 0.3) - 0.08 * t + (o.close ? 0 : 0.1);
        const rad = (sp === 'spruce' ? 0.2 : 0.24) * (1 - 0.82 * t) + 0.02;
        tier(b, y, h, rad, o.close ? 8 : 5, r, pal, sp === 'spruce' ? 0.66 : 0.76);
      }
      crownShade(b, from, 0.55, 0.45, 0.24, 0.6);
      markLeaves(b, from);
      return b;
    }
    case 'pine': {
      const b = new IconBuilder();
      const tips = branchSkeleton(b, o.seed, {
        trunk: 0.68, radius: 0.026, depth: o.close ? 1 : 0, forks: [2, 3], shrink: 0.6, spread: 0.7, snap: 0.08,
        bark: PINE_BARK, barkLit: PINE_BARK_LIT, heart: HEART, rise: 0.55, sides: o.close ? 6 : 4, height: 1.0, minRadius: 0.006,
      });
      const from = b.pos.length / 3;
      const pick = tips.filter((t) => t.p[1] > 0.6);
      const n = o.close ? Math.min(9, pick.length) : 3;
      if (!o.close || pick.length < 3) {
        lump(b, 0, 0.9, 0, 0.2, 0.07, 6, r, pal);
        lump(b, 0.08, 0.82, 0.05, 0.13, 0.05, 5, r, pal);
        lump(b, -0.07, 0.86, -0.06, 0.12, 0.05, 5, r, pal);
      } else {
        for (let i = 0; i < n; i++) {
          const t = pick[Math.floor((i / n) * pick.length)];
          softLump(b, t.p[0], t.p[1] + 0.02, t.p[2], 0.09 + r() * 0.05, 0.035 + r() * 0.02, 6, r, pal, 0.6);
        }
        softLump(b, 0, 0.95, 0, 0.12, 0.05, 6, r, pal, 0.6);
      }
      crownShade(b, from, 0.9, 0.1, 0.25, 0.62);
      markLeaves(b, from);
      return b;
    }
    case 'bush': {
      const b = new IconBuilder();
      // a few stems, then a mound of lumps
      for (let k = 0; k < 3; k++) {
        const a = (k / 3) * Math.PI * 2 + r();
        branchSkeleton(b, o.seed + k * 13, {
          trunk: 0.25, radius: 0.025, depth: bare ? 2 : 0, forks: [2, 3], shrink: 0.6, spread: 0.7, snap: 0.05,
          bark: BARK, barkLit: BARK_LIT, heart: HEART, rise: 0.6, sides: 4, height: 0.7, minRadius: 0.006,
        });
        void a;
      }
      const from = b.pos.length / 3;
      // a mound of small foliage masses over a heart, so its edge is ragged
      const lumps = o.close ? 12 : 3;
      softLump(b, 0, 0.45, 0, 0.36, 0.3, o.close ? 7 : 5, r, pal, 0.85);
      for (let i = 0; i < lumps; i++) {
        const a = i * 2.399 + r() * 0.5;
        const up = o.close ? 0.25 + 0.7 * ((i * 0.618) % 1) : 0.5;
        const d = (0.22 + r() * 0.14) * Math.sqrt(1 - up * up * 0.6);
        const lr = (o.close ? 0.13 + r() * 0.07 : 0.3) * 1.0;
        softLump(b, Math.cos(a) * d, 0.32 + up * 0.36, Math.sin(a) * d, lr, lr * 0.85, o.close ? 6 : 5, r, pal);
      }
      crownShade(b, from, 0.45, 0.35, 0.45, 0.6);
      markLeaves(b, from);
      return b;
    }
    default: {
      // the broadleaves: a frame of limbs, and over it a crown of foliage
      // masses laid on the crown's own shell (a dome for an oak, an egg for a
      // lime, a narrow weeping oval for a birch) — a silhouette with bays and
      // holes, the limbs showing beneath it, never plates on twig ends
      const shape = {
        oak: { trunk: 0.36, radius: 0.05, spread: 0.85, rise: 0.35, c: [0, 0.66, 0], rad: [0.44, 0.3, 0.42], lr: 0.2, n: 15 },
        lime: { trunk: 0.3, radius: 0.04, spread: 0.55, rise: 0.75, c: [0, 0.64, 0], rad: [0.3, 0.37, 0.3], lr: 0.16, n: 14 },
        birch: { trunk: 0.4, radius: 0.026, spread: 0.45, rise: 0.85, c: [0, 0.68, 0], rad: [0.19, 0.3, 0.19], lr: 0.1, n: 12 },
      }[sp as 'oak' | 'lime' | 'birch'];
      const b = new IconBuilder();
      const isBirch = sp === 'birch';
      const tips = branchSkeleton(b, o.seed, {
        trunk: shape.trunk,
        radius: shape.radius,
        depth: bare ? (o.close ? 4 : 2) : o.close ? 1 : 0,
        forks: [2, 3],
        shrink: 0.68,
        spread: shape.spread,
        snap: 0.04,
        bark: isBirch ? BIRCH : BARK,
        barkLit: isBirch ? BIRCH_LIT : BARK_LIT,
        heart: HEART,
        rise: shape.rise,
        sides: o.close ? 6 : 4,
        height: bare ? 1.0 : 0.82,
        minRadius: bare ? (o.close ? 0.0018 : 0.006) : 0.012,
      });
      // winter: the whole frame of limbs and twigs, nothing hung on it (masses
      // at the twig ends read as stones in the branches — tried, 10-05)
      if (bare) return b;
      void tips;
      const from = b.pos.length / 3;
      // a variant leans the crown's proportions (wider, taller, lop-sided)
      const vr = rng(o.seed * 7 + 3);
      const wide = 0.88 + 0.26 * vr();
      const tall = 0.9 + 0.22 * vr();
      const lean = (vr() - 0.5) * 0.12;
      const [cx0, cy, cz0] = shape.c;
      const cx = cx0 + lean;
      const cz = cz0 + (vr() - 0.5) * 0.08;
      const rx = shape.rad[0] * wide;
      const ry = shape.rad[1] * tall;
      const rz = shape.rad[2] * wide * (0.9 + 0.2 * vr());
      // close: many smaller masses at varied depths in the shell (a layered,
      // gappy canopy with inner shade); far: a few large ones of the same outline
      const n = o.close ? Math.round(shape.n * 1.5) : 5;
      const golden = Math.PI * (3 - Math.sqrt(5));
      for (let i = 0; i < n; i++) {
        const yy = 1 - (i / Math.max(1, n - 1)) * 1.4;
        const rrr = Math.sqrt(Math.max(0, 1 - yy * yy));
        const th = i * golden + r() * 0.7;
        const k = o.close ? 0.6 + 0.38 * r() : 0.5 + 0.1 * r();
        const px = cx + Math.cos(th) * rrr * rx * k;
        const py = cy + yy * ry * (o.close ? 0.8 : 0.55) - (isBirch ? 0.03 : 0) + (r() - 0.5) * 0.04;
        const pz = cz + Math.sin(th) * rrr * rz * k;
        const lr = (o.close ? shape.lr * 0.8 : shape.lr * 1.9) * (0.75 + 0.55 * r());
        softLump(b, px, py, pz, lr, lr * (isBirch ? 1.15 : 0.84), o.close ? 9 : 6, r, pal);
      }
      if (o.close) {
        // outer ring of smaller masses: break up faceted "broccoli" clusters up close
        const nOuter = Math.round(shape.n * 1.2);
        for (let i = 0; i < nOuter; i++) {
          const yy = 1 - (i / Math.max(1, nOuter - 1)) * 1.4;
          const rrr = Math.sqrt(Math.max(0, 1 - yy * yy));
          const th = i * golden + 1.3 + r() * 0.7;
          const k = 0.92 + 0.14 * r();
          const px = cx + Math.cos(th) * rrr * rx * k;
          const py = cy + yy * ry * 0.8 - (isBirch ? 0.03 : 0) + (r() - 0.5) * 0.04;
          const pz = cz + Math.sin(th) * rrr * rz * k;
          const lr = shape.lr * 0.55 * (0.75 + 0.55 * r());
          softLump(b, px, py, pz, lr, lr * (isBirch ? 1.15 : 0.84), 9, r, pal);
        }
      }
      // the heart: a mass to close the gaps from below
      softLump(b, cx, cy - ry * 0.15, cz, rx * 0.6, ry * 0.55, o.close ? 9 : 5, r, pal, 0.85);
      crownShade(b, from, cy, ry, Math.max(rx, rz) + shape.lr, 0.55);
      markLeaves(b, from);
      return b;
    }
  }
}

// ---------------------------------------------------------------------------
// The material
// ---------------------------------------------------------------------------

/** The sun the foliage glows with when backlit (set per frame). */
export class FoliageLight {
  sunDir = new Vector3(0, 1, 0); // surface -> sun
  sunColor = new Color3(1, 1, 1);
  /** (final review #43) an estate's scene: only a crown within ~9 m of the camera dissolves (elsewhere 5-20 m, as
   *  ever; the user decides on the A/B). Set before the material first compiles. */
  nearCrowns = false;
}

export class FoliagePlugin extends MaterialPluginBase {
  private readonly light: FoliageLight;
  constructor(material: Material, light: FoliageLight) {
    super(material, 'NatureFoliage', 245, { NATFOLIAGE: false, NATNEARCROWN: false }, false);
    this.light = light;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'NatureFoliagePlugin';
  }
  override isCompatible(l: ShaderLanguage): boolean {
    return l === ShaderLanguage.GLSL;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(d: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    d['NATFOLIAGE'] = true;
    d['NATNEARCROWN'] = this.light.nearCrowns;
  }
  override getUniforms() {
    return {
      ubo: [
        { name: 'flSun', size: 4, type: 'vec4' },
        { name: 'flSunC', size: 4, type: 'vec4' },
      ],
      vertex: '',
      fragment: 'uniform vec4 flSun;\nuniform vec4 flSunC;',
    };
  }
  override bindForSubMesh(ub: UniformBuffer, _s: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const L = this.light;
    ub.updateFloat4('flSun', L.sunDir.x, L.sunDir.y, L.sunDir.z, 0);
    ub.updateFloat4('flSunC', L.sunColor.r, L.sunColor.g, L.sunColor.b, 1);
  }
  override getCustomCode(shaderType: string): Nullable<{ [p: string]: string }> {
    if (shaderType === 'vertex') {
      return {
        CUSTOM_VERTEX_DEFINITIONS: 'varying float vNatLeaf;',
        CUSTOM_VERTEX_MAIN_END: `
#ifdef VERTEXCOLOR
  vNatLeaf = 1.0 - colorUpdated.a;
#else
  vNatLeaf = 0.0;
#endif`,
      };
    }
    if (shaderType !== 'fragment') return null;
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `varying float vNatLeaf;\n${NAT_NOISE_GLSL}`,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: `
float flH = 0.0;
float flLeaf = 0.0;
{
  flLeaf = clamp(vNatLeaf, 0.0, 1.0);
  vec3 wp = vPositionW;
  float dist = length(vEyePosition.xyz - wp);
  // a crown (or a trunk) right at the camera dissolves, as the interior's
  // cutaway does, so it never fills the frame with a dark mass
  // (estates-scene2 look: from 20 m a tree at eye level stood stippled see-through; only a crown within ~9 m
  // dissolves - (final review #43) an estate's only at first; every wild-built scene since batch-1129b WP-BANKS)
#ifdef NATNEARCROWN
  if (dist < 9.0) {
    float keepK = smoothstep(3.0, 9.0, dist);
#else
  if (dist < 20.0) {
    float keepK = smoothstep(5.0, 20.0, dist);
#endif
    float dh = fract(sin(dot(floor(gl_FragCoord.xy), vec2(12.9898, 78.233))) * 43758.5453);
    if (dh > keepK) discard;
  }
  float fade = clamp(1.0 - dist / 160.0, 0.0, 1.0);
  // leaf sprays: soft dappled light and shade at two scales, no fine grain
  float n1 = natNoise3(wp * 1.25);
  float n2 = natNoise3(wp * 3.4 + 3.1);
  float clump = mix(0.5, n1 * 0.6 + n2 * 0.4, fade);
  float spray = smoothstep(0.28, 0.72, clump);
  baseColor.rgb *= mix(1.0, 0.7 + 0.55 * spray, flLeaf);
  // sunlit sprays go a touch yellow, the deep ones blue-green
  baseColor.rgb = mix(baseColor.rgb, baseColor.rgb * mix(vec3(0.9, 0.98, 1.02), vec3(1.06, 1.04, 0.86), spray), flLeaf * 0.7);
  // bark: vertical streaks on the wood
  float bk = natNoise3(vec3(wp.x * 11.0, wp.y * 1.3, wp.z * 11.0));
  baseColor.rgb *= mix(0.8 + 0.35 * bk, 1.0, flLeaf);
  flH = (clump * 0.12 * flLeaf + bk * 0.012 * (1.0 - flLeaf));
}`,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: bumpGlsl('flH', '120.0'),
      CUSTOM_FRAGMENT_BEFORE_FOG: `
{
  // the sun through the leaves, looking toward it
  float back = pow(max(dot(-viewDirectionW, normalize(flSun.xyz)), 0.0), 4.0);
  color.rgb += flLeaf * back * flSunC.rgb * baseColor.rgb * 0.9 * clamp(flSun.y * 4.0, 0.0, 1.0);
}`,
    };
  }
}

export interface NatureTreeMaterial {
  mat: StandardMaterial;
  wind: CountyTreePlugin;
  light: FoliageLight;
}

/** One material for every tree, bush and snag in a scene. */
export function natureTreeMaterial(scene: Scene, snow: SnowState): NatureTreeMaterial {
  const m = new StandardMaterial('mat:nature:trees', scene, true);
  m.diffuseColor = Color3.White();
  m.specularColor = Color3.Black();
  m.ambientColor = Color3.White();
  pinGlslLights(m, scene); // 8, or 7 on WebGPU's 12-buffer limit (gpuGate)
  const wind = new CountyTreePlugin(m);
  wind.amp = 0.012;
  const light = new FoliageLight();
  new FoliagePlugin(m, light);
  addSnow(m, snow, { hold: 1.35, drift: 3, bias: 0.06 });
  // the sky's cloud shade on the crowns, as on the ground under them
  addCloudShadow(m);
  return { mat: m, wind, light };
}
