import { RawTexture, Scene, Texture } from '@babylonjs/core';
import { selfHealUpload } from '../atlas/fields';
import type { WildLayout, WildRoad, XZ } from './layout';
import { altLineOf, highOf } from './layout';
import { bankPatch, riverBankSamples } from './riverBank';
import { hash2, insidePoly, lineDist, segDist, smooth01, waterLevelAt } from './layout';
import { fbm2, vnoise, type WildTerrain } from './terrain';
import type { NatureSpecies } from '../../render/natureTrees';

/**
 * THE WILD GROUND FIELDS — everything the ground shader and the ground cover
 * need to know about a place, baked once on the CPU into a few RGBA8 maps
 * over the map (and 100 m beyond it, so a road runs on into the fog):
 *
 *   A (2048², ~0.4 m; built ~0.8 m)  R distance to the nearest ROAD's centre line (0..16 m)
 *                      G that road's half width (0..8 m)
 *                      B distance to the nearest PATH's centre line (0..8 m)
 *                      A that path's half width (0..4 m)
 *   B (512²,  ~1.6 m)  R forest floor   G heath   B shore (sand/shingle)   A wet
 *   C (1024², ~0.8 m)  R wear (yards, doorsteps, the fold)
 *                      G contact (the dark foot of walls and stones)
 *                      B stony ground (talus, the skirts of outcrops)
 *                      A occlusion (hollows, the cliff's foot, under the canopy)
 *   D (512², ~1.6 m)   THE COAST (zero inland): R the wrack line (the dark
 *                      weed the tide leaves), G the storm ridge (the coarse
 *                      shingle thrown up highest), B salt-bitten turf (the
 *                      land the spray reaches), A the thrift and the
 *                      sea-campion in the turf at the shingle's edge
 *   E (512², ~1.6 m)   THE HIGH GROUND (zero in the lowland, S2): R a gully
 *                      (the ground's concavity over 18-36 m: snow lies on
 *                      longer there), G the scree apron (the broken stone
 *                      fanned out under a crag band), B the alpine turf
 *                      (how high, thin and brown the sward is), A unused
 *   COVER (1024²)      R grass  G bracken  B heather  A tall grass (marram on
 *                      the dunes, reed at fresh water — the cover mesh decides
 *                      which from B.B / B.A)
 *
 * Distances are stored as distances (not coverage): bilinear filtering of a
 * distance rebuilds a line to a fraction of a texel, so a 0.25 m cart rut is
 * crisp from a 0.4 m map. A zeroed texel decodes to "a road right here" —
 * so the encoding is inverted (255 = far), as the settlement ground does,
 * and VRAM pressure zeroing a mip fails to grass, never to road.
 *
 * The CPU side keeps the arrays, so placement (trees, rocks, cover) asks the
 * same field "how far to the nearest road?" in O(1).
 */

/** Worked ground laid on field C after the bake (WildFields.markGround, S3b). */
export interface GroundMark {
  x: number;
  z: number;
  /** A disc: full strength out to r0, gone by r1. A poly: the edge's fade (see markGround). */
  r0: number;
  r1: number;
  /** A ring: nothing inside this radius (the clamp's own foot). */
  ring?: number;
  /** An outline instead of a disc; `outside`: the ground round it out to r1 (and in it), else only within it. */
  poly?: XZ[];
  outside?: boolean;
  wear?: number;
  contact?: number;
  /** The occlusion it darkens to at full strength (1 = none). */
  occl?: number;
}

/**
 * BUILT GROUND (PLAN_WILD W1, THE SEAM): a town's or a castle's own ground,
 * rasterised by its GroundField (render/settlementLand.ts) and handed to wild
 * as a sixth field, U. Absent, wild runs as open country, byte for byte.
 */
export interface BuiltGround {
  /**
   * Field U, RGBA8 `n`² over the square from (x0, z0), `span` metres a side.
   * R PAVED: the distance beyond the nearest paved edge, d = 8 - 12 R
   * (GroundField's cob encoding: a zeroed texel is unpaved). G wear. B the
   * wall's foot (contact). A WHICH floor where R paves (BUILT_FLOOR; read at
   * the nearest texel, never blended between kinds).
   */
  field: { data: Uint8Array; n: number; x0: number; z0: number; span: number };
  /** Metres to the nearest footprint, plaza or court (<= 0 inside one). */
  keepOut(x: number, z: number): number;
  /** The built hull + 40 m (W5: a way's ruts and crown now go only where field U paves, not by this box). */
  extent: { x0: number; z0: number; x1: number; z1: number };
  /** The settlement dressing's trees: where they stand is its; wild draws them. */
  trees: readonly { sp: NatureSpecies; x: number; z: number; h: number }[];
  /** The y the settlement stands on (wild's altitude looks assume a pad at 0). */
  datumY: number;
  /** (PLAN_CT2 R4) Where the king's road is setts: a disc [x, z, r] and the road's way through it [tx, tz] (the
   *  setts' courses are laid across it); beyond the disc it is a local road's earth. */
  pave?: [number, number, number, number, number] | null;
  /** (PLAN_ESTATES E6) An estate's ploughland: each field's outline and its strips' way (degrees, town_plan's compass
   *  bearing). Laid into field T (WildFields.arable); absent everywhere else, so every other ground is unchanged. */
  fields?: { poly: readonly XZ[]; deg: number }[];
}
/** Field U's A: the floor R paves (setts by default, a street). Under a roof is for the CPU only. */
export const BUILT_FLOOR = { setts: 0, gravel: 64, flags: 128, court: 192, roof: 255 } as const;

export const ROAD_FAR = 16;
export const PATH_FAR = 8;
const MARGIN = 100; // metres of field beyond the map on every side
const WET_BANK = 0.85; // (estates-scene2 look) a steep bank by fresh water: its wet margin (earth, no rock)

export interface FieldRect {
  x0: number;
  z0: number;
  span: number; // square
}

export class WildFields {
  readonly rect: FieldRect;
  // A
  readonly aN: number;
  readonly roadD: Float32Array;
  readonly roadW: Float32Array;
  readonly pathD: Float32Array;
  readonly pathW: Float32Array;
  // B
  readonly bN: number;
  readonly forest: Float32Array;
  readonly heath: Float32Array;
  readonly shore: Float32Array;
  readonly wet: Float32Array;
  // D (the coast)
  readonly wrack: Float32Array;
  readonly ridge: Float32Array;
  readonly salt: Float32Array;
  readonly thrift: Float32Array;
  /** Metres from each heightmap sample to the sea (0 in it), on the heightmap's grid; null with no sea. */
  readonly seaDist: Float32Array | null;
  /** The beach's width here, metres from the waterline (the form's; 0 = no beach band). */
  readonly beachW: number;
  /** The coast's beach is shingle (by its form), not sand. */
  readonly shingly: boolean;
  // E (the high ground)
  readonly gully: Float32Array;
  readonly apron: Float32Array;
  readonly alpine: Float32Array;
  /** (PLAN_ESTATES E6) Field T (tN² over the rect, ~0.8 m; 1² with no fields): an estate's ploughland, 0 off it, else
   *  0.3 + 0.7 x its strips' way (0..180 deg). Its own map: at B's 2 m its balks and headlands stair-stepped. */
  readonly tN: number;
  readonly arable: Float32Array;
  /** 1 a mountain or pass, 0.45 the foothills, 0 the lowland (layout.highOf). */
  readonly high: number;
  /** The y the altitude is measured against (layout.altLineOf), or null in the lowland. */
  readonly altLine: number | null;
  /** The layout's snow line (all-year snow above it), or null. */
  readonly snowLine: number | null;
  // C
  readonly cN: number;
  readonly wear: Float32Array;
  readonly contact: Float32Array;
  readonly stony: Float32Array;
  readonly occl: Float32Array;
  // cover
  readonly vN: number;
  readonly cover: Uint8Array;

