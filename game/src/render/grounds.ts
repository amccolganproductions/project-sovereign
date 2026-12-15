import {
  Color3,
  DirectionalLight,
  DynamicTexture,
  Engine,
  HemisphericLight,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  StandardMaterial,
  Vector3,
  VertexData,
} from '@babylonjs/core';
import { mulberry32 } from '../core/rand';
import type { AtmosState } from './atmosphere';
import { outdoorsOf } from './outdoors';

/**
 * THE CASTLE GROUNDS — the plain outside the walls.
 *
 * Reported from play, and the scope is the user's own words: *"Can the castle
 * grounds look like the sun is shining on them too? It would also be nice to
 * see some more details like walls and some grass and paths and outbuildings
 * and people walking around. Make it blurry though so a player knows it's just
 * ambience."* Followed by the boundary that matters: *"The castle grounds is
 * the plain OUTSIDE the castle boundary, nothing inside the castle."*
 *
 * So this module never draws inside the building's own footprint. Everything
 * here stands on the earth slab beyond it, and everything here is scenery: not
 * pickable, not in the nav graph, not known to the backend, and never a soul
 * you could walk up to and talk to.
 *
 * ## The sun had been taken away from the grounds by accident
 *
 * An interior scene has no directional light at all — deliberate, and the
 * reason is recorded in InteriorTier: the cutaway drops whichever walls face
 * the camera, so a sun casting real shadows would swing them every time the
 * player orbited. But that decision was made about the BUILDING and silently
 * took the grounds with it. The earth outside was lit by the indoor dress,
 * which scales the key to 0.35 because a room is lit by whatever gets in past
 * its walls. A field has no walls over it.
 *
 * So the grounds get their own sun and their own sky fill, aimed at their own
 * meshes through `includedOnlyMeshes` — which is doing two jobs at once. It
 * keeps this sun off the building, and it keeps these two lights out of every
 * other material's FOUR-LIGHT BUDGET. Babylon walks a mesh's lights in scene
 * order and stops at the cap, so two unrestricted scene lights would have
 * silently pushed the window sun off the end of the list, which is exactly the
 * bug the courtyard shafts already caused once.
 *
 * That light runs on the OUTDOOR dress for the hour, the same one the
 * courtyard shafts take, so the plain is as bright as the day actually is.
 *
 * ## The blur was already paid for
 *
 * The interior fog runs from `extent*0.85` to `extent*2.8` and fades to the
 * real daylight horizon, and atmosphere.ts already argues the case: *"We
 * cannot have depth of field… but out-of-focus distance is mostly LOW CONTRAST
 * AND LOW DETAIL, and fog delivers both for nothing."*
 *
 * So the whole layer is DELIBERATELY SITED IN THE FOG BAND — the precinct wall
 * just inside its start, the outbuildings across its middle, the trees and the
 * far hamlet near its end. Nothing out here is ever drawn sharp because
 * nothing out here is ever drawn close. Two cues stack on top, both free:
 *
 *   - **Aerial perspective.** Every instance's colour is lerped toward the
 *     hour's own horizon by its distance, on top of the fog. Falling contrast
 *     is the thing the eye actually reads as "far", and it costs one lerp per
 *     instance per game-minute.
 *   - **Soft silhouettes.** The organic half — trees, bushes, folk — is drawn
 *     as feathered cards, so it has no hard edge to resolve in the first
 *     place. A figure you cannot resolve is a figure you do not try to click.
 *
 * ## Six draws for the whole plain
 *
 * `blink.ts`'s thin-instance recipe throughout: buffers sized once, mips off,
 * `alwaysSelectAsActiveMesh`, nothing pickable. And a `color` buffer beside
 * every `matrix` buffer without exception — a thin-instanced mesh with only
 * matrices can render NOTHING while reporting enabled, visible, active, ready
 * and correctly counted. That cost an hour on the weather and it is one line.
 *
 *   1. `decals`   — grass, trodden paths, ploughed ground
 *   2. `shadows`  — what the castle and everything on the plain throw
 *   3. `walls`    — the precinct wall, its towers, the field walls, barn bodies
 *   4. `roofs`    — gable prisms over the outbuildings
 *   5. `foliage`  — trees and bushes, soft cards
 *   6. `folk`     — people walking, soft cards, the only thing that moves
 *
 * Seeded off the building's own id, so one castle's grounds are its own, are
 * the same every time you walk in, and are stable for the screenshot harness.
 *
 * ## Not every building is a castle
 *
 * All of the above was written for one, and InteriorTier installed it around
 * every building alike — so a roadside camp photographed inside a stone
 * precinct with four corner towers, a service ring and a hamlet. `country`
 * picks the dress: see `GroundsCountry`. The six draws, the fog band, the
 * aerial perspective, the snow, the sun and the caching are common to all of
 * them; what changes is which stages of the plan below run at all.
 */

/**
 * WHAT THE BARE SLAB IS MADE OF.
 *
 * The earth slab was tuned as trampled dirt back when its whole job was to
 * stop the building floating over a black void, and it was never seen from
 * far off because the fog reached it first. A clear day sees for hundreds of
 * units now, and past the decorated ring it photographed as a hard band of
 * burnt brown around the fields.
 *
 * Chasing that outward with more grass quads does not converge — the fog end
 * moves with the camera, so there is always more slab. So the SLAB itself
 * becomes rough grazing: an olive tint through the same dirt texture, which
 * reads as thin turf over earth at distance and still as worn ground where
 * the paths and the castle's approach lie over it.
 *
 * Exported because it has to be applied to the diffuse AND folded into the
 * ambient lift, and those two must agree or the ground changes hue as night
 * falls — which is the note the slab already carried.
 */
export const GROUND_TINT = new Color3(0.66, 0.72, 0.5);

/**
 * WHAT COUNTRY THE BUILDING STANDS IN.
 *
 * Reported from play with a screenshot: the roadside camp — a 16m open-air
 * room pitched beside a highway — came up inside a stone precinct with four
 * squat corner towers, a service ring and a hamlet. Not a bug in any one of
 * those stages: this module was written for a castle and InteriorTier
 * installed it around EVERY building alike, so the castle dress was the only
 * dress there was.
 *
 * So the plan below asks which country it is laying, once, and each stage
 * takes its own share. `'castle'` keeps the original rnd() draw order byte
 * for byte — the other kinds skip whole stages, so their sequences diverge
 * from it by construction, which is harmless because their seeds were never
 * spent on a precinct anyway. InteriorTier no longer lays the castle dress
 * around a standalone building (a toll house or a mine works stood inside a
 * precinct wall with four corner towers); `'road'` is the default, and
 * `'castle'` is kept here, unreached, for a castle stand-in to come back to.
 */
export type GroundsCountry = 'castle' | 'road' | 'village' | 'inn';

/** Where the building stands, and where its doors let out. */
export interface GroundsOpts {
  /** Stable per-building seed (hash of the building id). */
  seed: number;
  /** Plan bounds of the building footprint — the boundary nothing crosses. */
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
  /** Top of the earth slab. */
  y: number;
  /** How tall the building stands above it — it throws the biggest shadow.
   *  0: no building at all, no shadow. */
  buildingH: number;
  /** Plan points on the footprint edge where a way out exists. */
  gates: { x: number; z: number }[];
  /** Meshes the grounds' sun should also light (the earth slab itself). */
  alsoLit?: Mesh[];
  /** The earth slab's own material, so its AMBIENT can leave the indoor dress. */
  groundMat?: StandardMaterial;
  /** Which dress to lay. Defaults to `'road'` — see `GroundsCountry`. */
  country?: GroundsCountry;
}

export interface Grounds {
  /** Re-light and re-tint from the OUTDOOR dress. Call on version change. */
  refresh(sky: AtmosState): void;
  /** How much snow is LYING, 0..1 — see `weather.snowCover`. */
  setSnow(cover: number): void;
  /** Below grade there is no plain to see — a cellar has no country round it. */
  setEnabled(v: boolean): void;
  dispose(): void;
}

// ---------------------------------------------------------------------------
// Textures. All 64², all mips OFF — deliberate, and the reason is in
// floor-black-mips: a long-lived GPU texture with a mip chain and no CPU
// backing store can have its upper mips zeroed by VRAM churn. Nothing here has
// upper mips to lose.
// ---------------------------------------------------------------------------

function painted(
  scene: Scene,
  name: string,
  draw: (d: Uint8ClampedArray, size: number) => void,
): DynamicTexture {
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const size = 64;
  const tex = new DynamicTexture(name, { width: size, height: size }, scene, false);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(size, size);
  draw(img.data, size);
  g.putImageData(img, 0, 0);
  tex.update();
  tex.hasAlpha = true;
  return tex;
}

/** A soft round smudge. Ground decals and cast shadows both wear it. */
function blobTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:blob', (d, size) => {
    const c = (size - 1) / 2;
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const r = Math.hypot(x - c, y - c) / c;
        // Squared falloff with no plateau: a decal with a flat centre and a
        // ring of gradient reads as a decal. This reads as a smudge.
        const a = Math.max(0, 1 - r * r);
        const i = (y * size + x) * 4;
        d[i] = d[i + 1] = d[i + 2] = 255;
        d[i + 3] = Math.round(a * a * 255);
      }
    }
  });
}

/**
 * GRAIN FOR THE GROUND COVER.
 *
 * Reported from play: "the grass texture is weak compared to the dirt
 * outside." Which was exactly right and the cause was structural — the earth
 * slab wears a real procedural dirt texture, while the grass, the tracks and
 * the ploughed strips laid over it were FLAT COLOUR behind a soft alpha mask.
 * So the one surface with no detail on it was the one covering most of the
 * frame, and it read as a smooth painted blob sitting on textured ground.
 *
 * This rides the decal material's EMISSIVE slot while the soft blob keeps the
 * opacity slot — two textures, two different tilings, one draw. Centred near
 * 1.0 because it multiplies a tuned albedo.
 */
function grainTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:grain', (d, size) => {
    const val = (x: number, y: number): number => {
      const h = Math.sin(x * 127.1 + y * 311.7) * 43758.5453;
      return h - Math.floor(h);
    };
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        // Two octaves: clumps of growth, and the blades inside them. Wrapped
        // on `size` so the tiling never shows a seam.
        const a = val(Math.floor(x / 8) % (size / 8), Math.floor(y / 8) % (size / 8));
        const b = val(Math.floor(x / 2) % (size / 2), Math.floor(y / 2) % (size / 2));
        const v = 0.80 + a * 0.26 + b * 0.14;
        const i = (y * size + x) * 4;
        d[i] = d[i + 1] = d[i + 2] = Math.round(Math.min(1, v) * 255);
        d[i + 3] = 255;
      }
    }
  });
}

/**
 * A tree: a soft canopy over a soft trunk, as an alpha mask rather than a
 * silhouette with detail — because at forty metres through half a fog band a
 * tree IS a soft dark mass, and pretending otherwise is what makes background
 * geometry read as foreground geometry somebody forgot to finish.
 */
function treeTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:tree', (d, size) => {
    const cx = (size - 1) / 2;
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const v = 1 - y / (size - 1); // 0 at the base, 1 at the crown
        const u = (x - cx) / cx;
        // A SOLID CANOPY WITH A SOFT RIM, not a gaussian. The first mask was
        // `(1-er^2)^2`, which is falloff nearly all the way to the middle: it
        // dumped 94 trees on the plain as translucent pale-green smears you
        // could see the grass through. The x2.8 is what buys a body — the
        // shape is opaque to about two thirds of its radius and feathers over
        // the last third, which is soft enough for background and solid
        // enough to be a tree.
        const er = Math.hypot(u / 0.88, (v - 0.63) / 0.37);
        let a = Math.min(1, Math.max(0, (1 - er) * 2.8));
        if (v < 0.66) {
          const t = Math.min(1, Math.max(0, (1 - Math.abs(u) / 0.1) * 2.2));
          // Fade into the ground rather than ending on a cut line.
          a = Math.max(a, t * Math.min(1, v * 12));
        }
        const i = (y * size + x) * 4;
        d[i] = d[i + 1] = d[i + 2] = 255;
        d[i + 3] = Math.round(Math.min(1, a) * 255);
      }
    }
  });
}

/**
 * A person, at the size a person is out here: a few pixels of dark wool with a
 * paler smudge on top. No face, no limbs, no gait — and that is the point.
 */
function folkTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:folk', (d, size) => {
    const cx = (size - 1) / 2;
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const v = 1 - y / (size - 1);
        const u = (x - cx) / cx;
        // A tapered column, wider at the hem than at the shoulder — solid,
        // for the same reason as the canopy above.
        const halfW = 0.26 + 0.16 * Math.max(0, 0.6 - v);
        let a = Math.min(1, Math.max(0, (1 - Math.abs(u) / halfW) * 3));
        a *= Math.min(1, v * 10) * Math.min(1, (0.82 - v) * 9);
        const hr = Math.hypot(u / 0.17, (v - 0.89) / 0.1);
        a = Math.max(a, Math.min(1, Math.max(0, (1 - hr) * 3)));
        const i = (y * size + x) * 4;
        d[i] = d[i + 1] = d[i + 2] = 255;
        d[i + 3] = Math.round(Math.min(1, a) * 240);
      }
    }
  });
}

/**
 * MASONRY, and the reason the built things needed any texture at all: flat
 * colour on a box reads as an untextured placeholder no matter how well the
 * colour is chosen, and the report was blunt about it — "all those buildings
 * could do with your same texture treatment."
 *
 * Deliberately LOW FREQUENCY. These are 40-90m away with no mip chain (the
 * floor-black-mips rule: a long-lived GPU texture with mips and no CPU
 * backing store can have its upper mips zeroed), and a high-frequency pattern
 * with no mips crawls. Soft courses alias almost not at all, and soft is what
 * background wants anyway.
 *
 * Centred near 1.0 because it MULTIPLIES the per-instance albedo — a texture
 * averaging 0.7 would quietly darken every tuned colour by a third.
 */
function masonryTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:masonry', (d, size) => {
    for (let y = 0; y < size; y++) {
      // Eight courses, mortar soft rather than drawn.
      const course = Math.floor((y / size) * 8);
      const inCourse = ((y / size) * 8) % 1;
      const mortar = 1 - 0.16 * Math.exp(-Math.pow((inCourse - 0.5) * 5.5, 2));
      for (let x = 0; x < size; x++) {
        // Blocks offset every other course, value jittered per block.
        const shift = course % 2 === 0 ? 0 : 0.5;
        const block = Math.floor((x / size) * 4 + shift);
        const h = Math.sin(block * 12.9898 + course * 78.233) * 43758.5453;
        const jitter = 0.9 + (h - Math.floor(h)) * 0.2;
        const v = Math.max(0, Math.min(1.4, mortar * jitter));
        const i = (y * size + x) * 4;
        d[i] = d[i + 1] = d[i + 2] = Math.round(Math.min(1, v) * 255);
        d[i + 3] = 255;
      }
    }
  });
}

/** Thatch and tile both read as combed streaks down the slope at this range. */
function roofTexture(scene: Scene): DynamicTexture {
  return painted(scene, 'tex:grounds:roof', (d, size) => {
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const h = Math.sin(x * 12.9898 + Math.floor(y / 9) * 4.1414) * 43758.5453;
        const streak = 0.88 + (h - Math.floor(h)) * 0.24;
        // A soft line every ninth row: courses of thatch, or a tile lap.
        const lap = 1 - 0.12 * Math.exp(-Math.pow(((y % 9) - 4) * 0.9, 2));
        const i = (y * size + x) * 4;
        const v = Math.min(1, streak * lap);
        d[i] = d[i + 1] = d[i + 2] = Math.round(v * 255);
        d[i + 3] = 255;
      }
    }
  });
}

/**
 * A gable prism: two slopes and two ends, ridge along local X, sitting in the
 * unit cube's upper half so the mesh origin IS the eave line.
 *
 * Its own mesh rather than a scaled box, because a roof that is a box is the
 * loudest single tell that a building is a placeholder — and because two
 * slopes at different angles to the sun is most of what makes an outbuilding
 * read as lit at all.
 */
function gableMesh(scene: Scene): Mesh {
  const m = new Mesh('grounds:roof', scene);
  const vd = new VertexData();
  vd.positions = [
    // eaves
    -0.5, 0, -0.5, 0.5, 0, -0.5, 0.5, 0, 0.5, -0.5, 0, 0.5,
    // ridge
    -0.5, 1, 0, 0.5, 1, 0,
  ];
  vd.indices = [
    0, 1, 5, 0, 5, 4, // north slope
    3, 4, 5, 3, 5, 2, // south slope
    0, 4, 3, // west gable
    1, 2, 5, // east gable
  ];
  const normals: number[] = [];
  VertexData.ComputeNormals(vd.positions, vd.indices, normals);
  vd.normals = normals;
  vd.applyToMesh(m, false);
  return m;
}

// ---------------------------------------------------------------------------
// The plan, laid out once in plan coordinates before anything is built.
// ---------------------------------------------------------------------------

interface Solid {
  x: number;
  z: number;
  w: number;
  d: number;
  h: number;
  yaw: number;
  col: Color3;
  /** How dark a shadow it throws on the plain. 0 = none. */
  cast: number;
}

interface Roof {
  x: number;
  z: number;
  w: number;
  d: number;
  h: number;
  /** Eave height above the ground — the body it covers. */
  base: number;
  yaw: number;
  col: Color3;
}

interface Card {
  x: number;
  z: number;
  w: number;
  h: number;
  col: Color3;
  cast: number;
}

interface Decal {
  x: number;
  z: number;
  r: number;
  col: Color3;
  strength: number;
}

interface Walker {
  /** The line they pace, in plan coordinates. */
  path: { x: number; z: number }[];
  /** Total length of that line, precomputed — it never changes. */
  span: number;
  t: number;
  speed: number;
  dir: number;
  col: Color3;
  h: number;
}

const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const lerpC = (a: Color3, b: Color3, t: number) =>
  new Color3(lerp(a.r, b.r, t), lerp(a.g, b.g, t), lerp(a.b, b.b, t));

/** Muted on purpose — this is background, and background that competes loses. */
const STONE = [new Color3(0.42, 0.40, 0.37), new Color3(0.37, 0.355, 0.325)];
const LIMEWASH = new Color3(0.47, 0.44, 0.385);
const TIMBER = new Color3(0.30, 0.245, 0.19);
const THATCH = new Color3(0.40, 0.335, 0.205);
const TILE = new Color3(0.28, 0.20, 0.17);
const GRASS = [
  new Color3(0.34, 0.46, 0.20),
  new Color3(0.40, 0.52, 0.24),
  new Color3(0.28, 0.40, 0.17),
];
const PLOUGH = new Color3(0.32, 0.26, 0.19);
const TRODDEN = new Color3(0.56, 0.49, 0.38);
/** What the slab underneath is: a faint decal fades TOWARD this, not to black. */
const BARE = new Color3(0.30, 0.25, 0.20);
const CANOPY = [new Color3(0.19, 0.26, 0.12), new Color3(0.23, 0.30, 0.145)];
/** Bare winter wood (#4a4238): canopies lose their green and read as dark grey-brown
 *  sticks when snow lies (playtest 2026-09-17). */
const BARE_WOOD = Color3.FromHexString('#4a4238');
/** Lying snow. Not pure white: snow takes the sky's colour, which is why it
 *  goes blue in shadow, and a pure-white field reads as a hole in the frame. */
const SNOW = new Color3(0.90, 0.92, 0.95);
const WOOL = [
  new Color3(0.24, 0.21, 0.19),
  new Color3(0.3, 0.26, 0.21),
  new Color3(0.2, 0.2, 0.24),
  new Color3(0.34, 0.28, 0.22),
];

/**
 * WHAT THE GROUND IS PAINTED WITH: the castle's own colours above, the very
 * constants, so every country draws exactly what it always drew.
 */
interface Pal {
  ground: readonly Color3[];
  plough: Color3;
  bare: Color3;
  path: Color3;
  /** The earth slab's tint (GROUND_TINT for the castle's turf). */
  tint: Color3;
  canopy: readonly Color3[];
  /** Keeps its needles under snow. */
  evergreen: boolean;
}

const CASTLE_PAL: Pal = {
  ground: GRASS,
  plough: PLOUGH,
  bare: BARE,
  path: TRODDEN,
  tint: GROUND_TINT,
  canopy: CANOPY,
  evergreen: false,
};

