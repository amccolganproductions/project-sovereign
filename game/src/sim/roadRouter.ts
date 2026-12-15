import type { LayoutRoad } from '../net/BackendAPI';

/**
 * Street pathfinding over a settlement's road segments. People walk the
 * roads — the router lays both ends ONTO the network at the nearest point of
 * the nearest segment (not its nearest end: bug 20261202-220814 "sometimes I
 * have to go down a street before going back up it" — a click halfway along a
 * street, or just behind him on it, sent him to the junction behind first),
 * walks straight along a segment both ends lie on, else runs Dijkstra from
 * those two points over the segments' ends, and hands back waypoints. Returns
 * null when the roads genuinely don't help (endpoints too far from any road,
 * or the detour is absurd versus cutting across).
 */

interface Pt {
  x: number;
  z: number;
}

interface Seg {
  a: number;
  b: number;
  len: number;
  halfW: number;
}

/** Deterministic FNV-1a hash to 0..1 for per-soul lateral street lanes. */
function laneHash(key: string): number {
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967295;
}

/** Ends this close are one junction (the welded network's own lie exactly on each other). */
const JOIN_M = 1.5;

export class RoadRouter {
  private readonly nodes: Pt[] = [];
  private readonly adj = new Map<number, { to: number; w: number; halfW: number }[]>();
  private readonly segs: Seg[] = [];

  constructor(roads: LayoutRoad[]) {
    const cells = new Map<string, number[]>();
    const nodeAt = (x: number, z: number): number => {
      const cx = Math.round(x / JOIN_M);
      const cz = Math.round(z / JOIN_M);
      // the neighbouring cells too: two ends a hand apart across a cell's edge are still one junction
      for (let dx = -1; dx <= 1; dx++) {
        for (let dz = -1; dz <= 1; dz++) {
          for (const i of cells.get(`${cx + dx}:${cz + dz}`) ?? []) {
            if (Math.hypot(this.nodes[i].x - x, this.nodes[i].z - z) <= JOIN_M * 0.5) return i;
          }
        }
      }
      const idx = this.nodes.push({ x, z }) - 1;
      const key = `${cx}:${cz}`;
      cells.set(key, [...(cells.get(key) ?? []), idx]);
      return idx;
    };
    const link = (a: number, b: number, w: number, halfW: number) => {
      const list = this.adj.get(a) ?? [];
      list.push({ to: b, w, halfW });
      this.adj.set(a, list);
    };
    for (const r of roads) {
      const a = nodeAt(r.x1, r.z1);
      const b = nodeAt(r.x2, r.z2);
      if (a === b) continue;
      const w = Math.hypot(this.nodes[b].x - this.nodes[a].x, this.nodes[b].z - this.nodes[a].z);
      const halfW = r.width ? r.width / 2
        : r.type === 'kings_road' ? 2.7 : r.type === 'arterial' ? 2.1 : r.type === 'street' ? 1.6 : 1.1;
      link(a, b, w, halfW);
      link(b, a, w, halfW);
      this.segs.push({ a, b, len: w, halfW });
    }
  }

  get size(): number {
    return this.nodes.length;
  }

  nearestNode(x: number, z: number): { idx: number; d: number; pt: Pt } | null {
    let best = -1;
    let bestD = Infinity;
    for (let i = 0; i < this.nodes.length; i++) {
      const n = this.nodes[i];
      const d = Math.hypot(n.x - x, n.z - z);
      if (d < bestD) {
        bestD = d;
        best = i;
      }
    }
    return best >= 0 ? { idx: best, d: bestD, pt: this.nodes[best] } : null;
  }

  /** The nearest point ON a road to (x,z): its segment, how far along it from the segment's `a`, and how far off. */
  private nearestOnRoad(x: number, z: number): { seg: Seg; along: number; d: number; pt: Pt } | null {
    let best: { seg: Seg; along: number; d: number; pt: Pt } | null = null;
    for (const seg of this.segs) {
      const A = this.nodes[seg.a];
      const B = this.nodes[seg.b];
      const t = Math.min(1, Math.max(0, ((x - A.x) * (B.x - A.x) + (z - A.z) * (B.z - A.z)) / (seg.len * seg.len)));
      const px = A.x + (B.x - A.x) * t;
      const pz = A.z + (B.z - A.z) * t;
      const d = Math.hypot(px - x, pz - z);
      if (!best || d < best.d) best = { seg, along: t * seg.len, d, pt: { x: px, z: pz } };
    }
    return best;
  }

  /** A neighbouring road point near (x,z) — for idle street wandering. */
  randomNeighborOf(x: number, z: number): Pt | null {
    const n = this.nearestNode(x, z);
    if (!n) return null;
    const edges = this.adj.get(n.idx) ?? [];
    if (edges.length === 0) return null;
    const pick = this.nodes[edges[Math.floor(Math.random() * edges.length)].to];
    return { x: pick.x, z: pick.z };
  }

