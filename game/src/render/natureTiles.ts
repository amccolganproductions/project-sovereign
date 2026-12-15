import { Constants, RawTexture2DArray, Scene, Texture } from '@babylonjs/core';
import { selfHealUpload } from '../world/atlas/fields';
import { kitCobblePixels } from './settlementKit';
import { resolvedGraphics } from './sunShadows';
import {
  BASE_LAYERS, NATURE_LAYERS, S, getNatureBase, getNatureCombined, hydrateNatureBase, hydrateNatureBuilt,
  paintTiles, setCobblePixels, type NatureTiles,
} from './natureTilesPaint';
import { prewarmNatureSlot } from './texPrewarm';

export { NATURE_LAYERS, NL, NATURE_TILE_M, hydrateNatureBase, hydrateNatureBuilt, type NatureLayer, type NatureTiles } from './natureTilesPaint';

/**
 * NATURE TILES — the ground of open country at walking distance, painted.
 *
 * Ten 512² tileable tiles in one texture array (~14 MB with mips), each
 * painted for a repeat of a few METRES, so at eye level a meadow is blades
 * and clumps, a wood floor is leaves, twigs and moss, a cliff is lichened
 * stone with its grain:
 *
 *   0 grass   1 forest floor   2 heath   3 rock   4 scree   5 sand
 *   6 shingle 7 earth (a track) 8 mud    9 noise (four channels of smooth
 *   periodic noise at different scales — the shaders' cheap noise source)
 *
 * RGB is albedo in the house grade's gamma space (tuned under ACES at
 * exposure 1.45, like the settlement kit). A is a 0..1 height: the shaders
 * height-blend layers on it (a stone stands out of the grass, sand fills
 * between pebbles) and light it as surface-gradient relief.
 *
 * Painted off-thread & cached in IndexedDB by texPrewarm.ts, uploaded per scene.
 * Not wild-only: any tier that wants close natural ground can bind it.
 *
 * BUILT GROUND (PLAN_WILD W1) appends two more, painted and uploaded only for
 * a scene that has built ground (natureTileTexture's `built`): 10 setts, 11
 * flags. Appended, never inserted: the ten above keep their indices, and a
 * scene without built ground gets exactly the ten-layer array it always had.
 */

// ---------------------------------------------------------------------------
// The array
// ---------------------------------------------------------------------------

/** The ten open-country tiles; with `built` the built ground's two appended. Blocks the main thread if not prewarmed. */
export function natureTiles(built = false): NatureTiles {
  if (!built) {
    const had = getNatureBase();
    if (had) return had;
    hydrateNatureBase(paintBlocking(0, BASE_LAYERS));
    return getNatureBase()!;
  }
  const combined = getNatureCombined();
  if (combined) return combined;
  if (!getNatureBase()) hydrateNatureBase(paintBlocking(0, BASE_LAYERS));
  if (!getNatureCombined()) hydrateNatureBuilt(paintBlocking(BASE_LAYERS, NATURE_LAYERS.length));
  return getNatureCombined()!;
}

function paintBlocking(from: number, to: number): NatureTiles {
  const t0 = performance.now();
  if (to > BASE_LAYERS) setCobblePixels(kitCobblePixels());
  const tiles = paintTiles(from, to);
  console.info(`[nature] painted ${to - from} ground tiles at ${S}px in ${Math.round(performance.now() - t0)} ms (once per session) (main, blocking)`);
  return tiles;
}

/**
 * Hydrates from IndexedDB or paints off the main thread via texPrewarm.ts so no frame stalls;
 * natureTileTexture (sync) then finds them cached. Backwards-compatible wrapper for InteriorTier.ts.
 */
export function prewarmNatureTiles(built = false): Promise<void> {
  return prewarmNatureSlot(built);
}

/**
 * The tiles as a mipmapped texture array on `scene` (one per scene). `built`:
 * the twelve-layer array (setts and flags appended); a ten-layer ask in a
 * scene that already holds the twelve gets those (the same ten indices).
 */
export function natureTileTexture(scene: Scene, built = false): RawTexture2DArray {
  const name = built ? 'tex:nature:tiles+built' : 'tex:nature:tiles';
  const had = scene.getTextureByName(name) ?? (built ? null : scene.getTextureByName('tex:nature:tiles+built'));
  if (had) return had as RawTexture2DArray;
  const painted = natureTiles(built);
  // the low tier (PLAN_WILD W4) uploads from the 256 mip: the same tiles, a quarter of the memory
  const lod = resolvedGraphics() === 'low' ? 1 : 0;
  const tiles = { ...painted, size: painted.size >> lod, mips: painted.mips.slice(lod) };
  const tex = new RawTexture2DArray(
    tiles.mips[0],
    tiles.size,
    tiles.size,
    tiles.layers,
    Constants.TEXTUREFORMAT_RGBA,
    scene,
    true,
    false,
    Texture.TRILINEAR_SAMPLINGMODE,
  );
  tex.name = name;
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 8;
  const webgpu = scene.getEngine().isWebGPU;
  const upload = () => {
    tex.update(tiles.mips[0]);
    if (webgpu) for (let l = 1; l < tiles.mips.length; l++) tex.updateMipLevel(tiles.mips[l], l);
  };
  if (webgpu) for (let l = 1; l < tiles.mips.length; l++) tex.updateMipLevel(tiles.mips[l], l);
  selfHealUpload(scene, () => !!tex.getInternalTexture(), upload);
  return tex;
}
