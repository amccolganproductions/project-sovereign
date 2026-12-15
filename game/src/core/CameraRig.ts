import {
  ArcRotateCamera,
  KeyboardEventTypes,
  PointerEventTypes,
  Scene,
  Vector3,
} from '@babylonjs/core';
import { effectiveUiScale, settings } from './settings';

export interface RigPreset {
  target: Vector3;
  radius: number;
  minRadius: number;
  maxRadius: number;
  /** Pitch when fully zoomed in (radians from vertical). CK3-like: oblique. */
  betaClose?: number;
  /** Pitch when fully zoomed out. CK3-like: near top-down. */
  betaFar?: number;
  alpha?: number;
  /** Pan clamp in world XZ. */
  panBounds?: { minX: number; maxX: number; minZ: number; maxZ: number };
  /** Glue the focus point to the ground. */
  heightAt?: (x: number, z: number) => number;
  /** Screen-edge scrolling. OFF by default: parking the cursor near the HUD
   *  kept dragging the map. Pan = click-drag / WASD; opt in per tier. */
  edgePan?: boolean;
  /** Near plane. Large scenes need a bigger one for depth precision
   *  (coastline z-tearing on tier 1 was near-plane starvation). */
  minZ?: number;
  /** Far plane. Defaults to maxRadius * 4, which is what every tier actually
   *  needs. Override only to buy MORE depth precision, never less. */
  maxZ?: number;
  /** Where the Home key returns to. Defaults to `target`/`radius` (reset view);
   *  the overworld points these at the player's home seat instead. */
  homeTarget?: Vector3;
  homeRadius?: number;
  /** Where a dive into a door ends (descendTo). Default: just outside minRadius. */
  descendRadius?: number;
  /** SOLID to the eye (a town's houses): while the camera is nearer than
   *  `eyeGuardRadius`, the eye is drawn in along its line to the focus rather
   *  than stand in or behind a wall. Never when the focus itself is inside. */
  eyeBlocked?: (x: number, y: number, z: number) => boolean;
  eyeGuardRadius?: number;
}

/**
 * HOW CLOSE A BODY MAY BE SEEN, at the game's 1 unit = 1 m (bug 20261202-221551
 * "I can't zoom in further than this": the town held the eye 13 m off while
 * the keep came to 2.6 over the same bodies). The keep's limits, ONE set for
 * every tier that draws people at that scale: the least radius, the near plane
 * that leaves the depth buffer for it, and the focus at body height over the
 * floor or the ground (a parley's two-shot frames faces, not feet).
 */
export const HUMAN_CLOSE = { minRadius: 2.6, minZ: 0.6, focusY: 1.1 } as const;

const EDGE_MARGIN = 26;
/** Metres under eyeGuardRadius over which the wall cut fades in (CameraRig.clearRadius). */
const EYE_GUARD_BLEND = 2;
/** The HUD bar owns the bottom strip — edge-pan triggers just above it. */
const HUD_CLEARANCE = 68;

/**
 * The tier-aware camera (M1 §9): a weighty, CK3-style rig. All input moves
 * GOALS; exponential smoothing trails them, so the camera glides and
 * settles. Pitch is a function of zoom — top-down when surveying, oblique
 * when close. Pan: left/middle drag, WASD/arrows (edge scroll exists but is
 * opt-in — reaching for the HUD must never drag the map).
 * Rotate: right drag or Q/E. Zoom: wheel, pulled toward the cursor.
 */
export class CameraRig {
  readonly camera: ArcRotateCamera;

  private targetGoal: Vector3;
  private radiusGoal: number;
  /** The zoom the eye eases along, never clamped by a wall: camera.radius is
   *  keepEyeClear's cut of it each frame. Easing from the CUT radius trapped
   *  the zoom-out against a town wall (w1 review U1: from a 1.7 m clamp the
   *  next frame's step stayed under the guard and was cut back again). */
  private radiusNow: number;
  private alphaGoal: number;
  private readonly betaClose: number;
  private readonly betaFar: number;
  private readonly keys = new Set<string>();
  private lastTime = 0;
  /** Set by the conversation camera; null means "pitch follows zoom". */
  private betaOverride: number | null = null;
  /** Only real pointer events set this — keeps edge-pan off in headless runs. */
  private lastPointerActivity = Number.NEGATIVE_INFINITY;
  private dragButton = -1;
  private lastDragX = 0;
  private lastDragY = 0;

