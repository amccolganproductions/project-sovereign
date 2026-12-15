import {
  Color3,
  Color4,
  DirectionalLight,
  HemisphericLight,
  Scene,
  ShaderMaterial,
  Vector3,
} from '@babylonjs/core';
import { HOUSE_AMBIENT, applyHouseGrade, setHouseExposure } from './palette';
import { pushWorldFog, pushWorldLight } from './ghostShader';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { settings } from '../core/settings';
import { SKY_DAWN, SKY_DUSK, SKY_NIGHT, skyClock } from './skyWarp';

/**
 * What the light is doing.
 *
 * A peer of palette.ts / mood.ts / station.ts, and the division of labour
 * matters: PALETTE is what things are made OF, mood is what a soul FEELS,
 * atmosphere is what the light is DOING. Keep them apart.
 *
 * Every tier used to hand-roll the same three lines — make a HemisphericLight,
 * set an intensity, set a clearColor — and two places (the war field, the
 * night camp) had independently grown the same "mutate ambient + groundColor
 * + clearColor together" move. This is that move, owned once, driven by the
 * clock, and pushed to the ghost shader so the PEOPLE stand in the same light
 * as the ground they stand on.
 */

export type TierKey = 'overworld' | 'county' | 'settlement' | 'road' | 'interior';

/** A latched scene override. Outranks the clock; survives refresh(). */
export type Dress = 'night' | 'dawn' | 'aftermath' | null;

export interface AtmosOpts {
  tier: TierKey;
  /** Region size in world units — fog distances derive from it. */
  scale?: number;
  /** Interiors take a weaker sun and a warmer, forced-dark sky. */
  indoor?: boolean;
}

/** One resolved moment of light. Every field is a live value, never a target. */
export interface AtmosState {
  // 0..1439, WORLD minute — never a real-time clock. The RAW minute, never the
  // day table's warped one (render/skyWarp): a reader that re-dresses from it
  // (InteriorTier's outdoor dress) passes it to dressForMinute, which warps it
  // exactly once. Stored warped, that reader would warp it twice.
  minute: number;
  night: number; // 0 by day .. 1 at deep night
  sunDir: Vector3; // TRAVEL direction, normalised (what light.direction wants)
  sunColor: Color3;
  sunIntensity: number;
  skyUp: Color3; // hemi.diffuse — the cool fill that tints everything in shade
  skyGround: Color3; // hemi.groundColor — the warm bounce off the ground
  skyIntensity: number;
  ambient: Color3; // scene.ambientColor — the whole dynamic range's floor
  horizon: Color3; // fogColor and clearColor both derive from this
  zenith: Color3;
}

/**
 * The day, as six keys.
 *
 * `min` is the TABLE's own minute, not the clock's. The keys are the approved
 * look of each part of the day; WHEN each happens follows the season —
 * render/skyWarp maps the real minute onto these (sunrise -> 300, noon -> 720,
 * sunset -> 1170, nautical dusk -> 1320, then night holds), so a winter dusk
 * falls at four and a summer one near nine with every key's values untouched.
 *
 * E = elevation above the horizon, A = azimuth measured from +Z toward +X.
 * The sun is NEVER white: a white key against a neutral fill is the literal
 * recipe for a flat picture. Warm key, COOL fill — that opposition is what
 * the eye reads as real outdoor light, and it is most of the difference
 * between this and the five hemispheric lights it replaces.
 *
 * `ambient` is the FLOOR — scene.ambientColor, which every flatMat surface
 * now picks up. It runs ~0.145 at noon down to ~0.04 at deep night, and it
 * has to stay low: it used to be a flat 0.18 that no light could get under,
 * and the first pass at this table set noon HIGHER than that, which quietly
 * cancelled most of the sun it was meant to showcase. A shaded roof wants
 * roughly a sixth of a lit one, and that is the number that decides it.
 */
interface DressKey {
  min: number;
  e: number;
  a: number;
  sun: string;
  sunI: number;
  zenith: string;
  horizon: string;
  skyUp: string;
  skyGround: string;
  skyI: number;
  ambient: string;
  night: number;
}

const DAY: DressKey[] = [
  { min: 300, e: 3, a: 95, sun: '#FFB27A', sunI: 0.55, zenith: '#2E4463', horizon: '#C9805A', skyUp: '#46587A', skyGround: '#2A2119', skyI: 0.22, ambient: '#171B24', night: 0.55 },
  { min: 480, e: 16, a: 118, sun: '#FFDDB0', sunI: 0.95, zenith: '#4E79A8', horizon: '#C7C0AE', skyUp: '#7C9CC4', skyGround: '#3A2F22', skyI: 0.28, ambient: '#22211C', night: 0.05 },
  { min: 720, e: 34, a: 170, sun: '#FFF6E2', sunI: 1.05, zenith: '#5A87BE', horizon: '#AFC0CB', skyUp: '#93B2D6', skyGround: '#4A3E2E', skyI: 0.32, ambient: '#282720', night: 0 },
  { min: 960, e: 22, a: 222, sun: '#FFE9C0', sunI: 1.0, zenith: '#547FB4', horizon: '#BCBCB2', skyUp: '#86A6CC', skyGround: '#453728', skyI: 0.3, ambient: '#25241C', night: 0 },
  { min: 1170, e: 2, a: 262, sun: '#F08A55', sunI: 0.5, zenith: '#24304F', horizon: '#D2734A', skyUp: '#3E4E70', skyGround: '#241B14', skyI: 0.2, ambient: '#191720', night: 0.55 },
  // The moon stands in for the sun after dark: a high, cold, weak key.
  { min: 1320, e: 48, a: 40, sun: '#9FB4D6', sunI: 0.26, zenith: '#0B1220', horizon: '#1C2740', skyUp: '#223046', skyGround: '#100C08', skyI: 0.16, ambient: '#090B10', night: 1 },
];

const hex = (s: string): Color3 => Color3.FromHexString(s);
const lerpC = (a: Color3, b: Color3, t: number): Color3 =>
  new Color3(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t);
const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;

/**
 * Sun direction as a TRAVEL vector — the way the light goes, which is what
 * DirectionalLight.direction wants, and the opposite of the surface->sun
 * vector the ghost shader wants. Getting these two confused lights the world
 * from one side and the people from the other, which reads as "the figures
 * are pasted on" and is very hard to see as a sign error.
 */
function sunTravel(elevDeg: number, azDeg: number): Vector3 {
  const e = (elevDeg * Math.PI) / 180;
  const a = (azDeg * Math.PI) / 180;
  return new Vector3(
    -Math.sin(a) * Math.cos(e),
    -Math.sin(e),
    -Math.cos(a) * Math.cos(e),
  ).normalize();
}

/** The keys whose bearings the night side of the sky warp walks between
 *  (render/skyWarp). */
const DAWN_KEY = DAY.find((k) => k.min === SKY_DAWN)!;
const DUSK_KEY = DAY.find((k) => k.min === SKY_DUSK)!;
const NIGHT_KEY = DAY.find((k) => k.min === SKY_NIGHT)!;

/**
 * The light at a WORLD minute on the client's current date.
 *
 * The one place the real minute is warped onto the table (render/skyWarp) —
 * once, here, and never again downstream: the state it returns carries the
 * RAW minute, so a reader that re-dresses from `state.minute` warps once too.
 *
 * Falls back to noon on null: the clock is not known until the first payload
 * lands, and a scene that built black and popped to daylight one frame later
 * would be worse than a scene that simply starts at noon. (Noon is noon in
 * every season: solar noon maps to the table's 720.)
 */
