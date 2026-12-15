import type { OverworldPayload, WorldLocation } from '../../net/BackendAPI';
import { realmColor, REALM_PALETTE } from '../PoliticalOverlay';
import type { MapMode } from '../PoliticalOverlay';
import type { Coast } from './coast';
import type { FieldGrid } from './fields';
import { fillRing } from './fields';

/**
 * THE POLITICAL PAINT — realm fills and borders drawn BY the terrain shader.
 *
 * The classic map draped every kingdom polygon as a ribbon, and kingdom
 * polygons trace the coast: the pale band round every shore (ivory in the
 * painted modes, PoliticalOverlay.ts) and its fins down the coastal wall.
 * Here a border exists only where two LAND texels of different realms meet,
 * so there is never one on a coast, and nothing is draped at all.
 *
 * Three fields:
 *  - an INDEX raster (RG8, 16-bit, NEAREST, twice the heightfield's density)
 *    of which county each point belongs to — 0 is none (the sea). Mountain
 *    polygons sit in the holes between counties; each is painted as the
 *    county that CONTAINS it (world.contains), so a range takes its realm's
 *    colour instead of a white gap.
 *  - a PALETTE (RGBA8, NEAREST): per index, the county's, its duchy's and its
 *    kingdom's colour (realmColor, the classic palette) — rows 0, 1, 2. The
 *    map mode is a uniform that picks the row.
 *  - BORDER DISTANCE, per level (kingdom, duchy, county), on the heightfield
 *    grid, filtered. Borders are the county and mountain polygons' own
 *    edges — exact lines, not the raster's staircase — cut into short
 *    pieces, each kept only if the index on its two sides names two
 *    different realms on land. Each level stores TWO things:
 *     - the VECTOR from the texel to the nearest border point (dx, dz).
 *       An unsigned distance does not survive bilinear filtering: halfway
 *       between two texel centres a line reads half a texel away, so a thin
 *       line broke into dashes (atlas-p2-verify1, duchy mode). The vector is
 *       LINEAR across a line, so its filtered length is exact there;
 *     - the plain distance, as 1 - d/REACH. The vector flips at the medial
 *       axis between two borders and filters to a false zero there; the
 *       plain distance does not, so the shader takes max(|vector|, plain -
 *       0.75): exact near a line, never a false line between two.
 *    Packed: borderA = K.dx, K.dz, D.dx, D.dz; borderB = C.dx, C.dz, C.d,
 *    D.d; and K.d rides in the coast field's alpha (coast.ts). Vectors are
 *    +-REACH around 128; a ZEROED texel reads as a far vector and no
 *    border within reach, never as a border everywhere.
 *
 * The shader draws a line of a screen-constant width (clamped in world
 * units) from the proximity, anti-aliased, and fills a realm CK3-style: the
 * land's own texture showing through, the colour strongest at the border.
 */

/** How far (map units) the border proximity reaches. */
export const BORDER_REACH = 6;
/** Border pieces are at most this long (map units). */
const PIECE = 1.0;
/** How far either side of a piece the index is read to classify it. */
const SIDE = 0.9;

/** The shader's mode uniform. Economy (4) reads palette row 3, which stays
 *  transparent (bare land) until setEconomy paints the counties the lord knows.
 *  Faith shares it (marriage under strain P6): only one of the two is ever
 *  shown, and each repaints row 3 (setEconomy) when it is chosen. */
export const MODE_INDEX: Record<MapMode, number> = { terrain: 0, kingdom: 1, duchy: 2, county: 3, economy: 4, faith: 4, war: 4 };

export interface PoliticalFields {
  /** The index raster's grid (texel 0.5). */
  idxGrid: FieldGrid;
  /** RG8: county index (1-based) low, high. */
  idx: Uint8Array;
  /** RGBA8, `palW` x 4: rows county, duchy, kingdom, economy; alpha 255 = a
   *  realm (row 3: a county whose food band the lord knows). */
  palette: Uint8Array;
  palW: number;
  /** County id -> its 1-based palette index (row 3 is repainted by id). */
  indexOf: Map<string, number>;
  /** RGBA8 on the coast grid: kingdom and duchy border vectors. */
  borderA: Uint8Array;
  /** RGBA8 on the coast grid: county border vector, county and duchy
   *  border proximity (1 - d/REACH). */
  borderB: Uint8Array;
  /** One byte per coast-grid texel: kingdom border proximity (the coast
   *  field's alpha). */
  kingdomNear: Uint8Array;
  /** Per 1-based index: the realm key the duchy and kingdom modes paint the
   *  county as (index 0, the sea, is ''). The overworld's realm hover lights
   *  every county sharing the hovered one's key. */
  duchyKey: string[];
  kingdomKey: string[];
  /** Counties painted (for the log). */
  counties: number;
  pieces: number;
}

