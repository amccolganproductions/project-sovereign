/**
 * THE BOOK'S ONE WIDGET VOCABULARY (lifted from plans/wizard-book/mockup-book.html).
 *
 * Every right page is built from these and nothing else, so every page reads
 * alike: a SECTION (label line + hairline, its control, the note under its own
 * control), a PILL row for pick-one, a joined STEPPER that also takes typing,
 * a TOGGLE, the die LINK ("Leave to fate" / the per-field die), a CAPSULE per
 * opposed pair (mockup A's), a TAB (the leaf tabs), a ROW (label | stepper |
 * extras + tag | die), plus a note, a tag, a plate and the quiet rule note.
 *
 * Two conventions the shell relies on:
 *  - `key` — every focusable widget carries `data-bk-key`. An in-place redraw
 *    rebuilds the page and puts focus (and a text caret) back on the element
 *    with the same key, so keys must be stable and unique on the page: build
 *    them from the draft path / field id (pills and capsules append the value).
 *  - `tip` — a `data-tip` attribute is shown as the book's tooltip on hover
 *    and focus (a greyed control says WHY it is greyed).
 *
 * Widgets never redraw on their own: they call the handler you give them, and
 * the handler writes the draft and calls ctx.redraw() (or ctx.set, which does
 * both). Nothing here holds state between redraws.
 */
import { el } from '../dom';
import type { NewWorldRequest } from '../../../net/WorldsAPI';
import {
  type KinAgeField,
  ageEnabled,
  childBirthSize,
  defaultAge,
  fieldLabel,
  getAge,
  kinAgeIssues,
  nextEnabled,
  rangeOf,
  setAge,
  siblingBirthSize,
} from '../kinAges';
import type { PageCtx } from './types';

type Player = NewWorldRequest['player'];

// ---- icons (the mockup's glyphs: 24x24, strokes, colour inherited) ---------

const svg = (body: string, viewBox = '0 0 24 24'): string =>
  `<svg viewBox="${viewBox}" aria-hidden="true">${body}</svg>`;

export const ICONS = {
  die: svg(
    '<rect x="4" y="4" width="16" height="16" rx="3.5"/>' +
      '<circle cx="9" cy="9" r=".9" fill="currentColor" stroke="none"/>' +
      '<circle cx="15" cy="9" r=".9" fill="currentColor" stroke="none"/>' +
      '<circle cx="12" cy="12" r=".9" fill="currentColor" stroke="none"/>' +
      '<circle cx="9" cy="15" r=".9" fill="currentColor" stroke="none"/>' +
      '<circle cx="15" cy="15" r=".9" fill="currentColor" stroke="none"/>',
  ),
  'chev-l': svg('<path d="M14.5 6l-6 6 6 6"/>'),
  'chev-r': svg('<path d="M9.5 6l6 6-6 6"/>'),
  'chev-d': svg('<path d="M6 9.5l6 6 6-6"/>'),
  minus: svg('<path d="M6 12h12"/>'),
  plus: svg('<path d="M6 12h12M12 6v12"/>'),
  flag: svg('<path d="M6 21V4M6 4.5h11l-2.5 4 2.5 4H6"/>'),
  lozenge: svg('<path d="M12 3l6.5 9-6.5 9-6.5-9z"/>'),
  check: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
  lock: svg('<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>'),
  seal: svg(
    '<circle cx="12" cy="12" r="9.5"/><circle cx="12" cy="12" r="6.2"/>' +
      '<path d="M12 8.6l2.6 3.4-2.6 3.4-2.6-3.4z"/>',
  ),
  /** The corner flourish of the frame (34x34). */
  corner: svg(
    '<path d="M2 32V11Q2 2 11 2H32"/><path d="M8 32V14Q8 8 14 8H32" opacity=".55"/>' +
      '<circle cx="2.2" cy="2.2" r="1.7" fill="currentColor" stroke="none"/>',
    '0 0 34 34',
  ),
} as const;

export type IconName = keyof typeof ICONS;

/** An icon in a `span.bk-ico` (16px unless the context sizes it). */
export function icon(name: IconName, cls = ''): HTMLSpanElement {
  const s = el('span', `bk-ico${cls ? ` ${cls}` : ''}`);
  s.innerHTML = ICONS[name];
  return s;
}

const keyed = <T extends HTMLElement>(n: T, key: string | undefined): T => {
  if (key) n.dataset.bkKey = key;
  return n;
};