export function dressForMinute(
  minute: number | null,
  opts?: AtmosOpts,
  dateKey: string | null = worldDateKey(),
): AtmosState {
  const m = minute === null || !Number.isFinite(minute) ? 720 : ((minute % 1440) + 1440) % 1440;
  const sky = skyClock(dateKey, m, DAWN_KEY.a, DUSK_KEY.a, NIGHT_KEY.a);
  return { ...dressAt(sky.canon, opts, sky.az), minute: m };
}

/**
 * Interpolate the table at ITS OWN minute. Wraps at midnight, so 23:30 eases
 * toward 05:00 the short way round rather than scrubbing backwards through the
 * whole day. `az` overrides the keys' azimuth (the moving night key of
 * render/skyWarp); null keeps the table's own.
 *
 * Not warped: the latched dresses call this directly (applyDress), because a
 * night camp or a war dawn is a LOOK, not a time of day.
 */
function dressAt(canon: number, opts?: AtmosOpts, az: number | null = null): AtmosState {
  const m = ((canon % 1440) + 1440) % 1440;
  let lo = DAY[DAY.length - 1];
  let hi = DAY[0];
  for (let i = 0; i < DAY.length; i++) {
    if (m >= DAY[i].min) {
      lo = DAY[i];
      hi = DAY[(i + 1) % DAY.length];
    }
  }
  // Span, wrapping through midnight when hi is the following day's first key.
  const span = (hi.min - lo.min + 1440) % 1440 || 1440;
  const t = Math.min(1, Math.max(0, ((m - lo.min + 1440) % 1440) / span));

  const indoor = opts?.indoor === true;
  const state: AtmosState = {
    minute: m,
    night: lerp(lo.night, hi.night, t),
    sunDir: sunTravel(lerp(lo.e, hi.e, t), az ?? lerp(lo.a, hi.a, t)),
    sunColor: lerpC(hex(lo.sun), hex(hi.sun), t),
    sunIntensity: lerp(lo.sunI, hi.sunI, t),
    skyUp: lerpC(hex(lo.skyUp), hex(hi.skyUp), t),
    skyGround: lerpC(hex(lo.skyGround), hex(hi.skyGround), t),
    skyIntensity: lerp(lo.skyI, hi.skyI, t),
    ambient: lerpC(hex(lo.ambient), hex(hi.ambient), t),
    horizon: lerpC(hex(lo.horizon), hex(hi.horizon), t),
    zenith: lerpC(hex(lo.zenith), hex(hi.zenith), t),
  };

  if (indoor) {
    // A room is lit by what gets IN — but "what gets in" is a great deal of
    // light by day, bouncing off four walls and a floor, and the fill has to
    // carry ALL of it because there is no sun object in here to help.
    //
    // The first pass scaled this DOWN (x0.8, so 0.26 against the 0.55 the
    // old hand-rolled hemisphere used) on the reasoning that indoors is
    // darker than outdoors. That is true of the KEY and false of the FILL,
    // and the result was a house at two in the afternoon that you could not
    // see the far wall of. The multiplier is up, and it collapses toward
    // nothing at night, when being unable to see IS the point.
    state.sunIntensity *= 0.35;
    state.skyIntensity *= 1.85;
    state.ambient = state.ambient.scale(1.4);
  }
  return state;
}

/**
 * A latched dress, applied over whatever the clock says. DRESS > CLOCK.
 *
 * Documented here the way `drama > order > valet > rota` is documented in the
 * engines, and for the same reason: two systems now write the same fields.
 * A war dawn or a night camp is a scene's OWN statement about its light and
 * must outrank the hour — otherwise the next clock tick silently erases it,
 * and the erasure looks like the dress never worked rather than like it was
 * overwritten a second later.
 *
 * `opts` is threaded through so an indoor night camp gets INDOOR night: the
 * first version called dressForMinute() bare, which handed a night camp the
 * outdoor fill and lit its tents from a sky they were standing under a roof
 * to avoid.
 */
function applyDress(s: AtmosState, d: Dress, opts?: AtmosOpts): AtmosState {
  // The table's night and dawn KEYS, unwarped: these are dresses, not times.
  if (d === 'night') {
    return { ...s, ...dressAt(1320, opts), minute: s.minute };
  }
  if (d === 'dawn') {
    return { ...s, ...dressAt(300, opts), minute: s.minute };
  }
  if (d === 'aftermath') {
    // A field after a battle: overcast, colour drained, no warm key at all.
    return {
      ...s,
      sunColor: new Color3(0.72, 0.70, 0.66),
      sunIntensity: 0.45,
      skyUp: new Color3(0.55, 0.53, 0.50),
      skyGround: new Color3(0.36, 0.33, 0.30),
      skyIntensity: 0.42,
      ambient: new Color3(0.24, 0.23, 0.21),
      horizon: hex('#B7AFA2'),
      zenith: hex('#9AA2B6'),
    };
  }
  return s;
}

/**
 * An hour's light under a day's cloud, `k` 0..1 — the ONE weather model,
 * shared: Atmos.cloud() lays it over its own dress, and the interior tier lays
 * it over the OUTDOOR dress it hands the open-air pieces (the castle backdrop,
 * the stand-in grounds and the camp props lit by them, the courtyard shafts,
 * the sun patches), so the bailey seen from a keep greys exactly as the
 * settlement tier does for the same weather. See Atmos.cloud() for why.
 */
export function cloudDress(s: AtmosState, k: number): AtmosState {
    if (k <= 0.001) return s;
    const grey = (c: Color3, amt: number): Color3 => {
      const l = c.r * 0.299 + c.g * 0.587 + c.b * 0.114;
      return new Color3(lerp(c.r, l, amt), lerp(c.g, l, amt), lerp(c.b, l, amt));
    };
    const slate = hex('#8E97A0');
    return {
      ...s,
      sunColor: grey(s.sunColor, 0.75 * k),
      sunIntensity: s.sunIntensity * (1 - 0.55 * k),
      // UP, not down: the cloud is the light source now.
      skyIntensity: s.skyIntensity * (1 + 0.55 * k),
      skyUp: grey(s.skyUp, 0.5 * k),
      ambient: grey(s.ambient, 0.6 * k).scale(1 - 0.12 * k),
      horizon: lerpC(s.horizon, grey(slate.scale(0.45 + 0.55 * (1 - s.night)), 0.35), 0.7 * k),
      zenith: lerpC(s.zenith, grey(slate.scale(0.4 + 0.5 * (1 - s.night)), 0.3), 0.7 * k),
    };
}

