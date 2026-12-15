import {
  Color3,
  Constants,
  DynamicTexture,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  SpotLight,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import { rawImageProcessing } from './palette';
import type { AtmosState } from './atmosphere';
import { atmosphereOf } from './atmosphere';
import { worldDateKey } from '../core/timeBus';
import { moonIllum } from '../core/sun';

/**
 * Sunlight through windows.
 *
 * This is how a room gets a DIRECTION without a world sun in it. A directional
 * light indoors is not usable: the interior cutaway drops whichever exterior
 * walls face the camera, so anything that depended on walls to occlude the sun
 * would swing its light every time the player orbited — light that moves when
 * the camera moves reads as a bug, not as weather.
 *
 * A window does not have that problem. Its position and its facing are fixed
 * in the wall, so where its light lands depends only on the SUN's angle and
 * the window's own normal. Orbit all you like; the pool stays put. And because
 * it is the sun's angle that places it, the pool sweeps across the floor over
 * a game day and shortens toward noon — which is the whole payoff of having a
 * clock at all.
 *
 * Drawn the way this codebase draws everything repeated (see blink.ts): thin
 * instances of ONE quad, matrices written into a pre-allocated buffer, one
 * draw call for every window in the building, built lazily so a windowless
 * cellar never pays for it.
 */

/** What InteriorTier already knows about each window. */
export interface WindowLike {
  x: number;
  z: number;
  w: number;
  /** OUTWARD normal — points away from the room. */
  nx: number;
  nz: number;
  /** The opening's top and sill over its floor, where known (a castle's
   *  window: render/castleWindows) — how far in its light reaches and how
   *  long its pool is. */
  head?: number;
  sill?: number;
  /** The colour its glass lends the light (stained glass; shutters' dim
   *  boards), multiplied into the sun's. */
  tint?: readonly [number, number, number];
  /** The polygon of the room whose wall this is, on this window's storey: the
   *  floor its sunlight may land on. A pool is kept wholly inside it - it is
   *  shortened, then dropped, before it hangs over a courtyard or the next
   *  wing. Absent: no containment (the old behaviour). */
  roomPoly?: ReadonlyArray<readonly [number, number]>;
}

/** Top of the window opening above its floor. Sets how far in the light reaches. */
const SILL_TOP = 2.0;
/** Above the floor lift (0.02-0.03) and the rug lift (0.045). Load-bearing. */
const POOL_LIFT = 0.06;
/** Beyond this the pool is a smear across the whole room rather than a shaft. */
const MAX_REACH = 9;
/** Pools per storey. They are thin instances of ONE quad — one draw call
 *  however many — re-placed only while the light eases (InteriorTier), so
 *  the cap only guards against a runaway list. It stood at 64 until the
 *  castle facades v3 plan (every clear bay of a room's wall takes a light)
 *  put a great keep's storey past it, and the windows after the 64th cast
 *  no sun at all. */
const MAX_POOLS = 160;
/** Real lights at the best-facing windows. Kept small: Babylon walks a
 *  mesh's lights in scene order and STOPS at maxSimultaneousLights. */
const SPOT_COUNT = 3;
/** A pool is never drawn nearer its window than this (its rear edge stands off the wall). */
const POOL_MIN_REACH = 0.6;
/** ...nor shorter than this share of its natural length (a patch, not a speck). */
const POOL_MIN_STRETCH = 0.5;
/** The rear edge of a pool stands at least this far from its window. */
const POOL_REAR_OFF = 0.35;
/** A window's centre can stand a little outside its room's ring (a thick wall is
 *  centred on the ring, the window on its outer side): the rear edge of a pool
 *  may start that far behind the ring and still be in the room. */
const POOL_REAR_SLACK = 0.5;
/** ...and a point swung BEHIND the window's plane by an oblique sun (the
 *  window-side corners of the quad) may stand this far behind it, in the wall's
 *  own body - and no further, or it is the neighbouring room's floor. A sun
 *  grazing the wall (under POOL_GRAZING: the pool is a sliver of ~no light)
 *  gets only a hair's worth. */
const POOL_BEHIND_OBLIQUE = 0.25;
const POOL_BEHIND_GRAZING = 0.05;
const POOL_GRAZING = 0.3;

/** Even-odd point-in-polygon. */
function inPoly(x: number, z: number, poly: ReadonlyArray<readonly [number, number]>): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, zi] = poly[i];
    const [xj, zj] = poly[j];
    if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside;
  }
  return inside;
}

