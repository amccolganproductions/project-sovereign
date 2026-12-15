import type { Scene } from '@babylonjs/core';
import {
  Color3,
  DynamicTexture,
  Matrix,
  Mesh,
  MeshBuilder,
  PointLight,
  Quaternion,
  StandardMaterial,
  Vector3,
  Vector4,
  VertexBuffer,
} from '@babylonjs/core';
import { installAtmosphere, type Atmosphere } from '../../render/atmosphere';
import { WindowLight, type WindowLike } from '../../render/windowLight';
import { floorMaterial, wallFinishFor, wallTexture } from '../../render/interiorStyles';
import { FireLights } from '../../render/flames';
import { PALETTE } from '../../render/palette';
import { noteClock, noteDate } from '../../core/timeBus';
import { PropKit, propSurfaces } from '../../tiers/interiorProps';

/**
 * A great hall, lit the way the game lights a room — built from the game's
 * OWN pieces wherever they exist, so the figures are judged in the light they
 * will actually stand in:
 *
 *   - installAtmosphere({tier:'interior', indoor:true}): the real indoor dress
 *     (the hemispheric fill, the ambient floor, the ACES house grade, the
 *     indoor fog), at a fixed 3 pm on an autumn day;
 *   - WindowLight: the real sun pools and their three spot lights;
 *   - the real hearth light (InteriorTier: PALETTE.ember, 1.25, range 9);
 *   - PropKit: the real refectory table, bench, hearth (with its flame
 *     field), tapestry and sconces, from the game's own SPECS;
 *   - FireLights: the real pooled flame light, one slot (the budget left
 *     under LIGHT_CAP by the fill, the hearth and the three window spots);
 *   - floorMaterial('stone') and the hall's limewash with its red-ochre dado
 *     (interiorStyles.wallFinishFor('hall')).
 *
 * Only the walls are hand-built (InteriorTier's wall builder is not a
 * reusable function): boxes with openings, the game's wall texture on them.
 */

export const HALL = { minX: -6, maxX: 6, minZ: -4.5, maxZ: 4.5, height: 4.4, thick: 0.45 } as const;
export const EXTENT = Math.max(HALL.maxX - HALL.minX, HALL.maxZ - HALL.minZ);

/** A high table along the back of the hall (its head is the left end, where
 *  the lord stands); a bench along Z at the right, facing into the room. */
export const TABLE = { x: 1.5, z: 3.0, len: 2.4 };
export const BENCH = { x: 3.7, z: 1.8, seats: [2.25, 1.33] as const };

export interface Hall {
  atmos: Atmosphere;
  seatY: number;
  /** Per-frame upkeep (the fire lights follow the camera's target). */
  update(): void;
  props: PropKit;
}

const WALL_TU = 1.56;
const WALL_TV = 2.0;

function wallBox(scene: Scene, name: string, w: number, h: number, d: number, mat: StandardMaterial): Mesh {
  const zf = new Vector4(0, 0, w / WALL_TU, h / WALL_TV);
  const xf = new Vector4(0, 0, d / WALL_TU, h / WALL_TV);
  const yf = new Vector4(0, 0, w / WALL_TU, d / WALL_TU);
  const m = MeshBuilder.CreateBox(name, { width: w, height: h, depth: d, faceUV: [zf, zf, xf, xf, yf, yf] }, scene);
  m.material = mat;
  m.isPickable = false;
  return m;
}

interface Opening { at: number; w: number; sill: number; head: number }

/** One straight wall, centred on its line, with window openings. `axis`
 *  'x' runs along X at z = c; 'z' along Z at x = c. */
function buildWall(
  scene: Scene, name: string, axis: 'x' | 'z', c: number, from: number, to: number,
  openings: Opening[], mat: StandardMaterial, dado: StandardMaterial | null, inward: number,
): void {
  const H = HALL.height;
  const T = HALL.thick;
  const put = (m: Mesh, a: number, y: number) => {
    if (axis === 'x') m.position.set(a, y, c);
    else {
      m.position.set(c, y, a);
      m.rotation.y = Math.PI / 2;
    }
  };
  const sorted = [...openings].sort((p, q) => p.at - q.at);
  let cur = from;
  let i = 0;
  for (const o of sorted) {
    const l = o.at - o.w / 2;
    const r = o.at + o.w / 2;
    if (l > cur) put(wallBox(scene, `${name}:p${i++}`, l - cur, H, T, mat), (cur + l) / 2, H / 2);
    put(wallBox(scene, `${name}:sill${i}`, o.w, o.sill, T, mat), o.at, o.sill / 2);
    put(wallBox(scene, `${name}:head${i++}`, o.w, H - o.head, T, mat), o.at, (o.head + H) / 2);
    cur = r;
  }
  if (to > cur) put(wallBox(scene, `${name}:p${i++}`, to - cur, H, T, mat), (cur + to) / 2, H / 2);
  if (dado) {
    const band = MeshBuilder.CreateBox(`${name}:dado`, { width: to - from, height: 1.15, depth: 0.02 }, scene);
    band.material = dado;
    band.isPickable = false;
    const off = (T / 2 + 0.011) * inward;
    if (axis === 'x') band.position.set((from + to) / 2, 0.575, c + off);
    else {
      band.position.set(c + off, 0.575, (from + to) / 2);
      band.rotation.y = Math.PI / 2;
    }
  }
}

