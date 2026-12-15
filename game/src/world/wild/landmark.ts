import type { AbstractMesh, Scene } from '@babylonjs/core';
import { Color3, DynamicTexture, Mesh, MeshBuilder, PointLight, StandardMaterial, Vector3, VertexData } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { WX, archAlpha } from '../../render/archSurface';
import { rawImageProcessing } from '../../render/palette';
import { ROOF, WALL, settlementKit } from '../../render/settlementKit';
import { createArchDoor, createArchRing, createDoor, createDrum, createEavedCone, createTympanum, createWindow, frontWinding } from '../../render/settlementMeshes';
import { createHurdle, createWoodpile } from '../../render/settlementProps';
import type { SnowState } from '../../render/snowCover';
import { addSnow } from '../../render/snowCover';
import { type KitGroup, isWallKit, kitCourses, kitGroup, kitSeed, wallKitOutdoorMaterial } from '../../render/wallKits';
import type { WallKitName } from '../../net/BackendAPI';
import type { WildLandmark, WildMass, WildWorkState, XZ } from './layout';
import { rngOf } from './layout';
import type { MillDrive } from '../machines/drive';
import { type Spinner, buildSails } from './mill';

/**
 * THE LANDMARK'S EXTERIOR — the building as the lord sees it riding up,
 * drawn with the SETTLEMENT KIT (render/settlementKit.ts: the same wall and
 * roof materials, painted courses, weathering and bump as the towns and the
 * castles the user likes), shaped from the server's `massing`
 * (db/landmark_plans.exterior_of, turned into the local frame by db/wild_map):
 *
 *   box      walls of the landmark's material (timber boards, ashlar, rough
 *            rubble) to its eaves `h`, a pitched roof along `ridge` — thatch,
 *            slate or turf — with real slabs, eaves, a ridge and gable ends;
 *            windows on the eaves walls, the door on the face the door is on,
 *            a chimney stack on a gable (not under turf);
 *   lean_to  a lower block: its roof falls from `h` against the wall it leans
 *            on down to `h_low`, toward `low_dir`;
 *   tower    a ROUND TAPERING tower on a rubble plinth, string courses, slit
 *            windows climbing round it with the stair. Roof `gallery` is a
 *            lighthouse's crown, built to the server's numbers so the rooms
 *            inside fit: the shaft runs up to the corbelled gallery whose deck
 *            top is `deck_y` (the gallery storey's floor), `deck_r` out, an iron
 *            railing `parapet` high, the glazed lantern (`lantern_r`,
 *            `lantern_h`) with its mullions, a lead cap (`cap_h`), a ball and a
 *            vane — and the GREAT LAMP burning inside (a real point light after
 *            dark, a glow you can see from the downs). `slate`/`thatch`/`turf`
 *            a conical cap; `none` a broken stump.
 *
 *   headframe  (S2, a Mine Shaft) a four-post timber headframe over the
 *            shaft: legs battered in to a head frame under the sheave, girts
 *            and cross braces in every face, the back stays leaning to the
 *            ground toward the windlass, the SHEAVE WHEEL at the top (`h` is
 *            its axle) with its rope down into the shaft collar — a square
 *            timber-lined opening, dark — and back to the windlass;
 *   (an alpine cabin: a steep roof with heavy eaves, its lower storey of
 *   stone and its upper of timber — `material_upper` — snow load on the roof
 *   in winter by the kit's own snow)
 *
 * S3b, the lowland built landmarks and the branch kinds:
 *   a WATCH TOWER (a tower of `material` timber, roof `none`, a `parapet`:
 *            the Ranger's Outpost) is a timber platform on four battered
 *            legs, braced, a plank deck with a hatch, a parapet rail with a
 *            boarded breastwork, and a ladder up to the hatch;
 *   a WINDMILL (a tower beside `sails`) is a tapering stone or timber tower
 *            (its rooms' boxes stand inside it and are not drawn), a low cap
 *            on a curb with a finial, the tailpole down its back to the
 *            ground, and the SAILS (wild/mill.ts) turning slowly on the
 *            windward face;
 *   a MONASTERY's bell tower has its belfry openings and a cross;
 *   a FARMSTEAD's barn (its taller box) has wide double doors toward the
 *            yard and no windows or chimney;
 *   any block's own `material` overrides the landmark's (a timber tower by
 *            a stone lodge).
 * The clamps, palisades and the mill wheel stand outside the shell: they are
 * wild/works.ts's. An unknown shape is skipped with a console warning, never
 * drawn as a box.
 *
 * The frame is the server's: a block's `w` runs along (cos yaw, sin yaw) and
 * its `d` along (−sin yaw, cos yaw), yaw in DEGREES; the front (the door's
 * side) faces −d, i.e. `door_dir`.
 *
 * Kind dressing is left to the game's own props when the layout comes from
 * the server (it stands the fold's Hurdle Pens, the Woodpile and the Log Stack
 * as props): the renderer adds only what no prop draws (a hide-drying frame).
 * A layout with no `pens` key (the contract's older shape) gets the fold and
 * the woodpile drawn here.
 *
 * The SHELL: every piece is a shell mesh. `setLift(t)` lifts the roofs and
 * fades the walls (t 0 = whole, 1 = gone) so the rooms inside can show; the
 * integration drives it from the threshold.
 */

type V3 = [number, number, number];
const UP: V3 = [0, 1, 0];
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a: V3): V3 => {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};
const add3 = (a: V3, b: V3): V3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const scl3 = (a: V3, k: number): V3 => [a[0] * k, a[1] * k, a[2] * k];
const dot3 = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sub3 = (a: V3, b: V3): V3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];

class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(
    readonly mesh: Mesh,
    readonly colored: boolean,
    readonly roof = false,
    readonly casts = true,
  ) {
    mesh.isPickable = false;
  }
  put(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col?: readonly number[]): void {
    const az = cross(ax, ay);
    this.mats.push(ax[0] * sx, ax[1] * sx, ax[2] * sx, 0, ay[0] * sy, ay[1] * sy, ay[2] * sy, 0, az[0] * sz, az[1] * sz, az[2] * sz, 0, p[0], p[1], p[2], 1);
    if (this.colored) {
      const c = col ?? [1, 1, 1, 1];
      this.cols.push(c[0], c[1], c[2], c[3] ?? 1);
    }
  }
  commit(): boolean {
    if (!this.mats.length) {
      this.mesh.setEnabled(false);
      return false;
    }
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16, true);
    if (this.colored) this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4, true);
    this.mesh.thinInstanceRefreshBoundingInfo(false);
    return true;
  }
}

type RGB = readonly [number, number, number];

/** A unit right-angled wedge (a lean-to's end walls): the slope falls from x=-0.5 (top) to x=+0.5. */
function createWedge(scene: Scene, name: string): Mesh {
  const w = frontWinding();
  const P: number[] = [];
  const N: number[] = [];
  const I: number[] = [];
  const poly = (pts: V3[], n: V3) => {
    const b = P.length / 3;
    for (const p of pts) {
      P.push(p[0], p[1], p[2]);
      N.push(n[0], n[1], n[2]);
    }
    for (let i = 1; i + 1 < pts.length; i++) {
      const a = pts[0];
      const c = pts[i];
      const d = pts[i + 1];
      const cr = cross([c[0] - a[0], c[1] - a[1], c[2] - a[2]], [d[0] - a[0], d[1] - a[1], d[2] - a[2]]);
      if (dot3(cr, n) * w >= 0) I.push(b, b + i, b + i + 1);
      else I.push(b, b + i + 1, b + i);
    }
  };
  for (const z of [-0.5, 0.5]) poly([[-0.5, -0.5, z], [0.5, -0.5, z], [-0.5, 0.5, z]], [0, 0, Math.sign(z)]);
  const m = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = P;
  vd.normals = N;
  vd.indices = I;
  vd.applyToMesh(m);
  return m;
}

export interface LandmarkShell {
  meshes: AbstractMesh[];
  casters: AbstractMesh[];
  receivers: AbstractMesh[];
  setLift(t: number): void;
  setSky(s: AtmosState): void;
  dispose(): void;
}

const TINTS = {
  timber: [0.42, 0.34, 0.26] as RGB, // weathered, tarred in places
  stone: [0.86, 0.84, 0.78] as RGB, // pale limestone, the castles' white
  rubble: [0.64, 0.62, 0.57] as RGB,
  plinth: [0.6, 0.58, 0.54] as RGB,
  dressing: [0.72, 0.7, 0.64] as RGB,
  chimney: [0.6, 0.58, 0.54] as RGB,
  slate: [0.36, 0.36, 0.36] as RGB,
  thatch: [0.62, 0.53, 0.36] as RGB,
  turf: [0.33, 0.39, 0.19] as RGB,
  lead: [0.42, 0.43, 0.44] as RGB,
};

/** A block's frame: w along EX, d along EZ (the server's rotation; yaw in degrees). */
interface Frame {
  EX: V3;
  EZ: V3;
  at(cx: number, cz: number, lx: number, lz: number): V3;
}
function frameOf(yawDeg: number): Frame {
  const t = (yawDeg * Math.PI) / 180;
  const EX: V3 = [Math.cos(t), 0, Math.sin(t)];
  const EZ: V3 = [-Math.sin(t), 0, Math.cos(t)];
  return { EX, EZ, at: (cx, cz, lx, lz) => [cx + EX[0] * lx + EZ[0] * lz, 0, cz + EX[2] * lx + EZ[2] * lz] };
}