class Rig implements Grounds {
  // --- the plan -------------------------------------------------------------
  private readonly solids: Solid[] = [];
  private readonly roofs: Roof[] = [];
  private readonly foliage: Card[] = [];
  private readonly decals: Decal[] = [];
  private readonly walkers: Walker[] = [];
  /** Aerial perspective: how deep into the haze each instance sits, 0..1. */
  private readonly solidHaze: number[] = [];
  private readonly roofHaze: number[] = [];
  private readonly foliageHaze: number[] = [];
  private readonly decalHaze: number[] = [];
  private readonly folkHaze: number[] = [];

  // --- the draws ------------------------------------------------------------
  private readonly decalMesh: Mesh;
  private readonly shadowMesh: Mesh;
  private readonly wallMesh: Mesh;
  private readonly roofMesh: Mesh;
  private readonly foliageMesh: Mesh;
  private readonly folkMesh: Mesh;
  private readonly decalMat: StandardMaterial;
  private readonly shadowMat: StandardMaterial;
  private readonly builtMat: StandardMaterial;
  private readonly roofMat: StandardMaterial;
  private readonly foliageMat: StandardMaterial;
  private readonly folkMat: StandardMaterial;
  private readonly sun: DirectionalLight;
  private readonly sky: HemisphericLight;
  /** Hands the scene's out of doors back (render/outdoors.ts). */
  private readonly releaseOutdoors: () => void;
  /** What the ground is painted with: the castle's turf, or a biome's. */
  private readonly pal: Pal;

  // --- buffers --------------------------------------------------------------
  private readonly decalCol: Float32Array;
  private readonly shadowBuf: Float32Array;
  private readonly shadowCol: Float32Array;
  private readonly wallCol: Float32Array;
  private readonly roofCol: Float32Array;
  private readonly foliageBuf: Float32Array;
  private readonly foliageCol: Float32Array;
  private readonly folkBuf: Float32Array;
  private readonly folkCol: Float32Array;

  private readonly cx: number;
  private readonly cz: number;
  private readonly tick: () => void;
  private enabled = true;
  private daylight = 1;
  /** Lying snow, 0..1. Not falling snow — see `weather.snowCover`. */
  private snow = 0;
  private last: AtmosState | null = null;
  /** Scratch for the earth's ambient — one allocation, not one per minute. */
  private readonly groundLift = new Color3(1, 1, 1);