export interface Atmosphere {
  /** ALWAYS present. Named 'ambient' indoors: InteriorTier looks it up by
   *  that name and fieldDress holds it by reference. */
  readonly sky: HemisphericLight;
  /** The key light. Absent indoors and on the overworld. */
  readonly sun: DirectionalLight | null;
  readonly state: Readonly<AtmosState>;
  /** Bumped on every applied change; the ghost push reads it as a dirty flag. */
  readonly version: number;
  refresh(minute?: number | null): void;
  dress(d: Dress): void;
  /** Tier extent in world units. Fog distances derive from it, and it is
   *  rarely known at the moment the lights are made — the payload that
   *  carries it has not landed yet. */
  setScale(n: number): void;
  /**
   * The storey on show is BELOW GRADE — an undercroft, a cellar, a gaol cut
   * into the motte. There is no country out there to fade into, because
   * there is no out there: it is earth on all six sides.
   *
   * So the daylight backdrop is wrong for exactly one case, and this is it.
   * Buried, the horizon collapses back to the void the rest of the epic
   * spent its time getting rid of — which is the correct answer here and
   * only here, and was volunteered as such from play: "the pantry view is
   * the time it would actually be acceptable to have black everywhere
   * outside."
   */
  setBuried(v: boolean): void;
  /**
   * How grey the day is, 0..1 — the LIGHT half of weather.
   *
   * Particles are the smaller half and the easier one. What actually makes a
   * wet day read as a wet day is that the key light goes soft and cool and
   * the horizon closes in, and that has to happen whether or not anything is
   * visibly falling: an overcast day has no rain in it at all.
   *
   * It is also the only way weather reaches an INTERIOR, which gets no
   * particles by construction — the dollhouse has no ceilings, so a weather
   * box over a keep would rain into every room on every floor. A hall on a
   * storm day is lit by a storm through its own windows, which is right.
   */
  setOvercast(k: number): void;
  /** How grey the day is, 0..1, as `setOvercast` last set it (0 with weather off). */
  readonly overcast: number;
  /**
   * The sky's cloud cover and the weather's fog for the county on show, both
   * 0..1 (0 with weather off). Cover is read by the ground's cloud shadows
   * (render/cloudShadow.ts); fog pulls the haze in and tints it pale grey on
   * an OUTDOOR view only: never on the overworld (the map draws its fog as
   * pale patches from the weather field), never inside a room, and never
   * closer than the camera's own radius in a keep's cutaway.
   */
  setSkyLook(cover: number, fog: number): void;
  readonly skyCover: number;
  readonly weatherFog: number;
  /** The picture on show is out of doors (cloud shadows lie on the walls and
   *  roofs only then): every tier but a room, a storey view and a cellar. */
  readonly outdoorView: boolean;
  /** The fog distances BEFORE the weather's fog pull (null: no linear fog). The
   *  county map's rim fade reads these so a fog bank does not dissolve the mesh. */
  readonly unpulledFog: { start: number; end: number } | null;
  /** `s` with its horizon and zenith drawn toward the weather's fog (the wild
   *  sky dome must meet the fogged land at its foot, as the clear colour does). */
  foggedSky(s: AtmosState): AtmosState;
  /**
   * An interior stands in REAL open country — a keep in its castle's real
   * bailey (castleBackdrop.ts), `size` metres across; null: none.
   *
   * Its AIR is then the settlement tier's, in every view above the cellar:
   * the clear colour and the fog colour are the horizon, as they are there,
   * and the fog band is the settlement tier's over the bailey's own size — so
   * the country round the keep reads exactly as it did a click ago in the
   * settlement tier. The user (2026-09-24), of the roof view: "two different
   * lighting styles… I'd love to only use the settlement one." The one
   * concession to the rooms: in a storey view the band never begins short
   * of the camera's own target, so the room on show is never veiled (the
   * storeys' LIGHT is untouched — the fill, the hearth, the window spots).
   * The stand-in grounds never call this: a village house, an inn and the
   * camp keep the indoor haze they were tuned in.
   */
  setOutdoors(size: number | null): void;
  /**
   * The picture on show is wholly out of doors — the roof view of a keep,
   * where the settlement tier's keep covers every storey. With a real bailey
   * round it (`setOutdoors`) the LIGHT goes out of doors as well: the fill,
   * the ambient floor and the figures' light take the outdoor dress, as the
   * war field's dresses do. Without one it changes nothing.
   */
  setOpenAir(v: boolean): void;
  /**
   * THE INTERIOR TIER HOSTS OPEN COUNTRY (the Open Country look, C4): a wild
   * host — a wilderness landmark or a landmark-less point's scene — is drawn
   * by this tier on real terrain (game/src/world/wild), and the whole picture
   * stands under the sky. `size` is the map's span in metres; null: a room.
   *
   * Out of doors in full, as the settlement tier is: the light takes the
   * OUTDOOR dress (no x0.35 on the key, no indoor fill), a real directional
   * sun stands (made here the first time — a room never has one, and the
   * shadow generator needs one), which after dark is the table's moon, and
   * the air is the settlement tier's: the clear colour and the fog colour are
   * the horizon ("fog IS the sky") and the band is SETTLEMENT_FOG over `size`.
   *
   * Called once, when the payload is known, before anything is built over
   * it. A walled interior never calls it and is exactly as it always was.
   */
  setWild(size: number | null): void;
  /** The map span `setWild` last set, or null (not a wild host). */
  readonly wild: number | null;
  /**
   * The overworld's sun bearing, held near `deg` (null: the clock's own).
   *
   * The atlas map (world/atlas/) casts sun shadows from its place markers,
   * and the clock's noon sun stands due south — straight behind a map camera
   * that looks north, so every castle's shadow falls away from the viewer and
   * hides behind the castle. A chart is lit from its upper left (the
   * cartographer's north-west light, which is also what reads relief the
   * right way up), so the atlas holds the bearing there and lets the clock
   * swing it only a quarter as far as the sky does: the hour still moves the
   * light, and dusk is still orange and low, but a shadow always falls where
   * it can be seen. Overworld only; the classic map never calls it.
   */
  setChartBearing(deg: number | null): void;
  bind(mat: ShaderMaterial): void;
  unbind(mat: ShaderMaterial): void;
  dispose(): void;
}

/**
 * How far the figures are lit by the world. NOT 1.0, deliberately.
 *
 * The ghost composite already multiplies four attenuations together (uInner
 * 0.72 x a fold shade of 0.31..1.69 x a body-shading term down to 0.30), so
 * worst-case cloth already sits near 0.04. Handing it a shadow-side light of
 * 0.30 on top would take it to 0.011 on a mesh whose face-on alpha is 0.36 —
 * a soul who has effectively vanished. Just over half reads as "standing in
 * the same light" without ever losing the person.
 */
const LIGHT_MIX = 0.55;

/** The settlement tier's fog band, in units of the region's size — and a
 *  keep's in its real bailey (`countryFog`), which must be the same numbers. */
const SETTLEMENT_FOG = { start: 0.45, end: 1.6 } as const;

/** CLEAR.duskInterior, and the cold nothing it becomes after dark. */
const INDOOR_VOID = hex('#191009');
const INDOOR_NIGHT_VOID = hex('#070A12');

/**
 * How fast the light eases toward a new hour, in real seconds.
 *
 * The house exponential smoother, `k = 1 - exp(-dt * RATE)` — the same shape
 * CameraRig and SceneManager already use, and the reason not to reach for a
 * Babylon `Animation` here (there is not one anywhere in src/).
 *
 * REAL time, from a WORLD-time target. Those have to be different clocks.
 * World time is discrete — five minutes per real minute, in per-minute steps,
 * and completely frozen for minutes on end while the player stands still. Ease
 * ON world time and the sun would jerk between stills and then stop dead;
 * target FROM it and ease on real time and a walk across town becomes a slow
 * continuous slide of the light, which is the whole point of having a clock.
 */
const EASE_RATE = 3.4;

/** How far the clock swings a held chart bearing (`setChartBearing`), as a
 *  fraction of the sky's own swing about noon's azimuth (NOON_AZ). */
const CHART_SWING = 0.25;
const NOON_AZ = 170;

/** The overworld's lowest sun (degrees) and its weakest key and fill — see
 *  `Atmos.chart`. Noon is 34 degrees, 1.05 and 0.32: the floors sit just
 *  under it, so midday is untouched and the rest of the day only lifted. */
const MAP_MIN_SUN_DEG = 32;
const MAP_MIN_KEY = 0.75;
const MAP_MIN_SKY = 0.26;

