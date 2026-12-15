/**
 * The kin pages' own widgets (owner A: Consort · Household · Family · Kin),
 * built on the shared vocabulary in widgets.ts and on kinAges.ts — the one
 * client mirror of the forge's kin law. Nothing here decides a rule: every
 * window, refusal and note is read off kinAges.ts (ageEnabled, parentEnabled,
 * childWindow, kinAgeIssues, effectiveChildParents).
 *
 *  - windowOf / eachMay — "each may be 5–34": the ages a NEW soul of a kind
 *    could take, by the real rules.
 *  - byButton — the "by Consort ▾" control on a child's row and its popover
 *    (Fate · Consort · Wife 2.. · Concubine 1.. · Lover; refused ones dashed
 *    with the reason on hover).
 *  - byNote — the note under a child's age: "her window 0–15", "fate, fitted
 *    to her children", "joins Child 2's mother, Wife 2".
 *  - highlight — hovering a row lights its figure in the tree, and back.
 */
import { el } from '../dom';
import type { NewWorldRequest } from '../../../net/WorldsAPI';
import {
  type ChildParent,
  type KinAgeField,
  ageEnabled,
  childParentLabel,
  childParentOptions,
  childWindow,
  effectiveChildParents,
  getAge,
  getChildParent,
  kinAgeIssues,
  parentEnabled,
  rangeOf,
  setChildParent,
  syncKinArrays,
} from '../kinAges';
import type { PageCtx } from './types';
import { BATON_SVG } from './genogram';
import { button, icon, onClick, pills, placeBeside, tag } from './widgets';

type Player = NewWorldRequest['player'];
export type KinKind = 'brother' | 'sister' | 'child' | 'wife' | 'concubine';

/**
 * A Forge Your Own family in the Kin's own words — "father dead · mother
 * lives · 2 brothers · a twin sister · 3 children". ONE source for the Kin
 * page's ledger line ("Set down so far") and the Seal's House "Kin:" line,
 * so the two can never again disagree (the Seal once printed a dead father
 * by leaving him out). The household's concubines are not kin here: the
 * Ruler's block prints them (the legacy family_custom.concubines is never
 * read by the forge when the draft carries a household, as the book's does).
 */
export function kinLedgerText(fc: Player['family_custom']): string {
  const bits = [fc.father ? 'father lives' : 'father dead', fc.mother ? 'mother lives' : 'mother dead'];
  if (fc.brothers) bits.push(`${fc.brothers} brother${fc.brothers > 1 ? 's' : ''}`);
  if (fc.sisters) bits.push(`${fc.sisters} sister${fc.sisters > 1 ? 's' : ''}`);
  if (fc.twin === 'brother' || fc.twin === 'sister') bits.push(`a twin ${fc.twin}`);
  if (fc.children) bits.push(`${fc.children} child${fc.children > 1 ? 'ren' : ''}`);
  return bits.join(' · ');
}

/** What each family shape means, for the gloss and the Kin's plate (UI text). */
export const PRESET_MEANS: Record<string, [string, string, string]> = {
  random: ['As the dice fall', 'As the dice fall', 'As the dice fall'],
  both_parents_alive: ['Both living', 'Possible', 'As fate rolls them'],
  orphan: ['Both dead', 'None living', 'As fate rolls them'],
  widowed_with_heir: ['As fate deals them', 'As fate deals them', 'At least one survives — and your consort is gone'],
  large_family: ['Both living', 'Several', 'A bustling nursery'],
  custom: ['Chosen on the next page', 'Chosen on the next page', 'Chosen on the next page'],
};

/**
 * What each family shape means, for the gloss and the Kin's plate (UI text),
 * adjusted for marital status.
 *
 * For an unwed lord every preset but Forge Your Own says there are none
 * ('None yet'), matching backend/db/population_engine.py:
 * `if marital_status == "single" and not is_custom: num_children = 0`.
 */
export function presetMeans(preset: string, maritalStatus?: string): [string, string, string] {
  const base = PRESET_MEANS[preset] ?? ['As fate deals them', 'As fate deals them', 'As fate deals them'];
  // The forge gives an unwed lord no children on ANY preset but Forge Your Own.
  if (maritalStatus === 'single' && preset !== 'custom') return [base[0], base[1], 'None yet'];
  return base;
}

// ---- windows -------------------------------------------------------------------

/** The lowest and highest age a NEW soul of `kind` could take on this draft,
 *  by the real rules (kinAges.ageEnabled), or null when none can. */