  constructor(
    private readonly scene: Scene,
    private readonly o: GroundsOpts,
  ) {
    const rnd = mulberry32(o.seed);
    const cx = (o.minX + o.maxX) / 2;
    const cz = (o.minZ + o.maxZ) / 2;
    const hw = (o.maxX - o.minX) / 2;
    const hd = (o.maxZ - o.minZ) / 2;
    const ext = Math.max(hw, hd) * 2;
    this.cx = cx;
    this.cz = cz;

    // THE FOG BAND IS THE COMPOSITION. Interior fog starts at ext*0.85 and is
    // total at ext*2.8, so these radii are "just becoming hazy", "half hazy"
    // and "nearly gone" — the depth ladder, and it scales with the building
    // for free. A cottage and a quadrangle both get it.
    // MEASURED, not guessed. The interior rig sits at radius ~54 over a 40m
    // castle with fog running 34..112, so ground on the far side of the
    // building is already at camera distance ~70 and ground 60m out is past
    // fogEnd entirely. The first build put the treeline at 2.2x the extent
    // and it rendered NOTHING you could see: 84 trees, all correct, all
    // beyond the fog. The readable annulus is roughly 0.5x to 1.45x the
    // extent from the centre, and everything now lives in it.
    const pad = Math.min(16, Math.max(8, ext * 0.22));
    const px = hw + pad; // precinct wall, plan half-width
    const pz = hd + pad;
    const far = Math.max(44, ext * 1.45); // the edge of everything
    const country: GroundsCountry = o.country ?? 'road';
    const pal = CASTLE_PAL;
    this.pal = pal;
    /** An inn's forecourt: a low fence round a modest padded rectangle. */
    const yx = hw + pad * 0.95;
    const yz = hd + pad * 0.95;

    // --- the ways out ------------------------------------------------------
    // A path leaves each door, crosses the precinct wall through a gap, and
    // runs off into the fog. Everything else is laid out around them, because
    // a plain with buildings and no roads reads as scattered furniture.
    const paths: { x: number; z: number }[][] = [];
    const gateGaps: { x: number; z: number }[] = [];

    // THE ROAD THAT PASSES, and why it is not a road that LEAVES.
    //
    // Every track here used to start at a door and run out into the fog,
    // which is the right shape for a castle and the wrong one for everything
    // on a highway. A roadside camp is not a precinct with an approach: the
    // road was there first and the tents were pitched beside it, so a track
    // that began at the camp's edge read as a drive up to a house that is not
    // there. The same is true of an inn, which stands ON the road, and of a
    // house in a village, which has one going past its door as well as out of
    // it.
    //
    // So the passing road crosses the whole plain, offset to one side so it
    // clears the footprint, and goes in FIRST — it is `paths[0]`, which is
    // the line the hamlet strings itself along.
    if (country !== 'castle') {
      const bearing = rnd() * Math.PI * 2;
      const dirX = Math.cos(bearing);
      const dirZ = Math.sin(bearing);
      // Clear of the building, and clear of an inn's yard fence as well —
      // a road through the forecourt is not a road past the inn.
      const clear =
        (country === 'inn' ? Math.max(yx, yz) + pad * 0.5 : Math.max(hw, hd) + pad * 0.8) *
        (rnd() < 0.5 ? -1 : 1);
      const ox = -dirZ * clear;
      const oz = dirX * clear;
      const pts: { x: number; z: number }[] = [];
      // Wandering, for the same reason the gate roads wander: a ruler-straight
      // track across open country is the tell that a computer laid it.
      let wander = 0;
      const step = Math.max(7, ext * 0.22);
      for (let t = -far; t <= far; t += step) {
        wander += (rnd() - 0.5) * ext * 0.12;
        pts.push({
          x: cx + ox + dirX * t - dirZ * wander,
          z: cz + oz + dirZ * t + dirX * wander,
        });
      }
      if (pts.length > 1) paths.push(pts);
    }

    // The roads out of the doors. A camp has no doors and no drive — its
    // `gates` fallback would otherwise plant a track on the footprint edge
    // and run it straight out through the tents.
    if (country !== 'road') {
      const gates = (o.gates.length > 0 ? o.gates : [{ x: cx, z: o.maxZ }]).slice(0, 3);
      for (const g of gates) {
        let dx = g.x - cx;
        let dz = g.z - cz;
        const l = Math.hypot(dx, dz) || 1;
        dx /= l;
        dz /= l;
        const pts: { x: number; z: number }[] = [{ x: g.x, z: g.z }];
        // Where it crosses the precinct rectangle — that is the gate gap.
        const tGate = Math.min(
          Math.abs(dx) > 1e-3 ? px / Math.abs(dx) : Infinity,
          Math.abs(dz) > 1e-3 ? pz / Math.abs(dz) : Infinity,
        );
        const gate = { x: cx + dx * tGate, z: cz + dz * tGate };
        gateGaps.push(gate);
        pts.push(gate);
        // And on out, wandering: a ruler-straight track across open country is
        // the tell that a computer laid it.
        let wander = 0;
        for (let t = tGate + 6; t < far; t += Math.max(7, ext * 0.22)) {
          wander += (rnd() - 0.5) * ext * 0.18;
          pts.push({ x: cx + dx * t - dz * wander, z: cz + dz * t + dx * wander });
        }
        paths.push(pts);
      }
    }

    const nearPath = (x: number, z: number, within: number): boolean => {
      for (const p of paths) {
        for (let i = 1; i < p.length; i++) {
          const ax = p[i - 1].x;
          const az = p[i - 1].z;
          const vx = p[i].x - ax;
          const vz = p[i].z - az;
          const len2 = vx * vx + vz * vz || 1;
          const t = Math.max(0, Math.min(1, ((x - ax) * vx + (z - az) * vz) / len2));
          if (Math.hypot(x - (ax + vx * t), z - (az + vz * t)) < within) return true;
        }
      }
      return false;
    };

    /** Inside the castle's own boundary — the one place nothing may stand. */
    const inside = (x: number, z: number, margin: number): boolean =>
      x > o.minX - margin && x < o.maxX + margin && z > o.minZ - margin && z < o.maxZ + margin;

    // --- the precinct wall -------------------------------------------------
    // The strongest single line on the plain: it says where the grounds begin
    // and gives the paths somewhere to go through.
    //
    // A CASTLE ONLY. This wall and its towers are the castle dress, and the
    // whole of the reported bug: a camp, an inn and a village house have no
    // precinct, and a ring of masonry round any of them says "castle" louder
    // than anything inside the footprint can say otherwise.
    const wallH = Math.min(3.4, Math.max(2.2, ext * 0.075));
    const runs: [number, number, number, number][] =
      country !== 'castle'
        ? []
        : [
            [cx - px, cz - pz, cx + px, cz - pz],
            [cx + px, cz - pz, cx + px, cz + pz],
            [cx + px, cz + pz, cx - px, cz + pz],
            [cx - px, cz + pz, cx - px, cz - pz],
          ];
    for (const [ax, az, bx, bz] of runs) {
      const len = Math.hypot(bx - ax, bz - az);
      const yaw = Math.atan2(bx - ax, bz - az);
      const n = Math.max(1, Math.round(len / 5));
      for (let i = 0; i < n; i++) {
        const t = (i + 0.5) / n;
        const x = lerp(ax, bx, t);
        const z = lerp(az, bz, t);
        // The gate gaps. A wall with no way through it, and a path that stops
        // dead against it, is worse than no wall.
        if (gateGaps.some((g) => Math.hypot(g.x - x, g.z - z) < 4.5)) continue;
        this.solids.push({
          x,
          z,
          // RotationYawPitchRoll(yaw) maps local +Z to (sin yaw, cos yaw), so
          // the RUN goes in the box's depth and the thickness in its width.
          // Getting this backwards laid every segment across its own wall and
          // the precinct came out as a ring of standing fins — which is
          // exactly what the first screenshot showed.
          //
          // AND THE THICKNESS ALTERNATES. Segments overlap along the run so
          // no float error can open a hairline gap — but two neighbours at
          // the SAME thickness on the SAME centre line have exactly coplanar
          // side faces over that overlap, which is a z-fight, and it was
          // photographed as a speckled seam up the wall. Four centimetres of
          // difference costs nothing and no two adjacent faces can ever be
          // coplanar again. (Same class as the door-frame tear: arithmetic,
          // not precision — judge it by the numbers, never by eye.)
          w: i % 2 === 0 ? 0.90 : 0.86,
          d: len / n + 0.12,
          // Ragged along its length: a perfectly level wall top is a fence.
          h: wallH * (0.9 + rnd() * 0.2),
          yaw,
          // Jittered per segment, not alternating between two greys. Strict
          // alternation reads as prefabricated PANELS bolted together — which
          // is exactly what it looked like up close — where a small random
          // spread reads as stone that came out of the ground.
          col: STONE[0].scale(0.94 + rnd() * 0.12),
          cast: 0.34,
        });
      }
    }
    // Corner towers — squat, and the only vertical accent out here.
    if (country === 'castle') {
      for (const [sx, sz] of [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ] as const) {
        this.solids.push({
          x: cx + px * sx,
          z: cz + pz * sz,
          w: 3.4,
          d: 3.4,
          h: wallH * 1.55,
          yaw: 0,
          col: STONE[0],
          cast: 0.46,
        });
      }
    }


    // --- field walls -------------------------------------------------------
    // Drystone divisions out on the plain: low, long, roughly axis-aligned.
    // Enclosure is what makes open ground read as farmed country rather than
    // as a lawn somebody forgot to put anything on.
    //
    // Thinned on the open road. A camp is pitched where the country is still
    // unenclosed — that is why there was room to pitch it — so it gets two
    // divisions away in the distance and no more; a full seven around a
    // sixteen-metre clearing reads as a smallholding rather than a wayside.
    const nFieldWalls = country === 'road' ? 2 : country === 'inn' ? 4 : 7;
    for (let f = 0; f < nFieldWalls; f++) {
      const along = rnd() < 0.5;
      const off = (rnd() * 2 - 1) * far * 0.8;
      const a = px + 8 + rnd() * Math.max(4, far - px - 14);
      const side = rnd() < 0.5 ? -1 : 1;
      const len = far * (0.35 + rnd() * 0.5);
      const n = Math.max(2, Math.round(len / 6));
      for (let i = 0; i < n; i++) {
        const t = -len / 2 + (len * (i + 0.5)) / n;
        const x = along ? cx + off + t : cx + a * side;
        const z = along ? cz + a * side : cz + off + t;
        if (inside(x, z, 6) || Math.hypot(x - cx, z - cz) > far) continue;
        if (Math.abs(x - cx) < px + 3 && Math.abs(z - cz) < pz + 3) continue;
        if (nearPath(x, z, 3.5)) continue;
        this.solids.push({
          x,
          z,
          w: along ? len / n + 0.2 : 0.5,
          d: along ? 0.5 : len / n + 0.2,
          h: 0.9 + rnd() * 0.4,
          yaw: 0,
          // Darker than the precinct wall on purpose. This one is LOW, so
          // an oblique camera sees almost nothing but its sun-struck top
          // face — at the same albedo it read as a line of chalk across the
          // fields and pulled the eye straight off the castle.
          col: lerpC(STONE[1], GRASS[2], 0.34).scale(0.8),
          cast: 0.18,
        });
      }
    }

    // --- outbuildings ------------------------------------------------------
    // Two rings: the castle's own service buildings just outside its wall (a
    // barn, stables, a smithy), and a hamlet strung along the main road
    // further out. Both sited off the paths but facing them.
    /**
     * Does a footprint of radius `rad` foul anything already standing?
     *
     * Reported from play with a photograph: an outbuilding half inside the
     * precinct wall, roof shearing through the masonry. Placement checked the
     * castle and the paths and nothing else — and by the time buildings are
     * sited, `solids` already holds every wall segment, every tower and every
     * field wall, so ONE radius test against that list covers all of them and
     * cannot go stale when something new is added to it.
     */
    const foulsSomething = (x: number, z: number, rad: number): boolean => {
      for (const b of this.solids) {
        const br = Math.max(b.w, b.d) * 0.5;
        if (Math.hypot(b.x - x, b.z - z) < rad + br + 1.2) return true;
      }
      return false;
    };

    const placeBuilding = (x: number, z: number, scale: number): boolean => {
      const w = (2.8 + rnd() * 2.8) * scale;
      const d = (2.6 + rnd() * 2.2) * scale;
      const h = (2.0 + rnd() * 1.2) * scale;
      const yaw = Math.round(rnd() * 4) * (Math.PI / 2) + (rnd() - 0.5) * 0.35;
      if (foulsSomething(x, z, Math.hypot(w, d) * 0.5)) return false;
      const r = rnd();
      this.solids.push({
        x,
        z,
        w,
        d,
        h,
        yaw,
        col: r < 0.22 ? LIMEWASH : r < 0.62 ? TIMBER : STONE[1],
        cast: 0.46,
      });
      this.roofs.push({
        x,
        z,
        w: w * 1.12,
        d: d * 1.12,
        h: h * (0.55 + rnd() * 0.3),
        base: h,
        yaw,
        col: rnd() < 0.6 ? THATCH : TILE,
      });
      return true;
    };
    // THE NEAR RING, and what each country puts in it.
    //
    // A castle's is its own service buildings standing off beyond its wall. A
    // village house has NEIGHBOURS instead — more of them, crowding much
    // closer, which is the whole difference between a house in a settlement
    // and a house alone in a field. An inn has a stable and a barn inside its
    // yard fence, so that ring is tighter again and its keep-out margin off
    // the footprint has to shrink with it or nothing ever lands.
    //
    // A camp has NONE. A roadside camp with a smithy and a byre beside it is
    // a farm, and the whole report was that the camp looked like somewhere
    // else. Same numbers as before for 'castle', so its draws are unchanged.
    const near =
      country === 'village'
        ? { n: 10, rMin: px + 2, rSpan: Math.max(6, far * 0.34), scale: 0.9, margin: 5, clear: 4 }
        : country === 'inn'
          ? {
              n: 2,
              rMin: Math.max(hw, hd) + 4.5,
              rSpan: pad * 0.55,
              scale: 0.75,
              margin: 4,
              clear: 3.5,
            }
          : country === 'road'
            ? { n: 0, rMin: px + 4, rSpan: 1, scale: 1, margin: 8, clear: 5 }
            : { n: 6, rMin: px + 4, rSpan: Math.max(6, far - px - 8), scale: 1, margin: 8, clear: 5 };
    for (let i = 0; i < near.n; i++) {
      for (let tries = 0; tries < 12; tries++) {
        const a = rnd() * Math.PI * 2;
        const r = near.rMin + rnd() * near.rSpan;
        const x = cx + Math.cos(a) * r;
        const z = cz + Math.sin(a) * r;
        if (inside(x, z, near.margin) || nearPath(x, z, near.clear)) continue;
        if (Math.hypot(x - cx, z - cz) > far * 0.92) continue;
        if (placeBuilding(x, z, near.scale)) break;
      }
    }
    // The hamlet: clustered on one road, which is what a hamlet is. For
    // everything but the castle `paths[0]` is the road that PASSES, so these
    // string themselves along it rather than along a drive — which is what
    // puts houses beside an inn and neighbours down a village street. A camp
    // gets none: the nearest roof is the point of camping.
    const nHamlet = country === 'road' ? 0 : country === 'inn' ? 3 : 5;
    if (paths.length > 0) {
      const road = paths[0];
      const anchor = road[Math.max(1, Math.floor(road.length * 0.5))];
      for (let i = 0; i < nHamlet; i++) {
        const x = anchor.x + (rnd() * 2 - 1) * ext * 0.3;
        const z = anchor.z + (rnd() * 2 - 1) * ext * 0.3;
        if (inside(x, z, 8) || nearPath(x, z, 4)) continue;
        placeBuilding(x, z, 0.85);
      }
    }

    // --- the inn's yard ----------------------------------------------------
    // A forecourt, not a precinct: low enough to see over and to see INTO,
    // which is the whole difference between an inn and a castle. It stands
    // where carts and horses stand, so it is open where the road reaches it —
    // a yard you cannot get a horse into is a pen. Same gap rule the
    // precinct's gate gaps follow, taken off the road that passes rather than
    // off a door.
    //
    // LAID LAST, after the stable and the barn, and that ordering is the
    // point: `foulsSomething` reads `this.solids`, so a fence run put down
    // first would have been something the outbuilding placer had to dodge in
    // a band only a few metres wide, and two barns would simply never have
    // landed. This way the yard is drawn round whatever already stands there
    // and a barn that sits on the line becomes part of the boundary, which is
    // what a farm yard actually looks like.
    if (country === 'inn') {
      // Only against what was ALREADY standing. `foulsSomething` reads the
      // live list, and the fence pushes into it as it goes — so a segment
      // would find its own neighbour four metres away and stand down, and
      // every run after its first segment would have been skipped. The count
      // is taken before a single one is laid.
      const standing = this.solids.length;
      const foulsYard = (x: number, z: number, rad: number): boolean => {
        for (let k = 0; k < standing; k++) {
          const b = this.solids[k];
          const br = Math.max(b.w, b.d) * 0.5;
          if (Math.hypot(b.x - x, b.z - z) < rad + br) return true;
        }
        return false;
      };
      const yardRuns: [number, number, number, number][] = [
        [cx - yx, cz - yz, cx + yx, cz - yz],
        [cx + yx, cz - yz, cx + yx, cz + yz],
        [cx + yx, cz + yz, cx - yx, cz + yz],
        [cx - yx, cz + yz, cx - yx, cz - yz],
      ];
      for (const [ax, az, bx, bz] of yardRuns) {
        const len = Math.hypot(bx - ax, bz - az);
        const yaw = Math.atan2(bx - ax, bz - az);
        const n = Math.max(1, Math.round(len / 5));
        for (let i = 0; i < n; i++) {
          const t = (i + 0.5) / n;
          const x = lerp(ax, bx, t);
          const z = lerp(az, bz, t);
          if (nearPath(x, z, 5.5)) continue;
          if (foulsYard(x, z, (len / n) * 0.45)) continue;
          this.solids.push({
            x,
            z,
            // The RUN goes in the box's depth and the thickness in its width —
            // getting this backwards lays every segment across its own wall
            // and the ring comes out as standing fins. And the thickness
            // ALTERNATES for the same reason the precinct's does: two
            // neighbours at one thickness on one centre line have exactly
            // coplanar side faces over their overlap, which z-fights.
            w: i % 2 === 0 ? 0.56 : 0.52,
            d: len / n + 0.12,
            h: 1.0 + rnd() * 0.35,
            yaw,
            // The field-wall colour, and for the field wall's reason: this is
            // LOW, so an oblique camera sees mostly its sun-struck top face,
            // and at the precinct wall's albedo it reads as a line of chalk.
            col: lerpC(STONE[1], GRASS[2], 0.34).scale(0.84),
            cast: 0.2,
          });
        }
      }
    }

    // --- trees and bushes --------------------------------------------------
    // Weighted outward: a castle keeps its field of fire clear, and the woods
    // start where the fog does.
    //
    // A ROADSIDE DOES THE OPPOSITE. Nobody cleared a field of fire around a
    // camp, so the treeline comes in almost to the fire and there is scrub
    // between — that closeness is most of what says "we stopped in open
    // country" rather than "we are standing in the middle of somebody's
    // demesne". A village goes the other way again: the ground round a
    // settlement is worked, so the trees thin out and the houses take their
    // place.
    const wood =
      country === 'road'
        ? {
            n: 165,
            rMin: Math.max(hw, hd) + 3,
            rSpan: Math.max(8, far - Math.max(hw, hd) - 3),
            bush: 0.46,
          }
        : country === 'village'
          ? { n: 70, rMin: px + 3, rSpan: Math.max(8, far - px), bush: 0.34 }
          : { n: 110, rMin: px + 3, rSpan: Math.max(8, far - px), bush: 0.34 };
    for (let i = 0; i < wood.n; i++) {
      const a = rnd() * Math.PI * 2;
      const r = wood.rMin + rnd() * wood.rSpan;
      const x = cx + Math.cos(a) * r;
      const z = cz + Math.sin(a) * r;
      if (inside(x, z, 5) || Math.hypot(x - cx, z - cz) > far) continue;
      if (nearPath(x, z, 3.2)) continue;
      const bush = rnd() < wood.bush;
      const h = bush ? 1.1 + rnd() * 1.0 : 4.2 + rnd() * 3.4;
      this.foliage.push({
        x,
        z,
        w: h * (bush ? 1.4 : 0.95),
        h,
        col: lerpC(pal.canopy[i & 1], pal.ground[0], bush ? 0.35 : rnd() * 0.25),
        cast: bush ? 0.14 : 0.3,
      });
    }

    // --- the camp's own ground ---------------------------------------------
    // WORN BARE, AND WORN BARE WITH NO EDGE.
    //
    // Reported from play with a screenshot of the roadside halt (2026-09-17):
    // "a big old square on the floor indicating the boundary. It's not so
    // elegant." The camp's interior floor is a sixteen-metre polygon of dirt
    // tiles and it stopped dead on four straight lines where the grass began —
    // a paved plaza pitched in a meadow. That floor draws nothing now (see the
    // camp branch of the floor groups in `tiers/InteriorTier.ts`), so the earth
    // the company actually treads has to be laid HERE, where the only
    // ground-marking tool there is is a soft round smudge that fades out to
    // nothing on every side.
    //
    // One big patch over the fire and a scatter of smaller scuffs around it,
    // overlapping: bare in the middle, ragged at the rim, no straight line
    // anywhere in it. They go in FIRST so the grass below is laid OVER their
    // outside — the worn ground feathers into the field rather than ending at
    // it — and so nothing already in `decals` changes position in the buffer.
    //
    // ROAD ONLY, and not a single rnd() draw on any other country's path: the
    // castle's whole dress is pulled from this one seeded stream, so an extra
    // draw here would reshuffle every tree, wall and walker on it.
    if (country === 'road') {
      const half = Math.max(hw, hd);
      this.decals.push({
        x: cx + (rnd() - 0.5) * half * 0.12,
        z: cz + (rnd() - 0.5) * half * 0.12,
        r: half * (0.42 + rnd() * 0.08),
        col: TRODDEN,
        strength: 0.78,
      });
      const nScuff = 8 + Math.floor(rnd() * 5);
      for (let i = 0; i < nScuff; i++) {
        const a = rnd() * Math.PI * 2;
        // sqrt of the roll, so the scuffs sit evenly over the disc instead of
        // crowding the fire — an even spread in `r` alone clumps at the middle.
        const rr = Math.sqrt(rnd()) * half * 0.7;
        this.decals.push({
          x: cx + Math.cos(a) * rr,
          z: cz + Math.sin(a) * rr,
          r: half * (0.16 + rnd() * 0.16),
          col: TRODDEN,
          strength: 0.5 + rnd() * 0.28,
        });
      }
    }

    // --- the ground itself -------------------------------------------------
    // Grass wherever the castle has not trampled, ploughed strips out past the
    // field walls, trodden earth over every path.
    for (let i = 0; i < 420; i++) {
      const a = rnd() * Math.PI * 2;
      const r = Math.pow(rnd(), 0.75) * far;
      const x = cx + Math.cos(a) * r;
      const z = cz + Math.sin(a) * r;
      if (inside(x, z, 1.5)) continue;
      if (nearPath(x, z, 2.6)) continue;
      // Only a castle HAS an inside — the bare, worked ground between the
      // building and its precinct wall. Where there is no wall there is no
      // such band, and holding one anyway laid a ring of thin weedy earth
      // round a camp for a boundary that is not drawn.
      const out = country !== 'castle' || Math.abs(x - cx) > px || Math.abs(z - cz) > pz;
      // Inside the precinct the ground is worked bare, so only sparse weeds.
      if (!out && rnd() < 0.72) continue;
      const ploughed = out && r > px + far * 0.28 && rnd() < 0.3;
      this.decals.push({
        x,
        z,
        r: (out ? 8.5 : 2.6) * (0.6 + rnd() * 0.9),
        col: ploughed ? pal.plough : pal.ground[i % 3],
        strength: ploughed ? 0.75 : out ? 0.95 : 0.5,
      });
    }
    // THE OUTER PASTURE, and the reason it exists.
    //
    // The detail ring stops at `far` and the earth slab runs on for hundreds
    // of units past it. That was invisible while the fog was thick — the
    // boundary sat well inside the haze — but a clear day now sees straight
    // through to it, and it photographed as a hard band of dark bare dirt
    // ringing the fields. Few, huge, soft patches: 70 quads cover four times
    // the radius the close detail does, in the same draw, and by the time
    // they are that far out nothing but their colour survives anyway.
    // Out past `fogEnd`, deliberately. A clear day's band runs to about 8x the
    // building's extent, and pasture that stopped short of it just moved the
    // hard brown ring further away instead of removing it.
    for (let i = 0; i < 96; i++) {
      const a = rnd() * Math.PI * 2;
      const r = far + Math.pow(rnd(), 0.7) * far * 5.2;
      const x = cx + Math.cos(a) * r;
      const z = cz + Math.sin(a) * r;
      this.decals.push({
        x,
        z,
        r: 22 + rnd() * 34,
        col: pal.ground[i % 3],
        strength: 0.92,
      });
    }
    for (const p of paths) {
      for (let i = 1; i < p.length; i++) {
        const seg = Math.hypot(p[i].x - p[i - 1].x, p[i].z - p[i - 1].z);
        const steps = Math.max(1, Math.round(seg / 2.4));
        for (let s = 0; s < steps; s++) {
          const t = (s + 0.5) / steps;
          const x = lerp(p[i - 1].x, p[i].x, t);
          const z = lerp(p[i - 1].z, p[i].z, t);
          if (inside(x, z, 0.5)) continue;
          this.decals.push({ x, z, r: 2.3 + rnd() * 0.9, col: pal.path, strength: 0.62 });
        }
      }
    }

    // --- the folk ----------------------------------------------------------
    // Most on the roads, a few crossing the fields. They pace their line and
    // TURN AROUND at the end rather than looping, because a figure that
    // vanishes at one end of a track and reappears at the other is a figure
    // you notice — and the whole job here is that you do not.
    // SEVEN, and at most two of them on the road.
    //
    // Reported from play: "can you remove so many people coming in and out of
    // the castle in the background ambience? one or two is ok." Eighteen was
    // chosen to make the plain feel inhabited and it did the opposite —
    // walkers pace their line and turn round at the end, so a road full of
    // them reads as a procession filing in and out of the gate all afternoon,
    // which is a thing you WATCH. Ambience is a thing you do not.
    //
    // So the road gets two at most and the fields get the rest, fanned by
    // index so seven souls cannot all land on one side of the castle.
    //
    // And THREE on the open road, for the same reason the seven were cut from
    // eighteen: seven souls crossing the fields around a wayside camp is a
    // populated parish, and a wayside is the one place the player has come to
    // because there was nobody in it. The fan divisor is the count itself —
    // dividing by a hardcoded seven while walking a shorter loop would crowd
    // every walker into one quadrant.
    const ROAD_FOLK = 2;
    const folkCount = country === 'road' ? 3 : 7;
    for (let i = 0; i < folkCount; i++) {
      let line: { x: number; z: number }[];
      if (paths.length > 0 && i < ROAD_FOLK) {
        const p = paths[Math.floor(rnd() * paths.length)];
        const a = Math.floor(rnd() * Math.max(1, p.length - 1));
        line = p.slice(a, Math.min(p.length, a + 2));
        if (line.length < 2) line = p.slice(Math.max(0, p.length - 2));
      } else {
        const a = ((i + rnd() * 0.8) / folkCount) * Math.PI * 2;
        const r = px + 4 + rnd() * Math.max(6, far - px - 6);
        const x = cx + Math.cos(a) * r;
        const z = cz + Math.sin(a) * r;
        const b = rnd() * Math.PI * 2;
        const span = 8 + rnd() * 16;
        line = [
          { x, z },
          { x: x + Math.cos(b) * span, z: z + Math.sin(b) * span },
        ];
      }
      let span = 0;
      for (let k = 1; k < line.length; k++) {
        span += Math.hypot(line[k].x - line[k - 1].x, line[k].z - line[k - 1].z);
      }
      if (span < 1) continue;
      this.walkers.push({
        path: line,
        span,
        t: rnd(),
        // A person walks about 1.3 m/s. Slower reads as a drift, faster as a
        // scurry, and both draw the eye — the opposite of the job.
        speed: 1.05 + rnd() * 0.5,
        dir: rnd() < 0.5 ? 1 : -1,
        col: WOOL[i % WOOL.length],
        h: 1.62 + rnd() * 0.16,
      });
    }

    // ------------------------------------------------------------------
    // Build. One mesh, one material, one draw per layer.
    // ------------------------------------------------------------------
    const blob = blobTexture(scene);

    /** A flat unlit ground layer: grass, paths, cast shadows. */
    const groundLayer = (name: string): [Mesh, StandardMaterial] => {
      const mesh = MeshBuilder.CreateGround(name, { width: 1, height: 1 }, scene);
      const mat = new StandardMaterial(`mat:${name}`, scene);
      mat.disableLighting = true;
      mat.diffuseColor = Color3.Black();
      mat.specularColor = Color3.Black();
      mat.emissiveColor = Color3.White();
      mat.opacityTexture = blob;
      // ALPHA_COMBINE, never multiply. A shadow out of doors is not an absence
      // of light, it is ground lit by the SKY alone — so it goes cool and dark
      // TOWARD a colour, which a lerp does and a multiply cannot.
      mat.alphaMode = Engine.ALPHA_COMBINE;
      mat.disableDepthWrite = true;
      mat.backFaceCulling = false;
      mesh.material = mat;
      return [mesh, mat];
    };
    const [decalMesh, decalMat] = groundLayer('grounds:decal');
    const [shadowMesh, shadowMat] = groundLayer('grounds:shadow');
    // Grass and tracks get grain; a cast shadow does not — a shadow is a
    // change in the light, and texturing one would texture the light.
    const grain = grainTexture(scene);
    grain.hasAlpha = false;
    grain.uScale = 5;
    grain.vScale = 5;
    decalMat.emissiveTexture = grain;
    this.decalMesh = decalMesh;
    this.decalMat = decalMat;
    this.shadowMesh = shadowMesh;
    this.shadowMat = shadowMat;

    /** A feathered card standing on the ground, turned to face the camera. */
    const softCard = (name: string, tex: DynamicTexture): [Mesh, StandardMaterial] => {
      const mesh = MeshBuilder.CreatePlane(name, { size: 1 }, scene);
      const mat = new StandardMaterial(`mat:${name}`, scene);
      mat.disableLighting = true;
      mat.diffuseColor = Color3.Black();
      mat.specularColor = Color3.Black();
      mat.emissiveColor = Color3.White();
      mat.opacityTexture = tex;
      mat.alphaMode = Engine.ALPHA_COMBINE;
      mat.backFaceCulling = false;
      // Depth WRITE off, depth TEST on. A soft mask that writes depth punches
      // a HARD hole in whatever draws after it — the one reliable way to get
      // a hard edge back out of a feathered texture.
      mat.disableDepthWrite = true;
      mesh.material = mat;
      return [mesh, mat];
    };
    const [foliageMesh, foliageMat] = softCard('grounds:foliage', treeTexture(scene));
    const [folkMesh, folkMat] = softCard('grounds:folk', folkTexture(scene));
    this.foliageMesh = foliageMesh;
    this.foliageMat = foliageMat;
    this.folkMesh = folkMesh;
    this.folkMat = folkMat;

    // The built half stays OPAQUE and lit. It has to hold up while the player
    // orbits, and geometry is what does that; the haze it sits in is what
    // keeps it from resolving. (An opacity fresnel to soften the silhouette
    // was tried and cut: it drops alpha-blended geometry into the transparent
    // pass, where a thin-instance bucket draws in buffer order with no
    // depth sort, and near barns started showing through far ones.)
    //
    // Two materials, not one — they cost nothing (the walls and the roofs are
    // already separate meshes and so already separate draws) and masonry and
    // thatch want completely different grain.
    const built = (name: string, tex: DynamicTexture, tile: number): StandardMaterial => {
      const m = new StandardMaterial(name, scene);
      m.specularColor = Color3.Black();
      m.diffuseColor = Color3.White(); // the per-instance colour IS the albedo
      // `painted` flags alpha for the mask textures; these two are opaque
      // diffuse, and a diffuse texture that CLAIMS alpha drops the material
      // into the transparent pass, where a thin-instance bucket draws in
      // buffer order with no depth sort and near barns show through far ones.
      tex.hasAlpha = false;
      m.diffuseTexture = tex;
      // A box's UVs run 0..1 per face whatever its size, so the tiling is in
      // UV space and a barn and a wall segment get the same courses. At this
      // range that is invisible, and the alternative is per-instance UV scale,
      // which thin instances cannot carry without a custom attribute.
      tex.uScale = tile;
      tex.vScale = tile;
      m.ambientColor = new Color3(0.45, 0.45, 0.45);
      m.maxSimultaneousLights = 8;
      return m;
    };
    this.builtMat = built('mat:grounds:built', masonryTexture(scene), 2);
    this.roofMat = built('mat:grounds:roof', roofTexture(scene), 1.6);
    this.wallMesh = MeshBuilder.CreateBox('grounds:wall', { size: 1 }, scene);
    this.roofMesh = gableMesh(scene);
    this.wallMesh.material = this.builtMat;
    this.roofMesh.material = this.roofMat;

    for (const m of [
      this.decalMesh,
      this.shadowMesh,
      this.wallMesh,
      this.roofMesh,
      this.foliageMesh,
      this.folkMesh,
    ]) {
      m.isPickable = false;
      m.alwaysSelectAsActiveMesh = true;
      m.doNotSyncBoundingInfo = true;
    }
    // Ground order: grass first, then the shadows that fall ON it. (The
    // castle's own courtyard sun patches keep their index of 0, inside.)
    this.decalMesh.alphaIndex = 1;
    this.shadowMesh.alphaIndex = 2;
    this.foliageMesh.alphaIndex = 3;
    this.folkMesh.alphaIndex = 4;

    // --- buffers -----------------------------------------------------------
    const nWall = Math.max(1, this.solids.length);
    const wallBuf = new Float32Array(nWall * 16);
    this.wallCol = new Float32Array(nWall * 4).fill(1);
    for (let i = 0; i < this.solids.length; i++) {
      const s = this.solids[i];
      Matrix.Compose(
        new Vector3(s.w, s.h, s.d),
        Quaternion.RotationYawPitchRoll(s.yaw, 0, 0),
        new Vector3(s.x, o.y + s.h / 2, s.z),
      ).copyToArray(wallBuf as unknown as number[], i * 16);
      this.solidHaze.push(hazeAt(s.x - cx, s.z - cz, ext));
    }
    this.wallMesh.thinInstanceSetBuffer('matrix', wallBuf, 16, true);
    this.wallMesh.thinInstanceSetBuffer('color', this.wallCol, 4, false);
    this.wallMesh.thinInstanceCount = nWall;

    const nRoof = Math.max(1, this.roofs.length);
    const roofBuf = new Float32Array(nRoof * 16);
    this.roofCol = new Float32Array(nRoof * 4).fill(1);
    for (let i = 0; i < this.roofs.length; i++) {
      const r = this.roofs[i];
      Matrix.Compose(
        new Vector3(r.w, r.h, r.d),
        Quaternion.RotationYawPitchRoll(r.yaw, 0, 0),
        new Vector3(r.x, o.y + r.base, r.z),
      ).copyToArray(roofBuf as unknown as number[], i * 16);
      this.roofHaze.push(hazeAt(r.x - cx, r.z - cz, ext));
    }
    this.roofMesh.thinInstanceSetBuffer('matrix', roofBuf, 16, true);
    this.roofMesh.thinInstanceSetBuffer('color', this.roofCol, 4, false);
    this.roofMesh.thinInstanceCount = nRoof;

    const nDecal = Math.max(1, this.decals.length);
    const decalBuf = new Float32Array(nDecal * 16);
    this.decalCol = new Float32Array(nDecal * 4).fill(1);
    for (let i = 0; i < this.decals.length; i++) {
      const d = this.decals[i];
      Matrix.Compose(
        new Vector3(d.r * 2, 1, d.r * 2),
        Quaternion.Identity(),
        new Vector3(d.x, o.y + 0.02, d.z),
      ).copyToArray(decalBuf as unknown as number[], i * 16);
      this.decalHaze.push(hazeAt(d.x - cx, d.z - cz, ext));
    }
    this.decalMesh.thinInstanceSetBuffer('matrix', decalBuf, 16, true);
    this.decalMesh.thinInstanceSetBuffer('color', this.decalCol, 4, false);
    this.decalMesh.thinInstanceCount = nDecal;

    // Shadows follow the sun; cards follow the camera and the walkers.
    const nShadow = 1 + this.solids.length + this.foliage.length;
    this.shadowBuf = new Float32Array(nShadow * 16);
    this.shadowCol = new Float32Array(nShadow * 4).fill(1);
    this.shadowMesh.thinInstanceSetBuffer('matrix', this.shadowBuf, 16, false);
    this.shadowMesh.thinInstanceSetBuffer('color', this.shadowCol, 4, false);

    const nFol = Math.max(1, this.foliage.length);
    this.foliageBuf = new Float32Array(nFol * 16);
    this.foliageCol = new Float32Array(nFol * 4).fill(1);
    for (const f of this.foliage) this.foliageHaze.push(hazeAt(f.x - cx, f.z - cz, ext));
    this.foliageMesh.thinInstanceSetBuffer('matrix', this.foliageBuf, 16, false);
    this.foliageMesh.thinInstanceSetBuffer('color', this.foliageCol, 4, false);
    this.foliageMesh.thinInstanceCount = nFol;

    const nFolk = Math.max(1, this.walkers.length);
    this.folkBuf = new Float32Array(nFolk * 16);
    this.folkCol = new Float32Array(nFolk * 4).fill(1);
    for (const w of this.walkers) {
      this.folkHaze.push(hazeAt(w.path[0].x - cx, w.path[0].z - cz, ext));
    }
    this.folkMesh.thinInstanceSetBuffer('matrix', this.folkBuf, 16, false);
    this.folkMesh.thinInstanceSetBuffer('color', this.folkCol, 4, false);
    this.folkMesh.thinInstanceCount = nFolk;

    // --- the grounds' own daylight -----------------------------------------
    const lit: Mesh[] = [this.wallMesh, this.roofMesh, ...(o.alsoLit ?? [])];
    this.sun = new DirectionalLight('groundsSun', new Vector3(0, -1, 0.3), scene);
    this.sun.specular = Color3.Black();
    this.sun.includedOnlyMeshes = lit;
    this.sky = new HemisphericLight('groundsSky', new Vector3(0, 1, 0), scene);
    this.sky.specular = Color3.Black();
    this.sky.includedOnlyMeshes = lit;
    // THE scene's outdoor rig, for everything else that stands out of doors
    // (the keep's exterior, its outward stone, the camp's props): they find
    // these two lights through render/outdoors.ts, never by name. No shadow
    // map: the stand-in throws its own projected shadows (`rebuildShadows`),
    // and a map on top would lay every one of them twice.
    this.releaseOutdoors = outdoorsOf(scene).adopt(this.sun, this.sky);

    this.tick = () => this.frame();
    scene.onBeforeRenderObservable.add(this.tick);
  }

