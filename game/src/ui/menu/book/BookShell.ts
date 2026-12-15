/**
 * THE BOOK'S SHELL — the frame, the page registry's navigation, the folio
 * strip, locking, the validation note, the page turn and the sizing.
 *
 *   ┌ corner ─────── Forge a New World ──◇── Part I · The World ─────── corner ┐
 *   │ Chapter I                          │ [leaf tabs]                          │
 *   │ THE REALM                          │ the page's right()                   │
 *   │ ── ◇ ──                            │   (scrolls inside itself only when   │
 *   │ Drop-cap passage…                  │    a small window leaves no room)    │
 *   │ In the margin / page.left()        │                                      │
 *   │ Set down so far (ledger)           │                                      │
 *   │ ⚄ Roll the Dice                    │ ⚑ the validation note                │
 *   ├────────────────────────────────────┴──────────────────────────────────────┤
 *   │ ‹ Back        World  Ruler      House   Soul  Looks  Seal        Next ›  │
 *   │                 I   II III IV V  VI VII  VIII  IX X    XI                 │
 *   └────────────────────────────────────────────────────────────────────────────┘
 *
 * The shell owns no draft logic: the controller (WorldWizard) owns the draft,
 * the dice and the forge, and hands them in as a BookHost. Pages see only a
 * PageCtx.
 *
 * Laws kept from the six-step wizard (design_language.md 3.1):
 *  - A page later than the furthest one reached is LOCKED; earlier pages are
 *    always re-enterable; a page opens ahead only through a Next that stands.
 *  - A page turn starts the right page at its top; an in-place redraw keeps
 *    its scroll AND the reader's focus (by the widgets' data-bk-key).
 *  - Escape is MenuManager's: it backs out of the wizard without forging. An
 *    open popover (.bk-pop) takes the first Escape instead.
 *  - Enter on a focused control never turns the page (nothing here binds it).
 */
import { el } from '../dom';
import { effectiveUiScale } from '../../../core/settings';
import type { BookKind, DiceField, Page, PageCtx, PageGroup, PageIssue, WizardBook } from './types';
import { MORE_INK } from './validation';
import { ICONS, button, icon, onClick, setDisabled, tab } from './widgets';

/**
 * The book's dressing. Every field defaults to the wizard's own (so the
 * wizard passes none of it); another book — the Span's, mounted in-game in
 * #ui — names its running head, its strip, its gold button and drops the die.
 */
export interface BookChrome<G extends string = PageGroup> {
  /** The left page's running head. */
  head?: string;
  /** The dialog's aria-label. */
  ariaLabel?: string;
  /** The folio strip's groups, in order. */
  groups?: readonly G[];
  /** The gold button on the last page, and its words while it works. */
  finish?: string;
  finishBusy?: string;
  /** False: no Roll the Dice on the left page (a book with nothing to roll). */
  dice?: boolean;
  /** Extra classes on `.bk-root` (the in-game book's scrim and z). */
  rootClass?: string;
}

/** What the controller lends the shell. */
export interface BookHost<B extends BookKind = WizardBook> {
  readonly draft: B['draft'];
  readonly options: B['options'];
  readonly pages: readonly Page<B>[];
  /** The dressing (omit for the wizard's). */
  readonly chrome?: BookChrome<B['group']>;
  /** Put the draft in order before anything reads it (the household the
   *  faith allows, every kin-age list at its count). Runs before each draw. */
  normalise(): void;
  /** The per-field die: reroll THAT field. */
  rollField(field: DiceField): void;
  /** Roll the Dice on a page: fill only what is empty. Returns what it
   *  filled (for the note); an empty list when nothing was empty. */
  rollPage(page: B['id']): string[];
  /** Does Roll the Dice have anything it could ever fill on this page? */
  canRollPage(page: B['id']): boolean;
  /** Next on the last page. */
  forge(): void | Promise<void>;
}

