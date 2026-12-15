import { householdNight } from '../core/sun';

/**
 * The attendant's straw pallet is STOWED by day — a tidy tied roll, not a
 * bed across the floor — and laid out for the night. Purely what the eye
 * sees: the AssetPoint never leaves the graph, so nothing can be lost (the
 * boot reconciler re-lays whatever a bed reshuffle strands), and the night
 * rest station still finds it. Hour unknown (a cold first paint): assume
 * day — most entries are — and the next visit draws it truly.
 *
 * WHICH night: with a date (`dateKey`, as core/timeBus worldDateKey gives it
 * — null is "unknown", read as 1 March) it is the HOUSEHOLD's night of that
 * season (core/sun householdNight: abed ~20:00 and up at 07:00 in midwinter,
 * abed 22:00 and up at 05:00 in midsummer), at `minute` when given, else at
 * the top of `hour`. With no date at all it is the valet's old fixed duty
 * hours (6–21) — the forced poles a hand-set mat uses (13 = stowed, 2 = laid)
 * read the same either way, and the unit spec pins that path.
 *
 * Pure (no Babylon, no DOM) so the unit specs exercise it directly —
 * the position-model pattern cornerSpot set.
 */
export function palletPropName(
  assetName: string,
  hour: number | null,
  dateKey?: string | null,
  minute?: number | null,
): string {
  if (!/straw pallet/i.test(assetName)) return assetName;
  const h = hour ?? 12;
  const night =
    dateKey === undefined || hour === null
      ? !(h >= 6 && h < 21)
      : householdNight(dateKey, minute ?? h * 60);
  return night ? assetName : `${assetName} (rolled)`;
}
