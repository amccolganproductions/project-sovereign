import {
  Color3, DynamicTexture, Matrix, Mesh, MeshBuilder, type Observer, PointLight, Quaternion, Scene,
  StandardMaterial, Texture, TransformNode, Vector3, VertexBuffer, VertexData,
} from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import {
  campMaterial, type CampMaterialKind, PAVILION, pavilionCanvas, pavilionPennant,
  type PropGeo, RIDGE, ridgeTentCanvas,
} from './campProps';
import { DEFAULT_FIGURE, type FigureParams, makeFigureMesh } from './ghostFigure';
import { paintArmsToCanvas, tinctureHex } from './heraldryCanvas';
import { selfHealMips } from './textureHeal';
import {
  Baker, type Geo, grindstoneGeo, h01, IRON, place as placeM34, railGeo, type RGB,
  Shaper, STRAW, timberGeo, troughGeo, tubGeo, WATER, wheelGeo, WOOD, WOOD_DARK, WOOD_PALE,
} from './settlementLifeProps';
import { buildRoadHerd, HORSE_SEAT_Y, horseLooks, type RoadHorseSpec } from '../world/road/roadHorse';
import type { BaileyWorkAnchor, BaileyWorksOverlay, SiegeCampOverlay } from '../net/BackendAPI';
import type { ArmsSpec } from '../ui/heraldry/index';

export interface PropGroupHandle { root: TransformNode; dispose(): void; }
export interface CloakedTemplate { mesh: Mesh; soleY: number; hipY: number; H: number; }
export interface WeaponKit { spear: Mesh; sword: Mesh; bow: Mesh; shield(name: string, hex: string, arms?: ArmsSpec | null): Mesh; dispose(): void; }