/** The daylight seen through a window: an unlit pane, a stone mullion. */
function windowPane(scene: Scene, name: string, pos: Vector3, yaw: number, o: Opening, stone: StandardMaterial): void {
  const sky = new StandardMaterial(`${name}:skyMat`, scene);
  sky.disableLighting = true;
  sky.emissiveColor = new Color3(0.86, 0.88, 0.86);
  const pane = MeshBuilder.CreatePlane(`${name}:pane`, { width: o.w, height: o.head - o.sill }, scene);
  pane.material = sky;
  pane.position.copyFrom(pos);
  pane.position.y = (o.head + o.sill) / 2;
  pane.rotation.y = yaw;
  pane.isPickable = false;
  const mull = MeshBuilder.CreateBox(`${name}:mullion`, { width: 0.09, height: o.head - o.sill, depth: 0.16 }, scene);
  mull.material = stone;
  mull.position.copyFrom(pane.position);
  mull.rotation.y = yaw;
  const tran = MeshBuilder.CreateBox(`${name}:transom`, { width: o.w, height: 0.08, depth: 0.16 }, scene);
  tran.material = stone;
  tran.position.copyFrom(pane.position);
  tran.position.y = o.sill + (o.head - o.sill) * 0.66;
  tran.rotation.y = yaw;
}

export function buildHall(scene: Scene, camTarget: () => Vector3): Hall {
  // An autumn afternoon: the sun low in the south-west, so it comes in
  // through the west window and lies across the floor toward the hearth.
  noteDate('1350-10-08');
  noteClock('15:10');
  const atmos = installAtmosphere(scene, { tier: 'interior', indoor: true });
  atmos.setScale(EXTENT);

  // --- floor: the game's flagstone, world-planar UVs (x * 0.5, as InteriorTier)
  const floor = MeshBuilder.CreateGround('floors:hall', {
    width: HALL.maxX - HALL.minX, height: HALL.maxZ - HALL.minZ, subdivisions: 4,
  }, scene);
  const fp = floor.getVerticesData(VertexBuffer.PositionKind)!;
  const uv: number[] = [];
  for (let i = 0; i < fp.length; i += 3) uv.push(fp[i] * 0.5, fp[i + 2] * 0.5);
  floor.setVerticesData(VertexBuffer.UVKind, uv);
  floor.material = floorMaterial(scene, 'stone');
  floor.isPickable = false;

  // --- walls: the hall's limewash over the game's plaster texture, and the
  // red-ochre dado a castle hall wears
  const finish = wallFinishFor('hall', 'plaster', 'hall');
  const wall = new StandardMaterial('mat:walls:hall', scene);
  wall.diffuseColor = Color3.FromHexString(finish.base);
  wall.diffuseTexture = wallTexture(scene, 'plaster');
  wall.ambientTexture = wall.diffuseTexture;
  wall.ambientColor = Color3.White();
  wall.specularColor = new Color3(0.06, 0.055, 0.05);
  wall.specularPower = 8;
  wall.maxSimultaneousLights = 8;
  const dado = new StandardMaterial('mat:walls:dado', scene);
  dado.diffuseColor = Color3.FromHexString(finish.dado ?? '#7E3B32');
  dado.diffuseTexture = wallTexture(scene, 'plaster');
  dado.ambientColor = Color3.White();
  dado.specularColor = Color3.Black();
  dado.maxSimultaneousLights = 8;
  const stone = new StandardMaterial('mat:hall:stone', scene);
  stone.diffuseColor = PALETTE.stone.clone();
  stone.diffuseTexture = wallTexture(scene, 'stone');
  stone.ambientColor = Color3.White();
  stone.specularColor = Color3.Black();
  stone.maxSimultaneousLights = 8;

  const backWin: Opening[] = [
    { at: -1.2, w: 1.1, sill: 1.5, head: 3.7 },
    { at: 4.2, w: 1.1, sill: 1.5, head: 3.7 },
  ];
  const westWin: Opening[] = [{ at: -1.6, w: 1.0, sill: 1.3, head: 3.5 }];
  const T = HALL.thick;
  buildWall(scene, 'wall:back', 'x', HALL.maxZ, HALL.minX - T / 2, HALL.maxX + T / 2, backWin, wall, dado, -1);
  buildWall(scene, 'wall:west', 'z', HALL.minX, HALL.minZ, HALL.maxZ - T / 2, westWin, wall, dado, 1);
  buildWall(scene, 'wall:east', 'z', HALL.maxX, HALL.minZ, HALL.maxZ - T / 2, [], wall, dado, -1);
  for (const o of backWin) {
    windowPane(scene, `win:back:${o.at}`, new Vector3(o.at, 0, HALL.maxZ + T / 2 - 0.02), Math.PI, o, stone);
  }
  for (const o of westWin) {
    windowPane(scene, `win:west:${o.at}`, new Vector3(HALL.minX - T / 2 + 0.02, 0, o.at), -Math.PI / 2, o, stone);
  }

  // --- the hearth's light, exactly as InteriorTier makes it
  const hearthAt = new Vector3(HALL.maxX - T / 2 - 0.5, 0, 0.6);
  const hearthLight = new PointLight('hearthLight', hearthAt.add(new Vector3(0, 1.7, 0)), scene);
  hearthLight.diffuse = PALETTE.ember;
  hearthLight.intensity = 1.25;
  hearthLight.range = 9;

  // --- the room's furniture, from the game's own SPECS
  const props = new PropKit(scene);
  const face = (dx: number, dz: number) => Math.atan2(dx, dz);
  props.place('Hearth', 0, hearthAt.x, 0, hearthAt.z, face(-1, 0));
  props.place('Refectory Table', 0, TABLE.x, 0, TABLE.z, 0);
  props.place('Bench', 0, BENCH.x, 0, BENCH.z, Math.PI / 2);
  props.place('Tapestry', 0, TABLE.x, 0, HALL.maxZ - T / 2 - 0.03, Math.PI);
  props.place('Sconce', 0, -3.4, 0, HALL.maxZ - T / 2, Math.PI);
  props.place('Sconce', 0, 2.9, 0, HALL.maxZ - T / 2, Math.PI);
  props.place('Sconce', 0, HALL.minX + T / 2, 0, 2.6, face(1, 0));
  props.place('Chest', 0, -4.9, 0, 3.6, face(1, -0.3));
  props.showLevel(0);
  const fire = new FireLights(scene, props.flames(), {
    count: 1,
    target: () => camTarget(),
    eligible: (src) => Math.hypot(src.x - hearthAt.x, src.z - hearthAt.z) > 1.2,
    gain: () => 0.3 + 0.7 * Math.min(1, Math.max(0, (atmos.state.night - 0.2) / 0.5)),
  });

  // --- the sun through the windows (the real pools + spot lights)
  const wl = new WindowLight(scene);
  const wins: WindowLike[] = [
    ...westWin.map((o) => ({ x: HALL.minX, z: o.at, w: o.w, nx: -1, nz: 0, head: o.head, sill: o.sill })),
    ...backWin.map((o) => ({ x: o.at, z: HALL.maxZ, w: o.w, nx: 0, nz: 1, head: o.head, sill: o.sill })),
  ];
  wl.setWindows(wins, 0);
  wl.refresh(atmos.state);

  const seatY = propSurfaces('bench').seatY ?? 0.46;
  return {
    atmos,
    seatY,
    props,
    update() {
      void fire;
    },
  };
}

