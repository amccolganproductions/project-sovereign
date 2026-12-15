import {
  type AbstractMesh,
  Color3,
  Constants,
  Effect,
  type Light,
  Mesh,
  MeshBuilder,
  type Observer,
  PointLight,
  Scene,
  ShaderMaterial,
  Vector3,
  Vector4,
} from '@babylonjs/core';

/**
 * FLAMES — every fire, candle, torch and lamp flame in the game, drawn the
 * same way wherever it burns.
 *
 * The old answer was a glowing sphere per fitting (a "bead"): the same
 * emissive ball at noon and at midnight, lit or snuffed, on a candle and on a
 * hearth — the hearth's was a 0.6 m orange orb. This replaces every bead with
 * a real flame and keys it by the FITTING, so a candle somebody pinched out
 * loses its flame, its halo and its pool together, and gets them back when it
 * is lit again.
 *
 * A source is one fitting (`FlameSource`): a candle stand, a sconce, a torch,
 * a hearth. It draws, per kind (KINDS):
 *
 *  - FLAMES: one camera-facing quad per tongue. The teardrop, its flicker,
 *    its sway and its white-hot core are all computed in the fragment shader
 *    from value noise and a PER-INSTANCE SEED, so no two flames in a room
 *    ever gutter in unison (the old pools all pulsed on one global phase).
 *  - a HALO round each flame (candles) or round the whole fire (a hearth),
 *    and for fires an EMBER BED glowing under the tongues, and for a lantern
 *    the glow of its horn PANES.
 *  - a POOL of light on the floor under it, flickering on the same seed as
 *    its flame, sized and coloured by kind — and, for a light hung on a wall,
 *    a SPLASH on the wall behind it. A pool is clipped at the wall it stands
 *    against, so a sconce does not light the next room's floor through the
 *    stone.
 *
 * TWO DRAW CALLS FOR EVERY FLAME IN THE SCENE: the camera-facing layers are
 * thin instances of one quad (drawn after the bodies, alphaIndex 3 — a candle
 * in front of a soul must be in front of her), the surface layers (pool,
 * splash) thin instances of another (alphaIndex 0, under the bodies, as the
 * old pools and the window light are). One ShaderMaterial serves both; no
 * textures at all, so none of it can be caught by the mip churn that blacks
 * out long-lived mipmapped textures.
 *
 * Why not a particle system: house doctrine, and a particle system per
 * candle is a draw call per candle. Why not bloom: permanently cut (the
 * atmosphere epic — the warm sources in this palette are DARKER than the pale
 * non-sources, so no threshold can pick the fires out). The glow is PLACED.
 *
 * THE WEBGPU LAW: at most 8 vertex buffers per pipeline. This one uses six —
 * position, the thin-instance matrix (world0..3, four) and one custom stream
 * `flameInfo` — plus `instanceColor`: seven, one spare. Classic GLSL through
 * Effect.ShadersStore, transpiled for WebGPU like the ghost shader: fixed
 * control flow, no texture fetches, every float literal with a decimal point.
 *
 * Reusable anywhere: nothing here knows about interiors. `FlameField` takes a
 * list of sources in world space; `setLit` / `setAllLit` / `setShown` drive
 * them; the field updates itself every frame. `FireLights` drives a small
 * FIXED pool of real point lights onto the burning sources nearest a point.
 */

export type FlameKind =
  | 'candle'
  | 'taper'
  | 'rushlight'
  | 'lamp'
  | 'sanctuary'
  | 'lantern'
  | 'torch'
  | 'cresset'
  | 'brazier'
  | 'hearth'
  | 'oven'
  | 'campfire'
  | 'embers';

/**
 * How much of a source is drawn: nothing; its flames only (a storey drawn as
 * structure under the one on show); its LIGHT only — the pool on the floor
 * and a real light, but not the flame (its fitting has been cut away for the
 * camera: the stand is gone from the view, the light it throws on the room
 * must not go with it, or the room darkens every time the camera orbits);
 * or everything.
 */
export type FlameShow = 'hidden' | 'flame' | 'pool' | 'full';

export interface FlameWall {
  /** The wall's INWARD normal (into the room the light stands in). */
  nx: number;
  nz: number;
  /** How far behind the source point the wall's face stands, along -n. */
  d: number;
  /** Hung ON the wall (a sconce, a torch bracket): lays a splash on it. A
   *  free-standing light near a wall only has its pool clipped there. */
  mounted: boolean;
}

export interface FlameSource {
  /** Stable id — an asset id for a fitting — what `setLit` addresses. */
  id: string;
  /** The flame's base (the wick), world space. */
  x: number;
  y: number;
  z: number;
  kind: FlameKind;
  /** Burning? Default true. */
  lit?: boolean;
  /** 0..1; default a hash of the id, so a source always flickers the same. */
  seed?: number;
  /** Size multiplier for the whole look (flames, halo, pool). Default 1. */
  scale?: number;
  /** The fitting's facing (props face +Z): which way a hearth's row of
   *  tongues runs. Default 0. */
  yaw?: number;
  /** A multi-flame fitting (a candelabrum's five candles): the base of every
   *  tongue, world space. (x, y, z) is then their middle, where the pool and
   *  the real light sit. */
  tongues?: readonly (readonly [number, number, number])[];
  /** The floor under the source; null/absent draws no pool. */
  floorY?: number | null;
  wall?: FlameWall | null;
  /** OUT OF DOORS ONLY (render/settlementGlow): the pool's radius over its
   *  kind's, on top of `scale` — a brazier lights metres of a dark court,
   *  and a pool the size a candle's reads from a room's camera is a speck
   *  from the settlement's. Absent (every indoor source): 1, as ever. */
  poolScale?: number;
  /**
   * OUT OF DOORS ONLY (WP-TOWNLIGHTS): the least angular size of the
   * source's HALO, radians. Seen from farther off than that allows, its
   * flame, halo, embers and panes grow TOGETHER — one factor, by the
   * distance to the eye, in the vertex shader — so a lantern a hundred and
   * fifty metres from the settlement's camera is still a warm point a few
   * dozen pixels across, not two pixels of flame. Absent (every indoor
   * source): nothing ever grows.
   */
  minAngle?: number;
  /** OUT OF DOORS ONLY: multiplies the pool's opacity (a street's pool must
   *  read against dark ground from far off). Absent: 1. */
  poolAlpha?: number;
  /** OUT OF DOORS ONLY: multiplies the wall splash's size and opacity. Absent: 1. */
  splashScale?: number;
  splashAlpha?: number;
  /** OUT OF DOORS ONLY: false lays the pool whole beside the wall it hangs
   *  on — the house's own body hides the part under it, and out past the
   *  wall's corner a straight cut along the wall's line reads as a bug.
   *  Absent (every indoor source): clipped at the wall, as ever. */
  poolClip?: boolean;
  /**
   * OUT OF DOORS ONLY (WP-TOWNLIGHTS): a lit DOORWAY rather than a flame — an
   * alehouse's open door, a forge, a bakehouse's oven seen through its door.
   * No flame, halo or panes: the opening itself glows (a soft rectangle `w`
   * by `h` on the wall, centred at `y`, opacity `glow`), and the light
   * spills out of it onto the ground as a fan `spill` metres long, as wide
   * as the door at the sill and opening out. (x, z) is the door ON the
   * wall's face and `wall` its outward normal (d 0), `y` the opening's
   * middle; `floorY` is the ground the spill lies on.
   */
  doorway?: { w: number; h: number; spill: number; glow: number };
}

type RGB = readonly [number, number, number];

interface KindLook {
  /** [dx, dy, dz, width, height] per tongue, in the fitting's own frame (+X
   *  across it, +Z out of it), metres at scale 1. With `src.tongues`, only
   *  the first entry's size is used, at each given point. */
  tongues: readonly (readonly [number, number, number, number, number])[];
  /** 0 = a still candle in a closed room .. 1 = a torch in a draught. */
  live: number;
  /** Multiplies the flame's own ramp: 1,1,1 a clean candle, redder for wood. */
  tint: RGB;
  flameA: number;
  /** Billboards are pulled this far toward the eye, so the wax, the torch
   *  head or the lantern's horn do not cut into the flame they carry. */
  pull: number;
  halo: { r: number; a: number; c: RGB; dy: number; perTongue: boolean };
  ember?: { w: number; h: number; a: number; dy: number };
  panes?: { w: number; h: number; a: number; dy: number };
  pool: { r: number; a: number; c: RGB };
  splash: { w: number; h: number; a: number; c: RGB };
  /** The real light, when FireLights gives this source one. */
  light: { i: number; range: number; c: RGB };
}

