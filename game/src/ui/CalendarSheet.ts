/**
 * THE CALENDAR — a leaf of the lord's almanac (calendar epic, P2).
 *
 * Opened by clicking the DATE on the clock plaque (HUDBar) or with H. A folio
 * sheet over the scene, in the family of the F1 Controls page: the month on
 * the left (Monday first, today ringed in gilt, the red-letter days in
 * rubric, a few small marks per day), the reading on the right — the days
 * ahead, or one day's order (the household's hours from /api/calendar/day,
 * merged with that day's calendar entries).
 *
 * It reads; it never writes. Two endpoints, both pure gathers
 * (backend/db/calendar_view.py): /api/calendar for the month and the days
 * ahead, /api/calendar/day for the day's order. Opening it does NOT pause
 * the clock (no panel does); while it is open a tick quietly re-reads it.
 *
 * ESCAPE ORDER. Its capture listener is registered by HUDBar BEFORE HUDBar's
 * own hotkeys, so while the sheet is up it takes Esc first and nothing
 * beneath it — a HUD panel, the pause menu — hears that key. It defers to
 * what can sit above it: the pause menu (menu-open) and the Controls page
 * (controls-open). It refuses to open over the dossier, which sits below it.
 *
 * FOR PHASE P4 (the appointment composer):
 *   CalendarSheet.setArrangeHandler((iso) => …)   shows "Arrange a meeting on
 *       this day" in the day view (today and after); null hides it again.
 *   CalendarSheet.instance?.refresh()              re-reads an open sheet;
 *   or dispatch `sovereign:calendar-changed` on window — the same thing.
 *   CalendarSheet.instance?.open({ day: iso })     opens straight on a day.
 *
 * DATES. The server speaks ISO; every date string is read through
 * timeBus.canonicalDateKey (never a third parser) and only then split.
 * Display prefers the server's own `today.long`.
 */
import type {
  BackendAPI,
  CalendarDay,
  CalendarDayPayload,
  CalendarEntry,
  CalendarPayload,
  CalendarRow,
  CalendarToday,
  CalendarWho,
} from '../net/BackendAPI';
import { canonicalDateKey, worldDateKey } from '../core/timeBus';
import { iconSvg } from './icons';

// ---------------------------------------------------------------------------
// dates (on canonical keys only)
// ---------------------------------------------------------------------------

export const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];
export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
export const WD_HEAD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const DAY_MS = 86_400_000;

export interface Ymd {
  y: number;
  m: number; // 1..12
  d: number;
}

/** A date string in either of the client's shapes → {y, m, d}, or null. */
export function ymdOf(text: string | null | undefined): Ymd | null {
  if (!text) return null;
  const parts = canonicalDateKey(text).split('-');
  if (parts.length !== 3) return null;
  const [y, m, d] = parts.map((p) => parseInt(p, 10));
  if (!(y > 0) || !(m >= 1 && m <= 12) || !(d >= 1 && d <= 31)) return null;
  return { y, m, d };
}

export function isoOf(v: Ymd): string {
  return `${String(v.y).padStart(4, '0')}-${String(v.m).padStart(2, '0')}-${String(v.d).padStart(2, '0')}`;
}

/** Days since the epoch, proleptic Gregorian (as Python's date is). */
export function dayNo(v: Ymd): number {
  const t = new Date(0);
  t.setUTCFullYear(v.y, v.m - 1, v.d); // setUTCFullYear: no 19xx remap of small years
  return Math.round(t.getTime() / DAY_MS);
}

export function ymdFromNo(n: number): Ymd {
  const t = new Date(n * DAY_MS);
  return { y: t.getUTCFullYear(), m: t.getUTCMonth() + 1, d: t.getUTCDate() };
}

/** 0 = Monday. */
export function weekdayOfNo(n: number): number {
  return (new Date(n * DAY_MS).getUTCDay() + 6) % 7;
}

/** The month's page: from the Monday on or before the 1st, whole weeks only
 *  as many as the month needs (4 to 6). */
function gridSpan(v: { y: number; m: number }): { startNo: number; cells: number } {
  const firstNo = dayNo({ y: v.y, m: v.m, d: 1 });
  const nextNo = dayNo(v.m === 12 ? { y: v.y + 1, m: 1, d: 1 } : { y: v.y, m: v.m + 1, d: 1 });
  const lead = weekdayOfNo(firstNo);
  return { startNo: firstNo - lead, cells: Math.ceil((lead + nextNo - firstNo) / 7) * 7 };
}

export function ordinal(n: number): string {
  if (n % 100 >= 10 && n % 100 <= 20) return `${n}th`;
  return `${n}${{ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] ?? 'th'}`;
}

/** "Tuesday, the 2nd of January, 1066" — the server's own shape. */
export function longDate(v: Ymd): string {
  return `${WEEKDAYS[weekdayOfNo(dayNo(v))]}, the ${ordinal(v.d)} of ${MONTHS[v.m - 1]}, ${v.y}`;
}

// ---------------------------------------------------------------------------
// the hour, as the household says it
// ---------------------------------------------------------------------------

/** 540 → {t: "9 o'clock", part: "morning"}; 765 → {t: "¼ to 1", …}. */
export function clockWords(min: number): { t: string; part: string } {
  const m = ((Math.round(min) % 1440) + 1440) % 1440;
  const h24 = Math.floor(m / 60);
  const mm = m % 60;
  if (mm === 0 && h24 === 12) return { t: 'Noon', part: '' };
  if (mm === 0 && h24 === 0) return { t: 'Midnight', part: '' };
  const h12 = h24 % 12 || 12;
  const next = (h24 + 1) % 12 || 12;
  let t: string;
  if (mm === 0) t = `${h12} o’clock`;
  else if (mm === 15) t = `¼ past ${h12}`;
  else if (mm === 30) t = `half past ${h12}`;
  else if (mm === 45) t = `¼ to ${next}`;
  else t = `${h12}:${String(mm).padStart(2, '0')}`;
  const hp = mm === 45 ? (h24 + 1) % 24 : h24;
  const part = hp < 5 ? 'night' : hp < 12 ? 'morning' : hp < 17 ? 'afternoon' : hp < 21 ? 'evening' : 'night';
  return { t, part };
}

