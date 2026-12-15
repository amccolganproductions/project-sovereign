import type { Mesh, Scene, StandardMaterial } from '@babylonjs/core';
import { Matrix, Quaternion, Vector3, VertexData } from '@babylonjs/core';
import { Mesh as BMesh } from '@babylonjs/core';
import { frontWinding } from '../../render/settlementMeshes';
import { createRock, type RockShape } from '../../render/triplanarRock';
import { settlementKit } from '../../render/settlementKit';
import type { WildLayout, WildPath, WildRock, WildWater, XZ } from './layout';
import { lineDist, rngOf, smooth01 } from './layout';
import type { SprayEmitter } from './spray';
import { buildStacks } from './stacks';
import type { WildTerrain } from './terrain';
import { fbm2 } from './terrain';

/**
 * ROCKS AND THE CLIFF.
 *
 * - Each rock of the layout is a group: a boulder or a block with a few
 *   lesser stones about it, or — big enough (r >= 3) — a TOR, bedded slabs
 *   stacked and weathered, the hills' crown. Faceted, triplanar stone
 *   (render/triplanarRock.ts), sunk into the ground, casting shadows.
 * - The cliff: the heightmap draws a cliff as a curtain of near-vertical
 *   1 m triangles — three vertices down a 60 m drop. So the face is rebuilt
 *   as its own mesh: along the cliff-top line, every 1.5 m, the heightmap's
 *   own profile is followed down from the edge to the sea, resampled every
 *   1.3 m of height, and pushed OUT (never in) by the stone's bedding — ledges,
 *   overhangs, buttresses — so the face has real relief, self-shadows at dusk,
 *   and stands just proud of the terrain it replaces. Its foot is littered
 *   with fallen blocks (talus) half in the sea.
 * - THE HIGH GROUND (S2): the crag bands the heightmap draws on a mountain
 *   are broken into blocks (the place's stone, sunk into the face so only
 *   their weathered fronts stand out), and the scree aprons below them are
 *   strewn with talus — the stones that came down, bigger toward the foot.
 *   A mine's spoil heaps are wild/highground.ts's.
 * - A cove's path down the cliff (S1 leftover): the face is NOTCHED where the
 *   server cut the ledge, so the ledge and its path bed show through.
 */

/** What buildRocks needs of the high ground (S2); all optional. */
export interface RockOpts {
  /** 1 a mountain or pass, 0.45 the foothills, 0 the lowland. */
  high?: number;
  /** The scree apron at (x, z), 0..1 (groundField E.G). */
  apronAt?: (x: number, z: number) => number;
  /** The paths cut into the cliff (a cove's), whose ledge the face is notched for. */
  cliffPaths?: WildPath[];
}

export interface WildRocks {
  meshes: Mesh[];
  casters: Mesh[];
  /** The boulders standing in the sea at the cliff's foot (the surf works round them). */
  foot: { x: number; z: number; r: number }[];
  /** Where the sea breaks white on rock (the cliff's foot, the stacks, a shelf's seaward lip). */
  spray: SprayEmitter[];
  dispose(): void;
}

const SHAPES: { shape: RockShape; seed: number }[] = [
  { shape: 'boulder', seed: 3 },
  { shape: 'boulder', seed: 11 },
  { shape: 'slab', seed: 5 },
  { shape: 'block', seed: 7 },
];