  /**
   * Road waypoints from (fx,fz) to (tx,tz), or null when walking the roads
   * makes no sense (off-network endpoints or a silly detour). The first and
   * last are where each end meets its road; the ends themselves are not in it.
   * When `laneKey` is passed, waypoints shift laterally across the street width
   * (`±0.6..1.1 m`, clamped inside road half-width) so crowds do not march single-file.
   */
  route(fx: number, fz: number, tx: number, tz: number, maxSnap = 30, laneKey?: string): Pt[] | null {
    const a = this.nearestOnRoad(fx, fz);
    const b = this.nearestOnRoad(tx, tz);
    if (!a || !b || a.d > maxSnap || b.d > maxSnap) return null;
    const shiftLane = (pts: Pt[], halfWs: number[]): Pt[] => {
      if (!laneKey || pts.length < 2) return pts;
      const side = laneHash(`${laneKey}|side`) < 0.5 ? -1 : 1;
      const raw = side * (0.6 + laneHash(`${laneKey}|lat`) * 0.5);
      return pts.map((p, i) => {
        const prev = i > 0 ? pts[i - 1] : p;
        const next = i + 1 < pts.length ? pts[i + 1] : p;
        const dx = next.x - prev.x;
        const dz = next.z - prev.z;
        const l = Math.hypot(dx, dz);
        if (l < 1e-4) return p;
        const cap = Math.max(0.3, (halfWs[i] ?? 1.4) - 0.5);
        const off = Math.sign(raw) * Math.min(Math.abs(raw), cap);
        return { x: p.x + (-dz / l) * off, z: p.z + (dx / l) * off };
      });
    };
    // An end already on its road is no waypoint of its own (a leg of no length turns a walker to nowhere).
    const ends = (pts: Pt[], halfWs: number[]): Pt[] => shiftLane(pts, halfWs).filter((p, i, arr) =>
      (i > 0 || Math.hypot(p.x - fx, p.z - fz) > 0.3) && (i < arr.length - 1 || Math.hypot(p.x - tx, p.z - tz) > 0.3));
    // One street: straight along it, never round by a junction.
    if (a.seg === b.seg) {
      const same = Math.hypot(a.pt.x - b.pt.x, a.pt.z - b.pt.z) < 0.05;
      return ends(same ? [a.pt] : [a.pt, b.pt], same ? [a.seg.halfW] : [a.seg.halfW, a.seg.halfW]);
    }

    // Dijkstra (linear-scan frontier — settlement networks are small) from the
    // start's road point, joined to its segment's two ends by the distance along
    // it, to the goal's, joined the same way.
    const START = -1;
    const GOAL = -2;
    const fromStart = [
      { to: a.seg.a, w: a.along },
      { to: a.seg.b, w: a.seg.len - a.along },
    ];
    const toGoal = (n: number): number | null =>
      n === b.seg.a ? b.along : n === b.seg.b ? b.seg.len - b.along : null;
    const dist = new Map<number, number>([[START, 0]]);
    const prev = new Map<number, number>();
    const done = new Set<number>();
    for (;;) {
      let cur = 0;
      let curD = Infinity;
      for (const [idx, d] of dist) {
        if (!done.has(idx) && d < curD) {
          cur = idx;
          curD = d;
        }
      }
      if (curD === Infinity) return null;
      if (cur === GOAL) break;
      done.add(cur);
      const edges = cur === START ? fromStart : this.adj.get(cur) ?? [];
      const last = cur === START ? null : toGoal(cur);
      for (const e of last === null ? edges : [...edges, { to: GOAL, w: last }]) {
        const nd = curD + e.w;
        if (nd < (dist.get(e.to) ?? Infinity)) {
          dist.set(e.to, nd);
          prev.set(e.to, cur);
        }
      }
    }

    const path: Pt[] = [b.pt];
    const halfWs: number[] = [b.seg.halfW];
    for (let node = prev.get(GOAL); node !== undefined && node !== START; node = prev.get(node)) {
      path.unshift(this.nodes[node]);
      const edges = this.adj.get(node);
      halfWs.unshift(edges?.length ? Math.min(...edges.map((e) => e.halfW)) : 1.4);
    }
    path.unshift(a.pt);
    halfWs.unshift(a.seg.halfW);
    // An end that lies on a junction is that junction, once.
    const out: Pt[] = [];
    const outW: number[] = [];
    for (let i = 0; i < path.length; i++) {
      if (i === 0 || Math.hypot(path[i].x - path[i - 1].x, path[i].z - path[i - 1].z) > 0.05) {
        out.push(path[i]);
        outW.push(halfWs[i]);
      }
    }

    // A road detour more than 3× the beeline isn't worth it.
    const direct = Math.hypot(tx - fx, tz - fz);
    const total = (dist.get(GOAL) ?? Infinity) + a.d + b.d;
    if (direct > 4 && total > direct * 3) return null;
    return ends(out, outW);
  }
}

