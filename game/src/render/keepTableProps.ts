import {
  Color3, MeshBuilder, StandardMaterial, TransformNode, Vector3, type Mesh, type Scene,
} from '@babylonjs/core';
import type { KeepTableState } from '../net/BackendAPI';

export type BottleVisualKind = 'wine_bottle' | 'spiced_wine' | 'honey_mead' | 'strong_cordial';

export interface KeepTableSurface {
  id: string; name: string; x: number; y: number; z: number; yaw: number; halfW: number; halfL: number;
}

const BOTTLE_LABELS: Record<BottleVisualKind, string> = {
  wine_bottle: 'Wine bottle',
  spiced_wine: 'Spiced wine',
  honey_mead: 'Honey mead',
  strong_cordial: 'Strong cordial',
};

export function isBottleVisualKind(kind: string | undefined): kind is BottleVisualKind {
  return !!kind && kind in BOTTLE_LABELS;
}

export function bottleHoverLabel(kind: BottleVisualKind): string {
  return BOTTLE_LABELS[kind];
}

const NON_DINING_TABLE_RE =
  /map table|council|round table|writing|counting|cook'?s? table|dough table|work\s*table|workbench|desk|lectern|escritoire|altar|dressing|side table|service bar|counter/i;
const DINING_TABLE_RE =
  /refectory|banquet|dining|trestle|common table|high table|feast table|long table|\btable\b|\bboard\b/i;
const NON_DINING_ROOM_RE =
  /council|war.?room|sorting|bathing|town.?hall|guildhall|solar|bedchamber|bedroom|chamber|study|armoury|chapel|kitchen|cellar|buttery|brewhouse|guard|office|shop|smithy|stable/i;
const DINING_ROOM_RE =
  /great.?hall|dining|banquet|refectory|tavern|taproom|alehouse|\binn\b|common.?room|feast|\bhall\b/i;

export function isDiningTableName(name: string): boolean {
  return !NON_DINING_TABLE_RE.test(name) && DINING_TABLE_RE.test(name);
}

export function isDiningRoomTag(roomName: string, roomKind?: string | null): boolean {
  const tag = `${roomName || ''} ${roomKind || ''}`;
  return !NON_DINING_ROOM_RE.test(tag) && DINING_ROOM_RE.test(tag);
}

const MAT_SPECS = {
  darkWood: ['#4a3525', 0.05], trencher: ['#7c5a38', 0.06], crust: ['#5a4330', 0.04],
  loaf: ['#b47b3e', 0.06], pewter: ['#8e949b', 0.35], clay: ['#9d6242', 0.12],
  waterEwer: ['#6d6b66', 0.12], linen: ['#ebe4d4', 0.04], gilt: ['#cfa445', 0.5],
  roast: ['#6c341d', 0.2], brass: ['#b68c32', 0.42], wax: ['#e6dcc5', 0.06],
  flame: ['#ffcf6b', 0, '#ffae3b'], wineGlass: ['#24452b', 0.55, '', 0.92],
  spicedGlass: ['#5e1e28', 0.55, '', 0.92], meadGlass: ['#a87228', 0.45, '', 0.94],
  cordialGlass: ['#26344f', 0.55, '', 0.92], cork: ['#9c7b52', 0.06],
  sealRed: ['#7f1d22', 0.2], sealGold: ['#c2973b', 0.35],
} as const satisfies Record<string, readonly [string, number, string?, number?]>;

type TablePalette = Record<keyof typeof MAT_SPECS, StandardMaterial>;
const paletteByScene = new WeakMap<Scene, TablePalette>();

function getPalette(scene: Scene): TablePalette {
  const hit = paletteByScene.get(scene);
  if (hit) return hit;
  const pal = {} as TablePalette;
  for (const [k, spec] of Object.entries(MAT_SPECS) as [keyof TablePalette, readonly [string, number, string?, number?]][]) {
    const m = new StandardMaterial(`ktp-${k}`, scene);
    m.diffuseColor = Color3.FromHexString(spec[0]);
    m.specularColor = new Color3(spec[1], spec[1], spec[1]);
    if (spec[2]) m.emissiveColor = Color3.FromHexString(spec[2]);
    if (spec[3] !== undefined) m.alpha = spec[3];
    pal[k] = m;
  }
  paletteByScene.set(scene, pal);
  scene.onDisposeObservable.add(() => {
    for (const m of Object.values(pal)) m.dispose();
    paletteByScene.delete(scene);
  });
  return pal;
}