export function buildPoliticalPaint(world: OverworldPayload, coast: Coast, grid?: FieldGrid): PoliticalFields {
  // The grid painted on — the coast's own by default, a county's rectangle
  // at a finer texel for a county-scale reuse. Land is read off the coast.
  const g = grid ?? coast.grid;
  const cg = coast.grid;
  const typeOf = new Map(world.locations.map((l) => [l.id, l.type]));

  // county -> duchy -> kingdom, and mountain -> county, from CONTAINS
  const parentOf = new Map<string, string>();
  const mountainCounty = new Map<string, string>();
  for (const [a, b] of world.contains) {
    const ta = typeOf.get(a);
    const tb = typeOf.get(b);
    if ((ta === 'Duchy' && tb === 'County') || (ta === 'Kingdom' && tb === 'Duchy')) parentOf.set(b, a);
    if (ta === 'County' && tb === 'Mountain') mountainCounty.set(b, a);
  }
  const geoDuchyOf = (c: string) => parentOf.get(c) ?? c;
  const geoKingdomOf = (c: string) => {
    const d = parentOf.get(c);
    return (d ? parentOf.get(d) : undefined) ?? d ?? c;
  };

  // The realms as they ARE, from the de facto liege edges (world-titles,
  // 10-28): an independent county or duchy wears its own colour, and a
  // conquered county its conqueror's. A title is keyed by its capital
  // LOCATION, so a realm keeps the colour the geographic paint gave it.
  const tierOf = new Map(world.titles.map((t) => [t.id, t.tier]));
  const capOf = new Map<string, string>();
  const countyTitle = new Map<string, string>();
  for (const [t, loc] of world.title_edges?.capitals ?? []) {
    capOf.set(t, loc);
    if (tierOf.get(t) === 'Count' && typeOf.get(loc) === 'County') countyTitle.set(loc, t);
  }
  const lieges = new Map<string, string>();
  for (const [v, l] of world.title_edges?.de_facto ?? []) lieges.set(v, l);
  const chainOf = (c: string): string[] => {
    const t = countyTitle.get(c);
    if (!t) return [];
    const out = [t];
    for (let cur = lieges.get(t); cur && !out.includes(cur) && out.length < 6; cur = lieges.get(cur)) out.push(cur);
    return out;
  };
  // Duchy mode: the first ducal title above the county; a county with no
  // liege is its own realm; one held straight under a crown keeps its
  // de jure duchy, as the duchy map in the classic games does.
  const duchyOf = (c: string) => {
    const chain = chainOf(c);
    if (!chain.length) return geoDuchyOf(c);
    const duke = chain.find((t) => tierOf.get(t) === 'Duke');
    if (duke) return capOf.get(duke) ?? geoDuchyOf(c);
    return chain.length === 1 ? c : geoDuchyOf(c);
  };
  // Kingdom mode: the top of the de facto chain - the realm.
  const kingdomOf = (c: string) => {
    const chain = chainOf(c);
    if (!chain.length) return geoKingdomOf(c);
    return capOf.get(chain[chain.length - 1]) ?? geoKingdomOf(c);
  };

  const counties = world.locations.filter((l) => l.type === 'County' && l.polygon && l.polygon.length > 0);
  const indexOf = new Map<string, number>();
  counties.forEach((c, i) => indexOf.set(c.id, i + 1));
  const nIdx = counties.length + 1;
  const duchyKey = ['', ...counties.map((c) => duchyOf(c.id))];
  const kingdomKey = ['', ...counties.map((c) => kingdomOf(c.id))];

  // --- the palette -------------------------------------------------------
  const palW = Math.max(64, Math.ceil(nIdx / 64) * 64);
  const palette = new Uint8Array(palW * 4 * 4);
  const put = (row: number, i: number, rgb: [number, number, number]) => {
    const o = (row * palW + i) * 4;
    palette[o] = Math.round(rgb[0] * 255);
    palette[o + 1] = Math.round(rgb[1] * 255);
    palette[o + 2] = Math.round(rgb[2] * 255);
    palette[o + 3] = 255;
  };
  // NEIGHBOURS NEVER SHARE A COLOUR (bug inbox 10-29: "make sure each
  // duchy has a different colour"): a pure hash into twelve colours gave two
  // bordering duchies the same fill about one time in twelve, and the border
  // line alone could not tell them apart. Each realm keeps its hash colour
  // where no neighbour holds it, else takes the next free one round the
  // palette; the busiest realms choose first (Welsh-Powell), deterministic.
  const keyColours = (keyOf: (c: string) => string): Map<string, [number, number, number]> => {
    const adj = new Map<string, Set<string>>();
    for (const c of counties) {
      const k = keyOf(c.id);
      if (!adj.has(k)) adj.set(k, new Set());
    }
    for (const [a, b] of world.borders ?? []) {
      if (!indexOf.has(a) || !indexOf.has(b)) continue;
      const ka = keyOf(a);
      const kb = keyOf(b);
      if (ka === kb) continue;
      adj.get(ka)?.add(kb);
      adj.get(kb)?.add(ka);
    }
    const order = [...adj.keys()].sort((x, y) =>
      (adj.get(y)!.size - adj.get(x)!.size) || (x < y ? -1 : x > y ? 1 : 0));
    const pick = new Map<string, number>();
    const n = REALM_PALETTE.length;
    for (const k of order) {
      const start = REALM_PALETTE.indexOf(realmColor(k));
      const taken = new Set([...adj.get(k)!].map((m) => pick.get(m)).filter((v) => v !== undefined));
      let ci = start;
      for (let step = 0; step < n; step++) {
        const cand = (start + step) % n;
        if (!taken.has(cand)) { ci = cand; break; }
      }
      pick.set(k, ci);
    }
    return new Map([...pick].map(([k, ci]) => [k, REALM_PALETTE[ci]]));
  };
  const duchyColour = keyColours(duchyOf);
  const kingdomColour = keyColours(kingdomOf);
  counties.forEach((c, k) => {
    put(0, k + 1, realmColor(c.id));
    put(1, k + 1, duchyColour.get(duchyOf(c.id)) ?? realmColor(duchyOf(c.id)));
    put(2, k + 1, kingdomColour.get(kingdomOf(c.id)) ?? realmColor(kingdomOf(c.id)));
  });

  // --- the index raster, at twice the heightfield's density -------------
  const idxTexel = g.texel / 2;
  const idxGrid: FieldGrid = {
    x0: g.x0 - g.texel / 2 + idxTexel / 2,
    z0: g.z0 - g.texel / 2 + idxTexel / 2,
    texel: idxTexel,
    W: g.W * 2,
    H: g.H * 2,
  };
  const raw = new Uint16Array(idxGrid.W * idxGrid.H);
  for (const c of counties) {
    const v = indexOf.get(c.id)!;
    for (const ring of c.polygon!) fillRing(raw, idxGrid, ring, v);
  }
  // Mountains fill the holes between counties; painted as their county.
  const mountains: { loc: WorldLocation; v: number }[] = [];
  for (const m of world.locations) {
    if (m.type !== 'Mountain' || !m.polygon) continue;
    const owner = mountainCounty.get(m.id);
    const v = owner ? indexOf.get(owner) : undefined;
    if (!v) continue;
    mountains.push({ loc: m, v });
    for (const ring of m.polygon) fillRing(raw, idxGrid, ring, v);
  }
  const idx = new Uint8Array(raw.length * 2);
  for (let i = 0; i < raw.length; i++) {
    idx[i * 2] = raw[i] & 255;
    idx[i * 2 + 1] = raw[i] >> 8;
  }

  // --- border proximity from the polygons' own edges --------------------
  const idxAt = (x: number, z: number): number => {
    const c = Math.round((x - idxGrid.x0) / idxTexel);
    const r = Math.round((z - idxGrid.z0) / idxTexel);
    if (c < 0 || r < 0 || c >= idxGrid.W || r >= idxGrid.H) return 0;
    return raw[r * idxGrid.W + c];
  };
  const landAt = (x: number, z: number): boolean => {
    const c = Math.round((x - cg.x0) / cg.texel);
    const r = Math.round((z - cg.z0) / cg.texel);
    if (c < 0 || r < 0 || c >= cg.W || r >= cg.H) return false;
    return coast.land[r * cg.W + c] === 1;
  };
  const n = g.W * g.H;
  // Per level: the best distance so far, and the vector to that point.
  const best = [0, 1, 2].map(() => new Float32Array(n).fill(BORDER_REACH + 1));
  const vecX = [0, 1, 2].map(() => new Float32Array(n));
  const vecZ = [0, 1, 2].map(() => new Float32Array(n));
  const stamp = (level: number, ax: number, az: number, bx: number, bz: number) => {
    const bd = best[level];
    const vx = vecX[level];
    const vz = vecZ[level];
    const dx = bx - ax;
    const dz = bz - az;
    const len2 = dx * dx + dz * dz;
    const t = g.texel;
    const R = BORDER_REACH;
    const c0 = Math.max(0, Math.floor((Math.min(ax, bx) - R - g.x0) / t));
    const c1 = Math.min(g.W - 1, Math.ceil((Math.max(ax, bx) + R - g.x0) / t));
    const r0 = Math.max(0, Math.floor((Math.min(az, bz) - R - g.z0) / t));
    const r1 = Math.min(g.H - 1, Math.ceil((Math.max(az, bz) + R - g.z0) / t));
    for (let r = r0; r <= r1; r++) {
      const pz = g.z0 + r * t;
      for (let c = c0; c <= c1; c++) {
        const px = g.x0 + c * t;
        let u = len2 > 1e-12 ? ((px - ax) * dx + (pz - az) * dz) / len2 : 0;
        u = u < 0 ? 0 : u > 1 ? 1 : u;
        const qx = ax + dx * u - px;
        const qz = az + dz * u - pz;
        const d = Math.hypot(qx, qz);
        const i = r * g.W + c;
        if (d < bd[i]) {
          bd[i] = d;
          vx[i] = qx;
          vz[i] = qz;
        }
      }
    }
  };
  let pieces = 0;
  const rings: [number, number][][] = [];
  for (const c of counties) rings.push(...c.polygon!);
  for (const m of mountains) rings.push(...m.loc.polygon!);
  for (const ring of rings) {
    for (let k = 0; k < ring.length; k++) {
      const [ax, az] = ring[k];
      const [bx, bz] = ring[(k + 1) % ring.length];
      const len = Math.hypot(bx - ax, bz - az);
      if (len < 1e-6) continue;
      const nx = -(bz - az) / len;
      const nz = (bx - ax) / len;
      const steps = Math.ceil(len / PIECE);
      for (let s = 0; s < steps; s++) {
        const t0 = s / steps;
        const t1 = (s + 1) / steps;
        const px = ax + (bx - ax) * (t0 + t1) * 0.5;
        const pz = az + (bz - az) * (t0 + t1) * 0.5;
        const lx = px + nx * SIDE;
        const lz = pz + nz * SIDE;
        const rx = px - nx * SIDE;
        const rz = pz - nz * SIDE;
        const i1 = idxAt(lx, lz);
        const i2 = idxAt(rx, rz);
        if (!i1 || !i2 || i1 === i2) continue;
        if (!landAt(lx, lz) || !landAt(rx, rz)) continue; // never a border on a coast
        const x0 = ax + (bx - ax) * t0;
        const z0 = az + (bz - az) * t0;
        const x1 = ax + (bx - ax) * t1;
        const z1 = az + (bz - az) * t1;
        pieces++;
        stamp(2, x0, z0, x1, z1);
        if (duchyKey[i1] !== duchyKey[i2]) stamp(1, x0, z0, x1, z1);
        if (kingdomKey[i1] !== kingdomKey[i2]) stamp(0, x0, z0, x1, z1);
      }
    }
  }
  const R = BORDER_REACH;
  const encV = (v: number) => Math.round((0.5 + 0.5 * Math.max(-1, Math.min(1, v / R))) * 255);
  const encD = (d: number) => Math.round(Math.max(0, 1 - d / R) * 255);
  const borderA = new Uint8Array(n * 4);
  const borderB = new Uint8Array(n * 4);
  const kingdomNear = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const o = i * 4;
    borderA[o] = encV(vecX[0][i]);
    borderA[o + 1] = encV(vecZ[0][i]);
    borderA[o + 2] = encV(vecX[1][i]);
    borderA[o + 3] = encV(vecZ[1][i]);
    borderB[o] = encV(vecX[2][i]);
    borderB[o + 1] = encV(vecZ[2][i]);
    borderB[o + 2] = encD(best[2][i]);
    borderB[o + 3] = encD(best[1][i]);
    kingdomNear[i] = encD(best[0][i]);
  }

  return {
    idxGrid, idx, palette, palW, indexOf, borderA, borderB, kingdomNear, duchyKey, kingdomKey,
    counties: counties.length, pieces,
  };
}
