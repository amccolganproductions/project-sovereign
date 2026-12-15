import type { BackendAPI, OverworldPayload } from '../../net/BackendAPI';
import { Heightfield } from '../Heightfield';
import type { TerrainRegion } from '../Heightfield';
import { worldStore } from '../WorldStore';
import type { Coast } from './coast';
import { COAST_RELIEF, buildCoast, packCoastField } from './coast';
import { hashString, now } from './fields';
import type { Landcover } from './landcover';
import { buildLandcover } from './landcover';
import type { PoliticalFields } from './politicalPaint';
import { buildPoliticalPaint } from './politicalPaint';
import type { RouteField } from './routes';
import { buildRouteField } from './routes';
import type { RiverValleys } from './valleys';
import { shapeRiverValleys } from './valleys';

/**
 * THE ATLAS WORLD — the painted map's WHOLE-MAP CPU bakes, once per world per
 * session (the County Atlas epic, design A).
 *
 * The river valleys (drainage needs the whole map), the reshaped coast, the
 * landcover, the political paint, the route field and the packed coast field
 * are all deterministic functions of the world payload and its heightfield.
 * The overworld (atlasLand.ts), the county map and Ride & Talk
 * (world/county/countyLand.ts) all draw from THIS one bake, so they stand on
 * the same reshaped land, the same river lines and the same coast: "the
 * county map may never disagree with the world map" is structural here, not
 * tuned.
 *
 * CPU data ONLY. No texture, mesh or scene is made or kept here — every
 * scene builds its own GPU objects from these arrays (buildAtlasLand is still
 * the overworld's per-scene GPU factory) and the arrays are never mutated by
 * any consumer.
 *
 * KEYED ON THE PAYLOAD AND HEIGHTFIELD OBJECTS. worldStore fetches both once
 * per session and is never reset in place: a world switch reloads the page
 * (MenuManager.enterWorld -> reloadInto). Keying on object identity (a
 * WeakMap) means a different world's payload can never be served a stale
 * bake, even if worldStore ever learns to reset, and a dropped payload frees
 * its bake with it.
 *
 * worldStore.heightfield is NEVER mutated: the valley pass works on a copy
 * (`shaped`), the coast on another (`coast.hf`), and the drape copy is a third.
 */

/** Slopes in the baked hillshade are scaled by this (the geometry is not) —
 *  atlasLand.ts's chart relief (see its note there). */
export const SHADE_RELIEF = 1.15;

/** The marker kinds that must stand on land (MapMarkers draws them), and the
 *  radius of land each keeps under it. */
export const PIN_RADIUS: Record<string, number> = {
  Settlement: 2.4,
  Fortification: 2.4,
  Village: 2.0,
  "Traveler's Inn": 1.6,
  Mine: 1.6,
};

export interface AtlasWorld {
  readonly world: OverworldPayload;
  /** The exporter's heightfield (worldStore's; never mutated). */
  readonly hf: Heightfield;
  /** The whole map, in world units. */
  readonly region: TerrainRegion;
  /** The rivers' valleys (valleys.ts): the ONE river line every consumer uses. */
  readonly valleys: RiverValleys;
  /** The valley-shaped copy, in the exporter's units (relief thresholds). */
  readonly shaped: Heightfield;
  /** The reshaped coast (a further copy, relief-lifted) and its fields. */
  readonly coast: Coast;
  /** What the shared layer drapes on: the land, and the water SURFACE at sea. */
  readonly drapeHf: Heightfield;
  /** The stable per-world seed (a hash of the county ids). */
  readonly seed: number;
  readonly cover: Landcover;
  readonly pol: PoliticalFields;
  /** The overworld's route field (map-scale half-widths, texel 0.5). */
  readonly routes: RouteField;
  /** The packed coast field (coast.ts packCoastField): normals, shore, kingdom border. */
  readonly coastBytes: Uint8Array;
  /** Bake ms by pass, as the bake that made this measured them. */
  readonly ms: Record<string, number>;
  readonly totalMs: number;
}

const cache = new WeakMap<OverworldPayload, WeakMap<Heightfield, Promise<AtlasWorld>>>();

/** The atlas world for this payload and heightfield — baked on first call,
 *  the same promise ever after. */
