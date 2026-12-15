import {
  Color3,
  Color4,
  ImageProcessingConfiguration,
  Scene,
  StandardMaterial,
} from '@babylonjs/core';

/**
 * The regal/medieval palette — warm browns, ivory/parchment, gold.
 * Every material in the world should be drawn from (or harmonize with)
 * this family so the whole game reads as one illuminated manuscript.
 */
export const PALETTE = {
  parchment: Color3.FromHexString('#EFE3C4'),
  ivory: Color3.FromHexString('#F6F0DE'),
  woodDark: Color3.FromHexString('#3E2B1F'),
  wood: Color3.FromHexString('#6B4B32'),
  woodLight: Color3.FromHexString('#8A6A48'),
  gold: Color3.FromHexString('#C9A227'),
  goldBright: Color3.FromHexString('#E8C95C'),
  ink: Color3.FromHexString('#2B2016'),
  grass: Color3.FromHexString('#7C9A5A'),
  grassDeep: Color3.FromHexString('#5D7A43'),
  forest: Color3.FromHexString('#46603A'),
  stone: Color3.FromHexString('#9C927E'),
  stoneDark: Color3.FromHexString('#6E6554'),
  plaster: Color3.FromHexString('#E3D5B3'),
  roofRed: Color3.FromHexString('#8F4A38'),
  sea: Color3.FromHexString('#57728B'),
  seaDeep: Color3.FromHexString('#3E5570'),
  ember: Color3.FromHexString('#E08A3C'),
};

/** Scene clear colors per mood (Color4 needs the alpha byte). */
export const CLEAR = {
  sea: Color4.FromHexString('#2E3F52FF'),
  sky: Color4.FromHexString('#8FA3B0FF'),
  duskInterior: Color4.FromHexString('#191009FF'),
};

/**
 * The ambient floor. Every surface used to carry this as an emissive
 * self-lift (`emissiveColor = colour * 0.18`) so nothing went pure black
 * under a single weak hemispheric light — which also meant no surface
 * could EVER be darker than 18% of its own albedo, whatever the light did.
 * Shadow, night and firelight pooling were arithmetically impossible.
 *
 * It now rides `ambientColor` instead, which lands in exactly the same
 * place in the shader (see `flatMat`) but is multiplied by
 * `scene.ambientColor` — one global dial the clock can turn.
 */
export const HOUSE_AMBIENT = 0.18;

/**
 * The house exposure. The brightness setting scales this.
 *
 * Picked off a sweep over a real settlement, not off the ACES curve. ACES
 * darkens as it deepens, so an uncompensated grade makes the whole world
 * dimmer rather than richer; 1.45 lands the midtones back on today's values
 * (grass 181 ungraded, ~182 here) while the curve's toe still pulls the
 * darks down (horizon 107 -> ~96) and saturated colour gains depth (a roof
 * red goes 158,82,62 -> 153,62,43: R holds while G and B fall away).
 */
export const HOUSE_EXPOSURE = 1.45;
export const HOUSE_CONTRAST = 1.12;
/**
 * Vignette weight. Deliberately gentle, and the reason is structural: the
 * sky is `scene.clearColor`, a CLEAR op, which no material-stage grade can
 * reach — so every pixel of graded terrain diverges from the ungraded sky
 * behind it, and a heavy vignette turns that divergence into a visible seam
 * along the horizon. It can be pushed once there is a real sky MESH to
 * vignette alongside everything else.
 */
export const HOUSE_VIGNETTE = 0.35;
// Tried 0.58 when the interior backdrop went from black to daylight, to buy
// back some contrast for the banner over it. Reverted: the reason above is
// structural and outdoor-wide, and the banner is a UI problem with a UI fix
// (a shadow behind the text) rather than a reason to seam every horizon.

/**
 * Look-dev escape hatches, same convention as `?gl=1` and `?fps=`:
 *   ?grade=0        no tone curve at all (the A/B, and the ghost-inertness proof)
 *   ?exposure=1.7   override the exposure
 *   ?contrast=1.1   override the contrast
 *   ?vignette=0.35  override the vignette weight (0 turns it off)
 *
 * Tuning a grade by argument is guesswork; tuning it by sweeping a real
 * settlement and reading the pixels is not.
 */
function gradeParam(name: string): number | null {
  try {
    const raw = new URLSearchParams(location.search).get(name);
    if (raw === null) return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : null;
  } catch {
    return null; // no window (headless tooling) — the defaults stand
  }
}

function gradeDisabled(): boolean {
  try {
    return new URLSearchParams(location.search).get('grade') === '0';
  } catch {
    return false;
  }
}

/**
 * The house colour grade: ACES tone mapping, a warm vignette, and dither.
 *
 * Applied INLINE — `applyByPostProcess` stays at its `false` default, so
 * the grade happens inside the StandardMaterial fragment shader that is
 * already running (`default.fragment` takes its `IMAGEPROCESSING` branch).
 * Zero render targets, zero extra passes, zero draw calls.
 *
 * Do NOT reach for a `DefaultRenderingPipeline` here. Two reasons, both
 * measured rather than guessed:
 *
 *  - With `hdr: true` it flips `applyByPostProcess` on, which makes every
 *    StandardMaterial emit LINEAR while the ghost shader keeps writing
 *    gamma. The figures are alpha-blended INTO that buffer, and blending
 *    across two colour spaces is not correctable afterwards.
 *  - Its bloom is `step(threshold, luma)` — a hard binary cut — and in this
 *    palette the warm light SOURCES are darker than the pale non-sources:
 *    PALETTE.ember (the hearth) is luma 0.591, the default calm mood aura
 *    #E9E4D0 is 0.893, and the whitewash facade is 0.931. No threshold
 *    blooms the fire while excluding every soul's aura and every white
 *    wall. Hearth glow is placed additive geometry instead — authored,
 *    not thresholded.
 *
 * Call once per scene, immediately after `new Scene()`, so materials pick
 * up the right defines on their first compile instead of being dirtied.
 *
 * It also seeds `scene.ambientColor`, deliberately: that is where every
 * `flatMat` surface's floor now lives, and a tier that got the grade but
 * not the ambient would drop every one of its surfaces to black. Binding
 * the two together means a tier cannot be half-migrated. The atmosphere
 * module overwrites the ambient afterwards once the clock drives it.
 */
