import {
  Color3, Matrix, Mesh, MeshBuilder, type Observer, PointLight, Scene,
  StandardMaterial, TransformNode, Vector3, VertexBuffer, VertexData,
} from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import {
  campMaterial, type CampMaterialKind, PAVILION, pavilionCanvas, pavilionPennant,
  type PropGeo, RIDGE, ridgeTentCanvas,
} from './campProps';
import {
  Baker, type Geo, h01, place as placeM34, railGeo, type RGB,
  Shaper, STRAW, troughGeo, WOOD, WOOD_DARK, WOOD_PALE,
} from './settlementLifeProps';
import {
  createCloakedTemplate, createWeaponKit, mat4, type PropGroupHandle, pushMatrices,
} from './siegeCampProps';
import { buildRoadHerd, horseLooks, type RoadHorseSpec } from '../world/road/roadHorse';
import type { BuildingPayload, BuildingRoom } from '../net/BackendAPI';

export type GatheringKind = 'tourney_lists' | 'hunt_ground';

export interface GatheringPropsOpts {
  kind: GatheringKind; id: string; cx: number; cz: number; width: number; height: number;
  heraldry?: string[]; groundAt: (x: number, z: number) => number; parent?: TransformNode;
}

const DEFAULT_HERALDRY = ['#8E2C25', '#2E4668', '#B88928', '#2E5A3E'];
const validHex = (hex: string | undefined, fb: string): string => (hex && /^#[0-9a-fA-F]{6}$/.test(hex) ? hex : fb);
const hexRgb = (hex: string | undefined, fb: string): RGB => { const c = Color3.FromHexString(validHex(hex, fb)); return [c.r, c.g, c.b]; };
const sh = (fn: (g: Shaper) => void): Geo => { const g = new Shaper(); fn(g); return g.geo(); };

/** Detect whether a building/room represents a staged tournament lists or hunting camp. */
export function detectGatheringKind(payload: BuildingPayload, room?: BuildingRoom | null): GatheringKind | null {
  const bb = (payload.building.blob ?? {}) as Record<string, unknown>;
  const rb = (room?.blob ?? {}) as Record<string, unknown>;
  const role = String(rb.room_role ?? bb.room_role ?? '');
  const id = payload.building.id || '';
  if (bb.tourney_lists || rb.tourney_lists || role === 'tourney_lists' || id.startsWith('loc_tourney_')) return 'tourney_lists';
  if (bb.hunt_ground || rb.hunt_ground || role === 'hunt_ground' || id.startsWith('loc_hunt_')) return 'hunt_ground';
  return null;
}

/** True when any room or structure blob marks this building as a temporary gathering venue. */
export function isGatheringBuilding(payload: BuildingPayload): boolean {
  return detectGatheringKind(payload, null) !== null || (payload.rooms ?? []).some((rm) => detectGatheringKind(payload, rm) !== null);
}

/** Pull heraldry hex swatches (if any) from building/room blobs. */
export function gatheringHeraldry(payload: BuildingPayload, room?: BuildingRoom | null): string[] {
  const raw = (room?.blob as { heraldry?: unknown } | null)?.heraldry ?? (payload.building.blob as { heraldry?: unknown } | null)?.heraldry;
  const out: string[] = [];
  if (typeof raw === 'string' && /^#[0-9a-fA-F]{6}$/.test(raw)) out.push(raw);
  else if (Array.isArray(raw)) {
    for (const v of raw) {
      const c = typeof v === 'string' ? v : (v && typeof v === 'object' ? String((v as { color?: unknown }).color ?? '') : '');
      if (/^#[0-9a-fA-F]{6}$/.test(c)) out.push(c);
    }
  }
  return out.length ? out : DEFAULT_HERALDRY;
}

function propGeoMesh(scene: Scene, name: string, geos: PropGeo[], mat: StandardMaterial, parent: TransformNode): Mesh {
  const parts = geos.map((g, i) => {
    const m = new Mesh(`${name}:g${i}`, scene);
    const vd = new VertexData();
    vd.positions = g.positions; vd.indices = g.indices; vd.uvs = g.uvs; vd.colors = g.colors;
    vd.normals = g.normals ?? (() => { const n: number[] = []; VertexData.ComputeNormals(g.positions, g.indices, n); return n; })();
    vd.applyToMesh(m);
    return m;
  });
  const mesh = parts.length === 1 ? parts[0] : Mesh.MergeMeshes(parts, true, true, undefined, false, false)!;
  mesh.name = name; mesh.material = mat; mesh.isPickable = false; mesh.alwaysSelectAsActiveMesh = true; mesh.parent = parent;
  return mesh;
}

function createPropBag(scene: Scene, name: string, parent?: TransformNode) {
  const root = new TransformNode(name, scene);
  if (parent) root.parent = parent;
  const meshes: Mesh[] = [], mats: StandardMaterial[] = [], campMats: StandardMaterial[] = [];
  const obs: Observer<Scene>[] = [], fns: Array<() => void> = [];
  let done = false;
  const track = (m: Mesh): Mesh => { meshes.push(m); return m; };
  return {
    root, meshes, obs, fns, track,
    mat(n: string, hex: string, o?: { em?: string; es?: number; alpha?: number; dbl?: boolean; unlit?: boolean }): StandardMaterial {
      const m = new StandardMaterial(n, scene);
      m.diffuseColor = Color3.FromHexString(validHex(hex, '#808080')); m.specularColor = Color3.Black(); m.ambientColor = Color3.White();
      if (o?.em) m.emissiveColor = Color3.FromHexString(validHex(o.em, '#000000')).scale(o.es ?? 1);
      if (o?.alpha !== undefined) m.alpha = o.alpha;
      if (o?.dbl) m.backFaceCulling = false;
      if (o?.unlit) m.disableLighting = true;
      mats.push(m); return m;
    },
    campMat(kind: CampMaterialKind): StandardMaterial {
      const existed = !!scene.getMaterialByName(`mat:camp:${kind}`);
      const m = campMaterial(scene, kind);
      if (!existed && !campMats.includes(m)) campMats.push(m); return m;
    },
    poleMesh(n: string, h: number, d: number, woodMat: StandardMaterial): Mesh {
      const m = track(MeshBuilder.CreateCylinder(n, { height: h, diameter: d, tessellation: 6 }, scene));
      const vc = new Float32Array(m.getTotalVertices() * 4);
      for (let i = 0; i < vc.length; i += 4) { vc[i] = 0.36; vc[i + 1] = 0.27; vc[i + 2] = 0.17; vc[i + 3] = 1; }
      m.setVerticesData(VertexBuffer.ColorKind, vc); m.material = woodMat; m.isPickable = false; m.parent = root; return m;
    },
    addHerd(n: string, specs: RoadHorseSpec[], groundAt: (x: number, z: number) => number): void {
      if (!specs.length) return;
      const herd = buildRoadHerd(scene, specs);
      if (!herd) { for (const s of specs) s.root.dispose(); return; }
      herd.step(groundAt); herd.mesh.name = n; herd.mesh.refreshBoundingInfo(); herd.mesh.parent = root;
      const hm = herd.mesh.material as StandardMaterial | null;
      if (hm) hm.name = `mat:${n}`;
      fns.push(() => {
        if (!herd.mesh.isDisposed()) herd.mesh.dispose(false, false);
        hm?.dispose();
        for (const s of specs) if (!s.root.isDisposed()) s.root.dispose();
      });
    },
    dispose(): void {
      if (done) return; done = true;
      for (const o of obs) scene.onBeforeRenderObservable.remove(o);
      for (const fn of fns) fn();
      for (const m of meshes) if (!m.isDisposed()) m.dispose(false, false);
      for (const m of mats) m.dispose();
      for (const m of campMats) if (!scene.meshes.some((x) => !x.isDisposed() && x.material === m)) m.dispose(false, true);
      if (!root.isDisposed()) root.dispose();
    },
  };
}

/** Build dynamic 3D Tournament Lists or Hunting Camp props grounded to `groundAt`. */
export function buildGatheringProps(scene: Scene, opts: GatheringPropsOpts): PropGroupHandle {
  const { kind, id, cx, cz, groundAt } = opts;
  const bag = createPropBag(scene, `gathering:${kind}:${id || 'live'}`, opts.parent);
  const canvasMat = bag.campMat('canvas'), woodMat = bag.campMat('wood');
  const vmat = bag.mat(`gath:${kind}:vmat`, '#FFFFFF');
  const palette = opts.heraldry?.length ? opts.heraldry : DEFAULT_HERALDRY;
  const primaryHex = validHex(palette[0], '#8E2C25');
  const accentHex = validHex(palette[1] ?? palette[0], '#2E4668');
  const baker = new Baker();
  const hx = Math.max(8.5, Math.min(18, (opts.width || 36) * 0.42));
  const hz = Math.max(6.0, Math.min(11, (opts.height || 24) * 0.42));
  let fireLight: PointLight | null = null;

  const placePavilions = (pts: [number, number, number][]): void => {
    if (!pts.length) return;
    pushMatrices(bag.track(propGeoMesh(scene, `gath:${kind}:pavilions`, [pavilionCanvas(), pavilionPennant()], canvasMat, bag.root)), pts.map(([x, z, y]) => mat4(x, groundAt(x, z), z, y)));
    pushMatrices(bag.poleMesh(`gath:${kind}:pavPoles`, PAVILION.apex + 0.3, 0.11, woodMat), pts.map(([x, z, y]) => mat4(x, groundAt(x, z) + (PAVILION.apex + 0.3) / 2, z, y)));
  };

  if (kind === 'tourney_lists') {
    // 1. Packed-sand tilt strip + central tilt barrier & perimeter list rails (railGeo)
    const laneLen = Math.max(11, hx * 1.45);
    const lane = bag.track(MeshBuilder.CreateGround('gath:lists:lane', { width: laneLen + 2.2, height: 5.4 }, scene));
    lane.position.set(cx, groundAt(cx, cz) + 0.02, cz); lane.material = bag.mat('gath:lists:sand', '#A68D68'); lane.isPickable = false; lane.parent = bag.root;
    const segLen = 3.2, tiltN = Math.max(3, Math.floor(laneLen / segLen)), tiltRail = railGeo(segLen);
    const xStart = cx - ((tiltN - 1) * segLen) / 2;
    for (let i = 0; i < tiltN; i++) {
      const rx = xStart + i * segLen;
      baker.add(tiltRail, placeM34(rx, groundAt(rx, cz), cz, 0));
      baker.add(tiltRail, placeM34(rx, groundAt(rx, cz - 3.6), cz - 3.6, 0));
      baker.add(tiltRail, placeM34(rx, groundAt(rx, cz + 3.6), cz + 3.6, 0));
    }

    // 2. Host viewing stand (south) & archery butts (east end)
    const standZ = cz + Math.min(hz - 1.4, 5.4);
    baker.add(sh((g) => {
      g.box([-3.6, 0, -1.1], [3.6, 0.55, 1.1], WOOD_DARK);
      g.box([-3.4, 0.55, -0.9], [3.4, 0.95, 0.75], WOOD);
      for (const sx of [-3.4, 0, 3.4]) { g.tube([sx, 0.55, -0.95], [sx, 2.75, -0.95], 0.06, 6, WOOD_PALE); g.tube([sx, 0.55, 0.95], [sx, 2.55, 0.95], 0.06, 6, WOOD_PALE); }
      g.poly2([[-3.7, 2.8, -1.15], [3.7, 2.8, -1.15], [3.7, 2.52, 1.15], [-3.7, 2.52, 1.15]], [0, 0.98, 0.14], hexRgb(primaryHex, '#8E2C25'), 0.72);
    }), placeM34(cx, groundAt(cx, standZ), standZ, Math.PI));

    const butt = sh((g) => {
      for (const l of [[-0.45, -0.25], [0.45, -0.25], [0, -0.62]]) g.beam([l[0], 0, l[1]], [0, 1.28, -0.06], 0.07, WOOD_DARK);
      g.tube([0, 1.12, -0.1], [0, 1.12, 0.14], 0.48, 12, STRAW, [0.84, 0.79, 0.65]);
      g.tube([0, 1.12, 0.14], [0, 1.12, 0.17], 0.18, 10, [0.64, 0.17, 0.15]);
    });
    const buttX = cx + Math.min(hx - 1.2, laneLen * 0.5 + 1.8);
    for (const dz of [-2.0, 0, 2.0]) baker.add(butt, placeM34(buttX, groundAt(buttX, cz + dz), cz + dz, -Math.PI / 2));

    // 3. Heraldic striped pavilions & tall banners
    const pavZ = cz - Math.min(hz - 1.8, 6.8);
    placePavilions([[cx - hx * 0.58, pavZ, 0.18], [cx, pavZ - 0.6, 0], [cx + hx * 0.58, pavZ, -0.18], [cx - hx * 0.78, cz + 2.8, Math.PI * 0.42]]);
    const bPts: [number, number, number][] = [
      [cx - laneLen * 0.52, cz - 3.9, 0], [cx + laneLen * 0.52, cz - 3.9, Math.PI],
      [cx - laneLen * 0.52, cz + 3.9, 0], [cx + laneLen * 0.52, cz + 3.9, Math.PI],
    ];
    const bCloth = bag.track(MeshBuilder.CreatePlane('gath:lists:bCloth', { width: 1.0, height: 0.78 }, scene));
    bCloth.material = bag.mat('gath:lists:bMat', primaryHex, { dbl: true }); bCloth.isPickable = false; bCloth.parent = bag.root;
    pushMatrices(bag.poleMesh('gath:lists:bPole', 3.7, 0.085, woodMat), bPts.map(([x, z, y]) => mat4(x, groundAt(x, z) + 1.85, z, y)));
    pushMatrices(bCloth, bPts.map(([x, z, y]) => mat4(x + Math.cos(y) * 0.5, groundAt(x, z) + 3.1, z - Math.sin(y) * 0.5, y)));

    // 4. Spectator cloaked wisps & armed marshals
    const crowdTpl = createCloakedTemplate(scene, 'gath:lists:crowd', bag.mat('gath:lists:crowdMat', '#3A322C', { em: accentHex, es: 0.2 }), bag.root);
    bag.track(crowdTpl.mesh);
    const kit = createWeaponKit(scene, 'gath:lists', bag.root); bag.fns.push(() => kit.dispose());
    const shieldMesh = kit.shield('marshalShield', primaryHex);
    const wispM: Matrix[] = [], spearM: Matrix[] = [], shieldM: Matrix[] = [];
    for (let i = 0; i < 18; i++) {
      const side = i % 2 === 0 ? -1 : 1;
      const fx = cx - laneLen * 0.45 + ((i * 1.65) % (laneLen * 0.9)) + (h01(i, 7) - 0.5) * 0.45;
      const fz = cz + side * (4.35 + h01(i, 9) * 0.65);
      const s = 0.9 + h01(i, 13) * 0.14;
      wispM.push(mat4(fx, groundAt(fx, fz) - crowdTpl.soleY * s, fz, side > 0 ? Math.PI : 0, s));
    }
    for (const [mx, mz, yaw] of bPts) {
      const s = 0.98, gy = groundAt(mx, mz), [sn, cs] = [Math.sin(yaw), Math.cos(yaw)];
      wispM.push(mat4(mx + cs * 0.65, gy - crowdTpl.soleY * s, mz - sn * 0.65, yaw, s));
      spearM.push(mat4(mx + cs * 0.95, gy + 0.06, mz - sn * 0.95, yaw, s, s, s, 0.1));
      shieldM.push(mat4(mx + cs * 0.4, gy + 0.88 * s, mz - sn * 0.4, yaw, s));
    }
    pushMatrices(crowdTpl.mesh, wispM); pushMatrices(kit.spear, spearM); pushMatrices(shieldMesh, shieldM);
    pushMatrices(kit.sword, []); pushMatrices(kit.bow, []);

    // 5. Hitched tournament steeds beside contender rail (buildRoadHerd)
    const hxBase = cx - Math.min(hx - 1.5, laneLen * 0.5 + 2.2);
    baker.add(railGeo(4.6), placeM34(hxBase, groundAt(hxBase, cz - 1.4), cz - 1.4, Math.PI / 2));
    const hPts: [number, number, number][] = [[hxBase - 1.1, cz - 2.6, Math.PI / 2], [hxBase - 1.1, cz - 0.2, Math.PI / 2], [hxBase - 1.1, cz + 2.0, Math.PI / 2]];
    const looks = horseLooks(hPts.map((_, i) => ({ id: `trn:${id}:h:${i}`, leader: i === 0, guard: true })));
    bag.addHerd('gath:lists:horses', hPts.map(([x, z, yaw], i) => {
      const hr = new TransformNode(`gath:lists:horse:${i}`, scene); hr.position.set(x, groundAt(x, z), z); hr.rotation.y = yaw;
      const bc = hexRgb(palette[i % palette.length], primaryHex);
      return { id: `tlh:${i}`, root: hr, look: { ...looks[i], cloth: [bc[0] * 0.85, bc[1] * 0.85, bc[2] * 0.85] } };
    }), groundAt);
  } else {
    // HUNTING CAMP: hunter ridge tents, lord's pavilion, campfire glow, hitched mounts & huntsmen
    const tents: [number, number, number][] = [[cx - 4.6, cz - 3.4, 0.55], [cx + 4.8, cz - 3.2, -0.55], [cx - 5.2, cz + 2.6, 2.2]];
    pushMatrices(bag.track(propGeoMesh(scene, 'gath:hunt:tents', [ridgeTentCanvas()], canvasMat, bag.root)), tents.map(([x, z, y]) => mat4(x, groundAt(x, z), z, y)));
    const rg = sh((g) => {
      for (const s of [-1, 1]) g.tube([0, 0, s * (RIDGE.L / 2 + 0.04)], [0, RIDGE.H + 0.12, s * (RIDGE.L / 2 + 0.04)], 0.036, 6, WOOD_DARK);
      g.tube([0, RIDGE.H - 0.03, -RIDGE.L / 2 - 0.14], [0, RIDGE.H - 0.03, RIDGE.L / 2 + 0.14], 0.032, 6, WOOD_DARK);
    });
    for (const [x, z, y] of tents) baker.add(rg, placeM34(x, groundAt(x, z), z, y));
    placePavilions([[cx, cz - Math.min(hz - 1.8, 5.4), 0]]);

    // Campfire logs, ember core, rising smoke puffs & camp-scoped PointLight
    const fx = cx, fz = cz + 0.4, fy = groundAt(fx, fz);
    baker.add(sh((g) => {
      for (const a of [0.25, 1.3, 2.35]) g.tube([-Math.cos(a) * 0.46, 0.08, -Math.sin(a) * 0.46], [Math.cos(a) * 0.46, 0.08, Math.sin(a) * 0.46], 0.07, 6, WOOD_DARK);
    }), placeM34(fx, fy, fz));
    const ember = bag.track(MeshBuilder.CreateCylinder('gath:hunt:embers', { diameterTop: 0.06, diameterBottom: 0.44, height: 0.48, tessellation: 7 }, scene));
    ember.material = bag.mat('gath:hunt:emberMat', '#FF7824', { em: '#FF5E14', unlit: true });
    ember.position.set(fx, fy + 0.22, fz); ember.isPickable = false; ember.parent = bag.root;

    const smoke = bag.track(MeshBuilder.CreateSphere('gath:hunt:smoke', { diameter: 0.52, segments: 6 }, scene));
    smoke.material = bag.mat('gath:hunt:smokeMat', '#8E8B84', { alpha: 0.24 });
    smoke.isPickable = false; smoke.alwaysSelectAsActiveMesh = true; smoke.parent = bag.root;
    const puffBuf = new Float32Array(4 * 16);
    for (let j = 0; j < 4; j++) puffBuf[j * 16 + 15] = 1;
    smoke.thinInstanceSetBuffer('matrix', puffBuf, 16, false);

    fireLight = new PointLight('gath:hunt:fireLight', new Vector3(fx, fy + 1.35, fz), scene);
    fireLight.diffuse = Color3.FromHexString('#FF9642'); fireLight.specular = Color3.Black(); fireLight.range = 15;
    fireLight.includedOnlyMeshes = []; fireLight.setEnabled(false);
    bag.fns.push(() => fireLight?.dispose());
    const tickFire = () => {
      if (smoke.isDisposed()) return;
      const now = performance.now(), t = now * 0.00045;
      for (let p = 0; p < 4; p++) {
        const cyc = (t + p * 0.25) % 1, s = 0.6 + cyc * 1.4, o = p * 16;
        puffBuf[o] = s; puffBuf[o + 5] = s * 0.85; puffBuf[o + 10] = s;
        puffBuf[o + 12] = fx + Math.sin(cyc * 4 + p) * 0.24; puffBuf[o + 13] = fy + 0.62 + cyc * 2.9; puffBuf[o + 14] = fz + Math.cos(cyc * 3 + p) * 0.22;
      }
      smoke.thinInstanceBufferUpdated('matrix');
      if (fireLight && fireLight.includedOnlyMeshes.length > 0) {
        const night = atmosphereOf(scene)?.state.night ?? 0.35;
        fireLight.setEnabled(true);
        fireLight.intensity = 0.25 + 0.7 * night + Math.sin(now * 0.008) * 0.06;
      }
    };
    const ob = scene.onBeforeRenderObservable.add(tickFire);
    if (ob) bag.obs.push(ob);

    // Hitched mounts + hitching rail + water trough
    const rx = cx + 4.8, rz = cz + 2.8;
    baker.add(railGeo(3.6), placeM34(rx, groundAt(rx, rz), rz, 0.35));
    baker.add(troughGeo(1.2, false), placeM34(rx - 1.6, groundAt(rx - 1.6, rz + 1.1), rz + 1.1, 0.35));
    const mounts: [number, number, number][] = [[rx - 0.9, rz + 1.1, Math.PI + 0.3], [rx + 0.8, rz + 1.25, Math.PI + 0.45]];
    const looks = horseLooks(mounts.map((_, i) => ({ id: `hnt:${id}:m:${i}`, leader: i === 0, guard: false })));
    bag.addHerd('gath:hunt:horses', mounts.map(([x, z, yaw], i) => {
      const hr = new TransformNode(`gath:hunt:horse:${i}`, scene); hr.position.set(x, groundAt(x, z), z); hr.rotation.y = yaw;
      return { id: `hntm:${i}`, root: hr, look: looks[i] };
    }), groundAt);

    // Huntsmen & beaters with yew bows and boar spears
    const hunterTpl = createCloakedTemplate(scene, 'gath:hunt:men', bag.mat('gath:hunt:menMat', '#2F3A2A', { em: '#3C4D32', es: 0.18 }), bag.root);
    bag.track(hunterTpl.mesh);
    const kit = createWeaponKit(scene, 'gath:hunt', bag.root); bag.fns.push(() => kit.dispose());
    const wispM: Matrix[] = [], bowM: Matrix[] = [], spearM: Matrix[] = [];
    const men: [number, number, number, 'bow' | 'spear'][] = [
      [cx - 2.2, cz + 2.1, 2.5, 'bow'], [cx + 2.1, cz + 1.9, -2.4, 'spear'],
      [cx - 3.6, cz - 0.8, 1.1, 'bow'], [cx + 3.4, cz - 0.9, -1.2, 'spear'],
    ];
    for (const [mx, mz, yaw, role] of men) {
      const s = 0.95, gy = groundAt(mx, mz), [sn, cs] = [Math.sin(yaw), Math.cos(yaw)];
      wispM.push(mat4(mx, gy - hunterTpl.soleY * s, mz, yaw, s));
      if (role === 'bow') bowM.push(mat4(mx - cs * 0.2 + sn * 0.34, gy + 1.05 * s, mz + sn * 0.2 + cs * 0.34, yaw, s));
      else spearM.push(mat4(mx + cs * 0.28 + sn * 0.12, gy + 0.06, mz - sn * 0.28 + cs * 0.12, yaw, s, s, s, 0.12));
    }
    pushMatrices(hunterTpl.mesh, wispM); pushMatrices(kit.bow, bowM); pushMatrices(kit.spear, spearM); pushMatrices(kit.sword, []);
  }

  const builtTimber = baker.mesh(`gath:${kind}:timber`, scene);
  if (builtTimber) { builtTimber.material = vmat; builtTimber.parent = bag.root; bag.track(builtTimber); }
  if (fireLight) {
    fireLight.includedOnlyMeshes = bag.meshes.filter((m) => !m.isDisposed() && m.name !== 'gath:hunt:embers');
    if (fireLight.includedOnlyMeshes.length > 0) fireLight.setEnabled(true);
  }
  return { root: bag.root, dispose: () => bag.dispose() };
}