  constructor(
    private readonly scene: Scene,
    private readonly preset: RigPreset,
  ) {
    this.betaClose = preset.betaClose ?? 1.02;
    this.betaFar = preset.betaFar ?? 0.32;
    this.targetGoal = preset.target.clone();
    this.radiusGoal = preset.radius;
    this.radiusNow = preset.radius;
    this.alphaGoal = preset.alpha ?? -Math.PI / 2;

    this.camera = new ArcRotateCamera(
      'rig',
      this.alphaGoal,
      this.betaFor(preset.radius),
      preset.radius,
      preset.target.clone(),
      scene,
    );
    this.camera.minZ = preset.minZ ?? 0.3;
    // Was `Math.max(4000, maxRadius * 4)` — a floor of 4000 on EVERY tier,
    // including an interior whose camera never leaves 24 units. Paired with a
    // 0.3 near plane that is a 13,000:1 range crammed into the depth buffer,
    // and since precision is dominated by the near plane, coplanar surfaces a
    // few metres away tore apart: the door leaves against their frames.
    // maxRadius * 4 already covers every tier's own fog end, so the floor was
    // buying nothing and costing everything. The small floor below is only so
    // a degenerate preset cannot clip its own scene away.
    this.camera.maxZ = preset.maxZ ?? Math.max(150, preset.maxRadius * 4);
    // All movement goes through the rig — no built-in inputs.
    this.camera.inputs.clear();

    scene.onPointerObservable.add((info) => {
      const ev = info.event as PointerEvent & WheelEvent;
      this.lastPointerActivity = performance.now();
      switch (info.type) {
        case PointerEventTypes.POINTERWHEEL: {
          const steps = Math.sign(ev.deltaY);
          const factor = steps > 0 ? 1.18 : 1 / 1.18;
          const next = Math.min(
            this.preset.maxRadius,
            Math.max(this.preset.minRadius, this.radiusGoal * factor),
          );
          // Zooming in leans the focus toward the cursor (CK3 feel).
          if (steps < 0 && next < this.radiusGoal) {
            // Toward what the eye SEES there: an invisible pick proxy (a
            // furnishing's or a soul's click box, visibility 0) is no place to
            // lean to. A camp's invisible floor (`floors:`, visibility 0 so it
            // stays clickable) and the open country's ground still are.
            const pick = this.scene.pick(this.scene.pointerX, this.scene.pointerY, (m) =>
              m.isEnabled(true) && m.isPickable && m.isVisible
              && (m.visibility > 0 || m.name.startsWith('floors:')
                || !!(m.metadata as { isGround?: boolean } | null)?.isGround));
            if (pick?.hit && pick.pickedPoint) {
              this.targetGoal.x += (pick.pickedPoint.x - this.targetGoal.x) * 0.24;
              this.targetGoal.z += (pick.pickedPoint.z - this.targetGoal.z) * 0.24;
            }
          }
          this.radiusGoal = next;
          break;
        }
        case PointerEventTypes.POINTERDOWN:
          this.dragButton = ev.button;
          this.lastDragX = ev.clientX;
          this.lastDragY = ev.clientY;
          break;
        case PointerEventTypes.POINTERUP:
          this.dragButton = -1;
          break;
        case PointerEventTypes.POINTERMOVE: {
          if (this.dragButton === -1) break;
          const dx = ev.clientX - this.lastDragX;
          const dy = ev.clientY - this.lastDragY;
          this.lastDragX = ev.clientX;
          this.lastDragY = ev.clientY;
          if (this.dragButton === 2) {
            // Right drag: rotate around the focus.
            this.alphaGoal -= dx * 0.008;
          } else {
            // Left/middle drag: pan, scaled by zoom so it feels 1:1.
            this.panByScreenDelta(-dx, -dy);
          }
          break;
        }
      }
    });

    scene.onKeyboardObservable.add((k) => {
      const key = k.event.key.toLowerCase();
      if (k.type === KeyboardEventTypes.KEYDOWN) this.keys.add(key);
      else this.keys.delete(key);
      if (k.type === KeyboardEventTypes.KEYDOWN && key === 'home') {
        // Snap to your realm when a home seat is known; else reset the view.
        this.moveTo(
          this.preset.homeTarget ?? this.preset.target,
          this.preset.homeRadius ?? this.preset.radius,
        );
      }
    });

    scene.onBeforeRenderObservable.add(() => this.update());
  }

