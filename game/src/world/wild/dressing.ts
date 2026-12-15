import type { Mesh, Scene } from '@babylonjs/core';
import { Matrix, Quaternion, Vector3, VertexData } from '@babylonjs/core';
import { Mesh as BMesh } from '@babylonjs/core';
import { settlementKit } from '../../render/settlementKit';
import type { WildFields } from './groundField';
import type { WildLayout, XZ } from './layout';
import { hash2, rngOf } from './layout';
import { bankPatch, riverBankSamples } from './riverBank';
import type { WildTerrain } from './terrain';

/**
 * THE WATER'S EDGE DRESSING — the things that make a shore read as one from
 * the road, each ONE thin-instanced draw for the whole place, on the
 * settlement kit's detail material (vertex-coloured; the cloud shade and the
 * lying snow land on them as on a town's carts and fences):
 *
 *   REEDS round every fen pool (and a reed-bed lake): tall clumps standing in
 *   a ragged fringe at the water's edge, gaps where a cow comes down to
 *   drink. The ground cover's reeds only grow within ~60 m of the camera; the
 *   census showed pools that did not read as water from the road at all.
 *   These stand at any distance: a pool is seen by its reeds first.
 *   DRIFTWOOD along the wrack line and up on the storm ridge, bleached grey.
 *   SEA-KALE and the like: grey-green leafy clumps on the shingle's crest.
 */

export interface WildDressing {
  meshes: Mesh[];
  /** Driftwood casts; the leafy clumps do not. */
  casters: Mesh[];
  dispose(): void;
}

type V3 = [number, number, number];

/** A double-sided mesh from one-sided triangles (each face drawn both ways, its own normals). */
function twoSided(scene: Scene, name: string, pos: number[], col: number[], idx: number[]): Mesh {
  const P: number[] = [];
  const C: number[] = [];
  const I: number[] = [];
  const n = pos.length / 3;
  P.push(...pos, ...pos);
  C.push(...col, ...col);
  for (let i = 0; i < idx.length; i += 3) I.push(idx[i], idx[i + 1], idx[i + 2]);
  for (let i = 0; i < idx.length; i += 3) I.push(idx[i] + n, idx[i + 2] + n, idx[i + 1] + n);
  const N: number[] = new Array(P.length).fill(0);
  VertexData.ComputeNormals(P, I, N);
  const m = new BMesh(name, scene);
  const vd = new VertexData();
  vd.positions = P;
  vd.normals = N;
  vd.colors = C;
  vd.indices = I;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  return m;
}