const tipped = <T extends HTMLElement>(n: T, tip: string | null | undefined): T => {
  if (tip) n.dataset.tip = tip;
  return n;
};

/** A plain <button type="button">. */
export function button(cls: string, key?: string): HTMLButtonElement {
  const b = el('button', cls);
  b.type = 'button';
  return keyed(b, key);
}

/** Mark a button as unavailable without taking it out of the tab order (it
 *  keeps its tooltip); clicks on it are swallowed. */
export function setDisabled(b: HTMLElement, off: boolean): void {
  if (off) b.setAttribute('aria-disabled', 'true');
  else b.removeAttribute('aria-disabled');
}

const isOff = (b: HTMLElement): boolean => b.getAttribute('aria-disabled') === 'true';

/** Bind a click that is ignored while the element is aria-disabled. */
export function onClick(b: HTMLElement, fn: () => void): void {
  b.addEventListener('click', (e) => {
    if (isOff(b)) {
      e.preventDefault();
      return;
    }
    fn();
  });
}

// ---- text -------------------------------------------------------------------

/** SECTION LABEL — Cormorant SC 17. */
export function label(text: string): HTMLSpanElement {
  return el('span', 'bk-lab', text);
}

/** NOTE — the one italic note, directly under its own control. `lead` puts
 *  it right under a section's label line instead (a group's note). */
export function note(text: string, opts: { lead?: boolean } = {}): HTMLParagraphElement {
  return el('p', `bk-note${opts.lead ? ' bk-lead' : ''}`, text);
}

/** The inline refusal under a field (rubric, with the flag). */
export function errorLine(text: string): HTMLDivElement {
  const d = el('div', 'bk-err');
  d.append(icon('flag'), el('span', undefined, text));
  return d;
}

/** TAG — the italic word at a row's end (twin, would be 55 now, bastard). */
export function tag(text: string, opts: { kind?: 'you' | 'flag'; tip?: string } = {}): HTMLSpanElement {
  const t = el('span', `bk-tag${opts.kind ? ` bk-${opts.kind}` : ''}`, text);
  return tipped(t, opts.tip);
}

/** A dashed plate of running text (an empty chair, a page still to come). */
export function plate(title: string, text: string): HTMLDivElement {
  const d = el('div', 'bk-plate');
  d.append(el('h3', undefined, title), el('p', undefined, text));
  return d;
}

/** The quiet rule note pinned to the foot of the right page. It steps aside
 *  while the validation note speaks. */
export function ruleNote(text: string): HTMLParagraphElement {
  const p = el('p', 'bk-krule');
  p.append(icon('lozenge'), el('span', undefined, text));
  return p;
}

/** A gold underlined text link ("Draw from the rolls", "change your faith"). */
export function link(text: string, fn: () => void, key?: string): HTMLButtonElement {
  const b = button('bk-link', key);
  b.textContent = text;
  onClick(b, fn);
  return b;
}

/**
 * SECTION — the label line (with its hairline and an optional right-hand
 * piece: a die link, a count stepper), then the body, then the note under the
 * control. While the reader is shown a refusal the inline error takes the
 * note's place (the note returns once the field stands).
 */
export function section(opts: {
  label: string;
  body: Node | Node[];
  right?: Node | null;
  note?: string | null;
  error?: string | null;
}): HTMLDivElement {
  const q = el('div', 'bk-q');
  const head = el('div', 'bk-ql');
  head.append(label(opts.label));
  if (opts.right) head.append(opts.right);
  q.append(head);
  for (const n of Array.isArray(opts.body) ? opts.body : [opts.body]) q.append(n);
  if (opts.error) q.append(errorLine(opts.error));
  else if (opts.note) q.append(note(opts.note));
  return q;
}

// ---- the die link -------------------------------------------------------------

/**
 * The die glyph link. With a label it is "Leave to fate" / "Let fate name
 * it" (gold while fate holds the field: `on`); with none it is the bare die
 * in a row's die column.
 */
export function fateLink(opts: {
  label?: string;
  on?: boolean;
  tip?: string;
  ariaLabel?: string;
  disabled?: boolean;
  key?: string;
  onClick: () => void;
}): HTMLButtonElement {
  const b = button(`bk-fate${opts.on ? ' bk-on' : ''}${opts.label ? '' : ' bk-die-only'}`, opts.key);
  b.append(icon('die'));
  if (opts.label) b.append(el('span', undefined, opts.label));
  if (opts.ariaLabel) b.setAttribute('aria-label', opts.ariaLabel);
  tipped(b, opts.tip);
  setDisabled(b, !!opts.disabled);
  onClick(b, opts.onClick);
  return b;
}