/** "9 o'clock in the morning", "Noon", "11 o'clock at night". */
export function clockPhrase(min: number): string {
  const { t, part } = clockWords(min);
  if (!part) return t;
  return part === 'night' ? `${t} at night` : `${t} in the ${part}`;
}

/** The hour alone, small: "9", "half past 9" → used for "until …". */
function untilPhrase(min: number): string {
  return clockPhrase(min).replace(/^Noon$/, 'noon').replace(/^Midnight$/, 'midnight');
}

// ---------------------------------------------------------------------------
// the marks
// ---------------------------------------------------------------------------

/** House-style glyphs (24 box, strokes) for the calendar's own kinds. */
const g = (body: string): string =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" ` +
  `stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

export const GLYPHS: Record<string, string> = {
  /** A cross — a feast of the faith. */
  feast: g('<path d="M12 3 V21"/><path d="M5.5 9 H18.5"/>'),
  /** The year's wheel quartered — a quarter day. */
  quarter_day: g('<circle cx="12" cy="12" r="8"/><path d="M12 4 V20"/><path d="M4 12 H20"/>'),
  /** A heart — a birthday. */
  birthday: g('<path d="M12 20 C5 15 3.5 11.5 3.5 8.6 A4.3 4.3 0 0 1 12 7 A4.3 4.3 0 0 1 20.5 8.6 C20.5 11.5 19 15 12 20 Z"/>'),
  /** An hourglass — a day by which something is owed. */
  deadline: g('<path d="M6.5 3 H17.5"/><path d="M6.5 21 H17.5"/><path d="M7.5 3 C7.5 8.5 16.5 9 16.5 12 C16.5 15 7.5 15.5 7.5 21"/><path d="M16.5 3 C16.5 8.5 7.5 9 7.5 12 C7.5 15 16.5 15.5 16.5 21"/>'),
  /** Two souls met — an appointment. */
  appointment: g('<circle cx="7.5" cy="8" r="2.8"/><circle cx="16.5" cy="8" r="2.8"/><path d="M2.8 20 C2.8 15.5 4.8 13.4 7.5 13.4 S12.2 15.5 12.2 20"/><path d="M11.8 20 C11.8 15.5 13.8 13.4 16.5 13.4 S21.2 15.5 21.2 20"/>'),
  /** An arched door — a visit: a guest at the door, lodged, gone (11-05: the travel
   *  arrow read the same as a journey's end at a glance). */
  visit: g('<path d="M6.5 21 V10.5 A5.5 5.5 0 0 1 17.5 10.5 V21"/><path d="M4 21 H20"/><circle cx="14.6" cy="15.2" r="0.9"/>'),
  /** A hall's gable — a town's custom (the Michaelmas choosing of its reeve). */
  custom: g('<path d="M4 20 V10 L12 4 L20 10 V20"/><path d="M4 20 H20"/><path d="M10 20 V14 H14 V20"/>'),
  /** The pillory's board on its post — the law done on a town's green. */
  justice: g('<path d="M12 10 V20.5"/><path d="M8 20.5 H16"/><rect x="3.5" y="5" width="17" height="5" rx="0.6"/><circle cx="7.5" cy="7.5" r="1"/><circle cx="12" cy="7.5" r="1.3"/><circle cx="16.5" cy="7.5" r="1"/>'),
  /** A font under an arch — a rite of a town (a wedding, a baptism, a burying). */
  rite: g('<path d="M5 21 V10 A7 7 0 0 1 19 10 V21"/><path d="M3.5 21 H20.5"/><path d="M12 8 V15"/><path d="M9 11 H15"/>'),
  /** The road's end — a journey arrives. */
  journey: g('<path d="M3.5 12 H19"/><path d="M14 7 L19 12 L14 17"/>'),
  /** A bale corded twice — a merchant staying in a town of yours (the reeve's word). */
  merchant: g('<path d="M4 9 L12 5 L20 9 V17 L12 21 L4 17 Z"/><path d="M4 9 L12 13 L20 9"/><path d="M12 13 V21"/><path d="M8 7 L16 11"/>'),
  /** A mason's square and its plumb — a work of yours expected finished. */
  work: g('<path d="M4 4 V20 H20"/><path d="M8 4 V16 H20"/><path d="M15 4 V9"/><path d="M13.6 9 H16.4 L15 11.6 Z"/>'),
  /** A sealed letter — a day you said you would hear a matter. */
  promised: g('<rect x="3.5" y="6" width="17" height="12" rx="0.8"/><path d="M3.5 6.5 L12 12.5 L20.5 6.5"/><circle cx="12" cy="14.8" r="2"/>'),
  /** A coin — the reckoning of accounts. */
  account_day: g('<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.4"/>'),
  /** Two rings linked — a wedding. */
  wedding: g('<circle cx="8.6" cy="13" r="5.4"/><circle cx="15.4" cy="13" r="5.4"/><path d="M15.4 7.6 L14.2 5.6 L15.4 4 L16.6 5.6 Z"/>'),
  /** A sword laid aslant — a knighting, the dubbing. */
  knighting: g('<path d="M20.5 3.5 L19.3 7 L10.2 16.1 L7.9 13.8 L17 4.7 Z"/><path d="M5.6 12.6 L11.4 18.4"/><path d="M8.5 15.5 L5 19"/><circle cx="4.2" cy="19.8" r="1.1"/>'),
  /** Crossed lances with a pennant — a tournament. */
  tournament: g('<path d="M4 20 L20 4"/><path d="M20 20 L4 4"/><path d="M15 9 L20 7 L18 11.5"/>'),
  /** A curved hunting horn — a grand hunt. */
  grand_hunt: g('<path d="M5 17 C6 11 11 7 18.5 6.5 L19.5 11 C13.5 11.5 10.5 14 9 18.5 Z"/><path d="M4 17.5 L9.5 19"/>'),
};

/** The kinds the house stylesheet has no colour for, in its own palette
 *  (folio.css's "colours of the kinds" table reads the same variables). */
const KIND_TINT: Record<string, string> = {
  wedding: 'var(--fo-rose)',
  knighting: 'var(--fo-gold)',
  tournament: 'var(--fo-gold)',
  grand_hunt: 'var(--fo-grace)',
};

/** ` style="color: …"` for a kind folio.css does not colour; '' otherwise. */
function tintAttr(kind: string): string {
  const c = KIND_TINT[kind];
  return c ? ` style="color: ${c}"` : '';
}

/** The kind as the sheet draws it. A scheduled knighting is not a kind of
 *  its own on the wire: calendar_view._appt_entry emits the 'knighting'
 *  EventNode as an 'appointment', whose ref is the ceremony's id — minted
 *  'knt_…' by knights_make.schedule (and offers.py's fallback). Read that,
 *  so the ceremony is drawn as a ceremony and not as a plain meeting. */
function kindOf(kind: string, ref?: string | null, type?: string | null): string {
  if (type === 'tournament' || kind === 'tournament' || (typeof ref === 'string' && (ref.startsWith('trn_') || ref.startsWith('ev_tourney_')))) return 'tournament';
  if (type === 'grand_hunt' || kind === 'grand_hunt' || (typeof ref === 'string' && (ref.startsWith('hnt_') || ref.startsWith('ghunt_')))) return 'grand_hunt';
  if (kind === 'appointment' && type === 'knighting') return 'knighting';
  // Older rows carry no type: the ceremony id's prefix is the fallback.
  return kind === 'appointment' && typeof ref === 'string' && ref.startsWith('knt_') ? 'knighting' : kind;
}

/** A ceremony's title is its purpose in the household's words ("the dubbing
 *  of …"): set as a line of the page, it takes a capital. */
function titleOf(kind: string, title: string): string {
  return kind === 'knighting' && title ? title.charAt(0).toUpperCase() + title.slice(1) : title;
}

/** The glyph for a kind in the lists: the calendar's own, else the house's. */
const HOUSE_ICON: Record<string, string> = {
  council: 'council',
  moot: 'moot',
  shire: 'court',
  church_court: 'pray',
  service: 'pray',
  rest_day: 'pray',
  rite: 'pray',
  market: 'purse',
  rising: 'sun',
  bedtime: 'moon',
  meal: 'eat',
  court: 'court',
};

function glyph(kind: string): string {
  return GLYPHS[kind] ?? iconSvg(HOUSE_ICON[kind] ?? 'lozenge');
}

const SITTINGS = new Set(['council', 'moot', 'shire', 'church_court']);

/** Calendar kinds the day's order already carries as rows of its own. */
const ROW_SOURCED = new Set(['council', 'moot', 'shire', 'church_court', 'service', 'market', 'appointment', 'justice']);

/** The kinds a month cell marks, in the order they are drawn. The weekly
 *  round (the office, the market) is left to the lists: marked on every
 *  week it would only be noise. */
const MARK_ORDER = ['feast', 'quarter_day', 'wedding', 'knighting', 'tournament', 'grand_hunt', 'appointment', 'promised', 'rite', 'birthday', 'deadline', 'justice', 'journey', 'visit', 'custom', 'work', 'merchant', 'account_day', 'sitting'];

/** The cell's one line of words: the most notable entry of the day. */
const HEADLINE_ORDER = ['feast', 'wedding', 'knighting', 'tournament', 'grand_hunt', 'appointment', 'promised', 'rite', 'birthday', 'deadline', 'justice', 'quarter_day', 'custom', 'journey', 'visit', 'work', 'merchant'];

const LEGEND: { mark: string; words: string }[] = [
  { mark: 'feast', words: 'a feast' },
  { mark: 'quarter_day', words: 'a quarter day' },
  { mark: 'sitting', words: 'a sitting' },
  { mark: 'appointment', words: 'a meeting' },
  { mark: 'wedding', words: 'a wedding' },
  { mark: 'knighting', words: 'a knighting' },
  { mark: 'tournament', words: 'a tournament' },
  { mark: 'grand_hunt', words: 'a grand hunt' },
  { mark: 'birthday', words: 'a birthday' },
  { mark: 'deadline', words: 'a day owed' },
  { mark: 'journey', words: 'a journey’s end' },
  { mark: 'visit', words: 'a visit' },
  { mark: 'custom', words: 'a town’s custom' },
  { mark: 'justice', words: 'a punishment on the green' },
  { mark: 'rite', words: 'a rite you are asked to' },
  { mark: 'promised', words: 'a hearing you promised' },
  { mark: 'work', words: 'a work finished' },
  { mark: 'merchant', words: 'a merchant in town' },
  { mark: 'account_day', words: 'the accounts' },
];

function markEl(mark: string): string {
  if (mark === 'sitting') return '<span class="cal-mk cal-mk-dot" aria-hidden="true"></span>';
  return `<span class="cal-mk k-${mark}"${tintAttr(mark)} aria-hidden="true">${GLYPHS[mark] ?? ''}</span>`;
}

/** The answer an invitee's word gave, in the household's words. A knighting's
 *  company is bidden, not asked: their yes reads as attendance. */
function answerWords(a: CalendarWho['answer'], kind = 'appointment'): { cls: string; words: string } {
  if (a === 'yes') return { cls: 'a-yes', words: kind === 'knighting' ? 'will attend' : 'will come' };
  if (a === 'no') return { cls: 'a-no', words: 'declined' };
  return { cls: 'a-sent', words: 'sent for' };
}

/** A knighting ceremony's node state, in a ceremony's words. */
function ceremonyWords(s: string | undefined): string {
  switch (s) {
    case 'gathering': return 'the hall gathers';
    case 'open': return 'under way';
    case 'resolved': return 'held';
    case 'lapsed': return 'lapsed';
    case 'cancelled': return 'called off';
    default: return '';
  }
}

/** An appointment's node state, when it is worth saying. */
function stateWords(s: string | undefined): string {
  switch (s) {
    case 'gathering': return 'gathering';
    case 'open': return 'under way';
    case 'resolved': return 'kept';
    case 'lapsed': return 'lapsed';
    case 'cancelled': return 'cancelled';
    default: return '';
  }
}

const esc = (s: string): string =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls = '', html = ''): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html) e.innerHTML = html;
  return e;
}

const corners = (): string =>
  `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>`
  + `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>`;

const ico = (name: string, cls = ''): string =>
  `<span class="fo-ico${cls ? ` ${cls}` : ''}" aria-hidden="true">${iconSvg(name)}</span>`;

/** A line of the reading: an entry or a row, made one shape. */
interface Line {
  kind: string;
  title: string;
  minute?: number;
  until?: number | null;
  place?: string | null;
  who?: CalendarWho[];
  ref?: string;
  mine: boolean;
  state?: string;
  /** A matter this line awaits his answer on: clicking opens the Matters window at it. */
  matterId?: string;
}

const lineOfEntry = (e: CalendarEntry): Line => {
  const kind = kindOf(e.kind, e.ref, e.type);
  return {
    kind, title: titleOf(kind, e.title), minute: e.minute, until: e.until, place: e.place,
    who: e.who, ref: e.ref, mine: e.mine, state: e.state, matterId: e.matter_id,
  };
};

// ---------------------------------------------------------------------------
// the sheet
// ---------------------------------------------------------------------------

type Pane = 'ahead' | 'day';

export interface CalendarOpenOptions {
  /** Open straight on this day's order (ISO or the HUD's "2 Jan, 1066"). */
  day?: string;
}

export class CalendarSheet {
  /** The one sheet (HUDBar makes it); P4 reaches it here. */
  static instance: CalendarSheet | null = null;
  private static arrange: ((iso: string) => void) | null = null;

  /** Phase P4's door: the day view offers "Arrange a meeting on this day"
   *  only while a handler is set. Null takes the offer away again. */
  static setArrangeHandler(fn: ((iso: string) => void) | null): void {
    CalendarSheet.arrange = fn;
    CalendarSheet.instance?.paintArrange();
  }

  /** VISITS (11-05): "Invite someone on this day" - opens the letter composer
   *  with a visit set for that day (the letter he writes is the invitation). */
  private static inviteVisit: ((iso: string) => void) | null = null;
  static setInviteVisitHandler(fn: ((iso: string) => void) | null): void {
    CalendarSheet.inviteVisit = fn;
    CalendarSheet.instance?.paintArrange();
  }
  private inviteBtn: HTMLButtonElement | null = null;

  /** The days the reading looks ahead. */
  static readonly AHEAD_DAYS = 14;

  private api: BackendAPI | null = null;
  private veil: HTMLElement | null = null;
  private sheet: HTMLElement | null = null;
  private subEl: HTMLElement | null = null;
  private monthHost: HTMLElement | null = null;
  private readHost: HTMLElement | null = null;
  private switchAhead: HTMLButtonElement | null = null;
  private switchDay: HTMLButtonElement | null = null;
  private arrangeBtn: HTMLButtonElement | null = null;

  private today: CalendarToday | null = null;
  private view: { y: number; m: number } | null = null;
  private selected: string | null = null;
  private pane: Pane = 'ahead';
  /** The days the grid has read, by ISO. */
  private gridDays = new Map<string, CalendarDay>();
  /** Stale-reply guards, one per thing that is read. */
  private seq = { grid: 0, ahead: 0, day: 0 };
  private quietTimer: number | null = null;
  private lastRead = 0;
  /** The lord turned the page (or chose a day): the grid no longer follows today. */
  private viewPinned = false;
  private static readonly QUIET_MS = 8_000;

  constructor(private readonly parent: HTMLElement, private readonly opts: { dossierOpen?: () => boolean } = {}) {
    CalendarSheet.instance = this;
    // For the console and the look bench: the class, so the arrange offer can
    // be shown before phase P4 registers its handler.
    (window as unknown as { __sovereignCalendar?: typeof CalendarSheet }).__sovereignCalendar = CalendarSheet;
    window.addEventListener('keydown', (e) => this.onKey(e), true);
    // Time moves while the sheet is up (it pauses nothing): re-read quietly,
    // at most once in QUIET_MS however fast the ticks come.
    const quiet = (): void => {
      if (!this.isOpen || this.quietTimer !== null) return;
      const wait = Math.max(900, this.lastRead + CalendarSheet.QUIET_MS - Date.now());
      this.quietTimer = window.setTimeout(() => {
        this.quietTimer = null;
        this.refresh(true);
      }, wait);
    };
    window.addEventListener('sovereign:tick', quiet);
    window.addEventListener('sovereign:time', quiet);
    window.addEventListener('sovereign:calendar-changed', () => this.refresh());
  }

  connect(api: BackendAPI): void {
    this.api = api;
  }

  get isOpen(): boolean {
    return this.veil !== null;
  }

  // ---- keys ---------------------------------------------------------------

  private onKey(e: KeyboardEvent): void {
    const body = document.body.classList;
    // The pause menu and the Controls page sit above the sheet: theirs.
    if (body.contains('menu-open') || body.contains('controls-open')) return;
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    const bare = !e.ctrlKey && !e.altKey && !e.metaKey;
    if (!this.isOpen) {
      if (typing || !bare || e.key.toLowerCase() !== 'h') return;
      if (this.opts.dossierOpen?.()) return; // never over the dossier
      e.preventDefault();
      e.stopImmediatePropagation();
      this.open();
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    if (typing) return;
    if (bare && e.key.toLowerCase() === 'h') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    // F1 / ? raise the Controls page over the sheet; F3 the perf readout.
    if (/^F\d+$/.test(e.key) || e.key === '?') return;
    // Otherwise the sheet owns the keyboard: nothing fires beneath it.
    e.stopImmediatePropagation();
  }

  // ---- open / close -------------------------------------------------------

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  open(o: CalendarOpenOptions = {}): void {
    if (this.opts.dossierOpen?.()) return;
    const day = ymdOf(o.day ?? null);
    // The HUD's last date paints the month at once; the server's today
    // (refresh) corrects it unless a day was asked for.
    const known = day ?? ymdOf(worldDateKey());
    this.view = known ? { y: known.y, m: known.m } : null;
    this.viewPinned = !!day;
    this.selected = day ? isoOf(day) : null;
    this.pane = day ? 'day' : 'ahead';
    // Already open (a door turned it to a day — the appointment composer's
    // send): the switch follows the pane at once.
    this.paintSwitch();
    if (!this.veil) {
      this.veil = this.build();
      this.parent.appendChild(this.veil);
      document.body.classList.add('calendar-open');
      this.sheet?.focus({ preventScroll: true });
    }
    this.refresh();
  }

  close(): void {
    this.veil?.remove();
    this.veil = null;
    this.sheet = this.subEl = this.monthHost = this.readHost = null;
    this.switchAhead = this.switchDay = this.arrangeBtn = null;
    document.body.classList.remove('calendar-open');
    if (this.quietTimer !== null) {
      window.clearTimeout(this.quietTimer);
      this.quietTimer = null;
    }
  }

  /** Re-read everything the open sheet shows. `quiet`: no "consulting" flash. */
  refresh(quiet = false): void {
    if (!this.isOpen) return;
    this.lastRead = Date.now();
    void this.loadAhead(quiet).then(() => {
      // The grid follows today's month until the lord turns the page.
      const t = ymdOf(this.today?.iso);
      if (t && (!this.view || !this.viewPinned)) this.view = { y: t.y, m: t.m };
      void this.loadGrid(quiet);
      if (this.pane === 'day') void this.loadDay(this.selected ?? this.today?.iso ?? null, quiet);
    });
  }

  // ---- the frame ----------------------------------------------------------

  private build(): HTMLElement {
    const veil = el('div', 'cal-veil');
    const sheet = el('div', 'cal-sheet fo-frame');
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-label', 'The calendar');
    sheet.tabIndex = -1;
    sheet.innerHTML =
      corners()
      + '<button class="cal-close" type="button" title="Close (Esc)" aria-label="Close">✕</button>'
      + '<header class="cal-title"><div class="fo-kicker">The Calendar</div>'
      + `<div class="fo-div">${ico('lozenge')}</div>`
      + '<div class="fo-sub cal-sub">…</div></header>';
    this.subEl = sheet.querySelector('.cal-sub');
    (sheet.querySelector('.cal-close') as HTMLElement).addEventListener('click', () => this.close());

    const body = el('div', 'cal-body');
    this.monthHost = el('section', 'cal-leaf');
    const read = el('section', 'cal-read');
    const sw = el('div', 'cal-switch fo-cap');
    this.switchAhead = el('button', 'fo-copt', 'The days ahead');
    this.switchDay = el('button', 'fo-copt', 'The day’s order');
    this.switchAhead.type = this.switchDay.type = 'button';
    this.switchAhead.addEventListener('click', () => this.showPane('ahead'));
    this.switchDay.addEventListener('click', () => this.showDay(this.selected ?? this.today?.iso ?? null));
    sw.append(this.switchAhead, this.switchDay);
    this.readHost = el('div', 'cal-pane');
    read.append(sw, this.readHost);
    body.append(this.monthHost, read);
    sheet.appendChild(body);
    veil.appendChild(sheet);
    veil.addEventListener('pointerdown', (e) => {
      if (e.target === veil) this.close();
    });
    this.sheet = sheet;
    this.paintSwitch();
    this.readHost.appendChild(el('div', 'cal-wait', 'Consulting the almanac…'));
    return veil;
  }

  private paintHeader(): void {
    if (!this.subEl || !this.today) return;
    this.subEl.textContent = `${this.today.long} · ${clockPhrase(this.today.minute)}`;
  }

  private paintSwitch(): void {
    this.switchAhead?.classList.toggle('on', this.pane === 'ahead');
    this.switchDay?.classList.toggle('on', this.pane === 'day');
  }

  private showPane(p: Pane): void {
    this.pane = p;
    this.paintSwitch();
    if (p === 'ahead') {
      this.selected = null;
      this.paintGridSelection();
      void this.loadAhead(false);
    }
  }

  private showDay(iso: string | null): void {
    const v = ymdOf(iso);
    if (!v) return;
    this.pane = 'day';
    this.selected = isoOf(v);
    this.viewPinned = true;
    this.paintSwitch();
    if (!this.view || this.view.y !== v.y || this.view.m !== v.m) {
      this.view = { y: v.y, m: v.m };
      void this.loadGrid(false);
    } else {
      this.paintGridSelection();
    }
    void this.loadDay(this.selected, false);
  }

  // ---- the month ----------------------------------------------------------

  private async loadGrid(quiet: boolean): Promise<void> {
    if (!this.api || !this.monthHost || !this.view) return;
    const mine = ++this.seq.grid;
    const { startNo, cells } = gridSpan(this.view);
    if (!quiet || this.gridDays.size === 0) this.paintGrid(startNo, true);
    try {
      const r: CalendarPayload = await this.api.calendar(isoOf(ymdFromNo(startNo)), cells);
      if (mine !== this.seq.grid || !this.isOpen) return;
      this.today = r.today;
      this.paintHeader();
      this.gridDays.clear();
      for (const d of r.days) this.gridDays.set(canonicalDateKey(d.iso), d);
      this.paintGrid(startNo, false);
    } catch (err) {
      if (mine !== this.seq.grid || !this.isOpen) return;
      console.warn('[calendar] month unread:', err);
      this.gridDays.clear();
      this.paintGrid(startNo, false);
    }
  }

  private paintGrid(startNo: number, waiting: boolean): void {
    const host = this.monthHost;
    if (!host || !this.view) return;
    const { y, m } = this.view;
    host.replaceChildren();

    const head = el('div', 'cal-mhead');
    const prev = el('button', 'cal-nav', ico('chevron-left'));
    prev.type = 'button';
    prev.title = `${MONTHS[(m + 10) % 12]}`;
    prev.addEventListener('click', () => this.turn(-1));
    const next = el('button', 'cal-nav', ico('chevron-right'));
    next.type = 'button';
    next.title = `${MONTHS[m % 12]}`;
    next.addEventListener('click', () => this.turn(1));
    const name = el('div', 'cal-mname', `${MONTHS[m - 1]}<span class="cal-year">${y}</span>`);
    const todayBtn = el('button', 'fo-btn cal-todaybtn', 'Today');
    todayBtn.type = 'button';
    todayBtn.title = 'Today’s order';
    todayBtn.addEventListener('click', () => this.showDay(this.today?.iso ?? worldDateKey()));
    head.append(prev, name, next, todayBtn);
    host.appendChild(head);

    const grid = el('div', 'cal-grid');
    WD_HEAD.forEach((w, i) => {
      grid.appendChild(el('div', `cal-wd${i === 6 ? ' cal-wd-sun' : ''}`, w));
    });
    const tv = ymdOf(this.today?.iso);
    const todayNo = tv ? dayNo(tv) : null;
    const { cells } = gridSpan(this.view);
    for (let i = 0; i < cells; i++) {
      const no = startNo + i;
      const v = ymdFromNo(no);
      const iso = isoOf(v);
      const day = this.gridDays.get(iso);
      const entries = day?.entries ?? [];
      const cell = el('button', 'cal-cell');
      cell.type = 'button';
      cell.dataset.iso = iso;
      if (v.m !== m) cell.classList.add('out');
      if (todayNo !== null && no < todayNo) cell.classList.add('past');
      if (todayNo !== null && no === todayNo) cell.classList.add('today');
      if (this.selected === iso) cell.classList.add('sel');
      if (i % 7 === 6) cell.classList.add('sun');
      const kinds = new Set<string>(entries.map((e) => (SITTINGS.has(e.kind) ? 'sitting' : kindOf(e.kind, e.ref, e.type))));
      if (kinds.has('feast')) cell.classList.add('red');
      let html = `<span class="cal-num">${v.d}</span>`;
      if (todayNo !== null && no === todayNo) html += '<span class="cal-todaytag">today</span>';
      const lead = HEADLINE_ORDER.map((k) => entries.find((e) => kindOf(e.kind, e.ref, e.type) === k)).find(Boolean);
      if (lead) {
        const lk = kindOf(lead.kind, lead.ref, lead.type);
        html += `<span class="cal-hl k-${lk}"${tintAttr(lk)}>${esc(titleOf(lk, lead.title))}</span>`;
      }
      const marks = MARK_ORDER.filter((k) => kinds.has(k)).slice(0, 5);
      if (marks.length) html += `<span class="cal-marks">${marks.map(markEl).join('')}</span>`;
      cell.innerHTML = html;
      const words = entries.map((e) => {
        const t = titleOf(kindOf(e.kind, e.ref, e.type), e.title);
        return e.minute !== undefined ? `${clockWords(e.minute).t} — ${t}` : t;
      });
      cell.title = `${longDate(v)}${words.length ? `\n${words.join('\n')}` : ''}`;
      cell.addEventListener('click', () => this.showDay(iso));
      grid.appendChild(cell);
    }
    if (waiting) grid.classList.add('cal-grid-wait');
    host.appendChild(grid);

    const legend = el('div', 'cal-legend');
    for (const l of LEGEND) legend.appendChild(el('span', 'cal-lg', `${markEl(l.mark)}<span>${l.words}</span>`));
    host.appendChild(legend);
  }

  private paintGridSelection(): void {
    this.monthHost?.querySelectorAll<HTMLElement>('.cal-cell').forEach((c) => {
      c.classList.toggle('sel', !!this.selected && c.dataset.iso === this.selected);
    });
  }

  private turn(by: number): void {
    if (!this.view) return;
    const idx = this.view.y * 12 + (this.view.m - 1) + by;
    this.view = { y: Math.floor(idx / 12), m: (idx % 12) + 1 };
    this.viewPinned = true;
    void this.loadGrid(false);
  }

  // ---- the days ahead -----------------------------------------------------

  private async loadAhead(quiet: boolean): Promise<void> {
    if (!this.api) return;
    const mine = ++this.seq.ahead;
    if (this.pane === 'ahead' && !quiet && this.readHost && !this.readHost.querySelector('.cal-ahead')) {
      this.readHost.replaceChildren(el('div', 'cal-wait', 'Consulting the almanac…'));
    }
    try {
      const r = await this.api.calendar(undefined, CalendarSheet.AHEAD_DAYS);
      if (mine !== this.seq.ahead || !this.isOpen) return;
      this.today = r.today;
      this.paintHeader();
      if (this.pane === 'ahead') this.paintAhead(r);
    } catch (err) {
      if (mine !== this.seq.ahead || !this.isOpen) return;
      console.warn('[calendar] days ahead unread:', err);
      if (this.pane === 'ahead' && this.readHost) {
        this.readHost.replaceChildren(el('div', 'cal-wait', 'The almanac could not be read just now.'));
      }
    }
  }

  private paintAhead(r: CalendarPayload): void {
    const host = this.readHost;
    if (!host) return;
    const wrap = el('div', 'cal-ahead');
    const todayV = ymdOf(r.today.iso);
    const todayNo = todayV ? dayNo(todayV) : null;
    let any = false;
    for (const day of r.days) {
      if (!day.entries.length) continue;
      const v = ymdOf(day.iso);
      if (!v) continue;
      any = true;
      const no = dayNo(v);
      const rel = todayNo === null ? '' : no === todayNo ? 'today' : no === todayNo + 1 ? 'tomorrow' : '';
      const head = el('button', 'cal-dayhead');
      head.type = 'button';
      head.title = 'The day’s order';
      head.innerHTML =
        `<span class="cal-dh-wd">${WEEKDAYS[weekdayOfNo(no)]}</span>`
        + `<span class="cal-dh-d">the ${ordinal(v.d)} of ${MONTHS[v.m - 1]}</span>`
        + (rel ? `<span class="cal-dh-rel">${rel}</span>` : '');
      head.addEventListener('click', () => this.showDay(day.iso));
      wrap.appendChild(head);
      // The all-day marks first, then the day by the hour.
      const sorted = [...day.entries].sort((a, b) => (a.minute ?? -1) - (b.minute ?? -1));
      for (const e of sorted) wrap.appendChild(this.lineEl(lineOfEntry(e), { past: false }));
    }
    if (!any) {
      wrap.appendChild(el('div', 'cal-wait', 'Nothing is written for the fortnight ahead.'));
    }
    const keep = host.querySelector(':scope > .cal-ahead') ? host.scrollTop : 0;
    host.replaceChildren(wrap);
    host.scrollTop = keep;
  }

  // ---- one day's order ----------------------------------------------------

  private async loadDay(iso: string | null, quiet: boolean): Promise<void> {
    const v = ymdOf(iso);
    if (!this.api || !v || !this.readHost) return;
    const key = isoOf(v);
    const mine = ++this.seq.day;
    if (!quiet || !this.readHost.querySelector(`.cal-day[data-iso="${key}"]`)) {
      this.readHost.replaceChildren(el('div', 'cal-wait', 'Consulting the almanac…'));
    }
    try {
      const [order, cal] = await Promise.all([this.api.calendarDay(key), this.api.calendar(key, 1)]);
      if (mine !== this.seq.day || !this.isOpen || this.pane !== 'day') return;
      this.today = cal.today;
      this.paintHeader();
      this.paintDay(key, order, cal.days[0]?.entries ?? []);
    } catch (err) {
      if (mine !== this.seq.day || !this.isOpen || this.pane !== 'day') return;
      console.warn('[calendar] the day unread:', err);
      this.readHost.replaceChildren(el('div', 'cal-wait', 'The day’s order could not be read just now.'));
    }
  }

  private paintDay(iso: string, order: CalendarDayPayload, entries: CalendarEntry[]): void {
    const host = this.readHost;
    const v = ymdOf(iso);
    if (!host || !v) return;
    const no = dayNo(v);
    const todayV = ymdOf(this.today?.iso);
    const todayNo = todayV ? dayNo(todayV) : null;
    const isToday = todayNo !== null && no === todayNo;
    const isPast = todayNo !== null && no < todayNo;
    const wrap = el('div', 'cal-day');
    wrap.dataset.iso = iso;

    // The head: ‹ the date › and the seat, the sun.
    const head = el('div', 'cal-dtitle');
    const prev = el('button', 'cal-nav', ico('chevron-left'));
    prev.type = 'button';
    prev.title = 'The day before';
    prev.addEventListener('click', () => this.showDay(isoOf(ymdFromNo(no - 1))));
    const next = el('button', 'cal-nav', ico('chevron-right'));
    next.type = 'button';
    next.title = 'The day after';
    next.addEventListener('click', () => this.showDay(isoOf(ymdFromNo(no + 1))));
    const title = el('div', 'cal-dt');
    title.textContent = isToday && this.today ? this.today.long : longDate(v);
    head.append(prev, title, next);
    wrap.appendChild(head);
    const seat = order.seat?.name ? `At ${order.seat.name}` : '';
    const sun = order.sun
      ? `the sun rises at ${clockWords(order.sun.sunrise).t} and sets at ${clockWords(order.sun.sunset).t}`
      : '';
    const sub = el('div', 'cal-dsub');
    sub.textContent = [seat, sun].filter(Boolean).join(' · ').replace(/^the sun/, 'The sun');
    if (isToday) sub.prepend(el('span', 'cal-dsub-tag', 'Today'));
    else if (isPast) sub.prepend(el('span', 'cal-dsub-tag cal-dsub-past', 'Gone by'));
    wrap.appendChild(sub);

    // The order is the spine; the day's calendar entries are merged into it.
    // The server already turned its sittings, the office, the market and the
    // appointments into rows (calendar_view.day_view), so those are not
    // repeated; what is left — a feast, a birthday, a day owed, a journey's
    // end — goes in at its hour, or among the day's marks when it has none.
    const timed: Line[] = order.rows.map((r: CalendarRow) => {
      const ent = r.ref
        ? entries.find((e) => e.ref === r.ref)
        : r.kind === 'appointment'
          ? // A day gone by writes its rows without a ref: find the entry by its face.
            entries.find((e) => e.kind === r.kind && e.minute === r.minute && e.title === r.title)
          : undefined;
      // A knighting rides in the order as an 'appointment' row: drawn as the ceremony.
      const kind = kindOf(r.kind, r.ref ?? ent?.ref, ent?.type);
      return {
        kind, title: titleOf(kind, r.title), minute: r.minute, until: r.until, place: r.place,
        who: r.who ?? ent?.who, ref: r.ref, mine: ent ? ent.mine : true, state: ent?.state,
      };
    });
    const allDay: Line[] = [];
    const inOrder = (e: CalendarEntry): boolean =>
      ROW_SOURCED.has(e.kind)
      || order.rows.some((r) => r.kind === e.kind && r.minute === e.minute && r.title === e.title);
    for (const e of entries) {
      if (inOrder(e)) continue;
      if (e.minute === undefined) allDay.push(lineOfEntry(e));
      else timed.push(lineOfEntry(e));
    }
    timed.sort((a, b) => (a.minute ?? 0) - (b.minute ?? 0));

    if (allDay.length) {
      const band = el('div', 'cal-band');
      for (const l of allDay) {
        const chip = el('span', `cal-chip k-${l.kind}${l.mine ? '' : ' not-mine'}`);
        chip.innerHTML = `<span class="cal-g k-${l.kind}"${tintAttr(l.kind)}>${glyph(l.kind)}</span><span>${esc(l.title)}</span>`;
        if (l.matterId) {
          const mid = l.matterId;
          chip.classList.add('cal-chip-link');
          chip.setAttribute('role', 'button');
          chip.tabIndex = 0;
          chip.style.cursor = 'pointer';
          const open = (): void => { window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: { id: mid } })); };
          chip.addEventListener('click', open);
          chip.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); } });
        }
        band.appendChild(chip);
      }
      wrap.appendChild(band);
    }

    const tl = el('div', 'cal-tl');
    const now = isToday && this.today ? this.today.minute : null;
    let nowPlaced = now === null;
    for (const l of timed) {
      if (!nowPlaced && now !== null && (l.minute ?? 0) > now) {
        tl.appendChild(this.nowEl(now));
        nowPlaced = true;
      }
      const end = l.until ?? l.minute ?? 0;
      const gone = isPast || (now !== null && end <= now && (l.minute ?? 0) < now);
      tl.appendChild(this.lineEl(l, { past: gone }));
    }
    if (!nowPlaced && now !== null) tl.appendChild(this.nowEl(now));
    if (!timed.length) {
      tl.appendChild(el('div', 'cal-wait', isPast ? 'Nothing that was held is written for this day.' : 'Nothing is written for this day.'));
    }
    wrap.appendChild(tl);

    const foot = el('div', 'cal-foot');
    this.arrangeBtn = el('button', 'fo-btn fo-btn-gold cal-arrange', `${ico('quill')}Arrange a meeting on this day`);
    this.arrangeBtn.type = 'button';
    this.arrangeBtn.dataset.iso = iso;
    this.arrangeBtn.dataset.past = isPast ? '1' : '';
    this.arrangeBtn.addEventListener('click', () => {
      const fn = CalendarSheet.arrange;
      if (fn) fn(iso);
    });
    foot.appendChild(this.arrangeBtn);
    this.inviteBtn = el('button', 'fo-btn cal-arrange cal-invite', `${ico('travel')}Invite someone on this day`);
    this.inviteBtn.type = 'button';
    this.inviteBtn.dataset.past = isPast ? '1' : '';
    this.inviteBtn.addEventListener('click', () => {
      const fn = CalendarSheet.inviteVisit;
      if (fn) fn(iso);
    });
    foot.appendChild(this.inviteBtn);
    wrap.appendChild(foot);
    this.paintArrange();

    const keep = host.querySelector(`:scope > .cal-day[data-iso="${iso}"]`) ? host.scrollTop : 0;
    host.replaceChildren(wrap);
    host.scrollTop = keep;
  }

  /** The offer shows only with a handler set, and never for a day gone by. */
  private paintArrange(): void {
    const b = this.arrangeBtn;
    if (!b) return;
    const show = !!CalendarSheet.arrange && b.dataset.past !== '1';
    b.hidden = !show;
    const inv = this.inviteBtn;
    const showInv = !!inv && !!CalendarSheet.inviteVisit && inv.dataset.past !== '1';
    if (inv) inv.hidden = !showInv;
    (b.parentElement as HTMLElement | null)?.toggleAttribute('hidden', !show && !showInv);
  }

  private nowEl(min: number): HTMLElement {
    const n = el('div', 'cal-now');
    n.innerHTML =
      `<span class="cal-t"><span class="cal-t-h">Now</span><small>${esc(clockWords(min).t)}</small></span>`
      + `<span class="cal-g cal-now-g">${iconSvg('lozenge')}</span>`
      + '<span class="cal-now-rule"></span>';
    return n;
  }

  /** One line of a list: the hour, the mark, the words (and, for a meeting,
   *  who was asked and what each has answered). */
  private lineEl(l: Line, o: { past: boolean }): HTMLElement {
    const row = el('div', `cal-e k-${l.kind}${l.mine ? '' : ' not-mine'}${o.past ? ' past' : ''}`);
    const t = el('span', 'cal-t');
    if (l.minute === undefined) {
      t.classList.add('cal-allday');
      t.textContent = 'all day';
    } else {
      const w = clockWords(l.minute);
      t.innerHTML = `<span class="cal-t-h">${esc(w.t)}</span>${w.part ? `<small>${w.part}</small>` : ''}`;
    }
    const gl = el('span', `cal-g k-${l.kind}`, glyph(l.kind));
    if (KIND_TINT[l.kind]) gl.style.color = KIND_TINT[l.kind];
    const ceremony = l.kind === 'knighting';
    const met = l.kind === 'appointment' || ceremony;
    const txt = el('div', 'cal-x');
    const tt = el('div', 'cal-tt');
    tt.textContent = l.title;
    const st = l.kind === 'appointment' ? stateWords(l.state) : ceremony ? ceremonyWords(l.state) : '';
    if (st) tt.appendChild(el('span', `cal-state s-${l.state}`, esc(st)));
    txt.appendChild(tt);
    const meta: string[] = [];
    // A knighting reads as the ceremony it is, not as one more meeting.
    if (ceremony) meta.push('A knighting ceremony');
    if (l.place) meta.push(l.place);
    if (l.until !== undefined && l.until !== null && l.minute !== undefined && l.until !== l.minute) {
      meta.push(`until ${untilPhrase(l.until)}`);
    }
    if (meta.length) {
      const m = el('div', 'cal-meta');
      m.textContent = meta.join(' · ');
      txt.appendChild(m);
    }
    if (met && l.who?.length) {
      const who = el('ul', 'cal-who');
      for (const w of l.who) {
        const a = answerWords(w.answer, l.kind);
        const li = el('li', `cal-w ${a.cls}`);
        li.innerHTML = `<span class="cal-wn">${esc(w.name || 'someone')}</span><span class="cal-ans">${a.words}</span>`;
        if (w.line) li.appendChild(el('q', 'cal-wl', esc(w.line)));
        who.appendChild(li);
      }
      txt.appendChild(who);
    }
    // The lord's own meeting (or ceremony), still ahead of him: he may call it off.
    if (met && l.mine && l.ref && !o.past
        && (l.state === 'scheduled' || l.state === 'gathering')) {
      txt.appendChild(this.callOffEl(l.ref, ceremony));
    }
    row.append(t, gl, txt);
    // A line that names a matter (the one he put off) opens the Matters folio, as the band chips do.
    if (l.matterId) {
      const mid = l.matterId;
      row.classList.add('cal-e-link');
      row.setAttribute('role', 'button');
      row.tabIndex = 0;
      row.style.cursor = 'pointer';
      const open = (): void => { window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: { id: mid } })); };
      row.addEventListener('click', open);
      row.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); } });
    }
    return row;
  }

  /** "Call it off" — asked twice, then POST /api/appointment/cancel (which
   *  takes a knighting's node too: appointment_engine._node); the sheet
   *  re-reads on success (the meeting leaves the page). */
  private callOffEl(id: string, ceremony = false): HTMLElement {
    const box = el('div', 'cal-calloff');
    const first = (): void => {
      const b = el('button', 'cal-act', ceremony ? 'Call off the ceremony' : 'Call it off');
      b.type = 'button';
      b.title = ceremony
        ? 'Call this knighting off — those bidden are told it will not be held'
        : 'Call this meeting off — those asked are told it will not be held';
      b.addEventListener('click', () => confirm());
      box.replaceChildren(b);
    };
    const confirm = (): void => {
      const q = el('span', 'cal-act-q', 'Call it off?');
      const yes = el('button', 'cal-act cal-act-yes', 'Yes, call it off');
      const no = el('button', 'cal-act', 'Keep it');
      yes.type = no.type = 'button';
      no.addEventListener('click', () => first());
      yes.addEventListener('click', () => {
        const api = this.api;
        if (!api) return;
        yes.disabled = no.disabled = true;
        yes.textContent = 'Calling it off…';
        void api.appointmentCancel(id).then(() => {
          window.dispatchEvent(new CustomEvent('sovereign:calendar-changed'));
        }).catch((err) => {
          console.warn('[calendar] call off failed:', err);
          const d = (err as { detail?: { message?: unknown } } | null)?.detail;
          const msg = d && typeof d.message === 'string' ? d.message : 'It could not be called off just now.';
          box.replaceChildren(el('span', 'cal-act-q cal-act-bad', esc(msg)));
          window.setTimeout(() => { if (box.isConnected) first(); }, 3500);
        });
      });
      box.replaceChildren(q, yes, no);
    };
    first();
    return box;
  }
}