const CANDLE_HALO: RGB = [1.0, 0.74, 0.42];
const CANDLE_POOL: RGB = [0.98, 0.84, 0.6];
const FIRE_HALO: RGB = [1.0, 0.52, 0.18];
const FIRE_POOL: RGB = [0.95, 0.55, 0.22];

/** A row of tongues across a fire, deterministic: [dx, dy, dz, w, h]. */
function fireRow(n: number, halfWidth: number, h: number, w: number, depth = 0.05) {
  const out: [number, number, number, number, number][] = [];
  for (let i = 0; i < n; i++) {
    const t = n === 1 ? 0 : (i / (n - 1)) * 2 - 1;
    // Tallest in the middle, shorter at the ends, never quite symmetrical.
    const hh = h * (0.72 + 0.28 * (1 - t * t)) * (0.92 + 0.16 * (((i * 37) % 7) / 7));
    out.push([t * halfWidth, 0, (((i * 53) % 5) / 5 - 0.5) * depth * 2, w * (0.85 + 0.3 * (1 - Math.abs(t))), hh]);
  }
  return out;
}

const KINDS: Record<FlameKind, KindLook> = {
  candle: {
    tongues: [[0, 0, 0, 0.05, 0.13]],
    live: 0.35,
    tint: [1, 1, 1],
    flameA: 1,
    pull: 0.045,
    halo: { r: 0.23, a: 0.34, c: CANDLE_HALO, dy: 0.05, perTongue: true },
    pool: { r: 1.1, a: 0.28, c: CANDLE_POOL },
    splash: { w: 1.3, h: 1.7, a: 0.2, c: CANDLE_HALO },
    light: { i: 0.55, range: 4.5, c: [1.0, 0.8, 0.55] },
  },
  taper: {
    tongues: [[0, 0, 0, 0.04, 0.1]],
    live: 0.4,
    tint: [1, 1, 1],
    flameA: 1,
    pull: 0.035,
    halo: { r: 0.19, a: 0.3, c: CANDLE_HALO, dy: 0.04, perTongue: true },
    pool: { r: 0.9, a: 0.24, c: CANDLE_POOL },
    splash: { w: 1.1, h: 1.4, a: 0.17, c: CANDLE_HALO },
    light: { i: 0.4, range: 3.8, c: [1.0, 0.8, 0.55] },
  },
  // A peeled rush dipped in tallow: small, smoky, redder than wax.
  rushlight: {
    tongues: [[0, 0, 0, 0.045, 0.11]],
    live: 0.6,
    tint: [1.0, 0.9, 0.78],
    flameA: 0.95,
    pull: 0.03,
    halo: { r: 0.2, a: 0.3, c: [1.0, 0.66, 0.36], dy: 0.04, perTongue: true },
    pool: { r: 0.7, a: 0.15, c: [0.96, 0.74, 0.46] },
    splash: { w: 1.0, h: 1.3, a: 0.15, c: [1.0, 0.68, 0.38] },
    light: { i: 0.3, range: 3.2, c: [1.0, 0.7, 0.45] },
  },
  // An oil lamp: the steadiest flame there is.
  lamp: {
    tongues: [[0, 0, 0, 0.05, 0.11]],
    live: 0.2,
    tint: [1, 0.98, 0.94],
    flameA: 1,
    pull: 0.05,
    halo: { r: 0.28, a: 0.38, c: [1.0, 0.76, 0.44], dy: 0.05, perTongue: true },
    pool: { r: 1.1, a: 0.26, c: CANDLE_POOL },
    splash: { w: 1.3, h: 1.7, a: 0.2, c: [1.0, 0.78, 0.46] },
    light: { i: 0.5, range: 4.5, c: [1.0, 0.78, 0.5] },
  },
  // The sanctuary lamp burns behind red glass, day and night.
  sanctuary: {
    tongues: [[0, 0, 0, 0.045, 0.1]],
    live: 0.15,
    tint: [1.0, 0.72, 0.62],
    flameA: 0.95,
    pull: 0.07,
    halo: { r: 0.34, a: 0.5, c: [0.95, 0.3, 0.18], dy: 0.03, perTongue: true },
    pool: { r: 0.75, a: 0.16, c: [0.92, 0.36, 0.22] },
    splash: { w: 1.1, h: 1.4, a: 0.2, c: [0.95, 0.32, 0.2] },
    light: { i: 0.3, range: 3.2, c: [1.0, 0.42, 0.28] },
  },
  lantern: {
    tongues: [[0, 0, 0, 0.045, 0.1]],
    live: 0.25,
    tint: [1, 0.98, 0.92],
    flameA: 1,
    pull: 0.13,
    halo: { r: 0.5, a: 0.34, c: [1.0, 0.72, 0.4], dy: 0.05, perTongue: false },
    panes: { w: 0.24, h: 0.3, a: 0.5, dy: 0.05 },
    pool: { r: 1.3, a: 0.22, c: [0.98, 0.78, 0.5] },
    splash: { w: 1.5, h: 1.9, a: 0.22, c: [1.0, 0.72, 0.4] },
    light: { i: 0.65, range: 5.5, c: [1.0, 0.76, 0.48] },
  },
  torch: {
    tongues: [
      [0, 0, 0, 0.24, 0.46],
      [0.035, 0.02, 0.01, 0.17, 0.34],
      [-0.03, 0.01, -0.01, 0.15, 0.28],
    ],
    live: 1,
    tint: [1.0, 0.9, 0.78],
    flameA: 1,
    pull: 0.08,
    halo: { r: 0.8, a: 0.32, c: FIRE_HALO, dy: 0.16, perTongue: false },
    pool: { r: 1.9, a: 0.28, c: [1.0, 0.62, 0.28] },
    splash: { w: 2.0, h: 2.5, a: 0.3, c: [1.0, 0.56, 0.22] },
    light: { i: 1.0, range: 7, c: [1.0, 0.62, 0.32] },
  },
  cresset: {
    tongues: [
      [-0.08, 0.02, 0.01, 0.24, 0.4],
      [0.08, 0.01, 0.03, 0.22, 0.36],
      [0, 0.03, -0.05, 0.28, 0.5],
      [0.02, 0.0, 0.06, 0.2, 0.3],
    ],
    live: 1,
    tint: [1.0, 0.88, 0.74],
    flameA: 1,
    pull: 0.1,
    halo: { r: 1.0, a: 0.3, c: FIRE_HALO, dy: 0.2, perTongue: false },
    ember: { w: 0.4, h: 0.16, a: 1, dy: 0.03 },
    pool: { r: 2.1, a: 0.3, c: FIRE_POOL },
    splash: { w: 2.2, h: 2.6, a: 0.3, c: FIRE_HALO },
    light: { i: 1.1, range: 8, c: [1.0, 0.6, 0.3] },
  },
  brazier: {
    tongues: fireRow(5, 0.17, 0.42, 0.28),
    live: 0.85,
    tint: [1.0, 0.88, 0.74],
    flameA: 1,
    pull: 0.1,
    halo: { r: 1.05, a: 0.3, c: FIRE_HALO, dy: 0.18, perTongue: false },
    ember: { w: 0.64, h: 0.2, a: 1, dy: 0.03 },
    pool: { r: 2.0, a: 0.34, c: FIRE_POOL },
    splash: { w: 2.2, h: 2.6, a: 0.3, c: FIRE_HALO },
    light: { i: 1.1, range: 8, c: [1.0, 0.58, 0.28] },
  },
  hearth: {
    tongues: fireRow(8, 0.44, 0.62, 0.32, 0.1),
    live: 0.8,
    tint: [1.0, 0.86, 0.7],
    flameA: 1,
    pull: 0.12,
    halo: { r: 1.45, a: 0.28, c: FIRE_HALO, dy: 0.25, perTongue: false },
    ember: { w: 1.15, h: 0.26, a: 1, dy: 0.03 },
    pool: { r: 2.6, a: 0.42, c: [0.94, 0.52, 0.2] },
    splash: { w: 2.6, h: 2.8, a: 0.3, c: FIRE_HALO },
    light: { i: 1.25, range: 9, c: [1.0, 0.56, 0.24] },
  },
  // Fire in an oven's mouth: low tongues and a deep glow.
  oven: {
    tongues: fireRow(4, 0.15, 0.22, 0.17, 0.02),
    live: 0.6,
    tint: [1.0, 0.84, 0.68],
    flameA: 0.95,
    pull: 0.08,
    halo: { r: 0.7, a: 0.3, c: FIRE_HALO, dy: 0.08, perTongue: false },
    ember: { w: 0.5, h: 0.24, a: 0.9, dy: 0.02 },
    pool: { r: 1.5, a: 0.34, c: [0.94, 0.52, 0.2] },
    splash: { w: 1.6, h: 1.8, a: 0.28, c: FIRE_HALO },
    light: { i: 0.7, range: 5, c: [1.0, 0.55, 0.24] },
  },
  campfire: {
    tongues: [
      [0, 0, 0, 0.36, 0.66],
      [0.11, 0, 0.04, 0.28, 0.5],
      [-0.1, 0, 0.05, 0.27, 0.48],
      [0.02, 0, -0.11, 0.28, 0.54],
      [-0.06, 0, -0.05, 0.22, 0.38],
      [0.07, 0, -0.03, 0.2, 0.34],
    ],
    live: 0.9,
    tint: [1.0, 0.88, 0.72],
    flameA: 1,
    pull: 0.12,
    halo: { r: 1.25, a: 0.3, c: FIRE_HALO, dy: 0.25, perTongue: false },
    ember: { w: 0.7, h: 0.22, a: 1, dy: 0.0 },
    pool: { r: 2.2, a: 0.36, c: [0.94, 0.52, 0.2] },
    splash: { w: 2.2, h: 2.6, a: 0.3, c: FIRE_HALO },
    light: { i: 1.3, range: 9, c: [1.0, 0.56, 0.24] },
  },
  // A banked cooking fire under a pot.
  embers: {
    tongues: fireRow(3, 0.09, 0.14, 0.12, 0.03),
    live: 0.6,
    tint: [1.0, 0.82, 0.66],
    flameA: 0.9,
    pull: 0.1,
    halo: { r: 0.5, a: 0.28, c: FIRE_HALO, dy: 0.05, perTongue: false },
    ember: { w: 0.46, h: 0.15, a: 1, dy: 0.02 },
    pool: { r: 1.2, a: 0.3, c: [0.94, 0.52, 0.2] },
    splash: { w: 1.4, h: 1.6, a: 0.26, c: FIRE_HALO },
    light: { i: 0.5, range: 4, c: [1.0, 0.55, 0.24] },
  },
};

