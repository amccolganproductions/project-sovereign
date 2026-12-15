import {
  Color3, Color4, Matrix, Mesh, MeshBuilder, Scene, StandardMaterial, TransformNode,
} from '@babylonjs/core';
import type { HemisphericLight } from '@babylonjs/core';
import { atmosphereOf } from '../render/atmosphere';
import {
  createCloakedTemplate, createWeaponKit, geoToMesh, mat4, pushMatrices, type PropGroupHandle,
} from '../render/siegeCampProps';
import { LEAF, Shaper, STONE_DARK, WOOD, WOOD_DARK } from '../render/settlementLifeProps';
import { buildRoadHerd, HORSE_SEAT_Y, horseLooks, type RoadHorseSpec } from '../world/road/roadHorse';
import type { BuildingPayload, WarBattleground } from '../net/BackendAPI';

/**
 * The war field's dressing (war epic M6 + W2b): terrain-appropriate open ground,
 * sharpened stakes & heraldic banners, thin-instanced cloaked-wisp armies (1 draw
 * per faction) armed with spears/pikes, heater shields, swords & yew bows,
 * mounted cavalry wings on roadHorse mounts, and the field-after.
 */

function h01(i: number, salt: number): number {
  const x = Math.sin(i * 127.1 + salt * 311.7) * 43758.5453;
  return x - Math.floor(x);
}

interface FieldBlob {
  war_field?: boolean;
  enemy_mass?: boolean;
  aftermath?: boolean;
  battleground?: WarBattleground | null;
}

interface RoomStyleBlob {
  style?: { dawn?: boolean; aftermath?: boolean; war_field?: boolean };
}

interface TerrainPalette {
  outer: string;
  inner: string;
  tuft: [number, number, number];
}

function terrainPalette(bg: WarBattleground | null | undefined, aftermath: boolean): TerrainPalette {
  const tag = `${bg?.terrain ?? ''} ${bg?.kind ?? ''}`.toLowerCase();
  if (/heath|moor|hill|down|ridge/.test(tag)) {
    return { outer: aftermath ? '#5C5345' : '#5E5C42', inner: aftermath ? '#594E41' : '#615B44', tuft: [0.34, 0.36, 0.2] };
  }
  if (/crossing|ford|bridge|river|marsh|fen|mud/.test(tag)) {
    return { outer: aftermath ? '#595044' : '#565C45', inner: aftermath ? '#5B4F42' : '#5F5845', tuft: [0.27, 0.35, 0.19] };
  }
  if (/siege|fort|castle|town/.test(tag)) {
    return { outer: aftermath ? '#605548' : '#5A6044', inner: aftermath ? '#635648' : '#655D4A', tuft: [0.3, 0.35, 0.18] };
  }
  return { outer: aftermath ? '#5D5645' : '#52633E', inner: aftermath ? '#64594B' : '#5F6646', tuft: LEAF as [number, number, number] };
}

const activeByScene = new WeakMap<Scene, () => void>();

