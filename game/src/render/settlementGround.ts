import type {
  AbstractEngine,
  AbstractMesh,
  BaseTexture,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import { CLOUD_METRES, CLOUD_UNIFORMS, bindCloudShadow, cloudShadowCode } from './cloudShadow';
import { Color3, MaterialPluginBase, RawTexture, ShaderLanguage, Texture } from '@babylonjs/core';
import { addSnow, sceneSnow } from './snowCover';
import { kitGroundTexture } from './settlementKit';

/**
 * THE SETTLEMENT'S GROUND — turf, trodden earth, dirt lanes, cobbled streets
 * and the dark foot of every wall, drawn by the terrain itself.
 *
 * Why not road ribbons. The tier used to lay each street as a flat pale strip
 * a hand's breadth above the ground. A ribbon cannot blend into a textured
 * ground (its shoulder would have to paint the ground's own colour, and where
 * two ribbons cross, one ribbon's shoulder paints grass over the other's
 * road), its hard edge is the whole "painted line" look, and on a town's 4 m
 * terrain grid a ribbon draped on the 1 m heightfield is buried in one place
 * and floating in the next (the dashed lanes in a village's wide view).
 * Drawn BY the terrain, a lane cannot float, cannot z-fight, merges at every
 * junction for free, and takes a ragged, trodden edge from the same noise the
 * grass uses. It is also two draw calls fewer.
 *
 * How. A small field over the settlement (texel 0.25 m on castle grounds,
 * under 1 m on the largest town; at most 1024², ~5.6 MB with mips) holds, per
 * texel:
 *   R  distance beyond the edge of the nearest COBBLED surface (streets in a
 *      town's core, its arterials and king's road, the market square)
 *   G  distance beyond the edge of the nearest DIRT lane (tracks, door
 *      spurs, every lane of a village)
 *   B  wear — how trodden the ground is (yards, the bailey, round wells)
 *   A  contact — the dark foot of a wall, from the distance to the nearest
 *      building, tower or curtain footprint
 * R and G are SIGNED DISTANCES, not coverage: bilinear filtering of a
 * distance reconstructs an edge to a fraction of a texel, so a 1.3 m track
 * stays a track on a 0.86 m grid. Encoded so a ZEROED texel is plain turf
 * (distance 8 m, no wear, no contact) — VRAM pressure zeroing a mip level
 * then degrades to grass, never to a town paved end to end.
 *
 * The terrain's StandardMaterial gets a plugin (both shader languages, like
 * archSurface.ts) that samples the field and three of the kit's painted
 * tiles — turf, trodden earth, setts — in world metres. The vertex colour the
 * tier writes stays the ground's base tint (slope stone, coastal sand) and
 * the turf is multiplied over it.
 *
 * The same field answers the dressing's placement questions (how far to the
 * nearest road, the nearest wall) in O(1): see settlementDressing.ts.
 */

/** Stored distances are clamped to [NEAR, FAR] metres. */
const NEAR = -4;
const FAR = 8;
/** How far past a road's edge its distance is computed (beyond: FAR). */
const ROAD_REACH = 6;
/** How far past a footprint its distance is computed. */
const FOOT_REACH = 7;

const smooth01 = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

/** Integer hash to 0..1. */
function ihash(x: number, y: number, seed: number): number {
  let h = Math.imul(x | 0, 374761393) ^ Math.imul(y | 0, 668265263) ^ Math.imul(seed | 0, 2246822519);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

/** Smooth 2D value noise, 0..1, one lattice cell per unit. */
export function valueNoise(x: number, y: number, seed: number): number {
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  let fx = x - x0;
  let fy = y - y0;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const a = ihash(x0, y0, seed);
  const b = ihash(x0 + 1, y0, seed);
  const c = ihash(x0, y0 + 1, seed);
  const d = ihash(x0 + 1, y0 + 1, seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
}

/** An oriented rectangle on the ground: centre, unit axes u and v, half
 *  extents along each. */
export interface GroundRect {
  x: number;
  z: number;
  ux: number;
  uz: number;
  vx: number;
  vz: number;
  hw: number;
  hl: number;
}

export interface GroundDisc {
  x: number;
  z: number;
  r: number;
}

/** A four-cornered ring with right angles as an oriented rect, else null. */
function rectOfRing(p: [number, number][]): GroundRect | null {
  const ex = p[1][0] - p[0][0];
  const ez = p[1][1] - p[0][1];
  const fx = p[3][0] - p[0][0];
  const fz = p[3][1] - p[0][1];
  const le = Math.hypot(ex, ez);
  const lf = Math.hypot(fx, fz);
  if (le < 1e-6 || lf < 1e-6) return null;
  // right-angled at p0, and p2 closes the parallelogram
  if (Math.abs(ex * fx + ez * fz) > 1e-3 * le * lf) return null;
  if (Math.hypot(p[0][0] + ex + fx - p[2][0], p[0][1] + ez + fz - p[2][1]) > 1e-3 * (le + lf)) return null;
  return {
    x: p[0][0] + (ex + fx) / 2,
    z: p[0][1] + (ez + fz) / 2,
    ux: ex / le,
    uz: ez / le,
    vx: fx / lf,
    vz: fz / lf,
    hw: le / 2,
    hl: lf / 2,
  };
}

/** Signed distance from (px, pz) to an oriented rect (negative inside). */
export function rectDistance(r: GroundRect, px: number, pz: number): number {
  const dx = px - r.x;
  const dz = pz - r.z;
  const qx = Math.abs(dx * r.ux + dz * r.uz) - r.hw;
  const qz = Math.abs(dx * r.vx + dz * r.vz) - r.hl;
  const ox = Math.max(qx, 0);
  const oz = Math.max(qz, 0);
  return Math.hypot(ox, oz) + Math.min(Math.max(qx, qz), 0);
}

/** The world-space bounding half-extents of an oriented rect. */
const rectReach = (r: GroundRect): [number, number] => [
  Math.abs(r.ux) * r.hw + Math.abs(r.vx) * r.hl,
  Math.abs(r.uz) * r.hw + Math.abs(r.vz) * r.hl,
];

export class GroundField {
  readonly texel: number;
  readonly W: number;
  readonly H: number;
  /** Distance beyond the nearest cobbled edge, metres. */
  readonly cob: Float32Array;
  /** Distance beyond the nearest dirt lane's edge, metres. */
  readonly dirt: Float32Array;
  /** Distance to the nearest building/wall/tower footprint, metres. */
  readonly foot: Float32Array;
  /** Explicit wear stamps, 0..1 (yards, the bailey, wells). */
  readonly wear: Float32Array;

  constructor(extentX: number, extentZ: number) {
    const texel = Math.max(0.25, Math.max(extentX, extentZ) / 1024);
    // Rows a multiple of 64 texels (256 bytes): every backend's upload path
    // is happy with that, and it costs a few texels of margin.
    this.W = Math.max(64, Math.ceil(extentX / texel / 64) * 64);
    this.H = Math.max(64, Math.ceil(extentZ / texel / 64) * 64);
    this.texel = texel;
    const n = this.W * this.H;
    this.cob = new Float32Array(n).fill(FAR);
    this.dirt = new Float32Array(n).fill(FAR);
    this.foot = new Float32Array(n).fill(FAR);
    this.wear = new Float32Array(n);
  }

  /** Width and depth the field covers, in metres (>= the extent asked for). */
  get spanX(): number {
    return this.W * this.texel;
  }
  get spanZ(): number {
    return this.H * this.texel;
  }

  private col(x: number): number {
    return Math.min(this.W - 1, Math.max(0, Math.floor(x / this.texel)));
  }
  private row(z: number): number {
    return Math.min(this.H - 1, Math.max(0, Math.floor(z / this.texel)));
  }
  private at(x: number, z: number): number {
    return this.row(z) * this.W + this.col(x);
  }

  /** Nearest-texel distance to the nearest road edge (either surface). */
  roadAt(x: number, z: number): number {
    const i = this.at(x, z);
    return Math.min(this.cob[i], this.dirt[i]);
  }
  /** Nearest-texel distance to the nearest footprint (negative inside). */
  footAt(x: number, z: number): number {
    return this.foot[this.at(x, z)];
  }

  /**
   * A road segment's signed distance, min'd into `target`. The half-width
   * wanders by +-`wobble` (a fraction) along a smooth noise of the ground
   * position, so a lane is not ruled. The wobble is only evaluated near the
   * edge — farther out the nominal width is as good as exact.
   */
  segment(target: Float32Array, ax: number, az: number, bx: number, bz: number, hw: number, wobble: number, seed: number): void {
    const dx = bx - ax;
    const dz = bz - az;
    const len2 = dx * dx + dz * dz;
    const reach = hw * (1 + wobble) + ROAD_REACH;
    const t = this.texel;
    const c0 = this.col(Math.min(ax, bx) - reach);
    const c1 = this.col(Math.max(ax, bx) + reach);
    const r0 = this.row(Math.min(az, bz) - reach);
    const r1 = this.row(Math.max(az, bz) + reach);
    const edge = hw * (1 + wobble) + 1;
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      const base = r * this.W;
      for (let c = c0; c <= c1; c++) {
        const px = (c + 0.5) * t;
        let s = len2 > 1e-9 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
        s = s < 0 ? 0 : s > 1 ? 1 : s;
        const qx = ax + dx * s;
        const qz = az + dz * s;
        const dist = Math.hypot(px - qx, pz - qz);
        let h = hw;
        if (dist < edge && wobble > 0) h = hw * (1 + wobble * (valueNoise(qx / 13, qz / 13, seed) * 2 - 1));
        const d = dist - h;
        const i = base + c;
        if (d < target[i]) target[i] = d < NEAR ? NEAR : d;
      }
    }
  }

  /** An oriented rect's signed distance, min'd into `target`. */
  rect(target: Float32Array, q: GroundRect, reach: number): void {
    const [ex, ez] = rectReach(q);
    const t = this.texel;
    const c0 = this.col(q.x - ex - reach);
    const c1 = this.col(q.x + ex + reach);
    const r0 = this.row(q.z - ez - reach);
    const r1 = this.row(q.z + ez + reach);
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      const base = r * this.W;
      for (let c = c0; c <= c1; c++) {
        const d = rectDistance(q, (c + 0.5) * t, pz);
        const i = base + c;
        if (d < target[i]) target[i] = d < NEAR ? NEAR : d;
      }
    }
  }

  /** A disc's signed distance, min'd into `target`. */
  disc(target: Float32Array, q: GroundDisc, reach: number): void {
    const t = this.texel;
    const e = q.r + reach;
    const c0 = this.col(q.x - e);
    const c1 = this.col(q.x + e);
    const r0 = this.row(q.z - e);
    const r1 = this.row(q.z + e);
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      const base = r * this.W;
      for (let c = c0; c <= c1; c++) {
        const d = Math.hypot((c + 0.5) * t - q.x, pz - q.z) - q.r;
        const i = base + c;
        if (d < target[i]) target[i] = d < NEAR ? NEAR : d;
      }
    }
  }

  /** Footprints: the buildings, towers and curtains standing on the ground. */
  footRect(q: GroundRect): void {
    this.rect(this.foot, q, FOOT_REACH);
  }
  footDisc(q: GroundDisc): void {
    this.disc(this.foot, q, FOOT_REACH);
  }
  /** A footprint of any simple polygon (even-odd inside test): the rooms of
   *  a building drawn by another tier, which are not all rectangles. A
   *  four-cornered ring with right angles goes through `footRect`. */
  footPolygon(poly: [number, number][]): void {
    if (poly.length === 4) {
      const q = rectOfRing(poly);
      if (q) {
        this.footRect(q);
        return;
      }
    }
    this.polygon(this.foot, poly, FOOT_REACH);
  }

  /** Texels inside a castle's paved COURT (courtPolygon); null until one is laid. */
  court: Uint8Array | null = null;

  /** A castle's COURT (PLAN_WILD W6, castleCourts.servedCourts): paved as the setts are (its signed distance in
   *  `cob`, so the old ground cobbles it too) and marked in `court`, the floor wild lays the interior's open-air
   *  stone on (field U's `court`). */
  courtPolygon(poly: [number, number][]): void {
    this.court ??= new Uint8Array(this.W * this.H);
    this.polygon(this.cob, poly, 6, this.court);
  }

  /** Lift the paving off an oriented rect: a kitchen garden in a court keeps its tilled earth. */
  unpaveRect(q: GroundRect): void {
    const [ex, ez] = rectReach(q);
    const t = this.texel;
    for (let r = this.row(q.z - ez); r <= this.row(q.z + ez); r++) {
      for (let c = this.col(q.x - ex); c <= this.col(q.x + ex); c++) {
        const d = rectDistance(q, (c + 0.5) * t, (r + 0.5) * t);
        if (d >= 0) continue;
        const i = r * this.W + c;
        this.cob[i] = Math.max(this.cob[i], -d);
        if (this.court) this.court[i] = 0;
      }
    }
  }

  /** Any simple polygon's signed distance (even-odd inside test), min'd into `target`; `mark` set inside it. */
  private polygon(target: Float32Array, poly: [number, number][], reach: number, mark?: Uint8Array): void {
    const n = poly.length;
    if (n < 3) return;
    const xs = poly.map((p) => p[0]);
    const zs = poly.map((p) => p[1]);
    const t = this.texel;
    const c0 = this.col(Math.min(...xs) - reach);
    const c1 = this.col(Math.max(...xs) + reach);
    const r0 = this.row(Math.min(...zs) - reach);
    const r1 = this.row(Math.max(...zs) + reach);
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const px = (c + 0.5) * t;
        let d2 = Infinity;
        let inside = false;
        for (let k = 0, j = n - 1; k < n; j = k++) {
          const ax = poly[j][0];
          const az = poly[j][1];
          const ex = poly[k][0] - ax;
          const ez = poly[k][1] - az;
          const l2 = ex * ex + ez * ez || 1;
          let u = ((px - ax) * ex + (pz - az) * ez) / l2;
          u = u < 0 ? 0 : u > 1 ? 1 : u;
          const qx = px - (ax + ex * u);
          const qz = pz - (az + ez * u);
          const dd = qx * qx + qz * qz;
          if (dd < d2) d2 = dd;
          if (az > pz !== az + ez > pz && px < ax + ((pz - az) * ex) / (ez || 1e-12)) inside = !inside;
        }
        const d = inside ? -Math.sqrt(d2) : Math.sqrt(d2);
        const i = r * this.W + c;
        if (d < target[i]) target[i] = d < NEAR ? NEAR : d;
        if (mark && inside) mark[i] = 1;
      }
    }
  }

  /** Wear: `amount` inside the shape, feathering to nothing `feather` metres
   *  outside it (max'd with what is there). */
  wearRect(q: GroundRect, amount: number, feather: number): void {
    const [ex, ez] = rectReach(q);
    const t = this.texel;
    const c0 = this.col(q.x - ex - feather);
    const c1 = this.col(q.x + ex + feather);
    const r0 = this.row(q.z - ez - feather);
    const r1 = this.row(q.z + ez + feather);
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const d = rectDistance(q, (c + 0.5) * t, pz);
        const w = amount * (1 - smooth01(0, feather, d));
        const i = r * this.W + c;
        if (w > this.wear[i]) this.wear[i] = w;
      }
    }
  }
  wearDisc(q: GroundDisc, amount: number, feather: number): void {
    const t = this.texel;
    const e = q.r + feather;
    const c0 = this.col(q.x - e);
    const c1 = this.col(q.x + e);
    const r0 = this.row(q.z - e);
    const r1 = this.row(q.z + e);
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const d = Math.hypot((c + 0.5) * t - q.x, pz - q.z) - q.r;
        const w = amount * (1 - smooth01(0, feather, d));
        const i = r * this.W + c;
        if (w > this.wear[i]) this.wear[i] = w;
      }
    }
  }
  /** Wear inside a convex polygon (the bailey), feathered inward-and-out. */
  wearPolygon(poly: [number, number][], amount: number, feather: number): void {
    if (poly.length < 3) return;
    const xs = poly.map((p) => p[0]);
    const zs = poly.map((p) => p[1]);
    const t = this.texel;
    const c0 = this.col(Math.min(...xs) - feather);
    const c1 = this.col(Math.max(...xs) + feather);
    const r0 = this.row(Math.min(...zs) - feather);
    const r1 = this.row(Math.max(...zs) + feather);
    const n = poly.length;
    for (let r = r0; r <= r1; r++) {
      const pz = (r + 0.5) * t;
      for (let c = c0; c <= c1; c++) {
        const px = (c + 0.5) * t;
        // signed distance to a convex polygon: max over edge half-planes
        let inside = true;
        let dEdge = Infinity;
        for (let k = 0; k < n; k++) {
          const [ax, az] = poly[k];
          const [bx, bz] = poly[(k + 1) % n];
          const ex = bx - ax;
          const ez = bz - az;
          const l2 = ex * ex + ez * ez || 1;
          let s = ((px - ax) * ex + (pz - az) * ez) / l2;
          s = s < 0 ? 0 : s > 1 ? 1 : s;
          dEdge = Math.min(dEdge, Math.hypot(px - (ax + ex * s), pz - (az + ez * s)));
          // counter-clockwise hull: inside is to the left of every edge
          if (ex * (pz - az) - ez * (px - ax) < 0) inside = false;
        }
        const d = inside ? -dEdge : dEdge;
        const w = amount * (1 - smooth01(-feather, feather, d));
        const i = r * this.W + c;
        if (w > this.wear[i]) this.wear[i] = w;
      }
    }
  }

  /**
   * Pack the field into RGBA bytes. `nearWear` is the wear a building lends
   * the ground round it (a yard, a doorstep), fading over `nearReach` metres.
   */
  pack(nearWear: number, nearReach: number, contactReach: number): Uint8Array {
    const n = this.W * this.H;
    const out = new Uint8Array(n * 4);
    const enc = (d: number) => Math.round(Math.min(1, Math.max(0, (FAR - d) / (FAR - NEAR))) * 255);
    for (let i = 0; i < n; i++) {
      const f = this.foot[i];
      const w = Math.max(this.wear[i], nearWear * (1 - smooth01(0, nearReach, f)));
      const c = f <= 0 ? 1 : Math.pow(1 - smooth01(0, contactReach, f), 1.6);
      const o = i * 4;
      out[o] = enc(this.cob[i]);
      out[o + 1] = enc(this.dirt[i]);
      out[o + 2] = Math.round(Math.min(1, w) * 255);
      out[o + 3] = Math.round(c * 255);
    }
    return out;
  }
}