  private betaFor(radius: number): number {
    const t =
      (radius - this.preset.minRadius) /
      Math.max(1e-3, this.preset.maxRadius - this.preset.minRadius);
    const s = Math.min(1, Math.max(0, t));
    const ease = s * s * (3 - 2 * s);
    return this.betaClose + (this.betaFar - this.betaClose) * ease;
  }

  private panByScreenDelta(dx: number, dy: number): void {
    const speed = this.camera.radius * 0.0013;
    const sin = Math.sin(this.camera.alpha);
    const cos = Math.cos(this.camera.alpha);
    // Screen-right in world XZ, then screen-up (toward the horizon).
    const rx = -sin;
    const rz = cos;
    const fx = -cos;
    const fz = -sin;
    this.targetGoal.x += (rx * dx - fx * dy) * speed;
    this.targetGoal.z += (rz * dx - fz * dy) * speed;
  }

  private update(): void {
    const now = performance.now();
    const dt = this.lastTime === 0 ? 0.033 : Math.min(0.1, (now - this.lastTime) / 1000);
    this.lastTime = now;

    // Keyboard pan (WASD/arrows) and rotation (Q/E).
    const panSpeed = this.camera.radius * 1.1 * dt;
    let px = 0;
    let pz = 0;
    if (this.keys.has('w') || this.keys.has('arrowup')) pz += 1;
    if (this.keys.has('s') || this.keys.has('arrowdown')) pz -= 1;
    if (this.keys.has('a') || this.keys.has('arrowleft')) px -= 1;
    if (this.keys.has('d') || this.keys.has('arrowright')) px += 1;
    if (this.keys.has('q')) this.alphaGoal += 1.3 * dt;
    if (this.keys.has('e')) this.alphaGoal -= 1.3 * dt;

    // Edge scroll — per-tier preset wins; unset tiers fall back to the
    // player's setting. Only while the pointer is actually moving about.
    if (
      (this.preset.edgePan ?? settings.current.edgePan) &&
      document.hasFocus() &&
      now - this.lastPointerActivity < 2000
    ) {
      const w = this.scene.getEngine().getRenderWidth();
      const h = this.scene.getEngine().getRenderHeight();
      const mx = this.scene.pointerX;
      const my = this.scene.pointerY;
      if (mx >= 0 && my >= 0 && mx <= w && my <= h) {
        if (mx < EDGE_MARGIN) px -= 1;
        else if (mx > w - EDGE_MARGIN) px += 1;
        if (my < EDGE_MARGIN) pz += 1;
        // The bar grows with the UI scale; the strip it owns grows with it
        // (bug inbox 10-21 scaling sweep: reaching for the HUD panned at scale 2).
        else if (my > h - HUD_CLEARANCE * effectiveUiScale() - EDGE_MARGIN) pz -= 1;
      }
    }

    if (px !== 0 || pz !== 0) {
      const sin = Math.sin(this.camera.alpha);
      const cos = Math.cos(this.camera.alpha);
      this.targetGoal.x += (-sin * px + -cos * pz) * panSpeed;
      this.targetGoal.z += (cos * px + -sin * pz) * panSpeed;
    }

    // Clamp pan and glue the focus to the ground.
    const b = this.preset.panBounds;
    if (b) {
      this.targetGoal.x = Math.min(b.maxX, Math.max(b.minX, this.targetGoal.x));
      this.targetGoal.z = Math.min(b.maxZ, Math.max(b.minZ, this.targetGoal.z));
    }
    if (this.preset.heightAt) {
      this.targetGoal.y = this.preset.heightAt(this.targetGoal.x, this.targetGoal.z);
    }

    // The weight: everything eases toward its goal.
    const k = 1 - Math.exp(-dt * 5.2);
    this.camera.target.x += (this.targetGoal.x - this.camera.target.x) * k;
    this.camera.target.y += (this.targetGoal.y - this.camera.target.y) * k;
    this.camera.target.z += (this.targetGoal.z - this.camera.target.z) * k;
    this.radiusNow += (this.radiusGoal - this.radiusNow) * k;
    this.camera.alpha += (this.alphaGoal - this.camera.alpha) * k;
    // Pitch is normally a pure function of zoom, and it is RE-IMPOSED here on
    // every frame — which is why writing camera.beta from outside used to be
    // erased within two frames, and why the conversation camera needed a
    // supported override rather than a setter. Of the zoom ASKED for: a wall
    // drawing the eye in must not tip the pitch flat into it.
    const betaGoal = this.betaOverride ?? this.betaFor(this.radiusNow);
    this.camera.beta += (betaGoal - this.camera.beta) * k;
    this.camera.radius = this.clearRadius(this.radiusNow);
  }

