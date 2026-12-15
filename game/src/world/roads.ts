import { Color3, Mesh, Scene, StandardMaterial, VertexData } from '@babylonjs/core';
import type { LayoutRoad } from '../net/BackendAPI';

export interface RoadChain {
  pts: [number, number][];
  type: string;
}

const keyOf = (x: number, z: number) => `${Math.round(x * 4)}:${Math.round(z * 4)}`;

/**
 * Weld a loose segment soup into a connected network. Three passes:
 * endpoints within `tol` snap to one shared point; a segment gets SPLIT
 * where another segment's endpoint lands mid-span (T-junctions — door
 * spurs, forecourt branches); crossing pairs get split at the intersection
 * (X-junctions). Run this BEFORE stamping and chain-building so terrain and
 * ribbons see identical, connected geometry. Without it, branches meeting a
 * road mid-segment never chain and every junction shows a gap.
 */
export function weldRoads(roads: LayoutRoad[], tol = 0.6): LayoutRoad[] {
  // -- 1. endpoint clustering ------------------------------------------
  const canon: [number, number][] = [];
  const cells = new Map<string, number[]>();
  const snap = (x: number, z: number): [number, number] => {
    const cx = Math.round(x / tol);
    const cz = Math.round(z / tol);
    for (let dx = -1; dx <= 1; dx++) {
      for (let dz = -1; dz <= 1; dz++) {
        for (const i of cells.get(`${cx + dx}:${cz + dz}`) ?? []) {
          if (Math.hypot(canon[i][0] - x, canon[i][1] - z) <= tol) return canon[i];
        }
      }
    }
    const idx = canon.push([x, z]) - 1;
    const key = `${cx}:${cz}`;
    const list = cells.get(key) ?? [];
    list.push(idx);
    cells.set(key, list);
    return canon[idx];
  };

  type Cut = { t: number; pt: [number, number] };
  const segs = roads
    .map((r) => ({ a: snap(r.x1, r.z1), b: snap(r.x2, r.z2), type: r.type, src: r, cuts: [] as Cut[] }))
    .filter((s) => s.a !== s.b);

  // -- 2. T-splits: an endpoint landing mid-span splices the span --------
  for (const p of canon) {
    for (const s of segs) {
      if (s.a === p || s.b === p) continue;
      const dx = s.b[0] - s.a[0];
      const dz = s.b[1] - s.a[1];
      const len2 = dx * dx + dz * dz;
      if (len2 < 1e-6) continue;
      const t = ((p[0] - s.a[0]) * dx + (p[1] - s.a[1]) * dz) / len2;
      if (t <= 0.02 || t >= 0.98) continue;
      const qx = s.a[0] + dx * t;
      const qz = s.a[1] + dz * t;
      if (Math.hypot(p[0] - qx, p[1] - qz) > tol) continue;
      s.cuts.push({ t, pt: p }); // land exactly on the branch point
    }
  }

  // -- 3. X-splits: crossing streets meet at a shared point --------------
  for (let i = 0; i < segs.length; i++) {
    for (let k = i + 1; k < segs.length; k++) {
      const s = segs[i];
      const u = segs[k];
      if (s.a === u.a || s.a === u.b || s.b === u.a || s.b === u.b) continue;
      const rx = s.b[0] - s.a[0];
      const rz = s.b[1] - s.a[1];
      const qx = u.b[0] - u.a[0];
      const qz = u.b[1] - u.a[1];
      const denom = rx * qz - rz * qx;
      if (Math.abs(denom) < 1e-9) continue;
      const t = ((u.a[0] - s.a[0]) * qz - (u.a[1] - s.a[1]) * qx) / denom;
      const w = ((u.a[0] - s.a[0]) * rz - (u.a[1] - s.a[1]) * rx) / denom;
      if (t <= 0.02 || t >= 0.98 || w <= 0.02 || w >= 0.98) continue;
      const pt: [number, number] = [s.a[0] + rx * t, s.a[1] + rz * t];
      s.cuts.push({ t, pt });
      u.cuts.push({ t: w, pt });
    }
  }

  // -- 4. rebuild each segment as connected sub-segments ------------------
  const out: LayoutRoad[] = [];
  for (const s of segs) {
    const pts: Cut[] = [{ t: 0, pt: s.a }, ...s.cuts.sort((m, n) => m.t - n.t), { t: 1, pt: s.b }];
    const kept: Cut[] = [pts[0]];
    for (const p of pts.slice(1)) {
      const last = kept[kept.length - 1].pt;
      if (Math.hypot(p.pt[0] - last[0], p.pt[1] - last[1]) >= 0.45) kept.push(p);
      else if (p.t === 1 && kept.length > 1) kept[kept.length - 1] = p; // keep the true end
    }
    for (let i = 0; i < kept.length - 1; i++) {
      const [x1, z1] = kept[i].pt;
      const [x2, z2] = kept[i + 1].pt;
      // (its own marks kept: a town castle's `castle`, an estate's served `width` - E6 review)
      out.push({ ...s.src, x1, z1, x2, z2, type: s.type });
    }
  }
  return out;
}

