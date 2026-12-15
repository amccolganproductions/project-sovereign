import {
  Color3,
  DynamicTexture,
  Engine,
  Matrix,
  Mesh,
  MeshBuilder,
  Quaternion,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import { mulberry32 } from '../core/rand';
import { settings } from '../core/settings';
import { SKY_CHANGE_EVENT, weatherStore } from '../core/weatherStore';
import { atmosphereOf } from './atmosphere';
import { rawImageProcessing } from './palette';

/**
 * WEATHER — rain, snow, and the grey day that carries them.
 *
 * One camera-locked box of thin-instanced quads, wrapped modulo the box, so
 * the cost is fixed however far you can see: one draw call and one buffer,
 * whether the town is empty or full.
 *
 * TWO RULES, both learned the hard way elsewhere in this codebase:
 *
 *  - THE BOX ORIGIN IS SNAPPED TO A GRID. A volume that follows the camera
 *    exactly makes every drop appear to hang in space and slide sideways when
 *    the player pans, which reads unmistakably as a bug rather than as
 *    weather. Snapping the origin to 4m means the field jumps in whole cells
 *    the eye cannot follow, and the drops themselves keep falling.
 *  - NOTHING FALLS INSIDE THE WALLS. The dollhouse has no ceilings — that is
 *    the whole conceit of the interior tier — so a box hung over a keep rains
 *    into every room on every floor at once. That was read as "no weather
 *    indoors" for as long as there was nothing outside the walls to rain ON;
 *    now that the castle grounds exist, the rule is stated as what it always
 *    was, and an interior passes its own footprint as `exclude`. The rooms
 *    still get the storm the way they should — as a greyer, dimmer sun coming
 *    in through their windows.
 *
 * A THIN-INSTANCE LAYER NEEDS BOTH BUFFERS, and this one shipped with only
 * the matrices. The symptom is the worst kind: the mesh reports `isEnabled`
 * true, `isVisible` true, `visibility` 1, a correct `thinInstanceCount`,
 * plausible instance matrices, membership in `getActiveMeshes()`, and
 * `material.isReady()` true — and draws absolutely nothing. Forcing the alpha
 * to 1 and the scale to 10x changed nothing either, which is what finally
 * ruled the material out. Setting a matching `color` buffer beside the
 * `matrix` one made a blizzard appear on the very next frame.
 *
 * Every other thin-instanced layer in this codebase sets both (`blink.ts`,
 * the wisp halos, the building bodies). Follow the recipe.
 *
 * The weather is the SERVER's (backend/db/weather.py), read per COUNTY from
 * core/weatherStore.ts: the county map, the town in it, the castle and the
 * wild place all show one sky, a reload shows the same weather, and walking
 * through a door cannot reroll it. The client never rolls.
 */

export type Sky = 'clear' | 'overcast' | 'rain' | 'snow';

export interface WeatherState {
  sky: Sky;
  /** 0..1 — how hard. A drizzle and a downpour share a `sky`. */
  strength: number;
}

function forcedSky(): WeatherState | null {
  try {
    const q = new URLSearchParams(location.search);
    const s = q.get('sky');
    if (!s || !['clear', 'overcast', 'rain', 'snow'].includes(s)) return null;
    const n = Number(q.get('skyStrength'));
    return {
      sky: s as Sky,
      strength: s === 'clear' ? 0 : Number.isFinite(n) && n > 0 ? Math.min(1, n) : 0.85,
    };
  } catch {
    return null; // no window (headless tooling)
  }
}

/**
 * What the sky is doing in a county. READ from the client's one store (the
 * server decides: backend/db/weather.py), never rolled. Nothing known yet (an
 * old server, or before the first payload) is a clear sky.
 */
export function pickWeather(county: string | null | undefined): WeatherState {
  // Look-dev hatch, same convention as ?grade= and ?gfx=:
  //   ?sky=rain&skyStrength=0.9
  const forced = forcedSky();
  if (forced) return forced;
  const c = weatherStore.forCounty(county);
  if (!c) return { sky: 'clear', strength: 0 };
  return { sky: c.sky, strength: c.sky === 'clear' ? 0 : c.strength };
}

/**
 * How clouded the county's sky is, 0..1 — what the ground's cloud shadows
 * (render/cloudShadow.ts) are drawn from. The store's `cover`; the look-dev
 * hatch ?sky= implies one (overcast 0.8, rain/snow 0.9, clear 0) and
 * `?cover=0.35` overrides it (a fair day: scattered patches).
 */
export function skyCover(county: string | null | undefined): number {
  try {
    const q = new URLSearchParams(location.search);
    const c = Number(q.get('cover'));
    if (q.get('cover') !== null && Number.isFinite(c)) return Math.max(0, Math.min(1, c));
  } catch {
    /* no window */
  }
  const forced = forcedSky();
  if (forced) return forced.sky === 'clear' ? 0 : forced.sky === 'overcast' ? 0.8 : 0.9;
  const c = weatherStore.forCounty(county);
  return c ? Math.max(0, Math.min(1, c.cover)) : 0;
}

/**
 * The look-dev hatch as a WHOLE-MAP value (?sky= / ?cover= / ?fog=), or null
 * when none is given: the weather field (cloudShadow.ts) is then flat at it,
 * so the world and county maps can be photographed under a forced sky (and
 * under lying snow: `?sky=snow` lays the same sheet `snowCover` does).
 */
export function forcedLook(): { cover: number; fog: number; lying: number } | null {
  try {
    const q = new URLSearchParams(location.search);
    if (!q.has('sky') && !q.has('cover') && !q.has('fog')) return null;
  } catch {
    return null;
  }
  return { cover: skyCover(null), fog: skyFog(null), lying: snowCover(null) };
}

/** The county's weather fog, 0..1 (the store's `fog`; `?fog=0.7` forces it). */
export function skyFog(county: string | null | undefined): number {
  try {
    const q = new URLSearchParams(location.search);
    const f = Number(q.get('fog'));
    if (q.get('fog') !== null && Number.isFinite(f)) return Math.max(0, Math.min(1, f));
  } catch {
    /* no window */
  }
  const c = weatherStore.forCounty(county);
  return c ? Math.max(0, Math.min(1, c.fog)) : 0;
}

/**
 * SNOW ON THE GROUND, WHICH IS NOT THE SAME THING AS SNOW IN THE AIR (the
 * user's distinction: "overcast is different from rainy, and snow outside is
 * different from snowing"). The server's per-county `lying` depth, 0..1.
 * Unknown county: no snow.
 */
export function snowCover(county: string | null | undefined): number {
  const forced = forcedSky();
  if (forced) return forced.sky === 'snow' ? Math.min(1, 0.5 + forced.strength * 0.5) : 0;
  const c = weatherStore.forCounty(county);
  return c ? Math.max(0, Math.min(1, c.lying)) : 0;
}

// The county the on-screen rig was last tuned to. The HUD sky chip reports the
// sky the player is LOOKING AT, which is this county (or the ?sky= look-dev
// sky), not necessarily the county they stand in.
let lookedCounty: string | null = null;

/** The sky on screen for the HUD chip: the forced look-dev sky, else the rig's
 *  county, else the viewer's own county. Null when nothing is known. */
export function lookedAtSky(): { sky: Sky; strength: number; lying: number; temp?: number } | null {
  const c = weatherStore.forCounty(lookedCounty) ?? weatherStore.viewer();
  const temp = typeof c?.temp === 'number' && Number.isFinite(c.temp) ? c.temp : undefined;
  const forced = forcedSky();
  if (forced) return { sky: forced.sky, strength: forced.strength, lying: snowCover(lookedCounty), temp };
  return c ? { sky: c.sky as Sky, strength: c.strength, lying: c.lying, temp } : null;
}

/** What the player is actually shown, after the graphics setting has its say. */
export function effectiveWeather(w: WeatherState): WeatherState {
  return settings.current.weather ? w : { sky: 'clear', strength: 0 };
}

/** A soft vertical streak for rain; the same texture reads as a flake small. */
function dropTexture(scene: Scene): DynamicTexture {
  const name = 'tex:weatherdrop';
  const existing = scene.getTextureByName(name);
  if (existing) return existing as DynamicTexture;
  const w = 8;
  const h = 32;
  const tex = new DynamicTexture(name, { width: w, height: h }, scene, false);
  const g = tex.getContext() as CanvasRenderingContext2D;
  const img = g.createImageData(w, h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const u = Math.abs(x - (w - 1) / 2) / ((w - 1) / 2);
      const v = Math.abs(y - (h - 1) / 2) / ((h - 1) / 2);
      const a = Math.max(0, 1 - u) * Math.max(0, 1 - v * v);
      const i = (y * w + x) * 4;
      img.data[i] = 255;
      img.data[i + 1] = 255;
      img.data[i + 2] = 255;
      img.data[i + 3] = Math.round(a * 255);
    }
  }
  g.putImageData(img, 0, 0);
  tex.update();
  tex.hasAlpha = true;
  return tex;
}