const GROUP_ORDER: PageGroup[] = ['World', 'Ruler', 'House', 'Soul', 'Looks', 'Seal'];
const TURN_MS = 90; // out, swap, in: under 200ms in all

type NoteKind = 'ok' | 'err';

export class BookShell<B extends BookKind = WizardBook> {
  private root!: HTMLElement;
  private book!: HTMLElement;
  private pl!: HTMLElement;
  private pr!: HTMLElement;
  private foot!: HTMLElement;
  private tip!: HTMLElement;
  private rbody: HTMLElement | null = null;

  private index = 0;
  /** The furthest page index the reader may open (sidebar unlock). */
  private reach = 0;
  /** Pages the reader has been on — their pips report done / needs attention. */
  private readonly visited = new Set<B['id']>();
  /** Pages whose refusals the reader has been SHOWN (red fields). */
  private readonly revealed = new Set<B['id']>();
  private readonly leafOf = new Map<B['id'], string>();
  private note: { text: string; kind: NoteKind; fromNext: boolean } | null = null;
  private turning = false;
  private forging = false;
  private readonly ctx: PageCtx<B>;

  constructor(private readonly host: BookHost<B>) {
    const self = this;
    this.ctx = {
      get draft() {
        return host.draft;
      },
      get options() {
        return host.options;
      },
      set: (path, value) => {
        setPath(host.draft as unknown as Record<string, unknown>, path, value);
        this.redraw('all');
      },
      redraw: (scope) => this.redraw(scope ?? 'all'),
      issues: () => (this.revealed.has(this.page.id) ? this.page.issues(this.ctx) : []),
      setLeaf: (id) => {
        this.leafOf.set(this.page.id, id);
        // A passing word (a picker's "only 4 may be chosen here", Roll the
        // Dice's report) belongs to the leaf it was said on; a refusal from
        // Next stays until the page stands (settleNote).
        if (this.note && !this.note.fromNext) this.note = null;
        this.draw('turn-leaf');
      },
      go: (id) => this.goTo(this.pageIndex(id)),
      say: (text, kind = 'err') => this.say(text, kind, false),
      dice: {
        rollField: (f) => {
          host.rollField(f);
          this.redraw('all');
        },
        rollPage: () => this.rollDice(),
      },
      get uiScale() {
        return self.uiScale;
      },
    };
  }

  private get uiScale(): number {
    try {
      return effectiveUiScale();
    } catch {
      return 1;
    }
  }

  private get pages(): readonly Page<B>[] {
    return this.host.pages;
  }

  private get page(): Page<B> {
    return this.pages[this.index];
  }

  private pageIndex(id: B['id']): number {
    return this.pages.findIndex((p) => p.id === id);
  }

  private visible(i: number): boolean {
    const p = this.pages[i];
    return !!p && (p.visible ? p.visible(this.ctx) : true);
  }

  /** The next / previous visible page from `i`, or -1. */
  private step(i: number, dir: 1 | -1): number {
    for (let j = i + dir; j >= 0 && j < this.pages.length; j += dir) if (this.visible(j)) return j;
    return -1;
  }

  // ---- mounting ------------------------------------------------------------