export function applyHouseGrade(scene: Scene, exposure = HOUSE_EXPOSURE): void {
  // NOT optional, and deliberately above the `?grade=0` bail: this is where
  // every flatMat surface's light lives now, so skipping it renders a black
  // world. `grade=0` means "no tone curve", never "no light".
  scene.ambientColor = new Color3(HOUSE_AMBIENT, HOUSE_AMBIENT, HOUSE_AMBIENT);
  if (gradeDisabled()) return;
  const ip = scene.imageProcessingConfiguration;
  ip.isEnabled = true;
  ip.toneMappingEnabled = true;
  ip.toneMappingType = ImageProcessingConfiguration.TONEMAPPING_ACES;
  ip.exposure = gradeParam('exposure') ?? exposure;
  ip.contrast = gradeParam('contrast') ?? HOUSE_CONTRAST;
  const vig = gradeParam('vignette') ?? HOUSE_VIGNETTE;
  ip.vignetteEnabled = vig > 0;
  ip.vignetteWeight = vig;
  ip.vignetteCameraFov = 0.8;
  // Warm black, not neutral grey: a grey vignette reads as a dirty lens,
  // a warm one reads as the light falling off at the edge of the frame.
  ip.vignetteColor = new Color4(0.05, 0.04, 0.035, 0);
  ip.vignetteBlendMode = ImageProcessingConfiguration.VIGNETTEMODE_MULTIPLY;
  // 8-bit banding shows badly on large low-contrast gradients — which is
  // most of a fogged hillside and all of a night sky.
  ip.ditheringEnabled = true;
  ip.ditheringIntensity = 1 / 255;
}

/**
 * The brightness slider's one write.
 *
 * Exposure is the right dial for it and a CSS `filter: brightness()` on the
 * canvas is the wrong one — the latter grades the UI overlay along with the
 * world, so raising the brightness to find your way across a dark hall would
 * also wash out the dialogue panel sitting over it.
 *
 * `?exposure=` still wins, because that hatch exists so a look-dev sweep can
 * pin a value while a stray saved setting would otherwise move it underneath
 * the sweep.
 */
export function setHouseExposure(scene: Scene, brightness = 1): void {
  if (gradeDisabled()) return;
  const base = gradeParam('exposure') ?? HOUSE_EXPOSURE;
  scene.imageProcessingConfiguration.exposure = base * Math.max(0.2, brightness);
}

let rawIp: ImageProcessingConfiguration | null = null;

/**
 * The opt-out, for materials whose colour is already final.
 *
 * Additive light (halos, blink trails, prop glows) and unlit light SOURCES
 * (lit windows, gold thresholds) are summed against a tuned budget;
 * running them through a tone curve changes that sum and their
 * carefully-set alphas stop meaning what they meant. Hand this to such a
 * material and it renders raw.
 *
 * One shared instance is safe: a material removes its own observer in
 * `dispose()` (standardMaterial: `onUpdateParameters.remove(...)`), so
 * nothing is pinned when a scene dies.
 */
export function rawImageProcessing(): ImageProcessingConfiguration {
  if (!rawIp) {
    rawIp = new ImageProcessingConfiguration();
    rawIp.isEnabled = false;
  }
  return rawIp;
}

/**
 * Cheap stylized flat material: pure diffuse + a small ambient lift,
 * zero specular.
 *
 * The lift rides `ambientColor`, not `emissiveColor`. Those land in the
 * SAME place — `default.fragment` computes
 *
 *   finalDiffuse = clamp(diffuseBase*diffuseColor + emissiveColor
 *                        + vAmbientColor, 0.0, 1.0) * baseColor.rgb
 *
 * with `vAmbientColor = scene.ambientColor * material.ambientColor`
 * (standardMaterial binds exactly that). So with `scene.ambientColor` at
 * HOUSE_AMBIENT the pixels are unchanged from the old emissive self-lift —
 * but the floor is now a scene-wide dial the day/night clock can turn,
 * instead of 50 hardcoded constants no light could ever get under.
 *
 * `lift` is the effective floor: leave it alone indoors, drop it outdoors
 * where a real sun does the work.
 */
export function flatMat(
  scene: Scene,
  name: string,
  color: Color3,
  lift = HOUSE_AMBIENT,
): StandardMaterial {
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = color;
  m.specularColor = Color3.Black();
  // Babylon defaults to 4 and walks a mesh's lights in SCENE ORDER, stopping
  // at the cap — it does NOT pick the nearest. An interior already spends two
  // on the ambient fill and the hearth, so window sun would silently never
  // arrive. Raised here rather than at 50 call sites.
  m.maxSimultaneousLights = 8;
  // scale() allocates, which matters: aliasing a PALETTE Color3 into a
  // material lets one in-place mutation repaint the whole world.
  m.ambientColor = color.scale(lift / HOUSE_AMBIENT);
  return m;
}