// ---- pills -----------------------------------------------------------------

export interface PillItem<T extends string> {
  value: T;
  label: string;
  /** Greyed and dashed; the tip should say why. */
  disabled?: boolean;
  /** A stale pick the rules now refuse: red, never cleared. */
  bad?: boolean;
  tip?: string;
  /** A small node before the label — a soul's face circle on a "toward whom" pill. */
  lead?: Node;
}

/** PILL — the one pick-one widget (a radiogroup). */
export function pills<T extends string>(opts: {
  items: PillItem<T>[];
  value: T | null | undefined;
  onPick: (v: T) => void;
  key: string;
  small?: boolean;
  ariaLabel?: string;
  /** Hovering / focusing a pill (null on leave) — e.g. to preview a gloss. */
  onHover?: (v: T | null) => void;
}): HTMLDivElement {
  const row = el('div', `bk-pills${opts.small ? ' bk-sm' : ''}`);
  row.setAttribute('role', 'radiogroup');
  if (opts.ariaLabel) row.setAttribute('aria-label', opts.ariaLabel);
  for (const it of opts.items) {
    const on = it.value === opts.value;
    const b = button(
      `bk-pill${on ? ' bk-on' : ''}${it.disabled ? ' bk-dis' : ''}${it.bad ? ' bk-bad' : ''}`,
      `${opts.key}:${it.value}`,
    );
    if (it.lead) {
      b.classList.add('bk-has-lead');
      b.append(it.lead, el('span', 'bk-pill-l', it.label));
    } else {
      b.textContent = it.label;
    }
    b.setAttribute('role', 'radio');
    b.setAttribute('aria-checked', String(on));
    tipped(b, it.tip);
    setDisabled(b, !!it.disabled && !on);
    onClick(b, () => opts.onPick(it.value));
    if (opts.onHover) {
      const hover = opts.onHover;
      b.addEventListener('mouseenter', () => hover(it.value));
      b.addEventListener('mouseleave', () => hover(null));
      b.addEventListener('focus', () => hover(it.value));
      b.addEventListener('blur', () => hover(null));
    }
    row.append(b);
  }
  return row;
}

// ---- text fields -------------------------------------------------------------

/** A one-line text field. Typing writes through `onInput` and does NOT redraw
 *  the right page (the caret would jump) — call ctx.redraw('left') from the
 *  handler when the ledger should follow. */
export function textField(opts: {
  value: string;
  placeholder: string;
  maxLength: number;
  onInput: (v: string) => void;
  key: string;
  bad?: boolean;
  ariaLabel?: string;
}): HTMLInputElement {
  const i = keyed(el('input', `bk-txt${opts.bad ? ' bk-bad' : ''}`), opts.key);
  i.type = 'text';
  i.maxLength = opts.maxLength;
  i.placeholder = opts.placeholder;
  i.value = opts.value;
  i.autocomplete = 'off';
  i.spellcheck = false;
  if (opts.ariaLabel) i.setAttribute('aria-label', opts.ariaLabel);
  i.addEventListener('input', () => {
    // The refusal belongs to the empty field: typing takes it away at once.
    i.classList.remove('bk-bad');
    i.parentElement?.querySelector(':scope > .bk-err')?.remove();
    opts.onInput(i.value);
  });
  i.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') e.preventDefault(); // Enter never turns the page
  });
  return i;
}

/** A multi-line field (Your story). */
export function textArea(opts: {
  value: string;
  placeholder: string;
  maxLength: number;
  rows?: number;
  onInput: (v: string) => void;
  key: string;
  ariaLabel?: string;
}): HTMLTextAreaElement {
  const t = keyed(el('textarea', 'bk-ta'), opts.key);
  t.maxLength = opts.maxLength;
  t.rows = opts.rows ?? 6;
  t.placeholder = opts.placeholder;
  t.value = opts.value;
  if (opts.ariaLabel) t.setAttribute('aria-label', opts.ariaLabel);
  t.addEventListener('input', () => opts.onInput(t.value));
  return t;
}

// ---- the stepper ----------------------------------------------------------