  /** Build the frame into `host` and open a page. `reachAll` unlocks every
   *  page (a returned draft lands on the Seal with every page open). */
  mount(parent: HTMLElement, start: B['id'], reachAll = false): void {
    const chrome = this.host.chrome;
    this.root = el('div', chrome?.rootClass ? `bk-root ${chrome.rootClass}` : 'bk-root');
    this.book = el('section', 'bk-book');
    this.book.setAttribute('role', 'dialog');
    this.book.setAttribute('aria-label', chrome?.ariaLabel ?? 'Forge a new world');
    const corner = (side: 'l' | 'r'): HTMLElement => {
      const c = el('div', `bk-corner bk-corner-${side}`);
      c.innerHTML = ICONS.corner;
      return c;
    };
    this.pl = el('div', 'bk-page bk-pl');
    this.pr = el('div', 'bk-page bk-pr');
    this.foot = el('footer', 'bk-foot');
    this.book.append(corner('l'), corner('r'), el('div', 'bk-gutter'), this.pl, this.pr, this.foot);
    this.tip = el('div', 'bk-tip');
    this.tip.setAttribute('role', 'tooltip');
    this.root.append(this.book, this.tip);
    parent.append(this.root);
    this.wireRoot();
    void document.fonts?.ready.then(() => {
      if (this.root.isConnected) this.fitDense();
    });
    const onResize = (): void => {
      if (!this.root.isConnected) {
        window.removeEventListener('resize', onResize);
        return;
      }
      this.fitDense();
    };
    window.addEventListener('resize', onResize);

    this.index = Math.max(0, this.pageIndex(start));
    this.reach = reachAll ? this.pages.length - 1 : this.index;
    if (reachAll) for (const p of this.pages) this.visited.add(p.id);
    this.draw('turn');
    this.focusTitle();
  }

  /** Take the book down (an in-game book is mounted afresh per mode). */
  destroy(): void {
    this.hideTip();
    this.root?.remove();
  }

  /** The frame's root, once mounted (the in-game book hangs its own
   *  listeners and classes here). */
  get element(): HTMLElement {
    return this.root;
  }

  // ---- navigation ----------------------------------------------------------

  /** Open page `i` (a click on the strip, a ledger line, an Amend link). */
  goTo(i: number): void {
    if (i < 0 || i >= this.pages.length || i === this.index) return;
    if (i > this.reach) {
      this.say('Turn the earlier pages first.', 'err', false);
      return;
    }
    if (!this.visible(i)) return;
    this.turnTo(i);
  }

  back(): void {
    const j = this.step(this.index, -1);
    if (j >= 0) this.turnTo(j);
  }

  /** Next: the page must stand; the last page forges. */
  next(): void {
    if (this.forging || this.turning) return;
    const issues = this.page.issues(this.ctx);
    if (issues.length > 0) {
      this.refuse(issues);
      return;
    }
    this.revealed.delete(this.page.id);
    this.visited.add(this.page.id);
    const j = this.step(this.index, 1);
    if (j < 0) {
      void this.host.forge();
      return;
    }
    this.reach = Math.max(this.reach, j);
    this.turnTo(j);
  }

  /** Show the page's refusals: red fields, the footer in the note. */
  private refuse(issues: PageIssue[]): void {
    this.revealed.add(this.page.id);
    this.visited.add(this.page.id);
    const footer = issues.find((x) => x.footer)?.footer ?? MORE_INK;
    this.note = { text: footer, kind: 'err', fromNext: true };
    this.draw('inplace');
  }

  /**
   * The forge's own check: every visible page before the last must still
   * stand (Amend allows edits after validation). Bounces to the first page
   * that does not, shows its refusals and returns false.
   */
  checkAll(): boolean {
    for (let i = 0; i < this.pages.length - 1; i++) {
      if (!this.visible(i)) continue;
      const issues = this.pages[i].issues(this.ctx);
      if (issues.length === 0) continue;
      this.reach = Math.max(this.reach, i);
      this.index = i;
      this.draw('turn');
      this.refuse(issues);
      return false;
    }
    return true;
  }

  /** The forge is sending: the gold button reads "The forge is lit…". */
  setForging(on: boolean): void {
    this.forging = on;
    this.drawFoot();
  }

  /** Speak in the validation note (null clears it). */
  say(text: string | null, kind: NoteKind = 'err', fromNext = false): void {
    this.note = text ? { text, kind, fromNext } : null;
    this.drawNote();
  }

