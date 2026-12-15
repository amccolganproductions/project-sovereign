/**
 * THE SUN AND THE HOUSEHOLD CLOCK — a MIRROR of the backend.
 *
 * Python twins (change both or neither — the numbers are a contract):
 *   backend/world_clock.py   sun_times, is_dark, daylight, rising, bedtime,
 *                            household_night, moon_illum
 *   backend/db/light_state.py  scheduled_lit (section 3 of the room-lighting
 *                            build design: the household's derived schedule)
 *
 * Latitude 51.5 N. Every time is a LOCAL SOLAR minute of the day: solar noon is
 * 720 exactly, no equation of time, no time zones. At this latitude midwinter
 * rises ~08:05 and sets ~15:55 (civil dusk ~16:35); midsummer ~03:45 / ~20:15
 * (civil dusk ~21:05); the equinox 06:00 / 18:00 (~18:35).
 *
 * Dates arrive as `core/timeBus.worldDateKey()` keys — 'YYYY-MM-DD', or a raw
 * spelling the bus could not normalise. Parsed defensively: anything unknown
 * (null included) is 1 March, an equinox-ish day, and nothing here throws.
 *
 * Pure: no Babylon, no DOM, no clock of its own — the caller passes the date
 * and the minute, so a replay of a given moment always answers the same.
 */
import { canonicalDateKey } from './timeBus';

export const LATITUDE_DEG = 51.5;

/** The day the fallback lands on when a date cannot be read: 1 March. */
const FALLBACK = { y: 1066, m: 3, d: 1 } as const;

export interface SunTimes {
  sunrise: number;
  sunset: number;
  civil_dawn: number;
  civil_dusk: number;
  naut_dawn: number;
  naut_dusk: number;
}

/** The schedule classes of section 3 (`light_state.schedule_class`), and the
 *  town's two (`late`, `early` — see scheduledLit), which no room is given. */
export type LightClass =
  | 'hall'
  | 'common'
  | 'chamber'
  | 'nursery'
  | 'sacred'
  | 'watch'
  | 'passage'
  | 'late'
  | 'early'
  | 'none';

const LIGHT_CLASSES: readonly LightClass[] = [
  'hall', 'common', 'chamber', 'nursery', 'sacred', 'watch', 'passage', 'late', 'early', 'none',
];

/** `light_state.LATE_CLOSE_MIN` — an alehouse keeps its light no earlier
 *  than half past eleven... */
export const LATE_CLOSE_MIN = 23 * 60 + 30;
/** ...and two and a half hours past the household's bedtime
 *  (`light_state.LATE_AFTER_BED_MIN`). */
export const LATE_AFTER_BED_MIN = 150;
/** `light_state.EARLY_BEFORE_RISING_MIN` — the baker is at his oven two
 *  hours before the household rises. */
export const EARLY_BEFORE_RISING_MIN = 120;

const RAD = Math.PI / 180;