/** The layers, as the shader reads `flameInfo.y`. */
const L_FLAME = 0;
const L_HALO = 1;
const L_EMBER = 2;
const L_PANES = 3;
const L_POOL = 4;
const L_SPLASH = 5;

/** Above the floor fan (+0.02..0.03), the rug lift (0.045) and the old pools
 *  (0.055); below the window light (0.06). Load-bearing, like theirs. */
const POOL_LIFT = 0.052;
/** Off the wall's face: a quad ON the face is a coplanar pair (Z-TEAR). */
const SPLASH_OFF = 0.025;
/** Seconds to catch (lighting) and to die (snuffing). */
const CATCH_S = 0.45;
const DIE_S = 0.22;
/** The shader's clock wraps here (and so does gut()'s), keeping the noise
 *  arguments small enough for float32 — one frame's jump every quarter hour
 *  is lost in a flicker. */
const TIME_WRAP = 900;

/** A stable 0..1 from an id (FNV-1a). */
export function seedFromId(id: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return ((h >>> 0) % 100000) / 100000;
}

/**
 * The flicker of a flame's BRIGHTNESS: the house's three coprime frequencies
 * (7.1, 11.3, 2.3 — the hearth light's own, ghostShader's rule) at the
 * hearth's amplitudes, phased by the source's seed and scaled by how lively
 * the kind is. THE SHADER RUNS THE SAME SUM on the same clock, so a pool, its
 * flame and the real light on it all breathe together — and a candle three
 * feet away breathes on its own.
 */
export function flameGut(t: number, seed: number, live: number): number {
  return (
    1 +
    live *
      (0.13 * Math.sin(t * 7.1 + seed * 6.2832) +
        0.07 * Math.sin(t * 11.3 + seed * 17.0) +
        0.05 * Math.sin(t * 2.3 + seed * 3.7))
  );
}

/** How lively a kind is (the `live` the shader and flameGut take). */
export function flameLive(kind: FlameKind): number {
  return KINDS[kind].live;
}

/** A kind's pool radius at scale 1 (metres) — the settlement's lights lift a
 *  wide pool by it. */
export function flamePoolRadius(kind: FlameKind): number {
  return (KINDS[kind] ?? KINDS.candle).pool.r;
}

const FLAME_VERTEX = /* glsl */ `
precision highp float;

attribute vec3 position;
attribute vec4 world0;
attribute vec4 world1;
attribute vec4 world2;
attribute vec4 world3;
attribute vec4 instanceColor;
// x seed, y layer, z liveliness, w pull toward the eye (billboards) or the
// wall's place across a pool (surfaces).
attribute vec4 flameInfo;

uniform mat4 viewProjection;
uniform vec3 cameraPosition;

varying vec2 vUV;
varying vec4 vCol;
varying vec4 vInfo;
varying vec3 vPosW;
// Surfaces: x the shape (0 the pool/splash every room has; out of doors 1 a
// doorway's spill, 2 a lit doorway), y its parameter. Billboards: 0.
varying vec3 vShape;

void main() {
  float layer = flameInfo.y;
  vec2 uv = position.xy + vec2(0.5, 0.5);
  vec3 wp;
  if (layer < 3.5) {
    // A camera-facing quad that stays UPRIGHT: turned about Y to the eye,
    // and leaned only part of the way into the camera's pitch — upright
    // enough to read as a flame, leaned enough that the interior camera,
    // which looks down into the rooms, does not squash every flame flat.
    vec3 c = world3.xyz;
    float sx = length(world0.xyz);
    float sy = length(world1.xyz);
    vec3 toCam = cameraPosition - c;
    float dist = max(length(toCam), 0.001);
    // OUT OF DOORS ONLY: world2.x is the source's growth per metre of
    // distance (FlameSource.minAngle over its halo's size); every indoor
    // billboard carries 0 there and never grows.
    float grow = max(1.0, world2.x * dist);
    sx *= grow;
    sy *= grow;
    vec3 view = toCam / dist;
    vec2 flat2 = vec2(toCam.x, toCam.z);
    float fl = length(flat2);
    vec2 f2 = fl > 0.0001 ? flat2 / fl : vec2(0.0, 1.0);
    vec3 right = vec3(f2.y, 0.0, -f2.x);
    vec3 upFull = cross(view, right);
    vec3 up = normalize(mix(vec3(0.0, 1.0, 0.0), upFull, 0.45));
    // A flame stands ON its anchor (the wick), a hand of quad below it for
    // the round of the drop; everything else is centred on its anchor.
    float base = layer < 0.5 ? -0.1 : -0.5;
    c += view * min(flameInfo.w * grow, dist * 0.5);
    wp = c + right * (position.x * sx) + up * ((uv.y + base) * sy);
    vShape = vec3(0.0, 0.0, 0.0);
  } else {
    // (A plane's local z is 0: world2 moves nothing, so its x and w carry
    // the shape — surface() zeroes w, every room's pool is shape 0.)
    wp = (mat4(world0, world1, world2, world3) * vec4(position, 1.0)).xyz;
    vShape = vec3(world2.w, world2.x, 0.0);
  }
  vUV = uv;
  vCol = instanceColor;
  vInfo = flameInfo;
  vPosW = wp;
  gl_Position = viewProjection * vec4(wp, 1.0);
}
`;

