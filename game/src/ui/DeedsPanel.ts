import type {
  CaseFile, ComposedToken, DeedAwaiting, DeedCounterplay, DeedGroupKey, DeedReaction, DeedRow, DeedSheet, DeedsPerson, DeedsView,
  HeraldState, JusticeCaseRow, JusticeCasesView, KnownCase, OrderByLetter,
} from '../net/BackendAPI';
import { failedWords, orderByLetter, orderOf, ordersOf, pageLine, ridingWords } from './orderByLetter';
import { FolioWindow, cap, dateText, esc, faceSlot, hydrateFaces, ico, sentence, type InfoCard } from './folioWindow';
import { caseStanding, deedRowHtml, fromDeedRow, shortDate, stampOf } from './deedRow';
import { BOARD_INFO, CaseFileView, caseHead, escInHand, type ShownCase } from './caseFileView';
import { PersonOrders, personFileHtml } from './deedPersonView';
import { refusalOf } from './SearchPanel';
import { keepTyping, pillsHtml, searchHtml, sortsHtml, type ToolChip } from './listToolbar';

/** HOW THEY TOOK IT, the two axes (cases C5e-1): of the deed, and of the
 *  doer (only when the lord knows who did it). UI words; they/them only. */
const TOOK_DEED: Record<string, string> = { condemns: 'condemns it', excuses: 'excuses it', glad: 'is glad of it' };
const TOOK_DOER: Record<string, string> = { punish: 'wants them punished', shield: 'would shield them' };

/**
 * THE DEEDS WINDOW (bug inbox 2026-10-20; plans/deeds-window.md) — every deed
 * the lord knows, in one place, in the folio windows' language and the
 * Economy and Military books' sibling.
 *
 * "Do I really only know of 1 deed? Where can I access the deeds that I
 * know?" The Journal's old Deeds tab listed only the wrongs the justice code
 * could word; the Annals' life deeds (feasts, births, hunts, oaths, battles)
 * showed nowhere but eight lines on a dossier, and nothing was clickable.
 *
 * The LEFT page is the list: three groups (wrongs and grievances, your own
 * life, the household and realm), each folded or open with its count, rows
 * banded by year; a filter row and a search over the text, the names and the
 * places. Opened from a dossier it is filtered to that soul — their face, the
 * repute you know them by, a Clear chip — and a fourth group, what they saw
 * of you. The RIGHT page is the chosen deed's sheet from /api/deed/{id}:
 * everything the lord knows of it, and nothing he does not.
 *
 * It SHOWS; it never acts and never polls. It reads on every open, so a deed
 * learned in play is here the next time it is opened. Every field is read
 * defensively: a missing block draws nothing, never a throw; a failed fetch
 * draws a quiet line, never a blank page.
 *
 * THE BOOK'S LEFT PAGE (deeds book P3a, the user's chosen design): the search;
 * IN HAND, the open cases he knows, above both leaves; then two leaves over the
 * same rows - PEOPLE (you first, the coloured boxes under each name, one per
 * deed held against them) and DEEDS (by standing, newest heard, gravest). A
 * person chosen lists THEIR deeds by part (did / suffered / said of / knows).
 * Every sort and every box is the server's own field: never the idle league,
 * never an "importance" it did not send (they would leak hidden plots).
 */

type Filter = 'all' | DeedGroupKey | 'disbelieved';
type Leaf = 'people' | 'deeds';
type PeoplePill = 'all' | 'household' | 'council' | 'beyond';
type Sort = 'weight' | 'name' | 'new' | 'standing' | 'heard' | 'grave';

const FILTERS: { id: Filter; label: string; title?: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'wrongs', label: 'Wrongs', title: 'Wrongs and grievances' },
  { id: 'life', label: 'Your life', title: 'Your own life' },
  { id: 'realm', label: 'Realm', title: 'The household and realm' },
];
const PEOPLE_PILLS: [PeoplePill, string][] = [['all', 'All'], ['household', 'Household'], ['council', 'Council'], ['beyond', 'Beyond']];
const PEOPLE_SORTS: [Sort, string][] = [['weight', 'Weight'], ['name', 'Name'], ['new', 'Newest word']];
const DEED_SORTS: [Sort, string][] = [['standing', 'By standing'], ['heard', 'Newest heard'], ['grave', 'Gravest']];
/** The default sort's sections: a wrong by how far it has gone, then life and the realm. */
const STANDING_SECS: [string, string, string][] = [
  ['unanswered', 'moot', 'Unanswered wrongs'], ['underway', 'court', 'Under way'], ['ended', 'scroll', 'Settled'],
  ['life', 'sceptre', ''], ['realm', 'realms', ''],
];
/** Faces on a deed's page past the cast before "and N others know" (the design's six). */
const KNOWERS_SHOWN = 6;
/** The doom stop's tone and words by the end (deedRow's END_WORDS and its marks' tones). */
const END_STOP: Record<string, [cls: string, words: string]> = {
  doomed: ['doomed', 'Doom spoken'], cleared: ['cleared', 'Cleared'], forgiven: ['forgiven', 'Forgiven'],
};

/** NEW TO YOU: the newest minute the lord had heard of when he last closed the
 *  book, kept per lord (his own id, as InteriorTier keeps his spot: another
 *  world never answers). None stored (the first open) marks nothing new. */
const SEEN_KEY = 'sovereign.deeds.seen:';
/** The leaf he last chose (the first time ever: People). */
const LEAF_KEY = 'sovereign.deeds.leaf';
/** In hand folded ('1') or open, kept as the leaf is; its rows shown before "and N more". */
const HAND_KEY = 'sovereign.deeds.handFolded';
const HAND_SHOWN = 3;

/** THE MOOT ROLL'S SECTIONS (P9: the old roll retired into the book), in the
 *  order a case's one court tag is chosen and its roll-only rows are listed. */
type RollSec = 'mine' | 'against' | 'heard' | 'read' | 'church' | 'bound';
const ROLL_SECS: RollSec[] = ['mine', 'against', 'heard', 'read', 'church', 'bound'];
interface RollEntry { sec: RollSec; c: JusticeCaseRow }
const MOOT_WORDS = 'Moot — no soul stands to answer it.';

/** /api/justice/cases by case id: each case once, under the first section that names it. */
function rollIndex(v: JusticeCasesView | null): Map<string, RollEntry> {
  const by = new Map<string, RollEntry>();
  for (const sec of ROLL_SECS) {
    const rows = !v ? [] : sec === 'mine' ? (v.mine ? [v.mine] : []) : v[sec] ?? [];
    for (const c of rows) if (c?.id && !by.has(c.id)) by.set(c.id, { sec, c });
  }
  return by;
}

/** The one court tag an In hand row carries (a label, not a button): where the
 *  roll has the case, the server's docket / court sentence on its hover. */
function courtTag(e: RollEntry): string {
  const c = e.c;
  const docket = e.sec === 'heard' || e.sec === 'read';
  let word: string;
  let tone = '';
  let title = (docket ? c.docket_line : c.court_line) || '';
  if (docket && c.chancellor) {
    word = 'The chancellor’s';
    tone = ' chan';
    title = [`${c.chancellor_name || 'Your chancellor'} has taken this one himself.`, c.docket_line || ''].filter(Boolean).join(' ');
  } else if (docket) {
    word = e.sec === 'heard' ? 'To be heard' : 'Read out';
    if (e.sec === 'heard') tone = ' hear';
  } else if (e.sec === 'church') word = 'Court of the faith';
  else if (e.sec === 'bound') word = 'Shire';
  else {
    tone = ' you';
    word = e.sec === 'against' && c.kind === 'grievance' ? 'A grievance against you' : 'Against you';
    const need = Number(c.oaths_needed) || 0;
    if (e.sec === 'mine' && need > 0) word += ` · ${Number(c.oaths_sworn) || 0} of ${need} oaths`;
  }
  return `<span class="dw-ctag${tone}"${title ? ` title="${esc(title)}"` : ''}>${esc(word)}</span>`;
}

export function deedsSeenMark(lordCid: string): number | null {
  if (!lordCid) return null;
  try {
    const raw = window.localStorage.getItem(SEEN_KEY + lordCid);
    const n = raw == null ? NaN : Number(raw);
    return Number.isFinite(n) ? n : null;
  } catch {
    return null;
  }
}

/** How many of a /api/deeds view's rows are new to him since he last closed
 *  the book (the bottom bar's count). 0 before his first close. */
export function freshDeedCount(view: DeedsView | null | undefined, lordCid: string): number {
  const mark = deedsSeenMark(lordCid);
  if (mark == null || !view) return 0;
  const ids = new Set<string>();
  for (const g of view.groups ?? []) {
    for (const r of g?.rows ?? []) if (r.learned_min != null && r.learned_min > mark) ids.add(r.id);
  }
  return ids.size;
}

/** A wrong's place in the default sort: nothing done, under way, or ended. */
function standingSec(r: DeedRow, g: DeedGroupKey): string {
  if (g !== 'wrongs') return g;
  const s = r.standing;
  if (s?.end) return 'ended';
  return s && (s.looked || s.charged) ? 'underway' : 'unanswered';
}

/** The group's own icon and its fallback label (the server sends the label). */
const GROUP_META: Record<DeedGroupKey | 'seen', { icon: string; label: string; info: string }> = {
  wrongs: { icon: 'moot', label: 'Wrongs and grievances', info: 'wrongs' },
  life: { icon: 'sceptre', label: 'Your own life', info: 'life' },
  realm: { icon: 'realms', label: 'The household and realm', info: 'realm' },
  seen: { icon: 'face', label: 'What they know of you', info: 'seen' },
};

/** What each section is and how it works, behind its (i). Plain words; the
 *  rules are the backend's (plans/deeds-window.md, the knowledge law). */
const INFO: Record<string, InfoCard> = {
  known: {
    title: 'How a deed becomes known',
    what: 'Only what you know is written here. A deed reaches you in one of these ways.',
    how: [
      'You did it, or took part in it.',
      'You saw it done. If you could not tell who did it, the doer stays unnamed.',
      'You were told: in a talk, by letter, at the moot, or by a confession.',
      'You found signs of it, or pieced it together from more than one sighting.',
      'The great days you lived through yourself (births, weddings, feasts, burials) are known to you without the telling.',
      'Someone whose name you have never learned stays nameless here.',
      'A deed you learn in play is here the next time you open this window.',
    ],
  },
  wrongs: {
    title: 'Wrongs and grievances',
    what: 'Crimes, secrets and wrongs you know of: done to you and yours, done by others, and your own.',
    how: [
      'The three small marks beside a wrong say how far it has gone: looked into, charged, and its end. A wrong nothing has been done about shows none.',
      'By standing, the wrongs nothing has been done about come first, then those under way, then those settled.',
      'Your own wrongs list who saw them done.',
    ],
  },
  hand: {
    title: 'In hand',
    what: 'The cases you know to be open: under inquiry, charged, or waiting to be heard.',
    how: [
      'Choose one to read its deed, or its file when no deed of it is in your book.',
      'The line under the heading says when your moot next sits, and the shire court.',
      'The small word on a case says where it stands at court: to be heard before you, read out for the chancellor to doom, taken by the chancellor himself, before the court of the faith, bound over to the shire, or against you.',
      'A case you pressed yourself may be withdrawn before it is heard.',
    ],
  },
  people: {
    title: 'People',
    what: 'Everyone your deeds name, as you know them. You come first.',
    how: [
      'The boxes under a name are the deeds you hold them to have done: the colour is the kind of deed, the height how grave it is.',
      'Weight is the gravity of those deeds added together. A deed you disbelieve weighs nothing.',
      'Newest word puts first those you most lately heard something of.',
      'Choose a name to see every deed that touches them.',
    ],
  },
  life: {
    title: 'Your own life',
    what: 'The deeds you did yourself, and the days of your life you lived through.',
  },
  realm: {
    title: 'The household and realm',
    what: 'The deeds of others that you have come to know: your household, your kin, your neighbours and the realm.',
  },
  seen: {
    title: 'What they know of you',
    what: 'The deeds of yours this soul saw with their own eyes.',
    how: ['What they were only told of you is not listed here.'],
  },
  // deed reactions P6
  awaiting: {
    title: 'Awaiting your word',
    what: 'Matches you are making, or that are made for you, which still wait on someone. They are dealt with in Before You.',
    how: [
      'A match binds when every party has answered and the last reply has reached the one who proposed it.',
      'A sealed match stays here while some of your side have not yet been told of it.',
    ],
  },
  took: {
    title: 'How they took it',
    what: 'What those you could have heard from made of it, as far as you can know.',
    how: [
      'Only a soul who spoke or wrote to you of it, one you questioned on it, or one it touches whom you have spoken with since they learned of it.',
      'Of the deed: whether they condemn it, excuse it or are glad of it. Of the doer, when you know who did it: whether they want them punished or would shield them.',
      'What anyone else thinks of it, you have not heard.',
      'A view can change: a talk, a gift or worse news may move it.',
    ],
  },
  cry: {
    title: 'Having it cried',
    what: 'Your herald rides to a place and cries the deed aloud: everyone there hears it at once, in every room and building.',
    how: [
      'Each who hears it takes their own view of it, and may speak of it after.',
      'Where the herald stands already, the cry is made at once; a far place takes days on the road.',
      'The herald cries one deed at a time. While riding, the herald cannot be sent again.',
      'A deed once cried cannot be unsaid.',
    ],
  },
  // crime-flow D1 (the user: "What does believe and disbelieve actually do?")
  belief: {
    title: 'Believe, Undecided, Disbelieve',
    what: 'Your own judgement of something you did not see for yourself. It is a note you keep, not an order, and no one else sees it.',
    how: [
      'What you are told arrives Undecided. What you saw or did yourself needs no judgement.',
      'It sorts and marks your book: a deed you disbelieve weighs nothing against a name, and its stamp is drawn dashed.',
      'It never stops you acting: you may open a case, question people, send someone to inquire or lay a charge, whatever you believe.',
      'Others hold their own beliefs. Yours does not change theirs, nor what truly happened.',
    ],
  },
  // the case file inside a deed's page: the Matters window's own card
  board: BOARD_INFO,
};

/** A deed kind's glyph, from the icon set (ui/icons.ts). First match wins;
 *  anything else draws the scroll. */
