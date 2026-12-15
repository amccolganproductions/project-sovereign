import {
  ArcRotateCamera,
  Color3,
  Color4,
  Engine,
  HemisphericLight,
  MeshBuilder,
  Scene,
  StandardMaterial,
  Vector3,
  WebGPUEngine,
} from '@babylonjs/core';
import { applyHouseGrade, HOUSE_AMBIENT } from '../render/palette';
import { FireLights } from '../render/flames';
import { PropKit } from '../tiers/interiorProps';

/**
 * Light look-dev — every light fitting the game draws, in one dark room, lit
 * by the REAL PropKit and the REAL flame field (render/flames.ts), under the
 * game's own grade. The castles generate most of these fittings only once
 * the backend's furnisher places them, so this is the one place a torch
 * bracket or a lantern can be judged before a world holds one.
 *
 * Standalone: no backend, no world. /lightview.html?lit=1
 *
 * Params
 *   lit=1|0|mix     the scheduled lights all burning, all out, or alternate
 *                   (kept fires — hearth, oven, brazier — always burn)
 *   engine=webgpu   the WGSL transpile the game prefers
 *   cx, cy, cz      camera target (default the middle of the room)
 *   r, alpha, beta  camera radius and angles (radians)
 *   ambient=<0..1>  the hemispheric fill (default 0.22: an interior at night)
 */

const qs = new URLSearchParams(location.search);
const num = (k: string, d: number): number => {
  const v = qs.get(k);
  const n = v === null ? NaN : parseFloat(v);
  return Number.isFinite(n) ? n : d;
};

const canvas = document.getElementById('c') as HTMLCanvasElement;
const engine = await (async () => {
  if (qs.get('engine') !== 'webgpu') {
    return new Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true });
  }
  const gpu = new WebGPUEngine(canvas, { antialias: true, adaptToDeviceRatio: false, stencil: true });
  await gpu.initAsync(
    { jsPath: '/vendor/glslang/glslang.js', wasmPath: '/vendor/glslang/glslang.wasm' },
    { jsPath: '/vendor/twgsl/twgsl.js', wasmPath: '/vendor/twgsl/twgsl.wasm' },
  );
  return gpu;
})();
const scene = new Scene(engine);
scene.clearColor = Color4.FromColor3(Color3.FromHexString('#0C0A08'));
applyHouseGrade(scene);

const fill = new HemisphericLight('ambient', new Vector3(0, 1, 0), scene);
fill.intensity = num('ambient', 0.22);
fill.diffuse = new Color3(0.4, 0.45, 0.6);
fill.groundColor = new Color3(0.1, 0.08, 0.06);
fill.specular = Color3.Black();

const surfaceMat = (name: string, hex: string): StandardMaterial => {
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = Color3.FromHexString(hex);
  m.specularColor = Color3.Black();
  m.ambientColor = new Color3(0.07, 0.06, 0.05).scale(1 / HOUSE_AMBIENT);
  m.maxSimultaneousLights = 8; // LIGHT_CAP, as every room surface carries
  return m;
};
const floor = MeshBuilder.CreateBox('floor', { width: 26, height: 0.1, depth: 9 }, scene);
floor.position.set(0, -0.05, -1.5);
floor.material = surfaceMat('mat:floor', '#6E6554');
/** The back wall's face stands at z = WALL_Z, facing -Z (into the room). */
const WALL_Z = 2;
const wall = MeshBuilder.CreateBox('wall', { width: 26, height: 4.2, depth: 0.3 }, scene);
wall.position.set(0, 2.1, WALL_Z + 0.15);
wall.material = surfaceMat('mat:wall', '#9C927E');

const props = new PropKit(scene);
const onWall = { nx: 0, nz: -1, x: 0, z: WALL_Z };
const FACE_IN = Math.PI; // props face +Z; the room is toward -Z
const RIG: { name: string; x: number; z: number; yaw?: number; standing?: boolean }[] = [
  // Hung on the back wall, their backs on its face.
  { name: 'Wall Sconce', x: -6.5, z: WALL_Z },
  { name: 'Torch Bracket', x: -4.2, z: WALL_Z },
  { name: 'Hanging Lamp', x: -1.8, z: WALL_Z },
  { name: 'Sanctuary Lamp', x: 0.4, z: WALL_Z },
  { name: 'Lantern', x: 2.5, z: WALL_Z },
  { name: 'Hearth', x: 5.6, z: WALL_Z - 0.5 },
  { name: 'Oven', x: 8.6, z: WALL_Z - 0.7 },
  // Standing on the floor.
  { name: 'Candle Stand', x: -8.2, z: 0.2 },
  { name: 'Candelabrum', x: -5.6, z: -0.4 },
  { name: 'Rushlight Holder', x: -3.2, z: -0.2 },
  { name: 'Cresset', x: -0.8, z: -0.6 },
  { name: 'Brazier', x: 1.6, z: -0.5 },
  { name: 'Altar', x: 4.2, z: -1.0, yaw: FACE_IN },
  // A wall fitting with no wall to hang on: its standing form.
  { name: 'Lantern', x: 7.1, z: -1.3, standing: true },
];
const lit = qs.get('lit') ?? '1';
const overrides = new Map<string, boolean>();
RIG.forEach((f, i) => {
  const id = `lv:${f.name}${f.standing ? ':standing' : ''}`;
  props.place(f.name, 0, f.x, 0, f.z, f.yaw ?? FACE_IN, false, {
    id,
    wall: f.standing ? null : onWall,
    standing: f.standing,
  });
  if (lit === 'mix') overrides.set(id, i % 2 === 0);
});
props.setLitResolver(({ assetId }) => (assetId && overrides.has(assetId) ? overrides.get(assetId)! : lit !== '0'));
props.refreshLights(true);
props.showLevel(0);

const cam = new ArcRotateCamera(
  'cam',
  num('alpha', -Math.PI / 2),
  num('beta', 1.18),
  num('r', 15),
  new Vector3(num('cx', 0), num('cy', 1.0), num('cz', 0.5)),
  scene,
);
cam.fov = 0.8;
cam.minZ = 0.05;
cam.attachControl(canvas, true);

const lights = new FireLights(scene, props.flames(), {
  target: () => cam.target,
});

engine.runRenderLoop(() => scene.render());
window.addEventListener('resize', () => engine.resize());

(window as unknown as { __lightview: unknown }).__lightview = {
  scene,
  props,
  lights,
  ready: true,
  /** Light or put out one fitting by name (the ease plays). */
  setLit(name: string, on: boolean): void {
    overrides.set(`lv:${name}`, on);
    props.refreshLights();
  },
};
