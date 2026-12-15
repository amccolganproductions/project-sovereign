import {
  Color3,
  DynamicTexture,
  Mesh,
  Scene,
  StandardMaterial,
  Texture,
  VertexData,
} from '@babylonjs/core';
import { mulberry32 } from '../core/rand';
import { selfHealMips } from '../render/textureHeal';

/**
 * The overworld heightfield. World coordinates ARE pixel coordinates on this
 * grid (the exporter rasterized polygons with world coords directly), so
 * `sample(x, y)` answers "how high is the terrain at world point (x, y)" —
 * used to drape pins, borders, labels and travellers onto the land.
 */
export class Heightfield {
  constructor(
    readonly data: Float32Array,
    readonly width: number,
    readonly height: number,
  ) {
    if (data.length !== width * height) {
      throw new Error(`Heightfield: ${data.length} floats for ${width}x${height} grid`);
    }
  }

  at(col: number, row: number): number {
    const c = Math.min(this.width - 1, Math.max(0, col | 0));
    const r = Math.min(this.height - 1, Math.max(0, row | 0));
    return this.data[r * this.width + c];
  }

  /** Bilinear sample at world/pixel coordinates. */
  sample(x: number, y: number): number {
    const cx = Math.min(this.width - 1.001, Math.max(0, x));
    const cy = Math.min(this.height - 1.001, Math.max(0, y));
    const x0 = Math.floor(cx);
    const y0 = Math.floor(cy);
    const fx = cx - x0;
    const fy = cy - y0;
    const h00 = this.at(x0, y0);
    const h10 = this.at(x0 + 1, y0);
    const h01 = this.at(x0, y0 + 1);
    const h11 = this.at(x0 + 1, y0 + 1);
    return (h00 * (1 - fx) + h10 * fx) * (1 - fy) + (h01 * (1 - fx) + h11 * fx) * fy;
  }
}

export interface TerrainRegion {
  minX: number;
  minZ: number;
  maxX: number;
  maxZ: number;
}

export interface TerrainMeshOptions {
  /** Grid resolution of the render mesh (decoupled from data resolution). */
  segmentsX: number;
  segmentsZ: number;
  /** Colormap image URL (served by the backend). */
  textureUrl?: string;
  /** Alternative to a texture: per-vertex color from position, height and
   *  up-ness of the normal (stylized untextured terrain — zero texture VRAM). */
  colorFn?: (x: number, z: number, h: number, ny: number) => readonly [number, number, number];
  /** World-space sub-rectangle to mesh; defaults to the whole map. Lower
   *  tiers mesh only their region at higher density — same world coords. */
  region?: TerrainRegion;
  /** Tiled procedural noise multiplied over the diffuse texture — breaks
   *  the softness of a stretched colormap at zero asset cost. */
  detailNoise?: { uScale: number; vScale: number; level: number };
}

/**
 * A Babylon DETAIL MAP IS NOT A GREYSCALE IMAGE. Its channels are packed:
 * R = albedo detail, G = the detail normal's Y, B = roughness, A = the detail
 * normal's X — and StandardMaterial applies that normal even with no bump
 * texture (bumpFragment's `#elif defined(DETAIL)` branch, at bumpLevel 1).
 *
 * This used to write the noise into all three colour channels with A = 255,
 * which decodes to a detail normal of (1, ~0, 0): every terrain pixel's
 * shading normal was laid flat along the map's X axis. Flat land was then lit
 * only by the sun's east-west component — near-black at noon with the sun in
 * the south (what the look bench, pinned to noon, showed on every GPU and
 * both engines), bright at dusk with the sun in the west (what the player
 * mostly saw in the evening), and no real hillshade at any hour.
 *
 * So the noise rides R only, and G and A hold 128 — a detail normal of
 * (0, 0, 1), which leaves the mesh normal untouched. Alpha below 255 goes
 * through the canvas's premultiply and back, which can move R by a level;
 * the noise does not care.
 */
function createDetailNoise(scene: Scene, uScale: number, vScale: number): DynamicTexture {
  const size = 256;
  const dt = new DynamicTexture('detailNoise', size, scene, true);
  const ctx = dt.getContext() as CanvasRenderingContext2D;
  const img = ctx.createImageData(size, size);
  const rand = mulberry32(90125);
  for (let i = 0; i < size * size; i++) {
    const v = 116 + Math.floor(rand() * 28); // mean ~130: near-neutral, no net darkening
    img.data[i * 4] = v; // albedo detail
    img.data[i * 4 + 1] = 128; // detail normal Y: flat
    img.data[i * 4 + 2] = 128; // roughness: unused by StandardMaterial
    img.data[i * 4 + 3] = 128; // detail normal X: flat
  }
  ctx.putImageData(img, 0, 0);
  dt.update();
  dt.wrapU = Texture.WRAP_ADDRESSMODE;
  dt.wrapV = Texture.WRAP_ADDRESSMODE;
  dt.uScale = uScale;
  dt.vScale = vScale;
  // Multiplied over the terrain diffuse — zeroed mips (VRAM churn while
  // llama/painters hold the card) would darken the far ground to black.
  selfHealMips(scene, dt);
  return dt;
}

/**
 * Build a single terrain mesh over the whole heightfield. Moderate vertex
 * density — the data is 1600x900 but the render grid is much coarser; the
 * colormap texture carries the visual detail. (Chunked LOD arrives with the
 * §10 polish if profiling asks for it.)
 */