const hasArms = (a?: ArmsSpec | null): a is ArmsSpec => !!a?.field?.t?.length;
function heraldryTex(scene: Scene, name: string, arms: ArmsSpec, mode: 'banner' | 'shield'): DynamicTexture {
  const S = 256;
  const tex = new DynamicTexture(name, { width: S, height: S }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const ctx = tex.getContext() as unknown as CanvasRenderingContext2D;
  paintArmsToCanvas(ctx, arms, S, S, mode, mode === 'banner' ? { folds: true, border: true } : {});
  tex.hasAlpha = mode === 'shield';
  tex.wrapU = Texture.CLAMP_ADDRESSMODE;
  tex.wrapV = Texture.CLAMP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 8;
  tex.update(true);
  selfHealMips(scene, tex);
  return tex;
}

type GroundAt = (x: number, z: number) => number;
const SOLDIER_FIG: FigureParams = { ...DEFAULT_FIGURE, shoulder: 0.65, buff: 0.6, foldSeed: 2 };
const STEEL: RGB = [0.64, 0.68, 0.72];
const validHex = (hex: string | undefined, fb: string): string => (hex && /^#[0-9a-fA-F]{6}$/.test(hex) ? hex : fb);
const hexRgb = (hex: string | undefined, fb: string): RGB => { const c = Color3.FromHexString(validHex(hex, fb)); return [c.r, c.g, c.b]; };

export const mat4 = (x: number, y: number, z: number, yaw = 0, sx = 1, sy = sx, sz = sx, rx = 0, rz = 0): Matrix =>
  Matrix.Compose(new Vector3(sx, sy, sz), Quaternion.FromEulerAngles(rx, yaw, rz), new Vector3(x, y, z));
const sh = (fn: (g: Shaper) => void): Geo => { const g = new Shaper(); fn(g); return g.geo(); };

export function pushMatrices(mesh: Mesh, list: Matrix[]): void {
  if (!list.length) { mesh.setEnabled(false); return; }
  const buf = new Float32Array(list.length * 16);
  for (let i = 0; i < list.length; i++) list[i].copyToArray(buf, i * 16);
  mesh.setEnabled(true); mesh.thinInstanceSetBuffer('matrix', buf, 16, true);
  mesh.thinInstanceRefreshBoundingInfo(true);
}

/** Standalone thin-instanceable cloaked-wisp template (never mutates ghostFigure's master). */
export function createCloakedTemplate(scene: Scene, name: string, mat: StandardMaterial, parent: TransformNode, figure?: FigureParams): CloakedTemplate {
  const built = makeFigureMesh(scene, `${name}:src`, figure ?? SOLDIER_FIG, 'far');
  const pos = built.mesh.getVerticesData(VertexBuffer.PositionKind);
  const nrm = built.mesh.getVerticesData(VertexBuffer.NormalKind);
  const idx = built.mesh.getIndices();
  built.mesh.dispose(false, false);
  const mesh = new Mesh(name, scene); const vd = new VertexData();
  if (pos) vd.positions = new Float32Array(pos);
  if (nrm) vd.normals = new Float32Array(nrm);
  if (idx) vd.indices = idx instanceof Uint32Array ? new Uint32Array(idx) : new Uint16Array(idx);
  vd.applyToMesh(mesh); mesh.material = mat; mesh.isPickable = false; mesh.alwaysSelectAsActiveMesh = true; mesh.parent = parent;
  return { mesh, soleY: built.soleY, hipY: built.hipY, H: built.H };
}

export function geoToMesh(scene: Scene, name: string, g: Geo, mat: StandardMaterial, parent: TransformNode): Mesh {
  const m = new Mesh(name, scene); const vd = new VertexData();
  vd.positions = g.pos; vd.normals = g.nrm; vd.colors = g.col; vd.indices = g.idx; vd.applyToMesh(m);
  m.material = mat; m.isPickable = false; m.alwaysSelectAsActiveMesh = true; m.parent = parent; return m;
}

function propGeoMesh(scene: Scene, name: string, geos: PropGeo[], mat: StandardMaterial, parent: TransformNode): Mesh {
  const parts = geos.map((g, i) => {
    const m = new Mesh(`${name}:g${i}`, scene); const vd = new VertexData();
    vd.positions = g.positions; vd.indices = g.indices; vd.uvs = g.uvs; vd.colors = g.colors;
    vd.normals = g.normals ?? (() => { const n: number[] = []; VertexData.ComputeNormals(g.positions, g.indices, n); return n; })();
    vd.applyToMesh(m); return m;
  });
  const mesh = parts.length === 1 ? parts[0] : Mesh.MergeMeshes(parts, true, true, undefined, false, false)!;
  mesh.name = name; mesh.material = mat; mesh.isPickable = false; mesh.alwaysSelectAsActiveMesh = true; mesh.parent = parent; return mesh;
}

/** Shared thin-instanced medieval spears, swords, yew bows & heater shields. */
export function createWeaponKit(scene: Scene, prefix: string, parent: TransformNode): WeaponKit {
  const vmat = new StandardMaterial(`${prefix}:wmat`, scene);
  vmat.diffuseColor = Color3.White(); vmat.specularColor = Color3.Black(); vmat.ambientColor = Color3.White();
  const spear = geoToMesh(scene, `${prefix}:spear`, sh((g) => { g.tube([0, 0, 0], [0, 2.38, 0], 0.022, 6, WOOD); g.beam([0, 2.36, 0], [0, 2.74, 0], 0.075, STEEL, 0.008); }), vmat, parent);
  const sword = geoToMesh(scene, `${prefix}:sword`, sh((g) => { g.tube([0, -0.04, 0], [0, 0.16, 0], 0.02, 6, WOOD_DARK); g.box([-0.13, 0.15, -0.025], [0.13, 0.19, 0.025], IRON); g.beam([0, 0.19, 0], [0, 1.02, 0], 0.055, STEEL, 0.012); }), vmat, parent);
  const bow = geoToMesh(scene, `${prefix}:bow`, sh((g) => {
    const bp: [number, number, number][] = [[0, -0.74, -0.34], [0, -0.42, -0.11], [0, 0, 0], [0, 0.42, -0.11], [0, 0.74, -0.34]];
    for (let i = 0; i < bp.length - 1; i++) g.beam(bp[i], bp[i + 1], 0.036, WOOD_PALE, 0.03);
    g.beam(bp[0], bp[bp.length - 1], 0.012, STRAW);
  }), vmat, parent);
  const meshes: Mesh[] = [spear, sword, bow];
  const extraMats: StandardMaterial[] = [];
  const extraTexs: DynamicTexture[] = [];
  const shield = (name: string, hex: string, arms?: ArmsSpec | null): Mesh => {
    if (hasArms(arms)) {
      const m = new Mesh(`${prefix}:${name}`, scene);
      const vd = new VertexData();
      vd.positions = [-0.37, -0.4, 0, 0.37, -0.4, 0, 0.37, 0.34, 0, -0.37, 0.34, 0];
      vd.normals = [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1];
      vd.uvs = [1, 0, 0, 0, 0, 1, 1, 1];
      vd.indices = [0, 2, 1, 0, 3, 2];
      vd.applyToMesh(m);
      const tex = heraldryTex(scene, `${prefix}:${name}:tex`, arms, 'shield');
      const smat = new StandardMaterial(`${prefix}:${name}:mat`, scene);
      smat.diffuseColor = Color3.White(); smat.specularColor = Color3.Black(); smat.ambientColor = Color3.White();
      smat.backFaceCulling = false; smat.maxSimultaneousLights = 8; smat.diffuseTexture = tex;
      m.material = smat; m.isPickable = false; m.alwaysSelectAsActiveMesh = true; m.parent = parent;
      extraTexs.push(tex); extraMats.push(smat); meshes.push(m);
      return m;
    }
    const m = geoToMesh(scene, `${prefix}:${name}`, sh((g) => {
      g.poly2([[-0.26, 0.34, 0], [0.26, 0.34, 0], [0.24, -0.04, 0], [0, -0.4, 0], [-0.24, -0.04, 0]], [0, 0, 1], hexRgb(hex, '#6B4E2E'), 0.55);
      g.box([-0.06, 0.02, -0.02], [0.06, 0.14, 0.045], STEEL);
    }), vmat, parent);
    meshes.push(m); return m;
  };
  return {
    spear, sword, bow, shield,
    dispose() {
      for (const m of meshes) if (!m.isDisposed()) m.dispose(false, false);
      for (const t of extraTexs) t.dispose();
      for (const mt of extraMats) mt.dispose();
      vmat.dispose();
    },
  };
}

function makeBag(scene: Scene, name: string) {
  const root = new TransformNode(name, scene);
  const meshes: Mesh[] = []; const mats: StandardMaterial[] = []; const campMats: StandardMaterial[] = [];
  const obs: Observer<Scene>[] = []; const fns: Array<() => void> = [];
  let done = false;
  return {
    root, meshes, obs, fns,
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
      const existed = !!scene.getMaterialByName(`mat:camp:${kind}`); const m = campMaterial(scene, kind);
      if (!existed && !campMats.includes(m)) campMats.push(m); return m;
    },
    addHerd(n: string, specs: RoadHorseSpec[], groundAt: GroundAt): void {
      const herd = buildRoadHerd(scene, specs);
      if (!herd) { for (const s of specs) s.root.dispose(); return; }
      herd.step(groundAt); herd.mesh.name = n; herd.mesh.refreshBoundingInfo(); herd.mesh.parent = root;
      const hm = herd.mesh.material as StandardMaterial | null; if (hm) hm.name = `mat:${n}`;
      fns.push(() => { if (!herd.mesh.isDisposed()) herd.mesh.dispose(false, false); hm?.dispose(); for (const s of specs) if (!s.root.isDisposed()) s.root.dispose(); });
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

const engineGeo = (kind: 'mantlet' | 'ram' | 'tower' | 'trebuchet'): Geo => sh((g) => {
  if (kind === 'mantlet') {
    g.poly2([[-1.1, 0, 0.25], [1.1, 0, 0.25], [1.1, 1.8, -0.12], [-1.1, 1.8, -0.12]], [0, 0.2, 1], WOOD, 0.78);
    g.beam([-1.12, 1.2, 0.02], [1.12, 1.2, 0.02], 0.09, IRON);
    for (const s of [-0.75, 0.75]) g.beam([s, 1.35, -0.05], [s, 0, -0.82], 0.12, WOOD_DARK);
  } else if (kind === 'ram') {
    for (const s of [-0.9, 0.9]) { g.box([s - 0.08, 0.3, -1.5], [s + 0.08, 1.85, 1.5], WOOD); g.beam([s, 1.85, -1.55], [0, 2.5, -1.55], 0.14, WOOD_DARK); g.beam([s, 1.85, 1.55], [0, 2.5, 1.55], 0.14, WOOD_DARK); }
    g.poly2([[-1.02, 1.8, -1.65], [0, 2.55, -1.65], [0, 2.55, 1.65], [-1.02, 1.8, 1.65]], [-0.6, 0.8, 0], WOOD_PALE, 0.7);
    g.poly2([[1.02, 1.8, 1.65], [0, 2.55, 1.65], [0, 2.55, -1.65], [1.02, 1.8, -1.65]], [0.6, 0.8, 0], WOOD_PALE, 0.7);
    g.tube([0, 1.08, -1.5], [0, 1.08, 2.25], 0.17, 8, WOOD_DARK); g.beam([0, 1.08, 2.18], [0, 1.08, 2.7], 0.36, IRON, 0.14);
  } else if (kind === 'tower') {
    g.box([-1.25, 0.45, -1.25], [1.25, 5.5, 1.25], WOOD); g.box([-1.35, 5.5, -1.35], [1.35, 5.68, 1.35], WOOD_DARK); g.box([-1.05, 4.1, 1.25], [1.05, 6.0, 1.4], WOOD_PALE);
  } else {
    for (const s of [-0.95, 0.95]) { g.box([s - 0.12, 0, -1.9], [s + 0.12, 0.28, 1.9], WOOD_DARK); g.beam([s, 0.2, -1.35], [s, 3.25, 0], 0.18, WOOD); g.beam([s, 0.2, 1.35], [s, 3.25, 0], 0.18, WOOD); }
    g.tube([-1.05, 3.1, 0], [1.05, 3.1, 0], 0.1, 8, IRON); g.beam([0, 2.45, 1.25], [0, 4.75, -3.2], 0.18, WOOD_PALE, 0.11); g.box([-0.48, 1.55, 0.75], [0.48, 2.55, 1.72], WOOD_DARK);
  }
});

/** 3D besieging camp outside a settlement/castle perimeter, terrain-masked via groundAt. */
export function buildSiegeCamp(scene: Scene, camp: SiegeCampOverlay, groundAt: GroundAt): PropGroupHandle {
  const bag = makeBag(scene, `siegeCamp:${camp.war_id || 'active'}`);
  if (!camp.active) return { root: bag.root, dispose: () => bag.dispose() };
  const canvasMat = bag.campMat('canvas'); const woodMat = bag.campMat('wood'); const vmat = bag.mat('siege:vmat', '#FFFFFF');
  const bannerHex = validHex(camp.banner_color, '#7A2323'); const campBaker = new Baker();
  const atkArms = hasArms(camp.attacker_arms) ? camp.attacker_arms : null;
  const track = (m: Mesh) => { bag.meshes.push(m); return m; };
  const poleMesh = (n: string, h: number, d: number) => {
    const m = track(MeshBuilder.CreateCylinder(n, { height: h, diameter: d, tessellation: 6 }, scene));
    const vc = new Float32Array(m.getTotalVertices() * 4);
    for (let i = 0; i < vc.length; i += 4) { vc[i] = 0.36; vc[i + 1] = 0.27; vc[i + 2] = 0.17; vc[i + 3] = 1; }
    m.setVerticesData(VertexBuffer.ColorKind, vc); m.material = woodMat; m.isPickable = false; m.parent = bag.root; return m;
  };
  // 1. Tents (campProps sagging canvas + wood poles)
  const pavs = (camp.tents ?? []).filter((t) => t.kind === 'pavilion');
  const sols = (camp.tents ?? []).filter((t) => t.kind !== 'pavilion');
  if (pavs.length) {
    pushMatrices(track(propGeoMesh(scene, 'siege:pavilions', [pavilionCanvas(atkArms), pavilionPennant(atkArms)], canvasMat, bag.root)), pavs.map((t) => mat4(t.x, groundAt(t.x, t.z), t.z, t.yaw)));
    pushMatrices(poleMesh('siege:pavPoles', PAVILION.apex + 0.3, 0.11), pavs.map((t) => mat4(t.x, groundAt(t.x, t.z) + (PAVILION.apex + 0.3) / 2, t.z, t.yaw)));
  }
  if (sols.length) {
    pushMatrices(track(propGeoMesh(scene, 'siege:tents', [ridgeTentCanvas()], canvasMat, bag.root)), sols.map((t) => mat4(t.x, groundAt(t.x, t.z), t.z, t.yaw)));
    const rg = sh((g) => { for (const s of [-1, 1]) g.tube([0, 0, s * (RIDGE.L / 2 + 0.04)], [0, RIDGE.H + 0.12, s * (RIDGE.L / 2 + 0.04)], 0.036, 6, WOOD_DARK); g.tube([0, RIDGE.H - 0.03, -RIDGE.L / 2 - 0.14], [0, RIDGE.H - 0.03, RIDGE.L / 2 + 0.14], 0.032, 6, WOOD_DARK); });
    for (const t of sols) campBaker.add(rg, placeM34(t.x, groundAt(t.x, t.z), t.z, t.yaw));
  }
  // 2. Watchfires (logs + ember core + animated rising smoke puffs + 1 warm camp-scoped PointLight)
  const fires = camp.watchfires ?? [];
  let fireLight: PointLight | null = null;
  if (fires.length) {
    const fPts = fires.map(([fx, fz]): [number, number, number] => [fx, groundAt(fx, fz), fz]);
    const lg = sh((g) => { for (const a of [0.25, 1.3, 2.35]) g.tube([-Math.cos(a) * 0.45, 0.08, -Math.sin(a) * 0.45], [Math.cos(a) * 0.45, 0.08, Math.sin(a) * 0.45], 0.068, 6, WOOD_DARK); });
    for (const [x, y, z] of fPts) campBaker.add(lg, placeM34(x, y, z));
    const ember = track(MeshBuilder.CreateCylinder('siege:embers', { diameterTop: 0.06, diameterBottom: 0.44, height: 0.46, tessellation: 7 }, scene));
    ember.material = bag.mat('siege:ember', '#FF7824', { em: '#FF5E14', unlit: true }); ember.isPickable = false; ember.parent = bag.root;
    pushMatrices(ember, fPts.map(([x, y, z]) => mat4(x, y + 0.22, z)));
    const smoke = track(MeshBuilder.CreateSphere('siege:smoke', { diameter: 0.56, segments: 6 }, scene));
    smoke.material = bag.mat('siege:smoke', '#8E8B84', { alpha: 0.24 }); smoke.isPickable = false; smoke.alwaysSelectAsActiveMesh = true; smoke.parent = bag.root;
    const puffBuf = new Float32Array(fPts.length * 4 * 16);
    for (let j = 0; j < fPts.length * 4; j++) puffBuf[j * 16 + 15] = 1;
    smoke.thinInstanceSetBuffer('matrix', puffBuf, 16, false);
    fireLight = new PointLight('siege:fireLight', new Vector3(fPts[0][0], fPts[0][1] + 1.4, fPts[0][2]), scene);
    fireLight.diffuse = Color3.FromHexString('#FF9340'); fireLight.specular = Color3.Black(); fireLight.range = 16;
    fireLight.includedOnlyMeshes = []; fireLight.setEnabled(false);
    bag.fns.push(() => fireLight?.dispose());
    const tickSmoke = () => {
      if (smoke.isDisposed()) return;
      const t = performance.now() * 0.00045; let k = 0;
      for (let i = 0; i < fPts.length; i++) {
        const [fx, gy, fz] = fPts[i];
        for (let p = 0; p < 4; p++) {
          const cyc = (t + p * 0.25 + i * 0.17) % 1; const s = 0.65 + cyc * 1.45; const o = k++ * 16;
          puffBuf[o] = s; puffBuf[o + 5] = s * 0.85; puffBuf[o + 10] = s;
          puffBuf[o + 12] = fx + Math.sin(cyc * 4 + i) * 0.28; puffBuf[o + 13] = gy + 0.6 + cyc * 3.1; puffBuf[o + 14] = fz + Math.cos(cyc * 3 + p) * 0.24;
        }
      }
      smoke.thinInstanceBufferUpdated('matrix');
      if (fireLight && fireLight.includedOnlyMeshes.length > 0) {
        const n = atmosphereOf(scene)?.state.night ?? 0;
        const on = n > 0.05;
        fireLight.setEnabled(on);
        if (on) fireLight.intensity = 0.15 + 0.75 * n;
      }
    };
    tickSmoke(); const ob = scene.onBeforeRenderObservable.add(tickSmoke); if (ob) bag.obs.push(ob);
  }
  // 3. Banners, Siege Engines & Cavalry Posts (buildRoadHerd)
  const banners = camp.banners ?? [];
  if (banners.length) {
    const bCloth = track(MeshBuilder.CreatePlane('siege:bCloth', { width: 1.05, height: 0.82 }, scene));
    if (atkArms) {
      const bTex = heraldryTex(scene, `siege:bTex:${camp.war_id || 'active'}`, atkArms, 'banner');
      bag.fns.push(() => bTex.dispose());
      const bMat = bag.mat('siege:bMat', '#FFFFFF', { dbl: true });
      bMat.diffuseTexture = bTex;
      bCloth.material = bMat;
    } else {
      bCloth.material = bag.mat('siege:bMat', bannerHex, { dbl: true });
    }
    bCloth.isPickable = false; bCloth.parent = bag.root;
    pushMatrices(poleMesh('siege:bPole', 3.6, 0.09), banners.map((b) => mat4(b.x, groundAt(b.x, b.z) + 1.8, b.z, b.yaw)));
    pushMatrices(bCloth, banners.map((b) => mat4(b.x + Math.cos(b.yaw) * 0.52, groundAt(b.x, b.z) + 3.05, b.z - Math.sin(b.yaw) * 0.52, b.yaw)));
  }
  const engines = camp.engines ?? []; const wh = engines.some((e) => e.kind === 'ram' || e.kind === 'tower') ? wheelGeo() : null;
  for (const e of engines) {
    campBaker.add(engineGeo(e.kind), placeM34(e.x, groundAt(e.x, e.z), e.z, e.yaw));
    if (wh && (e.kind === 'ram' || e.kind === 'tower')) {
      const [sn, cs] = [Math.sin(e.yaw), Math.cos(e.yaw)]; const ox = e.kind === 'tower' ? 1.28 : 0.96;
      for (const sx of [-ox, ox]) for (const sz of [-0.95, 0.95]) { const wx = e.x + cs * sx + sn * sz; const wz = e.z - sn * sx + cs * sz; campBaker.add(wh, placeM34(wx, groundAt(wx, wz), wz, e.yaw + Math.PI / 2, 0.72)); }
    }
  }
  const cav = camp.cavalry_posts ?? [];
  const atkT1 = atkArms?.field.t[0];
  const atkT2 = atkArms ? (atkArms.field.t[1] ?? atkArms.ordinary?.t ?? atkArms.charge?.t ?? atkT1) : undefined;
  const c1 = hexRgb(atkT1 ? tinctureHex(atkT1) : bannerHex, '#7A2323');
  const c2 = atkT2 ? hexRgb(tinctureHex(atkT2), bannerHex) : c1;
  if (cav.length) {
    const looks = horseLooks(cav.map((_, i) => ({ id: `${camp.war_id}:cav:${i}`, leader: i === 0, guard: true })));
    bag.addHerd('siege:cavalry', cav.map((c, i) => {
      const root = new TransformNode(`siege:horse:${i}`, scene); root.position.set(c.x, groundAt(c.x, c.z), c.z); root.rotation.y = c.yaw;
      const col = i === 0 || i % 2 === 0 ? c1 : c2;
      return { id: `scav:${i}`, root, look: { ...looks[i], cloth: [col[0] * 0.85, col[1] * 0.85, col[2] * 0.85] } };
    }), groundAt);
    const sg = sh((g) => g.tube([0, 0, 0], [0, 1.05, 0], 0.04, 6, WOOD_DARK));
    for (const c of cav) { const sx = c.x + Math.sin(c.yaw) * 1.1; const sz = c.z + Math.cos(c.yaw) * 1.1; campBaker.add(sg, placeM34(sx, groundAt(sx, sz), sz)); }
  }
  const campTimber = campBaker.mesh('siege:timber', scene);
  if (campTimber) { campTimber.material = vmat; campTimber.parent = bag.root; track(campTimber); }
  // 4. Cloaked-Wisp Besiegers + Weapons (resting by tents/fires vs battle ranks)
  const wispEmHex = atkT1 ? tinctureHex(atkT1) : bannerHex;
  const tpl = createCloakedTemplate(scene, 'siege:soldiers', bag.mat('siege:wispMat', '#2B2F37', { em: wispEmHex, es: 0.28 }), bag.root);
  track(tpl.mesh);
  const kit = createWeaponKit(scene, 'siege', bag.root); bag.fns.push(() => kit.dispose());
  const shieldMesh = kit.shield('shield', bannerHex, atkArms);
  const wispM: Matrix[] = []; const spearM: Matrix[] = []; const shieldM: Matrix[] = []; const swordM: Matrix[] = []; const bowM: Matrix[] = [];
  const stand = (x: number, z: number, yaw: number, seed: number, role: 'spear' | 'sword' | 'bow') => {
    const s = 0.92 + h01(seed, 3) * 0.16; const gy = groundAt(x, z); const [sn, cs] = [Math.sin(yaw), Math.cos(yaw)];
    wispM.push(mat4(x, gy - tpl.soleY * s, z, yaw, s));
    if (role === 'bow') { bowM.push(mat4(x - cs * 0.2 + sn * 0.34, gy + 1.05 * s, z + sn * 0.2 + cs * 0.34, yaw, s)); return; }
    shieldM.push(mat4(x - cs * 0.27 + sn * 0.22, gy + 0.88 * s, z + sn * 0.27 + cs * 0.22, yaw, s));
    if (role === 'spear') spearM.push(mat4(x + cs * 0.28 + sn * 0.12, gy + 0.06, z - sn * 0.28 + cs * 0.12, yaw, s, s, s, camp.battle_ongoing ? 0.34 : 0.08));
    else swordM.push(mat4(x + cs * 0.28 + sn * 0.22, gy + 0.84 * s, z - sn * 0.28 + cs * 0.22, yaw, s, s, s, 0.55));
  };
  const pickets = camp.pickets ?? [];
  const total = Math.max(14, Math.min(72, (camp.tents?.length ?? 0) * 4 + pickets.length * 2 + engines.length * 3));
  const restFrac = camp.battle_ongoing ? Math.max(0, Math.min(0.25, camp.resting_share ?? 0.15)) : Math.max(0.55, Math.min(0.85, camp.resting_share ?? 0.72));
  const nRest = Math.round(total * restFrac);
  for (let i = 0; i < nRest; i++) {
    let rx = 0; let rz = 0; let ry = 0;
    if (fires.length > 0 && (i % 2 === 0 || !camp.tents?.length)) {
      const [fx, fz] = fires[i % fires.length]; const a = h01(i, 11) * Math.PI * 2; const r = 1.35 + h01(i, 12) * 0.85;
      rx = fx + Math.sin(a) * r; rz = fz + Math.cos(a) * r; ry = Math.atan2(-Math.sin(a), -Math.cos(a));
    } else if (camp.tents?.length) {
      const t = camp.tents[i % camp.tents.length]; const off = (t.kind === 'pavilion' ? 1.0 : 0.55) + h01(i, 13) * 1.45;
      const lat = t.kind === 'pavilion' ? (h01(i, 14) - 0.5) * 0.9 : 0.1 + h01(i, 14) * 0.65; const [sn, cs] = [Math.sin(t.yaw), Math.cos(t.yaw)];
      rx = t.x + sn * off + cs * lat; rz = t.z + cs * off - sn * lat; ry = t.yaw + (h01(i, 15) - 0.5) * 0.7;
    } else continue;
    const s = 0.9 + h01(i, 5) * 0.14; const sy = s * 0.68; wispM.push(mat4(rx, groundAt(rx, rz) + 0.075 * tpl.H * sy, rz, ry, s, sy, s));
  }
  const nDuty = Math.max(pickets.length, total - nRest);
  for (let i = 0; i < nDuty; i++) {
    if (i < pickets.length) stand(pickets[i].x, pickets[i].z, pickets[i].yaw, 200 + i, 'spear');
    else if (camp.battle_ongoing && (engines.length || pickets.length)) {
      const an = engines.length ? engines[i % engines.length] : pickets[i % pickets.length];
      const rank = Math.floor((i - pickets.length) / Math.max(1, engines.length || pickets.length));
      const lat = ((i % 5) - 2) * 1.15 + (h01(i, 21) - 0.5) * 0.35; const back = 1.6 + rank * 1.5;
      const [sn, cs] = [Math.sin(an.yaw), Math.cos(an.yaw)];
      stand(an.x - sn * back + cs * lat, an.z - cs * back - sn * lat, an.yaw, 300 + i, rank >= 2 ? 'bow' : i % 3 === 0 ? 'sword' : 'spear');
    } else if (camp.tents?.length) { const t = camp.tents[i % camp.tents.length]; stand(t.x + Math.cos(t.yaw) * 2.1, t.z - Math.sin(t.yaw) * 2.1, t.yaw, 400 + i, 'spear'); }
  }
  if (camp.battle_ongoing) cav.forEach((c) => {
    const s = 0.95; const gy = groundAt(c.x, c.z);
    wispM.push(mat4(c.x, gy + HORSE_SEAT_Y - tpl.hipY * s, c.z, c.yaw, s));
    spearM.push(mat4(c.x + Math.cos(c.yaw) * 0.34, gy + HORSE_SEAT_Y + 0.1, c.z - Math.sin(c.yaw) * 0.34, c.yaw, s, s, s, 0.55));
  });
  pushMatrices(tpl.mesh, wispM); pushMatrices(kit.spear, spearM); pushMatrices(shieldMesh, shieldM); pushMatrices(kit.sword, swordM); pushMatrices(kit.bow, bowM);
  if (fireLight) {
    fireLight.includedOnlyMeshes = bag.meshes.filter((m) => !m.isDisposed() && m.name !== 'siege:embers');
    const n = atmosphereOf(scene)?.state.night ?? 0;
    const on = n > 0.05 && fireLight.includedOnlyMeshes.length > 0;
    fireLight.setEnabled(on);
    if (on) fireLight.intensity = 0.15 + 0.75 * n;
  }
  return { root: bag.root, dispose: () => bag.dispose() };
}

/** Castle bailey military works props inside the ward, terrain-grounded via groundAt. */
export function buildBaileyWorks(scene: Scene, works: BaileyWorksOverlay, groundAt: GroundAt): PropGroupHandle {
  const bag = makeBag(scene, 'baileyWorks'); const vmat = bag.mat('bailey:vmat', '#FFFFFF'); const baker = new Baker();
  const pt = (a: BaileyWorkAnchor, lx: number, lz: number): [number, number, number] => {
    const [sn, cs] = [Math.sin(a.yaw), Math.cos(a.yaw)]; const wx = a.x + cs * lx + sn * lz; const wz = a.z - sn * lx + cs * lz; return [wx, groundAt(wx, wz), wz];
  };
  const at = (a: BaileyWorkAnchor, lx: number, lz: number, dy = 0) => { const [wx, wy, wz] = pt(a, lx, lz); return placeM34(wx, wy, wz, a.yaw + dy); };
  const scaffold = (a: BaileyWorkAnchor, seed: number) => {
    const h = 1.6 + Math.min(3, Math.max(1, a.stage)) * 0.55; const g = new Shaper();
    for (const x of [-1.4, 1.4]) for (const z of [-1.0, 1.0]) g.tube([x, 0, z], [x, h, z], 0.07, 6, WOOD_PALE);
    for (const z of [-1.0, 1.0]) g.beam([-1.45, h * 0.75, z], [1.45, h * 0.75, z], 0.1, WOOD);
    baker.add(g.geo(), at(a, 0, 0)); baker.add(timberGeo(2.2, Math.min(3, Math.max(1, a.stage)), seed), at(a, 0, 0.15, 0.18));
  };
  const bar = works.barracks;
  if (bar && (bar.built || bar.stage >= 1)) {
    if (!bar.built) scaffold(bar, 1);
    else {
      const pell = sh((g) => { g.tube([0, 0, 0], [0, 1.72, 0], 0.13, 8, WOOD, WOOD_PALE, [{ at: 0.72, c: IRON }]); g.beam([-0.42, 1.18, 0], [0.42, 1.18, 0], 0.09, WOOD_DARK); });
      const butt = sh((g) => { for (const l of [[-0.45, -0.25], [0.45, -0.25], [0, -0.62]]) g.beam([l[0], 0, l[1]], [0, 1.28, -0.06], 0.07, WOOD_DARK); g.tube([0, 1.12, -0.1], [0, 1.12, 0.14], 0.48, 12, STRAW, [0.84, 0.79, 0.65]); g.tube([0, 1.12, 0.14], [0, 1.12, 0.17], 0.18, 10, [0.64, 0.17, 0.15]); });
      const sr = sh((g) => { g.beam([-0.82, 0.78, 0], [0.82, 0.78, 0], 0.08, WOOD); for (const x of [-0.75, 0.75]) { g.beam([x, 0, -0.22], [x, 1.0, 0], 0.08, WOOD_DARK); g.beam([x, 0, 0.22], [x, 1.0, 0], 0.08, WOOD_DARK); } for (const x of [-0.45, 0, 0.45]) g.tube([x, 0.02, -0.12], [x, 1.78, 0.14], 0.022, 6, WOOD_PALE); });
      for (const [lx, lz] of [[-1.7, 0.7], [-0.5, 0.9], [0.7, 0.7]]) baker.add(pell, at(bar, lx, lz));
      for (const [lx, lz] of [[-1.1, -1.3], [0.9, -1.3]]) baker.add(butt, at(bar, lx, lz));
      baker.add(sr, at(bar, 1.9, 0.1, Math.PI / 2));
    }
  }
  const arm = works.armoury;
  if (arm && (arm.built || arm.stage >= 1)) {
    if (!arm.built) scaffold(arm, 2);
    else {
      baker.add(sh((g) => {
        g.beam([-1.32, 0.95, -0.18], [1.32, 0.95, -0.18], 0.09, WOOD);
        for (const x of [-1.3, 1.3]) { g.tube([x, 0, -0.55], [x, 2.1, -0.55], 0.065, 6, WOOD_DARK); g.tube([x, 0, 0.55], [x, 1.9, 0.55], 0.065, 6, WOOD_DARK); }
        g.poly2([[-1.5, 2.14, -0.75], [1.5, 2.14, -0.75], [1.5, 1.9, 0.75], [-1.5, 1.9, 0.75]], [0, 0.98, 0.16], WOOD, 0.72);
        for (const x of [-1.0, -0.4, 0.4, 1.0]) { g.tube([x, 0.04, -0.22], [x, 1.9, -0.22], 0.022, 6, WOOD_PALE); g.beam([x, 1.88, -0.22], [x, 2.15, -0.22], 0.06, STEEL, 0.01); }
        const sc: RGB[] = [[0.48, 0.34, 0.18], [0.52, 0.16, 0.14], [0.22, 0.32, 0.46]];
        [-0.75, 0, 0.75].forEach((x, i) => g.poly2([[x - 0.24, 1.15, 0.16], [x + 0.24, 1.15, 0.16], [x + 0.2, 0.72, 0.22], [x, 0.48, 0.24], [x - 0.2, 0.72, 0.22]], [0, 0, 1], sc[i], 0.6));
      }), at(arm, -0.45, 0));
      baker.add(grindstoneGeo(), at(arm, 1.2, 0.55, 0.3));
      baker.add(sh((g) => { g.tube([0, 0, 0], [0, 1.56, 0], 0.05, 6, WOOD_DARK); g.beam([-0.38, 1.24, 0], [0.38, 1.24, 0], 0.08, WOOD_DARK); g.box([-0.22, 0.76, -0.12], [0.22, 1.32, 0.12], [0.38, 0.41, 0.45]); g.tube([0, 1.44, 0], [0, 1.72, 0], 0.14, 8, STEEL); }), at(arm, 2.1, 0.45));
    }
  }
  const stb = works.stables;
  if (stb && (stb.built || stb.stage >= 1)) {
    if (!stb.built) scaffold(stb, 3);
    else {
      baker.add(sh((g) => { g.box([-1.8, 0, -1.25], [1.8, 2.35, -1.12], WOOD); for (const x of [-1.8, 1.8]) g.box([x - 0.07, 0, -1.2], [x + 0.07, 2.15, 1.2], WOOD_DARK); g.poly2([[-1.95, 2.42, -1.4], [1.95, 2.42, -1.4], [1.95, 2.08, 1.45], [-1.95, 2.08, 1.45]], [0, 0.98, 0.12], WOOD_PALE, 0.7); }), at(stb, 0, -0.75));
      baker.add(railGeo(2.6), at(stb, 0, 1.65)); baker.add(troughGeo(1.3, false), at(stb, -0.95, 1.05));
      baker.add(sh((g) => g.box([-0.55, 0.38, -0.2], [0.55, 0.5, 0.2], STRAW)), at(stb, -0.95, 1.05)); baker.add(tubGeo(0.32, 0.78, WATER, true), at(stb, 1.2, 1.1));
      const looks = horseLooks([{ id: 'bailey:horse:0', leader: false, guard: true }, { id: 'bailey:horse:1', leader: false, guard: false }]);
      bag.addHerd('bailey:stables:horses', [[-0.85, 0.55, 0.25], [0.95, 0.62, -0.22]].map(([lx, lz, dy], i) => {
        const [wx, wy, wz] = pt(stb, lx, lz); const root = new TransformNode(`bailey:horse:${i}`, scene);
        root.position.set(wx, wy, wz); root.rotation.y = stb.yaw + dy; return { id: `bstb:${i}`, root, look: looks[i] };
      }), groundAt);
    }
  }
  const built = baker.mesh('bailey:props', scene);
  if (built) { built.material = vmat; built.parent = bag.root; bag.meshes.push(built); }
  return { root: bag.root, dispose: () => bag.dispose() };
}
