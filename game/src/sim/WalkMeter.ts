/**
 * The player's odometer — the one thing in the client that spends world time.
 *
 * Two clocks, never mixed. Real seconds drive presentation: shader time,
 * camera easing, the walk animation itself. World minutes are integers and
 * are spent ONLY by player action. This class is the bridge, and it is the
 * only one: it samples the player's own anchor every frame, integrates the
 * distance actually covered, and hands whole 5-metre quanta to the server —
 * which owns the clock and the remainder.
 *
 * Why per-frame sampling rather than measuring the route up front:
 *
 *   1. Ticks land DURING the walk. The old code awaited the entire animated
 *      walk and only then told the server, so a long stride across a hall
 *      played out with the world frozen and time lurched at the end.
 *   2. It is the TRUE path length. WispKit budgets `routeSpeed * dt` straight
 *      into `anchor` along the pathfound, string-pulled route, and the
 *      crowd-avoidance pass bends that same anchor around other souls.
 *      Integrating the anchor therefore captures the corners AND the bows —
 *      strictly more honest than any precomputed polyline, and far more
 *      honest than the straight-line `Vector3.Distance(from, to)` this
 *      replaces, which under-billed every path that went round a wall.
 *
 * The idle bob is applied to `root.position`, never to `anchor` (wisps.ts),
 * and the still-case de-overlap nudges only `root.position` too — so a
 * standing player's anchor is genuinely motionless and the deadzone below is
 * pure insurance rather than load-bearing.
 */
import type { Scene } from '@babylonjs/core/scene';
import type { Observer } from '@babylonjs/core/Misc/observable';
import { Vector3 } from '@babylonjs/core/Maths/math.vector';

// MIRROR: backend/world_clock.py — METRES_PER_MINUTE. The server does the
// arithmetic and owns the carried remainder; this is only how much we let
// pile up before we bother telling it.
const QUANTUM_M = 5;

/** Per-frame XZ noise floor. Below this, nothing happened. */
const DEAD_M = 0.02;

/**
 * A single-frame jump larger than this is a CUT, not a stride — a teleport,
 * a scene load, a wisp re-anchored at a door. Safe by a wide margin: the
 * default routeSpeed is 2.2 m/s, so one stride is 0.037 m at 60fps and still
 * only 0.11 m at 20fps.
 */
const TELEPORT_M = 1.5;

/** A Y jump this large is a floor change; the stairs are not billed here. */
const TELEPORT_Y = 0.5;

/** The server caps one call's charge; don't hand it an absurd backlog. */
const MAX_ACC_M = 300;

export interface WalkMeterPost {
  minutes: number;
  date: string;
  time: string;
  events?: string[];
}

export interface WalkMeterOpts {
  /** Live getter — re-read each frame, so it survives the wisp being replaced. */
  anchor: () => Vector3 | null;
  /**
   * Report metres walked. `at` is null for a report made MID-WALK: the body
   * may already be through a doorway while the server still has us in the
   * room we set out from, and no `ref` can honestly describe that pair — so
   * a walking report bills its metres and leaves the pin alone. The position
   * is written once, by settle()/finish(), when the walk has actually ended.
   */
  post: (metres: number, at: Vector3 | null, station?: string, stand?: boolean) => Promise<WalkMeterPost>;
  /** Called when the server says minutes were spent. */
  onMinutes?: (r: WalkMeterPost) => void;
  /** Narration the server handed back with the walk. */
  onEvents?: (lines: string[]) => void;
  /** Metres accumulated before posting a mid-walk report (default 5; outdoors passes 10). */
  quantumM?: number;
}

export class WalkMeter {
  private readonly opts: WalkMeterOpts;
  private readonly quantum: number;
  private observer: Observer<Scene> | null = null;
  private scene: Scene | null = null;
  private last: Vector3 | null = null;
  private acc = 0;
  private inFlight: Promise<void> | null = null;
  private dead = false;
  private pendingStation: string | undefined;
  /** Where the last report WITH coordinates stood him (pin()'s "unchanged" test). */
  private lastPin: { x: number; z: number } | null = null;
  private forcePost = false;
  private pendingStand = false;

  /** True while the player's own anchor moved on the most recent frame. */
  moving = false;
  /** Lifetime integrated path length, in metres. A probe hook. */
  metres = 0;
  /** World minutes this meter has caused to be spent. A probe hook. */
  ticks = 0;

  constructor(opts: WalkMeterOpts) {
    this.opts = opts;
    this.quantum = opts.quantumM ?? QUANTUM_M;
  }

  attach(scene: Scene): void {
    if (this.observer) return;
    this.scene = scene;
    this.dead = false;
    this.observer = scene.onBeforeRenderObservable.add(() => this.sample());
  }

  detach(): void {
    this.dead = true;
    if (this.observer && this.scene) {
      this.scene.onBeforeRenderObservable.remove(this.observer);
    }
    this.observer = null;
    this.scene = null;
    this.last = null;
    this.acc = 0;
    this.moving = false;
  }

  /**
   * Discard the next sample — an explicit cut whose distance must not count.
   * TELEPORT_M is the safety net for jumps we don't control; this is for the
   * ones we do.
   */
  suppressOnce(): void {
    this.last = null;
  }