export function buildBottleMesh(
  scene: Scene, id: string, kind: BottleVisualKind, parent: Mesh, bottomY: number,
): void {
  const pal = getPalette(scene);
  const glass = kind === 'spiced_wine' ? pal.spicedGlass
    : kind === 'honey_mead' ? pal.meadGlass
    : kind === 'strong_cordial' ? pal.cordialGlass : pal.wineGlass;
  const seal = kind === 'spiced_wine' ? pal.sealGold : kind === 'honey_mead' ? pal.cork : pal.sealRed;
  const part = (m: Mesh, mat: StandardMaterial, y: number): void => {
    m.parent = parent; m.position.set(0, bottomY + y, 0); m.material = mat; m.isPickable = false;
  };
  part(MeshBuilder.CreateCylinder(`btl-body:${id}`, { diameter: 0.088, height: 0.16, tessellation: 10 }, scene), glass, 0.08);
  part(MeshBuilder.CreateCylinder(`btl-sh:${id}`, { diameterTop: 0.036, diameterBottom: 0.088, height: 0.042, tessellation: 10 }, scene), glass, 0.181);
  part(MeshBuilder.CreateCylinder(`btl-nk:${id}`, { diameter: 0.034, height: 0.065, tessellation: 8 }, scene), glass, 0.234);
  part(MeshBuilder.CreateCylinder(`btl-cap:${id}`, { diameter: 0.032, height: 0.022, tessellation: 8 }, scene), seal, 0.275);
}

interface TableCache { key: string; anchors: TransformNode[] }
const cacheByRoot = new WeakMap<TransformNode, TableCache>();

export function disposeKeepTableProps(root: TransformNode): void {
  const prev = cacheByRoot.get(root);
  if (!prev) return;
  for (const a of prev.anchors) a.dispose();
  cacheByRoot.delete(root);
}