export function buildTerrainMesh(scene: Scene, hf: Heightfield, opts: TerrainMeshOptions): Mesh {
  const { segmentsX, segmentsZ } = opts;
  const region = opts.region ?? { minX: 0, minZ: 0, maxX: hf.width, maxZ: hf.height };
  const vertsX = segmentsX + 1;
  const vertsZ = segmentsZ + 1;

  const positions = new Float32Array(vertsX * vertsZ * 3);
  const uvs = new Float32Array(vertsX * vertsZ * 2);
  const indices = new Uint32Array(segmentsX * segmentsZ * 6);

  let p = 0;
  let u = 0;
  let minY = Infinity;
  let maxY = -Infinity;
  for (let gz = 0; gz < vertsZ; gz++) {
    const wz = region.minZ + (gz / segmentsZ) * (region.maxZ - region.minZ);
    for (let gx = 0; gx < vertsX; gx++) {
      const wx = region.minX + (gx / segmentsX) * (region.maxX - region.minX);
      const y = hf.sample(wx, wz);
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
      positions[p++] = wx;
      positions[p++] = y;
      positions[p++] = wz;
      // Textures load with invertY=false, so v=0 samples image row 0 — and
      // world y IS the image row. v = z/H maps the colormap 1:1 onto land.
      uvs[u++] = wx / hf.width;
      uvs[u++] = wz / hf.height;
    }
  }
  console.info(
    `[terrain] mesh ${vertsX}x${vertsZ} verts, Y range ${minY.toFixed(2)}..${maxY.toFixed(2)}`,
  );

  // Babylon is left-handed: clockwise (seen from +Y) is the front face.
  let i = 0;
  for (let gz = 0; gz < segmentsZ; gz++) {
    for (let gx = 0; gx < segmentsX; gx++) {
      const a = gz * vertsX + gx;
      const b = a + 1;
      const c = a + vertsX;
      const d = c + 1;
      indices[i++] = a;
      indices[i++] = b;
      indices[i++] = c;
      indices[i++] = b;
      indices[i++] = d;
      indices[i++] = c;
    }
  }

  const normals = new Float32Array(positions.length);
  VertexData.ComputeNormals(positions, indices, normals);

  const mesh = new Mesh('terrain', scene);
  const vd = new VertexData();
  vd.positions = positions;
  vd.indices = indices;
  vd.normals = normals;
  vd.uvs = uvs;
  if (opts.colorFn) {
    const colors = new Float32Array(vertsX * vertsZ * 4);
    for (let v = 0; v < vertsX * vertsZ; v++) {
      const [r, g, b] = opts.colorFn(
        positions[v * 3],
        positions[v * 3 + 2],
        positions[v * 3 + 1],
        normals[v * 3 + 1],
      );
      colors[v * 4] = r;
      colors[v * 4 + 1] = g;
      colors[v * 4 + 2] = b;
      colors[v * 4 + 3] = 1;
    }
    vd.colors = colors;
  }
  vd.applyToMesh(mesh);

  const mat = new StandardMaterial('mat:terrain', scene);
  if (opts.textureUrl) {
    mat.diffuseTexture = new Texture(opts.textureUrl, scene, false, false);
  }
  if (opts.detailNoise) {
    mat.detailMap.isEnabled = true;
    mat.detailMap.texture = createDetailNoise(
      scene,
      opts.detailNoise.uScale,
      opts.detailNoise.vScale,
    );
    mat.detailMap.diffuseBlendLevel = opts.detailNoise.level;
  }
  mat.specularColor = Color3.Black();
  mesh.material = mat;
  mesh.freezeWorldMatrix();
  return mesh;
}

/**
 * A flat sea plane over a world-space region, UV-mapped into the global
 * water texture (same convention as the terrain: v = z/H, invertY=false).
 * Its slow scroll keeps frozen ticks alive per the echoes-in-time doctrine.
 */
export function buildWaterPlane(
  scene: Scene,
  hf: Heightfield,
  region: TerrainRegion,
  textureUrl: string,
): Mesh {
  const mesh = new Mesh('water', scene);
  const vd = new VertexData();
  vd.positions = [
    region.minX, 0, region.minZ,
    region.maxX, 0, region.minZ,
    region.minX, 0, region.maxZ,
    region.maxX, 0, region.maxZ,
  ];
  vd.indices = [0, 1, 2, 1, 3, 2];
  vd.normals = [0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0];
  vd.uvs = [
    region.minX / hf.width, region.minZ / hf.height,
    region.maxX / hf.width, region.minZ / hf.height,
    region.minX / hf.width, region.maxZ / hf.height,
    region.maxX / hf.width, region.maxZ / hf.height,
  ];
  vd.applyToMesh(mesh);

  const mat = new StandardMaterial('mat:water', scene);
  const tex = new Texture(textureUrl, scene, false, false);
  tex.hasAlpha = true;
  mat.diffuseTexture = tex;
  mat.useAlphaFromDiffuseTexture = true;
  mat.specularColor = Color3.Black();
  mat.emissiveColor = new Color3(0.25, 0.32, 0.38);
  mesh.material = mat;
  mesh.isPickable = false;
  scene.onBeforeRenderObservable.add(() => {
    tex.uOffset = Math.sin(performance.now() / 9000) * 0.004;
    tex.vOffset = performance.now() / 300000;
  });
  return mesh;
}
