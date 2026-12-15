import {
  Color3, Constants, Effect, Scene, ShaderMaterial, Vector3, Vector4,
} from '@babylonjs/core';
// The pose rig skins through Babylon's own bone includes rather than a
// hand-rolled block, because the mood aura's mask is drawn by
// glowMapGeneration — NOT by this material — and that shader skins too. A
// bespoke bend here would be invisible to the aura and leave a standing-figure
// ghost hanging below every seated soul. These are side-effect imports: the
// #include<> directives below resolve out of ShaderStore at compile time, so
// the includes must be registered before the first figure is built.
import '@babylonjs/core/Shaders/ShadersInclude/bonesDeclaration.js';
import '@babylonjs/core/Shaders/ShadersInclude/bonesVertex.js';

/**
 * The ghost material — the first custom shader in the client. A soul who has
 * become *someone* to the player wears this instead of the flame droplet: a
 * hooded figure of cloth, bright at the rim (fresnel), translucent at the
 * heart, with fine fabric folds running down the drape.
 *
 * **The folds are the whole point.** What made three earlier passes at this
 * figure read as a bedsheet was not the silhouette — it was that cloth with no
 * fold shading is just a surface. Real fabric reads through dozens of fine,
 * direction-aligned striations, and those cannot live in geometry at 44
 * figures a room. So they live here: three integer-frequency cosines summed
 * over the `drape` coordinate ghostFigure bakes per vertex. Integer
 * frequencies matter — they wrap seamlessly at drape.x = 0/1, where noise
 * would leave a visible zip up the figure's side. The v-dependent phase makes
 * the folds wander as they fall instead of ruling straight lines.
 *
 * Everything is procedural math — no textures, no VRAM. Written as classic
 * GLSL in Effect.ShadersStore: Babylon rewrites it for WebGL2 and transpiles
 * it (glslang → SPIR-V → twgsl → WGSL) for WebGPU, so ONE source serves both
 * engines. Keep it transpiler-friendly: fixed loops only, no texture fetches
 * in the vertex stage, every float literal with a decimal point.
 *
 * Motion lives here too:
 *  - GPU wind: three sine octaves billow the gown while the hood holds still.
 *  - Pseudo-bone arms: sleeve vertices carry an `arm` attribute (side, weight)
 *    and rotate about their shoulder pivot by the uArmL/uArmR Euler angles —
 *    two-bone skinning in twenty lines, without the engine's bone pipeline.
 *  - Noise-edge dissolve: uDissolve burns the figure away (or, reversed,
 *    materialises it) along a per-soul noise field with a hot mood-lit rim.
 *  - The POSE rig: four real bones (pelvis, torso, thigh, shin) skinning the
 *    world matrix at the very end of the vertex stage, so a body can sit, lie
 *    or kneel. See render/pose.ts. Real bones rather than more pseudo-bones
 *    because the aura's mask is a different shader that skins on its own.
 */

