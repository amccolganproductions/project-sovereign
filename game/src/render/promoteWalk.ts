/**
 * A far figure promoted to a street pawn (Towns M1, F6): the pawn keeps the
 * rest of the far figure's walk instead of being routed afresh. RoadRouter
 * snapped a mid-segment start to the nearest road node, so a fresh route turned
 * her about to walk back to the node behind her before going on (the router
 * lays an end on its road's nearest point since 12-02; the far walk is still
 * hers to finish).
 *
 * Returns the waypoints to walk before `to` (the destination itself is not in
 * the list), or null when the road router must find the way.
 */
export function promotedWaypoints(
  from: { x: number; z: number },
  farRoute: { x: number; z: number }[] | null,
  to: { x: number; z: number },
): { x: number; z: number }[] | null {
  if (farRoute && farRoute.length) {
    const end = farRoute[farRoute.length - 1];
    if (Math.hypot(end.x - to.x, end.z - to.z) <= 0.5) return farRoute.slice(0, -1);
  }
  // as farWalk: a short step is a drift along the same road
  if (Math.hypot(to.x - from.x, to.z - from.z) < 10) return [];
  return null;
}
