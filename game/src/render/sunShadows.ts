import {
  AbstractMesh,
  CascadedShadowGenerator,
  DirectionalLight,
  RenderTargetTexture,
  Scene,
  ShadowGenerator,
} from '@babylonjs/core';
import { settings } from '../core/settings';

/**
 * Cast shadows from the sun.
 *
 * Four things about this are load-bearing, and three of them are failures
 * that look like "the shadow map is broken" rather than like a wrong setting:
 *
 * 1. **`receiveShadows` defaults to FALSE and this repo sets it nowhere.**
 *    The only mention anywhere is a negation. A generator with a perfect
 *    caster list and no receivers renders nothing at all, which is the most
 *    likely first bug and reads as a broken shadow map rather than as one
 *    line missing.
 *
 * 2. **`autoUpdateExtends` must be OFF.** shadowGenerator derives its ortho
 *    box from the render list's bounding boxes; one town-spanning
 *    thin-instance bucket therefore yields a town-spanning frustum, and every
 *    shadow in the settlement turns to mush at once.
 *
 * 3. **The caster list is EXPLICIT, never `scene.meshes`.** The overworld has
 *    189 meshes with 14 active; an implicit list is several hundred draws the
 *    instant it is switched on, and the draw-call gate would not see them
 *    because they are in a different render pass.
 *
 * 4. **Figures are NOT casters, and this is not negotiable.** Their whole
 *    shape lives in their own vertex shader, which the shadow depth pass does
 *    not run — you would get an undeformed alpha-blended rest-pose blob,
 *    arms down, solid even mid-dissolve. It also costs a third draw PER
 *    CASCADE: about +141 in a 47-soul hall against a ~165 baseline. They have
 *    the sun-visibility term in the ghost shader instead.
 *
 * And one that is a trap rather than a bug: do NOT reach for
 * `forceBackFacesOnly` to fix acne. `gableSource` has `backFaceCulling =
 * false` and an open underside, so it would vanish from the shadow map
 * entirely. Lean on `normalBias`.
 */

/**
 * Four tiers and not five, and the omission is deliberate:
 *
 * - **The overworld casts only close in (the atlas map).** It had none, on
 *   the argument that at a 920-unit camera radius one shadow texel covers
 *   several world units. That holds for a box fixed over the whole map, and
 *   not for cascades that follow the camera: CascadedShadowGenerator fits
 *   its cascades to the camera's own frustum, and `followRigRadius` keeps
 *   `shadowMaxZ` in step with the rig's radius, so at a castle's close view
 *   the cascades span a few hundred units and a keep's shadow is crisp. As
 *   the camera pulls back past OVERWORLD.fadeFrom the shadows fade out
 *   (darkness to 1) and the map stops re-rendering them; at the whole-map
 *   survey the map has none, and reads as terrain from the sun's hillshade.
 *   Its casters are the place markers, the trees, bridges and harbours
 *   (world/atlas/atlasLand.ts); its receivers the terrain and the sea. No
 *   receiver casts, so there is no acne to bias against — the bias is kept
 *   near zero so a keep's shadow stays at its foot.
 * - **The road gets none.** Its scene is terrain, a road ribbon and the
 *   column of souls — and souls are never casters. The caster list would be
 *   empty, so `installSunShadows` would return null anyway; wiring it would
 *   be a no-op that looked like coverage.
 *
 * `'interior'` is the OUTDOOR sun of an interior scene — a keep standing in
 * its real bailey (render/outdoors.ts, castleBackdrop.ts) — and never the
 * rooms': it has the settlement tier's ladder because it draws the settlement
 * tier's castle at the settlement tier's distances. Its caster and receiver
 * lists are out-of-doors only (outdoors.ts says why, and what never joins).
 */
export type ShadowTier = 'settlement' | 'county' | 'interior' | 'overworld';

/** 'auto' resolves here so nothing downstream has to think about it. */
export function resolvedGraphics(): 'low' | 'medium' | 'high' {
  try {
    const q = new URLSearchParams(location.search).get('gfx');
    if (q === 'low' || q === 'medium' || q === 'high') return q;
  } catch {
    /* headless tooling — fall through to the setting */
  }
  const g = settings.current.graphics;
  // 'auto' is medium until something measures the card. Deliberately not a
  // backend call: getPerfMode() is the LLM's tier and asking it here would
  // couple the renderer to a service that relaunches llama-server.
  return g === 'low' || g === 'medium' || g === 'high' ? g : 'medium';
}