/** A clump of reeds, unit height: blades leaning out from a tight foot, a few plumes on top. */
function reedClump(scene: Scene, month: number): Mesh {
  const r = rngOf(3301);
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const winter = month <= 2 || month >= 11;
  const autumn = month >= 9 && month <= 10;
  const stem: V3 = winter ? [0.62, 0.54, 0.38] : autumn ? [0.55, 0.5, 0.3] : [0.36, 0.44, 0.2];
  const tip: V3 = winter ? [0.74, 0.66, 0.48] : autumn ? [0.68, 0.6, 0.38] : [0.5, 0.55, 0.3];
  const blades = 16;
  for (let b = 0; b < blades; b++) {
    const a = r() * Math.PI * 2;
    const foot = 0.12 * Math.sqrt(r());
    const fx = Math.cos(a) * foot;
    const fz = Math.sin(a) * foot;
    const h = 0.65 + r() * 0.35;
    const lean = 0.08 + r() * 0.22;
    const la = a + (r() - 0.5) * 0.8;
    const w = 0.022 + r() * 0.018;
    // the blade's flat side faces across its lean
    const sx = -Math.sin(la) * w;
    const sz = Math.cos(la) * w;
    const segs = 3;
    const base = pos.length / 3;
    for (let k = 0; k <= segs; k++) {
      const t = k / segs;
      const bend = lean * t * t;
      const cx = fx + Math.cos(la) * bend * h;
      const cz = fz + Math.sin(la) * bend * h;
      const y = h * t;
      const ww = 1 - t * 0.85;
      pos.push(cx - sx * ww, y, cz - sz * ww, cx + sx * ww, y, cz + sz * ww);
      const c = [stem[0] + (tip[0] - stem[0]) * t, stem[1] + (tip[1] - stem[1]) * t, stem[2] + (tip[2] - stem[2]) * t];
      const v = 0.85 + 0.3 * r();
      col.push(c[0] * v, c[1] * v, c[2] * v, 1, c[0] * v, c[1] * v, c[2] * v, 1);
    }
    for (let k = 0; k < segs; k++) {
      const i0 = base + k * 2;
      idx.push(i0, i0 + 1, i0 + 3, i0, i0 + 3, i0 + 2);
    }
    // a plume on some (the phragmites' brown head, from late summer on)
    if (b % 4 === 0 && month >= 7) {
      const tx = fx + Math.cos(la) * lean * h;
      const tz = fz + Math.sin(la) * lean * h;
      const pb = pos.length / 3;
      pos.push(tx - sx * 2.2, h - 0.02, tz - sz * 2.2, tx + sx * 2.2, h - 0.02, tz + sz * 2.2, tx + Math.cos(la) * 0.06 + sx * 1.2, h + 0.17, tz + Math.sin(la) * 0.06 + sz * 1.2, tx + Math.cos(la) * 0.06 - sx * 1.2, h + 0.17, tz + Math.sin(la) * 0.06 - sz * 1.2);
      const pc: V3 = winter ? [0.6, 0.52, 0.42] : [0.42, 0.32, 0.26];
      for (let q = 0; q < 4; q++) col.push(pc[0], pc[1], pc[2], 1);
      idx.push(pb, pb + 1, pb + 2, pb, pb + 2, pb + 3);
    }
  }
  return twoSided(scene, 'wild:dress:reeds', pos, col, idx);
}

/** A sea-kale clump, unit size: broad, waxy grey-green leaves in a low rosette. */
function kaleClump(scene: Scene): Mesh {
  const r = rngOf(3307);
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const leaves = 9;
  for (let l = 0; l < leaves; l++) {
    const a = (l / leaves) * Math.PI * 2 + r() * 0.5;
    const len = 0.45 + r() * 0.25;
    const wid = 0.22 + r() * 0.1;
    const up = 0.25 + r() * 0.3;
    const ca = Math.cos(a);
    const sa = Math.sin(a);
    const base = pos.length / 3;
    // a leaf: midrib out and up, then curling down at its tip; edges ruffled
    const ribs: V3[] = [
      [0, 0.05, 0],
      [ca * len * 0.45, up, sa * len * 0.45],
      [ca * len, up * 0.55, sa * len],
    ];
    const g = 0.85 + 0.25 * r();
    for (let k = 0; k < ribs.length; k++) {
      const [x, y, z] = ribs[k];
      const ww = k === 0 ? 0.04 : k === 1 ? wid : wid * 0.6;
      const ruff = (r() - 0.5) * 0.08;
      pos.push(x - sa * ww, y + ruff, z + ca * ww, x + sa * ww, y - ruff, z - ca * ww);
      const c = [0.42 * g, 0.52 * g, 0.5 * g];
      col.push(c[0], c[1], c[2], 1, c[0], c[1], c[2], 1);
    }
    for (let k = 0; k < 2; k++) {
      const i0 = base + k * 2;
      idx.push(i0, i0 + 1, i0 + 3, i0, i0 + 3, i0 + 2);
    }
  }
  return twoSided(scene, 'wild:dress:kale', pos, col, idx);
}