/**
 * STEPPER — a number with − / + that also takes typing. `value` null shows
 * the placeholder (fate / any); the first press from null lands on `start`.
 *
 * Typing: a whole number inside [min, max] that `accept` does not refuse is
 * taken at once (onChange). Anything else waits: after a short pause the box
 * turns red and `onRefuse` is told why; leaving the box puts the held value
 * back. Enter leaves the box, and never turns the page.
 *
 * `down` / `up` override where a press lands (null = the button greys with
 * `downTip` / `upTip`); by default a press moves by `step` and greys at the
 * range's ends.
 */
export function stepper(opts: {
  value: number | null;
  min: number;
  max: number;
  step?: number;
  start?: number;
  placeholder?: string;
  onChange: (v: number) => void;
  key: string;
  ariaLabel: string;
  small?: boolean;
  bad?: boolean;
  down?: number | null;
  up?: number | null;
  downTip?: string;
  upTip?: string;
  accept?: (v: number) => string | null;
  onRefuse?: (msg: string | null) => void;
}): HTMLSpanElement {
  const step = opts.step ?? 1;
  const cur = opts.value;
  const clamp = (v: number): number => Math.max(opts.min, Math.min(opts.max, v));
  const from = (dir: 1 | -1): number | null => {
    if (dir < 0 && opts.down !== undefined) return opts.down;
    if (dir > 0 && opts.up !== undefined) return opts.up;
    if (cur == null) return clamp(opts.start ?? opts.min);
    const to = clamp(cur + dir * step);
    return to === cur ? null : to;
  };
  const box = el('span', `bk-step${opts.small ? ' bk-sm' : ''}${opts.bad ? ' bk-bad' : ''}`);
  const mk = (dir: 1 | -1): HTMLButtonElement => {
    const b = button('bk-sb', `${opts.key}:${dir < 0 ? 'dec' : 'inc'}`);
    b.append(icon(dir < 0 ? 'minus' : 'plus'));
    b.setAttribute('aria-label', `${opts.ariaLabel}: ${dir < 0 ? 'less' : 'more'}`);
    const to = from(dir);
    if (to == null) {
      setDisabled(b, true);
      tipped(b, dir < 0 ? opts.downTip : opts.upTip);
    }
    onClick(b, () => {
      if (to != null) opts.onChange(to);
    });
    return b;
  };
  const input = keyed(el('input'), `${opts.key}:in`);
  input.type = 'text';
  input.inputMode = 'numeric';
  input.autocomplete = 'off';
  input.value = cur == null ? '' : String(cur);
  input.placeholder = opts.placeholder ?? '';
  input.setAttribute('aria-label', opts.ariaLabel);
  let timer: number | undefined;
  const refuse = (msg: string): void => {
    box.classList.add('bk-bad');
    opts.onRefuse?.(msg);
  };
  input.addEventListener('input', () => {
    window.clearTimeout(timer);
    box.classList.remove('bk-bad');
    const s = input.value.trim();
    if (s === '') return;
    if (!/^\d+$/.test(s)) {
      timer = window.setTimeout(() => refuse('A whole number, please.'), 250);
      return;
    }
    const v = Number(s);
    const why = v < opts.min || v > opts.max ? `Between ${opts.min} and ${opts.max}, please.` : opts.accept?.(v) ?? null;
    if (why == null) {
      if (v !== cur) opts.onChange(v);
      return;
    }
    timer = window.setTimeout(() => refuse(why), 250);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      input.blur();
    } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      const to = from(e.key === 'ArrowUp' ? 1 : -1);
      if (to != null) opts.onChange(to);
    }
  });
  input.addEventListener('blur', () => {
    window.clearTimeout(timer);
    if (box.classList.contains('bk-bad') && !opts.bad) {
      box.classList.remove('bk-bad');
      opts.onRefuse?.(null);
    }
    input.value = cur == null ? '' : String(cur);
  });
  box.append(mk(-1), input, mk(1));
  return box;
}

/** A labelled number knob with its "between lo and hi" note (the Realm's
 *  Counties / Duchies / Kingdoms). */
export function numberKnob(opts: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (v: number) => void;
  onRefuse?: (msg: string | null) => void;
  key: string;
}): HTMLDivElement {
  const d = el('div', 'bk-ns');
  d.append(
    el('span', 'bk-nl', opts.label),
    stepper({
      value: opts.value,
      min: opts.min,
      max: opts.max,
      step: opts.step,
      onChange: opts.onChange,
      onRefuse: opts.onRefuse,
      key: opts.key,
      ariaLabel: opts.label,
    }),
    el('span', 'bk-nh', `between ${opts.min} and ${opts.max}`),
  );
  return d;
}