export function buildRocks(scene: Scene, L: WildLayout, terrain: WildTerrain, mat: StandardMaterial, stackMat?: StandardMaterial, opts: RockOpts = {}): WildRocks {
  const srcs = SHAPES.map((s, i) => {
    const m = createRock(scene, `wild:rock:${s.shape}${i}`, s.shape, s.seed);
    m.material = mat;
    m.isPickable = false;
    m.receiveShadows = true;
    return { mesh: m, mats: [] as number[] };
  });
  const put = (k: number, x: number, z: number, sx: number, sy: number, sz: number, yaw: number, tilt: number, sink: number, r: () => number) => {
    const y = Math.min(terrain.heightAt(x, z), terrain.heightAt(x + sx * 0.3, z), terrain.heightAt(x - sx * 0.3, z), terrain.heightAt(x, z + sz * 0.3), terrain.heightAt(x, z - sz * 0.3));
    const ta = r() * Math.PI * 2;
    const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), tilt).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
    const m = Matrix.Compose(new Vector3(sx, sy, sz), q, new Vector3(x, y - sink * sy, z));
    m.copyToArray(srcs[k].mats, srcs[k].mats.length);
  };
  let n = 0;
  const foot: { x: number; z: number; r: number }[] = [];
  const spray: SprayEmitter[] = [];
  const own: Mesh[] = [];
  const guano: Mesh[] = [];
  const stackRocks: WildRock[] = [];
  const sea = L.sea_level;
  const rivers = L.water.filter((w) => w.kind === 'river' && w.line && w.line.length > 1 && w.width);
  for (const rk of L.rocks) {
    const r = rngOf(5101 + n++ * 31);
    const kind = rk.kind ?? 'outcrop';
    // a mine's spoil heap is not a rock: wild/highground.ts builds it
    if (kind === 'spoil') continue;
    if (kind === 'stack') {
      // A SEA STACK: built with the place's other stacks as one mesh (stacks.ts)
      stackRocks.push(rk);
      continue;
    }
    if (kind === 'shelf') {
      // In a river it is a GRAVEL BAR (a braided river's islands of stones); on
      // the coast a low bedded platform, dark and weedy at the waterline.
      const river = rivers.find((w) => lineDist(rk.x, rk.z, w.line!) <= (w.width ?? 0) / 2 + rk.r + 3);
      if (river) {
        const bar = buildGravelBar(scene, rk, river, terrain, n);
        bar.mesh.material = mat;
        own.push(bar.mesh);
        // cobbles over its back
        const nc = Math.min(260, Math.round(rk.r * rk.r * 2.6));
        for (let i = 0; i < nc; i++) {
          const [px, pz] = bar.sample(r(), r());
          const s = 0.07 + r() * r() * 0.24;
          const y = bar.yAt(px, pz);
          const ta = r() * Math.PI * 2;
          const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.5).multiply(Quaternion.RotationAxis(Vector3.Up(), r() * Math.PI * 2));
          const m = Matrix.Compose(new Vector3(s * 2, s * 1.1, s * 1.6), q, new Vector3(px, y - s * 0.35, pz));
          const sk = srcs[r() < 0.5 ? 0 : 1];
          m.copyToArray(sk.mats, sk.mats.length);
        }
        continue;
      }
      const sh = buildShelf(scene, rk, sea, terrain, n);
      sh.mesh.material = mat;
      own.push(sh.mesh);
      // the sea slops over a shelf's seaward lip: a burst at one or two points of it, low
      if (sea !== null) {
        const step = Math.max(1, Math.ceil(sh.lips.length / 2));
        for (let i = 0; i < sh.lips.length; i += step) spray.push({ x: sh.lips[i][0], z: sh.lips[i][1], y: sea, r: Math.min(5, rk.r * 0.4), weight: 0.45 });
      }
      continue;
    }
    if (kind === 'talus') {
      // fallen blocks in a spill, the biggest at the foot
      const k = 4 + Math.floor(r() * 5);
      for (let i = 0; i < k; i++) {
        const a = r() * Math.PI * 2;
        const d = rk.r * Math.sqrt(r()) * 0.9;
        const s = Math.max(0.3, rk.r * (0.18 + r() * 0.3));
        put(r() < 0.6 ? 3 : r() < 0.5 ? 0 : 2, rk.x + Math.cos(a) * d, rk.z + Math.sin(a) * d, s * 1.3, Math.min(rk.h * 1.2, s * (0.8 + 0.4 * r())), s, r() * Math.PI, (r() - 0.5) * 0.5, 0.22, r);
      }
      continue;
    }
    if (kind === 'crag') {
      // a broken face: tall blocks shouldered together, taller than wide, slabs fallen at the foot
      const k = 2 + Math.floor(r() * 2);
      const yaw0 = r() * Math.PI;
      for (let i = 0; i < k; i++) {
        const off = (i - (k - 1) / 2) * rk.r * 0.7;
        const x = rk.x + Math.cos(yaw0) * off + (r() - 0.5) * rk.r * 0.3;
        const z = rk.z + Math.sin(yaw0) * off + (r() - 0.5) * rk.r * 0.3;
        const hh = rk.h * (0.7 + 0.45 * r());
        put(3, x, z, rk.r * (0.8 + 0.3 * r()), hh * 1.15, rk.r * (0.7 + 0.3 * r()), yaw0 + (r() - 0.5) * 0.4, (r() - 0.5) * 0.12, 0.12, r);
      }
      const lesser = 3 + Math.floor(r() * 3);
      for (let i = 0; i < lesser; i++) {
        const a = r() * Math.PI * 2;
        const d = rk.r * (1.0 + r() * 0.9);
        const s = rk.r * (0.2 + r() * 0.25);
        put(r() < 0.5 ? 2 : 3, rk.x + Math.cos(a) * d, rk.z + Math.sin(a) * d, s * 1.4, s * 0.8, s, r() * Math.PI, (r() - 0.5) * 0.4, 0.25, r);
      }
      continue;
    }
    // the server's outcrops run to r ~3 m, h ~3 m: the biggest and tallest stand as tors
    // (an older payload has no kind: size decides, as it always did)
    if (kind === 'tor' || (rk.kind === undefined && rk.r >= 2.5 && rk.h >= 2.2)) {
      // a tor: a base block and bedded slabs stacked, each a little off the last
      const courses = 2 + Math.floor(rk.h / 1.6);
      let y0 = 0;
      for (let c = 0; c < courses; c++) {
        const w = rk.r * 2 * (1 - 0.18 * c) * (0.85 + 0.3 * r());
        const t = rk.h / courses;
        const ox = (r() - 0.5) * rk.r * 0.35;
        const oz = (r() - 0.5) * rk.r * 0.35;
        const k = c === 0 ? 3 : 2;
        const yaw = r() * Math.PI;
        const x = rk.x + ox;
        const z = rk.z + oz;
        const g = terrain.heightAt(x, z);
        const ta = r() * Math.PI * 2;
        const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.12).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
        const sy = c === 0 ? t * 1.6 : t * 3.0;
        const m = Matrix.Compose(new Vector3(w, sy, w * (0.75 + 0.3 * r())), q, new Vector3(x, g + y0 - (c === 0 ? 0.35 * sy : 0.12 * sy), z));
        m.copyToArray(srcs[k].mats, srcs[k].mats.length);
        y0 += c === 0 ? sy * 0.55 : sy * 0.42;
      }
      // fallen slabs round its foot
      const lesser = 3 + Math.floor(r() * 4);
      for (let i = 0; i < lesser; i++) {
        const a = r() * Math.PI * 2;
        const d = rk.r * (1.1 + r() * 0.9);
        const s = rk.r * (0.3 + r() * 0.35);
        put(r() < 0.5 ? 2 : 3, rk.x + Math.cos(a) * d, rk.z + Math.sin(a) * d, s * 1.3, s * 0.7, s, r() * Math.PI, (r() - 0.5) * 0.4, 0.25, r);
      }
    } else {
      const k = r() < 0.6 ? (r() < 0.5 ? 0 : 1) : 3;
      put(k, rk.x, rk.z, rk.r * 2, rk.h * 1.15, rk.r * 2 * (0.75 + 0.35 * r()), r() * Math.PI * 2, (r() - 0.5) * 0.15, 0.18, r);
      const lesser = Math.floor(r() * 3);
      for (let i = 0; i < lesser; i++) {
        const a = r() * Math.PI * 2;
        const d = rk.r * (1.2 + r() * 0.8);
        const s = rk.r * (0.25 + r() * 0.3);
        put(Math.floor(r() * 2), rk.x + Math.cos(a) * d, rk.z + Math.sin(a) * d, s * 2, s * 1.4, s * 1.8, r() * Math.PI, 0.1, 0.25, r);
      }
    }
  }
  // the sea stacks, their stumps and arches: one mesh on their own material
  if (stackRocks.length) {
    const st = buildStacks(scene, stackRocks, sea, terrain, L.water_bearing);
    if (st.body) {
      st.body.material = stackMat ?? mat;
      own.push(st.body);
    }
    if (st.guano) guano.push(st.guano);
    spray.push(...st.spray);
    foot.push(...st.foot);
  }
  // a STONY lake shore (layout.lake_shore): cobbles and stones along the
  // waterline, a band a few metres wide, the bigger ones at the water's edge
  if (L.lake_shore === 'stony') {
    const r = rngOf(6203);
    for (const w of L.water) {
      if (w.kind !== 'lake' || !w.poly || w.poly.length < 3) continue;
      const poly = w.poly;
      for (let i = 0; i < poly.length; i++) {
        const [ax, az] = poly[i];
        const [bx, bz] = poly[(i + 1) % poly.length];
        const len = Math.hypot(bx - ax, bz - az);
        const nn = Math.ceil(len / 0.8);
        for (let k = 0; k < nn; k++) {
          const t = (k + r()) / nn;
          const px = ax + (bx - ax) * t;
          const pz = az + (bz - az) * t;
          if (!terrain.onMap(px, pz)) continue;
          // across the line: the land side is the higher
          const tx = (bx - ax) / (len || 1);
          const tz = (bz - az) / (len || 1);
          const land = terrain.heightAt(px - tz * 3, pz + tx * 3) > terrain.heightAt(px + tz * 3, pz - tx * 3) ? 1 : -1;
          const d = (r() * r() * 4.5 - 0.8) * land;
          const x = px - tz * d;
          const z = pz + tx * d;
          const sz = 0.12 + r() * r() * (Math.abs(d) < 1.2 ? 0.45 : 0.25);
          put(r() < 0.7 ? (r() < 0.5 ? 0 : 1) : 2, x, z, sz * 2, sz * 1.1, sz * 1.7, r() * Math.PI * 2, (r() - 0.5) * 0.4, 0.3, r);
        }
      }
    }
  }
  // A ROCKY HEADLAND (layout.form): the shore is boulders and broken stone
  // at the waterline, in patches between the shingle, the bigger ones standing
  // in the surf (the water's rock distance foams round them)
  if (L.sea_level !== null && !L.cliff && `${L.form ?? ''}` === 'headland') {
    const r = rngOf(6229);
    const sea = L.sea_level;
    const reach = L.heart + 140;
    const [cx, cz] = L.center;
    for (let z = cz - reach; z <= cz + reach; z += 2.6) {
      for (let x = cx - reach; x <= cx + reach; x += 2.6) {
        const px = x + (r() - 0.5) * 2.4;
        const pz = z + (r() - 0.5) * 2.4;
        if (!terrain.onMap(px, pz)) continue;
        const h = terrain.heightAt(px, pz) - sea;
        if (h < -1.4 || h > 1.6) continue;
        const patch = fbm2(px / 22, pz / 22, 6231, 2);
        if (r() > smooth01(0.42, 0.62, patch) * 0.55) continue;
        const sz = 0.35 + r() * r() * (h < 0.3 ? 1.6 : 0.9);
        const y = Math.max(terrain.heightAt(px, pz), sea - sz * 0.5);
        const k = r() < 0.5 ? 3 : r() < 0.5 ? 0 : 1;
        const ta = r() * Math.PI * 2;
        const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.5).multiply(Quaternion.RotationAxis(Vector3.Up(), r() * Math.PI * 2));
        Matrix.Compose(new Vector3(sz * 1.3, sz * (0.7 + 0.4 * r()), sz), q, new Vector3(px, y - sz * 0.25, pz)).copyToArray(srcs[k].mats, srcs[k].mats.length);
        if (h < 0.2 && sz > 0.8) foot.push({ x: px, z: pz, r: sz * 0.55 });
      }
    }
  }
  // talus: fallen blocks along the cliff's foot, down into the sea
  const footWater: { x: number; z: number; sx: number; sz: number }[] = [];
  // a sea cave's mouth and the shingle before it are kept clear of fallen blocks (wild/cave.ts)
  const mouth = L.landmark?.massing.find((m) => m.shape === 'cave_mouth') ?? null;
  const byMouth = (x: number, z: number, r: number) => !!mouth && Math.hypot(x - mouth.x, z - mouth.z) < mouth.w / 2 + 7 + r;
  if (L.cliff && L.sea_level !== null) {
    const r = rngOf(9907);
    const pts = L.cliff;
    for (let i = 0; i + 1 < pts.length; i++) {
      const [ax, az] = pts[i];
      const [bx, bz] = pts[i + 1];
      const len = Math.hypot(bx - ax, bz - az);
      const nn = Math.ceil(len / 7);
      for (let k = 0; k < nn; k++) {
        // denser and larger talus boulders along the cliff foot
        if (r() > 0.95) continue;
        const t = (k + r()) / nn;
        const px = ax + (bx - ax) * t;
        const pz = az + (bz - az) * t;
        const sea = seaward(terrain, px, pz, bx - ax, bz - az);
        // walk out to the foot: where the ground falls to a few metres over the sea
        let s = 3;
        while (s < 60 && terrain.heightAt(px + sea[0] * s, pz + sea[1] * s) > L.sea_level + 6) s += 1;
        if (s >= 60) continue;
        // where the sea meets the foot: a CANDIDATE for spray. Only the
        // headland tips get it (below) — a row of bursts all along the foot
        // read as cotton wool (S1 look round 2).
        if (k % 2 === 0) {
          let w = s;
          while (w < 90 && terrain.heightAt(px + sea[0] * w, pz + sea[1] * w) > L.sea_level - 0.3) w += 1;
          if (w < 90) footWater.push({ x: px + sea[0] * (w + 1.5), z: pz + sea[1] * (w + 1.5), sx: sea[0], sz: sea[1] });
        }
        // a pile of fallen blocks and boulders round the foot, half in the water:
        // the surf works round them (the water's shore distance sees them as rock)
        const pile = 3 + Math.floor(r() * 4);
        for (let q = 0; q < pile; q++) {
          const d = s - 1 + r() * r() * 16;
          const x = px + sea[0] * d + (r() - 0.5) * 6;
          const z = pz + sea[1] * d + (r() - 0.5) * 6;
          const sz = 1.5 + r() * r() * 6;
          if (byMouth(x, z, sz)) continue;
          // stand it on the seabed, but never wholly drowned: the big ones break the surface
          const g = terrain.heightAt(x, z);
          const baseY = Math.max(g, L.sea_level - sz * 0.55);
          const ta = r() * Math.PI * 2;
          const qn = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), (r() - 0.5) * 0.6).multiply(Quaternion.RotationAxis(Vector3.Up(), r() * Math.PI * 2));
          const k = r() < 0.55 ? 3 : r() < 0.5 ? 0 : 1;
          const m = Matrix.Compose(new Vector3(sz * 1.25, sz * (0.8 + 0.4 * r()), sz), qn, new Vector3(x, baseY - sz * 0.25, z));
          m.copyToArray(srcs[k].mats, srcs[k].mats.length);
          foot.push({ x, z, r: sz * 0.55 });
        }
      }
    }
  }
  // spray at the cliff's HEADLAND TIPS only: the foot points that stand
  // farthest out to sea within 70 m either way (at most three, 90 m apart)
  if (L.sea_level !== null && footWater.length > 2) {
    let gx = 0;
    let gz = 0;
    for (const f of footWater) {
      gx += f.sx;
      gz += f.sz;
    }
    const gl = Math.hypot(gx, gz) || 1;
    const proj = footWater.map((f) => (f.x * gx + f.z * gz) / gl);
    const sorted = [...proj].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    const tips: number[] = [];
    footWater.forEach((f, i) => {
      if (proj[i] < median + 6) return;
      for (let j = 0; j < footWater.length; j++) {
        if (j !== i && proj[j] > proj[i] && Math.hypot(footWater[j].x - f.x, footWater[j].z - f.z) < 70) return;
      }
      tips.push(i);
    });
    tips.sort((a, b) => proj[b] - proj[a]);
    const kept: { x: number; z: number }[] = [];
    for (const i of tips) {
      const f = footWater[i];
      if (kept.length >= 3 || kept.some((q) => Math.hypot(q.x - f.x, q.z - f.z) < 90)) continue;
      kept.push(f);
      spray.push({ x: f.x, z: f.z, y: L.sea_level, r: 7, weight: 0.8 });
    }
  }
  // THE HIGH GROUND (S2): the crag bands broken into blocks, the aprons strewn with talus
  if ((opts.high ?? 0) > 0) {
    const r = rngOf(7301);
    const reach = L.heart + 190;
    const [cx, cz] = L.center;
    const site = L.site && L.site.clear_r > 0 ? L.site : null;
    const lm = L.landmark;
    // a quarry's face is fresh-cut: no weathered crag blocks or talus on its risers and benches
    const qf = L.site?.face ?? null;
    const qa = qf ? (qf.bearing * Math.PI) / 180 : 0;
    const qs0 = L.site?.at ?? L.center;
    const inQuarry = (x: number, z: number): boolean => {
      if (!qf) return false;
      const rx = x - qs0[0];
      const rz = z - qs0[1];
      const s = rx * Math.sin(qa) - rz * Math.cos(qa);
      const u = -rx * Math.cos(qa) - rz * Math.sin(qa);
      return s > 0 && s < 14 + qf.tiers * qf.tier_d + 12 && Math.abs(u) < qf.w / 2 + 8;
    };
    const clear = (x: number, z: number, rad: number): boolean => {
      if (inQuarry(x, z)) return false;
      if (site && Math.hypot(x - (site.at ?? L.center)[0], z - (site.at ?? L.center)[1]) < site.clear_r + rad) return false;
      if (lm && Math.hypot(x - lm.door[0], z - lm.door[1]) < 10 + rad) return false;
      if (lm && lm.footprint.length >= 3) {
        let mx = 0;
        let mz = 0;
        for (const [px, pz] of lm.footprint) {
          mx += px;
          mz += pz;
        }
        mx /= lm.footprint.length;
        mz /= lm.footprint.length;
        if (Math.hypot(x - mx, z - mz) < 12 + rad) return false;
      }
      for (const rd of L.roads) if (lineDist(x, z, rd.pts) < rd.w / 2 + 1.5 + rad) return false;
      for (const pa of L.paths) if (lineDist(x, z, pa.pts) < pa.w / 2 + 1 + rad) return false;
      return true;
    };
    let crags = 0;
    let talus = 0;
    for (let z = cz - reach; z <= cz + reach; z += 3) {
      for (let x = cx - reach; x <= cx + reach; x += 3) {
        const px = x + (r() - 0.5) * 2.6;
        const pz = z + (r() - 0.5) * 2.6;
        if (!terrain.onMap(px, pz)) continue;
        const n = terrain.normalAt(px, pz, 1.5);
        const steep = 1 - n[1];
        if (steep > 0.3 && crags < 1400 && r() < 0.55 && clear(px, pz, 2)) {
          // a block of the face: its front turned out of the slope, sunk to show a metre of it
          const hl = Math.hypot(n[0], n[2]) || 1;
          const ox = n[0] / hl;
          const oz = n[2] / hl;
          const s = 1.1 + r() * 2.2;
          const yaw = Math.atan2(ox, oz);
          const q = Quaternion.RotationAxis(new Vector3(-oz, 0, ox), (r() - 0.5) * 0.3).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
          const y = terrain.heightAt(px, pz);
          const sink = s * (0.35 + 0.2 * r());
          Matrix.Compose(new Vector3(s * (1.2 + 0.6 * r()), s * (0.9 + 0.7 * r()), s * 0.9), q, new Vector3(px - ox * sink, y - s * 0.15, pz - oz * sink)).copyToArray(srcs[3].mats, srcs[3].mats.length);
          crags++;
          continue;
        }
        const ap = opts.apronAt ? opts.apronAt(px, pz) : 0;
        if (ap > 0.3 && talus < 2200 && r() < ap * 0.75 && clear(px, pz, 0.5)) {
          // a few stones per cell, the odd big one
          const nn = 1 + Math.floor(r() * 3);
          for (let i = 0; i < nn; i++) {
            const qx = px + (r() - 0.5) * 2.8;
            const qz = pz + (r() - 0.5) * 2.8;
            const sz = 0.18 + r() * r() * (r() < 0.12 ? 1.4 : 0.55);
            const k = r() < 0.45 ? 3 : r() < 0.5 ? 0 : 1;
            put(k, qx, qz, sz * 1.3, sz * (0.7 + 0.4 * r()), sz, r() * Math.PI * 2, (r() - 0.5) * 0.6, 0.28, r);
            talus++;
          }
        }
      }
    }
    console.info(`[wild] the high ground's stone: ${crags} crag blocks, ${talus} talus stones`);
  }
  const meshes: Mesh[] = [...own];
  for (const s of srcs) {
    if (!s.mats.length) {
      s.mesh.setEnabled(false);
      continue;
    }
    s.mesh.thinInstanceSetBuffer('matrix', new Float32Array(s.mats), 16, true);
    s.mesh.thinInstanceRefreshBoundingInfo(false);
    meshes.push(s.mesh);
  }
  const all = srcs.map((s) => s.mesh);
  const face = L.cliff && L.sea_level !== null ? buildCliffFace(scene, L.cliff, L.sea_level, terrain, opts.cliffPaths ?? []) : null;
  if (face) {
    face.material = mat;
    meshes.push(face);
  }
  // guano: the settlement kit's detail material (vertex-coloured, takes the snow and the cloud shade)
  if (guano.length) {
    const det = settlementKit(scene).detailMat;
    for (const g of guano) {
      g.material = det;
      meshes.push(g);
    }
  }
  return {
    meshes,
    casters: meshes,
    foot,
    spray,
    dispose() {
      for (const m of all) m.dispose();
      for (const m of own) m.dispose();
      for (const m of guano) m.dispose();
      face?.dispose();
    },
  };
}