  private turnTo(j: number): void {
    if (this.turning) return;
    const dir = j > this.index ? 1 : -1;
    const swap = (): void => {
      this.index = j;
      this.note = null;
      this.hideTip();
      this.draw('turn');
    };
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduce) {
      swap();
      this.focusTitle();
      return;
    }
    this.turning = true;
    const ps = [this.pl, this.pr];
    for (const x of ps) {
      x.style.setProperty('--bk-sx', `${-10 * dir}px`);
      x.classList.add('bk-out');
    }
    window.setTimeout(() => {
      swap();
      for (const x of ps) {
        x.classList.remove('bk-out');
        x.style.setProperty('--bk-sx2', `${10 * dir}px`);
        x.classList.add('bk-in-start');
      }
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          for (const x of ps) x.classList.remove('bk-in-start');
          this.turning = false;
        }),
      );
      this.focusTitle();
    }, TURN_MS);
  }

  private focusTitle(): void {
    this.pl.querySelector<HTMLElement>('.bk-ttl')?.focus({ preventScroll: true });
  }

  private rollDice(): void {
    const filled = this.host.rollPage(this.page.id);
    this.revealed.delete(this.page.id);
    this.note = {
      text: filled.length ? `Fate filled ${joinAnd(filled)}.` : 'Nothing was empty — fate left your words alone.',
      kind: 'ok',
      fromNext: false,
    };
    this.draw('inplace');
  }

  // ---- drawing -------------------------------------------------------------

  /** An in-place redraw ('all') or the left page + foot only ('left'). */
  redraw(scope: 'all' | 'left'): void {
    if (scope === 'left') {
      this.host.normalise();
      this.settleNote();
      this.drawLeft();
      this.drawFoot();
      this.drawNote();
      return;
    }
    this.draw('inplace');
  }

  /** A refusal note from Next goes quiet once the page stands again. */
  private settleNote(): void {
    if (this.note?.fromNext && this.page.issues(this.ctx).length === 0) this.note = null;
  }

  private draw(mode: 'turn' | 'inplace' | 'turn-leaf'): void {
    this.host.normalise();
    if (!this.visible(this.index)) {
      // The page vanished under the reader (the faith lost its household):
      // fall back to the nearest page that still stands.
      const j = this.step(this.index, -1);
      this.index = j >= 0 ? j : Math.max(0, this.step(this.index, 1));
    }
    if (mode !== 'turn') this.settleNote();
    this.visited.add(this.page.id);

    // Keep the reader's place: focus (by key) and the right page's scroll.
    const active = document.activeElement as HTMLElement | null;
    const key = active && this.root.contains(active) ? active.dataset.bkKey ?? null : null;
    let sel: [number | null, number | null] | null = null;
    if (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement) {
      try {
        sel = [active.selectionStart, active.selectionEnd];
      } catch {
        sel = null;
      }
    }
    const scroll = mode === 'inplace' ? this.rbody?.scrollTop ?? 0 : 0;
    this.removePops();

    this.drawLeft();
    this.drawRight();
    this.drawFoot();
    this.drawNote();

    if (this.rbody) this.rbody.scrollTop = scroll;
    if (key && mode !== 'turn') {
      const n = this.root.querySelector<HTMLElement>(`[data-bk-key="${cssEscape(key)}"]`);
      if (n && n.getAttribute('aria-disabled') !== 'true') {
        n.focus({ preventScroll: true });
        if (sel && (n instanceof HTMLInputElement || n instanceof HTMLTextAreaElement)) {
          try {
            n.setSelectionRange(sel[0], sel[1]);
          } catch {
            /* a field that takes no selection */
          }
        }
      }
    }
  }

  private drawLeft(): void {
    const page = this.page;
    const ctx = this.ctx;
    this.pl.innerHTML = '';
    const inner = el('div', 'bk-in');
    const title = el('h1', 'bk-ttl', page.title);
    title.tabIndex = -1;
    const div = el('div', 'bk-div');
    div.append(el('i'), icon('lozenge'), el('i'));
    const passage = typeof page.passage === 'function' ? page.passage(ctx) : page.passage;
    const kicker =
      page.kicker === undefined ? `Chapter ${page.chapter}` : typeof page.kicker === 'function' ? page.kicker(ctx) : page.kicker;
    inner.append(el('div', 'bk-kick', kicker), title, div, el('p', 'bk-passage', passage));

    if (page.left) {
      inner.append(page.left(ctx));
    } else {
      const m = page.margin?.(ctx);
      if (m) {
        const g = el('div', 'bk-gloss');
        g.append(el('h4', undefined, m.heading));
        const gb = el('div', 'bk-gb');
        if (m.title) gb.append(el('b', undefined, m.title));
        if (m.text) gb.append(m.text);
        if (m.bullets?.length) {
          const ul = el('ul');
          for (const b of m.bullets) ul.append(el('li', undefined, b));
          gb.append(ul);
        }
        g.append(gb);
        inner.append(g);
      }
      inner.append(this.ledger());
    }
    this.pl.append(el('div', 'bk-rh', this.host.chrome?.head ?? 'Forge a New World'), inner);

    // Roll the Dice — fills only what is empty on this page.
    if (this.host.chrome?.dice === false) return;
    const last = this.index === this.pages.length - 1;
    const can = !last && this.host.canRollPage(page.id);
    const dice = button('bk-dice', 'dice');
    dice.append(icon('die'), el('span', undefined, 'Roll the Dice'));
    dice.dataset.tip = last
      ? 'Nothing is left to roll — the charter is complete.'
      : can
        ? 'Fills only what is still empty on this page; it never overwrites what you typed.'
        : 'Nothing on this page is empty for fate to fill — what you leave is fate’s already.';
    setDisabled(dice, !can);
    onClick(dice, () => this.rollDice());
    this.pl.append(dice);
  }

  /** "Set down so far": the chapters before this one (up to five). */
  private ledger(): HTMLElement {
    const box = el('div', 'bk-ledger');
    box.append(el('h4', undefined, 'Set down so far'));
    const lines: HTMLElement[] = [];
    for (let k = 0; k < this.index; k++) {
      if (!this.visible(k)) continue;
      const line = this.pages[k].ledger?.(this.ctx);
      if (!line) continue;
      const b = button('bk-lr', `ledger:${this.pages[k].id}`);
      // The whole line, then where it leads: a long one is clamped on the page.
      // The row is `display: contents` (no box of its own, so a tip anchored
      // to it lands in the window's corner): the tip rides its dt and dd.
      const tip = `${line.text} — turn back to ${this.pages[k].title}`;
      b.dataset.tip = tip;
      const dt = el('dt', undefined, line.label);
      const dd = el('dd', undefined, line.text);
      dt.dataset.tip = tip;
      dd.dataset.tip = tip;
      b.append(dt, dd);
      const target = k;
      onClick(b, () => this.goTo(target));
      lines.push(b);
    }
    const shown = lines.slice(-5);
    if (shown.length) {
      const dl = el('dl');
      dl.append(...shown);
      box.append(dl);
    } else {
      box.append(el('div', 'bk-empty', 'A blank page — nothing is written yet.'));
    }
    return box;
  }

  private drawRight(): void {
    const page = this.page;
    const ctx = this.ctx;
    this.pr.innerHTML = '';
    const inner = el('div', 'bk-in');
    let leaf: string | undefined;
    if (page.leaves?.length) {
      leaf = this.leafOf.get(page.id);
      if (!leaf || !page.leaves.some((l) => l.id === leaf)) leaf = page.leaves[0].id;
      const tabs = el('div', 'bk-leaves');
      tabs.setAttribute('role', 'tablist');
      for (const l of page.leaves) {
        tabs.append(
          tab({
            label: l.label,
            tally: l.tally?.(ctx) ?? null,
            bad: l.bad?.(ctx) ?? false,
            on: l.id === leaf,
            key: `leaf:${page.id}:${l.id}`,
            onClick: () => ctx.setLeaf(l.id),
          }),
        );
      }
      inner.append(tabs);
    }
    const body = el('div', 'bk-rbody');
    const content = page.right(ctx, leaf);
    content.classList.add('bk-rpage');
    body.append(content);
    inner.append(body);
    this.rbody = body;
    body.addEventListener('scroll', () => this.markMore(), { passive: true });
    const note = el('div', 'bk-vnote');
    note.setAttribute('role', 'status');
    note.setAttribute('aria-live', 'polite');
    this.pr.append(el('div', 'bk-rh', page.part), inner, note);
    this.fitDense();
  }

  /**
   * A crowded page tightens itself (only the tokens shrink) before it
   * scrolls; a small window may still scroll it — vertically, never sideways.
   * Measured again once the bundled fonts have loaded (the fallback faces
   * set taller) and when the window changes size.
   */
  private fitDense(): void {
    const inner = this.pr.querySelector<HTMLElement>('.bk-in');
    const body = this.rbody;
    if (!inner || !body) return;
    const scroll = body.scrollTop;
    inner.classList.remove('bk-dense');
    if (body.scrollHeight > body.clientHeight + 1) inner.classList.add('bk-dense');
    body.scrollTop = scroll;
    this.markMore();
  }

  /** A page cut at the fold fades out at its foot (the scroll cue the old
   *  wizard never had), until the reader reaches the end. */
  private markMore(): void {
    const b = this.rbody;
    if (b) b.classList.toggle('bk-more', b.scrollTop + b.clientHeight < b.scrollHeight - 2);
  }

  private drawNote(): void {
    const n = this.pr.querySelector<HTMLElement>('.bk-vnote');
    if (!n) return;
    n.innerHTML = '';
    n.classList.toggle('bk-ok', this.note?.kind === 'ok');
    if (this.note) n.append(icon(this.note.kind === 'err' ? 'flag' : 'lozenge'), el('span', undefined, this.note.text));
    this.pr.classList.toggle('bk-hasnote', !!this.note);
  }

  private drawFoot(): void {
    this.foot.innerHTML = '';
    // A page that owns the foot (the Span's Turning, its Chronicle).
    if (this.page.foot) {
      this.foot.append(this.page.foot(this.ctx));
      return;
    }
    const last = this.index === this.pages.length - 1;

    const left = el('div', 'bk-fl');
    const back = button('bk-btn bk-ghost', 'nav:back');
    back.append(icon('chev-l'), el('span', undefined, 'Back'));
    setDisabled(back, this.step(this.index, -1) < 0 || this.forging);
    onClick(back, () => this.back());
    left.append(back);

    const strip = el('nav', 'bk-strip');
    strip.setAttribute('aria-label', 'Chapters');
    for (const g of this.host.chrome?.groups ?? (GROUP_ORDER as readonly string[])) {
      const members = this.pages.map((p, i) => ({ p, i })).filter(({ p }) => p.group === g);
      if (members.length === 0) continue;
      const grp = el('div', 'bk-grp');
      grp.append(el('span', 'bk-gl', g));
      const gi = el('div', 'bk-gi');
      for (const { p, i } of members) {
        const st = this.pageState(i);
        const b = button(`bk-fi bk-${st}`, `folio:${p.id}`);
        b.append(p.chapter, el('i', 'bk-pip'));
        b.setAttribute('aria-label', `Chapter ${p.chapter}, ${p.title}`);
        if (st === 'cur') b.setAttribute('aria-current', 'page');
        b.dataset.tip = `${p.title}${
          st === 'lock' ? ' — turn the earlier pages first'
            : st === 'skip' ? ' — nothing to settle under your faith'
              : st === 'bad' ? ' — needs attention'
                : st === 'done' ? ' — done' : ''
        }`;
        setDisabled(b, st === 'lock' || st === 'skip');
        onClick(b, () => this.goTo(i));
        gi.append(b);
      }
      grp.append(gi);
      strip.append(grp);
    }

    const right = el('div', 'bk-fr');
    let nextBtn: HTMLButtonElement;
    if (last) {
      nextBtn = button('bk-btn bk-gold', 'nav:forge');
      const ch = this.host.chrome;
      nextBtn.append(
        icon('seal'),
        el('span', undefined, this.forging ? ch?.finishBusy ?? 'The forge is lit…' : ch?.finish ?? 'Forge the World'),
      );
    } else {
      nextBtn = button('bk-btn bk-next', 'nav:next');
      nextBtn.append(el('span', undefined, 'Next'), icon('chev-r'));
    }
    setDisabled(nextBtn, this.forging);
    onClick(nextBtn, () => this.next());
    right.append(nextBtn);

    this.foot.append(left, strip, right);
  }

  private pageState(i: number): 'cur' | 'lock' | 'skip' | 'bad' | 'done' | 'open' {
    if (i === this.index) return 'cur';
    if (!this.visible(i)) return 'skip';
    if (i > this.reach) return 'lock';
    const p = this.pages[i];
    if (!this.visited.has(p.id)) return 'open';
    if (p.issues(this.ctx).length > 0) return 'bad';
    return p.complete(this.ctx) ? 'done' : 'open';
  }

  // ---- events: tooltip, popovers --------------------------------------------

  private wireRoot(): void {
    const r = this.root;
    r.addEventListener('mouseover', (e) => {
      const t = (e.target as HTMLElement).closest?.<HTMLElement>('[data-tip]');
      if (t && r.contains(t)) this.showTip(t);
      else this.hideTip();
    });
    r.addEventListener('mouseleave', () => this.hideTip());
    r.addEventListener('focusin', (e) => {
      const t = (e.target as HTMLElement).closest?.<HTMLElement>('[data-tip]');
      if (t && (e.target as HTMLElement).matches(':focus-visible')) this.showTip(t);
    });
    r.addEventListener('focusout', () => this.hideTip());
    // An open popover takes the first Escape (MenuManager lets it through).
    r.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && r.querySelector('.bk-pop:not([hidden])')) {
        e.preventDefault();
        e.stopPropagation();
        this.removePops();
      }
    });
  }

  /** Popovers are transient DOM: a redraw, a page turn or Escape closes them. */
  private removePops(): void {
    this.root?.querySelectorAll('.bk-pop').forEach((p) => p.remove());
  }

  private showTip(t: HTMLElement): void {
    const text = t.dataset.tip;
    if (!text) {
      this.hideTip();
      return;
    }
    const tip = this.tip;
    tip.textContent = text;
    tip.classList.add('bk-show');
    const w = tip.offsetWidth;
    const z = w ? tip.getBoundingClientRect().width / w || 1 : 1;
    const r = t.getBoundingClientRect();
    const h = tip.offsetHeight;
    let x = (r.left + r.width / 2) / z - w / 2;
    let y = r.top / z - h - 8;
    if (y < 6) y = r.bottom / z + 8;
    x = Math.max(8, Math.min(window.innerWidth / z - w - 8, x));
    tip.style.left = `${x.toFixed(1)}px`;
    tip.style.top = `${y.toFixed(1)}px`;
  }

  private hideTip(): void {
    this.tip?.classList.remove('bk-show');
  }
}

// ---- small helpers -----------------------------------------------------------

/** Write `value` at a dotted path inside `obj`, making plain objects on the way. */
function setPath(obj: Record<string, unknown>, path: string, value: unknown): void {
  const keys = path.split('.');
  const lastKey = keys.pop()!;
  let o: Record<string, unknown> = obj;
  for (const k of keys) {
    if (o[k] == null || typeof o[k] !== 'object') o[k] = {};
    o = o[k] as Record<string, unknown>;
  }
  o[lastKey] = value;
}

function joinAnd(xs: string[]): string {
  return xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;
}

function cssEscape(s: string): string {
  return typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(s) : s.replace(/["\\]/g, '\\$&');
}
