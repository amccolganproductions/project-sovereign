/**
 * Unified NPC position model (M1 §3) — the substrate for the design pillar
 * "every NPC has a precise position at every tick, even while travelling."
 *
 * One Position type resolves across all tiers:
 *  - room:       inside a building, room-local coordinates
 *  - settlement: outdoors in a settlement, settlement-local coordinates
 *  - road:       travelling an overworld road edge, parameterized by t ∈ [0,1]
 *  - node:       at an abstract location node (county POI, unmaterialized place)
 *
 * The backend mirror lives in backend/position_model.py — keep the two in
 * sync. The M3 tick engine writes these; the renderer only reads them.
 */

export type Vec2 = [number, number];

export type Position =
  | { kind: 'room'; room_id: string; x: number; z: number }
  | { kind: 'settlement'; settlement_id: string; x: number; z: number }
  | {
      kind: 'road';
      from: string;
      to: string;
      /** Road polyline in world/map coordinates (from travel_routing paths). */
      path: Vec2[];
      /** Journey progress along the path, 0 = from, 1 = to. */
      t: number;
      /** Game tick at which the journey completes (set by the tick engine). */
      eta_tick?: number;
    }
  | { kind: 'node'; node_id: string };

export interface ResolvedPoint {
  x: number;
  z: number;
  /** Which coordinate space (x, z) is expressed in. */
  space: 'room' | 'settlement' | 'world';
  /** The id anchoring that space (room/settlement) or the road edge/node. */
  ref: string;
}

/**
 * Arc-length parameterized point along a polyline: t = 0.5 is halfway along
 * the road's real distance, not halfway through its vertex list. This is the
 * exact coordinate of a traveller at tick time.
 */
export function roadPointAt(path: Vec2[], t: number): Vec2 {
  if (path.length === 0) return [0, 0];
  if (path.length === 1 || t <= 0) return [path[0][0], path[0][1]];
  const clamped = Math.min(1, t);

  const cumulative: number[] = [0];
  let total = 0;
  for (let i = 1; i < path.length; i++) {
    total += Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]);
    cumulative.push(total);
  }
  if (total === 0) return [path[0][0], path[0][1]];

  const target = clamped * total;
  let seg = 1;
  while (seg < cumulative.length - 1 && cumulative[seg] < target) seg++;
  const segStart = cumulative[seg - 1];
  const segLen = cumulative[seg] - segStart;
  const f = segLen === 0 ? 0 : (target - segStart) / segLen;
  return [
    path[seg - 1][0] + (path[seg][0] - path[seg - 1][0]) * f,
    path[seg - 1][1] + (path[seg][1] - path[seg - 1][1]) * f,
  ];
}

/**
 * Resolve a Position to a concrete point. `node` positions have no
 * coordinates of their own — the caller looks the node up in its tier data —
 * so they resolve to null here.
 */
export function resolvePosition(position: Position): ResolvedPoint | null {
  switch (position.kind) {
    case 'room':
      return { x: position.x, z: position.z, space: 'room', ref: position.room_id };
    case 'settlement':
      return {
        x: position.x,
        z: position.z,
        space: 'settlement',
        ref: position.settlement_id,
      };
    case 'road': {
      const [x, z] = roadPointAt(position.path, position.t);
      return { x, z, space: 'world', ref: `${position.from}->${position.to}` };
    }
    case 'node':
      return null;
  }
}
