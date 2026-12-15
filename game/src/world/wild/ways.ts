import type { WildLayout, XZ } from './layout';

/**
 * THE WAYS A FENCE MUST LET THROUGH (bug 10-29, "the path goes through the fence"): every
 * road, track and path of a wild layout as a line with its half width, and the questions a
 * fence, a palisade or a rope rail asks of them before it is strung — where along my run does
 * a way cross or join me (leave an opening there), and how near is the nearest way to this
 * post. A fence never runs across a road or a path; where one meets it, the fence opens.
 */

export interface WayLine {
  pts: XZ[];
  /** Half the way's width, metres. */
  hw: number;
}

/** Every road and path of the layout as a line (`skip`: a line to leave out, e.g. the rail's own path). */
export function waysOf(L: WildLayout, skip?: readonly XZ[] | null): WayLine[] {
  const out: WayLine[] = [];
  for (const r of L.roads) if (r.pts.length > 1) out.push({ pts: r.pts, hw: Math.max(0.6, r.w / 2) });
  for (const p of L.paths) if (p.pts.length > 1 && p.pts !== skip) out.push({ pts: p.pts, hw: Math.max(0.5, p.w / 2) });
  return out;
}

function segD(px: number, pz: number, ax: number, az: number, bx: number, bz: number): number {
  const dx = bx - ax;
  const dz = bz - az;
  const l2 = dx * dx + dz * dz;
  const t = l2 > 1e-9 ? Math.max(0, Math.min(1, ((px - ax) * dx + (pz - az) * dz) / l2)) : 0;
  return Math.hypot(px - (ax + dx * t), pz - (az + dz * t));
}

/** How far (x, z) stands from the EDGE of the nearest way (negative: on it); Infinity with no ways. */
export function wayClearance(ways: readonly WayLine[], x: number, z: number): number {
  let best = Infinity;
  for (const w of ways) {
    const p = w.pts;
    for (let i = 0; i + 1 < p.length; i++) {
      const d = segD(x, z, p[i][0], p[i][1], p[i + 1][0], p[i + 1][1]) - w.hw;
      if (d < best) best = d;
    }
  }
  return best;
}

/**
 * The stretches [s0, s1] (metres from A) of the run A -> B that a way crosses, joins or lies
 * on, each widened by `pad` either side (room for a body and the end posts), merged and
 * clamped to the run. Sampled every 0.25 m, so a way meeting the run at any angle is found.
 */
export function wayGaps(ways: readonly WayLine[], A: XZ, B: XZ, pad: number): [number, number][] {
  const len = Math.hypot(B[0] - A[0], B[1] - A[1]);
  if (len < 1e-3 || !ways.length) return [];
  // only the ways whose box comes near the run are asked
  const minX = Math.min(A[0], B[0]) - 12;
  const maxX = Math.max(A[0], B[0]) + 12;
  const minZ = Math.min(A[1], B[1]) - 12;
  const maxZ = Math.max(A[1], B[1]) + 12;
  const near = ways.filter((w) => w.pts.some((q, i) => {
    const n = w.pts[i + 1] ?? q;
    return Math.max(q[0], n[0]) >= minX && Math.min(q[0], n[0]) <= maxX && Math.max(q[1], n[1]) >= minZ && Math.min(q[1], n[1]) <= maxZ;
  }));
  if (!near.length) return [];
  const ux = (B[0] - A[0]) / len;
  const uz = (B[1] - A[1]) / len;
  const out: [number, number][] = [];
  let open: number | null = null;
  const step = 0.25;
  const n = Math.ceil(len / step);
  for (let k = 0; k <= n; k++) {
    const s = Math.min(len, k * step);
    const on = wayClearance(near, A[0] + ux * s, A[1] + uz * s) < 0.15;
    if (on && open === null) open = s;
    if (!on && open !== null) {
      out.push([open, s]);
      open = null;
    }
  }
  if (open !== null) out.push([open, len]);
  // widen and merge
  const wide = out.map(([a, b]) => [Math.max(0, a - pad), Math.min(len, b + pad)] as [number, number]);
  const merged: [number, number][] = [];
  for (const g of wide) {
    const last = merged[merged.length - 1];
    if (last && g[0] <= last[1] + 0.5) last[1] = Math.max(last[1], g[1]);
    else merged.push([g[0], g[1]]);
  }
  return merged;
}

/** The run [0, len] less the stretches `cut` (sorted, merged): the spans left standing. */
export function spansLess(len: number, cut: readonly [number, number][]): [number, number][] {
  const out: [number, number][] = [];
  let s = 0;
  for (const [a, b] of [...cut].sort((p, q) => p[0] - q[0])) {
    if (a > s) out.push([s, a]);
    s = Math.max(s, b);
  }
  if (s < len) out.push([s, len]);
  return out;
}