export function windowOf(p: Player, kind: KinKind): [number, number] | null {
  const q = structuredClone(p);
  const fc = q.family_custom;
  const hh = q.household;
  let f: KinAgeField;
  if (kind === 'brother') f = `brother:${fc.brothers++}`;
  else if (kind === 'sister') f = `sister:${fc.sisters++}`;
  else if (kind === 'child') f = `child:${fc.children++}`;
  else if (kind === 'wife') f = `wife:${hh.extra_wives++}`;
  else f = `concubine:${hh.concubines++}`;
  syncKinArrays(q);
  const [lo, hi] = rangeOf(f);
  let a: number | null = null;
  let b: number | null = null;
  for (let v = lo; v <= hi; v++) {
    if (!ageEnabled(q, f, v)) continue;
    if (a == null) a = v;
    b = v;
  }
  return a == null || b == null ? null : [a, b];
}

/** The lead note under a count: "each may be 5–34". */
export function eachMay(p: Player, kind: KinKind, n: number): string {
  if (!n) return 'none yet — raise the count';
  const w = windowOf(p, kind);
  return w ? `each may be ${w[0]}–${w[1]}` : 'no age fits';
}

// ---- who bore each child ------------------------------------------------------------

/** The age a named parent's window reads: her chosen age, null = fate (the
 *  consort's too, since 2026-09-30 — kinAges E2). */
function womanAge(p: Player, w: Exclude<ChildParent, null | 'lover'>): number | null {
  if (w === 'spouse') return p.spouse?.age ?? null;
  const [kind, k] = w.split(':');
  return getAge(p, `${kind === 'wife' ? 'wife' : 'concubine'}:${Number(k) - 1}` as KinAgeField);
}

/** Why child `i` may not be named `w`'s — the first rule that would name its
 *  "by" field — or null. */
export function parentRefusal(p: Player, i: number, w: ChildParent): string | null {
  const q = structuredClone(p);
  setChildParent(q, i, w);
  return kinAgeIssues(q).find((x) => x.fields.includes(`by:${i}`))?.message ?? null;
}

/** The kin law's first words on child `i`'s "by" field, if it is flagged. */
export function byFlag(p: Player, i: number): string | null {
  return kinAgeIssues(p).find((x) => x.flag.includes(`by:${i}`))?.message ?? null;
}

/** The note under a child's age (null for none). */
export function byNote(p: Player, i: number): string | null {
  const w = getChildParent(p, i);
  if (w === 'lover') return null;
  const offered = childParentOptions(p);
  if (w == null) {
    const eff = effectiveChildParents(p)[i];
    if (eff != null && eff !== 'lover' && offered.includes(eff)) {
      const j = (p.family_custom as { child_parents?: ChildParent[] }).child_parents?.findIndex(
        (x, jj) => jj !== i && x === eff && getAge(p, `child:${jj}`) === getAge(p, `child:${i}`),
      ) ?? -1;
      return j >= 0 ? `joins Child ${j + 1}’s mother, ${childParentLabel(p, eff)}` : null;
    }
    return null;
  }
  if (!offered.includes(w)) return null; // a stale pick: the flag speaks for it
  const A = womanAge(p, w);
  const female = p.gender === 'Female';
  if (A == null) return female ? null : 'fate, fitted to her children';
  const [lo, hi] = childWindow(p.age, p.gender, A);
  if (lo > hi) return female ? 'no age fits him' : 'no age fits her';
  return `${female ? 'his' : 'her'} window ${lo}–${hi}`;
}

/** The "bastard" tag on the lover's child's row. */
export function bastardTag(): HTMLSpanElement {
  const t = tag('', { tip: 'Born of the lord and a lover, out of wedlock — a bastard' });
  t.insertAdjacentHTML('beforeend', BATON_SVG);
  t.append('bastard');
  return t;
}

const BY_FOOT = 'Only the women of your household appear. Dashed ones are refused — hover one to read why.';

/** The "by ▾" control on child `i`'s row; a click opens its popover. */
export function byButton(ctx: PageCtx, i: number): HTMLButtonElement {
  const p = ctx.draft.player;
  const cur = getChildParent(p, i);
  const stale = cur != null && !childParentOptions(p).includes(cur);
  const flagged = byFlag(p, i);
  const b = button(
    `bk-bybtn${cur != null && !stale ? ' bk-named' : ''}${flagged ? ' bk-bad' : ''}`,
    `by:${i}`,
  );
  b.setAttribute('aria-haspopup', 'true');
  b.setAttribute('aria-expanded', 'false');
  b.setAttribute('aria-label', `Who Child ${i + 1} is by: ${cur == null ? 'fate' : childParentLabel(p, cur)}`);
  b.append(
    el('span', 'bk-lead', 'by'),
    el('span', `bk-bv${cur == null ? ' bk-fatev' : ''}`, cur == null ? 'fate' : childParentLabel(p, cur)),
    icon('chev-d'),
  );
  if (flagged) b.dataset.tip = flagged;
  onClick(b, () => toggleByPop(ctx, i, b));
  return b;
}

