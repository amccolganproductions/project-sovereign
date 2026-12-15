import type { Observer, Scene } from '@babylonjs/core';
import type { MillMachine } from '../../net/BackendAPI';

/**
 * A MILL'S DRIVE — the one number every moving part of a mill turns by, inside
 * and out (the mill slice, CONTRACT section 3 / v2 B-C).
 *
 * The server says how hard the water or the wind is working the mill right
 * now (`payload.machine.drive`, 0.0-1.7: 0 stands still — night, heavy lying
 * snow with the sluice let down, becalmed or reefed in a gale). The outside
 * wheel or sails (world/wild/mill.ts) and the gear train inside
 * (world/machines) both turn at `value()`, so the shaft through the wall never
 * disagrees with the wheel on it.
 *
 * Eased, never snapped: a wheel with tons of wet oak in it takes seconds to
 * come up to speed and to run down. But a mill the lord WALKS INTO is already
 * at its pace — the drive starts at the server's value, it does not spin up
 * because he came through the door.
 *
 * The PRIME MOVER is the outside wheel or sails as the outdoor renderer drew
 * them: where its hub stands, its axis (a world unit vector, the axis its mesh
 * turns about) and its angle of the moment. The renderer may have moved the
 * wheel to the wall that faces the water (wild/works.ts layWheel, on an old
 * plan), so the inside train lines its shaft up on THIS, not on the
 * descriptor's copy of it.
 */

export type V3 = [number, number, number];

export interface PrimeMover {
  /** The hub, world. */
  hub: V3;
  /** The axis its mesh turns about (unit, world). */
  axis: V3;
  /** Signed rad/s about `axis` at drive 1. */
  omega: number;
  /** Its angle now (radians about `axis`). */
  angle(): number;
  /** The wheel's radius and width (the inside shaft starts at its hub's inner face). */
  r: number;
  w: number;
}

/** Seconds for the drive to close ~63% of the way to a new value. */
const EASE_S = 1.8;

export class MillDrive {
  readonly kind: string;
  /** Drawn shut: no water reaches the wheel (wild/works.ts laySluice). */
  readonly sluiceShut: boolean;
  /** A windmill's cloths furled (wild/mill.ts buildSails). */
  readonly reefed: boolean;
  /**
   * The wheel's hub height as the PLAN has it (the descriptor's `waterwheel`
   * part on the ground storey: metres over the pad, the wild frame's y), or
   * null. A new-plan mill's wheel hangs THERE (wild/works.ts layWheel), so
   * the shaft through the wall and the pit wheel on it agree with the wheel
   * outside by construction: the server, who sculpts the race, puts its
   * lowest buckets in the water.
   */
  readonly wheelHubY: number | null;
  private target: number;
  private shown: number;
  /** Set by the outdoor renderer when it draws the wheel or the sails. */
  prime: PrimeMover | null = null;
  private obs: Observer<Scene> | null = null;

  constructor(m: MillMachine) {
    this.kind = String(m.kind ?? '').toLowerCase(); // the server's casing may be 'Watermill'
    this.sluiceShut = m.sluice === 'shut';
    this.reefed = m.reefed === true;
    const w = m.parts.find((p) => p && p.part === 'waterwheel');
    this.wheelHubY = w && (w.z_level ?? 0) === 0 && typeof w.h === 'number' && Number.isFinite(w.h) ? w.h : null;
    this.target = clampDrive(m.drive);
    this.shown = this.target;
  }

  /** The drive the parts turn at now (eased). */
  value(): number {
    return this.shown;
  }

  /** A new drive from the server (or the dev hook): eased to. */
  setTarget(d: number): void {
    this.target = clampDrive(d);
  }

  step(dt: number): void {
    const t = Math.min(0.1, Math.max(0, dt));
    this.shown += (this.target - this.shown) * (1 - Math.exp(-t / EASE_S));
    // Nothing creeps: below a hair of the goal it IS the goal (0 stands still).
    if (Math.abs(this.target - this.shown) < 0.004) this.shown = this.target;
  }

  /** Step once a frame on this scene (before the parts that read it), until it is disposed. */
  attach(scene: Scene): void {
    if (this.obs) return;
    this.obs = scene.onBeforeRenderObservable.add(() => this.step(scene.getEngine().getDeltaTime() / 1000));
    scene.onDisposeObservable.addOnce(() => this.detach(scene));
  }

  detach(scene: Scene): void {
    if (this.obs) scene.onBeforeRenderObservable.remove(this.obs);
    this.obs = null;
  }
}

function clampDrive(d: unknown): number {
  const n = typeof d === 'number' && Number.isFinite(d) ? d : 0.6;
  return Math.max(0, Math.min(1.7, n));
}

/** The drive for a payload's machine, or null when the building has none (an old mill: as ever). */
export function millDriveOf(m: MillMachine | null | undefined): MillDrive | null {
  if (!m || !Array.isArray(m.parts) || m.parts.length === 0) return null;
  return new MillDrive(m);
}

/** What a turning thing multiplies its pace by (1 when there is no mill drive: today's pace). */
export interface DriveSource {
  value(): number;
}
