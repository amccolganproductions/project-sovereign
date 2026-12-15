import { Constants, Mesh, RawTexture, Scene, Texture, VertexData } from '@babylonjs/core';
import type { Heightfield } from '../Heightfield';
import type { WildWater, XZ } from './layout';
import { hash2 } from './layout';

/** (PLAN_CT2 R6) A river carried on past the map's edge to the horizon: its whole line, the map's own course
 *  with the far reaches added at either end that leaves the map, and its surface at each vertex. */
export interface FarRiver {
  line: XZ[];
  levels: number[];
}

/**
 * THE WILD TERRAIN — the 600 m heightmap as land you can stand on, and land
 * beyond it running on into the fog.
 *
 * - The map is cut into CHUNKS (100 m squares) so the camera culls what it
 *   does not see and a pick only walks the few chunks its ray crosses. A chunk
 *   near the walkable heart is meshed at the data's own 1 m; the rest at 2 m.
 *   Where the two meet, every chunk's SKIRT (a 2 m curtain hung from its rim)
 *   closes the T-junction cracks. Normals come from the data at 1 m whatever
 *   the mesh step, so a 2 m chunk is lit exactly like its 1 m neighbour.
 * - The FAR RING carries the land from the map's edge out to the horizon: its
 *   inner rim takes the map's own heights vertex for vertex (no seam), and it
 *   rolls on beyond — the edge's own level, with hills of the map's own
 *   relief growing in as it goes, held under the sea where the edge is sea.
 *   No edge, no dirt ring: the fog takes it.
 * - `heightAt` is THE ground: inside the map the data (bilinear), outside the
 *   far ring's function. The water surface is never part of it.
 */

export interface TerrainFrame {
  /** Local x, z of sample (0, 0). */
  ox: number;
  oz: number;
  /** Metres per sample. */
  cell: number;
}

const CHUNK = 100; // metres
const SKIRT = 2.5; // metres
const FAR_R = 3200; // metres from the centre

export class WildTerrain {
  readonly W: number;
  readonly H: number;
  /** Map bounds, local metres. */
  readonly x0: number;
  readonly z0: number;
  readonly x1: number;
  readonly z1: number;
  /** Stats of the map's land, for the far ring's hills. */
  readonly relief: number;
  private seaLevel: number | null;

  /** The regional fall beyond the map (wild_layout.far.grad, m/m in x and z). */
  private readonly grad: [number, number];
  /** (R6) The rivers' far reaches: each a polyline from the map's edge out, its levels, its half-width, its box. */
  private farRiv: { a: XZ[]; lv: number[]; half: number; bb: [number, number, number, number]; sb: Float64Array; cb: Float64Array }[] = [];
  /** (R6) The far ring's grid as meshed (its lines and each vertex's drawn height), for what lies ON it. */
  private ring: { xs: number[]; zs: number[]; ys: Float32Array } | null = null;

  constructor(
    readonly hf: Heightfield,
    readonly frame: TerrainFrame,
    seaLevel: number | null,
    grad: [number, number] | null = null,
  ) {
    this.grad = grad && Number.isFinite(grad[0]) && Number.isFinite(grad[1]) ? grad : [0, 0];
    this.W = hf.width;
    this.H = hf.height;
    this.x0 = frame.ox;
    this.z0 = frame.oz;
    this.x1 = frame.ox + (hf.width - 1) * frame.cell;
    this.z1 = frame.oz + (hf.height - 1) * frame.cell;
    this.seaLevel = seaLevel;
    // relief: the spread of the land's heights (a robust std-dev)
    let n = 0;
    let s = 0;
    let s2 = 0;
    const d = hf.data;
    for (let i = 0; i < d.length; i += 37) {
      const h = d[i];
      if (seaLevel !== null && h < seaLevel) continue;
      n++;
      s += h;
      s2 += h * h;
    }
    const mean = n ? s / n : 0;
    this.relief = n ? Math.sqrt(Math.max(0, s2 / n - mean * mean)) : 4;
  }

  /** True when (x, z) lies on the map's own data. */
  onMap(x: number, z: number): boolean {
    return x >= this.x0 && x <= this.x1 && z >= this.z0 && z <= this.z1;
  }

  /** Bilinear map height at local (x, z), clamped to the map. */
  mapHeight(x: number, z: number): number {
    const f = this.frame;
    return this.hf.sample((x - f.ox) / f.cell, (z - f.oz) / f.cell);
  }

  /** THE ground height, anywhere. */
  heightAt(x: number, z: number): number {
    if (this.onMap(x, z)) return this.mapHeight(x, z);
    return this.farHeight(x, z);
  }

