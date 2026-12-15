import type { OverworldPayload } from '../../net/BackendAPI';
import type { Heightfield } from '../Heightfield';
import type { Coast } from './coast';
import { coastOn } from './coast';
import type { FieldGrid } from './fields';
import { fbm2, forDisc, forSegment, sampleField, smooth01, vnoise } from './fields';

/**
 * THE LANDCOVER — what grows where, as a deterministic field on the CPU.
 *
 * There is no biome raster in the world. What there is: the heights, the
 * coast, the rivers, the settlements, and 3-5 WILDERNESS POINTS per county
 * (backend/db/poi_generator.py) typed Forest, Plains, Hills, Scrubland,
 * Wetlands, Riverbank, Foothills, Mountainside, Coastline, Beach, Cliffs —
 * places the player can travel to, which the map had never shown. Each
 * becomes a noise-warped blob of its cover; the settlements get a ring of
 * farmland; the heights give rock and snow; a light background woodland
 * keeps the land between the points from reading bare.
 *
 * The layers are COMPOSITED in priority order (a later layer covers what is
 * under it: farmland clears the wood round a village, snow lies on rock), so
 * the weights always sum to at most one and MEADOW is the remainder.
 *
 * Packed into two RGBA8 textures:
 *   A = forest, farmland, heath, scrub
 *   B = rock, snow, sand, marsh
 * A ZEROED texel therefore decodes as plain meadow — VRAM pressure zeroing a
 * mip level degrades to grass, never to a map of rock (textureHeal.ts; the
 * same law as settlementGround.ts). The terrain material's tile array holds
 * the nine painted biomes in the order of BIOME_LAYERS.
 *
 * Seeded from a stable hash of the world, so a world always paints the same.
 */

/** Tile-array layer of each biome; 0 (meadow) is the remainder weight. */
export const BIOME_LAYERS = ['meadow', 'forest', 'farmland', 'heath', 'scrub', 'rock', 'snow', 'sand', 'marsh'] as const;
export type Biome = (typeof BIOME_LAYERS)[number];

/** Channel of each non-meadow biome: 0-3 in texture A, 4-7 in texture B. */
const CH = { forest: 0, farmland: 1, heath: 2, scrub: 3, rock: 4, snow: 5, sand: 6, marsh: 7 } as const;
type Cover = keyof typeof CH;

export interface Landcover {
  grid: FieldGrid;
  /** RGBA8: forest, farmland, heath, scrub. */
  a: Uint8Array;
  /** RGBA8: rock, snow, sand, marsh. */
  b: Uint8Array;
  /** 0..1 woodland at a world point — the forests phase scatters trees by it. */
  forestDensity(x: number, z: number): number;
}

/** A wilderness POI type's blob: radius (map units) and what it lays down. */
const WILD: Record<string, { r: number; cover: [Cover | 'meadow', number][] }> = {
  Plains: { r: 20, cover: [['meadow', 0.85]] },
  Hills: { r: 19, cover: [['heath', 0.72]] },
  Foothills: { r: 19, cover: [['heath', 0.6]] },
  Scrubland: { r: 18, cover: [['scrub', 0.85]] },
  Forest: { r: 23, cover: [['forest', 0.96]] },
  Mountainside: { r: 16, cover: [['heath', 0.45], ['rock', 0.5]] },
  Wetlands: { r: 15, cover: [['marsh', 0.92]] },
  Riverbank: { r: 11, cover: [['marsh', 0.7]] },
  // A crag: many Cliffs points stand far inland (median ~16 units from the
  // sea in farrowdalefell, some 60+), so the coast's cliff faces (coast.ts)
  // cannot be all they show — each is also a rocky outcrop.
  Cliffs: { r: 6.5, cover: [['heath', 0.35], ['rock', 0.55]] },
};
/** The order the wilderness layers are composited in (later covers earlier). */
const WILD_ORDER = ['Plains', 'Hills', 'Foothills', 'Scrubland', 'Mountainside', 'Forest', 'Riverbank', 'Wetlands', 'Cliffs'];

