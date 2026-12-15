import {
  ArcRotateCamera,
  Color3,
  SceneInstrumentation,
  Color4,
  Engine,
  GlowLayer,
  HighlightLayer,
  Mesh,
  MeshBuilder,
  Scene,
  StandardMaterial,
  Vector3,
  WebGPUEngine,
} from '@babylonjs/core';
import { figureParamsFrom, makeFigureMesh, PLAYER_FIGURE_DEFAULTS } from '../render/ghostFigure';
import type { FigureParams } from '../render/ghostFigure';
import { createGhostMaterial } from '../render/ghostShader';
import { contactLocalY, makeFigureRig, poseArms, poseDrivesArms, POSES } from '../render/pose';
import type { FigureRig, PoseKind } from '../render/pose';
import { moodColour, moodMotion } from '../render/mood';
import { applyHouseGrade } from '../render/palette';
import { stationColour } from '../render/station';
import { PropKit, propSurfaces, specKeyFor } from '../tiers/interiorProps';
import type { FigureBundle } from '../net/BackendAPI';

/**
 * Figure look-dev harness — the bench where the garment is judged.
 *
 * Renders the REAL `ghostFigure` builder through the REAL `ghostShader`, wired
 * exactly as `WispKit.attachFigure` wires it in game (same uniforms, same
 * GlowLayer settings, same alphaIndex, same calm-ivory mood). Half of this look
 * is the shader, so a Blender preview would mislead — as it did the last time
 * this figure was designed.
 *
 * Standalone: no backend, no world, no venv. `npm run dev`, then
 * /figureview.html?body=slight_lady&angle=40&zoom=head
 *
 * Params
 *   body=slight_lady|mean_man|broad_smith|child|player   (default mean_man)
 *   grid=1        all four bodies side by side (overrides `body`)
 *   angle=<deg>   orbit around the figure; 0 = front, 180 = back
 *   pitch=<deg>   camera elevation (default 4)
 *   zoom=full|head|torso|hem
 *   bg=dark|mid|light|<hex>   backdrop (translucency reads differently on each)
 *   floor=0       drop the ground plane
 *   wire=1        wireframe, to inspect topology
 *   wind=0        freeze the wind and the clock (deterministic screenshots)
 *   t=<seconds>   which instant to freeze AT — sweep it to check the motion
 *   mood=<hex>    override the calm-ivory mood colour
 *   moodname=<happy|sad|angry|afraid|proud|…>  real mood colour + motion (rim)
 *   station=<ruler|noble|clergy|officer|merchant|commoner|servant|…>  cloth colour
 *   arms=<radians>  fire an arm gesture (swings the cloak; there are no sleeves)
 *   dissolve=<0..1>
 *   pose=stand|seat|rest|kneel|work|warm|gaze   the pose rig (render/pose.ts)
 *   poseblend=<0..1>  freeze mid-settle, to judge the transition
 *   ground=0|1    stand the figure by its CONTACT point rather than its bounds
 *                 (default: contact when posed, bounds when not — a skinned
 *                 mesh's bounds are its REST pose, so a posed figure grounded
 *                 off its bounds floats or sinks)
 *   aura=0        kill the mood aura
 *   aurares=1     draw the aura at the game's full mainTextureRatio, not 0.5
 *   unknown=<0..1>  strangerhood: 1 greys the cloth as an unmet soul's is
 *   prop=Chair|Bench|Bed|Table|Hearth   build the REAL furnishing under the
 *                 figure and set the body down on that prop's own surface
 *   engine=webgpu run on WebGPU — the engine the game actually prefers, and a
 *                 different shader compiler (GLSL→WGSL) than the WebGL2 default
 *   seat=flat|slight|average|round|full   the sheet's buttocks word, laid over
 *                 the body's bundle (plans/appearance.md M3); absent = none,
 *                 which the builder reads as average
 */

interface Body {
  label: string;
  bundle: FigureBundle;
}

