import { Mesh, MeshBuilder, type Scene } from '@babylonjs/core';
import { WX, archAlpha } from './archSurface';
import { castleLook, type StructureOutput } from './settlementBuildings';
import { roadWidth } from './settlementLand';
import { WALL, settlementKit } from './settlementKit';
import { STONE, createArchRing, createBatterPrism, createDrum } from './settlementMeshes';
import type { SettlementLayout } from '../net/BackendAPI';
import { hoardRing, hoardRun, posternHit, sallyDoor, type TimberPut } from './timberWorks';

/**
 * THE TOWN WALL (PLAN_CT2 T6a): the layout's `walls` (backend town_plan.walls_out) drawn in the town scene, in the
 * castle's stone and its kit (the same wall material, batter prism, drums and arch rings as the castle's curtain in
 * settlementBuildings), scaled down: a town curtain is lower and thinner than a castle's.
 *   - kind 'wall': stone, stepped on the ground in ~4 m courses (as the castle's wallCourses: never floating, never
 *     buried), a wall-walk with merlons outward and a low inner parapet; drum towers; a gatehouse with its passage
 *     where a gate's street runs through, its leaves standing open; a postern as an opening under a lintel.
 *   - kind 'ditch' (level 1, "ditch and palisade"): timber stakes, timber towers, posts and leaves at the gates. The
 *     town's ground digs no ditch today (town_plan.heightfield has none), so none is drawn.
 *   - a dormant line (`built` false) is a line on the map only: nothing drawn.
 * THE SHARED ARC ONCE (PLAN_CT CT-6): a line that is the castle's arc (`castle_arc`) draws nothing - the castle's own
 * curtain is that wall - and the towers the castle stands there itself (`castle_tower`, `castle_line`) are left to it.
 * The wall stops at a river's bank and at the moat's outer lip where walls_out ends it (no water gate is served).
 * Its pieces join the footprints (the ground's dark foot, the dressing's clearances) and the revetments' walk edges,
 * its gates their gaps: a walk crosses the wall only through a gate (SettlementTier.dryRoute).
 */
type V3 = [number, number, number];
type RGB = readonly [number, number, number];
type StagedWalls = NonNullable<SettlementLayout['walls']> & { build_stage?: number; work_condition?: number };
const H_WALL = 5.2; // m: a town curtain (the castle's curtain stands 6.6)
const T_WALL = 1.7;
const STEP = 0.6; // the castle's WALL_STEP
const TIMBER: RGB = [0.4, 0.29, 0.19];

class Bucket {
  readonly mats: number[] = [];
  readonly cols: number[] = [];
  constructor(readonly mesh: Mesh) {
    mesh.isPickable = false;
  }
  /** An instance by its x axis (horizontal), sizes and centre; z = x cross up. */
  put(ax: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void {
    const az: V3 = [-ax[2], 0, ax[0]];
    this.mats.push(ax[0] * sx, 0, ax[2] * sx, 0, 0, sy, 0, 0, az[0] * sz, 0, az[2] * sz, 0, p[0], p[1], p[2], 1);
    this.cols.push(col[0], col[1], col[2], col[3] ?? 1);
  }
  /** An instance by any two axes (ax, ay; z = ax cross ay), as settlementBuildings' Bucket. */
  put3(ax: V3, ay: V3, sx: number, sy: number, sz: number, p: V3, col: readonly number[]): void {
    const az: V3 = [ax[1] * ay[2] - ax[2] * ay[1], ax[2] * ay[0] - ax[0] * ay[2], ax[0] * ay[1] - ax[1] * ay[0]];
    this.mats.push(ax[0] * sx, ax[1] * sx, ax[2] * sx, 0, ay[0] * sy, ay[1] * sy, ay[2] * sy, 0, az[0] * sz, az[1] * sz, az[2] * sz, 0, p[0], p[1], p[2], 1);
    this.cols.push(col[0], col[1], col[2], col[3] ?? 1);
  }
  commit(): void {
    if (!this.mats.length) return void this.mesh.setEnabled(false);
    this.mesh.thinInstanceSetBuffer('matrix', new Float32Array(this.mats), 16);
    this.mesh.thinInstanceSetBuffer('color', new Float32Array(this.cols), 4);
  }
}

const h01 = (x: number, z: number) => {
  const n = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
  return n - Math.floor(n);
};

const inPoly = (poly: [number, number][], x: number, z: number) => {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, zi] = poly[i];
    const [xj, zj] = poly[j];
    if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) c = !c;
  }
  return c;
};