  constructor(
    readonly terrain: WildTerrain,
    readonly layout: WildLayout,
    quality: 'low' | 'medium' | 'high',
    /** A settlement's built ground (PLAN_WILD W1); null for open country. */
    readonly built: BuiltGround | null = null,
    /** (12-02) The caller lays the passes itself, a slice a frame (`lay()`): a town's backdrop round a house. */
    staged = false,
  ) {
    const t0 = performance.now();
    const span = Math.max(terrain.x1 - terrain.x0, terrain.z1 - terrain.z0) + 2 * MARGIN;
    this.rect = { x0: terrain.x0 - MARGIN, z0: terrain.z0 - MARGIN, span };
    // LOW (W4): smaller fields, every kind kept (their bakes are in metres, never texels)
    const low = quality === 'low';
    if (built) {
      // FIELD SIZES BY THE MAP'S SPAN (PLAN_WILD D2, W4): A ~0.8 m a texel at high and medium (a castle's
      // 840 m at 1024 drew its paths and roads as at 2048, measured), a step down at low (never under 512:
      // a ward's paths still read at 1.6 m, measured; a NARROW path's end fades out of a coarser A), C and
      // the cover ~0.8 m (C at 1.6 m lost its stony patches, measured: only low halves it); a city is not
      // drawn at a castle's texel, nor a castle at a city's
      const p2 = (m: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, 2 ** Math.ceil(Math.log2(span / m))));
      // (A to the NEAREST power of two: 840 m / 0.8 = 1050 is 1024, never rounded up to 2048)
      this.aN = Math.max(512, Math.min(2048, Math.max(512, 2 ** Math.round(Math.log2(span / 0.8)))) >> (low ? 1 : 0));
      this.cN = this.vN = p2(0.8, 512, 1024) >> (low ? 1 : 0);
      // (B/D/E too at low: the wood, heath, shore and high ground at ~3 m)
      this.bN = low ? 256 : 512;
    } else {
      this.bN = 512;
      // open country: today's sizes, byte for byte (the user's chosen look); low C and cover a step down
      // (A stays medium's: at 1024 a footpath's end faded short of the door, measured on wild_forest)
      this.aN = quality === 'high' ? 2048 : 1536;
      this.cN = this.vN = low ? 512 : 1024;
    }
    const nA = this.aN * this.aN;
    this.roadD = new Float32Array(nA).fill(ROAD_FAR);
    this.roadW = new Float32Array(nA);
    this.pathD = new Float32Array(nA).fill(PATH_FAR);
    this.pathW = new Float32Array(nA);
    const nB = this.bN * this.bN;
    this.forest = new Float32Array(nB);
    this.heath = new Float32Array(nB);
    this.shore = new Float32Array(nB);
    this.wet = new Float32Array(nB);
    this.wrack = new Float32Array(nB);
    this.ridge = new Float32Array(nB);
    this.salt = new Float32Array(nB);
    this.thrift = new Float32Array(nB);
    this.seaDist = layout.sea_level !== null ? landSeaDistance(terrain, layout.sea_level) : null;
    this.beachW = beachWidthOf(layout);
    this.shingly = shoreIsShingle(layout) === 1;
    const nC = this.cN * this.cN;
    this.wear = new Float32Array(nC);
    this.contact = new Float32Array(nC);
    this.stony = new Float32Array(nC);
    this.occl = new Float32Array(nC).fill(1);
    this.cover = new Uint8Array(this.vN * this.vN * 4);
    this.gully = new Float32Array(nB);
    this.apron = new Float32Array(nB);
    this.alpine = new Float32Array(nB);
    this.tN = built?.fields?.length ? (low ? 512 : 1024) : 1;
    this.arable = new Float32Array(this.tN * this.tN);
    this.high = highOf(layout);
    this.snowLine = typeof layout.snow_line === 'number' && Number.isFinite(layout.snow_line) ? layout.snow_line : null;
    // a settlement's datum lifts the foothills' notional line with it (a served snow line is already in its datum)
    const al = altLineOf(layout);
    this.altLine = al !== null && built && this.snowLine === null ? al + built.datumY : al;
    this.span = span;
    if (!staged) for (const _ of this.lay(t0));
  }

  private readonly span: number;

  /**
   * THE PASSES, in order. A generator so a caller with a frame to keep (the
   * town's backdrop round a house: castleBackdrop) can run them a slice at a
   * time; it yields every few dozen rows of the slow ones (the biomes, the
   * occlusion, the cover — ~0.6 s together on a town's 1 km map). The
   * constructor drains it at once unless `staged`.
   */
  *lay(t0 = performance.now()): Generator<void, void> {
    const layout = this.layout;
    const built = this.built;
    const span = this.span;
    yield* this.layLines();
    yield* this.layBiomes();
    yield;
    this.layCoast();
    yield;
    // a set-piece's pad keeps the shore's own ground (before the cover is laid on it)
    const site = layout.site;
    if (site && site.pad_r > 0) {
      // over the whole stage the piece clears (clear_r), not the pad alone: a turf slack
      // 20 m off the wreck still read as a green patch under it (S1b)
      const R = Math.max(site.pad_r, site.clear_r ?? 0) + 10;
      const m = this.matchRim((site.at ?? layout.center)[0], (site.at ?? layout.center)[1], R, site.pad_r);
      console.info(`[wild] a ${site.kind}'s stage keeps the ground round it: ${m ? 'matched' : 'left as it lies'} (r ${R} m)`);
    }
    yield* this.layWearAndContact();
    this.layRiverBanks();
    yield;
    yield* this.layHigh();
    yield;
    // (E6) an estate's fields in their own map T (~0.8 m, tN), each texel inside one its strips' way (the shader reads it
    // at the nearest texel). An open field is FURLONGS (~85-150 m blocks, a jittered Voronoi): each its strips' own way
    // (the field's, or across it, a few degrees off) and so its own crop; a grass balk between every two furlongs
    // (0), a furlong in eight lying fallow (0: grazed turf, wild's meadow). Rows filled by their crossings (a scanline).
    const code = (deg: number) => 0.3 + 0.7 * ((((deg % 180) + 180) % 180) / 180);
    (built?.fields ?? []).forEach((f, fi) => {
      // (E6 review: its furlongs cut by its own place, never one grid under every estate's first field)
      const fk = fi + (Math.abs(Math.round(f.poly[0][0] * 3.1 + f.poly[0][1] * 7.7)) % 9973);
      const N = this.tN;
      const r = this.rect;
      const sp = 85 + hash2(fk, 3, 71) * 65;
      // (the furlongs' seeds, one per sp-cell, hashed once each)
      const seeds = new Map<number, XZ>();
      const seedAt = (i: number, j: number): XZ => {
        const k = (i + 512) * 1024 + j + 512;
        let s = seeds.get(k);
        if (!s) seeds.set(k, (s = [(i + 0.15 + 0.7 * hash2(i, j, 72 + fk)) * sp, (j + 0.15 + 0.7 * hash2(i, j, 73 + fk)) * sp]));
        return s;
      };
      const zs = f.poly.map((p) => p[1]);
      const w0 = Math.max(0, Math.floor(((Math.min(...zs) - r.z0) / r.span) * N));
      const w1 = Math.min(N - 1, Math.ceil(((Math.max(...zs) - r.z0) / r.span) * N));
      for (let w = w0; w <= w1; w++) {
        const z = r.z0 + ((w + 0.5) / N) * r.span;
        const xs: number[] = [];
        for (let i = 0, j = f.poly.length - 1; i < f.poly.length; j = i++) {
          const [ax, az] = f.poly[j];
          const [bx, bz] = f.poly[i];
          if ((az > z) !== (bz > z)) xs.push(ax + ((z - az) / (bz - az)) * (bx - ax));
        }
        xs.sort((p, q) => p - q);
        for (let k = 0; k + 1 < xs.length; k += 2) {
          const c0 = Math.max(0, Math.ceil(((xs[k] - r.x0) / r.span) * N - 0.5));
          const c1 = Math.min(N - 1, Math.floor(((xs[k + 1] - r.x0) / r.span) * N - 0.5));
          for (let c = c0; c <= c1; c++) {
            const x = r.x0 + ((c + 0.5) / N) * r.span;
            const ci = Math.floor(x / sp);
            const cj = Math.floor(z / sp);
            let d1 = Infinity;
            let d2 = Infinity;
            let i1 = ci;
            let j1 = cj;
            let i2 = ci;
            let j2 = cj;
            for (let a = -1; a <= 1; a++) {
              for (let b = -1; b <= 1; b++) {
                const s = seedAt(ci + a, cj + b);
                const d = Math.hypot(x - s[0], z - s[1]);
                if (d < d1) {
                  d2 = d1;
                  i2 = i1;
                  j2 = j1;
                  d1 = d;
                  i1 = ci + a;
                  j1 = cj + b;
                } else if (d < d2) {
                  d2 = d;
                  i2 = ci + a;
                  j2 = cj + b;
                }
              }
            }
            if (d2 - d1 < 2.4 + 2.4 * hash2(i1 + i2, j1 + j2, 74 + fk)) continue;
            const turn = hash2(i1, j1, 75 + fk);
            if (turn > 0.875) continue;
            this.arable[w * N + c] = code(f.deg + (turn < 0.42 ? 90 : 0) + (hash2(i1, j1, 76 + fk) - 0.5) * 26);
          }
        }
      }
    });
    yield* this.layOcclusion();
    yield* this.layCover();
    console.info(`[wild] ground fields ${this.aN}/${this.bN}/${this.cN} px over ${Math.round(span)} m in ${Math.round(performance.now() - t0)} ms`);
  }

  // ---- coordinate helpers ---------------------------------------------------

  /** Texel index of (x, z) on an N² field (clamped). */
  idx(N: number, x: number, z: number): number {
    const r = this.rect;
    const c = Math.min(N - 1, Math.max(0, Math.floor(((x - r.x0) / r.span) * N)));
    const w = Math.min(N - 1, Math.max(0, Math.floor(((z - r.z0) / r.span) * N)));
    return w * N + c;
  }
  /**
   * Clear the cover (grass, bracken, heather, reed) out of oriented rects
   * (interiorNav's frame: local x (cos yaw, sin yaw), local z (-sin yaw,
   * cos yaw)), grown by `grow` metres: a set-piece is laid after the fields
   * were baked, and nothing grows up through a salt pan's brine, a hull or a
   * peat stack. True when a texel changed (the caller re-uploads `cover`).
   */
  clearCover(rects: readonly { x: number; z: number; hw: number; hl: number; yaw: number }[], grow = 0.3): boolean {
    const N = this.vN;
    const r = this.rect;
    let changed = false;
    for (const q of rects) {
      const R = Math.hypot(q.hw, q.hl) + grow;
      const c0 = Math.max(0, Math.floor(((q.x - R - r.x0) / r.span) * N));
      const c1 = Math.min(N - 1, Math.ceil(((q.x + R - r.x0) / r.span) * N));
      const w0 = Math.max(0, Math.floor(((q.z - R - r.z0) / r.span) * N));
      const w1 = Math.min(N - 1, Math.ceil(((q.z + R - r.z0) / r.span) * N));
      const cs = Math.cos(q.yaw);
      const sn = Math.sin(q.yaw);
      for (let w = w0; w <= w1; w++) {
        for (let c = c0; c <= c1; c++) {
          const [x, z] = this.at(N, c, w);
          const dx = x - q.x;
          const dz = z - q.z;
          if (Math.abs(dx * cs + dz * sn) > q.hw + grow || Math.abs(-dx * sn + dz * cs) > q.hl + grow) continue;
          const o = (w * N + c) * 4;
          if (this.cover[o] | this.cover[o + 1] | this.cover[o + 2] | this.cover[o + 3]) {
            this.cover[o] = this.cover[o + 1] = this.cover[o + 2] = this.cover[o + 3] = 0;
            changed = true;
          }
        }
      }
    }
    return changed;
  }

  /**
   * A HULL'S SCOUR AND STAIN: the sand round a wreck (or a boat drawn up) is
   * scoured into a dark wet hollow by every tide — the contact darkens a
   * ragged band out to `reach` metres round each rect, the hollow's
   * occlusion deepens it, and the ground there is the shore's (no turf).
   * True when anything changed (the caller re-uploads B and C).
   */
  stainUnder(rects: readonly { x: number; z: number; hw: number; hl: number; yaw: number }[], reach: number): boolean {
    let changed = false;
    for (const [N, kind] of [[this.cN, 'c'], [this.bN, 'b']] as const) {
      const r = this.rect;
      for (const q of rects) {
        const R = Math.hypot(q.hw, q.hl) + reach * 2 + 1;
        const c0 = Math.max(0, Math.floor(((q.x - R - r.x0) / r.span) * N));
        const c1 = Math.min(N - 1, Math.ceil(((q.x + R - r.x0) / r.span) * N));
        const w0 = Math.max(0, Math.floor(((q.z - R - r.z0) / r.span) * N));
        const w1 = Math.min(N - 1, Math.ceil(((q.z + R - r.z0) / r.span) * N));
        const cs = Math.cos(q.yaw);
        const sn = Math.sin(q.yaw);
        for (let w = w0; w <= w1; w++) {
          for (let c = c0; c <= c1; c++) {
            const [x, z] = this.at(N, c, w);
            const dx = x - q.x;
            const dz = z - q.z;
            // distance outside the rect (0 inside), on a rounded box
            const u = Math.max(0, Math.abs(dx * cs + dz * sn) - q.hw);
            const v = Math.max(0, Math.abs(-dx * sn + dz * cs) - q.hl);
            const d = Math.hypot(u, v) + (vnoise(x / 2.3, z / 2.3, 231) - 0.5) * reach * 0.5;
            if (d > reach * 2) continue;
            const i = w * N + c;
            if (kind === 'b') {
              // she lies in sand: the sea has scoured a clean apron round her, wider than the stain
              this.shore[i] = Math.max(this.shore[i], 1 - smooth01(reach, reach * 2, d));
              changed = true;
            }
            if (d > reach) continue;
            const k = 1 - smooth01(reach * 0.45, reach, d);
            if (kind === 'c') {
              this.contact[i] = Math.max(this.contact[i], k * 0.5 * (0.7 + 0.4 * vnoise(x * 1.3, z * 1.3, 233)));
              this.occl[i] = Math.min(this.occl[i], 1 - k * 0.2);
            } else {
              this.wrack[i] = Math.max(this.wrack[i], k * 0.5 * smooth01(0.5, 0.7, vnoise(x / 1.7, z / 1.7, 235)));
            }
            changed = true;
          }
        }
      }
    }
    return changed;
  }

  /**
   * WORKED GROUND (S3b): a charcoal clamp's charred ring, the bandits' trodden
   * hollow, a farmyard's mud — field C's wear (bare earth), contact (dark) and
   * occlusion laid on after the bake, ragged at the edge, never lightened.
   * A mark is a disc / ring (r0..r1 from x, z: full strength inside r0,
   * fading out to r1) or, with `poly`, the ground within `r1` metres of that
   * outline and inside it (full strength from `r0` inside the edge).
   * True when anything changed (the caller re-uploads C from its kept bytes).
   */
  markGround(marks: readonly GroundMark[]): boolean {
    const N = this.cN;
    const r = this.rect;
    let changed = false;
    for (const q of marks) {
      let x0: number, x1: number, z0: number, z1: number;
      if (q.poly && q.poly.length >= 3) {
        x0 = Math.min(...q.poly.map((p) => p[0])) - q.r1;
        x1 = Math.max(...q.poly.map((p) => p[0])) + q.r1;
        z0 = Math.min(...q.poly.map((p) => p[1])) - q.r1;
        z1 = Math.max(...q.poly.map((p) => p[1])) + q.r1;
      } else {
        x0 = q.x - q.r1;
        x1 = q.x + q.r1;
        z0 = q.z - q.r1;
        z1 = q.z + q.r1;
      }
      const c0 = Math.max(0, Math.floor(((x0 - r.x0) / r.span) * N));
      const c1 = Math.min(N - 1, Math.ceil(((x1 - r.x0) / r.span) * N));
      const w0 = Math.max(0, Math.floor(((z0 - r.z0) / r.span) * N));
      const w1 = Math.min(N - 1, Math.ceil(((z1 - r.z0) / r.span) * N));
      for (let w = w0; w <= w1; w++) {
        for (let c = c0; c <= c1; c++) {
          const [x, z] = this.at(N, c, w);
          const rag = (vnoise(x / 1.9, z / 1.9, 241) - 0.5) * 1.4;
          let k: number;
          if (q.poly && q.poly.length >= 3) {
            const d = polyDist(x, z, q.poly);
            const inside = insidePoly(x, z, q.poly);
            if (q.outside) k = inside ? 1 : 1 - smooth01(q.r0, q.r1, d + rag);
            else k = inside ? smooth01(-q.r0, q.r0 * 0.4, d - rag) : 0;
          } else {
            const d = Math.hypot(x - q.x, z - q.z) + rag;
            const inner = q.ring ?? -1;
            k = 1 - smooth01(q.r0, q.r1, d);
            if (inner > 0) k *= smooth01(inner - 0.6, inner + 0.4, d);
          }
          if (k <= 0.01) continue;
          const i = w * N + c;
          const vn = 0.75 + 0.5 * vnoise(x * 0.9, z * 0.9, 243);
          if (q.wear) this.wear[i] = Math.max(this.wear[i], Math.min(1, k * q.wear * vn));
          if (q.contact) this.contact[i] = Math.max(this.contact[i], Math.min(1, k * q.contact * vn));
          if (q.occl !== undefined) this.occl[i] = Math.min(this.occl[i], 1 - k * (1 - q.occl));
          changed = true;
        }
      }
    }
    return changed;
  }

  /** World centre of texel (c, w) on an N² field. */
  private at(N: number, c: number, w: number): XZ {
    const r = this.rect;
    return [r.x0 + ((c + 0.5) / N) * r.span, r.z0 + ((w + 0.5) / N) * r.span];
  }

  /** Distance to the nearest road EDGE (negative on the road). */
  roadEdge(x: number, z: number): number {
    const i = this.idx(this.aN, x, z);
    return this.roadD[i] - this.roadW[i];
  }
  /** Distance to the nearest path edge. */
  pathEdge(x: number, z: number): number {
    const i = this.idx(this.aN, x, z);
    return this.pathD[i] - this.pathW[i];
  }
  forestAt(x: number, z: number): number {
    return this.forest[this.idx(this.bN, x, z)];
  }
  wetAt(x: number, z: number): number {
    return this.wet[this.idx(this.bN, x, z)];
  }
  shoreAt(x: number, z: number): number {
    return this.shore[this.idx(this.bN, x, z)];
  }
  /** Metres from the sea's waterline, over land (0 at or in the sea; Infinity with no sea). */
  seaDistAt(x: number, z: number): number {
    const D = this.seaDist;
    if (!D) return Infinity;
    const T = this.terrain;
    const f = T.frame;
    const i = Math.min(T.W - 1, Math.max(0, Math.round((x - f.ox) / f.cell)));
    const j = Math.min(T.H - 1, Math.max(0, Math.round((z - f.oz) / f.cell)));
    return D[j * T.W + i];
  }
  /** The coast's dressing weights at (x, z): wrack line, storm ridge, salt turf. */
  coastAt(x: number, z: number): { wrack: number; ridge: number; salt: number } {
    const i = this.idx(this.bN, x, z);
    return { wrack: this.wrack[i], ridge: this.ridge[i], salt: this.salt[i] };
  }
  /**
   * The ground a set-piece stands on keeps the shore's own (S1 round 2: a
   * green disc of turf showed on the shingle where a site's pad was raised):
   * inside `r` of (x, z) the coast weights are drawn toward the MEAN of the
   * ground round the rim (a ring at r + 6 m, all bearings together), the
   * shore only ever lifted toward it, feathered out over a ragged 3-8 m.
   *
   * (S1b: it once carried each bearing's OWN rim value in to the centre, so a
   * green gap in the dunes at one bearing was drawn in as a wedge with
   * straight radial edges — the "green square" under the Shipwreck. One mean
   * has no bearing to draw a wedge along.)
   * True when anything changed (the caller re-uploads B and D).
   */
  matchRim(x: number, z: number, r: number, pad = r): boolean {
    const N = this.bN;
    // two rings (r + 6 and r + 20 m): a dune slack crossing the near ring must not decide it alone
    const mean = (arr: Float32Array): number => {
      let acc = 0;
      const n = 48;
      for (const rr of [r + 6, r + 20]) {
        for (let k = 0; k < n; k++) {
          const a = (k / n) * Math.PI * 2;
          acc += arr[this.idx(N, x + Math.cos(a) * rr, z + Math.sin(a) * rr)];
        }
      }
      return acc / (2 * n);
    };
    const m0 = mean(this.shore);
    if (m0 < 0.1) return false;
    // a set-piece on a sandy shore lies in the shore's sand (the wreck in the dunes, never on a turf slack)
    // (a ring that is mostly sand makes the pad PURE sand: 0.75 left the turf patches in it
    // standing, the height blend letting the grass through, S1 notes 10-18)
    const sandy = m0 > 0.45;
    const mShore = sandy ? 0.97 : Math.min(0.95, m0 * 1.25);
    const mRidge = mean(this.ridge);
    const mSalt = mean(this.salt);
    const mHeath = mean(this.heath);
    const rr = this.rect;
    let changed = false;
    const R = r + 20;
    const c0 = Math.max(0, Math.floor(((x - R - rr.x0) / rr.span) * N));
    const c1 = Math.min(N - 1, Math.ceil(((x + R - rr.x0) / rr.span) * N));
    const w0 = Math.max(0, Math.floor(((z - R - rr.z0) / rr.span) * N));
    const w1 = Math.min(N - 1, Math.ceil(((z + R - rr.z0) / rr.span) * N));
    for (let w = w0; w <= w1; w++) {
      for (let c = c0; c <= c1; c++) {
        const [px, pz] = this.at(N, c, w);
        const d = Math.hypot(px - x, pz - z);
        // a ragged feather: the pad's edge wanders 3-8 m out, never a drawn circle
        // (the feather is 20 m wide: a 9 m one cut the natural turf patches 35-40 m out along its arc,
        // a straight-edged green patch on the sand, S1 notes 10-18)
        const edge = r + 13 + 6 * vnoise(px / 9, pz / 9, 241);
        if (d > edge + 0.01) continue;
        const k = 1 - smooth01(r - 6, edge, d);
        if (k <= 0) continue;
        const i = w * N + c;
        const sh = this.shore[i] + Math.max(0, mShore - this.shore[i]) * k;
        if (Math.abs(sh - this.shore[i]) > 1e-3) changed = true;
        this.shore[i] = sh;
        this.ridge[i] += (mRidge - this.ridge[i]) * k;
        // on sand no salt turf or heather survives in the pad (copied from a ring it was not wanted in)
        this.salt[i] += ((sandy ? 0 : mSalt) - this.salt[i]) * k;
        this.heath[i] += ((sandy ? 0 : mHeath) - this.heath[i]) * k;
        // no wrack and no grass-edge flowers up on the pad itself
        const kp = 1 - smooth01(pad - 1, pad + 3, d);
        this.wrack[i] *= 1 - kp;
        this.thrift[i] *= 1 - kp;
      }
    }
    return changed;
  }

  /** The scree apron under a crag band at (x, z), 0..1 (field E.G). */
  apronAt(x: number, z: number): number {
    return this.apron[this.idx(this.bN, x, z)];
  }
  /** How alpine the ground is at (x, z), 0..1 (field E.B). */
  alpineAt(x: number, z: number): number {
    return this.alpine[this.idx(this.bN, x, z)];
  }

  contactAt(x: number, z: number): number {
    return this.contact[this.idx(this.cN, x, z)];
  }
  /**
   * How open the BUILT ground leaves (x, z) for things that grow (1 with no
   * built ground): nothing within `pad` metres of a footprint, plaza or court,
   * on paving or under a roof; trodden ground thins it.
   */
  builtOpenAt(x: number, z: number, pad = 0.8): number {
    const B = this.built;
    if (!B) return 1;
    if (B.keepOut(x, z) < pad) return 0;
    const f = B.field;
    const c = Math.floor(((x - f.x0) / f.span) * f.n);
    const w = Math.floor(((z - f.z0) / f.span) * f.n);
    if (c < 0 || w < 0 || c >= f.n || w >= f.n) return 1;
    const o = (w * f.n + c) * 4;
    if (8 - (12 * f.data[o]) / 255 < 0.3 || f.data[o + 3] >= 224) return 0;
    return 1 - smooth01(0.45, 0.85, f.data[o + 1] / 255);
  }

  // ---- A: roads and paths ---------------------------------------------------

  private segment(D: Float32Array, Wd: Float32Array, far: number, ax: number, az: number, bx: number, bz: number, hw: number, seed: number, hwB: number = hw, wobK = 1): void {
    const N = this.aN;
    const r = this.rect;
    const texel = r.span / N;
    const reach = far + 1;
    const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - reach - r.x0) / texel));
    const c1 = Math.min(N - 1, Math.ceil((Math.max(ax, bx) + reach - r.x0) / texel));
    const w0 = Math.max(0, Math.floor((Math.min(az, bz) - reach - r.z0) / texel));
    const w1 = Math.min(N - 1, Math.ceil((Math.max(az, bz) + reach - r.z0) / texel));
    const dx = bx - ax;
    const dz = bz - az;
    const l2 = dx * dx + dz * dz;
    for (let w = w0; w <= w1; w++) {
      const pz = r.z0 + (w + 0.5) * texel;
      const base = w * N;
      for (let c = c0; c <= c1; c++) {
        const px = r.x0 + (c + 0.5) * texel;
        let t = l2 > 1e-9 ? ((px - ax) * dx + (pz - az) * dz) / l2 : 0;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        const qx = ax + dx * t;
        const qz = az + dz * t;
        // the centre line itself wanders a little (a track is not ruled)
        // (a dead end's last metres narrow: hw runs from a's to b's along the segment)
        const hwT = hw + (hwB - hw) * t;
        const wob = (vnoise(qx / 23, qz / 23, seed) - 0.5) * Math.min(0.9, hwT * 0.35) * wobK;
        const d = Math.abs(Math.hypot(px - qx, pz - qz) + wob);
        const i = base + c;
        // a nearer line takes the texel; where two meet, the wider wins ties
        const e = d - hwT;
        if (e < D[i] - Wd[i]) {
          D[i] = Math.min(far, d);
          Wd[i] = hwT;
        }
      }
    }
  }

  /** Chaikin-smooth a polyline (corner-rounding), keeping its ends. */
  private static smooth(pts: XZ[], passes = 2): XZ[] {
    let p = pts;
    for (let k = 0; k < passes && p.length > 2; k++) {
      const out: XZ[] = [p[0]];
      for (let i = 0; i + 1 < p.length; i++) {
        const [ax, az] = p[i];
        const [bx, bz] = p[i + 1];
        out.push([ax * 0.75 + bx * 0.25, az * 0.75 + bz * 0.25], [ax * 0.25 + bx * 0.75, az * 0.25 + bz * 0.75]);
      }
      out.push(p[p.length - 1]);
      p = out;
    }
    return p;
  }

  /** Run a clipped road on past the map's edge so it fades into the fog. */
  private extend(pts: XZ[]): XZ[] {
    if (pts.length < 2) return pts;
    const t = this.terrain;
    const out = pts.slice();
    const near = (p: XZ) => Math.min(p[0] - t.x0, t.x1 - p[0], p[1] - t.z0, t.z1 - p[1]) < 6;
    const run = (a: XZ, b: XZ): XZ => {
      const dx = b[0] - a[0];
      const dz = b[1] - a[1];
      const l = Math.hypot(dx, dz) || 1;
      return [b[0] + (dx / l) * MARGIN, b[1] + (dz / l) * MARGIN];
    };
    if (near(out[out.length - 1])) out.push(run(out[out.length - 2], out[out.length - 1]));
    if (near(out[0])) out.unshift(run(out[1], out[0]));
    return out;
  }

  private *layLines(): Generator<void, void> {
    const L = this.layout;
    let seed = 300;
    const t = this.terrain;
    const nearEdge = (p: XZ) => Math.min(p[0] - t.x0, t.x1 - p[0], p[1] - t.z0, t.z1 - p[1]) < 6;
    // a road's end is a DEAD END when it stops inside the map and no other road
    // runs through it (a path leading on from it is the petering-out itself) (a junction is not an end). The road PETERS OUT there: a crisp
    // rounded cap was the user's "unnatural" (S1 notes 10-18).
    const joined = (p: XZ, self: WildRoad): boolean => {
      for (const o of L.roads) if (o !== self && o.pts.length > 1 && lineDist(p[0], p[1], o.pts) < 3 + o.w / 2) return true;
      return false;
    };
    const FADE = 15; // metres of the narrowing
    const road = (r: WildRoad) => {
      const raw = r.pts;
      const hw = Math.max(0.6, r.w / 2);
      // a street (urban) stops where it is drawn: no run past the map, no dead end's fade, half the wander
      const deadEnd = (p: XZ): boolean => !r.urban && !nearEdge(p) && !joined(p, r);
      const endB = raw.length > 1 && deadEnd(raw[raw.length - 1]);
      const endA = raw.length > 1 && deadEnd(raw[0]);
      const pts = WildFields.smooth(r.urban ? raw : this.extend(raw));
      if (endA || endB) console.info(`[wild] a road dead-ends inside the map (${endA ? 'start ' : ''}${endB ? 'end' : ''}): it narrows and fades over ${FADE} m`);
      if (!endA && !endB) {
        for (let i = 0; i + 1 < pts.length; i++) this.segment(this.roadD, this.roadW, ROAD_FAR, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], hw, seed, hw, r.urban ? 0.5 : 1);
        seed++;
        return;
      }
      // arc length from each dead end; densify the last FADE+2 m so the narrowing is smooth
      const cum: number[] = [0];
      for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
      const total = cum[cum.length - 1];
      const fade = Math.min(FADE, total * 0.5);
      const width = (s: number): number => {
        // s: arc length from the start
        let k = 1;
        if (endA) k = Math.min(k, 0.07 + 0.93 * smooth01(0, fade, s));
        if (endB) k = Math.min(k, 0.07 + 0.93 * smooth01(0, fade, total - s));
        return hw * k;
      };
      const dense: { p: XZ; s: number }[] = [{ p: pts[0], s: 0 }];
      for (let i = 0; i + 1 < pts.length; i++) {
        const L2 = cum[i + 1] - cum[i];
        const nearEnd = (endA && cum[i] < fade + 2) || (endB && cum[i + 1] > total - fade - 2);
        const n = nearEnd ? Math.max(1, Math.ceil(L2 / 1.5)) : 1;
        for (let k = 1; k <= n; k++) {
          const u = k / n;
          dense.push({ p: [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * u, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * u], s: cum[i] + L2 * u });
        }
      }
      for (let i = 0; i + 1 < dense.length; i++) {
        const a = dense[i];
        const b = dense[i + 1];
        this.segment(this.roadD, this.roadW, ROAD_FAR, a.p[0], a.p[1], b.p[0], b.p[1], width(a.s), seed, width(b.s));
      }
      // what is left of the road is a trodden line of turf: a worn path to the very end
      const tail = (fromEnd: boolean) => {
        const run = dense.filter((d) => (fromEnd ? d.s > total - fade - 8 : d.s < fade + 8));
        const pw = (s: number): number => 0.55 * (0.2 + 0.8 * smooth01(0, 9, fromEnd ? total - s : s));
        for (let i = 0; i + 1 < run.length; i++) this.segment(this.pathD, this.pathW, PATH_FAR, run[i].p[0], run[i].p[1], run[i + 1].p[0], run[i + 1].p[1], pw(run[i].s), seed + 500, pw(run[i + 1].s));
      };
      if (endB) tail(true);
      if (endA) tail(false);
      seed++;
    };
    for (const r of L.roads) {
      road(r);
      yield; // (a slice: see lay)
    }
    for (const p of L.paths) {
      const pts = WildFields.smooth(p.pts);
      const hw = Math.max(0.3, p.w / 2);
      for (let i = 0; i + 1 < pts.length; i++) this.segment(this.pathD, this.pathW, PATH_FAR, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], hw, seed, hw, p.urban ? 0.5 : 1);
      seed++;
    }
  }

  // ---- B: biomes ------------------------------------------------------------

  private *layBiomes(): Generator<void, void> {
    const L = this.layout;
    const T = this.terrain;
    const N = this.bN;
    const sea = L.sea_level;
    const sandy = /beach|dune|coast/i.test(`${L.biome} ${L.kind}`);
    const heathy = Math.max(L.cover.heather, /heath|moor|hill|upland|fell/i.test(`${L.biome} ${L.kind}`) ? 0.5 : 0);
    const fresh = L.water.filter((w) => w.kind !== 'sea');
    // each still body's outline box, grown by its margin (a cheap early out:
    // a fen holds a dozen pools and this runs over 512² texels)
    const boxes = fresh.map((wa) => polyBox(wa.poly, 8));
    // (T5b) a river's distance and the stands near a texel read from buckets (exact where they matter): over a
    // town's long river and its woods the whole lines and lists cost seconds
    const near = fresh.map((wa) => (wa.line && wa.width ? nearLine(wa.line, wa.width / 2 + 10) : null));
    const standsAt = bucketed(L.stands, 10);
    const isles = fresh.flatMap((wa) => (wa.islands ?? []).map((poly) => ({ poly, box: [Math.min(...poly.map((q) => q[0])) - 2.5, Math.min(...poly.map((q) => q[1])) - 2.5, Math.max(...poly.map((q) => q[0])) + 2.5, Math.max(...poly.map((q) => q[1])) + 2.5] as const })));
    // (T5b) a town's in-bye land is fields and pasture: the moor's heath begins out past them (the head dyke)
    // ((final review #44) not an estate's: its extent spans castle and hamlet, and its ploughland is field T's mask)
    const ex = this.built && L.kind !== 'castle_grounds' && L.kind !== 'estate' ? this.built.extent : null;
    const shoreKind = L.lake_shore ?? null;
    // (final review #1) the wet margin up a steep bank, earth not stone: every scene since batch-1129b WP-BANKS (the
    // user: towns, cities and settlements too, after the A/B); an estate's dug cuts and races keep their lip (wa.local)
    const earthBanks = true;
    for (let w = 0; w < N; w++) {
      if (w && !(w & 7)) yield; // (a slice: see lay)
      for (let c = 0; c < N; c++) {
        const [x, z] = this.at(N, c, w);
        const i = w * N + c;
        const h = T.heightAt(x, z);
        const n = T.normalAt(x, z, 1.5);
        const slope = 1 - n[1];
        // forest floor: under and round the stands
        let f = 0;
        for (const s of standsAt(x, z)) {
          // (beyond s.r + 10 the edge below is always passed: an exact early out, a castle's woods are 170 stands)
          // (round a settlement a hedge's lone oak lays none: a dark spot in the field)
          if (s.species === 'bush' || (this.built !== null && s.r < 5) || Math.abs(x - s.x) > s.r + 10 || Math.abs(z - s.z) > s.r + 10) continue;
          const d = Math.hypot(x - s.x, z - s.z);
          // (PLAN_CT2 R2) round a settlement the litter keeps under the crowns, feathered and broken by grass, weaker:
          // its woods are seen from the walls, where a full-strength disc 6-10 m past every stand read as a dark blot
          const bt = this.built !== null;
          const edge = bt ? s.r * 0.85 + 3 * vnoise(x / 9, z / 9, 41) : s.r + 6 + 4 * vnoise(x / 9, z / 9, 41);
          // a closed wood has a floor of leaves; an open stand keeps its grass with litter in it
          if (d < edge) f = Math.max(f, (1 - smooth01(s.r * (bt ? 0.2 : 0.45), edge, d)) * Math.min(1, Math.pow(s.density, 1.6) * 1.15) * (0.75 + 0.35 * vnoise(x / 7, z / 7, 43))
            * (bt ? 0.6 * smooth01(0.3, 0.65, fbm2(x / 6, z / 6, 45, 2)) : 1));
        }
        this.forest[i] = f;
        // heath: high ground, patches, fades under the trees
        const patch = fbm2(x / 38, z / 38, 51, 3);
        // heather near cliff top
        let hea =
          heathy * smooth01(0.38, 0.72, patch + (h - 8) * 0.004 + slope * 0.25 + (fbm2(x / 9, z / 9, 53, 2) - 0.5) * 0.25) +
          (L.cliff && L.cliff.length >= 2 ? 0.25 * (1 - smooth01(20, 80, lineDist(x, z, L.cliff))) : 0);
        hea *= 1 - f * 0.8;
        if (ex) hea *= smooth01(150, 260, Math.hypot(Math.max(ex.x0 - x, 0, x - ex.x1), Math.max(ex.z0 - z, 0, z - ex.z1)));
        this.heath[i] = Math.min(1, hea);
        // shore: the band the sea works (sand on a beach, shingle in a cove)
        let sh = 0;
        if (sea !== null) {
          const above = h - sea;
          if (this.beachW > 0) {
            // A COAST: the beach is a band the sea works, metres back from the
            // waterline (the form's width), not every inch of land that lies
            // low - a low coast was one grey shingle plain (S1 round 2). It
            // never climbs a bluff or a cliff top.
            const dl = this.seaDistAt(x, z);
            const bw = this.beachW * (0.8 + 0.4 * vnoise(x / 34, z / 34, 61));
            sh = (1 - smooth01(bw * 0.72, bw, dl)) * (1 - smooth01(7, 11, above));
          } else {
            const band = sandy ? 4.5 + 3 * vnoise(x / 30, z / 30, 61) : 2.2 + 1.5 * vnoise(x / 20, z / 20, 61);
            sh = 1 - smooth01(band * 0.6, band, above);
          }
          if (above < -6) sh *= 1 - smooth01(-14, -6, above) * 0; // the seabed stays sand
          sh *= 1 - smooth01(0.35, 0.6, slope);
          if (sandy && !this.shingly) {
            // dunes behind the beach: wind-blown sand on the low ground near the sea
            const dunesForm = `${L.form ?? ''}` === 'dunes';
            const back = dunesForm ? [this.beachW + 90, this.beachW + 160] : [this.beachW + 30, this.beachW + 70];
            const dune = (1 - smooth01(8, 22, above)) * smooth01(dunesForm ? 0.25 : 0.4, dunesForm ? 0.45 : 0.6, fbm2(x / 26, z / 26, 63, 3)) * (this.beachW > 0 ? 1 - smooth01(back[0], back[1], this.seaDistAt(x, z)) : 1);
            sh = Math.max(sh, dune * 0.85);
          }
        }
        // wet: the margins of fresh water, and the fen
        let wt = 0;
        for (let k = 0; k < fresh.length; k++) {
          const wa = fresh[k];
          if (wa.line && wa.width) {
            const d = near[k]!(x, z) - wa.width / 2;
            const lift = h - (wa.levels && d < 8 ? waterLevelAt(wa, x, z) : wa.level);
            // (final review #24) an estate's dug cut or mill race: wet only at its channel's lip, never a river's margin
            if (wa.local) wt = Math.max(wt, (1 - smooth01(0.1, 0.6, d)) * (1 - smooth01(0.6, 2.2, lift)));
            else wt = Math.max(wt, (1 - smooth01(0.5, 5 + 3 * vnoise(x / 11, z / 11, 71), d)) * (1 - smooth01(0.6, 2.2, lift)));
            // (estates-scene2 look) a steep bank down to the water is cut earth, never a stepped face of stone (the
            // ground shader keeps rock off the wet margin in the lowland)
            if (earthBanks && !wa.local) wt = Math.max(wt, WET_BANK * (1 - smooth01(4, 7, d)) * (1 - smooth01(3, 4.5, lift)) * smooth01(0.18, 0.36, slope));
          }
          const bx = boxes[k];
          if (wa.poly && wa.poly.length > 2 && bx && x > bx[0] && x < bx[2] && z > bx[1] && z < bx[3]) {
            const lift = h - wa.level;
            // signed distance to the outline (negative inside)
            const pd = polyDist(x, z, wa.poly);
            const inside = pd < 0;
            // A fen pool wears a ring of sedge and reed round its edge (the
            // census: pools with a bare rim did not read as water from the
            // road); a lake its wet margin, or (lake_shore) a reed bed or a
            // stony beach.
            const ring = 1 - smooth01(0.6, 3.5 + 2.5 * vnoise(x / 7, z / 7, 75), pd);
            let base: number;
            if (wa.kind === 'fen') base = inside ? 1 : ring;
            else if (shoreKind === 'reed') base = inside ? 1 : 1 - smooth01(1, 7 + 4 * vnoise(x / 9, z / 9, 77), pd);
            // (outside: only near the outline - over its whole box it drew a rectangle of mud)
            else base = (1 - smooth01(0.3, 1.8, lift)) * (inside ? 1 : 0.6 * (1 - smooth01(1, 5 + 3 * vnoise(x / 9, z / 9, 77), pd)));
            if (wa.kind === 'lake' && shoreKind === 'stony') {
              // a stony beach: shingle in a band about the waterline, the wet only at the very edge
              const band = 1 - smooth01(2.5, 5 + 2 * vnoise(x / 13, z / 13, 79), Math.abs(pd + 0.5));
              sh = Math.max(sh, band * (1 - smooth01(0.4, 0.7, slope)));
              base *= 1 - smooth01(0.2, 1.2, pd);
            }
            wt = Math.max(wt, base * (1 - smooth01(0.8, 2.6, lift)));
            if (earthBanks && wa.kind !== 'sea') wt = Math.max(wt, WET_BANK * (1 - smooth01(4, 7, pd)) * (1 - smooth01(3, 4.5, lift)) * smooth01(0.18, 0.36, slope));
          }
        }
        // (ct2-braid-islands) a gravel bar in a braided river: bare shingle, not the wet margin of the water about it
        // (the shingle feathers 2 m past the outline, over the bar's shallow apron: no texel-wide step on its rim)
        for (let k = 0; k < isles.length; k++) {
          const [bx0, bz0, bx1, bz1] = isles[k].box;
          if (x > bx0 && x < bx1 && z > bz0 && z < bz1) {
            const g = 1 - smooth01(0, 2, polyDist(x, z, isles[k].poly));
            if (g > 0) {
              sh = Math.max(sh, g);
              wt *= 1 - g;
            }
          }
        }
        this.shore[i] = sh;
        if (/fen|marsh|bog|wet/i.test(`${L.biome} ${L.kind}`)) wt = Math.max(wt, 0.5 * smooth01(0.45, 0.65, fbm2(x / 20, z / 20, 73, 3)) * (1 - smooth01(1, 4, h - (fresh[0]?.level ?? h))));
        this.wet[i] = Math.min(1, wt);
      }
    }
  }

  // ---- D: the coast ------------------------------------------------------------

  /**
   * The coast as it reads from the road: the beach in bands - the wet margin,
   * the smaller stones, the WRACK LINE of dark weed at the tide's mark, then
   * the STORM RIDGE of coarse shingle thrown up highest - and behind it the
   * SALT-BITTEN turf the spray reaches, with thrift and campion in it at the
   * shingle's edge. A salt marsh is the other way about: a narrow muddy
   * margin and a wide salt turf (its creeks are the server's water).
   */
  private layCoast(): void {
    const L = this.layout;
    const sea = L.sea_level;
    if (sea === null || this.beachW <= 0) return;
    const N = this.bN;
    const T = this.terrain;
    const form = `${L.form ?? ''}`;
    const marsh = form === 'salt_marsh';
    const saltReach = marsh ? 90 : /headland/.test(form) ? 55 : 40;
    for (let w = 0; w < N; w++) {
      for (let c = 0; c < N; c++) {
        const [x, z] = this.at(N, c, w);
        const i = w * N + c;
        if (!T.onMap(x, z)) continue;
        const dl = this.seaDistAt(x, z);
        if (dl > this.beachW + saltReach + 10) continue;
        const above = T.heightAt(x, z) - sea;
        const bw = this.beachW * (0.8 + 0.4 * vnoise(x / 34, z / 34, 61));
        const sh = this.shore[i];
        // the wrack line: where the tide stood, a ragged band, broken in places
        const wd = bw * (marsh ? 0.85 : 0.42) + (vnoise(x / 13, z / 13, 211) - 0.5) * 3;
        const wk = (1 - smooth01(0.6, 1.9, Math.abs(dl - wd))) * smooth01(0.3, 0.55, vnoise(x / 6, z / 6, 213) * 0.7 + vnoise(x / 2.1, z / 2.1, 215) * 0.3 + 0.12);
        this.wrack[i] = above < 5 ? wk : 0;
        // the storm ridge: the upper part of a shingle beach
        this.ridge[i] = this.shingly ? smooth01(0.5, 0.75, dl / Math.max(1, bw)) * sh : 0;
        // salt turf behind the beach (and wherever the spray reaches)
        const st = (1 - smooth01(bw + saltReach * 0.5, bw + saltReach, dl)) * (1 - sh * 0.8);
        this.salt[i] = Math.min(1, st * (marsh ? 1 : 0.85));
        // thrift and campion in cushions where the turf meets the stones, more on a headland
        const edge = 1 - smooth01(2, 14, Math.abs(dl - bw * 1.02));
        const patch = smooth01(0.45, 0.7, fbm2(x / 9, z / 9, 217, 2));
        this.thrift[i] = edge * patch * (1 - sh * 0.6) * (/headland|shingle_spit/.test(form) ? 1 : 0.6);
      }
    }
  }

  // ---- C: wear, contact, stony, occlusion -----------------------------------

  private *layWearAndContact(): Generator<void, void> {
    const L = this.layout;
    const N = this.cN;
    const lm = L.landmark;
    const T = this.terrain;
    const sea = L.sea_level;
    const cliff = L.cliff;
    let fx0 = Infinity;
    let fx1 = -Infinity;
    let fz0 = Infinity;
    let fz1 = -Infinity;
    if (lm) {
      for (const [x, z] of [...lm.footprint, lm.door]) {
        fx0 = Math.min(fx0, x - 8);
        fx1 = Math.max(fx1, x + 8);
        fz0 = Math.min(fz0, z - 8);
        fz1 = Math.max(fz1, z + 8);
      }
    }
    for (let w = 0; w < N; w++) {
      if (w && !(w & 63)) yield; // (a slice: see lay)
      for (let c = 0; c < N; c++) {
        const [x, z] = this.at(N, c, w);
        const i = w * N + c;
        let wear = 0;
        let con = 0;
        let st = 0;
        if (lm && x > fx0 && x < fx1 && z > fz0 && z < fz1) {
          // the foot of the building and the trodden ground round its door
          const fd = polyDist(x, z, lm.footprint);
          con = Math.max(con, Math.pow(1 - smooth01(0, 1.6, fd), 1.5));
          wear = Math.max(wear, 0.55 * (1 - smooth01(0, 3.5 + 2 * vnoise(x / 3, z / 3, 81), fd)));
          const dd = Math.hypot(x - lm.door[0], z - lm.door[1]);
          wear = Math.max(wear, 1 - smooth01(1.2, 4.5, dd));
        }
        // the fold: the flock tramples its pen to bare, muddy ground
        if (lm?.pens) {
          for (const pen of lm.pens) {
            if (pen.poly.length < 3) continue;
            const d = polyDist(x, z, pen.poly);
            if (d < 2) wear = Math.max(wear, (0.35 + 0.5 * vnoise(x / 1.7, z / 1.7, 83)) * (1 - smooth01(-1.5, 1.5, d)));
          }
        }
        for (const r of L.rocks) {
          const reach = r.r + 4;
          if (Math.abs(x - r.x) > reach || Math.abs(z - r.z) > reach) continue;
          // a stone's foot: dark contact right at it, a few fallen chips, ragged — never a ring
          const d = Math.hypot(x - r.x, z - r.z) - r.r * (0.85 + 0.3 * vnoise(x * 0.7, z * 0.7, 85));
          con = Math.max(con, Math.pow(1 - smooth01(-0.4, 0.7, d), 1.6) * 0.65);
          st = Math.max(st, (1 - smooth01(-0.5, 0.4 + r.r * 0.3, d)) * 0.55 * vnoise(x * 0.9, z * 0.9, 87));
        }
        if (sea !== null && cliff) {
          // talus: the cliff's foot down to the sea
          const h = T.heightAt(x, z);
          if (h < sea + 14) {
            const d = lineDist(x, z, cliff);
            if (d < 40) st = Math.max(st, (1 - smooth01(sea + 6, sea + 14, h)) * (1 - smooth01(18, 40, d)));
          }
        }
        this.wear[i] = wear;
        this.contact[i] = con;
        this.stony[i] = st;
      }
    }
  }

  /**
   * THE RIVER'S BANKS, on the ground: a gravel strand on the INSIDE of each bend
   * (slack water drops its stones there; field C's stony ground, the scree
   * tile), and bare trodden earth on the steep CUT bank on the outside (field
   * C's wear). The banks were bare turf to the water's edge (user, 10-18).
   * Runs after the wear/contact pass, which writes both arrays whole.
   */
  private layRiverBanks(): void {
    const L = this.layout;
    if (!L.water.some((w) => w.kind === 'river')) return;
    const N = this.cN;
    const r = this.rect;
    const splat = (arr: Float32Array, x: number, z: number, rad: number, v: number, seed: number) => {
      const c0 = Math.max(0, Math.floor(((x - rad - r.x0) / r.span) * N));
      const c1 = Math.min(N - 1, Math.ceil(((x + rad - r.x0) / r.span) * N));
      const w0 = Math.max(0, Math.floor(((z - rad - r.z0) / r.span) * N));
      const w1 = Math.min(N - 1, Math.ceil(((z + rad - r.z0) / r.span) * N));
      for (let w = w0; w <= w1; w++) {
        for (let c = c0; c <= c1; c++) {
          const [px, pz] = this.at(N, c, w);
          const d = Math.hypot(px - x, pz - z);
          if (d >= rad) continue;
          // ragged: the patch's edge wanders, never a drawn disc
          const k = (1 - smooth01(rad * 0.3, rad * (0.85 + 0.3 * vnoise(px * 0.9, pz * 0.9, seed)), d)) * v;
          const i = w * N + c;
          if (k > arr[i]) arr[i] = k;
        }
      }
    };
    for (const b of riverBankSamples(L, this.terrain, 1.5)) {
      const hereP = bankPatch(b.x, b.z, 7, 6101);
      // the strand: the inside of a bend; a thin scatter of stones elsewhere
      const pebble = Math.max(b.inside * (0.45 + 0.55 * hereP), 0.14 * (hereP > 0.55 ? 1 : 0));
      if (pebble > 0.1) {
        const out = b.dw + 0.35 + 0.55 * b.inside;
        splat(this.stony, b.x + b.nx * out, b.z + b.nz * out, 1.5 + 2.6 * b.inside * (0.6 + 0.4 * hereP), Math.min(0.95, pebble * 1.3), 911);
      }
      // the cut bank: steep and outside - bare earth
      const cut = b.outside * (0.4 + 0.6 * b.steep);
      if (cut > 0.25 && bankPatch(b.x, b.z, 5, 6103) > 0.2) splat(this.wear, b.x + b.nx * (b.dw + 0.6), b.z + b.nz * (b.dw + 0.6), 1.4 + 1.4 * cut, Math.min(0.85, cut), 913);
    }
  }

  /**
   * THE HIGH GROUND (S2): on a mountainside, a pass and the foothills the
   * ground tells its height - the GULLIES (where the snow lies on), the
   * SCREE APRONS fanned out below the crag bands (the stone that falls from a
   * face lies in a cone at its foot, not on the face), and the ALPINE turf:
   * the sward thinning and browning as the ground climbs toward the snow
   * line, heather and bare patches coming in. The aprons go into the stony
   * ground too (field C.B: the scree tile, and no cover on it), the alpine
   * heather into the heath (field B.G). A quarry's benches take its rubble.
   */
  private *layHigh(): Generator<void, void> {
    const hk = this.high;
    const face = this.layout.site?.face;
    if (hk <= 0 && !face) return;
    const T = this.terrain;
    const N = this.bN;
    const NC = this.cN;
    const line = this.altLine ?? 50;
    if (hk > 0) {
      // the slope on the heightmap's own grid (1 - n.y)
      const W = T.W;
      const H = T.H;
      const d = T.hf.data;
      const f = T.frame;
      const slope = new Float32Array(W * H);
      for (let j = 1; j < H - 1; j++) {
        for (let i = 1; i < W - 1; i++) {
          const gx = (d[j * W + i + 1] - d[j * W + i - 1]) / (2 * f.cell);
          const gz = (d[(j + 1) * W + i] - d[(j - 1) * W + i]) / (2 * f.cell);
          slope[j * W + i] = 1 - 1 / Math.sqrt(1 + gx * gx + gz * gz);
        }
      }
      const slopeAt = (x: number, z: number): number => {
        const i = Math.round((x - f.ox) / f.cell);
        const j = Math.round((z - f.oz) / f.cell);
        if (i < 0 || j < 0 || i >= W || j >= H) return 0;
        return slope[j * W + i];
      };
      const dirs = 8;
      yield; // (a slice: see lay)
      for (let w = 0; w < N; w++) {
        if (w && !(w & 15)) yield;
        for (let c = 0; c < N; c++) {
          const [x, z] = this.at(N, c, w);
          if (!T.onMap(x, z)) continue;
          const i = w * N + c;
          const h = T.heightAt(x, z);
          // the gully: how far the ground round sits above this point, at two reaches
          let ring = 0;
          for (const r of [18, 36]) {
            let acc = 0;
            for (let k = 0; k < dirs; k++) {
              const a = (k / dirs) * Math.PI * 2 + r * 0.1;
              acc += T.heightAt(x + Math.cos(a) * r, z + Math.sin(a) * r);
            }
            ring += (acc / dirs - h) * 0.5;
          }
          this.gully[i] = smooth01(0.6, 4.5, ring);
          // the apron: steep ground (a crag band) within ~28 m UPHILL of here, nearer counts more
          const own = slopeAt(x, z);
          const n = T.normalAt(x, z, 2);
          const hl = Math.hypot(n[0], n[2]);
          let ap = 0;
          if (hl > 0.02 && own < 0.3) {
            const ux = -n[0] / hl;
            const uz = -n[2] / hl;
            for (let k = 1; k <= 7; k++) {
              const st = slopeAt(x + ux * k * 4, z + uz * k * 4);
              ap = Math.max(ap, smooth01(0.15, 0.3, st) * (1 - (k - 1) / 8));
            }
            // a fan, not a band: ragged at its edges
            ap *= (1 - smooth01(0.2, 0.3, own)) * (0.7 + 0.6 * vnoise(x / 7, z / 7, 1301));
          }
          this.apron[i] = Math.min(1, ap);
          // the alpine sward: thin and brown toward the line, heather in patches between
          const alt = smooth01(line - 70, line - 4, h + (fbm2(x / 40, z / 40, 1303, 2) - 0.5) * 10) * hk;
          this.alpine[i] = alt;
          const patch = smooth01(0.42, 0.62, fbm2(x / 23, z / 23, 1305, 3) + (own - 0.08) * 0.8);
          this.heath[i] = Math.max(this.heath[i], alt * patch * 0.85 * (1 - this.forest[i] * 0.8));
        }
      }
      // the aprons are stony ground (the scree tile; the cover keeps off it)
      for (let w = 0; w < NC; w++) {
        for (let c = 0; c < NC; c++) {
          const [x, z] = this.at(NC, c, w);
          const a = this.apronAt(x, z);
          if (a <= 0.02) continue;
          const i = w * NC + c;
          this.stony[i] = Math.max(this.stony[i], a * 0.95 * (0.8 + 0.4 * vnoise(x * 0.6, z * 0.6, 1307)));
        }
      }
    }
    // A QUARRY'S benches and floor are littered with its rubble
    if (face && Number.isFinite(face.bearing)) {
      const [sx, sz] = this.layout.site?.at ?? this.layout.center;
      const a = (face.bearing * Math.PI) / 180;
      const dx = Math.sin(a);
      const dz = -Math.cos(a);
      const reach = 8 + face.tiers * face.tier_d + 30;
      for (let w = 0; w < NC; w++) {
        for (let c = 0; c < NC; c++) {
          const [x, z] = this.at(NC, c, w);
          const rx = x - sx;
          const rz = z - sz;
          const s = rx * dx + rz * dz;
          const u = rx * dz - rz * dx;
          if (s < 2 || s > reach || Math.abs(u) > face.w / 2 + 6) continue;
          const k = (1 - smooth01(face.w / 2 - 1, face.w / 2 + 6, Math.abs(u))) * smooth01(2, 10, s);
          const i = w * NC + c;
          this.stony[i] = Math.max(this.stony[i], k * (0.55 + 0.45 * vnoise(x * 0.8, z * 0.8, 1309)));
        }
      }
    }
    console.info(`[wild] the high ground (${hk}): altitude against y ${line.toFixed(1)}, snow line ${this.snowLine ?? 'none'}${face ? ', a quarry face' : ''}`);
  }

  private *layOcclusion(): Generator<void, void> {
    // At half resolution (occlusion is a slow thing), written in 2x2 blocks.
    const N = this.cN;
    const H = N >> 1;
    const T = this.terrain;
    const L = this.layout;
    const rings: [number, number][] = [
      [3, 0.05],
      [9, 0.022],
      [22, 0.009],
    ];
    const dirs = 8;
    const trees = bucketed(L.stands.filter((s) => s.species !== 'bush' && s.species !== 'dead'), 0);
    for (let w = 0; w < H; w++) {
      if (!(w & 3)) yield; // (a slice: see lay)
      for (let c = 0; c < H; c++) {
        const [x, z] = this.at(H, c, w);
        const h = T.heightAt(x, z);
        let occ = 0;
        for (const [r, k] of rings) {
          let s = 0;
          for (let d = 0; d < dirs; d++) {
            const a = (d / dirs) * Math.PI * 2 + r;
            s += Math.max(0, T.heightAt(x + Math.cos(a) * r, z + Math.sin(a) * r) - h);
          }
          occ += (s / dirs) * k;
        }
        // the canopy's shade on the floor of a wood
        let canopy = 0;
        for (const st of trees(x, z)) {
          if (Math.abs(x - st.x) > st.r || Math.abs(z - st.z) > st.r) continue;
          const d = Math.hypot(x - st.x, z - st.z);
          if (d < st.r) canopy = Math.max(canopy, (1 - smooth01(st.r * 0.4, st.r, d)) * st.density);
        }
        const v = Math.max(0.35, 1 - Math.min(0.55, occ) - canopy * 0.22);
        const o = w * 2 * N + c * 2;
        this.occl[o] = v;
        this.occl[o + 1] = v;
        this.occl[o + N] = v;
        this.occl[o + N + 1] = v;
      }
    }
  }

  // ---- cover ----------------------------------------------------------------

  private *layCover(): Generator<void, void> {
    const L = this.layout;
    const N = this.vN;
    const T = this.terrain;
    const cv = L.cover;
    // a lake dressed as a reed bed has its reeds whatever the biome's cover says
    const reedW = L.lake_shore === 'reed' ? Math.max(cv.reed, 0.8) : cv.reed;
    const sea = L.sea_level;
    const fresh = L.water.filter((w) => w.kind !== 'sea');
    const lm = L.landmark;
    const near = fresh.map((wa) => (wa.line && wa.width ? nearLine(wa.line, wa.width / 2 + 1) : null));
    // The cover is only ever drawn within ~60 m of a camera standing in the
    // heart: bake the heart and that margin, nothing else.
    const reach = L.heart + 75;
    const [cx0, cz0] = L.center;
    for (let w = 0; w < N; w++) {
      if (w && !(w & 15)) yield; // (a slice: see lay)
      for (let c = 0; c < N; c++) {
        const [x, z] = this.at(N, c, w);
        const o = (w * N + c) * 4;
        if (!T.onMap(x, z)) continue;
        if (Math.abs(x - cx0) > reach || Math.abs(z - cz0) > reach) continue;
        const h = T.heightAt(x, z);
        const n = T.normalAt(x, z, 1);
        const slope = 1 - n[1];
        // nothing grows under water, on rock, on the road or in the building
        let open = 1 - smooth01(0.3, 0.5, slope);
        if (sea !== null && h < sea + 0.4) open = 0;
        let underFresh = false;
        for (let k = 0; k < fresh.length; k++) {
          const wa = fresh[k];
          if (wa.line && wa.width && near[k]!(x, z) < wa.width / 2 && h < waterLevelAt(wa, x, z) + 0.05) underFresh = true;
          if (wa.poly && wa.poly.length > 2 && h < wa.level - 0.05 && insidePoly(x, z, wa.poly)) underFresh = true;
        }
        if (underFresh) open = 0;
        const re = this.roadEdge(x, z);
        const pe = this.pathEdge(x, z);
        open *= smooth01(-0.2, 0.6, re) * smooth01(-0.35, 0.25, pe);
        if (lm && polyDist(x, z, lm.footprint) < 0.4) open = 0;
        // built ground: none in a footprint, a plaza, a court, on the setts; thin where it is trodden
        if (this.built && open > 0) open *= this.builtOpenAt(x, z);
        const ci = this.idx(this.cN, x, z);
        const wear = this.wear[ci];
        open *= 1 - smooth01(0.45, 0.85, wear);
        open *= 1 - this.stony[ci] * 0.7;
        for (const r of L.rocks) if (Math.abs(x - r.x) < r.r && Math.abs(z - r.z) < r.r && Math.hypot(x - r.x, z - r.z) < r.r * 0.9) open = 0;
        const bi = this.idx(this.bN, x, z);
        const forest = this.forest[bi];
        const heath = this.heath[bi];
        const shore = this.shore[bi];
        const wet = this.wet[bi];
        const n1 = fbm2(x / 17, z / 17, 91, 3);
        const n2 = fbm2(x / 9, z / 9, 93, 2);
        const n3 = fbm2(x / 31, z / 31, 95, 2);
        // grass: open ground, thinning in deep shade, on the sand and the heath
        // salt-bitten turf is short and thin: the sward is there, the tall grass is not
        const salt = this.salt[bi];
        let grass = cv.grass * (0.55 + 0.6 * n2) * (1 - forest * 0.75) * (1 - shore * 0.95) * (1 - heath * 0.55) * (1 - salt * 0.55);
        // (E6) a ploughland's sward is its crop, drawn by the ground: a few weeds' tufts, no meadow
        if (this.arable[this.idx(this.tN, x, z)] > 0) grass *= 0.2;
        // bracken: patches, liking slopes and wood edges
        let bracken = cv.bracken * smooth01(0.48, 0.62, n1 + slope * 0.4 + (forest > 0.1 && forest < 0.7 ? 0.12 : 0)) * (1 - shore);
        // heather: where the heath is
        let heather = Math.max(cv.heather * 0.35, heath) * smooth01(0.3, 0.55, n3 + heath * 0.4) * (1 - shore) * Math.min(1, cv.heather * 2 + heath) * (1 - salt * 0.7);
        // tall: marram on the dunes, reed at fresh water
        let tall = Math.max(cv.marram * (this.shingly ? 0.25 : 1) * shore * smooth01(0.4, 0.55, n2) * (sea !== null && h > sea + 1.6 ? 1 : 0), reedW * wet * smooth01(L.lake_shore === 'reed' ? 0.22 : 0.35, L.lake_shore === 'reed' ? 0.38 : 0.5, n1));
        grass *= open;
        bracken *= open;
        heather *= open;
        tall *= open;
        // THE HIGH GROUND (S2): the sward is short and thin toward the snow line,
        // heather coming in, no bracken high up; above the line nothing shows through the snow
        if (this.high > 0) {
          const alt = this.alpine[bi];
          grass *= 1 - 0.62 * alt;
          bracken *= 1 - smooth01(0.15, 0.5, alt);
          heather = Math.max(heather, alt * smooth01(0.35, 0.6, n3) * 0.7 * open);
          if (this.snowLine !== null) {
            const sl = 1 - smooth01(this.snowLine - 8, this.snowLine + 1, h + this.gully[bi] * 10 + (n1 - 0.5) * 6);
            grass *= sl;
            bracken *= sl;
            heather *= sl;
            tall *= sl;
          }
        }
        // where bracken or heather stand thick, the grass gives way
        grass *= 1 - Math.min(0.8, bracken + heather * 0.7);
        this.cover[o] = Math.round(Math.min(1, grass) * 255);
        this.cover[o + 1] = Math.round(Math.min(1, bracken) * 255);
        this.cover[o + 2] = Math.round(Math.min(1, heather) * 255);
        this.cover[o + 3] = Math.round(Math.min(1, tall) * 255);
      }
    }
  }

  // ---- upload ---------------------------------------------------------------

  /** The shader's rect: [x0, z0, 1/span, 1/span]. */
  texRect(): [number, number, number, number] {
    const r = this.rect;
    return [r.x0, r.z0, 1 / r.span, 1 / r.span];
  }

  // The uploaded bytes of B, C and D are KEPT and refilled in place: the
  // upload self-heals (atlas/fields selfHealUpload re-sends the array it was
  // given on its early frames and every 900 after), so a fresh array per
  // update was overwritten by the original a frame later (a wreck's stain
  // vanished).
  private bufB: Uint8Array | null = null;
  private bufC: Uint8Array | null = null;
  private bufD: Uint8Array | null = null;
  /** Field B's bytes (forest, heath, shore, wet), refilled in its one array. */
  bytesB(): Uint8Array {
    const enc = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 255);
    const nB = this.bN * this.bN;
    const B = (this.bufB ??= new Uint8Array(nB * 4));
    for (let i = 0; i < nB; i++) {
      B[i * 4] = enc(this.forest[i]);
      B[i * 4 + 1] = enc(this.heath[i]);
      B[i * 4 + 2] = enc(this.shore[i]);
      B[i * 4 + 3] = enc(this.wet[i]);
    }
    return B;
  }
  /** Field C's bytes (wear, contact, stony, occlusion). */
  bytesC(): Uint8Array {
    const enc = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 255);
    const nC = this.cN * this.cN;
    const C = (this.bufC ??= new Uint8Array(nC * 4));
    for (let i = 0; i < nC; i++) {
      C[i * 4] = enc(this.wear[i]);
      C[i * 4 + 1] = enc(this.contact[i]);
      C[i * 4 + 2] = enc(this.stony[i]);
      C[i * 4 + 3] = enc(this.occl[i]);
    }
    return C;
  }
  /** Field D's bytes (wrack, ridge, salt, thrift). */
  bytesD(): Uint8Array {
    const enc = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 255);
    const nB = this.bN * this.bN;
    const D = (this.bufD ??= new Uint8Array(nB * 4));
    for (let i = 0; i < nB; i++) {
      D[i * 4] = enc(this.wrack[i]);
      D[i * 4 + 1] = enc(this.ridge[i]);
      D[i * 4 + 2] = enc(this.salt[i]);
      D[i * 4 + 3] = enc(this.thrift[i]);
    }
    return D;
  }

  /** Field E's bytes (gully, scree apron, alpine turf). Uploaded once. */
  bytesE(): Uint8Array {
    const enc = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 255);
    const nB = this.bN * this.bN;
    const E = new Uint8Array(nB * 4);
    for (let i = 0; i < nB; i++) {
      E[i * 4] = enc(this.gully[i]);
      E[i * 4 + 1] = enc(this.apron[i]);
      E[i * 4 + 2] = enc(this.alpine[i]);
      E[i * 4 + 3] = 0;
    }
    return E;
  }

  /** (E6) Field T's bytes: R the ploughland's code (read at the nearest texel), G 1 on it (filtered: its edge). */
  bytesT(): Uint8Array {
    const T = new Uint8Array(this.arable.length * 4);
    for (let i = 0; i < this.arable.length; i++) {
      T[i * 4] = Math.round(this.arable[i] * 255);
      T[i * 4 + 1] = this.arable[i] > 0 ? 255 : 0;
    }
    return T;
  }

  textures(scene: Scene): FieldTextures {
    const steps = this.texturesSteps(scene);
    for (;;) {
      const r = steps.next();
      if (r.done) return r.value;
    }
  }

  /** textures() a field at a time (12-02): a town's backdrop round a house (castleBackdrop, through
   *  buildWildSceneSteps) spreads the uploads over frames; textures() drains it at once. */
  *texturesSteps(scene: Scene): Generator<void, FieldTextures> {
    const B = this.built;
    const enc = (v: number, far: number) => Math.round(Math.min(1, Math.max(0, v / far)) * 255);
    const nA = this.aN * this.aN;
    const A = new Uint8Array(nA * 4);
    for (let i = 0; i < nA; i++) {
      A[i * 4] = enc(this.roadD[i], ROAD_FAR);
      A[i * 4 + 1] = enc(this.roadW[i], 8);
      A[i * 4 + 2] = enc(this.pathD[i], PATH_FAR);
      A[i * 4 + 3] = enc(this.pathW[i], 4);
    }
    yield;
    const a = upload(scene, 'tex:wild:fieldA', A, this.aN, true);
    yield;
    const b = upload(scene, 'tex:wild:fieldB', this.bytesB(), this.bN, true);
    yield;
    const c = upload(scene, 'tex:wild:fieldC', this.bytesC(), this.cN, true);
    yield;
    const d = upload(scene, 'tex:wild:fieldD', this.bytesD(), this.bN, true);
    yield;
    const e = upload(scene, 'tex:wild:fieldE', this.bytesE(), this.bN, true);
    yield;
    const cover = upload(scene, 'tex:wild:cover', this.cover, this.vN, false);
    yield;
    return {
      a, b, c, d, e, cover,
      // the sixth field, only with built ground: the settlement's own, as its GroundField laid it
      ...(B ? { u: upload(scene, 'tex:wild:fieldU', B.field.data, B.field.n, true) } : {}),
      // (E6) an estate's ploughland, only with fields laid
      ...(this.tN > 1 ? { t: upload(scene, 'tex:wild:fieldT', this.bytesT(), this.tN, true) } : {}),
    };
  }
}