/** The four look-dev bodies, carried over from tools/figures/build_figures.py
 *  so this bench stays comparable with the older design sheets. */
const BODIES: Record<string, Body> = {
  slight_lady: {
    label: 'slight lady · 157cm',
    bundle: {
      sex: 'f', age_bucket: 'adult', height_cm: 157, shape: 'slight',
      shoulders: 'narrow', waist: 'trim', hips: 'wide', bust: 'modest',
      body_fat: 'lean',
    },
  },
  mean_man: {
    label: 'mean man · 168cm',
    bundle: {
      sex: 'm', age_bucket: 'adult', height_cm: 168, shape: 'average',
      shoulders: 'average', waist: 'average', hips: 'average', body_fat: 'average',
    },
  },
  broad_smith: {
    label: 'broad smith · 180cm',
    bundle: {
      sex: 'm', age_bucket: 'adult', height_cm: 180, shape: 'broad',
      shoulders: 'massive', waist: 'thick', hips: 'average', body_fat: 'average',
      frame: 'strong',
    },
  },
  child: {
    label: 'child · 110cm',
    bundle: {
      sex: 'm', age_bucket: 'child', height_cm: 110, shape: 'slight',
      shoulders: 'narrow', waist: 'trim', hips: 'narrow', body_fat: 'lean',
    },
  },
};

const BG: Record<string, string> = {
  // Interior gloom — where these figures actually live.
  dark: '#14110E',
  mid: '#3A3630',
  // Near-white, to judge the silhouette the way the reference image reads.
  light: '#E8E6E1',
};

const qs = new URLSearchParams(location.search);
const num = (k: string, d: number): number => {
  const v = parseFloat(qs.get(k) ?? '');
  return Number.isFinite(v) ? v : d;
};

const CALM = Color3.FromHexString('#E9E4D0');
// ?moodname=angry uses the game's real mood colour AND its motion profile;
// ?mood=<hex> is the raw override.
const MOOD_NAME = qs.get('moodname');
const MOOD = MOOD_NAME ? moodColour(MOOD_NAME)
  : qs.get('mood') ? Color3.FromHexString(qs.get('mood') as string) : CALM;
const MOTION = moodMotion(MOOD_NAME);
// ?station=noble|ruler|... colours the CLOTH; the mood only lights the rim.
const STATION_NAME = qs.get('station');
// Two different things, and conflating them hid a whole class of bug: `wind=0`
// kills the wind AMPLITUDE, while `t` parks the CLOCK. Sweeping t with wind=0
// moves nothing, so a deformation that only appears mid-cycle stays invisible.
const NO_WIND = qs.get('wind') === '0';
const AT_TIME = qs.get('t') !== null;
const FROZEN = NO_WIND || AT_TIME;
const WIRE = qs.get('wire') === '1';
const GRID = qs.get('grid') === '1';
const DISSOLVE = num('dissolve', 0);
const POSE = ((qs.get('pose') ?? 'stand') in POSES ? qs.get('pose') ?? 'stand' : 'stand') as PoseKind;
const POSE_BLEND = num('poseblend', 1);
// Contact grounding when posed, bounds grounding when not — so every existing
// beauty shot comes back byte-identical, while a posed figure is stood on the
// thing it actually touches instead of on a bounding box that is always,
// whatever the pose, the REST silhouette.
const GROUND = qs.get('ground') !== null ? qs.get('ground') === '1' : POSE !== 'stand';
const ARMS_MANUAL = qs.get('arms') !== null;
// ?prop=Chair builds the REAL furnishing under the figure, from the same SPECS
// the game draws, and sets the body down on that prop's own surface. This is
// the only way to see whether a soul is actually ON the bench or 3cm through
// it — which no amount of looking at a figure alone will ever tell you.
const PROP = qs.get('prop');
const PROP_SURF = PROP ? propSurfaces(specKeyFor(PROP)) : null;
/** World y this pose makes contact with: the prop's own surface, else the floor. */
const CONTACT_Y = PROP_SURF
  ? (POSE === 'seat' ? PROP_SURF.seatY : POSE === 'rest' ? PROP_SURF.deckY : 0) ?? 0
  : 0;

