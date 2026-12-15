import { sunTimes } from '../core/sun';

/**
 * THE SKY FOLLOWS THE SEASON — the real minute, warped onto the day table.
 *
 * `render/atmosphere.ts` keeps the approved LOOK of the day as six keys at
 * FIXED minutes (dawn 300, morning 480, noon 720, afternoon 960, dusk 1170,
 * night 1320). Those keys are not touched. What moves is WHEN each look
 * happens: the real minute is mapped, piecewise linear and per date, onto the
 * table's own ("canonical") minute —
 *
 *   sunrise    -> 300   (the dawn key)
 *   solar noon -> 720   (noon: 12:00 looks exactly as it always did)
 *   sunset     -> 1170  (the dusk key)
 *   naut dusk  -> 1320  (the night key)
 *   naut dusk .. naut dawn: HOLD at 1320 — full night, however long it is
 *   naut dawn  -> 1320 .. sunrise -> 1740 (= 300 next day): the table's own
 *                 night-to-dawn blend, laid over the morning twilight.
 *
 * So a midwinter afternoon is dusk by four and night by a quarter past five,
 * and a midsummer evening is only in its afterglow at nine and in the night
 * key by half past ten.
 *
 * THE MOON KEEPS MOVING THROUGH THE HOLD. The night key's colours and height
 * are held, but a held azimuth would park the key light for thirteen hours of
 * a winter night and then swing it through the whole night-to-dawn turn in
 * the hour of twilight. So on the night side the azimuth travels in REAL time
 * from the night key's own bearing at nautical dusk to the dawn key's at
 * sunrise — the very path (40 -> 95 degrees) the old fixed table walked from
 * 22:00 to 05:00, so the moon lights the same faces of the same castles it
 * always did; it just keeps going as long as the night does. The dusk blend
 * turns from the dusk key to the night key the short way round. Continuous
 * everywhere, no jump at nautical dusk or dawn (game/tools/sky_check.mjs
 * measures the largest step per minute).
 *
 * Pure (no Babylon): the node check in game/tools/sky_check.mjs runs it.
 * Called ONCE per resolution, by `dressForMinute`, with the RAW world minute —
 * `AtmosState.minute` stays raw, so a reader that re-dresses from it
 * (InteriorTier's outdoor dress) warps once and never twice.
 */

/** The DAY[] keys this warp aims at (render/atmosphere.ts). */
export const SKY_DAWN = 300;
export const SKY_NOON = 720;
export const SKY_DUSK = 1170;
export const SKY_NIGHT = 1320;

export interface SkyClock {
  /** The DAY[] table's minute to dress from, 0 <= canon < 1440. */
  canon: number;
  /**
   * The key light's azimuth in degrees where the night side overrides the
   * table's (the dusk blend, the night hold, the morning twilight); null by
   * day, where the table's own azimuth stands.
   */
  az: number | null;
}

const wrap360 = (a: number): number => ((a % 360) + 360) % 360;

/** From `a` toward `b` the short way round, `t` 0..1. */
function angleLerp(a: number, b: number, t: number): number {
  const d = ((b - a + 540) % 360) - 180;
  return wrap360(a + d * t);
}

/**
 * The canonical minute (and the night side's azimuth) for real minute
 * `minute` on `dateKey`. `dawnAz`/`duskAz`/`nightAz` are the table's own
 * azimuths at its dawn, dusk and night keys.
 */
export function skyClock(
  dateKey: string | null | undefined,
  minute: number,
  dawnAz: number,
  duskAz: number,
  nightAz: number,
): SkyClock {
  const m = ((minute % 1440) + 1440) % 1440;
  const t = sunTimes(dateKey);
  const sr = t.sunrise;
  const ss = t.sunset;
  const nd = t.naut_dawn;
  const nk = t.naut_dusk;
  if (m >= sr && m < SKY_NOON) {
    return { canon: SKY_DAWN + ((m - sr) * (SKY_NOON - SKY_DAWN)) / Math.max(1, SKY_NOON - sr), az: null };
  }
  if (m >= SKY_NOON && m < ss) {
    return { canon: SKY_NOON + ((m - SKY_NOON) * (SKY_DUSK - SKY_NOON)) / Math.max(1, ss - SKY_NOON), az: null };
  }
  if (m >= ss && m < nk) {
    const f = (m - ss) / Math.max(1, nk - ss);
    return { canon: SKY_DUSK + f * (SKY_NIGHT - SKY_DUSK), az: angleLerp(duskAz, nightAz, f) };
  }
  // The night side, nautical dusk to sunrise (the hours after midnight
  // counted on from the evening, so nothing jumps at 00:00): the moon walks
  // from the night key's bearing to the dawn key's in real time.
  const run = m >= nk ? m : m + 1440;
  const az = angleLerp(nightAz, dawnAz, (run - nk) / Math.max(1, sr + 1440 - nk));
  if (m >= nd && m < sr) {
    const f = (m - nd) / Math.max(1, sr - nd);
    return { canon: (SKY_NIGHT + f * (SKY_DAWN + 1440 - SKY_NIGHT)) % 1440, az };
  }
  // The hold: full night, the moon still travelling.
  return { canon: SKY_NIGHT, az };
}
