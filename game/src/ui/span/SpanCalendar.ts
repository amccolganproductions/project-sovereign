/**
 * THE TURNING'S CALENDAR — the left page of the Span book while the days
 * turn (plans/the-span.md §2: "a calendar that turns — the day cell
 * lighting, the leaf turning at each month's end, feast days and
 * appointments marked as they pass").
 *
 *   ┌ the leaf of the day ─┐  ┌ how far ───────────────────┐
 *   │ TUESDAY              │  │ The fourth day of fourteen  │
 *   │   17                 │  │ ▰▰▰▰▱▱▱▱▱▱▱▱▱▱               │
 *   │ SEPTEMBER 1066       │  │ Michaelmas                  │
 *   └──────────────────────┘  └─────────────────────────────┘
 *   ┌ the month: a wall-calendar leaf, Monday first ──────────┐
 *   │ passed days stamped in gilt · today lit · the waking day │
 *   │ sealed · the red-letter days marked with the almanac's   │
 *   │ own glyphs (CalendarSheet.GLYPHS)                        │
 *   └──────────────────────────────────────────────────────────┘
 *
 * It is driven, never self-timed: SpanBook calls setDay() once per stepped
 * day. A month's end turns the leaf up over the top (a wall calendar's
 * page); prefers-reduced-motion swaps it in place, and the day's numeral
 * changes without rolling.
 *
 * DATES. The span speaks PYTHON ORDINALS (1 = 1 Jan of the year 1); the
 * almanac's helpers count days from 1970. ORD_EPOCH bridges them — no third
 * date parser (CalendarSheet's law).
 */
import type { CalendarEntry, CalendarPayload } from '../../net/BackendAPI';
import { GLYPHS, MONTHS, WD_HEAD, WEEKDAYS, dayNo, ordinal, weekdayOfNo, ymdFromNo, ymdOf } from '../CalendarSheet';
import type { Ymd } from '../CalendarSheet';

/** Python's date(1970, 1, 1).toordinal(). */
export const ORD_EPOCH = 719163;

export function ymdOfOrd(ord: number): Ymd {
  return ymdFromNo(ord - ORD_EPOCH);
}

export function ordOfYmd(v: Ymd): number {
  return dayNo(v) + ORD_EPOCH;
}

export function ordOfIso(iso: string | null | undefined): number | null {
  const v = ymdOf(iso ?? null);
  return v ? ordOfYmd(v) : null;
}

/** "17 Sep" — a headline's day in the chronicle's margin. */
export function shortDay(ord: number): string {
  const v = ymdOfOrd(ord);
  return `${v.d} ${MONTHS[v.m - 1].slice(0, 3)}`;
}

/** "the 17th of September" (+ ", 1066" when `year`). */
export function dayWords(ord: number, year = false): string {
  const v = ymdOfOrd(ord);
  return `the ${ordinal(v.d)} of ${MONTHS[v.m - 1]}${year ? `, ${v.y}` : ''}`;
}

/** The kinds a cell marks, in the order they are drawn (the almanac's). */
const MARKS = ['feast', 'quarter_day', 'appointment', 'birthday', 'deadline', 'journey', 'visit', 'account_day'];
/** The one line under the day's leaf: the most notable entry of the day. */
const NOTABLE = ['feast', 'appointment', 'birthday', 'deadline', 'quarter_day', 'journey', 'visit', 'account_day'];

const NUMBER_WORDS = [
  'zeroth', 'first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth',
  'eleventh', 'twelfth', 'thirteenth', 'fourteenth', 'fifteenth', 'sixteenth', 'seventeenth', 'eighteenth',
  'nineteenth', 'twentieth',
];
const COUNT_WORDS = [
  'none', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve',
  'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen', 'twenty',
];

/** "The fourth day of fourteen" — words to twenty, numerals past it. */
export function progressWords(day: number, of: number): string {
  if (day <= 0) return of === 1 ? 'The day ahead' : `${cap(countWord(of))} days ahead`;
  const nth = ordinalWord(day);
  return of === 1 ? 'The one day' : `The ${nth} day of ${countWord(of)}`;
}

/** 31 -> "thirty-first", 40 -> "fortieth"; numerals past ninety-nine. */
function ordinalWord(n: number): string {
  if (n >= 0 && n < NUMBER_WORDS.length) return NUMBER_WORDS[n];
  if (n > 0 && n < 100) {
    const t = TENS[Math.floor(n / 10)];
    return n % 10 ? `${t}-${NUMBER_WORDS[n % 10]}` : `${t.slice(0, -1)}ieth`;
  }
  return ordinal(n);
}

const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety'];

/** 35 -> "thirty-five": the book writes its numbers out, to ninety-nine. */
export function countWord(n: number): string {
  if (n >= 0 && n < COUNT_WORDS.length) return COUNT_WORDS[n];
  if (n > 0 && n < 100) {
    const t = TENS[Math.floor(n / 10)];
    return n % 10 ? `${t}-${COUNT_WORDS[n % 10]}` : t;
  }
  return String(n);
}