export function buildLandmark(
  scene: Scene,
  lm: WildLandmark,
  groundAt: (x: number, z: number) => number,
  snow: SnowState,
  /** A new-plan mill's drive (world/machines/drive.ts): its sails turn by it and stand reefed by it. */
  mill: MillDrive | null = null,
  /** The building's id: a stamped landmark's kit tints are picked by it, as
   *  its rooms' are (render/wallKits kitSeed). */
  kitSeedId = '',
  workState?: WildWorkState & { beacon_lit?: boolean },
): LandmarkShell {
  const cond = workState?.condition ?? 100;
  const [decayed, ruined] = [cond < 40, cond <= 0];
  const beaconDark = ruined || workState?.beacon_lit === false;
  const tintMul = ruined ? 0.74 : decayed ? 0.85 : 1;
  const col = (t: RGB, layer: number, wx: number = WX.NONE): number[] => [t[0] * tintMul, t[1] * tintMul, t[2] * tintMul, archAlpha(layer, wx)];
  const kit = settlementKit(scene);
  // weathering: rain streaks under the courses, damp at the foot, moss north
  kit.wallSurface.weather = decayed ? { streaks: 0.8, damp: 0.72, moss: 0.72 } : { streaks: 0.55, damp: 0.45, moss: 0.45 };
  addSnow(kit.roofMat, snow, { hold: 1.25, bias: 0.05 });
  addSnow(kit.wallMat, snow, { hold: 0.9 });
  addSnow(kit.detailMat, snow, { hold: 0.8 });
  const B = (m: Mesh, mat: StandardMaterial, colored: boolean, roof = false, casts = true) => {
    m.material = mat;
    return new Bucket(m, colored, roof, casts);
  };
  const walls = B(MeshBuilder.CreateBox('wild:lm:walls', { size: 1 }, scene), kit.wallMat, true);
  const trim = B(MeshBuilder.CreateBox('wild:lm:trim', { size: 1 }, scene), kit.wallMat, true);
  const tymp = B(createTympanum(scene, 'wild:lm:tymp'), kit.wallMat, true);
  const wedge = B(createWedge(scene, 'wild:lm:wedge'), kit.wallMat, true);
  const slabs = B(MeshBuilder.CreateBox('wild:lm:roof', { size: 1 }, scene), kit.roofMat, true, true);
  const cones = B(createEavedCone(scene, 'wild:lm:cone', 28), kit.roofMat, true, true);
  const windows = B(createWindow(scene, 'wild:lm:windows'), kit.detailMat, false, false, false);
  const doors = B(createDoor(scene, 'wild:lm:doors'), kit.detailMat, false, false, false);
  const archDoors = B(createArchDoor(scene, 'wild:lm:archDoors'), kit.detailMat, false, false, false);
  const archRings = B(createArchRing(scene, 'wild:lm:archRings'), kit.detailMat, true, false, false);
  const iron = B(MeshBuilder.CreateBox('wild:lm:iron', { size: 1 }, scene), kit.detailMat, true, true);
  const hurdles = B(createHurdle(scene, 'wild:lm:hurdles'), kit.detailMat, false);
  const woodpile = B(createWoodpile(scene, 'wild:lm:woodpile'), kit.detailMat, false);
  const buckets = [walls, trim, tymp, wedge, slabs, cones, windows, doors, archDoors, archRings, iron, hurdles, woodpile];
  // drums: one source per taper (a drum's top ratio lives in its mesh)
  const drums = new Map<string, Bucket>();
  const drum = (top: number, roof = false): Bucket => {
    const key = `${top.toFixed(3)}:${roof}`;
    let b = drums.get(key);
    if (!b) {
      b = B(createDrum(scene, `wild:lm:drum:${key}`, 32, top), roof ? kit.roofMat : kit.wallMat, true, roof);
      drums.set(key, b);
      buckets.push(b);
    }
    return b;
  };

  // THE WALL KIT OUTSIDE AS INSIDE (Argon P1 diff F8.2). A stamped v2
  // landmark names the kit its rooms are built of (`kit`; `kit_upper` for an
  // upper storey of another stuff): its walls, gables and lean-to ends are
  // painted of that kit — the same painted layers, tints and world-height
  // courses as the rooms (render/wallKits), on an outdoor material of their
  // own — so the threshold no longer turns dark boards into cream wattle.
  // The massing, plinths, chimneys, doors and windows are as ever. No kit (a
  // v1 landmark, an older server, a name this client does not know): the
  // landmark's `material` exactly as before.
  const lmKit: WallKitName | null = isWallKit(lm.kit) ? lm.kit : null;
  const lmKitUpper: WallKitName | null = isWallKit(lm.kit_upper) ? lm.kit_upper : null;
  const kitTone = kitSeed(kitSeedId);
  const kitBuckets = new Map<string, Bucket>();
  const kitBucket = (group: KitGroup, part: 'walls' | 'tymp' | 'wedge'): Bucket => {
    const key = `${group}:${part}`;
    let b = kitBuckets.get(key);
    if (!b) {
      const out = wallKitOutdoorMaterial(scene, group);
      if (!out.mat.metadata?.lmSnow) {
        out.surface.weather = { ...kit.wallSurface.weather };
        addSnow(out.mat, snow, { hold: 0.9 });
        out.mat.metadata = { ...(out.mat.metadata ?? {}), lmSnow: true };
      }
      const name = `wild:lm:kit:${key}`;
      const mesh = part === 'walls'
        ? MeshBuilder.CreateBox(name, { size: 1 }, scene)
        : part === 'tymp' ? createTympanum(scene, name) : createWedge(scene, name);
      b = B(mesh, out.mat, true);
      kitBuckets.set(key, b);
      buckets.push(b);
    }
    return b;
  };
  /** The kit's top course's colour (a gable or a lean-to's end over it). */
  const kitTopCol = (k: WallKitName, h: number): number[] => {
    const cs = kitCourses(k, h, kitTone);
    const c = cs[cs.length - 1];
    return col(c.tint, c.layer, WX.HIGH);
  };
  /** A block's walls of a kit, course by course: from `base` (its foot, the
   *  ground) to `top`, the courses measured from the floor `floorY` as the
   *  rooms' are; the lowest takes the foot's weathering. */
  const kitWalls = (k: WallKitName, ax: V3, w: number, d: number, x: number, z: number,
    base: number, floorY: number, top: number, wxFoot: number): void => {
    const cs = kitCourses(k, Math.max(0.05, top - floorY), kitTone);
    const b = kitBucket(kitGroup(k), 'walls');
    cs.forEach((c, i) => {
      const y0 = i === 0 ? base : floorY + c.y0;
      const y1 = i === cs.length - 1 ? top : floorY + c.y1;
      if (y1 - y0 < 0.01) return;
      b.put(ax, UP, w, y1 - y0, d, [x, (y0 + y1) / 2, z], col(c.tint, c.layer, i === 0 ? wxFoot : WX.NONE));
    });
  };
  /** The kit the block being built is painted of (null: its material). */
  let wallKit: WallKitName | null = null;

  let pad = lm.pad_y;
  const layerOf = (mat: WildLandmark['material']) => (mat === 'timber' ? WALL.BOARD : mat === 'stone' ? WALL.ASHLAR : WALL.ROUGH);
  // per block: a sea cave's store beside its mouth is a TIMBER lean-to whatever the cave is (S1b)
  let blockMat: WildLandmark['material'] = lm.material;
  let wallLayer = layerOf(blockMat);
  let wallTint = TINTS[blockMat];
  const isCave = lm.massing.some((m) => m.shape === 'cave_mouth');
  const alpine = /alpine/i.test(lm.kind);
  // S3b: a windmill's rooms stand inside its tower (their boxes are not drawn: their corners poked through the drum)
  const sailsBlk = lm.massing.find((m) => m.shape === 'sails') ?? null;
  const millTower = sailsBlk
    ? (lm.massing.filter((m) => m.shape === 'tower').sort((a, b) => Math.hypot(a.x - sailsBlk.x, a.z - sailsBlk.z) - Math.hypot(b.x - sailsBlk.x, b.z - sailsBlk.z))[0] ?? null)
    : null;
  const hidden = new Set<WildMass>();
  if (millTower) {
    const rb = millTower.r_base ?? millTower.w / 2;
    for (const m of lm.massing) if (m.shape === 'box' && Math.hypot(m.x - millTower.x, m.z - millTower.z) < rb) hidden.add(m);
  }
  const monastery = /monaster|abbey|priory/i.test(lm.kind);
  // a farmstead's barn: its taller box (the byre and barn stand higher than the house)
  const farmBoxes = /farm/i.test(lm.kind) ? lm.massing.filter((m) => m.shape === 'box') : [];
  const barn = farmBoxes.length >= 2 ? farmBoxes.reduce((a, b) => (b.h > a.h ? b : a)) : null;
  const spinners: Spinner[] = [];
  const r = rngOf(4441);
  const extras: Mesh[] = [];
  const fixed: Mesh[] = [];
  const fromServer = Array.isArray(lm.pens);
  const doorDir: V3 = lm.door_dir
    ? norm([lm.door_dir[0], 0, lm.door_dir[1]])
    : norm([Math.sin((lm.yaw * Math.PI) / 180), 0, -Math.cos((lm.yaw * Math.PI) / 180)]);
  interface Lamp {
    light: PointLight;
    glow: Mesh;
    glass: StandardMaterial;
    flame: StandardMaterial;
    flameMesh: Mesh;
  }
  const lampBox: { v: Lamp | null } = { v: null };

  /** Lowest ground under a set of points, for a plinth that never floats. */
  const footY = (pts: V3[]) => Math.min(pad, ...pts.map((p) => groundAt(p[0], p[2]))) - 0.45;

  /** The door: the mass whose outline is nearest the door point owns it — a
   *  BUILDING's (the water works are drawn by wild/waterworks.ts, and a sea
   *  cave's mouth by wild/cave.ts: its door is the dark arch itself; a mine's
   *  adit is its door the same way, and a headframe is never one). */
  let doorOwner = -1;
  if (!lm.massing.some((m) => m.shape === 'cave_mouth' || m.shape === 'adit')) {
    let bd = Infinity;
    lm.massing.forEach((m, i) => {
      if (!isBuilding(m) || m.shape === 'headframe' || hidden.has(m)) return;
      const d = massDist(m, lm.door, m.yaw ?? lm.yaw);
      if (d < bd) {
        bd = d;
        doorOwner = i;
      }
    });
  }

  lm.massing.forEach((m, mi) => {
    if (!isBuilding(m) || hidden.has(m)) return;
    pad = m.pad_y ?? lm.pad_y; // (estates-scene2: a block on its own ground)
    blockMat = isCave && m.shape === 'lean_to' ? 'timber' : (m.material ?? lm.material);
    if (!(blockMat in TINTS)) blockMat = lm.material;
    wallLayer = layerOf(blockMat);
    wallTint = TINTS[blockMat];
    // the kit paints the landmark's own houses: its boxes and lean-tos of
    // its own material (a sea cave's: the timber store by its mouth), never
    // a tower, a headframe or a block of another stuff
    wallKit = lmKit && (m.shape === 'box' || m.shape === 'lean_to')
      && (isCave ? m.shape === 'lean_to' : !m.material || m.material === lm.material)
      ? lmKit : null;
    if (m.shape === 'tower' && m.roof === 'none' && blockMat === 'timber' && (m.parapet ?? 0) > 0) buildWatchTower(m);
    else if (m.shape === 'tower') buildTower(m, mi === doorOwner);
    else if (m.shape === 'lean_to') buildLeanTo(m, mi === doorOwner);
    else if (m.shape === 'headframe') buildHeadframe(m);
    else buildBox(m, mi === doorOwner);
  });
  pad = lm.pad_y;
  dressKind();

  function roofSpec(roof: WildMass['roof']): { layer: number; tint: RGB; pitch: number; eave: number; thick: number } | null {
    // an alpine cabin's roof is steep and its eaves heavy and deep (the snow slides off them clear of the walls)
    if (alpine && roof !== 'none' && roof !== 'gallery') {
      const base = roof === 'thatch' ? ROOF.THATCH : ROOF.SLATE;
      return { layer: base, tint: roof === 'thatch' ? TINTS.thatch : TINTS.slate, pitch: (52 * Math.PI) / 180, eave: 0.95, thick: roof === 'thatch' ? 0.42 : 0.26 };
    }
    if (roof === 'slate') return { layer: ROOF.SLATE, tint: TINTS.slate, pitch: (40 * Math.PI) / 180, eave: 0.35, thick: 0.14 };
    if (roof === 'thatch') return { layer: ROOF.THATCH, tint: TINTS.thatch, pitch: (50 * Math.PI) / 180, eave: 0.5, thick: 0.4 };
    if (roof === 'turf') return { layer: ROOF.THATCH, tint: TINTS.turf, pitch: (30 * Math.PI) / 180, eave: 0.3, thick: 0.35 };
    return null;
  }

  /** Walls of a block, its plinth, its windows on the given faces and the door when it owns it.
   *  `lift`: a floor raised on stilts (the walls stand from pad + lift; the
   *  stilts, the floor frame and the steps are wild/waterworks.ts's). */
  function blockWalls(m: WildMass, f: Frame, eaves: number, ownsDoor: boolean, windowAxis: 'w' | 'd' | 'none', lift = 0): void {
    const hw = m.w / 2;
    const hd = m.d / 2;
    const corners = [f.at(m.x, m.z, -hw, -hd), f.at(m.x, m.z, hw, -hd), f.at(m.x, m.z, hw, hd), f.at(m.x, m.z, -hw, hd)];
    const base = lift > 0 ? pad + lift : footY(corners);
    const pad0 = pad + lift;
    const top = pad0 + eaves;
    if (wallKit) kitWalls(wallKit, f.EX, m.w, m.d, m.x, m.z, base, pad0, top, lift > 0 ? WX.NONE : WX.FOOT);
    else walls.put(f.EX, UP, m.w, top - base, m.d, [m.x, (top + base) / 2, m.z], col(wallTint, wallLayer, lift > 0 ? WX.NONE : WX.FOOT));
    // (a kit with its own footing — stone, turf on stone, cob on its plinth — wants no rubble skirt)
    const plinthed = wallKit ? kitGroup(wallKit) === 'timber' && wallKit !== 'stone_timber' : blockMat === 'timber';
    if (plinthed && lift <= 0) trim.put(f.EX, UP, m.w + 0.16, pad + 0.35 - base, m.d + 0.16, [m.x, (pad + 0.35 + base) / 2, m.z], col(TINTS.plinth, WALL.RUBBLE, WX.FOOT));
    const faces: { lx: number; lz: number; n: V3; t: V3; len: number; axis: 'w' | 'd' }[] = [
      { lx: 0, lz: -hd, n: scl3(f.EZ, -1), t: f.EX, len: m.w, axis: 'w' },
      { lx: 0, lz: hd, n: f.EZ, t: f.EX, len: m.w, axis: 'w' },
      { lx: -hw, lz: 0, n: scl3(f.EX, -1), t: f.EZ, len: m.d, axis: 'd' },
      { lx: hw, lz: 0, n: f.EX, t: f.EZ, len: m.d, axis: 'd' },
    ];
    let doorFace = -1;
    let doorAlong = 0;
    if (ownsDoor) {
      let best = -Infinity;
      faces.forEach((fc, i) => {
        const fp = f.at(m.x, m.z, fc.lx, fc.lz);
        const off = Math.abs((lm.door[0] - fp[0]) * fc.n[0] + (lm.door[1] - fp[2]) * fc.n[2]);
        const score = dot3(fc.n, doorDir) * 2 - off;
        if (score > best) {
          best = score;
          doorFace = i;
        }
      });
      const fc = faces[doorFace];
      const fp = f.at(m.x, m.z, fc.lx, fc.lz);
      doorAlong = (lm.door[0] - fp[0]) * fc.t[0] + (lm.door[1] - fp[2]) * fc.t[2];
      doorAlong = Math.max(-fc.len / 2 + 0.8, Math.min(fc.len / 2 - 0.8, doorAlong));
      const p = add3(fp, scl3(fc.t, doorAlong));
      const ax = cross(UP, fc.n);
      if (blockMat === 'stone') {
        archDoors.put(ax, UP, 1.15, 2.3, 1, [p[0], pad0, p[2]]);
        archRings.put(ax, UP, 1.15, 2.3, 0.3, [p[0], pad0, p[2]], [...TINTS.dressing, 1]);
      } else {
        doors.put(ax, UP, 1.0, Math.min(2.0, eaves - 0.3), 1, [p[0], pad0, p[2]]);
      }
    }
    if (windowAxis === 'none') return;
    faces.forEach((fc, i) => {
      if (fc.axis !== windowAxis && i !== doorFace) return;
      const fp = f.at(m.x, m.z, fc.lx, fc.lz);
      const spacing = 2.8;
      const count = Math.max(1, Math.floor((fc.len - 1.6) / spacing));
      const ax = cross(UP, fc.n);
      for (let k = 0; k < count; k++) {
        const along = (k - (count - 1) / 2) * spacing;
        if (i === doorFace && Math.abs(along - doorAlong) < 1.6) continue;
        const p = add3(fp, scl3(fc.t, along));
        const wh = blockMat === 'timber' ? 0.62 : 0.72;
        windows.put(ax, UP, wh * 0.85, wh, 1, [p[0], pad0 + Math.min(1.4, eaves * 0.45) + wh / 2, p[2]]);
      }
    });
  }

  function buildBox(m: WildMass, ownsDoor: boolean): void {
    const f = frameOf(m.yaw ?? lm.yaw);
    const ridge: 'w' | 'd' = m.ridge ?? (m.w >= m.d ? 'w' : 'd');
    const spec0 = roofSpec(m.roof);
    // the server's own pitch where it gives one (S2: the alpine cabin's 50-56 degrees)
    const spec = spec0 && typeof m.roof_pitch === 'number' && m.roof_pitch > 10 && m.roof_pitch < 75 ? { ...spec0, pitch: (m.roof_pitch * Math.PI) / 180 } : spec0;
    // a stilt hut's walls stand on the pad (its rooms' floor): the server sinks the ground under it instead
    const lift = 0;
    blockWalls(m, f, m.h, ownsDoor, m === barn ? 'none' : ridge, lift);
    if (m === barn) barnDoors(m, f, ridge);
    // AN UPPER STOREY OF ANOTHER STUFF (S2: an alpine cabin's timber over its
    // stone): the upper walls stand a hand proud of the lower, on a floor beam
    const upper = m.material_upper ?? (alpine && blockMat === 'stone' ? 'timber' : null);
    if (upper && upper !== blockMat && m.h > 3.2) {
      const split = pad + Math.min(2.7, m.h * 0.55);
      const top = pad + m.h;
      const ut = TINTS[upper];
      // (the upper storey's own kit where the server names one: an alpine
      // cabin's log loft over its drystone byre)
      const upperKit = wallKit ? lmKitUpper : null;
      if (upperKit) kitWalls(upperKit, f.EX, m.w + 0.12, m.d + 0.12, m.x, m.z, split, split, top, WX.HIGH);
      else walls.put(f.EX, UP, m.w + 0.12, top - split, m.d + 0.12, [m.x, (top + split) / 2, m.z], col(ut, layerOf(upper), WX.HIGH));
      trim.put(f.EX, UP, m.w + 0.26, 0.24, m.d + 0.26, [m.x, split + 0.04, m.z], col(TINTS.timber, WALL.BOARD, WX.HIGH));
      // its windows: small, shuttered, on the eaves walls
      const ax = ridge === 'w' ? f.EX : f.EZ;
      const nrm = ridge === 'w' ? f.EZ : f.EX;
      const len = ridge === 'w' ? m.w : m.d;
      const off = (ridge === 'w' ? m.d : m.w) / 2 + 0.07;
      const count = Math.max(1, Math.floor((len - 1.4) / 2.4));
      for (const sd of [-1, 1]) {
        for (let k = 0; k < count; k++) {
          const along = (k - (count - 1) / 2) * 2.4;
          const pW: V3 = [m.x + ax[0] * along + nrm[0] * off * sd, split + (top - split) * 0.55, m.z + ax[2] * along + nrm[2] * off * sd];
          windows.put(cross(UP, scl3(nrm, sd)), UP, 0.5, 0.58, 1, pW);
        }
      }
      const keepT = wallTint;
      const keepL = wallLayer;
      const keepK = wallKit;
      wallTint = ut;
      wallLayer = layerOf(upper);
      wallKit = upperKit;
      if (spec) gable(m, f, pad + lift + m.h, ridge, spec);
      wallTint = keepT;
      wallLayer = keepL;
      wallKit = keepK;
      return;
    }
    if (spec) gable(m, f, pad + lift + m.h, ridge, spec);
  }

  /** A mine's HEADFRAME over its shaft (S2). */
  function buildHeadframe(m: WildMass): void {
    const f = frameOf(m.yaw ?? lm.yaw);
    const H = Math.max(6, m.h);
    const hw = Math.max(1.5, m.w / 2);
    const g0 = Math.min(pad, groundAt(m.x, m.z));
    const timber = (a: V3, b: V3, d: number, k = 1) => {
      const v: V3 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
      const len = Math.hypot(v[0], v[1], v[2]);
      if (len < 1e-3) return;
      const ay = scl3(v, 1 / len);
      const ax = norm(Math.abs(ay[1]) > 0.95 ? cross(f.EZ, ay) : cross(UP, ay));
      const t = TINTS.timber;
      trim.put(ax, ay, d, len, d, scl3(add3(a, b), 0.5), col([t[0] * k, t[1] * k, t[2] * k], WALL.BOARD, WX.HIGH));
    };
    const P = (lx: number, y: number, lz: number): V3 => {
      const p = f.at(m.x, m.z, lx, lz);
      return [p[0], y, p[2]];
    };
    // the legs, battered in to the head frame under the sheave
    const top = g0 + H - 0.7;
    const hwT = hw * 0.42;
    const corners: [number, number][] = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    const foot = (c: [number, number]) => {
      const p = P(c[0] * hw, 0, c[1] * hw);
      return [p[0], groundAt(p[0], p[2]) - 0.3, p[2]] as V3;
    };
    const head = (c: [number, number]) => P(c[0] * hwT, top, c[1] * hwT);
    for (const c of corners) timber(foot(c), head(c), 0.3);
    // girts at three heights, and cross braces in every face between them
    const at = (c: [number, number], t: number): V3 => {
      const a = foot(c);
      const b = head(c);
      return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
    };
    const levels = [0.08, 0.38, 0.68, 1];
    for (let i = 0; i < 4; i++) {
      const c0 = corners[i];
      const c1 = corners[(i + 1) % 4];
      for (const t of levels) timber(at(c0, t), at(c1, t), t === 1 ? 0.3 : 0.2);
      for (let k = 0; k + 1 < levels.length; k++) {
        timber(at(c0, levels[k]), at(c1, levels[k + 1]), 0.14, 0.92);
        timber(at(c1, levels[k]), at(c0, levels[k + 1]), 0.14, 0.92);
      }
    }
    // the back stays: two long struts from the head down to the ground toward the windlass (+EZ)
    const backL = H * 0.75;
    for (const sd of [-1, 1]) {
      const a = P(sd * hwT, top - 0.2, hwT);
      const q = P(sd * hw * 0.9, 0, hw + backL);
      timber(a, [q[0], groundAt(q[0], q[2]) - 0.3, q[2]], 0.28);
    }
    // the sheave: a wheel on its axle bearings over the head frame, its plane along EZ
    const R = Math.min(1.4, Math.max(0.9, H * 0.11));
    const axle = P(0, g0 + H, 0);
    for (const sd of [-1, 1]) timber(P(sd * hwT, top, -hwT), P(sd * hwT * 0.35, g0 + H - 0.05, 0), 0.22);
    const wheelAx = f.EX;
    drum(1).put(f.EZ, wheelAx, R * 2, 0.16, R * 2, axle, col(TINTS.timber, WALL.BOARD, WX.HIGH));
    iron.put(f.EZ, wheelAx, 0.22, hwT * 2 + 0.3, 0.22, axle, [0.18, 0.17, 0.16, 1]);
    for (let i = 0; i < 6; i++) {
      const a = (i / 6) * Math.PI;
      const dir: V3 = [f.EZ[0] * Math.cos(a), Math.sin(a), f.EZ[2] * Math.cos(a)];
      iron.put(wheelAx, dir, 0.08, R * 2 - 0.1, 0.08, axle, [0.3, 0.25, 0.2, 1]);
    }
    // the shaft collar: a square of heavy timbers round the opening, and the dark below
    const sh = Math.min(hw * 0.75, 1.3);
    for (let i = 0; i < 4; i++) {
      const c0 = corners[i];
      const c1 = corners[(i + 1) % 4];
      timber(P(c0[0] * (sh + 0.18), g0 + 0.12, c0[1] * (sh + 0.18)), P(c1[0] * (sh + 0.18), g0 + 0.12, c1[1] * (sh + 0.18)), 0.36);
    }
    const hole = MeshBuilder.CreateGround('wild:lm:shaft', { width: sh * 2, height: sh * 2 }, scene);
    hole.rotation.y = -((m.yaw ?? lm.yaw) * Math.PI) / 180;
    hole.position.set(m.x, g0 + 0.06, m.z);
    const dark = new StandardMaterial('mat:wild:shaft', scene);
    dark.disableLighting = true;
    dark.diffuseColor = Color3.Black();
    dark.specularColor = Color3.Black();
    dark.emissiveColor = new Color3(0.02, 0.02, 0.018);
    hole.material = dark;
    hole.isPickable = false;
    fixed.push(hole);
    // the rope: from the sheave's front down into the shaft, and from its back to the windlass
    const ropeC = [0.36, 0.31, 0.24, 1];
    const front = add3(axle, scl3(f.EZ, -R * 0.98));
    const downTo: V3 = [front[0], g0 - 1.5, front[2]];
    rope(front, downTo, ropeC);
    const wl = P(0, 0, hw + backL * 0.85);
    const wy = groundAt(wl[0], wl[2]);
    const drumAt: V3 = [wl[0], wy + 0.95, wl[2]];
    rope(add3(axle, scl3(f.EZ, R * 0.98)), drumAt, ropeC);
    // the windlass: a log drum on two trestles, a crank
    timber(add3(drumAt, scl3(f.EX, -1.1)), add3(drumAt, scl3(f.EX, 1.1)), 0.42);
    for (const sd of [-1, 1]) {
      const c = add3(drumAt, scl3(f.EX, sd * 1.05));
      timber([c[0] + f.EZ[0] * 0.5, wy - 0.2, c[2] + f.EZ[2] * 0.5], c, 0.14);
      timber([c[0] - f.EZ[0] * 0.5, wy - 0.2, c[2] - f.EZ[2] * 0.5], c, 0.14);
    }
    const crank = add3(drumAt, scl3(f.EX, 1.3));
    timber(crank, [crank[0], crank[1] + 0.45, crank[2]], 0.06, 0.6);
  }

  function rope(a: V3, b: V3, c: number[]): void {
    const v: V3 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    const len = Math.hypot(v[0], v[1], v[2]);
    if (len < 1e-3) return;
    const ay = scl3(v, 1 / len);
    const ax = norm(Math.abs(ay[1]) > 0.95 ? cross([1, 0, 0], ay) : cross(UP, ay));
    iron.put(ax, ay, 0.045, len, 0.045, scl3(add3(a, b), 0.5), c);
  }

  function gable(m: WildMass, f: Frame, top: number, ridge: 'w' | 'd', spec: NonNullable<ReturnType<typeof roofSpec>>): void {
    const along = ridge === 'w';
    const Lr = along ? m.w : m.d;
    const Wa = along ? m.d : m.w;
    const half = Wa / 2;
    const tan = Math.tan(spec.pitch);
    const rise = half * tan;
    const yRidge = top + rise;
    const R = along ? f.EX : f.EZ;
    const A = along ? f.EZ : f.EX;
    const cos = Math.cos(spec.pitch);
    const sin = Math.sin(spec.pitch);
    const S = (half + spec.eave) / cos;
    const ov = spec.eave * 0.7;
    for (const s of [-1, 1]) {
      const n = norm([A[0] * s * sin, cos, A[2] * s * sin]);
      const eAcross = s * (half + spec.eave);
      const eY = top - spec.eave * tan;
      const mAcross = eAcross / 2;
      const mY = (eY + yRidge) / 2;
      const p: V3 = [m.x + A[0] * mAcross - n[0] * spec.thick * 0.5, mY - n[1] * spec.thick * 0.5, m.z + A[2] * mAcross - n[2] * spec.thick * 0.5];
      slabs.put(R, n, Lr + ov * 2, spec.thick, S, p, col(spec.tint, spec.layer));
    }
    const diag = norm([A[0], 1, A[2]]);
    const rs = spec.layer === ROOF.THATCH ? 0.5 : 0.24;
    slabs.put(R, diag, Lr + ov * 2 + 0.05, rs, rs, [m.x, yRidge + 0.02, m.z], col([spec.tint[0] * 0.8, spec.tint[1] * 0.8, spec.tint[2] * 0.8], spec.layer));
    if (wallKit) kitBucket(kitGroup(wallKit), 'tymp').put(R, UP, Lr, rise, Wa, [m.x, top + rise / 2, m.z], kitTopCol(wallKit, top - pad));
    else tymp.put(R, UP, Lr, rise, Wa, [m.x, top + rise / 2, m.z], col(wallTint, wallLayer, WX.HIGH));
    // a chimney stack on one gable (not under turf: a shepherd's fire smokes out by the door)
    if (m.roof !== 'turf' && m !== barn) {
      const end = (Lr / 2 - 0.55) * (r() < 0.5 ? -1 : 1);
      const c: V3 = [m.x + R[0] * end, 0, m.z + R[2] * end];
      const h0 = top - 0.5;
      const h1 = yRidge + 1.1;
      walls.put(R, UP, 0.9, h1 - h0, 0.75, [c[0], (h0 + h1) / 2, c[2]], col(TINTS.chimney, WALL.RUBBLE, WX.HIGH));
      trim.put(R, UP, 1.05, 0.14, 0.9, [c[0], h1, c[2]], col(TINTS.chimney, WALL.RUBBLE));
    }
  }

  function buildLeanTo(m: WildMass, ownsDoor: boolean): void {
    const f = frameOf(m.yaw ?? lm.yaw);
    // the way the roof falls: the server's low_dir, else away from the nearest block
    let L: V3;
    if (m.low_dir) L = norm([m.low_dir[0], 0, m.low_dir[1]]);
    else {
      let ox = 0;
      let oz = 0;
      let bd = Infinity;
      for (const o of lm.massing) {
        if (o === m) continue;
        const d = Math.hypot(o.x - m.x, o.z - m.z);
        if (d < bd) {
          bd = d;
          ox = m.x - o.x;
          oz = m.z - o.z;
        }
      }
      const lx = ox * f.EX[0] + oz * f.EX[2];
      const lz = ox * f.EZ[0] + oz * f.EZ[2];
      L = Math.abs(lx) >= Math.abs(lz) ? scl3(f.EX, Math.sign(lx) || 1) : scl3(f.EZ, Math.sign(lz) || 1);
    }
    const alongW = Math.abs(dot3(L, f.EX)) >= Math.abs(dot3(L, f.EZ));
    const D = alongW ? m.w : m.d; // the fall's run
    const Lr = alongW ? m.d : m.w; // along the eaves
    const R: V3 = alongW ? f.EZ : f.EX;
    const hHigh = m.h;
    const hLow = m.h_low ?? Math.max(1.8, m.h - D * 0.45);
    blockWalls(m, f, hLow, ownsDoor, 'none');
    const spec = roofSpec(m.roof === 'none' || m.roof === 'gallery' ? 'slate' : m.roof)!;
    const rise = Math.max(0.2, hHigh - hLow);
    const pitch = Math.atan(rise / D);
    // the end walls: a wedge from the low eave up to the high one
    if (wallKit) kitBucket(kitGroup(wallKit), 'wedge').put(L, UP, D, rise, Lr, [m.x, pad + hLow + rise / 2, m.z], kitTopCol(wallKit, hLow));
    else wedge.put(L, UP, D, rise, Lr, [m.x, pad + hLow + rise / 2, m.z], col(wallTint, wallLayer, WX.HIGH));
    const cos = Math.cos(pitch);
    const sin = Math.sin(pitch);
    const n = norm([L[0] * sin, cos, L[2] * sin]);
    const len = (D + spec.eave) / cos;
    const midAcross = spec.eave / 2; // the slab's centre, downhill of the block's
    const mY = pad + hLow + rise / 2 - (spec.eave * Math.tan(pitch)) / 2;
    const p: V3 = [m.x + L[0] * midAcross - n[0] * spec.thick * 0.5, mY - n[1] * spec.thick * 0.5, m.z + L[2] * midAcross - n[2] * spec.thick * 0.5];
    slabs.put(R, n, Lr + spec.eave, spec.thick, len, p, col(spec.tint, spec.layer));
  }

  function buildTower(m: WildMass, ownsDoor: boolean): void {
    const rb = m.r_base ?? m.w / 2;
    const rt = m.r_top ?? rb * 0.8;
    const ring: V3[] = [];
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2;
      ring.push([m.x + Math.cos(a) * rb, 0, m.z + Math.sin(a) * rb]);
    }
    const base = footY(ring);
    // its own stuff (S3b: a windmill's tower is stone or timber, whatever the landmark's)
    const stone = blockMat === 'timber' ? WALL.BOARD : blockMat === 'stone' ? WALL.ASHLAR : WALL.ROUGH;
    const isMill = m === millTower;
    const gallery = m.roof === 'gallery';
    const deckY = pad + (m.deck_y ?? m.h);
    // a bell tower standing in its church's roof rises clear of the ridge, so its belfry shows (S3b)
    let hEff = m.h;
    if (monastery && !gallery) {
      for (const o of lm.massing) {
        if (o.shape !== 'box' || massDist(o, [m.x, m.z], o.yaw ?? lm.yaw) > Math.max(o.w, o.d) || !insideBox(o, m.x, m.z, o.yaw ?? lm.yaw)) continue;
        const rs = roofSpec(o.roof);
        const ridgeY = o.h + (rs ? (Math.min(o.w, o.d) / 2) * Math.tan(rs.pitch) : 0);
        hEff = Math.max(hEff, ridgeY + 3.4);
      }
    }
    // the shaft runs up to the corbel under the deck (a plain tower: to its eaves)
    const shaftTop = gallery ? deckY - 1.0 : pad + hEff;
    const plinthTop = pad + 1.1;
    drum(0.96).put([1, 0, 0], UP, rb * 2.16, plinthTop - base, rb * 2.16, [m.x, (plinthTop + base) / 2, m.z], col(TINTS.plinth, WALL.ROUGH, WX.FOOT));
    const H = shaftTop - plinthTop;
    drum(rt / rb).put([1, 0, 0], UP, rb * 2, H, rb * 2, [m.x, plinthTop + H / 2, m.z], col(wallTint, stone, WX.COURSED));
    const radiusAt = (y: number) => rb + (rt - rb) * Math.min(1, Math.max(0, (y - plinthTop) / H));
    // string courses
    for (const fr of [0.38, 0.72]) {
      const y = plinthTop + H * fr;
      const rr = radiusAt(y) + 0.09;
      // (a timber tower's are dark rubbing strakes, not pale stone bands)
      if (blockMat === 'timber') drum(1).put([1, 0, 0], UP, rr * 2, 0.18, rr * 2, [m.x, y, m.z], col([0.3, 0.25, 0.2], WALL.BOARD, WX.HIGH));
      else drum(1).put([1, 0, 0], UP, rr * 2, 0.26, rr * 2, [m.x, y, m.z], col(TINTS.plinth, WALL.ASHLAR, WX.HIGH));
    }
    // the door, on the drum toward door_dir
    let doorA = Math.atan2(doorDir[2], doorDir[0]);
    if (ownsDoor) {
      const dp = lm.door;
      const a = Math.atan2(dp[1] - m.z, dp[0] - m.x);
      if (Number.isFinite(a) && Math.hypot(dp[1] - m.z, dp[0] - m.x) > rb * 0.5) doorA = a;
      const n: V3 = [Math.cos(doorA), 0, Math.sin(doorA)];
      const rr = radiusAt(pad + 1);
      const p: V3 = [m.x + n[0] * (rr - 0.12), pad, m.z + n[2] * (rr - 0.12)];
      const ax = cross(UP, n);
      if (blockMat === 'timber') doors.put(ax, UP, 1.1, 2.1, 1, p);
      else {
        archDoors.put(ax, UP, 1.2, 2.4, 1, p);
        archRings.put(ax, UP, 1.2, 2.4, 0.45, p, [...TINTS.dressing, 1]);
      }
    }
    // slit windows climbing with the stair
    for (let y = pad + 4.0, a = doorA + 1.3; y < shaftTop - 1.2; y += 2.9, a += 1.2) {
      const n: V3 = [Math.cos(a), 0, Math.sin(a)];
      const rr = radiusAt(y);
      windows.put(cross(UP, n), UP, 0.34, 0.95, 1, [m.x + n[0] * (rr - 0.04), y, m.z + n[2] * (rr - 0.04)]);
    }
    if (gallery) buildGallery(m, deckY, rt);
    else if (isMill) buildMillHead(m, shaftTop, rt, radiusAt);
    else if (m.roof === 'slate' || m.roof === 'thatch' || m.roof === 'turf') {
      const spec = roofSpec(m.roof)!;
      const ch = m.cap_h || rt * 2 * 1.1; // (estates-scene2: a dovecote's lower cone)
      cones.put([1, 0, 0], UP, rt * 2 + spec.eave * 2, ch, rt * 2 + spec.eave * 2, [m.x, shaftTop + ch / 2 - 0.1, m.z], col(spec.tint, spec.layer));
      if (monastery) belfry(m, shaftTop, rt, ch, doorA);
    } else {
      // a ruin's broken head: ragged blocks of the wall left standing
      for (let i = 0; i < 9; i++) {
        if (r() < 0.35) continue;
        const a = (i / 9) * Math.PI * 2;
        const n: V3 = [Math.cos(a), 0, Math.sin(a)];
        const hh = 0.5 + r() * 2.2;
        walls.put(cross(UP, n), UP, rt * 0.6, hh, 0.9, [m.x + n[0] * (rt - 0.45), shaftTop + hh / 2, m.z + n[2] * (rt - 0.45)], col(wallTint, stone, WX.HIGH));
      }
    }
  }

  /** A timber from a to b (world), `d` square, its colour the weathered timber times `k`. */
  function beamT(a: V3, b: V3, d: number, k = 1, d2 = d, hint?: V3): void {
    const v: V3 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    const len = Math.hypot(v[0], v[1], v[2]);
    if (len < 1e-3) return;
    const ay = scl3(v, 1 / len);
    // `d` runs along the hint (made square to the timber), else level across it
    const ax = hint ? norm(cross(cross(ay, hint), ay)) : norm(Math.abs(ay[1]) > 0.95 ? cross([0.6, 0, 0.8], ay) : cross(UP, ay));
    const t = TINTS.timber;
    trim.put(ax, ay, d, len, d2, scl3(add3(a, b), 0.5), col([Math.min(1, t[0] * k), Math.min(1, t[1] * k), Math.min(1, t[2] * k)], WALL.BOARD, WX.HIGH));
  }

  /**
   * A RANGER'S WATCH TOWER (S3b): a timber platform on four battered legs,
   * braced in every face, a plank deck `deck_y` up, a parapet rail `parapet`
   * high with a boarded breastwork (open at the ladder's head), and the
   * ladder up from the yard side.
   */
  function buildWatchTower(m: WildMass): void {
    const f = frameOf(m.yaw ?? lm.yaw);
    const R = m.r_base ?? m.w / 2;
    const deckTop = pad + Math.max(3, m.deck_y ?? m.h);
    const par = Math.max(0.8, Math.min(1.5, m.parapet ?? 1.1));
    const Dh = Math.max(R * 0.85, (m.deck_r ?? R + 0.15) * 0.9);
    const s = Dh - 0.25;
    const P = (lx: number, y: number, lz: number): V3 => {
      const p = f.at(m.x, m.z, lx, lz);
      return [p[0], y, p[2]];
    };
    const corners: [number, number][] = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    const foot = (c: [number, number]): V3 => {
      const p = P(c[0] * (s + 0.4), 0, c[1] * (s + 0.4));
      return [p[0], groundAt(p[0], p[2]) - 0.4, p[2]];
    };
    const head = (c: [number, number]): V3 => P(c[0] * s, deckTop - 0.25, c[1] * s);
    for (const c of corners) beamT(foot(c), head(c), 0.28);
    const at = (c: [number, number], t: number): V3 => {
      const a = foot(c);
      const b = head(c);
      return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
    };
    const levels = [0.12, 0.55, 1];
    for (let i = 0; i < 4; i++) {
      const c0 = corners[i];
      const c1 = corners[(i + 1) % 4];
      for (const t of levels) beamT(at(c0, t), at(c1, t), t === 1 ? 0.26 : 0.18, 0.95);
      for (let k = 0; k + 1 < levels.length; k++) {
        beamT(at(c0, levels[k]), at(c1, levels[k + 1]), 0.13, 0.9);
        beamT(at(c1, levels[k]), at(c0, levels[k + 1]), 0.13, 0.9);
      }
    }
    // the ladder's side: toward the lodge (the yard). Sides: 0 = -EZ, 1 = +EX, 2 = +EZ, 3 = -EX
    const main = lm.massing.find((o) => o.shape === 'box') ?? null;
    let face = 0;
    if (main) {
      const tx = main.x - m.x;
      const tz = main.z - m.z;
      const lx = tx * f.EX[0] + tz * f.EX[2];
      const lz = tx * f.EZ[0] + tz * f.EZ[2];
      face = Math.abs(lx) > Math.abs(lz) ? (lx > 0 ? 1 : 3) : lz > 0 ? 2 : 0;
    }
    // the deck: boards across it on two bearers
    const nb = Math.max(6, Math.round((Dh * 2) / 0.32));
    for (let i = 0; i < nb; i++) {
      const lx = -Dh + ((i + 0.5) * Dh * 2) / nb;
      const k = 0.92 + ((i * 37) % 7) * 0.025;
      beamT(P(lx, deckTop - 0.06, -Dh), P(lx, deckTop - 0.06, Dh), (Dh * 2) / nb - 0.02, k, 0.1);
    }
    for (const sd of [-1, 1]) beamT(P(sd * s, deckTop - 0.2, -Dh), P(sd * s, deckTop - 0.2, Dh), 0.2, 0.85);
    // the parapet: posts, a top rail and a mid rail, the breastwork boards (a gap at the ladder's head)
    // side i runs from pc[i] to pc[i+1]: 0 (-EZ), 1 (+EX), 2 (+EZ), 3 (-EX)
    const pc: [number, number][] = [[-Dh, -Dh], [Dh, -Dh], [Dh, Dh], [-Dh, Dh]];
    for (let i = 0; i < 4; i++) {
      const [ax0, az0] = pc[i];
      const [bx0, bz0] = pc[(i + 1) % 4];
      beamT(P(ax0, deckTop - 0.1, az0), P(ax0, deckTop + par + 0.12, az0), 0.16);
      const gap = i === face;
      const segs: [number, number][] = gap ? [[0, 0.32], [0.68, 1]] : [[0, 1]];
      const A = (t: number, y: number) => P(ax0 + (bx0 - ax0) * t, y, az0 + (bz0 - az0) * t);
      for (const [t0, t1] of segs) {
        beamT(A(t0, deckTop + par), A(t1, deckTop + par), 0.11, 1.05);
        beamT(A(t0, deckTop + par * 0.52), A(t1, deckTop + par * 0.52), 0.08, 1.0);
        // the breastwork: upright boards to over half its height
        const Ls = Math.hypot(bx0 - ax0, bz0 - az0) * (t1 - t0);
        const n = Math.max(2, Math.round(Ls / 0.26));
        for (let k = 0; k < n; k++) {
          const t = t0 + ((k + 0.5) / n) * (t1 - t0);
          const along = norm(sub3(A(1, 0), A(0, 0)));
          beamT(A(t, deckTop), A(t, deckTop + par * 0.62 + ((k * 13) % 5) * 0.015), 0.2, 0.9 + ((k * 7) % 5) * 0.03, 0.04, along);
        }
      }
      if (!gap) continue;
      // the ladder: its head at the gap, its foot out in the yard
      const mx = (ax0 + bx0) / 2;
      const mz = (az0 + bz0) / 2;
      const ox = Math.abs(mx) > 0.01 ? Math.sign(mx) : 0;
      const oz = Math.abs(mz) > 0.01 ? Math.sign(mz) : 0;
      const tl = Math.hypot(bx0 - ax0, bz0 - az0) || 1;
      const ux = (bx0 - ax0) / tl;
      const uz = (bz0 - az0) / tl;
      const topY = deckTop + 0.9;
      const out = (topY - pad) * 0.3 + 0.3;
      const fp0 = P(mx + ox * (out + 0.15), 0, mz + oz * (out + 0.15));
      const footY0 = groundAt(fp0[0], fp0[2]);
      for (const sd of [-0.28, 0.28]) {
        const top = P(mx + ox * 0.15 + ux * sd, topY, mz + oz * 0.15 + uz * sd);
        const fp = P(mx + ox * (out + 0.15) + ux * sd, 0, mz + oz * (out + 0.15) + uz * sd);
        beamT([fp[0], groundAt(fp[0], fp[2]) - 0.05, fp[2]], top, 0.09, 0.95);
      }
      const span = topY - footY0;
      for (let y = 0.3; y < span - 0.2; y += 0.32) {
        const t = y / span;
        const o = out + 0.15 - out * t;
        const yy = footY0 + y;
        beamT(P(mx + ox * o - ux * 0.3, yy, mz + oz * o - uz * 0.3), P(mx + ox * o + ux * 0.3, yy, mz + oz * o + uz * 0.3), 0.055, 0.85);
      }
    }
  }

  /**
   * A WINDMILL's head (S3b): the curb ring at the tower's top, a low cap on
   * it, a finial, the tailpole down the back to its cart wheel on the
   * ground, and the sails on the windward face (wild/mill.ts), turning.
   */
  function buildMillHead(m: WildMass, shaftTop: number, rt: number, radiusAt: (y: number) => number): void {
    const sb = sailsBlk!;
    const spec = roofSpec(m.roof === 'none' || m.roof === 'gallery' ? 'slate' : m.roof)!;
    // the curb: a dark timber ring the cap turns on
    drum(1).put([1, 0, 0], UP, rt * 2 + 0.28, 0.38, rt * 2 + 0.28, [m.x, shaftTop + 0.12, m.z], col([0.3, 0.25, 0.2], WALL.BOARD, WX.HIGH));
    const ch = Math.max(1.6, rt * 1.25);
    const capD = rt * 2 + spec.eave * 1.4;
    cones.put([1, 0, 0], UP, capD, ch, capD, [m.x, shaftTop + 0.28 + ch / 2, m.z], col(spec.tint, spec.layer));
    iron.put([1, 0, 0], UP, 0.07, 0.9, 0.07, [m.x, shaftTop + 0.28 + ch + 0.35, m.z], [0.16, 0.16, 0.17, 1]);
    const ball = MeshBuilder.CreateSphere('wild:lm:ball', { diameter: 0.3, segments: 8 }, scene);
    ball.position.set(m.x, shaftTop + 0.28 + ch + 0.05, m.z);
    ball.material = kit.detailMat;
    ball.isPickable = false;
    extras.push(ball);
    // the tailpole: off the cap's back, down to the ground behind the tower, a cart wheel at its foot
    const t = ((sb.yaw ?? lm.yaw) * Math.PI) / 180;
    const back: V3 = [-Math.sin(t), 0, Math.cos(t)];
    const side: V3 = [Math.cos(t), 0, Math.sin(t)];
    const rb = m.r_base ?? m.w / 2;
    const a: V3 = [m.x + back[0] * (rt + 0.1), shaftTop + 0.45, m.z + back[2] * (rt + 0.1)];
    const fx = m.x + back[0] * (rb + 4.2);
    const fz = m.z + back[2] * (rb + 4.2);
    const gy = groundAt(fx, fz);
    const b: V3 = [fx, gy + 0.85, fz];
    beamT(a, b, 0.24, 0.9);
    for (const sd of [-1, 1]) {
      const c: V3 = [m.x + back[0] * (rt + 0.05) + side[0] * sd * rt * 0.75, shaftTop + 0.25, m.z + back[2] * (rt + 0.05) + side[2] * sd * rt * 0.75];
      const q: V3 = [a[0] + (b[0] - a[0]) * 0.33, a[1] + (b[1] - a[1]) * 0.33, a[2] + (b[2] - a[2]) * 0.33];
      beamT(c, q, 0.14, 0.85);
    }
    drum(1).put(back, side, 1.3, 0.12, 1.3, [fx, gy + 0.62, fz], col([0.3, 0.25, 0.2], WALL.BOARD, WX.HIGH));
    // the sails, at the server's hub on the windward face
    const hubY = pad + (sb.hub_h ?? m.h - 0.9);
    const plinthR = rb * 1.08;
    const sails = buildSails(scene, kit.detailMat, {
      hub: [sb.x, hubY, sb.z],
      yawDeg: sb.yaw ?? lm.yaw,
      r: sb.r ?? 7,
      groundY: groundAt(sb.x, sb.z),
      towerAt: [m.x, m.z],
      radiusAt: (y) => (y < pad + 1.1 ? plinthR : radiusAt(y)),
      drive: ruined ? { value: () => 0 } : mill ?? (decayed ? { value: () => 0.4 } : null),
      reefed: (mill?.reefed ?? false) || ruined,
    });
    spinners.push(sails);
    if (mill) {
      // The inside train's prime mover: the windshaft's own axis (the pivot's local z).
      sails.pivot.computeWorldMatrix(true);
      const ax = sails.pivot.getDirection(new Vector3(0, 0, 1));
      mill.prime = {
        hub: [sb.x, hubY, sb.z],
        axis: [ax.x, ax.y, ax.z],
        omega: 0.26,
        angle: () => sails.angle(),
        r: sb.r ?? 7,
        w: 0,
      };
    }
    extras.push(sails.mesh);
  }

  /** A monastery's belfry: louvred openings in pairs on four faces under the cap, and a cross on it. */
  function belfry(m: WildMass, shaftTop: number, rt: number, ch: number, doorA: number): void {
    for (let k = 0; k < 4; k++) {
      const a = doorA + (k * Math.PI) / 2;
      const n: V3 = [Math.cos(a), 0, Math.sin(a)];
      const tg = cross(UP, n);
      for (const sd of [-1, 1]) {
        const p: V3 = [m.x + n[0] * (rt - 0.03) + tg[0] * sd * 0.32, shaftTop - 1.25, m.z + n[2] * (rt - 0.03) + tg[2] * sd * 0.32];
        windows.put(tg, UP, 0.42, 1.15, 1, p);
      }
    }
    const top = shaftTop - 0.1 + ch;
    iron.put([1, 0, 0], UP, 0.09, 1.3, 0.09, [m.x, top + 0.55, m.z], [0.2, 0.19, 0.18, 1]);
    iron.put(norm([doorDir[2], 0, -doorDir[0]]), UP, 0.65, 0.09, 0.09, [m.x, top + 0.82, m.z], [0.2, 0.19, 0.18, 1]);
  }

  /** A barn's wide double doors on the wall toward the yard, under a lintel. */
  function barnDoors(m: WildMass, f: Frame, ridge: 'w' | 'd'): void {
    const hw = m.w / 2;
    const hd = m.d / 2;
    const faces: { lx: number; lz: number; n: V3; t: V3; len: number; eaves: boolean }[] = [
      { lx: 0, lz: -hd, n: scl3(f.EZ, -1), t: f.EX, len: m.w, eaves: ridge === 'w' },
      { lx: 0, lz: hd, n: f.EZ, t: f.EX, len: m.w, eaves: ridge === 'w' },
      { lx: -hw, lz: 0, n: scl3(f.EX, -1), t: f.EZ, len: m.d, eaves: ridge === 'd' },
      { lx: hw, lz: 0, n: f.EX, t: f.EZ, len: m.d, eaves: ridge === 'd' },
    ];
    let best = faces[0];
    let bs = -Infinity;
    for (const fc of faces) {
      const sc = dot3(fc.n, doorDir) + (fc.eaves ? 0.35 : 0);
      if (sc > bs) {
        bs = sc;
        best = fc;
      }
    }
    const fp = f.at(m.x, m.z, best.lx, best.lz);
    const ax = cross(UP, best.n);
    const H = Math.min(3.1, m.h - 0.45);
    const leaf = Math.min(1.6, best.len * 0.2);
    for (const sd of [-1, 1]) doors.put(ax, UP, leaf, H, 1, [fp[0] + best.t[0] * sd * (leaf / 2 + 0.02), pad, fp[2] + best.t[2] * sd * (leaf / 2 + 0.02)]);
    const lp: V3 = [fp[0] + best.n[0] * 0.12, pad + H + 0.12, fp[2] + best.n[2] * 0.12];
    trim.put(best.t, UP, leaf * 2 + 0.6, 0.24, 0.22, lp, col([0.3, 0.25, 0.2], WALL.BOARD, WX.HIGH));
  }

  function buildGallery(m: WildMass, deckY: number, rt: number): void {
    const deckR = m.deck_r ?? rt * 1.3;
    const parapet = m.parapet ?? 1.1;
    const lr = m.lantern_r ?? rt * 0.45;
    const lh = m.lantern_h ?? 3.0;
    const capH = m.cap_h ?? lr * 1.6;
    // the corbelled course flaring out from the shaft to the deck, then the deck (its top IS deck_y)
    const corbelTop = deckY - 0.3;
    const flare = deckR / rt;
    drum(flare).put([1, 0, 0], UP, rt * 2, corbelTop - (deckY - 1.0), rt * 2, [m.x, (corbelTop + deckY - 1.0) / 2, m.z], col(TINTS.dressing, WALL.ASHLAR, WX.HIGH));
    drum(1).put([1, 0, 0], UP, deckR * 2, 0.3, deckR * 2, [m.x, deckY - 0.15, m.z], col(TINTS.dressing, WALL.ASHLAR, WX.HIGH));
    // the iron railing, `parapet` high: posts, a top rail and a mid rail in chords
    const posts = 28;
    const railR = deckR - 0.1;
    const ironC = [0.16, 0.16, 0.17, 1];
    for (let i = 0; i < posts; i++) {
      const a = (i / posts) * Math.PI * 2;
      const a2 = ((i + 1) / posts) * Math.PI * 2;
      const p: V3 = [m.x + Math.cos(a) * railR, deckY + parapet / 2, m.z + Math.sin(a) * railR];
      iron.put([1, 0, 0], UP, 0.06, parapet, 0.06, p, ironC);
      const q: V3 = [m.x + Math.cos(a2) * railR, 0, m.z + Math.sin(a2) * railR];
      const d: V3 = norm([q[0] - p[0], 0, q[2] - p[2]]);
      const len = Math.hypot(q[0] - p[0], q[2] - p[2]);
      const c: V3 = [(p[0] + q[0]) / 2, 0, (p[2] + q[2]) / 2];
      iron.put(d, UP, len + 0.04, 0.07, 0.07, [c[0], deckY + parapet, c[2]], ironC);
      iron.put(d, UP, len + 0.04, 0.04, 0.04, [c[0], deckY + parapet * 0.5, c[2]], ironC);
    }
    // the lantern: a low stone wall, the glazing, mullions, the cap and the vane
    const sill = 0.7;
    drum(1).put([1, 0, 0], UP, lr * 2 + 0.24, sill, lr * 2 + 0.24, [m.x, deckY + sill / 2, m.z], col(TINTS.stone, WALL.ASHLAR, WX.HIGH));
    const gy0 = deckY + sill;
    const gh = lh - sill;
    const glassMat = new StandardMaterial('mat:wild:lantern', scene);
    glassMat.diffuseColor = new Color3(0.05, 0.06, 0.07);
    glassMat.specularColor = new Color3(0.8, 0.82, 0.85);
    glassMat.specularPower = 96;
    glassMat.emissiveColor = new Color3(0, 0, 0);
    const glass = MeshBuilder.CreateCylinder('wild:lm:glass', { diameter: lr * 2, height: gh, tessellation: 16 }, scene);
    glass.position.set(m.x, gy0 + gh / 2, m.z);
    glass.material = glassMat;
    glass.isPickable = false;
    extras.push(glass);
    const mull = 10;
    for (let i = 0; i < mull; i++) {
      const a = (i / mull) * Math.PI * 2;
      const n: V3 = [Math.cos(a), 0, Math.sin(a)];
      iron.put(cross(UP, n), UP, 0.09, gh, 0.09, [m.x + n[0] * (lr + 0.02), gy0 + gh / 2, m.z + n[2] * (lr + 0.02)], ironC);
    }
    drum(1).put([1, 0, 0], UP, lr * 2 + 0.2, 0.12, lr * 2 + 0.2, [m.x, gy0 + gh * 0.55, m.z], [0.16, 0.16, 0.17, archAlpha(WALL.ROUGH)]);
    // the cap: a lead cone with a flare, a ball and a vane
    const capY = deckY + lh;
    cones.put([1, 0, 0], UP, lr * 2 + 0.7, capH, lr * 2 + 0.7, [m.x, capY + capH / 2 - 0.05, m.z], col(TINTS.lead, ROOF.SLATE));
    const ball = MeshBuilder.CreateSphere('wild:lm:ball', { diameter: 0.38, segments: 8 }, scene);
    ball.position.set(m.x, capY + capH + 0.1, m.z);
    ball.material = kit.detailMat;
    ball.isPickable = false;
    extras.push(ball);
    iron.put([1, 0, 0], UP, 0.05, 1.3, 0.05, [m.x, capY + capH + 0.7, m.z], ironC);
    iron.put([0.8, 0, 0.6], UP, 0.9, 0.24, 0.03, [m.x + 0.25, capY + capH + 1.1, m.z + 0.2], ironC);
    // THE GREAT LAMP: a fire in a basket behind the glass, its light out over the downs
    const lampPos = new Vector3(m.x, gy0 + gh * 0.45, m.z);
    const flameMat = new StandardMaterial('mat:wild:lamp', scene);
    flameMat.disableLighting = true;
    flameMat.emissiveColor = new Color3(1.0, 0.72, 0.38);
    flameMat.diffuseColor = Color3.Black();
    const flame = MeshBuilder.CreateSphere('wild:lm:flame', { diameter: lr * 0.8, segments: 10 }, scene);
    flame.scaling.y = 1.3;
    flame.position.copyFrom(lampPos);
    flame.material = flameMat;
    flame.isPickable = false;
    extras.push(flame);
    const glowTex = new DynamicTexture('tex:wild:lampGlow', 64, scene, false);
    {
      const g = glowTex.getContext() as CanvasRenderingContext2D;
      const grd = g.createRadialGradient(32, 32, 0, 32, 32, 32);
      grd.addColorStop(0, 'rgba(255,214,150,1)');
      grd.addColorStop(0.25, 'rgba(255,170,90,0.55)');
      grd.addColorStop(1, 'rgba(255,140,60,0)');
      g.fillStyle = grd;
      g.fillRect(0, 0, 64, 64);
      glowTex.update();
      glowTex.hasAlpha = true;
    }
    const glowMat = new StandardMaterial('mat:wild:lampHalo', scene);
    glowMat.disableLighting = true;
    glowMat.emissiveTexture = glowTex;
    glowMat.opacityTexture = glowTex;
    glowMat.diffuseColor = Color3.Black();
    glowMat.alphaMode = 1; // ADD
    glowMat.fogEnabled = false;
    glowMat.imageProcessingConfiguration = rawImageProcessing();
    glowMat.backFaceCulling = false;
    const glow = MeshBuilder.CreatePlane('wild:lm:halo', { size: lr * 8 }, scene);
    glow.billboardMode = Mesh.BILLBOARDMODE_ALL;
    glow.position.copyFrom(lampPos);
    glow.material = glowMat;
    glow.isPickable = false;
    extras.push(glow);
    const light = new PointLight('wild:lamp', lampPos.clone(), scene);
    light.diffuse = new Color3(1.0, 0.74, 0.46);
    light.specular = new Color3(0.6, 0.45, 0.3);
    light.range = 75;
    light.intensity = 0;
    lampBox.v = { light, glow, glass: glassMat, flame: flameMat, flameMesh: flame };
  }

  function dressKind(): void {
    const kind = lm.kind.toLowerCase();
    const main = lm.massing.find((m) => m.shape === 'box') ?? lm.massing.find(isBuilding);
    if (!main) return;
    const f = frameOf(main.yaw ?? lm.yaw);
    const back = scl3(doorDir, -1);
    const side = cross(UP, back);
    if (/shepherd|fold|sheep/.test(kind) && !fromServer) {
      // (contract-shaped layouts only: the server stands the fold's Hurdle Pens as props)
      const cx = main.x + side[0] * (main.w * 0.5 + 5.5);
      const cz = main.z + side[2] * (main.w * 0.5 + 5.5);
      const R = 4.6;
      const n = 14;
      const a0 = Math.atan2(doorDir[2], doorDir[0]);
      for (let i = 1; i < n; i++) {
        const aa = a0 + (i / n) * Math.PI * 2;
        const ab = a0 + ((i + 1) / n) * Math.PI * 2;
        const p0: V3 = [cx + Math.cos(aa) * R, 0, cz + Math.sin(aa) * R];
        const p1: V3 = [cx + Math.cos(ab) * R, 0, cz + Math.sin(ab) * R];
        const d = norm([p1[0] - p0[0], 0, p1[2] - p0[2]]);
        const len = Math.hypot(p1[0] - p0[0], p1[2] - p0[2]);
        const mx = (p0[0] + p1[0]) / 2;
        const mz = (p0[2] + p1[2]) / 2;
        hurdles.put(d, UP, len * 1.04, 1.05, 1, [mx, groundAt(mx, mz) - 0.06, mz]);
      }
    }
    if (/hunt|cabin|lodge/.test(kind)) {
      const hw = main.w / 2;
      const hd = main.d / 2;
      const backOff = Math.abs(dot3(back, f.EX)) > 0.7 ? hw : hd;
      const ax = norm(cross(UP, back));
      if (!fromServer) {
        // the woodpile against the back wall (the server's own Woodpile prop otherwise)
        const wp: V3 = [main.x + back[0] * (backOff + 0.55), 0, main.z + back[2] * (backOff + 0.55)];
        woodpile.put(ax, UP, 3.2, 1.25, 1.0, [wp[0], groundAt(wp[0], wp[2]) - 0.05, wp[2]]);
      }
      // (a hide-drying frame stood here; at the game's camera distance it read
      // as a blank signboard — removed, 10-05)
    }
  }

  const meshes: AbstractMesh[] = [];
  const casters: AbstractMesh[] = [];
  const roofs = new Set<AbstractMesh>();
  for (const b of buckets) {
    if (!b.commit()) continue;
    meshes.push(b.mesh);
    if (b.casts) casters.push(b.mesh);
    if (b.roof) roofs.add(b.mesh);
  }
  // pieces that stand still when the shell lifts (a shaft's dark opening is in the ground)
  for (const fx of fixed) meshes.push(fx);
  const lampPieces = new Set<AbstractMesh>(extras.filter((e) => e.name === 'wild:lm:flame' || e.name === 'wild:lm:halo'));
  for (const e of extras) {
    meshes.push(e);
    if (e.name === 'wild:lm:glass' || e.name === 'wild:lm:ball' || e.name === 'wild:lm:sails') casters.push(e);
    roofs.add(e);
  }
  // the sails turn (a rotation a frame, nothing else)
  const spinObs = spinners.length
    ? scene.onBeforeRenderObservable.add(() => {
        const dt = scene.getEngine().getDeltaTime() / 1000;
        for (const sp of spinners) sp.step(dt);
      })
    : null;
  const baseY = new Map<AbstractMesh, number>(meshes.map((m) => [m, m.position.y]));
  const fixedSet = new Set<AbstractMesh>(fixed);
  const lampRef = lampBox.v;
  let lift = 0;
  let night = 0;
  const applyLamp = () => {
    if (!lampRef) return;
    const scale = beaconDark ? 0 : decayed ? 0.35 : 1;
    const on = Math.max(0, Math.min(1, (night - 0.15) / 0.5)) * (1 - lift) * scale;
    lampRef.light.intensity = on * 1.9;
    lampRef.light.setEnabled(on > 0.01);
    const fMul = beaconDark ? 0 : decayed ? 0.45 : 1;
    lampRef.flame.emissiveColor.set(1.0 * (0.35 + 0.65 * on) * fMul, 0.72 * (0.3 + 0.7 * on) * fMul, 0.38 * (0.25 + 0.75 * on) * fMul);
    lampRef.flameMesh.setEnabled(!beaconDark && lift < 0.995);
    lampRef.glass.emissiveColor.set(0.55 * on, 0.36 * on, 0.16 * on);
    lampRef.glow.visibility = on;
    lampRef.glow.setEnabled(on > 0.01 && lift < 0.995);
  };
  applyLamp();

  return {
    meshes,
    casters,
    receivers: meshes.filter((m) => !lampPieces.has(m)),
    setLift(t: number) {
      lift = Math.max(0, Math.min(1, t));
      for (const m of meshes) {
        if (fixedSet.has(m)) continue;
        m.setEnabled(lift < 0.995);
        m.visibility = lift <= 0.001 ? 1 : 1 - lift;
        if (roofs.has(m)) m.position.y = (baseY.get(m) ?? 0) + lift * 6;
      }
      applyLamp();
    },
    setSky(s: AtmosState) {
      night = s.night;
      applyLamp();
    },
    dispose() {
      if (spinObs) scene.onBeforeRenderObservable.remove(spinObs);
      for (const m of meshes) m.dispose();
      for (const sp of spinners) sp.dispose();
      lampRef?.light.dispose();
    },
  };
}