class Atmos implements Atmosphere {
  readonly sky: HemisphericLight;
  /** Null indoors until `setWild` makes one — see `sun`. */
  private key: DirectionalLight | null;
  get sun(): DirectionalLight | null {
    return this.key;
  }
  state: AtmosState;
  version = 0;
  private latched: Dress = null;
  private bound = new Set<ShaderMaterial>();
  /** Where the clock says the light should be. `state` chases this. */
  private target: AtmosState;
  private settled = true;
  /** The storey on show is below grade — see `setBuried`. */
  private buried = false;
  /** How grey the day is — see `setOvercast`. Read by `Atmosphere.overcast`. */
  overcast = 0;
  /** See `setSkyLook`. */
  skyCover = 0;
  weatherFog = 0;
  unpulledFog: { start: number; end: number } | null = null;
  private lastFogRadius = -1;
  /** The real country's size round an interior, or null — see `setOutdoors`. */
  private country: number | null = null;
  /** The roof view of a keep — see `setOpenAir`. */
  private roofView = false;
  /** The open country's span round a wild host, or null — see `setWild`. */
  wild: number | null = null;
  /** The overworld's held sun bearing, degrees — see `setChartBearing`. */
  private chartBearing: number | null = null;
  /** Camera-distance multiplier last applied to the interior fog band. */
  private lastZoom = 1;
  /** Camera radius last applied to a storey view's country band. */
  private lastCountryRadius = -1;
  /** The RAW world minute the target was resolved from — not state.minute,
   *  which is 720 whenever the day/night setting is off. */
  private lastMinute: number | null = null;
  /** The date the target was resolved on — the season moves WHEN each key
   *  of the day falls (render/skyWarp), so a new date re-resolves too. */
  private lastDate: string | null = null;
  private readonly onTime = () => this.refresh(worldMinute());
  /** Brightness and the day/night toggle land while the world is on screen. */
  private readonly onSettings = () => this.snap(worldMinute());
  private tick: (() => void) | null = null;

  constructor(private readonly scene: Scene, private readonly opts: AtmosOpts) {
    // The outdoor tiers ALREADY had a light called 'sun' — a hemispheric one.
    // The key light takes that name now and the fill becomes 'sky', which is
    // what each has always actually been.
    this.sky = new HemisphericLight('ambient', new Vector3(0, 1, 0), scene);
    this.sky.specular = Color3.Black();

    // No key light on the overworld: at a 920-unit camera radius a directional
    // sun buys a free hillshade off the terrain normals, which is exactly what
    // is wanted, but it must not also be told to cast anything. Interiors get
    // theirs from the hearth, not the sky — a room lit by a world sun would
    // swing its shadows every time the camera orbited, because the cutaway
    // drops whichever walls face the camera.
    this.key = opts.indoor ? null : new DirectionalLight('sun', new Vector3(0, -1, 0), scene);

    // SNAP at construction, from the clock the client already holds.
    //
    // SceneManager renders a frame behind the transition veil before anything
    // else runs, so a scene that waited for the first 'sovereign:time' event
    // would show one frame of the wrong hour — and entering a keep at midnight
    // would flash it at noon. dressForMinute falls back to noon on null, which
    // is what a fresh boot gets before any payload has landed.
    this.state = this.resolve(worldMinute());
    this.target = this.state;
    this.apply();

    window.addEventListener('sovereign:time', this.onTime);
    window.addEventListener('sovereign:settings', this.onSettings);
    this.tick = () => {
      this.ease();
      this.trackZoom();
    };
    scene.onBeforeRenderObservable.add(this.tick);
  }

  /** The clock's answer, with any latched dress laid over it. DRESS > CLOCK. */
  private resolve(minute: number | null): AtmosState {
    // The graphics toggle parks the world at noon rather than unhooking the
    // module: everything downstream — the ghost push, the window pools, the
    // fog — keeps reading one live state, so there is no second code path
    // that only runs when a setting is off.
    this.lastMinute = minute;
    this.lastDate = worldDateKey();
    const m = settings.current.dayNight ? minute : 720;
    const opts = this.openAir();
    return this.moonFloor(this.chart(
      this.cloud(applyDress(dressForMinute(m ?? null, opts, this.lastDate), this.latched, opts)),
    ));
  }

  /**
   * A MOONLIT NIGHT FOR OPEN COUNTRY.
   *
   * The table's night is right for a street with lit windows and far too dark
   * for a hillside with nothing on it: the user found nights in the open
   * country unreadable. A wild host (and ONLY a wild host: `setWild` is never
   * called for a castle or a town, whose nights are untouched) gets a cool,
   * dim fill under the moon: enough for the terrain's shapes to read at
   * midnight, blue rather than grey, and nowhere near daylight. It scales with
   * the table's own `night` so dusk and dawn pass through it smoothly.
   */
  private moonFloor(s: AtmosState): AtmosState {
    if (this.wild === null || this.buried || s.night < 0.02) return s;
    const n = Math.min(1, s.night);
    const fill = new Color3(0.2, 0.28, 0.46);
    return {
      ...s,
      // First pass (bench w3b, 21:00 in a hunter's clearing) read as near
      // black: the floor is roughly twice that now.
      sunIntensity: Math.max(s.sunIntensity, 0.3 + 0.3 * n),
      skyUp: lerpC(s.skyUp, fill, 0.7 * n),
      skyIntensity: Math.max(s.skyIntensity, 0.26 + 0.26 * n),
      ambient: new Color3(
        Math.max(s.ambient.r, 0.075 * n),
        Math.max(s.ambient.g, 0.095 * n),
        Math.max(s.ambient.b, 0.16 * n),
      ),
    };
  }

  /**
   * THE MAP KEEPS ITS HILLSHADE AT EVERY HOUR.
   *
   * A sun two degrees over the horizon is right for a street — long shadows,
   * a dark square — and wrong for a chart: at that angle flat land takes
   * almost none of the key, and with its normals mended the whole overworld
   * went black every dusk and dawn. (Before the mend it did the opposite:
   * the terrain's detail map laid every normal on its side, which lit the
   * map BY a western sun and blacked it out at noon — the story is in
   * Heightfield.createDetailNoise. Mending that exposed the grazing sun.)
   *
   * So on the overworld only, the key never sinks below MAP_MIN_SUN_DEG and
   * the key and the fill never fall below a reading light. Bearing and colour
   * still follow the clock, so dusk still reads as dusk — orange, lower,
   * lit from the west — and midnight as a cold moon, on land you can see.
   */
  private chart(s: AtmosState): AtmosState {
    if (this.opts.tier !== 'overworld') return s;
    const out = {
      ...s,
      sunIntensity: Math.max(s.sunIntensity, MAP_MIN_KEY),
      skyIntensity: Math.max(s.skyIntensity, MAP_MIN_SKY),
    };
    const minY = Math.sin((MAP_MIN_SUN_DEG * Math.PI) / 180);
    let d = s.sunDir;
    if (this.chartBearing !== null && Math.hypot(d.x, d.z) > 1e-6) {
      // The held bearing (setChartBearing): the travel vector's azimuth is
      // atan2(-x, -z) (sunTravel); swing a quarter as far as the sky does.
      const az = (Math.atan2(-d.x, -d.z) * 180) / Math.PI;
      const off = ((((az - NOON_AZ) % 360) + 540) % 360) - 180;
      const a = ((this.chartBearing + CHART_SWING * off) * Math.PI) / 180;
      const flat = Math.hypot(d.x, d.z);
      d = new Vector3(-Math.sin(a) * flat, d.y, -Math.cos(a) * flat);
      out.sunDir = d;
    }
    const flat = Math.hypot(d.x, d.z);
    if (-d.y >= minY || flat < 1e-6) return out;
    const k = Math.cos((MAP_MIN_SUN_DEG * Math.PI) / 180) / flat;
    return { ...out, sunDir: new Vector3(d.x * k, -minY, d.z * k) };
  }

