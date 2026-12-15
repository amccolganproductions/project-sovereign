/**
 * The atlas: the painted world-map renderer (Atlas epic).
 *
 * Every module here is REGION-PARAMETERISED, as buildTerrainMesh's `region`
 * is: it takes a world-space rectangle and a resolution rather than assuming
 * the whole 1600x900 map. That is so a future Tier-2 county-map overhaul can
 * adopt them unchanged — CountyTier passes its county's rectangle and a finer
 * resolution, and gets the same coast, landcover, paint and routes drawn at
 * county scale:
 *  - coast.ts      reshapes the (shared, never mutated) heightfield once, on
 *                  its own grid; coastOn() reads its fields onto any grid.
 *  - landcover.ts  and politicalPaint.ts take an optional FieldGrid
 *                  (fields.gridOver(countyRect, texel)).
 *  - terrainMaterial.ts buildAtlasTerrainMesh and water.ts buildAtlasSea
 *                  take a TerrainRegion; the materials read the fields through
 *                  a world-space rect (fields.gridRect), so a county-sized
 *                  field drapes a county-sized mesh.
 *  - biomeTiles.ts is world-independent and cached for the session.
 * atlasWorld.ts holds the WHOLE-MAP CPU bakes (valleys, coast, landcover,
 * political paint, routes) once per world per session; atlasLand.ts is the
 * overworld's per-scene GPU assembly of them, and world/county/countyLand.ts
 * the county map's and Ride & Talk's.
 */
export { buildAtlasLand } from './atlasLand';
export { atlasWorld, atlasWorldOf } from './atlasWorld';
export type { AtlasWorld } from './atlasWorld';
