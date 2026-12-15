/**
 * THE ABREAST LOCK's geometry (the player's arm-in-arm and hand-in-hand
 * walks, user 2026-10-04): pure plan-view maths, no scene, no wisps. The
 * interior tier owns the bodies (steerHoldLock); this is only the arithmetic
 * it shares between the two holds.
 *
 * Yaw convention is the wisps' own: yaw 0 faces +z, forward is
 * (sin yaw, cos yaw), and the right shoulder is (cos yaw, -sin yaw) — the
 * bench-fan convention steerNpcTails has always used for the arm side.
 */

/** Lateral distance from the lord's centre to a partner's, abreast. */
export const HOLD_SIDE_M = 0.62;
/** Single file: how far behind him, on his own footsteps, the first partner
 *  walks (a second walks twice as far). */
export const HOLD_FILE_M = 0.6;
/** Within this of the lord the lock takes a partner who was walking over. */
export const HOLD_ENGAGE_M = 1.5;
/** Further than this (a blink, a cut, a stair) the lock lets go and the old
 *  walk-over behaviour stands in until the partner is near again. */
export const HOLD_RELEASE_M = 2.5;
/** Side ⇄ single file, eased over this long. */
export const HOLD_SLIDE_S = 0.4;
/** Time constant of the leftover-offset decay (the lock taking a body that
 *  is not yet on its spot): ~95% gone in 0.4 s. */
export const HOLD_OFFSET_TAU_S = 0.13;
/** Time constant of the heading smoothing. */
export const HOLD_YAW_TAU_S = 0.15;
/** A heading change smaller than this is jitter, not a turn. */
export const HOLD_YAW_DEADBAND = 0.035;
/** Blocked-point tests run no more often than this. */
export const HOLD_CHECK_MS = 100;
/** A doorway this near the lord, on his road, puts the partners in file. */
export const HOLD_DOOR_NEAR_M = 1.0;
/** How close to a threshold his road (ahead) or footsteps (behind) must
 *  pass for that door to count as one he is going through. */
export const HOLD_DOOR_ON_ROUTE_M = 0.6;

/** An angle folded into (-π, π]. */
export function wrapPi(a: number): number {
  let d = a;
  while (d > Math.PI) d -= Math.PI * 2;
  while (d <= -Math.PI) d += Math.PI * 2;
  return d;
}

/**
 * Ease a heading toward `target` on real dt. A change inside the deadband is
 * ignored (avoidance nudges and waypoint string-pulls would otherwise rock a
 * locked partner about the lord's shoulder); a real turn is followed with a
 * short exponential lag, never a snap.
 */
export function easeHeading(cur: number | null, target: number, dt: number): number {
  if (cur === null) return target;
  const d = wrapPi(target - cur);
  if (Math.abs(d) < HOLD_YAW_DEADBAND) return cur;
  return wrapPi(cur + d * (1 - Math.exp(-dt / HOLD_YAW_TAU_S)));
}

/** 0..1 smoothstep, for the side ⇄ file blend. */
export function smooth01(t: number): number {
  const x = Math.max(0, Math.min(1, t));
  return x * x * (3 - 2 * x);
}

/** Which of the lord's sides a point stands on, for a heading: +1 right. */
export function sideOf(yaw: number, px: number, pz: number, qx: number, qz: number): 1 | -1 {
  const rx = Math.cos(yaw);
  const rz = -Math.sin(yaw);
  return (qx - px) * rx + (qz - pz) * rz >= 0 ? 1 : -1;
}

/**
 * Plan-view distance from `q` to the polyline that starts at `from` and runs
 * through `pts`, looked at only for its first `maxLen` metres (the stretch of
 * road the lord is about to walk).
 */
export function nearPolyline(
  from: { x: number; z: number },
  pts: readonly { x: number; z: number }[],
  q: { x: number; z: number },
  maxLen: number,
): number {
  let best = Math.hypot(q.x - from.x, q.z - from.z);
  let ax = from.x;
  let az = from.z;
  let walked = 0;
  for (const b of pts) {
    const vx = b.x - ax;
    const vz = b.z - az;
    const len2 = vx * vx + vz * vz;
    const t = len2 > 1e-9
      ? Math.max(0, Math.min(1, ((q.x - ax) * vx + (q.z - az) * vz) / len2))
      : 0;
    best = Math.min(best, Math.hypot(q.x - (ax + vx * t), q.z - (az + vz * t)));
    walked += Math.sqrt(len2);
    if (walked >= maxLen) break;
    ax = b.x;
    az = b.z;
  }
  return best;
}