  /**
   * Lay the day's weather over the hour's light.
   *
   * What a grey day actually DOES, in the order it matters:
   *
   *  - the key light softens and cools. A cloud layer is a diffuser: the sun
   *    does not go away, it stops being a point, so the shadow side fills in
   *    and the warm cast leaves it. Halving the intensity while RAISING the
   *    fill is what separates "overcast" from "dusk", and getting that
   *    backwards is why weather so often just reads as a darker afternoon.
   *  - the horizon comes toward you and goes grey. Distance haze is water in
   *    the air, and on a wet day there is a great deal more of it.
   *  - saturation drains out of everything, including the ambient bounce.
   *
   * Applied inside resolve() so it survives the ease and every refresh: the
   * clock rebuilds this state on every tick, and anything painted on top
   * afterwards would be gone within the second.
   */
  private cloud(s: AtmosState): AtmosState {
    return cloudDress(s, this.overcast);
    // Fog DISTANCES are not on AtmosState — they are derived per tier from
    // the region's own scale, so the haze coming in is applied where those
    // are computed (`fogPull`) rather than smuggled through the state.
  }

  /**
   * How far the visible world reaches today, as a multiplier. A wet day is
   * mostly water in the air: the horizon comes toward you.
   */
  /**
   * THE INTERIOR FOG BAND, WHICH FOLLOWS THE CAMERA.
   *
   * 2.8x the extent was tuned when there was nothing out there to see and the
   * only job was hiding an edge; 4.0x let the grounds survive to the frame.
   * Both were tuned AT THE DEFAULT RADIUS, and neither survives a zoom out:
   * the interior rig goes to `extent * 2.8`, and at full zoom every last thing
   * on the plain — wall, hamlet, treeline — sits past fogEnd and the whole
   * frame washes to a flat grey. Photographed, and reported as "it looks like
   * a really foggy day" on a day the chip said was clear.
   *
   * So the band is expressed in units of the CAMERA'S OWN DISTANCE, with the
   * building's extent setting what that distance is by default. At the
   * default framing `zoom` is exactly 1 and every previously tuned number is
   * untouched, to the pixel; pull back and the air thins to match, which is
   * what pulling back is for.
   */
  private indoorFog(): void {
    const scene = this.scene;
    const size = this.opts.scale ?? 34;
    const cam = scene.activeCamera as { radius?: number } | null;
    const r = typeof cam?.radius === 'number' && cam.radius > 0 ? cam.radius : size * 1.35;
    const zoom = Math.max(1, r / (size * 1.35));
    this.lastZoom = zoom;
    // AIR IS NOT A CONSTANT, AND THAT WAS THE REAL FAULT.
    //
    // The band was a function of the building and the camera and NOTHING
    // ELSE, so a clear June noon and a wet January dusk were laid in exactly
    // the same amount of haze. Reported with the sky chip reading Clear:
    // "this look would be fine for a foggy/rainy day, but it just doesn't
    // work for sunny."
    //
    // On a clear day you can see for miles; in weather you cannot see across
    // a field. `fogPull` already shortens the band as the day thickens — this
    // is the other half, which was missing: it LENGTHENS it as the day
    // clears. Together they put roughly a fourfold spread between the
    // clearest day and the thickest, which is about right and is the whole
    // reason for having weather at all.
    const air = 1 + 1.0 * Math.max(0, 1 - this.overcast);
    const pull = this.fogPull();
    scene.fogMode = Scene.FOGMODE_LINEAR;
    scene.fogStart = size * 0.85 * pull * zoom * air;
    scene.fogEnd = size * 4.0 * pull * zoom * air;
  }

  /**
   * Zoom is a per-FRAME quantity and the dress is a per-MINUTE one, so the fog
   * band cannot be left to `apply()` alone — a player who zooms out without
   * the clock moving would sit in the old band until the next game-minute.
   * Only recompute on a real change: this runs every frame.
   */
  private trackZoom(): void {
    // The weather's fog band is held clear of the camera's radius, so it
    // follows a zoom like the indoor band does.
    if (this.fogK() > 0 && this.air() !== 'indoor') {
      const r = this.cameraRadius() ?? 0;
      if (Math.abs(r - this.lastFogRadius) > Math.max(0.5, this.lastFogRadius * 0.02)) {
        this.lastFogRadius = r;
        if (this.air() === 'country') this.countryFog();
        else this.applyFog();
      }
    }
    if (this.air() === 'country') {
      // A storey view's band starts at the camera's target: follow a zoom.
      if (this.roofView) return;
      const r = this.cameraRadius();
      if (r !== null && Math.abs(r - this.lastCountryRadius) > this.lastCountryRadius * 0.02) this.countryFog();
      return;
    }
    if (!this.openAir().indoor || this.buried) return;
    const size = this.opts.scale ?? 34;
    const cam = this.scene.activeCamera as { radius?: number } | null;
    const r = typeof cam?.radius === 'number' && cam.radius > 0 ? cam.radius : size * 1.35;
    const zoom = Math.max(1, r / (size * 1.35));
    if (Math.abs(zoom - this.lastZoom) < 0.02) return;
    this.indoorFog();
  }

  private fogPull(): number {
    return 1 - 0.42 * this.overcast;
  }

  private cameraRadius(): number | null {
    const cam = this.scene.activeCamera as { radius?: number } | null;
    return typeof cam?.radius === 'number' && cam.radius > 0 ? cam.radius : null;
  }

  /**
   * THE SETTLEMENT TIER'S AIR, ROUND A KEEP IN ITS REAL BAILEY.
   *
   * The band `applyFog` lays over a settlement (SETTLEMENT_FOG), over the
   * bailey's own size — the very numbers the settlement tier fogged this
   * castle with, so at the same camera the same haze lies on the same grass.
   * The roof view takes it exactly. A storey view takes it too, but never
   * starting short of the camera's own target: the room on show sits at that
   * distance, and a room seen through the settlement's haze would read as
   * veiled rather than as lit. The far country still fades as it does there.
   */
  private countryFog(): void {
    const scene = this.scene;
    const size = this.country ?? 300;
    const pull = this.fogPull();
    let start = size * SETTLEMENT_FOG.start * pull;
    let end = size * SETTLEMENT_FOG.end * pull;
    this.unpulledFog = { start, end };
    if (this.fogK() > 0) {
      // The roof view is an outdoor picture (as a settlement's); a storey view
      // is clamped to the camera's radius just below, as it always was.
      const b = this.weatherFogBand(start, end, this.cameraRadius() ?? size * 0.25, this.roofView ? 0.55 : 1, this.roofView ? 1.5 : 1.35);
      start = b.start;
      end = b.end;
    }
    if (!this.roofView) {
      const r = this.cameraRadius() ?? 0;
      this.lastCountryRadius = r;
      if (this.fogK() > 0) {
        // Real weather fog: only the room on show is held clear.
        if (start < r) {
          const span = end - start;
          start = r;
          end = Math.max(end, start + span * 0.5);
        }
      } else {
        // A DRY DAY KEEPS THE WHOLE KEEP IN THE CLEAR (bug inbox 10-20, "it's
        // clear today, why is it so foggy?"). Starting the band AT the camera's
        // target put the far half of the keep and the court past it inside the
        // ramp, and a 0.5 span closed it white within one keep's width — the
        // 08-01 "every day was laid in January" fault again, at castle scale.
        // Clear the building's own extent past the target, keep the full span,
        // and lengthen both as the day clears, as indoorFog does — by half its
        // stretch: the full x2 left a clear day with no distance haze at all
        // and the plain read flat to the frame's edge (bench, Holloway, r110).
        const air = 1 + 0.5 * Math.max(0, 1 - this.overcast);
        const extent = this.opts.scale ?? 34;
        const span = (end - start) * air;
        start = Math.max(start * air, r + extent);
        end = Math.max(end * air, start + span);
      }
    }
    scene.fogMode = Scene.FOGMODE_LINEAR;
    scene.fogStart = start;
    scene.fogEnd = end;
  }

