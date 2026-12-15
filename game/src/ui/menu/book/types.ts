/**
 * THE WIZARD BOOK — the contracts (plans/wizard-book.md, "Client").
 *
 * The wizard is a book of eleven pages, ONE FILE PER PAGE under ./pages/, so
 * builders can own pages in parallel. A page never touches another page's
 * state: everything it knows is in `ctx.draft` (the NewWorldRequest the forge
 * is sent) and `ctx.options` (GET /api/wizard/options), and everything it
 * changes it changes through the draft (`ctx.set` or a direct write followed
 * by `ctx.redraw()`).
 *
 * The shell (BookShell.ts) draws the frame, the left page (kicker, title,
 * drop-cap passage, the margin gloss, the "Set down so far" ledger, Roll the
 * Dice), the leaf tabs, the folio strip, Back / Next and the validation note.
 * A page supplies its metadata and its right page.
 */
import type { NewWorldRequest, WizardOptions } from '../../../net/WorldsAPI';

export type PageId =
  | 'realm'
  | 'faith'
  | 'lord'
  | 'consort'
  | 'household'
  | 'family'
  | 'kin'
  | 'soul'
  | 'body'
  | 'tastes'
  | 'seal';

/** The folio strip's six labelled groups. */
export type PageGroup = 'World' | 'Ruler' | 'House' | 'Soul' | 'Looks' | 'Seal';

/**
 * WHAT A BOOK IS ABOUT. The shell is the wizard's, and every type below
 * defaults to the wizard's book; another book (the Span's, in-game) names its
 * own draft, options, page ids and strip groups here. Types only: nothing at
 * run time changes for the wizard.
 */
export interface BookKind {
  draft: unknown;
  options: unknown;
  id: string;
  group: string;
}

/** The new-world wizard's book (the default everywhere). */
export interface WizardBook extends BookKind {
  draft: NewWorldRequest;
  options: WizardOptions;
  id: PageId;
  group: PageGroup;
}

/**
 * One thing that stops a page from standing. `message` is the INLINE text
 * shown under the field (`fieldId`) once the reader has pressed Next — the
 * exact words the old validateStep used ('a world must bear a name').
 * `footer` is the line the shell prints in the validation note; when no issue
 * on the page carries one, the shell prints MORE_INK ('The page wants more
 * ink — see the marked fields.'). Build footers with ./validation.ts so the
 * words never drift.
 */
export interface PageIssue {
  message: string;
  fieldId?: string;
  footer?: string;
}

/** A leaf tab on the right page (e.g. the Soul's Character / Buried truths /
 *  Your story). `tally` is the small italic count beside the label; `bad`
 *  puts the red flag on the tab instead. */
export interface PageLeaf<B extends BookKind = WizardBook> {
  id: string;
  label: string;
  tally?(ctx: PageCtx<B>): string | null;
  bad?(ctx: PageCtx<B>): boolean;
}

/** The marginal gloss under the passage: a small-caps heading, then a bold
 *  small-caps title, a line of text and optional diamond-marked bullets. */
export interface PageMargin {
  heading: string;
  title?: string;
  text?: string;
  bullets?: string[];
}

/** One line of the left page's "Set down so far" ledger. */
export interface LedgerLine {
  label: string;
  text: string;
}

