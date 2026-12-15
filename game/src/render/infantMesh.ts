import '@babylonjs/loaders/glTF';
import { Color3, LoadAssetContainerAsync, Mesh, MeshBuilder, StandardMaterial, TransformNode } from '@babylonjs/core';
import type { AbstractMesh, AssetContainer, Observer, Scene } from '@babylonjs/core';
import { gateMaterial } from './people/gpuGate';
import { makePackedMaterial, type BodyPalette, type MannequinPlugin, type PackedPart } from './people/style';
import { HOUSE_AMBIENT } from './palette';

/**
 * Shared sculpted medieval swaddled infant renderer (Babies Epic, Contract C).
 * Loads `/people/infant_swaddle.glb` ONCE per Scene and tints Part 0 (face skin)
 * and Parts 1-3 (`swaddle`, `band`, `bonnet`) via `MannequinPlugin` Style 'D'.
 * Local frame (metres, Y-up): origin `(0,0,0)` base center (`y=0` on mattress),
 * `+Y` up (face tilted `+18 deg` toward `+Z`), `-Z` head/bonnet, `+Z` feet.
 */

export type InfantMood = 'sleeping' | 'awake' | 'fussing';

export interface InfantVisualInfo {
  id: string;
  name: string;
  complexion?: string;
  hair_colour?: string;
  swaddle_hex?: string;
  band_hex?: string;
  bonnet_hex?: string;
  is_noble?: boolean;
  mood?: InfantMood;
}

export interface InfantMeshHandle {
  root: TransformNode;
  pickMesh: AbstractMesh;
  setMood(m: InfantMood): void;
  setShadow(v: number): void;
  dispose(): void;
}

const GLB_URL = '/people/infant_swaddle.glb';
const DEFAULT_PARTS: PackedPart[] = [
  { index: 0, name: 'body', extras: { part: 'body' } },
  { index: 1, name: 'swaddle', extras: { garment: 'swaddle', hex: '#E4D8BE', trim_hex: '#C8AE7E', lining_hex: '#D2C3A5', fabric: 'linen' } },
  { index: 2, name: 'band', extras: { garment: 'band', hex: '#4E6B8A', fabric: 'wool' } },
  { index: 3, name: 'bonnet', extras: { garment: 'bonnet', hex: '#EFE6D2', trim_hex: '#D4C09A', lining_hex: '#DDD0B6', fabric: 'linen' } },
];

interface LiveInfant { root: TransformNode; animNode: TransformNode; phase: number; mood: InfantMood }
interface ScenePool { container: Promise<AssetContainer>; live: Set<LiveInfant>; obs: Observer<Scene> | null }

const pools = new WeakMap<Scene, ScenePool>();
let serial = 0;

function hashStr(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}

function holdLightCaps(scene: Scene): { restore(): void } {
  type Lit = { maxSimultaneousLights?: number };
  const held = new Map<Lit, number>();
  const note = (m: Lit): void => { if (typeof m.maxSimultaneousLights === 'number' && !held.has(m)) held.set(m, m.maxSimultaneousLights); };
  for (const m of scene.materials) note(m as Lit);
  const added = scene.onNewMaterialAddedObservable.add((m) => queueMicrotask(() => note(m as Lit)));
  return {
    restore(): void {
      scene.onNewMaterialAddedObservable.remove(added);
      for (const [m, n] of held) if (m.maxSimultaneousLights !== n) m.maxSimultaneousLights = n;
    },
  };
}

function getPool(scene: Scene): ScenePool {
  let pool = pools.get(scene);
  if (pool) return pool;
  const caps = holdLightCaps(scene);
  const container = LoadAssetContainerAsync(GLB_URL, scene, { pluginExtension: '.glb' })
    .then((c) => { caps.restore(); if (scene.isDisposed) { c.dispose(); throw new Error('scene disposed'); } return c; })
    .catch((err) => { caps.restore(); throw err; });

  const live = new Set<LiveInfant>();
  const obs = scene.onBeforeRenderObservable.add(() => {
    if (live.size === 0) return;
    const t = performance.now() * 0.001;
    for (const item of live) {
      if (!item.root.isEnabled()) continue;
      const p = item.phase;
      if (item.mood === 'fussing') {
        const w = Math.sin(t * 7.2 + p);
        item.animNode.rotation.set(0.025 * Math.sin(t * 5.1 + p), 0.04 * Math.sin(t * 4.7 + p), 0.08 * w);
        item.animNode.position.y = 0.004 * Math.abs(w);
        item.animNode.scaling.set(1, 1 + 0.03 * Math.sin(t * 3.8 + p), 1);
      } else if (item.mood === 'awake') {
        item.animNode.rotation.set(0.015 * Math.sin(t * 1.1 + p), 0.02 * Math.sin(t * 0.8 + p), 0.035 * Math.sin(t * 1.6 + p));
        item.animNode.position.y = 0;
        item.animNode.scaling.set(1, 1 + 0.024 * Math.sin(t * 1.9 + p), 1);
      } else {
        item.animNode.rotation.set(0, 0, 0.012 * Math.sin(t * 0.9 + p));
        item.animNode.position.y = 0;
        item.animNode.scaling.set(1, 1 + 0.022 * Math.sin(t * 1.35 + p), 1);
      }
    }
  });
  pool = { container, live, obs };
  pools.set(scene, pool);
  scene.onDisposeObservable.addOnce(() => {
    if (pool!.obs) scene.onBeforeRenderObservable.remove(pool!.obs);
    pool!.live.clear();
    void pool!.container.then((c) => c.dispose()).catch(() => undefined);
    pools.delete(scene);
  });
  return pool;
}