const FLAME_FRAGMENT = /* glsl */ `
precision highp float;

varying vec2 vUV;
varying vec4 vCol;
varying vec4 vInfo;
varying vec3 vPosW;
varying vec3 vShape;

uniform float uTime;
uniform vec3 cameraPosition;
// x fog start (linear) or density, y fog end, z Babylon's fog mode.
uniform vec4 uFog;

float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

float vnoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash12(i);
  float b = hash12(i + vec2(1.0, 0.0));
  float c = hash12(i + vec2(0.0, 1.0));
  float d = hash12(i + vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

// MIRROR of flameGut() in flames.ts: same frequencies, same amplitudes,
// same seed phases, same clock.
float gut(float seed, float live) {
  float t = uTime;
  return 1.0 + live * (0.13 * sin(t * 7.1 + seed * 6.2832)
    + 0.07 * sin(t * 11.3 + seed * 17.0)
    + 0.05 * sin(t * 2.3 + seed * 3.7));
}

// Heat to colour: embers' red, orange, yellow, a white-hot core.
vec3 fireRamp(float h) {
  vec3 c = mix(vec3(0.5, 0.08, 0.02), vec3(1.0, 0.4, 0.07), smoothstep(0.0, 0.32, h));
  c = mix(c, vec3(1.0, 0.76, 0.28), smoothstep(0.3, 0.62, h));
  c = mix(c, vec3(1.0, 0.97, 0.86), smoothstep(0.62, 0.92, h));
  return c;
}

void main() {
  float seed = vInfo.x;
  float layer = vInfo.y;
  float live = vInfo.z;
  float t = uTime;
  vec3 col = vec3(0.0);
  float a = 0.0;

  if (layer < 0.5) {
    // THE FLAME. x across (-1..1), y up the drop (0 at its round foot).
    float px = (vUV.x - 0.5) * 2.0;
    float fy = (vUV.y - 0.02) / 0.96;
    float g = gut(seed, live);
    float n1 = vnoise(vec2(fy * 2.3 - t * (1.6 + 2.6 * live), seed * 37.0));
    float n2 = vnoise(vec2(fy * 4.7 - t * (2.9 + 4.0 * live), seed * 53.0 + 11.0));
    // It leans and licks more the higher up it is: the foot sits on the wick.
    float sway = ((n1 - 0.5) * 1.0 + (n2 - 0.5) * 0.5) * (0.25 + live);
    float y = fy / (0.84 + 0.16 * g);
    float x = px - sway * y * y * 0.8;
    // The teardrop: a round foot (a half-disc centred at yb), tapering to a
    // point. A lively flame tapers sooner and sharper.
    float yb = 0.19;
    float w;
    if (y < yb) {
      float k = (yb - y) / yb;
      w = sqrt(max(0.0, 1.0 - k * k));
    } else {
      w = pow(max(0.0, 1.0 - (y - yb) / (1.0 - yb)), 1.25 - 0.35 * live);
    }
    w *= 0.6 + 0.1 * (n2 - 0.5) * live;
    float d = abs(x) / max(w, 0.0001);
    float body = (1.0 - smoothstep(0.42, 1.0, d)) * step(0.0, y) * step(y, 1.0);
    // Tongues torn off the top: the upper edge is eaten by rising noise.
    float lick = vnoise(vec2(x * 3.1 + seed * 9.0, y * 3.7 - t * (3.2 + 4.5 * live)));
    body *= 1.0 - smoothstep(0.3, 1.0, y) * lick * (0.25 + 0.6 * live);
    float heat = body * (1.0 - 0.72 * d * d) * (1.08 - 0.72 * y);
    col = fireRamp(clamp(heat * 1.3, 0.0, 1.0)) * vCol.rgb;
    // A calm flame keeps a blue root on its wick.
    float root = (1.0 - smoothstep(0.0, 0.2, y)) * (1.0 - smoothstep(0.0, 0.7, d)) * (1.0 - live);
    col = mix(col, vec3(0.35, 0.45, 1.0), root * 0.55);
    a = smoothstep(0.02, 0.32, body) * vCol.a * (0.85 + 0.15 * g);
  } else if (layer < 1.5) {
    // HALO. Dies well INSIDE the quad (0.9 of the half-width), never at its
    // edge: an additive quad whose rim is a hair above zero shows its own
    // straight edges — the coloured box that once stood behind every soul.
    vec2 q = (vUV - 0.5) * 2.0;
    float r = length(q);
    float fall = exp(-r * r * 4.5) * (1.0 - smoothstep(0.5, 0.9, r));
    col = vCol.rgb;
    a = fall * vCol.a * gut(seed, live);
  } else if (layer < 2.5) {
    // EMBER BED: slow-crawling hot spots under the tongues.
    vec2 q = (vUV - 0.5) * 2.0;
    float r = length(vec2(q.x, q.y * 1.2));
    float bed = 1.0 - smoothstep(0.3, 0.92, r);
    float spots = vnoise(q * vec2(5.0, 3.0) + vec2(seed * 13.0, -t * 0.35)) * 0.6
      + vnoise(q * vec2(11.0, 6.0) + vec2(t * 0.45, seed * 7.0)) * 0.4;
    float glow = bed * (0.4 + 0.95 * spots);
    col = mix(vec3(0.85, 0.2, 0.03), vec3(1.0, 0.62, 0.2), smoothstep(0.35, 1.0, glow)) * vCol.rgb;
    a = clamp(glow, 0.0, 1.0) * vCol.a * gut(seed, live * 0.6);
  } else if (layer < 3.5) {
    // A LANTERN'S PANES: horn lit from within, brightest at the flame.
    vec2 q = abs(vUV - 0.5) * 2.0;
    float box = (1.0 - smoothstep(0.6, 0.94, q.x)) * (1.0 - smoothstep(0.66, 0.95, q.y));
    col = vCol.rgb * (1.0 - 0.3 * q.y);
    a = box * vCol.a * gut(seed, live);
  } else if (layer < 4.5) {
    // POOL on the floor. vUV.y runs away from the wall the source stands
    // against, and vInfo.w is where that wall's face crosses it (below 0:
    // no wall) — nothing is laid past it, into the next room.
    vec2 q = (vUV - 0.5) * 2.0;
    float r = length(q);
    float fall = pow(max(0.0, 1.0 - r), 1.8) * (1.0 - smoothstep(0.78, 0.97, r));
    float clip = smoothstep(vInfo.w, vInfo.w + 0.035, vUV.y);
    if (vShape.x > 0.5) {
      // OUT OF DOORS: A DOORWAY'S SPILL on the ground — as wide as the door
      // at the sill (vShape.y, of the quad's half-width), opening out to the
      // quad's full width at the far end, and fading as it goes.
      float t = clamp((vUV.y - vInfo.w) / max(1.0 - vInfo.w, 0.001), 0.0, 1.0);
      float halfW = mix(vShape.y, 1.0, t);
      float ax = abs(q.x) / max(halfW, 0.001);
      fall = (1.0 - smoothstep(0.45, 1.0, ax)) * pow(1.0 - t, 1.5);
    }
    col = vCol.rgb;
    a = fall * clip * vCol.a * gut(seed, live);
  } else {
    // SPLASH on the wall behind a hung light: brightest just above the
    // flame (at 0.44 of the quad's height), spreading more up than down.
    vec2 q = vec2((vUV.x - 0.5) * 2.0, (vUV.y - 0.44) * 2.0);
    float r = length(vec2(q.x, q.y * (q.y > 0.0 ? 0.8 : 1.25)));
    float edge = length((vUV - 0.5) * 2.0);
    float fall = pow(max(0.0, 1.0 - r), 2.0) * (1.0 - smoothstep(0.78, 0.97, edge));
    if (vShape.x > 1.5) {
      // OUT OF DOORS: A LIT DOORWAY — the opening itself, a soft-edged
      // rectangle, warmest low where the floor inside catches the fire.
      vec2 d = abs(vUV - 0.5) * 2.0;
      fall = (1.0 - smoothstep(0.72, 1.0, d.x)) * (1.0 - smoothstep(0.84, 1.0, d.y)) * (1.0 - 0.4 * vUV.y);
    }
    col = vCol.rgb;
    a = fall * vCol.a * gut(seed, live);
  }

  // Scene fog ignores a ShaderMaterial; additive light fades into it.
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
    a *= fogK;
  }
  gl_FragColor = vec4(col, clamp(a, 0.0, 1.0));
}
`;

let registered = false;
function registerFlameShaders(): void {
  if (registered) return;
  Effect.ShadersStore['sovFlameVertexShader'] = FLAME_VERTEX;
  Effect.ShadersStore['sovFlameFragmentShader'] = FLAME_FRAGMENT;
  registered = true;
}

