import type { WeatherCountyCell, WeatherMap, WeatherNow } from '../net/BackendAPI';

/**
 * THE CLIENT'S ONE SKY.
 *
 * The server decides the weather (backend/db/weather.py); the client used to
 * roll its own per node per day, so a county and the town inside it disagreed
 * and it could snow in July. This store is the only place the client keeps
 * weather: every payload that carries `weather` / `weather_map` is fed in by
 * BackendAPI (the HUD, the county / settlement / building loads, the travel
 * status poll, every tick and span step, the overworld load), and every
 * consumer — the particle rig, the atmosphere's grey, lying snow, the HUD sky
 * chip, later the map — reads it from here.
 *
 * Keyed by county id. Nothing in the store yet (an old server, or before the
 * first payload) reads as clear with no lying snow.
 *
 * `WorldStore.overworld` caches the overworld payload for the whole session,
 * so the map's weather must come from `map()` here (refreshed by every tick's
 * `weather_map`), never from the cached payload.
 */

/** Fired on `window` whenever anything in the store actually changed. */
export const SKY_CHANGE_EVENT = 'sovereign:skychange';

class WeatherStore {
  private cells = new Map<string, WeatherCountyCell>();
  private weatherMap: WeatherMap | null = null;
  private viewerCounty: string | null = null;
  private viewerNow: WeatherNow | null = null;

  /** One payload's `weather` (the county it names). `viewer`: it is the
   *  viewer's own county (HUD, tick, journey status, span step). */
  setNow(w: WeatherNow | null | undefined, viewer: boolean): void {
    if (!w || typeof w.sky !== 'string') return;
    let changed = false;
    if (w.county) {
      const cell: WeatherCountyCell = {
        sky: w.sky,
        storm: w.storm,
        strength: w.strength,
        cover: w.cover,
        fog: w.fog,
        lying: w.lying,
        temp: w.temp,
      };
      const old = this.cells.get(w.county);
      if (!old || !sameCell(old, cell)) {
        this.cells.set(w.county, cell);
        changed = true;
      }
    }
    if (viewer) {
      if (this.viewerCounty !== w.county) changed = true;
      this.viewerCounty = w.county;
      if (!this.viewerNow || !sameCell(this.viewerNow as unknown as WeatherCountyCell, w as unknown as WeatherCountyCell)) changed = true;
      this.viewerNow = w;
    }
    if (changed) emit();
  }

  /** The whole map (overworld load, every tick). Replaces the per-county cells it names. */
  setMap(m: WeatherMap | null | undefined): void {
    if (!m || !m.counties) return;
    let changed = !this.weatherMap || this.weatherMap.minute !== m.minute;
    for (const [id, cell] of Object.entries(m.counties)) {
      const old = this.cells.get(id);
      if (!old || !sameCell(old, cell)) {
        this.cells.set(id, { ...old, ...cell });
        changed = true;
      }
    }
    this.weatherMap = m;
    // A map can re-price the viewer's own county before the next HUD does.
    if (this.viewerNow?.county && m.counties[this.viewerNow.county]) {
      this.viewerNow = { ...this.viewerNow, ...m.counties[this.viewerNow.county] };
    }
    if (changed) emit();
  }

  /** A county's weather, or null (nothing known: draw clear). */
  forCounty(id: string | null | undefined): WeatherCountyCell | null {
    return id ? (this.cells.get(id) ?? null) : null;
  }

  /** The viewer's own county id (last HUD / tick / status payload). */
  viewerCountyId(): string | null {
    return this.viewerCounty;
  }

  /** The viewer's weather, or null. */
  viewer(): WeatherCountyCell | null {
    return this.viewerNow ? (this.viewerNow as unknown as WeatherCountyCell) : this.forCounty(this.viewerCounty);
  }

  map(): WeatherMap | null {
    return this.weatherMap;
  }

  /** Every county the store knows (the weather field reads them all). */
  allCells(): ReadonlyMap<string, WeatherCountyCell> {
    return this.cells;
  }

  /** The prevailing wind as a unit vector in map units (x east, y = world z). */
  wind(): [number, number] {
    const w = this.viewerNow?.wind ?? this.weatherMap?.wind;
    if (w && Number.isFinite(w[0]) && Number.isFinite(w[1]) && (w[0] !== 0 || w[1] !== 0)) {
      const m = Math.hypot(w[0], w[1]);
      return [w[0] / m, w[1] / m];
    }
    return [1, 0];
  }
}

function sameCell(a: WeatherCountyCell, b: WeatherCountyCell): boolean {
  const ta = typeof a.temp === 'number' && Number.isFinite(a.temp) ? Math.round(a.temp) : null;
  const tb = typeof b.temp === 'number' && Number.isFinite(b.temp) ? Math.round(b.temp) : null;
  return (
    a.sky === b.sky &&
    a.strength === b.strength &&
    a.cover === b.cover &&
    a.fog === b.fog &&
    a.lying === b.lying &&
    ta === tb &&
    (a.storm ?? false) === (b.storm ?? false)
  );
}

function emit(): void {
  try {
    window.dispatchEvent(new CustomEvent(SKY_CHANGE_EVENT));
  } catch {
    /* no window (headless tooling) */
  }
}

export const weatherStore = new WeatherStore();
