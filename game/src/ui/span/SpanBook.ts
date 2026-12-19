/**
 * THE SPAN BOOK (plans/the-span.md §1-2, §5-7) — the wait of a day or more,
 * as three moments of one book, the world wizard's own (BookShell), mounted
 * in-game in #ui:
 *
 *   THE INTENT     I The Span (how long, what wakes him, "while you are
 *                  away") · II Your Pursuits (1-3 slots) · III The Seal
 *                  ("Let the Days Turn"). A refusal is said, and no seal.
 *   THE TURNING    left: a calendar that turns (SpanCalendar); right: the
 *                  chronicle so far, newest first. One POST /api/span/step
 *                  per day, driven from here; "Stop here" ends it at the
 *                  day's end. A wake stops the days: a letter opens over the
 *                  book (Read the Letter / Later), the rest ask Attend / Carry on.
 *   THE CHRONICLE  the model's opening paragraph (or nothing), then the
 *                  leaves: Your pursuits · Your house · The realm · The wider
 *                  world · Awaiting your answer (the Letters window's chips).
 *
 * THE SERVER IS THE STORE. A span outlives the client (§5): on boot and on
 * every open the book asks /api/span/intent and opens on the Turning (held,
 * or on its wake) or on a Chronicle not yet read. Nothing here decides an
 * outcome or writes a word a soul speaks — every line in the chronicle is
 * the server's; the words here are the book's own narration and labels.
 *
 * THE CLOCK. While a span is open the overlay's clock is claimed (runTick /
 * runWait refuse), `body.span-live` greys Save and Load in the pause menu,
 * and `body.span-book-open` freezes the room's idle pulse. Escape during the
 * Turning is the pause menu's: the stepping waits while `body.menu-open`.
 */
import type {
  BackendAPI,
  CalendarPayload,
  PendingAnswer,
  SpanBeginResult,
  SpanChronicle,
  SpanHeadline,
  SpanIntent,
  SpanLedger,
  SpanOpen,
  SpanPursuit,
  SpanConception,
  SpanFeltMove,
  SpanHouseLine,
  SpanNews,
  SpanPursuitLine,
  SpanTowardAsk,
  SpanSlotPick,
  SpanStepResult,
  SpanWake,
  SpanWakeKey,
} from '../../net/BackendAPI';
import { BookShell } from '../menu/book/BookShell';
import type { BookKind, Page, PageCtx, PageIssue, PageLeaf } from '../menu/book/types';
import { el } from '../menu/dom';
import { button, icon, link, onClick, pills, plate, section, setDisabled, stepper, toggle } from '../menu/book/widgets';
import { iconSvg } from '../icons';
import { portraitEl } from '../portrait';
import { isoOf } from '../CalendarSheet';
import { answerChipsHtml, kindLabel, sealFace, type LetterPanel } from '../LetterPanel';
import { openAnswerByLetter } from '../orderByLetter';
import { announceTimeAdvance } from '../../core/timeBus';
import { settings } from '../../core/settings';
import { SpanCalendar, countWord, dayWords, ordOfIso, shortDay, ymdOfOrd } from './SpanCalendar';

// ---------------------------------------------------------------------------
// the host: what the overlay lends the book
// ---------------------------------------------------------------------------

export interface SpanHost {
  readonly api: BackendAPI;
  readonly letters: LetterPanel;
  /** The doors of the "while you are away" ledger. */
  openCouncil(): void;
  openEconomy(): void;
  openMilitary(): void;
  /** bf1105: a news line's detail - the Deeds window at that deed. */
  openDeed(deedId: string): void;
  /** The HUD's plaque (ISO date, "HH:MM"). */
  setClock(date: string, time: string): void;
  /** A line in the chronicle's margin. */
  pushEvent(text: string): void;
  /** Claim the world's clock for the span: runTick / runWait refuse while
   *  it is held. False when a wait or tick is already under way. */
  claimClock(): boolean;
  releaseClock(): void;
}

type SpanPageId = 'span' | 'pursuits' | 'seal' | 'turning' | 'chronicle';
type SpanGroup = 'The Span' | 'Pursuits' | 'Seal' | 'Turning' | 'Chronicle';

interface SpanDraft {
  days: number;
  /** One per slot the length allows; null = "let the days take care of
   *  themselves". */
  slots: (SpanSlotPick | null)[];
  wakes: Record<SpanWakeKey, boolean>;
}

interface SpanView {
  intent: SpanIntent | null;
}

interface SpanKind extends BookKind {
  draft: SpanDraft;
  options: SpanView;
  id: SpanPageId;
  group: SpanGroup;
}

type SpanCtx = PageCtx<SpanKind>;
type SpanPage = Page<SpanKind>;

type Phase = 'turning' | 'held' | 'wake' | 'writing' | 'error';

interface TurnState {
  span: SpanOpen;
  /** The ordinal the world stands on now. */
  cur: number;
  done: number;
  headlines: SpanHeadline[];
  wake: SpanWake | null;
  phase: Phase;
  stopAsked: boolean;
  error: string;
}

type WakeChoice = 'carry' | 'stop';

/** bf1105: the debug numbers show with Show rolls or the debug dossier (as the parley's do). */
function debugNums(): boolean {
  return !!(settings.current.showRolls || settings.current.debugDossier);
}

function movesText(ms: SpanFeltMove[] | undefined): string {
  return (ms ?? [])
    .map((m) => `${m.stat} ${m.moved > 0 ? '+' : ''}${m.moved}${m.moved !== m.asked ? ` (of ${m.asked > 0 ? '+' : ''}${m.asked})` : ''}`)
    .join(', ');
}

/** bf1105 (debug): each baby beat - with whom, the chance, and whether a child came of it. */
function conceptionsDebug(rows: SpanConception[]): HTMLElement {
  const ul = el('ul', 'sb-lines sb-dbg');
  for (const r of rows) {
    const what = r.pursuit === 'be_intimate' ? 'intimate' : 'for a child';
    const how = r.no_roll ? `no roll (${r.no_roll})` : r.conceived ? 'CONCEIVED' : 'no child';
    ul.append(el('li', undefined, `Week ${r.beat}: ${r.partner_name} (${what}), ${Math.round(r.p * 1000) / 10}% - ${how}`));
  }
  return ul;
}

/** bf1105 (debug): the House list with each line's two-way feelings beneath it. */
function houseDebug(house: string[], rows: SpanHouseLine[]): HTMLElement {
  const by = new Map(rows.map((r) => [r.line, r] as const));
  const ul = el('ul', 'sb-lines sb-lines-lg');
  for (const x of house) {
    const li = el('li', undefined, x);
    const r = by.get(x);
    if (r && r.pair.length) {
      li.append(el('div', 'sb-dbg', `[${r.pair.map((p) => `${p.from} \u2192 ${p.to} ${p.stat} ${p.delta > 0 ? '+' : ''}${p.delta}`).join(' \u00b7 ')}]`));
    }
    ul.append(li);
  }
  if (!house.length) ul.append(el('li', 'bk-note sb-quiet-p', 'Nothing to set down.'));
  return ul;
}

/** bf1105: a resumed span's headlines with the servants' word re-attached (matched by text). */
function withNews(hs: SpanHeadline[], news: SpanNews[] | undefined): SpanHeadline[] {
  const by = new Map((news ?? []).map((n) => [n.text, n] as const));
  return hs.map((h) => (h.news || !by.has(h.text) ? { ...h } : { ...h, news: by.get(h.text) }));
}

// ---------------------------------------------------------------------------
// words
// ---------------------------------------------------------------------------

const WAKES: { key: SpanWakeKey; label: string }[] = [
  { key: 'letter', label: 'A letter needing my answer' },
  { key: 'summons', label: 'My liege’s summons to war' },
  { key: 'war', label: 'A war touching my realm' },
  { key: 'kin', label: 'A death or birth in my family' },
  { key: 'appointment', label: 'An appointment I have made' },
  // bf1104 (user 11-04: 'the span skips right over meetings and moots')
  { key: 'council', label: 'A sitting of my council' },
  { key: 'moot', label: 'My moot, when it sits' },
  { key: 'health', label: 'My own sickness or capture' },
];

const LENGTH_NAMES: Record<number, string> = {
  1: 'a day',
  3: 'three days',
  7: 'a week',
  14: 'a fortnight',
  30: 'a month',
  90: 'a season',
};

const SLOT_NAMES = ['The First', 'The Second', 'The Third'];

/** Kinds the server wakes with that are NOT an answer awaited. */
const PLAIN_WAKES = new Set([
  'letter', 'summons', 'war', 'war_declared_on_me', 'kin_death', 'kin_birth', 'appointment', 'imprisoned', 'sickened',
  'council', 'moot', 'vampire_thirst', 'fledgling_frenzy',
]);

/** Below this the day's cell has no time to light (ms per stepped day). */
const PACE_MS = 420;

const SEEN_KEY = 'sovereign.span.seen';