/**
 * A pool is the oriented quad (half-length `hl` along the ground track g,
 * half-width `hw` across it) centred `reach` out from its window: every
 * corner, the middle of each end and the centre must stand inside the room.
 * A point may stand behind the ring, in the wall's own body, when it is within
 * POOL_REAR_SLACK of the window's plane (measured square to the wall, not
 * along the sun: an oblique sun swings the window-side corners of the quad
 * back across the wall line, and they are as much in the wall as the rear
 * ones). One that crosses a wall further is a sunbeam hanging over the
 * courtyard.
 */
function poolInside(
  poly: ReadonlyArray<readonly [number, number]>,
  wx: number,
  wz: number,
  nx: number,
  nz: number,
  gx: number,
  gz: number,
  reach: number,
  hl: number,
  hw: number,
  behind: number,
): boolean {
  const cx = wx + gx * reach;
  const cz = wz + gz * reach;
  const px = -gz;
  const pz = gx;
  for (const a of [-1, 0, 1]) {
    for (const b of [-1, 0, 1]) {
      const x = cx + gx * hl * a + px * hw * b;
      const z = cz + gz * hl * a + pz * hw * b;
      if (inPoly(x, z, poly)) continue;
      // how far into the room the point stands, from the window's plane
      const depth = -((x - wx) * nx + (z - wz) * nz);
      if (depth >= -behind && depth <= POOL_REAR_SLACK && inPoly(x - nx * POOL_REAR_SLACK, z - nz * POOL_REAR_SLACK, poly)) continue;
      return false;
    }
  }
  return true;
}

/**
 * Where a window's pool may lie so that it stays in its room: the reach
 * (centre out from the window, along the sun's ground track) and the stretch,
 * or null when no placement does.
 *
 * The quad's LENGTH is capped in metres by its rear edge's stand-off from the
 * wall, measured square to the wall (POOL_REAR_OFF, not along the sun), and
 * not by anything in the window's own size. Where that cap would take the
 * stretch under POOL_MIN_STRETCH the stretch is held at the minimum and the
 * pool moves further INTO the room instead - a high sun through a tall wide
 * window (summer noon) lays a short patch a little way in, it does not lay
 * none. Reach is stepped toward the window while the quad still crosses a wall.
 */
export function solvePool(
  win: WindowLike,
  dx: number,
  dz: number,
  facing: number,
  reach: number,
  stretch: number,
  tall: number,
): { reach: number; stretch: number } | null {
  const poly = win.roomPoly;
  if (!poly) return { reach, stretch };
  const hw = 0.5 * win.w * 1.15;
  const natural = win.w * 1.25 * tall; // metres long at stretch 1
  // The stand-off square to the wall that keeps the quad's window-side
  // corners (swung back by an oblique sun: hw across the track) within the
  // slack, and its rear edge POOL_REAR_OFF off the wall - as a length along
  // the track.
  const swing = hw * Math.sqrt(Math.max(0, 1 - facing * facing));
  const behind = facing >= POOL_GRAZING ? POOL_BEHIND_OBLIQUE : POOL_BEHIND_GRAZING;
  const standOff = Math.max(POOL_REAR_OFF, swing - behind);
  const rearAlong = standOff / Math.max(0.3, facing);
  const rMin = rearAlong + 0.5 * natural * POOL_MIN_STRETCH;
  let tried = -1;
  for (let r = reach; r >= POOL_MIN_REACH - 1e-9; r -= 0.3) {
    let rEff = r;
    let st = Math.min(stretch, (2 * (r - rearAlong)) / natural);
    if (st < POOL_MIN_STRETCH) {
      st = POOL_MIN_STRETCH;
      rEff = Math.max(r, rMin);
    }
    if (rEff === tried) break; // every nearer step lands on this one
    if (poolInside(poly, win.x, win.z, win.nx, win.nz, dx, dz, rEff, 0.5 * natural * st, hw, behind)) {
      return { reach: rEff, stretch: st };
    }
    if (st === POOL_MIN_STRETCH && rEff > r) tried = rEff;
  }
  return null;
}

export class WindowLight {
  private quad: Mesh | null = null;
  private mat: StandardMaterial | null = null;
  private tex: DynamicTexture | null = null;
  private matrices = new Float32Array(0);
  private colours = new Float32Array(0);
  private capacity = 0;
  private spots: SpotLight[] = [];
  private windows: WindowLike[] = [];
  private baseY = 0;
  /** Whether the next refresh after a setWindows says what the room
   *  containment did, once, on the console. */
  private logPending = false;

  constructor(private readonly scene: Scene) {}