/**
 * Farmland per settled place: the radius (map units) its fields reach, and
 * how far out along its roads they run. The fields are not a ring: they
 * follow the lie of the land (flat, low, dry ground; never up a slope or
 * onto the shore), stretch out along the roads, and thin out at their edge
 * into scattered fields in meadow (the terrain's height blend decides field
 * by field) — the phase-3 review's "blobby, scalloped round" rings.
 */
const FARMS: Record<string, { r: number; road: number }> = {
  Settlement: { r: 12, road: 20 },
  Village: { r: 8, road: 12 },
  Fortification: { r: 5, road: 7 },
};
/** Half-width (map units) of the fields along a road near a settled place. */
const FARM_LANE = 3.2;

export interface LandcoverInput {
  world: OverworldPayload;
  /** Heights in the EXPORTER's units (the relief thresholds are in them): the
   *  valley-shaped copy (valleys.ts), before the coast's relief lift. */
  heights: Heightfield;
  /** The rivers AS DRAWN (valleys.ts `rivers`: meandered, with their
   *  estuaries), so the damp margin follows the water on the map; the
   *  world's route paths when absent. */
  rivers?: { path: [number, number][] }[];
  coast: Coast;
  seed: number;
  /** The grid to paint on; the coast's own (the heightfield's samples) by
   *  default. A county-scale reuse passes gridOver(countyRect, finer texel). */
  grid?: FieldGrid;
}

