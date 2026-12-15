import type { Scene } from '@babylonjs/core';
import { Color3, Mesh, StandardMaterial, VertexData } from '@babylonjs/core';
import { addCloudShadow } from '../../render/cloudShadow';
import type { SnowState } from '../../render/snowCover';
import { addSnow } from '../../render/snowCover';
import type { WildWater, XZ } from './layout';
import type { FarRiver, WildTerrain } from './terrain';

/**
 * (PLAN_CT2 R6 follow-up; user 11-18, crown_ab9 v12 far: "the rivers continue now but the banks don't?") THE FAR
 * REACHES' BANKS. A river carried on past the map to the horizon (terrain.carryRivers) is a ribbon over the far
 * ring's coarse land: the map's own reaches have a bare-earth lip along the water and reeds in the shallows
 * (ground field, dressing: all sampled on the map), the far ones had water to the grass's very edge. Each side of
 * the water, off the map, a strip of the same dark bank earth runs on with it, a hand over the water's own surface
 * and growing with the distance as the ribbon does (so it does not thin to a flicker under the fog).
 */
const BANK = new Color3(0.13, 0.095, 0.06);

export function buildFarBanks(scene: Scene, terrain: WildTerrain, far: Map<WildWater, FarRiver>, snow: SnowState): Mesh | null {
  const pos: number[] = [];
  const nrm: number[] = [];
  const idx: number[] = [];
  const offMap = (x: number, z: number): number => {
    const cx = Math.min(terrain.x1, Math.max(terrain.x0, x));
    const cz = Math.min(terrain.z1, Math.max(terrain.z0, z));
    return Math.hypot(x - cx, z - cz);
  };
  for (const [w, fr] of far) {
    const line = fr.line;
    if (!w.width || line.length < 2) continue;
    // resampled as the water's own ribbon is (water.ts riverMesh: every 2 m on the map, coarser as it goes out, to 30 m)
    const pts: XZ[] = [];
    const lvs: number[] = [];
    for (let i = 0; i + 1 < line.length; i++) {
      const [ax, az] = line[i];
      const [bx, bz] = line[i + 1];
      const L = Math.hypot(bx - ax, bz - az);
      const n = Math.max(1, Math.ceil(L / Math.min(30, 2 + offMap((ax + bx) / 2, (az + bz) / 2) * 0.05)));
      for (let k = 0; k < n; k++) {
        pts.push([ax + ((bx - ax) * k) / n, az + ((bz - az) * k) / n]);
        lvs.push(fr.levels[i] + ((fr.levels[i + 1] - fr.levels[i]) * k) / n);
      }
    }
    pts.push(line[line.length - 1]);
    lvs.push(fr.levels[fr.levels.length - 1]);
    // the strips run only where the ribbon is off the map (on it the ground field's own bank is drawn)
    const off = pts.map((p) => offMap(p[0], p[1]));
    for (const side of [1, -1]) {
      let prev = -1;
      for (let i = 0; i < pts.length; i++) {
        const a = pts[Math.max(0, i - 1)];
        const b = pts[Math.min(pts.length - 1, i + 1)];
        const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
        const tx = (b[0] - a[0]) / l;
        const tz = (b[1] - a[1]) / l;
        // (review) the carved channel's half width: the far ring's own bank rises from the water here (terrain farHeight),
        // so a strip starting at the ribbon's buried margin left a band of grass between water and bank
        const hw = w.width / 2;
        const bw = 2.6 + Math.min(14, off[i] * 0.014);
        const nx = -tz * side;
        const nz = tx * side;
        // (review) each bank side is cut at the map's rim by its OWN vertices: an oblique river's one bank leaves the
        // map before its centre line does, the other after, and a strip over the on-map ground would float on it
        const x0 = pts[i][0] + nx * (hw - 0.4);
        const z0 = pts[i][1] + nz * (hw - 0.4);
        const x1 = pts[i][0] + nx * (hw + bw);
        const z1 = pts[i][1] + nz * (hw + bw);
        if (offMap(x0, z0) <= 0 || offMap(x1, z1) <= 0) {
          prev = -1;
          continue;
        }
        const v = pos.length / 3;
        // the lip lies on the land (the ring's own surface, a hand over it): the far channel's banks stand above the
        // water, so a strip at the water's level would lie buried. It starts a little inside the ribbon's edge.
        // above the water ribbon where the two overlap (water.ts lifts an off-map ribbon to the centre's surface + 0.10)
        const rib = terrain.surfaceAt(pts[i][0], pts[i][1]) + 0.14;
        const y0 = Math.max(lvs[i] + 0.05, terrain.surfaceAt(x0, z0) + 0.08, rib);
        const y1 = Math.max(lvs[i] + 0.05, terrain.surfaceAt(x1, z1) + 0.08, rib);
        pos.push(x0, y0, z0, x1, y1, z1);
        nrm.push(0, 1, 0, 0, 1, 0);
        if (prev >= 0) idx.push(prev, prev + 1, v, prev + 1, v + 1, v);
        prev = v;
      }
    }
  }
  if (!pos.length) return null;
  const m = new Mesh('wild:farBank', scene);
  const vd = new VertexData();
  vd.positions = pos;
  vd.normals = nrm;
  vd.indices = pos.length / 3 > 65535 ? new Uint32Array(idx) : idx;
  vd.applyToMesh(m);
  const mat = new StandardMaterial('mat:wild:farBank', scene);
  mat.diffuseColor = BANK;
  mat.specularColor = Color3.Black();
  mat.ambientColor = Color3.White();
  mat.backFaceCulling = false;
  addSnow(mat, snow, { hold: 1 });
  addCloudShadow(mat, { outdoorOnly: true });
  m.material = mat;
  m.isPickable = false;
  m.freezeWorldMatrix();
  return m;
}