const canvas = document.getElementById('c') as HTMLCanvasElement;
// ?engine=webgpu runs the bench through the SAME GLSL→WGSL transpile the game
// prefers. The bench judging only WebGL2 is how a shader change can look
// perfect in every screenshot and still black out the real game.
const engine = await (async () => {
  if (qs.get('engine') !== 'webgpu') {
    return new Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true });
  }
  const gpu = new WebGPUEngine(canvas, { antialias: false, adaptToDeviceRatio: false, stencil: true });
  await gpu.initAsync(
    { jsPath: '/vendor/glslang/glslang.js', wasmPath: '/vendor/glslang/glslang.wasm' },
    { jsPath: '/vendor/twgsl/twgsl.js', wasmPath: '/vendor/twgsl/twgsl.wasm' },
  );
  console.info('[bench] WebGPU');
  return gpu;
})();
const scene = new Scene(engine);

const bgKey = qs.get('bg') ?? 'dark';
scene.clearColor = Color4.FromColor3(Color3.FromHexString(BG[bgKey] ?? bgKey));

// The bench must wear the same grade the game does, or look-dev lies about
// what a figure will look like in a room. It honours `?grade=0` itself.
applyHouseGrade(scene);

// The ghost shader is self-lit (uMood + fresnel), so no lights are needed for
// the figure itself — only the floor wants one, and it fakes its own.

/** Every figure on the bench, with what the render loop needs to animate it. */
const rigged: Array<{ mat: ReturnType<typeof createGhostMaterial>; phase: number; rig: FigureRig }> = [];