/** Draw the town wall; its meshes, footprints and walk edges and gaps are added to `built`. Null when none stands. */
export function buildTownWall(
  scene: Scene, layout: SettlementLayout, groundAt: (x: number, z: number) => number, built: StructureOutput,
): { meshes: Mesh[]; instances: number } | null {
  const w = layout.walls as StagedWalls | null | undefined;
  const stage = w?.build_stage != null ? Math.max(0, Math.min(3, Math.floor(w.build_stage))) : null;
  if (!w || (w.built === false && stage == null) || !(w.line ?? w.lines)?.length) return null;
  const isBuilt = w.built !== false;
  const [decayed, ruined] = [isBuilt && w.work_condition != null && w.work_condition < 40, isBuilt && w.work_condition != null && w.work_condition <= 0];
  const [stagingPalisade, stagingStone, stone] = [!isBuilt && stage != null, isBuilt && w.kind === 'ditch' && stage != null, isBuilt && w.kind !== 'ditch'];
  const tone = ruined ? 0.72 : decayed ? 0.84 : 1;
  const merlonSkip = (x: number, z: number, k: number) => decayed && h01(x + k * 3.1, z + k * 5.7) < (ruined ? 0.55 : 0.3);
  const kit = settlementKit(scene);
  const look = castleLook(layout.buildings.find((b) => b.name === 'Keep'));
  const wx = (c: number) => (look.weather ? c : WX.NONE);
  const col = (t: RGB, layer: number, x: number, z: number, cls: number = WX.FOOT): number[] => {
    const j = (0.93 + h01(x * 0.37, z * 0.71) * 0.12) * tone;
    return [t[0] * j, t[1] * j, t[2] * j, archAlpha(layer, wx(cls))];
  };
  const sCol = (x: number, z: number, cls?: number) => col(look.wallTint, look.wall, x, z, cls);
  const wood = (x: number, z: number) => col(TIMBER, WALL.BOARD, x, z, WX.NONE);
  const mk = (m: Mesh, mat = kit.wallMat) => ((m.material = mat), new Bucket(m));
  const box = mk(MeshBuilder.CreateBox('townWall:stone', { size: 1 }, scene));
  const batter = mk(createBatterPrism(scene, 'townWall:batter'));
  const drum = mk(createDrum(scene, 'townWall:drums', 16));
  const drumFoot = mk(createDrum(scene, 'townWall:drumFoot', 16, 0.86));
  const ring = mk(createArchRing(scene, 'townWall:rings'), kit.detailMat);
  const stake = mk(createDrum(scene, 'townWall:stakes', 6));
  const tip = mk(createDrum(scene, 'townWall:stakeTips', 6, 0));
  // (PLAN_CT2 W1) gates shut by war: the stone wall and its towers hang their timber hoardings (timberWorks)
  const roofs = mk(MeshBuilder.CreateBox('townWall:hoardRoofs', { size: 1 }, scene), kit.roofMat);
  const hoard = stone && w.shut === true;
  const timberPut: TimberPut = (roof, ax, ay, sx, sy, sz, p, c) => (roof ? roofs : box).put3(ax, ay, sx, sy, sz, p, c);
  const poly = w.poly ?? [];
  const arcKeys = new Set((w.castle_arc ?? []).map((l) => JSON.stringify(l)));
  const lines = (w.line ?? w.lines ?? []).filter((l) => l.length >= 2 && !arcKeys.has(JSON.stringify(l)));
  const rect = (x: number, z: number, ux: number, uz: number, hw: number, hl: number) => {
    if (isBuilt) built.footprints.rects.push({ x, z, ux, uz, vx: -uz, vz: ux, hw, hl });
  };

  // --- the gates: each where its street runs through, the passage along the street ---------------------------
  const roads = layout.roads ?? [];
  // (a gatehouse stands square to its wall: the passage across the nearest wall within 4 m - a street meeting the
  // wall at a slant still runs through it; a gate standing off the wall, at a bridgehead, takes its street's line)
  const nearest = (x: number, z: number, segs: [number, number, number, number][]) => {
    let best = Infinity;
    let dir: [number, number] | null = null;
    for (const [x1, z1, x2, z2] of segs) {
      const dx = x2 - x1;
      const dz = z2 - z1;
      const L2 = dx * dx + dz * dz;
      if (L2 < 0.01) continue;
      const t = Math.max(0, Math.min(1, ((x - x1) * dx + (z - z1) * dz) / L2));
      const d = Math.hypot(x1 + dx * t - x, z1 + dz * t - z);
      if (d < best) [best, dir] = [d, [dx / Math.sqrt(L2), dz / Math.sqrt(L2)]];
    }
    return { best, dir };
  };
  const wallSegs = lines.flatMap((l) => l.slice(1).map((q, i) => [l[i][0], l[i][1], q[0], q[1]] as [number, number, number, number]));
  const roadSegs = roads.map((r) => [r.x1, r.z1, r.x2, r.z2] as [number, number, number, number]);
  const gates = (w.gates ?? []).map((g) => {
    const onWall = nearest(g.x, g.z, wallSegs);
    // (user 11-19 ct47) a castle's gate at its bridge: the passage along the bridge's axis (db/palisade.py `_gate_off`)
    const { best, dir } = g.bridge_axis
      ? { best: 0, dir: [Math.cos((g.bearing_deg * Math.PI) / 180), Math.sin((g.bearing_deg * Math.PI) / 180)] as [number, number] }
      : onWall.best < 4 && onWall.dir
      ? { best: 0, dir: [-onWall.dir[1], onWall.dir[0]] as [number, number] }
      : nearest(g.x, g.z, roadSegs);
    const big = g.kind === 'gate';
    // (PLAN_SALLY D10) a sally door is a man's width, before the passage's floor
    const door = g.kind === 'sally';
    const pw = door ? 1.2 : Math.min(5.0, Math.max(big ? 3.4 : 2.4, roadWidth(g.road_type === 'bridge' ? 'street' : g.road_type) + 0.6));
    // its half-width along the wall ((S2 review) a timber sally door's: clear of its frame posts, sallyDoor's 0.26 m)
    const half = big ? pw / 2 + (stone ? 2.6 : 0.4) : door && !stone ? pw / 2 + 0.26 : pw / 2;
    // shut by war: the castle's own gate at the castle stage (layout.castle_shut), the town's at the town stage
    const shut = g.castle_gate ? layout.castle_shut === true : w.shut === true;
    return { g, big, door, shut, pw, half, dir: best < 8 ? dir : null };
  });

  // --- the wall, line by line, cut at its gates, in ~4 m stepped courses --------------------------------------
  let walls = 0;
  // (PLAN_CT2 PAL review S2) an unwalled castle's shared arc drawn as the town's (db/palisade.py `ward_arcs`): its
  // country side is the side off the ward it bounds (the town's poly holds the castle's moat 3 m out), and in a siege
  // of the castle (layout.besieged, the gates not shut) it hangs the castle's hoardings
  const wardKeys = new Set((w.ward_arcs ?? []).map((l) => JSON.stringify(l)));
  const wardPoly = w.ward_poly ?? [];
  const wardMid = wardPoly.reduce((m, p) => [m[0] + p[0] / wardPoly.length, m[1] + p[1] / wardPoly.length], [0, 0]);
  const arcSegs = lines.filter((l) => wardKeys.has(JSON.stringify(l)))
    .flatMap((l) => l.slice(1).map((q, i) => [l[i][0], l[i][1], q[0], q[1]] as [number, number, number, number]));
  const besieged = stone && layout.besieged === true;
  for (const line of lines) {
    const onArc = wardPoly.length >= 3 && wardKeys.has(JSON.stringify(line));
    const side = onArc ? wardPoly : poly;
    for (let i = 0; i + 1 < line.length; i++) {
      const [ax, az] = line[i];
      const [bx, bz] = line[i + 1];
      const L = Math.hypot(bx - ax, bz - az);
      if (L < 0.2) continue;
      const ux = (bx - ax) / L;
      const uz = (bz - az) / L;
      // the open intervals along this segment (its gates), then the runs between them
      const cuts: [number, number][] = [];
      for (const q of gates) {
        let s = (q.g.x - ax) * ux + (q.g.z - az) * uz;
        const on = (q.g.x - ax) * -uz + (q.g.z - az) * ux;
        const off = Math.abs(on);
        let hw = q.half;
        // (a passage on its bridge's axis, at a slant to the wall: cut where the gatehouse crosses the wall's line)
        const vn = q.g.bridge_axis && q.dir ? q.dir[0] * -uz + q.dir[1] * ux : 0;
        if (Math.abs(vn) > 0.5) {
          s -= (on / vn) * (q.dir![0] * ux + q.dir![1] * uz);
          hw = q.half / Math.abs(vn);
        }
        if (off < 4 && s > -hw && s < L + hw) cuts.push([s - hw, s + hw]);
      }
      cuts.sort((p, q) => p[0] - q[0]);
      const runs: [number, number][] = [];
      let s0 = i > 0 ? -T_WALL / 2 : 0; // (into the last segment's end: no notch at a bend)
      for (const [c0, c1] of cuts) {
        if (c0 > s0) runs.push([s0, Math.min(c0, L)]);
        s0 = Math.max(s0, c1);
      }
      if (s0 < L) runs.push([s0, L]);
      for (const [r0, r1] of runs) {
        const drawStone = stone || (stagingStone && stage! >= 1);
        const n = Math.max(1, Math.round((r1 - r0) / (drawStone ? 4 : 1e9)));
        if (isBuilt) built.revetEdges.push([ax + ux * r0, az + uz * r0, ax + ux * r1, az + uz * r1]);
        for (let k = 0; k < n; k++) {
          const a = r0 + ((r1 - r0) * k) / n;
          const l = (r1 - r0) / n;
          const cx = ax + ux * (a + l / 2);
          const cz = az + uz * (a + l / 2);
          rect(cx, cz, ux, uz, l / 2, T_WALL / 2 + 0.45);
          if (!drawStone) continue;
          let lo = Infinity;
          let sum = 0;
          for (let j = 0; j <= 6; j++) {
            for (const o of [-T_WALL / 2, 0, T_WALL / 2]) {
              const h = groundAt(ax + ux * (a + (l * j) / 6) - uz * o, az + uz * (a + (l * j) / 6) + ux * o);
              lo = Math.min(lo, h);
              sum += h / 21;
            }
          }
          const hRun = stagingStone ? (stage === 1 ? 1.6 : stage === 2 ? H_WALL * 0.55 : H_WALL) : H_WALL;
          const top = Math.round((sum + hRun) / STEP) * STEP;
          const foot = lo - 0.3;
          const ex: V3 = [ux, 0, uz];
          // which side is the country's: the parapet and merlons face it
          const out = inPoly(side, cx - uz * 3, cz + ux * 3) ? -1 : 1;
          const c = sCol(cx, cz);
          box.put(ex, l + 0.02, top - foot, T_WALL, [cx, (top + foot) / 2, cz], c);
          if (stone || stage! >= 2) batter.put(ex, l - 0.04, 1.4, T_WALL + 0.9, [cx, foot + 0.6, cz], sCol(cx, cz + 1));
          if (stagingStone) {
            if (stage! >= 2) {
              const [sx, sz, sh] = [cx - uz * out * (T_WALL / 2 + 0.85), cz + ux * out * (T_WALL / 2 + 0.85), top - lo + 0.9];
              box.put(ex, 0.14, sh, 0.14, [sx - ux * l * 0.4, lo + sh / 2, sz - uz * l * 0.4], wood(sx, sz));
              box.put(ex, l, 0.1, 0.55, [sx, lo + Math.min(sh - 0.7, 2.7), sz], wood(sz, sx));
              if (stage === 3) box.put(ex, 0.14, 0.14, T_WALL + 1.5, [cx, top - 0.3, cz], wood(cx, cz));
            }
            walls++;
            continue;
          }
          const px = cx - uz * out * (T_WALL / 2 - 0.2);
          const pz = cz + ux * out * (T_WALL / 2 - 0.2);
          const hc = sCol(cx, cz, WX.HIGH);
          box.put(ex, l, 0.55, 0.4, [px, top + 0.275, pz], hc);
          const m = Math.max(1, Math.floor(l / 1.45));
          for (let k2 = 0; k2 < m; k2++) {
            if (merlonSkip(cx, cz, k2)) continue;
            const t = ((k2 + 0.5) / m - 0.5) * l;
            box.put(ex, 0.72, 0.7, 0.4, [px + ux * t, top + 0.9, pz + uz * t], hc);
          }
          box.put(ex, l, 0.45, 0.3, [cx + uz * out * (T_WALL / 2 - 0.15), top + 0.22, cz - ux * out * (T_WALL / 2 - 0.15)], hc);
          if (ruined && k % 2 === 0) box.put(ex, 0.9, 0.48, 0.72, [cx - uz * out * (T_WALL * 0.85), foot + 0.54, cz + ux * out * (T_WALL * 0.85)], sCol(cx + 2, cz));
          if (hoard || (onArc && besieged)) hoardRun(timberPut, cx, cz, ux, uz, -uz * out, ux * out, l, top, T_WALL);
          walls++;
        }
        if (stagingPalisade) {
          const [step, baseH] = [[3.2, 0.95], [1.3, 1.9], [0.55, 1.75], [0.38, 2.75]][stage!];
          const diam = stage === 0 ? 0.18 : 0.28;
          for (let s = r0 + step * 0.5; s < r1; s += step) {
            const [x, z] = [ax + ux * s, az + uz * s];
            const [g, h] = [groundAt(x, z), baseH + h01(x, z) * 0.35];
            stake.put([ux, 0, uz], diam, h + 0.4, diam, [x, g + h / 2 - 0.2, z], wood(x, z));
            if (stage === 3) tip.put([ux, 0, uz], diam, 0.35, diam, [x, g + h + 0.18, z], wood(x, z));
          }
          if (stage === 0) for (let s = r0 + 4.5; s < r1 - 1; s += 9) {
            const [x, z] = [ax + ux * s - uz * 1.1, az + uz * s + ux * 1.1];
            box.put([ux, 0, uz], 2.2, 0.45, 0.75, [x, groundAt(x, z) + 0.22, z], wood(z, x));
          } else if (stage === 1 || stage === 2) {
            const [mx, mz] = [ax + ux * ((r0 + r1) / 2), az + uz * ((r0 + r1) / 2)];
            box.put([ux, 0, uz], r1 - r0, 0.14, 0.16, [mx, groundAt(mx, mz) + 0.9, mz], wood(mx, mz));
          }
        } else if (!stone && !(stagingStone && stage! >= 2)) {
          // a palisade: stakes a hand apart on their own ground, their points cut, a rail behind
          for (let s = r0 + 0.17; s < r1; s += 0.34) {
            if (ruined && h01(s * 1.7, r0) < 0.3) continue;
            const x = ax + ux * s;
            const z = az + uz * s;
            const g = groundAt(x, z);
            const h = 3.0 + h01(x, z) * 0.5;
            const d = 0.3 + h01(z, x) * 0.06;
            stake.put([ux, 0, uz], d, h + 0.5, d, [x, g - 0.5 + (h + 0.5) / 2, z], wood(x, z));
            tip.put([ux, 0, uz], d, 0.4, d, [x, g + h + 0.2, z], wood(x, z));
          }
          if (stagingStone && stage === 0) for (let s = r0 + 4; s < r1 - 1; s += 8) {
            const [x, z] = [ax + ux * s - uz * 1.3, az + uz * s + ux * 1.3];
            box.put([ux, 0, uz], 1.9, 0.65, 1.0, [x, groundAt(x, z) + 0.32, z], sCol(x, z));
          }
        }
      }
    }
  }

  // --- the towers (the castle's own left to it) ------------------------------------------------------------
  // (PLAN_CT2 T12, the user on castle_town3: "too many towers ... or too big? Just doesn't quite look proportional")
  // a town wall's tower is a D, lower and slighter than a castle's: its round front stands out from the wall's
  // country face, its flat back flush with the town side, open-backed (no parapet over the town); it rises ~2.5 m
  // over the wall-walk. A timber tower keeps its stage on posts.
  const D_TOWER: Record<string, number> = { interval: 6.0, corner: 6.6, end: 6.4, junction: 6.8 };
  const D_TIMBER: Record<string, number> = { interval: 2.94, corner: 3.5, end: 3.36, junction: 3.78 }; // (as before)
  for (const t of w.towers ?? []) {
    if (t.castle_tower || t.castle_line) continue;
    if (gates.some((q) => Math.hypot(q.g.x - t.x, q.g.z - t.z) < q.half + 2)) continue;
    const d = stone ? D_TOWER[t.kind] ?? 6.0 : D_TIMBER[t.kind] ?? 3.08;
    const ex: V3 = [1, 0, 0];
    if (stagingPalisade) {
      if (stage! < 2) continue;
      const [g0, th, hd] = [groundAt(t.x, t.z), stage === 2 ? 2.6 : 4.2, d * 0.45];
      for (const sx of [-1, 1]) for (const sz of [-1, 1]) box.put(ex, 0.22, th, 0.22, [t.x + sx * hd, g0 + th / 2, t.z + sz * hd], wood(t.x + sx, t.z + sz));
      box.put(ex, d, 0.16, d, [t.x, g0 + th - 0.1, t.z], wood(t.z, t.x));
      continue;
    }
    if (stagingStone && stage! >= 2) {
      const [dd, g0, th] = [D_TOWER[t.kind] ?? 6.0, groundAt(t.x, t.z), stage === 2 ? H_WALL * 0.58 : H_WALL + 1.2];
      if (isBuilt) built.footprints.discs.push({ x: t.x, z: t.z, r: dd * 0.55 });
      drum.put(ex, dd, th + 0.4, dd, [t.x, g0 + th / 2 - 0.2, t.z], sCol(t.x, t.z));
      continue;
    }
    if (!stone) {
      let lo = Infinity;
      let sum = 0;
      for (let k = 0; k < 8; k++) {
        const h = groundAt(t.x + Math.cos(k * 0.785) * d * 0.55, t.z + Math.sin(k * 0.785) * d * 0.55);
        lo = Math.min(lo, h);
        sum += h / 8;
      }
      const top = Math.round((sum + 4.6) / STEP) * STEP; // (a stage over the stakes)
      if (isBuilt) built.footprints.discs.push({ x: t.x, z: t.z, r: d * 0.58 });
      // a timber tower: a boarded stage on posts, a railed top
      box.put(ex, d, top - lo + 0.3, d, [t.x, (top + lo - 0.3) / 2, t.z], wood(t.x, t.z));
      box.put(ex, d + 1.2, 0.5, d + 1.2, [t.x, top + 0.25, t.z], wood(t.z, t.x));
      continue;
    }
    if (t.drum) {
      // (rule-2 town: an END or JUNCTION tower is a full castle drum, as round 3 drew it - ct01 "a tower at the end of the wall")
      const dd = D_TOWER[t.kind] ?? 6.4;
      let dlo = Infinity;
      let dsum = 0;
      for (let k = 0; k < 8; k++) {
        const h = groundAt(t.x + Math.cos(k * 0.785) * dd * 0.55, t.z + Math.sin(k * 0.785) * dd * 0.55);
        dlo = Math.min(dlo, h);
        dsum += h / 8;
      }
      const dtop = Math.round((dsum + H_WALL + 2.4) / STEP) * STEP;
      built.footprints.discs.push({ x: t.x, z: t.z, r: dd * 0.58 });
      drumFoot.put(ex, dd * 1.16, 2.4, dd * 1.16, [t.x, dlo + 0.8, t.z], sCol(t.x, t.z));
      drum.put(ex, dd, dtop - dlo + 0.4, dd, [t.x, (dtop + dlo - 0.4) / 2, t.z], sCol(t.x, t.z));
      drum.put(ex, dd * 1.1, 0.9, dd * 1.1, [t.x, dtop + 0.45, t.z], sCol(t.x, t.z, WX.HIGH));
      const dn = Math.max(6, Math.floor((Math.PI * dd * 1.1) / 1.5));
      for (let k = 0; k < dn; k++) {
        if (merlonSkip(t.x, t.z, k)) continue;
        const a = ((k + 0.5) / dn) * Math.PI * 2;
        const r = dd * 0.55 - 0.2;
        box.put([-Math.sin(a), 0, Math.cos(a)], 0.72, 0.7, 0.42, [t.x + Math.cos(a) * r, dtop + 1.25, t.z + Math.sin(a) * r], sCol(t.x, t.z, WX.HIGH));
      }
      continue;
    }
    // the wall it stands on (its line within 4 m), and the country side of it
    // (a tower on the castle's arc - its junction ends too - stands across the arc, out from the ward)
    const tArc = wardPoly.length >= 3 && arcSegs.length > 0 && nearest(t.x, t.z, arcSegs).best < 4;
    const onWall = nearest(t.x, t.z, tArc ? arcSegs : wallSegs);
    const [ax, az] = onWall.best < 4 && onWall.dir ? onWall.dir : [1, 0];
    let ox = -az;
    let oz = ax; // across the wall
    // (an arc tower's out is away from the ward's middle: a junction stands off the straightened ring, where a 3 m
    // probe can land either side of it)
    if (tArc ? ox * (t.x - wardMid[0]) + oz * (t.z - wardMid[1]) < 0 : inPoly(poly, t.x + ox * 3, t.z + oz * 3)) [ox, oz] = [-ox, -oz];
    // the round front centred on the wall's country face; the flat back from there to the town face
    const fx = t.x + ox * (T_WALL / 2);
    const fz = t.z + oz * (T_WALL / 2);
    const back = d / 2 + 0.02; // (its depth on the town side of the front's centre: the half-round wholly in it)
    let lo = Infinity;
    let sum = 0;
    for (let k = 0; k < 8; k++) {
      const h = groundAt(fx + Math.cos(k * 0.785) * d * 0.55, fz + Math.sin(k * 0.785) * d * 0.55);
      lo = Math.min(lo, h);
      sum += h / 8;
    }
    const walk = Math.round((sum + H_WALL) / STEP) * STEP;
    const top = walk + 1.6; // (+ its cap and merlons: ~2.5-3 m over the walk)
    const c = sCol(t.x, t.z);
    const hc = sCol(t.x, t.z, WX.HIGH);
    const ab: V3 = [-oz, 0, ox]; // the box's x axis along the wall, its z axis across it
    built.footprints.discs.push({ x: fx, z: fz, r: d * 0.55 });
    rect(fx - ox * back / 2, fz - oz * back / 2, -oz, ox, d / 2, back / 2);
    drumFoot.put(ex, d * 1.06, 2.0, d * 1.06, [fx, lo + 0.6, fz], c);
    drum.put(ex, d, top - lo + 0.4, d, [fx, (top + lo - 0.4) / 2, fz], c);
    box.put(ab, d, top - lo + 0.4, back, [fx - ox * back / 2, (top + lo - 0.4) / 2, fz - oz * back / 2], c);
    // its cap: a corbelled band round the front, merlons on the front's half-round only (open to the town)
    drum.put(ex, d * 1.08, 0.7, d * 1.08, [fx, top + 0.35, fz], hc);
    const n = Math.max(4, Math.floor((Math.PI * d * 0.54) / 1.5));
    const a0 = Math.atan2(oz, ox);
    for (let k = 0; k <= n; k++) {
      if (merlonSkip(fx, fz, k)) continue;
      const a = a0 - Math.PI / 2 + (k / n) * Math.PI;
      const r = d * 0.54 - 0.2;
      box.put([-Math.sin(a), 0, Math.cos(a)], 0.72, 0.7, 0.42, [fx + Math.cos(a) * r, top + 1.05, fz + Math.sin(a) * r], hc);
    }
    if (hoard || (tArc && besieged)) hoardRing(timberPut, fx, fz, d * 0.54, top + 0.7, 10, a0 + Math.PI / 10, (qx, qz) => qx * ox + qz * oz > 0.05);
  }

  // --- the gatehouses and posterns: a passage the street runs through, its leaves standing open --------------
  for (const q of gates) {
    const { g, big, door, shut, pw } = q;
    // the passage's axis: the street's, else across the nearest wall
    const [vx, vz] = q.dir ?? [Math.cos((g.bearing_deg * Math.PI) / 180), Math.sin((g.bearing_deg * Math.PI) / 180)];
    const ux = -vz;
    const uz = vx; // along the wall
    const ex: V3 = [ux, 0, uz];
    const g0 = groundAt(g.x, g.z);
    if (stagingPalisade) {
      if (stage === 3 && !door) for (const s of [-1, 1]) box.put(ex, 0.42, 4.4, 0.42, [g.x + ux * s * (pw / 2 + 0.25), g0 + 2.0, g.z + uz * s * (pw / 2 + 0.25)], wood(g.x + s, g.z));
      continue;
    }
    const D = stone ? (big ? 7 : T_WALL) : 0.5; // the passage's depth along the street
    let lo = g0;
    for (const a of [-1, 1]) for (const b of [-1, 1]) lo = Math.min(lo, groundAt(g.x + ux * a * q.half + vx * b * D / 2, g.z + uz * a * q.half + vz * b * D / 2));
    const foot = lo - 0.3;
    const pier = q.half - pw / 2;
    const ah = door ? 2.35 : pw / 0.72; // the arch's crown over the street (a round head, as the castle's gates: w / 0.72)
    const Hg = stone ? (big ? Math.max(H_WALL + 2.8, ah + 1.6) : Math.max(ah + 0.8, Math.round((g0 + H_WALL) / STEP) * STEP - g0)) : 4.6;
    // (PLAN_SALLY D10) a shut gate and a sally door are no gap: a walk crosses the wall only through an open gate
    if (isBuilt && !shut && !door) built.revetGaps.push([g.x, g.z]);
    if (stone) {
      const c = sCol(g.x, g.z);
      if (pier > 0.2) {
        for (const s of [-1, 1]) {
          const o = s * (pw / 2 + pier / 2);
          box.put(ex, pier, g0 + Hg - foot, D, [g.x + ux * o, (g0 + Hg + foot) / 2, g.z + uz * o], c);
          rect(g.x + ux * o, g.z + uz * o, ux, uz, pier / 2, D / 2);
        }
      }
      // the head over the passage: the springing at the jambs' top, a corbelled step either side under the ring
      const spring = ah * 0.65; // (archOutline's springing)
      box.put(ex, pw + 0.04, Hg - ah, D, [g.x, g0 + (ah + Hg) / 2, g.z], c);
      for (let k = 0; k < 3; k++) {
        const y0 = spring + ((ah - spring) * k) / 3;
        const wv = (pw / 2) * (1 - Math.sqrt(1 - ((k + 1) / 3.2) ** 2)) + 0.02;
        for (const s of [-1, 1]) box.put(ex, wv, (ah - spring) / 3 + 0.02, D, [g.x + ux * s * (pw / 2 - wv / 2), g0 + y0 + (ah - spring) / 6, g.z + uz * s * (pw / 2 - wv / 2)], c);
      }
      for (const s of [-1, 1]) {
        ring.put([-ux * s, 0, -uz * s], pw, ah, 0.4, [g.x + vx * s * (D / 2 - 0.02), g0 + 0.02, g.z + vz * s * (D / 2 - 0.02)], [...(look.styled ? look.dressTint : STONE), 1]);
      }
      if (big) {
        // its crenellated top: a parapet and merlons on its four sides
        const yT = g0 + Hg;
        const W2 = q.half * 2;
        for (const [ox, oz, len, along] of [[0, D / 2 - 0.2, W2, true], [0, -D / 2 + 0.2, W2, true], [q.half - 0.2, 0, D, false], [-q.half + 0.2, 0, D, false]] as const) {
          const cx = g.x + ux * ox + vx * oz;
          const cz = g.z + uz * ox + vz * oz;
          const e: V3 = along ? ex : [vx, 0, vz];
          box.put(e, len, 0.55, 0.4, [cx, yT + 0.275, cz], sCol(cx, cz, WX.HIGH));
          const m = Math.max(2, Math.floor(len / 1.45));
          for (let k = 0; k < m; k++) {
            if (merlonSkip(cx, cz, k)) continue;
            const t = ((k + 0.5) / m - 0.5) * (len - 0.5);
            box.put(e, 0.72, 0.7, 0.4, [cx + e[0] * t, yT + 0.9, cz + e[2] * t], sCol(cx, cz, WX.HIGH));
          }
        }
      }
    } else if (!door) {
      // a timber gate: two posts and a beam across
      for (const s of [-1, 1]) box.put(ex, 0.45, Hg + 0.6, 0.45, [g.x + ux * s * (pw / 2 + 0.25), g0 + Hg / 2 - 0.3, g.z + uz * s * (pw / 2 + 0.25)], wood(g.x + s, g.z));
      box.put(ex, pw + 1.2, 0.4, 0.45, [g.x, g0 + Hg - 0.2, g.z], wood(g.z, g.x));
    }
    // the leaves, swung open against the passage's sides on the town's side
    // ((arclip review B3) the castle's gate on its arc: its town side is the ward's - `poly` holds the moat out there)
    const inS = inPoly(g.castle_gate && wardPoly.length >= 3 ? wardPoly : poly, g.x + vx * 4, g.z + vz * 4) ? 1 : -1;
    const leafH = stone ? ah * 0.65 : Hg - 0.6;
    if (door) {
      // (PLAN_SALLY S2b) the sally door: barred in peace and war, never a walk gap, its own pickable box (S3's confirm)
      const sd = { x: g.x, z: g.z, bearing_deg: g.bearing_deg, w: pw, plank: g.plank, plank_at: g.plank_at, out_to: g.out_to };
      sallyDoor(scene, (...a) => box.put3(...a), groundAt, sd, stone ? ah * 0.8 : 2.05, stone ? T_WALL / 2 - 0.3 : 0, !stone, built);
      for (let s = -pw / 2 + 0.17; !stone && s < pw / 2; s += 0.34) {
        // (timber) the stakes run on short over its lintel
        const [x, z, h] = [g.x + ux * s, g.z + uz * s, 3.0 + h01(g.x + ux * s, g.z + uz * s) * 0.5];
        stake.put(ex, 0.3, h - 2.3, 0.3, [x, g0 + 2.3 + (h - 2.3) / 2, z], wood(x, z));
        tip.put(ex, 0.3, 0.4, 0.3, [x, g0 + h + 0.2, z], wood(x, z));
      }
      continue;
    }
    if (shut) {
      // (PLAN_CT2 T7b) shut by war (a siege at the town stage): the two leaves closed across the passage, barred;
      // the passage is no way through (its footprint)
      const cx = g.x + vx * inS * (D / 2 - 0.3);
      const cz = g.z + vz * inS * (D / 2 - 0.3);
      for (const s of [-1, 1]) {
        const lx = cx + ux * s * (pw / 4);
        const lz = cz + uz * s * (pw / 4);
        box.put(ex, pw / 2 - 0.04, leafH, 0.14, [lx, g0 + leafH / 2 + 0.02, lz], wood(lx, lz));
      }
      box.put(ex, pw + 0.3, 0.22, 0.2, [cx + vx * inS * 0.17, g0 + leafH * 0.55, cz + vz * inS * 0.17], wood(cz, cx));
      rect(cx, cz, ux, uz, pw / 2, 0.25);
      built.revetEdges.push([cx - ux * q.half, cz - uz * q.half, cx + ux * q.half, cz + uz * q.half]); // (no way through)
      // (PLAN_SALLY) a minor gate kept as the town's back way: shut, it still answers a click (the sally)
      // ((S2 review) its box on the leaves, where the eye finds the door; `out` the country's side)
      if (g.sally) posternHit(scene, cx, g0, cz, ux, uz, pw, Math.min(leafH, 3) + 0.6, g.out_to, [-vx * inS, -vz * inS]);
      continue;
    }
    for (const s of [-1, 1]) {
      const cx = g.x + ux * s * (pw / 2 - 0.1) + vx * inS * (D / 2 - pw / 4 - 0.05);
      const cz = g.z + uz * s * (pw / 2 - 0.1) + vz * inS * (D / 2 - pw / 4 - 0.05);
      box.put([vx, 0, vz], pw / 2 - 0.05, leafH, 0.12, [cx, g0 + leafH / 2 + 0.02, cz], wood(cx, cz));
    }
  }

  const all = [box, batter, drum, drumFoot, ring, stake, tip, roofs];
  all.forEach((b) => b.commit());
  const meshes = all.map((b) => b.mesh).filter((m) => m.isEnabled());
  built.casters.push(...meshes.filter((m) => m !== ring.mesh));
  built.receivers.push(...meshes);
  const instances = all.reduce((n, b) => n + b.mats.length / 16, 0);
  console.info(`[townWall] ${w.kind}: ${lines.length} lines, ${walls} courses, ${gates.length} gates, ${instances} instances`);
  return { meshes, instances };
}
