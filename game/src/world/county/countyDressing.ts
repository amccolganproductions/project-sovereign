import { Color3, Matrix, Quaternion, Vector3 } from '@babylonjs/core';
import type { Mesh, Scene, StandardMaterial } from '@babylonjs/core';
import { flatMat } from '../../render/palette';
import type { AtlasWorld } from '../atlas/atlasWorld';
import { ihash, sampleField } from '../atlas/fields';
import type { Landcover } from '../atlas/landcover';
import type { RouteField, RouteRiver } from '../atlas/routes';
import type { TerrainRegion } from '../Heightfield';
import { IconBuilder } from '../mapMarkers';
import { DistanceFadePlugin } from './nature/fadePlugin';
import { lump, rng } from './nature/treeModels';
import type { Palette } from './nature/treeModels';

/**
 * THE LAND'S DRESSING — the small things that make the county read as lived
 * in when the camera comes down to a riding column: flocks of sheep, ricks
 * of hay, boulders on the stony ground, rushes on the slow rivers' banks.
 * Thin instances (position + normal + colour + four matrix rows: seven
 * vertex buffers), five draws, every one shrinking away with its distance
 * from the eye in the vertex stage (nature/fadePlugin.ts) — a flock is a
 * close-up's detail, never a speckle on the wide shot.
 *
 * Deterministic from world positions (the same county always has the same
 * flocks), from the county-resolution landcover:
 *  - SHEEP come in FLOCKS of three to nine, and only where a shepherd would
 *    keep them: a flock or two at a Grazing Pasture or a Shepherd's Hut, one
 *    now and then by a farmstead, a village or a town, on open meadow within
 *    a short walk — never in a wood, a crop, a marsh or on scree, never on a
 *    road, a pad or the shore. A sheep is a token ~0.4 long (a rider is 1.7).
 *  - HAY only in the farmland round the villages, towns and farmsteads, a
 *    rick here and there.
 *  - BOULDERS where the landcover says rock: a scatter of stones on stony
 *    flat ground (the terrain paints it as stony heath there, not scree),
 *    fewer on the true scree of the slopes and the heights.
 *  - RUSHES in tufts along the banks of the lowland rivers.
 */

/** Sheep fade out between these camera distances (map units). */
const SHEEP_FADE = [62, 92] as const;
const HAY_FADE = [95, 135] as const;
const STONE_FADE = [110, 160] as const;
const REED_FADE = [48, 72] as const;
/** Flock homes: how many flocks (each roll a chance), and how far out. */
const FLOCKS: Record<string, { p: number[]; reach: [number, number] }> = {
  pasture: { p: [1, 0.75], reach: [2.5, 9] },
  hut: { p: [1, 0.4], reach: [2.5, 8] },
  farm: { p: [0.55], reach: [3, 9] },
  Village: { p: [0.6, 0.2], reach: [2.5, 10] },
  Settlement: { p: [0.45], reach: [3, 12] },
  Plains: { p: [0.3], reach: [1, 11] },
};
const HAY = { cell: 3.0, p: 0.1, farm: 0.36, reach: 24 };
const STONE = { cell: 1.7, flat: 0.32, steep: 0.07 };
const REED = { step: 0.75, p: 0.2, maxY: 9 };
const CORE_ONLY = 6;

export interface DressingPlace {
  x: number;
  z: number;
  /** pasture | hut | farm, or a location type (Village, Settlement, Plains). */
  kind: string;
}

export interface DressingInput {
  aw: AtlasWorld;
  cover: Landcover;
  routes: RouteField;
  /** Only within the region asked for (the apron is far and hazy). */
  core: TerrainRegion;
  ground: (x: number, z: number) => number;
  /** Pads to keep clear (places). */
  clear: { x: number; z: number; r: number }[];
  /** Where flocks and ricks are kept (villages, towns, pastures, huts, farms). */
  homes: DressingPlace[];
  /** The rivers at the county's widths (for the rushes). */
  rivers: RouteRiver[];
  /** The fords (yaw: the road's heading): stones breaking the riffle. */
  fords: { x: number; z: number; hw: number; yaw: number; roadHw: number }[];
}

export interface Dressing {
  meshes: Mesh[];
  /** The ones that cast shadows (not the rushes). */
  casters: Mesh[];
  materials: StandardMaterial[];
  hay: number;
  sheep: number;
  flocks: number;
  stones: number;
  reeds: number;
}

