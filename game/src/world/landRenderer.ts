import type { AbstractMesh, Mesh } from '@babylonjs/core';
import type { Heightfield } from './Heightfield';
import type { MapMode } from './PoliticalOverlay';
import type { RiverCrossing } from './mapMarkers';

/**
 * The world map's land renderer: the painted atlas (world/atlas/), under ONE
 * shared interaction layer in OverworldTier — labels, markers, travellers,
 * picking, route layers, the home marker. The seam was built for the Atlas
 * epic's A/B against the old colormap map ('classic'), which the user retired
 * on 2026-09-26 once the atlas won; it stays as the contract a future
 * county-map land can also meet (the atlas modules are region-parameterised).
 */
export type LandStyle = 'atlas';

/**
 * What the overworld's shared layer needs from a land renderer.
 *
 * `hf` is the heightfield EVERY drape samples — markers, travellers, labels,
 * the camera's ground, the route ribbons, the home outline. The atlas reshapes
 * the coast and the river valleys, so it returns a COPY: worldStore.heightfield is a module-cached
 * promise that CountyTier and RoadTier also await, and must never be mutated.
 */
export interface LandRenderer {
  readonly style: LandStyle;
  /** The pickable ground: a left-click on it descends into its county. */
  readonly terrain: Mesh;
  readonly hf: Heightfield;
  /** Keys 1-5 and the map-mode chips land here. */
  setMode(mode: MapMode): void;
  /**
   * The Economy mode's county colours (commodities wave 2): county id -> rgb;
   * a county left out (one the lord does not know) shows bare land.
   */
  setEconomy?(colors: Map<string, [number, number, number]>): void;
  /** The county painted at a map point (mountains count as their county's),
   *  or null over the sea. */
  countyAt?(x: number, z: number): string | null;
  /**
   * Light the realm `mode` paints this county as — its kingdom, its duchy,
   * or the county itself — or nothing (null, or a mode with no realms).
   */
  setRealmHover?(countyId: string | null, mode: MapMode): void;
  /**
   * The shared layer's own casters for the sun's shadows — MapMarkers'
   * thin-instanced sources, built AFTER the land (OverworldTier calls this
   * once they exist). A land that casts no shadows leaves it out.
   */
  attachShadowCasters?(casters: AbstractMesh[]): void;
  /**
   * The river crossings this land draws bridges for. Those inside a town's,
   * a village's or a castle's marker join that marker as a bridge add-on
   * (MapMarkers, the composite icons); the land draws only the rest. Absent
   * on a land that draws no bridges.
   */
  readonly markerCrossings?: readonly RiverCrossing[];
}