/** The shapes this module builds as a building's walls and roof. */
const BUILT = new Set<string>(['box', 'lean_to', 'tower', 'headframe']);
/** The shapes other modules draw: the water works (waterworks.ts), the caves and adits (cave.ts), the S3b works
 *  (works.ts: clamps, palisades, the mill wheel) and the windmill's sails (drawn here, but not as a building). */
const DRAWN_ELSEWHERE = new Set<string>(['jetty', 'slip', 'raft', 'cave_mouth', 'adit', 'clamp', 'palisade', 'wheel', 'sails']);
const warned = new Set<string>();

/**
 * A mass this module builds as a building. An UNKNOWN shape is never drawn as
 * a box (S3b: a server ahead of the renderer sent clamps, palisades, sails and
 * wheels, and each drew as a broken box where a windmill should be): it is
 * skipped, once said on the console.
 */
export function isBuilding(m: WildMass): boolean {
  const sh = `${m.shape}`;
  if (BUILT.has(sh)) return true;
  if (!DRAWN_ELSEWHERE.has(sh) && !warned.has(sh)) {
    warned.add(sh);
    console.warn(`[wild] a landmark block of unknown shape '${sh}' is not drawn`);
  }
  return false;
}

/** Is (x, z) inside a box block's outline? */
function insideBox(m: WildMass, x: number, z: number, yawDeg: number): boolean {
  const t = (yawDeg * Math.PI) / 180;
  const dx = x - m.x;
  const dz = z - m.z;
  const lx = dx * Math.cos(t) + dz * Math.sin(t);
  const lz = -dx * Math.sin(t) + dz * Math.cos(t);
  return Math.abs(lx) <= m.w / 2 && Math.abs(lz) <= m.d / 2;
}

/** Distance from a point to a mass's outline (in the plan), the server's frame. */
function massDist(m: WildMass, p: XZ, yawDeg: number): number {
  if (m.shape === 'tower') return Math.abs(Math.hypot(p[0] - m.x, p[1] - m.z) - (m.r_base ?? m.w / 2));
  const t = (yawDeg * Math.PI) / 180;
  const c = Math.cos(t);
  const s = Math.sin(t);
  const dx = p[0] - m.x;
  const dz = p[1] - m.z;
  const lx = dx * c + dz * s;
  const lz = -dx * s + dz * c;
  const qx = Math.abs(lx) - m.w / 2;
  const qz = Math.abs(lz) - m.d / 2;
  return Math.abs(Math.hypot(Math.max(qx, 0), Math.max(qz, 0)) + Math.min(Math.max(qx, qz), 0));
}