/** Open (or close, when it is already open) child `i`'s "by" popover. */
function toggleByPop(ctx: PageCtx, i: number, anchor: HTMLButtonElement): void {
  const root = anchor.closest('.bk-root');
  if (!root) return;
  const open = root.querySelector<HTMLElement>('.bk-bypop');
  if (open) {
    const same = open.dataset.child === String(i);
    open.remove();
    root.querySelectorAll('.bk-bybtn.bk-open').forEach((x) => {
      x.classList.remove('bk-open');
      x.setAttribute('aria-expanded', 'false');
    });
    if (same) return;
  }
  const p = ctx.draft.player;
  const cur = getChildParent(p, i);
  const pop = el('div', 'bk-pop bk-bypop');
  pop.dataset.child = String(i);
  pop.setAttribute('role', 'group');
  pop.setAttribute('aria-label', `Who Child ${i + 1} is by`);
  const top = el('div', 'bk-rtop');
  top.append(el('span', undefined, `Child ${i + 1} is by…`));
  const close = (): void => {
    pop.remove();
    anchor.classList.remove('bk-open');
    anchor.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', outside, true);
  };
  const row = pills<string>({
    key: `bypop:${i}`,
    small: true,
    ariaLabel: `Who Child ${i + 1} is by`,
    value: cur ?? 'fate',
    items: childParentOptions(p).map((w) => {
      const ok = w === cur || parentEnabled(p, i, w);
      return {
        value: w ?? 'fate',
        label: childParentLabel(p, w),
        disabled: !ok,
        tip: ok ? undefined : parentRefusal(p, i, w) ?? 'Not possible.',
      };
    }),
    onPick: (v) => {
      const w = (v === 'fate' ? null : v) as ChildParent;
      close();
      setChildParent(p, i, w);
      anchor.focus({ preventScroll: true }); // focus comes home to this child's "by"
      if (w === 'lover') ctx.say(`Child ${i + 1}’s age is left to fate — a lover’s child has none to pick.`, 'ok');
      else ctx.say(null);
      ctx.redraw();
    },
  });
  row.querySelector('[data-bk-key$=":fate"]')?.prepend(icon('die'));
  pop.append(top, row, el('div', 'bk-rfoot', BY_FOOT));
  pop.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    close();
    anchor.focus({ preventScroll: true });
  });
  function outside(e: MouseEvent): void {
    if (!pop.isConnected) {
      document.removeEventListener('mousedown', outside, true);
      return;
    }
    const t = e.target as Node;
    if (pop.contains(t) || anchor.contains(t)) return;
    close();
  }
  document.addEventListener('mousedown', outside, true);
  root.append(pop);
  placeBeside(pop, anchor, 4);
  anchor.classList.add('bk-open');
  anchor.setAttribute('aria-expanded', 'true');
  pop.querySelector<HTMLElement>('[aria-checked="true"]')?.focus({ preventScroll: true });
}

// ---- the hover highlight (a row and its figure) --------------------------------------

/**
 * Light every `[data-hl=k]` in the book (a row and its figure); `mom:<w>`
 * also lights the rows of that woman's children, and a child's row lights
 * its mother's figure. Null clears.
 */
export function highlight(root: Element | null, k: string | null): void {
  if (!root) return;
  root.querySelectorAll('.bk-hl').forEach((x) => x.classList.remove('bk-hl'));
  if (!k) return;
  const light = (sel: string): void => root.querySelectorAll(sel).forEach((x) => x.classList.add('bk-hl'));
  light(`[data-hl="${CSS.escape(k)}"]`);
  if (k.startsWith('mom:')) {
    root.querySelectorAll<HTMLElement>(`[data-mom="${CSS.escape(k.slice(4))}"]`).forEach((r) => {
      r.classList.add('bk-hl');
      if (r.dataset.hl) light(`[data-hl="${CSS.escape(r.dataset.hl)}"]`);
    });
  } else if (k.startsWith('child:')) {
    const r = root.querySelector<HTMLElement>(`.bk-row[data-hl="${CSS.escape(k)}"]`);
    if (r?.dataset.mom) light(`[data-hl="mom:${CSS.escape(r.dataset.mom)}"]`);
  }
}

/** Wire the highlight on a container: hover or focus inside it lights the
 *  nearest `[data-hl]`, leaving clears it. */
export function wireHighlight(box: HTMLElement): void {
  const at = (t: EventTarget | null): string | null =>
    (t as Element | null)?.closest?.('[data-hl]')?.getAttribute('data-hl') ?? null;
  box.addEventListener('mouseover', (e) => highlight(box.closest('.bk-root'), at(e.target)));
  box.addEventListener('mouseleave', () => highlight(box.closest('.bk-root'), null));
  box.addEventListener('focusin', (e) => highlight(box.closest('.bk-root'), at(e.target)));
}
