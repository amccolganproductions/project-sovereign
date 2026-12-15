import { BoundingInfo, Color3, Vector3 } from '@babylonjs/core';
import type { Mesh, Scene } from '@babylonjs/core';
import { flatMat } from '../../render/palette';
import type { AtlasWorld } from '../atlas/atlasWorld';
import { forDisc, ihash, sampleField, smooth01, vnoise } from '../atlas/fields';
import type { FieldGrid } from '../atlas/fields';
import type { Landcover } from '../atlas/landcover';
import type { RouteField } from '../atlas/routes';
import type { TerrainRegion } from '../Heightfield';
import { rimInside } from './countyTerrainMaterial';
import type { WeatherField } from '../../render/cloudShadow';
import { addLyingTrees } from '../../render/lyingTrees';
import { CountyTreePlugin, TREE_VARIANTS, variantOf } from './nature/treeModels';

/**
 * THE COUNTY'S WOODS — the overworld's trees at the SAME world positions,
 * standing taller, with an infill for the close camera.
 *
 * 1. The overworld's scatter (atlas/forests.ts), replayed exactly over this
 *    region: the same global texel lattice (texel 1 on the whole map), the
 *    same hashes and seed, the same landcover, the same species rule — so a
 *    wood on the county map is the wood on the world map, tree for tree. A
 *    tree on a county road (the county draws its roads wider than the map
 *    does) or on a place's pad is left out; none is moved.
 * 2. An INFILL on a finer world lattice (0.5 units), from the county-
 *    resolution landcover: density by AREA, not by texel (the atlas scatters
 *    two trees a field texel, so a finer field would have multiplied the
 *    woods by 1/texel^2) — a few more trees in the dense woods, and the odd
 *    lone tree out in the meadows and the fields' margins.
 *
 * Tokens, not to scale: ~1.6-2.4 units tall, a little taller than a rider.
 * The SPECIES is the atlas's (conifer, broadleaf, bush); each tree then
 * takes one of the county's variants of it by a hash of its place — spruce,
 * fir or pine; oak, lime or birch (nature/treeModels.ts) — and is drawn by
 * that variant's CLOSE model near the camera (up to `closeCap` of them,
 * nearest first) and its FAR model beyond, of the same silhouette. Fourteen
 * thin-instanced sources (position + normal + colour + four matrix rows =
 * seven vertex buffers), the per-tree tint and the wind's sway in one
 * plugin, bucketed by tile and walked nearest-first under a cap per gfx
 * tier, the far ones shrinking away with distance and into the haze at the
 * region's rim.
 */

/** The nearest a tree's trunk stands to a road's or a river's drawn edge: the
 *  crown's largest reach (places/index.ts TREE_CROWN) and a hand's breadth. */
export const ROAD_CLEAR = 1.1;
/** Scale over the atlas's tree models: a county tree is this much taller. */
export const WOOD_SCALE = 1.45;
/** Visible-instance cap per gfx tier. */
export const WOOD_CAP = { low: 7000, medium: 20000, high: 34000 };
const TILE = 16;
/** Infill lattice (map units) and the chances on it. */
const INFILL = { cell: 0.5, wood: 0.1, lone: 0.0035 };
/** Close-model distance (camera to tree): k x rig radius + a, clamped. */
const CLOSE = { k: 0.55, a: 26, min: 34, max: 62 };
/** Close-model cap per gfx tier (part of WOOD_CAP, not on top of it). */
export const WOOD_CLOSE_CAP = { low: 1200, medium: 3600, high: 6000 };
/** Camera distance band over which far trees shrink (x radius + units). */
const FAR = { k0: 1.6, a0: 40, k1: 2.5, a1: 80, max: 520 };
const MOVE_EPS = 0.015;

export interface WoodsInput {
  aw: AtlasWorld;
  /** The county-resolution landcover (on the region's field grid). */
  cover: Landcover;
  /** The county's route field (its wider roads). */
  routes: RouteField;
  /** The whole baked region and its rim fade (map units). */
  ext: TerrainRegion;
  rimFade: number;
  rimRadius: number;
  /** Ground height (the land's composite heightAt). */
  ground: (x: number, z: number) => number;
  /** Places the woods keep clear of. */
  clear: { x: number; z: number; r: number }[];
  cap: number;
  /** The weather field: lying snow whitens the trees by where they stand
   *  (render/lyingTrees.ts). Absent: no snow on them. */
  weather?: WeatherField;
  /** How many of the nearest trees take their close model (default 18% of cap). */
  closeCap?: number;
}