/** A driftwood log, unit length along x, unit diameter: a bleached, tapering, faceted bole. */
function driftLog(scene: Scene): Mesh {
  const pos: number[] = [];
  const col: number[] = [];
  const idx: number[] = [];
  const SIDES = 7;
  const rings = 4;
  for (let k = 0; k <= rings; k++) {
    const t = k / rings;
    const rad = 0.5 * (1 - 0.35 * t) * (1 + 0.08 * Math.sin(t * 9));
    for (let s = 0; s < SIDES; s++) {
      const a = (s / SIDES) * Math.PI * 2;
      const rr = rad * (0.9 + 0.2 * hash2(k, s, 3311));
      pos.push(t - 0.5, Math.sin(a) * rr, Math.cos(a) * rr);
      const v = 0.6 + 0.12 * hash2(k, s, 3313);
      col.push(v * 1.02, v, v * 0.93, 1);
    }
  }
  for (let k = 0; k < rings; k++) {
    for (let s = 0; s < SIDES; s++) {
      const s1 = (s + 1) % SIDES;
      const a = k * SIDES + s;
      const b = k * SIDES + s1;
      const c = (k + 1) * SIDES + s1;
      const d = (k + 1) * SIDES + s;
      idx.push(a, c, b, a, d, c);
    }
  }
  // the ends: flat caps, the cut darker
  for (const [k, sgn] of [[0, -1], [rings, 1]] as [number, number][]) {
    const ci = pos.length / 3;
    pos.push(k / rings - 0.5, 0, 0);
    col.push(0.45, 0.42, 0.37, 1);
    for (let s = 0; s < SIDES; s++) {
      const s1 = (s + 1) % SIDES;
      if (sgn > 0) idx.push(ci, k * SIDES + s, k * SIDES + s1);
      else idx.push(ci, k * SIDES + s1, k * SIDES + s);
    }
  }
  const nrm: number[] = new Array(pos.length).fill(0);
  VertexData.ComputeNormals(pos, idx, nrm);
  const m = new BMesh('wild:dress:driftwood', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.colors = col;
  vd.indices = idx;
  vd.applyToMesh(m);
  m.isPickable = false;
  m.receiveShadows = true;
  return m;
}

/**
 * Dress the place's water edges; null when it has none to dress. `month` 1..12
 * colours the reeds (green in summer, buff in winter, plumes from July).
 */
export function buildDressing(scene: Scene, L: WildLayout, terrain: WildTerrain, fields: WildFields, month: number): WildDressing | null {
  const t0 = performance.now();
  const mat = settlementKit(scene).detailMat;
  const reedM: number[] = [];
  const kaleM: number[] = [];
  const woodM: number[] = [];
  const r = rngOf(9011);
  // (and off the landmark's blocks: no reed stands up through a jetty, a raft or a stilt hut, S1b)
  const blocks = (L.landmark?.massing ?? []).map((m) => {
    const t = ((m.yaw ?? L.landmark!.yaw) * Math.PI) / 180;
    return { x: m.x, z: m.z, c: Math.cos(t), s: Math.sin(t), hw: m.w / 2 + 1.2, hd: m.d / 2 + 1.2 };
  });
  const onBlock = (x: number, z: number): boolean =>
    blocks.some((b) => Math.abs((x - b.x) * b.c + (z - b.z) * b.s) < b.hw && Math.abs(-(x - b.x) * b.s + (z - b.z) * b.c) < b.hd);
  // (and no reed in a settlement's built ground: its footprints, courts, setts, PLAN_WILD W2)
  const keepOff = (x: number, z: number): boolean => !terrain.onMap(x, z) || fields.roadEdge(x, z) < 1.2 || fields.pathEdge(x, z) < 0.6 || onBlock(x, z) || (fields.built !== null && fields.builtOpenAt(x, z, 1.5) < 0.5);
  const put = (arr: number[], s: Vector3, yaw: number, tilt: number, x: number, y: number, z: number) => {
    const ta = r() * Math.PI * 2;
    const q = Quaternion.RotationAxis(new Vector3(Math.cos(ta), 0, Math.sin(ta)), tilt).multiply(Quaternion.RotationAxis(Vector3.Up(), yaw));
    Matrix.Compose(s, q, new Vector3(x, y, z)).copyToArray(arr, arr.length);
  };

  // --- reeds round the fen pools (and a reed-bed lake) ----------------------
  const reedy = L.water.filter((w) => w.poly && w.poly.length > 2 && (w.kind === 'fen' || (w.kind === 'lake' && L.lake_shore === 'reed')));
  for (const w of reedy) {
    const poly = w.poly as XZ[];
    // which way is out: the pool's centroid
    let cx = 0;
    let cz = 0;
    for (const [x, z] of poly) {
      cx += x / poly.length;
      cz += z / poly.length;
    }
    for (let i = 0; i < poly.length && reedM.length < 16 * 4000; i++) {
      const [ax, az] = poly[i];
      const [bx, bz] = poly[(i + 1) % poly.length];
      const len = Math.hypot(bx - ax, bz - az);
      const nn = Math.max(1, Math.ceil(len / 0.9));
      for (let k = 0; k < nn; k++) {
        const t = (k + r()) / nn;
        const px = ax + (bx - ax) * t;
        const pz = az + (bz - az) * t;
        // gaps: a drinking place, a stretch of open mud
        if (hash2(Math.round(px / 4), Math.round(pz / 4), 3321) < 0.22) continue;
        const ox = px - cx;
        const oz = pz - cz;
        const ol = Math.hypot(ox, oz) || 1;
        for (let q = 0; q < 2; q++) {
          // mostly just outside the edge, some standing in the shallows
          const d = -0.6 + r() * r() * 3.2;
          const x = px + (ox / ol) * d + (r() - 0.5) * 0.8;
          const z = pz + (oz / ol) * d + (r() - 0.5) * 0.8;
          if (keepOff(x, z)) continue;
          const g = terrain.heightAt(x, z);
          const y = Math.max(g, w.level - 0.25) - 0.05;
          const h = 1.5 + r() * 0.9;
          put(reedM, new Vector3(h * (0.9 + r() * 0.4), h, h * (0.9 + r() * 0.4)), r() * Math.PI * 2, (r() - 0.5) * 0.12, x, y, z);
        }
      }
    }
  }


  // --- the river's margin: reed in the shallows, sedge up the bank ----------
  // (the banks were bare turf to the water's edge, user 10-18). A bank is a run of
  // patches: a bed of reed standing in the water, sedge thinning up the slope, the
  // slack inside of a bend left to its gravel and the cut bank to its earth.
  for (const b of riverBankSamples(L, terrain, 1.2)) {
    if (reedM.length >= 16 * 3600) break;
    const reedP = bankPatch(b.x, b.z, 9, 6201);
    // beds, with open water-stairs between (a patch ~9 m long, about two in three)
    if (reedP < 0.34) continue;
    const bed = (reedP - 0.34) / 0.66;
    const slackGravel = b.inside > 0.55;
    const nn = slackGravel ? 1 : 2;
    for (let q = 0; q < nn; q++) {
      const sedge = r() < 0.4;
      // reed stands from just inside the waterline to a hand out; sedge reaches up the bank
      const d = sedge ? b.dw + 0.3 + r() * r() * 2.4 : b.dw - 0.5 + r() * 1.1;
      const x = b.x + b.nx * d + b.tx * (r() - 0.5) * 1.2;
      const z = b.z + b.nz * d + b.tz * (r() - 0.5) * 1.2;
      if (keepOff(x, z) || b.steep > 0.8 && !sedge) continue;
      if (r() > 0.45 + 0.5 * bed) continue;
      const g = terrain.heightAt(x, z);
      const y = Math.max(g, b.level - 0.22) - 0.05;
      const h = sedge ? 0.55 + r() * 0.5 : 1.1 + r() * 0.8;
      put(reedM, new Vector3(h * (0.9 + r() * 0.5), h, h * (0.9 + r() * 0.5)), r() * Math.PI * 2, (r() - 0.5) * 0.14, x, y, z);
    }
  }

  // --- the coast: driftwood on the wrack and the ridge, sea-kale on the shingle
  // (none on a settlement's shore: its dressing owns what lies there, PLAN_WILD D3)
  if (L.sea_level !== null && fields.beachW > 0 && !fields.built) {
    const reach = L.heart + 110;
    const [ccx, ccz] = L.center;
    const step = 2.5;
    const shingle = fields.shingly;
    for (let z = ccz - reach; z <= ccz + reach; z += step) {
      for (let x = ccx - reach; x <= ccx + reach; x += step) {
        const jx = x + (hash2(Math.round(x * 3), Math.round(z * 3), 3331) - 0.5) * step;
        const jz = z + (hash2(Math.round(x * 3), Math.round(z * 3), 3333) - 0.5) * step;
        if (keepOff(jx, jz)) continue;
        const co = fields.coastAt(jx, jz);
        const h = hash2(Math.round(jx * 5), Math.round(jz * 5), 3335);
        const g = terrain.heightAt(jx, jz);
        if (g < L.sea_level + 0.2) continue;
        if (co.wrack > 0.35 && h < 0.03 + 0.02 * co.wrack) {
          const len = 1.2 + r() * r() * 4.5;
          const dia = 0.12 + r() * 0.22 * Math.min(1, len / 3);
          put(woodM, new Vector3(len, dia, dia * (0.85 + r() * 0.3)), r() * Math.PI, (r() - 0.5) * 0.12, jx, g + dia * 0.18, jz);
          // a root-crown or a branch now and then
          if (r() < 0.3) put(woodM, new Vector3(len * 0.35, dia * 0.6, dia * 0.6), r() * Math.PI, (r() - 0.5) * 0.5, jx + (r() - 0.5) * len * 0.5, g + dia * 0.4, jz + (r() - 0.5) * len * 0.5);
          continue;
        }
        if (shingle && co.ridge > 0.45 && h > 0.965) {
          const s = 0.6 + r() * 0.7;
          put(kaleM, new Vector3(s, s * (0.8 + r() * 0.4), s), r() * Math.PI * 2, (r() - 0.5) * 0.15, jx, g - 0.02, jz);
          continue;
        }
        if (co.ridge > 0.3 && h < 0.006) {
          const len = 1.5 + r() * 3;
          const dia = 0.15 + r() * 0.2;
          put(woodM, new Vector3(len, dia, dia), r() * Math.PI, (r() - 0.5) * 0.2, jx, g + dia * 0.2, jz);
        }
      }
    }
  }

  const meshes: Mesh[] = [];
  const casters: Mesh[] = [];
  const own: Mesh[] = [];
  const make = (src: Mesh, arr: number[], cast: boolean) => {
    own.push(src);
    if (!arr.length) {
      src.setEnabled(false);
      return;
    }
    src.material = mat;
    src.thinInstanceSetBuffer('matrix', new Float32Array(arr), 16, true);
    src.thinInstanceRefreshBoundingInfo(false);
    meshes.push(src);
    if (cast) casters.push(src);
  };
  if (reedM.length) make(reedClump(scene, month), reedM, false);
  if (kaleM.length) make(kaleClump(scene), kaleM, false);
  if (woodM.length) make(driftLog(scene), woodM, true);
  if (!meshes.length) {
    for (const m of own) m.dispose();
    return null;
  }
  console.info(`[wild] dressing: ${reedM.length / 16} reed clumps, ${kaleM.length / 16} kale, ${woodM.length / 16} driftwood in ${Math.round(performance.now() - t0)} ms`);
  return {
    meshes,
    casters,
    dispose() {
      for (const m of own) m.dispose();
    },
  };
}