  /** Point it at one level's windows. Safe to call on every level change. */
  setWindows(windows: WindowLike[], baseY: number): void {
    this.windows = windows.slice(0, MAX_POOLS);
    this.baseY = baseY;
    this.logPending = true;
  }

  /**
   * Place the pools for one moment of light.
   *
   * The sun travels along `sunDir`. Light enters a window only when it is
   * heading INTO the room — that is, opposing the outward normal — so
   * `-dot(sunDirXZ, n)` is both the test and the strength: a window square-on
   * to the sun throws a bright pool, one edge-on throws almost nothing, and
   * one facing away throws none at all.
   */
  refresh(state: AtmosState): void {
    const d = state.sunDir;
    const down = -d.y; // positive while the sun is above the horizon
    const wanted: Array<{ m: Matrix; a: number; moon?: number; at: Vector3; tint?: readonly [number, number, number] }> = [];
    const moon = moonPool(this.scene, state); // MOONLIGHT, below the class

    if (down > 0.05 && this.windows.length > 0) {
      const gx = d.x;
      const gz = d.z;
      const gLen = Math.hypot(gx, gz) || 1;
      const yaw = -Math.atan2(gz / gLen, gx / gLen);
      // Stretched along the sun's ground track by the same factor that makes
      // the throw long — a low sun lays a long thin parallelogram, a high one
      // a short square patch under the sill.
      const stretch = Math.min(3.2, 1 / Math.max(0.3, down));
      const dx = gx / gLen;
      const dz = gz / gLen;
      let shortened = 0;
      let dropped = 0;

      for (const win of this.windows) {
        const facing = -(gx * win.nx + gz * win.nz) / gLen;
        if (facing <= 0.05) continue; // sun is behind this wall
        // How far in the light reaches: shallow sun, long throw — from the
        // opening's own middle height where it is known (a castle's window).
        // Clamped, or a sun near the horizon would slide the pool into the
        // next county.
        const mid = win.head !== undefined ? (win.head + (win.sill ?? 0)) / 2 : SILL_TOP;
        const reach = Math.min(MAX_REACH, mid / down);
        // a tall opening lays a longer pool; any other the patch it always did
        const tall = win.head !== undefined ? Math.max(0.6, (win.head - (win.sill ?? 0)) / 1.6) : 1;
        // THE POOL STAYS IN ITS ROOM. The throw is long and the quad longer
        // (a low sun: 3.2 times its natural length, half of it ahead of the
        // centre), so a room shallower than the throw, or a window facing a
        // courtyard, laid the pool over open air at the storey's height.
        // Step the reach in, and clamp the stretch so the rear edge keeps off
        // the window (solvePool), until the whole quad is inside the room;
        // none does: no pool.
        let poolReach = reach;
        let poolStretch = stretch;
        if (win.roomPoly) {
          const hit = solvePool(win, dx, dz, facing, reach, stretch, tall);
          if (!hit) {
            dropped++;
            continue;
          }
          poolReach = hit.reach;
          poolStretch = hit.stretch;
          if (poolReach < reach - 1e-6 || poolStretch < stretch - 1e-6) shortened++;
        }
        const cx = win.x + dx * poolReach;
        const cz = win.z + dz * poolReach;
        wanted.push({
          m: Matrix.Compose(
            new Vector3(win.w * 1.25 * poolStretch * tall, 1, win.w * 1.15),
            Quaternion.FromEulerAngles(0, yaw, 0),
            new Vector3(cx, this.baseY + POOL_LIFT, cz),
          ),
          // Square-on windows read brightest; the whole thing fades out with
          // the sun so dusk dims the room before night blacks it.
          a: 0.34 * facing * (1 - state.night),
          moon: moon * facing,
          at: new Vector3(cx, this.baseY, cz),
          tint: win.tint,
        });
      }
      if (this.logPending) {
        this.logPending = false;
        console.debug(
          `[placement] sun pools: ${this.windows.length} windows on show, ${shortened} shortened to stay in their room, ${dropped} dropped`,
        );
      }
    }

    // Real light, not just a decal on the floor.
    //
    // The pools alone drew a patch of brightness that lit NOTHING — a table
    // standing in one kept its dark legs, because an additive quad lying on
    // the boards cannot illuminate anything above them. Reported from play,
    // and quite right. These spots are what makes the room brighter near a
    // window: they fall on furniture, on walls, on people.
    //
    // A FIXED pool, created once and never added to or removed: adding a
    // light dirties every material in the scene and forces a recompile, and
    // a recompile mid-play is a visible hitch. Unused ones sit at intensity 0.
    this.tuneSpots(wanted, state);

    if (wanted.length === 0) {
      if (this.quad) this.quad.setEnabled(false);
      return;
    }
    this.ensure(wanted.length);
    const q = this.quad!;
    q.setEnabled(true);

    for (let i = 0; i < this.capacity; i++) {
      const item = wanted[i];
      if (item) {
        item.m.copyToArray(this.matrices, i * 16);
        const t = item.tint ?? [1, 1, 1];
        this.colours[i * 4] = state.sunColor.r * t[0];
        this.colours[i * 4 + 1] = state.sunColor.g * t[1];
        this.colours[i * 4 + 2] = state.sunColor.b * t[2];
        this.colours[i * 4 + 3] = item.a + (item.moon ?? 0);
      } else {
        // Park the unused ones at the origin with zero scale and zero alpha —
        // the buffer never shrinks, so there is always a tail to hide.
        Matrix.Scaling(0, 0, 0).copyToArray(this.matrices, i * 16);
        this.colours[i * 4 + 3] = 0;
      }
    }
    q.thinInstanceBufferUpdated('matrix');
    q.thinInstanceBufferUpdated('color');
  }