const GHOST_VERTEX = /* glsl */ `
precision highp float;

attribute vec3 position;
attribute vec3 normal;
attribute vec2 uv;
// arm/piece/drape/shade, packed two-in-three: WebGPU caps a pipeline at 8
// vertex buffers and the bone streams take two of them, so four custom
// streams would put the NINTH buffer on the wire and the pipeline never
// builds — which on WebGPU blacks out the whole frame, not just the figure.
attribute vec3 aux0;
attribute vec3 aux1;

#include<bonesDeclaration>

uniform mat4 world;
uniform mat4 viewProjection;
uniform float uTime;
uniform float uPhase;
uniform float uSeed;
uniform float uHeight;
uniform float uWindAmp;
uniform vec3 uArmL;
uniform vec3 uArmR;
uniform vec3 uShoulderL;
uniform vec3 uShoulderR;

varying vec3 vNormalW;
varying vec3 vPosW;
varying vec2 vUv;
varying float vH;
varying float vPiece;
varying vec2 vDrape;
varying float vShade;

mat3 eulerRot(vec3 a) {
  float cx = cos(a.x); float sx = sin(a.x);
  float cy = cos(a.y); float sy = sin(a.y);
  float cz = cos(a.z); float sz = sin(a.z);
  mat3 rx = mat3(1.0, 0.0, 0.0,  0.0, cx, sx,  0.0, -sx, cx);
  mat3 ry = mat3(cy, 0.0, -sy,  0.0, 1.0, 0.0,  sy, 0.0, cy);
  mat3 rz = mat3(cz, sz, 0.0,  -sz, cz, 0.0,  0.0, 0.0, 1.0);
  return rz * ry * rx;
}

void main(void) {
  vec2 arm = aux0.xy;
  float piece = aux0.z;
  vec2 drape = aux1.xy;
  float shade = aux1.z;
  vec3 pos = position;
  vec3 nrm = normal;

  // Pseudo-bone arms: sleeve verts swing about their shoulder pivot, blended
  // by arm.y so the junction bends instead of shearing.
  if (abs(arm.x) > 0.5) {
    vec3 pivot = arm.x < 0.0 ? uShoulderL : uShoulderR;
    vec3 ang = arm.x < 0.0 ? uArmL : uArmR;
    mat3 rot = eulerRot(ang);
    vec3 turned = pivot + rot * (pos - pivot);
    pos = mix(pos, turned, arm.y);
    nrm = normalize(mix(nrm, rot * nrm, arm.y));
  }

  // Wind: the gown billows, the hood holds still; sleeve cuffs flutter extra.
  // Gating on the piece (gown = 4, sleeve = 5) is what keeps the head and the
  // rolled brim from swimming about, which no amount of height masking fixed.
  // Measured at six instants of the cycle, the hood's width holds at 305 px on
  // the bench; with the brim let into capeStir below it ranged 305..446.
  float h = clamp(pos.y / uHeight, 0.0, 1.0);
  float loose = step(3.5, piece);
  // The cape hem stirs too, weighted to its lower edge so the crown holds
  // perfectly still — and gated to the COWL ALONE (piece 0), never its brim.
  //
  // This ramp keys off drape.y, the height up the piece, so it may only ever
  // be handed to a piece whose drape.y IS a height. The brim (piece 1) is a
  // narrow tube around the face opening and its drape.y is the angle around
  // that tube, so about two thirds of the ring read as "down at the hem" and
  // were thrown along their normals by roughly ten times the tube's own
  // thickness: the face opening inflated and deflated on the wind cycle, with
  // the camera dead still. Every beauty shot on the bench was wind-FROZEN, so
  // nothing caught it — hence ?t= on figureview, which parks the clock at a
  // chosen instant instead of killing the amplitude.
  float capeStir = (1.0 - step(0.5, piece)) * pow(1.0 - smoothstep(0.0, 0.62, drape.y), 1.6) * 1.5;
  float windMask = loose * pow(1.0 - h, 2.2) + capeStir + arm.y * (1.0 - drape.y) * 0.35;
  float w1 = sin(uTime * 1.3 + uPhase + pos.x * 2.1);
  float w2 = sin(uTime * 2.2 + uPhase * 1.7 + pos.z * 3.3 + uSeed);
  float w3 = sin(uTime * 3.7 + (pos.x + pos.z) * 4.9);
  float sway = w1 * 0.55 + w2 * 0.3 + w3 * 0.15;
  pos.x += nrm.x * sway * windMask * uWindAmp;
  pos.z += nrm.z * sway * windMask * uWindAmp;
  pos.y += w2 * windMask * uWindAmp * 0.25;

  // Pose LAST, and through the WORLD matrix. Everything above ran in the rest
  // frame, so h, drape.y, capeStir, the brim gating and the crown taper all
  // behave in every pose exactly as they behave today — a lying body's wind is
  // computed up its own spine and then carried down onto the bed, instead of
  // trying to lift the cloth off it. Arms first, wind second, bones last is
  // also the right hierarchy: an arm is a leaf of the torso, so it swings in
  // rest space and is then carried by the body.
  mat4 finalWorld = world;
#include<bonesVertex>

  vec4 worldPos = finalWorld * vec4(pos, 1.0);
  gl_Position = viewProjection * worldPos;
  vNormalW = normalize((finalWorld * vec4(nrm, 0.0)).xyz);
  vPosW = worldPos.xyz;
  vUv = uv;
  vH = h;
  vPiece = piece;
  vDrape = drape;
  vShade = shade;
}
`;