  /** Surface normal (unit) at (x, z) from central differences at 1 m. */
  normalAt(x: number, z: number, step = 1): [number, number, number] {
    const hx = this.heightAt(x + step, z) - this.heightAt(x - step, z);
    const hz = this.heightAt(x, z + step) - this.heightAt(x, z - step);
    const nx = -hx;
    const ny = 2 * step;
    const nz = -hz;
    const l = Math.hypot(nx, ny, nz) || 1;
    return [nx / l, ny / l, nz / l];
  }

  /**
   * The far ring's land: the map edge's level, hills of the map's own relief
   * growing in with distance, never rising out of a sea it began under.
   */
  farHeight(x: number, z: number): number {
    const cx = Math.min(this.x1, Math.max(this.x0, x));
    const cz = Math.min(this.z1, Math.max(this.z0, z));
    const edge = this.mapHeight(cx, cz);
    const e = Math.hypot(x - cx, z - cz);
    const k = Math.min(1, e / 380);
    const grow = k * k * (3 - 2 * k);
    const amp = Math.min(60, 6 + this.relief * 1.6) * (0.6 + 0.4 * Math.min(1, e / 1500));
    let hills = 0;
    let a = 1;
    let f = 1 / 420;
    for (let o = 0; o < 4; o++) {
      hills += a * (vnoise(x * f, z * f, 911 + o * 17) - 0.5);
      a *= 0.5;
      f *= 2.03;
    }
    // the region's own fall carries on past the edge (the server's far.grad)
    const fall = this.grad[0] * (x - cx) + this.grad[1] * (z - cz);
    let h = edge + fall + hills * 2 * amp * grow;
    // (R6) a river's far reach runs in its own valley: a channel in a floor just over its water, the hills
    // drawn back from it; never a dip under the water it carries (the water would hang in the air)
    const rv = this.farRiv.length ? this.riverAt(x, z, e) : null;
    if (rv) h += (rv.tgt - h) * rv.k;
    const sea = this.seaLevel;
    if (sea !== null) {
      if (edge < sea) h = Math.min(h, sea - 2 - e * 0.02);
      else h = Math.max(h, sea + 1.5 * grow);
    }
    return h;
  }