  /**
   * Aim the spot pool at the brightest few windows.
   *
   * Only a handful, because Babylon walks a mesh's lights in SCENE ORDER and
   * stops at maxSimultaneousLights — it does not pick the nearest — and an
   * interior merges its world into a couple of dozen enormous meshes, so
   * per-mesh light culling buys nothing. Few and well-chosen beats many.
   */
  private tuneSpots(wanted: Array<{ m: Matrix; a: number; at: Vector3 }>, state: AtmosState): void {
    if (this.spots.length === 0) {
      if (wanted.length === 0) return;
      for (let i = 0; i < SPOT_COUNT; i++) {
        const s = new SpotLight(
          `windowsun${i}`,
          Vector3.Zero(),
          new Vector3(0, -1, 0),
          // Wide cone, steep exponent — and the exponent is the load-bearing
          // half. Babylon's spot cutoff is a HARD test against the cone angle
          // (`if (cosAngle >= lightDirection.w)`), so a wide cone at the
          // default exponent 2 stamps a visible ARC on the floor: across a
          // great hall that reads as a patch of haze, not as sun. Keeping the
          // cone wide and letting cos^10 take the rim to ~1% means the edge
          // falls off before the cutoff ever bites — the beam is soft where
          // it matters and the boundary is nowhere.
          1.6,
          10,
          this.scene,
        );
        s.intensity = 0;
        s.specular = Color3.Black();
        this.spots.push(s);
      }
    }
    // Brightest first — `a` already folds in how square-on the window is.
    const best = [...wanted].sort((p, q) => q.a - p.a).slice(0, this.spots.length);
    for (let i = 0; i < this.spots.length; i++) {
      const s = this.spots[i];
      const w = best[i];
      if (!w) {
        s.intensity = 0;
        continue;
      }
      // Sit it above the pool and aim it the way the sun is going, so the
      // light falls where the patch is rather than beside it.
      s.position.set(w.at.x - state.sunDir.x * 2, w.at.y + 2.4, w.at.z - state.sunDir.z * 2);
      s.direction = state.sunDir;
      s.diffuse = state.sunColor;
      s.range = 11;
      // The exponent costs most of the pool's brightness (cos^10 is 1 only on
      // the axis), so the intensity buys it back. Judged on the great hall at
      // 2pm, where the old pair of cones was plainest.
      s.intensity = 3.4 * w.a;
    }
  }

  private ensure(want: number): void {
    if (!this.quad) {
      // Lazily: a building with no windows on any level never allocates.
      const q = MeshBuilder.CreateGround('windowlight', { width: 1, height: 1 }, this.scene);
      q.material = this.material();
      q.isPickable = false;
      q.alwaysSelectAsActiveMesh = true;
      q.doNotSyncBoundingInfo = true;
      // Under bodies (1) and halos (2): a soul always composites over the
      // patch of light they are standing in, never under it.
      q.alphaIndex = 0;
      this.quad = q;
    }
    if (want <= this.capacity) return;
    this.capacity = Math.max(want, this.capacity * 2, 8);
    this.matrices = new Float32Array(this.capacity * 16);
    this.colours = new Float32Array(this.capacity * 4);
    this.quad.thinInstanceSetBuffer('matrix', this.matrices, 16, false);
    this.quad.thinInstanceSetBuffer('color', this.colours, 4, false);
  }

