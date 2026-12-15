/**
 * The trait pickers' shared law and layout — used by The Soul (character,
 * marks of fate, buried truths) and The Body (marks of birth). The law is the
 * old six-step wizard's picker, exactly:
 *   - choosing a trait of an opposed group clears its opposites;
 *   - at the limit a NEW pick is refused ("only N may be chosen here — unpick
 *     one first."); a swap inside a group still goes through, because the
 *     opposite is cleared before the count is taken;
 *   - a second press on a pick unpicks it.
 */
import { el } from '../dom';
import type { WizardOptions } from '../../../net/WorldsAPI';
import { capsule } from './widgets';

export type Catalogue = WizardOptions['traits'];

/** The refusal at a pick limit (the old picker's words). */
export const limitMsg = (limit: number): string => `only ${limit} may be chosen here — unpick one first.`;

/** A capsule whose options fit half the right page sits two to a line; a
 *  longer group spans the page (the approved mockup's measure). */
const HALF_CHARS = 22;

/**
 * Toggle `t` in `list`. `group` is the opposed group it sits in (null for an
 * independent mark). Returns the new list, or null when the pick is refused
 * at the limit.
 */
export function togglePick(
  list: readonly string[],
  t: string,
  group: readonly string[] | null,
  limit: number,
): string[] | null {
  const picked = new Set(list);
  if (picked.has(t)) {
    picked.delete(t);
  } else {
    if (group) for (const sib of group) picked.delete(sib);
    if (picked.size >= limit) return null;
    picked.add(t);
  }
  return [...picked];
}

/** The opposed group a trait belongs to in a catalogue, or null. */
export function groupOf(cat: Catalogue, t: string): string[] | null {
  return cat.groups.find((g) => g.includes(t)) ?? null;
}

/** Capsules for a catalogue's opposed groups. `halvesFirst` (the Soul's many
 *  pairs) packs the half-width capsules two to a line before the groups too
 *  long for half a page; otherwise the catalogue's order stands (the Marks of
 *  Birth: the looks group spans, then Strong | Frail). */
export function groupCapsules(opts: {
  groups: string[][];
  picked: readonly string[];
  limit: number;
  key: string;
  onToggle: (t: string) => void;
  onHover?: (t: string | null) => void;
  halvesFirst?: boolean;
}): HTMLDivElement {
  const halves = opts.groups.filter((g) => g.join('').length <= HALF_CHARS);
  const spans = opts.groups.filter((g) => g.join('').length > HALF_CHARS);
  const caps = el('div', 'bk-caps');
  for (const g of opts.halvesFirst ? [...halves, ...spans] : opts.groups) {
    caps.append(
      capsule({
        options: g,
        picked: opts.picked,
        limit: opts.limit,
        key: opts.key,
        span: spans.includes(g),
        onToggle: opts.onToggle,
        onHover: opts.onHover,
      }),
    );
  }
  return caps;
}

/** "four", "two"… for the notes (a number past six stays a numeral). */
export const inWords = (n: number): string =>
  ['no', 'one', 'two', 'three', 'four', 'five', 'six'][n] ?? String(n);