  /**
   * (PLAN_CT2 R6) CARRY THE RIVERS ON TO THE HORIZON. A river that leaves the map (an end within 15 m of its
   * edge) runs on out across the far ring on its own bearing, wandering a little as it goes, to the ring's rim:
   * down the region's fall where it runs downstream (never uphill), up it the other way. Its far reaches carve
   * the ring's land (farHeight) - so call this BEFORE the ring is built - and come back as the whole line for
   * the water to be drawn on. A mouth into the sea runs no further (the sea takes it).
   */
  carryRivers(rivers: readonly WildWater[]): Map<WildWater, FarRiver> {
    const out = new Map<WildWater, FarRiver>();
    const cx = (this.x0 + this.x1) / 2;
    const cz = (this.z0 + this.z1) / 2;
    const rim = FAR_R - 60;
    for (const w of rivers) {
      const line = w.line;
      if (w.kind !== 'river' || !line || line.length < 2 || !w.width || w.local) continue; // (an estate's cut or race ends where it ends)
      const n = line.length;
      const half = w.width / 2;
      const lv = w.levels && w.levels.length === n ? w.levels : line.map(() => w.level);
      // which end is downstream: the lower one; level ends, the flow's; else the line runs with the flow
      let downLast = true;
      if (Math.abs(lv[0] - lv[n - 1]) > 0.05) downLast = lv[n - 1] < lv[0];
      else if (w.flow) downLast = (line[n - 1][0] - line[0][0]) * w.flow[0] + (line[n - 1][1] - line[0][1]) * w.flow[1] >= 0;
      const reach = (last: boolean): { pts: XZ[]; lvs: number[] } => {
        const pts: XZ[] = [];
        const lvs: number[] = [];
        const p = last ? line[n - 1] : line[0];
        const l0 = last ? lv[n - 1] : lv[0];
        const toEdge = [p[0] - this.x0, this.x1 - p[0], p[1] - this.z0, this.z1 - p[1]];
        const m = Math.min(...toEdge);
        // (a wide river's line stops short of the edge by its rounded end: R8's 120 m river ended ~60 m in)
        if (m > half + 25) return { pts, lvs };
        if (this.seaLevel !== null && (l0 <= this.seaLevel + 0.3 || this.mapHeight(p[0], p[1]) < this.seaLevel)) return { pts, lvs };
        // its bearing over its last ~40 m, turned out of the map if it ran along the edge
        let q = p;
        for (let k = 1; k < n; k++) {
          q = line[last ? n - 1 - k : k];
          if (Math.hypot(p[0] - q[0], p[1] - q[1]) >= 40) break;
        }
        let dx = p[0] - q[0];
        let dz = p[1] - q[1];
        const dl = Math.hypot(dx, dz) || 1;
        dx /= dl;
        dz /= dl;
        const e = toEdge.indexOf(m);
        const [nx, nz] = e === 0 ? [-1, 0] : e === 1 ? [1, 0] : e === 2 ? [0, -1] : [0, 1];
        const dn = dx * nx + dz * nz;
        if (dn < 0.5) {
          dx += nx * (0.5 - dn) * 2;
          dz += nz * (0.5 - dn) * 2;
          const l = Math.hypot(dx, dz) || 1;
          dx /= l;
          dz /= l;
        }
        const ang0 = Math.atan2(dz, dx);
        const seed = Math.round(p[0] * 7 + p[1] * 13) % 1000;
        const down = last === downLast;
        let [x, z] = p;
        let s = 0;
        let st = 6;
        let left = false;
        while (Math.max(Math.abs(x - cx), Math.abs(z - cz)) < rim && pts.length < 400) {
          st = Math.min(60, st * 1.1);
          // a slow wander of up to ~0.6 rad either side, none at the edge (the bearing meets the map's own)
          const k = Math.min(1, s / 200);
          const ang = ang0 + (vnoise(s / 520, seed, 41) - 0.5) * 1.2 * k * k * (3 - 2 * k);
          x += Math.cos(ang) * st;
          z += Math.sin(ang) * st;
          s += st;
          // the stretch from the line's end to the edge is the map's own; once out, it never comes back in
          const on = this.onMap(x, z);
          if (on && left) break;
          left ||= !on;
          const fall = this.grad[0] * (x - p[0]) + this.grad[1] * (z - p[1]);
          let l = l0 + (down ? Math.min(0, fall) - 0.0004 * s : Math.max(0, fall) + 0.0004 * s);
          if (this.seaLevel !== null) l = Math.max(l, this.seaLevel + 0.2);
          pts.push([x, z]);
          lvs.push(l);
        }
        // the map's own stretch past the line's end is carved as the far one is: the river's rounded end (the
        // server's carve) would stand as a dam at the edge
        if (pts.length) this.carveMapReach([p, ...pts], [l0, ...lvs], half);
        return { pts, lvs };
      };
      const a = reach(false);
      const b = reach(true);
      if (!a.pts.length && !b.pts.length) continue;
      for (const [r, p, l0] of [[a, line[0], lv[0]], [b, line[n - 1], lv[n - 1]]] as const) {
        if (!r.pts.length) continue;
        const pts: XZ[] = [p, ...r.pts];
        const xs = pts.map((v) => v[0]);
        const zs = pts.map((v) => v[1]);
        // each segment's own box, so a point far from most of a 3 km reach tests only the few it might be near
        const sb = new Float64Array((pts.length - 1) * 4);
        for (let i = 0; i + 1 < pts.length; i++) {
          sb.set([Math.min(xs[i], xs[i + 1]), Math.min(zs[i], zs[i + 1]), Math.max(xs[i], xs[i + 1]), Math.max(zs[i], zs[i + 1])], i * 4);
        }
        // and every 8 segments' box (the AO's rays and the ring ask ~3 M times: most are far from all but one run)
        const nc = Math.ceil((pts.length - 1) / 8);
        const cb = new Float64Array(nc * 4);
        for (let c = 0; c < nc; c++) {
          const seg = pts.slice(c * 8, Math.min(pts.length, c * 8 + 9));
          cb.set([Math.min(...seg.map((v) => v[0])), Math.min(...seg.map((v) => v[1])), Math.max(...seg.map((v) => v[0])), Math.max(...seg.map((v) => v[1]))], c * 4);
        }
        this.farRiv.push({ a: pts, lv: [l0, ...r.lvs], half: w.width / 2, bb: [Math.min(...xs), Math.min(...zs), Math.max(...xs), Math.max(...zs)], sb, cb });
      }
      out.set(w, {
        line: [...a.pts.slice().reverse(), ...line, ...b.pts],
        levels: [...a.lvs.slice().reverse(), ...lv, ...b.lvs],
      });
    }
    return out;
  }