/** Build one figure exactly as WispKit.attachFigure does. */
function spawn(name: string, params: FigureParams, x: number, scale: number): {
  mesh: Mesh; tipY: number; mat: ReturnType<typeof createGhostMaterial>;
} {
  const built = makeFigureMesh(scene, name, params);
  const mesh = built.mesh;
  mesh.position.x = x;
  mesh.scaling.setAll(scale);
  mesh.alphaIndex = 1;

  // The rig, wired exactly as WispKit will wire it. Building it here rather
  // than in the bench's own code is the point of the shared module: what is
  // judged on this bench is the thing that ships.
  const rig = makeFigureRig(scene, built, mesh);
  // ?gesture=bow|curtsy&gt=<0..1> freezes the one-shot mid-arc: gt scales
  // the full bend (bow 0.55 rad, curtsy 0.16), the same numbers wisps.ts
  // drives through emoteBend.
  const GESTURE = qs.get('gesture');
  const GT = num('gt', 0.7);
  const GESTURE_BEND = GESTURE === 'bow' ? 0.55 * GT
    : GESTURE === 'curtsy' ? 0.16 * GT : 0;
  rig.apply(POSE, POSE_BLEND, GESTURE_BEND);

  mesh.computeWorldMatrix(true);
  if (GROUND) {
    // Put whatever this pose stands, sits or lies ON at floor level. The
    // landmarks come from the rig, so this is right in every pose and at every
    // stature — no bounding box anywhere near it.
    mesh.position.y = CONTACT_Y - contactLocalY(POSE, built) * scale + MOTION.lift;
  } else {
    // The builder floats its hem below the local origin (tiers place these
    // roots accordingly). On the bench there is no tier, so stand the figure on
    // the floor from its own bounds — convention-proof as the geometry changes.
    mesh.refreshBoundingInfo();
    mesh.position.y = -mesh.getBoundingInfo().boundingBox.minimumWorld.y + MOTION.lift;
  }

  const phase = Math.abs(hash(name)) % 6.283;
  const mat = createGhostMaterial(scene, `mat:${name}`);
  mat.setFloat('uPhase', phase);
  mat.setFloat('uSeed', (phase * 13.37) % 10);
  mat.setFloat('uHeight', built.tipY);
  mat.setVector3('uShoulderL', built.shoulderL);
  mat.setVector3('uShoulderR', built.shoulderR);
  // ?arms=<radians> swings the cloth where the arms are, through the same
  // uArmL/uArmR the emote system drives in game.
  const armAng = num('arms', 0);
  if (armAng !== 0) {
    mat.setVector3('uArmL', new Vector3(-armAng * 0.8, 0, -armAng));
    mat.setVector3('uArmR', new Vector3(-armAng * 0.8, 0, armAng));
  }
  mat.setColor3('uMood', MOOD.clone());
  if (STATION_NAME) mat.setColor3('uCloth', stationColour(STATION_NAME));
  mat.setFloat('uDissolve', DISSOLVE);
  mat.setFloat('uUnknown', num('unknown', 0));
  // Live knobs for the look-dev sweep; each defaults to the material's own.
  for (const k of ['uFoldAmp', 'uAlphaFace', 'uInner', 'uHeadTone', 'uRimBoost'] as const) {
    const v = qs.get(k.slice(1).toLowerCase());
    if (v !== null && Number.isFinite(parseFloat(v))) mat.setFloat(k, parseFloat(v));
  }
  mat.setFloat('uWindAmp', 0.10 * MOTION.wind);
  if (NO_WIND) mat.setFloat('uWindAmp', 0);
  mat.wireframe = WIRE;
  mesh.material = mat;
  mesh.computeWorldMatrix(true);

  // How high this body actually reaches, for the camera to frame. The bounding
  // box cannot answer that once a pose exists — it is the rest silhouette — so
  // a seated figure framed off its bounds puts the camera a metre over its
  // head. Estimate it from the rig instead: everything above the pelvis is
  // carried by the whole-body pitch, everything below it is the drop to the
  // contact point.
  let top: number;
  if (GROUND) {
    const aboveHip = (built.tipY - built.hipY) * Math.cos(POSES[POSE].pitch * POSE_BLEND);
    top = mesh.position.y + (built.hipY - contactLocalY(POSE, built) + aboveHip) * scale;
  } else {
    mesh.refreshBoundingInfo();
    top = mesh.getBoundingInfo().boundingBox.maximumWorld.y;
  }
  rigged.push({ mat, phase, rig });
  return { mesh, tipY: top, mat };
}

function hash(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) / 0xffffffff * 6.283;
}

const SEAT = qs.get('seat');
const paramsFor = (key: string): FigureParams => (
  key === 'player'
    ? PLAYER_FIGURE_DEFAULTS
    : figureParamsFrom({
      id: key,
      figure: { ...(BODIES[key] ?? BODIES.mean_man).bundle, ...(SEAT ? { buttocks: SEAT } : {}) },
    })
);

// ---------------------------------------------------------------------------
// Cast
// ---------------------------------------------------------------------------

const mats: ReturnType<typeof createGhostMaterial>[] = [];
let tallest = 1.5;
let spread = 0;

const CROWD = Math.round(num('crowd', 0));
if (CROWD > 0) {
  // The Great Hall test: 44+ figures is the measured peak the draw budget
  // must survive (game/test/ghost-probe.spec.ts).
  const keys = ['child', 'slight_lady', 'mean_man', 'broad_smith'];
  const per = Math.ceil(Math.sqrt(CROWD));
  for (let i = 0; i < CROWD; i++) {
    const f = spawn(`fig:c${i}`, paramsFor(keys[i % keys.length]),
                    ((i % per) - (per - 1) / 2) * 0.85, 0.95);
    f.mesh.position.z = (Math.floor(i / per) - (per - 1) / 2) * 0.85;
    mats.push(f.mat);
    tallest = Math.max(tallest, f.tipY);
  }
  spread = per * 0.85;
} else if (GRID) {
  const keys = ['child', 'slight_lady', 'mean_man', 'broad_smith'];
  const STEP = 1.15;
  keys.forEach((k, i) => {
    const x = (i - (keys.length - 1) / 2) * STEP;
    const f = spawn(`fig:${k}`, paramsFor(k), x, 0.95);
    mats.push(f.mat);
    tallest = Math.max(tallest, f.tipY);
  });
  spread = STEP * (keys.length - 1);
} else {
  const key = qs.get('body') ?? 'mean_man';
  const f = spawn(`fig:${key}`, paramsFor(key), 0, 0.95);
  mats.push(f.mat);
  tallest = f.tipY;
}