/** The unit horizontal direction off the line toward the lower ground. */
function seaward(terrain: WildTerrain, x: number, z: number, tx: number, tz: number): [number, number] {
  const l = Math.hypot(tx, tz) || 1;
  const nx = -tz / l;
  const nz = tx / l;
  const a = terrain.heightAt(x + nx * 12, z + nz * 12);
  const b = terrain.heightAt(x - nx * 12, z - nz * 12);
  return a < b ? [nx, nz] : [-nx, -nz];
}

/**
 * The cliff's face as its own mesh, following the heightmap's profile down
 * from the edge and standing just proud of it, with relief by the bedding.
 */
function buildCliffFace(scene: Scene, line: XZ[], sea: number, terrain: WildTerrain, paths: WildPath[] = []): Mesh | null {
  // THE NOTCH (S1 leftover): a path the server cut into the cliff as a ledge
  // (a cove's switchback) runs INSIDE the face mesh's relief, which was drawn
  // over it and hid it. A face vertex within the ledge's reach (across the
  // path and up to a man's height over it) is notched: its triangles are not
  // drawn, and the terrain's own ledge — its path bed, its inner wall — shows.
  const ledges = paths.map((p) => {
    // densified so the ledge's height is read at the nearest point of it
    const pts: { x: number; z: number; y: number }[] = [];
    for (let i = 0; i + 1 < p.pts.length; i++) {
      const [ax, az] = p.pts[i];
      const [bx, bz] = p.pts[i + 1];
      const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.75));
      for (let k = 0; k < n; k++) {
        const x = ax + ((bx - ax) * k) / n;
        const z = az + ((bz - az) * k) / n;
        pts.push({ x, z, y: terrain.heightAt(x, z) });
      }
    }
    return { pts, reach: Math.max(0.7, p.w / 2) + 3.2 };
  });
  const notched = (x: number, y: number, z: number): boolean => {
    for (const l of ledges) {
      for (const q of l.pts) {
        const d = Math.hypot(x - q.x, z - q.z);
        if (d < l.reach && y > q.y - 1.6 && y < q.y + 3.2) return true;
      }
    }
    return false;
  };
  // resample the line every 1.5 m (Chaikin-smoothed first)
  let p = line.slice();
  for (let k = 0; k < 2; k++) {
    const out: XZ[] = [p[0]];
    for (let i = 0; i + 1 < p.length; i++) {
      out.push([p[i][0] * 0.75 + p[i + 1][0] * 0.25, p[i][1] * 0.75 + p[i + 1][1] * 0.25], [p[i][0] * 0.25 + p[i + 1][0] * 0.75, p[i][1] * 0.25 + p[i + 1][1] * 0.75]);
    }
    out.push(p[p.length - 1]);
    p = out;
  }
  const samples: { x: number; z: number; tx: number; tz: number; along: number }[] = [];
  let along = 0;
  for (let i = 0; i + 1 < p.length; i++) {
    const [ax, az] = p[i];
    const [bx, bz] = p[i + 1];
    const len = Math.hypot(bx - ax, bz - az);
    const n = Math.max(1, Math.round(len / 1.5));
    for (let k = 0; k < n; k++) {
      const t = k / n;
      samples.push({ x: ax + (bx - ax) * t, z: az + (bz - az) * t, tx: bx - ax, tz: bz - az, along: along + len * t });
    }
    along += len;
  }
  const ROW = 1.3;
  const pos: number[] = [];
  const col: number[] = [];
  // per vertex: the profile point it stands off (x, z), the seaward unit (nx, nz), its relief, and 1 for a
  // face vertex (0 for the brink's, under the turf) — for easing the face onto a path's ledge below
  const vb: number[] = [];
  const cols: { start: number; rows: number; top: number }[] = [];
  const bedOf = (y: number, a: number) => {
    // ledges at the beds: the upper part of each bed stands proud
    const bed = 1.6;
    const yy = y + fbm2(a / 40, 0.3, 17, 2) * 3;
    const f = yy / bed - Math.floor(yy / bed);
    return 0.55 * Math.min(1, f * 1.6) * (0.5 + fbm2(a / 13, Math.floor(yy / bed) * 0.37, 19, 2));
  };
  for (const s of samples) {
    if (!terrain.onMap(s.x, s.z)) {
      cols.push({ start: -1, rows: 0, top: 0 });
      continue;
    }
    const [nx, nz] = seaward(terrain, s.x, s.z, s.tx, s.tz);
    // the profile: heights every 0.5 m from 4 m inland to 60 m out
    const prof: number[] = [];
    for (let d = -4; d <= 60; d += 0.5) prof.push(terrain.heightAt(s.x + nx * d, s.z + nz * d));
    const top = Math.max(prof[0], prof[4], prof[8]);
    // where the drop begins and where the face meets the talus
    let iTop = -1;
    for (let i = 0; i < prof.length; i++) {
      if (prof[i] < top - 2) {
        iTop = Math.max(0, i - 2);
        break;
      }
    }
    if (iTop < 0) {
      cols.push({ start: -1, rows: 0, top: 0 });
      continue;
    }
    const yTop = prof[iTop];
    const yBot = Math.max(sea - 2.5, Math.min(...prof.slice(iTop)) + 0.5);
    if (yTop - yBot < 8) {
      cols.push({ start: -1, rows: 0, top: 0 });
      continue;
    }
    const rows0 = Math.ceil((yTop - yBot) / ROW) + 1;
    const start = pos.length / 3;
    // THE BRINK. The face starts UNDER the turf, just back from the edge, so the
    // ground's own grass (its texture, its tint, its cover) runs to the very
    // edge and the face rolls out from beneath it: a rounded shoulder of
    // crumbled earth and hanging turf, never a knife edge. (Bug 10-29: the old
    // lip — three rows of untextured green LAID ON the turf 3 m inland — read
    // as a blurry bright band along every cliff top.)
    const offTop = iTop * 0.5 - 4;
    const crumble = fbm2(s.along / 9, 1.3, 31, 2);
    {
      const lx = s.x + nx * (offTop - 0.7);
      const lz = s.z + nz * (offTop - 0.7);
      pos.push(lx, terrain.heightAt(lx, lz) - 0.18, lz);
      col.push(0, 1, 1, 1);
      vb.push(lx, lz, nx, nz, 0, 0);
    }
    const rows = rows0 + 1;
    for (let k = 0; k < rows0; k++) {
      const y = k === 0 ? yTop - 0.6 - crumble * 0.6 : Math.max(yBot, yTop - k * ROW + (k === rows0 - 1 ? 0 : (fbm2(s.along / 7, k * 0.3, 23, 2) - 0.5) * 0.6));
      // the profile's offset at this height
      let off = (iTop * 0.5) - 4;
      for (let i = iTop; i < prof.length; i++) {
        if (prof[i] <= y) {
          const a = prof[i - 1] ?? prof[i];
          const b = prof[i];
          const t = a === b ? 0 : (a - y) / (a - b);
          off = (i - 1 + t) * 0.5 - 4;
          break;
        }
      }
      // relief: buttresses and ledges, always outward
      const depthIn = (yTop - y) / Math.max(1, yTop - yBot);
      // the brow (the top two metres) bulges a little: the turf's overhang
      // increased overhang and turf roll-over extent to soften knife edge
      // (0.9 -> 0.55, bug 10-29: from above the bulge read as a broad band along the edge)
      const brow = Math.max(0, 1 - (yTop - y) / 2.5) * 0.55;
      const relief = (k === 0 ? 0.15 : (0.4 + 2.2 * fbm2(s.along / 11, y / 6, 29, 3) + bedOf(y, s.along)) * Math.min(1, depthIn * 6) + 0.25) + brow;
      pos.push(s.x + nx * (off + relief), y, s.z + nz * (off + relief));
      vb.push(s.x + nx * off, s.z + nz * off, nx, nz, relief, 1);
      // masks: R wet (just above the sea), G turf (hanging over the brow), B earth (the crumbled band)
      const dy = yTop - y;
      const wet = 1 - smooth01(sea + 0.3, sea + 1.6, y);
      // (the turf is only the sod hanging over the very brow, the ground's own grass above it;
      // a band of it two metres deep read from above as a green stripe along the edge, bug 10-29)
      const turf = 1 - smooth01(0.2, 0.75 + crumble * 0.5, dy);
      const earth = 1 - smooth01(0.4, 1.3 + crumble * 1.4, dy);
      col.push(wet, turf, earth, 1);
    }
    cols.push({ start, rows, top: yTop });
  }
  // stitch neighbouring columns (rows may differ: walk them together)
  const idx: number[] = [];
  const w = frontWinding();
  const cut = new Uint8Array(pos.length / 3);
  if (ledges.length) {
    // THE LEDGE, ONCE (bug 10-29: "a doubled ledge"): the face below and between the path's legs stood
    // out from the hillside by its full relief, and where the notch cut it, it ended in a saw-toothed
    // wall beside the terrain's own path bed — a second ledge. Now the whole stair of legs is open
    // (the notch reaches across each leg's bed and bank, and a column the stair crosses is open from
    // its highest notch to its lowest), its banks are built by wild/highground.ts (buildCoveBanks: the
    // 1 m heightmap cannot draw them), and the face about it EASES onto the hillside (its relief let
    // go over a few metres), so where the face ends it ends flush with the ground. (Tucking the notched
    // vertices into the hill instead was tried, 10-31 bench: their triangles came up through the
    // path beds as spikes.)
    let nCut = 0;
    for (let i = 0; i < cut.length; i++) {
      if (!vb[i * 6 + 5]) continue;
      const x = pos[i * 3];
      const y = pos[i * 3 + 1];
      const z = pos[i * 3 + 2];
      const bx = vb[i * 6];
      const bz = vb[i * 6 + 1];
      const nx = vb[i * 6 + 2];
      const nz = vb[i * 6 + 3];
      const relief = vb[i * 6 + 4];
      if (notched(x, y, z) || notched(bx, y, bz)) {
        cut[i] = 1;
        nCut++;
        continue;
      }
      // near a ledge: let the relief go, smoothly, so the face lies on the hillside beside the path
      let near = Infinity;
      for (const l of ledges) {
        for (const q of l.pts) {
          if (y < q.y - 7 || y > q.y + 4) continue;
          const d = Math.hypot(bx - q.x, bz - q.z) - l.reach;
          if (d < near) near = d;
        }
      }
      if (near < 4) {
        const k = 0.12 + 0.88 * smooth01(0, 4, near);
        const rr = Math.max(0.12, relief * k);
        pos[i * 3] = bx + nx * rr;
        pos[i * 3 + 2] = bz + nz * rr;
      }
    }
    // a column the stair crosses is open from its highest notch to its lowest: the narrow strips of face
    // left BETWEEN the legs were what stood up as rows of teeth (one triangle of each quad kept)
    for (const c of cols) {
      if (c.start < 0) continue;
      let lo = -1;
      let hi = -1;
      for (let k = 0; k < c.rows; k++) {
        if (!cut[c.start + k]) continue;
        if (lo < 0) lo = k;
        hi = k;
      }
      for (let k = lo; lo >= 0 && k <= hi; k++) {
        if (!cut[c.start + k]) {
          cut[c.start + k] = 1;
          nCut++;
        }
      }
    }
    console.info(`[wild] the cliff face is notched for its path: ${nCut} of ${cut.length} vertices`);
  }
  const tri = (a: number, b: number, c: number, out: [number, number, number]) => {
    if (cut[a] | cut[b] | cut[c]) return;
    const A = [pos[a * 3], pos[a * 3 + 1], pos[a * 3 + 2]];
    const B = [pos[b * 3], pos[b * 3 + 1], pos[b * 3 + 2]];
    const Cc = [pos[c * 3], pos[c * 3 + 1], pos[c * 3 + 2]];
    const u = [B[0] - A[0], B[1] - A[1], B[2] - A[2]];
    const v = [Cc[0] - A[0], Cc[1] - A[1], Cc[2] - A[2]];
    const nx = u[1] * v[2] - u[2] * v[1];
    const ny = u[2] * v[0] - u[0] * v[2];
    const nz = u[0] * v[1] - u[1] * v[0];
    if ((nx * out[0] + ny * out[1] + nz * out[2]) * w >= 0) idx.push(a, b, c);
    else idx.push(a, c, b);
  };
  for (let i = 0; i + 1 < cols.length; i++) {
    const A = cols[i];
    const B = cols[i + 1];
    if (A.start < 0 || B.start < 0) continue;
    const s = samples[i];
    const [onx, onz] = seaward(terrain, s.x, s.z, s.tx, s.tz);
    // outward AND up: right for the face and for the lip lying over the edge
    const out: [number, number, number] = [onx, 0.7, onz];
    let a = 0;
    let b = 0;
    while (a < A.rows - 1 || b < B.rows - 1) {
      const fa = a / Math.max(1, A.rows - 1);
      const fb = b / Math.max(1, B.rows - 1);
      if (b >= B.rows - 1 || (a < A.rows - 1 && (a + 1) / Math.max(1, A.rows - 1) <= (b + 1) / Math.max(1, B.rows - 1))) {
        tri(A.start + a, B.start + b, A.start + a + 1, out);
        a++;
      } else {
        tri(A.start + a, B.start + b, B.start + b + 1, out);
        b++;
      }
      void fa;
      void fb;
    }
  }
  if (!idx.length) return null;
  const nrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, nrm);
  const m = new BMesh('wild:cliffFace', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = col;
  vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  // the vertex colours are masks (wet, turf, earth) — triplanarRock's ROCKMASK
  m.metadata = { ...(m.metadata ?? {}), rockMask: true };
  return m;
}

