import type {
  CaseFile, ComposedToken, KnownCase, Matter, MatterActResult, MatterChoice, MattersAgendaItem, MatterVerb, MattersView,
  ParleyMatter, PlantableKind, PlayerClaim, SwearMode, TalkDeedRow,
} from '../net/BackendAPI';
import { FolioWindow, UNKNOWN_NAME, cap, dateText, esc, faceSlot, folioUpBesides, ico, sentence, type InfoCard } from './folioWindow';
import { BOARD_INFO, CaseFileView, caseHead, caseIdOf, escInHand, type ShownCase } from './caseFileView';
import { caseStanding, deedRowHtml, fromDeedRow, stampOf, standingMarksHtml } from './deedRow';
import { ListToolbarState, isNamedPerson, keepTyping, pillsHtml, queryMatches, searchHtml, sortsHtml, sortByLabel, type ToolChip } from './listToolbar';
import { orderByLetter, ridingWords } from './orderByLetter';
import {
  MATTER_INFO, ORDINALS, costHtml, datesHtml, dueText, glyphOf, kickerOf, matterFoot, matterPage, numberWord, postHtml,
  standsHtml, talkMatter, verbsHtml, voteHtml, weekdayOf, type MatterPageHooks, type PageMatter,
} from './matterPageView';

/**
 * THE MATTERS WINDOW - ONE WINDOW, TWO VIEWS (user 11-24: "One window, build
 * now"; the old docket, MattersPanel, is retired into it).
 *
 * FREE ("Before You"): B, the Council window's "Before you", the gloss card,
 * a letter's matters, the calendar, every book's link to a matter. A book over
 * the world: everything that waits on the lord (the treasury, the letters,
 * the wrongs, the prisoners, the claims to hear) one line per matter, banded
 * by WHEN, not by system (This week / Before the month is out / In good time
 * / Set aside), soonest first; a filter ribbon that never hides this week;
 * the steward's one-sentence summary; a second leaf, the council's agenda in
 * order with up and down. Below the docket: the cases he knows of that it
 * does not list, the wrongs he knows, his own claims. Every act posts
 * /api/matters/act and the docket is read again; an irreversible act is a
 * two-step chip. Opened from a letter (openAnswering), only that reader's
 * matters, and an answer chosen rides the letter (the letter is PARKED until
 * the window shuts).
 *
 * DOCKED ("Matters of this Talk"): the parley's book only (DialoguePanel).
 * Beside the talk, the height of the play area, on the parley's far side
 * (folio.css .pmw-docked): the docket's matters about a soul of the talk
 * (GET /api/parley/matters), his cases, the deeds he knows here, his claims.
 * It never acts on a matter: a choice ARMS a chip over the pen and the next
 * Send carries it. The parley stays live beside it (its keys pass).
 *
 * One instance (UIOverlay owns it; DialoguePanel.setMatters): a docket door
 * opens the free view on top of whatever is up - over a talk its docked page
 * folds and comes back when the book shuts (onRedock); the talk's book never
 * takes the window from a free view. A matter's page is matterPageView.ts,
 * a case's file and board caseFileView.ts, in both views.
 */

/** The left page's picks that are not docket matters (C5g-2a; a deed, 11-23;
 *  a case the free docket does not list, 11-24). */
const CLAIM_PICK = 'myclaim:';
const NEW_PICK = 'mynew';
const DEED_PICK = 'deed:';
const CASE_PICK = 'kcase:';

type Mode = 'free' | 'docked';

/** crime-flow F (user 12-01: "the lines are all truncated, there is no way to order it, it's
 *  just a long ugly list"): the talk's "Deeds you know" - every deed he knows (GET
 *  /api/parley/deeds), filtered to those touching the souls here by default, searched, sorted. */
type TalkPill = 'about' | 'tell' | 'all';
type TalkSort = 'heard' | 'grave' | 'person';
const TALK_SORTS: TalkSort[] = ['heard', 'grave', 'person'];
const TALK_SORT_CHIPS: ToolChip[] = [
  { key: 'heard', label: 'Newest heard' }, { key: 'grave', label: 'Gravest' },
  { key: 'person', label: 'By person', title: 'Under each soul named in it, by name' },
];
/** Before You's bands keep their order (when); a sort orders what is IN each band. */
type FreeSort = 'due' | 'new' | 'grave';
const FREE_SORTS: FreeSort[] = ['due', 'new', 'grave'];
const FREE_SORT_CHIPS: ToolChip[] = [
  { key: 'due', label: 'Soonest due' }, { key: 'new', label: 'Newest' },
  // a docket card carries no gravity of its own: the most at stake is the souls who stand on it
  { key: 'grave', label: 'Gravest', title: 'Most at stake first: the souls who stand on it, then what letting it lie would cost' },
];
/** A deed's words to search (the row's head, its kind, day and place, the souls it names). */
const talkHay = (r: TalkDeedRow): string =>
  [r.head ?? '', r.text, r.kind_label, r.date, r.place ?? '', ...(r.names ?? []), ...r.cast.map((c) => c.name)]
    .join(' \u0001 ').toLowerCase();
/** A chip's short gist of a deed (DialoguePanel.knownDeeds' own). */
const gistOf = (t: string): string => (t.length > 40 ? `${t.slice(0, 38)}…` : t);
type Leaf = 'before' | 'agenda';

/** crime-flow G: a case card's choices beside the talk, less those its page's "What you can do"
 *  (caseFileView.actsHtml, cv.acts) already offers in this state: an inquiry's "Have X look into
 *  it", the audit, the charges (with proof in hand: "Straight to the moot") and "Close: no fault
 *  found", and "Put to the council" (its council door). What it does not offer stays. */
function dropCaseDupes(page: PageMatter, state: string, proof: boolean, keepTable = false): PageMatter {
  const inq = state === 'inquiry';
  const open = inq || state === 'accused' || state === 'bound_over';
  // (FR3, Carbon C12: "Bring them to answer" is the page's own "Straight to the moot" charge too;
  // without proof the page offers no charge, so the card's stand - one set of verbs, never none)
  const dupe = (id: string): boolean => (inq && (id.startsWith('inquire_') || id === 'close_inquiry'))
    || (open && id === 'audit') || (inq && proof && (id.startsWith('charge_suspect_') || id === 'press_case'));
  const verbs = (page.verbs ?? []).flatMap((v) => {
    // (Before You: the page draws no council door - the card's "Put to the council" is it, keepTable)
    if (inq && v.id === 'table' && !keepTable) return [];
    if (v.id !== 'decree' || !v.choices?.length) return [v];
    const choices = v.choices.filter((ch) => !dupe(ch.id));
    return choices.length ? [{ ...v, choices }] : [];
  });
  return { ...page, verbs };
}
type Filter = 'all' | 'treasury' | 'justice' | 'realm' | 'household';
type Band = 'week' | 'month' | 'later' | 'set_aside';

const BANDS: { key: Band; label: string }[] = [
  { key: 'week', label: 'This week' },
  { key: 'month', label: 'Before the month is out' },
  { key: 'later', label: 'In good time' },
  { key: 'set_aside', label: 'Set aside' },
];

const FILTERS: { key: Filter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'treasury', label: 'Treasury' },
  { key: 'justice', label: 'Justice' },
  { key: 'realm', label: 'The realm' },
  { key: 'household', label: 'The household' },
];

/** Which filter a matter's source belongs to. */
const SOURCE_FILTER: Record<string, Filter> = {
  finance: 'treasury',
  justice: 'justice',
  dungeon: 'justice',
  statecraft: 'realm',
  military: 'realm',
  agenda: 'realm',
  petition: 'household',
  household: 'household',
  drama: 'household',
  succession: 'household',
  // deed reactions P6: a match and a night are the household's business
  contract: 'household',
  night: 'household',
  // C8: the council turned on the lord - it is the realm's business
  council_turning: 'realm',
  rising: 'realm',
};

function bandOf(m: Matter, today: number): Band {
  if ((m.deferred_until ?? 0) > today) return 'set_aside';
  if (m.band === 'week' || m.band === 'month' || m.band === 'later' || m.band === 'set_aside') return m.band;
  if (!m.due_day || !today) return 'later';
  const n = m.due_day - today;
  if (n <= 7) return 'week';
  if (n <= 31) return 'month';
  return 'later';
}

function filterOf(m: Matter): Filter {
  return SOURCE_FILTER[m.source] ?? 'realm';
}

/** The card kinds whose case has a file (the server's _FILE_KINDS, the rule
 *  _matter_window_row keeps for a talk). A prisoner's card names a case too,
 *  and keeps its own page (review 11-24). Wergild and grievance joined with
 *  deeds book P4 (the server serves their file to a lord who knows the case);
 *  a file the route refuses (404: a case he was never told of) reads null,
 *  and the card's own page stands (paintCase returns false). */
const FILE_KINDS = new Set(['inquiry', 'charge_against_you', 'wergild', 'grievance', 'hall_case']);
const fileCaseOf = (m: Matter): string => (FILE_KINDS.has(m.kind) ? caseIdOf(m) : '');

/** The council's hour in words ("at three", "at noon"), from the council info's
 *  `at_hour` (an hour 0-23, or a minute of the day); '' when the server sent none. */
