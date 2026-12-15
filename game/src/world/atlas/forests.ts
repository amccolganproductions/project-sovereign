import type {
  AbstractEngine,
  AbstractMesh,
  Material,
  MaterialDefines,
  Nullable,
  Scene,
} from '@babylonjs/core';
import { BoundingInfo, Color3, MaterialPluginBase, Mesh, ShaderLanguage, Vector3 } from '@babylonjs/core';
import type { WeatherField } from '../../render/cloudShadow';
import { addLyingTrees } from '../../render/lyingTrees';
import { flatMat } from '../../render/palette';
import type { Heightfield } from '../Heightfield';
import { IconBuilder } from '../mapMarkers';
import type { Coast } from './coast';
import type { FieldGrid } from './fields';
import { forDisc, ihash, smooth01, vnoise } from './fields';
import type { Landcover } from './landcover';
import type { RouteField } from './routes';

/**
 * THE WOODS, STANDING UP — thin-instanced low-poly trees scattered by the
 * landcover (landcover.ts `forestDensity`, and its scrub and marsh for the
 * bushes), for the close views. From afar the terrain's canopy tile carries
 * the wood; these only stand up out of it as the camera comes in.
 *
 * Three species, one thin-instanced source each (three draws, whatever the
 * count): a conifer on the uplands and in drifts through the lowland woods, a
 * broadleaf everywhere else, and a low bush in scrub and marsh. Each tree's
 * height, spread and turn are jittered; its TINT is jittered in the vertex
 * shader from a hash of where it stands (a material plugin) — no per-
 * instance colour buffer, because a thin instance with vertex colours
 * already binds seven of WebGPU's eight vertex buffers.
 *
 * LOD — BY SCALE, NEVER A POP. Every tree is baked once into typed arrays,
 * bucketed by map tile (TILE units square). When the camera moves, the
 * tiles near it are walked nearest first and each tree's matrix is written
 * into a preallocated buffer, SCALED by two smooth fades: one by the rig's
 * radius (trees shrink into the canopy as the camera pulls back and are
 * gone by FADE.radius1), one by the tree's distance from the camera (the
 * far edge of a close view shrinks away over a band). Only the written
 * prefix is uploaded (thinInstancePartialBufferUpdate) and drawn
 * (thinInstanceCount), up to a cap per gfx tier, and the source's bounds
 * are set to what was written so the shadow cascades cull it properly.
 */

const TILE = 32;
/** Radius band over which the woods shrink away as the camera pulls back. */
const FADE = { radius0: 200, radius1: 345 };
/** Camera distance band (x rig radius, + units) over which far trees shrink,
 *  never reaching past FAR.max. */
const FAR = { k0: 1.45, a0: 50, k1: 2.25, a1: 90, max: 460 };
/** Visible-instance cap (all species together), per gfx tier. As the woods
 *  shrink away with the radius the cap shrinks with them. */
export const TREE_CAP = { low: 10000, medium: 26000, high: 44000 };
/** Rebuild when the camera has moved this fraction of its radius. */
const MOVE_EPS = 0.015;

export type Species = 'conifer' | 'broadleaf' | 'bush';
export const SPECIES: Species[] = ['conifer', 'broadleaf', 'bush'];

const GREEN = {
  trunk: new Color3(0.33, 0.24, 0.16),
  conA: new Color3(0.15, 0.29, 0.17),
  conB: new Color3(0.2, 0.35, 0.2),
  leafTop: new Color3(0.34, 0.47, 0.2),
  leafSide: new Color3(0.26, 0.4, 0.16),
  leafLow: new Color3(0.19, 0.31, 0.12),
  bushTop: new Color3(0.42, 0.45, 0.24),
  bushSide: new Color3(0.33, 0.37, 0.19),
};