// ---------------------------------------------------------------------------
// Rock kinds with a shape of their own: the sea stack, the shelf, the gravel bar
// ---------------------------------------------------------------------------

type V3 = [number, number, number];

/** Index a triangle wound front-facing toward `out` (Babylon's measured front face). */
function windTri(pos: number[], idx: number[], a: number, b: number, c: number, out: V3): void {
  const w = frontWinding();
  const ux = pos[b * 3] - pos[a * 3];
  const uy = pos[b * 3 + 1] - pos[a * 3 + 1];
  const uz = pos[b * 3 + 2] - pos[a * 3 + 2];
  const vx = pos[c * 3] - pos[a * 3];
  const vy = pos[c * 3 + 1] - pos[a * 3 + 1];
  const vz = pos[c * 3 + 2] - pos[a * 3 + 2];
  const nx = uy * vz - uz * vy;
  const ny = uz * vx - ux * vz;
  const nz = ux * vy - uy * vx;
  if ((nx * out[0] + ny * out[1] + nz * out[2]) * w >= 0) idx.push(a, b, c);
  else idx.push(a, c, b);
}

/** A mesh from wound triangles; its normals made to point the way the faces look (`outOf`). */
function meshOf(scene: Scene, name: string, pos: number[], idx: number[], col: number[] | null, rockMask: boolean): Mesh {
  const nrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, nrm);
  const m = new BMesh(name, scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  if (col) vd.colors = col;
  vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  if (rockMask) m.metadata = { ...(m.metadata ?? {}), rockMask: true };
  return m;
}