const GHOST_FRAGMENT = /* glsl */ `
precision highp float;

uniform vec3 cameraPosition;
uniform float uTime;
uniform float uSeed;
uniform vec3 uMood;
uniform vec3 uCloth;
uniform float uBaseAlpha;
uniform float uRimBoost;
uniform float uDissolve;
// x = fogStart (LINEAR) or density (EXP/EXP2), y = fogEnd, z = scene.fogMode
// (Babylon's own enum: NONE 0, EXP 1, EXP2 2, LINEAR 3), w = how far to blend
// toward the fog COLOUR rather than merely fading out. w is 0 until a tier
// actually drives its fog, which keeps this block bit-identical to the
// alpha-only fade it replaces.
uniform vec4 uFog;
uniform vec3 uFogColor;

// The world's light, pushed by the atmosphere. uLightMix is 0.0 until a tier
// has a sun; mix(vec3(1.0), lit, 0.0) is exactly vec3(1.0), so every one of
// these is provably inert until then.
uniform vec3 uSunDir;    // world-space surface->sun, PRE-NORMALISED on the CPU
uniform vec3 uSunCol;
uniform vec3 uSkyCol;
uniform float uLightMix;
uniform float uSunVis;   // CPU-set sun occlusion 0..1 — indoors, under a roof,
                         // or in an unlit room at night. NOT a shadow map.
uniform float uFoldAmp;
uniform float uAlphaFace;
uniform float uInner;
uniform float uHeadTone;
uniform float uWisp;
uniform float uBodyAlpha;
uniform float uUnknown;
// 0..1: how far this soul is a SHAPE IN THE DARK (the room lighting epic).
uniform float uShadow;

varying vec3 vNormalW;
varying vec3 vPosW;
varying vec2 vUv;
varying float vH;
varying float vPiece;
varying vec2 vDrape;
varying float vShade;

float hash2(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}
float vnoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash2(i);
  float b = hash2(i + vec2(1.0, 0.0));
  float c = hash2(i + vec2(0.0, 1.0));
  float d = hash2(i + vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}
float fbm2(vec2 p) {
  return vnoise(p) * 0.65 + vnoise(p * 2.13) * 0.35;
}

void main(void) {
  vec3 nrm = normalize(vNormalW);
  vec3 view = normalize(cameraPosition - vPosW);

  // A soul you have not met wears no rank, so it shows no dye: the cloth
  // desaturates to its own luminance and thins. A stranger then reads as a
  // stranger without being a different KIND of thing from the people you
  // know — which is what the flame droplet made it. Meeting someone drains
  // this to zero and the livery colour blooms in.
  float lum = dot(uCloth, vec3(0.2126, 0.7152, 0.0722));
  vec3 cloth = mix(uCloth, vec3(lum), uUnknown * 0.9);

  float isHead = step(1.5, vPiece) * step(vPiece, 2.5);
  float isBrim = step(0.5, vPiece) * step(vPiece, 1.5);
  float isCloth = 1.0 - isHead;

  // --- Fabric folds -------------------------------------------------------
  // Integer frequencies around the drape (u) so the pattern wraps seamlessly;
  // the phase drifts with v so folds wander down the cloth. The derivative is
  // analytic, which buys a real perturbed normal instead of brightness bands.
  float u = vDrape.x * 6.2831853;
  // High frequencies matter as much as low amplitude: nine folds around a
  // whole body are broad glossy lobes (read: plastic). Fabric is dozens of
  // fine striations, so these run 23/41/67 — coprime, so they never beat.
  float p1 = u * 23.0 + uSeed * 1.7 + vDrape.y * 1.1;
  float p2 = u * 41.0 + uSeed * 3.1 - vDrape.y * 1.9;
  float p3 = u * 67.0 + uSeed * 5.3 + vDrape.y * 3.0;
  float folds  = sin(p1) * 0.50 + sin(p2) * 0.30 + sin(p3) * 0.20;
  float dfolds = cos(p1) * 0.50 + cos(p2) * 0.30 + cos(p3) * 0.20;
  // A slow envelope around the body: without it the striations are evenly
  // ruled and the cloth reads as corduroy. Real folds gather and thin out.
  float gather = 0.55 + 0.45 * sin(u * 3.0 + uSeed * 2.3 + vDrape.y * 0.7);
  folds *= gather;
  dfolds *= gather;

  // Deep on the gown and the cape, quiet over the skull, absent on the face.
  float foldStr = isCloth * uFoldAmp * mix(1.0, 0.35, smoothstep(0.55, 0.9, vDrape.y));
  // AND GONE AT THE CROWN. The cowl tapers to a near-point up there, so its
  // rings converge and the circumference collapses — which squeezes these
  // striations (23/41/67 around the drape) into a tight starburst right at the
  // tip. From eye level you never see it; from the interior camera, which
  // looks steeply DOWN at people, it reads as a puckered orifice. Reported
  // from play as the "weird hood", and reproduced at pitch 45 in the harness.
  foldStr *= 1.0 - smoothstep(0.90, 1.0, vDrape.y);
  // AND QUIET ON THE ROLLED BRIM, for the same reason at the other end: the
  // brim is a narrow tube around the face opening, so its circumference is
  // short and the striations bunch into a ribbed ring — the part that made
  // the opening read as a puckered orifice rather than a hem of cloth. A roll
  // should catch light along its length, not be corrugated across it.
  foldStr *= 1.0 - isBrim * 0.88;

  // Bend the normal ACROSS the drape — the horizontal tangent to the surface.
  vec3 tang = vec3(-nrm.z, 0.0, nrm.x);
  float tl = length(tang);
  tang = tl > 0.001 ? tang / tl : vec3(1.0, 0.0, 0.0);
  // Gentle. A perturbation an order of magnitude up from here turns the whole
  // figure into polished chrome — cloth scatters, it does not reflect.
  nrm = normalize(nrm + tang * dfolds * foldStr * 0.30);

  // A broad, soft falloff rather than a tight bright outline — a high fresnel
  // exponent draws a hard ink line around the figure, and hard edges are most
  // of what makes cloth look rigid.
  float ndv = clamp(abs(dot(nrm, view)), 0.0, 1.0);
  float fres = pow(1.0 - ndv, 1.45);

  // Noise-edge dissolve: burn away below the threshold, glow hot at the edge.
  float n = fbm2(vec2(vUv.x * 9.0 + uSeed * 3.1, vH * 5.0 + uSeed * 11.0));
  if (n < uDissolve) { discard; }
  float edge = smoothstep(uDissolve, uDissolve + 0.08, n);
  float hot = (1.0 - edge) * step(0.001, uDissolve);

  float rim = fres * uRimBoost * (1.0 + isBrim * 0.15);
  float shade = 1.0 + folds * foldStr * 0.30;
  // The CLOTH is the only colour on the figure, and it is station. A fresnel
  // rim brightens wherever a surface turns edge-on — which happens all over a
  // folded garment, not just at its outline — so tinting it by mood smeared
  // feeling across the whole body and drowned the dye. The rim is now just a
  // pale sheen on the same dye; mood lives entirely in the silhouette aura
  // (a HighlightLayer), where it can only ever be an outline.
  vec3 sheen = mix(cloth, vec3(1.0, 0.98, 0.94), 0.40);
  vec3 col = cloth * uInner * shade + sheen * rim * 0.55 * shade + uMood * hot * 3.0;

  // Cloth lying close over a body goes darker and denser — that shading IS
  // how shoulders, arms and legs read through the garment, with no geometry
  // inside it and the depth pre-pass left on to keep occlusion honest.
  col *= 1.0 - uBodyAlpha * vShade;
  float a = uBaseAlpha * (uAlphaFace + (1.0 - uAlphaFace) * pow(fres, 0.9));
  a *= 1.0 + folds * foldStr * 0.20 + vShade * uBodyAlpha * 0.9;

  // Gauze: a slow density wander so the weave thins and gathers instead of
  // holding one flat opacity. Periodic in u for the same reason the folds are.
  float gauze = 0.72 + 0.28 * (0.5 + 0.5 * sin(u * 2.0 + uSeed * 3.7
                + vDrape.y * 2.4 - uTime * 0.28));
  a *= mix(1.0, gauze, uWisp);

  // Every loose edge — gown hem, sleeve cuff, cape hem — sits at drape.y = 0,
  // so ONE ramp dissolves all three. Hard terminating edges are what read as
  // rigid; cloth that fades out reads as cloth that is moving.
  float loose = 1.0 - isHead - isBrim;
  float isUnder = 0.0;
  // The cowl's band is tight (only its very hem softens); the gown's and the
  // sleeves' is wide.
  // Ragged, not ruled. Any fade keyed straight off drape.y dissolves along a
  // perfectly horizontal line, which reads as a cut edge however soft it is;
  // wandering the threshold around the circumference tears it instead.
  float ragged = sin(u * 7.0 + uSeed * 4.1 + vDrape.y * 1.3) * 0.5
               + sin(u * 13.0 + uSeed * 2.2) * 0.25;
  float dy = vDrape.y + ragged * 0.055;
  // The cloak's own hem is the loose bottom of the whole figure, so it takes
  // a long dissolve; the body's limbs fade out at hands and feet so nothing
  // stops dead.
  float fade = smoothstep(0.0, mix(0.16, 0.30, isUnder), dy);
  a *= mix(1.0, fade, loose * uWisp);

  a = mix(a, 1.0, isBrim * 0.10);
  a += hot * 0.5;
  // Thinner, too: an unknown soul is less THERE, which is the one thing the
  // flame droplet genuinely said well.
  a *= mix(1.0, 0.74, uUnknown);

  // The face under the hood: soft, lit, tone-matched to the cloth around it,
  // and opaque. Never a void — these souls are unknown, not dead. (Do NOT
  // reach for an emissive fresnel here; it punches view-locked dark discs.)
  float headShade = 0.30 + 0.28 * ndv;
  col = mix(col, mix(vec3(0.88, 0.85, 0.79), cloth, 0.30) * headShade * uHeadTone, isHead);
  a = mix(a, 0.94, isHead);

  // --- the world's light ---------------------------------------------------
  // AFTER the head mix, never before it: the line above OVERWRITES col for
  // piece 2, so a light folded into the composite further up would light the
  // cloth and leave every face unlit.
  //
  // Lit by the GEOMETRIC normal, not by nrm. nrm carries the 23/41/67 fold
  // perturbation at up to uFoldAmp 2.3 — today that only drives a scalar, but
  // under a real key light it becomes directional banding, which is exactly
  // the "polished chrome" failure the comment above the perturbation warns
  // about. Using vNormalW also means uFoldAmp needs no retune.
  //
  // Wrapped, not lambert. Cloth scatters light; it does not terminate at the
  // terminator, and a hard terminator on a garment reads as plastic.
  float wrap = clamp(dot(normalize(vNormalW), uSunDir) * 0.5 + 0.5, 0.0, 1.0);
  vec3 lit = uSkyCol + uSunCol * wrap * uSunVis;
  col *= mix(vec3(1.0), lit, uLightMix);

  // --- a SHAPE IN THE DARK (the room lighting epic) -------------------------
  // A soul the player cannot make out in an unlit room: cloth, dye and face
  // all sink to near-black, and a faint COOL rim where the surface turns
  // edge-on keeps the outline readable against the dark behind it — you see
  // that someone stands there, not who. Denser than the gauze, so the shape
  // occludes the room like a body rather than hanging in it like smoke. After
  // the world light (no sun or sky may lift it back), before the fog.
  vec3 shadowCol = vec3(0.010, 0.011, 0.016) + vec3(0.12, 0.155, 0.23) * fres;
  col = mix(col, shadowCol, uShadow);
  a = mix(a, max(a, 0.70 + 0.25 * fres), uShadow);

  // Scene fog ignores ShaderMaterial — do it by hand so distant street ghosts
  // sink into the haze like everything else does.
  if (uFog.z > 0.5) {
    float fd = length(cameraPosition - vPosW);
    float fogK = 1.0;
    if (uFog.z > 2.5) {
      fogK = clamp((uFog.y - fd) / max(uFog.y - uFog.x, 0.001), 0.0, 1.0);
    } else if (uFog.z > 1.5) {
      float f = fd * uFog.x;
      fogK = clamp(1.0 / exp(f * f), 0.0, 1.0);
    } else {
      fogK = clamp(1.0 / exp(fd * uFog.x), 0.0, 1.0);
    }
    // uFogColor was declared, set, and read NOWHERE — so the world faded to
    // fog COLOUR while these figures faded to TRANSPARENT. Against a bright
    // hazy sky that reads right by accident; against a dark treeline or at
    // night it is plainly wrong. uFog.w eases from the old alpha-only fade
    // (0.0, bit-identical) to a true colour blend (1.0), and keeps a residual
    // alpha because these are alpha-blended where Babylon's own fog is not.
    col = mix(col, uFogColor, (1.0 - fogK) * uFog.w);
    a *= mix(fogK, mix(0.55, 1.0, fogK), uFog.w);
  }
  gl_FragColor = vec4(col, clamp(a, 0.0, 1.0));
}
`;