export interface ShadowOpts {
  tier: ShadowTier;
  /** Region size in world units — the ortho box and shadowMaxZ derive from it. */
  extent: number;
  /** Where the shadowed area is centred (the camera's home target). */
  centre: { x: number; z: number };
  casters: AbstractMesh[];
  /** Everything the shadows must land on. Silently nothing without these. */
  receivers: AbstractMesh[];
  /** Depth/normal bias overrides. The open-country scene rides the interior
   *  tier but its cascades span hundreds of metres, where the interior's
   *  0.008/0.02 eroded a trunk's shadow off its foot - trees seemed to float
   *  (bug inbox 10-29). */
  bias?: number;
  normalBias?: number;
}

export function installSunShadows(
  scene: Scene,
  sun: DirectionalLight | null,
  opts: ShadowOpts,
): CascadedShadowGenerator | null {
  const gfx = resolvedGraphics();
  if (!sun || !settings.current.shadows || gfx === 'low') return null;
  const casters = opts.casters.filter(Boolean);
  if (casters.length === 0) return null;

  const size = gfx === 'high' ? 2048 : 1024;
  const gen = new CascadedShadowGenerator(size, sun, false);
  gen.numCascades = opts.tier === 'county' ? 2 : gfx === 'high' ? 4 : 3;
  // Mandatory with this rig: the camera pans on an eased smoother, and
  // unstabilised cascades crawl with every sub-pixel of that motion.
  gen.stabilizeCascades = true;
  gen.lambda = 0.85;
  gen.cascadeBlendPercentage = 0.05;
  gen.depthClamp = true;
  gen.usePercentageCloserFiltering = true;
  gen.filteringQuality = ShadowGenerator.QUALITY_MEDIUM;
  gen.bias = 0.008;
  gen.normalBias = 0.02;
  // ZERO, and this is a real decision: the sky fill IS the ambient in shadow.
  // Darkening on top of it double-fills and the shadows come out milky.
  gen.darkness = 0;
  // No `useRedTextureType` line: it is a CONSTRUCTOR argument, not a
  // property, and CascadedShadowGenerator already defaults it to true (the
  // base ShadowGenerator defaults it to false). The single-channel map is
  // therefore already what we are paying for.
  gen.shadowMaxZ = opts.extent * 1.6;
  gen.autoCalcDepthBounds = false; // a DepthReducer chain of extra passes

  for (const m of casters) gen.addShadowCaster(m, false);
  for (const m of opts.receivers) if (m) m.receiveShadows = true;

  // Manual ortho bounds. See (2) above — without this the box is derived from
  // the render list and one town-spanning bucket ruins every cascade.
  sun.autoUpdateExtends = false;
  const half = opts.extent * 0.62;
  sun.orthoLeft = -half;
  sun.orthoRight = half;
  sun.orthoBottom = -half;
  sun.orthoTop = half;
  sun.shadowMinZ = 1;
  sun.shadowMaxZ = opts.extent * 1.6;
  sun.position.set(opts.centre.x, opts.extent * 0.9, opts.centre.z);

  if (opts.bias !== undefined) gen.bias = opts.bias;
  if (opts.normalBias !== undefined) gen.normalBias = opts.normalBias;
  if (opts.tier === 'overworld') {
    gen.bias = 0.0006;
    gen.normalBias = 0;
    followRigRadius(scene, gen);
  }

  scene.onDisposeObservable.addOnce(() => gen.dispose());
  return gen;
}

/** The overworld's cascades against the rig radius (see the tier notes). */
const OVERWORLD = {
  /** shadowMaxZ = radius x reach, never under minZ. */
  reach: 2.6,
  minZ: 160,
  /** Radii over which the shadows fade out as the camera pulls back. */
  fadeFrom: 360,
  fadeTo: 560,
};

function followRigRadius(scene: Scene, gen: CascadedShadowGenerator): void {
  let last = -1;
  const map = gen.getShadowMap();
  const obs = scene.onBeforeRenderObservable.add(() => {
    const r = (scene.activeCamera as { radius?: number } | null)?.radius;
    if (typeof r !== 'number' || (last > 0 && Math.abs(r / last - 1) < 0.02)) return;
    last = r;
    gen.shadowMaxZ = Math.max(OVERWORLD.minZ, r * OVERWORLD.reach);
    const t = Math.min(1, Math.max(0, (r - OVERWORLD.fadeFrom) / (OVERWORLD.fadeTo - OVERWORLD.fadeFrom)));
    gen.darkness = t * t * (3 - 2 * t);
    // Faded right out, the map stops re-rendering its casters every frame.
    if (map) {
      const want = t >= 1 ? RenderTargetTexture.REFRESHRATE_RENDER_ONCE : RenderTargetTexture.REFRESHRATE_RENDER_ONEVERYFRAME;
      if (map.refreshRate !== want) map.refreshRate = want;
    }
  });
  scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(obs));
}
