import { pointInRing, ringCentroid } from '../world/geometry';

/**
 * Corner posts for the valet shadow (page/valet epic) — pure geometry,
 * Babylon-free so it unit-tests in node (the position-model pattern).
 *
 * A shadowing attendant does not take a seat at the hearth or mill about
 * the floor: he stands in the corner, out of your face and out of the
 * doorway traffic, listening. cornerSpots() finds the room's true corners
 * (real turns of the wall, inset a step toward the middle); pickCorner()
 * chooses the one with the most clearance from the player, the doors, and
 * everyone already placed — deterministically, so refreshes converge.
 */

export type Pt = [number, number];

const d2 = (a: Pt, b: Pt): number => {
  const dx = a[0] - b[0];
  const dz = a[1] - b[1];
  return dx * dx + dz * dz;
};

export function cornerSpots(
  ring: Pt[],
  opts: { inset?: number; minTurnDeg?: number } = {},
): Pt[] {
  const inset = opts.inset ?? 0.6;
  const minTurn = ((opts.minTurnDeg ?? 25) * Math.PI) / 180;
  const n = ring.length;
  if (n < 3) return [];
  const [cx, cz] = ringCentroid(ring);
  // Inset along the corner's own BISECTOR, not toward the centroid (bug inbox
  // 10-21: in a long or L-shaped room the centroid lies nearly along one wall,
  // so a post inset 0.6 m "toward the middle" ended up 0.1 m from the wall -
  // inside its thickness). Along the bisector the clearance from BOTH walls is
  // the same whatever the room's shape. Falls back to the centroid direction
  // for a vertex that has no usable bisector.
  const toward = (vx: number, vz: number, i = -1): Pt => {
    if (i >= 0) {
      const [px, pz] = ring[(i + n - 1) % n];
      const [qx, qz] = ring[(i + 1) % n];
      const l1 = Math.hypot(px - vx, pz - vz);
      const l2 = Math.hypot(qx - vx, qz - vz);
      if (l1 > 1e-6 && l2 > 1e-6) {
        let bx = (px - vx) / l1 + (qx - vx) / l2;
        let bz = (pz - vz) / l1 + (qz - vz) / l2;
        const bl = Math.hypot(bx, bz);
        if (bl > 1e-3) {
          bx /= bl;
          bz /= bl;
          // The interior side: a reflex vertex's bisector points out.
          const probe = 0.05;
          if (!pointInRing(vx + bx * probe, vz + bz * probe, ring)) {
            bx = -bx;
            bz = -bz;
          }
          // Wall clearance ~ inset: along the bisector that is inset / sin(half
          // the interior angle), capped so a sharp point does not shoot across.
          const cosA = (((px - vx) * (qx - vx)) + ((pz - vz) * (qz - vz))) / (l1 * l2);
          const half = Math.acos(Math.max(-1, Math.min(1, cosA))) / 2;
          const reach = Math.min(inset * 1.6, (inset * 0.8) / Math.max(0.45, Math.sin(half)));
          const cand: Pt = [vx + bx * reach, vz + bz * reach];
          if (pointInRing(cand[0], cand[1], ring)) return cand;
        }
      }
    }
    const dx = cx - vx;
    const dz = cz - vz;
    const d = Math.hypot(dx, dz) || 1;
    return [vx + (dx / d) * inset, vz + (dz / d) * inset];
  };
  const out: Pt[] = [];
  for (let i = 0; i < n; i++) {
    const [px, pz] = ring[(i + n - 1) % n];
    const [vx, vz] = ring[i];
    const [nx, nz] = ring[(i + 1) % n];
    const a1 = Math.atan2(vx - px, vz - pz);
    const a2 = Math.atan2(nx - vx, nz - vz);
    let turn = Math.abs(a2 - a1);
    if (turn > Math.PI) turn = 2 * Math.PI - turn;
    if (turn < minTurn) continue; // a curve segment, not a corner
    const p = toward(vx, vz, i);
    if (pointInRing(p[0], p[1], ring)) out.push(p);
  }
  if (out.length) return out;
  // A near-circular room has no true corners: fall back to the ring points
  // nearest the bounding box's four corners (still "the edges of the room").
  let minX = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxZ = -Infinity;
  for (const [x, z] of ring) {
    minX = Math.min(minX, x);
    minZ = Math.min(minZ, z);
    maxX = Math.max(maxX, x);
    maxZ = Math.max(maxZ, z);
  }
  const bbox: Pt[] = [
    [minX, minZ],
    [minX, maxZ],
    [maxX, minZ],
    [maxX, maxZ],
  ];
  const picked = new Set<number>();
  for (const b of bbox) {
    let bestI = -1;
    let bestD = Infinity;
    ring.forEach((v, i) => {
      const dd = d2(v, b);
      if (dd < bestD) {
        bestD = dd;
        bestI = i;
      }
    });
    if (bestI >= 0) picked.add(bestI);
  }
  const fall: Pt[] = [];
  for (const i of picked) {
    const p = toward(ring[i][0], ring[i][1], i);
    if (pointInRing(p[0], p[1], ring)) fall.push(p);
  }
  return fall;
}

export function pickCorner(
  corners: Pt[],
  avoid: { player: Pt | null; doors: Pt[]; taken: Pt[] },
  seed: number,
): Pt | null {
  const PLAYER_GAP = 1.1;
  const TAKEN_GAP = 0.75;
  const ok = corners.filter(
    (c) =>
      (!avoid.player || d2(c, avoid.player) >= PLAYER_GAP * PLAYER_GAP) &&
      avoid.taken.every((t) => d2(c, t) >= TAKEN_GAP * TAKEN_GAP),
  );
  if (!ok.length) return null;
  // Out of your face AND out of the doorway traffic: maximise the nearer of
  // the two clearances. Deterministic tie-break folds the seed in at an
  // epsilon so equal corners pick stably per character.
  let best: Pt | null = null;
  let bestScore = -Infinity;
  ok.forEach((c, i) => {
    const dp = avoid.player ? Math.sqrt(d2(c, avoid.player)) : 99;
    const dd = avoid.doors.length
      ? Math.min(...avoid.doors.map((d) => Math.sqrt(d2(c, d))))
      : 99;
    const s = Math.min(dp, dd) + (((i + seed) % ok.length) + 1) * 1e-6;
    if (s > bestScore) {
      bestScore = s;
      best = c;
    }
  });
  return best;
}