export interface Weather {
  readonly state: WeatherState;
  /** Re-derive for a new date/place (a tier change, a day rolling over). */
  retune(county: string | null): void;
  dispose(): void;
}

/** Snapping quantum for the box origin — see the header. Scaled up with the
 *  box (`S / 16`) so a view-sized field still jumps in cells the eye cannot
 *  follow; this is the floor, used up close. */
const SNAP = 4;

/**
 * THE FIELD FILLS THE WHOLE VIEW AT EVERY ZOOM (the user's report: "the rain
 * and snow are bunched into the centre of the camera view, and if you zoom far
 * out, you can see it's extremely localised").
 *
 * The box used to be `radius * 1.25` CAPPED AT 64 m. A box that size over the
 * target is the whole view up close and a small column in the middle of a
 * county once the camera climbs past ~50 m — dry land all round it. Now the
 * box is `radius * FIELD` with NO cap: at every zoom it spans the camera's own
 * ground footprint (a top-down view of radius R sees about 1.5R across at the
 * target and wider at the far edge; FIELD = 2.2 covers that and the camera's
 * own foot on an oblique view), and the drops grow with the radius so they stay
 * the same size ON SCREEN (see `zoom` in `step`). The cost is still fixed: one
 * draw call, one buffer, `cap * DENSITY` thin instances however far out you
 * are. DENSITY is the budget multiplier that pays for the larger box — the box
 * is ~3x the area it was, so the drops-per-screen-area stay near the old look.
 */