  refresh(s: AtmosState): void {
    this.last = s;
    const day = Math.max(0, 1 - s.night);
    this.daylight = day;
    // The colour distance fades TOWARD must be the same colour the fog fades
    // toward, or the two depth cues disagree and the result reads as a dirty
    // lens — the rule the fog colour itself follows. atmosphere.ts leans the
    // indoor backdrop a third of the way from the horizon to the ZENITH so a
    // clear day recedes into blue rather than into grey; this matches it
    // exactly. (On an overcast day `cloud()` has already drained both, so
    // this goes grey with it and needs no branch of its own.)
    const haze = lerpC(s.horizon, s.zenith, 0.34);

    // Lying snow is a LIGHT surface, so it is laid on before the light rather
    // than after: snow in shadow is still snow, and lerping the final colour
    // would have made a shaded drift the same value as bare mud.
    const lay = (c: Color3, take: number): Color3 =>
      this.snow <= 0.01 ? c : lerpC(c, SNOW, Math.min(0.92, this.snow * take));

    // The sun on the grounds, at full outdoor strength: this light never
    // touches the building, so there is nothing here to over-light.
    this.sun.direction.copyFrom(s.sunDir);
    this.sun.diffuse = s.sunColor;
    // A shade under the true sun. The plain is background: at full solar
    // strength the precinct wall was the brightest thing in the frame, which
    // is precisely backwards.
    this.sun.intensity = s.sunIntensity * day;
    this.sky.diffuse = s.skyUp;
    this.sky.groundColor = s.skyGround;

    // THE EARTH'S OWN AMBIENT LEAVES THE INDOOR DRESS TOO.
    //
    // The slab was lit by `scene.ambientColor`, which follows the INTERIOR
    // dress — the same mistake as the key light, one term further down, and
    // the reason the ground stayed brown-dark under a sun that was already
    // turned up. A field's ambient is the open sky, so that is what it takes.
    //
    // Divided by the scene ambient because the shader multiplies the two
    // (`vAmbientColor = scene.ambientColor * material.ambientColor`) and the
    // scene's is following the room. Exactly the trick the courtyard floors
    // already use — and, like them, SKY ONLY with no sun term: the sun
    // reaches this slab as a real directional light, and adding it here as
    // well would light the castle's own shadow with a sun it cannot see.
    if (this.o.groundMat) {
      const fill = s.skyUp.scale(s.skyIntensity * 0.5).add(s.ambient.scale(0.9));
      const room = this.scene.ambientColor;
      const tinted = lay(this.pal.tint, 1);
      this.groundLift.copyFromFloats(
        (fill.r * tinted.r) / Math.max(0.02, room.r),
        (fill.g * tinted.g) / Math.max(0.02, room.g),
        (fill.b * tinted.b) / Math.max(0.02, room.b),
      );
      this.o.groundMat.ambientColor = this.groundLift;
      // The slab's diffuse must move with its ambient or the ground changes
      // hue as night falls — the note the slab has carried since it was laid.
      this.o.groundMat.diffuseColor = tinted;
    }
    // Open ground takes the WHOLE sky, not the slice a window admits — the
    // interior figure is tuned for a room and leaves a field looking overcast
    // at noon. Reported twice: "it's still awfully dark outside, it doesn't
    // look like day-time", with the hall INSIDE plainly brighter than the
    // country outside it, which is backwards at four in the afternoon.
    //
    // A hemisphere at this strength is most of what a real overcast-to-clear
    // sky puts on level ground; the sun's own term is only `sin(altitude)`
    // and by four that is barely a third.
    this.sky.intensity = s.skyIntensity * 2.6 + 0.28;

    // Aerial perspective on the lit geometry: contrast falls away with
    // distance, toward the very colour the fog is already fading it to. Two
    // depth cues that DISAGREE read as a dirty lens — the same rule the fog
    // colour itself follows.
    const tint = (
      cols: Float32Array,
      colOf: (i: number) => Color3,
      hazeOf: number[],
      n: number,
      light: Color3 | null,
      extraHaze = 0,
      settles = 0,
    ) => {
      for (let i = 0; i < n; i++) {
        // Gentle: the fog is already lerping the same instances toward the
        // same horizon, and doubling it took every colour out of the plain.
        const k = Math.min(0.7, hazeOf[i] * 0.5 + extraHaze);
        const c = settles > 0 ? lay(colOf(i), settles) : colOf(i);
        const r = light ? c.r * light.r : c.r;
        const g = light ? c.g * light.g : c.g;
        const b = light ? c.b * light.b : c.b;
        cols[i * 4] = lerp(r, haze.r, k);
        cols[i * 4 + 1] = lerp(g, haze.g, k);
        cols[i * 4 + 2] = lerp(b, haze.b, k);
      }
    };
    tint(this.wallCol, (i) => this.solids[i].col, this.solidHaze, this.solids.length, null);
    // A roof holds snow; a vertical wall does not.
    tint(this.roofCol, (i) => this.roofs[i].col, this.roofHaze, this.roofs.length, null, 0, 0.95);
    this.wallMesh.thinInstanceBufferUpdated('color');
    this.roofMesh.thinInstanceBufferUpdated('color');

    // The unlit layers get the hour by hand — they take no light at all, so
    // without this the grass stays noon-green at midnight.
    // The unlit layers get the hour by hand and must be raised with the lit
    // ones, or the grass stays a dark stain on ground the sun has just been
    // turned up on.
    // Raised again once the air cleared. Thick fog had been quietly holding
    // the frame's brightness up — every distant thing lerped toward a pale
    // haze — so thinning it for a clear day exposed how dim the ground under
    // it had always been. That is the honest fix for "it doesn't look like
    // there is a bright enough light source shining on it": light the ground,
    // rather than fogging it until it looks lit.
    const groundLight = s.sunColor
      .scale(1.15 * s.sunIntensity * day)
      .add(s.skyUp.scale(0.85 * s.skyIntensity))
      .add(s.ambient.scale(1.4));
    tint(
      this.decalCol,
      (i) => this.decals[i].col,
      this.decalHaze,
      this.decals.length,
      groundLight,
      0,
      1,
    );
    // Strength rides the RGB, never a per-instance alpha: instance alpha needs
    // VERTEXALPHA, which needs a per-vertex colour attribute these meshes do
    // not have — and a half-wired VERTEXALPHA renders the whole layer as
    // nothing.
    //
    // So a fainter decal fades toward BARE EARTH, not toward black. Scaling
    // the colour down was the first attempt and it is the wrong axis: it made
    // every patch of grass darker than the mud it lay on, so a sunlit meadow
    // read as a stain.
    const bareCol = lay(this.pal.bare, 1);
    const bare = new Color3(
      bareCol.r * groundLight.r,
      bareCol.g * groundLight.g,
      bareCol.b * groundLight.b,
    );
    for (let i = 0; i < this.decals.length; i++) {
      const k = this.decals[i].strength;
      this.decalCol[i * 4] = lerp(bare.r, this.decalCol[i * 4], k);
      this.decalCol[i * 4 + 1] = lerp(bare.g, this.decalCol[i * 4 + 1], k);
      this.decalCol[i * 4 + 2] = lerp(bare.b, this.decalCol[i * 4 + 2], k);
    }
    this.decalMat.alpha = 0.88;
    this.decalMesh.thinInstanceBufferUpdated('color');

    // A cast shadow is ground lit by the SKY alone, so that is its colour —
    // never black, which is the tell of a decal rather than a shadow.
    this.shadowMat.emissiveColor = s.skyUp.scale(0.3 * s.skyIntensity).add(s.ambient.scale(0.6));
    const alt = Math.asin(Math.max(-1, Math.min(1, -s.sunDir.y)));
    // A cast shadow on open ground is 40-60% down on the lit ground beside
    // it. The first pass ran at a third of that and read as a smudge.
    this.shadowMat.alpha = Math.max(
      0,
      Math.min(0.62, 1.05 * day * s.sunIntensity * Math.sin(Math.max(0, alt))),
    );
    this.rebuildShadows(s);

    // Foliage and folk take the sun's own COLOUR as well as its level: a tree
    // at dusk is orange down one side, and the alternative is a green cutout
    // pasted onto a red evening.
    //
    // Playtest 2026-09-17: winter trees were summer-green. A snow-white plain
    // under an overcast sky had full green summer canopies over the snow.
    // When snow lies, foliage drops its green and reads as bare winter wood
    // (BARE_WOOD #4a4238) driven by snow cover, so a dusting keeps some green
    // and lying snow reads bare.
    const cardLight = s.sunColor
      .scale(0.86 * s.sunIntensity * day)
      .add(s.skyUp.scale(0.9 * s.skyIntensity))
      .add(s.ambient.scale(1.4));
    tint(
      this.foliageCol,
      (i) => this.winterCol(this.foliage[i].col),
      this.foliageHaze,
      this.foliage.length,
      cardLight,
    );
    this.foliageMat.alpha = 0.94;
    this.foliageMesh.thinInstanceBufferUpdated('color');

    tint(this.folkCol, (i) => this.walkers[i].col, this.folkHaze, this.walkers.length, cardLight);
    // The plain empties after dark, as a plain does.
    this.folkMat.alpha = 0.25 + 0.68 * day;
    this.folkMesh.thinInstanceBufferUpdated('color');
  }