  /** (R6) Lower the map's own samples along a river's reach from its line's end out past the edge (riverAt's
   *  profile at the rim; only ever lowered). */
  private carveMapReach(a: XZ[], lv: number[], half: number): void {
    let k = 1;
    while (k < a.length && this.onMap(a[k][0], a[k][1])) k++;
    if (k >= a.length) return;
    const seg = a.slice(0, k + 1);
    const F = half + 8;
    const reach = F + 30;
    const f = this.frame;
    const xs = seg.map((v) => v[0]);
    const zs = seg.map((v) => v[1]);
    const i0 = Math.max(0, Math.floor((Math.min(...xs) - reach - f.ox) / f.cell));
    const i1 = Math.min(this.W - 1, Math.ceil((Math.max(...xs) + reach - f.ox) / f.cell));
    const j0 = Math.max(0, Math.floor((Math.min(...zs) - reach - f.oz) / f.cell));
    const j1 = Math.min(this.H - 1, Math.ceil((Math.max(...zs) + reach - f.oz) / f.cell));
    const d = this.hf.data;
    for (let j = j0; j <= j1; j++) {
      for (let i = i0; i <= i1; i++) {
        const x = f.ox + i * f.cell;
        const z = f.oz + j * f.cell;
        let best = reach;
        let lvl = 0;
        for (let q = 0; q + 1 < seg.length; q++) {
          const [ax, az] = seg[q];
          const ex = seg[q + 1][0] - ax;
          const ez = seg[q + 1][1] - az;
          const l2 = ex * ex + ez * ez;
          let t = l2 > 1e-9 ? ((x - ax) * ex + (z - az) * ez) / l2 : 0;
          t = t < 0 ? 0 : t > 1 ? 1 : t;
          const di = Math.hypot(x - ax - ex * t, z - az - ez * t);
          if (di < best) {
            best = di;
            lvl = lv[q] + (lv[q + 1] - lv[q]) * t;
          }
        }
        if (best >= reach) continue;
        const u = best / half;
        const tgt = best < half ? lvl + 0.35 - 1.6 * (1 - u * u) : lvl + 0.35;
        const sv = Math.min(1, Math.max(0, (best - 0.6 * F) / (reach - 0.6 * F)));
        const w = 1 - sv * sv * (3 - 2 * sv);
        const h = d[j * this.W + i];
        if (tgt < h) d[j * this.W + i] = h + (tgt - h) * w;
      }
    }
  }

  /** (R6) The strongest far river's pull at (x, z), `e` metres off the map: the ground it wants and how hard. */
  private riverAt(x: number, z: number, e: number): { tgt: number; k: number } | null {
    const ke = Math.min(1, e / 24);
    const we = ke * ke * (3 - 2 * ke); // the map's own channel at the rim, the far one by 24 m out
    if (we <= 0) return null;
    let best: { tgt: number; k: number } | null = null;
    for (const r of this.farRiv) {
      // a floodplain that widens as the ring's cells do, so a cell's corners on either side lie in it
      const F = r.half + 8 + Math.min(320, 0.3 * e);
      const reach = F + 30;
      if (x < r.bb[0] - reach || x > r.bb[2] + reach || z < r.bb[1] - reach || z > r.bb[3] + reach) continue;
      let d = reach;
      let lvl = 0;
      for (let i = 0; i + 1 < r.a.length; i++) {
        if ((i & 7) === 0) {
          const c = i >> 1;
          if (x < r.cb[c] - d || z < r.cb[c + 1] - d || x > r.cb[c + 2] + d || z > r.cb[c + 3] + d) {
            i += 7;
            continue;
          }
        }
        const j = i * 4;
        if (x < r.sb[j] - d || z < r.sb[j + 1] - d || x > r.sb[j + 2] + d || z > r.sb[j + 3] + d) continue;
        const [ax, az] = r.a[i];
        const ex = r.a[i + 1][0] - ax;
        const ez = r.a[i + 1][1] - az;
        const l2 = ex * ex + ez * ez;
        let t = l2 > 1e-9 ? ((x - ax) * ex + (z - az) * ez) / l2 : 0;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        const di = Math.hypot(x - ax - ex * t, z - az - ez * t);
        if (di < d) {
          d = di;
          lvl = r.lv[i] + (r.lv[i + 1] - r.lv[i]) * t;
        }
      }
      if (d >= reach) continue;
      const u = d / r.half;
      const tgt = d < r.half ? lvl + 0.35 - 1.6 * (1 - u * u) : lvl + 0.35;
      const sv = Math.min(1, Math.max(0, (d - 0.6 * F) / (reach - 0.6 * F)));
      const k = (1 - sv * sv * (3 - 2 * sv)) * we;
      if (!best || k > best.k) best = { tgt, k };
    }
    return best;
  }