function cap(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function sentence(s: string): string {
  const t = cap((s ?? '').trim());
  return !t || /[.!?…]$/.test(t) ? t : `${t}.`;
}

function lengthWords(days: number): string {
  return LENGTH_NAMES[days] ?? `${countWord(days)} days`;
}

/** "A Fortnight Past" / "Five Days Past" — the Chronicle's title. */
function pastTitle(days: number): string {
  const w = lengthWords(Math.max(1, days));
  return `${w.split(' ').map(cap).join(' ')} Past`;
}

function hhmm(min: number): string {
  const m = ((Math.round(min) % 1440) + 1440) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

function reducedMotion(): boolean {
  return !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => window.setTimeout(r, ms));
}

/** A house icon (icons.ts) in the book's own icon box. */
function houseIcon(name: string, cls = ''): HTMLSpanElement {
  const s = el('span', `bk-ico${cls ? ` ${cls}` : ''}`);
  s.innerHTML = iconSvg(name);
  return s;
}

function seenIds(): string[] {
  try {
    const raw = localStorage.getItem(SEEN_KEY);
    const v = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

function markSeen(id: string): void {
  if (!id) return;
  try {
    const ids = seenIds().filter((x) => x !== id);
    ids.push(id);
    localStorage.setItem(SEEN_KEY, JSON.stringify(ids.slice(-40)));
  } catch {
    /* private window: the Chronicle may be offered again — harmless */
  }
}

function wakeTitle(w: SpanWake): string {
  switch (w.kind) {
    case 'letter':
      return 'A letter has come';
    case 'summons':
      return 'Your liege summons you';
    case 'war_declared_on_me':
      return 'War is declared upon you';
    case 'war':
      return 'War';
    case 'kin_death':
      return 'A death in your family';
    case 'kin_birth':
      return 'A birth in your house';
    case 'appointment':
      return 'An appointment is at hand';
    case 'imprisoned':
      return 'Taken prisoner';
    case 'sickened':
      return 'Illness';
    case 'vampire_thirst':
      return 'Your blood-thirst grows urgent';
    case 'fledgling_frenzy':
      return w.may_carry_on ? 'Your fledgling grows desperate' : 'A night attack in the keep';
    default:
      return `${kindLabel(w.kind)} awaits your answer`;
  }
}

function wakeIcon(w: SpanWake): string {
  switch (w.kind) {
    case 'letter':
      return 'letter';
    case 'summons':
    case 'war':
    case 'war_declared_on_me':
      return 'swords';
    case 'kin_death':
      return 'weep';
    case 'kin_birth':
      return 'heart';
    case 'appointment':
      return 'chair';
    case 'imprisoned':
      return 'keep';
    case 'sickened':
    case 'vampire_thirst':
    case 'fledgling_frenzy':
      return 'moon';
    default:
      return 'scroll';
  }
}

/** A wake the Letters window answers and resumes on close: only carryable wakes. */
export function isLetterWake(w: SpanWake): boolean {
  return (w.kind === 'letter' || !PLAIN_WAKES.has(w.kind)) && w.may_carry_on;
}

// ---------------------------------------------------------------------------
// the book
// ---------------------------------------------------------------------------

export class SpanBook {
  private host: SpanHost | null = null;
  private shell: BookShell<SpanKind> | null = null;
  private mode: 'intent' | 'turning' | 'chronicle' | null = null;
  private opening = false;
  private sealing = false;

  private draft: SpanDraft = { days: 1, slots: [null], wakes: defaultWakes() };
  private readonly view: SpanView = { intent: null };
  /** The target filter typed on each slot's leaf. */
  private readonly filters = new Map<number, string>();

  // the Turning
  private turn: TurnState | null = null;
  private running = false;
  private cal: SpanCalendar | null = null;
  private turnRight: HTMLElement | null = null;
  private wakeEl: HTMLElement | null = null;
  private listEl: HTMLElement | null = null;
  private countEl: HTMLElement | null = null;
  private footEl: HTMLElement | null = null;
  private wakeResolve: ((c: WakeChoice) => void) | null = null;
  private clockHeld = false;

  // the Chronicle
  private chron: SpanChronicle | null = null;
  private pending: PendingAnswer[] | null = null;
  private answerNote: { inst: string; text: string; ok: boolean } | null = null;
  private readonly onLettersChanged = (): void => { if (this.mode === 'chronicle') void this.loadPending(); };

  constructor(private readonly parent: HTMLElement) {
    window.addEventListener('keydown', (e) => this.onKey(e), true);
    // The Journal's "Spans" list: reread a Chronicle.
    window.addEventListener('sovereign:open-span-chronicle', ((e: CustomEvent<{ id?: string }>) => {
      const id = e.detail?.id;
      if (id) void this.openChronicle(id);
    }) as EventListener);
    (window as SpanFixtureHost).__spanFixture = (mode, payload) => this.fixture(mode, payload);
    (window as SpanFixtureHost).__spanOpen = (days) => void this.openIntent(days ?? 7);
  }

  connect(host: SpanHost): void {
    this.host = host;
  }

  isOpen(): boolean {
    return !!this.shell;
  }

  /** Is a span open on the server, as far as the book knows? */
  isLive(): boolean {
    return document.body.classList.contains('span-live');
  }

  // ---- the doors -----------------------------------------------------------

  /** The Wait menu's door: open the Intent at `days` (or resume an open
   *  span / show an unread Chronicle first). */
  async openIntent(days = 1): Promise<void> {
    if (!this.host || this.opening) return;
    if (this.turn) return;
    this.opening = true;
    try {
      const intent = await this.fetchIntent();
      if (!intent) {
        this.host.pushEvent('(The book of days could not be opened — is the backend awake?)');
        return;
      }
      if (this.resumeFrom(intent)) return;
      this.enterIntent(intent, days);
    } finally {
      this.opening = false;
    }
  }

  /** Boot: a span outlives the client (§5) — reopen it, or its unread
   *  Chronicle. Says nothing when there is neither. */
  async resume(): Promise<void> {
    if (!this.host || this.opening || this.shell) return;
    this.opening = true;
    try {
      const intent = await this.fetchIntent();
      if (intent) this.resumeFrom(intent);
    } finally {
      this.opening = false;
    }
  }

  /** The Journal's door: reread one span's Chronicle. */
  async openChronicle(id: string): Promise<void> {
    if (!this.host || this.turn) return;
    try {
      const r = await this.host.api.spanChronicle(id);
      if (r.ok && r.chronicle) this.enterChronicle(r.chronicle, false);
    } catch (err) {
      console.warn('[span] chronicle unread:', err);
    }
  }

  private async fetchIntent(): Promise<SpanIntent | null> {
    try {
      return await this.host!.api.spanIntent();
    } catch (err) {
      console.warn('[span] intent unread:', err);
      return null;
    }
  }

  /** An open span, or an unread Chronicle, comes before a new Intent. */
  private resumeFrom(intent: SpanIntent): boolean {
    const open = intent.open_span;
    if (open && open.status === 'open') {
      this.view.intent = intent;
      this.enterTurning(open, intent.day ?? null, false);
      return true;
    }
    const last = (intent.history ?? [])[(intent.history ?? []).length - 1];
    if (last && last.id && !seenIds().includes(last.id)) {
      this.enterChronicle(last, true);
      return true;
    }
    return false;
  }

  close(): void {
    if (this.mode === 'turning') return; // the Turning ends by Stop, never by a ✕
    this.teardown();
  }

  private teardown(): void {
    // closed without Go: the household's prepared choices are thrown away (Go adopts them
    // and leaves 'intent' through enterTurning, never through here)
    window.removeEventListener('sovereign:letters-changed', this.onLettersChanged);
    if (this.mode === 'intent') this.cancelPrepare();
    this.shell?.destroy();
    this.shell = null;
    this.mode = null;
    document.body.classList.remove('span-book-open');
  }

  // ---- mounting --------------------------------------------------------------

  private mount(
    mode: 'intent' | 'turning' | 'chronicle',
    pages: SpanPage[],
    start: SpanPageId,
    chrome: { head: string; aria: string; groups: SpanGroup[]; closable: boolean },
    reachAll = false,
  ): void {
    this.shell?.destroy();
    this.mode = mode;
    const shell = new BookShell<SpanKind>({
      draft: this.draft,
      options: this.view,
      pages,
      chrome: {
        head: chrome.head,
        ariaLabel: chrome.aria,
        groups: chrome.groups,
        finish: 'Let the Days Turn',
        finishBusy: 'The days begin to turn…',
        dice: false,
        rootClass: `sb-root sb-${mode}${chrome.closable ? ' sb-closable' : ''}`,
      },
      normalise: () => this.normalise(),
      rollField: () => undefined,
      rollPage: () => [],
      canRollPage: () => false,
      forge: () => this.seal(),
    });
    this.shell = shell;
    shell.mount(this.parent, start, reachAll);
    document.body.classList.add('span-book-open');
    window.addEventListener('sovereign:letters-changed', this.onLettersChanged);
    // Keys typed IN the book reach its fields and stop there: nothing in the
    // world beneath hears them (Escape is the window handlers', see onKey).
    shell.element.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') e.stopPropagation();
    });
    const book = shell.element.querySelector('.bk-book');
    if (book && chrome.closable) {
      const x = button('sb-close', 'sb:close');
      x.setAttribute('aria-label', 'Close the book');
      x.dataset.tip = 'Close the book (Esc)';
      x.textContent = '✕';
      onClick(x, () => this.close());
      book.append(x);
    }
    // A press on the scrim beside the book closes a closable book.
    shell.element.addEventListener('pointerdown', (e) => {
      if (e.target === shell.element && chrome.closable) this.close();
    });
  }

  /** The draft stays in order before every draw: as many slots as the
   *  length allows, a target only where the pursuit takes one. */
  private normalise(): void {
    const d = this.draft;
    d.days = Math.max(1, Math.min(90, Math.round(d.days) || 1));
    const n = this.slotsFor(d.days);
    while (d.slots.length < n) d.slots.push(null);
    if (d.slots.length > n) d.slots.length = n;
    if (this.mode === 'intent') this.schedulePrepare();
  }

  /** bf1105 (user 11-04): while the book is open the household is already deciding what
   *  they will set themselves to (POST /api/span/prepare), so Go never waits on them. The
   *  days name the span's dates in their prompt: a change asks again, once the lord stops
   *  turning the dial. Go adopts the batch; closing the book throws it away. */
  private prepTimer: number | null = null;
  private preparedDays = 0;
  /** The prepare request in flight: Go waits for it (review 11-04: a seal racing a slow
   *  prepare had the late batch replace Go's own, or orphan a batch on the dialogue slot). */
  private prepInFlight: Promise<unknown> | null = null;
  private schedulePrepare(): void {
    if (this.prepTimer !== null) window.clearTimeout(this.prepTimer);
    this.prepTimer = window.setTimeout(() => {
      this.prepTimer = null;
      const days = this.draft.days;
      if (this.mode !== 'intent' || !this.host || this.sealing || days === this.preparedDays) return;
      if (this.view.intent?.refusal) return;
      this.preparedDays = days;
      const req = this.host.api.spanPrepare(days).catch((err) => {
        this.preparedDays = 0;
        console.warn('[span] prepare failed:', err);
      });
      this.prepInFlight = req;
      void req.finally(() => {
        if (this.prepInFlight === req) this.prepInFlight = null;
      });
    }, 600);
  }

  private cancelPrepare(): void {
    if (this.prepTimer !== null) {
      window.clearTimeout(this.prepTimer);
      this.prepTimer = null;
    }
    if (!this.preparedDays) return;
    this.preparedDays = 0;
    this.host?.api.spanCancelPrepare().catch((err) => console.warn('[span] cancel prepare failed:', err));
  }

  /** Slots by length, from the server's table: the smallest listed length
   *  at or above `days` (span_tables.slots_for steps at exactly those). */
  private slotsFor(days: number): number {
    const table = this.view.intent?.slots ?? {};
    const lengths = Object.keys(table)
      .map(Number)
      .filter((n) => Number.isFinite(n))
      .sort((a, b) => a - b);
    const at = lengths.find((n) => n >= days);
    const v = at !== undefined ? table[String(at)] : lengths.length ? table[String(lengths[lengths.length - 1])] : 1;
    return Math.max(1, Math.min(3, Number(v) || 1));
  }

  private pursuit(id: string | null | undefined): SpanPursuit | null {
    if (!id) return null;
    return this.view.intent?.pursuits.find((p) => p.id === id) ?? null;
  }

  // =========================================================================
  // THE INTENT
  // =========================================================================

  private enterIntent(intent: SpanIntent, days: number, start: SpanPageId = 'span', reachAll = false): void {
    this.view.intent = intent;
    const wakes = defaultWakes();
    for (const w of WAKES) if (typeof intent.wakes?.[w.key] === 'boolean') wakes[w.key] = intent.wakes[w.key];
    this.draft = { days: Math.max(1, Math.min(90, Math.round(days) || 1)), slots: [], wakes };
    this.filters.clear();
    this.normalise();
    this.mount(
      'intent',
      this.intentPages(),
      start,
      {
        head: 'The Span',
        aria: 'The Span: let the days turn',
        groups: ['The Span', 'Pursuits', 'Seal'],
        closable: true,
      },
      reachAll,
    );
    this.preparedDays = 0;
    this.schedulePrepare();
  }

  private todayOrd(): number {
    const i = this.view.intent;
    return i?.day ?? ordOfIso(i?.date) ?? 0;
  }

  private intentPages(): SpanPage[] {
    const self = this;
    const refusal = this.view.intent?.refusal ?? null;

    const spanPage: SpanPage = {
      id: 'span',
      chapter: 'I',
      title: 'The Span',
      part: 'Part I · How Long',
      group: 'The Span',
      passage: (ctx) => {
        const today = this.todayOrd();
        const now = today ? `It is ${dayWords(today, true)}.` : 'The days stand ready to turn.';
        if (refusal) return `${now} The days cannot turn just now: ${refusal}.`;
        const wake = today ? ` you will wake on ${dayWords(today + ctx.draft.days)}` : ' you will wake';
        return `${now} Let ${lengthWords(ctx.draft.days)} pass and${wake}, the house having gone about its business, unless something rouses you sooner.`;
      },
      left: () => this.awayLedger(),
      right: (ctx) => this.lengthPage(ctx),
      complete: () => true,
      issues: (ctx) =>
        ctx.draft.days >= 1 && ctx.draft.days <= 90
          ? []
          : [{ message: 'Between one and ninety days.', fieldId: 'days', footer: 'A span runs between one and ninety days.' }],
      ledger: (ctx) => ({ label: 'The span', text: cap(lengthWords(ctx.draft.days)) }),
    };

    const pursuitsPage: SpanPage = {
      id: 'pursuits',
      chapter: 'II',
      title: 'Your Pursuits',
      part: 'Part II · What You Will Try',
      group: 'Pursuits',
      passage: (ctx) => {
        const n = ctx.draft.slots.length;
        return `What will you set yourself to while the days pass? ${cap(lengthWords(ctx.draft.days))} allows ${countWord(n)} pursuit${n === 1 ? '' : 's'}; leave one empty and the days take care of themselves.`;
      },
      margin: () => ({
        heading: 'In the margin',
        title: 'How the days are read',
        text: 'Each pursuit is tried again and again as the days turn, and the dice weigh your skill and the regard of those you aim at. The odds are told in words; what comes of it is written in the Chronicle.',
      }),
      get leaves(): PageLeaf<SpanKind>[] {
        return self.draft.slots.map((_, i) => ({
          id: `s${i}`,
          label: self.draft.slots.length === 1 ? 'Your Pursuit' : SLOT_NAMES[i] ?? `Slot ${i + 1}`,
          tally: (ctx: SpanCtx) => self.pursuit(ctx.draft.slots[i]?.pursuit)?.label ?? 'empty',
          bad: (ctx: SpanCtx) => ctx.issues().some((x) => x.fieldId === `slot${i}`),
        }));
      },
      right: (ctx, leaf) => this.slotPage(ctx, Number((leaf ?? 's0').slice(1)) || 0),
      complete: () => true,
      issues: (ctx) => {
        const out: PageIssue[] = [];
        ctx.draft.slots.forEach((s, i) => {
          const p = this.pursuit(s?.pursuit);
          if (p && this.targeted(p) && !s?.target) {
            out.push({
              message: 'Name whom this pursuit aims at.',
              fieldId: `slot${i}`,
              footer: 'A pursuit that aims at someone wants a name.',
            });
          }
        });
        // The same pursuit toward the same soul twice is one pursuit, not two (report
        // 20261104-001541). The same pursuit at two different souls stays allowed.
        const seen = new Set<string>();
        ctx.draft.slots.forEach((s, i) => {
          const p = this.pursuit(s?.pursuit);
          if (!p || !s) return;
          const key = `${s.pursuit}|${s.target ?? ''}`;
          if (seen.has(key)) {
            out.push({
              message: 'You have set this down already.',
              fieldId: `slot${i}`,
              footer: this.targeted(p)
                ? 'The same pursuit toward the same soul is one pursuit, not two. Choose another, or another soul.'
                : 'The same pursuit twice is one pursuit, not two. Choose another.',
            });
          }
          seen.add(key);
        });
        return out;
      },
      ledger: (ctx) => {
        const chosen = ctx.draft.slots
          .map((s) => this.pursuit(s?.pursuit)?.label)
          .filter((x): x is string => !!x);
        return { label: 'Pursuits', text: chosen.length ? chosen.join(' · ') : 'The days take care of themselves' };
      },
    };

    const sealPage: SpanPage = {
      id: 'seal',
      chapter: 'III',
      title: 'The Seal',
      part: 'Part III · Let the Days Turn',
      group: 'Seal',
      passage: (ctx) => {
        const today = this.todayOrd();
        if (refusal) return `Not now. ${sentence(refusal)} When that is done, open the book again.`;
        const until = today ? `until ${dayWords(today + ctx.draft.days, true)}` : 'until the span is spent';
        return `Seal it, and the days will turn — the house about its business, the world at its own pace — ${until}, or until something wakes you.`;
      },
      right: (ctx) => this.sealSummary(ctx),
      complete: () => true,
      issues: () => [],
    };
    if (refusal) {
      sealPage.foot = () => {
        const wrap = el('div', 'sb-foot');
        const left = el('div', 'bk-fl');
        const back = button('bk-btn bk-ghost', 'nav:back');
        back.append(icon('chev-l'), el('span', undefined, 'Back'));
        onClick(back, () => this.shell?.back());
        left.append(back);
        const mid = el('div', 'sb-fm');
        mid.append(el('span', 'sb-refused', `The days cannot turn: ${refusal}.`));
        const right = el('div', 'bk-fr');
        const shut = button('bk-btn bk-next', 'sb:shut');
        shut.append(el('span', undefined, 'Close the Book'));
        onClick(shut, () => this.close());
        right.append(shut);
        wrap.append(left, mid, right);
        return wrap;
      };
    }
    return [spanPage, pursuitsPage, sealPage];
  }

  private targeted(p: SpanPursuit): boolean {
    return p.targets.length > 0 || !!p.unavailable;
  }

  // ---- page I: how long, what wakes him ------------------------------------

  private vampireThirstBanner(intent: SpanIntent | null | undefined, days: number): HTMLElement | null {
    const serverWarn = (intent?.vampire_thirst_warning ?? '').trim();
    const safe =
      typeof intent?.vampire_safe_days === 'number' && Number.isFinite(intent.vampire_safe_days)
        ? Math.max(0, Math.floor(intent.vampire_safe_days))
        : null;
    // When server supplies `vampire_safe_days`, evaluate live against the chosen span length so
    // short safe spans (days <= safe) stay quiet while longer spans (days > safe) warn clearly.
    if (safe !== null) {
      if (days <= safe) return null;
      const body =
        safe === 0
          ? serverWarn
            ? sentence(serverWarn)
            : 'Your blood-thirst is already pressing. The span will wake early once thirst turns urgent so you must hunt in person.'
          : `At ${lengthWords(days)}, your blood will hold for about ${countWord(safe)} day${safe === 1 ? '' : 's'}; the span will wake early once thirst turns urgent so you must hunt in person.`;
      const p = plate('The blood will not wait', body);
      p.classList.add('bk-q', 'sb-vamp-warn');
      p.setAttribute('role', 'status');
      return p;
    }
    if (!serverWarn) return null;
    const p = plate('The blood will not wait', sentence(serverWarn));
    p.classList.add('bk-q', 'sb-vamp-warn');
    p.setAttribute('role', 'status');
    return p;
  }

  private lengthPage(ctx: SpanCtx): HTMLElement {
    const page = el('div');
    const intent = ctx.options.intent;
    const refusal = intent?.refusal ?? null;
    if (refusal) {
      const p = plate('The days cannot turn now', `${sentence(refusal)} The book will open again when you are free of it.`);
      p.classList.add('sb-refusal');
      page.append(p);
      page.lastElementChild?.classList.add('bk-q');
    }
    const lengths = (intent?.spans?.length ? intent.spans : [1, 3, 7, 14, 30, 90]).filter((n) => n >= 1 && n <= 90);
    const days = ctx.draft.days;
    const n = this.slotsFor(days);
    const row = el('div', 'sb-len');
    row.append(
      pills<string>({
        items: lengths.map((d) => ({ value: String(d), label: cap(lengthWords(d)) })),
        value: lengths.includes(days) ? String(days) : null,
        onPick: (v) => ctx.set('days', Number(v)),
        key: 'days',
        ariaLabel: 'How long',
      }),
    );
    const exact = el('div', 'sb-exact');
    exact.append(
      el('span', 'sb-exact-l', 'or exactly'),
      stepper({
        value: days,
        min: 1,
        max: 90,
        onChange: (v) => ctx.set('days', v),
        onRefuse: (msg) => ctx.say(msg),
        key: 'days-n',
        ariaLabel: 'Days',
        small: true,
      }),
      el('span', 'sb-exact-l', days === 1 ? 'day' : 'days'),
    );
    row.append(exact);
    page.append(
      section({
        label: 'How long',
        body: row,
        note: `${cap(lengthWords(days))} — ${countWord(n)} pursuit${n === 1 ? '' : 's'} to set yourself to.`,
      }),
    );
    const vampWarn = this.vampireThirstBanner(intent, days);
    if (vampWarn) page.append(vampWarn);

    const grid = el('div', 'sb-wakes');
    for (const w of WAKES) {
      const r = el('div', 'sb-wk');
      r.append(
        el('span', 'sb-wk-l', w.label),
        toggle({
          on: ctx.draft.wakes[w.key],
          onChange: (v) => {
            ctx.draft.wakes[w.key] = v;
            ctx.redraw();
          },
          key: `wake:${w.key}`,
          ariaLabel: w.label,
        }),
      );
      grid.append(r);
    }
    page.append(
      section({
        label: 'Wake me for',
        body: grid,
        note: 'A war declared upon you wakes you whatever you set here; so does a summons you may not ignore.',
      }),
    );
    return page;
  }

  /** The left page of chapter I: the "while you are away" ledger, read-only,
   *  each part with the door to the book that owns it. */
  private awayLedger(): HTMLElement {
    const box = el('div', 'sb-away');
    box.append(el('h4', undefined, 'While you are away'));
    const L: SpanLedger | undefined = this.view.intent?.while_away;
    const today = this.todayOrd();
    const nowMin = today * 1440 + (this.view.intent?.time ?? 0);
    const endMin = nowMin + this.draft.days * 1440;
    const body = el('div', 'sb-away-body');
    const group = (title: string, door: { label: string; open: () => void } | null, rows: HTMLElement[]): void => {
      if (!rows.length) return;
      const g = el('div', 'sb-aw');
      const h = el('div', 'sb-aw-h');
      h.append(el('span', undefined, title));
      if (door) h.append(link(door.label, door.open, `door:${title}`));
      g.append(h, ...rows);
      body.append(g);
    };
    const line = (ico: string, text: string, when: string, warn = false): HTMLElement => {
      const r = el('div', `sb-aw-r${warn ? ' sb-warn' : ''}`);
      r.append(houseIcon(ico), el('span', 'sb-aw-t', text));
      if (when) r.append(el('span', 'sb-aw-w', when));
      r.title = when ? `${text} — ${when}` : text;
      return r;
    };
    const inDays = (n: number): string => (n <= 0 ? 'today' : n === 1 ? 'tomorrow' : `in ${countWord(n)} days`);
    const h = this.host;
    if (L) {
      group(
        'Missions under way',
        h ? { label: 'The Council', open: () => h.openCouncil() } : null,
        L.missions.map((m) =>
          line('council', `${m.label}${m.officer_name ? ` — ${m.officer_name}` : ''}`, `due ${inDays(m.days_left)}`),
        ),
      );
      group(
        'Works building',
        h ? { label: 'The Economy', open: () => h.openEconomy() } : null,
        L.works.map((w) =>
          line(
            'keep',
            `${w.name} at ${w.county_name}`,
            w.weeks_left <= 0 ? 'all but done' : `${countWord(w.weeks_left)} week${w.weeks_left === 1 ? '' : 's'} to go`,
          ),
        ),
      );
      group(
        'Wars',
        h ? { label: 'The Military', open: () => h.openMilitary() } : null,
        L.wars.map((w) => line('swords', w.line, w.declared_on_me ? 'upon you' : '', w.declared_on_me)),
      );
      group(
        'On the road',
        h ? { label: 'Your Letters', open: () => h.letters.openHome() } : null,
        L.instruments.map((x) =>
          line(
            x.dir === 'out' ? 'send' : 'letter',
            `${kindLabel(x.kind)}${x.dir === 'out' ? ' of yours' : ' riding to you'}`,
            `arrives ${inDays(x.days_left)}`,
          ),
        ),
      );
      group(
        'Appointments',
        null,
        L.appointments.map((a) => {
          const inside = a.abs <= endMin;
          const woken = this.draft.wakes.appointment;
          const what = a.with_name || 'An appointment';
          const when = inside ? (woken ? `${a.when} — you will be woken` : `${a.when} — you will miss it`) : a.when;
          return line('chair', cap(what), when, inside && !woken);
        }),
      );
      if (L.pending_trip) {
        group('A journey', null, [line('travel', 'A journey waits to set out', 'it will wait on your return')]);
      }
    }
    if (!body.childElementCount) {
      body.append(el('div', 'bk-empty', L ? 'Nothing of yours is under way.' : 'The ledger could not be read.'));
    }
    box.append(body);
    return box;
  }

  // ---- page II: one slot ------------------------------------------------------

  private slotPage(ctx: SpanCtx, i: number): HTMLElement {
    const page = el('div');
    const pursuits = ctx.options.intent?.pursuits ?? [];
    const slot = ctx.draft.slots[i] ?? null;
    const chosen = this.pursuit(slot?.pursuit);
    const shown = ctx.issues().filter((x) => x.fieldId === `slot${i}`);

    // The pursuits, by family, in the server's order.
    const families: string[] = [];
    for (const p of pursuits) if (!families.includes(p.family)) families.push(p.family);
    const fams = el('div', 'sb-fams');
    const pick = (id: string): void => {
      const p = this.pursuit(id);
      if (!p) {
        ctx.draft.slots[i] = null;
      } else {
        const keep = slot?.pursuit === id ? slot.target : '';
        const only = p.targets.length === 1 ? p.targets[0].id : '';
        ctx.draft.slots[i] = { pursuit: id, target: keep || only };
      }
      ctx.redraw();
    };
    for (const fam of families) {
      const row = el('div', 'sb-fam');
      row.append(el('span', 'sb-fam-l', fam));
      row.append(
        pills<string>({
          items: pursuits
            .filter((p) => p.family === fam)
            .map((p) => ({
              value: p.id,
              label: p.label,
              disabled: !!p.unavailable,
              // a targeted pursuit's odds are the chosen soul's, never the first target's
              tip: p.unavailable
                ? cap(p.unavailable)
                : `${
                    this.targeted(p)
                      ? cap(p.targets.find((t) => t.id === slot?.target && slot?.pursuit === p.id)?.odds_word ||
                          'the odds turn on whom you choose')
                      : cap(p.odds_word)
                  }${p.cost_word ? ` · ${p.cost_word}` : ''}`,
            })),
          value: slot?.pursuit ?? null,
          onPick: pick,
          key: `slot${i}:p`,
          small: true,
          ariaLabel: fam,
        }),
      );
      fams.append(row);
    }
    const none = el('div', 'sb-fam sb-fam-none');
    none.append(el('span', 'sb-fam-l', ''));
    none.append(
      pills<string>({
        items: [{ value: '', label: 'Let the days take care of themselves' }],
        value: chosen ? null : '',
        onPick: () => pick(''),
        key: `slot${i}:none`,
        small: true,
      }),
    );
    fams.append(none);
    if (!pursuits.length) fams.append(el('p', 'bk-note', 'No pursuit is open to you now.'));
    page.append(section({ label: 'Set yourself to', body: fams }));

    if (chosen && this.targeted(chosen)) {
      const targets = chosen.targets;
      const body: Node[] = [];
      const filter = (this.filters.get(i) ?? '').trim().toLowerCase();
      if (targets.length > 12) {
        const find = el('input', 'bk-txt sb-find');
        find.type = 'text';
        find.placeholder = 'Find a name…';
        find.value = this.filters.get(i) ?? '';
        find.dataset.bkKey = `slot${i}:find`;
        find.addEventListener('input', () => {
          this.filters.set(i, find.value);
          ctx.redraw();
        });
        find.addEventListener('keydown', (e) => e.stopPropagation());
        body.push(find);
      }
      // the one already chosen stays in sight whatever the search says: a pick the filter hid
      // still rode into the seal with no chip lit to show it
      const shownTargets = targets.filter(
        (t) => !filter || t.name.toLowerCase().includes(filter) || t.id === slot?.target,
      );
      const base = this.host?.api.base ?? '';
      const box = el('div', `sb-targets${targets.length > 12 ? ' sb-scroll' : ''}`);
      box.append(
        pills<string>({
          items: shownTargets.map((t) => ({
            value: t.id,
            label: t.name,
            bad: shown.length > 0,
            // the odds against each soul on hover, before the pick
            tip: t.odds_word ? `${cap(t.odds_word)}${t.why ? ` — ${t.why}` : ''}` : undefined,
            // the face the lord knows them by (a 404 leaves the initials or house arms)
            lead: portraitEl(t.id, t.name, false, { base, px: 22 }),
          })),
          value: slot?.target || null,
          onPick: (v) => {
            ctx.draft.slots[i] = { pursuit: chosen.id, target: v };
            ctx.redraw();
          },
          key: `slot${i}:t`,
          small: true,
          ariaLabel: 'Toward whom',
        }),
      );
      if (!shownTargets.length) box.append(el('p', 'bk-note', 'No name you know answers to that.'));
      body.push(box);
      page.append(
        section({
          label: 'Toward whom',
          body,
          error: shown[0]?.message ?? null,
          note: 'Only those you know by name are listed.',
        }),
      );
    }

    if (chosen) {
      const target = chosen.targets.find((t) => t.id === slot?.target);
      // Before he seals: how likely, why, and what a bad week costs (user 11-03: "approximate
      // roughly how difficult a task would be before a player confirms"). Words, never numbers.
      const needsWhom = this.targeted(chosen) && !target;
      const text =
        (needsWhom
          ? 'Choose whom — the odds turn on their regard of you.'
          : `Your chances${target ? ` with ${target.name}` : ''} — ${target?.odds_word || chosen.odds_word}.` +
            (target?.why ? ` ${sentence(target.why)}` : '')) +
        (chosen.risk_line ? ` ${sentence(chosen.risk_line)}` : '') +
        (chosen.cost_word
          ? ` It will cost you ${chosen.cost_word}.`
          : /but the days\.?$/.test(chosen.risk_line ?? '')
            ? ''          // 'Nothing is lost ... but the days' already said it (Argon 11-03)
            : ' It costs nothing but the days.');
      const p = plate(chosen.label + (target ? ` — ${target.name}` : ''), text);
      p.classList.add('bk-q', 'sb-odds');
      page.append(p);
    }
    return page;
  }

  // ---- page III: the seal --------------------------------------------------

  private sealSummary(ctx: SpanCtx): HTMLElement {
    const page = el('div');
    const intent = ctx.options.intent;
    if (intent?.refusal) {
      const p = plate('The days cannot turn now', `${sentence(intent.refusal)} Nothing is sealed.`);
      p.classList.add('bk-q', 'sb-refusal');
      page.append(p);
      return page;
    }
    const today = this.todayOrd();
    const dl = el('dl', 'sb-sum');
    const put = (dt: string, dd: Node | string): void => {
      const d = el('dd');
      d.append(dd);
      dl.append(el('dt', undefined, dt), d);
    };
    put(
      'The span',
      `${cap(lengthWords(ctx.draft.days))}${today ? ` — from ${dayWords(today)} to ${dayWords(today + ctx.draft.days, true)}` : ''}`,
    );
    const ul = el('ul', 'sb-lines');
    ctx.draft.slots.forEach((s) => {
      const p = this.pursuit(s?.pursuit);
      const t = p?.targets.find((x) => x.id === s?.target);
      const li = el('li');
      if (!p) {
        li.append(el('span', 'sb-quiet', 'The days take care of themselves'));
      } else {
        li.append(el('b', undefined, p.label));
        if (t) li.append(` — ${t.name}`);
        li.append(el('span', 'sb-quiet', ` · ${t?.odds_word || p.odds_word}${p.cost_word ? ` · ${p.cost_word}` : ''}`));
      }
      ul.append(li);
    });
    put(ctx.draft.slots.length === 1 ? 'Your pursuit' : 'Your pursuits', ul);
    const on = WAKES.filter((w) => ctx.draft.wakes[w.key]).map((w) => lowerFirst(w.label));
    const off = WAKES.filter((w) => !ctx.draft.wakes[w.key]).map((w) => lowerFirst(w.label));
    put('Wake me for', on.length ? cap(joinAnd(on)) : 'Nothing — you will sleep through all of it');
    if (off.length && on.length) put('Sleep through', cap(joinAnd(off)));
    const L = intent?.while_away;
    if (L) {
      const bits: string[] = [];
      const add = (n: number, one: string, many: string): void => {
        if (n) bits.push(`${countWord(n)} ${n === 1 ? one : many}`);
      };
      add(L.missions.length, 'mission', 'missions');
      add(L.works.length, 'work', 'works');
      add(L.wars.length, 'war', 'wars');
      add(L.instruments.length, 'letter on the road', 'letters on the road');
      add(L.appointments.length, 'appointment', 'appointments');
      put('Under way', bits.length ? cap(joinAnd(bits)) : 'Nothing of yours');
    }
    const q = el('div', 'bk-q');
    q.append(dl);
    page.append(q);
    const vampWarn = this.vampireThirstBanner(intent, ctx.draft.days);
    if (vampWarn) page.append(vampWarn);
    const note = el('p', 'bk-note sb-seal-note', 'Once sealed, the days turn one by one; you may stop them at any dawn.');
    page.append(note);
    return page;
  }

  /** Let the Days Turn. BookShell.next() already refuses while forging, and
   *  forging is set before the first await: a double click seals once. */
  private async seal(): Promise<void> {
    const host = this.host;
    if (!host || this.sealing || this.mode !== 'intent') return;
    const intent = this.view.intent;
    if (!intent || intent.refusal) return;
    this.sealing = true;
    this.shell?.setForging(true);
    const slots = this.draft.slots.map((s) => (s && s.pursuit ? { pursuit: s.pursuit, target: s.target || '' } : null));
    let r: SpanBeginResult;
    try {
      // a prepare still being built server-side finishes first, so Go adopts it rather than
      // racing it (and a debounced one not yet sent is simply not sent)
      if (this.prepTimer !== null) {
        window.clearTimeout(this.prepTimer);
        this.prepTimer = null;
      }
      if (this.prepInFlight) await this.prepInFlight.catch(() => undefined);
      r = await host.api.spanBegin(this.draft.days, slots, { ...this.draft.wakes });
    } catch (err) {
      console.error('[span] begin failed:', err);
      r = { ok: false, reason: 'the book could not be sealed — is the backend awake?' };
    } finally {
      this.sealing = false;
    }
    if (this.mode !== 'intent') return;
    if (r.ok && r.span) {
      if (this.prepTimer !== null) window.clearTimeout(this.prepTimer);
      this.prepTimer = null;
      this.preparedDays = 0;   // adopted by Go: never cancelled
      this.enterTurning(r.span, this.todayOrd() || null, true);
      return;
    }
    if (r.open_span && r.open_span.status === 'open') {
      this.enterTurning(r.open_span, null, false);
      return;
    }
    this.shell?.setForging(false);
    this.shell?.say(sentence(r.reason || r.error || 'the days would not turn'), 'err');
  }

  // =========================================================================
  // THE TURNING
  // =========================================================================

  /** Open on the Turning. `autoRun`: straight from the seal (the days turn
   *  at once); a resumed span is HELD until the lord says turn on. */
  private enterTurning(span: SpanOpen, todayOrd: number | null, autoRun: boolean): void {
    const host = this.host;
    if (!host) return;
    if (!this.clockHeld) this.clockHeld = host.claimClock();
    document.body.classList.add('span-live');
    const cur = todayOrd ?? span.start_day + span.done;
    const t: TurnState = {
      span,
      cur,
      done: span.done,
      headlines: withNews(span.headlines ?? [], span.news),
      wake: span.wake ?? null,
      phase: span.wake ? 'wake' : autoRun ? 'turning' : 'held',
      stopAsked: false,
      error: '',
    };
    this.turn = t;
    this.cal = new SpanCalendar({ startOrd: span.start_day, days: span.days, cur, done: span.done });
    this.buildTurnRight();
    this.footEl = el('div', 'sb-foot');
    const days = span.days;
    const page: SpanPage = {
      id: 'turning',
      chapter: '',
      kicker: 'The Span',
      title: 'The Days Turn',
      part: 'The Chronicle So Far',
      group: 'Turning',
      passage: () => {
        const from = dayWords(span.start_day);
        const to = dayWords(span.start_day + days, true);
        return days === 1
          ? `One day, from ${from} to ${to}. The house goes about its business; what news comes will find you here.`
          : `${cap(lengthWords(days))}, from ${from} to ${to}. The house goes about its business; what news comes will find you here.`;
      },
      left: () => {
        const w = el('div', 'sb-calwrap');
        if (this.cal) w.append(this.cal.el);
        return w;
      },
      right: () => this.turnRight ?? el('div'),
      foot: () => this.footEl ?? el('div'),
      complete: () => true,
      issues: () => [],
    };
    this.mount('turning', [page], 'turning', {
      head: 'The Span',
      aria: 'The days turning',
      groups: ['Turning'],
      closable: false,
    });
    this.paintTurn();
    void this.loadMarks(span);
    if (t.phase !== 'held') void this.run();
  }

  private async loadMarks(span: SpanOpen): Promise<void> {
    const api = this.host?.api;
    if (!api) return;
    const out: CalendarPayload[] = [];
    try {
      let from = span.start_day;
      let left = span.days + 1;
      while (left > 0) {
        const n = Math.min(62, left);
        out.push(await api.calendar(isoOf(ymdOfOrd(from)), n));
        from += n;
        left -= n;
      }
    } catch (err) {
      console.warn('[span] calendar marks unread:', err);
    }
    if (this.turn?.span.id === span.id && out.length) this.cal?.setMarks(out);
  }

  private buildTurnRight(): void {
    const right = el('div', 'sb-turn');
    this.wakeEl = el('div', 'sb-wake');
    this.wakeEl.setAttribute('role', 'alert');
    const head = el('div', 'bk-ql');
    head.append(el('span', 'bk-lab', 'Tidings, newest first'));
    this.countEl = el('span', 'bk-tag');
    head.append(this.countEl);
    this.listEl = el('ol', 'sb-news');
    this.listEl.setAttribute('aria-live', 'polite');
    right.append(this.wakeEl, head, this.listEl);
    this.turnRight = right;
    for (const h of this.turn?.headlines ?? []) this.addHeadline(h, false);
  }

  private addHeadline(h: SpanHeadline, flourish: boolean): void {
    const list = this.listEl;
    if (!list) return;
    list.querySelector('.sb-news-empty')?.remove();
    const li = el('li', `sb-hl${flourish ? ' sb-hl-new' : ''}${h.news ? ' sb-hl-news' : ''}`);
    li.append(el('span', 'sb-hl-d', shortDay(h.day)), el('span', 'sb-hl-t', h.text));
    if (h.news) this.armNewsLine(li, h.news);
    list.prepend(li);
    if (flourish) window.setTimeout(() => li.classList.remove('sb-hl-new'), 1600);
  }

  /** bf1105 (user 11-04): a servant's word is a line that opens - who told him, all of what
   *  they said, and the door to where its detail lives (the deed in the Deeds window; a war in
   *  the military book). A second click folds it again. */
  private armNewsLine(li: HTMLElement, n: SpanNews): void {
    li.tabIndex = 0;
    li.setAttribute('role', 'button');
    li.setAttribute('aria-expanded', 'false');
    li.title = 'Open the word';
    const toggle = (): void => {
      const open = li.querySelector('.sb-hl-more');
      if (open) {
        open.remove();
        li.setAttribute('aria-expanded', 'false');
        return;
      }
      const more = el('div', 'sb-hl-more');
      if (n.teller) more.append(el('div', 'sb-hl-who', `Told you by ${n.teller}.`));
      for (const f of n.facts ?? []) more.append(el('div', 'sb-hl-fact', f));
      const doors = el('div', 'sb-hl-doors');
      const door = (label: string, go: () => void): void => {
        const b = el('button', 'bk-link sb-hl-door', label) as HTMLButtonElement;
        b.type = 'button';
        b.addEventListener('click', (e) => {
          e.stopPropagation();
          go();
        });
        doors.append(b);
      };
      if (n.deed_id) door('Open it in your deeds', () => this.host?.openDeed(n.deed_id!));
      if (n.war_id || n.kind === 'war' || n.kind === 'kin_war') door('Open the military book', () => this.host?.openMilitary());
      if (doors.childElementCount) more.append(doors);
      li.append(more);
      li.setAttribute('aria-expanded', 'true');
    };
    li.addEventListener('click', toggle);
    li.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        toggle();
      }
    });
  }

  /** Repaint the Turning's changeable parts in place (never the calendar,
   *  never the list — those move day by day on their own). */
  private paintTurn(): void {
    const t = this.turn;
    if (!t) return;
    if (this.countEl) {
      const n = t.headlines.length;
      this.countEl.textContent = n ? `${countWord(n)} so far` : '';
    }
    if (this.listEl && !this.listEl.childElementCount) {
      this.listEl.append(el('li', 'sb-news-empty', 'No word has come yet.'));
    }
    this.paintWake();
    this.paintFoot();
  }

  private paintWake(): void {
    const box = this.wakeEl;
    const t = this.turn;
    if (!box || !t) return;
    box.replaceChildren();
    box.className = 'sb-wake';
    if (t.phase === 'wake' && t.wake) {
      const w = t.wake;
      box.classList.add('sb-on', w.may_carry_on ? 'sb-may' : 'sb-must');
      const seal = el('span', 'sb-wake-seal');
      seal.innerHTML = iconSvg(wakeIcon(w));
      const words = el('div', 'sb-wake-w');
      words.append(
        el('div', 'sb-wake-k', wakeTitle(w)),
        el('div', 'sb-wake-t', w.text),
        el(
          'div',
          'sb-wake-n',
          isLetterWake(w)
            ? 'The days are stayed while you read. Answer it now, or let it wait in your satchel.'
            : w.may_carry_on
              ? 'The days are stayed. Attend to it, or let them turn on.'
              : 'This cannot wait: the days stop here.',
        ),
      );
      box.append(seal, words);
    } else if (t.phase === 'writing') {
      box.classList.add('sb-on', 'sb-writing');
      const q = houseIcon('quill', 'sb-quill');
      box.append(q, el('div', 'sb-wake-t', 'The chronicler sets the days down…'));
    } else if (t.phase === 'error') {
      box.classList.add('sb-on', 'sb-err');
      box.append(icon('flag'), el('div', 'sb-wake-t', t.error));
    } else if (t.phase === 'held') {
      box.classList.add('sb-on', 'sb-held');
      box.append(
        icon('lozenge'),
        el(
          'div',
          'sb-wake-t',
          `The span stands open: ${countWord(t.done)} of ${countWord(t.span.days)} day${t.span.days === 1 ? '' : 's'} have turned. Let them turn on, or stop here.`,
        ),
      );
    }
  }

  private paintFoot(): void {
    const f = this.footEl;
    const t = this.turn;
    if (!f || !t) return;
    f.replaceChildren();
    const left = el('div', 'bk-fl');
    const mid = el('div', 'sb-fm');
    const right = el('div', 'bk-fr');
    const btn = (cls: string, key: string, label: string, ico: string | null, fn: () => void): HTMLButtonElement => {
      const b = button(cls, key);
      if (ico) b.append(ico === 'seal' ? icon('seal') : houseIcon(ico));
      b.append(el('span', undefined, label));
      onClick(b, fn);
      return b;
    };
    const stop = (cls: string): HTMLButtonElement =>
      btn(cls, 'sb:stop', 'Stop here', 'halt', () => this.askStop());
    switch (t.phase) {
      case 'turning': {
        const s = stop('bk-btn sb-stop');
        if (t.stopAsked) {
          s.querySelector('span:last-child')!.textContent = 'Stopping at the day’s end…';
          setDisabled(s, true);
        }
        s.dataset.tip = 'End the span when this day is done; the Chronicle is written for the days that passed.';
        mid.append(s);
        left.append(el('span', 'sb-hint', 'Esc holds the days while the menu is open'));
        break;
      }
      case 'held':
        left.append(stop('bk-btn bk-ghost'));
        right.append(btn('bk-btn bk-gold', 'sb:turn-on', 'Let the Days Turn On', 'seal', () => this.turnOn()));
        break;
      case 'wake': {
        const w = t.wake;
        if (!w) break;
        if (isLetterWake(w)) {
          left.append(stop('bk-btn bk-ghost'));
          mid.append(btn('bk-btn bk-next', 'sb:read', w.kind === 'letter' ? 'Read the Letter' : 'Read It', 'quill', () => this.openWakeLetter(w)));
          right.append(btn('bk-btn bk-gold', 'sb:later', 'Later', null, () => this.chooseWake('carry')));
        } else {
          if (w.kind === 'summons' || (w.kind === 'letter' && !w.may_carry_on)) {
            const lbl = w.kind === 'summons' ? 'Read the Summons' : 'Read the Letter';
            left.append(btn('bk-btn bk-ghost', 'sb:read', lbl, w.kind === 'summons' ? 'scroll' : 'quill', () => {
              if (w.ref.startsWith('ltr_')) this.host?.letters.openSealed(w.ref);
              else this.host?.letters.openPending(w.ref);
            }));
          }
          if (w.may_carry_on) {
            mid.append(btn('bk-btn bk-next', 'sb:carry', 'Carry On', null, () => this.chooseWake('carry')));
          }
          right.append(btn('bk-btn bk-gold', 'sb:attend', 'Attend to It', 'seal', () => this.chooseWake('stop')));
        }
        break;
      }
      case 'writing': {
        const b = btn('bk-btn sb-stop', 'sb:writing', 'The chronicler writes…', 'quill', () => undefined);
        setDisabled(b, true);
        mid.append(b);
        break;
      }
      case 'error':
        left.append(stop('bk-btn bk-ghost'));
        right.append(btn('bk-btn bk-gold', 'sb:retry', 'Try Again', null, () => this.turnOn()));
        break;
    }
    f.append(left, mid, right);
  }

  private turnOn(): void {
    const t = this.turn;
    if (!t || this.running) return;
    t.phase = 'turning';
    t.error = '';
    this.paintTurn();
    void this.run();
  }

  private askStop(): void {
    const t = this.turn;
    if (!t) return;
    if (t.phase === 'wake') {
      this.chooseWake('stop');
      return;
    }
    if (this.running) {
      t.stopAsked = true;
      this.paintFoot();
      return;
    }
    void this.stopSpan();
  }

  /** Resolves while no full-screen menu is up (the pause menu holds the
   *  days: Escape during the Turning). */
  private pauseGate(): Promise<void> {
    const held = (): boolean => document.body.classList.contains('menu-open');
    if (!held()) return Promise.resolve();
    return new Promise((resolve) => {
      const mo = new MutationObserver(() => {
        if (held()) return;
        mo.disconnect();
        resolve();
      });
      mo.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    });
  }

  /** THE STEPPING LOOP: one POST /api/span/step per day, as runWait drives
   *  ticks. Never two calls in flight: Stop and Carry on wait their turn. */
  private async run(): Promise<void> {
    const host = this.host;
    const t = this.turn;
    if (!host || !t || this.running) return;
    this.running = true;
    try {
      for (;;) {
        if (this.turn !== t) return;
        await this.pauseGate();
        if (this.turn !== t) return;
        if (t.stopAsked) {
          await this.stopSpan();
          return;
        }
        if (t.wake) {
          t.phase = 'wake';
          this.paintTurn();
          const choice = await this.awaitWake(t.wake);
          if (this.turn !== t) return;
          if (choice === 'stop') {
            await this.stopSpan();
            return;
          }
          const ok = await this.carryOn(t);
          if (this.turn !== t || (t.phase as Phase) === 'error') return;
          if (!ok) continue;
          t.phase = 'turning';
          this.paintTurn();
          continue;
        }
        if (t.phase !== 'turning') {
          t.phase = 'turning';
          this.paintTurn();
        }
        const last = t.done + 1 >= t.span.days;
        if (last) {
          t.phase = 'writing';
          this.paintTurn();
        }
        const began = performance.now();
        let r: SpanStepResult;
        try {
          r = await host.api.spanStep();
        } catch (err) {
          console.error('[span] step failed:', err);
          t.phase = 'error';
          t.error = 'The days would not turn — is the backend awake?';
          this.paintTurn();
          return;
        }
        if (this.turn !== t) return;
        if (!r.ok) {
          if (r.wake) {
            t.wake = r.wake;
            continue;
          }
          if (!r.span) {
            // No span stands open any more (it closed elsewhere): read it.
            await this.afterSpan(t.span.id, null);
            return;
          }
          t.phase = 'error';
          t.error = sentence(r.reason || r.error || 'the day could not turn');
          this.paintTurn();
          return;
        }
        this.applyDay(r);
        if (r.done) {
          await this.afterSpan(r.span?.id || t.span.id, r.span);
          return;
        }
        if (r.wake) {
          t.wake = r.wake;
          continue;
        }
        const pace = reducedMotion() ? 0 : PACE_MS;
        const left = pace - (performance.now() - began);
        if (left > 0) await sleep(left);
      }
    } finally {
      this.running = false;
    }
  }

  private applyDay(r: SpanStepResult): void {
    const t = this.turn;
    if (!t || !this.host) return;
    const moved = r.day !== t.cur;
    t.cur = r.day;
    if (r.span) {
      t.span = r.span;
      t.done = r.span.done ?? t.done + (moved ? 1 : 0);
    } else if (moved) {
      t.done += 1;
    }
    const flourish = !reducedMotion();
    const newsBy = new Map((r.news_today ?? []).map((n) => [n.text, n] as const));
    for (const text of r.headlines_today ?? []) {
      const h: SpanHeadline = { day: r.day, text, news: newsBy.get(text) };
      t.headlines.push(h);
      this.addHeadline(h, flourish);
    }
    this.cal?.setDay(t.cur, t.done);
    if (moved) {
      this.host.setClock(r.date, hhmm(r.time));
      // Every fourth day wakes the listeners (the final state is told once
      // at the end) — runWait's own cadence.
      if (t.done % 4 === 0) announceTimeAdvance({ date: r.date, time: hhmm(r.time) });
    }
    this.paintTurn();
  }

  private awaitWake(w: SpanWake): Promise<WakeChoice> {
    // A letter opens over the book at once (§2: "the letter opens over the
    // book"). Setting it down lets the days turn on; the book's own footer
    // (Read the Letter / Later) is the only other door - the ribbon that
    // floated a second pair over the Letters window is gone (bf1104c, report
    // 172945: its Answer Now did nothing but hide itself).
    if (isLetterWake(w)) this.openWakeLetter(w);
    return new Promise<WakeChoice>((resolve) => {
      this.wakeResolve = resolve;
    });
  }

  private chooseWake(c: WakeChoice): void {
    const r = this.wakeResolve;
    if (!r) return;
    this.wakeResolve = null;
    if (c === 'carry' && this.host?.letters.isOpen()) this.host.letters.close();
    r(c);
  }

  /** "Read the Letter": the Letters window on the letter (or the instrument);
   *  the days turn on once it is set down. */
  private openWakeLetter(w: SpanWake): void {
    const letters = this.host?.letters;
    if (!letters) return;
    // the letter arrives sealed: he breaks the seal (report 20261104-002038)
    if (w.kind === 'letter' || w.ref.startsWith('ltr_')) letters.openSealed(w.ref);
    else letters.openPending(w.ref);
    if (w.may_carry_on) {
      void letters.whenClosed().then(() => {
        if (this.turn?.wake === w && this.wakeResolve) this.chooseWake('carry');
      });
    }
  }

  private async carryOn(t: TurnState): Promise<boolean> {
    const host = this.host;
    if (!host) return false;
    try {
      const r = await host.api.spanCarryOn();
      if (r.ok) {
        t.wake = null;
        if (r.span) t.span = r.span;
        return true;
      }
      // The server will not wave it away: it must be attended.
      if (t.wake) t.wake = { ...t.wake, may_carry_on: false };
      if (!r.span) {
        await this.afterSpan(t.span.id, null);
        return false;
      }
      return false;
    } catch (err) {
      console.error('[span] carry on failed:', err);
      t.phase = 'error';
      t.wake = null;
      t.error = 'The days would not turn on — is the backend awake?';
      this.paintTurn();
      return false;
    }
  }

  private async stopSpan(): Promise<void> {
    const host = this.host;
    const t = this.turn;
    if (!host || !t) return;
    t.phase = 'writing';
    t.wake = null;
    this.paintTurn();
    try {
      const r = await host.api.spanStop();
      if (this.turn !== t) return;
      if (!r.ok && r.span === null && !/no open span/i.test(r.reason ?? '')) {
        t.phase = 'error';
        t.error = sentence(r.reason || r.error || 'the span would not close');
        this.paintTurn();
        return;
      }
      if (r.date && typeof r.time === 'number') host.setClock(r.date, hhmm(r.time));
      await this.afterSpan(r.span?.id || t.span.id, r.span);
    } catch (err) {
      console.error('[span] stop failed:', err);
      t.phase = 'error';
      t.error = 'The span would not close — is the backend awake?';
      this.paintTurn();
    }
  }

  /** The span is closed: give the clock back and open its Chronicle. */
  private async afterSpan(id: string, closed: SpanOpen | null): Promise<void> {
    const host = this.host;
    const t = this.turn;
    this.turn = null;
    this.wakeResolve = null;
    document.body.classList.remove('span-live');
    if (this.clockHeld) {
      host?.releaseClock();
      this.clockHeld = false;
    }
    announceTimeAdvance();
    // The HUD, the war bar and the dossier repaint on a bare tick (the same
    // door InteriorTier uses): the lord's bars, purse and wars after the days.
    window.dispatchEvent(new Event('sovereign:tick'));
    if (t && host) {
      const n = t.done;
      if (n > 0) host.pushEvent(`(${cap(countWord(n))} day${n === 1 ? '' : 's'} pass.)`);
    }
    let c: SpanChronicle | null = null;
    try {
      const r = await host?.api.spanChronicle(id);
      if (r?.ok && r.chronicle) c = r.chronicle;
    } catch (err) {
      console.warn('[span] chronicle unread:', err);
    }
    if (!c && closed) {
      c = {
        id: closed.id,
        dates: closed.dates ?? '',
        start_day: closed.start_day,
        days_done: closed.done,
        pursuits: closed.pursuits ?? [],
        house: closed.house ?? [],
        toward_you: closed.toward_you ?? [],
        toward_asks: closed.toward_asks ?? [],
        realm: closed.realm ?? [],
        world: closed.world ?? [],
        paragraph: closed.paragraph ?? '',
        headlines: closed.headlines ?? [],
        petitions: closed.petitions ?? [],
      };
    }
    if (c) this.enterChronicle(c, true);
    else this.teardown();
  }

  // =========================================================================
  // THE CHRONICLE
  // =========================================================================

  private enterChronicle(c: SpanChronicle, live: boolean): void {
    if (this.turn) return; // a span still turning keeps its book
    this.chron = c;
    this.pending = null;
    this.answerNote = null;
    markSeen(c.id);
    const counts = {
      pursuits: c.pursuits.length,
      toward: (c.toward_you ?? []).length + (c.toward_asks ?? []).length,
      house: c.house.length,
      realm: c.realm.length,
      world: c.world.length,
    };
    const tally = (n: number): string | null => (n ? String(n) : null);
    const leaves: PageLeaf<SpanKind>[] = [
      { id: 'pursuits', label: 'Pursuits', tally: () => tally(counts.pursuits) },
      { id: 'toward', label: 'Toward you',
        tally: () => tally((this.chron?.toward_asks ?? []).filter((a) => !a.answered).length || counts.toward) },
      { id: 'house', label: 'House', tally: () => tally(counts.house) },
      { id: 'realm', label: 'Realm', tally: () => tally(counts.realm) },
      { id: 'world', label: 'World', tally: () => tally(counts.world) },
      {
        id: 'await',
        label: 'Awaiting',
        tally: () => tally((this.pending?.length ?? 0) + (c.petitions?.length ?? 0)),
      },
    ];
    const page: SpanPage = {
      id: 'chronicle',
      chapter: '',
      kicker: 'The Chronicle',
      title: pastTitle(c.days_done),
      part: 'The Chronicle',
      group: 'Chronicle',
      // The model's paragraph, or NOTHING — never a sentence in its place.
      passage: c.paragraph?.trim() ?? '',
      left: () => this.chronicleLeft(c),
      leaves,
      right: (_ctx, leaf) => this.chronicleLeaf(c, leaf ?? 'pursuits'),
      foot: () => {
        const wrap = el('div', 'sb-foot');
        const left = el('div', 'bk-fl');
        left.append(el('span', 'sb-hint', live ? 'Kept in your Journal, under the Chronicle' : 'From your Journal'));
        const right = el('div', 'bk-fr');
        const shut = button('bk-btn bk-gold', 'sb:shut');
        shut.append(icon('seal'), el('span', undefined, 'Close the Book'));
        onClick(shut, () => this.close());
        right.append(shut);
        wrap.append(left, el('div', 'sb-fm'), right);
        return wrap;
      },
      complete: () => true,
      issues: () => [],
    };
    this.mount('chronicle', [page], 'chronicle', {
      head: 'The Chronicle',
      aria: 'The Chronicle of the span',
      groups: ['Chronicle'],
      closable: true,
    });
    this.shell?.element.classList.toggle('sb-noprose', !c.paragraph?.trim());
    this.shell?.element.addEventListener('click', (e) => this.onChronicleClick(e));
    void this.loadPending();
  }

  private chronicleLeft(c: SpanChronicle): HTMLElement {
    const box = el('div', 'sb-cl');
    const end = c.start_day + c.days_done;
    const dl = el('dl', 'sb-sum sb-sum-sm');
    const put = (dt: string, dd: string): void => {
      dl.append(el('dt', undefined, dt), el('dd', undefined, dd));
    };
    if (c.start_day) {
      put('From', cap(dayWords(c.start_day, ymdOfOrd(c.start_day).y !== ymdOfOrd(end).y)));
      put('To', cap(dayWords(end, true)));
    }
    put('Days', cap(countWord(c.days_done)));
    const heads = c.headlines ?? [];
    if (heads.length) put('Tidings', cap(countWord(heads.length)));
    box.append(dl);
    if (heads.length) {
      const h = el('h4', undefined, 'The days, as they fell');
      const ol = el('ol', 'sb-news sb-news-sm');
      for (const x of [...heads].reverse()) {
        const li = el('li', 'sb-hl');
        li.append(el('span', 'sb-hl-d', shortDay(x.day)), el('span', 'sb-hl-t', x.text));
        ol.append(li);
      }
      box.append(h, ol);
    }
    return box;
  }

  /** Each pursuit with whose regard it moved, and by how much (report 20261104-000947:
   *  'spend time with family, who was affected?'). */
  private pursuitLines(rows: SpanPursuitLine[]): HTMLElement {
    const STAT: Record<string, string> = {
      opinion: 'opinion of you', trust: 'trust in you', fear: 'fear of you',
      attraction: 'attraction to you', esteem: 'esteem for you',
    };
    const ul = el('ul', 'sb-lines sb-lines-lg');
    for (const r of rows) {
      const li = el('li', undefined, r.line);
      if (r.regard.length) {
        const by = el('div', 'sb-regard');
        for (const g of r.regard) {
          const d = Math.round(g.delta);
          by.append(el('span', `sb-reg ${d > 0 ? 'sb-reg-up' : 'sb-reg-down'}`,
            `${g.name} — ${STAT[g.stat] ?? g.stat} ${d > 0 ? '+' : '−'}${Math.abs(d)}`));
        }
        if (r.regard_more) by.append(el('span', 'sb-reg sb-reg-more', `and ${r.regard_more} more`));
        li.append(by);
      }
      ul.append(li);
    }
    return ul;
  }

  private chronicleLeaf(c: SpanChronicle, leaf: string): HTMLElement {
    const page = el('div');
    const lines = (xs: string[]): HTMLElement => {
      if (!xs.length) return el('p', 'bk-note sb-quiet-p', 'Nothing to set down.');
      const ul = el('ul', 'sb-lines sb-lines-lg');
      for (const x of xs) ul.append(el('li', undefined, x));
      return ul;
    };
    switch (leaf) {
      case 'pursuits':
        page.append(section({ label: 'What you set yourself to, and how it went',
          body: c.pursuit_lines?.length ? this.pursuitLines(c.pursuit_lines) : lines(c.pursuits) }));
        // bf1105 (user 11-05, debug): whether a child came of it - nobody in the world knows yet
        if (debugNums() && (c.conceptions ?? []).length) {
          page.append(section({ label: 'Debug: the rolls for a child', body: conceptionsDebug(c.conceptions ?? []) }));
        }
        break;
      case 'toward': {
        const asks = c.toward_asks ?? [];
        if (asks.length) page.append(section({ label: 'Who spent the days on you: how did you answer them?', body: this.towardAsks(asks) }));
        if ((c.toward_you ?? []).length || !asks.length) {
          page.append(section({ label: asks.length ? 'And besides' : 'Who spent the days on you, and how it went for them',
            body: lines(c.toward_you ?? []) }));
        }
        break;
      }
      case 'house': {
        // bf1105 (debug): each line with the feelings it moved between the two souls, both ways
        const dbg = debugNums() && (c.house_lines ?? []).length ? houseDebug(c.house, c.house_lines ?? []) : null;
        page.append(section({ label: 'What stirred in your house, as far as you know', body: dbg ?? lines(c.house) }));
        break;
      }
      case 'realm':
        page.append(section({ label: 'Your lands', body: lines(c.realm) }));
        break;
      case 'world':
        page.append(section({ label: 'Beyond your walls', body: lines(c.world) }));
        break;
      default:
        page.append(this.awaitingLeaf(c));
    }
    return page;
  }

  /** bf1105 (user 11-04): one who spent the span on the lord, and his three ways to have met
   *  it; answered, his choice stands in its place. */
  private towardAsks(asks: SpanTowardAsk[]): HTMLElement {
    const wrap = el('div', 'sb-asks');
    for (const a of asks) {
      const row = el('div', 'sb-ask');
      row.append(el('div', 'sb-ask-l', a.line));
      if (a.answered) {
        const ch = a.choices.find((x) => x.id === a.answered);
        row.append(el('div', 'sb-ask-done', `You: ${ch?.label ?? a.answered}.`));
        if (a.felt_line) {
          const f = el('div', `sb-ask-felt${a.felt_tone === 'good' || a.felt_tone === 'bad' ? ` sb-ask-felt-${a.felt_tone}` : ''}`, a.felt_line);
          if (debugNums() && a.felt) {
            // bf1107 G-SPAN-1 (user 11-06: "Why does this give me opinion +5? My outward regards
            // stats are meant to be zeros."): the lord's own heart is never scored, so no
            // 'you: ...' moves are printed, whatever an older payload's felt.yours still holds.
            const nums = movesText(a.felt.moves);
            if (nums) f.append(el('span', 'sb-dbg', ` [${nums}]`));
          }
          row.append(f);
        }
      } else {
        const chips = el('div', 'sb-ask-c tp-chips');
        for (const ch of a.choices) {
          const b = el('button', 'tp-chip sb-ask-chip', ch.label) as HTMLButtonElement;
          b.type = 'button';
          b.dataset.act = 'toward';
          b.dataset.key = a.key;
          b.dataset.choice = ch.id;
          chips.append(b);
        }
        row.append(chips);
      }
      const note = this.towardNote;
      if (note && note.key === a.key) row.append(el('div', `lw-note${note.ok ? ' ok' : ''}`, note.text));
      wrap.append(row);
    }
    return wrap;
  }

  private towardNote: { key: string; text: string; ok: boolean } | null = null;
  private towardBusy = false;

  private async answerToward(key: string, choice: string): Promise<void> {
    const host = this.host;
    const c = this.chron;
    if (!host || !c || this.towardBusy) return;
    this.towardBusy = true;
    try {
      const r = await host.api.spanTowardAnswer(key, choice);
      if (r.ok && r.ask) {
        c.toward_asks = (c.toward_asks ?? []).map((a) => (a.key === key ? r.ask! : a));
        this.towardNote = null;
      } else {
        this.towardNote = { key, text: sentence(r.reason || 'it could not be set down'), ok: false };
      }
    } catch {
      this.towardNote = { key, text: 'The clerks dropped the ledger.', ok: false };
    } finally {
      this.towardBusy = false;
    }
    if (this.chron === c) this.shell?.redraw('all');
  }

  /** Awaiting your answer: the Letters window's pending list, with its own
   *  answer chips (two-step, as there); then the household's petitions. */
  private awaitingLeaf(c: SpanChronicle): HTMLElement {
    const wrap = el('div', 'sb-await');
    const pend = el('div', 'lw sb-pends');
    if (this.pending === null) {
      pend.append(el('p', 'bk-note', 'Gathering your letters…'));
    } else if (!this.pending.length) {
      pend.append(el('p', 'bk-note sb-quiet-p', 'Nothing awaits your answer.'));
    } else {
      for (const p of this.pending) {
        const px = p as PendingAnswer & { letter_id?: string; unread?: boolean };
        const row = el('div', 'sb-pend');
        const seal = el('span', 'lw-wax lw-wax-sm');
        seal.setAttribute('aria-hidden', 'true');
        seal.innerHTML = sealFace(p.from_title_name, p.from_name);
        const words = el('div', 'sb-pend-w');
        const from = [p.from_name, p.from_title_name].filter(Boolean).join(' · ');
        const chips = el('div', 'sb-pend-c');
        if (px.unread) {
          words.append(el('div', 'sb-pend-k', 'A sealed dispatch'), el('div', 'sb-pend-f', from));
          const brk = button('tp-chip lw-answer', `seal:${p.inst_id}`);
          brk.textContent = 'Break the seal';
          Object.assign(brk.dataset, { act: 'open-sealed', inst: p.inst_id, ...(px.letter_id ? { letter: px.letter_id } : {}) });
          chips.append(brk);
        } else {
          words.append(el('div', 'sb-pend-k', kindLabel(p.kind)), el('div', 'sb-pend-f', from));
          if (p.line) words.append(el('div', 'sb-pend-l', p.line));
          chips.innerHTML = answerChipsHtml(p);
        }
        words.append(chips);
        const note = this.answerNote;
        if (note && note.inst === p.inst_id) {
          words.append(el('div', `lw-note${note.ok ? ' ok' : ''}`, note.text));
        }
        const open = button('bk-link sb-pend-open', `open:${p.inst_id}`);
        open.textContent = 'Open in your letters';
        Object.assign(open.dataset, { act: px.unread ? 'open-sealed' : 'open-pending', inst: p.inst_id, ...(px.letter_id ? { letter: px.letter_id } : {}) });
        words.append(open);
        row.append(seal, words);
        pend.append(row);
      }
    }
    if (this.answerNote && !(this.pending ?? []).some((p) => p.inst_id === this.answerNote!.inst)) {
      pend.append(el('div', `lw-note${this.answerNote.ok ? ' ok' : ''}`, this.answerNote.text));
    }
    wrap.append(section({ label: 'Awaiting your answer', body: pend }));
    const pets = c.petitions ?? [];
    if (pets.length) {
      const ul = el('ul', 'sb-lines sb-lines-lg');
      for (const p of pets) {
        const li = el('li');
        li.append(el('b', undefined, p.name), ` ${p.ask}.`);
        ul.append(li);
      }
      wrap.append(section({ label: 'Waiting on you in the hall', body: ul }));
    }
    return wrap;
  }

  private async loadPending(): Promise<void> {
    const api = this.host?.api;
    const c = this.chron;
    if (!api || !c) return;
    try {
      const b = await api.lettersBook();
      if (this.chron !== c || this.mode !== 'chronicle') return;
      this.pending = b.pending ?? [];
    } catch (err) {
      console.warn('[span] letters unread:', err);
      if (this.chron !== c) return;
      this.pending = [];
    }
    this.shell?.redraw('all');
  }

  private onChronicleClick(e: Event): void {
    const t = (e.target as HTMLElement | null)?.closest<HTMLElement>('[data-act]');
    if (!t || this.mode !== 'chronicle') return;
    const inst = t.dataset.inst ?? '';
    if (t.dataset.act === 'open-sealed') {
      if (t.dataset.letter) this.host?.letters.openSealed(t.dataset.letter); else if (inst) this.host?.letters.openPending(inst);
      return;
    }
    if (t.dataset.act === 'open-pending' && inst) { this.host?.letters.openPending(inst); return; }
    if (t.dataset.act === 'answer' && inst && t.dataset.choice) {
      const item = (this.pending ?? []).find((p) => p.inst_id === inst);
      void openAnswerByLetter({ source: 'statecraft', ref_id: inst, choice: t.dataset.choice },
        () => this.answer(inst, t.dataset.choice!), () => { void this.loadPending(); },
        { base: this.host?.api.base, line: item?.line || kindLabel(item?.kind ?? ''), label: t.textContent?.trim() || t.dataset.choice,
          onError: (why) => { this.answerNote = { inst, text: sentence(why), ok: false }; this.shell?.redraw('all'); } });
      return;
    }
    if (t.dataset.act === 'toward' && t.dataset.key && t.dataset.choice) {
      void this.answerToward(t.dataset.key, t.dataset.choice);
    }
  }

  private async answer(instId: string, choice: string): Promise<void> {
    const host = this.host;
    if (!host) return;
    try {
      const r = await host.api.statecraftAct({ action: 'answer', inst_id: instId, choice });
      if (r.ok) {
        for (const line of r.lines ?? []) host.pushEvent(`(${line})`);
        this.answerNote = { inst: instId, text: (r.lines ?? []).join(' ') || 'Your answer is sealed and sent.', ok: true };
      } else {
        this.answerNote = { inst: instId, text: sentence(r.reason || r.error || 'it could not be answered'), ok: false };
      }
    } catch {
      this.answerNote = { inst: instId, text: 'The clerks dropped the ledger.', ok: false };
    }
    await this.loadPending();
  }

  // =========================================================================
  // keys
  // =========================================================================

  private onKey(e: KeyboardEvent): void {
    if (!this.shell) return;
    const b = document.body.classList;
    if (b.contains('menu-open') || b.contains('controls-open')) return;
    // A window over the book (the Letters, the Council, a dossier) owns them.
    if (this.overlaid()) return;
    if ([...document.querySelectorAll<HTMLElement>('.ctx-menu, .radial-menu')].some((m) => m.style.display !== 'none')) return;
    const inside = this.shell.element.contains(e.target as Node | null);
    if (e.key === 'Escape') {
      if (this.mode === 'turning') return; // the pause menu's (MenuManager)
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    if (/^F\d+$/.test(e.key)) return;
    // A key in the book goes on to its field (the root stops it there); one
    // aimed anywhere else is swallowed, so nothing in the world hears it.
    if (!inside) e.stopImmediatePropagation();
  }

  private overlaid(): boolean {
    for (const n of document.querySelectorAll<HTMLElement>(
      '.letter-panel, .fw-panel, .ledger-panel, .trade-panel, .char-card-veil, .economy-panel',
    )) {
      if (n.style.display !== 'none' && !n.hidden && n.offsetParent !== null) return true;
    }
    return false;
  }

  // =========================================================================
  // the bench's door (no server needed): draw a captured payload
  // =========================================================================

  private fixture(mode: FixtureMode, payload: unknown): void {
    if (mode === 'intent') {
      const p = payload as { intent: SpanIntent; days?: number; page?: SpanPageId; leaf?: string; slots?: (SpanSlotPick | null)[] };
      this.enterIntent(p.intent, p.days ?? 7, p.page ?? 'span', !!p.page && p.page !== 'span');
      if (p.slots) {
        this.draft.slots = p.slots;
        this.normalise();
      }
      this.shell?.redraw('all');
      return;
    }
    if (mode === 'turning') {
      const p = payload as { span: SpanOpen; today?: number; phase?: Phase; error?: string };
      // Draw only: no stepping, no clock claimed.
      this.turn = null;
      const span = { ...p.span };
      const wake = span.wake;
      span.wake = null;
      this.enterTurningDrawOnly(span, p.today ?? span.start_day + span.done);
      if (this.turn) {
        const t = this.turn as TurnState;
        t.wake = wake ?? null;
        t.phase = p.phase ?? (wake ? 'wake' : 'turning');
        t.error = p.error ?? '';
        this.paintTurn();
      }
      return;
    }
    if (mode === 'chronicle') {
      const p = payload as { chronicle: SpanChronicle; pending?: PendingAnswer[]; leaf?: string };
      this.teardown();
      this.enterChronicle(p.chronicle, true);
      this.pending = p.pending ?? [];
      this.shell?.redraw('all');
      return;
    }
    if (mode === 'day') {
      // Turn the drawn calendar on (the bench's way to see a leaf turn).
      const p = payload as { ord: number; done: number };
      if (this.turn) {
        this.turn.cur = p.ord;
        this.turn.done = p.done;
      }
      this.cal?.setDay(p.ord, p.done);
      return;
    }
    if (mode === 'close') {
      this.turn = null;
      document.body.classList.remove('span-live');
      this.teardown();
    }
  }

  private enterTurningDrawOnly(span: SpanOpen, cur: number): void {
    const t: TurnState = {
      span,
      cur,
      done: span.done,
      headlines: withNews(span.headlines ?? [], span.news),
      wake: null,
      phase: 'turning',
      stopAsked: false,
      error: '',
    };
    document.body.classList.add('span-live');
    this.turn = t;
    this.cal = new SpanCalendar({ startOrd: span.start_day, days: span.days, cur, done: span.done });
    this.buildTurnRight();
    this.footEl = el('div', 'sb-foot');
    const days = span.days;
    const page: SpanPage = {
      id: 'turning',
      chapter: '',
      kicker: 'The Span',
      title: 'The Days Turn',
      part: 'The Chronicle So Far',
      group: 'Turning',
      passage: () =>
        `${cap(lengthWords(days))}, from ${dayWords(span.start_day)} to ${dayWords(span.start_day + days, true)}. The house goes about its business; what news comes will find you here.`,
      left: () => {
        const w = el('div', 'sb-calwrap');
        if (this.cal) w.append(this.cal.el);
        return w;
      },
      right: () => this.turnRight ?? el('div'),
      foot: () => this.footEl ?? el('div'),
      complete: () => true,
      issues: () => [],
    };
    this.mount('turning', [page], 'turning', { head: 'The Span', aria: 'The days turning', groups: ['Turning'], closable: false });
    this.paintTurn();
    void this.loadMarks(span);
  }
}

type FixtureMode = 'intent' | 'turning' | 'chronicle' | 'day' | 'close';

type SpanFixtureHost = Window & {
  __spanFixture?: (mode: FixtureMode, payload?: unknown) => void;
  /** The real Intent door for the look bench (the Wait menu is shut under webdriver). */
  __spanOpen?: (days?: number) => void;
};

function defaultWakes(): Record<SpanWakeKey, boolean> {
  return { letter: true, summons: true, war: true, appointment: true, kin: true, health: true, council: true, moot: true };
}

/** "A letter needing my answer" -> "a letter needing my answer" (an "I"
 *  inside keeps its capital). */
function lowerFirst(s: string): string {
  return s ? s.charAt(0).toLowerCase() + s.slice(1) : s;
}

function joinAnd(xs: string[]): string {
  return xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;
}