  /**
   * Hold the pitch, ignoring zoom. null hands it back to betaFor().
   *
   * The rig's most oblique setting is betaClose — 1.24 indoors, about 19
   * degrees above the horizon. Eye level is PI/2, and there was no way to ask
   * for it: no betaGoal field, no pitch setter, and update() overwriting any
   * external write on the next frame.
   */
  setBetaOverride(beta: number | null): void {
    this.betaOverride = beta;
  }

  /**
   * "Something else owns the camera — do not yank it."
   *
   * A flag other systems CHECK rather than a lock this class enforces, in the
   * same spirit as spotlightMode. Three places move the camera every frame on
   * their own initiative (a walk in flight, a typed deed's focusPlayer, a
   * stairs arrival) and any one of them would fight a conversation framing
   * for as long as it lasted.
   */
  cinematicHold = false;

  /** The yaw the camera is easing to (the conversation camera seeds a talk
   *  that opens with the pair on one spot from it, F5). */
  get yawGoal(): number {
    return this.alphaGoal;
  }

  /**
   * Frame two speakers: midpoint, a radius from their separation, and a yaw
   * perpendicular to the line between them, so both are in shot and neither
   * is behind the other.
   *
   * alpha easing here is NOT angle-wrapped — alphaGoal accumulates unbounded
   * from Q/E and from drags, so it can legitimately be at 40 radians. Picking
   * the raw perpendicular would send the camera the long way round the world.
   * The nearest equivalent angle is the whole reason for the round() line.
   */
  /**
   * Frame two anchors (or the same one twice, for a single).
   *
   * `yaw` swings the shot off the perpendicular — 0 is the flat two-shot
   * both faces are square to; anything else is an angled shot, and a slowly
   * growing value is an orbit. The cinematic shot list drives it.
   */
  frameTwoShot(
    a: Vector3,
    b: Vector3,
    opts?: { lift?: number; pad?: number; yaw?: number; axis?: number },
  ): void {
    const p = this.twoShotPose(a, b, opts);
    this.targetGoal = p.target;
    this.radiusGoal = p.radius;
    this.alphaGoal = p.alpha;
  }

  /**
   * Where frameTwoShot puts the camera (focus, radius, yaw) without moving
   * it, so the conversation camera can try a shot's candidate yaws for a
   * clear line before it cuts (cutaway v2, R18).
   *
   * `axis`: the flat yaw that `yaw` swings off, given instead of derived from
   * a->b. A single (a === b) has no axis of its own and, without one, keeps
   * the alpha it had and IGNORES `yaw` (otherwise atan2(0,0) would snap the
   * camera to a fixed compass point every frame) — so a single that must turn
   * to a clear angle passes the pair's axis.
   */
  twoShotPose(
    a: Vector3,
    b: Vector3,
    opts?: { lift?: number; pad?: number; yaw?: number; axis?: number },
  ): { target: Vector3; radius: number; alpha: number } {
    const mid = a.add(b).scale(0.5);
    mid.y += opts?.lift ?? 0.35;
    // ...where update() will hold it: the pan clamp and the ground glue, so a
    // candidate weighed for a clear line is the shot the camera takes (F9).
    const pb = this.preset.panBounds;
    if (pb) {
      mid.x = Math.min(pb.maxX, Math.max(pb.minX, mid.x));
      mid.z = Math.min(pb.maxZ, Math.max(pb.minZ, mid.z));
    }
    if (this.preset.heightAt) mid.y = this.preset.heightAt(mid.x, mid.z);
    const dx = b.x - a.x;
    const dz = b.z - a.z;
    const sep = Math.hypot(dx, dz);
    const radius = Math.min(
      this.preset.maxRadius,
      Math.max(this.preset.minRadius, sep * 1.15 + (opts?.pad ?? 3.4)),
    );
    // Perpendicular to the a->b axis: both faces to camera, neither eclipsed.
    const flat = opts?.axis !== undefined
      ? opts.axis
      : sep < 0.05
        ? this.alphaGoal - (opts?.yaw ?? 0)
        : Math.atan2(dz, dx) + Math.PI / 2;
    const want = flat + (opts?.yaw ?? 0);
    const turns = Math.round((this.alphaGoal - want) / (Math.PI * 2));
    return { target: mid, radius, alpha: want + turns * Math.PI * 2 };
  }