const FIELD = 2.2;
const DENSITY = 4;

class Rig implements Weather {
  state: WeatherState = { sky: 'clear', strength: 0 };
  private readonly mesh: Mesh;
  private readonly mat: StandardMaterial;
  private buf: Float32Array;
  private cols: Float32Array;
  private readonly seedX: Float32Array;
  private readonly seedY: Float32Array;
  private readonly seedZ: Float32Array;
  private readonly cap: number;
  private t = 0;
  private county: string | null = null;
  private readonly tick: () => void;
  private readonly q = new Quaternion();
  private readonly v = new Vector3();
  private readonly sc = new Vector3();
  private readonly m = new Matrix();

  constructor(
    private readonly scene: Scene,
    cap: number,
    private readonly exclude: { minX: number; maxX: number; minZ: number; maxZ: number } | null = null,
    private readonly baseY?: number,
    private readonly groundAt?: (x: number, z: number) => number,
  ) {
    // `cap` is the caller's count at a typical zoom; the buffers carry the
    // view-filling budget (see FIELD / DENSITY).
    cap = Math.round(cap * DENSITY);
    this.cap = cap;
    this.mesh = MeshBuilder.CreatePlane('weather', { size: 1 }, scene);
    this.mat = new StandardMaterial('mat:weather', scene);
    this.mat.disableLighting = true;
    this.mat.diffuseColor = Color3.Black();
    this.mat.specularColor = Color3.Black();
    this.mat.emissiveColor = Color3.White();
    const tex = dropTexture(scene);
    this.mat.emissiveTexture = tex;
    this.mat.opacityTexture = tex;
    // ALPHA_COMBINE, never additive. A pale quad over a bright sky is the
    // rectangle trap in its purest form — the one wisps.ts documents — and a
    // rainstorm is several hundred pale quads over exactly that.
    this.mat.alphaMode = Engine.ALPHA_COMBINE;
    this.mat.disableDepthWrite = true;
    this.mat.backFaceCulling = false;
    this.mat.imageProcessingConfiguration = rawImageProcessing();
    this.mesh.material = this.mat;
    this.mesh.isPickable = false;
    this.mesh.alwaysSelectAsActiveMesh = true;
    this.mesh.doNotSyncBoundingInfo = true;
    this.mesh.alphaIndex = 0;

    // Per-drop offsets, drawn once and reused forever: the field must not
    // reshuffle every frame or it stops looking like falling and starts
    // looking like static.
    const rand = mulberry32(0x5eed);
    this.seedX = new Float32Array(cap);
    this.seedY = new Float32Array(cap);
    this.seedZ = new Float32Array(cap);
    for (let i = 0; i < cap; i++) {
      this.seedX[i] = rand();
      this.seedY[i] = rand();
      this.seedZ[i] = rand();
    }
    this.buf = new Float32Array(cap * 16);
    // A colour buffer as well as a matrix one, which every other thin-
    // instance layer in this codebase carries and this one did not: alpha
    // rides here rather than on the material, so a drop can fade near the
    // edge of the box instead of the whole field switching on at once.
    this.cols = new Float32Array(cap * 4);
    this.mesh.thinInstanceSetBuffer('matrix', this.buf, 16, false);
    this.mesh.thinInstanceSetBuffer('color', this.cols, 4, false);
    this.mesh.setEnabled(false);
    this.tick = () => this.step();
    scene.onBeforeRenderObservable.add(this.tick);
    // The graphics toggle has to reach the LIGHT as well as the particles.
    // `step` already checks the setting every frame, but the grey it lays over
    // the whole scene is applied in `applyToAtmosphere`, which only ran on a
    // retune — so turning weather off left the day grey until the date rolled.
    this.onSettings = () => this.applyToAtmosphere();
    window.addEventListener('sovereign:settings', this.onSettings);
    this.onSky = () => this.refresh();
    window.addEventListener(SKY_CHANGE_EVENT, this.onSky);
  }