  /** (R6) The ground as DRAWN at (x, z): the map's own on the map, else the far ring's mesh between its vertices
   *  (its cells grow to 260 m, so the land a far river's water lies on is the mesh's, not farHeight's). */
  surfaceAt(x: number, z: number): number {
    const R = this.ring;
    if (!R || this.onMap(x, z)) return this.heightAt(x, z);
    const find = (v: number[], t: number): number => {
      let lo = 0;
      let hi = v.length - 1;
      if (t < v[lo] || t > v[hi]) return -1;
      while (hi - lo > 1) {
        const mid = (lo + hi) >> 1;
        if (v[mid] <= t) lo = mid;
        else hi = mid;
      }
      return lo;
    };
    const a = find(R.xs, x);
    const b = find(R.zs, z);
    if (a < 0 || b < 0) return this.heightAt(x, z);
    const NX = R.xs.length;
    const q = R.ys[b * NX + a];
    const r = R.ys[b * NX + a + 1];
    const s = R.ys[(b + 1) * NX + a];
    const t = R.ys[(b + 1) * NX + a + 1];
    if (!(Number.isFinite(q) && Number.isFinite(r) && Number.isFinite(s) && Number.isFinite(t))) return this.heightAt(x, z);
    const u = (x - R.xs[a]) / (R.xs[a + 1] - R.xs[a]);
    const w = (z - R.zs[b]) / (R.zs[b + 1] - R.zs[b]);
    // the mesh's own split: (q, r, s) and (r, t, s)
    return u + w <= 1 ? q + (r - q) * u + (s - q) * w : t + (s - t) * (1 - u) + (r - t) * (1 - w);
  }

  // -------------------------------------------------------------------------
  // Meshes
  // -------------------------------------------------------------------------

  /**
   * The map as chunks. `fineRadius`: chunks whose nearest point lies within
   * this many metres of `centre` are meshed at the data's 1 m; others at
   * `coarse` samples (2; the low tier 4). `square`: the distance is measured
   * square (a castle's square at 1 m, nothing past it: the low tier).
   */
  buildChunks(scene: Scene, centre: [number, number], fineRadius: number, coarse = 2, square = false): Mesh[] {
    return this.chunkRects().map((k) => {
      const qx = Math.min(k.bx, Math.max(k.ax, centre[0]));
      const qz = Math.min(k.bz, Math.max(k.az, centre[1]));
      const dq = square ? Math.max(Math.abs(qx - centre[0]), Math.abs(qz - centre[1])) : Math.hypot(qx - centre[0], qz - centre[1]);
      return this.chunkMesh(scene, k.name, k.i0, k.i1, k.j0, k.j1, dq <= fineRadius ? 1 : coarse);
    });
  }

  /** The chunks' bounds: sample indices (shared edges) and metres. */
  private chunkRects(size = CHUNK): { name: string; i0: number; i1: number; j0: number; j1: number; ax: number; bx: number; az: number; bz: number }[] {
    const f = this.frame;
    const nx = Math.max(1, Math.round((this.x1 - this.x0) / size));
    const nz = Math.max(1, Math.round((this.z1 - this.z0) / size));
    const out = [];
    for (let cz = 0; cz < nz; cz++) {
      for (let cx = 0; cx < nx; cx++) {
        const i0 = Math.round((cx / nx) * (this.W - 1));
        const i1 = Math.round(((cx + 1) / nx) * (this.W - 1));
        const j0 = Math.round((cz / nz) * (this.H - 1));
        const j1 = Math.round(((cz + 1) / nz) * (this.H - 1));
        out.push({ name: `wild:ground:${cx}_${cz}`, i0, i1, j0, j1, ax: f.ox + i0 * f.cell, bx: f.ox + i1 * f.cell, az: f.oz + j0 * f.cell, bz: f.oz + j1 * f.cell });
      }
    }
    return out;
  }