/** Python's round(): half to EVEN, so an exact .5 lands where the twin puts it. */
function pyRound(x: number): number {
  const f = Math.floor(x);
  const diff = x - f;
  if (diff > 0.5) return f + 1;
  if (diff < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

const clamp = (v: number, lo: number, hi: number): number => Math.min(hi, Math.max(lo, v));

/**
 * The minute of the day, as the twin's `int(minute) % 1440` has it: a minute
 * past midnight of the next day (or an absolute count) wraps into 0..1440,
 * a negative one floors round. The fraction is kept (a smooth ramp here).
 */
const dayMinute = (minute: number): number => ((minute % 1440) + 1440) % 1440;

/**
 * Days since 1970-01-01 of a proleptic Gregorian date (Hinnant's
 * days_from_civil) — integer arithmetic only, so no JS Date quirk (years 0..99
 * mapped to the 1900s, local time zones) can move a day.
 */
function dayNumber(y: number, m: number, d: number): number {
  const yy = m <= 2 ? y - 1 : y;
  const era = Math.floor(yy / 400);
  const yoe = yy - era * 400;
  const mp = (m + 9) % 12;
  const doy = Math.floor((153 * mp + 2) / 5) + d - 1;
  const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
  return era * 146097 + doe - 719468;
}

function isLeap(y: number): boolean {
  return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
}

const MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

/** A date key as {y, m, d}; anything unreadable is FALLBACK (1 March). */
function parseDate(dateKey: string | null | undefined): { y: number; m: number; d: number } {
  if (typeof dateKey !== 'string' || !dateKey.trim()) return FALLBACK;
  const key = canonicalDateKey(dateKey.trim());
  const iso = /^(\d{1,4})-(\d{1,2})-(\d{1,2})$/.exec(key);
  if (!iso) return FALLBACK;
  const y = parseInt(iso[1], 10);
  const m = parseInt(iso[2], 10);
  const d = parseInt(iso[3], 10);
  if (!(m >= 1 && m <= 12)) return FALLBACK;
  const dim = m === 2 && isLeap(y) ? 29 : MONTH_DAYS[m - 1];
  if (!(d >= 1 && d <= dim)) return FALLBACK;
  return { y, m, d };
}

/** N, the day of the year, 1..366. */
function dayOfYear(p: { y: number; m: number; d: number }): number {
  return dayNumber(p.y, p.m, p.d) - dayNumber(p.y, 1, 1) + 1;
}

/** The half-day, in minutes, that the sun spends above altitude `altDeg`. */
function halfDay(altDeg: number, declDeg: number): number {
  const lat = LATITUDE_DEG * RAD;
  const decl = declDeg * RAD;
  const c = (Math.sin(altDeg * RAD) - Math.sin(lat) * Math.sin(decl)) / (Math.cos(lat) * Math.cos(decl));
  const hourAngle = Math.acos(clamp(c, -1, 1)) / RAD; // degrees
  return hourAngle * 4; // 15 degrees an hour
}

const _sunCache = new Map<string, SunTimes>();

/** `world_clock.sun_times(date)` — the day's six boundaries, in whole minutes. */
export function sunTimes(dateKey: string | null | undefined): SunTimes {
  const p = parseDate(dateKey);
  const key = `${p.y}-${p.m}-${p.d}`;
  const hit = _sunCache.get(key);
  if (hit) return hit;
  const n = dayOfYear(p);
  const decl = 23.44 * Math.sin((2 * Math.PI * (284 + n)) / 365);
  const rise = halfDay(-0.833, decl);
  const civil = halfDay(-6, decl);
  const naut = halfDay(-12, decl);
  const out: SunTimes = {
    sunrise: pyRound(720 - rise),
    sunset: pyRound(720 + rise),
    civil_dawn: pyRound(720 - civil),
    civil_dusk: pyRound(720 + civil),
    naut_dawn: pyRound(720 - naut),
    naut_dusk: pyRound(720 + naut),
  };
  if (_sunCache.size > 800) _sunCache.clear();
  _sunCache.set(key, out);
  return out;
}

/** `world_clock.is_dark` — after civil dusk or before civil dawn. */
export function isDark(dateKey: string | null | undefined, minute: number): boolean {
  const t = sunTimes(dateKey);
  const m = dayMinute(minute);
  return m >= t.civil_dusk || m < t.civil_dawn;
}

/**
 * `world_clock.daylight` — 0..1: 1 from sunrise to sunset, a straight ramp
 * across civil twilight at either end, 0 in the dark.
 */
export function daylight(dateKey: string | null | undefined, minute: number): number {
  const t = sunTimes(dateKey);
  const m = dayMinute(minute);
  if (m >= t.sunrise && m <= t.sunset) return 1;
  if (m >= t.civil_dawn && m < t.sunrise) {
    return (m - t.civil_dawn) / Math.max(1, t.sunrise - t.civil_dawn);
  }
  if (m > t.sunset && m < t.civil_dusk) {
    return (t.civil_dusk - m) / Math.max(1, t.civil_dusk - t.sunset);
  }
  return 0;
}

/** `world_clock.rising` — the household is up at first light, 05:00..07:00. */
export function rising(dateKey: string | null | undefined): number {
  return clamp(pyRound(sunTimes(dateKey).civil_dawn), 300, 420);
}

/** `world_clock.bedtime` — abed 3 1/2 h after civil dusk, 20:00..22:00. */
export function bedtime(dateKey: string | null | undefined): number {
  return clamp(pyRound(sunTimes(dateKey).civil_dusk + 210), 1200, 1320);
}

/** `world_clock.household_night` — from bedtime until the household rises. */
export function householdNight(dateKey: string | null | undefined, minute: number): boolean {
  const m = dayMinute(minute);
  return m >= bedtime(dateKey) || m < rising(dateKey);
}

/**
 * `light_state.late_close` — the minute an alehouse puts its light out: two
 * and a half hours after the household is abed, never before half past
 * eleven. It may run past midnight (a midsummer bedtime of 22:00 closes at
 * 00:30, 1470): the `late` class measures it from noon.
 */
export function lateClose(dateKey: string | null | undefined): number {
  return Math.max(bedtime(dateKey) + LATE_AFTER_BED_MIN, LATE_CLOSE_MIN);
}

const SYNODIC = 29.530588;
/** date(2000, 1, 6): a new moon, the phase's zero. */
const NEW_MOON_EPOCH = dayNumber(2000, 1, 6);

/** `world_clock.moon_illum` — the lit fraction of the moon, 0 (new) .. 1 (full). */
export function moonIllum(dateKey: string | null | undefined): number {
  const p = parseDate(dateKey);
  const days = dayNumber(p.y, p.m, p.d) - NEW_MOON_EPOCH;
  // Python's % is a FLOOR mod: an 11th-century date is a negative count and
  // must still land in 0..29.53.
  const age = ((days % SYNODIC) + SYNODIC) % SYNODIC;
  return (1 - Math.cos((2 * Math.PI * age) / SYNODIC)) / 2;
}

/**
 * `light_state.scheduled_lit` — the household's lighting schedule, derived,
 * never ticked and never stored.
 *
 * `idx` is the fitting's rank among its room's lightable fittings sorted by
 * asset id; `name` is the fitting's AssetPoint name (a `sacred` lamp burns day
 * and night); `aperture` is the room's (a room under 0.5 — a stair, a mural
 * passage, a cellar — has no daylight to speak of, so a windowless common,
 * hall or passage is lit BY DAY as well, while the household is up).
 * An unknown class reads as `common`.
 *
 * The TOWN's two classes (WP-TOWNLIGHTS; no room is given them — they are
 * for the lights out in a settlement's streets):
 *  - `late`, an alehouse: common's hours, and on in the dark past the
 *    household's bedtime until `lateClose` (max(bedtime + 150, 23:30)).
 *  - `early`, a bakehouse: in the dark from two hours before the household
 *    rises until sunrise (dark ends at civil dawn, so in fact until then) —
 *    the baker at his oven. Never in the evening.
 */
export function scheduledLit(
  cls: LightClass | string,
  idx: number,
  dateKey: string | null | undefined,
  minute: number,
  name?: string | null,
  aperture = 1,
): boolean {
  const k: LightClass = LIGHT_CLASSES.includes(cls as LightClass) ? (cls as LightClass) : 'common';
  if (k === 'none') return false;
  const dark = isDark(dateKey, minute);
  const night = householdNight(dateKey, minute);
  // The evening, and the winter morning before sunrise.
  const evening = dark && !night;
  let lit: boolean;
  switch (k) {
    case 'watch':
      lit = dark;
      break;
    case 'hall':
    case 'passage':
    case 'nursery':
      // idx 0 is the one light kept all night: the watch's, the night light.
      lit = idx === 0 ? dark : evening;
      break;
    case 'sacred':
      lit = /lamp/i.test(name ?? '') ? true : evening;
      break;
    case 'late': {
      // Measured from noon, so a close past midnight still ends the night.
      const sinceNoon = (((dayMinute(minute) - 720) % 1440) + 1440) % 1440;
      lit = evening || (dark && sinceNoon < lateClose(dateKey) - 720);
      break;
    }
    case 'early': {
      const m = dayMinute(minute);
      lit = dark && m >= rising(dateKey) - EARLY_BEFORE_RISING_MIN && m < sunTimes(dateKey).sunrise;
      break;
    }
    default: // common, chamber
      lit = evening;
  }
  if (!lit && aperture < 0.5 && (k === 'common' || k === 'hall' || k === 'passage')) {
    lit = !night;
  }
  return lit;
}

// ---------------------------------------------------------------------------
// CLIENT ONLY — no Python twin. Everything above mirrors the backend; this
// does not, and the backend never needs it.
// ---------------------------------------------------------------------------

/** The hours a player names when they take to their bed, for one date. */
export interface WakeHours {
  /** Half an hour before first light (civil dawn). */
  beforeLight: number;
  /** Sunrise. */
  dawn: number;
  /** An hour after the household is up and the sun is (the later of the two). */
  morning: number;
  /** Sunset. */
  dusk: number;
}

/**
 * The sleep presets ("Before light", "At dawn", "In the morning" — ui/RestPopup),
 * by SEASON: a winter dawn is past eight, a summer one before four. Rounded to five
 * minutes, because a named hour is spoken, not read off a dial.
 */
export function wakeHours(dateKey: string | null | undefined): WakeHours {
  const t = sunTimes(dateKey);
  const five = (m: number): number => (((Math.round(m / 5) * 5) % 1440) + 1440) % 1440;
  return {
    beforeLight: five(t.civil_dawn - 30),
    dawn: five(t.sunrise),
    morning: five(Math.max(rising(dateKey), t.sunrise) + 60),
    dusk: five(t.sunset),
  };
}