// ---- toggle --------------------------------------------------------------------

/** TOGGLE — the one On/Off switch (role=switch). */
export function toggle(opts: {
  on: boolean;
  label?: string;
  onChange: (v: boolean) => void;
  key: string;
  ariaLabel?: string;
}): HTMLButtonElement {
  const b = button('bk-sw', opts.key);
  b.setAttribute('role', 'switch');
  b.setAttribute('aria-checked', String(opts.on));
  if (opts.ariaLabel) b.setAttribute('aria-label', opts.ariaLabel);
  b.append(el('span', 'bk-trk'), el('span', undefined, opts.label ?? (opts.on ? 'On' : 'Off')));
  onClick(b, () => opts.onChange(!opts.on));
  return b;
}

/** A switch with its label and explanatory note (the Seal's world switches). */
export function toggleRow(opts: {
  label: string;
  text: string;
  on: boolean;
  onChange: (v: boolean) => void;
  key: string;
  /** Greyed and inert (the switch is not this machine's to throw). */
  disabled?: boolean;
}): HTMLDivElement {
  const d = el('div', `bk-swrow${opts.disabled ? ' bk-off' : ''}`);
  const sw = toggle({ on: opts.on, onChange: opts.onChange, key: opts.key, ariaLabel: opts.label });
  setDisabled(sw, !!opts.disabled);
  d.append(label(opts.label), sw, el('p', undefined, opts.text));
  return d;
}

// ---- capsule (mockup A's opposed pair) -----------------------------------------

/**
 * CAPSULE — one joined pill per opposed group: the pick fills gold with a
 * check and its opposites dim (`opposed`); an independent row (`opposed:
 * false`) holds marks that do not exclude each other. At the pick limit the
 * unpicked options go soft, with the old words as their tip.
 */
export function capsule(opts: {
  options: string[];
  picked: readonly string[];
  limit: number;
  onToggle: (t: string) => void;
  key: string;
  opposed?: boolean;
  span?: boolean;
  /** Picks the rules now refuse (red, never cleared). */
  bad?: readonly string[];
  /** Hover / focus text for an option (e.g. its description). */
  describe?: (t: string) => string | undefined;
  onHover?: (t: string | null) => void;
}): HTMLDivElement {
  const opposed = opts.opposed !== false;
  const cap = el('div', `bk-cap${opts.span ? ' bk-span' : ''}`);
  cap.setAttribute('role', 'group');
  const groupTaken = opts.options.some((t) => opts.picked.includes(t));
  for (const t of opts.options) {
    const on = opts.picked.includes(t);
    const mate = opposed && !on && groupTaken;
    const full = !on && !mate && opts.picked.length >= opts.limit;
    const bad = on && !!opts.bad?.includes(t);
    const b = button(
      `bk-copt${on ? ' bk-on' : ''}${mate ? ' bk-mate' : ''}${full ? ' bk-soft' : ''}${bad ? ' bk-bad' : ''}`,
      `${opts.key}:${t}`,
    );
    b.setAttribute('role', 'checkbox');
    b.setAttribute('aria-checked', String(on));
    if (on) b.append(icon('check'));
    b.append(el('span', undefined, t));
    tipped(b, full ? `only ${opts.limit} may be chosen here — unpick one first.` : opts.describe?.(t));
    onClick(b, () => opts.onToggle(t));
    if (opts.onHover) {
      const hover = opts.onHover;
      b.addEventListener('mouseenter', () => hover(t));
      b.addEventListener('mouseleave', () => hover(null));
      b.addEventListener('focus', () => hover(t));
      b.addEventListener('blur', () => hover(null));
    }
    cap.append(b);
  }
  return cap;
}

/** The small "n of 4" bar before a tally. */
export function meter(n: number, of: number): HTMLSpanElement {
  const m = el('span', 'bk-meter');
  m.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < of; i++) m.append(el('i', i < n ? 'bk-on' : undefined));
  return m;
}

/** A tally line: meter + italic count on the left, a die link on the right. */
export function tally(opts: { n?: number; of?: number; text: string; right?: Node | null }): HTMLDivElement {
  const d = el('div', 'bk-tally');
  const left = el('span');
  if (opts.of) left.append(meter(opts.n ?? 0, opts.of));
  left.append(opts.text);
  d.append(left);
  if (opts.right) d.append(opts.right);
  return d;
}