  private readonly onSettings: () => void;
  private readonly onSky: () => void;

  retune(county: string | null): void {
    this.county = county;
    if (lookedCounty !== county) {
      lookedCounty = county;
      try {
        window.dispatchEvent(new CustomEvent(SKY_CHANGE_EVENT)); // the HUD chip follows the rig
      } catch {
        /* no window */
      }
    }
    this.refresh();
  }

  /** Re-read the store for this rig's county (a store change, a new county). */
  private refresh(): void {
    this.state = pickWeather(this.county);
    this.applyToAtmosphere();
  }

  /**
   * An overcast sky is not a particle effect, it is a LIGHT change — and it
   * is what makes rain read as rain rather than as white specks on a sunny
   * day. It also reaches interiors, which get no particles at all.
   */
  private applyToAtmosphere(): void {
    const at = atmosphereOf(this.scene);
    if (!at) return;
    const s = this.state;
    const k = s.sky === 'clear' ? 0 : s.strength * (s.sky === 'overcast' ? 0.7 : 1);
    at.setOvercast(settings.current.weather ? k : 0);
    // Cloud shadows (cloudShadow.ts) and the weather's fog read these off the
    // atmosphere, so a graphics toggle that zeroes them reaches both at once.
    const on = settings.current.weather;
    at.setSkyLook(on ? skyCover(this.county) : 0, on ? skyFog(this.county) : 0);
  }