let registered = false;
function registerGhostShaders(): void {
  if (registered) return;
  Effect.ShadersStore['ghostVertexShader'] = GHOST_VERTEX;
  Effect.ShadersStore['ghostFragmentShader'] = GHOST_FRAGMENT;
  registered = true;
}

/**
 * One material per figure (uniforms are per-soul: mood, seed, arm pose), but
 * the compiled program is shared engine-side — clones are cheap.
 * Reads the scene's linear fog at creation so settlement haze applies.
 */
export function createGhostMaterial(scene: Scene, name: string): ShaderMaterial {
  registerGhostShaders();
  const m = new ShaderMaterial(name, scene, 'ghost', {
    attributes: ['position', 'normal', 'uv', 'aux0', 'aux1'],
    uniforms: [
      // viewProjection, not worldViewProjection: the pose rig folds the world
      // matrix per vertex (see the bones block), so the projection has to be
      // applied after that rather than pre-multiplied on the CPU.
      'world', 'viewProjection', 'cameraPosition',
      'uTime', 'uPhase', 'uSeed', 'uMood', 'uCloth', 'uBaseAlpha', 'uRimBoost',
      'uDissolve', 'uHeight', 'uWindAmp', 'uFog', 'uFogColor',
      'uSunDir', 'uSunCol', 'uSkyCol', 'uLightMix', 'uSunVis',
      'uArmL', 'uArmR', 'uShoulderL', 'uShoulderR',
      'uFoldAmp', 'uAlphaFace', 'uInner', 'uHeadTone', 'uWisp', 'uBodyAlpha',
      'uUnknown', 'uShadow',
    ],
    needAlphaBlending: true,
  });
  m.alphaMode = Constants.ALPHA_COMBINE;
  m.backFaceCulling = true;
  // Depth pre-pass gives the hood clean self-occlusion. It also culls anything
  // behind the frontmost surface, which is why the body beneath is SHADED into
  // the cloth rather than modelled inside it — with the pre-pass off, the whole
  // head reads straight through the hood.
  m.needDepthPrePass = true;

  m.setFloat('uTime', 0);
  m.setFloat('uPhase', 0);
  m.setFloat('uSeed', 0);
  m.setColor3('uMood', new Color3(0.9, 0.87, 0.8));
  // Station colour: plain undyed cloth until a rank is known. Keep this in
  // step with PLAIN_CLOTH in render/station.ts. It must NOT be a bright ivory
  // — an unranked soul would then be the brightest thing in the room.
  m.setColor3('uCloth', Color3.FromHexString('#918A7C'));
  m.setFloat('uBaseAlpha', 1.0);
  m.setFloat('uRimBoost', 1.0);
  // Fold depth, how opaque the cloth is face-on, its unlit floor, and how
  // bright the face reads against the cloth around it.
  m.setFloat('uFoldAmp', 2.3);
  m.setFloat('uAlphaFace', 0.36);
  m.setFloat('uInner', 0.72);
  // The face is lit, not a hole. `headShade` already runs 0.30..0.58, so this
  // multiplies a small number by a small number — at 0.42 the result was a
  // near-black egg, which is what made the head read as a void hanging in
  // front of the hood rather than a face inside it. The shader's own rule two
  // lines above the mix: "Never a void — these souls are unknown, not dead."
  m.setFloat('uHeadTone', 0.62);
  // How far the cloth dissolves at its loose edges and wanders in density.
  m.setFloat('uWisp', 1.0);
  m.setFloat('uBodyAlpha', 0.70);
  // Known by default: a figure built for someone you have met wears its dye
  // straight away, and only an unmet soul is greyed.
  m.setFloat('uUnknown', 0);
  // Seen, by default: only a soul the player cannot make out in the dark is a
  // shape (Wisp.setShadow).
  m.setFloat('uShadow', 0);
  m.setFloat('uDissolve', 0);
  m.setFloat('uHeight', 1.0);
  m.setFloat('uWindAmp', 0.10);
  m.setVector3('uArmL', Vector3.Zero());
  m.setVector3('uArmR', Vector3.Zero());
  m.setVector3('uShoulderL', Vector3.Zero());
  m.setVector3('uShoulderR', Vector3.Zero());

  // Inert by construction: uLightMix 0 makes the whole light term exactly
  // vec3(1.0), and a white sky with a black sun cancels even if it were not.
  // The atmosphere turns these on with pushWorldLight when a tier has a sun.
  m.setVector3('uSunDir', new Vector3(0, 1, 0));
  m.setColor3('uSkyCol', new Color3(1, 1, 1));
  m.setColor3('uSunCol', Color3.Black());
  m.setFloat('uLightMix', 0);
  m.setFloat('uSunVis', 1);

  pushWorldFog(m, scene);
  return m;
}