// ---- tab (a leaf of the right page) ---------------------------------------------

/** TAB — a leaf tab; the open one is gold-underlined; a flagged leaf shows the
 *  red flag in place of its tally. */
export function tab(opts: {
  label: string;
  tally?: string | null;
  on: boolean;
  bad?: boolean;
  onClick: () => void;
  key: string;
}): HTMLButtonElement {
  const b = button(`bk-leaf${opts.on ? ' bk-on' : ''}${opts.bad ? ' bk-bad' : ''}`, opts.key);
  b.setAttribute('role', 'tab');
  b.setAttribute('aria-selected', String(opts.on));
  b.append(el('span', undefined, opts.label));
  if (opts.bad) {
    const s = el('small');
    s.append(icon('flag'));
    b.append(s);
  } else if (opts.tally) {
    b.append(el('small', undefined, opts.tally));
  }
  onClick(b, opts.onClick);
  return b;
}

// ---- row ------------------------------------------------------------------------

/**
 * ROW — the one grid for every person and attribute:
 * label | control (the stepper column) | extras + tag | die.
 * `note` hangs under the control; `two` is the two-up numeral row (Brothers /
 * Sisters side by side); `bad` reddens the row; `hl` names it for the
 * genogram's highlight (data-hl).
 */
export function row(opts: {
  label: string | Node;
  control: Node;
  extras?: Node[];
  tag?: Node | null;
  die?: Node | null;
  note?: string | null;
  bad?: boolean;
  two?: boolean;
  hl?: string;
}): HTMLDivElement {
  const r = el(
    'div',
    `bk-row${opts.two ? ' bk-two' : ''}${opts.note ? ' bk-n' : ''}${opts.bad ? ' bk-bad' : ''}`,
  );
  if (opts.hl) r.dataset.hl = opts.hl;
  const name = el('span', 'bk-rl');
  name.append(opts.label);
  const rx = el('span', 'bk-rx');
  for (const x of opts.extras ?? []) rx.append(x);
  if (opts.tag) rx.append(opts.tag);
  r.append(name, opts.control, rx, opts.die ?? el('span'));
  if (opts.note) r.append(el('p', 'bk-rn', opts.note));
  return r;
}

// ---- kin ages (the kinAges.ts law, never re-mirrored) --------------------------

/** Why `f` may not take `v` (the first issue that names it), or null. */
export function ageRefusal(p: Player, f: KinAgeField, v: number): string | null {
  const q = structuredClone(p);
  setAge(q, f, v);
  const hit = kinAgeIssues(q).find((i) => i.fields.includes(f));
  return hit ? hit.message : null;
}

/** Why a +/− press on `f` goes nowhere. */
function whyNot(p: Player, f: KinAgeField, dir: 1 | -1): string {
  const [lo, hi] = rangeOf(f);
  const cur = getAge(p, f);
  const L = fieldLabel(f);
  const s = cur == null
    ? (dir > 0 ? Math.max(lo, defaultAge(p, f)) : Math.min(hi, defaultAge(p, f)))
    : (dir > 0 ? Math.max(lo, cur + 1) : Math.min(hi, cur - 1));
  if (s < lo || s > hi) return dir > 0 ? `${L} cannot be older than ${hi}.` : `${L} cannot be younger than ${lo}.`;
  return ageRefusal(p, f, s) ?? `${L}: no age that way is possible.`;
}

/** Is `f` marked red by the kin law right now (a stale pick)? */
export function ageFlagged(p: Player, f: KinAgeField): boolean {
  return kinAgeIssues(p).some((i) => i.flag.includes(f));
}

/**
 * A kin-age stepper that can stand at fate (null): +/− skip every age the
 * draft could not hold (kinAges.nextEnabled) and grey — with the reason as a
 * tip — when there is nowhere left; a typed age the rules refuse turns red
 * and says why. A stale pick is shown red and NEVER cleared.
 */