  /**
   * SNOW ON THE GROUND. Not the same thing as snow in the air, which is the
   * distinction the report drew and the one the world was missing: the day
   * after a blizzard used to look like the middle of spring.
   *
   * Applied as a lerp toward white over everything the weather actually
   * settles on — turf, tracks, ploughed strips, roofs, the slab itself — and
   * NOT over the walls, which shed it, or the folk, who brush it off. A
   * thaw shows as a partial cover rather than as a switch.
   */
  setSnow(cover: number): void {
    const k = Math.max(0, Math.min(1, cover));
    if (Math.abs(k - this.snow) < 0.01) return;
    this.snow = k;
    // Playtest 2026-09-17: winter trees were summer-green. When snow lies,
    // foliage drops its green and reads as bare winter wood (#4a4238).
    if (this.last) {
      this.refresh(this.last);
    } else {
      for (let i = 0; i < this.foliage.length; i++) {
        const c = this.winterCol(this.foliage[i].col);
        this.foliageCol[i * 4] = c.r;
        this.foliageCol[i * 4 + 1] = c.g;
        this.foliageCol[i * 4 + 2] = c.b;
      }
      this.foliageMesh.thinInstanceBufferUpdated('color');
    }
  }

  /**
   * A canopy under lying snow. A straight lerp by cover left a half-covered
   * field (cover 0.55, the common "yesterday's fall" case) with trees whose
   * green channel still led — summer trees on snow, which is what the
   * 2026-09-17 screenshot showed. Bare wood arrives FAST: anything past a
   * dusting is fully bare, and the dusting itself settles on the wood.
   */
  private winterCol(canopy: Color3): Color3 {
    if (this.snow <= 0.01) return canopy;
    // A spruce keeps its needles: the snow settles on it, the green stays.
    if (this.pal.evergreen) return lerpC(canopy, SNOW, Math.min(0.5, this.snow * 0.55));
    const bare = lerpC(canopy, BARE_WOOD, Math.min(1, this.snow * 2.4));
    return lerpC(bare, SNOW, Math.min(0.45, this.snow * 0.45));
  }