export interface Page<B extends BookKind = WizardBook> {
  id: B['id'];
  /** Roman numeral, fixed: I..XI. Never renumbered when a page hides. */
  chapter: string;
  /** The big small-caps title on the left page ("The Realm"). */
  title: string;
  /** The right page's running head ("Part I · The World"). */
  part: string;
  /** The folio-strip group this chapter sits under. */
  group: B['group'];
  /** The small-caps kicker over the title. Omit for "Chapter <chapter>"
   *  (the wizard's every page). */
  kicker?: string | ((ctx: PageCtx<B>) => string);
  /** The left page's italic passage; its first letter becomes the gilt drop
   *  capital. A function when the words depend on the draft. */
  passage: string | ((ctx: PageCtx<B>) => string);
  /** The gloss under the passage. Omit (or return null) for none. */
  margin?(ctx: PageCtx<B>): PageMargin | null;
  /** This page's line in LATER pages' "Set down so far" ledger. */
  ledger?(ctx: PageCtx<B>): LedgerLine | null;
  /** Leaf tabs on the right page; the shell draws them and remembers the
   *  open one per page. `right()` is handed the open leaf's id. */
  leaves?: PageLeaf<B>[];
  /** A page that owns its left page below the passage (the Kin's genogram,
   *  the Seal's switches). It REPLACES the margin gloss and the ledger; the
   *  kicker, title, passage and Roll the Dice stay the shell's. */
  left?(ctx: PageCtx<B>): HTMLElement;
  /**
   * The right page's body. Rebuilt on every redraw — build it from the
   * draft, never keep DOM between calls. The shell gives the returned
   * element the class `bk-rpage` (a flex column that fills the page, so a
   * widgets.ruleNote() appended last sits at the page's foot). A popover is
   * an element with class `bk-pop` (position: fixed; place it with
   * widgets.placeBeside): the shell removes every `.bk-pop` on a redraw, a
   * page turn and the first Escape, so keep no "open" state of your own
   * that outlives a redraw.
   */
  right(ctx: PageCtx<B>, leaf?: string): HTMLElement;
  /** True when the page holds everything it needs (the folio pip fills). */
  complete(ctx: PageCtx<B>): boolean;
  /** What stops the page (see PageIssue). Empty = the page stands. Next
   *  refuses while this is non-empty; the forge re-checks every page. */
  issues(ctx: PageCtx<B>): PageIssue[];
  /** False hides the page: Next skips it and the folio strikes it through.
   *  (The Household page hides when the faith keeps one wife and no
   *  concubines.) Omit = always visible. */
  visible?(ctx: PageCtx<B>): boolean;
  /** A page that owns the book's foot (a one-page book whose foot is its one
   *  action: the Span's Turning and Chronicle). It REPLACES Back, the folio
   *  strip and Next. Omit = the shell's foot (the wizard's every page). */
  foot?(ctx: PageCtx<B>): HTMLElement;
}

/** Field ids the per-field dice know (a die rerolls THAT field, even when
 *  it is filled). */
export type DiceField = 'world_name' | 'capital_name' | 'first_name' | 'spouse_name' | 'dynasty';

export interface PageCtx<B extends BookKind = WizardBook> {
  /** The request the forge will be sent — the one source of truth. */
  readonly draft: B['draft'];
  readonly options: B['options'];
  /**
   * Write one draft value by dotted path ('player.gender',
   * 'map.num_counties', 'world_faith_mix') and redraw in place. The path is
   * relative to the draft.
   */
  set(path: string, value: unknown): void;
  /**
   * Rebuild the book in place: the right page keeps its scroll and focus.
   * 'left' rebuilds only the left page and the foot (for a text field that
   * must not lose its caret while the ledger follows its words).
   */
  redraw(scope?: 'all' | 'left'): void;
  /** The issues the reader has been SHOWN on this page (after a refused Next
   *  or a bounced forge) — mark these fields red. Empty until then. */
  issues(): PageIssue[];
  /** Turn the right page to another leaf of this page. */
  setLeaf(id: string): void;
  /** Turn to another page (only pages already reached open). */
  go(pageId: B['id']): void;
  /** Speak in the validation note ('ok' gold, 'err' rubric); null clears. */
  say(text: string | null, kind?: 'ok' | 'err'): void;
  dice: {
    /** The small die beside a field: rerolls THAT field. */
    rollField(field: DiceField): void;
    /** The left page's Roll the Dice: fills only what is still empty on this
     *  page; never overwrites what the reader typed. */
    rollPage(): void;
  };
  /** The uiScale applied to #menu (1 = 100%). */
  readonly uiScale: number;
}