  private material(): StandardMaterial {
    if (this.mat) return this.mat;
    const m = new StandardMaterial('mat:windowlight', this.scene);
    const t = this.gradient();
    m.emissiveTexture = t;
    m.opacityTexture = t;
    m.emissiveColor = new Color3(1, 1, 1);
    m.diffuseColor = Color3.Black();
    m.specularColor = Color3.Black();
    m.disableLighting = true;
    m.alphaMode = Constants.ALPHA_ADD;
    m.disableDepthWrite = true;
    m.backFaceCulling = false;
    // Additive light is already a final value; a tone curve on it changes the
    // sum. Same reasoning as the halos and the blink trails.
    m.imageProcessingConfiguration = rawImageProcessing();
    this.mat = m;
    return m;
  }

  /**
   * A soft-edged RECTANGLE, because that is the shape of a window.
   *
   * The first version used a radial gradient — the halo recipe, reached for
   * out of habit — and it drew circular blobs on the floor under square
   * openings. Reported from play in exactly those words. A window casts the
   * shape of its own opening; only the EDGES are soft, and they are softer
   * along the throw than across it because the light spreads as it travels.
   *
   * Deliberately mipless: an unmipped texture cannot have its upper mips
   * zeroed by the VRAM churn that turns long-lived mipmapped textures black
   * when llama trades the card.
   */
  private gradient(): DynamicTexture {
    if (this.tex) return this.tex;
    const size = 64;
    const t = new DynamicTexture('windowlight:grad', size, this.scene, false);
    const g = t.getContext() as CanvasRenderingContext2D;
    g.clearRect(0, 0, size, size);
    // Build the falloff as a separable pair of linear ramps: bright plateau
    // in the middle, feathered at all four edges. A box blur of a rectangle,
    // which is what a real penumbra approximates anyway.
    const img = g.createImageData(size, size);
    const ramp = (v: number, feather: number): number => {
      // v is 0..1 across the axis; 0 at both edges, 1 across the plateau.
      const d = Math.min(v, 1 - v) * 2; // 0 at an edge, 1 at the centre
      return Math.max(0, Math.min(1, d / feather));
    };
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        // Softer across the throw (u) than along the sill (v): the beam
        // spreads as it crosses the room, and a hard far edge reads as a
        // decal rather than as light.
        const a = ramp((x + 0.5) / size, 0.55) * ramp((y + 0.5) / size, 0.3);
        const i = (y * size + x) * 4;
        img.data[i] = 255;
        img.data[i + 1] = 255;
        img.data[i + 2] = 255;
        img.data[i + 3] = Math.round(255 * a * a * (0.55 + 0.45 * a));
      }
    }
    g.putImageData(img, 0, 0);
    t.update();
    t.wrapU = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    t.wrapV = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    t.hasAlpha = true;
    this.tex = t;
    return t;
  }

  dispose(): void {
    for (const s of this.spots) s.dispose();
    this.spots = [];
    this.quad?.dispose();
    this.mat?.dispose();
    this.tex?.dispose();
    this.quad = null;
    this.mat = null;
    this.tex = null;
  }
}

// ---------------------------------------------------------------------------
// MOONLIGHT (room-lighting WP-SKY) — kept apart from the class on purpose.
// ---------------------------------------------------------------------------

/** A window square-on to a full moon on a clear night — the pool's alpha,
 *  against the 0.34 of the noon sun's. Faint on purpose: a lit room's
 *  candles must still win, and an unlit one should read as night. */
const MOON_POOL = 0.1;

/**
 * How strong the moon's pool is through a window that faces it square-on (the
 * caller scales it by the window's own facing).
 *
 * After dark `state.sunDir` is already the night key — the moon, which
 * render/skyWarp keeps travelling through the night — and `state.sunColor`
 * its cold blue (greyed by the day's cloud), so the sun's own pool path aims
 * and tints the patch; all a night adds is STRENGTH, which is the moon's:
 * full at the full moon, nothing at the new (core/sun moonIllum), drained by
 * overcast, and nothing until the dusk has truly turned to night (the dusk
 * key's `night` is 0.55; full night is 1).
 *
 * The floor decal only. The window SPOTS are the real lights and stay out of
 * it (`tuneSpots` reads `a`, never `moon`): a light switched on or retargeted
 * for the moon at runtime is a recompile hitch and a light slot spent on
 * almost nothing.
 */
function moonPool(scene: Scene, state: AtmosState): number {
  const deep = Math.max(0, Math.min(1, (state.night - 0.55) / 0.45));
  if (deep <= 0) return 0;
  const overcast = atmosphereOf(scene)?.overcast ?? 0;
  return MOON_POOL * deep * moonIllum(worldDateKey()) * (1 - 0.85 * overcast);
}