  private step(): void {
    const sky = this.state.sky;
    // 'overcast' is grey light with nothing falling — the atmosphere carries
    // it (see `applyToAtmosphere`) and there is no particle work to do.
    if (
      !settings.current.weather ||
      this.state.strength <= 0 ||
      (sky !== 'rain' && sky !== 'snow')
    ) {
      this.mesh.setEnabled(false);
      return;
    }
    const snow = sky === 'snow';
    const dt = this.scene.getEngine().getDeltaTime() / 1000;
    this.t += dt;
    const cam = this.scene.activeCamera;
    if (!cam) return;
    const rot = cam.absoluteRotation;
    // THE BOX SITS OVER WHAT THE CAMERA IS LOOKING AT, not over the camera.
    //
    // Centred on the camera it rains around the lens: on this rig, which
    // watches a town from ninety metres up, every drop was between the eye
    // and nothing, sixty metres above the roofs, and the storm was invisible
    // from the one angle the game is ever played at.
    const arc = cam as unknown as { getTarget?: () => Vector3; radius?: number };
    const p = arc.getTarget ? arc.getTarget() : cam.globalPosition;
    // THE BOX IS SIZED TO THE VIEW, and this is the whole difference between
    // weather and no weather.
    //
    // A fixed 80m cube holds 512,000 cubic metres, and three hundred flakes
    // in it is ONE FLAKE PER FIFTEEN HUNDRED CUBIC METRES — a density at
    // which a blizzard is mathematically invisible. It was: every count and
    // every flag read correct while the screen stayed empty at both zooms,
    // photographed twice before the instance matrices gave it away, with the
    // first flake sixty metres above a camera standing at twenty.
    //
    // The volume tracks the camera's own radius instead (uncapped, below), so
    // the flakes per screen area stay roughly constant between a walk-up and
    // a strategic view. Wide and shallow rather than cubic — nobody looks
    // straight up.
    const radius = arc.radius ?? 30;
    // The box is the camera's footprint, whatever the zoom — NO upper cap (the
    // old 64 m cap IS the bug: see FIELD). A floor keeps a walk-up shot from
    // shrinking it below a room.
    const S = Math.max(22, radius * FIELD);
    // Tall enough for a shot at eye level (the camera's own height) without
    // dropping the whole column between the lens and the ground when the
    // camera is a hundred metres up: roughly half the radius plus a floor.
    const H = Math.max(11, radius * 0.55 + 6);
    // AND THE DROPS SCALE WITH IT. A 5cm-wide streak is right at eye level
    // and strictly sub-pixel from a strategic altitude — the same reason the
    // plan gives for scaling the birds per tier. Distance should turn rain
    // into a veil, not into nothing. Proportional to the radius with no upper
    // clamp (it was 4.5x, which made far-out rain shrink to specks again):
    // a streak holds one size on screen from a walk-up to the county.
    const zoom = Math.max(1, radius / 26);
    // SNAPPED. See the header: an exactly-following box slides with the pan.
    // The quantum grows with the box so a county-sized field still jumps in
    // cells that are a small share of the view.
    const snap = Math.max(SNAP, S / 16);
    const ox = Math.round(p.x / snap) * snap;
    const oz = Math.round(p.z / snap) * snap;
    // Based a little UNDER the ground being looked at, so some of it falls
    // past you rather than all of it landing at your feet.
    // An interior's camera target sits at mid-storey, not on the earth, so a
    // column based on it would start three metres up a wall and end in the
    // air. `baseY` is the slab.
    const oy = this.groundAt ? 0 : Math.round((this.baseY ?? p.y - 3) / SNAP) * SNAP;
    const n = Math.max(24, Math.round(this.cap * this.state.strength));
    const fall = snow ? 1.4 : 13;
    const drift = snow ? 0.9 : 0.25;
    const w = (snow ? 0.16 : 0.05) * zoom;
    const h = (snow ? 0.16 : 1.0) * zoom;
    const alpha = (snow ? 0.75 : 0.42) * this.state.strength;

    for (let i = 0; i < n; i++) {
      // Wrapped, not respawned: `mod` on a monotonically falling coordinate
      // is a whole particle system's lifetime management in one expression.
      const y = H - ((this.seedY[i] * H + this.t * fall) % H);
      const sway = snow ? Math.sin(this.t * 0.8 + i) * drift : 0;
      const x = ((this.seedX[i] * S + this.t * drift * 0.4 + sway) % S) - S / 2;
      const z = ((this.seedZ[i] * S + sway * 0.7) % S) - S / 2;
      // Snow tumbles and faces you; rain hangs vertical and only YAWS to the
      // camera, or a falling streak would tip over as you orbit.
      if (snow) {
        this.q.copyFrom(rot);
      } else {
        const yaw = Math.atan2(cam.globalPosition.x - (ox + x), cam.globalPosition.z - (oz + z));
        Quaternion.RotationYawPitchRollToRef(yaw, 0, 0, this.q);
      }
      // NOTHING FALLS INSIDE THE WALLS. Parked at zero scale rather than
      // moved aside: nudging it out would pile every excluded drop against
      // the building's edge, and a rain shadow with a bright rim of drops
      // around it is far more obviously wrong than slightly thinner rain.
      const ex = this.exclude;
      // RAIN AND SNOW END ON THE GROUND. With a `groundAt` the column is
      // stood on the earth under each drop (its own metre of terrain), so
      // on a hillside or below an 80 m cliff the fall reaches the slope it
      // lands on instead of a flat plane the camera's target happened to sit
      // on; without one the old flat column stands.
      const gy = this.groundAt ? this.groundAt(ox + x, oz + z) : 0;
      const hidden =
        ex !== null &&
        ox + x > ex.minX &&
        ox + x < ex.maxX &&
        oz + z > ex.minZ &&
        oz + z < ex.maxZ;
      Matrix.ComposeToRef(
        hidden ? this.sc.copyFromFloats(0, 0, 0) : this.sc.copyFromFloats(w, h, 1),
        this.q,
        // The column stands ON the ground the camera is aimed at and rises
        // from it, rather than straddling the eye.
        this.v.copyFromFloats(ox + x, oy + gy + y, oz + z),
        this.m,
      );
      this.m.copyToArray(this.buf as unknown as number[], i * 16);
      const c = i * 4;
      this.cols[c] = 1;
      this.cols[c + 1] = 1;
      this.cols[c + 2] = 1;
      this.cols[c + 3] = 1;
    }
    this.mesh.setEnabled(true);
    this.mesh.thinInstanceCount = n;
    this.mesh.thinInstanceBufferUpdated('matrix');
    this.mesh.thinInstanceBufferUpdated('color');
    this.mat.alpha = alpha;
    // Rain takes the sky's own colour so it never looks like white confetti
    // against a storm; snow stays near-white because it is.
    const at = atmosphereOf(this.scene);
    const horizon = at?.state.horizon;
    this.mat.emissiveColor = snow || !horizon
      ? new Color3(0.94, 0.95, 0.98)
      : Color3.Lerp(horizon, new Color3(0.8, 0.85, 0.95), 0.5);
  }