function hayModel(): IconBuilder {
  const b = new IconBuilder();
  const straw = new Color3(0.78, 0.66, 0.36);
  const strawTop = new Color3(0.86, 0.75, 0.44);
  const strawDark = new Color3(0.6, 0.5, 0.27);
  b.cylinder(0, -0.05, 0, 0.2, 0.27, 8, straw, strawTop);
  b.cone(0, 0.22, 0, 0.23, 0.2, 8, strawTop);
  b.cylinder(0, -0.05, 0, 0.205, 0.05, 8, strawDark);
  return b;
}

/** A sheep, ~0.36 long: a fleece body with a lighter back, a dark face and
 *  legs. `graze` puts its head down to the grass. */
function sheepModel(graze: boolean): IconBuilder {
  const b = new IconBuilder();
  const wool = new Color3(0.86, 0.84, 0.77);
  const woolTop = new Color3(0.94, 0.92, 0.86);
  const woolLow = new Color3(0.7, 0.68, 0.62);
  const face = new Color3(0.16, 0.14, 0.12);
  for (const sx of [-0.045, 0.045]) for (const sz of [-0.075, 0.075]) b.box(sx, -0.02, sz, 0.03, 0.1, 0.03, face);
  b.box(0, 0.075, 0, 0.15, 0.06, 0.23, woolLow);
  b.box(0, 0.12, 0, 0.16, 0.07, 0.25, wool, 0, woolTop);
  b.box(0, 0.175, -0.01, 0.12, 0.03, 0.18, woolTop);
  if (graze) {
    b.box(0, 0.02, 0.15, 0.06, 0.09, 0.08, face);
  } else {
    b.box(0, 0.13, 0.155, 0.065, 0.075, 0.09, face);
    b.box(0, 0.175, 0.135, 0.11, 0.02, 0.03, face); // the ears
  }
  return b;
}

const STONE_PAL: Palette = {
  top: new Color3(0.56, 0.55, 0.5),
  side: new Color3(0.44, 0.43, 0.39),
  low: new Color3(0.28, 0.27, 0.25),
};
/** Lichen on the boulders' crowns. */
const LICHEN = new Color3(0.55, 0.56, 0.4);

/** A boulder: a squat faceted lump, half sunk. */
function stoneModel(): IconBuilder {
  const b = new IconBuilder();
  const r = rng(811);
  lump(b, 0, 0.1, 0, 0.42, 0.36, 5, r, STONE_PAL);
  lump(b, 0.36, 0.02, 0.16, 0.22, 0.2, 5, r, STONE_PAL);
  // lichen on the faces that look up
  for (let v = 0; v < b.nrm.length / 3; v++) {
    if (b.nrm[v * 3 + 1] > 0.75 && (v % 9) < 4) {
      b.col[v * 4] = LICHEN.r;
      b.col[v * 4 + 1] = LICHEN.g;
      b.col[v * 4 + 2] = LICHEN.b;
    }
  }
  return b;
}

/** A tuft of rushes: thin leaning blades (three-sided spikes), two seed heads. */
function reedModel(): IconBuilder {
  const b = new IconBuilder();
  const r = rng(907);
  const green = new Color3(0.42, 0.5, 0.24);
  const straw = new Color3(0.62, 0.58, 0.34);
  const head = new Color3(0.3, 0.22, 0.14);
  const n = 9;
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 + r() * 0.6;
    const d = 0.03 + 0.06 * r();
    const bx = Math.cos(a) * d;
    const bz = Math.sin(a) * d;
    const h = 0.22 + 0.16 * r();
    const lean = 0.06 + 0.1 * r();
    const tip: [number, number, number] = [bx + Math.cos(a) * lean, h, bz + Math.sin(a) * lean];
    const w = 0.018;
    const c = i % 3 === 0 ? straw : green;
    const p0: [number, number, number] = [bx + w, -0.04, bz];
    const p1: [number, number, number] = [bx - w * 0.5, -0.04, bz + w * 0.87];
    const p2: [number, number, number] = [bx - w * 0.5, -0.04, bz - w * 0.87];
    b.tri(p0, p1, tip, c, [bx + 0.5 * w, 0, bz + 0.5 * w]);
    b.tri(p1, p2, tip, c.scale(0.85), [bx - w, 0, bz]);
    b.tri(p2, p0, tip, c.scale(0.92), [bx + 0.5 * w, 0, bz - w]);
    if (i === 1 || i === 6) b.box(tip[0] * 0.85, h * 0.72, tip[2] * 0.85, 0.028, 0.06, 0.028, head);
  }
  return b;
}