/**
 * Junction nodes worth capping with a disc: three or more incident segments,
 * or two of DIFFERENT types (a street handing off to the king's road) —
 * counted across all types, since ribbons are built per type and would
 * otherwise leave a notch where they meet.
 */
export function collectJunctions(
  roads: LayoutRoad[],
  width: (type: string) => number,
): { x: number; z: number; r: number; type: string }[] {
  const nodes = new Map<string, { x: number; z: number; deg: number; w: number; type: string; types: Set<string> }>();
  for (const r of roads) {
    for (const [x, z] of [
      [r.x1, r.z1],
      [r.x2, r.z2],
    ] as [number, number][]) {
      const k = keyOf(x, z);
      let n = nodes.get(k);
      if (!n) {
        n = { x, z, deg: 0, w: 0, type: r.type, types: new Set<string>() };
        nodes.set(k, n);
      }
      n.deg++;
      n.types.add(r.type);
      if (width(r.type) > n.w) {
        n.w = width(r.type);
        n.type = r.type;
      }
    }
  }
  const out: { x: number; z: number; r: number; type: string }[] = [];
  for (const n of nodes.values()) {
    if (n.deg >= 3 || (n.deg === 2 && n.types.size > 1)) {
      out.push({ x: n.x, z: n.z, r: (n.w / 2) * 1.15, type: n.type });
    }
  }
  return out;
}

/** Cross-type node keys where chains must terminate (see buildChains). */
export function junctionStops(roads: LayoutRoad[]): Set<string> {
  const deg = new Map<string, number>();
  for (const r of roads) {
    for (const k of [keyOf(r.x1, r.z1), keyOf(r.x2, r.z2)]) {
      deg.set(k, (deg.get(k) ?? 0) + 1);
    }
  }
  const stops = new Set<string>();
  for (const [k, d] of deg) if (d >= 3) stops.add(k);
  return stops;
}

/**
 * Join the layout's loose road segments into continuous polylines (per road
 * type), so corners can be rounded and ribbons flow like real streets
 * instead of a soup of straight sticks.
 *
 * `stopAt` (from junctionStops) ends chains at junction nodes: Chaikin pins
 * only chain ENDPOINTS, so a chain running THROUGH a junction would be
 * smoothed off the node while its branches stay pinned there — a gap.
 */
export function buildChains(roads: LayoutRoad[], stopAt?: Set<string>): RoadChain[] {
  const chains: RoadChain[] = [];
  const byType = new Map<string, LayoutRoad[]>();
  for (const r of roads) {
    const list = byType.get(r.type) ?? [];
    list.push(r);
    byType.set(r.type, list);
  }

  for (const [type, segs] of byType) {
    const used = new Set<number>();
    // endpoint -> segment indices
    const ends = new Map<string, number[]>();
    segs.forEach((s, i) => {
      for (const k of [keyOf(s.x1, s.z1), keyOf(s.x2, s.z2)]) {
        const list = ends.get(k) ?? [];
        list.push(i);
        ends.set(k, list);
      }
    });

    const takeFrom = (x: number, z: number): number | null => {
      for (const i of ends.get(keyOf(x, z)) ?? []) {
        if (!used.has(i)) return i;
      }
      return null;
    };

    for (let start = 0; start < segs.length; start++) {
      if (used.has(start)) continue;
      used.add(start);
      const s0 = segs[start];
      const chain: [number, number][] = [
        [s0.x1, s0.z1],
        [s0.x2, s0.z2],
      ];
      // extend forward from the tail, then backward from the head
      for (const dir of [1, -1] as const) {
        for (;;) {
          const [hx, hz] = dir === 1 ? chain[chain.length - 1] : chain[0];
          if (stopAt?.has(keyOf(hx, hz))) break; // chains end AT junctions
          const next = takeFrom(hx, hz);
          if (next === null) break;
          used.add(next);
          const s = segs[next];
          const forward = keyOf(s.x1, s.z1) === keyOf(hx, hz);
          const pt: [number, number] = forward ? [s.x2, s.z2] : [s.x1, s.z1];
          if (dir === 1) chain.push(pt);
          else chain.unshift(pt);
        }
      }
      chains.push({ pts: chain, type });
    }
  }
  return chains;
}