/** A faceted bipyramid blob: a ring of `n` at y1, apex at y2, point at y0. */
function blob(b: IconBuilder, y0: number, y1: number, y2: number, r: number, n: number, top: Color3, side: Color3, low: Color3): void {
  for (let i = 0; i < n; i++) {
    const a0 = (i / n) * Math.PI * 2;
    const a1 = ((i + 1) / n) * Math.PI * 2;
    const am = (a0 + a1) / 2;
    const p0: [number, number, number] = [Math.cos(a0) * r, y1, Math.sin(a0) * r];
    const p1: [number, number, number] = [Math.cos(a1) * r, y1, Math.sin(a1) * r];
    b.tri(p0, p1, [0, y2, 0], i % 2 ? top : side, [Math.cos(am), 0.7, Math.sin(am)]);
    b.tri(p0, p1, [0, y0, 0], low, [Math.cos(am), -0.4, Math.sin(am)]);
  }
}

export function buildSpecies(sp: Species): IconBuilder {
  const b = new IconBuilder();
  if (sp === 'conifer') {
    b.box(0, -0.3, 0, 0.11, 0.62, 0.11, GREEN.trunk);
    b.cone(0, 0.2, 0, 0.44, 0.78, 6, GREEN.conA);
    b.cone(0, 0.62, 0, 0.31, 0.74, 6, GREEN.conB);
  } else if (sp === 'broadleaf') {
    b.box(0, -0.3, 0, 0.1, 0.72, 0.1, GREEN.trunk);
    blob(b, 0.34, 0.74, 1.2, 0.5, 7, GREEN.leafTop, GREEN.leafSide, GREEN.leafLow);
  } else {
    blob(b, -0.1, 0.18, 0.46, 0.34, 6, GREEN.bushTop, GREEN.bushSide, GREEN.bushSide);
  }
  return b;
}

/** Per-tree tint from a hash of the tree's own place: the vertex stage
 *  scales vColor, so no instance colour buffer is bound. */
export class TreeTintPlugin extends MaterialPluginBase {
  constructor(material: Material) {
    super(material, 'AtlasTreeTint', 240, { ATLASTREE: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }
  override getClassName(): string {
    return 'AtlasTreeTintPlugin';
  }
  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }
  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }
  override prepareDefinesBeforeAttributes(defines: MaterialDefines, _s: Scene, _m: AbstractMesh): void {
    defines['ATLASTREE'] = true;
  }
  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'vertex') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_VERTEX_MAIN_END: `
#ifdef VERTEXCOLOR
  {
    let tP: vec3f = finalWorld[3].xyz;
    let tH: f32 = fract(sin(dot(tP.xz, vec2f(12.9898, 78.233))) * 43758.5453);
    let tH2: f32 = fract(sin(dot(tP.xz, vec2f(39.3468, 11.135))) * 24634.6345);
    vertexOutputs.vColor = vec4f(vertexOutputs.vColor.rgb * vec3f(0.84 + 0.3 * tH, 0.88 + 0.2 * tH, 0.8 + 0.26 * tH2), vertexOutputs.vColor.a);
  }
#endif`,
      };
    }
    return {
      CUSTOM_VERTEX_MAIN_END: `
#ifdef VERTEXCOLOR
  {
    vec3 tP = finalWorld[3].xyz;
    float tH = fract(sin(dot(tP.xz, vec2(12.9898, 78.233))) * 43758.5453);
    float tH2 = fract(sin(dot(tP.xz, vec2(39.3468, 11.135))) * 24634.6345);
    vColor.rgb *= vec3(0.84 + 0.3 * tH, 0.88 + 0.2 * tH, 0.8 + 0.26 * tH2);
  }
#endif`,
    };
  }
}