  private sample(): void {
    const a = this.opts.anchor();
    if (this.dead || !a) {
      this.last = null;
      this.moving = false;
      return;
    }
    if (!this.last) {
      // First sight of a position seeds the baseline and bills nothing —
      // otherwise the delta from origin to spawn would fire a dozen ticks
      // the moment a scene loads.
      this.last = a.clone();
      this.moving = false;
      return;
    }
    if (Math.abs(a.y - this.last.y) > TELEPORT_Y) {
      this.last.copyFrom(a);          // a floor changed under them
      this.moving = false;
      return;
    }
    const dx = a.x - this.last.x;
    const dz = a.z - this.last.z;
    const d = Math.sqrt(dx * dx + dz * dz);   // XZ only: slopes are free
    if (d < DEAD_M) {
      this.moving = false;
      return;
    }
    if (d > TELEPORT_M) {
      this.last.copyFrom(a);          // a cut, not a walk
      this.moving = false;
      return;
    }
    this.acc = Math.min(MAX_ACC_M, this.acc + d);
    this.metres += d;
    this.last.copyFrom(a);
    this.moving = true;
    if (this.acc >= this.quantum) void this.flush(false); // mid-walk: metres only
  }

  /**
   * Hand what we have to the server.
   *
   * EXACTLY ONE POST IN FLIGHT, always. `walk_carry_m` is a read-modify-write
   * on the player's pose row, so two overlapping reports silently lose metres
   * and can double-charge. Anything accumulated while we waited flushes on
   * the way out.
   */
  private flush(withCoords = true): Promise<void> {
    if (this.inFlight) return this.inFlight;
    if (this.acc <= 0 && this.pendingStation === undefined && !this.forcePost && !this.pendingStand) return Promise.resolve();

    const send = this.acc;
    const station = this.pendingStation;
    const stand = this.pendingStand;
    this.pendingStand = false;
    this.acc = 0;
    this.pendingStation = undefined;
    this.forcePost = false;

    const at = withCoords ? (this.opts.anchor()?.clone() ?? Vector3.Zero()) : null;
    const run = (async () => {
      try {
        const r = await this.opts.post(send, at, station, stand);
        // Pinned only once the server HAS it: a failed pin is retried by the next pin().
        if (at) this.lastPin = { x: at.x, z: at.z };
        if (this.dead) return;         // the scene went away mid-request
        if (r.minutes > 0) {
          this.ticks += r.minutes;
          this.opts.onMinutes?.(r);
        }
        if (r.events?.length) this.opts.onEvents?.(r.events);
      } catch {
        /* A dropped report costs at most a few metres of billing. */
      }
    })().finally(() => {
      this.inFlight = null;
      if (!this.dead && this.acc >= this.quantum) void this.flush(withCoords);
    });

    this.inFlight = run;
    return run;
  }

  /**
   * Force a report now — the end of a deliberate walk.
   *
   * Always posts, even at nearly zero, because this doubles as "tell the
   * server where I am": a hop shorter than one quantum would otherwise never
   * be reported at all, and sitting down must carry its station.
   */
  finish(opts?: { station?: string; stand?: boolean }): Promise<void> {
    if (this.dead) return Promise.resolve();
    if (opts?.stand) this.pendingStand = true;
    if (opts?.station !== undefined) this.pendingStation = opts.station;
    if (this.inFlight) return this.inFlight.then(() => this.flush());
    return this.flush();
  }

  /**
   * Drain everything and settle before the ground moves under us.
   *
   * MUST be awaited before any `travel()`. `/api/pose` derives its `ref` from
   * wherever the player stands when it lands, so a report still in flight when
   * the room changes writes the OLD room's coordinates into the NEW room's
   * pose.
   */
  async settle(): Promise<void> {
    if (this.dead) return;
    if (this.inFlight) await this.inFlight;
    await this.flush();
    if (this.inFlight) await this.inFlight;
    this.last = null;   // the room is about to change; reseed on next sight
    this.acc = 0;
  }

  /**
   * Pin where he stands NOW, coordinates and all (PLAN_EARSHOT A4): the street tier calls it
   * before every talk request (and so in follow mode, where a superseded stroll never reaches
   * finish()), so the server measures his earshot from where he is. Bills what is pending with
   * it; a no-op when he has not moved since the last pin. Street only: there is no doorway
   * mid-stroll in the open, so live coordinates under the town's ref are honest.
   */
  async pin(): Promise<void> {
    if (this.dead) return;
    while (this.inFlight) await this.inFlight;
    const a = this.opts.anchor();
    if (this.dead || !a) return;
    const p = this.lastPin;
    if (this.acc <= 0 && p && Math.hypot(a.x - p.x, a.z - p.z) < 0.5) return;
    this.forcePost = true;
    await this.flush();
  }

  /** The server already has him here (a pose restored on spawn): pin() need not repeat it. */
  notePinned(x: number, z: number): void {
    this.lastPin = { x, z };
  }

  /** Metres still owed before the next world minute. For a HUD readout. */
  metresUntilNextTick(): number {
    return Math.max(0, QUANTUM_M - (this.acc % QUANTUM_M));
  }

  /** Whether a report is in flight — probes wait on this. */
  pending(): boolean {
    return this.inFlight !== null;
  }
}
