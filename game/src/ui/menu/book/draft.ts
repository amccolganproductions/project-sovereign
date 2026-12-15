/**
 * Small readings of the draft that more than one page needs — the faith's
 * household law, the lord's title, the house's name. Pure functions of the
 * draft and the options; no page state lives here.
 */
import type { NewWorldRequest, WizardOptions } from '../../../net/WorldsAPI';
import { syncKinArrays } from '../kinAges';

type Draft = NewWorldRequest;
type Religion = WizardOptions['religions'][number];

export const pickOne = <T>(arr: readonly T[]): T => arr[Math.floor(Math.random() * arr.length)];

/** The lord's OWN faith (doctrine gates on the soul's religion_id, never the
 *  realm's). */
export function faithOf(d: Draft, o: WizardOptions): Religion | undefined {
  return o.religions.find((r) => r.id === d.player.religion_id);
}

/** How many FURTHER wives the faith allows (the old Ruler step's rule). */
export function wivesMax(f: Religion | undefined): number {
  return f?.marriage_type === 'polygyny_unlimited' ? 7 : f?.marriage_type === 'polygyny_4' ? 3 : 0;
}

export function concubineCap(f: Religion | undefined): number {
  return f?.concubine_cap ?? 0;
}

/** Does the lord's faith keep more than one hearth (further wives or
 *  concubines)? The Household page shows only when it does. */
export function householdOpen(d: Draft, o: WizardOptions): boolean {
  const f = faithOf(d, o);
  return wivesMax(f) > 0 || concubineCap(f) > 0;
}

/**
 * The household the faith and the marriage allow — the old Ruler step did
 * this AT RENDER, every time it drew: no marriage (or a faith with one wife)
 * means no further wives, and the counts are cut to the faith's caps. The
 * book runs it on every redraw and before the forge, so what the pages show
 * is what the forge is sent. It trims COUNTS (and so their age lists, C4);
 * it never clears an age the reader chose — those stay, red if stale.
 */
export function clampHousehold(d: Draft, o: WizardOptions): void {
  const p = d.player;
  const f = faithOf(d, o);
  const hh = p.household;
  const wm = wivesMax(f);
  if (p.marital_status !== 'married' || wm === 0) hh.extra_wives = 0;
  else hh.extra_wives = Math.min(hh.extra_wives, wm);
  hh.concubines = Math.min(hh.concubines, concubineCap(f));
  syncKinArrays(p);
}

/** "Count" / "Countess" … for the lord's gender. */
export function titleOf(d: Draft, o: WizardOptions): string {
  const t = o.ruler_tiers.find((x) => x.id === d.player.ruler_tier);
  if (!t) return d.player.ruler_tier;
  return d.player.gender === 'Female' ? t.female_title : t.male_title;
}

/** The house's name as the forge will read it: the dynasty, else the
 *  capital's name. */
export function houseName(d: Draft): string {
  return d.player.dynasty.trim() || d.player.capital_name.trim() || 'the capital';
}
