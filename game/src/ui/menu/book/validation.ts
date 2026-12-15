/**
 * The wizard's refusal WORDS, in one place, so every page says exactly what
 * the old six-step validateStep said (design_language.md 3.1). A page's
 * `issues()` builds its PageIssues from these; the shell prints the footer.
 *
 *   inline : 'a world must bear a name' · 'your sovereign needs a name' ·
 *            'the capital needs a name'
 *   footer : 'The page wants more ink — see the marked fields.'
 *            'These ages cannot stand: Child 1, Sister 2 — see the marked rows.'
 *            'These looks cannot stand: Nose, Jaw — see the marked rows.'
 */
import type { NewWorldRequest, WizardOptions } from '../../../net/WorldsAPI';
import { type KinField, fieldLabel, kinAgeIssues, syncKinArrays } from '../kinAges';
import { lookCtx, lookIssues } from '../appearance';
import type { PageIssue } from './types';

type Player = NewWorldRequest['player'];

/** The footer when a required field is empty. */
export const MORE_INK = 'The page wants more ink — see the marked fields.';

/** The inline words under an empty required field. */
export const NEEDS_NAME = {
  world: 'a world must bear a name',
  first: 'your sovereign needs a name',
  capital: 'the capital needs a name',
} as const;

/** The footer naming the kin-age rows that cannot stand. */
export function kinAgesFooter(names: string[]): string {
  return `These ages cannot stand: ${names.join(', ')} — see the marked rows.`;
}

/** The footer naming the appearance rows that cannot stand. */
export function looksFooter(labels: string[]): string {
  return `These looks cannot stand: ${labels.join(', ')} — see the marked rows.`;
}

/**
 * The kin-age law as PageIssues (plans/kin-ages.md C5: named in the footer,
 * never silently cleared). `step` is the kinAges.ts owner ('ruler' = the
 * consort's and the household's ages, 'house' = the family's). `keep`
 * narrows it to the issues one page shows (e.g. only those flagging
 * 'spouse'); the footer then names every row those issues flag, exactly as
 * the old kinGate did.
 */
export function kinPageIssues(
  p: Player,
  step: 'ruler' | 'house',
  keep?: (f: KinField) => boolean,
): PageIssue[] {
  syncKinArrays(p);
  const bad = kinAgeIssues(p).filter((x) => x.step === step && (!keep || x.flag.some(keep)));
  if (bad.length === 0) return [];
  const footer = kinAgesFooter([...new Set(bad.flatMap((x) => x.flag).map(fieldLabel))]);
  return bad.map((x) => ({ message: x.message, fieldId: x.flag[0], footer }));
}

/** The appearance law as PageIssues: a pick a later change made illegal is
 *  red on its row and named here — never silently cleared. */
export function looksPageIssues(p: Player, o: WizardOptions): PageIssue[] {
  const c = lookCtx(p, o);
  const bad = lookIssues(c);
  if (bad.length === 0) return [];
  const labelOf = (k: string): string => c.axes.find((a) => a.key === k)?.label ?? k;
  const footer = looksFooter([...new Set(bad.map((x) => labelOf(x.field)))]);
  return bad.map((x) => ({ message: x.message, fieldId: x.field, footer }));
}