  /**
   * Which air the picture stands in: a room's ('indoor' — the haze and the
   * camera band, or the void below grade), the settlement tier's round a
   * keep in its real bailey ('country'), or the open sky of an outdoor tier
   * or the war field ('open').
   */
  private air(): 'indoor' | 'country' | 'open' {
    if (!this.opts.indoor) return 'open';
    // Open country hosted by the interior tier: the sky's own air (setWild).
    if (this.wild !== null && !this.buried) return 'open';
    if (this.country !== null && !this.buried) return 'country';
    return this.openAir().indoor ? 'indoor' : 'open';
  }

  /**
   * The war field is built by the INTERIOR tier and stands under open sky.
   *
   * Its dresses — a battle dawn, a drained aftermath — describe weather, not
   * a room, so they turn the indoor attenuation off: no x0.35 on the key, no
   * dusk-void behind the horizon. Without this a war dawn would arrive with a
   * third of its sun and a brown ceiling colour behind an open moor.
   *
   * The roof view of a keep in its real bailey is the other open picture: the
   * settlement tier's keep covers every room, so nothing on show is lit by
   * what gets in (`setOpenAir`).
   */
  private openAir(): AtmosOpts {
    const field = this.latched === 'dawn' || this.latched === 'aftermath';
    const roof = this.roofView && this.country !== null && !this.buried;
    const wild = this.wild !== null && !this.buried;
    return (field || roof || wild) && this.opts.indoor ? { ...this.opts, indoor: false } : this.opts;
  }

  refresh(minute?: number | null): void {
    this.target = this.resolve(minute ?? null);
    this.settled = false;
  }

  /** Set the light NOW, with no ease — for a tier boot or a latched dress. */
  private snap(minute: number | null): void {
    this.target = this.resolve(minute);
    this.state = this.target;
    this.settled = true;
    this.apply();
  }

  /**
   * Chase the target on real time, then stop.
   *
   * The early return is the load-bearing half. Without it this pushes six
   * uniforms to every bound ghost material on every frame forever — 47 souls
   * in a hall is 282 uniform writes a frame to say nothing changed.
   */
  private ease(): void {
    // POLL the clock, do not only listen to it.
    //
    // 'sovereign:time' fires when time ADVANCES. A scene built before the
    // first clock payload has landed therefore takes dressForMinute's noon
    // fallback and then waits for an advance that may never come — so
    // entering a keep at ten at night rendered it in full daylight, with
    // sunlight on the floor, until the player next spent a minute. Caught by
    // reading a screenshot whose own clock plaque said 10:13 PM.
    //
    // Two numeric compares a frame, and it self-heals no matter which event
    // did or did not fire.
    //
    // Half the fix, and worth saying which half: polling a value nobody has
    // ever WRITTEN still returns null. `worldMinute()` was fed only by
    // announceTimeAdvance and two room reads, so through a whole boot the
    // client held no clock at all while the HUD plaque printed one. The other
    // half is in HUDBar.setClock, which now tells the bus what it is showing.
    //
    // The DATE as well: the season decides when each key falls, and a date
    // that lands after the hour (or rolls over at midnight) re-resolves too.
    const now = worldMinute();
    const day = worldDateKey();
    if (now !== null && (now !== this.lastMinute || day !== this.lastDate)) this.refresh(now);
    if (this.settled) return;
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    const k = 1 - Math.exp(-dt * EASE_RATE);
    const s = this.state;
    const t = this.target;
    const near = (a: number, b: number) => Math.abs(a - b) < 1e-3;
    this.state = {
      minute: t.minute,
      night: lerp(s.night, t.night, k),
      sunDir: Vector3.Lerp(s.sunDir, t.sunDir, k).normalize(),
      sunColor: lerpC(s.sunColor, t.sunColor, k),
      sunIntensity: lerp(s.sunIntensity, t.sunIntensity, k),
      skyUp: lerpC(s.skyUp, t.skyUp, k),
      skyGround: lerpC(s.skyGround, t.skyGround, k),
      skyIntensity: lerp(s.skyIntensity, t.skyIntensity, k),
      ambient: lerpC(s.ambient, t.ambient, k),
      horizon: lerpC(s.horizon, t.horizon, k),
      zenith: lerpC(s.zenith, t.zenith, k),
    };
    // One cheap scalar decides it. night and skyIntensity move on every key of
    // the table, so a pair that has arrived means the rest have too.
    if (near(this.state.night, t.night) && near(this.state.skyIntensity, t.skyIntensity)) {
      this.state = t;
      this.settled = true;
    }
    this.apply();
  }

  dress(d: Dress): void {
    this.latched = d;
    // A war dawn or a night camp is a CUT, not a sunrise.
    this.snap(this.state.minute);
  }

  setBuried(v: boolean): void {
    if (this.buried === v) return;
    this.buried = v;
    // Re-resolved, not just re-applied, when the roof view's outdoor light
    // hangs on it (openAir); a plain apply() otherwise, as it always was.
    if (this.roofView && this.country !== null) this.snap(this.lastMinute);
    else this.apply();
  }

  setOutdoors(size: number | null): void {
    const n = size !== null && Number.isFinite(size) && size > 0 ? size : null;
    if (n === this.country) return;
    this.country = n;
    // A CUT, like a dress: the air changes with the country, not over it.
    this.snap(this.lastMinute);
  }

  setOpenAir(v: boolean): void {
    if (this.roofView === v) return;
    this.roofView = v;
    this.snap(this.lastMinute);
  }

  setWild(size: number | null): void {
    const n = size !== null && Number.isFinite(size) && size > 0 ? size : null;
    if (n === this.wild) return;
    this.wild = n;
    if (n !== null && !this.key) {
      // The key light a room never has. It must come FIRST in every mesh's
      // light list: a material binds only its first `maxSimultaneousLights`
      // (four by default), and this sun is made after the room's fill and the
      // window lights — without the priority a hearth or a window spot made
      // before the terrain could push the sun off the ground it lights. The
      // fill goes second for the same reason. Priority sorting is per scene,
      // and only a wild host's scene ever turns it on.
      this.key = new DirectionalLight('sun', new Vector3(0, -1, 0), this.scene);
      this.key.renderPriority = 10;
      this.sky.renderPriority = 9;
    }
    // A CUT, like a dress: the air changes with the country, not over it.
    this.snap(this.lastMinute);
  }

  setChartBearing(deg: number | null): void {
    if (this.chartBearing === deg) return;
    this.chartBearing = deg;
    this.snap(this.lastMinute);
  }

