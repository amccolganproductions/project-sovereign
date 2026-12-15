import {
  Color3,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  Vector3,
  VertexBuffer,
} from '@babylonjs/core';
import { PALETTE, flatMat } from '../render/palette';
import { mulberry32 } from '../core/rand';

/**
 * Reusable low-poly world props for the map tiers. Composites merge into a
 * single mesh (per-part materials kept), scatter props thin-instance.
 */

/**
 * One tree, and until now it was ONE SIX-SIDED UNTRUNKED CONE — every tree in
 * the game, on every tier. A green triangle standing on the grass.
 *
 * A trunk and two stacked cones takes it to ~30 triangles from 12, and it is
 * still ONE thin-instanced draw for a whole forest, so the cost is vertex
 * shading on a mesh nobody is fill-bound by. The trunk is what does the work:
 * a shape with a gap of shadow under its canopy reads as an object standing
 * on ground, where a cone reads as a decal painted on it.
 *
 * The colour rides VERTEX COLOURS rather than the material, because that is
 * the only way one mesh can be bark at the bottom and leaf at the top in a
 * single draw — and it comes free with the same multiply that carries the
 * canopy's own occlusion gradient, dark where the leaves sit against the
 * trunk and bright at the crown.
 *
 * Spans y -0.5..+0.5, exactly as the old cone did, so every caller's
 * scale-and-lift maths is untouched.
 */
function treeSource(scene: Scene, name: string): Mesh {
  const trunk = MeshBuilder.CreateCylinder(
    `${name}:trunk`,
    { diameterTop: 0.13, diameterBottom: 0.19, height: 0.42, tessellation: 5 },
    scene,
  );
  trunk.position.y = -0.29;
  const lower = MeshBuilder.CreateCylinder(
    `${name}:lower`,
    { diameterTop: 0.46, diameterBottom: 1, height: 0.42, tessellation: 6 },
    scene,
  );
  lower.position.y = -0.02;
  const upper = MeshBuilder.CreateCylinder(
    `${name}:upper`,
    { diameterTop: 0, diameterBottom: 0.62, height: 0.42, tessellation: 6 },
    scene,
  );
  upper.position.y = 0.29;

  const tree = mergeParts(name, [trunk, lower, upper]);
  const mat = flatMat(scene, `mat:${name}`, PALETTE.forest);
  // White through, so the vertex colours ARE the colour — both the diffuse
  // and the ambient floor, which must agree or the trunk goes green at night.
  mat.diffuseColor = Color3.White();
  mat.ambientColor = Color3.White();
  tree.material = mat;

  const pos = tree.getVerticesData(VertexBuffer.PositionKind)!;
  const bark = PALETTE.woodDark;
  const leaf = PALETTE.forest;
  const cols: number[] = [];
  for (let i = 0; i < pos.length; i += 3) {
    const y = pos[i + 1];
    if (y < -0.08) {
      // Bark, darkening into the grass at the root.
      const k = 0.72 + 0.28 * Math.min(1, (y + 0.5) / 0.42);
      cols.push(bark.r * k, bark.g * k, bark.b * k, 1);
    } else {
      // Canopy: shaded under the skirt of each tier, bright at the crown.
      const k = 0.66 + 0.5 * Math.min(1, (y + 0.08) / 0.58);
      cols.push(leaf.r * k, leaf.g * k, leaf.b * k, 1);
    }
  }
  tree.setVerticesData(VertexBuffer.ColorKind, cols);
  return tree;
}

function mergeParts(name: string, parts: Mesh[]): Mesh {
  const merged = Mesh.MergeMeshes(parts, true, true, undefined, false, true);
  if (!merged) throw new Error(`mergeParts(${name}) produced no mesh`);
  merged.name = name;
  return merged;
}

/** A keep with four corner towers and a gold banner — the county castle. */
export function buildCastle(scene: Scene, name: string): Mesh {
  const stone = flatMat(scene, `mat:${name}:stone`, PALETTE.stone);
  const parts: Mesh[] = [];

  const keep = MeshBuilder.CreateBox(`${name}:keep`, { width: 5, height: 4.4, depth: 5 }, scene);
  keep.position.y = 2.2;
  keep.material = stone;
  parts.push(keep);

  for (const [dx, dz] of [
    [-3.2, -3.2],
    [3.2, -3.2],
    [-3.2, 3.2],
    [3.2, 3.2],
  ]) {
    const tower = MeshBuilder.CreateCylinder(
      `${name}:tower`,
      { diameter: 1.9, height: 6, tessellation: 8 },
      scene,
    );
    tower.position.set(dx, 3, dz);
    tower.material = stone;
    parts.push(tower);
    const cap = MeshBuilder.CreateCylinder(
      `${name}:cap`,
      { diameterTop: 0, diameterBottom: 2.3, height: 1.6, tessellation: 8 },
      scene,
    );
    cap.position.set(dx, 6.8, dz);
    cap.material = flatMat(scene, `mat:${name}:roof`, PALETTE.roofRed);
    parts.push(cap);
  }

  const banner = MeshBuilder.CreateCylinder(
    `${name}:banner`,
    { diameterTop: 0, diameterBottom: 1.6, height: 2.2, tessellation: 6 },
    scene,
  );
  banner.position.y = 5.5;
  banner.material = flatMat(scene, `mat:${name}:gold`, PALETTE.gold);
  parts.push(banner);

  return mergeParts(name, parts);
}