type FieldTextures = { a: RawTexture; b: RawTexture; c: RawTexture; d: RawTexture; e: RawTexture; cover: RawTexture; u?: RawTexture; t?: RawTexture };

const BUCKET = 32; // metres
const bucketKey = (cx: number, cz: number) => (cx + 4096) * 8192 + cz + 4096;

/** (T5b) Items bucketed by the BUCKET cells their box (r + pad) covers, in their own order: (x, z) reads only those
 *  that can reach it (a field's per-texel loop over a town's 1400 stands cost a second). */
function bucketed<T extends { x: number; z: number; r: number }>(list: readonly T[], pad: number): (x: number, z: number) => readonly T[] {
  const cells = new Map<number, T[]>();
  for (const s of list) {
    for (let cx = Math.floor((s.x - s.r - pad) / BUCKET); cx <= Math.floor((s.x + s.r + pad) / BUCKET); cx++) {
      for (let cz = Math.floor((s.z - s.r - pad) / BUCKET); cz <= Math.floor((s.z + s.r + pad) / BUCKET); cz++) {
        const k = bucketKey(cx, cz);
        const a = cells.get(k);
        if (a) a.push(s);
        else cells.set(k, [s]);
      }
    }
  }
  const none: readonly T[] = [];
  return (x, z) => cells.get(bucketKey(Math.floor(x / BUCKET), Math.floor(z / BUCKET))) ?? none;
}