export function buildDressing(scene: Scene, inp: DressingInput): Dressing {
  const { aw, cover, core } = inp;
  const g = cover.grid;
  /** Landcover channel ch (0-3 texture A, 4-7 texture B) at a point. */
  const at = (x: number, z: number, ch: number) => {
    const c = Math.round((x - g.x0) / g.texel);
    const r = Math.round((z - g.z0) / g.texel);
    if (c < 0 || r < 0 || c >= g.W || r >= g.H) return 0;
    return (ch < 4 ? cover.a : cover.b)[(r * g.W + c) * 4 + (ch & 3)] / 255;
  };
  /** Rock, sand or marsh enough to put no flock there. */
  const rough = (x: number, z: number) => at(x, z, 4) > 0.25 || at(x, z, 6) > 0.3 || at(x, z, 7) > 0.4;
  const clearOf = (x: number, z: number, m: number) =>
    inp.clear.every((p) => Math.hypot(p.x - x, p.z - z) > p.r + m) && inp.routes.clearance(x, z) > m;
  const onLand = (x: number, z: number) => sampleField(aw.coast.shore, aw.coast.grid, x, z) > 2;
  const inCore = (x: number, z: number) =>
    x > core.minX - CORE_ONLY && x < core.maxX + CORE_ONLY && z > core.minZ - CORE_ONLY && z < core.maxZ + CORE_ONLY;
  /** The ground's slope (rise per unit) at a point, by central differences. */
  const slope = (x: number, z: number) => {
    const e = 0.5;
    const sx = (inp.ground(x + e, z) - inp.ground(x - e, z)) / (2 * e);
    const sz = (inp.ground(x, z + e) - inp.ground(x, z - e)) / (2 * e);
    return Math.hypot(sx, sz);
  };
  const seed = aw.seed + 7301;
  /** How deep a point sits inside the keep-out discs (0 outside them all). */
  const depthIn = (x: number, z: number) => {
    let d = 0;
    for (const p of inp.clear) d = Math.max(d, p.r - Math.hypot(p.x - x, p.z - z));
    return d;
  };
  const homes = inp.homes.filter((h) => inCore(h.x, h.z));

  // --- sheep, in flocks, where a shepherd would keep them ------------------
  const graze: number[] = [];
  const stand: number[] = [];
  let flocks = 0;
  const flockAt: { x: number; z: number }[] = [];
  homes.forEach((h) => {
    const spec = FLOCKS[h.kind];
    if (!spec) return;
    const hi = Math.round(h.x * 13.7);
    const hj = Math.round(h.z * 11.3);
    // a place standing inside another's pad (old worlds stack the landmarks
    // on the castle) keeps its flock beyond that pad
    const lift = depthIn(h.x, h.z);
    spec.p.forEach((p, f) => {
      if (ihash(hi, hj, seed + 101 + f) >= p) return;
      // the flock's centre: the first of a few tries that is open meadow
      for (let t = 0; t < 12; t++) {
        const a = ihash(hi + t * 7, hj, seed + 103 + f) * Math.PI * 2;
        const rr = lift + spec.reach[0] + (spec.reach[1] - spec.reach[0]) * ihash(hi, hj + t * 5, seed + 104 + f);
        const cx = h.x + Math.cos(a) * rr;
        const cz = h.z + Math.sin(a) * rr;
        if (!inCore(cx, cz) || !onLand(cx, cz) || rough(cx, cz)) continue;
        if (at(cx, cz, 0) > 0.12 || at(cx, cz, 1) > 0.45 || !clearOf(cx, cz, 1.6) || slope(cx, cz) > 0.4) continue;
        if (flockAt.some((q) => Math.hypot(q.x - cx, q.z - cz) < 3)) continue;
        flockAt.push({ x: cx, z: cz });
        flocks++;
        const n = 3 + Math.floor(ihash(hi, hj, seed + 105 + f + t) * 7);
        const spread = 0.35 + 0.22 * Math.sqrt(n);
        const heading = ihash(hi, hj, seed + 106 + f) * Math.PI * 2;
        const pts: [number, number][] = [];
        for (let s = 0; s < n * 3 && pts.length < n; s++) {
          const sa = ihash(hi + s, hj - s, seed + 107 + f) * Math.PI * 2;
          const sd = spread * Math.sqrt(ihash(hi - s, hj + s, seed + 108 + f));
          const x = cx + Math.cos(sa) * sd;
          const z = cz + Math.sin(sa) * sd;
          if (pts.some(([px, pz]) => Math.hypot(px - x, pz - z) < 0.32)) continue;
          if (rough(x, z) || !onLand(x, z) || at(x, z, 0) > 0.25 || !clearOf(x, z, 0.6)) continue;
          pts.push([x, z]);
          const yaw = heading + (ihash(hi + s, hj + s, seed + 109) - 0.5) * 1.9;
          const sc = 0.95 + 0.2 * ihash(hi - s, hj - s, seed + 110);
          (ihash(hi + 3 * s, hj, seed + 111) < 0.65 ? graze : stand).push(x, z, yaw, sc);
        }
        break;
      }
    });
  });

  // --- hay, in the farmland round the settled places -------------------------
  const hay: number[] = [];
  const farmHomes = homes.filter((h) => h.kind === 'Village' || h.kind === 'Settlement' || h.kind === 'farm');
  for (let j = Math.floor(core.minZ / HAY.cell); j * HAY.cell < core.maxZ; j++) {
    for (let i = Math.floor(core.minX / HAY.cell); i * HAY.cell < core.maxX; i++) {
      if (ihash(i, j, seed) > HAY.p) continue;
      const x = (i + 0.2 + 0.6 * ihash(i, j, seed + 1)) * HAY.cell;
      const z = (j + 0.2 + 0.6 * ihash(i, j, seed + 2)) * HAY.cell;
      if (!farmHomes.some((h) => Math.hypot(h.x - x, h.z - z) < HAY.reach)) continue;
      if (at(x, z, 1) < HAY.farm || at(x, z, 0) > 0.2 || rough(x, z) || !onLand(x, z) || !clearOf(x, z, 1.0)) continue;
      const k = ihash(i, j, seed + 3);
      hay.push(x, z, k * Math.PI * 2, 0.9 + 0.25 * k);
      // now and then a second rick beside the first
      if (k < 0.35) {
        const x2 = x + 0.55 + 0.2 * k;
        const z2 = z + 0.25 - 0.5 * k;
        if (at(x2, z2, 1) >= HAY.farm && clearOf(x2, z2, 1)) hay.push(x2, z2, k * 9, 0.85 + 0.2 * k);
      }
    }
  }

  // --- boulders where the land is rock --------------------------------------
  const stones: number[] = [];
  for (let j = Math.floor(core.minZ / STONE.cell); j * STONE.cell < core.maxZ; j++) {
    for (let i = Math.floor(core.minX / STONE.cell); i * STONE.cell < core.maxX; i++) {
      const roll = ihash(i, j, seed + 31);
      if (roll > STONE.flat) continue;
      const x = (i + ihash(i, j, seed + 32)) * STONE.cell;
      const z = (j + ihash(i, j, seed + 33)) * STONE.cell;
      const rock = at(x, z, 4);
      if (rock < 0.2) continue;
      const y = inp.ground(x, z);
      const sl = slope(x, z);
      // stony flat lowland: the scatter; the slopes and heights: a few
      const flat = sl < 0.3 && y < 15;
      const p = (flat ? STONE.flat : STONE.steep) * Math.min(1, (rock - 0.2) / 0.4);
      if (roll > p || !onLand(x, z) || !clearOf(x, z, 0.6) || at(x, z, 0) > 0.5) continue;
      const k = ihash(i, j, seed + 34);
      stones.push(x, z, k * Math.PI * 2, (flat ? 0.34 : 0.45) + 0.55 * k * k);
    }
  }

  // --- rushes on the slow rivers' banks -------------------------------------
  const reeds: number[] = [];
  for (const rv of inp.rivers) {
    const p = rv.path;
    let carry = 0;
    for (let k = 1; k < p.length; k++) {
      const ax = p[k - 1][0];
      const az = p[k - 1][1];
      const bx = p[k][0];
      const bz = p[k][1];
      const len = Math.hypot(bx - ax, bz - az);
      if (len < 1e-6) continue;
      if (!inCore(ax, az) && !inCore(bx, bz)) {
        carry = 0;
        continue;
      }
      const nx = -(bz - az) / len;
      const nz = (bx - ax) / len;
      for (let t = carry; t < len; t += REED.step) {
        const u = t / len;
        const cx = ax + (bx - ax) * u;
        const cz = az + (bz - az) * u;
        const hw = rv.hw[k - 1] + (rv.hw[k] - rv.hw[k - 1]) * u;
        const ci = Math.round(cx * 7.1);
        const cj = Math.round(cz * 6.3);
        for (const side of [-1, 1]) {
          if (ihash(ci, cj, seed + 61 + side) > REED.p) continue;
          const off = hw + 0.06 + 0.32 * ihash(ci, cj, seed + 62 + side);
          const along = (ihash(ci, cj, seed + 63 + side) - 0.5) * REED.step;
          const x = cx + nx * off * side + (bx - ax) / len * along;
          const z = cz + nz * off * side + (bz - az) / len * along;
          if (!inCore(x, z) || inp.ground(x, z) > REED.maxY || slope(x, z) > 0.45) continue;
          // off the roads (the nearest edge must be the river's own) and the pads
          if (inp.routes.clearance(x, z) < inp.routes.riverClearance(x, z) - 0.05) continue;
          if (!inp.clear.every((q) => Math.hypot(q.x - x, q.z - z) > q.r)) continue;
          if (at(x, z, 4) > 0.3) continue;
          const n = 1 + Math.floor(ihash(ci, cj, seed + 64 + side) * 3);
          for (let q = 0; q < n; q++) {
            const qx = x + (ihash(ci + q, cj, seed + 65) - 0.5) * 0.45;
            const qz = z + (ihash(ci, cj + q, seed + 66) - 0.5) * 0.45;
            reeds.push(qx, qz, ihash(ci + q, cj + q, seed + 67) * Math.PI * 2, 0.8 + 0.5 * ihash(ci - q, cj, seed + 68));
          }
        }
      }
      carry = 0;
    }
  }

  // --- stones breaking the water at the fords, either side of the road ------
  inp.fords.forEach((fd, fi) => {
    const rx = Math.sin(fd.yaw);
    const rz = Math.cos(fd.yaw);
    for (let k = 0; k < 8; k++) {
      const side = k % 2 === 0 ? 1 : -1;
      const off = fd.roadHw + 0.25 + 1.2 * ihash(fi, k, seed + 71);
      const along = (ihash(fi, k, seed + 72) - 0.5) * 1.6 * fd.hw;
      const x = fd.x + rz * off * side + rx * along;
      const z = fd.z - rx * off * side + rz * along;
      if (inp.routes.riverClearance(x, z) > 0.2) continue;
      const kk = ihash(fi, k, seed + 73);
      stones.push(x, z, kk * Math.PI * 2, 0.22 + 0.2 * kk);
    }
  });

  // --- the sources ------------------------------------------------------------
  const materials: StandardMaterial[] = [];
  const matFor = (name: string, fade: readonly [number, number]) => {
    const m = flatMat(scene, `mat:county:${name}`, Color3.White());
    m.emissiveColor = new Color3(0.06, 0.06, 0.05);
    new DistanceFadePlugin(m, fade[0], fade[1]);
    materials.push(m);
    return m;
  };
  const sheepMat = matFor('sheep', SHEEP_FADE);
  const hayMat = matFor('hay', HAY_FADE);
  const stoneMat = matFor('stones', STONE_FADE);
  const reedMat = matFor('reeds', REED_FADE);
  const meshes: Mesh[] = [];
  const casters: Mesh[] = [];
  const q = new Quaternion();
  const s = new Vector3();
  const t = new Vector3();
  const place = (name: string, model: IconBuilder, pts: number[], mat: StandardMaterial, sink: number, cast: boolean, flatY = false) => {
    const n = pts.length / 4;
    if (n === 0) return;
    const m = model.toMesh(name, scene);
    m.material = mat;
    m.isPickable = false;
    const buf = new Float32Array(n * 16);
    for (let k = 0; k < n; k++) {
      const x = pts[k * 4];
      const z = pts[k * 4 + 1];
      Quaternion.RotationAxisToRef(Vector3.Up(), pts[k * 4 + 2], q);
      const sc = pts[k * 4 + 3];
      s.set(sc, flatY ? sc * 0.8 : sc, sc);
      t.set(x, inp.ground(x, z) - sink * sc, z);
      Matrix.Compose(s, q, t).copyToArray(buf, k * 16);
    }
    m.thinInstanceSetBuffer('matrix', buf, 16, true);
    m.freezeWorldMatrix();
    meshes.push(m);
    if (cast) casters.push(m);
  };
  place('county:sheep:graze', sheepModel(true), graze, sheepMat, 0, true);
  place('county:sheep:stand', sheepModel(false), stand, sheepMat, 0, true);
  place('county:hay', hayModel(), hay, hayMat, 0, true);
  place('county:stones', stoneModel(), stones, stoneMat, 0.1, true, true);
  place('county:reeds', reedModel(), reeds, reedMat, 0, false);
  return {
    meshes,
    casters,
    materials,
    hay: hay.length / 4,
    sheep: (graze.length + stand.length) / 4,
    flocks,
    stones: stones.length / 4,
    reeds: reeds.length / 4,
  };
}