export function syncKeepTableProps(
  scene: Scene,
  root: TransformNode,
  furniture: readonly KeepTableSurface[],
  roomId: string | null,
  tableState: KeepTableState | null | undefined,
): void {
  const st = tableState?.state ?? 'none';
  const hasAle = !!tableState?.has_ale;
  const hasWine = !!tableState?.has_wine;
  const key = `${roomId ?? ''}|${st}|${hasAle ? 1 : 0}|${hasWine ? 1 : 0}|${furniture.map((f) => f.id).join(',')}`;
  const prev = cacheByRoot.get(root);
  if (prev && prev.key === key) return;
  if (prev) for (const a of prev.anchors) a.dispose();
  const anchors: TransformNode[] = [];
  if (!roomId || !tableState || furniture.length === 0) {
    cacheByRoot.set(root, { key, anchors });
    return;
  }
  const pal = getPalette(scene);
  const put = (
    p: TransformNode, m: Mesh, mat: StandardMaterial, x: number, y: number, z: number, rx = 0, ry = 0, rz = 0,
  ): void => {
    m.parent = p; m.position.set(x, y, z); m.rotation.set(rx, ry, rz); m.material = mat; m.isPickable = false;
  };
  const addJug = (p: TransformNode, tag: string, x: number, z: number, mat: StandardMaterial, wine = false): void => {
    put(p, MeshBuilder.CreateCylinder(`kt-jug-b:${tag}`, { diameterBottom: 0.1, diameterTop: wine ? 0.065 : 0.085, height: wine ? 0.2 : 0.17, tessellation: 10 }, scene), mat, x, wine ? 0.1 : 0.085, z);
    put(p, MeshBuilder.CreateCylinder(`kt-jug-n:${tag}`, { diameter: wine ? 0.036 : 0.052, height: wine ? 0.075 : 0.055, tessellation: 8 }, scene), mat, x, wine ? 0.23 : 0.19, z);
    if (wine) put(p, MeshBuilder.CreateCylinder(`kt-jug-s:${tag}`, { diameter: 0.038, height: 0.02, tessellation: 8 }, scene), pal.sealRed, x, 0.275, z);
  };

  for (const t of furniture) {
    const anchor = new TransformNode(`kt-tbl:${t.id}`, scene);
    anchor.parent = root;
    anchor.position = new Vector3(t.x, t.y, t.z);
    anchor.rotation.y = t.yaw;
    anchors.push(anchor);
    const sx = Math.max(0.32, t.halfW - 0.24);
    const sz = Math.max(0.18, t.halfL - 0.18);

    if (st === 'empty') {
      put(anchor, MeshBuilder.CreateCylinder(`kt-empty:${t.id}`, { diameterBottom: 0.095, diameterTop: 0.06, height: 0.18, tessellation: 9 }, scene), pal.clay, sx * 0.55, 0.048, sz * 0.2, 0, 0.4, Math.PI / 2);
      continue;
    }
    if (st === 'rations') {
      for (const side of [-0.45, 0.45]) {
        put(anchor, MeshBuilder.CreateCylinder(`kt-rbowl:${t.id}:${side}`, { diameterTop: 0.16, diameterBottom: 0.11, height: 0.05, tessellation: 10 }, scene), pal.darkWood, sx * side, 0.025, side > 0 ? sz * 0.35 : -sz * 0.35);
        put(anchor, MeshBuilder.CreateBox(`kt-crust:${t.id}:${side}`, { width: 0.1, height: 0.032, depth: 0.075 }, scene), pal.crust, sx * side + 0.12, 0.016, side > 0 ? sz * 0.15 : -sz * 0.15, 0, 0.3, 0);
      }
      addJug(anchor, `ew:${t.id}`, 0, 0, pal.waterEwer);
      continue;
    }
    if (st === 'normal') {
      for (const xk of [-0.55, 0.55]) {
        for (const zk of [-0.55, 0.55]) {
          put(anchor, MeshBuilder.CreateBox(`kt-tr:${t.id}:${xk}:${zk}`, { width: 0.22, height: 0.018, depth: 0.16 }, scene), pal.trencher, sx * xk, 0.009, sz * zk);
        }
        put(anchor, MeshBuilder.CreateSphere(`kt-loaf:${t.id}:${xk}`, { diameterX: 0.22, diameterY: 0.09, diameterZ: 0.14, segments: 7 }, scene), pal.loaf, sx * xk * 0.5, 0.036, 0);
      }
      for (const zk of [-0.12, 0.12]) {
        put(anchor, MeshBuilder.CreateCylinder(`kt-pbowl:${t.id}:${zk}`, { diameterTop: 0.17, diameterBottom: 0.11, height: 0.06, tessellation: 10 }, scene), pal.pewter, 0, 0.03, sz * zk * 2.2);
      }
      if (hasAle) {
        addJug(anchor, `ale1:${t.id}`, -sx * 0.72, 0, pal.clay);
        addJug(anchor, `ale2:${t.id}`, sx * 0.72, 0, pal.clay);
      }
      continue;
    }
    // 'feast': white linen runner, gilded platters, roasted centerpiece, candle sconces, wine flagons + ale jugs
    put(anchor, MeshBuilder.CreateBox(`kt-lin:${t.id}`, { width: Math.max(0.9, t.halfW * 1.9), height: 0.01, depth: Math.max(0.32, t.halfL * 0.72) }, scene), pal.linen, 0, 0.005, 0);
    put(anchor, MeshBuilder.CreateCylinder(`kt-pl0:${t.id}`, { diameter: 0.36, height: 0.022, tessellation: 14 }, scene), pal.gilt, 0, 0.02, 0);
    put(anchor, MeshBuilder.CreateSphere(`kt-roast:${t.id}`, { diameterX: 0.26, diameterY: 0.13, diameterZ: 0.18, segments: 8 }, scene), pal.roast, 0, 0.075, 0);
    for (const side of [-1, 1]) {
      put(anchor, MeshBuilder.CreateCylinder(`kt-pl:${t.id}:${side}`, { diameter: 0.24, height: 0.018, tessellation: 12 }, scene), pal.gilt, sx * 0.62 * side, 0.018, sz * 0.15 * side);
      put(anchor, MeshBuilder.CreateCylinder(`kt-sc:${t.id}:${side}`, { diameterTop: 0.05, diameterBottom: 0.085, height: 0.08, tessellation: 8 }, scene), pal.brass, sx * 0.34 * side, 0.048, -sz * 0.2 * side);
      put(anchor, MeshBuilder.CreateCylinder(`kt-cnd:${t.id}:${side}`, { diameter: 0.028, height: 0.14, tessellation: 8 }, scene), pal.wax, sx * 0.34 * side, 0.15, -sz * 0.2 * side);
      put(anchor, MeshBuilder.CreateSphere(`kt-fl:${t.id}:${side}`, { diameter: 0.034, segments: 6 }, scene), pal.flame, sx * 0.34 * side, 0.23, -sz * 0.2 * side);
      if (hasWine) addJug(anchor, `wf:${t.id}:${side}`, sx * 0.78 * side, -sz * 0.25 * side, pal.wineGlass, true);
      if (hasAle) addJug(anchor, `aj:${t.id}:${side}`, sx * 0.48 * side, sz * 0.42 * side, pal.clay, false);
    }
  }
  cacheByRoot.set(root, { key, anchors });
}
