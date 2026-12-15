import { esc } from './folioWindow';

/**
 * ONE LIST TOOLBAR (crime-flow F2, the user 12-01: "there is no way to order it, it's just a
 * long ugly list") - the search box, the filter pills and the sort pills the Deeds book drew
 * on its own, shared by the book, the talk's "Deeds you know" and Before You. Rendering and
 * state only: every caller keeps its own rows, its own data-act handling and its own rules
 * of what a pill or a sort means. The markup is the book's (dw-search, dw-filters,
 * dw-filter, dw-fn, dw-sorts, dw-sortl), so the look is one look everywhere; the bar's
 * own width decides (folio.css "crime-flow F: lists", container queries, never @media).
 */

/** One pill: its key (the data attribute's value), its words, a count, its hover. */
export interface ToolChip {
  key: string;
  label: string;
  n?: number;
  title?: string;
}

/** A row of pills: `act` the data-act they send, `attr` the data attribute that carries the
 *  key (data-filter, data-sort...), `on` the key lit. `lead` is drawn before the pills,
 *  `extra` after them (both already escaped: an (i), a quiet word). */
export interface ToolGroup {
  act: string;
  attr: string;
  items: ToolChip[];
  on: string;
  aria?: string;
  lead?: string;
  extra?: string;
}

export interface ToolSearch {
  value: string;
  placeholder: string;
  aria: string;
  /** after the input, already escaped (the book's (i)) */
  extra?: string;
}

/** One pill. A count is drawn only when given. */
export function chipHtml(act: string, attr: string, c: ToolChip, on: boolean): string {
  return (
    `<button type="button" class="dw-filter${on ? ' on' : ''}" data-act="${esc(act)}" data-${attr}="${esc(c.key)}" aria-pressed="${on}"` +
    `${c.title ? ` title="${esc(c.title)}"` : ''}>${esc(c.label)}` +
    `${c.n != null ? `<span class="dw-fn">${c.n}</span>` : ''}</button>`
  );
}

/** The filter pills. */
export function pillsHtml(g: ToolGroup): string {
  return `<div class="dw-filters" role="group" aria-label="${esc(g.aria ?? 'Show')}">${g.lead ?? ''}` +
    g.items.map((c) => chipHtml(g.act, g.attr, c, c.key === g.on)).join('') + `${g.extra ?? ''}</div>`;
}

/** The sort pills, after a quiet "Sort". */
export function sortsHtml(g: ToolGroup): string {
  return `<div class="dw-filters dw-sorts" role="group" aria-label="${esc(g.aria ?? 'Sort')}">` +
    `<span class="dw-sortl">${g.lead ?? 'Sort'}</span>` +
    g.items.map((c) => chipHtml(g.act, g.attr, c, c.key === g.on)).join('') + `${g.extra ?? ''}</div>`;
}

/** The search box (type=search: its own clear button). */
export function searchHtml(s: ToolSearch): string {
  return '<label class="dw-search">' +
    `<input type="search" class="fo-input" value="${esc(s.value)}" placeholder="${esc(s.placeholder)}" aria-label="${esc(s.aria)}" spellcheck="false" autocomplete="off" />` +
    `${s.extra ?? ''}</label>`;
}

/** The whole bar, for a caller that has no layout of its own between the parts. */
export function toolbarHtml(o: { search?: ToolSearch; pills?: ToolGroup; sorts?: ToolGroup; cls?: string }): string {
  return `<div class="lt-bar${o.cls ? ` ${o.cls}` : ''}">` +
    (o.search ? searchHtml(o.search) : '') +
    (o.pills ? pillsHtml(o.pills) : '') +
    (o.sorts ? sortsHtml(o.sorts) : '') + '</div>';
}

/** Every word of the query is somewhere in the haystack (lower-cased by the caller). */
export function queryMatches(hay: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return q.split(/\s+/).every((w) => hay.includes(w));
}

/** A repaint under the typing: the search keeps its focus and its caret. */
export function keepTyping(root: HTMLElement, sel: string, repaint: () => void): void {
  const input = root.querySelector<HTMLInputElement>(sel);
  const focused = !!input && document.activeElement === input;
  const caret = focused && input ? input.selectionStart : null;
  repaint();
  if (!focused) return;
  const again = root.querySelector<HTMLInputElement>(sel);
  if (!again) return;
  again.focus({ preventScroll: true });
  try {
    if (caret != null) again.setSelectionRange(caret, caret);
  } catch {
    /* an input that refuses a range */
  }
}

/** A list's query, pill and sort. The sort may be remembered per viewer (`store`, a
 *  localStorage key; never needed: a blocked storage leaves the default). */
export class ListToolbarState<P extends string, S extends string> {
  query = '';
  pill: P;
  sort: S;

  constructor(pill: P, sort: S, private readonly sorts: readonly S[] = [], private readonly store = '') {
    this.pill = pill;
    this.sort = sort;
    if (!store) return;
    try {
      const s = window.localStorage.getItem(store) as S | null;
      if (s && sorts.includes(s)) this.sort = s;
    } catch {
      /* storage unavailable: the default sort stands */
    }
  }

  setSort(s: string | undefined): boolean {
    const k = this.sorts.find((x) => x === s);
    if (!k || k === this.sort) return false;
    this.sort = k;
    if (this.store) {
      try {
        window.localStorage.setItem(this.store, k);
      } catch {
        /* storage unavailable: the sort lasts this open only */
      }
    }
    return true;
  }

  matches(hay: string): boolean {
    return queryMatches(hay, this.query);
  }
}

/** True when a person label is an unnamed placeholder ("A girl", "An old man", "the guard", "someone"). */
export function isAnonDescriptor(name: string): boolean {
  const t = (name ?? '').trim();
  if (!t || t.toLowerCase() === 'someone') return true;
  return /^(A|An) [a-z]/.test(t) || /^the\s+[a-z]/i.test(t);
}

/** True when a row represents a person the player can actually name. */
export function isNamedPerson(name: string, named?: boolean): boolean {
  return named !== false && !isAnonDescriptor(name);
}

/** Sort a shallow copy A–Z by a caller-supplied label (case-insensitive, stable). */
export function sortByLabel<T>(items: readonly T[], labelOf: (x: T) => string): T[] {
  return [...items].sort((a, b) =>
    labelOf(a).localeCompare(labelOf(b), undefined, { sensitivity: 'base' }),
  );
}