/** Counter-clockwise convex hull (x right, z "up" in the plane). */
export function convexHull(pts: [number, number][]): [number, number][] {
  const p = [...pts].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (p.length < 3) return p;
  const cross = (o: [number, number], a: [number, number], b: [number, number]) =>
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower: [number, number][] = [];
  for (const q of p) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], q) <= 0) lower.pop();
    lower.push(q);
  }
  const upper: [number, number][] = [];
  for (let i = p.length - 1; i >= 0; i--) {
    const q = p[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], q) <= 0) upper.pop();
    upper.push(q);
  }
  upper.pop();
  lower.pop();
  return lower.concat(upper);
}

// ---------------------------------------------------------------------------
// The material plugin
// ---------------------------------------------------------------------------

/** What the ground looks like: tile sizes (metres per repeat) and colours.
 *  Albedo-like, tuned under the house grade (ACES, exposure 1.45). */
export interface GroundLook {
  grassTile: number;
  dirtTile: number;
  cobbleTile: number;
  /** The turf tile read again at this scale for the macro drift. */
  macroTile: number;
  dry: Color3;
  earthA: Color3;
  earthB: Color3;
  dust: Color3;
  stone: Color3;
  joint: Color3;
  /** How dark a wall's foot goes (0..1). */
  contact: number;
  /** Relief of the setts and the dirt, metres (surface-gradient bump). */
  bump: number;
  /** Metres of raggedness on a lane's edge. */
  edgeNoise: number;
}