// ---------------------------------------------------------------------------
// Contact shadows: the figures cast none (neither do today's ghosts), so a
// soft blob under the feet is what stands them ON the floor — and, under the
// glider, what says he is off it. One quad, thin-instanced: one draw call.
// ---------------------------------------------------------------------------

export class Blobs {
  private readonly quad: Mesh;
  private readonly mats: number[] = [];
  private readonly cols: number[] = [];

  constructor(scene: Scene) {
    const tex = new DynamicTexture('mq:blobTex', 128, scene, true);
    const g = tex.getContext() as CanvasRenderingContext2D;
    const grd = g.createRadialGradient(64, 64, 2, 64, 64, 63);
    grd.addColorStop(0, 'rgba(0,0,0,1)');
    grd.addColorStop(0.45, 'rgba(0,0,0,0.6)');
    grd.addColorStop(1, 'rgba(0,0,0,0)');
    g.fillStyle = grd;
    g.fillRect(0, 0, 128, 128);
    tex.update();
    tex.hasAlpha = true;
    const m = new StandardMaterial('mq:blobMat', scene);
    m.diffuseTexture = tex;
    m.useAlphaFromDiffuseTexture = true;
    m.disableLighting = true;
    m.emissiveColor = new Color3(0.02, 0.015, 0.01);
    m.diffuseColor = Color3.Black();
    m.zOffset = -2;
    this.quad = MeshBuilder.CreateGround('mq:blobs', { width: 1, height: 1 }, scene);
    this.quad.material = m;
    this.quad.isPickable = false;
    this.quad.alphaIndex = 0;
    this.quad.alwaysSelectAsActiveMesh = true;
  }

  add(x: number, z: number, sx: number, sz: number, yaw: number, alpha: number, y = 0.012): void {
    Matrix.Compose(new Vector3(sx, 1, sz), Quaternion.FromEulerAngles(0, yaw, 0), new Vector3(x, y, z))
      .copyToArray(this.mats, this.mats.length);
    this.cols.push(1, 1, 1, alpha);
  }

  setMask(mask: number): void {
    this.quad.layerMask = mask;
  }

  commit(): void {
    if (this.mats.length === 0) {
      this.quad.setEnabled(false);
      return;
    }
    this.quad.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16, true);
    this.quad.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4, true);
  }
}