/**
 * Read the scene's fog into the material. Split out because NOTHING in the
 * client ever re-pushed uFog after construction — so a clock-driven fog would
 * have reached the world and not the people standing in it.
 *
 * `blend` eases from the historic alpha-only fade (0) to a true fog-colour
 * blend (1). It stays 0 until a tier actually drives its fog.
 */
export function pushWorldFog(m: ShaderMaterial, scene: Scene, blend = 0): void {
  const mode = scene.fogMode ?? Scene.FOGMODE_NONE;
  // A LINEAR fog whose end is at or behind its start fades everything to
  // nothing; treat it as no fog at all, which is what the old `uFog.y > 0.0`
  // guard did by accident.
  const dead = mode === Scene.FOGMODE_LINEAR && !(scene.fogEnd > 0);
  if (mode === Scene.FOGMODE_NONE || dead) {
    m.setVector4('uFog', new Vector4(0, 0, 0, 0));
    m.setColor3('uFogColor', Color3.Black());
    return;
  }
  const x = mode === Scene.FOGMODE_LINEAR ? scene.fogStart : scene.fogDensity;
  m.setVector4('uFog', new Vector4(x, scene.fogEnd, mode, blend));
  m.setColor3('uFogColor', scene.fogColor);
}

/** One moment of world light, as the ghost shader wants it. */
export interface GhostWorldLight {
  /** World-space surface->sun. MUST already be normalised. */
  sunDir: Vector3;
  sunColor: Color3;
  skyColor: Color3;
  /** 0 = the old unlit figure, 1 = fully world-lit. */
  lightMix: number;
}

/**
 * Push the world's light onto one figure. Call on CHANGE, not per frame —
 * 47 souls x 5 uniforms per game-minute is nothing; per frame is not.
 */
export function pushWorldLight(m: ShaderMaterial, w: GhostWorldLight): void {
  m.setVector3('uSunDir', w.sunDir);
  m.setColor3('uSunCol', w.sunColor);
  m.setColor3('uSkyCol', w.skyColor);
  m.setFloat('uLightMix', w.lightMix);
}

/**
 * Per-soul sun occlusion, 0..1. Not a shadow map — the tier already knows
 * whether someone is indoors, under a roof, or in an unlit room at night, and
 * one float is cheaper than any of the ways of discovering it again.
 */
export function pushSunVis(m: ShaderMaterial, v: number): void {
  m.setFloat('uSunVis', Math.min(1, Math.max(0, v)));
}