export const GROUND_LOOK: GroundLook = {
  grassTile: 3.1,
  dirtTile: 2.7,
  cobbleTile: 2.2,
  macroTile: 71,
  dry: new Color3(0.6, 0.56, 0.36),
  earthA: new Color3(0.56, 0.47, 0.35),
  earthB: new Color3(0.53, 0.49, 0.41),
  dust: new Color3(0.68, 0.6, 0.46),
  stone: new Color3(0.74, 0.7, 0.62),
  joint: new Color3(0.5, 0.44, 0.34),
  contact: 0.55,
  bump: 0.035,
  edgeNoise: 0.7,
};

/** Past this distance (metres) the ground's relief fades out. */
const BUMP_FADE = 160;

interface GroundTextures {
  mask: BaseTexture;
  grass: BaseTexture;
  dirt: BaseTexture;
  cobble: BaseTexture;
}

class GroundSurfacePlugin extends MaterialPluginBase {
  private readonly t0 = performance.now();
  private readonly tex: GroundTextures;
  private readonly rect: [number, number, number, number];
  private readonly look: GroundLook;

  constructor(material: Material, tex: GroundTextures, rect: [number, number, number, number], look: GroundLook) {
    // Registered by hand after the fields are set, as archSurface.ts does:
    // the manager asks for the custom code while it adds a plugin.
    super(material, 'GroundSurface', 220, { GROUNDSURF: false, SNOWMASK: false }, false);
    this.tex = tex;
    this.rect = rect;
    this.look = look;
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'GroundSurfacePlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.tex.mask.isReady() && this.tex.grass.isReady() && this.tex.dirt.isReady() && this.tex.cobble.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _scene: Scene, _mesh: AbstractMesh): void {
    defines['GROUNDSURF'] = true;
    // lying snow (snowCover.ts) asks this ground how readily it holds it
    defines['SNOWMASK'] = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push('gndMaskTex', 'gndGrassTex', 'gndDirtTex', 'gndCobTex');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.tex.mask, this.tex.grass, this.tex.dirt, this.tex.cobble);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.tex.mask || texture === this.tex.grass || texture === this.tex.dirt || texture === this.tex.cobble;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    const names = ['gndRect', 'gndTile', 'gndDry', 'gndEarthA', 'gndEarthB', 'gndDust', 'gndStone', 'gndJoint', 'gndParams', ...CLOUD_UNIFORMS];
    return {
      ubo: names.map((name) => ({ name, size: 4, type: 'vec4' })),
      vertex: '',
      fragment: names.map((n) => `uniform vec4 ${n};`).join('\n'),
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    bindCloudShadow(uniformBuffer, scene, { ...CLOUD_METRES, mode: 'light' }, this.t0);
    const L = this.look;
    const [x0, z0, sx, sz] = this.rect;
    uniformBuffer.updateFloat4('gndRect', x0, z0, 1 / sx, 1 / sz);
    uniformBuffer.updateFloat4('gndTile', 1 / L.grassTile, 1 / L.dirtTile, 1 / L.cobbleTile, 1 / L.macroTile);
    const c = (name: string, k: Color3) => uniformBuffer.updateFloat4(name, k.r, k.g, k.b, 1);
    c('gndDry', L.dry);
    c('gndEarthA', L.earthA);
    c('gndEarthB', L.earthB);
    c('gndDust', L.dust);
    c('gndStone', L.stone);
    c('gndJoint', L.joint);
    uniformBuffer.updateFloat4('gndParams', L.contact, L.bump, L.edgeNoise, 0);
    uniformBuffer.setTexture('gndMaskTex', this.tex.mask);
    uniformBuffer.setTexture('gndGrassTex', this.tex.grass);
    uniformBuffer.setTexture('gndDirtTex', this.tex.dirt);
    uniformBuffer.setTexture('gndCobTex', this.tex.cobble);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    const wgsl = shaderLanguage === ShaderLanguage.WGSL;
    // One body, two dialects: the arithmetic is identical and only the
    // declarations, the sampling call and the uniform/varying access differ.
    const U = (n: string) => (wgsl ? `uniforms.${n}` : n);
    const S = (tex: string, uv: string) =>
      wgsl ? `textureSample(${tex}, ${tex}Sampler, ${uv})` : `texture2D(${tex}, ${uv})`;
    const v4 = wgsl ? 'vec4f' : 'vec4';
    const v3 = wgsl ? 'vec3f' : 'vec3';
    const v2 = wgsl ? 'vec2f' : 'vec2';
    const F = (n: string) => (wgsl ? `var ${n}: f32` : `float ${n}`);
    const L4 = (n: string) => (wgsl ? `let ${n}: vec4f` : `vec4 ${n}`);
    const L3 = (n: string) => (wgsl ? `var ${n}: vec3f` : `vec3 ${n}`);
    const Lf = (n: string) => (wgsl ? `let ${n}: f32` : `float ${n}`);
    const pos = wgsl ? 'fragmentInputs.vPositionW' : 'vPositionW';

    // The sky's cloud shade scales the sun on this ground (cloudShadow.ts).
    const cloud = cloudShadowCode(wgsl, 'light');
    let defs = cloud.defs;
    for (const t of ['gndMaskTex', 'gndGrassTex', 'gndDirtTex', 'gndCobTex']) {
      defs += wgsl ? `var ${t}Sampler: sampler;\nvar ${t}: texture_2d<f32>;\n` : `uniform sampler2D ${t};\n`;
    }

    const body = `
${F('gndH')} = 0.0;
${F('gndK')} = 0.0;
${F('snowMaskVar')} = 1.0;
{
  ${wgsl ? 'let gP: vec2f' : 'vec2 gP'} = ${pos}.xz;
  ${L4('gM')} = ${S('gndMaskTex', `(gP - ${U('gndRect')}.xy) * ${U('gndRect')}.zw`)};
  ${L4('gG')} = ${S('gndGrassTex', `gP * ${U('gndTile')}.x`)};
  // Two reads of the turf tile's smooth noise at incommensurate scales, one
  // turned 37 degrees, so neither tile's repeat lines up into a pattern.
  ${wgsl ? 'let gR: vec2f' : 'vec2 gR'} = ${v2}(gP.x * 0.7986 - gP.y * 0.6018, gP.x * 0.6018 + gP.y * 0.7986);
  ${L4('gMid')} = ${S('gndGrassTex', `gR * (${U('gndTile')}.w * 3.1) + ${v2}(0.37, 0.61)`)};
  ${L4('gMac')} = ${S('gndGrassTex', `gP * ${U('gndTile')}.w`)};
  ${L4('gD')} = ${S('gndDirtTex', `gP * ${U('gndTile')}.y`)};
  ${L4('gC')} = ${S('gndCobTex', `gP * ${U('gndTile')}.z`)};
  ${Lf('nMac')} = gMac.b;
  ${Lf('nMid')} = gMid.b;
  ${Lf('nFine')} = gG.b;
  // turf over the tier's base tint: grain, a drift of tone, dry blades
  ${Lf('dryAmt')} = gG.g * (0.12 + 0.5 * smoothstep(0.45, 0.8, nMac * 0.5 + nMid * 0.5));
  ${L3('grass')} = mix(baseColor.rgb, ${U('gndDry')}.rgb, dryAmt * 0.7);
  grass = grass * (gG.r * 1.6) * (0.92 + 0.16 * nMac) * (0.94 + 0.12 * nMid);
  // lanes and paving: distances beyond the edge, metres, ragged by the noise
  ${Lf('dCob')} = 8.0 - 12.0 * gM.r + (nFine - 0.5) * ${U('gndParams')}.z * 0.5;
  ${Lf('dDrt')} = 8.0 - 12.0 * gM.g + (nFine - 0.5) * ${U('gndParams')}.z + (nMid - 0.5) * 0.35;
  ${Lf('cob')} = 1.0 - smoothstep(-0.05, 0.1, dCob);
  ${Lf('drt')} = 1.0 - smoothstep(-0.12, 0.2, dDrt);
  // wear: the field's own, a trodden verge along every lane, an earth margin
  // round the paving — then broken into patches by the noise
  ${Lf('verge')} = (1.0 - smoothstep(0.0, 1.6, dDrt)) * 0.62;
  ${Lf('margin')} = (1.0 - smoothstep(0.0, 1.0, dCob)) * 0.8;
  ${Lf('wr')} = max(gM.b, max(verge, margin));
  ${Lf('wt')} = wr + (nMid - 0.5) * 0.6 + (nFine - 0.5) * 0.16;
  ${Lf('trod')} = smoothstep(0.1, 0.45, wt);
  ${Lf('bare')} = smoothstep(0.42, 0.68, wt);
  grass = mix(grass, grass * ${v3}(0.9, 0.87, 0.78) + ${U('gndDry')}.rgb * 0.07, trod * 0.7);
  ${L3('earth')} = mix(${U('gndEarthA')}.rgb, ${U('gndEarthB')}.rgb, nMid) * (gD.r * 1.6);
  ${L3('col')} = mix(grass, earth, bare);
  // CUT ROCK where bare ground stands steep (a dry ditch's faces, K1): the
  // earth tile's grain over a dulled stone, banded by the beds it was cut
  // through; bare earth where it eases off. No turf holds on it.
  ${Lf('steep')} = 1.0 - smoothstep(0.6, 0.84, normalW.y);
  ${Lf('beds')} = 0.86 + 0.14 * sin(${pos}.y * 4.3 + nMid * 5.0 + nFine * 1.5);
  ${L3('rock')} = mix(${U('gndStone')}.rgb * 0.66, earth * 0.8, 0.12 + 0.3 * nMid) * (gD.r * 1.5) * beds;
  col = mix(col, rock, bare * steep);
  ${L3('dust')} = ${U('gndDust')}.rgb * (gD.r * 1.6) * (0.9 + 0.2 * nMac);
  // a lane is lighter down its trodden middle than at its edge
  dust = dust * (0.9 + 0.12 * smoothstep(0.0, 0.8, -dDrt));
  col = mix(col, dust, drt);
  // each sett its own warm or cool cast (the tile's B on a stone, K4)
  ${L3('sHue')} = mix(${v3}(1.05, 1.0, 0.92), ${v3}(0.94, 0.99, 1.07), gC.b);
  ${L3('setts')} = mix(${U('gndStone')}.rgb * (gC.r * 1.6) * (0.88 + 0.24 * nMid) * sHue, ${U('gndJoint')}.rgb * (gC.b * 1.6), gC.g);
  // dust and mud lie in drifts over the setts
  setts = mix(setts, dust, 0.35 * smoothstep(0.35, 0.8, nMid * 0.6 + nFine * 0.4));
  // and where the square is busiest, trodden mud in the joints and over them
  setts = mix(setts, earth * 0.85, gM.b * 0.55 * smoothstep(0.3, 0.75, nMac * 0.5 + nMid * 0.5));
  col = mix(col, setts, cob);
  // the dark foot of every wall
  col = col * (1.0 - ${U('gndParams')}.x * gM.a);
  baseColor = ${v4}(col, baseColor.a);
  gndH = mix(gD.r * 0.5, gC.r * (1.0 - gC.g), cob);
  gndK = ${U('gndParams')}.y * max(cob, 0.3 * max(drt, bare));
  // lying snow: setts and trodden lanes hold less than turf (trodden, swept,
  // dark with the town's warmth), so the streets read through the white
  snowMaskVar = clamp(1.0 - 0.55 * cob - 0.4 * drt * (1.0 - cob) - 0.25 * bare, 0.2, 1.0);
}`;

    // Surface-gradient bump from the painted height (archSurface.ts): no
    // tangents, no normal map, no extra vertex buffer. Outside any branch —
    // derivatives need uniform control flow, and WGSL enforces it.
    const bump = wgsl
      ? `
{
  let gDpx: vec3f = dpdx(fragmentInputs.vPositionW);
  let gDpy: vec3f = dpdy(fragmentInputs.vPositionW);
  let gHx: f32 = dpdx(gndH) * gndK;
  let gHy: f32 = dpdy(gndH) * gndK;
  let gR1: vec3f = cross(gDpy, normalW);
  let gR2: vec3f = cross(normalW, gDpx);
  let gDet: f32 = dot(gDpx, gR1);
  let gRaw: vec3f = abs(gDet) * normalW - sign(gDet) * (gHx * gR1 + gHy * gR2);
  let gN: vec3f = select(normalW, normalize(gRaw), abs(gDet) > 1e-12 && gndK > 0.0);
  let gFade: f32 = clamp(1.0 - length(scene.vEyePosition.xyz - fragmentInputs.vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, gN, gFade));
}`
      : `
{
  vec3 gDpx = dFdx(vPositionW);
  vec3 gDpy = dFdy(vPositionW);
  float gHx = dFdx(gndH) * gndK;
  float gHy = dFdy(gndH) * gndK;
  vec3 gR1 = cross(gDpy, normalW);
  vec3 gR2 = cross(normalW, gDpx);
  float gDet = dot(gDpx, gR1);
  vec3 gRaw = abs(gDet) * normalW - sign(gDet) * (gHx * gR1 + gHy * gR2);
  vec3 gN = (abs(gDet) > 1e-12 && gndK > 0.0) ? normalize(gRaw) : normalW;
  float gFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / ${BUMP_FADE.toFixed(1)}, 0.0, 1.0);
  normalW = normalize(mix(normalW, gN, gFade));
}`;

    return {
      CUSTOM_FRAGMENT_DEFINITIONS: defs,
      CUSTOM_FRAGMENT_UPDATE_DIFFUSE: body,
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: bump + cloud.code,
    };
  }
}