/** A mine portal: rock mound + timber frame + dark mouth. */
export function buildMine(scene: Scene, name: string): Mesh {
  const parts: Mesh[] = [];
  const mound = MeshBuilder.CreateCylinder(
    `${name}:mound`,
    { diameterTop: 1.4, diameterBottom: 4.6, height: 2.8, tessellation: 9 },
    scene,
  );
  mound.position.y = 1.4;
  mound.material = flatMat(scene, `mat:${name}:rock`, PALETTE.stoneDark);
  parts.push(mound);

  const mouth = MeshBuilder.CreateBox(`${name}:mouth`, { width: 1.3, height: 1.5, depth: 0.8 }, scene);
  mouth.position.set(0, 0.75, -2);
  mouth.material = flatMat(scene, `mat:${name}:mouth`, PALETTE.ink);
  parts.push(mouth);

  const beamMat = flatMat(scene, `mat:${name}:beam`, PALETTE.woodDark);
  for (const dx of [-0.85, 0.85]) {
    const post = MeshBuilder.CreateBox(`${name}:post`, { width: 0.22, height: 1.9, depth: 0.22 }, scene);
    post.position.set(dx, 0.95, -2.25);
    post.material = beamMat;
    parts.push(post);
  }
  const lintel = MeshBuilder.CreateBox(`${name}:lintel`, { width: 2.1, height: 0.24, depth: 0.28 }, scene);
  lintel.position.set(0, 1.95, -2.25);
  lintel.material = beamMat;
  parts.push(lintel);

  return mergeParts(name, parts);
}

/** A wayside inn: long hall, red roof, gold hanging sign. */
export function buildInn(scene: Scene, name: string): Mesh {
  const parts: Mesh[] = [];
  const hall = MeshBuilder.CreateBox(`${name}:hall`, { width: 3.4, height: 1.7, depth: 2.1 }, scene);
  hall.position.y = 0.85;
  hall.material = flatMat(scene, `mat:${name}:wood`, PALETTE.wood);
  parts.push(hall);

  const roof = MeshBuilder.CreateCylinder(
    `${name}:roof`,
    { diameterTop: 0, diameterBottom: 3.4, height: 1.3, tessellation: 4 },
    scene,
  );
  roof.position.y = 2.35;
  roof.rotation.y = Math.PI / 4;
  roof.scaling.x = 1.35;
  roof.material = flatMat(scene, `mat:${name}:roof`, PALETTE.roofRed);
  parts.push(roof);

  const sign = MeshBuilder.CreateBox(`${name}:sign`, { width: 0.55, height: 0.55, depth: 0.12 }, scene);
  sign.position.set(1.95, 1.5, 0);
  sign.material = flatMat(scene, `mat:${name}:gold`, PALETTE.goldBright);
  parts.push(sign);

  return mergeParts(name, parts);
}

/** Scattered conifer cluster (single thin-instanced mesh). */
export function addTreeCluster(
  scene: Scene,
  name: string,
  centers: { x: number; z: number; radius: number; count: number }[],
  heightAt: (x: number, z: number) => number,
  seed = 90210,
): Mesh {
  const tree = treeSource(scene, name);
  const rand = mulberry32(seed);
  const mats: number[] = [];
  for (const c of centers) {
    for (let i = 0; i < c.count; i++) {
      const a = rand() * Math.PI * 2;
      const r = Math.sqrt(rand()) * c.radius;
      const x = c.x + Math.cos(a) * r;
      const z = c.z + Math.sin(a) * r;
      const s = 0.7 + rand() * 0.9;
      Matrix.Compose(
        new Vector3(s, s * (1.6 + rand() * 0.8), s),
        Quaternion.Identity(),
        new Vector3(x, heightAt(x, z) + (s * (1.6 + rand() * 0.8)) / 2 - 0.05, z),
      ).copyToArray(mats, mats.length);
    }
  }
  if (mats.length === 0) {
    tree.setEnabled(false);
    return tree;
  }
  tree.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
  tree.isPickable = false;
  return tree;
}

export interface HamletHouse {
  x: number;
  z: number;
  /** visual type 0-3 → slight size variation */
  t: number;
  /** facing angle (radians, map plane) */
  rot: number;
}

/**
 * Instanced hamlet: every decorative building across all settlements in the
 * scene shares two draw calls (bases + roofs).
 */
export function addHamletHouses(
  scene: Scene,
  name: string,
  houses: HamletHouse[],
  heightAt: (x: number, z: number) => number,
): Mesh[] {
  const base = MeshBuilder.CreateBox(`${name}:base`, { width: 1, height: 0.62, depth: 0.78 }, scene);
  base.material = flatMat(scene, `mat:${name}:base`, PALETTE.wood);
  const roof = MeshBuilder.CreateCylinder(
    `${name}:roof`,
    { diameterTop: 0, diameterBottom: 1.25, height: 0.5, tessellation: 4 },
    scene,
  );
  roof.material = flatMat(scene, `mat:${name}:roof`, PALETTE.roofRed);

  const baseMats: number[] = [];
  const roofMats: number[] = [];
  for (const h of houses) {
    const s = 0.85 + h.t * 0.18;
    const y = heightAt(h.x, h.z);
    const rot = Quaternion.FromEulerAngles(0, -h.rot, 0);
    Matrix.Compose(new Vector3(s, s, s), rot, new Vector3(h.x, y + 0.31 * s, h.z)).copyToArray(
      baseMats,
      baseMats.length,
    );
    Matrix.Compose(
      new Vector3(s, s, s),
      rot.multiply(Quaternion.FromEulerAngles(0, Math.PI / 4, 0)),
      new Vector3(h.x, y + 0.62 * s + 0.25 * s, h.z),
    ).copyToArray(roofMats, roofMats.length);
  }
  for (const [mesh, mats] of [
    [base, baseMats],
    [roof, roofMats],
  ] as const) {
    if (mats.length === 0) {
      mesh.setEnabled(false);
      continue;
    }
    mesh.thinInstanceSetBuffer('matrix', new Float32Array(mats), 16);
    mesh.isPickable = false;
  }
  return [base, roof];
}