  dispose(): void {
    this.scene.onBeforeRenderObservable.removeCallback(this.tick);
    window.removeEventListener('sovereign:settings', this.onSettings);
    window.removeEventListener(SKY_CHANGE_EVENT, this.onSky);
    this.mesh.dispose();
    this.mat.dispose();
  }
}

/**
 * Hang weather over an outdoor tier.
 *
 * `cap` is the drop count at a typical zoom, x DENSITY internally for the
 * view-filling field; the box they live in is not a parameter, because it has
 * to track the camera's own radius to keep the density constant (see `step`).
 */
export interface WeatherOpts {
  /** The county whose sky this is; null until the place's payload names it. */
  county: string | null;
  cap?: number;
  /**
   * A plan rectangle nothing may fall inside.
   *
   * This is what lets an INTERIOR have weather at all. The dollhouse has no
   * ceilings, so a box hung over a keep rains into every room on every floor
   * at once — which is why interiors got the storm as light only. But the
   * castle grounds are genuinely out of doors, so the rule is not "no weather
   * indoors", it is "nothing falls inside the walls", and that is a rectangle.
   */
  exclude?: { minX: number; maxX: number; minZ: number; maxZ: number };
  /** Ground plane to base the column on, when the camera target is not on it. */
  baseY?: number;
  /**
   * The terrain's height under (x, z), for scenes whose ground is not a flat
   * plane (a wild host). Rain and snow then fall onto the slope under each
   * drop and stop there.
   */
  groundAt?: (x: number, z: number) => number;
}

export function installWeather(scene: Scene, opts: WeatherOpts): Weather {
  const rig = new Rig(scene, opts.cap ?? 420, opts.exclude ?? null, opts.baseY, opts.groundAt);
  rig.retune(opts.county);
  scene.onDisposeObservable.add(() => rig.dispose());
  return rig;
}