/**
 * A bounded walk ROUND solid ground (buildings, keeps, walls, water): 8-neighbour A* on a grid over the two
 * points' box (25 m spare), the cell grown so the grid never passes MAX_CELLS cells and the search never past
 * MAX_POPS expansions (a click across a huge town cannot stall a frame), then pulled taut. Null when it finds
 * no way or runs out of budget: the caller keeps its old walk. `solid` is sampled at cell centres and along the
 * pulled-taut legs; the start and goal cells are always open.
 */
export function gridAround(
  from: Pt,
  to: Pt,
  solid: (x: number, z: number) => boolean,
  maxCells = 40000,
  maxPops = 30000,
): Pt[] | null {
  const pad = 25;
  const x0 = Math.min(from.x, to.x) - pad;
  const z0 = Math.min(from.z, to.z) - pad;
  const sx = Math.max(from.x, to.x) + pad - x0;
  const sz = Math.max(from.z, to.z) + pad - z0;
  const S = Math.max(1, Math.sqrt((sx * sz) / maxCells));
  const W = Math.ceil(sx / S) + 1;
  const H = Math.ceil(sz / S) + 1;
  const px = (i: number) => x0 + (i % W) * S;
  const pz = (i: number) => z0 + Math.floor(i / W) * S;
  const cellOf = (p: Pt) => Math.min(H - 1, Math.max(0, Math.round((p.z - z0) / S))) * W + Math.min(W - 1, Math.max(0, Math.round((p.x - x0) / S)));
  const s0 = cellOf(from);
  const g0 = cellOf(to);
  const memo = new Int8Array(W * H);
  const open = (i: number) => {
    if (i === s0 || i === g0) return true;
    if (!memo[i]) memo[i] = solid(px(i), pz(i)) ? 2 : 1;
    return memo[i] === 1;
  };
  const gx = g0 % W;
  const gz = Math.floor(g0 / W);
  const cost = new Float32Array(W * H).fill(Infinity);
  const prev = new Int32Array(W * H).fill(-1);
  const heap: [number, number][] = [];
  const push = (f: number, i: number) => {
    heap.push([f, i]);
    for (let k = heap.length - 1; k > 0;) {
      const p = (k - 1) >> 1;
      if (heap[p][0] <= heap[k][0]) break;
      [heap[p], heap[k]] = [heap[k], heap[p]];
      k = p;
    }
  };
  const pop = (): number => {
    const top = heap[0][1];
    const last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      for (let k = 0; ;) {
        const l = 2 * k + 1;
        let m = k;
        if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
        if (l + 1 < heap.length && heap[l + 1][0] < heap[m][0]) m = l + 1;
        if (m === k) break;
        [heap[m], heap[k]] = [heap[k], heap[m]];
        k = m;
      }
    }
    return top;
  };
  cost[s0] = 0;
  push(0, s0);
  let pops = 0;
  while (heap.length) {
    const i = pop();
    if (i === g0) break;
    if (++pops > maxPops) return null;
    const ix = i % W;
    const iz = Math.floor(i / W);
    for (let dz = -1; dz <= 1; dz++) {
      for (let dx = -1; dx <= 1; dx++) {
        const nx = ix + dx;
        const nz = iz + dz;
        if ((!dx && !dz) || nx < 0 || nz < 0 || nx >= W || nz >= H) continue;
        const j = nz * W + nx;
        if (!open(j)) continue;
        // no corner cutting between two shut cells
        if (dx && dz && (!open(iz * W + nx) || !open(nz * W + ix))) continue;
        const c = cost[i] + (dx && dz ? Math.SQRT2 : 1);
        if (c < cost[j]) {
          cost[j] = c;
          prev[j] = i;
          push(c + Math.hypot(nx - gx, nz - gz), j);
        }
      }
    }
  }
  if (!Number.isFinite(cost[g0])) return null;
  const cells: Pt[] = [];
  for (let i = prev[g0]; i >= 0 && i !== s0; i = prev[i]) cells.unshift({ x: px(i), z: pz(i) });
  const clear = (a: Pt, b: Pt): boolean => {
    const n = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.z - a.z) / 0.4));
    for (let k = 1; k < n; k++) if (solid(a.x + ((b.x - a.x) * k) / n, a.z + ((b.z - a.z) * k) / n)) return false;
    return true;
  };
  const pts = [from, ...cells, to];
  const out: Pt[] = [];
  for (let a = 0; a < pts.length - 1;) {
    let b = a + 1;
    while (b + 1 < pts.length && clear(pts[a], pts[b + 1])) b++;
    if (b < pts.length - 1) out.push(pts[b]);
    a = b;
  }
  return out;
}