  /**
   * (PLAN_WILD D2 W11/W12, PLAN_CT2 T5b) A big map's chunks meshed by CAMERA distance (3D, to the chunk's nearest
   * point at its middle height): 1 m within `near`, 2 m within `mid`, 4 m beyond; a chunk `fine` names (a river's
   * bank: its waterline saw-tooths at 2 m) a step finer. Built about `eye`; `update` re-meshes, in place (each mesh
   * keeps its material, shadows and pick), the chunks the camera has moved across a limit for (15 m hysteresis
   * outward), nearest first, ~2 ms a call.
   */
  buildLodChunks(scene: Scene, eye: [number, number, number], near: number, mid: number, fine: (ax: number, az: number, bx: number, bz: number) => boolean):
    { meshes: Mesh[]; update(x: number, y: number, z: number): void } {
    // (150 m chunks: a 1.5 km map in 100, not 225 draw calls; re-meshing one at 1 m stays a few ms)
    const ks = this.chunkRects(150).map((k) => ({ ...k, y: this.mapHeight((k.ax + k.bx) / 2, (k.az + k.bz) / 2), fine: fine(k.ax, k.az, k.bx, k.bz), step: 0, d: 0 }));
    const want = (k: (typeof ks)[number], x: number, y: number, z: number): number => {
      k.d = Math.hypot(Math.min(k.bx, Math.max(k.ax, x)) - x, Math.min(k.bz, Math.max(k.az, z)) - z, k.y - y);
      const of = (slack: number) => {
        const s = k.d <= near + slack ? 1 : k.d <= mid + slack ? 2 : 4;
        return k.fine ? Math.max(1, s / 2) : s;
      };
      const s = of(0);
      // (coarsening waits 15 m past the limit: a camera resting on it never flips a chunk back and forth)
      return s > k.step && k.step > 0 && of(15) <= k.step ? k.step : s;
    };
    const meshes = ks.map((k) => {
      k.step = want(k, ...eye);
      return this.chunkMesh(scene, k.name, k.i0, k.i1, k.j0, k.j1, k.step);
    });
    return {
      meshes,
      update: (x, y, z) => {
        const todo = ks.map((k, i) => ({ k, i, s: want(k, x, y, z) })).filter((t) => t.s !== t.k.step).sort((a, b) => a.k.d - b.k.d);
        const t0 = performance.now();
        for (const t of todo) {
          if (performance.now() - t0 > 2) break;
          t.k.step = t.s;
          this.chunkMesh(scene, t.k.name, t.k.i0, t.k.i1, t.k.j0, t.k.j1, t.s, meshes[t.i]);
        }
      },
    };
  }

  private chunkMesh(scene: Scene, name: string, i0: number, i1: number, j0: number, j1: number, step: number, into?: Mesh): Mesh {
    const f = this.frame;
    const cols: number[] = [];
    for (let i = i0; i < i1; i += step) cols.push(i);
    cols.push(i1);
    const rows: number[] = [];
    for (let j = j0; j < j1; j += step) rows.push(j);
    rows.push(j1);
    const vx = cols.length;
    const vz = rows.length;
    const nGrid = vx * vz;
    // skirt: one extra vertex under every rim vertex
    const rim: number[] = [];
    for (let a = 0; a < vx; a++) rim.push(a); // top row (z = j0)
    for (let b = 1; b < vz; b++) rim.push(b * vx + (vx - 1)); // right col
    for (let a = vx - 2; a >= 0; a--) rim.push((vz - 1) * vx + a); // bottom row
    for (let b = vz - 2; b >= 1; b--) rim.push(b * vx); // left col
    const nVert = nGrid + rim.length;
    const pos = new Float32Array(nVert * 3);
    const nrm = new Float32Array(nVert * 3);
    const d = this.hf.data;
    const W = this.W;
    const at = (i: number, j: number) => d[Math.min(this.H - 1, Math.max(0, j)) * W + Math.min(W - 1, Math.max(0, i))];
    let p = 0;
    for (let b = 0; b < vz; b++) {
      const j = rows[b];
      for (let a = 0; a < vx; a++) {
        const i = cols[a];
        pos[p] = f.ox + i * f.cell;
        pos[p + 1] = at(i, j);
        pos[p + 2] = f.oz + j * f.cell;
        const hx = at(i + 1, j) - at(i - 1, j);
        const hz = at(i, j + 1) - at(i, j - 1);
        const l = Math.hypot(hx, 2 * f.cell, hz) || 1;
        nrm[p] = -hx / l;
        nrm[p + 1] = (2 * f.cell) / l;
        nrm[p + 2] = -hz / l;
        p += 3;
      }
    }
    for (let k = 0; k < rim.length; k++) {
      const s = rim[k] * 3;
      pos[p] = pos[s];
      pos[p + 1] = pos[s + 1] - SKIRT;
      pos[p + 2] = pos[s + 2];
      nrm[p] = nrm[s];
      nrm[p + 1] = nrm[s + 1];
      nrm[p + 2] = nrm[s + 2];
      p += 3;
    }
    const idx: number[] = [];
    // Babylon is left-handed: clockwise from +y is the front face (see
    // Heightfield.buildTerrainMesh, whose order this repeats).
    for (let b = 0; b + 1 < vz; b++) {
      for (let a = 0; a + 1 < vx; a++) {
        const q = b * vx + a;
        const r = q + 1;
        const s = q + vx;
        const t = s + 1;
        idx.push(q, r, s, r, t, s);
      }
    }
    // skirt quads: rim vertex k, k+1 and their hanging copies. Both windings —
    // a skirt is seen from whichever side the crack shows it.
    for (let k = 0; k < rim.length; k++) {
      const k2 = (k + 1) % rim.length;
      const a = rim[k];
      const b2 = rim[k2];
      const a2 = nGrid + k;
      const bb = nGrid + k2;
      idx.push(a, b2, a2, b2, bb, a2);
      idx.push(a, a2, b2, b2, a2, bb);
    }
    const vd = new VertexData();
    vd.positions = pos;
    vd.normals = nrm;
    vd.indices = nVert > 65535 ? new Uint32Array(idx) : idx;
    // (a LOD re-mesh: the mesh's buffers replaced, everything else it carries kept)
    if (into) {
      vd.applyToMesh(into);
      return into;
    }
    const m = new Mesh(name, scene);
    vd.applyToMesh(m);
    m.isPickable = true;
    m.metadata = { ...(m.metadata ?? {}), isGround: true };
    m.freezeWorldMatrix();
    return m;
  }