export function dressField(
  scene: Scene,
  payload: BuildingPayload,
  ambient: HemisphericLight,
): PropGroupHandle | null {
  activeByScene.get(scene)?.();
  activeByScene.delete(scene);

  const blob = (payload.building.blob ?? {}) as FieldBlob;
  if (!blob.war_field) return null;
  const room = payload.rooms.find(
    (r) => (r.blob as RoomStyleBlob | null)?.style?.war_field,
  ) ?? payload.rooms[0];
  if (!room) return null;
  const style = (room.blob as RoomStyleBlob | null)?.style ?? {};
  const cx = room.local_x;
  const cz = room.local_y;

  const root = new TransformNode('fieldDress', scene);
  const meshes: Mesh[] = [];
  const mats: StandardMaterial[] = [];
  const cleanups: Array<() => void> = [];
  let disposed = false;

  const track = (m: Mesh): Mesh => { m.parent = root; m.isPickable = false; meshes.push(m); return m; };
  const makeMat = (name: string, hex: string, emHex?: string, emScale = 0.5, dbl = false): StandardMaterial => {
    const m = new StandardMaterial(name, scene);
    m.diffuseColor = Color3.FromHexString(hex);
    m.specularColor = Color3.Black();
    m.ambientColor = Color3.White();
    if (emHex) m.emissiveColor = Color3.FromHexString(emHex).scale(emScale);
    if (dbl) m.backFaceCulling = false;
    mats.push(m);
    return m;
  };
  const dispose = (): void => {
    if (disposed) return;
    disposed = true;
    if (activeByScene.get(scene) === dispose) activeByScene.delete(scene);
    for (const fn of cleanups) fn();
    for (const m of meshes) if (!m.isDisposed()) m.dispose(false, false);
    for (const m of mats) m.dispose();
    if (!root.isDisposed()) root.dispose();
  };
  activeByScene.set(scene, dispose);
  scene.onDisposeObservable.addOnce(dispose);

  // --- lighting latch (DRESS > CLOCK) --------------------------------------
  const atmos = atmosphereOf(scene);
  if (style.dawn) {
    if (atmos) atmos.dress('dawn');
    else {
      ambient.intensity = 0.5;
      ambient.groundColor = new Color3(0.32, 0.3, 0.34);
      scene.clearColor = Color4.FromHexString('#9AA2B6FF');
    }
  } else if (style.aftermath) {
    if (atmos) atmos.dress('aftermath');
    else {
      ambient.intensity = 0.62;
      ambient.groundColor = new Color3(0.36, 0.33, 0.3);
      scene.clearColor = Color4.FromHexString('#B7AFA2FF');
    }
  }

  // --- terrain-appropriate ground, grass tufts, stones & defensive stakes ---
  const pal = terrainPalette(blob.battleground, !!(style.aftermath || blob.aftermath));
  const vmat = makeMat('field-vmat', '#FFFFFF');
  const outer = track(MeshBuilder.CreateDisc('field-country', { radius: 118, tessellation: 48 }, scene));
  outer.rotation.x = Math.PI / 2; outer.position.set(cx, -0.07, cz); outer.material = makeMat('field-ground', pal.outer);
  const inner = track(MeshBuilder.CreateDisc('field-pitch', { radius: 34, tessellation: 36 }, scene));
  inner.rotation.x = Math.PI / 2; inner.position.set(cx, -0.055, cz - 4); inner.material = makeMat('field-pitch-mat', pal.inner);

  const tuftSh = new Shaper();
  for (let k = 0; k < 4; k++) {
    const a = (k / 4) * Math.PI * 2 + 0.3;
    tuftSh.beam([Math.cos(a) * 0.14, 0, Math.sin(a) * 0.14], [Math.cos(a) * 0.42, 0.36 + (k % 2) * 0.12, Math.sin(a) * 0.42], 0.12, pal.tuft, 0.02);
  }
  const tuftMesh = track(geoToMesh(scene, 'field-tufts', tuftSh.geo(), vmat, root));
  const tuftM: Matrix[] = [];
  for (let i = 0; i < 64; i++) {
    const a = h01(i, 31) * Math.PI * 2;
    const r = 24 + h01(i, 32) * 52;
    tuftM.push(mat4(cx + Math.cos(a) * r, -0.04, cz + Math.sin(a) * r, h01(i, 33) * Math.PI, 0.8 + h01(i, 34) * 1.1));
  }
  pushMatrices(tuftMesh, tuftM);

  // Sharpened defensive stakes along the forward edge ahead of the watch posts (angled toward -Z)
  const stakeSh = new Shaper();
  stakeSh.beam([0, 0, 0], [0, 1.38, -0.58], 0.11, WOOD_DARK, 0.015);
  stakeSh.beam([-0.24, 0, 0.25], [0, 0.65, -0.24], 0.07, WOOD);
  const stakeMesh = track(geoToMesh(scene, 'field-stakes', stakeSh.geo(), vmat, root));
  const stakeM: Matrix[] = [];
  for (let k = 0; k < 22; k++) {
    const sx = cx - 22 + k * 2.1 + (h01(k, 41) - 0.5) * 0.35;
    const sz = cz - 9.2 + (h01(k, 42) - 0.5) * 0.4;
    stakeM.push(mat4(sx, -0.02, sz, (h01(k, 43) - 0.5) * 0.18, 0.9 + h01(k, 44) * 0.22));
  }
  pushMatrices(stakeMesh, stakeM);

  // --- cloaked-wisp armies, weapons & mounted cavalry wings ----------------
  if (blob.enemy_mass && !style.aftermath && !blob.aftermath) {
    const north = cz - 13;
    const enemyMat = makeMat('enemy-wisp-mat', '#292D36', '#461A1E', 0.55);
    const friendMat = makeMat('friendly-wisp-mat', '#3C4452', '#5A4A28', 0.45);
    const enemyTpl = createCloakedTemplate(scene, 'enemy-mass', enemyMat, root);
    const friendTpl = createCloakedTemplate(scene, 'friendly-mass', friendMat, root);
    meshes.push(enemyTpl.mesh, friendTpl.mesh);

    const kit = createWeaponKit(scene, 'field', root);
    cleanups.push(() => kit.dispose());
    const eShieldMesh = kit.shield('enemy-shields', '#5A1F22');
    const fShieldMesh = kit.shield('friendly-shields', '#8C6B2F');

    const enemyM: Matrix[] = []; const friendM: Matrix[] = [];
    const spearM: Matrix[] = []; const swordM: Matrix[] = []; const bowM: Matrix[] = [];
    const eShieldM: Matrix[] = []; const fShieldM: Matrix[] = [];

    const equipFoot = (
      x: number, z: number, yaw: number, s: number, role: 'spear' | 'sword' | 'bow', isEnemy: boolean,
    ) => {
      const [sn, cs] = [Math.sin(yaw), Math.cos(yaw)];
      const shM = isEnemy ? eShieldM : fShieldM;
      if (role === 'spear') {
        spearM.push(mat4(x + cs * 0.28 + sn * 0.12, 0.05, z - sn * 0.28 + cs * 0.12, yaw, s, s, s, 0.32));
        shM.push(mat4(x - cs * 0.27 + sn * 0.22, 0.88 * s, z + sn * 0.27 + cs * 0.22, yaw, s));
      } else if (role === 'sword') {
        swordM.push(mat4(x + cs * 0.28 + sn * 0.22, 0.84 * s, z - sn * 0.28 + cs * 0.22, yaw, s, s, s, 0.55));
        shM.push(mat4(x - cs * 0.26 + sn * 0.22, 0.88 * s, z + sn * 0.26 + cs * 0.22, yaw, s));
      } else {
        bowM.push(mat4(x - cs * 0.2 + sn * 0.34, 1.05 * s, z + sn * 0.2 + cs * 0.34, yaw, s));
      }
    };

    // Enemy infantry: 210 cloaked wisps in 5 ranks beyond the north edge (facing +Z, yaw = 0)
    for (let i = 0; i < 210; i++) {
      const rank = Math.floor(i / 42);
      const x = cx - 32 + (i % 42) * 1.56 + (h01(i, 1) - 0.5) * 0.7;
      const z = north - 9 - rank * 1.75 + (h01(i, 2) - 0.5) * 0.65;
      const s = 0.94 + h01(i, 3) * 0.22;
      const yaw = (h01(i, 4) - 0.5) * 0.22;
      enemyM.push(mat4(x, -enemyTpl.soleY * s, z, yaw, s));
      const role = rank <= 1 ? 'spear' : rank === 2 ? (i % 2 === 0 ? 'spear' : 'sword') : 'bow';
      equipFoot(x, z, yaw, s, role, true);
    }

    // Friendly infantry wings + rear archer line behind the stakes (facing -Z, yaw = PI)
    const fRows: Array<[number, number, number, 'spear' | 'sword' | 'bow']> = [];
    for (let side = 0; side < 2; side++) {
      const sign = side === 0 ? -1 : 1;
      for (let rank = 0; rank < 2; rank++) {
        for (let k = 0; k < 16; k++) {
          fRows.push([
            cx + sign * (22 + k * 1.6) + (h01(k + side * 40, 15) - 0.5) * 0.7,
            cz - 4.6 - rank * 1.8 + (h01(k + rank * 20, 16) - 0.5) * 0.6,
            k + side * 100 + rank * 200,
            rank === 0 ? 'spear' : k % 2 === 0 ? 'sword' : 'spear',
          ]);
        }
      }
    }
    for (let k = 0; k < 24; k++) {
      fRows.push([cx - 19 + k * 1.65 + (h01(k, 17) - 0.5) * 0.6, cz + 1.8 + (h01(k, 18) - 0.5) * 0.5, k + 500, 'bow']);
    }
    for (const [x, z, seed, role] of fRows) {
      const s = 0.94 + h01(seed, 19) * 0.18;
      const yaw = Math.PI + (h01(seed, 20) - 0.5) * 0.2;
      friendM.push(mat4(x, -friendTpl.soleY * s, z, yaw, s));
      equipFoot(x, z, yaw, s, role, false);
    }

    // Mounted cavalry wings (ONE buildRoadHerd batch + seated cloaked-wisp riders)
    const cavSpecs: RoadHorseSpec[] = [];
    const cavMeta: Array<{ id: string; x: number; z: number; yaw: number; enemy: boolean; leader: boolean }> = [];
    for (const sign of [-1, 1]) {
      for (let k = 0; k < 6; k++) {
        const col = k % 3; const row = Math.floor(k / 3);
        cavMeta.push({
          id: `ecav:${sign}:${k}`, x: cx + sign * (37 + col * 2.5), z: north - 9.5 - row * 2.9,
          yaw: -sign * 0.14, enemy: true, leader: k === 0,
        });
      }
      for (let k = 0; k < 5; k++) {
        const col = k % 3; const row = Math.floor(k / 3);
        cavMeta.push({
          id: `fcav:${sign}:${k}`, x: cx + sign * (29 + col * 2.6), z: cz + 0.5 + row * 2.9,
          yaw: Math.PI + sign * 0.14, enemy: false, leader: k === 0,
        });
      }
    }
    const looks = horseLooks(cavMeta.map((c) => ({ id: c.id, leader: c.leader, guard: !c.enemy })));
    const horseRoots: TransformNode[] = [];
    cavMeta.forEach((c, i) => {
      const hr = new TransformNode(`field:horse:${i}`, scene);
      hr.position.set(c.x, 0, c.z); hr.rotation.y = c.yaw;
      horseRoots.push(hr);
      const cloth: [number, number, number] = c.enemy ? [0.42, 0.13, 0.14] : [0.58, 0.44, 0.18];
      cavSpecs.push({ id: c.id, root: hr, look: { ...looks[i], cloth } });
      const s = 0.96; const [sn, cs] = [Math.sin(c.yaw), Math.cos(c.yaw)];
      const tpl = c.enemy ? enemyTpl : friendTpl;
      (c.enemy ? enemyM : friendM).push(mat4(c.x, HORSE_SEAT_Y - tpl.hipY * s, c.z, c.yaw, s));
      spearM.push(mat4(c.x + cs * 0.34 + sn * 0.18, HORSE_SEAT_Y + 0.08, c.z - sn * 0.34 + cs * 0.18, c.yaw, s, s, s, 0.52));
      (c.enemy ? eShieldM : fShieldM).push(mat4(c.x - cs * 0.3 + sn * 0.14, HORSE_SEAT_Y + 0.46, c.z + sn * 0.3 + cs * 0.14, c.yaw, s));
    });
    const herd = buildRoadHerd(scene, cavSpecs);
    if (herd) {
      herd.step(() => 0);
      herd.mesh.name = 'field:cavalry';
      herd.mesh.refreshBoundingInfo();
      herd.mesh.parent = root;
      const hMat = herd.mesh.material as StandardMaterial | null;
      if (hMat) hMat.name = 'mat:field:cavalry';
      cleanups.push(() => {
        if (!herd.mesh.isDisposed()) herd.mesh.dispose(false, false);
        hMat?.dispose();
        for (const r of horseRoots) if (!r.isDisposed()) r.dispose();
      });
    } else {
      for (const r of horseRoots) r.dispose();
    }

    pushMatrices(enemyTpl.mesh, enemyM); pushMatrices(friendTpl.mesh, friendM);
    pushMatrices(kit.spear, spearM); pushMatrices(kit.sword, swordM); pushMatrices(kit.bow, bowM);
    pushMatrices(eShieldMesh, eShieldM); pushMatrices(fShieldMesh, fShieldM);

    // Heraldic banners (thin-instanced poles + crimson enemy / gold friendly cloth)
    const poleMat = makeMat('field-pole', '#44362A');
    const bPole = track(MeshBuilder.CreateCylinder('field-banner-poles', { height: 3.5, diameter: 0.09, tessellation: 6 }, scene));
    bPole.material = poleMat;
    const eCloth = track(MeshBuilder.CreatePlane('enemy-banner-cloth', { width: 1.1, height: 0.8 }, scene));
    eCloth.material = makeMat('enemy-cloth', '#5A1F22', undefined, 0, true);
    const fCloth = track(MeshBuilder.CreatePlane('friendly-banner-cloth', { width: 1.0, height: 0.75 }, scene));
    fCloth.material = makeMat('friendly-cloth', '#8C6B2F', undefined, 0, true);
    const poleM: Matrix[] = []; const eClothM: Matrix[] = []; const fClothM: Matrix[] = [];
    for (let b = 0; b < 5; b++) {
      const bx = cx - 26 + b * 13 + (h01(b, 5) - 0.5) * 3;
      const bz = north - 10.5 - h01(b, 6) * 2;
      poleM.push(mat4(bx, 1.75, bz)); eClothM.push(mat4(bx + 0.55, 2.9, bz));
    }
    for (const [bx, bz] of [[cx - 30, cz - 5.4], [cx + 30, cz - 5.4], [cx + 2, cz + 1.9]] as const) {
      poleM.push(mat4(bx, 1.75, bz)); fClothM.push(mat4(bx + 0.5, 2.85, bz));
    }
    pushMatrices(bPole, poleM); pushMatrices(eCloth, eClothM); pushMatrices(fCloth, fClothM);
  }

  // --- the field after (mounds, dropped shields, broken spears, fallen banner) ---
  if (style.aftermath || blob.aftermath) {
    const mound = track(MeshBuilder.CreateSphere('field-mounds', { diameter: 1.4, segments: 6 }, scene));
    mound.material = makeMat('field-mound', '#575048');
    const mm: Matrix[] = [];
    for (let i = 0; i < 34; i++) {
      const s = 0.8 + h01(i, 9) * 0.5;
      mm.push(mat4(cx - 20 + h01(i, 7) * 40, 0.02, cz - 12 + h01(i, 8) * 20, h01(i, 11) * Math.PI, s, 0.28 * s, s * (1.3 + h01(i, 10) * 0.5)));
    }
    pushMatrices(mound, mm);

    const kit = createWeaponKit(scene, 'field-after', root);
    cleanups.push(() => kit.dispose());
    const dropShield = kit.shield('dropped-shields', '#7A5A34');
    const dsM: Matrix[] = []; const brkM: Matrix[] = [];
    for (let s = 0; s < 6; s++) {
      dsM.push(mat4(cx - 16 + s * 6.4 + h01(s, 12) * 3, 0.05, cz - 5 + h01(s, 13) * 10, h01(s, 14) * Math.PI, 1.15, 1.15, 1.15, Math.PI / 2 - 0.14));
      brkM.push(mat4(cx - 18 + s * 7 + h01(s, 22) * 2, -0.35, cz - 8 + h01(s, 23) * 11, h01(s, 24) * Math.PI, 0.8, 0.8, 0.8, 0.35, 0.25));
    }
    pushMatrices(dropShield, dsM); pushMatrices(kit.spear, brkM);
    pushMatrices(kit.sword, []); pushMatrices(kit.bow, []);

    const poleSh = new Shaper();
    poleSh.tube([0, 0, 0], [0, 3.2, 0], 0.045, 6, WOOD_DARK);
    poleSh.poly2([[0, 2.3, 0], [0.95, 2.3, 0], [0.95, 3.05, 0], [0, 3.05, 0]], [0, 0, 1], [0.55, 0.42, 0.18], 0.7);
    poleSh.box([-0.25, 0.0, -0.25], [0.25, 0.08, 0.25], STONE_DARK);
    const fallen = track(geoToMesh(scene, 'field-fallen-banner', poleSh.geo(), vmat, root));
    fallen.position.set(cx + 6, 0.12, cz - 6.5);
    fallen.rotation.set(0.08, 0.35, Math.PI / 2 - 0.12);
  }

  return { root, dispose };
}
