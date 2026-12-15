import { Color3 } from '@babylonjs/core';

/**
 * Station colours — the cloth a soul is dressed in, as against the mood that
 * lights its rim. Two channels, deliberately different KINDS of colour so one
 * can never be mistaken for the other:
 *
 *   station  the garment itself; muted, earthy, DYED. Identity — it barely
 *            changes in a lifetime.
 *   mood     the rim and the aura; saturated and bright. Feeling — it changes
 *            every turn (see mood.ts).
 *
 * The ramp follows the dye, which is how rank actually read in cloth: the
 * poorer you are the nearer you wear undyed wool, and the richer you are the
 * deeper and costlier the dye. Pale drab → russet → green → steel → blue →
 * imperial purple, and nothing in it competes with a mood hue.
 *
 * The vocabulary is the server's, not ours: `db/outfit_store.station_kind()`
 * resolves it (station_of plus a ruler tier) and every payload that carries a
 * figure carries the resolved word beside it. The same resolver dresses
 * portraits, so a soul's cloak and their painted clothes cannot disagree.
 */

const STATION_HEX: Record<string, string> = {
  // Bound service — undyed, the cheapest cloth there is.
  servant: '#A9A192',
  // Those who work the land and the trades — russet and homespun.
  commoner: '#9A8266',
  // Trade and coin; green was a merchant's dye.
  merchant: '#6E8A6B',
  // The church — bone and unbleached linen.
  clergy: '#D0C9B6',
  // Civil household office — livery, neither rags nor ermine.
  officer: '#B0985F',
  // Men who bear arms as their office — mail, not dye.
  martial: '#7E8B99',
  // Blood, and the costly dyes it buys.
  noble: '#5B6E9E',
  // The crown — imperial purple, the dearest dye of all.
  ruler: '#7C5E96',
};

/** Unranked cloth: what a soul wears when we cannot read their station. */
export const PLAIN_CLOTH = '#918A7C';

const cache = new Map<string, Color3>();

const of = (hex: string): Color3 => {
  let c = cache.get(hex);
  if (!c) {
    c = Color3.FromHexString(hex);
    cache.set(hex, c);
  }
  return c;
};

/**
 * Cloth colour for a resolved station word. Anything unrecognised falls back
 * to plain undyed cloth rather than inventing a rank — a station we cannot
 * read is not the same as a station of nothing.
 */
export function stationColour(station?: string | null): Color3 {
  if (!station) return of(PLAIN_CLOTH);
  return of(STATION_HEX[station.toLowerCase()] ?? PLAIN_CLOTH);
}

/** Every station the palette knows, poorest first — the look-dev sheet's order. */
export const STATION_ORDER = [
  'servant', 'commoner', 'merchant', 'clergy', 'officer', 'martial', 'noble', 'ruler',
] as const;