function flameMaterial(scene: Scene, name: string): ShaderMaterial {
  registerFlameShaders();
  const m = new ShaderMaterial(name, scene, 'sovFlame', {
    attributes: ['position', 'flameInfo'],
    uniforms: ['viewProjection', 'cameraPosition', 'uTime', 'uFog'],
    needAlphaBlending: true,
  });
  m.alphaMode = Constants.ALPHA_ADD;
  m.disableDepthWrite = true;
  m.backFaceCulling = false;
  // NEVER WRITE THE STENCIL. The mood aura is a HighlightLayer: through the
  // main pass the scene's stencil is on with REPLACE, every figure it
  // outlines writes its own reference (2) and everything else writes 1, and
  // the aura's outer glow is composited wherever the stencil is NOT 2. The
  // flames draw after the bodies (alphaIndex 3), and a campfire's halo
  // passing its depth test over the soul warming herself at it wrote 1 over
  // her — so the aura's blurred glow was laid over her whole body, and she
  // came out a solid white shape (look bench, the camp at 22:00; hiding the
  // flame mesh alone put her back). A light is not a surface: test nothing
  // that matters, write nothing.
  m.stencil.enabled = true;
  m.stencil.mask = 0x00;
  m.stencil.func = Constants.ALWAYS;
  m.stencil.backFunc = Constants.ALWAYS;
  m.stencil.opStencilFail = Constants.KEEP;
  m.stencil.opDepthFail = Constants.KEEP;
  m.stencil.opStencilDepthPass = Constants.KEEP;
  m.stencil.backOpStencilFail = Constants.KEEP;
  m.stencil.backOpDepthFail = Constants.KEEP;
  m.stencil.backOpStencilDepthPass = Constants.KEEP;
  m.setFloat('uTime', 0);
  m.setVector4('uFog', new Vector4(0, 0, 0, 0));
  return m;
}

/** One quad: its 16 matrix floats, its info and colour. */
interface Quad {
  m: Float32Array;
  info: Float32Array;
  col: Float32Array;
}

interface Built {
  /** Replaced (never mutated) by `move`. */
  src: FlameSource;
  look: KindLook;
  seed: number;
  glow: Quad[];
  surf: Quad[];
  /** Wanted state and the eased 0..1 toward it. */
  lit: boolean;
  k: number;
  shown: FlameShow;
  /** Halo/pool/splash/real-light multiplier (the room's light level hook). */
  gain: number;
}

/** A growable set of thin-instance buffers on one quad mesh. */
class Layer {
  mats = new Float32Array(0);
  info = new Float32Array(0);
  cols = new Float32Array(0);
  cap = 0;
  n = 0;

  constructor(readonly mesh: Mesh) {}

  reset(want: number): void {
    if (want > this.cap) {
      this.cap = Math.max(want, this.cap * 2, 16);
      this.mats = new Float32Array(this.cap * 16);
      this.info = new Float32Array(this.cap * 4);
      this.cols = new Float32Array(this.cap * 4);
      this.mesh.thinInstanceSetBuffer('matrix', this.mats, 16, false);
      this.mesh.thinInstanceSetBuffer('flameInfo', this.info, 4, false);
      this.mesh.thinInstanceSetBuffer('color', this.cols, 4, false);
    }
    this.n = 0;
  }

  push(q: Quad, alpha: number): void {
    if (this.n >= this.cap) return;
    this.mats.set(q.m, this.n * 16);
    this.info.set(q.info, this.n * 4);
    const c = this.n * 4;
    this.cols[c] = q.col[0];
    this.cols[c + 1] = q.col[1];
    this.cols[c + 2] = q.col[2];
    this.cols[c + 3] = q.col[3] * alpha;
    this.n++;
  }

  commit(): void {
    if (this.n === 0) {
      this.mesh.setEnabled(false);
      return;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceCount = this.n;
    this.mesh.thinInstanceBufferUpdated('matrix');
    this.mesh.thinInstanceBufferUpdated('flameInfo');
    this.mesh.thinInstanceBufferUpdated('color');
  }
}

function quad(m: Float32Array, info: [number, number, number, number], col: [number, number, number, number]): Quad {
  return { m, info: new Float32Array(info), col: new Float32Array(col) };
}

/** A billboard's matrix: its size in the X and Y columns, its anchor in the
 *  translation. The shader reads only those — and m[8], the growth per
 *  metre of distance (FlameSource.minAngle; 0, never, for every room's). */
function billboard(x: number, y: number, z: number, w: number, h: number, grow = 0): Float32Array {
  const m = new Float32Array(16);
  m[0] = w;
  m[5] = h;
  m[8] = grow;
  m[10] = 1;
  m[12] = x;
  m[13] = y;
  m[14] = z;
  m[15] = 1;
  return m;
}

/** The surface shapes the shader draws (m[11] of a surface quad; world2.w). */
const SHAPE_SPILL = 1;
const SHAPE_DOORWAY = 2;

/** A surface quad's matrix: local X -> u, local Y -> v, centred at c. */
function surface(cx: number, cy: number, cz: number, u: readonly number[], v: readonly number[]): Float32Array {
  const m = new Float32Array(16);
  m[0] = u[0];
  m[1] = u[1];
  m[2] = u[2];
  m[4] = v[0];
  m[5] = v[1];
  m[6] = v[2];
  // local Z (unused: the quad is flat) — any unit vector off the plane
  m[8] = u[1] * v[2] - u[2] * v[1];
  m[9] = u[2] * v[0] - u[0] * v[2];
  m[10] = u[0] * v[1] - u[1] * v[0];
  m[12] = cx;
  m[13] = cy;
  m[14] = cz;
  m[15] = 1;
  return m;
}

/**
 * A field of flames: sources in world space, each lit or not, shown or not.
 * Self-updating (its own onBeforeRender); dispose with the scene or by hand.
 */
export class FlameField {
  private readonly built = new Map<string, Built>();
  private readonly glow: Layer;
  private readonly surf: Layer;
  private readonly mat: ShaderMaterial;
  private readonly tick: Observer<Scene>;
  private t = 0;
  private dirty = true;
  /** Bumped whenever what is burning or shown changes (FireLights watches). */
  version = 0;
  private readonly fogV = new Vector4(0, 0, 0, 0);

  constructor(private readonly scene: Scene, name = 'flames') {
    this.mat = flameMaterial(scene, `mat:${name}`);
    const make = (suffix: string, alphaIndex: number): Mesh => {
      const m = MeshBuilder.CreatePlane(`${name}:${suffix}`, { size: 1 }, scene);
      m.material = this.mat;
      m.isPickable = false;
      m.alphaIndex = alphaIndex;
      // These are drawn wherever the shader puts them; the bounds of one
      // unit quad at the origin mean nothing. Both BEFORE the first buffer.
      m.alwaysSelectAsActiveMesh = true;
      m.doNotSyncBoundingInfo = true;
      m.setEnabled(false);
      return m;
    };
    // Flames, halos, embers, panes: after the bodies (1) and their halos (2).
    this.glow = new Layer(make('glow', 3));
    // Pools and splashes lie ON surfaces, under the bodies — as the window
    // light and the old pools did.
    this.surf = new Layer(make('surf', 0));
    this.tick = scene.onBeforeRenderObservable.add(() => this.step());
  }

  /** The field's clock (seconds, wrapped) — what the shader flickers on. */
  get time(): number {
    return this.t;
  }

  /** Replace every source. Lit/shown state of ids that survive is kept. */
  setSources(list: readonly FlameSource[]): void {
    const old = new Map(this.built);
    this.built.clear();
    for (const src of list) {
      const prev = old.get(src.id);
      const b = this.build(src);
      if (prev) {
        b.lit = prev.lit;
        b.k = prev.k;
        b.shown = prev.shown;
        b.gain = prev.gain;
      }
      this.built.set(src.id, b);
    }
    this.touch();
  }

  /** Add (or replace) one source. */
  add(src: FlameSource): void {
    const prev = this.built.get(src.id);
    const b = this.build(src);
    if (prev) {
      b.lit = prev.lit;
      b.k = prev.k;
      b.shown = prev.shown;
      b.gain = prev.gain;
    }
    this.built.set(src.id, b);
    this.touch();
  }

  remove(id: string): void {
    if (this.built.delete(id)) this.touch();
  }

  /**
   * Carry one source to a new place — a flame in a walking soul's hand —
   * without rebuilding it: every quad it draws slides by the same step (its
   * pool to the floor under it, when `floorY` is given). A source hung on a
   * wall is not moved (its splash belongs to the wall).
   */
  move(id: string, x: number, y: number, z: number, floorY?: number | null): void {
    const b = this.built.get(id);
    if (!b || b.src.wall) return;
    const dx = x - b.src.x;
    const dy = y - b.src.y;
    const dz = z - b.src.z;
    const oldFloor = b.src.floorY;
    const newFloor = floorY === undefined ? oldFloor : floorY;
    const dfy = oldFloor !== null && oldFloor !== undefined && newFloor !== null && newFloor !== undefined
      ? newFloor - oldFloor
      : 0;
    if (Math.abs(dx) + Math.abs(dy) + Math.abs(dz) + Math.abs(dfy) < 1e-4) return;
    for (const q of b.glow) {
      q.m[12] += dx;
      q.m[13] += dy;
      q.m[14] += dz;
    }
    for (const q of b.surf) {
      // Pools lie on the floor: they follow across it, and up or down only
      // with the floor itself.
      q.m[12] += dx;
      q.m[13] += dfy;
      q.m[14] += dz;
    }
    b.src = { ...b.src, x, y, z, floorY: newFloor };
    this.touch();
  }