const KIND_GLYPH: [RegExp, string][] = [
  [/murder|poison|slay|slain|kill|executed|sacrificed|death|died|funeral|widow|stillbirth|miscarriage/, 'die'],
  [/bite/, 'die'],
  [/theft|embezzle|housebreak|debt|bribe|ransom|price|gift|favour|forgiven/, 'purse'],
  [/intimacy|lust|affair|tender|self_pleasure|seduc|lover/, 'heart'],
  [/slander|perjury|cheating|tongue|slight/, 'voice-whisper'],
  [/conceal|secret|complicity/, 'sneak'],
  [/assault|brawl|duel|violence|tortured/, 'violence'],
  [/trespass|escape/, 'door'],
  [/declared_war|war/, 'war'],
  [/battle|knighting|squire/, 'swords'],
  [/prisoner/, 'keep'],
  [/birth|naming|fosterage|life_saved|illness/, 'rise'],
  [/betroth|wedding|alliance/, 'hold-hands'],
  [/oath|fealty|vows|investiture|office|succession|title|officer/, 'sceptre'],
  [/feast|guest/, 'drink'],
  [/hunt|tournament|fair/, 'banner'],
  [/pilgrimage/, 'travel'],
  [/apprentice/, 'work'],
  [/calamity/, 'warn'],
];

/** A match's state, under its line in "Awaiting your word". */
const AWAIT_STATE: Record<string, string> = {
  open: 'Waiting on answers',
  sealed: 'Sealed; some of your side are not yet told',
  lapsed: 'Lapsed unsettled',
};

function glyphOf(kind: string): string {
  const k = (kind ?? '').toLowerCase();
  for (const [re, icon] of KIND_GLYPH) if (re.test(k)) return icon;
  return 'scroll';
}

const NUMBER_WORDS = [
  'no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
  'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen',
  'nineteen', 'twenty',
];
const countWord = (n: number): string => NUMBER_WORDS[n] ?? String(n);

/** An officer's due day against the sheet's `today` ("due tomorrow",
 *  "overdue since 3 March"); no `today` (an older server): the date. '' none. */
function dueWords(due: number, today: number): string {
  if (!due) return '';
  if (!today) return `due ${dateText(due)}`;
  const n = due - today;
  if (n < 0) return `overdue since ${dateText(due)}`;
  return n === 0 ? 'due today' : n === 1 ? 'due tomorrow' : `due in ${countWord(n)} days`;
}
const deedsWord = (n: number): string => `${countWord(n)} deed${n === 1 ? '' : 's'}`;

/** Any field of a row the search may match. */
function haystack(r: DeedRow): string {
  return [r.text, r.kind_label, r.place ?? '', r.date, r.year ?? '', r.status_label, ...(r.names ?? [])]
    .join(' \u0001 ')
    .toLowerCase();
}

function isWrongStatus(r: { status?: string; status_label?: string }): boolean {
  return !!r.status_label && !!r.status && r.status !== 'none';
}

/** The book's doors to the other windows (UIOverlay sets them). */
export interface DeedsLinks {
  /** A soul's dossier, raised above the book. */
  dossier?: (cid: string) => void;
  /** Before You at a matter (deed reactions P6: a match lives there; this
   *  window only flags it). */
  matters?: (id: string) => void;
  /** The Council window at the herald (no herald sits yet). */
  herald?: () => void;
}

export class DeedsPanel extends FolioWindow {
  links: DeedsLinks = {};
  /** Every deed he knows (/api/deeds, unfiltered): the Deeds leaf, and the
   *  rows the People leaf's boxes and the In hand band name. */
  private view: DeedsView | null = null;
  private failed = false;
  private byId = new Map<string, DeedRow>();
  private byCase = new Map<string, DeedRow>();
  /** The soul whose deeds the People leaf lists ('' none), and their rows. */
  private about: string | null = null;
  private aboutView: DeedsView | null = null;
  private aboutFailed = false;
  private aboutSeq = 0;
  private people: DeedsPerson[] | null = null;
  private peopleFailed = false;
  /** The open cases he knows (In hand), the server's order: soonest first. */
  private cases: KnownCase[] = [];
  /** THE MOOT ROLL (P9), read with In hand: the sitting, each case's court, the
   *  cases In hand does not list, the dooms spoken. null: unread or failed. */
  private roll: JusticeCasesView | null = null;
  private rollBy = new Map<string, RollEntry>();
  /** Dooms spoken unfolded; the roll-only cases whose Withdraw is in flight. */
  private doomsOpen = false;
  private readonly withdrawing = new Set<string>();
  /** The case whose file the right page shows ('' = a deed's sheet, as ever). */
  private caseShown = '';
  private readonly cv: CaseFileView;
  private leaf: Leaf = 'people';
  private ppill: PeoplePill = 'all';
  private psort: Sort = 'weight';
  private dsort: Sort = 'standing';
  /** The souls with nothing held against them, unfolded. */
  private othersOpen = false;
  /** In hand folded (a preference, kept across opens), and opened past three. */
  private handFolded = false;
  private handAll = false;
  /** The lord's own id (the people's row 0) and his watermark read at this open. */
  private lordCid = '';
  private mark: number | null = null;
  private filter: Filter = 'all';
  private showGatherings = false;
  private query = '';
  /** Folded sections: a preference, kept across opens. */
  private readonly folded = new Set<string>();
  private selected: string | null = null;
  private sheet: DeedSheet | null = null;
  private sheetState: 'none' | 'wait' | 'ok' | 'fail' = 'none';
  /** The sheets read since the window opened (a reopen reads afresh). */
  private readonly sheets = new Map<string, DeedSheet>();
  /** The memory read whole, by deed. */
  private readonly memOpen = new Set<string>();
  /** Bumped on every list read: a late answer for an old filter is dropped. */
  private listSeq = 0;
  private hay = new Map<string, string>();
  /** THE HERALD (deed reactions P6), read once per open: whether one sits,
   *  is free, is out on a cry, and where he may be sent. */
  private herald: HeraldState | null = null;
  /** The deed whose "Have it cried" places are open ('' = none). */
  private cryOpen = '';
  /** Deeds whose "and N others know" is unfolded; the person's file's orders. */
  private readonly knowOpen = new Set<string>();
  private readonly porders = new PersonOrders();
  /** The soul whose file the chosen deed was opened from ('' / null: the
   *  list, In hand, another window): only then does the page say "Back to". */
  private fromFile: string | null = null;
  /** The newest learned minute among the rows drawn this open: what he could
   *  have seen, and all the watermark may pass over. */
  private seenTop = -1;
  /** Told on close with the count still new to him (the Deeds tab's badge). */
  onSeen: (n: number) => void = () => undefined;
  /** crime-flow D4: a press / put-to chip from a case page, to arm over the talk's pen (the
   *  parley's own, as MattersWindow.onArm); nothing while no talk is wired. */
  onArm: (t: ComposedToken) => void = () => undefined;

  /** crime-flow D4: the talk beside the book (the parley, on every chips-row redraw, as
   *  MattersWindow.setTalk): whom it addresses and the case chip armed. Repaints only on a change. */
  setTalk(cid: string, armed: string): void {
    if (cid === this.cv.talkCid && armed === this.cv.armedCase) return;
    this.cv.talkCid = cid;
    this.cv.armedCase = armed;
    if (this.isOpen() && this.pageCase()) this.paintRight();
  }