/** (T5b) lineDist over a long line, from buckets: exact wherever the true distance is under `reach`, else Infinity
 *  or a value over `reach` (every caller's test fails there either way). */
function nearLine(pts: readonly XZ[], reach: number): (x: number, z: number) => number {
  if (pts.length < 2) return (x, z) => lineDist(x, z, pts);
  const segs = pts.slice(0, -1).map((a, i) => {
    const b = pts[i + 1];
    return { a, b, x: (a[0] + b[0]) / 2, z: (a[1] + b[1]) / 2, r: Math.hypot(b[0] - a[0], b[1] - a[1]) / 2 };
  });
  const at = bucketed(segs, reach);
  return (x, z) => {
    let best = Infinity;
    for (const s of at(x, z)) best = Math.min(best, segDist(x, z, s.a[0], s.a[1], s.b[0], s.b[1]).d);
    return best;
  };
}

function upload(scene: Scene, name: string, data: Uint8Array, n: number, mips: boolean): RawTexture {
  const tex = RawTexture.CreateRGBATexture(data, n, n, scene, mips, false, mips ? Texture.TRILINEAR_SAMPLINGMODE : Texture.BILINEAR_SAMPLINGMODE);
  tex.name = name;
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  selfHealUpload(scene, () => !!tex.getInternalTexture(), () => tex.update(data));
  return tex;
}

