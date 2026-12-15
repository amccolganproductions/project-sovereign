import type { DeedRow, DeedStanding } from '../net/BackendAPI';
import { cap, esc, ico } from './folioWindow';
import { ordersOf, ridingWords, type OrderMark } from './orderByLetter';

/**
 * ONE DEED, ONE ROW (deeds book P2) - the line a deed is drawn by wherever
 * the lord meets it: the Deeds window, Before You (free and docked beside a
 * talk), a letter's Make known picker, Intrigue's secrets held. Shared the
 * way the case file is (caseFileView.ts): plain functions, every caller
 * adapting its own row to `DeedRowView` and keeping its own button attributes
 * (its data-act / data-id, its `on`), so no click or key path changes.
 *
 * Fixed order, no lead-in words: the KIND MARK (colour by family, height by
 * tier), the head ("doer verb object"), the short date, the HOW-I-KNOW STAMP,
 * the three STANDING marks. Only what the lord could know: every field is the
 * server's, never sorted or tinted from truth. A tale draws exactly as a true
 * deed does.
 */

/** Where a deed stands in law, as the server words it (deeds book P1.2):
 *  looked into / charged, each 0 not, 1 under way, 2 done; the end; and the
 *  court / doom phrase, the marks' hover words. */
export type { DeedStanding };

/** A deed row, normalised: what any caller adapts its own data to. */
export interface DeedRowView {
  id: string;
  kind: string;
  kindLabel: string;
  /** blood | coin | bed | word | crown | grace | life | realm; absent = a neutral mark */
  family?: string;
  /** 0 none, 1 petty, 2 grave, 3 capital */
  tier?: number;
  /** "doer verb object", third person ("You", "Someone") */
  head: string;
  /** short ("8 Jan"); '' = none */
  date: string;
  /** how he has it (KNOWS_DEED.via) */
  via?: string;
  belief?: string;
  standing?: DeedStanding | null;
  /** new to him */
  fresh?: boolean;
  /** with one soul in view: did / suffered / said of / knows */
  part?: string;
  /** hover words for the whole row (the caller's old title) */
  title?: string;
  /** ORDERS TRAVEL: his orders about it on the road to an officer (the server's `ridings`,
   *  else its single `riding`) */
  riding?: OrderMark | null;
  ridings?: OrderMark[];
}

/** The stamp a `via` draws: first hand solid, second hand outlined. Every
 *  value `deeds.learn` is given (backend/db/deeds.py), and the legacy ''. */
const STAMPS: Record<string, [word: string, first: boolean, hover: string]> = {
  did: ['Did', true, 'Your own deed.'],
  saw: ['Saw', true, 'You saw it yourself.'],
  // the head already says "Someone": the same stamp as the base
  saw_unknown: ['Saw', true, 'You saw it yourself, but not who did it.'],
  told: ['Told', false, 'Told to you.'],
  told_unknown: ['Told', false, 'Told to you, without who did it.'],
  letter: ['Read', false, 'A letter told you.'],
  moot: ['Moot', false, 'Read out at the moot.'],
  confessed: ['Owned', false, 'You heard it confessed.'],
  evidence: ['Signs', false, 'You found signs of it.'],
  pieced: ['Reckoned', false, 'You pieced it together.'],
  pieced_unknown: ['Reckoned', false, 'You have come to believe it.'],
  worldgen: ['Known', false, 'Long known.'],
};
const STAMP_FALLBACK: [string, boolean, string] = ['Heard', false, 'It came to you.'];

/** The how-I-know stamp: its word, its style ('first' solid, '' outlined,
 *  'doubt' dashed) and its hover words. null: nothing to say (no via, and no
 *  belief beyond certain). */
export function stampOf(
  via: string | undefined,
  belief?: string,
): { word: string; cls: '' | 'first' | 'doubt'; title: string } | null {
  if (!via && (!belief || belief === 'certain' || belief === 'believed')) return null;
  let [word, first, title] = via ? (STAMPS[via] ?? STAMP_FALLBACK) : STAMP_FALLBACK;
  if (word === 'Told' || !via) {
    // DEEDS BOOK P5: a telling ARRIVES 'heard', which now means only that he
    // has not yet made up his mind - still "Told", never "Hearsay".
    // crime-flow D1: the deed page's three marks name it Undecided; the hover says the same word
    if (belief === 'heard') title += ' Undecided: you have not judged whether to believe it.';
  }
  if (belief === 'disbelieved') return { word, cls: 'doubt', title: `${title} You do not believe it.` };
  if (belief === 'believed' && !first) title += ' You believe it.';
  return { word, cls: first ? 'first' : '', title };
}

const MARK_WORDS: [keyof Pick<DeedStanding, 'looked' | 'charged'>, string, string][] = [
  ['looked', 'Being looked into', 'Looked into'],
  ['charged', 'Charged, not yet heard', 'Charged and heard'],
];
const END_WORDS: Record<string, string> = { doomed: 'Doom spoken', cleared: 'Cleared', forgiven: 'Forgiven' };

/** Three small diamonds: looked into / charged / doomed. 0 is not drawn (its
 *  place kept), 1 outlined (under way), 2 filled (done); the third takes its
 *  end's tone. Nothing done = '' (no standing at all: no "Unpressed"). */