  setOvercast(k: number): void {
    const c = Math.max(0, Math.min(1, k));
    if (Math.abs(this.overcast - c) < 1e-3) return;
    this.overcast = c;
    // Through resolve(), not a patch on top of `state`: the ease runs toward
    // `target` every frame and would wash any direct edit out within a
    // second. Weather is part of what the hour MEANS, not a filter over it.
    this.snap(this.lastMinute);
  }

  setSkyLook(cover: number, fog: number): void {
    const c = Math.max(0, Math.min(1, cover));
    const f = Math.max(0, Math.min(1, fog));
    this.skyCover = c;
    if (Math.abs(this.weatherFog - f) < 1e-3) return;
    this.weatherFog = f;
    // The fog colour and distances live in apply(); no re-resolve is needed
    // (the hour's light is untouched), but the version bumps so a wild sky
    // dome that follows `version` re-reads its fogged horizon.
    this.apply();
  }

  get outdoorView(): boolean {
    if (this.opts.tier === 'overworld') return true;
    if (!this.opts.indoor) return true;
    const a = this.air();
    // 'country' is a keep in its real bailey: the bailey's walls and trees are
    // under the open sky whichever way the camera looks (only consumer: the
    // cloud shade on outdoorOnly kit materials).
    return a === 'open' || a === 'country';
  }

  /** The weather's fog, as it applies to THIS picture (0: none). */
  private fogK(): number {
    if (this.weatherFog < 0.01 || this.opts.tier === 'overworld' || this.buried) return 0;
    return this.air() === 'indoor' ? 0 : this.weatherFog;
  }

  /** The pale grey of a fog bank at this hour: the horizon drained toward a
   *  daylight-scaled grey, so dawn fog keeps a warm cast and midnight fog is dark. */
  private fogColour(horizon: Color3, night: number): Color3 {
    const f = this.fogK();
    if (f <= 0) return horizon;
    const luma = horizon.r * 0.299 + horizon.g * 0.587 + horizon.b * 0.114;
    const day = 1 - 0.82 * night;
    const pale = new Color3(0.8, 0.82, 0.84).scale(day);
    const drained = new Color3(lerp(horizon.r, luma, 0.55), lerp(horizon.g, luma, 0.55), lerp(horizon.b, luma, 0.55));
    return lerpC(horizon, lerpC(drained, pale, 0.55), Math.min(1, 0.85 * f));
  }

  foggedSky(s: AtmosState): AtmosState {
    const f = this.fogK();
    if (f <= 0) return s;
    const h = this.fogColour(s.horizon, s.night);
    return { ...s, horizon: h, zenith: lerpC(s.zenith, h, 0.6 * f) };
  }

  setScale(n: number): void {
    if (!Number.isFinite(n) || n <= 0) return;
    this.opts.scale = n;
    // A full re-apply, not just applyFog(): interiors derive their fog from
    // the scale too now (it is what fades the country around a building out
    // to the horizon), and that block lives in apply().
    this.apply();
  }

  bind(mat: ShaderMaterial): void {
    this.bound.add(mat);
    this.pushOne(mat);
  }

  unbind(mat: ShaderMaterial): void {
    this.bound.delete(mat);
  }

  private pushOne(mat: ShaderMaterial): void {
    const s = this.state;
    // The shader wants surface->sun; the light carries sun->surface.
    pushWorldLight(mat, {
      sunDir: s.sunDir.scale(-1),
      sunColor: s.sunColor.scale(s.sunIntensity),
      skyColor: s.skyUp.scale(s.skyIntensity).add(s.ambient),
      lightMix: LIGHT_MIX,
    });
    pushWorldFog(mat, this.scene, 1);
  }

  private apply(): void {
    const s = this.state;
    const scene = this.scene;

    this.sky.diffuse = s.skyUp;
    this.sky.groundColor = s.skyGround;
    this.sky.intensity = s.skyIntensity;

    if (this.key) {
      this.key.direction = s.sunDir;
      this.key.diffuse = s.sunColor;
      this.key.intensity = s.sunIntensity;
      // A touch of specular so water and polished stone can catch the key.
      this.key.specular = s.sunColor.scale(0.35);
    }

    // THE dial. Every flatMat surface's floor is scene.ambientColor now, so
    // this one line is what lets the world get genuinely dark at night and
    // genuinely bright at noon instead of sitting forever at 18% of albedo.
    scene.ambientColor = s.ambient;

    // Re-read on every dress rather than writing it once from the settings
    // screen: a tier change builds a new scene with a fresh image-processing
    // config, and a brightness the player set to see their way through a dark
    // hall must survive walking out of it.
    setHouseExposure(scene, settings.current.brightness);

    const air = this.air();
    if (air === 'country') {
      // THE SETTLEMENT TIER'S AIR (setOutdoors): its clear colour, its fog
      // colour — the horizon, "fog IS the sky" — and its band.
      const hz = this.fogColour(s.horizon, s.night);
      scene.clearColor = new Color4(hz.r, hz.g, hz.b, 1);
      scene.fogColor = hz;
      this.countryFog();
    } else if (air === 'indoor') {
      // WHAT IS BEHIND A BUILDING.
      //
      // This used to be a near-black void, and the void was doing real damage
      // beyond its own ugliness: a castle sat in a hole, so the whole picture
      // read as night whatever the hour said. Reported from play as "the
      // castle looks so dark because surrounding the interior view is simply
      // black — can we not have some blurry exterior?"
      //
      // We cannot have depth of field: the post-process chain is cut for
      // reasons recorded in palette.ts. But out-of-focus distance is mostly
      // LOW CONTRAST AND LOW DETAIL, and fog delivers both for nothing. So an
      // interior gets a horizon of its own — the same sky the outdoor tiers
      // use, dimmed and desaturated toward the dusk-void it replaces — and
      // linear fog over the building's own extent, so the ground around it
      // washes out into that horizon instead of ending at a black edge.
      //
      // Dimmed, not the raw horizon: full daylight behind a lamp-lit hall
      // would blow out the frame and throw away the vignette that closes it.
      const n = s.night;
      const void_ = new Color3(
        lerp(INDOOR_VOID.r, INDOOR_NIGHT_VOID.r, n),
        lerp(INDOOR_VOID.g, INDOOR_NIGHT_VOID.g, n),
        lerp(INDOOR_VOID.b, INDOOR_NIGHT_VOID.b, n),
      );
      // By day the outside shows through; after dark it is the void again,
      // because at midnight there IS nothing out there to see.
      // Near the REAL horizon by day, not a timid grey. Two in the afternoon
      // has to look like two in the afternoon out there — and a bright
      // outside behind a shadowed inside is not a problem to be managed, it
      // is the picture: it is what makes the sun patches on the floor read as
      // sun. The dimming that seemed prudent just moved the world to dusk.
      // ...EXCEPT under it. A cellar has no country around it to fade into,
      // so the daylight backdrop is exactly wrong for one case and right for
      // every other. Buried, the horizon is earth and the ground fades to
      // black rather than to daylight.
      //
      // COLOUR ONLY — the fog DISTANCES stay where they are, and the first
      // attempt to pull them in (to `0.25 .. 0.9` of the extent, "so the dark
      // starts at the wall") rendered a completely black frame. Babylon's fog
      // is distance from the CAMERA, and the dollhouse rig sits a good fifty
      // metres back from a building forty metres across: an end distance
      // inside the camera's own radius fogs out the thing you are looking at
      // along with everything behind it.
      // A CLEAR DAY MUST NOT HAZE OUT GREY. Reported from play with the sky
      // chip reading Clear: "it just doesn't look like there is a bright
      // enough light source shining on it — the grey fog just doesn't work if
      // it's meant to be a clear day."
      //
      // The horizon key is the right colour for haze AT the horizon, and it
      // is a desaturated near-grey by design. But the distance you actually
      // look through on a clear day is Rayleigh-blue, not grey — that IS what
      // aerial perspective looks like — so the indoor backdrop leans a third
      // of the way to the ZENITH. On an overcast day it stays grey for free,
      // because `cloud()` has already drained horizon AND zenith together
      // before this line ever runs. Clear and overcast now look different,
      // which is the whole point of having weather.
      const daySky = lerpC(s.horizon, s.zenith, 0.34);
      const haze = this.buried
        ? INDOOR_NIGHT_VOID.scale(0.5)
        : lerpC(lerpC(void_, daySky, 0.94), void_, n * n);
      scene.clearColor = new Color4(haze.r, haze.g, haze.b, 1);
      scene.fogColor = haze;
      // A band of readable ground around the building, then haze. Tuned
      // between two failures, both photographed: a ramp starting at 1.1x the
      // extent put the whole yard inside the fog and the keep stood in cloud;
      // 1.9x put none of it inside and a hard-edged green field took over the
      // frame and pulled the eye straight off the building. Distances live in
      // `indoorFog`, because they depend on the camera as well as the room.
      this.indoorFog();
    } else {
      // Fog IS the sky, never a grey filter over it: a fog colour that differs
      // from the horizon reads as a dirty lens, one that matches reads as air.
      // A weather fog tints BOTH (the sky closes in with the land).
      const hz = this.fogColour(s.horizon, s.night);
      scene.clearColor = new Color4(hz.r, hz.g, hz.b, 1);
      scene.fogColor = hz;
      this.applyFog();
    }

    this.version++;
    for (const m of this.bound) this.pushOne(m);
  }