/** VRAM pressure can zero a resident texture's upper mips (textureHeal.ts);
 *  a raw texture heals by re-uploading its bytes, on the same schedule. */
const EARLY_HEAL_FRAMES = new Set([10, 30, 90, 210, 450]);
function selfHealRaw(scene: Scene, tex: RawTexture, data: Uint8Array): void {
  let frame = 0;
  const obs = scene.onBeforeRenderObservable.add(() => {
    if (!tex.getInternalTexture()) {
      scene.onBeforeRenderObservable.remove(obs);
      return;
    }
    ++frame;
    if (EARLY_HEAL_FRAMES.has(frame) || frame % 900 === 0) tex.update(data);
  });
}

/**
 * Upload the field and dress the terrain's material with it. `material` is
 * the terrain's StandardMaterial (world/Heightfield.ts buildTerrainMesh).
 * `origin` is where the field's (0, 0) stands in the world — (0, 0) in the
 * settlement tier; a layout drawn translated elsewhere (the interior's castle
 * backdrop) says so here, since the shader reads the world position.
 */
export function applyGroundSurface(
  scene: Scene,
  material: Material,
  field: GroundField,
  data: Uint8Array,
  look: GroundLook = GROUND_LOOK,
  origin: [number, number] = [0, 0],
): void {
  const mask = RawTexture.CreateRGBATexture(
    data,
    field.W,
    field.H,
    scene,
    true,
    false,
    Texture.TRILINEAR_SAMPLINGMODE,
  );
  mask.name = 'tex:ground:field';
  mask.wrapU = Texture.CLAMP_ADDRESSMODE;
  mask.wrapV = Texture.CLAMP_ADDRESSMODE;
  selfHealRaw(scene, mask, data);
  new GroundSurfacePlugin(
    material,
    {
      mask,
      grass: kitGroundTexture(scene, 'grass'),
      dirt: kitGroundTexture(scene, 'dirt'),
      cobble: kitGroundTexture(scene, 'cobble'),
    },
    [origin[0], origin[1], field.spanX, field.spanZ],
    look,
  );
  // Lying snow (W4): the scene's one state, from the county's lying depth.
  // Laid by the generic plugin (priority 400, after this ground's colour)
  // and masked by `snowMaskVar` above.
  addSnow(material, sceneSnow(scene), { hold: 1.0 });
}