/**
 * A ROCK SHELF: a low platform of bedded stone, each bed stepped in from the
 * one below it, its edges bevelled, standing just proud of the sea (or the
 * ground) — dark and weedy where the water wets it (the rock shader's sea
 * band does that; the R mask adds the splash zone). `lips`: points on its
 * seaward edge, where the spray goes up.
 */
function buildShelf(scene: Scene, rk: WildRock, sea: number | null, terrain: WildTerrain, seed: number): { mesh: Mesh; lips: XZ[] } {
  const r = rngOf(seed * 977 + 3);
  const NP = 26;
  const aspect = 0.62 + 0.35 * r();
  const rot = r() * Math.PI;
  const outline = (shrink: number): XZ[] => {
    const out: XZ[] = [];
    for (let i = 0; i < NP; i++) {
      const a = (i / NP) * Math.PI * 2;
      const n = fbm2(Math.cos(a) * 1.6 + seed, Math.sin(a) * 1.6, 51, 3);
      const rr = Math.max(0.8, rk.r * (0.7 + 0.42 * n) - shrink);
      const lx = Math.cos(a) * rr;
      const lz = Math.sin(a) * rr * aspect;
      out.push([rk.x + lx * Math.cos(rot) - lz * Math.sin(rot), rk.z + lx * Math.sin(rot) + lz * Math.cos(rot)]);
    }
    return out;
  };
  const gC = terrain.heightAt(rk.x, rk.z);
  let top = gC + rk.h;
  if (sea !== null) top = Math.max(top, sea + 0.3 + rk.h * 0.35);
  const outer = outline(0);
  let baseY = Infinity;
  for (const [x, z] of outer) baseY = Math.min(baseY, terrain.heightAt(x, z));
  baseY = Math.min(baseY, top - rk.h) - 0.6;
  const beds = rk.h > 0.9 ? 3 : 2;
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const wetOf = (y: number) => (sea !== null ? 1 - smooth01(sea + 0.35, sea + 1.3, y) : 0);
  let yb = baseY;
  let shrink = 0;
  for (let b = 0; b < beds; b++) {
    const yt = top - (((beds - 1 - b) * rk.h) / beds) * (0.85 + 0.3 * r());
    const lo = outline(shrink);
    const hiO = outline(shrink + 0.18);
    const s0 = pos.length / 3;
    for (let i = 0; i < NP; i++) {
      pos.push(lo[i][0], yb, lo[i][1]);
      col.push(wetOf(yb), 0, 0, 1);
      pos.push(lo[i][0], yt - 0.12, lo[i][1]);
      col.push(wetOf(yt - 0.12), 0, 0, 1);
      pos.push(hiO[i][0], yt, hiO[i][1]);
      col.push(wetOf(yt), 0, 0.06, 1);
    }
    for (let i = 0; i < NP; i++) {
      const i1 = (i + 1) % NP;
      const ox = (lo[i][0] + lo[i1][0]) / 2 - rk.x;
      const oz = (lo[i][1] + lo[i1][1]) / 2 - rk.z;
      const l = Math.hypot(ox, oz) || 1;
      for (let k = 0; k < 2; k++) {
        const out: V3 = k === 1 ? [ox / l, 0.8, oz / l] : [ox / l, 0, oz / l];
        const a = s0 + i * 3 + k;
        const bq = s0 + i1 * 3 + k;
        windTri(pos, idx, a, bq, bq + 1, out);
        windTri(pos, idx, a, bq + 1, a + 1, out);
      }
    }
    // the bed's top, a fan from the middle
    const c = pos.length / 3;
    pos.push(rk.x, yt + 0.05, rk.z);
    col.push(wetOf(yt), 0, 0.06, 1);
    for (let i = 0; i < NP; i++) {
      const i1 = (i + 1) % NP;
      windTri(pos, idx, c, s0 + i * 3 + 2, s0 + i1 * 3 + 2, [0, 1, 0]);
    }
    yb = yt - 0.25;
    shrink += 0.55 + 0.6 * r();
  }
  const mesh = meshOf(scene, `wild:rock:shelf${seed}`, pos, idx, col, true);
  // the lips the sea breaks over: outline points whose outside is open water
  const lips: XZ[] = [];
  if (sea !== null) {
    for (let i = 0; i < NP; i += 3) {
      const [x, z] = outer[i];
      const ox = x - rk.x;
      const oz = z - rk.z;
      const l = Math.hypot(ox, oz) || 1;
      if (terrain.heightAt(x + (ox / l) * 2, z + (oz / l) * 2) < sea - 0.3) lips.push([x + (ox / l) * 0.8, z + (oz / l) * 0.8]);
      if (lips.length >= 4) break;
    }
  }
  return { mesh, lips };
}