export function ageStepper(ctx: PageCtx, f: KinAgeField, opts: { small?: boolean } = {}): HTMLSpanElement {
  const p = ctx.draft.player;
  const [lo, hi] = rangeOf(f);
  const down = nextEnabled(p, f, -1);
  const up = nextEnabled(p, f, 1);
  return stepper({
    value: getAge(p, f),
    min: lo,
    max: hi,
    placeholder: 'fate',
    key: `age:${f}`,
    ariaLabel: `${fieldLabel(f)} age`,
    small: opts.small !== false,
    bad: ageFlagged(p, f),
    down,
    up,
    downTip: down == null ? whyNot(p, f, -1) : undefined,
    upTip: up == null ? whyNot(p, f, 1) : undefined,
    accept: (v) => (ageEnabled(p, f, v) ? null : ageRefusal(p, f, v) ?? `${fieldLabel(f)}: not possible.`),
    onRefuse: (msg) => ctx.say(msg, 'err'),
    onChange: (v) => {
      setAge(p, f, v);
      ctx.say(null);
      ctx.redraw();
    },
  });
}

/** The die in an age row's die column: hands the age back to fate. */
export function ageDie(ctx: PageCtx, f: KinAgeField): HTMLButtonElement {
  const cur = getAge(ctx.draft.player, f);
  return fateLink({
    on: cur == null,
    tip: cur == null ? 'Left to fate' : 'Leave to fate',
    ariaLabel: `Leave ${fieldLabel(f)} to fate`,
    key: `agefate:${f}`,
    onClick: () => {
      setAge(ctx.draft.player, f, null);
      ctx.say(null);
      ctx.redraw();
    },
  });
}

/** The row-end tag of an age field: the red flag (with the rule's words) on a
 *  stale pick, else twin / triplet ("✦" when born with you). */
export function ageTag(p: Player, f: KinAgeField): HTMLSpanElement | null {
  const flagged = kinAgeIssues(p).find((i) => i.flag.includes(f));
  if (flagged) {
    const t = tag('', { kind: 'flag', tip: flagged.message });
    t.append(icon('flag'));
    t.tabIndex = 0;
    t.setAttribute('aria-label', flagged.message);
    return t;
  }
  const a = getAge(p, f);
  if (a == null || p.family_preset !== 'custom') return null;
  if (f.startsWith('brother:') || f.startsWith('sister:')) {
    const n = siblingBirthSize(p, a);
    if (n >= 2) {
      const kind = n === 2 ? 'twin' : 'triplet';
      const you = a === p.age;
      return tag(`${kind}${you ? ' ✦' : ''}`, { kind: you ? 'you' : undefined, tip: `${kind}${you ? ' — born with you' : ''}` });
    }
  }
  if (f.startsWith('child:')) {
    const n = childBirthSize(p, a);
    if (n >= 2) return tag(n === 2 ? 'twin' : 'triplet');
  }
  return null;
}

/** One age row: name | age stepper | tag | die. */
export function ageRow(
  ctx: PageCtx,
  f: KinAgeField,
  opts: { name?: string; note?: string | null; extras?: Node[]; tag?: Node | null; two?: boolean } = {},
): HTMLDivElement {
  const p = ctx.draft.player;
  return row({
    label: opts.name ?? fieldLabel(f),
    control: ageStepper(ctx, f),
    extras: opts.extras,
    tag: opts.tag !== undefined ? opts.tag : ageTag(p, f),
    die: ageDie(ctx, f),
    note: opts.note,
    bad: ageFlagged(p, f),
    two: opts.two,
    hl: f,
  });
}

// ---- placement (popovers, the tooltip) --------------------------------------------

/**
 * Put a `position: fixed` box inside #menu beside `anchor` (below it, or
 * above when there is no room), kept on screen. #menu is zoomed by uiScale,
 * so screen pixels are divided into the box's own units first (see
 * ui/uiZoom.ts — the same reading, for the same reason).
 */
export function placeBeside(box: HTMLElement, anchor: HTMLElement, gap = 6): void {
  const zoom = (() => {
    const w = box.offsetWidth;
    if (!w) return 1;
    const z = box.getBoundingClientRect().width / w;
    return z > 0.01 && Number.isFinite(z) ? z : 1;
  })();
  const r = anchor.getBoundingClientRect();
  const w = box.offsetWidth;
  const h = box.offsetHeight;
  const vw = window.innerWidth / zoom;
  const vh = window.innerHeight / zoom;
  let x = r.left / zoom;
  let y = r.bottom / zoom + gap;
  if (y + h > vh - 8) y = r.top / zoom - h - gap;
  x = Math.max(8, Math.min(vw - w - 8, x));
  y = Math.max(8, Math.min(vh - h - 8, y));
  box.style.left = `${x.toFixed(1)}px`;
  box.style.top = `${y.toFixed(1)}px`;
}