/** An outline's bounding box grown by `m` metres ([x0, z0, x1, z1]), or null. */
function polyBox(poly: readonly XZ[] | null, m: number): [number, number, number, number] | null {
  if (!poly || poly.length < 3) return null;
  let x0 = Infinity;
  let z0 = Infinity;
  let x1 = -Infinity;
  let z1 = -Infinity;
  for (const [x, z] of poly) {
    x0 = Math.min(x0, x);
    z0 = Math.min(z0, z);
    x1 = Math.max(x1, x);
    z1 = Math.max(z1, z);
  }
  return [x0 - m, z0 - m, x1 + m, z1 + m];
}

/** Signed distance to a polygon's outline (negative inside). */
export function polyDist(x: number, z: number, poly: readonly XZ[]): number {
  if (poly.length < 3) return Infinity;
  let d = Infinity;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [ax, az] = poly[j];
    const [bx, bz] = poly[i];
    const ex = bx - ax;
    const ez = bz - az;
    const l2 = ex * ex + ez * ez || 1;
    let t = ((x - ax) * ex + (z - az) * ez) / l2;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    d = Math.min(d, Math.hypot(x - ax - ex * t, z - az - ez * t));
  }
  return insidePoly(x, z, poly) ? -d : d;
}

/**
 * Metres from each heightmap sample to the sea (samples under the sea level
 * are 0), over the land: a two-pass chamfer (3-4) transform on the grid.
 */