const HOUR_WORDS = ['twelve', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven'];
function councilHourWords(c: unknown): string {
  const raw = Number((c as { at_hour?: unknown } | null | undefined)?.at_hour);
  if (!Number.isFinite(raw) || raw < 0) return '';
  const h = Math.floor(raw >= 24 ? raw / 60 : raw) % 24;
  if (h === 12) return 'at noon';
  if (h === 0) return 'at midnight';
  return `at ${HOUR_WORDS[h % 12]}`;
}

/** Other modals a page docked beside the talk must never come back over (a FolioWindow is
 *  read from the book stack): the Letters window, a HUD panel, a dossier, a shop. */
const MODALS = '.letter-panel, .hud-panel, .char-card-veil, .trade-panel';

/** One deed the lord knows, as the panel reads it (DialoguePanel.knownDeeds),
 *  and what he may do about it in this talk. `run` is the panel's own act
 *  (it arms a chip over the pen, or asks in the drawer first); `on` = a chip
 *  of this act is armed now. */
export interface KnownDeedAct { key: string; label: string; title: string; warn: boolean; on: boolean; run: () => void }
export interface KnownDeed {
  id: string; text: string; how: string; acts: KnownDeedAct[];
  /** The shared row's stamp (deedRow.ts): how he holds it, whether a teller is named, its kind. */
  belief?: string; toldBy?: boolean; kind?: string;
  /** How he came to hold it (his own KNOWS_DEED via), from the talk's payloads. */
  via?: string;
}

/** What a repaint would show of the deeds: a change repaints, nothing else. */
const deedSig = (ds: KnownDeed[]): string => ds.map((d) =>
  [d.id, d.text, d.how, d.via ?? '', d.belief ?? '', ...d.acts.map((a) => `${a.key}=${a.label}${a.on ? '*' : ''}`)].join('\u0001')).join('\u0002');
/** ...and what it would show of WHICH deeds and acts (not which are armed): a change reads the
 *  talk's deed list again (the listener has it now, a doer came or went). */
const deedBase = (ds: KnownDeed[]): string => ds.map((d) => [d.id, ...d.acts.map((a) => a.key)].join('\u0001')).join('\u0002');
/** The states a witness may still be sworn in (go_between.arm's own list, C5g-2a review). */
const SWEAR_OPEN = new Set(['inquiry', 'accused', 'bound_over']);

/** The new matter in hand: whom, what (and its second role), and the second
 *  soul (null = not asked yet; '' = no one named). */
interface NewMatter { who: string; whoName: string; kind: string; kindLabel: string; second: string; partner: string | null; partnerName: string }
const NM0: NewMatter = { who: '', whoName: '', kind: '', kindLabel: '', second: '', partner: null, partnerName: '' };

/** A refusal's words: a 200 `{ok: false, reason}` or an HTTP detail. */
function refusal(err: unknown): string {
  const d = (err as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string' && d) return d;
  const r = d && typeof d === 'object' ? (d as { reason?: unknown }).reason : null;
  return typeof r === 'string' && r ? r : 'it could not be done';
}

export interface ParleyMatterPick {
  matter: ParleyMatter;
  verb: MatterVerb;
  choice: MatterChoice | null;
}

export interface MattersLinks {
  dossier?: (cid: string) => void;
  /** The matter's own book (the Economy book, the Letters window, the Moot
   *  Roll, the Prisoners window, the Military book). */
  source?: (source: string, m: Matter) => void;
  /** The Council window. */
  council?: () => void;
  /** The Letters window's composer, to `cid`, a match attached (deed
   *  reactions P6: telling a soul of a match by letter). */
  letter?: (cid: string, contractIid: string) => void;
  /** bf1104 WP-A (user 11-04): a decision on a matter is WRITTEN to its person - the
   *  Letters composer, to them, the answer attached and its line set down. */
  answerByLetter?: (a: MatterLetterAnswer) => void;
  /** bf1104 WP-A: a statecraft instrument's answer - its own page in the Letters window. */
  pending?: (instId: string) => void;
  /** bf1105: the window closed while answering for a letter, no answer chosen - back to it. */
  backToLetter?: () => void;
  /** 11-24: a deed's sheet in the Deeds window (no id: the window). */
  deeds?: (deedId?: string) => void;
}

/** One answer riding a letter (the Letters composer's attachment). */
export interface MatterLetterAnswer {
  cid: string;
  name: string;
  matter_id: string;
  verb: string;
  choice?: string | null;
  args?: Record<string, unknown>;
  /** The lord's own first-person line for it (fixed, his to edit). */
  prefill: string;
  /** The matter's line and the answer's label, as the composer shows them. */
  line: string;
  label: string;
  /** ORDERS TRAVEL (orderByLetter.ts): set when this is a justice order, not a matter's
   *  answer - it rides as `orders` and `matter_id` is the order's key. */
  order?: { key: string; kind: string; args: Record<string, string> };
  /** Reply linkage / captivity exemption carried from /api/letter/answer_gate or matters/act. */
  in_reply_to?: string;
  allow_captive_reply?: boolean;
}

type FixtureHost = Window & {
  __mattersOpen?: (o?: { id?: string; agenda?: boolean }) => void;
  __mattersFixture?: (view: MattersView, o?: { id?: string; agenda?: boolean; filter?: Filter;
    answering?: { cid: string; name: string; ids: string[] } }) => void;
};

export class MattersWindow extends FolioWindow {
  links: MattersLinks = {};

  // ---- the talk beside it (docked; DialoguePanel.setMatters) -------------
  /** Called with the decision picked; the window has already closed. */
  onPick: (p: ParleyMatterPick) => void = () => undefined;
  /** Called with every fresh read of the talk's matters (the badge follows). */
  onList: (list: ParleyMatter[]) => void = () => undefined;
  /** Called on any close of the docked page (the pen takes the keyboard back). */
  onShut: () => void = () => undefined;
  /** Called with a press / put-to chip to arm over the pen (cases C5d). */
  onArm: (t: ComposedToken) => void = () => undefined;
  /** C5g-2a: a sworn witness asked on a case (the panel aims it at the soul addressed). */
  onSwear: (caseId: string, matter: string, mode: SwearMode, amount: number) => void = () => undefined;
  /** C5g-2a: the souls he can name in a talk, for a new matter's whom and partner. */
  namedSouls: () => Promise<{ cid: string; name: string; group: string }[]> = () => Promise.resolve([]);
  /** C5g-2a: a claim was brought (a new case stands). */
  onBrought: () => void = () => undefined;
  /** 11-23: the deeds he knows here, read from the panel at every paint. */
  knownDeeds: () => KnownDeed[] = () => [];
  penEscape: () => boolean = () => false;
  /** 11-24: the free view shut that had taken a docked page's place - the talk brings it back. */
  onRedock: () => void = () => undefined;
  /** crime-flow G: the souls of the talk (cid, name), for "With <name>" and its picker. */
  talkMembers: () => { cid: string; name: string }[] = () => [];
  /** crime-flow G: a soul picked in "With <name>" - the talk's own To pick. */
  onAddress: (cid: string) => void = () => undefined;
  /** FR3 (Neon N10 / Carbon C12): the chips armed over the pen now (the talk's), so a deed shown
   *  only from the talk's own list (beyond the panel's lists) lights its armed act too. */
  armedTalk: () => ComposedToken[] = () => [];
  /** The window's own word that a matter changed is going out (its listener skips it). */
  private ownWord = false;
  private tellMatters(): void {
    this.ownWord = true;
    try {
      window.dispatchEvent(new CustomEvent('sovereign:matters-changed'));
    } finally {
      this.ownWord = false;
    }
  }
  /** The talk's deed chips armed, as last painted (deedsChanged repaints on a change). */
  private armedSig = '';

  /** crime-flow G, THE TALK'S ASKS ON THE PAGE (the user 12-01: the parley drawer "still is a
   *  thing ... it was meant to bring up the new complete page"): DialoguePanel draws what the
   *  Matters drawer held (ask about, spread word, his scheme, what he owes, put to them...)
   *  into this node, with listeners of its own; it is kept across the left page's repaints. */
  private readonly asksEl: HTMLElement = (() => {
    const el = document.createElement('div');
    // `folio`: the parley's own tile and question styles (theme.css `.folio .dlg-*`)
    el.className = 'pmw-asks folio';
    return el;
  })();
  /** The souls "With <name>" was last drawn for. */
  private withSig = '';

  private mode: Mode = 'free';
  /** The chronicle (UIOverlay's push): the free view's lines only. */
  private chronicle: (text: string) => void = () => undefined;
  /** Whom the talk addresses and its case chip (setTalk); the case file has them only docked. */
  private talk = { cid: '', armed: '' };
  /** A free view opened over the docked page: the page comes back when HE shuts it (onClosed). */
  private redock = false;
  /** A link is handing the free view off (it may close it): that close never re-docks. */
  private handing = false;

  /** The deeds as last painted, and their signature (deedsChanged). */
  private deeds: KnownDeed[] = [];
  private deedSig = '';
  /** crime-flow F: the talk's deed list (GET /api/parley/deeds), the listeners it was judged
   *  for, its read (a failed read falls back to the panel's own deeds, as before); its
   *  search, pill and sort; the panel's deeds as they stood at the last read. */
  private tdeeds: TalkDeedRow[] = [];
  private tdeedsMembers = new Set<string>();
  private tdeedsState: 'reading' | 'ok' | 'fail' = 'reading';
  private tdeedsTok = 0;
  private tdeedsTimer = 0;
  private tdeedsBase = '';
  private readonly tbar = new ListToolbarState<TalkPill, TalkSort>('about', 'heard', TALK_SORTS, 'sovereign.matters.talksort');
  private readonly fbar = new ListToolbarState<'all', FreeSort>('all', 'due', FREE_SORTS, 'sovereign.matters.sort');

  /** His claims as last read; opened on them ("Your claims…"); the new
   *  matter in hand and its lists; the case whose swear choices are open and
   *  the bribe's sum; a case just brought (picked when its row lands). */
  private claims: PlayerClaim[] = [];
  private claimsRead = false;
  private claimsTok = 0;
  private ownOpen = false;
  private nm: NewMatter = { ...NM0 };
  private nmQuery = '';
  private soulsList: { cid: string; name: string; group: string }[] | null = null;
  private kindsList: PlantableKind[] | null = null;
  private nmReading = false;
  private swearOpen = '';
  private swearSum = 12;
  private pickCase = '';

  /** The case file and its board (caseFileView.ts): whom the talk beside
   *  addresses and the case chip armed (setTalk), the tie or put-to in hand,
   *  and the files read this open. */
  private readonly cv: CaseFileView;

  /** The talk's matters (docked). */
  private list: ParleyMatter[] = [];
  /** EACH VIEW ITS OWN PICK (review 11-24): a deed, a claim or a new matter picked in
   *  one never opens the other. `pick` is the view's that is up. */
  private readonly picks: Record<Mode, string> = { free: '', docked: '' };
  private get pick(): string {
    return this.picks[this.mode];
  }
  private set pick(id: string) {
    this.picks[this.mode] = id;
  }
  /** The view and pick last painted: a new one starts its pages at the top. */
  private painted = '';
  /** The verb whose choices are open on the right page ('' = none). */
  private openVerb = '';
  /** `${matter}|${verb}|${choice}` of the matter chip armed over the pen. */
  private armedKey = '';
  /** The two-step Bring (C5g-2a review): `deed|forum` armed until `until` (ms), held here so a
   *  live repaint of the page does not undo the first press. */
  private bringArm = { key: '', until: 0 };
  private reading = false;

  // ---- the docket (free) --------------------------------------------------
  private view: MattersView | null = null;
  private failed = false;
  private leaf: Leaf = 'before';
  private filter: Filter = 'all';
  private showAside = false;
  /** The "What you want" fold (remembered per viewer). */
  private showAims = false;
  /** The regent's decisions in a child lord's name: folded open, it is news he should see. */
  private showRegent = true;
  /** bf1105 (user 11-04): opened from a letter being written - only that reader's matters,
   *  and an answer chosen is added to the letter (the banner says so). null = the docket. */
  private answering: { cid: string; name: string; ids: Set<string> } | null = null;
  private answered = false;
  /** bf1105 (review 11-04): a letter is set aside for this window. Set by openAnswering and
   *  cleared ONLY on close, so another door to the docket meanwhile (which drops the
   *  'answering' filter) still sends him back to his letter when the window shuts. */
  private parked = false;
  /** The cases he knows of (GET /api/cases/known): the free view's In hand.
   *  (Its own list of wrongs went with deeds book P4: the Deeds book holds them.) */
  private cases: KnownCase[] = [];
  private casesRead = false;

  constructor(parent: HTMLElement) {
    super(parent, {
      cls: 'matters-panel pmw-panel',
      prefix: 'pmw',
      label: 'The matters before you',
      kicker: 'Before You',
    });
    this.cv = new CaseFileView({
      api: () => this.api,
      seq: () => this.seq,
      paint: () => this.paint(),
      head: (i, t, c, inf) => this.head(i, t, c, inf),
    }, '[matters]');
    this.cv.onArm = (t): void => this.onArm(t);
    // A charge laid from a case's page: the docket card and In hand's marks read afresh.
    // FR3 (Neon N6): beside the talk it is the talk's matters that are read (and the talk's
    // "Ask about a matter…" with them, onBrought); either way every other open view is told.
    this.cv.onCharged = (): void => {
      const mine = this.seq;
      if (this.mode === 'docked') {
        void this.loadTalk(mine);
        this.onBrought();
      } else {
        void this.loadDocket(mine);
        void this.loadCases(mine);
      }
      this.tellMatters();
    };
    this.cv.onOrdered = (): void => this.cv.onCharged('');
    // A case changed in another window (the Deeds book, a letter sealed): the case shown here is
    // read again (beside the talk the talk's own read, setMatterChips -> update, does it).
    window.addEventListener('sovereign:matters-changed', () => {
      const sc = this.ownWord || !this.isFree() ? null : this.shownCase();
      if (sc) void this.cv.loadFile(sc.caseId, true);
    });
    try {
      const f = window.localStorage.getItem('sovereign.matters.filter') as Filter | null;
      if (f && FILTERS.some((x) => x.key === f)) this.filter = f;
      this.showAims = window.localStorage.getItem('sovereign.matters.aims') === '1';
    } catch {
      /* storage unavailable: the default filter stands */
    }
    const host = window as FixtureHost;
    host.__mattersOpen = (o) => this.open(o);
    host.__mattersFixture = (view, o) => {
      this.enter('free');
      this.show();
      this.dress();
      this.seq++;
      this.view = view;
      this.failed = false;
      if (o?.agenda) this.leaf = 'agenda';
      if (o?.filter) this.filter = o.filter;
      if (o?.id) this.pick = o.id;
      if (o?.answering) this.answering = { ...o.answering, ids: new Set(o.answering.ids) };
      this.ensurePick();
      this.paint();
    };
  }

  override connect(api: Parameters<FolioWindow['connect']>[0], pushEvent: (text: string) => void): void {
    super.connect(api, pushEvent);
    this.chronicle = pushEvent;
    this.pushEvent = this.mode === 'free' ? pushEvent : () => undefined;
  }

  /** Up as the talk's page. */
  isDocked(): boolean {
    return this.isOpen() && this.mode === 'docked';
  }

  /** crime-flow G: the slot the talk's asks are drawn into, while docked (null otherwise). */
  asksHost(): HTMLElement | null {
    return this.isDocked() ? this.asksEl : null;
  }

  /** Up as the docket. */
  isFree(): boolean {
    return this.isOpen() && this.mode === 'free';
  }

  /** The talk's own closes (a tab, the talk ending, the chamber standing up):
   *  the docked page folds; a free view over everything is not the talk's to shut. */
  closeDocked(): void {
    this.redock = false;
    if (this.isDocked()) this.close();
  }

  /** Take a view. A switch closes the other first, by its own close path. */
  private enter(mode: Mode): void {
    if (this.isOpen() && this.mode !== mode) {
      if (this.mode === 'docked') this.redock = true;
      super.close();
    }
    // The docket's read is the free view's: another view's open reads it afresh (review 11-24).
    if (this.mode !== mode) {
      this.view = null;
      this.failed = false;
    }
    this.mode = mode;
    const docked = mode === 'docked';
    this.modal.root.classList.toggle('pmw-docked', docked);
    // Docked, not centred: the frame's width is the dock's (folio.css); free, a book's.
    this.frame.style.maxWidth = docked ? '' : '1180px';
    this.frame.setAttribute('aria-label', docked ? 'The matters of this talk' : 'The matters before you');
    this.pushEvent = docked ? () => undefined : this.chronicle;
    // The talk reaches the case file (Press them, Put to them) only beside it.
    this.cv.talkCid = docked ? this.talk.cid : '';
    this.cv.armedCase = docked ? this.talk.armed : '';
    // crime-flow G (Phase D's flag): beside the talk a case page says "What you can do", as the
    // Deeds book's does; its council door is Before You at the case's card (the page comes back
    // when that is shut). FR3 (Neon N11 / Carbon C1): Before You draws it too - ONE case page,
    // the same verbs (its card's own "Put to the council" is its council door); a talk opened
    // or a room shown from it puts the book away, as the Deeds book does.
    this.cv.acts = true;
    this.cv.onMatter = docked ? (id) => this.open({ id }) : null;
    this.cv.onTalk = docked ? () => undefined : () => this.close();
  }

  /** The skeleton's words for the view, and the docked page's Fold. */
  private dress(): void {
    const k = this.q('.fo-kicker');
    if (k) k.textContent = this.mode === 'docked' ? 'Matters of this Talk' : 'Before You';
    const fold = this.q('.pmw-fold');
    if (this.mode !== 'docked') fold?.remove();
    // FOLD THE PAGE (C5e-1 review): the page goes (its asks with it, crime-flow G);
    // the book brings the page back in one click.
    else if (!fold) {
      this.frame.insertAdjacentHTML('beforeend', '<button class="pmw-fold" type="button" data-act="fold" ' +
        'aria-label="Fold the page" title="Fold the page; the book beside the talk brings it back">' +
        'Fold<span class="pmw-fold-more"> the page</span></button>');
    }
  }

  // -------------------------------------------------------------------------
  // The free view's doors
  // -------------------------------------------------------------------------

  /** B: open, then shut. */
  toggle(): void {
    if (this.isFree()) this.close();
    else if (!this.isDocked()) this.open();
  }

  /** bf1105: open from a letter being written to `cid`: only the matters whose answer goes to
   *  them, under a banner that says an answer chosen here is added to the letter. */
  openAnswering(o: { cid: string; name: string; ids: string[] }): void {
    this.answering = { cid: o.cid, name: o.name, ids: new Set(o.ids) };
    this.answered = false;
    this.parked = true;
    this.leaf = 'before';
    this.open({ id: o.ids[0] });
  }

  /** Open the docket at a matter (a calendar line, a council chip) or at the agenda. */
  open(o?: { id?: string; agenda?: boolean }): void {
    if (!this.api) return;
    // any other door to the docket (no matter named, the agenda, another matter) is the whole
    // docket again
    if (this.answering && !(o?.id && this.answering.ids.has(o.id))) this.answering = null;
    const fresh = !this.isFree();
    this.enter('free');
    this.show();
    this.dress();
    if (o?.agenda && !this.answering) this.leaf = 'agenda';
    else if (o?.id || this.answering) this.leaf = 'before';
    if (o?.id) this.pick = o.id;
    this.openVerb = '';
    if (fresh) {
      this.cv.reset();
      this.claimsRead = false;
      this.casesRead = false;
      this.nm = { ...NM0 };
      this.soulsList = null;
      this.kindsList = null;
    }
    const mine = ++this.seq;
    this.ensurePick();
    this.paint();
    void this.loadDocket(mine);
    if (!this.answering) {
      void this.loadClaims(mine);
      void this.loadCases(mine);
    }
  }

  // -------------------------------------------------------------------------
  // The docked view: the parley's book
  // -------------------------------------------------------------------------

  /** The parley's dock side: the window takes the other side of it. */
  setSide(parleyLeft: boolean): void {
    this.modal.root.classList.toggle('pmw-dock-left', parleyLeft);
  }

  /** Step the frame past the parley's cast rail (`railW` its width in #ui's
   *  own px, 0 = none shown), so the rail stays in sight (C5e-1 review).
   *  Answers the frame's own width (0 while shut): the panel slims the rail
   *  where the page would be cramped (DialoguePanel.fitMattersRail). */
  stepPast(railW: number): number {
    this.modal.root.style.setProperty('--pmw-rail', railW > 0 ? `${railW + 14}px` : '0px');
    return this.isOpen() ? this.frame.offsetWidth : 0;
  }

  /** The talk beside it (DialoguePanel, whenever its chips row redraws): the
   *  soul addressed now and the case chip armed. Repaints only on a change. */
  setTalk(cid: string, armed: string): void {
    if (cid === this.talk.cid && armed === this.talk.armed) return;
    const turned = cid !== this.talk.cid;
    this.talk = { cid, armed };
    if (this.mode !== 'docked') return;
    // another soul addressed (one joined or left): whom "About them" means may have changed
    // (not while the open's own first read is out: it reads the talk as it stands)
    if (turned && this.tdeedsState === 'ok') this.rereadTalkDeeds();
    this.cv.talkCid = cid;
    this.cv.armedCase = armed;
    if (this.isOpen()) this.paint();
  }

  /** The parley's own keys pass while this is up beside it (the pen sends). */
  protected override ownsKey(e: KeyboardEvent): boolean {
    // (crime-flow G: and the asks drawn on this page - their little pen takes Enter itself)
    const t = e.target as HTMLElement | null;
    return this.mode !== 'docked' || !(t?.closest?.('.dialogue-panel') || t?.closest?.('.pmw-asks'));
  }

  /** Open beside the talk on its matters as last read; read them again at
   *  once. A docket door's view on top keeps the window. */
  openDocked(list: ParleyMatter[], armed: string, claims = false): void {
    if (!this.api || this.isFree()) return;
    this.enter('docked');
    this.list = list;
    this.armedKey = armed;
    this.openVerb = '';
    this.cv.clearSteps();
    // C5g-2a: "Your claims…" opens on his claims; every open reads them, and
    // the souls and tales of a new matter, afresh.
    // The book opens on the talk's matters, not on a claim left picked.
    this.ownOpen = claims;
    if (claims || this.pick === NEW_PICK || this.pick.startsWith(CLAIM_PICK)) this.pick = '';
    this.claimsRead = false;
    this.nm = { ...NM0 };
    this.soulsList = null;
    this.kindsList = null;
    this.swearOpen = '';
    this.pickCase = '';
    // crime-flow F: every open reads the talk's deeds afresh, "About them" first
    this.tdeeds = [];
    this.tdeedsState = 'reading';
    this.tdeedsBase = deedBase(this.knownDeeds());
    this.tbar.query = '';
    this.tbar.pill = 'about';
    if (this.pick.startsWith(DEED_PICK)) this.pick = '';
    this.show();
    this.dress();
    const mine = ++this.seq;
    this.cv.reset();
    this.ensurePick();
    this.reading = true;
    this.paint();
    void this.loadTalk(mine);
    void this.loadClaims(mine);
    void this.loadTalkDeeds(mine);
  }

  /** THE PANEL'S DEEDS MOVED (11-23): read again after a turn, the cast
   *  changed, a chip armed or set down. Repaints only when the deeds shown
   *  would change; a deed picked and gone (the listener has it now) gives
   *  way to the next pick. */
  deedsChanged(): void {
    if (!this.isDocked()) return;
    const ds = this.knownDeeds();
    // the talk's own list is judged by the same rules: read it again when they move
    const base = deedBase(ds);
    if (base !== this.tdeedsBase) {
      this.tdeedsBase = base;
      // (the open's own first read already reads the talk as it stands)
      if (this.tdeedsState !== 'reading') this.rereadTalkDeeds();
    }
    // a soul joined or left: "With <name>" and its picker are drawn again (crime-flow G), and
    // (FR3, Neon N10) "About them" / "They may not know" are read again for the new circle
    const ws = this.talkMembers().map((m) => `${m.cid}\u0001${m.name}`).join('\u0002');
    if (ws !== this.withSig && this.tdeedsState !== 'reading') this.rereadTalkDeeds();
    // a deed chip armed or set down from the talk's own list (no panel deed moved for it)
    const as = this.armedDeedSig();
    if (deedSig(ds) === this.deedSig && ws === this.withSig && as === this.armedSig) return;
    this.armedSig = as;
    this.ensurePick();
    this.paint();
  }

  /** A later read (after a turn): repaint on it, keeping the chosen matter.
   *  A case's file is read again (a turn may have added testimony); the
   *  page shows the last read until the new one lands. */
  update(list: ParleyMatter[]): void {
    this.list = list;
    if (!this.isDocked()) return;
    this.ensurePick();
    const m = this.list.find((x) => x.id === this.pick);
    const caseId = m ? caseIdOf(m) : '';
    this.cv.keepOnly(caseId);
    if (caseId) void this.cv.loadFile(caseId, true);
    void this.loadClaims(this.seq); // a turn may have told one of them
    this.rereadTalkDeeds(); // ...or a deed (it is no news to them now)
    this.paint();
  }

  // -------------------------------------------------------------------------
  // Reads
  // -------------------------------------------------------------------------

  /** Read his claims (a newer read wins); a failed read keeps the last. */
  private async loadClaims(mine: number): Promise<void> {
    if (!this.api) return;
    const tok = ++this.claimsTok;
    let got: PlayerClaim[] | null = null;
    try {
      const r = await this.api.claims();
      got = (r?.claims ?? []).filter((c) => c && c.deed_id && c.label);
    } catch (err) {
      console.warn('[matters] claims unread:', err);
    }
    if (mine !== this.seq || tok !== this.claimsTok) return;
    if (got) this.claims = got;
    this.claimsRead = true;
    this.ensurePick();
    this.paint();
  }

  /** THE TALK'S DEEDS (crime-flow F1): a newer read wins; a failed one keeps the last. */
  private async loadTalkDeeds(mine: number): Promise<void> {
    if (!this.api) return;
    const tok = ++this.tdeedsTok;
    try {
      // G2 (bench): the server counts a talk's souls from its first turn on, so the book opened
      // before a word was said read "You know of no deed that names anyone here" beside the very
      // soul a deed names - the page names whom he speaks with (the panel's own members)
      const who = this.talkMembers().map((m) => m.cid).filter(Boolean);
      const r = await this.api.parleyDeeds(who.length ? who : undefined);
      if (mine !== this.seq || tok !== this.tdeedsTok) return;
      this.tdeeds = (r?.deeds ?? []).filter((d) => d && d.id).map((d) => ({
        ...d, cast: d.cast ?? [], accuse: d.accuse ?? [], confront: d.confront ?? [],
      }));
      this.tdeedsMembers = new Set(r?.members ?? []);
      this.tdeedsState = 'ok';
    } catch (err) {
      console.warn('[matters] talk deeds unread:', err);
      if (mine !== this.seq || tok !== this.tdeedsTok) return;
      if (this.tdeedsState !== 'ok') this.tdeedsState = 'fail';
    }
    if (!this.isDocked()) return;
    this.ensurePick();
    this.paint();
  }

  /** Read the talk's deeds again, once for a burst (a turn's reads land together). */
  private rereadTalkDeeds(): void {
    if (!this.isDocked()) return;
    window.clearTimeout(this.tdeedsTimer);
    const mine = this.seq;
    this.tdeedsTimer = window.setTimeout(() => {
      if (mine === this.seq && this.isDocked()) void this.loadTalkDeeds(mine);
    }, 400);
  }

  private async loadTalk(mine: number): Promise<void> {
    if (!this.api) return;
    try {
      const r = await this.api.parleyMatters();
      if (mine !== this.seq) return;
      this.list = r.matters ?? [];
      this.reading = false;
      this.onList(this.list);
    } catch (err) {
      console.warn('[matters] talk unread:', err);
      if (mine !== this.seq) return;
      this.reading = false;
    }
    // A claim just brought (C5g-2a): its case's row, once listed, is shown.
    const brought = this.pickCase ? this.list.find((m) => caseIdOf(m) === this.pickCase) : undefined;
    this.pickCase = '';
    if (brought) this.pick = brought.id;
    this.ensurePick();
    this.paint();
  }

  private async loadDocket(mine = this.seq): Promise<void> {
    if (!this.api) return;
    try {
      let v = await this.api.matters();
      if (mine !== this.seq) return;
      if (this.answering) {
        const ids = this.answering.ids;
        v = { ...v, matters: v.matters.filter((m) => ids.has(m.id)) };
      }
      this.view = v;
      this.failed = v.ok === false && !v.matters.length;
    } catch (err) {
      console.warn('[matters] docket unread:', err);
      if (mine !== this.seq) return;
      this.failed = !this.view;
    }
    this.ensurePick();
    this.paint();
  }

  /** The open cases he knows of (cases_api.known_cases, the talk's own list). */
  private async loadCases(mine: number): Promise<void> {
    if (!this.api) return;
    try {
      const r = await this.api.casesKnown();
      if (mine !== this.seq) return;
      this.cases = (r?.cases ?? []).filter((k) => k && k.case_id);
    } catch (err) {
      console.warn('[matters] cases unread:', err);
      if (mine !== this.seq) return;
    }
    this.casesRead = true;
    this.ensurePick();
    this.paint();
  }

  // -------------------------------------------------------------------------
  // Closing
  // -------------------------------------------------------------------------

  protected override onClosed(): void {
    this.openVerb = '';
    // A tie begun, a put-to's or a swear's choices open: none outlives the page (C5d review).
    this.cv.clearSteps();
    this.swearOpen = '';
    this.reading = false;
    // ...nor the talk's own state in the case file.
    this.talk = { cid: '', armed: '' };
    this.cv.talkCid = '';
    this.cv.armedCase = '';
    this.bringArm = { key: '', until: 0 };
    this.nmQuery = '';
    if (this.mode === 'docked') {
      this.onShut();
      return;
    }
    const parked = this.parked;
    const answered = this.answered;
    this.answering = null;
    this.answered = false;
    this.parked = false;
    // RE-DOCK ONLY ON HIS OWN CLOSE (review 11-24): ✕, Escape, B, the backdrop. A close that
    // hands off (a link: the letter, the answer written, its own book; back to the letter set
    // aside) drops it - the parley's book brings the page back. Nor does the page come up
    // under or over another modal: it would take the book stack's top, and Escape with it.
    const redock = this.redock && !this.handing && !(parked && !answered);
    this.redock = false;
    if (parked && !answered) this.links.backToLetter?.();
    // ...asked once whatever opens in the same breath has opened (the backdrop's click, a link).
    if (redock) {
      queueMicrotask(() => {
        if (this.isOpen() || folioUpBesides(this)) return;
        if ([...document.querySelectorAll<HTMLElement>(MODALS)].some((n) => n.style.display !== 'none' && !n.hidden)) return;
        this.onRedock();
      });
    }
  }

  /** A link out of the free view: a close it makes on the way is a hand-off, never his own. */
  private handOff(go: () => void): void {
    this.handing = true;
    try {
      go();
    } finally {
      this.handing = false;
    }
  }

  /** ESCAPE BACKS OUT FIRST (C5d review): the book's Escape, asked while a
   *  tie is begun, a put-to's, a swear's or a verb's choices are open,
   *  cancels that step and leaves the page up; the next Escape folds it.
   *  Every other close (✕, Fold, the panel's own) folds at once. */
  override close(): void {
    const docked = this.mode === 'docked';
    if (escInHand() && this.isOpen() && (this.cv.stepInHand() || this.swearOpen || this.openVerb)) {
      this.cv.clearSteps();
      this.swearOpen = '';
      this.openVerb = '';
      this.paint();
      return;
    }
    // The panel's own Escape goes first (the drawer's "How do you bid them keep
    // it?" question, a confirm bar), as the chamber's does.
    if (docked && escInHand() && this.isOpen() && this.penEscape()) return;
    super.close();
  }

  // -------------------------------------------------------------------------
  // Picks
  // -------------------------------------------------------------------------

  private ensurePick(): void {
    if (this.mode === 'free') this.ensureFreePick();
    else this.ensureTalkPick();
  }

  private ensureTalkPick(): void {
    // His own picks (C5g-2a): a new matter holds; a claim holds while listed.
    if (this.pick === NEW_PICK) return;
    if (this.pick.startsWith(CLAIM_PICK)) {
      if (!this.claimsRead || this.claims.some((c) => CLAIM_PICK + c.deed_id === this.pick)) return;
      this.pick = '';
    }
    // A deed holds while the panel still lists it (11-23), or the talk's own list does (F).
    const deeds = this.knownDeeds();
    if (this.pick.startsWith(DEED_PICK) && (deeds.some((d) => DEED_PICK + d.id === this.pick)
      || this.tdeeds.some((d) => DEED_PICK + d.id === this.pick))) return;
    if (this.pick && this.list.some((m) => m.id === this.pick)) return;
    // The armed matter first (she reopens to change her mind), else the top;
    // no matter: the first deed shown (none while the list is read), else the first
    // claim; opened on his claims: the first claim, else a new one.
    const armedId = this.armedKey.split('|')[0];
    const claim = this.claims[0] ? CLAIM_PICK + this.claims[0].deed_id : '';
    const first = this.tdeedsState === 'ok' ? this.talkShown()[0]?.id : this.tdeedsState === 'fail' ? deeds[0]?.id : '';
    const deed = first ? DEED_PICK + first : '';
    this.pick = this.ownOpen
      ? claim || (this.claimsRead ? NEW_PICK : '')
      : (this.list.find((m) => m.id === armedId) ?? this.list[0])?.id ?? (deed || claim);
    this.openVerb = '';
  }

  /** Keep the chosen row if it is still there, else the docket's first matter.
   *  A matter named by its door waits for the docket's read. */
  private ensureFreePick(): void {
    const own = !this.answering;
    // On the agenda leaf the right page is one of its items (review 11-24).
    const ag = own && this.leaf === 'agenda' ? this.view?.agenda ?? [] : [];
    if (ag.length) {
      if (!ag.some((a) => a.matter_id === this.pick)) this.pick = ag[0].matter_id;
      return;
    }
    if (own && this.pick === NEW_PICK) return;
    if (own && this.pick.startsWith(CLAIM_PICK) && (!this.claimsRead || this.claims.some((c) => CLAIM_PICK + c.deed_id === this.pick))) return;
    if (own && this.pick.startsWith(CASE_PICK) && (!this.casesRead || this.moreCases().some((k) => CASE_PICK + k.case_id === this.pick))) return;
    if (!this.view) return;
    if (this.pick && this.view.matters.some((m) => m.id === this.pick)) return;
    const first = this.ordered()[0];
    // no card on the docket but cases in hand: the first of them, not "Nothing waits on you"
    const hand = own && !first ? this.moreCases()[0] : undefined;
    this.pick = first ? first.id : hand ? CASE_PICK + hand.case_id : '';
  }

  private today(): number {
    return this.view?.today ?? 0;
  }

  /** Every matter in band order, soonest first within a band. */
  private ordered(): Matter[] {
    const t = this.today();
    const rank: Record<Band, number> = { week: 0, month: 1, later: 2, set_aside: 3 };
    return [...(this.view?.matters ?? [])].sort((a, b) => {
      const ra = rank[bandOf(a, t)];
      const rb = rank[bandOf(b, t)];
      if (ra !== rb) return ra - rb;
      // crime-flow F4: his sort orders what is in a band; soonest due breaks its ties
      if (this.fbar.sort === 'new' && (b.raised_day || 0) !== (a.raised_day || 0)) return (b.raised_day || 0) - (a.raised_day || 0);
      if (this.fbar.sort === 'grave') {
        const w = (m: Matter): number => (m.stakes?.length ?? 0) + (m.unknown_stakes ?? 0);
        if (w(b) !== w(a)) return w(b) - w(a);
        const c = (m: Matter): number => (m.cost_of_ignoring ? 1 : 0);
        if (c(b) !== c(a)) return c(b) - c(a);
      }
      const da = a.due_day || Number.MAX_SAFE_INTEGER;
      const db = b.due_day || Number.MAX_SAFE_INTEGER;
      if (da !== db) return da - db;
      return (a.raised_day || 0) - (b.raised_day || 0);
    });
  }

  private agendaPos(id: string): number {
    return (this.view?.agenda ?? []).findIndex((a) => a.matter_id === id);
  }

  /** The agenda the next sitting will hear: a matter set aside to a later
   *  sitting stays listed (marked) but is not counted as waiting - the same
   *  count the council strip shows (reports 221001/221045). */
  private liveAgenda(): MattersAgendaItem[] {
    const t = this.today();
    return (this.view?.agenda ?? []).filter((a) => !((a.deferred_until ?? 0) > t));
  }

  private waiting(): Matter[] {
    const t = this.today();
    // an answer in the post or an outgoing offer awaiting someone else is not waiting on him
    return (this.view?.matters ?? []).filter((m) =>
      !m.tabled && !((m.deferred_until ?? 0) > t) && !m.on_road
      && !(m.source === 'contract' && !!(m.ref as { outgoing_wait?: boolean } | undefined)?.outgoing_wait));
  }

  /** The cases he knows of that no docket card lists (a heard case, one told
   *  him): the talk's own merge (matters.case_rows), made here - a case is
   *  listed by a card whose id is `case:<id>` (a hall case) or whose ref names
   *  it (an inquiry, a wergild, a prisoner's). */
  private moreCases(): KnownCase[] {
    const listed = new Set((this.view?.matters ?? []).flatMap((m) => [m.id, String(m.ref?.case_id ?? '')]));
    return this.cases.filter((k) => !listed.has(`case:${k.case_id}`) && !listed.has(k.case_id));
  }

  /** The row a case is listed by, in the view that is up ('' = none). */
  private caseRowId(caseId: string): string {
    if (this.mode === 'docked') return this.list.find((m) => caseIdOf(m) === caseId)?.id ?? '';
    const cards = this.view?.matters ?? [];
    const card = cards.find((m) => fileCaseOf(m) === caseId)
      ?? cards.find((m) => m.id === `case:${caseId}` || m.ref?.case_id === caseId);
    if (card) return card.id;
    return this.moreCases().some((k) => k.case_id === caseId) ? CASE_PICK + caseId : '';
  }

  /** The case on the right page now, with its file read (null: none). */
  private shownCase(): ShownCase | null {
    let caseId = '';
    if (this.mode === 'docked') {
      const m = this.list.find((x) => x.id === this.pick);
      caseId = m ? caseIdOf(m) : '';
    } else if (this.pick.startsWith(CASE_PICK)) {
      caseId = this.pick.slice(CASE_PICK.length);
    } else {
      const m = this.view?.matters.find((x) => x.id === this.pick);
      caseId = m ? fileCaseOf(m) : '';
    }
    const f = caseId ? this.cv.files.get(caseId) : null;
    return caseId && f ? { caseId, f } : null;
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private paint(): void {
    if (!this.isOpen()) return;
    const ae = document.activeElement;
    if (ae instanceof HTMLInputElement && ae.classList.contains('pmw-nm-find') && this.frame.contains(ae)) {
      keepTyping(this.frame, '.pmw-nm-find', () => this.paintBody());
      return;
    }
    this.paintBody();
  }

  private paintBody(): void {
    // ANOTHER VIEW, ANOTHER PAGE (review 11-24): both pages start at the top on a switch of
    // view, the right page on a new pick; a repaint of the same keeps its place.
    const painted = `${this.mode}|${this.pick}`;
    if (painted !== this.painted) {
      const both = !this.painted.startsWith(`${this.mode}|`);
      for (const page of both ? ['.fw-left', '.fw-right'] : ['.fw-right']) {
        const host = this.q(page);
        if (!host) continue;
        host.scrollTop = 0;
        for (const s of host.querySelectorAll<HTMLElement>('.fw-scroll')) s.scrollTop = 0;
      }
      this.painted = painted;
    }
    if (this.mode === 'free') {
      this.paintSub();
      this.paintFreeLeft();
      this.paintFreeRight();
      return;
    }
    const typing = document.activeElement instanceof HTMLInputElement
      && document.activeElement.classList.contains('pmw-sum-n') ? document.activeElement : null;
    const caret = typing ? typing.selectionStart : null;
    this.paintAll();
    if (typing) {
      const n = this.q<HTMLInputElement>('.pmw-sum-n');
      if (n) {
        n.value = typing.value;
        n.focus();
        try { if (caret != null) n.setSelectionRange(caret, caret); } catch { /* number inputs refuse a range */ }
      }
    }
  }

  protected override infoCard(key: string): InfoCard | null {
    return key === 'board' ? BOARD_INFO : MATTER_INFO[key] ?? null;
  }

  /** What a matter's page needs of the view that is up. */
  private pageHooks(m?: { id: string }): MatterPageHooks {
    const free = this.mode === 'free';
    return {
      head: (i, t, c, inf) => this.head(i, t, c, inf),
      note: (k) => this.noteHtml(k),
      today: free ? this.today() : 0,
      open: this.openVerb,
      busy: this.busy,
      armed: free ? undefined : this.armedKey,
      council: free ? this.view?.council ?? null : null,
      agendaPos: free && m ? this.agendaPos(m.id) : -1,
      dossier: free && !!this.links.dossier,
      letters: free && !!this.links.letter && !this.parked,
      sourceLink: free && !!this.links.source && !this.parked,
    };
  }

  // ---- the docked view ----------------------------------------------------

  private paintAll(): void {
    this.deeds = this.knownDeeds();
    this.deedSig = deedSig(this.deeds);
    const names = [...new Set(this.list.map((m) => m.asks?.name || m.name).filter(Boolean))];
    const n = this.list.length;
    const dn = this.tdeedsState === 'ok' ? this.tdeeds.length : this.deeds.length;
    this.setSub(
      n
        ? `${cap(numberWord(n))} matter${n === 1 ? '' : 's'} · ${names.map(cap).join(', ')}`
        : dn ? `${cap(numberWord(dn))} deed${dn === 1 ? '' : 's'} you know of`
          : this.reading ? 'The clerks bring the docket…' : '',
    );
    this.paintLeft();
    this.paintRight();
  }

  private paintLeft(): void {
    const n = this.list.length;
    // crime-flow G: the asks are always on this page in a talk, so one short line says how it
    // works (the old lede listed what the bands below name themselves).
    const summary = this.talkMembers().length || n
      ? 'What you choose here rides your next words, and is done only when you send them.'
      : this.reading ? 'The clerks bring the docket…' : '';
    let html = summary ? `<p class="mw-summary">${esc(summary)}</p>` : '';
    html += '<div class="mw-bands fw-scroll">';
    // HEADED SECTIONS (crime-flow F3): this talk's matters and cases, the deeds, his claims.
    // crime-flow G: "With <name>" first - whom he speaks to (a picker in a group), their matters
    // and cases, then what he may ask or put to them (the panel's asks, drawn into the slot).
    html += this.withHeadHtml();
    if (n) {
      html += `<div class="pmw-sub"><span>Matters</span><span class="lw-count">${n}</span></div>`;
      for (const m of this.list) html += this.rowHtml(m);
    }
    html += '<div class="pmw-asks-slot"></div>';
    html += this.talkDeedsHtml();
    html += this.claimRows();
    html += '</div>';
    // the search keeps its focus and caret through a repaint (a turn landing while he types);
    // the asks node is put back in its slot whole (its listeners, an answer half typed)
    const typing = this.asksEl.contains(document.activeElement) ? document.activeElement as HTMLElement : null;
    keepTyping(this.frame, '.pmw-tbar input', () => {
      const host = this.paintPage('left', html);
      host?.querySelector('.pmw-asks-slot')?.replaceWith(this.asksEl);
    });
    typing?.focus({ preventScroll: true });
  }

  /** "With <name>" (crime-flow G): the soul addressed now; in a group, each soul a pick (the
   *  talk's own To), and "Everyone" while the line goes to all. */
  private withHeadHtml(): string {
    const ms = this.talkMembers();
    this.withSig = ms.map((m) => `${m.cid}\u0001${m.name}`).join('\u0002');
    if (!ms.length) return '';
    const to = ms.find((m) => m.cid === this.talk.cid);
    const who = to ? to.name : ms.length === 1 ? ms[0].name : 'everyone here';
    let html = `<div class="mw-band pmw-with"><span>${esc(`With ${who}`)}</span></div>`;
    if (ms.length >= 2) {
      const pill = (cid: string, label: string, title: string, on: boolean): string =>
        `<button type="button" class="tp-chip${on ? ' active' : ''}" data-act="with" data-cid="${esc(cid)}"` +
        ` title="${esc(title)}">${esc(label)}</button>`;
      html += '<div class="tp-chips pmw-with-pick" role="group" aria-label="Whom you speak to">' +
        ms.map((m) => pill(m.cid, cap(m.name), `Speak to ${cap(m.name)}`, m.cid === this.talk.cid)).join('') +
        pill('all', 'Everyone', 'Speak to everyone here', !to) + '</div>';
    }
    return html;
  }

  /** DEEDS YOU KNOW (11-23; crime-flow F3 a list that reads): its heading, the toolbar, the
   *  rows (each wraps; never an ellipsis) and the door to the book. A failed read draws the
   *  panel's own deeds as before. */
  private talkDeedsHtml(): string {
    if (this.tdeedsState !== 'ok') {
      if (!this.deeds.length) return '';
      let h = `<div class="mw-band"><span>Deeds you know</span><span class="lw-count">${this.deeds.length}</span></div>`;
      if (this.tdeedsState === 'reading') return `${h}<div class="lw-quiet">You call to mind what you know…</div>`;
      for (const d of this.deeds) h += this.deedRowHtml(d);
      return h + this.bookDoor();
    }
    if (!this.tdeeds.length) return '';
    return `<div class="mw-band"><span>Deeds you know</span><span class="lw-count">${this.tdeeds.length}</span></div>` +
      '<div class="lt-bar pmw-tbar">' +
      searchHtml({ value: this.tbar.query, placeholder: 'Search the deeds and names', aria: 'Search the deeds you know' }) +
      `<div class="pmw-tctl">${this.talkCtlHtml()}</div></div>` +
      `<div class="pmw-tlist">${this.talkListHtml()}</div>`;
  }

  /** Is a soul of this talk one his knowledge names in the deed? */
  private talkAbout(r: TalkDeedRow): boolean {
    return r.cast.some((c) => this.tdeedsMembers.has(c.id));
  }

  private talkPillOf(r: TalkDeedRow, p: TalkPill): boolean {
    return p === 'all' || (p === 'about' ? this.talkAbout(r) : r.tellable);
  }

  /** The rows the search and the pill let through, in the server's order (newest heard). */
  private talkShown(): TalkDeedRow[] {
    const rows = this.tdeeds.filter((r) => this.talkPillOf(r, this.tbar.pill) && this.tbar.matches(talkHay(r)));
    if (this.tbar.sort === 'grave') {
      rows.sort((a, b) => (Number(b.severity) || 0) - (Number(a.severity) || 0) || (Number(b.tier) || 0) - (Number(a.tier) || 0));
    }
    return rows;
  }

  private talkCtlHtml(): string {
    const hits = this.tdeeds.filter((r) => this.tbar.matches(talkHay(r)));
    const pill = (key: TalkPill, label: string, title: string): ToolChip =>
      ({ key, label, title, n: hits.filter((r) => this.talkPillOf(r, key)).length });
    return pillsHtml({ act: 'tpill', attr: 'pill', on: this.tbar.pill, items: [
      pill('about', 'About them', 'The deeds that name someone you speak with'),
      pill('tell', 'They may not know', 'The deeds someone here would learn from you'),
      pill('all', 'All', 'Every deed you know'),
    ] }) + sortsHtml({ act: 'tsort', attr: 'sort', on: this.tbar.sort, items: TALK_SORT_CHIPS });
  }

  private talkListHtml(): string {
    const rows = this.talkShown();
    let html = '';
    if (!rows.length) {
      const why = this.tbar.query.trim() ? 'Nothing you know matches that.'
        : this.tbar.pill === 'about' ? 'You know of no deed that names anyone here.'
          : this.tbar.pill === 'tell' ? 'There is nothing you know that those here do not.' : 'You know of no deed.';
      html += `<div class="lw-quiet pmw-tnone">${esc(why)}</div>`;
    } else if (this.tbar.sort === 'person') {
      // BY PERSON: under each soul his knowledge names in it (a deed of two stands under both),
      // by name; the deeds naming no one he knows last
      const groups = new Map<string, { name: string; here: boolean; rows: TalkDeedRow[] }>();
      for (const r of rows) {
        const cast = r.cast.length ? r.cast : [{ id: '', name: '', role: '' }];
        for (const c of cast) {
          const g = groups.get(c.id) ?? { name: c.name, here: this.tdeedsMembers.has(c.id), rows: [] };
          if (!g.rows.includes(r)) g.rows.push(r);
          groups.set(c.id, g);
        }
      }
      const order = [...groups.entries()].sort(([ka, a], [kb, b]) =>
        (ka ? 0 : 1) - (kb ? 0 : 1) || a.name.localeCompare(b.name) || ka.localeCompare(kb));
      for (const [k, g] of order) {
        html += `<div class="pmw-tgroup${g.here ? ' here' : ''}"><span>${esc(k ? cap(g.name) : 'No one you can name')}</span>` +
          `<span class="lw-count">${g.rows.length}</span></div>`;
        for (const r of g.rows) html += this.talkRowHtml(r);
      }
    } else {
      for (const r of rows) html += this.talkRowHtml(r);
    }
    return html + this.bookDoor();
  }

  /** One deed of the talk's list: the book's row (its kind mark, stamp and standing), wrapping. */
  private talkRowHtml(r: TalkDeedRow): string {
    const id = DEED_PICK + r.id;
    const on = this.deeds.find((d) => d.id === r.id)?.acts.some((a) => a.on) || this.talkArmed(r.id);
    return deedRowHtml(fromDeedRow(r), {
      selected: id === this.pick, cls: 'mw-row pmw-mrow', wrap: true, hideDate: true,
      attrs: `data-act="pick" data-id="${esc(id)}"`,
      tail: on ? `<span class="mw-tabled pmw-armed" title="Chosen — it rides your next words">${ico('quill')}</span>` : '',
    });
  }

  /** The door to the whole book (free and docked alike). */
  private bookDoor(): string {
    if (!this.links.deeds) return '';
    return '<button type="button" class="lw-row mw-row mw-bookdoor" data-act="deed-sheet">' +
      `<span class="mw-glyph">${ico('scroll')}</span><span class="mw-line">All deeds, cases and people: the Deeds book</span><span></span><span></span></button>`;
  }

  /** A pill, a sort or a keystroke: only the pills' counts and the list redraw (the search
   *  box is never redrawn under the typing). */
  private paintTalkList(): void {
    const ctl = this.q('.pmw-tctl');
    const list = this.q('.pmw-tlist');
    if (!ctl || !list) {
      this.paint();
      return;
    }
    ctl.innerHTML = this.talkCtlHtml();
    list.innerHTML = this.talkListHtml();
  }

  /** HIS CLAIMS (C5g-2a), and a new one: always at the foot of the list
   *  (`full` false, a filter's: only the row picked, if one is). */
  private claimRows(full = true): string {
    if (!full && this.pick !== NEW_PICK && !this.claims.some((c) => CLAIM_PICK + c.deed_id === this.pick)) return '';
    let html = '<div class="mw-band">Your claims</div>';
    for (const c of this.claims) {
      const id = CLAIM_PICK + c.deed_id;
      if (!full && id !== this.pick) continue;
      const told = (c.told ?? []).length;
      const state = c.case_id ? 'brought' : told ? `told ${told}` : 'not yet told';
      // His own claim: the shared row; no stamp (it is his say), its state at the end.
      html += deedRowHtml({ id: c.deed_id, kind: '', kindLabel: 'Your claim', head: cap(c.label), date: '' }, {
        selected: id === this.pick, cls: 'mw-row pmw-claim', wrap: true, hideDate: true, attrs: `data-act="pick" data-id="${esc(id)}"`,
        tail: `<span class="mw-due">${esc(state)}</span>`,
      });
    }
    if (!full) return this.pick === NEW_PICK ? html + this.newRow() : html;
    if (!this.claims.length) {
      html += `<div class="lw-quiet">${esc(this.claimsRead ? 'You have made no claim of your own.' : 'You call your claims to mind…')}</div>`;
    }
    return html + this.newRow();
  }

  /** + New matter, at the foot of his claims. */
  private newRow(): string {
    return `<button type="button" class="lw-row mw-row${this.pick === NEW_PICK ? ' on' : ''}" data-act="pick" data-id="${NEW_PICK}"` +
      ' title="Make up a claim of your own: whom, and what they did">' +
      `<span class="mw-glyph">${ico('quill')}</span><span class="mw-line">+ New matter</span><span></span><span></span></button>`;
  }

  private rowHtml(m: ParleyMatter): string {
    const on = m.id === this.pick;
    const armedHere = this.armedKey.split('|')[0] === m.id;
    const who = m.asks?.name || m.name || '';
    // The matter's title takes the row (two lines at most); whose it is goes
    // under it, smaller - a name beside it squeezed the title to "A th…".
    return (
      `<button type="button" class="lw-row mw-row pmw-mrow${on ? ' on' : ''}" data-act="pick" data-id="${esc(m.id)}" title="${esc(cap(m.line))}">` +
      `<span class="mw-glyph">${ico(m.is_rec ? 'council' : 'scroll')}</span>` +
      `<span class="pmw-mtx"><span class="mw-line">${esc(cap(m.line))}</span>` +
      (who && who !== UNKNOWN_NAME ? `<span class="pmw-masker">${esc(cap(who))}</span>` : '') + '</span>' +
      (armedHere ? `<span class="mw-tabled pmw-armed" title="Chosen — it rides your next words">${ico('quill')}</span>` : '<span></span>') +
      '<span></span></button>'
    );
  }

  /** A deed's row (11-23): what was done, how he has it under it, smaller. */
  private deedRowHtml(d: KnownDeed): string {
    const id = DEED_PICK + d.id;
    const head = cap(d.text);
    // How he has it: the stamp from the talk's own `via` and `belief` (an older
    // server sends no `via`: then no stamp, never a guessed one), and the hover words.
    return deedRowHtml({
      id: d.id, kind: d.kind ?? '', kindLabel: '', head, date: '', via: d.via, belief: d.via ? d.belief : undefined,
      title: [head, d.how].filter(Boolean).join(' · '),
    }, {
      selected: id === this.pick,
      cls: 'mw-row pmw-mrow',
      wrap: true,
      attrs: `data-act="pick" data-id="${esc(id)}"`,
      tail: d.acts.some((a) => a.on) ? `<span class="mw-tabled pmw-armed" title="Chosen — it rides your next words">${ico('quill')}</span>` : '',
    });
  }

  /** A DEED HE KNOWS (11-23): what was done, how he has it, and what he may
   *  do about it here, each act the panel's own. */
  private deedPage(d: KnownDeed | undefined, r?: TalkDeedRow): string {
    const id = d?.id ?? r?.id ?? '';
    const text = r ? cap(r.head || r.text) : d?.text ?? '';
    const how = d?.how || (r ? stampOf(r.via, r.belief)?.title ?? '' : '');
    const rx = r as (TalkDeedRow & { mundane_gathering?: boolean; year?: number | null }) | undefined;
    const when = r?.date || (rx?.year ? String(rx.year) : '');
    const meta = [r?.kind_label ? cap(r.kind_label) : '', when, r?.place ?? ''].filter(Boolean).join(' · ');
    const passage = [meta, how ? sentence(how) : ''].filter(Boolean).join(' — ');
    const castLine = r?.cast.length
      ? r.cast.map((c) => (c.role ? `${cap(c.name)} (${c.role.replace(/_/g, ' ')})` : cap(c.name))).join(', ')
      : '';
    let html = this.ownHead('A deed you know', text, 'known') +
      (passage ? `<p class="mw-passage">${esc(passage)}</p>` : '') +
      (castLine ? `<p class="pmw-hint pmw-tnamed">Named in it: ${esc(castLine)}</p>` : '') +
      `<section class="mw-sec">${this.head('quill', 'What you may do')}`;
    // The panel's own acts first (Keep quiet, Arrest...); from the talk's list (F1), what the
    // panel's capped lists left out, by the same rules; what may not be done, and why.
    // Suppress "Keep quiet…" on mundane public non-secret gatherings (bugs/inbox 20261209-155911).
    const mundane = !!rx?.mundane_gathering;
    const acts = (d?.acts ?? []).filter((a) => !(mundane && a.key === 'hush'));
    const more = r ? this.talkActs(r, acts) : [];
    const chips = acts.map((a) =>
      `<button type="button" class="tp-chip${a.warn ? ' pmw-warn' : ''}${a.on ? ' pmw-on' : ''}" data-act="deed"` +
      ` data-id="${esc(id)}" data-key="${esc(a.key)}" title="${esc(a.title)}">${esc(a.label)}</button>`).concat(more.map((a) =>
      `<button type="button" class="tp-chip${a.warn ? ' pmw-warn' : ''}${r && this.talkArmed(r.id, a.key) ? ' pmw-on' : ''}" data-act="tdeed" data-id="${esc(id)}"` +
      ` data-key="${esc(a.key)}" title="${esc(a.title)}">${esc(a.label)}</button>`));
    const nots: [string, string][] = [];
    if (r && !r.tellable && !acts.some((a) => a.key === 'tell') && r.tell_why) nots.push(['Tell', r.tell_why]);
    if (r && !acts.some((a) => a.key === 'accuse')) {
      for (const a of r.accuse) if (!a.pressable && a.why_not) nots.push([`Accuse ${a.doer}`, a.why_not]);
    }
    const can = chips.length;
    for (const [label, why] of nots) chips.push(`<button type="button" class="tp-chip" disabled title="${esc(why)}">${esc(label)}</button>`);
    html += chips.length ? `<div class="tp-chips mw-verbs">${chips.join('')}</div>` : '<div class="lw-quiet">There is nothing to do about it here.</div>';
    if (nots.length) html += `<ul class="mw-whynot">${nots.map(([l, w]) => `<li><b>${esc(l)}</b> — ${esc(w)}</li>`).join('')}</ul>`;
    if (can) html += '<p class="pmw-hint">What you choose rides your next words: add your own, or send it alone.</p>';
    if (this.links.deeds && id) {
      html += '<div class="tp-chips mw-verbs pmw-tsheet"><button type="button" class="tp-chip" data-act="deed-sheet"' +
        ` data-id="${esc(id)}" title="Everything you know of it, and what you may have done about it">Its page in the Deeds book</button></div>`;
    }
    return `${html}</section></div>`;
  }

  /** What the talk's list allows that the panel's own acts lack (its lists are cut at thirty):
   *  Tell, Put it to, Accuse - each the chip the panel would arm. */
  private talkActs(r: TalkDeedRow, have: KnownDeedAct[]): { key: string; label: string; title: string; warn: boolean }[] {
    const keys = new Set(have.map((a) => a.key));
    const out: { key: string; label: string; title: string; warn: boolean }[] = [];
    if (r.tellable && !keys.has('tell')) {
      out.push({ key: 'tell', label: 'Tell', warn: false, title: 'Tell it - everyone in earshot will hear, unless you whisper' });
    }
    for (const c of r.confront) {
      if (keys.has(`put:${c.doer_id}`)) continue;
      out.push({ key: `put:${c.doer_id}`, label: `Put it to ${c.doer}`, warn: true,
        title: 'Charge them with it to their face - they may own it, or deny it' });
    }
    if (!keys.has('accuse')) {
      for (const a of r.accuse) {
        if (a.pressable) out.push({ key: `accuse:${a.doer_id}`, label: `Accuse ${a.doer}`, warn: true, title: 'Lay it before a court, to their face' });
      }
    }
    return out;
  }

  /** A deed chip (Tell / Put it to / Accuse) armed over the pen on deed `id` - `key` (a talk
   *  list act's: 'tell', 'put:<cid>', 'accuse:<cid>') that one act only. */
  private talkArmed(id: string, key = ''): boolean {
    const [k, cid] = key.split(':');
    const verb = k === 'put' ? 'put_to' : k;
    return this.armedTalk().some((t) => t.deed_id === id && ['tell', 'put_to', 'accuse'].includes(t.verb)
      && (!key || (t.verb === verb && (!cid || t.target_cid === cid))));
  }

  /** The talk's armed deed chips, as one string (deedsChanged repaints when it moves). */
  private armedDeedSig(): string {
    return this.armedTalk().filter((t) => !!t.deed_id).map((t) => `${t.verb}|${t.deed_id}|${t.target_cid ?? ''}`).join(',');
  }

  /** The chip a talk list's act arms, read against the list as it stands NOW. */
  private talkToken(r: TalkDeedRow, key: string): ComposedToken | null {
    const text = cap(r.head || r.text);
    const gist = gistOf(text);
    if (key === 'tell') return r.tellable ? { verb: 'tell', deed_id: r.id, label: `Tell › ${gist}`, hint: text } : null;
    const [verb, cid] = key.split(':');
    if (verb === 'put') {
      const c = r.confront.find((x) => x.doer_id === cid);
      return c ? { verb: 'put_to', deed_id: r.id, target_cid: c.doer_id, label: `Put it to ${c.doer} › ${gist}`, warn: true } : null;
    }
    if (verb === 'accuse') {
      const a = r.accuse.find((x) => x.doer_id === cid && x.pressable);
      return a ? { verb: 'accuse', deed_id: r.id, target_cid: a.doer_id, label: `Accuse › ${a.doer}`, warn: true } : null;
    }
    return null;
  }

  /** The right page's own picks, in either view: a new matter, a claim. True when drawn. */
  private paintOwnRight(): boolean {
    if (this.pick === NEW_PICK) {
      this.readNewMatter();
      this.paintPage('right', this.newMatterPage());
      return true;
    }
    const claim = this.claims.find((c) => CLAIM_PICK + c.deed_id === this.pick);
    if (claim) {
      this.paintPage('right', this.claimPage(claim));
      return true;
    }
    return false;
  }

  /** A case's file on the right page, read once an open ('' file = read it). True when drawn. */
  private paintCase(caseId: string, draw: (f: CaseFile) => string): boolean {
    const f = this.cv.files.get(caseId);
    if (f) {
      this.paintPage('right', draw(f));
      return true;
    }
    if (f === undefined) {
      // Not read yet this open: read it (once - loadFile guards), and say so.
      void this.cv.loadFile(caseId);
      this.paintPage('right', `<div class="lw-blank mw-quietpage">${ico('lozenge')}<div>The clerks bring the file…</div></div>`, false);
      return true;
    }
    return false;
  }

  private paintRight(): void {
    if (this.paintOwnRight()) return;
    const deed = this.deeds.find((d) => DEED_PICK + d.id === this.pick);
    const row = this.tdeedsState === 'ok' ? this.tdeeds.find((d) => DEED_PICK + d.id === this.pick) : undefined;
    if (deed || row) {
      this.paintPage('right', this.deedPage(deed, row));
      return;
    }
    const m = this.list.find((x) => x.id === this.pick) ?? null;
    if (!m) {
      // THE ONE CALM LINE (11-23): no matter, no deed, no claim of his.
      this.paintPage(
        'right',
        `<div class="lw-blank mw-quietpage">${ico('lozenge')}<div>${esc(
          this.reading || !this.claimsRead || this.tdeedsState === 'reading' ? 'The clerks bring the docket…'
            : this.tdeeds.length ? 'Choose a deed on the left, and what you may do about it here is set down on this page.'
              : 'Nothing waits on you here, nor do you know of any deed to speak of.',
        )}</div></div>`,
        false,
      );
      return;
    }
    const caseId = caseIdOf(m);
    if (caseId && this.paintCase(caseId, (f) => this.casePage(caseId, f, m.source ?? '', m.line, talkMatter(m)))) return;
    this.paintPage('right', matterPage(talkMatter(m), this.pageHooks(m)));
  }

  /** A CASE'S FILE (cases C5e-1, plan 10h.3): only what the lord holds of
   *  it (caseFileView.ts), then what he may do about it - the card's own
   *  choices (none for a case the docket does not list). */
  private casePage(caseId: string, f: CaseFile, source: string, line: string, m: PageMatter | null): string {
    const c = f.case;
    const page = m ?? { id: `case:${caseId}`, line, verbs: [] };
    const h = this.pageHooks(page);
    // THE DOCKET CARD'S OWN (review 11-24): its dates under the standing, then who stands
    // where, the cost of letting it lie and the council's vote, the post over its verbs.
    const card = this.mode === 'free' && m ? m : null;
    // 1-4. What happened, what he has learned (his board), those in
    //      question, what is lacking, the leads.
    let html = caseHead(f, source, line, card ? datesHtml(card, h) : '') + this.cv.bodyHtml(caseId, f);
    if (card) html += standsHtml(card, h) + costHtml(card, h) + voteHtml(card, h);

    // 4b. A SWORN WITNESS (C5g-2a), while the case is open: the soul addressed
    //     is asked, paid or threatened to swear to it (whether they saw it or not).
    if (SWEAR_OPEN.has(c.state)) {
      html += `<section class="mw-sec">${this.head('known', 'A sworn witness')}${this.swearHtml(caseId)}</section>`;
    }

    // 5. What you may do: the card's own choices, as on any matter. crime-flow G: beside the talk
    //    the case page draws "What you can do" (cv.acts), so the card's choices it already offers
    //    (send someone to inquire, an audit, a charge, close it, put it to the council) are not
    //    drawn twice; the rest (bring them to answer, dismiss an officer, set it aside) stand.
    //    FR3 (Neon N11 / Carbon C1): Before You draws the same page, so the same rule; its card
    //    keeps "Put to the council" (the free page has no council door of its own).
    const shown = f.people ? dropCaseDupes(page, c.state, !!f.proof, this.mode === 'free') : page;
    if (shown.verbs.length || shown === page) {
      html += `<section class="mw-sec">${this.head('quill', 'What you may do')}${card ? postHtml(card) : ''}${verbsHtml(shown, h)}</section>`;
    }
    // ...and, on the docket, its place on the agenda and its own book.
    if (this.mode === 'free' && m) html += matterFoot(m, h);
    html += '</div>';
    return html;
  }

  // ---- the free view ------------------------------------------------------

  private paintSub(): void {
    if (!this.view) {
      this.setSub(this.failed ? 'The clerks cannot find the docket just now' : 'The clerks bring the docket…');
      return;
    }
    const c = this.view.council;
    const bits: string[] = [];
    const w = this.waiting().length;
    bits.push(w ? `${w} waiting on you` : 'nothing waiting on you');
    const ag = this.liveAgenda().length;
    if (ag) bits.push(`${ag} on the agenda`);
    if (c?.next_day) {
      const at = councilHourWords(c);
      bits.push(c.days_away === 0 ? `the council sits today${at ? ` ${at}` : ''}` : `the council sits ${c.day_name || dateText(c.next_day)}`);
    }
    this.setSub(bits.join(' · '));
  }

  /** The steward's one-sentence summary — fixed narration. */
  private summaryLine(): string {
    const t = this.today();
    const w = this.waiting();
    if (!w.length) {
      return this.liveAgenda().length
        ? 'Nothing waits on you; what you have put to the council waits on the council.'
        : 'Nothing waits on you. The household runs as it should.';
    }
    const soon = w.filter((m) => m.due_day && t && m.due_day - t <= 7);
    const n = w.length === 1 ? 'One matter waits on you' : `${cap(numberWord(w.length))} matters wait on you`;
    if (!soon.length) return `${n}; none falls due this week.`;
    const last = Math.max(...soon.map((m) => m.due_day));
    const by = last - t <= 0 ? 'today' : last - t === 1 ? 'tomorrow' : `before ${weekdayOf(last + 1)}`;
    const k = soon.length === 1 ? 'one falls due' : `${numberWord(soon.length)} fall due`;
    return `${n}; ${k} ${by}.`;
  }

  private paintFreeLeft(): void {
    const v = this.view;
    if (!v) {
      this.paintPage('left', `<div class="lw-wait">${this.failed ? 'The clerks cannot find the docket just now.' : 'The clerks bring the docket…'}</div>`);
      return;
    }
    // Answering for a letter: its reader's matters, no agenda (review 11-24).
    const agenda = !this.answering;
    let html =
      '<div class="mw-leaves" role="tablist">' +
      `<button type="button" class="mw-leaf${this.leaf === 'before' || !agenda ? ' on' : ''}" data-act="leaf" data-leaf="before" role="tab">Before you<span class="mw-leafn">${this.waiting().length}</span></button>` +
      (agenda ? `<button type="button" class="mw-leaf${this.leaf === 'agenda' ? ' on' : ''}" data-act="leaf" data-leaf="agenda" role="tab">The agenda<span class="mw-leafn">${this.liveAgenda().length}</span></button>` : '') +
      '</div>';
    html += this.leaf === 'agenda' && agenda ? this.agendaLeaf(v) : this.beforeLeaf(v);
    this.paintPage('left', html);
  }

  private beforeLeaf(v: MattersView): string {
    const t = this.today();
    let html = `<p class="mw-summary">${esc(this.summaryLine())}</p>`;
    // WHAT YOU WANT (matters epic P7): the lord's own ambitions, folded shut by
    // default so the docket stays the docket; a matter is what the world asks
    // of him, an aim is what he asks of it.
    const aims = (v.aims ?? []).filter((a) => a && a.trim());
    if (aims.length) {
      html +=
        `<button type="button" class="mw-aimsfold" data-act="aims" aria-expanded="${this.showAims}">` +
        `${ico(this.showAims ? 'chevron-down' : 'chevron-right')}<span>What you want</span></button>`;
      if (this.showAims) {
        html += `<ul class="mw-aims">${aims.map((a) => `<li>${ico('lozenge')}<span>${esc(sentence(a))}</span></li>`).join('')}</ul>`;
      }
    }
    // DECIDED IN YOUR NAME (regency, 11-05): a child lord rules nothing himself; his
    // regent's decisions, as his letters told them, folded like his aims (newest first).
    const ruled = (v.regent_decided ?? []).filter((d) => d && d.line);
    if (ruled.length) {
      html +=
        `<button type="button" class="mw-aimsfold" data-act="regent" aria-expanded="${this.showRegent}">` +
        `${ico(this.showRegent ? 'chevron-down' : 'chevron-right')}<span>Decided in your name</span>` +
        `<span class="lw-count">${ruled.length}</span></button>`;
      if (this.showRegent) {
        html += `<ul class="mw-aims mw-regent">${[...ruled].reverse().map((d) =>
          `<li>${ico('lozenge')}<span><b>${esc(d.name)}</b>: ${esc(sentence(d.line))}</span></li>`).join('')}</ul>`;
      }
    }
    for (const note of v.notes ?? []) html += `<div class="lw-note ok mw-settled">${esc(sentence(note))}</div>`;
    const all = this.ordered();
    // The filter ribbon: counts per filter; a filter never hides THIS WEEK. Its sort (crime-flow
    // F4) orders each band's rows; the shared toolbar draws both.
    if (all.length) {
      const pills = FILTERS.map((f) => ({ key: f.key, label: f.label,
        n: f.key === 'all' ? all.length : all.filter((m) => filterOf(m) === f.key).length }))
        .filter((f) => f.key === 'all' || f.n);
      html += '<div class="lt-bar mw-tbar">' + pillsHtml({ act: 'filter', attr: 'filter', items: pills, on: this.filter }) +
        sortsHtml({ act: 'fsort', attr: 'sort', items: FREE_SORT_CHIPS, on: this.fbar.sort }) + '</div>';
    }
    html += '<div class="mw-bands fw-scroll">';
    if (!all.length) {
      // With his own sections below (review 11-24), one quiet line: the full blank's
      // margin pushed them to the foot of the page.
      html += this.answering
        ? `<div class="lw-blank mw-none">${ico('council')}<div>No matter waits on you, and none is set aside.</div></div>`
        : '<div class="lw-quiet mw-noneline">No matter waits on you, and none is set aside.</div>';
    }
    for (const b of BANDS) {
      const rows = all.filter((m) => bandOf(m, t) === b.key);
      if (!rows.length) continue;
      // the matter a letter sent him to is always on the page (bf1104d, Argon)
      const shown = rows.filter((m) => this.filter === 'all' || filterOf(m) === this.filter
        || b.key === 'week' || m.id === this.pick);
      if (!shown.length) continue;
      if (b.key === 'set_aside') {
        html +=
          `<button type="button" class="mw-band mw-band-fold" data-act="aside" aria-expanded="${this.showAside}">` +
          `${ico(this.showAside ? 'chevron-down' : 'chevron-right')}<span>${esc(b.label)}</span><span class="lw-count">${shown.length}</span></button>`;
        if (!this.showAside && !shown.some((m) => m.id === this.pick)) continue;
      } else {
        html += `<div class="mw-band mw-band-${b.key}"><span>${esc(b.label)}</span><span class="lw-count">${shown.length}</span></div>`;
      }
      for (const m of shown) {
        const dim = this.filter !== 'all' && filterOf(m) !== this.filter;
        html += this.freeRowHtml(m, t, dim);
      }
    }
    // Below the docket (not while answering for a letter): the cases in hand,
    // the door to the Deeds book, his own claims - justice's business, shown
    // under All and Justice only (a row picked stays; review 11-24).
    const full = !all.length || this.filter === 'all' || this.filter === 'justice';
    if (!this.answering) html += this.inHandRows(full) + this.claimRows(full);
    html += '</div>';
    return html;
  }

  /** One line per matter, in the window's dress: its title (two lines at
   *  most) over whose business it is, its place on the agenda, the due chip. */
  private freeRowHtml(m: Matter, t: number, dim: boolean): string {
    const on = m.id === this.pick;
    const due = dueText(m.due_day, t);
    const warn = !!m.due_day && t > 0 && m.due_day - t <= 2;
    const pos = this.agendaPos(m.id);
    return (
      `<button type="button" class="lw-row mw-row pmw-mrow${on ? ' on' : ''}${dim ? ' mw-dim' : ''}" data-act="pick" data-id="${esc(m.id)}" title="${esc(cap(m.line))}">` +
      `<span class="mw-glyph">${ico(glyphOf(m))}</span>` +
      `<span class="pmw-mtx"><span class="mw-line">${esc(cap(m.line))}</span><span class="pmw-masker">${esc(kickerOf(m))}</span></span>` +
      (pos >= 0 ? `<span class="mw-tabled" title="On the agenda, ${ORDINALS[pos] ?? `#${pos + 1}`}">${ico('lozenge')}<b>${pos + 1}</b></span>` : '<span></span>') +
      (due ? `<span class="mw-due${warn ? ' warn' : ''}">${esc(due)}</span>` : '<span></span>') +
      '</button>'
    );
  }

  /** IN HAND (deeds book P4): the open cases he knows, each ONCE - those he
   *  knows of (cases_api.known_cases) and those a docket card names - in the
   *  shared standing marks, then one door to the Deeds book. It replaced
   *  "Cases you know of" and a capped list of wrongs that drew the Deeds
   *  window a second time. A case a card names picks its card (its file, its
   *  choices); any other its file. `full` false (a filter's): only a picked
   *  case row of its own (a card's row stands in the docket above). */
  private inHandRows(full: boolean): string {
    const seen = new Set<string>();
    const rows: { id: string; label: string; state: string; m: Matter | null }[] = [];
    for (const k of this.cases) {
      if (seen.has(k.case_id)) continue;
      seen.add(k.case_id);
      const id = this.caseRowId(k.case_id) || CASE_PICK + k.case_id;
      rows.push({ id, label: k.label, state: k.state, m: this.view?.matters.find((x) => x.id === id) ?? null });
    }
    // A card's case he holds no known-case row for: the card's own words (moreCases' naming).
    for (const m of this.view?.matters ?? []) {
      const cid = caseIdOf(m) || (m.id.startsWith('case:') ? m.id.slice(5) : '');
      if (!cid || seen.has(cid)) continue;
      seen.add(cid);
      // the card's own case state when its ref carries one: its marks, as every row
      const st = typeof m.ref?.state === 'string' ? m.ref.state : '';
      rows.push({ id: m.id, label: m.line, state: st, m });
    }
    const shown = rows.filter((r) => full || (r.id.startsWith(CASE_PICK) && r.id === this.pick));
    let html = '';
    if (shown.length) {
      html += `<div class="mw-band mw-inhand"><span>In hand</span><span class="lw-count">${shown.length}</span></div>`;
      for (const r of shown) {
        // Where it stands: the shared standing marks (its state words their hover);
        // a state they cannot draw (a grievance, a lapse) keeps its words, a
        // card without a known state its kicker.
        const words = r.state ? cap(r.state.replace(/_/g, ' ')) : r.m ? kickerOf(r.m) : '';
        const std = r.state ? caseStanding(r.state, words, false) : null;
        html += `<button type="button" class="lw-row mw-row pmw-mrow${r.id === this.pick ? ' on' : ''}" data-act="pick" data-id="${esc(r.id)}" title="${esc(cap(r.label))}">` +
          `<span class="mw-glyph">${ico('court')}</span>` +
          `<span class="pmw-mtx"><span class="mw-line">${esc(cap(r.label))}</span>` +
          (std || !words ? '' : `<span class="pmw-masker">${esc(words)}</span>`) + '</span><span></span>' +
          (std ? `<span class="dr-std">${standingMarksHtml(std)}</span>` : '<span></span>') + '</button>';
      }
    }
    if (full && this.links.deeds) {
      html += '<button type="button" class="lw-row mw-row mw-bookdoor" data-act="deed-sheet">' +
        `<span class="mw-glyph">${ico('scroll')}</span><span class="mw-line">All deeds, cases and people: the Deeds book</span><span></span><span></span></button>`;
    }
    return html;
  }

  private agendaLeaf(v: MattersView): string {
    const c = v.council;
    let html = `<p class="mw-summary">${esc(
      v.agenda.length
        ? 'The table hears these in order while it sits; what it does not reach waits for the next.'
        : 'Nothing is on the agenda. Put a matter to the council from its page, and it waits here for the next sitting.',
    )}</p>`;
    if (c && c.seated === false) {
      html += '<div class="lw-note err">No council sits. Name men to its seats in the Council window, and they will hear what is set here.</div>';
    } else if (c?.next_day) {
      html += `<div class="mw-sitting">${ico('council')}<span>${esc(
        c.days_away === 0 ? 'The council sits today.' : `The next sitting: ${c.day_name || ''}, ${dateText(c.next_day)}.`,
      )}</span></div>`;
    }
    html += '<ol class="mw-agenda fw-scroll">';
    v.agenda.forEach((a, i) => {
      html += this.agendaRow(a, i, v.agenda.length);
    });
    html += '</ol>';
    return html;
  }

  private agendaRow(a: MattersAgendaItem, i: number, n: number): string {
    const m = this.view?.matters.find((x) => x.id === a.matter_id) ?? null;
    const line = m ? cap(m.line) : a.line ? cap(a.line) : cap(a.kind.replace(/_/g, ' '));
    const on = m && m.id === this.pick;
    // The day's own sitting matter (baked at dawn) is not a tabled item: it
    // keeps its place and cannot be taken off from here.
    const fixed = !!a.baked;
    return (
      `<li class="mw-agrow${on ? ' on' : ''}">` +
      `<span class="mw-agn">${i + 1}</span>` +
      `<button type="button" class="mw-agline" data-act="pick" data-id="${esc(a.matter_id)}">${m ? `<span class="mw-glyph">${ico(glyphOf(m))}</span>` : ''}<span>${esc(line)}</span>` +
      (a.on_floor ? '<span class="mw-floor">before the table now</span>' : '') +
      ((a.deferred_until ?? 0) > this.today()
        ? `<span class="mw-floor">set aside until ${esc(dateText(a.deferred_until as number))}</span>` : '') +
      '</button>' +
      '<span class="mw-agmove">' +
      `<button type="button" class="mw-mv" data-act="move" data-id="${esc(a.matter_id)}" data-dir="-1" ${i === 0 || this.busy || fixed ? 'disabled' : ''} title="Hear it sooner" aria-label="Hear it sooner">${ico('chevron-up')}</button>` +
      `<button type="button" class="mw-mv" data-act="move" data-id="${esc(a.matter_id)}" data-dir="1" ${i === n - 1 || this.busy || fixed ? 'disabled' : ''} title="Hear it later" aria-label="Hear it later">${ico('chevron-down')}</button>` +
      `<button type="button" class="mw-mv" data-act="verb" data-id="${esc(a.matter_id)}" data-verb="untable" ${this.busy || a.on_floor || fixed ? 'disabled' : ''} title="Take it off the agenda" aria-label="Take it off the agenda">✕</button>` +
      '</span>' +
      this.noteHtml(`ag:${a.matter_id}`) +
      '</li>'
    );
  }

  private paintFreeRight(): void {
    if (!this.answering) {
      if (this.paintOwnRight()) return;
      const k = this.moreCases().find((x) => CASE_PICK + x.case_id === this.pick);
      if (k && this.paintCase(k.case_id, (f) => this.casePage(k.case_id, f, 'the case file', k.label, null))) return;
    }
    const v = this.view;
    if (!v) {
      this.paintPage('right', `<div class="lw-blank">${ico('council')}<div>${this.failed ? 'The clerks cannot find the docket just now.' : 'The clerks bring the docket…'}</div></div>`, false);
      return;
    }
    const m = v.matters.find((x) => x.id === this.pick) ?? null;
    if (!m) {
      this.paintPage(
        'right',
        `<div class="lw-blank mw-quietpage">${ico('lozenge')}<div>Nothing waits on you.</div>` +
          '<div class="mw-quietsub">When the treasury, the court, the cells or a letter needs your word, it is set here.</div></div>',
        false,
      );
      return;
    }
    const caseId = fileCaseOf(m);
    if (caseId && this.paintCase(caseId, (f) => this.answerBanner() + this.casePage(caseId, f, m.source_label || '', m.line, m))) return;
    this.paintPage('right', this.answerBanner() + matterPage(m, this.pageHooks(m)));
  }

  /** bf1105: the banner over a matter weighed for a letter - where the answer goes. */
  private answerBanner(): string {
    const a = this.answering;
    if (!a) return '';
    const who = a.name || 'them';
    return `<div class="mw-letter-banner">${ico('quill')}<span>${esc(`Answering in your letter to ${who}: choose an answer below and it is added to your letter, which opens again for you to seal. Close this window to go back to the letter without one.`)}</span></div>`;
  }

  // ---- his own matters (C5g-2a) -------------------------------------------

  /** "Ask them to swear to it…" on an open case: only with one soul addressed. */
  private swearHtml(caseId: string): string {
    if (this.mode !== 'docked') {
      return '<span class="tp-chips pmw-press"><button type="button" class="tp-chip" disabled' +
        ' title="Speak to someone to ask them to swear to it.">Ask them to swear to it…</button></span>' +
        '<ul class="mw-whynot"><li><b>Ask them to swear to it</b> — Speak to someone to ask them to swear to it.</li></ul>';
    }
    if (!this.cv.talkCid) {
      return '<p class="pmw-hint">Turn to one soul in the talk, and you may ask them to swear to it.</p>';
    }
    const on = this.swearOpen === caseId;
    let h = '<span class="tp-chips pmw-press">' +
      `<button type="button" class="tp-chip${on ? ' active' : ''}" data-act="swear-open" data-id="${esc(caseId)}"` +
      ' title="Ask the one you speak to to swear to it before the court, whether they saw it or not">Ask them to swear to it…</button></span>';
    if (on) {
      h += '<span class="tp-chips mw-choices pmw-put">' +
        `<button type="button" class="tp-chip" data-act="swear" data-id="${esc(caseId)}" data-mode="persuasion">Persuade them</button>` +
        `<button type="button" class="tp-chip pmw-warn" data-act="swear" data-id="${esc(caseId)}" data-mode="bribery">Bribe them</button>` +
        `<label class="pmw-sum"><input class="pmw-sum-n" type="number" min="1" max="9999" value="${this.swearSum}"` +
        ' aria-label="The bribe, in pence">pence</label>' +
        `<button type="button" class="tp-chip pmw-warn" data-act="swear" data-id="${esc(caseId)}" data-mode="intimidation">Threaten them</button>` +
        '<button type="button" class="tp-chip mw-cancel" data-act="swear-close">Not this</button></span>';
    }
    return h;
  }

  protected override onInput(e: Event): void {
    const t = e.target as HTMLInputElement | null;
    if (t?.classList?.contains('pmw-nm-find')) {
      this.nmQuery = t.value ?? '';
      keepTyping(this.frame, '.pmw-nm-find', () => this.paint());
      return;
    }
    if (t?.closest?.('.pmw-tbar')) {
      this.tbar.query = t.value ?? '';
      this.paintTalkList();
      return;
    }
    if (t?.classList?.contains('pmw-sum-n')) this.swearSum = Math.max(1, Math.min(9999, Math.floor(Number(t.value) || 0)));
  }

  /** The chapter head his own pages wear. */
  private ownHead(kick: string, title: string, icon = 'quill'): string {
    return '<div class="mw-chapter">' +
      `<div class="mw-kick">${ico(icon)}<span>${esc(kick)}</span></div>` +
      `<h2 class="mw-ttl pmw-ttl">${esc(cap(title))}</h2>` +
      `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
      '</div><div class="mw-leafbody fw-scroll">';
  }

  /** A CLAIM's page: whom he has told, and bringing it (or the case it is now). */
  private claimPage(c: PlayerClaim): string {
    let html = this.ownHead('Your claim', c.label) +
      '<p class="mw-passage">A tale of your own making. True or not, it is yours to keep, to tell, or to bring.</p>';
    const told = (c.told ?? []).filter((t) => t && t.cid);
    html += `<section class="mw-sec">${this.head('voice', 'Whom you have told', told.length ? String(told.length) : '')}` +
      (told.length ? `<div class="pmw-souls">${told.map((t) => this.soulRow(t.known === false ? '' : t.cid, t.name, '')).join('')}</div>`
        : '<div class="lw-quiet">No one yet. In a talk, “Spread word…” tells it to whoever hears you.</div>') +
      '</section>';
    html += `<section class="mw-sec">${this.head('quill', 'What you may do')}`;
    if (c.case_id) {
      const row = this.caseRowId(c.case_id);
      html += '<div class="lw-quiet">You have brought it: it stands as a case now.</div>' +
        (row ? `<div class="tp-chips mw-verbs"><button type="button" class="tp-chip" data-act="pick" data-id="${esc(row)}">See the case</button></div>` : '');
    } else {
      // a bringing of it (to either forum) on the road shuts both buttons until it lands or fails
      const ride = c.riding ? ridingWords(c.riding.to_name, c.riding.kind) : '';
      const armedTo = (forum: string): boolean =>
        !ride && this.bringArm.key === `${c.deed_id}|${forum}` && Date.now() <= this.bringArm.until;
      const bringBtn = (forum: string, title: string, label: string, again: string): string =>
        `<button type="button" class="tp-chip pmw-warn${armedTo(forum) ? ' armed' : ''}" data-act="bring"` +
        ` data-id="${esc(c.deed_id)}" data-forum="${forum}" title="${esc(ride || title)}"${ride ? ' disabled' : ''}>${esc(armedTo(forum) ? again : label)}</button>`;
      if (ride) html += `<div class="lw-quiet">${esc(ride)}</div>`;
      html += '<div class="tp-chips mw-verbs">' +
        bringBtn('council', 'Your council opens an inquiry into it, in your name', 'Bring before the council',
          'Again to bring it before the council') +
        bringBtn('court', 'The court hears it as a charge, brought in your name', 'Bring before the court',
          'Again to bring it before the court') + '</div>' +
        '<p class="pmw-hint">The council looks into it; the court hears it as a charge. Either way it is brought in your name, and a tale shown false comes back on you.</p>';
    }
    return `${html}${this.noteHtml(`claim:${c.deed_id}`)}</section></div>`;
  }

  private soulRow(cid: string, name: string, line: string): string {
    return (
      '<div class="mw-stake mw-voter">' +
      faceSlot(cid, name, 'sm') +
      `<span class="mw-sn"><span class="mw-sname">${esc(cap(name || 'someone'))}</span>` +
      (line ? `<span class="mw-swhy">${esc(line)}</span>` : '') +
      '</span></div>'
    );
  }

  /** One step's choices as pills, grouped by their `group` (A–Z within each group). */
  private pillsHtml(act: string, rows: { value: string; label: string; group?: string }[]): string {
    const byGroup = new Map<string, typeof rows>();
    for (const r of rows) {
      const k = r.group ?? '';
      const arr = byGroup.get(k);
      if (arr) arr.push(r);
      else byGroup.set(k, [r]);
    }
    const ordered = [...byGroup.values()].flatMap((arr) => sortByLabel(arr, (r) => r.label));
    const searchable = ordered.length > 10;
    const shown = searchable && this.nmQuery.trim()
      ? ordered.filter((r) => !r.value || queryMatches(`${r.label} ${r.group ?? ''}`.toLowerCase(), this.nmQuery))
      : ordered;
    let h = searchable
      ? `<div class="lt-bar pmw-nm-bar"><label class="dw-search"><input type="search" class="fo-input pmw-nm-find" value="${esc(this.nmQuery)}" placeholder="Find…" aria-label="Filter choices" spellcheck="false" autocomplete="off" /></label></div>`
      : '';
    let g: string | null = null;
    for (const r of shown) {
      const rg = r.group ?? '';
      if (g === null || rg !== g) {
        if (g !== null) h += '</div>';
        g = rg;
        if (rg) h += `<div class="pmw-pickh">${esc(rg)}</div>`;
        h += '<div class="tp-chips pmw-pick">';
      }
      h += `<button type="button" class="tp-chip" data-act="${act}" data-v="${esc(r.value)}" data-l="${esc(r.label)}">${esc(r.label)}</button>`;
    }
    return (g !== null ? `${h}</div>` : `${h}<div class="lw-quiet">No match.</div>`);
  }

  /** A step chosen: what was picked, and a way back to choose again. */
  private chosenHtml(text: string, step: string): string {
    return `<div class="pmw-chosen"><span class="pmw-line">${esc(cap(text))}</span>` +
      `<button type="button" class="pmw-mark" data-act="nm-back" data-step="${step}">Choose again</button></div>`;
  }

  /** The souls he can name out of a talk: of the court, then known to him. */
  private async circleSouls(): Promise<{ cid: string; name: string; group: string }[]> {
    const api = this.api;
    if (!api) return [];
    const pool = new Map<string, { name: string; group: string }>();
    const [court, known] = await Promise.all([api.playerCircle('court'), api.playerCircle('known')]);
    for (const [group, rows] of [['Of the court', court.rows], ['Known to you', known.rows]] as const) {
      for (const r of rows ?? []) {
        if (r.id && !r.deceased && isNamedPerson(r.name, r.named) && !pool.has(r.id)) pool.set(r.id, { name: r.name, group });
      }
    }
    return [...pool].map(([cid, p]) => ({ cid, ...p }));
  }

  /** The souls and the tales a new matter picks from, read once an open. */
  private readNewMatter(): void {
    if (this.nmReading || (this.soulsList && this.kindsList) || !this.api) return;
    this.nmReading = true;
    const mine = this.seq;
    const api = this.api;
    void Promise.all([
      (this.mode === 'docked' ? this.namedSouls() : this.circleSouls()).catch(() => []),
      api.deedKinds().then((r) => r?.kinds ?? [], () => [] as PlantableKind[]),
    ]).then(([souls, kinds]) => {
      this.nmReading = false;
      if (mine === this.seq) {
        this.soulsList = souls;
        this.kindsList = kinds;
      }
      if (this.isOpen()) this.paint();
    });
  }

  /** + NEW MATTER: whom, what they did, and the second soul its tale names. */
  private newMatterPage(): string {
    const nm = this.nm;
    const souls = this.soulsList;
    const kinds = this.kindsList;
    const calling = '<div class="lw-quiet">You call the names to mind…</div>';
    let html = this.ownHead('A new matter', 'A claim of your own') +
      '<p class="mw-passage">Whom it is about, and what they did. No one hears of it until you tell it in a talk, or bring it before the council or the court.</p>';
    html += `<section class="mw-sec">${this.head('known', 'Of whom')}` + (nm.who ? this.chosenHtml(nm.whoName, 'who')
      : !souls ? calling : souls.length ? this.pillsHtml('nm-who', souls.map((s) => ({ value: s.cid, label: s.name, group: s.group })))
        : '<div class="lw-quiet">You can call no one to mind to speak of.</div>') + '</section>';
    if (!nm.who) return `${html}</div>`;
    html += `<section class="mw-sec">${this.head('scroll', `That ${nm.whoName}…`)}` + (nm.kind ? this.chosenHtml(nm.kindLabel, 'kind')
      : !kinds ? calling : kinds.length
        ? this.pillsHtml('nm-kind', kinds.map((k) => ({ value: k.kind, label: k.label, group: k.shame ? 'Shameful' : 'Other tales' })))
        : '<div class="lw-quiet">No tale comes to mind.</div>') + '</section>';
    if (!nm.kind) return `${html}</div>`;
    if (nm.second) {
      const ask = nm.second === 'victim' ? 'Against whom' : nm.second === 'beneficiary' ? 'For whom' : 'With whom';
      const others = (souls ?? []).filter((s) => s.cid !== nm.who).map((s) => ({ value: s.cid, label: s.name, group: s.group }));
      html += `<section class="mw-sec">${this.head('known', ask)}` + (nm.partner !== null
        ? this.chosenHtml(nm.partner ? nm.partnerName : 'No one named', 'partner')
        : this.pillsHtml('nm-partner', [{ value: '', label: 'No one named', group: 'Leave it vague' }, ...others])) + '</section>';
      if (nm.partner === null) return `${html}</div>`;
    }
    html += `<section class="mw-sec">${this.head('quill', 'Make it yours')}<div class="tp-chips mw-verbs">` +
      '<button type="button" class="tp-chip mw-primary" data-act="nm-make">Make it your claim</button></div>' +
      `${this.noteHtml('nm')}</section>`;
    return `${html}</div>`;
  }

  /** POST /api/claims: the claim made; its page is shown. */
  private async makeClaim(): Promise<void> {
    const nm = this.nm;
    if (!this.api || !nm.who || !nm.kind || this.busy) return;
    const mine = this.seq;
    this.busy = true;
    let r: { ok: boolean; deed_id?: string; label?: string; reason?: string };
    try {
      r = await this.api.newClaim({ who: nm.who, kind: nm.kind, ...(nm.partner ? { partner: nm.partner } : {}) });
    } catch (err) {
      r = { ok: false, reason: refusal(err) };
    }
    this.busy = false;
    if (mine !== this.seq) return;
    if (r.ok && r.deed_id) {
      const id = r.deed_id;
      this.nm = { ...NM0 };
      this.nmQuery = '';
      this.claims = [{ deed_id: id, label: r.label || `${nm.whoName}: ${nm.kindLabel.toLowerCase()}`, told: [] },
        ...this.claims.filter((c) => c.deed_id !== id)];
      this.pick = CLAIM_PICK + id;
      this.notes.set(`claim:${id}`, { text: 'It is your claim now. No one has heard it yet.', ok: true });
      void this.loadClaims(mine);
    } else {
      this.answerNote('nm', { ok: false, reason: r.reason }, '');
    }
    this.paint();
  }

  /** POST bring: before his council (an inquiry) or the court (a charge);
   *  the case it becomes is read in as a row (beside a talk, shown). */
  private async bring(deedId: string, forum: 'council' | 'court'): Promise<void> {
    if (!this.api || this.busy) return;
    const mine = this.seq;
    this.busy = true;
    let r: { ok: boolean; case_id?: string; line?: string; reason?: string };
    try {
      r = await this.api.bringClaim(deedId, forum);
    } catch (err) {
      r = { ok: false, reason: refusal(err) };
    }
    this.busy = false;
    // ORDERS TRAVEL (AFK-1129): the court's officer is not before him, so the charge goes
    // by letter - the composer opens to the carrier; once sealed, the page notes it rides.
    if (orderByLetter(r, () => {
      if (mine !== this.seq) return;
      this.answerNote(`claim:${deedId}`, { ok: true, lines: [] }, 'The order rides by letter.');
      this.paint();
      void this.loadClaims(mine);     // the claim now reads as riding: both Bring buttons shut
    })) return;
    // A case stands now, in either view and whatever became of the window (review 11-24):
    // the talk's asks read it, and so does every reader of the docket.
    if (r.ok) {
      this.onBrought();
      this.tellMatters();
    }
    if (mine !== this.seq) return;
    this.answerNote(`claim:${deedId}`, { ok: !!r.ok, reason: r.reason, lines: r.ok && r.line ? [r.line] : [] },
      forum === 'council' ? 'It is before your council.' : 'It is before the court.');
    if (r.ok) {
      void this.loadClaims(mine);
      if (this.mode === 'docked') {
        this.pickCase = r.case_id ?? '';
        void this.loadTalk(mine);
      } else {
        void this.loadDocket(mine);
        void this.loadCases(mine);
      }
    }
    this.paint();
  }

  // -------------------------------------------------------------------------
  // Acts
  // -------------------------------------------------------------------------

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    // The case board's acts (C5d): his marks, ties, presses and put-tos.
    if (this.cv.act(d, this.shownCase())) return;
    if (this.mode === 'free' && this.freeAct(el, d)) return;
    switch (d.act) {
      case 'fold':
        this.close();
        return;
      case 'with':
        if (d.cid) this.onAddress(d.cid); // the talk's To pick; setTalk repaints "With <name>"
        return;
      case 'deed': {
        // A deed's act (11-23), read against the panel's deeds as they stand
        // NOW: one no longer to be told (the listener has it now) or a doer
        // gone from the talk arms nothing. The page stays up; the act's own
        // arming repaints it with the chip marked (deedsChanged).
        const act = this.knownDeeds().find((x) => x.id === d.id)?.acts.find((a) => a.key === d.key);
        if (act) {
          act.run();
          return;
        }
        this.ensurePick();
        this.paint();
        return;
      }
      case 'pick':
        if (d.id) {
          this.pick = d.id;
          this.openVerb = '';
          this.cv.clearSteps();
          this.swearOpen = '';
          this.paint();
        }
        return;
      // ---- the talk's deed list (crime-flow F) ----
      case 'tdeed': {
        const r = this.tdeeds.find((x) => x.id === d.id);
        const t = r ? this.talkToken(r, d.key ?? '') : null;
        if (t) this.onArm(t);
        this.paint();
        return;
      }
      case 'tpill':
        if (d.pill === 'about' || d.pill === 'tell' || d.pill === 'all') this.tbar.pill = d.pill;
        this.paintTalkList();
        return;
      case 'tsort':
        if (this.tbar.setSort(d.sort)) this.paintTalkList();
        return;
      case 'deed-sheet':
        // the whole book over the page (docked: the page stays beside the talk)
        this.links.deeds?.(d.id || undefined);
        return;
      // ---- his own matters (C5g-2a) ----
      case 'bring': {
        const forum = d.forum === 'council' || d.forum === 'court' ? d.forum : null;
        if (!d.id || !forum || this.busy) return;
        // Not to be undone: a second press brings it (the folio's two-step).
        const key = `${d.id}|${forum}`;
        if (this.bringArm.key !== key || Date.now() > this.bringArm.until) {
          this.bringArm = { key, until: Date.now() + 6000 };
          this.paint();
          window.setTimeout(() => { if (this.bringArm.key === key && Date.now() > this.bringArm.until) this.paint(); }, 6100);
          return;
        }
        this.bringArm = { key: '', until: 0 };
        void this.bring(d.id, forum);
        return;
      }
      case 'swear-open':
        this.swearOpen = this.swearOpen === d.id ? '' : d.id ?? '';
        this.paint();
        return;
      case 'swear-close':
        this.swearOpen = '';
        this.paint();
        return;
      case 'swear': {
        // Read against the file and the talk NOW: an open case, one soul addressed.
        const sc = this.shownCase();
        const mode = d.mode === 'persuasion' || d.mode === 'bribery' || d.mode === 'intimidation' ? d.mode : null;
        if (this.mode !== 'docked' || !sc || sc.caseId !== d.id || !mode || !this.cv.talkCid || !SWEAR_OPEN.has(sc.f.case.state)) {
          this.paint();
          return;
        }
        const n = this.q<HTMLInputElement>('.pmw-sum-n');
        if (n) this.swearSum = Math.max(1, Math.min(9999, Math.floor(Number(n.value) || 0)));
        const m = this.list.find((x) => x.id === this.pick);
        this.swearOpen = '';
        this.onSwear(sc.caseId, sc.f.case.label || m?.line || 'the matter', mode, this.swearSum);
        this.paint();
        return;
      }
      case 'nm-who':
        if (!d.v) return;
        this.nmQuery = '';
        this.nm = { ...NM0, who: d.v, whoName: d.l ?? '' };
        this.paint();
        return;
      case 'nm-kind': {
        const k = (this.kindsList ?? []).find((x) => x.kind === d.v);
        if (!k) return;
        this.nmQuery = '';
        this.nm = { ...this.nm, kind: k.kind, kindLabel: k.label, second: k.second_role ?? '', partner: null, partnerName: '' };
        this.paint();
        return;
      }
      case 'nm-partner':
        this.nmQuery = '';
        this.nm = { ...this.nm, partner: d.v ?? '', partnerName: d.v ? d.l ?? '' : '' };
        this.paint();
        return;
      case 'nm-back':
        this.nmQuery = '';
        this.notes.delete('nm');
        if (d.step === 'who') this.nm = { ...NM0 };
        else if (d.step === 'kind') this.nm = { ...this.nm, kind: '', kindLabel: '', second: '', partner: null, partnerName: '' };
        else this.nm = { ...this.nm, partner: null, partnerName: '' };
        this.paint();
        return;
      case 'nm-make':
        void this.makeClaim();
        return;
      case 'open-verb':
        this.openVerb = this.openVerb === d.verb ? '' : d.verb ?? '';
        this.paint();
        return;
      case 'close-verb':
        this.openVerb = '';
        this.paint();
        return;
      case 'verb': {
        // Read against the list as it stands NOW (a fresher read may have
        // landed since the page was drawn): never arm a matter that is gone.
        const m = this.list.find((x) => x.id === d.id);
        const v = m?.verbs.find((x) => x.id === d.verb && x.enabled);
        if (!m || !v) {
          this.paint();
          return;
        }
        let choice: MatterChoice | null = null;
        if (d.choice) {
          choice = (v.choices ?? []).find((c) => c.id === d.choice && c.enabled !== false) ?? null;
          if (!choice) {
            this.paint();
            return;
          }
        } else if (v.choices && v.choices.length) {
          // a verb with choices is taken only by one of them
          this.openVerb = v.id;
          this.paint();
          return;
        }
        this.close();
        this.onPick({ matter: m, verb: v, choice });
        return;
      }
    }
  }

  /** The docket's own acts (free view). True when handled. */
  private freeAct(el: HTMLElement, d: DOMStringMap): boolean {
    switch (d.act) {
      case 'leaf': {
        this.leaf = d.leaf === 'agenda' ? 'agenda' : 'before';
        // The right page follows the leaf: the agenda's first item, or the
        // docket's first matter, unless the chosen one belongs there already.
        this.ensurePick();
        this.openVerb = '';
        this.paint();
        return true;
      }
      case 'filter': {
        this.filter = (d.filter as Filter) || 'all';
        try {
          window.localStorage.setItem('sovereign.matters.filter', this.filter);
        } catch {
          /* storage unavailable: the filter lasts this open only */
        }
        this.paint();
        return true;
      }
      case 'fsort':
        if (this.fbar.setSort(d.sort)) this.paint();
        return true;
      case 'aside':
        this.showAside = !this.showAside;
        this.paint();
        return true;
      case 'regent':
        this.showRegent = !this.showRegent;
        this.paint();
        return true;
      case 'aims':
        this.showAims = !this.showAims;
        try {
          window.localStorage.setItem('sovereign.matters.aims', this.showAims ? '1' : '0');
        } catch {
          /* storage unavailable: the fold lasts this open only */
        }
        this.paint();
        return true;
      case 'dossier': {
        const go = this.links.dossier;
        if (d.cid && go) this.handOff(() => go(d.cid as string));
        return true;
      }
      case 'letter': {
        // A match told by letter: the composer, to them, the match attached.
        const m = this.view?.matters.find((x) => x.id === d.id);
        const iid = String(m?.ref?.iid ?? '');
        const go = this.links.letter;
        if (!d.cid || !iid || !go) return true;
        this.handOff(() => go(d.cid as string, iid));
        return true;
      }
      case 'source': {
        const m = this.view?.matters.find((x) => x.id === this.pick);
        const go = this.links.source;
        if (m && go) this.handOff(() => go(m.source, m));
        return true;
      }
      case 'move':
        void this.move(d.id ?? '', Number(d.dir) || 0);
        return true;
      case 'verb':
        if (d.armedVerb === '1' && !this.armed(el, 'Again to seal it')) return true;
        void this.act(d.id ?? '', d.verb ?? '', d);
        return true;
      case 'deed-sheet':
        this.handOff(() => this.links.deeds?.(d.id || undefined));
        return true;
    }
    return false;
  }

  private async act(id: string, verb: string, d: DOMStringMap): Promise<void> {
    if (!this.api || this.busy || !id || !verb) return;
    const args: Record<string, unknown> = {};
    if (d.choice) {
      args.choice = d.choice;
      // A prisoner's decree and tabling read the FATE (matters._act_decree /
      // _act_table) - the same id, under the name that door asks for.
      const m = this.view?.matters.find((x) => x.id === id);
      if (m?.kind === 'prisoner') args.fate = d.choice;
    }
    if (d.until) args.until_day = Number(d.until);
    const key = verb === 'untable' && this.leaf === 'agenda' ? `ag:${id}` : id;
    // AN ACT IN FLIGHT (review 11-24): the window it was asked in may shut or change view
    // before the answer lands - the world's news still goes out, nothing else of it.
    const mine = this.seq;
    this.busy = true;
    this.paint();
    let r: MatterActResult | null = null;
    try {
      r = await this.api.mattersAct({ matter_id: id, verb, args });
    } catch (err) {
      console.warn('[matters] act failed:', err);
    } finally {
      this.busy = false;
    }
    const live = mine === this.seq;
    // bf1104 WP-A: a decision on a matter whose person is away is WRITTEN to them. Nothing
    // has happened yet: the composer opens with the answer attached; it lands when the
    // letter reaches them (user 11-04: no instant, invisible decisions).
    if (r && !r.ok && r.reason === 'by_letter' && r.letter_to?.cid) {
      if (!live) return;
      const to = r.letter_to;
      const m = this.view?.matters.find((x) => x.id === id);
      const v = m?.verbs.find((x) => x.id === verb);
      const ch = d.choice ? v?.choices?.find((c) => c.id === d.choice) : undefined;
      this.notes.set(key, { text: `Your answer is written to ${to.name || 'them'} — seal the letter and it goes.`, ok: true });
      this.openVerb = '';
      this.paint();
      if (this.answering) this.answered = true;   // back to the letter WITH it, not without
      const extra = r as { in_reply_to?: string; allow_captive_reply?: boolean };
      const a: MatterLetterAnswer = {
        cid: to.cid,
        name: to.name,
        matter_id: r.matter_id || id,
        verb: r.verb || verb,
        choice: r.choice ?? d.choice ?? null,
        args: extra.in_reply_to && !args.in_reply_to ? { ...args, in_reply_to: extra.in_reply_to } : args,
        prefill: r.prefill || '',
        line: m?.line ?? '',
        label: [v?.label, ch?.label].filter(Boolean).join(' — ') || verb,
        in_reply_to: extra.in_reply_to,
        allow_captive_reply: extra.allow_captive_reply,
      };
      this.handOff(() => this.links.answerByLetter?.(a));
      return;
    }
    if (r && !r.ok && r.reason === 'by_pending' && r.inst_id) {
      if (!live) return;
      const inst = r.inst_id;
      this.openVerb = '';
      this.paint();
      // the instrument's own page takes over; the set-aside letter must not open over it
      // (Argon 11-05) - it stays set aside, and comes back with the next answer to its reader
      if (this.parked) this.answered = true;
      this.handOff(() => this.links.pending?.(inst));
      return;
    }
    // C8 & Pillar 1: seat yielded, defied, or rising answered: refresh HUD/location and handle succession / game over.
    if (r?.ok && (verb === 'yield_crown' || verb === 'defy_council' || verb === 'crush_rising' || verb === 'concede_rising' || r.moved)) {
      window.dispatchEvent(new CustomEvent('sovereign:moved'));
    }
    if (r?.ok && r.game_over) {
      window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: r.game_over }));
    } else if (r?.ok && r.succession) {
      window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: r.succession }));
    }
    // a letter open beneath (its matter rows), and a talk's chips, read the docket afresh (Argon on bf1104d)
    this.tellMatters();
    // THE KNEEL OF THE DUBBING: the room draws him down on one knee before the
    // lord and rises him after the beat (InteriorTier); the free window folds so
    // the lord sees it, its line going to the chronicle (a talk's docked page stays).
    if (r?.ok && r.kneel?.cid) {
      window.dispatchEvent(new CustomEvent('sovereign:dub-kneel', { detail: r.kneel }));
      if (live && this.mode === 'free') {
        for (const line of r.lines ?? []) this.chronicle(`(${line})`);
        this.openVerb = '';
        this.close();
        return;
      }
    }
    if (!live) {
      if (r?.ok) for (const line of r.lines ?? []) this.chronicle(`(${line})`);
      return;
    }
    if (!r) {
      this.notes.set(key, { text: 'It could not be done just now.', ok: false });
    } else if (r.ok && r.confront?.cid) {
      // A confrontation is had face to face: the matter stays on the
      // docket (and rides the talk with them as a chip), and the lord is
      // pointed at the soul - their dossier says where they are.
      const who = r.confront;
      this.notes.set(key, {
        text: `Find ${who.name || 'them'} and have it out — the matter waits in your talk with them.`,
        ok: true,
      });
      const go = this.links.dossier;
      if (go) this.handOff(() => go(who.cid));
    } else {
      this.answerNote(key, r.ok ? r : { ...r, reason: TURNING_REFUSAL[r.reason ?? ''] ?? r.reason }, DONE_TEXT[verb] ?? 'It is done.');
    }
    this.openVerb = '';
    // crime-flow C3: "Open a case" - the brought crime's card is now its case's card: show that one
    if (r?.ok && verb === 'open_case' && r.case_id) this.pick = `case:${r.case_id}`;
    if (!this.answering) void this.loadCases(mine); // an inquiry closed or opened
    await this.loadDocket(mine);
  }

  private async move(id: string, dir: number): Promise<void> {
    if (!this.api || this.busy || !id || !dir || !this.view) return;
    const ids = this.view.agenda.map((a) => a.matter_id);
    const i = ids.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    const mine = this.seq;
    this.busy = true;
    this.paint();
    try {
      const r = await this.api.mattersAct({ matter_id: id, verb: 'reorder', args: { ids } });
      if (!r.ok && mine === this.seq) this.answerNote(`ag:${id}`, r, '');
    } catch (err) {
      console.warn('[matters] reorder failed:', err);
    } finally {
      this.busy = false;
    }
    if (mine !== this.seq) return;
    await this.loadDocket(mine);
  }
}

/** plot_depose.answer_council_turning's refusal keys, in words. */
const TURNING_REFUSAL: Record<string, string> = {
  no_such_ultimatum: 'There is no such demand before you.',
  no_ultimatum_standing: 'The council’s demand no longer stands.',
  unknown_choice: 'That is no answer to it.',
  failed: 'It could not be done just now.',
};

/** The fixed line written beside a verb when it succeeds and the server sent
 *  no lines of its own. */
const DONE_TEXT: Record<string, string> = {
  open_case: 'It is a case now.',
  let_lie: 'You let it lie.',
  keep_quiet: 'It is kept quiet.',
  table: 'It is on the agenda.',
  untable: 'It is off the agenda.',
  defer: 'It is set aside.',
  undefer: 'It is taken up again.',
  decree: 'Your word is given.',
  answer: 'Your answer is sent.',
  hear: 'It will be heard first at the next moot.',
  delegate: 'It is in the delegate’s hands.',
  release: 'They are let out of the gaol.',
  grant: 'The petition is granted.',
  refuse: 'The petition is refused.',
  seal: 'It is sealed, as the council advised.',
  rec_refuse: 'You refuse the council’s advice.',
  overrule: 'You overrule the council.',
  let_stand: 'The council’s ruling stands.',
  // deed reactions P6 (the server usually sends its own line)
  tell: 'You tell them of the match.',
  envoy: 'Your envoy is sent.',
  consent: 'You give your consent.',
  appeal: 'Your appeal is made.',
  hold_firm: 'You hold to the match.',
  relent: 'You relent.',
  bargain: 'You bargain with them.',
  again: 'Your answer is given.',
  once_was_enough: 'Your answer is given.',
  // C8: the council's ultimatum & Pillar 1/4 risings and war threats
  yield_crown: 'You give up the seat.',
  defy_council: 'You defy them. Those who turned have broken with you openly.',
  crush_rising: 'You move to crush the rising.',
  concede_rising: 'You concede to their demands.',
  war_warn_rival: 'A formal warning rides to their court.',
  war_prep_defence: 'The border watches are doubled.',
  dismiss_threat: 'The report is set aside.',
  // C6 (the server usually sends its own line)
  appoint_spy: 'Taken onto the staff.',
  spy_continue: 'Your word rides to the agent.',
  spy_watch: 'Your word rides to the agent.',
  spy_stand_down: 'Word to come home rides to the agent.',
  envoy_offer: 'The post is offered.',
  envoy_decline: 'The chancellor lets it drop.',
  envoy_continue: 'Your answer rides to the envoy.',
  envoy_polite: 'Your answer rides to the envoy.',
  withdraw_handoff: 'The post stays as it is.',
  // C7 (the server sends the demand's own terms)
  comply: 'Your answer is sealed and rides to them.',
};