export function buildLandcover(inp: LandcoverInput): Landcover {
  const { world, heights, seed } = inp;
  const g = inp.grid ?? inp.coast.grid;
  const n = g.W * g.H;
  const coast = coastOn(inp.coast, g);
  const land = coast.land;
  const shore = coast.shore;
  // Heights and slopes by world position, so any grid can be painted.
  const h = new Float32Array(n);

  // --- per-texel inputs: steepness and two noises ----------------------
  const steep = new Float32Array(n);
  const warp = new Float32Array(n);
  const fine = new Float32Array(n);
  for (let r = 0; r < g.H; r++) {
    const pz = g.z0 + r * g.texel;
    for (let c = 0; c < g.W; c++) {
      const i = r * g.W + c;
      if (!land[i]) continue;
      const px = g.x0 + c * g.texel;
      h[i] = heights.sample(px, pz);
      const hx = heights.sample(px + 1, pz) - heights.sample(px - 1, pz);
      const hz = heights.sample(px, pz + 1) - heights.sample(px, pz - 1);
      steep[i] = Math.hypot(hx, hz) * 0.5;
      warp[i] = fbm2(px / 9.5, pz / 9.5, seed);
      fine[i] = vnoise(px / 2.7, pz / 2.7, seed + 5);
    }
  }

  // --- the weights, and the compositor ---------------------------------
  const w: Float32Array[] = Array.from({ length: 8 }, () => new Float32Array(n));
  const cov = new Float32Array(n);
  /** Lay `cov` (x k) over everything below as `cover`; meadow only clears. */
  const lay = (cover: Cover | 'meadow', k: number) => {
    const ch = cover === 'meadow' ? -1 : CH[cover];
    for (let i = 0; i < n; i++) {
      const a = cov[i] * k;
      if (a <= 0) continue;
      const keep = 1 - a;
      for (let q = 0; q < 8; q++) w[q][i] *= keep;
      if (ch >= 0) w[ch][i] += a;
    }
  };
  const blob = (x: number, z: number, radius: number, wobble = 0.7) => {
    forDisc(g, x, z, radius * 1.45, (i, d) => {
      if (!land[i]) return;
      const dd = d / radius + (warp[i] - 0.5) * wobble + (fine[i] - 0.5) * 0.18;
      const v = 1 - smooth01(0.72, 1.0, dd);
      if (v > cov[i]) cov[i] = v;
    });
  };

  // 1. Background: heath on the uplands, a light woodland between places.
  cov.fill(0);
  for (let i = 0; i < n; i++) {
    if (!land[i]) continue;
    const e = h[i] + (warp[i] - 0.5) * 5;
    cov[i] = smooth01(9, 14, e) * (1 - smooth01(19, 25, e)) * (0.45 + 0.55 * fine[i]);
  }
  lay('heath', 0.6);
  cov.fill(0);
  for (let r = 0; r < g.H; r++) {
    const pz = g.z0 + r * g.texel;
    for (let c = 0; c < g.W; c++) {
      const i = r * g.W + c;
      if (!land[i]) continue;
      const px = g.x0 + c * g.texel;
      const wood = fbm2(px / 23, pz / 23, seed + 11) * 0.8 + warp[i] * 0.2;
      cov[i] =
        smooth01(0.54, 0.68, wood) * smooth01(2.5, 6, shore[i]) * (1 - smooth01(20, 26, h[i])) * (1 - smooth01(0.9, 1.6, steep[i]));
    }
  }
  lay('forest', 0.82);

  // 2. The wilderness points, type by type.
  const byType = new Map<string, { x: number; y: number }[]>();
  for (const l of world.locations) {
    if (!WILD[l.type] && !FARMS[l.type]) continue;
    if (l.estate_of) continue;      // (E7b) an estate mill's Riverbank: no marsh blob on a dry county
    const list = byType.get(l.type) ?? [];
    list.push({ x: l.x, y: l.y });
    byType.set(l.type, list);
  }
  for (const type of WILD_ORDER) {
    const spec = WILD[type];
    const pts = byType.get(type);
    if (!pts) continue;
    cov.fill(0);
    for (const p of pts) blob(p.x, p.y, spec.r);
    for (const [cover, k] of spec.cover) lay(cover, k);
  }

  // 3. Rivers: a green, damp margin — marsh by the water in the lowlands.
  const riverD = new Float32Array(n).fill(99);
  for (const rv of inp.rivers ?? world.rivers) {
    const path = rv.path;
    if (!path || path.length < 2) continue;
    for (let k = 1; k < path.length; k++) {
      forSegment(g, path[k - 1][0], path[k - 1][1], path[k][0], path[k][1], 5, (i, d) => {
        if (d < riverD[i]) riverD[i] = d;
      });
    }
  }
  cov.fill(0);
  for (let i = 0; i < n; i++) {
    if (!land[i] || riverD[i] > 5) continue;
    cov[i] = (1 - smooth01(0.8, 3.6 + fine[i] * 1.2, riverD[i])) * (1 - smooth01(8, 14, h[i])) * (0.5 + 0.5 * warp[i]);
  }
  lay('marsh', 0.45);

  // 4. Farmland round every settled place, and out along its roads.
  cov.fill(0);
  const places: { x: number; z: number; r: number; road: number }[] = [];
  const placeById = new Map<string, { x: number; z: number; road: number }>();
  for (const l of world.locations) {
    const f = FARMS[l.type];
    if (!f) continue;
    const p = { x: l.x, z: l.y, r: f.r, road: f.road };
    places.push(p);
    placeById.set(l.id, p);
  }
  for (const p of places) {
    forDisc(g, p.x, p.z, p.r * 1.6, (i, d, px, pz) => {
      if (!land[i]) return;
      // a large, slow warp so the edge follows no circle
      const wob = (fbm2(px / 17, pz / 17, seed + 21) - 0.5) * 0.9 + (warp[i] - 0.5) * 0.35;
      const v = 1 - smooth01(0.3, 1.25, d / p.r + wob);
      if (v > cov[i]) cov[i] = v;
    });
  }
  // along the roads, near a settled place
  const farmRoad = (ax: number, az: number, bx: number, bz: number, p: { x: number; z: number; road: number }) => {
    forSegment(g, ax, az, bx, bz, FARM_LANE * 1.6, (i, d) => {
      if (!land[i]) return;
      const px = g.x0 + (i % g.W) * g.texel;
      const pz = g.z0 + Math.floor(i / g.W) * g.texel;
      const out = Math.hypot(px - p.x, pz - p.z) / p.road;
      const v = (1 - smooth01(0.35, 1.0, d / FARM_LANE + (warp[i] - 0.5) * 0.5)) * (1 - smooth01(0.5, 1.0, out));
      if (v > cov[i]) cov[i] = v;
    });
  };
  // A road runs between two places; the fields run out from the settled
  // ones along it (HAS_ROAD comes both ways, so each end is seen once).
  for (const road of world.roads) {
    const path = road.path;
    const p = placeById.get(road.from);
    if (!path || path.length < 2 || !p) continue;
    {
      const reach = p.road + FARM_LANE * 2;
      for (let k = 1; k < path.length; k++) {
        const [ax, az] = path[k - 1];
        const [bx, bz] = path[k];
        if (Math.hypot((ax + bx) / 2 - p.x, (az + bz) / 2 - p.z) > reach) continue;
        farmRoad(ax, az, bx, bz, p);
      }
    }
  }
  // the lie of the land
  for (let i = 0; i < n; i++) {
    if (cov[i] <= 0) continue;
    cov[i] *= smooth01(0.8, 2.4, shore[i]) * (1 - smooth01(0.55, 1.15, steep[i])) * (1 - smooth01(16, 22, h[i]));
  }
  lay('farmland', 0.92);

  // 5. The shore: a thin fringe of sand everywhere, a real beach where the
  //    world has one; rock where it has cliffs. Sea texels take the shore's
  //    cover too, so the waterline never filters toward meadow.
  cov.fill(0);
  for (let i = 0; i < n; i++) {
    const b = coast.beach[i];
    const cl = coast.cliff[i];
    if (!land[i]) {
      cov[i] = 1 - cl;
      continue;
    }
    const wide = 1.1 + 6.5 * b;
    const sd = shore[i] + (warp[i] - 0.5) * (0.8 + 2.4 * b);
    cov[i] = (1 - smooth01(wide * 0.5, wide, sd)) * (0.55 + 0.4 * b) * (1 - cl);
  }
  lay('sand', 1);

  // 6. Rock: steep ground, the high ground, the cliffs.
  cov.fill(0);
  for (let i = 0; i < n; i++) {
    const cl = coast.cliff[i];
    if (!land[i]) {
      cov[i] = cl;
      continue;
    }
    const e = h[i] + (warp[i] - 0.5) * 6 + (fine[i] - 0.5) * 2;
    const high = smooth01(17, 23, e);
    const cliffy = shore[i] < 3 ? 0 : smooth01(1.0, 1.8, steep[i] + (fine[i] - 0.5) * 0.4);
    const face = cl * (1 - smooth01(1.2, 4.2, shore[i] + (warp[i] - 0.5) * 2));
    cov[i] = Math.max(high * 0.92, cliffy * 0.85, face * 0.95);
  }
  lay('rock', 1);

  // 7. Snow on the peaks, thinner on the steepest faces.
  cov.fill(0);
  for (let i = 0; i < n; i++) {
    if (!land[i]) continue;
    const e = h[i] + (warp[i] - 0.5) * 7 + (fine[i] - 0.5) * 2.5;
    cov[i] = smooth01(28, 32, e) * (1 - 0.45 * smooth01(1.6, 2.6, steep[i]));
  }
  lay('snow', 1);

  // --- pack --------------------------------------------------------------
  const a = new Uint8Array(n * 4);
  const bb = new Uint8Array(n * 4);
  for (let i = 0; i < n; i++) {
    const o = i * 4;
    for (let q = 0; q < 4; q++) {
      a[o + q] = Math.round(Math.min(1, w[q][i]) * 255);
      bb[o + q] = Math.round(Math.min(1, w[q + 4][i]) * 255);
    }
  }

  return {
    grid: g,
    a,
    b: bb,
    forestDensity: (x, z) => sampleField(a, g, x, z, 4, 0) / 255,
  };
}