  has(id: string): boolean {
    return this.built.has(id);
  }

  /** Light or put out one source; `instant` skips the catch/die ease. */
  setLit(id: string, lit: boolean, instant = false): void {
    const b = this.built.get(id);
    if (!b) return;
    if (b.lit !== lit) {
      b.lit = lit;
      this.touch();
    }
    if (instant && b.k !== (lit ? 1 : 0)) {
      b.k = lit ? 1 : 0;
      this.touch();
    }
  }

  isLit(id: string): boolean {
    return this.built.get(id)?.lit ?? false;
  }

  /** Every source's lit state at once. */
  setAllLit(fn: (src: FlameSource) => boolean, instant = false): void {
    for (const b of this.built.values()) this.setLit(b.src.id, fn(b.src), instant);
  }

  /** What of each source is drawn (see FlameShow). */
  setShown(fn: (src: FlameSource) => FlameShow): void {
    for (const b of this.built.values()) {
      const s = fn(b.src);
      if (s !== b.shown) {
        b.shown = s;
        this.touch();
      }
    }
  }

  /** What of ONE source is drawn — without asking every other source again
   *  (a keep places hundreds of lights one at a time). */
  setShownOne(id: string, show: FlameShow): void {
    const b = this.built.get(id);
    if (!b || b.shown === show) return;
    b.shown = show;
    this.touch();
  }

  /** Scale one source's halo, pool, splash and real light (not the flame
   *  itself — a candle is as bright in a sunlit room; its pool is not). */
  setGain(id: string, gain: number): void {
    const b = this.built.get(id);
    if (!b || b.gain === gain) return;
    b.gain = gain;
    this.touch();
  }

  /** The brightness flicker of one source right now (1 = mean). */
  gut(id: string): number {
    const b = this.built.get(id);
    return b ? flameGut(this.t, b.seed, b.look.live) : 1;
  }

  /** The sources as given. */
  sources(): FlameSource[] {
    return [...this.built.values()].map((b) => b.src);
  }

  /**
   * Every source burning and lighting the storey on show (its flame shown or
   * only cut away from the view), with how far it has caught (0..1) — what a
   * real light may be hung on.
   */
  burning(): { src: FlameSource; k: number; gain: number }[] {
    const out: { src: FlameSource; k: number; gain: number }[] = [];
    for (const b of this.built.values()) {
      if ((b.shown === 'full' || b.shown === 'pool') && b.lit && b.k > 0.02) {
        out.push({ src: b.src, k: b.k, gain: b.gain });
      }
    }
    return out;
  }

  /**
   * Every source that is lit and lights the storey on show (flame shown, or
   * cut away to its light only), however far it has caught — FireLights'
   * candidates. No allocation: what changes it bumps `version`.
   */
  forEachLit(fn: (src: FlameSource) => void): void {
    for (const b of this.built.values()) {
      if (b.lit && (b.shown === 'full' || b.shown === 'pool')) fn(b.src);
    }
  }

  /** How much light one source gives right now: its catch/die ease times its
   *  room's gain, 0 if it is out, gone, or not lighting the view. */
  glowOf(id: string): number {
    const b = this.built.get(id);
    if (!b || !b.lit || !(b.shown === 'full' || b.shown === 'pool')) return 0;
    return b.k * b.gain;
  }

  /** A source's real-light recipe (kind table), scaled. */
  lightOf(src: FlameSource): { i: number; range: number; c: RGB; live: number; seed: number } {
    const look = KINDS[src.kind];
    const s = src.scale ?? 1;
    const b = this.built.get(src.id);
    return {
      i: look.light.i * Math.sqrt(s),
      range: look.light.range * Math.sqrt(s),
      c: look.light.c,
      live: look.live,
      seed: b?.seed ?? seedFromId(src.id),
    };
  }

  dispose(): void {
    this.scene.onBeforeRenderObservable.remove(this.tick);
    this.glow.mesh.dispose();
    this.surf.mesh.dispose();
    this.mat.dispose();
    this.built.clear();
  }

  private touch(): void {
    this.dirty = true;
    this.version++;
  }

  private build(src: FlameSource): Built {
    const look = KINDS[src.kind] ?? KINDS.candle;
    const seed = src.seed ?? seedFromId(src.id);
    const s = src.scale ?? 1;
    const yaw = src.yaw ?? 0;
    // Prop-local +X is (cos yaw, -sin yaw), +Z is (sin yaw, cos yaw).
    const ax = Math.cos(yaw);
    const az = -Math.sin(yaw);
    const fx = Math.sin(yaw);
    const fz = Math.cos(yaw);
    const glow: Quad[] = [];
    const surf: Quad[] = [];
    if (src.doorway) return this.buildDoorway(src, look, seed);
    // Out of doors: one growth rate for every billboard of the source, so
    // they keep their proportions as they grow (0 indoors).
    const grow = src.minAngle && src.minAngle > 0 ? src.minAngle / Math.max(0.01, look.halo.r * 2 * s) : 0;

    const points: [number, number, number, number, number][] = [];
    if (src.tongues && src.tongues.length > 0) {
      const [, , , w0, h0] = look.tongues[0];
      for (const p of src.tongues) points.push([p[0], p[1], p[2], w0 * s, h0 * s]);
    } else {
      for (const [dx, dy, dz, w, h] of look.tongues) {
        points.push([
          src.x + (ax * dx + fx * dz) * s,
          src.y + dy * s,
          src.z + (az * dx + fz * dz) * s,
          w * s,
          h * s,
        ]);
      }
    }
    const [tr, tg, tb] = look.tint;
    points.forEach(([x, y, z, w, h], i) => {
      const ts = (seed + i * 0.6180339) % 1;
      glow.push(quad(billboard(x, y, z, w, h, grow), [ts, L_FLAME, look.live, look.pull * s], [tr, tg, tb, look.flameA]));
      if (look.halo.perTongue) {
        const r = look.halo.r * s;
        glow.push(quad(
          billboard(x, y + look.halo.dy * s, z, r * 2, r * 2, grow),
          [ts, L_HALO, look.live, look.pull * s + r * 0.5],
          [look.halo.c[0], look.halo.c[1], look.halo.c[2], look.halo.a],
        ));
      }
    });
    if (!look.halo.perTongue) {
      const r = look.halo.r * s;
      glow.push(quad(
        billboard(src.x, src.y + look.halo.dy * s, src.z, r * 2, r * 2, grow),
        [seed, L_HALO, look.live, look.pull * s + r * 0.5],
        [look.halo.c[0], look.halo.c[1], look.halo.c[2], look.halo.a],
      ));
    }
    if (look.ember) {
      const e = look.ember;
      glow.push(quad(
        billboard(src.x, src.y + e.dy * s, src.z, e.w * s, e.h * s, grow),
        [seed, L_EMBER, look.live, look.pull * s + e.w * s * 0.35],
        [1, 1, 1, e.a],
      ));
    }
    if (look.panes) {
      const p = look.panes;
      glow.push(quad(
        billboard(src.x, src.y + p.dy * s, src.z, p.w * s, p.h * s, grow),
        [seed, L_PANES, look.live, look.pull * s],
        [1.0, 0.72, 0.36, p.a],
      ));
    }

    if (src.floorY !== null && src.floorY !== undefined) {
      const r = look.pool.r * s * (src.poolScale ?? 1);
      const wall = src.wall ?? null;
      // Along the wall and away from it, when there is one within reach.
      let u = [r * 2, 0, 0];
      let v = [0, 0, r * 2];
      let clip = -1;
      if (wall && wall.d < r && src.poolClip !== false) {
        u = [-wall.nz * r * 2, 0, wall.nx * r * 2];
        v = [wall.nx * r * 2, 0, wall.nz * r * 2];
        clip = 0.5 - wall.d / (2 * r);
      }
      surf.push(quad(
        surface(src.x, src.floorY + POOL_LIFT, src.z, u, v),
        [seed, L_POOL, look.live, clip],
        [look.pool.c[0], look.pool.c[1], look.pool.c[2], look.pool.a * (src.poolAlpha ?? 1)],
      ));
    }
    if (src.wall?.mounted) {
      const w = src.wall;
      const sp = look.splash;
      const wx = src.x - w.nx * w.d + w.nx * SPLASH_OFF;
      const wz = src.z - w.nz * w.d + w.nz * SPLASH_OFF;
      const ss = s * (src.splashScale ?? 1);
      const h = sp.h * ss;
      surf.push(quad(
        surface(wx, src.y + h * 0.06, wz, [-w.nz * sp.w * ss, 0, w.nx * sp.w * ss], [0, h, 0]),
        [seed, L_SPLASH, look.live, 0],
        [sp.c[0], sp.c[1], sp.c[2], sp.a * (src.splashAlpha ?? 1)],
      ));
    }
    return { src, look, seed, glow, surf, lit: src.lit ?? true, k: (src.lit ?? true) ? 1 : 0, shown: 'full', gain: 1 };
  }