  /**
   * Every solid thing out here throws its shadow along the sun's own bearing.
   *
   * The swept footprint of a box dragged along a bearing is a hexagon; this
   * lays the RECTANGLE that contains it, rotated to the bearing rather than
   * axis-aligned — the difference between "a dark patch near the barn" and
   * "the barn's shadow". The corners that adds sit inside the feather of a
   * soft-edged texture and never survive to the frame.
   */
  private rebuildShadows(s: AtmosState): void {
    const alt = Math.asin(Math.max(-1, Math.min(1, -s.sunDir.y)));
    const hl = Math.hypot(s.sunDir.x, s.sunDir.z);
    if (this.shadowMat.alpha <= 0.01 || alt <= 0.05 || hl < 1e-4) {
      this.shadowMesh.setEnabled(false);
      return;
    }
    const dx = s.sunDir.x / hl;
    const dz = s.sunDir.z / hl;
    const yaw = Math.atan2(dx, dz);
    const ca = Math.abs(Math.cos(yaw));
    const sa = Math.abs(Math.sin(yaw));
    let n = 0;
    const push = (x: number, z: number, w: number, d: number, h: number, strength: number) => {
      if ((n + 1) * 16 > this.shadowBuf.length) return;
      // Capped: near sunrise 1/tan runs away, and a shadow eight times the
      // height of the thing casting it is a smear, not a shadow.
      const len = Math.min(h / Math.tan(alt), h * 5);
      const across = (w * ca + d * sa) * 1.12;
      const along = w * sa + d * ca + len;
      Matrix.Compose(
        new Vector3(across, 1, along),
        Quaternion.RotationYawPitchRoll(yaw, 0, 0),
        new Vector3(x + dx * (len / 2), this.o.y + 0.05, z + dz * (len / 2)),
      ).copyToArray(this.shadowBuf as unknown as number[], n * 16);
      // Per-instance strength through the COLOUR: the material carries one
      // alpha for the layer, and a paler tint at the same alpha is a weaker
      // shadow. (Same reason as the decals — no per-instance alpha here.)
      const c = n * 4;
      const pale = lerp(2.2, 1, Math.max(0, Math.min(1, strength)));
      this.shadowCol[c] = pale;
      this.shadowCol[c + 1] = pale;
      this.shadowCol[c + 2] = pale;
      n++;
    };

    // The castle's own shadow — much the largest thing on the plain, and the
    // one that actually answers "is the sun shining on the grounds". You read
    // sunlight off the EDGE it makes, never off the level of the lit part;
    // that was the whole lesson of the courtyard.
    // (A building of no height is no building: it throws no slab of shadow.)
    if (this.o.buildingH > 0) {
      push(
        (this.o.minX + this.o.maxX) / 2,
        (this.o.minZ + this.o.maxZ) / 2,
        this.o.maxX - this.o.minX,
        this.o.maxZ - this.o.minZ,
        this.o.buildingH,
        1,
      );
    }
    for (const b of this.solids) if (b.cast > 0) push(b.x, b.z, b.w, b.d, b.h, b.cast);
    for (const f of this.foliage) if (f.cast > 0) push(f.x, f.z, f.w * 0.8, f.w * 0.8, f.h, f.cast);

    this.shadowMesh.setEnabled(this.enabled);
    this.shadowMesh.thinInstanceCount = n;
    this.shadowMesh.thinInstanceBufferUpdated('matrix');
    this.shadowMesh.thinInstanceBufferUpdated('color');
  }