export function landSeaDistance(terrain: WildTerrain, sea: number): Float32Array {
  const W = terrain.W;
  const H = terrain.H;
  const d = terrain.hf.data;
  const cell = terrain.frame.cell;
  const INF = 1e6;
  const D = new Float32Array(W * H);
  for (let i = 0; i < W * H; i++) D[i] = d[i] < sea ? 0 : INF;
  const a = cell;
  const b = cell * Math.SQRT2;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      let v = D[i];
      if (v === 0) continue;
      if (x > 0) v = Math.min(v, D[i - 1] + a);
      if (y > 0) {
        v = Math.min(v, D[i - W] + a);
        if (x > 0) v = Math.min(v, D[i - W - 1] + b);
        if (x < W - 1) v = Math.min(v, D[i - W + 1] + b);
      }
      D[i] = v;
    }
  }
  for (let y = H - 1; y >= 0; y--) {
    for (let x = W - 1; x >= 0; x--) {
      const i = y * W + x;
      let v = D[i];
      if (v === 0) continue;
      if (x < W - 1) v = Math.min(v, D[i + 1] + a);
      if (y < H - 1) {
        v = Math.min(v, D[i + W] + a);
        if (x < W - 1) v = Math.min(v, D[i + W + 1] + b);
        if (x > 0) v = Math.min(v, D[i + W - 1] + b);
      }
      D[i] = v;
    }
  }
  return D;
}