export function standingMarksHtml(s: DeedStanding | null | undefined): string {
  if (!s || (!s.looked && !s.charged && !s.end)) return '';
  const marks = MARK_WORDS.map(([k, run, done]) => {
    const v = s[k];
    return v ? `<i class="dr-pip${v === 2 ? ' on' : ''}" title="${esc(v === 2 ? done : run)}"></i>` : '<i class="dr-pip off"></i>';
  });
  marks.push(s.end
    ? `<i class="dr-pip on dr-end-${esc(s.end)}" title="${esc(END_WORDS[s.end] ?? cap(s.end))}"></i>`
    : '<i class="dr-pip off"></i>');
  return `<span class="dr-pips" title="${esc(s.label || '')}">${marks.join('')}</span>`;
}

/** A case's state as standing marks (the case file has its state, not the
 *  deed row's `standing`): the same rule as the server's (justice_api.standing),
 *  as far as a state alone can say it. The end is not in a state: never drawn. */
export function caseStanding(state: string, label: string, accused: boolean): DeedStanding | null {
  const s: DeedStanding = { looked: 0, charged: 0, end: '', label };
  if (state === 'inquiry') s.looked = 1;
  else if (state === 'accused' || state === 'bound_over' || state === 'scheduled') s.charged = 1;
  else if (state === 'tried' || (state === 'settled' && accused)) s.charged = 2;
  return s.looked || s.charged ? s : null;
}

/** A `/api/deeds` row as the shared row (the Deeds window, Before You's
 *  "Deeds you know"). Absent fields degrade: the server's text for the head,
 *  no marks, a neutral kind mark. The place goes in the hover words. */
export function fromDeedRow(r: DeedRow): DeedRowView {
  const head = cap(r.head || r.text || '');
  return {
    id: r.id, kind: r.kind, kindLabel: r.kind_label, family: r.family, tier: r.tier,
    head, date: r.date || '',
    via: r.via, belief: r.belief, standing: r.standing, part: r.part, riding: r.riding, ridings: r.ridings,
    title: [head, r.date, r.place ?? ''].filter(Boolean).join(' · '),
  };
}

const MONTH =/^(\d{1,2}) ([A-Z][a-z]{2})[a-z]*\b/;
/** "12 October" -> "12 Oct"; anything else as it is. */
export const shortDate = (d: string): string => (d ?? '').replace(MONTH, '$1 $2');

/** One deed's row. `attrs` the caller's own (data-act, data-id, title...);
 *  `cls` its own classes; `lead` / `tail` its own cells (a tick, a chosen
 *  quill, a state chip), already escaped. */
export function deedRowHtml(row: DeedRowView, opts: {
  selected?: boolean; compact?: boolean; hideDate?: boolean; attrs?: string;
  cls?: string; lead?: string; tail?: string;
  /** a row with nothing to open draws as a plain block (no click target; its tail may hold a button) */
  plain?: boolean;
  /** crime-flow F (user 12-01, "the lines are all truncated"): the head WRAPS - two lines and
   *  more, never an ellipsis - its mark and tracks kept beside its first line */
  wrap?: boolean;
} = {}): string {
  const fam = /^[a-z]+$/.test(row.family ?? '') ? row.family : '';
  const tier = Math.max(0, Math.min(3, Math.round(Number(row.tier ?? 0)) || 0));
  // no label sent: the kind worded ("plot_begun" -> "Plot begun"), never the raw identifier
  const kindWords = row.kindLabel || (row.kind ?? '').replace(/_+/g, ' ').trim();
  const markTitle = [cap(kindWords), row.part ? cap(row.part.replace(/_+/g, ' ')) : '', row.fresh ? 'New to you' : '']
    .filter(Boolean).join(' · ');
  const stamp = stampOf(row.via, row.belief);
  const date = opts.hideDate ? '' : shortDate(row.date);
  const cls = ['lw-row', 'dr-row', opts.cls ?? '', opts.selected ? 'on' : '', opts.compact ? 'dr-compact' : '', opts.wrap ? 'dr-wrap' : '']
    .filter(Boolean).join(' ');
  const title = row.title ?? row.head;
  const road = ordersOf(row.ridings, row.riding);
  const tag = opts.plain ? 'div' : 'button';
  return (
    `<${tag}${opts.plain ? '' : ' type="button"'} class="${cls}"${title ? ` title="${esc(title)}"` : ''}${opts.attrs ? ` ${opts.attrs}` : ''}>` +
    '<span class="dr-in">' +
    (opts.lead ?? '') +
    `<span class="dr-mark t${tier}${fam ? ` dr-f-${fam}` : ''}${row.fresh ? ' fresh' : ''}" title="${esc(markTitle)}"><i></i></span>` +
    `<span class="dr-head">${esc(row.head)}</span>` +
    // what varies in width (the seal while his orders ride, a court tag, a button) sits LEFT of
    // the three fixed tracks, so no row's date, stamp or standing is pushed off its column
    (road.length ? `<span class="dr-ride" title="${esc(road.map((m) => ridingWords(m.to_name, m.kind)).join('\n'))}">${ico('scroll')}</span>` : '') +
    (opts.tail ? `<span class="dr-tail">${opts.tail}</span>` : '') +
    (opts.hideDate ? '' : `<span class="dr-when">${esc(date)}</span>`) +
    (stamp ? `<span class="dr-stamp${stamp.cls ? ` ${stamp.cls}` : ''}" title="${esc(stamp.title)}">${esc(stamp.word)}</span>` : '<span class="dr-stamp none"></span>') +
    `<span class="dr-std">${standingMarksHtml(row.standing)}</span>` +
    `</span></${tag}>`
  );
}