  /** The book's own word that a matter changed is going out (its listener skips it: it reads afresh itself). */
  private ownWord = false;
  private tellMatters(): void {
    this.ownWord = true;
    try {
      window.dispatchEvent(new CustomEvent('sovereign:matters-changed'));
    } finally {
      this.ownWord = false;
    }
  }

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'deeds-panel', prefix: 'dw', label: 'Deeds', kicker: 'Deeds' });
    // The Economy book's tokens and components (.ew-*) dress this book too.
    this.frame.classList.add('ew');
    // The case file, the Matters window's own: inside a deed's page, and In
    // hand's file of a case with no deed in the book.
    this.cv = new CaseFileView({
      api: () => this.api,
      seq: () => this.seq,
      paint: () => this.paintRight(),
      head: (i, t, c, inf) => this.head(i, t, c, inf),
    }, '[deeds]');
    // crime-flow D3: the case page's own "What you can do" is drawn here; its council door is Before
    // You at the case's card; a talk opened from it puts the book away (the talk is the thing now)
    this.cv.acts = true;
    this.cv.onMatter = (id) => this.links.matters?.(id);
    this.cv.onTalk = () => this.close();
    // crime-flow D4: a live talk arms its chips from the book's case pages as from Before You's.
    // FR3 (Carbon C11): the book is a full-screen veil over the pen - armed, it steps aside so the
    // chip is seen and sent (as "Speak with them now" does)
    this.cv.onArm = (t) => {
      this.onArm(t);
      if (this.cv.talkCid) this.close();
    };
    // A charge laid: every page read of that case is stale (charged, may be
    // withdrawn), the lists and In hand are read again, and the other windows told.
    this.cv.onCharged = (caseId) => {
      for (const [id, s] of [...this.sheets]) if (s?.case_id === caseId) this.sheets.delete(id);
      this.tellMatters();
      void this.afterChange(this.sheet?.case_id === caseId ? this.selected ?? '' : '');
    };
    // An order on one of the case's souls sealed to its officer: the People rows and the
    // deed pages of that case are stale (they say what rides); read once, quietly.
    this.cv.onOrdered = (caseId) => {
      for (const [id, s] of [...this.sheets]) if (s?.case_id === caseId) this.sheets.delete(id);
      this.tellMatters();
      void this.load(true);
    };
    // FR3: A CASE CHANGED IN ANOTHER WINDOW (the talk's page, Before You, a letter sealed): the
    // case on this page is read again, so every open view of one case says the same
    window.addEventListener('sovereign:matters-changed', () => {
      const c = this.ownWord || !this.isOpen() ? '' : this.pageCase();
      if (c) void this.cv.loadFile(c, true);
    });
    // The bench's door (look bench): the list and a sheet from a payload; the
    // People leaf and In hand when their payloads are given (none: the Deeds
    // leaf, as the bench's older sets were drawn). `x` (deeds book P3b): case
    // files by id (a deed's page with its case), and a person's file (`person`
    // with `about`, their /api/deeds?about= view; no sheet then).
    (window as Window & {
      __deedsFixture?: (v: DeedsView, s: DeedSheet | null, h?: HeraldState | null,
        p?: { people: DeedsPerson[] } | null, c?: KnownCase[] | null,
        x?: { files?: Record<string, CaseFile | null>; about?: DeedsView | null; person?: string | null;
          roll?: JusticeCasesView | null; court?: boolean; dooms?: boolean } | null) => void;
    }).__deedsFixture = (v, s, h, p, c, x) => {
        this.show();
        this.seq++;
        this.listSeq++;
        this.setView(v);
        this.failed = false;
        this.herald = h ?? null;
        this.about = v.about?.cid ?? null;
        this.aboutView = v.about ? v : null;
        this.people = p?.people ?? null;
        this.lordCid = this.people?.find((x) => x.group === 'you')?.cid ?? '';
        this.mark = deedsSeenMark(this.lordCid);
        this.cases = c ?? [];
        this.setRoll(x?.roll ?? null);
        // the Moot button's view (In hand unfolded, every row) and Dooms spoken unfolded
        this.handAll = !!x?.court;
        if (x?.court) this.handFolded = false;
        this.doomsOpen = !!x?.dooms;
        this.caseShown = '';
        if (!p && !v.about) this.leaf = 'deeds';
        else if (v.about) this.leaf = 'people';
        this.cv.reset();
        for (const [id, f] of Object.entries(x?.files ?? {})) this.cv.files.set(id, f);
        if (x?.about || x?.person) {
          this.leaf = 'people';
          this.about = x.person ?? x.about?.about?.cid ?? null;
          this.aboutView = x.about ?? this.aboutView;
          if (!s) {
            this.selected = null;
            this.sheet = null;
            this.sheetState = 'none';
          }
        }
        if (s) {
          this.sheets.set(s.id, s);
          this.selected = s.id;
          this.sheet = s;
          this.sheetState = 'ok';
        }
        // a deed's page drawn with a soul chosen: opened from their file
        this.fromFile = s && this.leaf === 'people' ? this.about : null;
        this.render();
        this.revealPerson();
      };
    // THE MOOT BUTTON (P9): the HUD's Moot tab and its key open the book at the court.
    (window as Window & { __sovereignOpenCourt?: () => void }).__sovereignOpenCourt = () => this.court();
  }

  /** The court's business (the Moot button, its key M, Before You's justice
   *  door): In hand unfolded to every row, at its top. Pressed again while
   *  the book shows exactly that, it shuts, as every door does. */
  court(): void {
    if (this.isOpen() && this.handAll && !this.handFolded) {
      this.close();
      return;
    }
    this.open();
    if (!this.isOpen()) return;
    this.handFolded = false; // this open only: the kept fold is his own choice
    this.handAll = true;
    this.paintLeft();
    const hand = this.q('.dw-handlist');
    if (hand) hand.scrollTop = 0;
    this.listTop();
  }

  private async loadHerald(): Promise<void> {
    const api = this.api;
    if (!api) return;
    const seq = this.seq;
    try {
      const h = await api.herald();
      if (seq !== this.seq) return;
      this.herald = h ?? null;
    } catch {
      if (seq !== this.seq) return;
      this.herald = null;
    }
    this.paintRight();
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  /**
   * Open the window — unfiltered, or on one soul (`about`), and on one deed
   * (`deedId`) when asked. Opening it again while it is up re-filters it in
   * place: a dossier's Deeds button over a window already on another soul
   * moves it to this one.
   */
  open(o: { about?: string | null; deedId?: string | null } = {}): void {
    if (!this.api) return;
    const fresh = this.show();
    const about = o.about || null;
    const refilter = fresh || about !== this.about;
    if (fresh) {
      this.sheets.clear();
      this.memOpen.clear();
      this.query = '';
      this.filter = 'all';
      this.selected = null;
      this.sheet = null;
      this.sheetState = 'none';
      this.cryOpen = '';
      this.caseShown = '';
      this.othersOpen = false;
      this.knowOpen.clear();
      this.porders.reset();
      this.cv.reset();
      // a fresh read of everything (another world's lord, too, keeps no mark here)
      this.setView(null);
      this.failed = false;
      this.lordCid = '';
      this.mark = null;
      this.seenTop = -1;
      this.handAll = false;
      this.doomsOpen = false;
      this.withdrawing.clear();
      try {
        this.leaf = window.localStorage.getItem(LEAF_KEY) === 'deeds' ? 'deeds' : 'people';
        this.handFolded = window.localStorage.getItem(HAND_KEY) === '1';
      } catch {
        /* storage unavailable: the leaf of this session stands */
      }
      void this.loadHerald();
    }
    // The dossier's Deeds button: that soul's deeds, on the People leaf.
    if (about) this.leaf = 'people';
    if (refilter) {
      this.about = about;
      this.aboutView = null;
      this.aboutFailed = false;
      // A deed chosen on another soul's list stays open on the right only
      // when asked for again.
      if (!o.deedId && !fresh) {
        this.selected = null;
        this.sheet = null;
        this.sheetState = 'none';
        this.caseShown = '';
      }
    } else if (about && !o.deedId) {
      // The dossier's Deeds button on the soul already chosen: their FILE,
      // whatever deed or case the right page held.
      this.selected = null;
      this.sheet = null;
      this.sheetState = 'none';
      this.caseShown = '';
      this.cryOpen = '';
      this.cv.clearSteps();
    }
    if (o.deedId) {
      this.fromFile = null; // opened from another window: no "Back to"
      void this.choose(o.deedId, true);
    }
    this.render();
    if (fresh) void this.load();
    else if (refilter && about) void this.loadAbout();
    if (refilter && about) this.revealPerson();
    else if (refilter) this.listTop();
  }

  /** Scroll the chosen soul's row into the People list's view (the dossier's
   *  Deeds button). */
  private revealPerson(): void {
    if (!this.about || this.leaf !== 'people') return;
    const row = this.frame.querySelector<HTMLElement>(`.dw-prow[data-cid="${CSS.escape(this.about)}"]`);
    if (row) row.scrollIntoView({ block: 'nearest' });
    else this.listTop();
  }

  /** Back from one soul's deeds to everyone (the head's back arrow). */
  private unfilter(): void {
    this.about = null;
    this.aboutView = null;
    this.aboutSeq++;
    this.render();
    this.listTop();
  }

  /** ESCAPE BACKS OUT FIRST, as Before You's: a charge armed, a tie begun,
   *  a put-to's or the cry's choices open - that step is cancelled and the
   *  book stays; the next Escape closes it. Every other close shuts at once. */
  override close(): void {
    if (escInHand() && this.isOpen() && (this.cv.stepInHand() || this.cryOpen)) {
      this.cv.clearSteps();
      this.cryOpen = '';
      this.paintRight();
      return;
    }
    super.close();
  }

  protected override onClosed(): void {
    this.listSeq++;
    this.aboutSeq++;
    // an act still in flight from this open answers into nothing (its seq is old)
    this.busy = false;
    this.cv.clearSteps();
    if (!this.lordCid || !this.view) return;
    // NEW TO YOU: what he has now had before him is no longer new - only the
    // rows drawn this open (a leaf, a file, In hand he looked at), never the
    // rest. The first close of all (no mark yet, when nothing was new) marks
    // the whole book, an empty one too (0): the deeds he learns next are new.
    let top = this.mark ?? -1;
    if (this.mark == null) {
      for (const { r } of this.rowsOf(this.view)) if (r.learned_min != null && r.learned_min > top) top = r.learned_min;
      top = Math.max(0, top);
    }
    top = Math.max(top, this.seenTop);
    if (top !== this.mark) {
      try {
        window.localStorage.setItem(SEEN_KEY + this.lordCid, String(top));
      } catch {
        /* storage unavailable: the same rows are new again next time */
      }
    }
    this.onSeen(freshDeedCount(this.view, this.lordCid));
  }

  /** Keys 1 and 2 turn to People and Deeds (nothing else in the book takes
   *  them); every key stays the book's, as in every book. */
  protected override ownsKey(e: KeyboardEvent): boolean {
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (!typing && !e.repeat && !e.ctrlKey && !e.altKey && !e.metaKey && (e.key === '1' || e.key === '2')) {
      e.preventDefault();
      this.setLeaf(e.key === '1' ? 'people' : 'deeds');
    }
    return true;
  }

  private setLeaf(l: Leaf): void {
    try {
      window.localStorage.setItem(LEAF_KEY, l);
    } catch {
      /* storage unavailable: the leaf lasts this session only */
    }
    if (l === this.leaf) return;
    this.leaf = l;
    this.render();
    this.listTop();
  }

  private listTop(): void {
    const list = this.q('.dw-list');
    if (list) list.scrollTop = 0;
  }

  protected override infoCard(key: string): InfoCard | null {
    return INFO[key] ?? null;
  }

  // -------------------------------------------------------------------------
  // The wire
  // -------------------------------------------------------------------------

  private setView(v: DeedsView | null): void {
    this.view = v;
    this.hay = new Map();
    this.byId = new Map();
    this.byCase = new Map();
    for (const g of v?.groups ?? []) for (const r of g?.rows ?? []) {
      this.byId.set(r.id, r);
      if (r.case_id && !this.byCase.has(r.case_id)) this.byCase.set(r.case_id, r);
    }
  }

  private setRoll(v: JusticeCasesView | null): void {
    this.roll = v;
    this.rollBy = rollIndex(v);
  }

  /** Every row of a view, with its group, in the server's order. Excludes mundane
   *  worldgen Annals gatherings unless `includeAll` or the Past gatherings toggle is on. */
  private rowsOf(v: DeedsView | null, includeAll = false): { r: DeedRow; g: DeedGroupKey }[] {
    const raw = (v?.groups ?? []).flatMap((g) => (g?.rows ?? []).map((r) => ({ r, g: g.key })));
    if (includeAll || this.showGatherings) return raw;
    return raw.filter((x) => !(x.r as DeedRow & { mundane_gathering?: boolean }).mundane_gathering);
  }

  /** One open's reads: every deed, the people, the cases in hand, and the
   *  chosen soul's deeds when the window opened on one. `quiet`: read again
   *  after an act, the old rows standing until the new ones come. */
  private async load(quiet = false): Promise<void> {
    const api = this.api;
    if (!api) return;
    const seq = ++this.listSeq;
    const open = this.seq;
    if (!quiet) {
      this.people = null;
      this.peopleFailed = false;
      this.cases = [];
      this.setRoll(null);
    }
    if (this.about) void this.loadAbout();
    // an older read's answer never overwrites a newer one's (as the deeds' own below)
    const live = (): boolean => seq === this.listSeq && open === this.seq;
    void api.deedsPeople().then((r) => {
      if (!live()) return;
      this.people = r?.people ?? [];
      this.lordCid = this.people.find((p) => p.group === 'you')?.cid ?? this.lordCid;
      this.mark = deedsSeenMark(this.lordCid);
      this.render();
      if (!quiet) this.revealPerson();
    }, (err) => {
      if (!live()) return;
      console.warn('[deeds] the people could not be read:', err);
      this.peopleFailed = true;
      this.render();
    });
    void api.casesKnown().then((r) => {
      if (!live()) return;
      this.cases = (r?.cases ?? []).filter((c) => c && c.case_id);
      this.render();
    }, (err) => console.warn('[deeds] the cases in hand could not be read:', err));
    // the Moot Roll's payload (P9): a failure leaves the book as it was without it
    void api.justiceCases().then((r) => {
      if (!live()) return;
      this.setRoll(r ?? null);
      this.render();
    }, (err) => console.warn('[deeds] the moot roll could not be read:', err));
    try {
      const v = await api.deeds();
      if (seq !== this.listSeq || !this.isOpen()) return;
      this.setView(v ?? null);
      this.failed = !v;
    } catch (err) {
      if (seq !== this.listSeq || !this.isOpen()) return;
      console.warn('[deeds] the list could not be read:', err);
      if (!quiet) this.failed = true;
    }
    this.render();
    if (!quiet) {
      this.revealSelected();
      this.revealPerson();
    }
  }

  /** The chosen soul's deeds (/api/deeds?about=), each with their part. */
  private async loadAbout(): Promise<void> {
    const api = this.api;
    const cid = this.about;
    if (!api || !cid) return;
    const seq = ++this.aboutSeq;
    try {
      const v = await api.deeds(cid);
      if (seq !== this.aboutSeq || !this.isOpen()) return;
      this.aboutView = v ?? null;
      this.aboutFailed = !v;
    } catch (err) {
      if (seq !== this.aboutSeq || !this.isOpen()) return;
      console.warn('[deeds] their deeds could not be read:', err);
      this.aboutFailed = true;
    }
    this.render();
  }

  private async choose(id: string, reveal = false): Promise<void> {
    const api = this.api;
    if (!api || !id) return;
    // another page: a charge armed or a tie begun on the last one is let go
    if (id !== this.selected) this.cv.clearSteps();
    this.selected = id;
    this.caseShown = '';
    const have = this.sheets.get(id);
    if (have) {
      this.sheet = have;
      this.sheetState = 'ok';
      this.paintRight();
      this.markSelected();
      return;
    }
    this.sheet = null;
    this.sheetState = 'wait';
    this.paintRight();
    this.markSelected();
    if (reveal) this.revealSelected();
    const seq = this.seq;
    try {
      const s = await api.deed(id);
      if (seq !== this.seq || this.selected !== id) return;
      this.sheets.set(id, s);
      this.sheet = s;
      this.sheetState = s ? 'ok' : 'fail';
    } catch (err) {
      if (seq !== this.seq || this.selected !== id) return;
      console.warn('[deeds] the deed could not be read:', err);
      this.sheetState = 'fail';
    }
    this.paintRight();
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private render(): void {
    if (!this.isOpen()) return;
    this.setSub(this.subLine());
    this.paintLeft();
    this.paintRight();
  }

  private subLine(): string {
    const a = this.leaf === 'people' && this.about ? this.aboutView : null;
    const v = a ?? this.view;
    if (!v) return this.failed ? 'The record cannot be read.' : 'Reading the record…';
    const n = Number(v.total) || 0;
    if (a?.about && (this.about === this.lordCid || a.about.name === 'You')) {
      return n ? `Your own record: ${deedsWord(n)} known` : 'Your own record holds no deed yet';
    }
    if (a?.about) return `${cap(deedsWord(n))} known to you touching ${a.about.name}`;
    return n ? `You know of ${deedsWord(n)}` : 'You know of no deed yet';
  }

  private inFilter(r: DeedRow, g: DeedGroupKey): boolean {
    return this.filter === 'all' || (this.filter === 'disbelieved' ? r.belief === 'disbelieved' : g === this.filter);
  }

  private matches(r: DeedRow): boolean {
    const q = this.query.trim().toLowerCase();
    if (!q) return true;
    let h = this.hay.get(r.id);
    if (h === undefined) {
      h = haystack(r);
      this.hay.set(r.id, h);
    }
    return q.split(/\s+/).every((w) => h!.includes(w));
  }

  private paintLeft(): void {
    const v = this.view;
    if (!v) {
      const msg = this.failed ? 'The record of deeds cannot be read just now.' : 'Reading the record…';
      this.paintPage('left', `<div class="${this.failed ? 'lw-quiet dw-fail' : 'lw-wait'}">${esc(msg)}</div>`, false);
      return;
    }
    // In hand's own scroller keeps its place too (a Withdraw low in a long court list)
    const handTop = this.q('.dw-handlist')?.scrollTop ?? 0;

    const leaf =(l: Leaf, label: string, key: string): string =>
      `<button type="button" class="dw-leaf${this.leaf === l ? ' on' : ''}" data-act="leaf" data-leaf="${l}" role="tab" ` +
      `aria-selected="${this.leaf === l}" title="${esc(`${label} (${key})`)}">${label}</button>`;
    // THE SHARED TOOLBAR (crime-flow F2, listToolbar.ts): the same search, pills and sorts
    const html =
      '<div class="dw-tools">' +
      searchHtml({ value: this.query, placeholder: 'Search the deeds, names and places',
        aria: 'Search the deeds you know', extra: this.info('known') }) +
      '</div>' +
      this.handHtml() +
      `<div class="dw-leaves" role="tablist">${leaf('people', 'People', '1')}${leaf('deeds', 'Deeds', '2')}</div>` +
      `<div class="dw-ctl">${this.ctlHtml()}</div>` +
      `<div class="dw-list fw-scroll">${this.listHtml()}</div>`;
    // Typing in the search must survive a repaint: its focus and caret.
    keepTyping(this.frame, '.dw-search input', () => {
      this.paintPage('left', html);
      const hand = this.q('.dw-handlist');
      if (hand) hand.scrollTop = handTop;
    });
  }

  /** Only the list and the filter counts: what a keystroke in the search
   *  changes. The input itself is never redrawn under the typing. */
  private paintList(): void {
    const list = this.q('.dw-list');
    const ctl = this.q('.dw-ctl');
    if (!list || !ctl || !this.view) {
      this.paintLeft();
      return;
    }
    ctl.innerHTML = this.ctlHtml();
    list.innerHTML = this.listHtml();
    list.scrollTop = 0;
    hydrateFaces(ctl, this.api?.base ?? null);
    hydrateFaces(list, this.api?.base ?? null);
  }

  /** The leaf's pills and sorts. A soul chosen keeps the People list (their
   *  row lit); their file is the right page. */
  private ctlHtml(): string {
    const people = this.leaf === 'people';
    const chips = (l: [string, string][]): ToolChip[] => l.map(([key, label]) => ({ key, label }));
    const gCount = people ? 0 : this.rowsOf(this.view, true)
      .filter((x) => !!(x.r as DeedRow & { mundane_gathering?: boolean }).mundane_gathering).length;
    const gToggle = gCount
      ? `<button type="button" class="lt-pill${this.showGatherings ? ' on' : ''}" data-act="toggle-gatherings"` +
        ` title="Show or hide past fairs, feasts, and hunts from the Annals">Past gatherings` +
        `<span class="lt-n">${gCount}</span></button>`
      : '';
    const pills = people
      ? pillsHtml({ act: 'ppill', attr: 'pill', items: chips(PEOPLE_PILLS), on: this.ppill, extra: this.info('people') })
      : pillsHtml({ act: 'filter', attr: 'filter', items: this.filterChips(), on: this.filter, extra: gToggle });
    return pills + sortsHtml({ act: 'sort', attr: 'sort', items: chips(people ? PEOPLE_SORTS : DEED_SORTS),
      on: people ? this.psort : this.dsort });
  }

  private filterChips(): ToolChip[] {
    const all = this.rowsOf(this.view).filter((x) => this.matches(x.r));
    const anyDoubt = this.rowsOf(this.view).some((x) => x.r.belief === 'disbelieved');
    if (this.filter === 'disbelieved' && !anyDoubt) this.filter = 'all';
    const list = anyDoubt ? [...FILTERS, { id: 'disbelieved' as Filter, label: 'Disbelieved', title: 'The deeds you do not believe' }] : FILTERS;
    return list.map((f) => ({
      key: f.id, label: f.label, title: f.title,
      n: all.filter((x) => f.id === 'all' || (f.id === 'disbelieved' ? x.r.belief === 'disbelieved' : x.g === f.id)).length,
    }));
  }

  private listHtml(): string {
    if (this.leaf === 'people') return this.peopleHtml();
    return this.deedsHtml();
  }

  /** IN HAND: the open cases he knows, soonest first (the server's order).
   *  A case with a deed in his book draws that deed's row (its click the
   *  row's own); one without, a row from its label that opens its file.
   *  THE MOOT ROLL (P9) rides it: the sitting's line under the heading, each
   *  case the roll has tagged with its court, then the roll's cases this list
   *  lacks (against you, to be heard, read out, the faith's court, the shire). */
  private handHtml(): string {
    const known = new Set(this.cases.map((c) => c.case_id));
    const extra = [...this.rollBy.values()].filter((e) => !known.has(e.c.id));
    // rows drawn only when shown: a drawn row counts as seen (rowHtml)
    const all: { sec?: RollSec; f: () => string }[] = [
      ...this.cases.map((c) => ({ sec: this.rollBy.get(c.case_id)?.sec, f: () => this.caseRowHtml(c) })),
      ...extra.map((e) => ({ sec: e.sec, f: () => this.rollRowHtml(e) })),
    ];
    // a case against him is never behind "and N more": those first, the rest in their order
    const his = (x: { sec?: RollSec }) => x.sec === 'mine' || x.sec === 'against';
    const items = [...all.filter(his), ...all.filter((x) => !his(x))].map((x) => x.f);
    const n = items.length;
    const moot = this.roll?.moot;
    const court = moot ? [moot.line, this.roll?.shire?.line].filter(Boolean).join(' ') : '';
    // opened by the Moot button: never an empty book - the heading and a quiet line
    if (!n && !court && !this.handAll) return '';
    const none = !n && !court ? '<div class="lw-note dw-none">No matters before your court.</div>' : '';
    const folded = this.handFolded;
    // three rows at most, "and N more" opening the rest
    const rows = folded ? '' : items.slice(0, this.handAll ? n : HAND_SHOWN).map((f) => f()).join('');
    const more = folded ? '' : n > HAND_SHOWN
      ? `<button type="button" class="dw-more" data-act="hand-more">${esc(this.handAll ? 'Fewer' : `and ${countWord(n - HAND_SHOWN)} more`)}</button>`
      : '';
    return `<section class="dw-hand${folded ? ' folded' : ''}${this.handAll ? ' all' : ''}">` +
      '<div class="lw-h dw-h">' +
      `<button type="button" class="dw-fold" data-act="hand-fold" aria-expanded="${!folded}" title="${folded ? 'Open' : 'Fold'} the cases in hand">` +
      `${ico(folded ? 'chevron-right' : 'chevron-down', 'dw-chev')}${ico('moot')}<span>In hand</span></button>` +
      `${this.info('hand')}${n ? `<span class="lw-count">${n}</span>` : ''}</div>` +
      (folded ? '' : none + (court ? `<div class="dw-court">${esc(court)}</div>` : '') +
        (rows ? `<div class="dw-handlist">${rows}</div>` : '') + more) + '</section>';
  }

  /** One case In hand knows: its deed's row, else a row opening its file; its court tag. */
  private caseRowHtml(c: KnownCase): string {
    const e = this.rollBy.get(c.case_id);
    const tag = e ? courtTag(e) : '';
    const r = this.byCase.get(c.case_id);
    if (r) return this.rowHtml(r, { hand: true, tail: tag });
    const label = cap(c.label || 'A matter of justice');
    // a charge he pressed with no deed in the book: its Withdraw on the row's second line (the
    // row still opens the file; a button cannot sit inside the row's own button, so it is laid over it)
    const w = e?.c.can_withdraw ? this.withdrawBits(e.c) : null;
    const row = deedRowHtml({
      id: c.case_id, kind: '', kindLabel: 'A case', head: label, date: '', title: label,
      standing: caseStanding(c.state, '', false),
    }, {
      selected: this.caseShown === c.case_id, hideDate: true, cls: 'dw-row dw-hrow',
      attrs: `data-act="case" data-case="${esc(c.case_id)}"`, tail: w ? tag + '<span class="dw-wpad"></span>' : tag,
    });
    return w ? `<div class="dw-rollrow"><div class="dw-wline">${row}${w.btn}</div>${w.said}</div>` : row;
  }

  /** A case of his to take back: the Withdraw button (shut while his order to
   *  withdraw it rides, saying so) and the answer said beneath its row. */
  private withdrawBits(c: JusticeCaseRow): { btn: string; said: string } {
    let btn = '';
    let said = this.noteHtml(`rw:${c.id}`);
    if (c.can_withdraw && c.riding) {
      // ORDERS TRAVEL: his order to withdraw it rides to his officer - shut, saying so
      const words = ridingWords(c.riding.to_name, 'withdraw');
      btn = `<button type="button" class="tp-chip dw-rwd" disabled title="${esc(words)}">Withdraw</button>`;
      said ||= `<div class="lw-note">${esc(words)}</div>`;
    } else if (c.can_withdraw) {
      btn = `<button type="button" class="tp-chip mw-armable dw-rwd" data-act="roll-withdraw" data-case="${esc(c.id)}"` +
        `${this.withdrawing.has(c.id) ? ' disabled' : ''} title="Take back your accusation before it is heard">Withdraw</button>`;
    }
    return { btn, said };
  }

  /** A case the roll names that In hand's list does not: its line and its court
   *  tag. It opens its deed's page when the book holds that deed (whose page
   *  offers Withdraw); else it is a plain row with nothing to open, its own
   *  Withdraw on it when the case is his to take back, the answer said beneath. */
  private rollRowHtml(e: RollEntry): string {
    const c = e.c;
    const head = cap(c.line || 'A matter of justice');
    const view = {
      id: c.id, kind: '', kindLabel: 'A case', head, date: '', title: head,
      standing: caseStanding(c.state, '', false),
    };
    const r = this.byCase.get(c.id);
    if (r) return this.rowHtml(r, { hand: true, tail: courtTag(e) });
    const { btn, said } = this.withdrawBits(c);
    return '<div class="dw-rollrow">' +
      deedRowHtml(view, { hideDate: true, cls: 'dw-row dw-hrow', plain: true, tail: courtTag(e) + btn }) +
      said + '</div>';
  }

  /** A roll-only case's Withdraw (the Moot Roll's, moved here in P9): ORDERS
   *  TRAVEL - his chancellor elsewhere, it is a note to him (the composer
   *  opens; nothing is done until it is sealed, then the roll is read again).
   *  A refusal (no one to carry it, already on its way) is said on the row. */
  private async rollWithdraw(caseId: string): Promise<void> {
    const api = this.api;
    if (!api || !caseId || this.withdrawing.has(caseId)) return;
    const seq = this.seq;
    this.withdrawing.add(caseId);
    this.notes.delete(`rw:${caseId}`);
    this.paintLeft();
    try {
      let r: unknown;
      try {
        r = await api.justiceWithdraw(caseId);
      } catch (err) {
        // refused: said on the row; nothing changed, so nothing is read again
        if (seq === this.seq) {
          this.notes.set(`rw:${caseId}`, { text: sentence(refusalOf(err, 'The charge cannot be withdrawn just now')), ok: false });
        }
        return;
      }
      if (seq !== this.seq) return;
      // a letter to his officer: nothing is done until it is sealed, so the roll is read only then
      if (orderByLetter(r, () => {
        if (seq === this.seq) void this.load(true);
      })) return;
      // FR3 (Neon N4): his page carries it to the officer elsewhere in the keep - nothing is
      // withdrawn yet, so the case stays on the page; the row says the page's one line
      const paged = pageLine(r);
      if (paged) {
        this.notes.set(`rw:${caseId}`, { text: sentence(paged), ok: true });
        await this.load(true);
        return;
      }
      // withdrawn: its pages are stale, the other windows told, the lists read once
      for (const [id, s] of [...this.sheets]) if (s?.case_id === caseId) this.sheets.delete(id);
      // its file on the right page is stale too: forget it and let the page go
      this.cv.files.delete(caseId);
      if (this.caseShown === caseId) {
        this.caseShown = '';
        this.cv.clearSteps();
        this.paintRight();
      }
      this.tellMatters();
      await this.load(true);
    } finally {
      // whatever came of it, the button is never left dead
      this.withdrawing.delete(caseId);
      if (seq === this.seq) this.paintLeft();
    }
  }

  /** THE DEEDS LEAF: the rows he has, through the shared row. By standing:
   *  the wrongs by how far they have gone, then life and the realm, newest
   *  first within each, banded by year; the other sorts one flat list. */
  private deedsHtml(): string {
    const v = this.view;
    if (!v) return '';
    const searching = !!this.query.trim();
    const all = this.rowsOf(v);
    const awaiting = !searching && this.filter === 'all' ? this.awaitingHtml(v.awaiting ?? []) : '';
    // the roll's dooms with no deed in the book: at the Settled group's foot (by standing only)
    const dooms = this.dsort === 'standing' && (this.filter === 'all' || this.filter === 'wrongs') ? this.doomsHtml() : '';
    if (!all.length) {
      return awaiting + '<div class="lw-quiet dw-none">You know of no deed yet.</div>' + (dooms ? `<section class="dw-sec">${dooms}</section>` : '');
    }
    const pick = all.filter((x) => this.inFilter(x.r, x.g) && this.matches(x.r));
    let html = awaiting;
    if (this.dsort === 'standing' && this.filter !== 'disbelieved') {
      for (const [key, icon, label] of STANDING_SECS) {
        const total = all.filter((x) => this.inFilter(x.r, x.g) && standingSec(x.r, x.g) === key).length;
        const rows = pick.filter((x) => standingSec(x.r, x.g) === key).map((x) => x.r);
        const foot = key === 'ended' ? dooms : '';
        if (!rows.length && !foot) continue;
        const folded = !searching && this.filter === 'all' && this.folded.has(key);
        const name = label || (v.groups ?? []).find((g) => g?.key === key)?.label || GROUP_META[key as DeedGroupKey].label;
        html +=
          `<section class="dw-sec${folded ? ' folded' : ''}">` +
          '<div class="lw-h dw-h">' +
          `<button type="button" class="dw-fold" data-act="fold" data-key="${key}" aria-expanded="${!folded}" title="${folded ? 'Open' : 'Fold'} this group">` +
          `${ico(folded ? 'chevron-right' : 'chevron-down', 'dw-chev')}${ico(icon)}<span>${esc(name)}</span></button>` +
          `${this.info(label ? 'wrongs' : key)}${total ? `<span class="lw-count">${rows.length !== total ? `${rows.length} of ${total}` : total}</span>` : ''}</div>` +
          (folded ? '' : this.yearBands(rows) + foot) + '</section>';
      }
    } else if (pick.length) {
      const rows = pick.map((x) => x.r);
      const minute = (r: DeedRow): number => (r.learned_min == null ? -1 : Number(r.learned_min));
      if (this.dsort === 'heard') rows.sort((a, b) => minute(b) - minute(a));
      if (this.dsort === 'grave') rows.sort((a, b) => (Number(b.severity) || 0) - (Number(a.severity) || 0) || (Number(b.tier) || 0) - (Number(a.tier) || 0));
      const head = this.filter === 'disbelieved' ? 'You disbelieve' : this.dsort === 'heard' ? 'Newest heard first' : 'Gravest first';
      html += `<section class="dw-sec"><div class="lw-h dw-h"><span>${esc(head)}</span><span class="lw-count">${rows.length}</span></div>` +
        rows.map((r) => this.rowHtml(r)).join('') + '</section>';
    }
    if (!pick.length) {
      html += `<div class="lw-quiet dw-none">${searching ? 'Nothing you know matches that.' : 'None known.'}</div>`;
    }
    return html;
  }

  /** DOOMS SPOKEN (P9, from the Moot Roll): the roll's settled cases whose
   *  deed is not in the book, folded under one line with its count; plain
   *  rows (the case and its doom, the server's words), nothing to open. */
  private doomsHtml(): string {
    const q = this.query.trim().toLowerCase();
    const list = (this.roll?.settled ?? []).filter((c) => c?.id && !this.byCase.has(c.id))
      .map((c) => ({ line: cap(c.line || 'A matter of justice'), doom: c.state === 'moot' ? MOOT_WORDS : sentence(c.doom_line || '') }))
      .filter((d) => !q || q.split(/\s+/).every((w) => `${d.line} ${d.doom}`.toLowerCase().includes(w)));
    if (!list.length) return '';
    const open = this.doomsOpen || !!q;
    return '<div class="dw-dooms">' +
      `<button type="button" class="dw-others" data-act="dooms" aria-expanded="${open}">` +
      `${ico(open ? 'chevron-down' : 'chevron-right')}<span>Dooms spoken</span><span class="lw-count">${list.length}</span></button>` +
      (open ? list.map((d) => `<div class="dw-doom" title="${esc([d.line, d.doom].filter(Boolean).join(' — '))}">` +
        `<span class="dw-line">${esc(d.line)}</span>${d.doom ? `<span class="dw-meta">${esc(d.doom)}</span>` : ''}</div>`).join('') : '') +
      '</div>';
  }

  /** A soul's line matches the search by their name, or by a deed under it. */
  private personMatches(p: DeedsPerson): boolean {
    const q = this.query.trim().toLowerCase();
    if (!q) return true;
    const name = (p.group === 'you' ? 'you' : p.name ?? '').toLowerCase();
    if (q.split(/\s+/).every((w) => name.includes(w))) return true;
    // every row naming them (`deed_ids`: a victim's and a witness's too); an older server, the boxes
    const ids = p.deed_ids ?? (p.bars ?? []).map((b) => b.deed_id);
    return ids.some((id) => {
      const r = this.byId.get(id);
      return !!r && this.matches(r);
    });
  }

  /** The newest word he has of a soul: the latest learned minute among every
   *  row naming them (the server's `newest_min`; an older server, the boxes'). */
  private newestWord(p: DeedsPerson): number {
    if (p.newest_min != null) return Number(p.newest_min) || 0;
    let top = -1;
    for (const b of p.bars ?? []) {
      const m = this.byId.get(b.deed_id)?.learned_min;
      if (m != null && m > top) top = m;
    }
    return top;
  }

  /** THE PEOPLE LEAF: you first, set apart; then everyone the deeds name, by
   *  weight (the server's), name, or newest word. Those with nothing held
   *  against them fold into one line. */
  private peopleHtml(): string {
    const ppl = this.people;
    if (!ppl) {
      return this.peopleFailed
        ? '<div class="lw-quiet dw-fail">The roll of names cannot be read just now.</div>'
        : '<div class="lw-wait">Reading the record…</div>';
    }
    const searching = !!this.query.trim();
    const me = ppl.find((p) => p.group === 'you');
    const rest = ppl.filter((p) => p !== me && (this.ppill === 'all' || (p.groups ?? [p.group]).includes(this.ppill))
      && this.personMatches(p));
    const byName = (a: DeedsPerson, b: DeedsPerson): number => (a.name ?? '').localeCompare(b.name ?? '');
    if (this.psort === 'name') rest.sort(byName);
    else if (this.psort === 'new') rest.sort((a, b) => this.newestWord(b) - this.newestWord(a) || byName(a, b));
    else rest.sort((a, b) => (Number(b.weight) || 0) - (Number(a.weight) || 0) || byName(a, b));
    const held = rest.filter((p) => Number(p.weight) > 0 || (p.bars ?? []).length > 0);
    const none = rest.filter((p) => !held.includes(p));
    let html = me && this.personMatches(me) ? `<div class="dw-mesec">${this.personRowHtml(me)}</div>` : '';
    html += held.map((p) => this.personRowHtml(p)).join('');
    if (none.length) {
      const open = this.othersOpen || searching || none.some((p) => p.cid === this.about);
      html +=
        `<button type="button" class="dw-others" data-act="others" aria-expanded="${open}">` +
        `${ico(open ? 'chevron-down' : 'chevron-right')}<span>${held.length || me ? 'and ' : ''}${countWord(none.length)} ` +
        `${none.length === 1 ? 'other' : 'others'} with nothing held against them</span></button>` +
        (open ? none.map((p) => this.personRowHtml(p)).join('') : '');
    }
    if (!held.length && !none.length) {
      html += `<div class="lw-quiet dw-none">${searching ? 'No one you know matches that.'
        : this.ppill === 'all' ? 'No one else is named in what you know.' : 'No one of these is named in what you know.'}</div>`;
    }
    return `<div class="dw-people">${html}</div>`;
  }

  /** One soul: the face, the name, and under it one box per deed held
   *  against them (colour the kind, height the gravity; its words on hover). */
  private barsHtml(p: DeedsPerson): string {
    return (p.bars ?? []).map((b) => {
      const r = this.byId.get(b.deed_id);
      const fam = /^[a-z]+$/.test(b.family ?? '') ? ` dr-f-${b.family}` : '';
      const t = Math.max(0, Math.min(3, Math.round(Number(b.tier)) || 0));
      return `<i class="dw-bar t${t}${fam}"${r ? ` title="${esc(fromDeedRow(r).head)}"` : ''}></i>`;
    }).join('') + (p.bars_more > 0 ? `<span class="dw-barmore">+${Number(p.bars_more)}</span>` : '');
  }

  private personRowHtml(p: DeedsPerson): string {
    const me = p.group === 'you';
    const name = me ? 'You' : cap(p.name || 'someone');
    const bars = this.barsHtml(p);
    const on = p.cid === this.about;
    // NEW TO YOU: any row naming them heard since he last closed the book
    const fresh = this.mark != null && (p.newest_min != null
      ? Number(p.newest_min) > this.mark
      : (p.deed_ids ?? []).some((id) => (this.byId.get(id)?.learned_min ?? -1) > (this.mark ?? 0)));
    const who = me ? '' : (p.who ?? '').trim();
    // THE CHOSEN SOUL'S DEEDS, under their row: the book's own rows by id (up to six)
    let under = '';
    if (on) {
      const rows = (p.deed_ids ?? []).map((id) => this.byId.get(id)).filter((r): r is DeedRow => !!r);
      if (rows.length) {
        under = '<div class="dw-pdeeds">' + rows.slice(0, 6).map((r) => this.rowHtml(r, { under: true })).join('') +
          (rows.length > 6 ? `<div class="dw-pmore">and ${rows.length - 6} more</div>` : '') + '</div>';
      }
    }
    return (
      '<div class="dw-pgrp">' +
      `<button type="button" class="lw-row dw-prow${me ? ' dw-me' : ''}${on ? ' on' : ''}" data-act="person" data-cid="${esc(p.cid)}" aria-pressed="${on}" ` +
      `title="${esc(me ? 'Every deed that touches you' : `Every deed you know touching ${name}`)}">` +
      faceSlot(p.has_face ? p.cid : '', name, 'sm', false) +
      `<span class="dw-pn"><span class="dw-pname">${fresh ? '<i class="dw-pnew" title="New to you"></i>' : ''}${esc(name)}</span>` +
      `${who ? `<span class="dw-pwho">${esc(who)}</span>` : ''}</span>` +
      '<span class="dw-pr">' +
      (bars ? `<span class="dw-bars">${bars}</span>` : '') +
      (p.in_hand ? '<span class="dw-ptag" title="A case touching them is open before you">In hand</span>' : '') +
      `</span></button>${under}</div>`
    );
  }

  /** The matches waiting on the lord's word, each a door to Before You. */
  private awaitingHtml(list: DeedAwaiting[]): string {
    if (!list.length) return '';
    let html =
      '<section class="dw-sec dw-await">' +
      `<div class="lw-h dw-h">${ico('hold-hands')}<span>Awaiting your word</span>${this.info('awaiting')}<span class="lw-count">${list.length}</span></div>`;
    for (const a of list) {
      const state = AWAIT_STATE[a.state] ?? '';
      html +=
        `<button type="button" class="lw-row dw-row dw-awaitrow" data-act="matter" data-id="${esc(a.matter_id)}" title="Open it in Before You"${this.links.matters ? '' : ' disabled'}>` +
        `<span class="dw-glyph">${ico('hold-hands')}</span>` +
        '<span class="dw-rw">' +
        `<span class="dw-line">${esc(sentence(a.line))}</span>` +
        (state ? `<span class="dw-meta">${esc(state)}</span>` : '') +
        '</span>' +
        `<span class="dw-st dw-st-amber">Before you ${ico('chevron-right')}</span>` +
        '</button>';
    }
    return html + '</section>';
  }

  /** Rows banded by year, in the server's order (newest first). */
  private yearBands(rows: DeedRow[]): string {
    let html = '';
    let band: string | null = null;
    for (const r of rows) {
      const y = r.year != null && Number.isFinite(Number(r.year)) ? String(r.year) : '';
      if (y !== band) {
        band = y;
        html += `<div class="dw-year">${esc(y || 'Of no certain year')}</div>`;
      }
      html += this.rowHtml(r, { bands: true });
    }
    return html;
  }

  /** One deed: the shared row (deedRow.ts). Where it stands in law is the
   *  server's standing marks (none when nothing was done: no "Unpressed");
   *  the dot, a deed heard of since he last closed the book. */
  private rowHtml(r: DeedRow, o: { bands?: boolean; hand?: boolean; under?: boolean; tail?: string } = {}): string {
    const v = fromDeedRow(r);
    // under a chosen soul: "14 Mar", no year ("since 1063" stays as it is)
    if (o.under) v.date = shortDate(v.date).replace(/^(\d{1,2} [A-Z][a-z]{2}) \d{3,4}$/, '$1');
    if (o.bands && v.date === String(r.year ?? '')) v.date = '';   // its year band says it
    v.fresh = this.mark != null && r.learned_min != null && r.learned_min > this.mark;
    // drawn before him: the watermark may pass over it on close
    if (r.learned_min != null && r.learned_min > this.seenTop) this.seenTop = r.learned_min;
    return deedRowHtml(v, {
      selected: r.id === this.selected,
      hideDate: o.hand,
      cls: o.hand ? 'dw-row dw-hrow' : o.under ? 'dw-row dr-under' : 'dw-row',
      attrs: `data-act="deed" data-id="${esc(r.id)}"`,
      tail: (o.tail ?? '') + (r.awaiting
        ? '<span class="dw-st dw-st-amber" title="A match waits on your word in Before You">Awaiting</span>'
        : ''),
    });
  }

  private markSelected(): void {
    for (const b of this.frame.querySelectorAll<HTMLElement>('.dw-row')) {
      b.classList.toggle('on', b.dataset.case ? b.dataset.case === this.caseShown : b.dataset.id === this.selected);
    }
  }

  /** The case on the right page now: In hand's file, or the case inside the
   *  deed's page ('' none). */
  private pageCase(): string {
    if (this.caseShown) return this.caseShown;
    return this.selected && this.sheetState === 'ok' ? this.sheet?.case_id ?? '' : '';
  }

  /** The case on the right page now, its file as read (the board's acts). */
  private shownCase(): ShownCase | null {
    const id = this.pageCase();
    const f = id ? this.cv.files.get(id) : null;
    return id && f ? { caseId: id, f } : null;
  }

  /** In hand's case with no deed in the book: its file, as the Matters
   *  window shows it (caseFileView), read once per open. */
  private casePageHtml(id: string): string {
    const f = this.cv.files.get(id);
    if (f === undefined) {
      void this.cv.loadFile(id);
      return '<div class="lw-wait dw-wait">Opening the record…</div>';
    }
    if (!f) return `<div class="lw-blank dw-blank">${ico('scroll')}<div>The file of this case cannot be read just now.</div></div>`;
    const c = this.cases.find((x) => x.case_id === id);
    return caseHead(f, 'In hand', c?.label || f.case?.label || '') + this.cv.bodyHtml(id, f) + '</div>';
  }

  /** Scroll the chosen row into the list's view (a deed opened from the
   *  Journal, or kept across a re-filter). */
  private revealSelected(): void {
    if (!this.selected) return;
    const row = this.frame.querySelector<HTMLElement>(`.dw-row[data-id="${CSS.escape(this.selected)}"]`);
    row?.scrollIntoView({ block: 'nearest' });
  }

  // ---- the right page: the deed's sheet ------------------------------------

  private paintRight(): void {
    if (!this.isOpen()) return;
    let html: string;
    const file = !this.caseShown && !this.selected && this.leaf === 'people' ? this.about : null;
    const key = this.caseShown ? `case:${this.caseShown}` : file ? `person:${file}` : this.selected ?? '';
    if (this.caseShown) {
      html = this.casePageHtml(this.caseShown);
    } else if (file) {
      // THE PERSON'S FILE (deeds book P3b): a soul chosen, no deed.
      const p = this.people?.find((x) => x.cid === file) ?? null;
      html = personFileHtml({
        cid: file, me: file === this.lordCid || p?.group === 'you' || this.aboutView?.about?.name === 'You',
        person: p, view: this.aboutView, failed: this.aboutFailed, bars: p ? this.barsHtml(p) : '',
        orders: this.porders, row: (r) => this.rowHtml(r), awaiting: this.awaitingHtml(this.aboutView?.awaiting ?? []),
      });
    } else if (this.sheetState === 'none' || !this.selected) {
      // A list that failed has nothing to choose from: say nothing here.
      html = this.failed
        ? ''
        : `<div class="lw-blank dw-blank">${ico('scroll')}<div>Choose a deed to read all you know of it.</div></div>`;
    } else if (this.sheetState === 'wait') {
      html = '<div class="lw-wait dw-wait">Opening the record…</div>';
    } else if (this.sheetState === 'fail' || !this.sheet) {
      html = `<div class="lw-blank dw-blank">${ico('scroll')}<div>The record of this deed cannot be read just now.</div></div>`;
    } else {
      try {
        html = this.sheetHtml(this.sheet);
      } catch (err) {
        console.warn('[deeds] the sheet could not be drawn:', err);
        html = `<div class="lw-blank dw-blank">${ico('scroll')}<div>This leaf of the record is blotted and cannot be read.</div></div>`;
      }
    }
    // A new deed opens at its head; the same deed redrawn keeps its place.
    const host = this.q('.fw-right');
    const same = host?.dataset.deed === key;
    const page = this.paintPage('right', html, same);
    if (page) page.dataset.deed = key;
  }

  /** The list's own row for a deed: the head, family and tier the sheet
   *  itself may not carry. */
  private rowOf(id: string): DeedRow | undefined {
    return this.byId.get(id) ?? this.rowsOf(this.aboutView).find((x) => x.r.id === id)?.r
      ?? (this.aboutView?.yours_seen ?? []).find((r) => r.id === id);
  }

  /** THE DEED'S PAGE (deeds book P3b, the user's chosen design): seven parts,
   *  in the order the lord asks them - what it is; how he knows it and how
   *  sure he is; how far it has gone; what he can do; the case, inside the
   *  page; the people, once; his memory, folded. The old sheet's thirteen
   *  sections are all here, merged: the lead sentence is the head and the
   *  how-you-know line (whole, on the title's hover); "Where it stands in law"
   *  is the track; parties, witnesses, knowers and "How they took it" are one
   *  cast; the record's facts ride under it; his own words join his memory. */
  private sheetHtml(s: DeedSheet): string {
    const r = this.rowOf(s.id);
    const group = GROUP_META[s.group] ?? null;
    const groupLabel = (this.view?.groups ?? []).find((g) => g?.key === s.group)?.label || group?.label || '';
    const fam = s.family ?? r?.family ?? '';
    const tier = Math.max(0, Math.min(3, Math.round(Number(s.tier ?? r?.tier)) || 0));
    const mark = fam || (s.tier ?? r?.tier) != null
      ? `<span class="dr-mark t${tier}${/^[a-z]+$/.test(fam) ? ` dr-f-${fam}` : ''}"><i></i></span>`
      : ico(glyphOf(s.kind));
    // 1. HEAD: gravity as the moot hearing draws it, five lozenges, as many
    //    gilt as Math.ceil(severity / 2); none for a deed of no severity.
    const sev = Number(s.severity ?? r?.severity) || 0;
    const pips = Math.min(5, Math.ceil(sev / 2));
    const grave = sev > 0
      ? `<span class="dw-grave" title="Gravity ${sev} of 10" aria-label="Gravity ${sev} of 10">How grave` +
        `${Array.from({ length: 5 }, (_, i) => `<span class="court-pip${i < pips ? ' court-pip-on' : ''}"></span>`).join('')}</span>`
      : '';
    const when = [s.date || (s.year != null ? String(s.year) : ''), s.place?.name ?? ''].filter(Boolean);
    const title = cap(s.head || r?.head || s.text || s.kind_label || 'A deed');
    const html =
      '<header class="mw-chapter dw-chapter">' + this.backHtml() +
      `<div class="mw-kick dw-kick">${mark}<span>${esc([cap(s.kind_label || 'A deed'), groupLabel].filter(Boolean).join(' · '))}</span>${grave}</div>` +
      `<h2 class="mw-ttl dw-ttl"${s.text ? ` title="${esc(sentence(s.text))}"` : ''}>${esc(title)}</h2>` +
      (when.length ? `<div class="mw-dates dw-when">${esc(when.join(' · '))}</div>` : '') +
      `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
      '</header>';
    const body = this.knowHtml(s) + this.trackHtml(s) + this.actsHtml(s) + this.casePartHtml(s) +
      this.castHtml(s) + this.memoryHtml(s);
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body || '<div class="lw-quiet">The record says no more of it.</div>'}</div>`;
  }

  /** "Back to <name>": a deed opened from that soul's file (never a deed
   *  chosen elsewhere while a soul happens to stay chosen). */
  private backHtml(): string {
    if (this.leaf !== 'people' || !this.about || this.fromFile !== this.about) return '';
    const me = this.about === this.lordCid || this.aboutView?.about?.name === 'You';
    const p = this.people?.find((x) => x.cid === this.about);
    const name = me ? '' : this.aboutView?.about?.name || (p ? cap(p.name) : '') || 'them';
    return `<button type="button" class="dw-backto" data-act="person-file">${ico('back')}` +
      `<span>${esc(me ? 'Back to your own record' : `Back to ${name}`)}</span></button>`;
  }

  /** 2. HOW YOU KNOW: the stamp, and one line - how he has it, from whom,
   *  when, and how far he holds it (never whether it is TRUE). A deed not his
   *  own sight carries Believe / Disbelieve: his own mark, pressed again it is
   *  open again. A tale and a true deed draw the same. */
  private knowHtml(s: DeedSheet): string {
    const st = stampOf(s.via, s.belief);
    const base = sentence(s.how_you_know || '').replace(/\.$/, '');
    const TOLD = 'You were told of it';
    const how = !s.told_by ? base
      : base.startsWith(TOLD) || !base ? `Told you by ${s.told_by}${base.slice(TOLD.length)}` : `${base}, from ${s.told_by}`;
    const line = [how, s.learned_date ?? ''].filter(Boolean).join(' · ');
    // crime-flow D6: the teller's name opens their dossier
    let lineHtml = line ? esc(sentence(line)) : '';
    const tn = s.told_by_cid && s.told_by_name && this.links.dossier ? esc(s.told_by_name) : '';
    const at = tn ? lineHtml.indexOf(tn) : -1;
    if (at >= 0) {
      lineHtml = `${lineHtml.slice(0, at)}<button type="button" class="dw-pfname cf-name" data-act="dossier" ` +
        `data-cid="${esc(s.told_by_cid ?? '')}" title="Open their dossier">${tn}</button>${lineHtml.slice(at + tn.length)}`;
    }
    const held = s.belief_words ? sentence(s.belief_words) : '';
    // The server says whether he may mark it (`can_mark`); an older server, the old list.
    const firstHand = typeof s.can_mark === 'boolean' ? !s.can_mark : ['did', 'saw', 'saw_unknown'].includes(s.via ?? '');
    const open = !firstHand && (s.belief === 'believed' || s.belief === 'heard' || s.belief === 'disbelieved');
    const note = this.noteHtml(`bel:${s.id}`);
    // WP-JUSTICE: the own/deny card waits on his belief; said here, beside the marks (his mark ends it at once)
    const needBel = open && s.belief === 'heard' && !!s.paternity_needs_belief
      ? '<p class="pmw-hint">You must believe it before you can own or deny the child.</p>' : '';
    if (!st && !line && !held && !open && !note) return '';
    // crime-flow D1: three states, the lit one his own (Undecided = 'heard', where a telling arrives)
    const btn = (v: 'believed' | 'heard' | 'disbelieved', label: string): string => {
      const on = s.belief === v;
      return `<button type="button" class="pmw-mark${v === 'disbelieved' ? ' pmw-d' : ''}${on ? ' on' : ''}" data-act="belief" ` +
        `data-id="${esc(s.id)}" data-v="${v}" aria-pressed="${on}"${this.busy ? ' disabled' : ''}>${label}</button>`;
    };
    return '<section class="mw-sec dw-know"><p class="dw-knowl">' +
      (st ? `<span class="dr-stamp${st.cls ? ` ${st.cls}` : ''}" title="${esc(st.title)}">${esc(st.word)}</span>` : '') +
      (lineHtml ? `<span>${lineHtml}</span>` : '') + (held ? `<em>${esc(held)}</em>` : '') +
      (open ? `<span class="pmw-marks dw-belief">${btn('believed', 'Believe')}${btn('heard', 'Undecided')}${btn('disbelieved', 'Disbelieve')}</span>` : '') +
      '</p>' +
      (open ? `<p class="pmw-hint dw-belhint">Your own judgement: it changes nothing by itself.${this.info('belief')}</p>` : '') +
      needBel + note + '</section>';
  }

  /** 3. WHERE IT STANDS: the three stops (looked into, charged, its end), each
   *  in words, the officer on it and his due day; the server's own phrase
   *  beneath. A wrong nothing was done about: one quiet line, no "Unpressed".
   *  ORDERS TRAVEL: under it, one line per order of his on the road (a cry and a
   *  charge both), and one rubric line per order that did not land. */
  private trackHtml(s: DeedSheet): string {
    // crime-flow D2: "Nothing has been done about it." never stands beside an order on its way
    const road = ordersOf(s.ridings, s.riding);
    const core = road.length && !s.standing?.looked && !s.standing?.charged && !s.standing?.end ? '' : this.trackCore(s);
    const ord = road.map((m) =>
      `<p class="dw-next dw-ride">${ico('scroll')}<span>${esc(ridingWords(m.to_name, m.kind))}</span></p>`).join('') +
      ordersOf(s.orders_failed, s.order_failed).map((m) =>
        `<p class="dw-next dw-ofail">${esc(failedWords(m.kind, m.reason ?? ''))}</p>`).join('');
    if (!ord) return core;
    return core.endsWith('</section>') ? `${core.slice(0, -'</section>'.length)}${ord}</section>` : core + ord;
  }

  private trackCore(s: DeedSheet): string {
    const st = s.standing;
    const nothing = '<p class="dw-next">Nothing has been done about it.</p>';
    if (!st) {
      // an older server: its one label stands in
      if (!isWrongStatus(s)) return '';
      return s.status === 'unpressed' ? nothing : `<p class="dw-next">${esc(sentence(s.status_label))}</p>`;
    }
    if (!st.looked && !st.charged && !st.end) return s.group === 'wrongs' || isWrongStatus(s) ? nothing : '';
    const due = dueWords(Number(s.due_day) || 0, Number(s.today) || 0);
    const officer = s.officer_name ? `${s.officer_name} is looking into it${due ? `, ${due}` : ''}` : '';
    const stop = (v: number, cls: string, name: string, words: string): string =>
      `<div class="dw-stop ${cls || (v === 2 ? 'on' : v === 1 ? 'run' : '')}"><b>${name}</b>${words ? `<span>${esc(words)}</span>` : ''}</div>`;
    const [endCls, endWords] = END_STOP[st.end] ?? ['', ''];
    const label = st.label ? sentence(st.label) : '';
    // Each stop says only its own state: the charge's words (the server's
    // label: who charged, before which court) under Charged, the doom's own
    // words under Doom, nothing there until one is spoken.
    // Once it has ended, the label speaks of the end: it goes under Doom.
    const chargeWords = !st.charged ? 'No one charged'
      : st.end ? 'Charged and heard' : label || (st.charged === 2 ? 'Charged and heard' : 'Charged');
    const doomWords = st.end ? label || endWords : '';
    // The label below the track only when no stop said it, nor the officer's line.
    const below = label && !st.charged && !st.end && !(st.looked === 1 && officer) ? label : '';
    return '<section class="mw-sec dw-stand"><div class="dw-track">' +
      stop(st.looked, '', 'Looked into', st.looked === 1 ? officer || 'Being looked into' : st.looked === 2 ? 'Done' : 'Not looked into') +
      stop(st.charged, '', 'Charged', chargeWords) +
      stop(st.end ? 2 : 0, endCls, 'Doom', doomWords) +
      '</div>' + (below ? `<p class="dw-next">${esc(below)}</p>` : '') + '</section>';
  }

  /** 4. WHAT YOU CAN DO, in one block and high on the page: lay it before the
   *  court, have it looked into, have it cried, withdraw the charge; the match
   *  awaiting his word; a plot's counterplay, doer by doer. Every act keeps its
   *  own data-act, its handler and its two steps. */
  private actsHtml(s: DeedSheet): string {
    const off = this.busy ? ' disabled' : '';
    let chips = '';
    let below = '';
    // ORDERS TRAVEL: each act whose order rides is drawn shut by ITS kind, saying so (never given twice)
    const road = ordersOf(s.ridings, s.riding);
    const rides = (...kinds: string[]): string => {
      const m = orderOf(road, kinds);
      return m ? ` disabled title="${esc(ridingWords(m.to_name, m.kind))}"` : '';
    };
    // crime-flow D2: a crime he holds in his lands with no case: OPEN A CASE leads, with its plain line
    if (s.can_open_case) {
      chips += `<button type="button" class="tp-chip dw-pri" data-act="open-case" data-id="${esc(s.id)}"${off}>Open a case</button>`;
      below += '<p class="pmw-hint">A case gathers what you learn, and lets you question people about it, send someone to inquire, ' +
        'put it to the council or the moot.</p>' + this.noteHtml(`oc:${s.id}`);
    }
    // A deed WITH a case: its acts are the case's own (inside the page, "What you can do" there)
    const cased = !!s.case_id;
    const a = s.accuse;
    // the press rides: its chip stays, shut, even when the sheet sends no `accuse` (never vanishes);
    // not on a plot deed, whose conspirators' rows carry their own (no phantom chip above them)
    // (D5: "Lay it before the court" is "Straight to the moot (skip the council)", beside the council)
    const plot = !!s.counterplay?.length;
    const MOOT = 'Straight to the moot (skip the council)';
    if (rides('accuse') && !plot) {
      chips += `<button type="button" class="tp-chip"${rides('accuse')}>${MOOT}</button>`;
      below += this.noteHtml(`ac:${s.id}`);
    } else if (a && a.doer_id && !rides('accuse') && !cased) {
      chips += a.pressable
        ? `<button type="button" class="tp-chip mw-armable" data-act="accuse" data-id="${esc(s.id)}" data-cid="${esc(a.doer_id)}"${off} ` +
          `title="${esc(`${a.doer} answers for it at your moot${a.matter ? `, as ${a.matter}` : ''}, without the council’s word`)}">${MOOT}</button>`
        : `<button type="button" class="tp-chip" disabled title="It cannot be laid before a court just now">${MOOT}</button>`;
      below += this.noteHtml(`ac:${s.id}`);
    }
    // ASK THE SPYMASTER (The Word W6b2): a crime outside his lands, or no crime - what is said of it;
    // in his lands a case is opened instead, and a case's own page sends someone to inquire
    const spy = s.can_look_into && !s.can_open_case && !cased;
    const SPY = 'Ask the spymaster to find out whether it is true';
    if (spy && !s.looking_into && rides('look_into')) {
      chips += `<button type="button" class="tp-chip"${rides('look_into')}>${SPY}</button>`;
    } else if (spy && !s.looking_into) {
      chips += `<button type="button" class="tp-chip" data-act="look" data-id="${esc(s.id)}"${off}>${SPY}</button>`;
      below += '<p class="pmw-hint">Your spymaster asks about it and reports what is said and found; a report is not proof.</p>';
    } else if (spy && !s.officer_name) {
      below += `<div class="dw-cryout">${ico('face')}<span>Your spymaster is looking into it.</span></div>`;
    }
    if (s.can_look_into) below += this.noteHtml(`look:${s.id}`);
    const cry = this.cryParts(s);
    chips += cry.chip;
    below += cry.below;
    // the case's own page withdraws / closes it (crime-flow D3); here only for a file that will not read
    const f = s.case_id ? this.cv.files.get(s.case_id) : undefined;
    if (s.can_withdraw && s.case_id && (f === null || (f && !f.people))) {
      const wd = s.case_state === 'inquiry' ? 'Close it (no fault)' : 'Withdraw the charge';
      chips += rides('withdraw')
        ? `<button type="button" class="tp-chip"${rides('withdraw')}>${wd}</button>`
        : `<button type="button" class="tp-chip mw-armable" data-act="withdraw" data-id="${esc(s.id)}" data-case="${esc(s.case_id)}"${off}>${wd}</button>`;
      below += this.noteHtml(`wd:${s.id}`);
    }
    // A match that waits on him: the flag, and the door to Before You.
    const awaiting = (s.awaiting ?? []).map((m) =>
      `<button type="button" class="fo-btn dw-awaitbtn" data-act="matter" data-id="${esc(m.matter_id)}"${this.links.matters ? '' : ' disabled'}>` +
      `${ico('hold-hands')}<span>${esc(`Awaiting your word: ${m.line}`)}</span>${ico('chevron-right')}</button>`).join('');
    // WHAT HE MAY DO ABOUT IT (C3): a secret plot deed's exposed doers.
    const cp = (s.counterplay ?? []).filter((c) => c && c.cid).map((c) => this.counterRowHtml(s.id, c)).join('');
    if (!chips && !below && !awaiting && !cp) return '';
    return `<section class="mw-sec dw-acts">${this.head('moot', 'What you can do', '', cry.chip || cry.below ? 'cry' : '')}` + awaiting +
      (chips ? `<div class="tp-chips dw-actrow">${chips}</div>` : '') + below +
      (cp ? `<div class="dw-cps">${cp}</div>` : '') + '</section>';
  }

  /** A plot deed's exposed doer: lay it before the court (a press, wherever
   *  the doer is), or send them to the cells (only a soul under his own roof;
   *  anyone else, the why). Both are two steps: neither can be unsaid. A
   *  seizure without a known crime carries the server's tyranny warning. */
  private counterRowHtml(deedId: string, c: DeedCounterplay): string {
    const key = `cp:${deedId}:${c.cid}`;
    const off = this.busy ? ' disabled' : '';
    let html = `<div class="dw-cp">${this.soulHtml(c.cid, c.name, '', false)}<div class="tp-chips dw-crychips">`;
    const sh = this.sheets.get(deedId);   // ORDERS TRAVEL: one press of this deed rides
    // per doer (server order_key: deed + doer): one accusal riding leaves the other conspirators' chips open;
    // a mark with no doer_id (an older server) shuts every row as before
    const rid = sh ? ordersOf(sh.ridings, sh.riding).find((m) => m.kind === 'accuse'
      && (!(m as { doer_id?: string }).doer_id || (m as { doer_id?: string }).doer_id === c.cid)) : undefined;
    html += rid
      ? `<button type="button" class="tp-chip" disabled title="${esc(ridingWords(rid.to_name, rid.kind))}">Lay before the court</button>`
      : c.can_accuse
      ? `<button type="button" class="tp-chip mw-armable" data-act="cp-accuse" data-id="${esc(deedId)}" data-cid="${esc(c.cid)}"${off} ` +
        `title="${esc(`Press it at court against ${c.name}${c.matter ? ` as ${c.matter}` : ''}`)}">Lay before the court</button>`
      : '<button type="button" class="tp-chip" disabled title="It cannot be laid before a court just now">Lay before the court</button>';
    html += c.court_can_arrest
      ? `<button type="button" class="tp-chip mw-armable" data-act="cp-arrest" data-id="${esc(deedId)}" data-cid="${esc(c.cid)}" data-lawful="${c.arrest_lawful ? '1' : ''}"${off} ` +
        `title="${esc(`Have the guards take ${c.name} down to the cells, from wherever they are under your roof`)}">Send to the cells</button>`
      : `<button type="button" class="tp-chip" disabled title="${esc(sentence(c.arrest_why_not || 'They cannot be seized just now'))}">Send to the cells</button>`;
    html += '</div>';
    if (c.court_can_arrest && !c.arrest_lawful && c.arrest_warning) {
      html += `<div class="cw-why">${esc(sentence(c.arrest_warning))}</div>`;
    } else if (!c.court_can_arrest && c.arrest_why_not) {
      html += `<div class="cw-why">${esc(sentence(c.arrest_why_not))}</div>`;
    }
    return html + this.noteHtml(key) + '</div>';
  }

  /** Lay it before the court (POST /api/justice/accuse) or send them to the
   *  cells (POST /api/dungeon/arrest); the answer is written beside the
   *  chips, never a pop-up, and the page and the lists are read afresh. `o`:
   *  the page's own "Lay it before the court" (its doer's name, its note). */
  private async counterplay(act: 'accuse' | 'arrest', deedId: string, cid: string,
    o: { name?: string; key?: string } = {}): Promise<void> {
    const api = this.api;
    if (!api || this.busy || !deedId || !cid) return;
    const key = o.key ?? `cp:${deedId}:${cid}`;
    const name = o.name || (this.sheets.get(deedId)?.counterplay ?? []).find((c) => c.cid === cid)?.name || 'They';
    const seq = this.seq;
    this.busy = true;
    this.paintRight();
    try {
      if (act === 'accuse') {
        const r = await api.justiceAccuse(deedId, cid);
        if (seq !== this.seq) return; // closed meanwhile: an old open's answer
        if (this.byLetter(r, deedId)) return;
        const where = r.court_phrase ? ` before ${r.court_phrase.replace(/^his /, 'your ')}` : '';
        // (by his page: on its way, not laid yet - the page's own line)
        this.notes.set(key, { text: sentence(pageLine(r) || `It is laid against ${name}${where}`), ok: true });
      } else {
        const r = await api.dungeonArrest(cid, deedId);
        if (seq !== this.seq) return;
        const how = r.arrest && r.arrest.lawful === false ? ', on your word alone' : '';
        this.notes.set(key, { text: sentence(`${name} is taken down to the cells${how}`), ok: true });
      }
    } catch (err) {
      if (seq !== this.seq) return;
      const why = (err as { detail?: unknown }).detail;
      this.notes.set(key, {
        text: sentence(typeof why === 'string' && why ? why : 'It could not be done just now'),
        ok: false,
      });
    }
    this.busy = false;
    // what may be done now has changed (a case stands, he is held): read it afresh
    await this.afterChange(deedId);
  }

  /** ORDERS TRAVEL (orderByLetter.ts): the act's officer is not in his room, so
   *  nothing is done yet: the composer opens over the book with the order
   *  attached, and the page is drawn again exactly as it was (the busy flag
   *  down, an armed chip unarmed). Sealed, the page and the lists are read
   *  afresh, so the order shows on the road. False for any other answer. */
  private byLetter(r: unknown, deedId: string): r is OrderByLetter {
    const seq = this.seq;
    const sealed = (): void => {
      if (seq !== this.seq) return; // the book closed since: its next open reads afresh
      if (deedId) this.sheets.delete(deedId);
      void this.afterChange(deedId);
    };
    if (!orderByLetter(r, sealed)) return false;
    this.busy = false;
    this.paintRight();
    return true;
  }

  /** An act changed what he holds or what stands: the page read afresh (the
   *  old one stands on a failure), then the lists, quietly. */
  private async afterChange(deedId: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    const seq = this.seq;
    if (deedId) {
      try {
        const fresh = await api.deed(deedId);
        if (seq !== this.seq) return;
        if (fresh) {
          this.sheets.set(deedId, fresh);
          if (this.selected === deedId) this.sheet = fresh;
        }
      } catch {
        /* the old sheet stands; the note says what was done */
      }
    }
    this.paintRight();
    void this.load(true);
  }

  /** His own Believe / Undecided / Disbelieve (deeds book P5; crime-flow D1: three buttons, the
   *  pressed one is where it stands - pressing the lit one does nothing). A refusal says why beside
   *  the marks (the server's words: "You know it at first hand."), the page as it was. */
  private async setBelief(deedId: string, v: string): Promise<void> {
    const api = this.api;
    const s = this.sheets.get(deedId);
    if (!api || this.busy || !s || (v !== 'believed' && v !== 'heard' && v !== 'disbelieved') || s.belief === v) return;
    const want = v;
    const seq = this.seq;
    const key = `bel:${deedId}`;
    this.notes.delete(key);
    this.busy = true;
    this.paintRight();
    let why = '';
    try {
      const r = await api.deedBelief(deedId, want);
      if (!r?.ok) why = 'It cannot be marked just now';
    } catch (err) {
      why = refusalOf(err, 'It cannot be marked just now');
    }
    if (seq !== this.seq) return; // closed meanwhile: an old open's answer
    this.busy = false;
    if (!why) {
      await this.afterChange(deedId);
      return;
    }
    this.notes.set(key, { text: sentence(why), ok: false });
    this.paintRight();
  }

  /** Withdraw the charge he laid (POST /api/justice/withdraw); its case file is read again. */
  private async withdraw(deedId: string, caseId: string): Promise<void> {
    const api = this.api;
    if (!api || this.busy || !deedId || !caseId) return;
    const seq = this.seq;
    this.busy = true;
    this.paintRight();
    try {
      const r = await api.justiceWithdraw(caseId);
      if (seq !== this.seq) return;
      if (this.byLetter(r, deedId)) return;
      const inq = this.sheets.get(deedId)?.case_state === 'inquiry';
      const paged = pageLine(r);
      this.notes.set(`wd:${deedId}`, { text: paged ? sentence(paged) : inq ? 'The inquiry is closed.' : 'The charge is withdrawn.', ok: true });
    } catch (err) {
      if (seq !== this.seq) return;
      const why = (err as { detail?: unknown }).detail;
      this.notes.set(`wd:${deedId}`, { text: sentence(typeof why === 'string' && why ? why : 'It could not be done just now'), ok: false });
    }
    this.busy = false;
    void this.cv.loadFile(caseId, true);
    await this.afterChange(deedId);
  }

  /** How one soul took it ON THE TWO AXES (cases C5e-1, plan §4a): of the
   *  deed, and of the doer, e.g. "condemns it — and wants them punished";
   *  an older server's one-scalar words stand in when neither axis is sent.
   *  Fixed narration, never their voice; they/them only. */
  private tookWords(t: DeedReaction): string {
    const ofDeed = TOOK_DEED[t.of_deed ?? ''] ?? '';
    const ofDoer = TOOK_DOER[t.of_doer ?? ''] ?? '';
    const agree = (t.of_deed === 'condemns') === (t.of_doer === 'punish');
    return ofDeed && ofDoer ? `${ofDeed} — ${agree ? 'and' : 'but'} ${ofDoer}` : ofDeed || ofDoer || t.words || '';
  }

  /** 5. THE CASE, INSIDE THE PAGE: the file he holds (caseFileView, the
   *  Matters window's own), so a deed and its case are one page. Its "what
   *  happened" repeats this page's head and is folded by the page's style. */
  private casePartHtml(s: DeedSheet): string {
    const id = s.case_id;
    if (!id) return '';
    const f = this.cv.files.get(id);
    let inner: string;
    if (f === undefined) {
      void this.cv.loadFile(id);
      inner = '<div class="lw-wait">Opening the case…</div>';
    } else if (!f) {
      inner = '<div class="lw-quiet">The file of this case cannot be read just now.</div>';
    } else {
      // the souls in question first (where he acts), under this one heading
      const ch = orderOf(ordersOf(s.ridings, s.riding), ['charge']);
      inner = this.cv.bodyHtml(id, f, { lead: true, rideCharge: ch ? ridingWords(ch.to_name, ch.kind) : '' });
    }
    const c = f?.case;
    const who = c ? [c.accused_name ? `against ${c.accused_name}` : '', c.accuser_name ? `brought by ${c.accuser_name}` : '']
      .filter(Boolean).join(', ') : '';
    // No soul in question: the file opens on what he has learned, whose (i) rides here.
    // (a file with its People list heads every section itself: the board's (i) rides its own)
    const board = f && !f.people && !(f.suspects ?? []).some((x) => x && x.cid) ? this.info('board') : '';
    return `<div class="dw-case"><div class="dw-caseh">${ico('court')}<span>The case</span>` +
      `${who ? `<small>${esc(cap(who))}</small>` : ''}${board}</div>${inner}</div>`;
  }

  /** 6. THE PEOPLE, ONCE: the cast in the server's own order (the doer, or
   *  "Someone", first; the wronged; a partner), then those who saw it, those
   *  who told him what they made of it, those who know, a count past six that
   *  unfolds. How each took it, as far as he learned, under their face. The
   *  record's facts ride beneath as tags. Only names the server sent. */
  private castHtml(s: DeedSheet): string {
    const took = new Map<string, DeedReaction>();
    for (const t of s.reactions ?? []) if (t && t.cid && this.tookWords(t)) took.set(t.cid, t);
    const listed = new Set<string>();
    const face = (cid: string | null, name: string, role: string, you: boolean): string => {
      if (cid) listed.add(cid);
      return this.soulHtml(cid, name, role, you, cid ? took.get(cid) : undefined);
    };
    // FR3 (orchestrator): the doer's label follows HIS way of knowing, never the truth - "Did it"
    // only when he saw it, did it, had it confessed or ruled; told / a letter / the moot / heard:
    // "Said to have done it" (a tale and a true deed with the same telling read alike)
    const sure = ['saw', 'present', 'did', 'confessed'].includes(s.via ?? '') || s.standing?.end === 'doomed';
    const role = (p: { role_label: string; is_you: boolean }): string =>
      p.role_label === 'Did it' && !p.is_you && !sure ? 'Said to have done it' : p.role_label;
    const cast = (s.parties ?? []).map((p) => face(p.cid, p.is_you ? 'You' : p.name, role(p), p.is_you));
    const speak: string[] = [];
    for (const w of s.witnesses ?? []) if (!w.cid || !listed.has(w.cid)) speak.push(face(w.cid, w.name, 'Saw it', false));
    // crime-flow D7: those who told him of it (his own source / sources; never the true cast)
    for (const w of s.spoke_of_it ?? []) if (w.cid && !listed.has(w.cid)) speak.push(face(w.cid, w.name, 'Told you of it', false));
    for (const t of took.values()) if (!listed.has(t.cid)) speak.push(face(t.cid, t.name, t.role_label || '', false));
    // bf1107 H-REQ-2: the server's knowers (only souls he knows), those he told first.
    const knowers = (s.knowers ?? []).filter((k) => k && k.cid && !listed.has(k.cid))
      .sort((a, b) => Number(!!b.told_by_you) - Number(!!a.told_by_you));
    for (const k of knowers) speak.push(face(k.cid, k.name, k.told_by_you ? 'You told them' : 'Knows of it', false));
    const facts = (s.facts ?? []).filter(Boolean);
    if (!cast.length && !speak.length && !facts.length) return '';
    const open = this.knowOpen.has(s.id);
    const shown = open ? speak : speak.slice(0, KNOWERS_SHOWN);
    const more = speak.length - shown.length;
    const fold = more > 0
      ? `and ${countWord(more)} ${more === 1 ? 'other knows' : 'others know'}`
      : open && speak.length > KNOWERS_SHOWN ? 'Fewer' : '';
    return `<section class="mw-sec dw-castsec">${this.head('known', 'Who is in it', '', took.size ? 'took' : '')}` +
      `<div class="dw-souls">${cast.join('')}${shown.join('')}</div>` +
      (fold ? `<button type="button" class="dw-more" data-act="knowers" data-id="${esc(s.id)}">${esc(fold)}</button>` : '') +
      (facts.length ? `<div class="dw-tags" title="What the record holds">${facts.map((f) => `<span>${esc(sentence(f))}</span>`).join('')}</div>` : '') +
      '</section>';
  }

  /** 7. YOUR MEMORY, last, folded to its first line; read whole, with his own
   *  words on a deed of his own. */
  private memoryHtml(s: DeedSheet): string {
    const mem = s.your_memory;
    const gist = mem?.summary || mem?.narrative || '';
    const own = s.own_words && s.own_words !== s.text ? sentence(s.own_words) : '';
    if (!gist && !own) return '';
    const whole = this.memOpen.has(s.id);
    const full = mem?.narrative || gist;
    const more = (!!gist && !!own) || full !== gist || gist.length > 80 || own.length > 80;
    return `<section class="mw-sec dw-memsec">${this.head('journal', 'Your memory')}` +
      (gist ? `<p class="dw-mem${whole ? '' : ' dw-fold1'}">${esc(whole ? full : gist)}</p>` : '') +
      (own && (whole || !gist) ? `<blockquote class="dw-own${whole ? '' : ' dw-fold1'}" title="In your own words">${esc(own)}</blockquote>` : '') +
      (more ? `<button type="button" class="dw-more" data-act="memory" data-id="${esc(s.id)}">${whole ? 'Only the first line' : 'Read it whole'}</button>` : '') +
      '</section>';
  }

  /** HAVE IT CRIED (deed reactions P6), as the acts block's chip and what
   *  goes under it: no herald, a herald away or out on a cry says so, with
   *  its door; free, the places he may be sent. */
  private cryParts(s: DeedSheet): { chip: string; below: string } {
    if (!s.can_cry) return { chip: '', below: '' };
    if (s.kind === 'concealment' && (s.parties ?? []).some((p) => p.is_you && p.role_label === 'Did it')) {
      return { chip: '', below: '' };
    }
    const h = this.herald;
    const note = this.noteHtml(`cry:${s.id}`);
    if (!h) return { chip: '', below: '<div class="lw-quiet">The herald’s roll cannot be read just now.</div>' };
    if (!h.herald) {
      return {
        chip: '',
        below: '<p class="dw-how">You keep no herald. Name one of your household to the office, and the herald will cry what you would have known.</p>' +
          (this.links.herald ? `<button type="button" class="fo-btn dw-crydoor" data-act="herald">${ico('council')}<span>Appoint a herald</span></button>` : ''),
      };
    }
    const name = h.herald.name;
    if (h.cry) {
      const c = h.cry;
      const when = c.days > 0 ? `in ${c.days} day${c.days === 1 ? '' : 's'}` : 'today';
      const line = c.deed_id === s.id
        ? `${name} rides to cry this at ${c.place_name}; due there ${when}${c.arrive_day ? ` (${dateText(c.arrive_day)})` : ''}.`
        : `${name} is out on a cry: ${c.kind_label.toLowerCase()} at ${c.place_name}, due there ${when}. No second errand can be given until the cry is made.`;
      return { chip: '', below: `<div class="dw-cryout">${ico('travel')}<span>${esc(line)}</span></div>` + note };
    }
    if (!h.herald.free) return { chip: '', below: `<div class="cw-why">${esc(sentence(h.herald.why || `${name} cannot go just now`))}</div>` + note };
    const places = h.places ?? [];
    const open = this.cryOpen === s.id;
    // ORDERS TRAVEL: his order to cry it rides to the herald: the chip shut, saying so
    const cr = orderOf(ordersOf(s.ridings, s.riding), ['cry']);
    if (cr) {
      return { chip: `<button type="button" class="tp-chip" disabled title="${esc(ridingWords(cr.to_name, cr.kind))}">${esc(`Send ${name} to cry it…`)}</button>`, below: note };
    }
    const chip = `<button type="button" class="tp-chip${open ? ' active' : ''}" data-act="cry-open" data-id="${esc(s.id)}" ${places.length && !this.busy ? '' : 'disabled'}>${esc(`Send ${name} to cry it…`)}</button>`;
    let below = '';
    if (open) {
      below += '<div class="tp-chips mw-choices dw-places">';
      for (const p of places) {
        below +=
          `<button type="button" class="tp-chip dw-place mw-armable" data-act="cry" data-id="${esc(s.id)}" data-place="${esc(p.id)}" ${this.busy ? 'disabled' : ''} title="${esc(cap(p.kind))}">` +
          `${p.seat ? ico('keep') : ''}<span>${esc(p.seat ? `${p.name} (your seat)` : p.name)}</span></button>`;
      }
      below += '<button type="button" class="tp-chip mw-cancel" data-act="cry-close">Not this</button></div>';
    }
    if (!places.length) below += '<div class="cw-why">There is no place the herald could be sent to.</div>';
    return { chip, below: below + note };
  }

  private async lookInto(deedId: string): Promise<void> {
    const api = this.api;
    if (!api || this.busy || !deedId) return;
    const seq = this.seq;
    this.busy = true;
    this.paintRight();
    try {
      const r = await api.lookInto(deedId);
      if (seq !== this.seq) return; // closed meanwhile: an old open's answer
      if (this.byLetter(r, deedId)) return;
      this.answerNote(`look:${deedId}`, { ok: true, lines: r.line ? [r.line] : [] },
        'Your spymaster sets about it.');
    } catch (err) {
      if (seq !== this.seq) return;
      const why = (err as { detail?: unknown }).detail;
      this.notes.set(`look:${deedId}`, {
        text: sentence(typeof why === 'string' && why ? why : 'The spymaster could not be set to it just now'),
        ok: false,
      });
      this.busy = false;
      this.paintRight();
      return;
    }
    this.busy = false;
    // An inquiry now stands: the page (its track, its case), the rows' marks
    // and In hand read afresh, and the other windows told.
    this.tellMatters();
    await this.afterChange(deedId);
  }

  /** OPEN A CASE (crime-flow D2; POST /api/cases/open, belief-blind, his own lands): the page is
   *  read again and shows the case inside it, with what he can do; a refusal says why. */
  private async openCase(deedId: string): Promise<void> {
    const api = this.api;
    if (!api || this.busy || !deedId) return;
    const seq = this.seq;
    this.busy = true;
    this.paintRight();
    let note: { text: string; ok: boolean };
    try {
      const r = await api.casesOpen(deedId);
      note = r?.ok
        ? { ok: true, text: r.existing ? 'It is a case already; it stands below.' : 'You open a case. No one is looking into it yet: below, question people yourself or send someone.' }
        : { ok: false, text: sentence(r?.reason || 'No case can be opened on it') };
    } catch (err) {
      note = { ok: false, text: sentence(refusalOf(err, 'No case can be opened on it just now')) };
    }
    if (seq !== this.seq) return; // closed meanwhile: an old open's answer
    this.busy = false;
    this.notes.set(`oc:${deedId}`, note);
    if (!note.ok) {
      this.paintRight();
      return;
    }
    this.sheets.delete(deedId);
    this.tellMatters();
    await this.afterChange(deedId);
  }

  private async cry(deedId: string, placeId: string): Promise<void> {
    const api = this.api;
    if (!api || this.busy || !deedId || !placeId) return;
    const seq = this.seq;
    this.busy = true;
    this.paintRight();
    try {
      const r = await api.heraldProclaim(deedId, placeId);
      if (seq !== this.seq) return; // closed meanwhile: an old open's answer
      if (this.byLetter(r, deedId)) return;
      const paged = pageLine(r);
      if (paged) this.notes.set(`cry:${deedId}`, { text: sentence(paged), ok: true });
      else this.answerNote(`cry:${deedId}`, r, 'Your herald is sent.');
    } catch (err) {
      if (seq !== this.seq) return;
      console.warn('[deeds] the cry could not be sent:', err);
      // ORDERS TRAVEL: a 409 says why in the server's words (no one to carry it, already riding)
      this.notes.set(`cry:${deedId}`, { text: sentence(refusalOf(err, 'The herald could not be sent just now')), ok: false });
    }
    this.busy = false;
    this.cryOpen = '';
    await this.loadHerald();
  }

  /** A party or a witness: a known soul's name opens their dossier; one the
   *  lord cannot name or place is plain text. `t`: how they took it, as he
   *  learned it - a short line under them, how he knows it on its hover. */
  private soulHtml(cid: string | null, name: string, role: string, you: boolean, t?: DeedReaction): string {
    // A soul with no cid shows "?" (the portrait would say who); you are you.
    const face = faceSlot(cid ?? '', cid || you ? name : '', 'sm', false);
    const took = t ? this.tookWords(t) : '';
    const inner =
      face +
      '<span class="mw-sn">' +
      `<span class="mw-sname">${esc(cap(name || 'someone'))}</span>` +
      (role ? `<span class="mw-swhy">${esc(cap(role))}</span>` : '') +
      (took ? `<span class="dw-tookl"${t?.how ? ` title="${esc(sentence(t.how))}"` : ''}>${esc(sentence(took))}</span>` : '') +
      '</span>';
    if (cid && !you && this.links.dossier) {
      return `<button type="button" class="mw-stake dw-soul" data-act="dossier" data-cid="${esc(cid)}" title="Open their dossier">${inner}</button>`;
    }
    return `<div class="mw-stake dw-soul dw-plain${you ? ' dw-you' : ''}">${inner}</div>`;
  }

  // -------------------------------------------------------------------------
  // Acts
  // -------------------------------------------------------------------------

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    // The case file on the page (In hand's, or inside a deed's page): his
    // marks on its board, its orders and its charge (caseFileView).
    if (this.pageCase() && this.cv.act(d, this.shownCase())) return;
    switch (d.act) {
      // ---- deeds book P3b: the deed's page and the person's file ----
      case 'person-file':
        this.cv.clearSteps();
        this.selected = null;
        this.sheet = null;
        this.sheetState = 'none';
        this.caseShown = '';
        this.paintRight();
        this.markSelected();
        break;
      case 'belief':
        if (d.id) void this.setBelief(d.id, d.v ?? '');
        break;
      case 'accuse': {
        // A charge cannot be unsaid: two steps, as the plot's own.
        if (!this.armed(el, 'Again to lay it before the court')) break;
        const doer = this.sheets.get(d.id ?? '')?.accuse?.doer;
        void this.counterplay('accuse', d.id ?? '', d.cid ?? '', { name: doer, key: `ac:${d.id}` });
        break;
      }
      case 'withdraw':
        if (!this.armed(el, 'Again to withdraw it')) break;
        void this.withdraw(d.id ?? '', d.case ?? '');
        break;
      case 'knowers':
        if (!d.id) break;
        if (this.knowOpen.has(d.id)) this.knowOpen.delete(d.id);
        else this.knowOpen.add(d.id);
        this.paintRight();
        break;
      case 'porder': {
        const api = this.api;
        const seq = this.seq;
        // a paint after give has answered is the letter sealed: the lists are stale too,
        // so the book is read again (its reads repaint both pages; no paint of its own)
        let answered = false;
        if (api && d.kind && d.cid) {
          void this.porders.give(api, d.kind, d.cid, () => (answered ? void this.load(true) : this.paintRight()), () => seq === this.seq)
            .finally(() => { answered = true; });
        }
        break;
      }
      case 'leaf':
        this.setLeaf(d.leaf === 'deeds' ? 'deeds' : 'people');
        break;
      case 'ppill':
        this.ppill = (PEOPLE_PILLS.find(([k]) => k === d.pill)?.[0]) ?? 'all';
        this.paintList();
        break;
      case 'sort': {
        const s = [...PEOPLE_SORTS, ...DEED_SORTS].find(([k]) => k === d.sort)?.[0];
        if (s && this.leaf === 'people') this.psort = s;
        else if (s) this.dsort = s;
        this.paintList();
        break;
      }
      case 'person':
        if (!d.cid) break;
        this.about = d.cid;
        this.aboutView = null;
        this.aboutFailed = false;
        // the right page becomes their file (deeds book P3b)
        this.cv.clearSteps();
        this.selected = null;
        this.sheet = null;
        this.sheetState = 'none';
        this.caseShown = '';
        // the list keeps its place (paintPage keeps the scroll): only the row lights
        this.render();
        void this.loadAbout();
        break;
      case 'others': {
        this.othersOpen = !this.othersOpen;
        const top = this.q('.dw-list')?.scrollTop ?? 0;
        this.paintList();
        const again = this.q('.dw-list');
        if (again) again.scrollTop = top;
        break;
      }
      case 'case': {
        const id = d.case ?? '';
        if (!id) break;
        if (this.cv.files.get(id) === null) this.cv.files.delete(id); // a failed read: try again
        this.caseShown = id;
        this.selected = null;
        this.cv.clearSteps();
        this.paintRight();
        this.markSelected();
        break;
      }
      case 'deed':
        // opened from a soul's file (the right page) or from a list (the left)
        if (d.id) this.fromFile = (el.closest('.fw-right') || el.closest('.dw-pdeeds')) && this.leaf === 'people' ? this.about : null;
        if (d.id && d.id !== this.selected) void this.choose(d.id);
        else if (d.id && this.sheetState === 'fail') {
          this.sheets.delete(d.id);
          void this.choose(d.id);
        }
        break;
      case 'toggle-gatherings':
        this.showGatherings = !this.showGatherings;
        this.paintList();
        break;
      case 'filter': {
        const f = (d.filter as Filter) || 'all';
        this.filter = f;
        // A group chosen from the row is opened, whatever its fold.
        if (f !== 'all') this.folded.delete(f);
        this.paintList();
        break;
      }
      case 'fold': {
        const k = d.key ?? '';
        if (!k) break;
        if (this.folded.has(k)) this.folded.delete(k);
        else this.folded.add(k);
        // Keep the list where it stands: fold in place.
        const list = this.q('.dw-list');
        const top = list?.scrollTop ?? 0;
        this.paintList();
        const again = this.q('.dw-list');
        if (again) again.scrollTop = top;
        break;
      }
      case 'unfilter':
        this.unfilter();
        break;
      case 'hand-fold':
        this.handFolded = !this.handFolded;
        try {
          window.localStorage.setItem(HAND_KEY, this.handFolded ? '1' : '0');
        } catch {
          /* storage unavailable: the fold lasts this session only */
        }
        this.paintLeft();
        break;
      case 'hand-more':
        this.handAll = !this.handAll;
        this.paintLeft();
        break;
      // P9: the Moot Roll's acts, in the book
      case 'roll-withdraw':
        // a charge taken back cannot be laid again by a second press: two steps, as the deed page's
        if (!d.case || this.withdrawing.has(d.case) || !this.armed(el, 'Again to withdraw it')) break;
        void this.rollWithdraw(d.case);
        break;
      case 'dooms': {
        this.doomsOpen = !this.doomsOpen;
        const top = this.q('.dw-list')?.scrollTop ?? 0;
        this.paintList();
        const again = this.q('.dw-list');
        if (again) again.scrollTop = top;
        break;
      }
      // deed reactions P6
      case 'matter':
        if (d.id) this.links.matters?.(d.id);
        break;
      case 'herald':
        this.links.herald?.();
        break;
      case 'cry-open':
        this.cryOpen = this.cryOpen === d.id ? '' : d.id ?? '';
        this.paintRight();
        break;
      case 'look':
        if (d.id) void this.lookInto(d.id);
        break;
      case 'open-case':
        if (d.id) void this.openCase(d.id);
        break;
      // C3: the plot deed's counterplay (two steps: neither can be unsaid)
      case 'cp-accuse':
        if (!this.armed(el, 'Again to press it')) break;
        void this.counterplay('accuse', d.id ?? '', d.cid ?? '');
        break;
      case 'cp-arrest':
        if (!this.armed(el, d.lawful === '1' ? 'Again to send them down' : 'Again: seize on suspicion')) break;
        void this.counterplay('arrest', d.id ?? '', d.cid ?? '');
        break;
      case 'cry-close':
        this.cryOpen = '';
        this.paintRight();
        break;
      case 'cry':
        // A deed cried cannot be unsaid: two steps.
        if (!this.armed(el, 'Again to send the herald')) break;
        void this.cry(d.id ?? '', d.place ?? '');
        break;
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        break;
      case 'memory':
        if (d.id) {
          if (this.memOpen.has(d.id)) this.memOpen.delete(d.id);
          else this.memOpen.add(d.id);
          this.paintRight();
        }
        break;
      default:
        void el;
    }
  }

  protected override onInput(e: Event): void {
    const t = e.target as HTMLInputElement | null;
    if (!t?.closest('.dw-search')) return;
    this.query = t.value ?? '';
    this.paintList();
  }
}