function cap(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function reducedMotion(): boolean {
  return !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

const mk = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

export class SpanCalendar {
  readonly el: HTMLElement;
  private readonly startOrd: number;
  private readonly days: number;
  private readonly endOrd: number;
  private cur: number;
  private done: number;
  private shownMonth: { y: number; m: number } | null = null;
  private marks = new Map<number, CalendarEntry[]>();

  private readonly wdEl: HTMLElement;
  private readonly numEl: HTMLElement;
  private readonly myEl: HTMLElement;
  private readonly countEl: HTMLElement;
  private readonly barEl: HTMLElement;
  private readonly noteEl: HTMLElement;
  private readonly stage: HTMLElement;
  private leaf: HTMLElement | null = null;

  /**
   * `startOrd`: the day the span opened (day 0); `days`: its length;
   * `cur`/`done`: where it stands now (a resumed span opens mid-way).
   */
  constructor(opts: { startOrd: number; days: number; cur: number; done: number }) {
    this.startOrd = opts.startOrd;
    this.days = Math.max(1, opts.days);
    this.endOrd = this.startOrd + this.days;
    this.cur = opts.cur;
    this.done = opts.done;

    this.el = mk('div', 'sc-cal');
    const top = mk('div', 'sc-top');
    const page = mk('div', 'sc-day');
    page.setAttribute('aria-hidden', 'true');
    this.wdEl = mk('div', 'sc-wd');
    this.numEl = mk('div', 'sc-num');
    this.myEl = mk('div', 'sc-my');
    page.append(this.wdEl, this.numEl, this.myEl);
    const prog = mk('div', 'sc-prog');
    this.countEl = mk('div', 'sc-count');
    this.countEl.setAttribute('role', 'status');
    this.countEl.setAttribute('aria-live', 'polite');
    const bar = mk('div', 'sc-bar');
    this.barEl = mk('i');
    bar.append(this.barEl);
    this.noteEl = mk('div', 'sc-note');
    prog.append(this.countEl, bar, this.noteEl);
    top.append(page, prog);
    this.stage = mk('div', 'sc-stage');
    this.el.append(top, this.stage);
    this.paint(false);
  }

  /** The almanac's marks for the span's days (from /api/calendar). */
  setMarks(payloads: CalendarPayload[]): void {
    for (const p of payloads) {
      for (const d of p.days ?? []) {
        const ord = ordOfIso(d.iso);
        if (ord != null) this.marks.set(ord, d.entries ?? []);
      }
    }
    // Repaint the leaf's marks in place (no turn, no flourish).
    if (this.leaf) {
      const fresh = this.buildLeaf(this.shownMonth!);
      this.leaf.replaceWith(fresh);
      this.leaf = fresh;
    }
    this.paintNote();
  }

  /** The days have turned to `ord`, `done` of them now past. */
  setDay(ord: number, done: number): void {
    if (ord === this.cur && done === this.done) return;
    this.cur = ord;
    this.done = done;
    this.paint(!reducedMotion());
  }

  private paint(animate: boolean): void {
    const v = ymdOfOrd(this.cur);
    // The leaf of the day: weekday, the numeral (rolling), month and year.
    this.wdEl.textContent = WEEKDAYS[weekdayOfNo(this.cur - ORD_EPOCH)];
    this.myEl.textContent = `${MONTHS[v.m - 1]} ${v.y}`;
    this.rollNumber(String(v.d), animate);
    // How far.
    this.countEl.textContent = progressWords(this.done, this.days);
    this.barEl.style.width = `${Math.min(100, (100 * this.done) / this.days).toFixed(2)}%`;
    this.paintNote();
    // The month.
    const month = { y: v.y, m: v.m };
    if (!this.shownMonth || this.shownMonth.y !== month.y || this.shownMonth.m !== month.m) {
      this.turnLeaf(month, animate && !!this.leaf);
    } else {
      this.lightCells(animate);
    }
  }

  private paintNote(): void {
    const entries = this.marks.get(this.cur) ?? [];
    const best = [...entries].sort(
      (a, b) => rank(NOTABLE, a.kind) - rank(NOTABLE, b.kind),
    )[0];
    const end = this.cur === this.endOrd && this.done < this.days ? 'The day you mean to wake' : '';
    const text = best && rank(NOTABLE, best.kind) < NOTABLE.length ? best.title : end;
    this.noteEl.textContent = text;
    this.noteEl.classList.toggle('sc-red', !!best && best.kind === 'feast');
  }

  private rollNumber(text: string, animate: boolean): void {
    const old = this.numEl.querySelector<HTMLElement>('.sc-n:not(.sc-n-out)');
    if (old && old.textContent === text) return;
    const n = mk('span', 'sc-n', text);
    if (!old || !animate) {
      this.numEl.replaceChildren(n);
      return;
    }
    // Keyframes, not class swaps across frames: the old numeral is lifted
    // away and the new one rises into place, and either way the new one is
    // what stands once the animation is done (or if it never runs).
    old.classList.add('sc-n-out');
    n.classList.add('sc-n-in');
    this.numEl.append(n);
    window.setTimeout(() => old.remove(), 420);
  }

  /** A new month: the old leaf turns up over the top, the new lies beneath. */
  private turnLeaf(month: { y: number; m: number }, animate: boolean): void {
    this.shownMonth = month;
    const fresh = this.buildLeaf(month);
    const old = this.leaf;
    this.leaf = fresh;
    if (!old || !animate) {
      this.stage.replaceChildren(fresh);
      return;
    }
    // The page beneath already shows the new month; the old one is lifted.
    this.stage.insertBefore(fresh, old);
    old.classList.add('sc-leaf-going');
    window.setTimeout(() => old.remove(), 900);
    // The day's cell lights once the leaf has gone.
    const cell = fresh.querySelector<HTMLElement>('.sc-now');
    if (cell) {
      cell.classList.add('sc-lit-wait');
      window.setTimeout(() => {
        cell.classList.remove('sc-lit-wait');
        cell.classList.add('sc-lit');
      }, 520);
    }
  }

  /** Same month, a day on: stamp the day just passed, light the new one. */
  private lightCells(animate: boolean): void {
    if (!this.leaf) return;
    for (const c of this.leaf.querySelectorAll<HTMLElement>('.sc-c[data-ord]')) {
      const ord = Number(c.dataset.ord);
      const was = c.classList.contains('sc-past');
      this.classify(c, ord);
      if (animate && !was && c.classList.contains('sc-past')) {
        c.classList.add('sc-stamp');
        window.setTimeout(() => c.classList.remove('sc-stamp'), 700);
      }
      if (animate && ord === this.cur) {
        c.classList.remove('sc-lit');
        // Restart the light's flourish.
        void c.offsetWidth;
        c.classList.add('sc-lit');
      }
    }
  }

  private classify(c: HTMLElement, ord: number): void {
    const inSpan = ord > this.startOrd && ord <= this.endOrd;
    c.classList.toggle('sc-span', inSpan);
    c.classList.toggle('sc-start', ord === this.startOrd);
    c.classList.toggle('sc-end', ord === this.endOrd);
    c.classList.toggle('sc-past', ord < this.cur && ord >= this.startOrd);
    c.classList.toggle('sc-now', ord === this.cur);
    c.classList.toggle('sc-ahead', inSpan && ord > this.cur);
  }

  private buildLeaf(month: { y: number; m: number }): HTMLElement {
    const leaf = mk('div', 'sc-leaf');
    const head = mk('div', 'sc-mh');
    head.append(mk('span', 'sc-mn', MONTHS[month.m - 1]), mk('span', 'sc-yr', String(month.y)));
    const wd = mk('div', 'sc-wdh');
    for (const w of WD_HEAD) wd.append(mk('span', undefined, w));
    const grid = mk('div', 'sc-grid');
    grid.setAttribute('role', 'grid');
    grid.setAttribute('aria-label', `${MONTHS[month.m - 1]} ${month.y}`);
    const firstOrd = ordOfYmd({ y: month.y, m: month.m, d: 1 });
    const nextOrd = ordOfYmd(month.m === 12 ? { y: month.y + 1, m: 1, d: 1 } : { y: month.y, m: month.m + 1, d: 1 });
    const lead = weekdayOfNo(firstOrd - ORD_EPOCH);
    const cells = Math.ceil((lead + nextOrd - firstOrd) / 7) * 7;
    grid.style.setProperty('--sc-rows', String(cells / 7));
    for (let i = 0; i < cells; i++) {
      const ord = firstOrd - lead + i;
      const v = ymdOfOrd(ord);
      const c = mk('div', 'sc-c');
      if (v.m !== month.m) {
        c.classList.add('sc-out');
        c.append(mk('span', 'sc-d', String(v.d)));
        grid.append(c);
        continue;
      }
      c.dataset.ord = String(ord);
      c.append(mk('span', 'sc-d', String(v.d)));
      const entries = this.marks.get(ord) ?? [];
      const kinds = MARKS.filter((k) => entries.some((e) => e.kind === k));
      if (kinds.length) {
        const ms = mk('span', 'sc-mks');
        for (const k of kinds.slice(0, 3)) {
          const g = mk('span', `sc-mk k-${k}`);
          g.innerHTML = GLYPHS[k] ?? '';
          ms.append(g);
        }
        c.append(ms);
        c.title = entries
          .filter((e) => MARKS.includes(e.kind))
          .map((e) => e.title)
          .join(' · ');
      }
      if (entries.some((e) => e.kind === 'feast')) c.classList.add('sc-red');
      this.classify(c, ord);
      grid.append(c);
    }
    leaf.append(head, wd, grid);
    return leaf;
  }
}

function rank(order: string[], kind: string): number {
  const i = order.indexOf(kind);
  return i < 0 ? order.length : i;
}
