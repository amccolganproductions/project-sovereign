/**
 * The led walk's breadcrumb trail: where the leader has actually walked.
 *
 * A soul leading the lord is followed ALONG HIS FOOTSTEPS, not toward a point
 * "so far behind wherever he stands now". The second rule cuts every corner
 * and every doorway: a leader who has just turned through a door is, as the
 * crow flies, on the far side of the wall, and a follower aimed 1.4 m behind
 * him along that straight line walks into the plaster. Following the trail
 * instead threads the door exactly where he threaded it.
 *
 * Positions are measured in ARC LENGTH (metres walked along the trail since
 * it began), on the floor plane only — the leader's anchor carries his own
 * float height, and a 3D length would bill that constant as distance.
 *
 * Pure geometry: no scene, no wisps. The interior tier records the leader
 * into it every frame and reads back the follower's stand point.
 */
import { Vector3 } from '@babylonjs/core';

export class LeadTrail {
  private pts: Vector3[] = [];
  /** Arc length at each point; strictly increasing. */
  private arc: number[] = [];

  /** Start afresh from where the leader stands. */
  reset(at: Vector3): void {
    this.pts = [at.clone()];
    this.arc = [0];
  }

  get empty(): boolean {
    return this.pts.length === 0;
  }

  /** Arc length of the newest point — where the leader is. */
  get headS(): number {
    return this.arc.length ? this.arc[this.arc.length - 1] : 0;
  }

  /** Arc length of the oldest point still remembered. */
  get tailS(): number {
    return this.arc.length ? this.arc[0] : 0;
  }

  /**
   * Record where the leader now stands. A step shorter than `minStep` is not
   * recorded (the trail would fill with jitter from the walkers' avoidance),
   * and returns false.
   */
  push(at: Vector3, minStep = 0.12): boolean {
    const n = this.pts.length;
    if (n === 0) {
      this.reset(at);
      return true;
    }
    const last = this.pts[n - 1];
    const d = Math.hypot(at.x - last.x, at.z - last.z);
    if (d < minStep) return false;
    this.pts.push(at.clone());
    this.arc.push(this.arc[n - 1] + d);
    return true;
  }

  /** The point `s` metres along the trail, clamped to its two ends. */
  pointAt(s: number): Vector3 {
    const n = this.pts.length;
    if (n === 0) return Vector3.Zero();
    if (s <= this.arc[0]) return this.pts[0].clone();
    if (s >= this.arc[n - 1]) return this.pts[n - 1].clone();
    let i = 1;
    while (i < n - 1 && this.arc[i] < s) i++;
    const a = this.pts[i - 1];
    const b = this.pts[i];
    const span = this.arc[i] - this.arc[i - 1] || 1;
    return Vector3.Lerp(a, b, (s - this.arc[i - 1]) / span);
  }

  /**
   * The route a follower standing at `sFrom` walks to reach `sTo`: every
   * breadcrumb strictly between the two, then the point at `sTo` itself.
   * Empty when `sTo` is not ahead of `sFrom`.
   */
  between(sFrom: number, sTo: number): Vector3[] {
    if (this.pts.length === 0 || sTo <= sFrom) return [];
    const out: Vector3[] = [];
    for (let i = 0; i < this.pts.length; i++) {
      const s = this.arc[i];
      if (s > sFrom + 1e-3 && s < sTo - 1e-3) out.push(this.pts[i].clone());
    }
    out.push(this.pointAt(sTo));
    return out;
  }

  /**
   * The nearest place on the trail to `p`, searched only over arc lengths
   * [sLo, sHi] (a follower's progress is local — a full search would let a
   * trail that doubles back past him snap his progress forward or back).
   * Returns its arc length and its plan-view distance from `p`.
   */
  project(p: Vector3, sLo: number, sHi: number): { s: number; d: number } {
    const n = this.pts.length;
    if (n === 0) return { s: 0, d: Infinity };
    if (n === 1) {
      return { s: this.arc[0], d: Math.hypot(p.x - this.pts[0].x, p.z - this.pts[0].z) };
    }
    let best = { s: this.arc[0], d: Infinity };
    for (let i = 1; i < n; i++) {
      if (this.arc[i] < sLo || this.arc[i - 1] > sHi) continue;
      const a = this.pts[i - 1];
      const b = this.pts[i];
      const vx = b.x - a.x;
      const vz = b.z - a.z;
      const len2 = vx * vx + vz * vz;
      const t = len2 > 1e-9
        ? Math.max(0, Math.min(1, ((p.x - a.x) * vx + (p.z - a.z) * vz) / len2))
        : 0;
      const cx = a.x + vx * t;
      const cz = a.z + vz * t;
      const d = Math.hypot(p.x - cx, p.z - cz);
      if (d < best.d) {
        best = { s: this.arc[i - 1] + t * (this.arc[i] - this.arc[i - 1]), d };
      }
    }
    return best;
  }

  /**
   * Forget the trail behind arc length `s`, keeping the segment that
   * contains it, so the arrays stay a few metres long however far the walk.
   */
  forgetBefore(s: number): void {
    let drop = 0;
    while (drop < this.pts.length - 2 && this.arc[drop + 1] <= s) drop++;
    if (drop > 0) {
      this.pts.splice(0, drop);
      this.arc.splice(0, drop);
    }
  }
}