  /**
   * Fog distances, per tier, owned here so the retune lives in one place
   * instead of three hand-rolled blocks that had drifted apart.
   *
   * LINEAR everywhere and deliberately: the ghost shader supports EXP/EXP2
   * now, but the whole world agreeing on one mode is worth more than the
   * curve, and a fog that disagrees between the ground and the people
   * standing on it is the exact failure this module exists to prevent.
   */
  private applyFog(): void {
    const scene = this.scene;
    const size = this.opts.scale ?? 300;
    scene.fogMode = Scene.FOGMODE_LINEAR;
    // OPEN COUNTRY HOSTED INDOORS (setWild): the settlement tier's band over
    // the map's own span, so the land fades into the sky at the horizon
    // exactly as a town's far side does.
    if (this.wild !== null && this.opts.tier === 'interior') {
      scene.fogStart = this.wild * SETTLEMENT_FOG.start;
      scene.fogEnd = this.wild * SETTLEMENT_FOG.end;
    } else switch (this.opts.tier) {
      case 'settlement':
        // Was size*0.85 .. size*1.9 — so the far side of town sat almost
        // clear and the streets had no depth at all. Now the far side is
        // roughly half hazed, which is what separates near from far.
        // (Shared with a keep's real bailey: `countryFog`.)
        scene.fogStart = size * SETTLEMENT_FOG.start;
        scene.fogEnd = size * SETTLEMENT_FOG.end;
        break;
      case 'county':
        scene.fogStart = size * 0.45;
        scene.fogEnd = size * 1.5;
        break;
      case 'road':
        // The road tier had NO FOG AT ALL, and its terrain strip is exactly
        // STRIP_HALF = 130 units wide, so the ground simply ENDED in mid-air
        // at the edge of the frame. This is its worst-looking bug and it is
        // two numbers.
        scene.fogStart = 55;
        scene.fogEnd = 235;
        break;
      case 'overworld':
        // A map must stay legible: haze only at the very edge of the world.
        scene.fogStart = 1550;
        scene.fogEnd = 2900;
        break;
      default:
        scene.fogMode = Scene.FOGMODE_NONE;
    }
    // The weather's share, applied once at the end rather than four times
    // above — every tier's haze comes in on a wet day, by the same fraction.
    const pull = this.fogPull();
    if (pull < 1 && scene.fogMode === Scene.FOGMODE_LINEAR) {
      scene.fogStart *= pull;
      scene.fogEnd *= pull;
    }
    this.unpulledFog = scene.fogMode === Scene.FOGMODE_LINEAR ? { start: scene.fogStart, end: scene.fogEnd } : null;
    // THE WEATHER'S FOG (not on the overworld, which draws it in the field).
    if (scene.fogMode === Scene.FOGMODE_LINEAR) {
      const b = this.weatherFogBand(scene.fogStart, scene.fogEnd, this.cameraRadius() ?? size * 0.25, 0.55, 1.5, this.wild !== null && this.opts.tier === 'interior');
      scene.fogStart = b.start;
      scene.fogEnd = b.end;
    }
  }

  /**
   * Pull a fog band in for the weather. `f` shrinks the start hard and the end
   * less, then the band is held clear of the camera's own radius `r`: fog in
   * a valley morning closes the view, but the ground under the lord's feet
   * (the camera orbits it at `r`) stays readable, never fully fogged out.
   */
  private weatherFogBand(start: number, end: number, r: number, startFloor: number, endFloor: number, metres = false): { start: number; end: number } {
    const f = this.fogK();
    if (f <= 0) return { start, end };
    let a = start * (1 - 0.9 * f);
    let b = end * (1 - 0.78 * f);
    if (metres) {
      // A wild host's band runs over the whole map (kilometres), so a
      // proportional pull leaves a "thick" fog a mile deep. In metres a bank
      // is: 1 closes the view at ~120 m, 0.5 at ~370 m, 0.2 at ~800 m.
      const vis = 120 + 1000 * (1 - f) * (1 - f);
      b = Math.min(b, vis);
      a = Math.min(a, vis * 0.15);
    }
    a = Math.max(a, r * startFloor);
    b = Math.max(b, a + r * (endFloor - startFloor), r * endFloor);
    // Fog may close a view in, never push it out past the clear day's.
    const s0 = Math.min(a, start);
    return { start: s0, end: Math.max(Math.min(b, end), s0 + 1) };
  }

  dispose(): void {
    this.bound.clear();
    window.removeEventListener('sovereign:time', this.onTime);
    window.removeEventListener('sovereign:settings', this.onSettings);
    if (this.tick) this.scene.onBeforeRenderObservable.removeCallback(this.tick);
    this.tick = null;
  }

}

/**
 * Create the lights, set fog/clear/ambient, apply the house grade, and park
 * the handle on scene.metadata.
 *
 * The Object.assign is load-bearing. There are a dozen wholesale
 * `scene.metadata = { rig }` assignments across the tiers, several on error
 * paths, and every one of them would drop this handle — after which
 * atmosphereOf() returns null for the rest of the scene's life with no error
 * at all, and the world lights while the people stay flat.
 */
export function installAtmosphere(scene: Scene, opts: AtmosOpts): Atmosphere {
  applyHouseGrade(scene);
  const a = new Atmos(scene, opts);
  Object.assign((scene.metadata ??= {}), { atmos: a });
  scene.onDisposeObservable.add(() => a.dispose());
  return a;
}

/** null if the scene has none — or if something clobbered metadata. */
export function atmosphereOf(scene: Scene | null | undefined): Atmosphere | null {
  if (!scene) return null;
  return (scene.metadata as { atmos?: Atmosphere } | null)?.atmos ?? null;
}

/** The ambient floor a tier starts from before any dress. Re-exported so a
 *  tier can reason about its own contrast without importing the palette. */
export { HOUSE_AMBIENT };