// The real furnishing, from the game's own SPECS, so contact can be SEEN.
if (PROP) {
  const kit = new PropKit(scene);
  kit.place(PROP, 0, 0, 0, 0, 0);
  kit.showLevel(0);
}

// Ground: a dim disc so the floating hem has something to float over. The game
// always has a floor under these people; judging them in a void flatters them.
if (qs.get('floor') !== '0' && bgKey !== 'light') {
  const g = MeshBuilder.CreateDisc('floor', { radius: 2.6 + spread / 2, tessellation: 48 }, scene);
  g.rotation.x = Math.PI / 2;
  g.position.y = -0.02;
  const gm = new StandardMaterial('floorMat', scene);
  gm.disableLighting = true;
  gm.emissiveColor = Color3.FromHexString(bgKey === 'mid' ? '#2C2924' : '#0C0A08');
  gm.specularColor = Color3.Black();
  g.material = gm;
}

// Mood is an OUTLINE, not a tint: a HighlightLayer draws the screen-space
// silhouette of each figure and blurs it outward, so whatever the angle only
// the outer edge carries the feeling. innerGlow off is the whole point — with
// it on, the colour bleeds back over the body and we are where we started.
//
// The aura's mask is drawn by Babylon's glowMapGeneration, NOT by ghostShader —
// which is the whole reason the pose rig uses real bones. ?aura=0 and
// ?aurares=1 exist to prove it still tracks: at the bench's default half-res
// the blur would swallow exactly the artefact a desynced mask produces, so the
// test that matters runs at the game's own full ratio.
const AURA_ON = qs.get('aura') !== '0';
const aura = AURA_ON
  ? new HighlightLayer('figAura', scene, {
    mainTextureRatio: qs.get('aurares') === '1' ? 1.0 : 0.5,
    blurHorizontalSize: 2.0,
    blurVerticalSize: 2.0,
  })
  : null;
if (aura) {
  aura.innerGlow = false;
  aura.outerGlow = true;
}
const figs = scene.meshes.filter((m) => m.name.startsWith('fig:')) as Mesh[];
if (aura) figs.forEach((m) => aura.addMesh(m, MOOD));

// ?glow=1 to compare with the old bloom; the aura may make it redundant, and
// it costs a whole extra pass.
if (qs.get('glow') === '1') {
  const glow = new GlowLayer('figGlow', scene, { mainTextureRatio: 0.5, blurKernelSize: 32 });
  glow.intensity = 0.35;
  figs.forEach((m) => {
    glow.addIncludedOnlyMesh(m);
    glow.referenceMeshToUseItsOwnMaterial(m);
  });
}

// ---------------------------------------------------------------------------
// Camera
// ---------------------------------------------------------------------------

const ZOOM: Record<string, { y: (h: number) => number; r: number }> = {
  full: { y: (h) => h * 0.46, r: 3.15 },
  torso: { y: (h) => h * 0.68, r: 1.7 },
  head: { y: (h) => h * 0.90, r: 0.95 },
  hem: { y: (h) => h * 0.12, r: 1.4 },
};
const z = ZOOM[qs.get('zoom') ?? 'full'] ?? ZOOM.full;
const radius = GRID ? Math.max(z.r, spread * 1.15) : z.r;

