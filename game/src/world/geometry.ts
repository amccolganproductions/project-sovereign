import type { PolyRings } from '../net/BackendAPI';

/** Even-odd point-in-ring test. */
export function pointInRing(x: number, y: number, ring: [number, number][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

/** True if the point is inside any ring of the polygon. */
export function pointInPolygon(x: number, y: number, polygon: PolyRings): boolean {
  return polygon.some((ring) => pointInRing(x, y, ring));
}

/** Squared distance from (px,py) to the segment (ax,ay)-(bx,by). */
function segDist2(
  px: number, py: number,
  ax: number, ay: number,
  bx: number, by: number,
): number {
  const vx = bx - ax;
  const vy = by - ay;
  const len2 = vx * vx + vy * vy;
  let t = len2 > 0 ? ((px - ax) * vx + (py - ay) * vy) / len2 : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  const dx = px - (ax + t * vx);
  const dy = py - (ay + t * vy);
  return dx * dx + dy * dy;
}

/**
 * Distance from a point to the nearest edge of a ring.
 *
 * Used as a room's usable radius about its centre: a spiral bounded by this
 * cannot wander through a wall, however crowded the room gets.
 */
export function distToRing(x: number, y: number, ring: [number, number][]): number {
  if (ring.length < 2) return 0;
  let best = Infinity;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    const d2 = segDist2(x, y, xj, yj, xi, yi);
    if (d2 < best) best = d2;
  }
  return Math.sqrt(best);
}

/**
 * Inside the ring, or standing ON its edge within `eps`.
 *
 * THE BUG THIS KILLS: a doorway is generated at EXACTLY the shared wall
 * coordinate (castle_plan.Draft.door — `y = ra[3]`, `x = ra[2]`), the client
 * walks the body to exactly that point (interiorNav's "land on the exact
 * server endpoint"), and `pointInRing` is a strict crossing-number test. On a
 * rect's MIN edge the two side-walls straddle the ray and the point reads
 * inside; on its MAX edge both fail `yi > y !== yj > y` and the same point
 * reads OUTSIDE. Every doorway is the max edge of exactly one of its two
 * rooms, so which way you walked through it decided whether the game believed
 * you had arrived — and a "no" re-teleported the player to the room's middle.
 *
 * Use this for "is this body settled in this room". Keep `pointInRing` itself
 * strict: wall-carving and corner-spot avoidance want a hard boundary.
 */
export function inRingOrNear(
  x: number,
  y: number,
  ring: [number, number][],
  eps = 0.35,
): boolean {
  if (pointInRing(x, y, ring)) return true;
  if (!(eps > 0) || ring.length < 2) return false;
  const e2 = eps * eps;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (segDist2(x, y, xj, yj, xi, yi) <= e2) return true;
  }
  return false;
}

/** Average of the first ring — good enough as a label anchor. */
export function ringCentroid(ring: [number, number][]): [number, number] {
  if (ring.length === 0) return [0, 0];
  let sx = 0;
  let sy = 0;
  for (const [x, y] of ring) {
    sx += x;
    sy += y;
  }
  return [sx / ring.length, sy / ring.length];
}