  /** Cards face the camera and the folk walk. The only per-frame work here. */
  private frame(): void {
    if (!this.enabled) return;
    const cam = this.scene.activeCamera;
    if (!cam) return;
    // ONE yaw for the whole layer, taken from the camera to the building
    // rather than per card. At these distances the parallax between the
    // nearest card and the farthest is under two degrees, and per-card yaw is
    // a hundred extra atan2s a frame for a difference nobody can see.
    const yaw = Math.atan2(cam.position.x - this.cx, cam.position.z - this.cz);
    const rot = Quaternion.RotationYawPitchRoll(yaw, 0, 0);

    for (let i = 0; i < this.foliage.length; i++) {
      const f = this.foliage[i];
      Matrix.Compose(
        new Vector3(f.w, f.h, 1),
        rot,
        new Vector3(f.x, this.o.y + f.h / 2, f.z),
      ).copyToArray(this.foliageBuf as unknown as number[], i * 16);
    }
    if (this.foliage.length > 0) this.foliageMesh.thinInstanceBufferUpdated('matrix');

    // The folk keep walking whether or not the world clock is running — the
    // same call the hearth flicker took, and for the same reason: physics does
    // not hold its breath while the player stands still reading a menu.
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    for (let i = 0; i < this.walkers.length; i++) {
      const w = this.walkers[i];
      w.t += (w.dir * w.speed * dt) / w.span;
      if (w.t >= 1) {
        w.t = 1;
        w.dir = -1;
      } else if (w.t <= 0) {
        w.t = 0;
        w.dir = 1;
      }
      let want = w.t * w.span;
      let x = w.path[0].x;
      let z = w.path[0].z;
      for (let k = 1; k < w.path.length; k++) {
        const seg = Math.hypot(w.path[k].x - w.path[k - 1].x, w.path[k].z - w.path[k - 1].z);
        if (want <= seg || k === w.path.length - 1) {
          const t = seg > 0 ? Math.max(0, Math.min(1, want / seg)) : 0;
          x = lerp(w.path[k - 1].x, w.path[k].x, t);
          z = lerp(w.path[k - 1].z, w.path[k].z, t);
          break;
        }
        want -= seg;
      }
      // A hint of a step, and no more: four centimetres of bob.
      const bob = Math.sin(w.t * w.span * 1.4) * 0.045;
      Matrix.Compose(
        new Vector3(w.h * 0.42, w.h, 1),
        rot,
        new Vector3(x, this.o.y + w.h / 2 + bob, z),
      ).copyToArray(this.folkBuf as unknown as number[], i * 16);
    }
    if (this.walkers.length > 0 && this.daylight > 0.04) {
      this.folkMesh.setEnabled(true);
      this.folkMesh.thinInstanceBufferUpdated('matrix');
    } else {
      this.folkMesh.setEnabled(false);
    }
  }

  setEnabled(v: boolean): void {
    if (this.enabled === v) return;
    this.enabled = v;
    for (const m of [
      this.decalMesh,
      this.shadowMesh,
      this.wallMesh,
      this.roofMesh,
      this.foliageMesh,
      this.folkMesh,
    ]) {
      m.setEnabled(v);
    }
    this.sun.setEnabled(v);
    this.sky.setEnabled(v);
    if (v && this.last) this.refresh(this.last);
  }

  dispose(): void {
    this.scene.onBeforeRenderObservable.removeCallback(this.tick);
    for (const m of [
      this.decalMesh,
      this.shadowMesh,
      this.wallMesh,
      this.roofMesh,
      this.foliageMesh,
      this.folkMesh,
    ]) {
      m.dispose();
    }
    for (const m of [
      this.decalMat,
      this.shadowMat,
      this.builtMat,
      this.roofMat,
      this.foliageMat,
      this.folkMat,
    ]) {
      m.dispose();
    }
    this.releaseOutdoors();
    this.sun.dispose();
    this.sky.dispose();
  }
}

/**
 * How deep into the haze a point sits, 0 near the walls and 1 out at the edge.
 * Matched to the interior fog band (ext*0.85 … ext*2.8) on purpose.
 */
function hazeAt(dx: number, dz: number, ext: number): number {
  const d = Math.hypot(dx, dz);
  return Math.max(0, Math.min(1, (d - ext * 0.6) / Math.max(1, ext * 1.9)));
}

export function installGrounds(scene: Scene, opts: GroundsOpts): Grounds | null {
  if (!(opts.maxX > opts.minX) || !(opts.maxZ > opts.minZ)) return null;
  return new Rig(scene, opts);
}