  /**
   * OUT OF DOORS: a lit doorway (FlameSource.doorway) — two surface quads and
   * no billboard. The opening's glow stands on the wall's face (just off it,
   * as a splash does); the spill lies on the ground from the sill outward,
   * the quad centred ON the wall line and clipped there (the half inside the
   * house draws nothing), shaped as a fan by the shader (SHAPE_SPILL).
   */
  private buildDoorway(src: FlameSource, look: KindLook, seed: number): Built {
    const dw = src.doorway!;
    const surf: Quad[] = [];
    const nx = src.wall?.nx ?? 0;
    const nz = src.wall?.nz ?? 1;
    const floor = src.floorY ?? src.y;
    // Along the wall (u) and out of it (v).
    const ux = -nz;
    const uz = nx;
    const spill = Math.max(0.5, dw.spill);
    const halfA = Math.max(dw.w, spill * 0.5);
    const pool = surface(src.x, floor + POOL_LIFT, src.z, [ux * halfA * 2, 0, uz * halfA * 2], [nx * spill * 2, 0, nz * spill * 2]);
    pool[8] = Math.min(1, (dw.w * 0.5) / halfA);
    pool[11] = SHAPE_SPILL;
    surf.push(quad(pool, [seed, L_POOL, look.live, 0.5], [look.pool.c[0], look.pool.c[1], look.pool.c[2], look.pool.a * (src.poolAlpha ?? 1)]));
    const door = surface(
      src.x + nx * SPLASH_OFF, src.y, src.z + nz * SPLASH_OFF,
      [ux * dw.w, 0, uz * dw.w], [0, dw.h, 0],
    );
    door[11] = SHAPE_DOORWAY;
    surf.push(quad(door, [seed, L_SPLASH, look.live, 0], [look.splash.c[0], look.splash.c[1], look.splash.c[2], dw.glow]));
    return { src, look, seed, glow: [], surf, lit: src.lit ?? true, k: (src.lit ?? true) ? 1 : 0, shown: 'full', gain: 1 };
  }

  private step(): void {
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    // REAL time, like the hearth light: physics does not hold its breath
    // while the world clock is frozen.
    this.t = (this.t + dt) % TIME_WRAP;
    this.mat.setFloat('uTime', this.t);
    const sc = this.scene;
    const mode = sc.fogMode ?? Scene.FOGMODE_NONE;
    const dead = mode === Scene.FOGMODE_LINEAR && !(sc.fogEnd > 0);
    if (mode === Scene.FOGMODE_NONE || dead) this.fogV.set(0, 0, 0, 0);
    else this.fogV.set(mode === Scene.FOGMODE_LINEAR ? sc.fogStart : sc.fogDensity, sc.fogEnd, mode, 0);
    this.mat.setVector4('uFog', this.fogV);

    // Ease each source toward its wanted state; a fade is a rebuild a frame.
    for (const b of this.built.values()) {
      const target = b.lit ? 1 : 0;
      if (b.k === target) continue;
      b.k = b.lit ? Math.min(1, b.k + dt / CATCH_S) : Math.max(0, b.k - dt / DIE_S);
      this.dirty = true;
    }
    if (!this.dirty) return;
    this.dirty = false;
    let nGlow = 0;
    let nSurf = 0;
    for (const b of this.built.values()) {
      if (b.shown === 'hidden' || b.k <= 0) continue;
      if (b.shown !== 'pool') nGlow += b.glow.length;
      if (b.shown === 'full' || b.shown === 'pool') nSurf += b.surf.length;
    }
    this.glow.reset(nGlow);
    this.surf.reset(nSurf);
    for (const b of this.built.values()) {
      if (b.shown === 'hidden' || b.k <= 0) continue;
      const k = b.k;
      if (b.shown !== 'pool') {
        for (const q of b.glow) {
          const around = q.info[1] !== L_FLAME;
          this.glow.push(q, k * (around ? b.gain : 1));
        }
      }
      if (b.shown === 'full' || b.shown === 'pool') {
        for (const q of b.surf) {
          // A splash on a wall that has been cut away would glow in the air.
          if (b.shown === 'pool' && q.info[1] === L_SPLASH) continue;
          this.surf.push(q, k * b.gain);
        }
      }
    }
    this.glow.commit();
    this.surf.commit();
  }
}


/**
 * THE MOST LIGHTS A SURFACE MAY TAKE: 8 — and it is WebGPU's number, not a
 * taste. A StandardMaterial binds a uniform buffer for the scene, one for
 * itself, one for the mesh, the LeftOver buffer of loose uniforms and ONE PER
 * LIGHT, and WebGPU caps a shader stage at 12 (maxUniformBuffersPerShaderStage):
 * 4 + 8 = 12 exactly, which is the cap every room surface in the codebase
 * already carries. A ninth light makes the pipeline invalid, and on WebGPU one
 * invalid pipeline in the main pass blacks out the WHOLE frame (the body
 * epic's 8-vertex-buffer law, again). This module's first cut raised the cap
 * to 12 so the fire lights could have room; the look bench's WebGPU run came
 * back a flat brown frame logging "uniform buffers (13) in the Vertex stage
 * exceeds the maximum per-stage limit (12)", while every WebGL2 shot — which
 * has no such limit — looked perfect.
 *
 * So the fire lights are not given room; they are BUDGETED into it (the
 * tier's FireLights: 8 less the lights a room already takes).
 */
export const LIGHT_CAP = 8;

interface Slot {
  light: PointLight;
  id: string | null;
  k: number;
  /** Real-light recipe of the source held. */
  i: number;
  live: number;
  seed: number;
  at: Vector3;
}

/**
 * A FIXED pool of real point lights, hung on the burning sources nearest a
 * point (the camera's target) — the flames light the room, not only
 * themselves. Made once, at build; after that only their intensity, colour,
 * range and position change (never enabled, disabled, added or removed: any
 * of those recompiles every material in the scene — windowLight's note).
 *
 * Handover is a cross-fade: a slot whose source is no longer among the
 * nearest fades out, is re-hung, and fades in on its new one. Each light
 * flickers on its source's own seed (flameGut), in step with that flame and
 * its pool.
 *
 * THE PLAYER'S CARRIED LIGHT (a later package) takes the pool's FIRST slot
 * whenever `setCarried` gives it a place, and the flames share the rest: it
 * always has a light, and never adds one mid-play. (It is not a slot of its
 * own because a quadrangle keep has room for exactly one — see LIGHT_CAP.)
 *
 * These lights stand INSIDE a building. A mesh with lights of its own — the
 * castle backdrop, the grounds, anything a light names in its
 * `includedOnlyMeshes` — is excluded from them: it is out of doors, and
 * counting them on it would push its own sun off the end of its 8.
 */
export class FireLights {
  private readonly slots: Slot[] = [];
  private carriedAt: Vector3 | null = null;
  private carriedKind: FlameKind = 'candle';
  private readonly tick: Observer<Scene>;
  private readonly lightAdded: Observer<Light>;
  private readonly carriedSeed = 0.4142;
  /** How many meshes the dedicated lights named, last time it was looked. */
  private dedicatedSeen = -1;
  private frame = 0;
  // THE CHOICE IS KEPT, NOT REMADE EVERY FRAME. Which sources may take a
  // light changes only when the field does (`version`: a flame lit or put
  // out, a storey shown, a room's gain) and which are nearest only when the
  // eye moves — so both are recomputed then, into these reused collections,
  // and a still frame allocates nothing (it used to build a candidate object
  // per burning fitting, a Map, a sorted list and four Sets, sixty times a
  // second).
  private readonly cand: FlameSource[] = [];
  private candVersion = -1;
  private readonly aim = new Vector3(Infinity, Infinity, Infinity);
  private reaim = true;
  private readonly want = new Set<string>();
  private readonly free: string[] = [];
  private readonly ranked: { id: string; d: number }[] = [];

