import { Color3, Mesh, MeshBuilder, StandardMaterial, VertexBuffer, type Scene } from '@babylonjs/core';
import type { StatecraftBookVisualKind } from '../net/statecraftBooksApi';

const BOOK_LABELS: Record<StatecraftBookVisualKind, string> = {
  ledger_book: 'Ledger', muster_roll: 'Muster roll', hidden_tally: 'Private tally', rival_copy: 'Copied roll',
};
export const isStatecraftBookVisualKind = (k: string | undefined): k is StatecraftBookVisualKind => !!k && k in BOOK_LABELS;
export const statecraftBookHoverLabel = (k: StatecraftBookVisualKind): string => BOOK_LABELS[k];

type PartDef = readonly [k: 'b' | 'c', w: number, h: number, d: number, hex: string, x: number, y: number, z: number, ry?: number, rz?: number];
const HALF_PI = Math.PI / 2;
const BOOK_PARTS: Record<StatecraftBookVisualKind, readonly PartDef[]> = {
  // Bound oxblood leather tome with parchment block, raised spine, twin brass clasps & cover boss.
  ledger_book: [
    ['b', 0.28, 0.011, 0.21, '#4f2419', 0, 0.0055, 0], ['b', 0.262, 0.034, 0.194, '#e5d8bc', 0.005, 0.028, 0],
    ['b', 0.28, 0.011, 0.21, '#58291d', 0, 0.0505, 0], ['b', 0.024, 0.056, 0.214, '#3d1b12', -0.132, 0.028, 0],
    ['b', 0.026, 0.044, 0.018, '#c59b3e', 0.134, 0.028, -0.062], ['b', 0.026, 0.044, 0.018, '#c59b3e', 0.134, 0.028, 0.062],
    ['b', 0.055, 0.004, 0.045, '#b88e35', 0.01, 0.057, 0],
  ],
  // Tied parchment scroll with wooden end-dowels and crimson binding ribbon.
  muster_roll: [
    ['c', 0.068, 0.26, 12, '#e6d7b4', 0, 0.036, 0, 0, HALF_PI], ['c', 0.028, 0.026, 8, '#573722', -0.135, 0.036, 0, 0, HALF_PI],
    ['c', 0.028, 0.026, 8, '#573722', 0.135, 0.036, 0, 0, HALF_PI], ['c', 0.073, 0.026, 12, '#842024', 0, 0.036, 0, 0, HALF_PI],
    ['b', 0.045, 0.005, 0.014, '#842024', 0.018, 0.004, 0.045, 0.45], ['b', 0.042, 0.005, 0.014, '#731b1f', -0.016, 0.004, 0.043, -0.52],
  ],
  // Compact dark-slate pocket tally book with tucked crimson ribbon and iron clasp.
  hidden_tally: [
    ['b', 0.175, 0.009, 0.125, '#2b332c', 0, 0.0045, 0], ['b', 0.162, 0.024, 0.114, '#dfd1b0', 0.004, 0.021, 0],
    ['b', 0.175, 0.009, 0.125, '#333d35', 0, 0.0375, 0], ['b', 0.018, 0.042, 0.128, '#202621', -0.082, 0.021, 0],
    ['b', 0.014, 0.004, 0.055, '#8f2528', 0.024, 0.005, 0.082, 0.18], ['b', 0.016, 0.032, 0.014, '#7b8087', 0.084, 0.021, 0],
  ],
  // Wax-sealed folded copy packet tied with cord.
  rival_copy: [
    ['b', 0.22, 0.011, 0.16, '#dfd2b5', 0, 0.0055, 0], ['b', 0.214, 0.009, 0.154, '#ece1c9', 0.002, 0.0155, 0.002, 0.03],
    ['b', 0.224, 0.023, 0.012, '#8c7048', 0, 0.0115, 0], ['b', 0.012, 0.023, 0.164, '#8c7048', 0, 0.0115, 0],
    ['c', 0.042, 0.009, 10, '#8c1d22', 0, 0.024, 0],
  ],
};

const matByScene = new WeakMap<Scene, StandardMaterial>();
function bookMaterial(scene: Scene): StandardMaterial {
  const hit = matByScene.get(scene);
  if (hit) return hit;
  const mat = new StandardMaterial('statecraft-book-vc', scene);
  mat.diffuseColor = Color3.White();
  mat.specularColor = new Color3(0.14, 0.14, 0.14);
  matByScene.set(scene, mat);
  scene.onDisposeObservable.add(() => { mat.dispose(); matByScene.delete(scene); });
  return mat;
}

/** Build one merged vertex-coloured mesh (4 vertex buffers: position, normal, uv, color; WebGPU safe). */
export function buildStatecraftBookMesh(
  scene: Scene, id: string, kind: StatecraftBookVisualKind, parent: Mesh, bottomY: number,
): Mesh | null {
  const parts = BOOK_PARTS[kind].map(([k, w, h, d, hex, x, y, z, ry = 0, rz = 0], idx) => {
    const m = k === 'b'
      ? MeshBuilder.CreateBox(`sb-${idx}:${id}`, { width: w, height: h, depth: d }, scene)
      : MeshBuilder.CreateCylinder(`sb-${idx}:${id}`, { diameter: w, height: h, tessellation: d }, scene);
    m.position.set(x, y, z); m.rotation.set(0, ry, rz);
    const c = Color3.FromHexString(hex);
    const n = m.getTotalVertices();
    const cols = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) { const o = i * 4; cols[o] = c.r; cols[o + 1] = c.g; cols[o + 2] = c.b; cols[o + 3] = 1; }
    m.setVerticesData(VertexBuffer.ColorKind, cols);
    m.computeWorldMatrix(true);
    return m;
  });
  const merged = Mesh.MergeMeshes(parts, true, true);
  if (!merged) { for (const p of parts) if (!p.isDisposed()) p.dispose(); return null; }
  merged.name = `sb-prop:${id}`; merged.parent = parent; merged.position.set(0, bottomY, 0);
  merged.material = bookMaterial(scene); merged.useVertexColors = true; merged.isPickable = false;
  return merged;
}