export function atlasWorld(world: OverworldPayload, hf: Heightfield): Promise<AtlasWorld> {
  let byHf = cache.get(world);
  if (!byHf) {
    byHf = new WeakMap();
    cache.set(world, byHf);
  }
  let p = byHf.get(hf);
  if (!p) {
    // Synchronous CPU work behind a promise: a rejection (a malformed
    // payload) is dropped from the cache so a retry bakes again.
    p = new Promise<AtlasWorld>((resolve) => resolve(bakeAtlasWorld(world, hf)));
    const entry = p;
    p.catch(() => {
      if (byHf!.get(hf) === entry) byHf!.delete(hf);
    });
    byHf.set(hf, p);
  }
  return p;
}

/** The atlas world of the session's world (worldStore's payload and field). */
export async function atlasWorldOf(api: BackendAPI): Promise<AtlasWorld> {
  const [world, hf] = await Promise.all([worldStore.overworld(api), worldStore.heightfield(api)]);
  return atlasWorld(world, hf);
}

/** True once the bake for this payload and field exists (for the bake log). */
export function atlasWorldCached(world: OverworldPayload, hf: Heightfield): boolean {
  return !!cache.get(world)?.get(hf);
}

function bakeAtlasWorld(world: OverworldPayload, hf: Heightfield): AtlasWorld {
  const t0 = now();
  let last = t0;
  const ms: Record<string, number> = {};
  const lap = (k: string) => {
    const t = now();
    ms[k] = Math.round(t - last);
    last = t;
  };
  const region: TerrainRegion = { minX: 0, minZ: 0, maxX: hf.width, maxZ: hf.height };
  const points = (type: string) =>
    world.locations.filter((l) => l.type === type).map((l) => ({ x: l.x, z: l.y }));

  // The rivers' valleys first, on a copy in the exporter's own units: the
  // coast then lifts the relief of land that already has them. `shaped` is
  // what every relief threshold reads (landcover, the conifer line);
  // `valleys.rivers` is the ONE river line the route field, the bridges, the
  // landcover's river margin and the trees' clearance all use.
  const valleys = shapeRiverValleys({
    world,
    heights: hf.data,
    grid: { x0: 0, z0: 0, texel: 1, W: hf.width, H: hf.height },
  });
  const shaped = new Heightfield(valleys.heights, hf.width, hf.height);
  lap('rivers');
  const coast = buildCoast(shaped, {
    relief: COAST_RELIEF,
    cliffs: points('Cliffs'),
    beaches: points('Beach'),
    coastlines: points('Coastline'),
    pins: world.locations
      .filter((l) => PIN_RADIUS[l.type] != null)
      .map((l) => ({ x: l.x, z: l.y, r: PIN_RADIUS[l.type] })),
    pinPaths: world.roads.map((r) => r.path).filter((p): p is [number, number][] => !!p && p.length > 1),
  });
  lap('coast');
  const seed = hashString(
    world.locations
      .filter((l) => l.type === 'County')
      .map((l) => l.id)
      .sort()
      .join('|'),
  );
  const cover = buildLandcover({ world, heights: shaped, coast, seed, rivers: valleys.rivers });
  lap('landcover');
  const pol = buildPoliticalPaint(world, coast);
  lap('political');
  const routes = buildRouteField(world, valleys.rivers, region);
  lap('routes');
  const coastBytes = packCoastField(coast, SHADE_RELIEF, pol.kingdomNear);
  lap('normals');

  // What the shared layer drapes on: the reshaped land, and the WATER
  // SURFACE (y = 0) at sea — not the sea floor under an opaque sea, where a
  // home outline or a route that crosses a bay would sink out of sight and
  // leave fins where it surfaced.
  const drapeData = new Float32Array(coast.hf.data.length);
  for (let i = 0; i < drapeData.length; i++) drapeData[i] = Math.max(0, coast.hf.data[i]);
  const drapeHf = new Heightfield(drapeData, coast.hf.width, coast.hf.height);
  lap('drape');

  return {
    world,
    hf,
    region,
    valleys,
    shaped,
    coast,
    drapeHf,
    seed,
    cover,
    pol,
    routes,
    coastBytes,
    ms,
    totalMs: Math.round(now() - t0),
  };
}