  constructor(
    private readonly scene: Scene,
    private readonly field: FlameField,
    private readonly opts: {
      /** Where the eye is looking; null holds the current choice. */
      target: () => { x: number; y: number; z: number } | null;
      /** May this source take a real light? (e.g. not the one the hearth
       *  light already stands on) */
      eligible?: (src: FlameSource) => boolean;
      /** Scales every light (day/night). */
      gain?: () => number;
      /** Scales the carried light only, in place of `gain` (a vampire's
       *  unseen candle in a room dark of itself — InteriorTier). */
      carriedGain?: () => number;
      /** The pool's size: what the light budget leaves (LIGHT_CAP). */
      count?: number;
      name?: string;
    },
  ) {
    const n = Math.max(1, opts.count ?? 3);
    const name = opts.name ?? 'fireLight';
    for (let i = 0; i < n; i++) {
      const l = new PointLight(`${name}${i}`, new Vector3(0, -100, 0), scene);
      l.intensity = 0;
      l.specular = Color3.Black();
      l.range = 5;
      this.slots.push({ light: l, id: null, k: 0, i: 0, live: 0, seed: 0, at: new Vector3() });
    }
    this.syncExclusions();
    this.lightAdded = scene.onNewLightAddedObservable.add(() => this.syncExclusions());
    this.tick = scene.onBeforeRenderObservable.add(() => this.step());
  }

  /** How many real lights the flames (and the carried light) share. */
  get size(): number {
    return this.slots.length;
  }

  /**
   * The player's carried light: where it is (null = none) and what it is.
   * Call as often as it moves; it takes the pool's first slot while set.
   */
  setCarried(at: { x: number; y: number; z: number } | null, kind: FlameKind = 'candle'): void {
    if (!at) {
      // The first slot goes back to the flames.
      if (this.carriedAt) this.reaim = true;
      this.carriedAt = null;
      return;
    }
    if (!this.carriedAt) this.reaim = true;
    this.carriedAt = (this.carriedAt ?? new Vector3()).set(at.x, at.y, at.z);
    this.carriedKind = kind;
  }

  /** Which source each slot is hung on ('carried' for the carried light). */
  holding(): (string | null)[] {
    return this.slots.map((s, i) => (i === 0 && this.carriedAt ? 'carried' : s.id));
  }

  dispose(): void {
    this.scene.onBeforeRenderObservable.remove(this.tick);
    this.scene.onNewLightAddedObservable.remove(this.lightAdded);
    for (const s of this.slots) s.light.dispose();
  }

  /** Keep every mesh a dedicated light names out of these lights' reach. */
  private syncExclusions(): void {
    const mine = new Set<Light>(this.slots.map((s) => s.light));
    const dedicated = new Set<AbstractMesh>();
    for (const l of this.scene.lights) {
      if (mine.has(l)) continue;
      for (const m of l.includedOnlyMeshes) dedicated.add(m);
    }
    if (dedicated.size === this.dedicatedSeen) return;
    this.dedicatedSeen = dedicated.size;
    const list = [...dedicated];
    for (const s of this.slots) s.light.excludedMeshes = list.slice();
  }

  /** Choose which sources hold the flame slots: the nearest `target` of the
   *  candidates, a little sticky for the ones already held. Reuses its
   *  collections; runs only when the field or the eye has moved. */
  private choose(first: number, target: { x: number; y: number; z: number } | null): void {
    this.want.clear();
    this.free.length = 0;
    const room = this.slots.length - first;
    if (target) {
      let n = 0;
      for (const src of this.cand) {
        let held = false;
        for (let i = first; i < this.slots.length; i++) if (this.slots[i].id === src.id) held = true;
        const dx = src.x - target.x;
        const dz = src.z - target.z;
        const dy = (src.y - target.y) * 2;
        const d = Math.hypot(dx, dz, dy) - (held ? 0.75 : 0);
        const r = this.ranked[n] ?? (this.ranked[n] = { id: '', d: 0 });
        r.id = src.id;
        r.d = d;
        n++;
      }
      this.ranked.length = n;
      this.ranked.sort((p, q) => p.d - q.d);
      for (let i = 0; i < Math.min(n, room); i++) this.want.add(this.ranked[i].id);
    } else {
      // No eye: hold what is held, while it still burns.
      for (let i = first; i < this.slots.length; i++) {
        const id = this.slots[i].id;
        if (id && this.cand.some((c) => c.id === id)) this.want.add(id);
      }
    }
    for (const id of this.want) {
      let held = false;
      for (let i = first; i < this.slots.length; i++) if (this.slots[i].id === id) held = true;
      if (!held) this.free.push(id);
    }
  }

  private step(): void {
    // The dedicated lights' mesh lists fill in over the build (the grounds,
    // the backdrop, the outdoor rig adopting them): a cheap recount now and
    // then, a re-exclusion only when it changed.
    if ((++this.frame & 31) === 0) this.syncExclusions();
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    const t = this.field.time;
    const gain = this.opts.gain?.() ?? 1;
    const target = this.opts.target();
    // The carried light has the first slot while it is carried.
    const firstFlame = this.carriedAt ? 1 : 0;

    if (this.field.version !== this.candVersion) {
      this.candVersion = this.field.version;
      this.cand.length = 0;
      this.field.forEachLit((src) => {
        if (this.opts.eligible?.(src) ?? true) this.cand.push(src);
      });
      this.reaim = true;
    }
    if (target && Math.hypot(target.x - this.aim.x, target.y - this.aim.y, target.z - this.aim.z) > 0.25) {
      this.aim.set(target.x, target.y, target.z);
      this.reaim = true;
    }
    if (this.reaim) {
      this.reaim = false;
      this.choose(firstFlame, target);
    }

    if (this.carriedAt) {
      // Handed straight over: the flame this slot held (if any) lets go.
      const c = this.slots[0];
      if (c.id) this.reaim = true;
      c.id = null;
      c.k = 0;
      const look = KINDS[this.carriedKind];
      c.light.diffuse.copyFromFloats(look.light.c[0], look.light.c[1], look.light.c[2]);
      c.light.range = look.light.range;
      c.light.position.copyFrom(this.carriedAt);
      c.light.intensity = look.light.i * (this.opts.carriedGain?.() ?? gain) * flameGut(t, this.carriedSeed, look.live);
    }

    for (let si = firstFlame; si < this.slots.length; si++) {
      const s = this.slots[si];
      if (s.id && !this.want.has(s.id)) {
        // Fading out before it is re-hung.
        s.k = Math.max(0, s.k - dt / 0.35);
        if (s.k <= 0) {
          s.id = null;
          // A slot came free: the next frame hands it on.
          this.reaim = true;
        }
      } else if (s.id) {
        s.k = Math.min(1, s.k + dt / 0.5);
      }
      if (!s.id && this.free.length > 0) {
        const id = this.free.shift()!;
        const src = this.cand.find((c) => c.id === id);
        if (src) {
          const rec = this.field.lightOf(src);
          s.id = id;
          s.k = 0;
          s.i = rec.i;
          s.live = rec.live;
          s.seed = rec.seed;
          s.light.diffuse.copyFromFloats(rec.c[0], rec.c[1], rec.c[2]);
          s.light.range = rec.range;
          // A little above the flame and, for a light on a wall, out from it:
          // a point light in the stone would light the wall's back.
          const w = src.wall;
          const out = w?.mounted ? 0.3 : 0;
          s.at.set(src.x + (w?.nx ?? 0) * out, src.y + 0.15, src.z + (w?.nz ?? 0) * out);
        }
      }
      if (s.id) {
        const k = s.k * this.field.glowOf(s.id);
        s.light.intensity = s.i * k * gain * flameGut(t, s.seed, s.live);
        // Positional jitter on its own rates, decorrelated from brightness
        // (the hearth light's rule: hue and brightness moving together is
        // exactly what bad CG fire looks like).
        const j = 0.03 * s.live;
        s.light.position.set(
          s.at.x + Math.sin(t * 5.3 + s.seed * 9.0) * j,
          s.at.y + Math.sin(t * 3.7 + s.seed * 5.0) * j * 0.6,
          s.at.z + Math.cos(t * 4.1 + s.seed * 7.0) * j,
        );
      } else {
        s.light.intensity = 0;
      }
    }
  }
}