export interface Woods {
  meshes: Mesh[];
  total: number;
  fromAtlas: number;
  peak(): number;
  /** The most trees drawn by their close model at once. */
  peakClose(): number;
  /** Triangles of one each of the far models (a sanity number). */
  farTris: number;
  dispose(): void;
}

export function buildCountyWoods(scene: Scene, inp: WoodsInput): Woods {
  const { aw, ext } = inp;
  const seed = aw.seed;
  const g: FieldGrid = aw.cover.grid;
  const coast = aw.coast;
  const xs: number[] = [];
  const zs: number[] = [];
  const sp: number[] = [];
  const atlasClear = (x: number, z: number) => aw.routes.clearance(x, z) >= 0.35;
  // No trunk nearer a road's (or a river's) edge than a crown's reach and a
  // little over: a tree beside the road keeps its crown off it — and off the
  // riders on it, a mounted pair two abreast on the road's middle.
  const countyClear = (x: number, z: number) => inp.routes.clearance(x, z) >= ROAD_CLEAR;
  const inside = (x: number, z: number) => x > ext.minX && x < ext.maxX && z > ext.minZ && z < ext.maxZ;

  // keep-out round every place, on a 0.5-unit mask over the region
  const kg: FieldGrid = {
    x0: ext.minX,
    z0: ext.minZ,
    texel: 0.5,
    W: Math.ceil((ext.maxX - ext.minX) / 0.5) + 1,
    H: Math.ceil((ext.maxZ - ext.minZ) / 0.5) + 1,
  };
  const keep = new Uint8Array(kg.W * kg.H);
  // (the mask is 0.5 a texel: a tree is tested at its nearest texel, up to
  // 0.36 off — the discs are drawn that much wider, so no trunk stands inside
  // a keep-out by a rounding)
  for (const c of inp.clear) forDisc(kg, c.x, c.z, c.r + 0.36, (i) => (keep[i] = 1));
  const kept = (x: number, z: number) => {
    const c = Math.round((x - kg.x0) / kg.texel);
    const r = Math.round((z - kg.z0) / kg.texel);
    return c >= 0 && r >= 0 && c < kg.W && r < kg.H && keep[r * kg.W + c] === 1;
  };
  const species = (x: number, z: number) => {
    const e = aw.shaped.sample(x, z) + (vnoise(x / 14, z / 14, seed + 3) - 0.5) * 7;
    const drift = vnoise(x / 34, z / 34, seed + 4);
    return e > 12 || drift > 0.64 ? 0 : 1;
  };

  // --- 1. the overworld's own scatter, replayed over the region -----------
  // (atlas/forests.ts, line for line: the same texels, rolls and jitter)
  const at = (i: number, ch: number, b: Uint8Array) => b[i * 4 + ch] / 255;
  const c0 = Math.max(0, Math.floor((ext.minX - g.x0) / g.texel) - 1);
  const c1 = Math.min(g.W - 1, Math.ceil((ext.maxX - g.x0) / g.texel) + 1);
  const r0 = Math.max(0, Math.floor((ext.minZ - g.z0) / g.texel) - 1);
  const r1 = Math.min(g.H - 1, Math.ceil((ext.maxZ - g.z0) / g.texel) + 1);
  for (let r = r0; r <= r1; r++) {
    const z0 = g.z0 + r * g.texel;
    for (let c = c0; c <= c1; c++) {
      const i = r * g.W + c;
      if (!coast.land[i] || coast.shore[i] < 1.2) continue;
      const forest = at(i, 0, aw.cover.a);
      const scrub = Math.max(at(i, 3, aw.cover.a), at(i, 3, aw.cover.b));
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
        if (!inside(x, z) || !atlasClear(x, z) || !countyClear(x, z) || kept(x, z)) continue;
        xs.push(x);
        zs.push(z);
        sp.push(tree ? species(x, z) : 2);
      }
    }
  }
  const fromAtlas = xs.length;

  // --- 2. the infill, by area on a finer world lattice ---------------------
  const fg = inp.cover.grid;
  const fa = inp.cover.a;
  const C = INFILL.cell;
  for (let lj = Math.ceil(ext.minZ / C); lj * C < ext.maxZ; lj++) {
    for (let li = Math.ceil(ext.minX / C); li * C < ext.maxX; li++) {
      const roll = ihash(li, lj, seed + 51);
      if (roll > INFILL.wood && roll > INFILL.lone) continue;
      const x = (li + ihash(li, lj, seed + 52)) * C;
      const z = (lj + ihash(li, lj, seed + 53)) * C;
      const fc = Math.round((x - fg.x0) / fg.texel);
      const fr = Math.round((z - fg.z0) / fg.texel);
      if (fc < 0 || fr < 0 || fc >= fg.W || fr >= fg.H) continue;
      const fi = fr * fg.W + fc;
      const forest = fa[fi * 4] / 255;
      const farm = fa[fi * 4 + 1] / 255;
      const pWood = smooth01(0.4, 0.85, forest) * INFILL.wood;
      // a lone tree in the open (meadow or a field's margin), never in the woods' gaps
      const pLone = (1 - smooth01(0.1, 0.3, forest)) * INFILL.lone * (0.6 + 0.8 * farm);
      if (roll >= pWood && roll >= pLone) continue;
      const shore = sampleField(aw.coast.shore, aw.coast.grid, x, z);
      if (shore < 1.4 || !countyClear(x, z) || kept(x, z) || aw.routes.riverClearance(x, z) < 0.6) continue;
      xs.push(x);
      zs.push(z);
      sp.push(species(x, z));
    }
  }
  const total = xs.length;

  // --- bucket by tile ------------------------------------------------------
  const TW = Math.ceil((ext.maxX - ext.minX) / TILE) + 1;
  const TH = Math.ceil((ext.maxZ - ext.minZ) / TILE) + 1;
  const tileOf = (x: number, z: number) =>
    Math.min(TW - 1, Math.max(0, Math.floor((x - ext.minX) / TILE))) +
    Math.min(TH - 1, Math.max(0, Math.floor((z - ext.minZ) / TILE))) * TW;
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
  const trim = new Float32Array(total);
  const tsp = new Uint8Array(total);
  const BASE = [1.05, 1.0, 1.0];
  for (let t = 0; t < total; t++) {
    const o = fill[tileOf(xs[t], zs[t])]++;
    const x = xs[t];
    const z = zs[t];
    // the atlas's own jitter, from where the tree stands
    const h1 = ihash(Math.floor(x * 97), Math.floor(z * 89), seed + 11);
    const h2 = ihash(Math.floor(x * 53), Math.floor(z * 61), seed + 12);
    const yaw = h1 * Math.PI * 2;
    tx[o] = x;
    tz[o] = z;
    ty[o] = inp.ground(x, z) - 0.1;
    ts[o] = WOOD_SCALE * BASE[sp[t]] * (0.78 + 0.45 * h2);
    tsy[o] = ts[o] * (0.85 + 0.35 * h1);
    tc[o] = Math.cos(yaw);
    tsn[o] = Math.sin(yaw);
    // the variant: a third hash of the place (the species stays the atlas's)
    tsp[o] = variantOf(sp[t], ihash(Math.floor(x * 41), Math.floor(z * 67), seed + 13));
    trim[o] = smooth01(inp.rimFade * 0.35, inp.rimFade * 1.1, rimInside(ext, inp.rimRadius, x, z));
  }

  // --- the sources: a close and a far model per variant ----------------------
  // Two materials: the conifers keep their needles under lying snow, the
  // broadleaf and the bushes go bare (render/lyingTrees.ts).
  const treeMat = (name: string, bare: boolean) => {
    const m = flatMat(scene, name, Color3.White());
    m.emissiveColor = new Color3(0.04, 0.05, 0.03);
    new CountyTreePlugin(m);
    if (inp.weather) addLyingTrees(m, inp.weather, bare);
    return m;
  };
  const matCon = treeMat('mat:county:trees', false);
  const matLeaf = treeMat('mat:county:trees:leaf', true);
  const cap = inp.cap;
  const closeCap = inp.closeCap ?? Math.round(cap * 0.18);
  const NV = TREE_VARIANTS.length;
  // how many trees of each variant there are: no far buffer larger than that
  const perVariant = new Int32Array(NV);
  for (let o = 0; o < total; o++) perVariant[tsp[o]]++;
  const meshes: Mesh[] = [];
  const bufs: Float32Array[] = [];
  const caps: number[] = [];
  let tris = 0;
  for (const far of [false, true]) {
    TREE_VARIANTS.forEach((v, k) => {
      const model = far ? v.far() : v.close();
      if (far) tris += model.idx.length / 3;
      const m = model.toMesh(`county:trees:${v.name}:${far ? 'far' : 'close'}`, scene);
      m.material = v.species === 0 ? matCon : matLeaf;
      m.isPickable = false;
      const c = Math.max(1, far ? Math.min(cap, perVariant[k]) : Math.min(closeCap, perVariant[k]));
      const buf = new Float32Array(c * 16);
      m.thinInstanceSetBuffer('matrix', buf, 16, false);
      m.thinInstanceCount = 0;
      m.freezeWorldMatrix();
      m.setEnabled(false);
      meshes.push(m);
      bufs.push(buf);
      caps.push(c);
    });
  }
  const NS = meshes.length;

  // --- the LOD walk (atlas/forests.ts's, at county distances) ---------------
  // Nearer than the close distance a tree takes its close model (up to
  // closeCap of them, nearest first); beyond, its far one; the far ones
  // shrink away over the far band as before.
  const counts = new Int32Array(NS);
  const lo = meshes.map(() => new Vector3());
  const hi = meshes.map(() => new Vector3());
  let peak = 0;
  let peakClose = 0;
  let lastPos = new Vector3(Infinity, 0, 0);
  let lastR = -1;
  const tiles: { k: number; d: number }[] = [];
  const rebuild = (cam: Vector3, fwdX: number, fwdZ: number, radius: number) => {
    counts.fill(0);
    for (let s = 0; s < NS; s++) {
      lo[s].set(Infinity, Infinity, Infinity);
      hi[s].set(-Infinity, -Infinity, -Infinity);
    }
    const d1 = Math.min(FAR.max, FAR.k1 * radius + FAR.a1);
    const d0 = Math.min(d1 * 0.72, FAR.k0 * radius + FAR.a0);
    const dClose = Math.min(CLOSE.max, Math.max(CLOSE.min, CLOSE.k * radius + CLOSE.a));
    let drawn = 0;
    let closeDrawn = 0;
    const reach = d1 + TILE;
    tiles.length = 0;
    for (let j = 0; j < TH; j++) {
      for (let i = 0; i < TW; i++) {
        const k = i + j * TW;
        if (start[k + 1] === start[k]) continue;
        const mx = ext.minX + (i + 0.5) * TILE - cam.x;
        const mz = ext.minZ + (j + 0.5) * TILE - cam.z;
        if (mx * fwdX + mz * fwdZ < -TILE * 0.8) continue;
        const d = Math.hypot(mx, mz);
        if (d > reach) continue;
        tiles.push({ k, d });
      }
    }
    tiles.sort((a, b) => a.d - b.d);
    let full = false;
    for (const { k } of tiles) {
      for (let o = start[k]; o < start[k + 1]; o++) {
        const dx = tx[o] - cam.x;
        const dy = ty[o] - cam.y;
        const dz = tz[o] - cam.z;
        const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
        if (d >= d1) continue;
        const f = (1 - smooth01(d0, d1, d)) * trim[o];
        if (f < 0.06) continue;
        if (drawn >= cap) {
          full = true;
          break;
        }
        const v = tsp[o];
        let s = v + NV;
        if (d < dClose && closeDrawn < closeCap && counts[v] < caps[v]) {
          s = v;
          closeDrawn++;
        } else if (counts[s] >= caps[s]) continue;
        drawn++;
        const n = counts[s];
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
    let sum = 0;
    for (let s = 0; s < NS; s++) {
      const m = meshes[s];
      const n = counts[s];
      m.thinInstanceCount = n;
      if (n > 0) {
        m.thinInstancePartialBufferUpdate('matrix', n, 0);
        m.setBoundingInfo(new BoundingInfo(lo[s].subtractFromFloats(2.5, 1, 2.5), hi[s].addInPlaceFromFloats(2.5, 4, 2.5)));
      }
      m.setEnabled(n > 0);
      sum += n;
    }
    peak = Math.max(peak, sum);
    peakClose = Math.max(peakClose, closeDrawn);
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
  // The walk's observer and the material (its plugin goes with it); the
  // meshes are the land's to dispose. Idempotent: the land's dispose and the
  // scene's both call it, and Ride & Talk rebuilds the land as it rides on.
  let disposed = false;
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    scene.onBeforeRenderObservable.remove(obs);
    scene.onDisposeObservable.removeCallback(dispose);
    matCon.dispose();
    matLeaf.dispose();
  };
  scene.onDisposeObservable.add(dispose);

  return { meshes, total, fromAtlas, peak: () => peak, peakClose: () => peakClose, farTris: tris, dispose };
}