const cam = new ArcRotateCamera(
  'cam',
  Math.PI / 2 + (num('angle', 0) * Math.PI) / 180,
  Math.PI / 2 - (num('pitch', 4) * Math.PI) / 180,
  radius,
  new Vector3(0, z.y(tallest), 0),
  scene,
);
cam.fov = 0.7;
cam.minZ = 0.05;
cam.attachControl(canvas, true);

// ---------------------------------------------------------------------------
// Run
// ---------------------------------------------------------------------------

// Frozen mode parks the clock at a fixed, non-zero time so screenshots are
// byte-comparable between runs but the wind isn't caught at its origin.
// ?t=<seconds> moves that parked instant, which is how the animation gets
// checked at all: every beauty shot here is wind-frozen, so a deformation that
// only happens mid-cycle is otherwise completely invisible.
const T0 = num('t', 4.2);
let t = 0;
const armL = new Vector3();
const armR = new Vector3();
scene.onBeforeRenderObservable.add(() => {
  t = FROZEN ? T0 : t + engine.getDeltaTime() / 1000;
  for (const m of mats) m.setFloat('uTime', t);
  // The pose swings the cloth where the arms are beneath it, unless ?arms= has
  // pinned them by hand. Frozen mode still evaluates this AT T0, so ?t= sweeps
  // the arm beat exactly the way it sweeps the wind — which is the only way a
  // motion that happens mid-cycle is ever visible in a screenshot.
  if (!ARMS_MANUAL && poseDrivesArms(POSE)) {
    for (const r of rigged) {
      // stir = 1: the bench has no world clock to hold its breath for.
      poseArms(POSE, t, r.phase, 1, armL, armR);
      r.mat.setVector3('uArmL', armL);
      r.mat.setVector3('uArmR', armR);
    }
  }
});

// Same counter the in-game PerfHUD reads, so the number means the same thing.
const instr = new SceneInstrumentation(scene);
engine.runRenderLoop(() => scene.render());
addEventListener('resize', () => engine.resize());

scene.executeWhenReady(() => {
  // One extra frame so the glow layer's RTT has certainly resolved.
  scene.render();
  requestAnimationFrame(() => {
    (window as unknown as { __ready?: boolean }).__ready = true;
  });
});

// Handy from the devtools console while tuning, and the hook the crowd spec
// reads its draw-call/triangle counts from.
(window as unknown as Record<string, unknown>).__fig = {
  scene, mats, cam, BODIES,
  /** What the rig is actually doing, for the spec to assert on rather than
   *  infer from pixels. `grounded` says which grounding rule ran, because a
   *  contact assertion means nothing if the figure was stood off its bounds. */
  pose: () => ({
    kind: POSE,
    blend: POSE_BLEND,
    angles: POSES[POSE],
    grounded: GROUND,
    aura: AURA_ON,
    bones: rigged[0]?.rig.skeleton.bones.length ?? 0,
  }),
  /** Contact heights derived off the real SPECS, so the numbers the pose rig
   *  will sit and lie on can be read back and checked against the meshes. */
  surfaces: () => Object.fromEntries(
    ['chair', 'bench', 'stool', 'pews', 'throne', 'dais',
      'bed', 'lordbed', 'cot', 'bunkbed', 'trundlebed', 'bedroll', 'palletroll',
      'table', 'bigtable', 'maptable', 'desk', 'workbench', 'counter',
      'butcherblock', 'altar', 'washtub', 'hearth', 'brazier']
      .map((k) => [k, propSurfaces(k)]),
  ),
  stats: () => ({
    figures: mats.length,
    drawCalls: instr.drawCallsCounter.current,
    activeMeshes: scene.getActiveMeshes().length,
    totalVertices: scene.getTotalVertices(),
    triangles: Math.round(scene.getActiveIndices() / 3),
    fps: Math.round(engine.getFps()),
    textures: scene.textures.length,
  }),
};