/**
 * A GRAVEL BAR in a river: a low lens of stones drawn out along the flow,
 * its back a hand or two above the water and its skirts under it, wet and
 * dark at the waterline; cobbles are strewn over it as rock instances by the
 * caller (`sample` picks a point on it, `yAt` its height there).
 */
function buildGravelBar(scene: Scene, rk: WildRock, river: WildWater, terrain: WildTerrain, seed: number): { mesh: Mesh; yAt(x: number, z: number): number; sample(u: number, v: number): XZ } {
  // the flow's direction at the nearest point of the line
  const line = river.line!;
  let best = Infinity;
  let tx = 1;
  let tz = 0;
  for (let i = 0; i + 1 < line.length; i++) {
    const d = lineDist(rk.x, rk.z, [line[i], line[i + 1]]);
    if (d < best) {
      best = d;
      const l = Math.hypot(line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1]) || 1;
      tx = (line[i + 1][0] - line[i][0]) / l;
      tz = (line[i + 1][1] - line[i][1]) / l;
    }
  }
  const HL = rk.r * 1.5;
  const HW = Math.max(1.2, rk.r * 0.55);
  const level = river.level;
  const top = Math.max(level + 0.12 + rk.h * 0.4, Math.min(terrain.heightAt(rk.x, rk.z) + rk.h * 0.3, level + 0.6));
  const edge = level - 0.35;
  const shape = (a: number) => 0.82 + 0.3 * fbm2(Math.cos(a) * 1.4 + seed, Math.sin(a) * 1.4, 53, 2);
  const yAt = (x: number, z: number): number => {
    const dx = x - rk.x;
    const dz = z - rk.z;
    const s = dx * tx + dz * tz;
    const c = -dx * tz + dz * tx;
    const a = Math.atan2(c / HW, s / HL);
    const q = Math.hypot(s / HL, c / HW) / shape(a);
    if (q >= 1) return edge;
    return edge + (top - edge) * Math.pow(1 - q * q, 0.55) + (fbm2(x * 0.7, z * 0.7, 55, 2) - 0.5) * 0.08;
  };
  const world = (s: number, c: number): XZ => [rk.x + s * tx - c * tz, rk.z + s * tz + c * tx];
  const SEG = 28;
  const RINGS = 6;
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const push = (x: number, z: number) => {
    const y = yAt(x, z);
    pos.push(x, y, z);
    const wet = 1 - smooth01(level + 0.02, level + 0.22, y);
    col.push(wet, 0, 0.08 + 0.22 * fbm2(x * 0.4, z * 0.4, 57, 2), 1);
  };
  push(rk.x, rk.z);
  for (let k = 1; k <= RINGS; k++) {
    const q = (k / RINGS) * 1.02;
    for (let s = 0; s < SEG; s++) {
      const a = (s / SEG) * Math.PI * 2;
      const sh = shape(a) * q;
      const [x, z] = world(Math.cos(a) * HL * sh, Math.sin(a) * HW * sh);
      push(x, z);
    }
  }
  for (let s = 0; s < SEG; s++) windTri(pos, idx, 0, 1 + s, 1 + ((s + 1) % SEG), [0, 1, 0]);
  for (let k = 1; k < RINGS; k++) {
    for (let s = 0; s < SEG; s++) {
      const s1 = (s + 1) % SEG;
      const a = 1 + (k - 1) * SEG + s;
      const b = 1 + (k - 1) * SEG + s1;
      const c = 1 + k * SEG + s1;
      const d = 1 + k * SEG + s;
      windTri(pos, idx, a, b, c, [0, 1, 0]);
      windTri(pos, idx, a, c, d, [0, 1, 0]);
    }
  }
  const mesh = meshOf(scene, `wild:rock:bar${seed}`, pos, idx, col, true);
  const sample = (u: number, v: number): XZ => {
    const a = u * Math.PI * 2;
    const q = Math.sqrt(v) * 0.85 * shape(a);
    return world(Math.cos(a) * HL * q, Math.sin(a) * HW * q);
  };
  return { mesh, yAt, sample };
}