function readPackedParts(container: AssetContainer): PackedPart[] {
  for (const n of [...container.meshes, ...container.transformNodes]) {
    const ex = (n.metadata as { gltf?: { extras?: { packed?: number; parts?: PackedPart[] } } } | null)?.gltf?.extras;
    if (ex?.packed === 1 && Array.isArray(ex.parts) && ex.parts.length > 0) return ex.parts;
  }
  return DEFAULT_PARTS;
}

function paletteFor(info: InfantVisualInfo): BodyPalette {
  const noble = !!info.is_noble;
  const swHex = info.swaddle_hex ?? (noble ? '#E6D6B8' : '#DDD2BA');
  return {
    swaddle: { hex: swHex, trim_hex: noble ? '#EFE8D8' : '#D2C6AC', lining_hex: '#CFC1A4', fabric: noble ? 'fine wool' : 'linen' },
    band: { hex: info.band_hex ?? (noble ? '#8E3B32' : '#4E6B8A'), fabric: noble ? 'silk' : 'wool' },
    bonnet: { hex: info.bonnet_hex ?? '#EFE6D2', trim_hex: noble ? '#D8BC7A' : '#CFC2A6', lining_hex: '#DCD0B8', fabric: 'linen' },
  };
}

function fallbackMaterial(scene: Scene, name: string, hex: string): StandardMaterial {
  const m = new StandardMaterial(name, scene);
  m.diffuseColor = Color3.FromHexString(hex);
  m.specularColor = Color3.Black();
  m.ambientColor = new Color3(0.08, 0.07, 0.06).scale(1 / HOUSE_AMBIENT);
  m.maxSimultaneousLights = 7;
  return m;
}

/** Create one sculpted swaddled infant instance tinted for `info`. Caller owns placement & `dispose()`. */
export async function createInfantMesh(scene: Scene, info: InfantVisualInfo): Promise<InfantMeshHandle> {
  const pool = getPool(scene);
  const container = await pool.container;
  if (scene.isDisposed) throw new Error('scene disposed');
  const tag = `infant:${info.id}:${serial++}`;
  const root = new TransformNode(tag, scene);
  const animNode = new TransformNode(`${tag}:anim`, scene);
  animNode.parent = root;

  const inst = container.instantiateModelsToScene((n) => `${tag}:${n}`, false, { doNotInstantiate: true });
  for (const r of inst.rootNodes) r.parent = animNode;
  const meshes = inst.rootNodes.flatMap((r) => r.getChildMeshes(false)).filter((m) => m.getTotalVertices() > 0) as Mesh[];

  const { mat, plug } = makePackedMaterial(scene, `${tag}:mat`, 'D', readPackedParts(container), info.complexion ?? 'fair', paletteFor(info));
  plug.fade[2] = (hashStr(info.id) % 97) * 0.37;
  let activePlug: MannequinPlugin | null = plug;
  let fallbackMat: StandardMaterial | null = null;
  for (const m of meshes) {
    m.material = mat; m.useVertexColors = true; m.hasVertexAlpha = false; m.isPickable = false; m.alphaIndex = 1;
  }
  gateMaterial(mat, () => {
    if (root.isDisposed()) return;
    fallbackMat = fallbackMaterial(scene, `${tag}:fallback`, info.swaddle_hex ?? '#E4D8BE');
    for (const m of meshes) { m.material = fallbackMat; m.useVertexColors = false; }
    activePlug = null;
  });

  const pickMesh = MeshBuilder.CreateBox(`${tag}:pick`, { width: 0.30, height: 0.22, depth: 0.56 }, scene);
  pickMesh.parent = root; pickMesh.position.set(0, 0.10, 0); pickMesh.visibility = 0; pickMesh.isPickable = true;

  const liveEntry: LiveInfant = { root, animNode, phase: ((hashStr(info.id) % 1000) / 1000) * Math.PI * 2, mood: info.mood ?? 'sleeping' };
  pool.live.add(liveEntry);

  let disposed = false;
  return {
    root, pickMesh,
    setMood(m: InfantMood): void { liveEntry.mood = m; },
    setShadow(v: number): void { if (activePlug) activePlug.dis[1] = v; },
    dispose(): void {
      if (disposed) return;
      disposed = true;
      pool.live.delete(liveEntry);
      mat.dispose(false, true);
      fallbackMat?.dispose();
      root.dispose(false, false);
    },
  };
}