  /**
   * The far ring: a grid whose inner lines are the map's own sample lines at
   * `step` samples (2; the low tier 4: the shared rim matches the edge chunks vertex for vertex) and
   * whose outer lines spread geometrically to FAR_R. Cells inside the map are
   * skipped. `cap`: the outer lines' widest spacing (260 m; the low tier 400).
   */
  buildFarRing(...args: Parameters<WildTerrain['buildFarRingSteps']>): Mesh {
    const steps = this.buildFarRingSteps(...args);
    for (;;) {
      const r = steps.next();
      if (r.done) return r.value;
    }
  }

  /** buildFarRing a band of rows at a time (12-02): a town's backdrop round a house (castleBackdrop, through
   *  buildWildSceneSteps) spreads it over frames. buildFarRing drains it at once: the same ring, only when. */
  *buildFarRingSteps(
    scene: Scene,
    centre: [number, number],
    attrs?: (x: number, z: number, y: number, outside: number) => { r: number; g: number; b: number; lift: number },
    step = 2,
    cap = 260,
  ): Generator<void, Mesh> {
    const f = this.frame;
    const inner = (lo: number, hi: number, n: number): number[] => {
      const out: number[] = [];
      for (let i = 0; i < n - 1; i += step) out.push(lo + i * f.cell);
      out.push(hi);
      return out;
    };
    const outward = (from: number, dir: 1 | -1, limit: number): number[] => {
      const out: number[] = [];
      let s = 4;
      let x = from;
      while (Math.abs(x - from) < limit) {
        x += dir * s;
        out.push(x);
        s = Math.min(cap, s * 1.22);
      }
      return out;
    };
    const lim = FAR_R;
    const xs = [
      ...outward(this.x0, -1, lim + Math.abs(this.x0 - centre[0])).reverse(),
      ...inner(this.x0, this.x1, this.W),
      ...outward(this.x1, 1, lim - Math.abs(this.x1 - centre[0])),
    ];
    const zs = [
      ...outward(this.z0, -1, lim + Math.abs(this.z0 - centre[1])).reverse(),
      ...inner(this.z0, this.z1, this.H),
      ...outward(this.z1, 1, lim - Math.abs(this.z1 - centre[1])),
    ];
    const NX = xs.length;
    const NZ = zs.length;
    const vid = new Int32Array(NX * NZ).fill(-1);
    const ys = new Float32Array(NX * NZ).fill(NaN);
    const pos: number[] = [];
    const nrm: number[] = [];
    const col: number[] = [];
    const eps = 1e-3;
    const inMap = (x: number, z: number) => x > this.x0 + eps && x < this.x1 - eps && z > this.z0 + eps && z < this.z1 - eps;
    const cellIn = (a: number, b: number) =>
      inMap((xs[a] + xs[a + 1]) / 2, (zs[b] + zs[b + 1]) / 2);
    const idx: number[] = [];
    const vert = (a: number, b: number): number => {
      const k = b * NX + a;
      if (vid[k] >= 0) return vid[k];
      const x = xs[a];
      const z = zs[b];
      let y = this.heightAt(x, z);
      // normal from the ring's own spacing (wider out there, softer light)
      const s = Math.max(2, Math.min(40, Math.hypot(x - centre[0], z - centre[1]) * 0.02));
      const n = this.normalAt(x, z, s);
      const cx = Math.min(this.x1, Math.max(this.x0, x));
      const cz = Math.min(this.z1, Math.max(this.z0, z));
      const outside = Math.hypot(x - cx, z - cz);
      const at = attrs ? attrs(x, z, y, outside) : { r: 0, g: 0, b: 0, lift: 0 };
      // the canopy's lumps: crowns, not a flat lid (R6: none on a far river's floor)
      const rk = at.lift > 0 && this.farRiv.length ? (this.riverAt(x, z, outside)?.k ?? 0) : 0;
      if (at.lift > 0) y += at.lift * (1 - rk) * (0.8 + 0.4 * vnoise(x / 9, z / 9, 77));
      ys[k] = y;
      vid[k] = pos.length / 3;
      pos.push(x, y, z);
      nrm.push(n[0], n[1], n[2]);
      col.push(at.r, at.g, at.b, 1);
      return vid[k];
    };
    for (let b = 0; b + 1 < NZ; b++) {
      if (b && !(b & 31)) yield;
      for (let a = 0; a + 1 < NX; a++) {
        if (cellIn(a, b)) continue;
        const q = vert(a, b);
        const r = vert(a + 1, b);
        const s = vert(a, b + 1);
        const t = vert(a + 1, b + 1);
        idx.push(q, r, s, r, t, s);
      }
    }
    yield;
    this.ring = { xs, zs, ys };
    const m = new Mesh('wild:farRing', scene);
    const vd = new VertexData();
    vd.positions = pos;
    vd.normals = nrm;
    vd.colors = col;
    vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
    vd.applyToMesh(m);
    m.isPickable = false;
    m.freezeWorldMatrix();
    return m;
  }