/**
 * How wide a coast's beach is, metres back from the waterline, by its form
 * (0: not a coast with a beach band - a cliff's cove keeps the old height
 * rule). A low coast is not all beach: the turf comes down to the stones.
 */
export function beachWidthOf(L: WildLayout): number {
  if (L.sea_level === null) return 0;
  switch (`${L.form ?? ''}`) {
    case 'headland':
      return 16;
    case 'bay':
      return 34;
    case 'shingle_spit':
      return 30;
    case 'salt_marsh':
      return 7;
    case 'dunes':
      return 55;
    case 'strand_bluff':
      return 40;
    case 'stream_mouth':
      return 45;
    default:
      break;
  }
  const s = `${L.biome} ${L.kind}`;
  if (/cliff/i.test(s) && L.cliff && L.cliff.length > 1) return 0;
  if (/beach|dune|strand/i.test(s)) return 48;
  if (/coast|shore|cove|sea/i.test(s)) return 24;
  return 0;
}

/** 0 = a sandy shore, 1 = shingle, by form (else the biome, as it always was). */
export function shoreIsShingle(L: WildLayout): number {
  switch (`${L.form ?? ''}`) {
    case 'headland':
    case 'shingle_spit':
      return 1;
    case 'bay':
    case 'salt_marsh':
    case 'dunes':
    case 'strand_bluff':
    case 'stream_mouth':
      return 0;
    default:
      return /beach|dune|sand/i.test(`${L.biome} ${L.kind}`) ? 0 : 1;
  }
}
