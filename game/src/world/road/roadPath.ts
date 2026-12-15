/**
 * A journey's path as a ruler: points and headings by DISTANCE along the
 * polyline (the County Atlas epic, phase 4 — Ride & Talk's riders are placed,
 * and turned to face the way they ride, from here).
 *
 * `at(d)` runs on past both ends along the first and last segment, so a
 * column that has not yet cleared the road's start keeps its shape (the
 * 2026-09-17 playtest: trailing riders pinned to the path start while the
 * leader rode off). `tangent(d)` is the direction of travel — the CHORD of
 * the road a couple of units either side of `d`, not the raw segment under
 * it, so a rider does not snap round at every vertex of a bent road.
 */

export type Pt = [number, number];

/** Half the chord (map units) the heading is measured over. */
const CHORD = 1.6;

export interface RoadPath {
  /** The path's length (>= 1). */
  readonly total: number;
  /** The point `d` units along the road (extended past both ends). */
  at(d: number): Pt;
  /** The unit direction of travel at `d`. */
  tangent(d: number): Pt;
}

export function makeRoadPath(points: Pt[]): RoadPath {
  // An empty path stands at the origin facing +Z (a ruler of no length), not a throw.
  const path: Pt[] = points.length > 0 ? points : [[0, 0]];
  const cum: number[] = [0];
  for (let i = 1; i < path.length; i++) {
    cum.push(cum[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
  }
  const total = Math.max(1, cum[cum.length - 1]);
  // The first and last segments that have any length: the extension's heading.
  const segDir = (from: number, step: 1 | -1): Pt => {
    for (let i = from; i >= 1 && i < path.length; i += step) {
      const dx = path[i][0] - path[i - 1][0];
      const dz = path[i][1] - path[i - 1][1];
      const l = Math.hypot(dx, dz);
      if (l > 0) return [dx / l, dz / l];
    }
    return [0, 1];
  };
  const dirStart = segDir(1, 1);
  const dirEnd = segDir(path.length - 1, -1);

  const at = (d: number): Pt => {
    if (d <= 0) return [path[0][0] + dirStart[0] * d, path[0][1] + dirStart[1] * d];
    const last = path[path.length - 1];
    if (d >= cum[cum.length - 1]) {
      const over = d - cum[cum.length - 1];
      return [last[0] + dirEnd[0] * over, last[1] + dirEnd[1] * over];
    }
    // the segment holding d
    let lo = 1;
    let hi = cum.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (cum[mid] < d) lo = mid + 1;
      else hi = mid;
    }
    const seg = cum[lo] - cum[lo - 1];
    const f = seg > 0 ? (d - cum[lo - 1]) / seg : 0;
    return [
      path[lo - 1][0] + (path[lo][0] - path[lo - 1][0]) * f,
      path[lo - 1][1] + (path[lo][1] - path[lo - 1][1]) * f,
    ];
  };

  const tangent = (d: number): Pt => {
    const a = at(d + CHORD);
    const b = at(d - CHORD);
    const dx = a[0] - b[0];
    const dz = a[1] - b[1];
    const l = Math.hypot(dx, dz);
    if (l > 1e-6) return [dx / l, dz / l];
    return d <= 0 ? dirStart : dirEnd;
  };

  return { total, at, tangent };
}