export interface ForestInput {
  cover: Landcover;
  coast: Coast;
  routes: RouteField;
  /** What the trees stand on (the drape heightfield). */
  ground: Heightfield;
  /** Heights in the exporter's units (the valley-shaped copy, valleys.ts,
   *  before the coast's relief lift), for the conifer line. */
  heights: Heightfield;
  /** Places the woods keep clear of (the markers): x, z, radius. */
  clear: { x: number; z: number; r: number }[];
  seed: number;
  cap: number;
  /** The weather field: lying snow whitens the trees by where they stand
   *  (render/lyingTrees.ts). Absent: no snow on them. */
  weather?: WeatherField;
}

export interface Forests {
  meshes: Mesh[];
  /** Trees baked (the scatter), and the most drawn at once so far. */
  total: number;
  peak(): number;
}

export function buildForests(scene: Scene, inp: ForestInput): Forests {
  const { cover, coast, routes, ground, heights, seed } = inp;
  const g: FieldGrid = cover.grid;
  const W = g.W;
  const H = g.H;

  // --- keep-out round every marker ---------------------------------------
  const keepOut = new Uint8Array(W * H);
  for (const c of inp.clear) forDisc(g, c.x, c.z, c.r, (i) => (keepOut[i] = 1));

  // --- the scatter: at most two trees a texel, by the cover's weights -----
  const xs: number[] = [];
  const zs: number[] = [];
  const sp: number[] = [];
  const at = (i: number, ch: number, b: Uint8Array) => b[i * 4 + ch] / 255;
  for (let r = 0; r < H; r++) {
    const z0 = g.z0 + r * g.texel;
    for (let c = 0; c < W; c++) {
      const i = r * W + c;
      if (!coast.land[i] || keepOut[i] || coast.shore[i] < 1.2) continue;
      const forest = at(i, 0, cover.a);
      const scrub = Math.max(at(i, 3, cover.a), at(i, 3, cover.b));
      const pTree = smooth01(0.28, 0.78, forest) * 0.97;
      const pBush = smooth01(0.35, 0.85, scrub) * 0.3;
      if (pTree <= 0.01 && pBush <= 0.01) continue;
      const x0 = g.x0 + c * g.texel;
      for (let k = 0; k < 2; k++) {
        const roll = ihash(c * 2 + k, r, seed);
        const tree = roll < pTree * (k === 0 ? 1 : 0.35);
        const bush = !tree && k === 0 && ihash(c, r, seed + 7) < pBush;
        if (!tree && !bush) continue;
        const x = x0 + (ihash(c, r * 2 + k, seed + 1) - 0.5) * g.texel;
        const z = z0 + (ihash(c * 3 + k, r, seed + 2) - 0.5) * g.texel;
        if (routes.clearance(x, z) < 0.35) continue;
        let s = 2;
        if (tree) {
          const e = heights.sample(x, z) + (vnoise(x / 14, z / 14, seed + 3) - 0.5) * 7;
          const drift = vnoise(x / 34, z / 34, seed + 4);
          s = e > 12 || drift > 0.64 ? 0 : 1;
        }
        xs.push(x);
        zs.push(z);
        sp.push(s);
      }
    }
  }
  const total = xs.length;

  // --- bucket by tile (a counting sort) ----------------------------------
  const TW = Math.ceil((g.x0 + W * g.texel) / TILE) + 1;
  const TH = Math.ceil((g.z0 + H * g.texel) / TILE) + 1;
  const tileOf = (x: number, z: number) => Math.max(0, Math.floor(x / TILE)) + Math.max(0, Math.floor(z / TILE)) * TW;
  const start = new Int32Array(TW * TH + 1);
  for (let t = 0; t < total; t++) start[tileOf(xs[t], zs[t]) + 1]++;
  for (let k = 0; k < TW * TH; k++) start[k + 1] += start[k];
  const fill = start.slice(0, TW * TH);
  const tx = new Float32Array(total);
  const ty = new Float32Array(total);
  const tz = new Float32Array(total);
  const ts = new Float32Array(total);
  const tsy = new Float32Array(total);
  const tc = new Float32Array(total);
  const tsn = new Float32Array(total);
  const tsp = new Uint8Array(total);
  const BASE = [1.05, 1.0, 1.0];
  for (let t = 0; t < total; t++) {
    const o = fill[tileOf(xs[t], zs[t])]++;
    const x = xs[t];
    const z = zs[t];
    const h1 = ihash(Math.floor(x * 97), Math.floor(z * 89), seed + 11);
    const h2 = ihash(Math.floor(x * 53), Math.floor(z * 61), seed + 12);
    const yaw = h1 * Math.PI * 2;
    tx[o] = x;
    tz[o] = z;
    ty[o] = ground.sample(x, z) - 0.08;
    ts[o] = BASE[sp[t]] * (0.78 + 0.45 * h2);
    tsy[o] = ts[o] * (0.85 + 0.35 * h1);
    tc[o] = Math.cos(yaw);
    tsn[o] = Math.sin(yaw);
    tsp[o] = sp[t];
  }

  // --- the sources ---------------------------------------------------------
  // Two materials: the conifers keep their needles under lying snow, the
  // broadleaf and the bushes go bare (render/lyingTrees.ts).
  const treeMat = (name: string, bare: boolean) => {
    const m = flatMat(scene, name, Color3.White());
    m.emissiveColor = new Color3(0.04, 0.05, 0.03);
    new TreeTintPlugin(m);
    if (inp.weather) addLyingTrees(m, inp.weather, bare);
    return m;
  };
  const matCon = treeMat('mat:atlas:trees', false);
  const matLeaf = treeMat('mat:atlas:trees:leaf', true);
  const cap = inp.cap;
  const meshes: Mesh[] = [];
  const bufs: Float32Array[] = [];
  for (const s of SPECIES) {
    const m = buildSpecies(s).toMesh(`atlas:trees:${s}`, scene);
    m.material = s === 'conifer' ? matCon : matLeaf;
    m.isPickable = false;
    const buf = new Float32Array(cap * 16);
    m.thinInstanceSetBuffer('matrix', buf, 16, false);
    m.thinInstanceCount = 0;
    m.freezeWorldMatrix();
    meshes.push(m);
    bufs.push(buf);
  }

  // --- the LOD walk ---------------------------------------------------------
  const counts = [0, 0, 0];
  const lo = [new Vector3(), new Vector3(), new Vector3()];
  const hi = [new Vector3(), new Vector3(), new Vector3()];
  let peak = 0;
  let lastPos = new Vector3(Infinity, 0, 0);
  let lastR = -1;
  const tiles: { k: number; d: number }[] = [];

  const rebuild = (camPos: Vector3, fwdX: number, fwdZ: number, radius: number) => {
    counts[0] = counts[1] = counts[2] = 0;
    for (let s = 0; s < 3; s++) {
      lo[s].set(Infinity, Infinity, Infinity);
      hi[s].set(-Infinity, -Infinity, -Infinity);
    }
    const gFade = 1 - smooth01(FADE.radius0, FADE.radius1, radius);
    if (gFade > 0.02) {
      const d1 = Math.min(FAR.max, FAR.k1 * radius + FAR.a1);
      const d0 = Math.min(d1 * 0.72, FAR.k0 * radius + FAR.a0);
      const capNow = Math.round(cap * (0.35 + 0.65 * gFade * gFade));
      let drawn = 0;
      const cx = camPos.x;
      const cz = camPos.z;
      const reach = d1 + TILE;
      const tx0 = Math.max(0, Math.floor((cx - reach) / TILE));
      const tx1 = Math.min(TW - 1, Math.floor((cx + reach) / TILE));
      const tz0 = Math.max(0, Math.floor((cz - reach) / TILE));
      const tz1 = Math.min(TH - 1, Math.floor((cz + reach) / TILE));
      tiles.length = 0;
      for (let j = tz0; j <= tz1; j++) {
        for (let i = tx0; i <= tx1; i++) {
          const k = i + j * TW;
          if (start[k + 1] === start[k]) continue;
          const mx = (i + 0.5) * TILE - cx;
          const mz = (j + 0.5) * TILE - cz;
          // behind the camera by more than a tile: nothing there to see
          if (mx * fwdX + mz * fwdZ < -TILE * 0.8) continue;
          const d = Math.hypot(mx, mz);
          if (d > reach) continue;
          tiles.push({ k, d });
        }
      }
      tiles.sort((a, b) => a.d - b.d);
      const cy = camPos.y;
      let full = false;
      for (const { k } of tiles) {
        for (let o = start[k]; o < start[k + 1]; o++) {
          const dx = tx[o] - cx;
          const dy = ty[o] - cy;
          const dz = tz[o] - cz;
          const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
          if (d >= d1) continue;
          const f = gFade * (1 - smooth01(d0, d1, d));
          if (f < 0.06) continue;
          const s = tsp[o];
          const n = counts[s];
          if (drawn >= capNow) {
            full = true;
            break;
          }
          drawn++;
          const buf = bufs[s];
          const q = n * 16;
          const sx = ts[o] * f;
          const sy = tsy[o] * f;
          const c = tc[o];
          const sn = tsn[o];
          buf[q] = sx * c;
          buf[q + 1] = 0;
          buf[q + 2] = -sx * sn;
          buf[q + 3] = 0;
          buf[q + 4] = 0;
          buf[q + 5] = sy;
          buf[q + 6] = 0;
          buf[q + 7] = 0;
          buf[q + 8] = sx * sn;
          buf[q + 9] = 0;
          buf[q + 10] = sx * c;
          buf[q + 11] = 0;
          buf[q + 12] = tx[o];
          buf[q + 13] = ty[o];
          buf[q + 14] = tz[o];
          buf[q + 15] = 1;
          counts[s] = n + 1;
          const l = lo[s];
          const h = hi[s];
          if (tx[o] < l.x) l.x = tx[o];
          if (ty[o] < l.y) l.y = ty[o];
          if (tz[o] < l.z) l.z = tz[o];
          if (tx[o] > h.x) h.x = tx[o];
          if (ty[o] > h.y) h.y = ty[o];
          if (tz[o] > h.z) h.z = tz[o];
        }
        if (full) break;
      }
    }
    for (let s = 0; s < 3; s++) {
      const m = meshes[s];
      const n = counts[s];
      m.thinInstanceCount = n;
      if (n > 0) {
        m.thinInstancePartialBufferUpdate('matrix', n, 0);
        const l = lo[s].subtractFromFloats(1.5, 0.5, 1.5);
        const h = hi[s].addInPlaceFromFloats(1.5, 2.5, 1.5);
        m.setBoundingInfo(new BoundingInfo(l, h));
      }
      m.setEnabled(n > 0);
    }
    peak = Math.max(peak, counts[0] + counts[1] + counts[2]);
  };

  let frame = 0;
  const obs = scene.onBeforeRenderObservable.add(() => {
    const cam = scene.activeCamera;
    const r = (cam as { radius?: number } | null)?.radius;
    if (!cam || typeof r !== 'number') return;
    frame++;
    const pos = cam.globalPosition;
    const moved = Vector3.Distance(pos, lastPos) > MOVE_EPS * r || Math.abs(r / lastR - 1) > MOVE_EPS;
    if (!moved || (frame % 2 !== 0 && lastR > 0)) return;
    lastPos = pos.clone();
    lastR = r;
    const fwd = cam.getForwardRay(1).direction;
    const fl = Math.hypot(fwd.x, fwd.z) || 1;
    rebuild(pos, fwd.x / fl, fwd.z / fl, r);
  });
  scene.onDisposeObservable.add(() => scene.onBeforeRenderObservable.remove(obs));

  return { meshes, total, peak: () => peak };
}