  /**
   * The heights as a half-float texture over the map (R = height; G, B, A as
   * the caller fills them: `extra` is RGB-interleaved per sample, or null).
   * Filterable on both engines; the cover's vertex stage and the water's
   * fragment stage read the ground from it.
   */
  heightTexture(scene: Scene, extra: Float32Array | null): RawTexture {
    const n = this.W * this.H;
    const data = new Uint16Array(n * 4);
    const d = this.hf.data;
    for (let i = 0; i < n; i++) {
      data[i * 4] = toHalf(d[i]);
      data[i * 4 + 1] = toHalf(extra ? extra[i * 3] : 0);
      data[i * 4 + 2] = toHalf(extra ? extra[i * 3 + 1] : 0);
      data[i * 4 + 3] = toHalf(extra ? extra[i * 3 + 2] : 0);
    }
    const tex = new RawTexture(
      data,
      this.W,
      this.H,
      Constants.TEXTUREFORMAT_RGBA,
      scene,
      false,
      false,
      Texture.BILINEAR_SAMPLINGMODE,
      Constants.TEXTURETYPE_HALF_FLOAT,
    );
    tex.name = 'tex:wild:height';
    tex.wrapU = Texture.CLAMP_ADDRESSMODE;
    tex.wrapV = Texture.CLAMP_ADDRESSMODE;
    return tex;
  }

  /** The map's rect for shader lookups: [x0, z0, 1/spanX, 1/spanZ] — the
   *  texel CENTRES of the first and last samples map to 0..1 exactly. */
  texRect(): [number, number, number, number] {
    const f = this.frame;
    const sx = this.W * f.cell;
    const sz = this.H * f.cell;
    return [f.ox - f.cell * 0.5, f.oz - f.cell * 0.5, 1 / sx, 1 / sz];
  }
}

/** Smooth 2D value noise, 0..1, one lattice cell per unit (not periodic). */
export function vnoise(x: number, y: number, seed: number): number {
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  let fx = x - x0;
  let fy = y - y0;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const a = hash2(x0, y0, seed);
  const b = hash2(x0 + 1, y0, seed);
  const c = hash2(x0, y0 + 1, seed);
  const e = hash2(x0 + 1, y0 + 1, seed);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + e) * fx * fy;
}

/** Fractal value noise, ~0..1. */
export function fbm2(x: number, y: number, seed: number, oct = 4): number {
  let s = 0;
  let a = 0.5;
  let n = 0;
  let f = 1;
  for (let o = 0; o < oct; o++) {
    s += vnoise(x * f, y * f, seed + o * 31) * a;
    n += a;
    a *= 0.5;
    f *= 2.07;
  }
  return s / n;
}

const f32 = new Float32Array(1);
const u32 = new Uint32Array(f32.buffer);
/** float32 -> IEEE half (round to nearest), as raw bits. */
export function toHalf(v: number): number {
  f32[0] = v;
  const x = u32[0];
  const sign = (x >>> 16) & 0x8000;
  let e = ((x >>> 23) & 0xff) - 127 + 15;
  let m = x & 0x7fffff;
  if (e <= 0) {
    if (e < -10) return sign;
    m = (m | 0x800000) >>> (1 - e);
    return sign | ((m + 0x1000) >>> 13);
  }
  if (e >= 31) return sign | 0x7c00;
  m += 0x1000;
  if (m & 0x800000) {
    m = 0;
    e++;
    if (e >= 31) return sign | 0x7c00;
  }
  return sign | (e << 10) | (m >>> 13);
}