  /** Send the focus somewhere (breadcrumbs, transitions). */
  moveTo(point: Vector3, radius?: number): void {
    this.targetGoal = point.clone();
    if (radius !== undefined) {
      this.radiusGoal = Math.min(this.preset.maxRadius, Math.max(this.preset.minRadius, radius));
    }
  }

  /** Swing the orbit to a given yaw (harness + scripted shots). */
  orbitTo(alpha: number): void {
    this.alphaGoal = alpha;
  }

  /** Close in, the eye stands on the street side of every wall (preset.eyeBlocked):
   *  the radius to draw for the eased zoom `want`, which it never changes. Over
   *  the last EYE_GUARD_BLEND m under eyeGuardRadius the cut fades out, so the
   *  guard is crossed without a pop either way; and the eye never comes nearer
   *  than the near plane plus a hand, so the plane cannot slice the focus. */
  private clearRadius(want: number): number {
    const blocked = this.preset.eyeBlocked;
    const guard = this.preset.eyeGuardRadius ?? Infinity;
    if (!blocked || want >= guard) return want;
    const c = this.camera;
    const t = c.target;
    if (blocked(t.x, t.y, t.z)) return want;
    const floor = c.minZ + 0.4;
    const dx = Math.cos(c.alpha) * Math.sin(c.beta);
    const dy = Math.cos(c.beta);
    const dz = Math.sin(c.alpha) * Math.sin(c.beta);
    let cut = want;
    for (let s = 0.6; s < want; s += 0.25) {
      if (blocked(t.x + dx * s, t.y + dy * s, t.z + dz * s)) {
        cut = Math.min(want, Math.max(floor, s - 0.3));
        break;
      }
    }
    const f = Math.min(1, Math.max(0, (want - (guard - EYE_GUARD_BLEND)) / EYE_GUARD_BLEND));
    return cut + (want - cut) * f * f * (3 - 2 * f);
  }

  /** Cinematic dive toward a point — the first half of a tier descent. */
  descendTo(x: number, z: number): void {
    const y = this.preset.heightAt ? this.preset.heightAt(x, z) : this.targetGoal.y;
    this.targetGoal = new Vector3(x, y, z);
    this.radiusGoal = this.preset.descendRadius ?? this.preset.minRadius * 1.05;
  }

  /** Pull up and away — the first half of surfacing to a higher tier. */
  ascend(): void {
    this.radiusGoal = this.preset.maxRadius * 0.92;
  }

  /** Clear held keyboard/pointer state when parking or resuming a retained scene. */
  resetInput(): void {
    this.keys.clear();
    this.dragButton = -1;
    this.lastTime = 0;
  }

  /** Enter a new tier already moving: start high and glide down to rest. */
  settleIn(): void {
    this.radiusNow = Math.min(this.preset.maxRadius, this.radiusGoal * 1.6);
    this.camera.radius = this.radiusNow;
    this.camera.beta = this.betaFor(this.radiusNow);
  }

  describe() {
    return {
      alpha: this.camera.alpha,
      beta: this.camera.beta,
      radius: this.camera.radius,
      target: [this.camera.target.x, this.camera.target.y, this.camera.target.z] as [
        number,
        number,
        number,
      ],
    };
  }
}