/** One round of Chaikin corner-cutting; endpoints stay pinned. */
export function chaikin(pts: [number, number][]): [number, number][] {
  if (pts.length < 3) return pts;
  const out: [number, number][] = [pts[0]];
  for (let i = 0; i < pts.length - 1; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[i + 1];
    out.push([ax * 0.75 + bx * 0.25, az * 0.75 + bz * 0.25]);
    out.push([ax * 0.25 + bx * 0.75, az * 0.25 + bz * 0.75]);
  }
  out.push(pts[pts.length - 1]);
  return out;
}

/**
 * All chains of one style as a single terrain-hugging ribbon mesh: each
 * polyline is subdivided (~2.2u steps), draped on the (already stamped)
 * ground, and extruded sideways into a flat strip.
 */
export function buildRoadRibbon(
  scene: Scene,
  name: string,
  chains: RoadChain[],
  width: (type: string) => number,
  heightAt: (x: number, z: number) => number,
  color: Color3,
  lift: number,
  junctions: { x: number; z: number; r: number }[] = [],
): Mesh {
  const positions: number[] = [];
  const indices: number[] = [];
  const normals: number[] = [];

  // Junction fill: a small draped disc where roads meet, capping the notch
  // that independent ribbon strips would otherwise leave at every corner.
  for (const j of junctions) {
    const base = positions.length / 3;
    positions.push(j.x, heightAt(j.x, j.z) + lift, j.z);
    normals.push(0, 1, 0);
    const SEGS = 10;
    for (let s = 0; s <= SEGS; s++) {
      const a = (s / SEGS) * Math.PI * 2;
      const px = j.x + Math.cos(a) * j.r;
      const pz = j.z + Math.sin(a) * j.r;
      positions.push(px, heightAt(px, pz) + lift, pz);
      normals.push(0, 1, 0);
      if (s > 0) indices.push(base, base + s, base + s + 1);
    }
  }

  for (const chain of chains) {
    // subdivide
    const pts: [number, number][] = [];
    for (let i = 0; i < chain.pts.length - 1; i++) {
      const [ax, az] = chain.pts[i];
      const [bx, bz] = chain.pts[i + 1];
      const len = Math.hypot(bx - ax, bz - az);
      const steps = Math.max(1, Math.ceil(len / 2.2));
      for (let s = 0; s < steps; s++) {
        pts.push([ax + ((bx - ax) * s) / steps, az + ((bz - az) * s) / steps]);
      }
    }
    pts.push(chain.pts[chain.pts.length - 1]);
    if (pts.length < 2) continue;

    const w = width(chain.type) / 2;
    const base = positions.length / 3;
    for (let i = 0; i < pts.length; i++) {
      const [x, z] = pts[i];
      const [px, pz] = pts[Math.max(0, i - 1)];
      const [nx, nz] = pts[Math.min(pts.length - 1, i + 1)];
      let dx = nx - px;
      let dz = nz - pz;
      const dl = Math.hypot(dx, dz) || 1;
      dx /= dl;
      dz /= dl;
      // perpendicular in the ground plane
      const ox = -dz * w;
      const oz = dx * w;
      const yL = heightAt(x + ox, z + oz) + lift;
      const yR = heightAt(x - ox, z - oz) + lift;
      positions.push(x + ox, yL, z + oz, x - ox, yR, z - oz);
      normals.push(0, 1, 0, 0, 1, 0);
      if (i > 0) {
        const a = base + (i - 1) * 2;
        // two triangles, clockwise from above (Babylon LH front face)
        indices.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
      }
    }
  }

  const mesh = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = new Float32Array(positions);
  vd.indices = new Uint32Array(indices);
  vd.normals = new Float32Array(normals);
  vd.applyToMesh(mesh);

  const mat = new StandardMaterial(`mat:${name}`, scene);
  mat.diffuseColor = color;
  mat.specularColor = Color3.Black();
  mat.emissiveColor = color.scale(0.15);
  mat.backFaceCulling = false;
  mesh.material = mat;
  mesh.isPickable = false;
  return mesh;
}
