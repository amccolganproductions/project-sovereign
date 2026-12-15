import type {
  BackendAPI, CaseBoard, CaseBoardOp, CaseFile, CaseFileItem, CaseInvestigator, CaseOrder, ComposedToken, HudNav, OrderByLetter,
} from '../net/BackendAPI';
import { failedWords, isOrderByLetter, matterByLetter, orderByLetter, orderOf, pageLine, ridingWords } from './orderByLetter';
import { talkOrders } from './personOrders';
import { cap, dateText, esc, faceSlot, ico, sentence, type InfoCard } from './folioWindow';
import { caseItemLine, clipLine } from './caseLines';
import { caseStanding, standingMarksHtml } from './deedRow';
import { refusalOf } from './SearchPanel';
import { herePlace, isHere, showHere } from '../core/placeHere';

/**
 * THE CASE FILE, AS HE HOLDS IT (cases C5e-1 / C5d) - the renderer and the
 * board of a case's page, shared since C5f by the Matters window beside the
 * parley (MattersWindow) and the council chamber (CouncilChamberWindow):
 * one file, one board, wherever the case is before him.
 *
 * Only what the lord holds: the deed as he knows it, what was said to him and
 * what his officers found (each line says whose), what is lacking, the leads
 * still open. Never the answer.
 *
 * THE CASE BOARD (cases C5d): the file is his notebook. Each card takes HIS
 * tag (believe / disbelieve; neither = unsure), he ties two cards as
 * contradicting or supporting each other (only the ties he made are shown:
 * no hint from the server), and marks the souls in question suspect, guilty
 * or cleared. Every mark is written at once (POST /board) and the board the
 * server answers is painted. While a TALK addresses the soul whose testimony
 * a card is (`talkCid`, set by the parley's window only), the card offers
 * "Press them on this" and, when he tied a card to it as contradicting, "Put
 * to them…": each ARMS a chip over the pen (onArm). The chamber never sets a
 * talk, so a council's file has no press and no put-to.
 */

/** No marks yet (an older server sends no board). */
export const NO_BOARD: CaseBoard = { tags: {}, links: [], marks: {} };

/** His mark on a soul, as he would say it. */
const MARK_WORDS: Record<string, string> = {
  s: 'You suspect them', g: 'You hold them guilty', c: 'You hold them cleared',
};

/** The reporting officer's own judgement of a witness (`officer_belief`),
 *  after his name: no pronoun, the game does not guess a soul's sex here. */
const OFFICER_BELIEF: Record<string, string> = {
  believed: 'believed it.', heard: 'was not sure of it.', disbelieved: 'did not believe it.',
};

/** NO STRANGER'S FACE ON THE BOARD (C5d review): the face slot's cid only
 *  when the file says he has met them (`known` on a suspect, `by_known` on a
 *  card); a missing flag (an older server) shows it. Marks and presses keep
 *  the real cid. */
const faceCid = (cid: string, known: boolean | undefined): string => (known === false ? '' : cid);

/** The orders on a soul in question (cases C6b), while the case is open: a
 *  search of their chamber (the marshal, else the spymaster), a watch and
 *  their letters read (the spymaster). One click each; the officer's line
 *  answers it, a refusal shuts the act and says why. */
type OrderKind = 'search' | 'watch' | 'read_letters';
const ORDERS: [OrderKind, string, string][] = [
  ['search', 'Have their chamber searched', 'Their chamber'], ['watch', 'Have them watched', 'The watch'],
  ['read_letters', 'Have their letters read', 'Their letters'],
];
const ORDER_OPEN = new Set(['inquiry', 'accused', 'bound_over']);
/** An officer's work afoot on the case, as a lead (C6b: a search, a watch, letters read). */
const LEAD_WORDS: Record<string, string> = {
  inquiry: 'is looking into it', search: 'goes to search a chamber', watch: 'keeps a watch',
  read_letters: 'has letters read before they go on',
};
/** ...naming whose, when the lead says (`target_name`; an older server sends none). */
const leadWords = (kind: string, whose: string): string => {
  if (!whose) return LEAD_WORDS[kind];
  if (kind === 'search') return `goes to search ${whose}’s chamber`;
  if (kind === 'watch') return `keeps a watch on ${whose}`;
  if (kind === 'read_letters') return `has ${whose}’s letters read before they go on`;
  return LEAD_WORDS[kind];
};

/** What he holds, before a charge arms (deeds book P6): "no eyewitness, two hearsay, one record". */
const NUM = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];
function proofWords(p: { first_hand: number; hearsay: number; records: number }): string {
  const n = (x: number): string => NUM[Math.max(0, Math.round(Number(x) || 0))] ?? String(Math.round(Number(x)));
  const many = (x: number): boolean => Math.round(Number(x) || 0) > 1;
  return `${n(p.first_hand)} eyewitness${many(p.first_hand) ? 'es' : ''}, ${n(p.hearsay)} hearsay, ` +
    `${n(p.records)} record${many(p.records) ? 's' : ''}`;
}

/** crime-flow D3: a soul's parts in the case, as the People list says them (the server's keys). */
const ROLE_WORDS: Record<string, string> = {
  accused: 'Accused', suspect: 'In question', accuser: 'Brought the matter', wronged: 'Wronged',
  told: 'Witness: told you of it', testified: 'Witness: gave testimony', reported: 'Brought you what a witness said',
  investigating: 'Looking into it',
};
/** crime-flow E4: the page's verbs in the council chamber - the courses the table may take (the
 *  server's `course` keys on the case's choices), in the order the page names them, each with its
 *  plain line. The strip's chooser then asks whom. */
const TABLE_COURSES: [string, string, string][] = [
  ['inquire', 'Send someone to inquire…', 'An officer goes to ask about, follow the trail and report to you.'],
  ['audit', 'Order an audit', 'All the accounts of that treasury are gone over for seven days, not this matter alone.'],
  ['search', 'Search a chamber…', 'Your marshal or spymaster searches the chamber of someone in question; what is found goes into the case.'],
  ['watch', 'Have someone watched…', 'Your spymaster keeps a watch on someone in question for three days.'],
  ['letters', 'Read their letters…', 'Your spymaster has the letters of someone in question copied to you for five days.'],
  ['charge', 'Charge before the moot…', 'Someone in it is charged and answers before the court.'],
  ['dismiss', 'Dismiss from office…', 'An officer in question is put out of their seat.'],
  ['close', 'Close it (no fault)', 'The inquiry ends with no one blamed; the deed stays in your book.'],
];
/** ORDERS TRAVEL, said before the click: how an order reaches an officer not in the room. */
const reachWords = (i: CaseInvestigator | undefined): string =>
  !i || !i.reach || i.reach === 'here' ? ''
    : `${cap(i.name)} is not with you: ${i.reach === 'keep' ? 'your page carries the order to them' : 'the order goes by sealed letter'}.`;

/** FR3: why his page cannot fetch them (errand_engine's reasons, the PagePicker's own words). */
const FETCH_REFUSED: Record<string, string> = {
  page_busy: 'Your page is already about an errand.', page_asleep: 'Your page is abed at this hour.',
  page_away: 'Your page is not at hand.', no_page: 'You keep no page to send.',
  not_here: 'They are not within these walls.', target_away: 'They are away on the roads.',
};

/** "WHAT IS A CASE?" (crime-flow D3, the user: "I just didn't know there was such a thing as a
 *  case"): open the first time he ever sees a case in a world (kept per lord, his own id), folded
 *  after; this session's fold is remembered so a repaint never snaps it shut. */
const INTRO_KEY = 'sovereign.caseIntro:';
const INTRO = 'A case is your inquiry into one crime: it gathers in one place what you learn of it, who is in it, ' +
  'and what has been done. Opening one decides nothing about guilt; that is for you, your council or your moot, ' +
  'on what the case comes to hold. From here you can question people, send someone to inquire, put it to the council, ' +
  'or take it straight to the moot.';
const introFold = new Map<string, boolean>();
function introOpen(lord: string): boolean {
  const had = introFold.get(lord);
  if (had !== undefined) return had;
  let first = false;
  try {
    first = !!lord && window.localStorage.getItem(INTRO_KEY + lord) !== '1';
    if (first) window.localStorage.setItem(INTRO_KEY + lord, '1');
  } catch {
    first = !!lord; // storage unavailable: taught each session
  }
  introFold.set(lord, first);
  return first;
}

/** Who stands in the lord's room now (the interior's roster, `sovereign:presence`): "Question
 *  someone" opens the talk only with a soul who is here - never a walk or a summons by itself. */
const present = new Set<string>();
if (typeof window !== 'undefined') {
  window.addEventListener('sovereign:presence', (e) => {
    const npcs = (e as CustomEvent<{ npcs?: { id?: string }[] }>).detail?.npcs;
    if (!Array.isArray(npcs)) return;
    present.clear();
    for (const n of npcs) if (n?.id) present.add(n.id);
  });
}

/** Card kinds whose case always has a file (an open inquiry); others say so by ref. */
const CASE_FILE_KINDS = new Set(['inquiry']);

/** The case a matter is the card of ('' for any other matter). The server
 *  says so (`ref.case_id`, only on a card whose case has a file); the
 *  `case:` id is trusted only for a kind known to have one - a wergild or
 *  a grievance card wears `case:` too and its file is a 404 (C5e-1 review). */
export function caseIdOf(m: { id: string; kind?: string; ref?: { [k: string]: unknown } | null }): string {
  const ref = m.ref?.case_id;
  if (typeof ref === 'string' && ref) return ref;
  return m.id.startsWith('case:') && CASE_FILE_KINDS.has(m.kind ?? '') ? m.id.slice(5) : '';
}

/** The Escape being dispatched now (a book's close() reads it: its Escape
 *  backs out of a tie or a put-to first). Bound at load, so it runs ahead
 *  of every book's own key law, which stops the key. */
let escKey: KeyboardEvent | null = null;
if (typeof window !== 'undefined') {
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') escKey = e;
  }, true);
}
export const escInHand = (): boolean => !!escKey && escKey.eventPhase !== Event.NONE;

/** The (i) behind "What you have learned" (both windows answer 'board' with it). */
export const BOARD_INFO: InfoCard = {
  title: 'Your notes on the case',
  what: 'Marks only you make, for yourself. No one else sees them, and the game never makes one for you.',
  how: [
    'Believe or disbelieve a line; mark neither and it stays open.',
    'Link… ties two lines: one contradicts or supports the other.',
    'In a talk with the one whose testimony it is, press them on it, or put to them a line you tied as contradicting it.',
  ],
};

/** A case's chapter head, then the leaf body opened (the caller closes it).
 *  `dates`: a docket card's own dates line (matterPageView.datesHtml), under its standing. */
export function caseHead(f: CaseFile, source: string, line: string, dates = ''): string {
  const c = f.case;
  const who = [c.accused_name ? `against ${c.accused_name}` : '', c.accuser_name ? `brought by ${c.accuser_name}` : '']
    .filter(Boolean).join(', ');
  // DEEDS BOOK P2: where it stands is the shared standing marks, its words
  // their hover; a state they cannot draw (a grievance, a lapse) keeps its words.
  const marks = standingMarksHtml(caseStanding(c.state, cap(c.standing || ''), !!c.accused_name));
  // FR6a: a settled case keeps its words beside the marks - its doom is the news on it
  // (and a case bound over: the shire and the quarter day it sits are its news; a sin
  // charged: the church court, which is neither his moot nor the shire)
  const courtNews = c.state === 'bound_over' || /^Referred to the church court/.test(c.standing || '');
  const standing = [marks && c.state !== 'settled' && c.state !== 'moot' && !courtNews ? '' : c.standing, who].filter(Boolean).map(cap).join(' · ');
  return '<div class="mw-chapter">' +
    `<div class="mw-kick">${ico('court')}<span>${esc(cap(source || 'A matter of justice'))}</span></div>` +
    `<h2 class="mw-ttl pmw-ttl">${esc(cap(c.label || line))}</h2>` +
    (standing || marks ? `<div class="mw-dates pmw-standing">${marks}${standing ? `<span>${esc(standing)}</span>` : ''}</div>` : '') + dates +
    `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
    '</div><div class="mw-leafbody fw-scroll">';
}

/** What the view needs of the window it paints in. */
export interface CaseFileHost {
  api(): BackendAPI | null;
  /** The window's open count: a late answer from an old open is dropped. */
  seq(): number;
  paint(): void;
  head(icon: string, text: string, count?: string, info?: string): string;
}

/** The case in hand: its id and its file as read. */
export interface ShownCase { caseId: string; f: CaseFile }

export class CaseFileView {
  /** Called with a press / put-to chip to arm over the pen (cases C5d). */
  onArm: (t: ComposedToken) => void = () => undefined;
  /** Whom the talk beside addresses now ('' = no one, everyone, or no talk)
   *  and the case chip armed over the pen (`verb|case|item|evidence`). */
  talkCid = '';
  armedCase = '';
  /** The leads' "In a talk, Ask about a matter…" hint: off where no one is
   *  asked from a talk (the council chamber, a sitting). */
  askHint = true;
  /** The board's step in hand: the card a tie starts from, and the card
   *  whose "Put to them…" choices are open ('' = none). */
  linkFrom = '';
  putFrom = '';
  /** Case files read this open, by case id (null = none to show: the
   *  matter's own page), and the token of each file read in flight (a newer
   *  read wins); the latest board write in flight (an older answer is dropped). */
  readonly files = new Map<string, CaseFile | null>();
  private readonly fileReads = new Map<string, number>();
  private fileTok = 0;
  private boardTok = 0;
  /** The orders given this open (`kind|case|cid` -> the answer) and the one in flight (C6b). */
  private readonly orders = new Map<string, { ok: boolean; text: string }>();
  private ordering = '';
  /** Deeds book P6: the charge chip armed (`case|cid`), the one in flight, the answers. */
  private chargeArm = '';
  private armTok = 0;
  private charging = '';
  private readonly charged = new Map<string, { ok: boolean; text: string }>();
  /** WP-JUSTICE: the give in flight (the officer's cid, '-' a take-back) and a refusal, by case. */
  private judging = '';
  private readonly judgeSaid = new Map<string, string>();
  /** The words of a charge riding on the case being drawn ('' none; bodyHtml's `rideCharge`). */
  private rideCharge = '';
  /** FR8a C3: the file drawn is a SETTLED case: read-only (no acts, no board marks or ties, no press). */
  private settled = false;
  /** Told when a charge is laid, or sealed to its officer (the Deeds book reads its page afresh). */
  onCharged: (caseId: string) => void = () => undefined;
  /** Told when an order on a SOUL of the case (watch, letters, search) is sealed to its officer:
   *  the Deeds book reads its lists afresh, so the People row and the deed's page say it rides. */
  onOrdered: (caseId: string) => void = () => undefined;
  /** WHAT YOU CAN DO (crime-flow D3): the case's own acts, each with its plain line, drawn by the
   *  windows that set it (the Deeds book). Off, a window's own verbs stand (Before You's card, the
   *  chamber's motions) and the souls in question keep their orders and charge on their rows. */
  acts = false;
  /** "Put it to the council…": the host's door to Before You at the case's card (null: not drawn). */
  onMatter: ((matterId: string) => void) | null = null;
  /** A talk opened from the page ("Speak with them now"): the host may step aside. */
  onTalk: () => void = () => undefined;
  /** crime-flow E4, THE COUNCIL CHAMBER'S MODE: set, "What you can do" names the courses the
   *  TABLE may take (`tableCourses`, from the strip's own choices) and each opens the strip's
   *  chooser at it - no order fires from the page, no soul's row carries an order or a charge,
   *  and nothing asks him to leave the sitting (question someone, put it to the council). The
   *  board's marks and links are unchanged. `tableWhy`: why none is open now. */
  onCourse: ((course: string) => void) | null = null;
  tableCourses: string[] = [];
  tableWhy = '';
  /** The chooser open under its act ('question' | 'inquire' | 'orders' | 'moot', '' none), the
   *  soul chosen in it, the officers read per case, where each soul is believed to be, each act's
   *  answer (by key) and the act in flight. */
  private pick = '';
  private aim = '';
  private readonly invs = new Map<string, CaseInvestigator[] | null>();
  private readonly where = new Map<string, { text: string; room: string; interior: string; coarse: boolean; nav: HudNav | null } | null>();
  private readonly whereReads = new Set<string>();
  private readonly said = new Map<string, { ok: boolean; text: string }>();
  private doing = '';
  /** FR3: the souls within the walls he stands in (GET /api/player/fort_present), read once an
   *  open: undefined unread, null reading. One there is fetched by his page; one beyond, summoned. */
  private fort: Set<string> | null | undefined = undefined;

  constructor(private readonly host: CaseFileHost, private readonly tag: string) {}

  /** A fresh open: every file is read again. */
  reset(): void {
    this.files.clear();
    this.fileReads.clear();
    this.orders.clear();
    this.charged.clear();
    this.judgeSaid.clear();
    this.judging = '';
    this.chargeArm = '';
    // an order or a charge still in flight from the last open no longer shuts the buttons
    this.ordering = '';
    this.charging = '';
    this.invs.clear();
    this.where.clear();
    this.said.clear();
    this.doing = '';
    this.pick = '';
    this.aim = '';
    this.fort = undefined;
  }

  /** Who is within these walls, once an open (FR3: fetch or summon, said before the click). */
  private loadFort(): void {
    const api = this.host.api();
    if (!api || this.fort !== undefined) return;
    const mine = this.host.seq();
    this.fort = null;
    // (a failed read: no one known within - the summons is offered, and the server says if not)
    void api.playerFortPresent().then((r) => new Set(r.fort ? r.ids ?? [] : []), () => new Set<string>()).then((s) => {
      if (mine !== this.host.seq()) return;
      this.fort = s;
      this.host.paint();
    });
  }

  /** No tie begun, no put-to's choices open, no chooser open. */
  clearSteps(): void {
    this.linkFrom = '';
    this.putFrom = '';
    this.chargeArm = '';
    this.pick = '';
    this.aim = '';
  }

  /** A step in hand that Escape backs out of first: a tie begun, a put-to's
   *  choices open, a charge armed, a chooser open. */
  stepInHand(): boolean {
    return !!(this.linkFrom || this.putFrom || this.chargeArm || this.pick);
  }

  /** Arm a charge for six seconds, as every two-step chip (FolioWindow.armed). */
  private armCharge(key: string): void {
    this.chargeArm = key;
    const tok = ++this.armTok; // a later arming keeps its own six seconds
    window.setTimeout(() => {
      if (this.chargeArm !== key || tok !== this.armTok) return;
      this.chargeArm = '';
      this.host.paint();
    }, 6000);
  }

  /** Forget every file but this case's (a fresher read is coming). */
  keepOnly(caseId: string): void {
    for (const k of [...this.files.keys()]) if (k !== caseId) this.files.delete(k);
  }

  /** Read a case's file (`again`: even while a read is in flight - that
   *  older answer is then dropped). One he does not know (404), or an older
   *  server, leaves null: the matter keeps its own page. */
  async loadFile(caseId: string, again = false): Promise<void> {
    const api = this.host.api();
    if (!api || (!again && this.fileReads.has(caseId))) return;
    const mine = this.host.seq();
    const tok = ++this.fileTok;
    const boardWas = this.boardTok;
    this.fileReads.set(caseId, tok);
    let f: CaseFile | null = null;
    try {
      const r = await api.caseFile(caseId);
      f = r && r.ok && r.case ? r : null;
    } catch (err) {
      console.warn(`${this.tag} case file unread:`, err);
    }
    if (mine !== this.host.seq() || this.fileReads.get(caseId) !== tok) return;
    this.fileReads.delete(caseId);
    // A mark written while this read was out: its answer is the newer board.
    const prev = this.files.get(caseId);
    if (f && prev?.board && this.boardTok !== boardWas) f.board = prev.board;
    this.files.set(caseId, f);
    this.host.paint();
  }

  /** Write one of his marks; paint the board the server answers. A refusal
   *  or a failed write reads the file again: the page shows what is held. */
  private async boardOp(caseId: string, op: CaseBoardOp): Promise<void> {
    const api = this.host.api();
    if (!api) return;
    const mine = this.host.seq();
    const tok = ++this.boardTok;
    let board: CaseBoard | null = null;
    try {
      const r = await api.caseBoard(caseId, op);
      board = r && r.ok && r.board ? r.board : null;
      if (!board) console.warn(`${this.tag} board refused:`, r?.reason ?? r);
    } catch (err) {
      console.warn(`${this.tag} board unwritten:`, err);
    }
    if (mine !== this.host.seq() || tok !== this.boardTok) return;
    const f = this.files.get(caseId);
    if (board && f) {
      f.board = board;
      this.host.paint();
    } else {
      void this.loadFile(caseId, true);
    }
  }

  /** The file's sections: what happened, what he has learned (his board),
   *  those in question, what is lacking, the leads. Every line is a claim or
   *  a report and says whose; what he lacks is worded from the crime's
   *  needs, never from the truth. */
  bodyHtml(caseId: string, f: CaseFile, o: { lead?: boolean; rideCharge?: string } = {}): string {
    // ORDERS TRAVEL: a charge of his on the road (the deed's `riding`): the charge chips shut, saying so
    this.rideCharge = o.rideCharge ?? '';
    this.settled = f.case?.state === 'settled' || f.case?.state === 'moot'; // FR11d K7: a moot-closed case (accused died) is done too
    // `lead` (the Deeds book's deed page only): the souls in question first,
    // where he acts; no "what happened" (the page's head says it); and the
    // first section drawn takes no heading of its own - the page's "The case"
    // stands for it. Every other window keeps the file as it is.
    // (a file with its People list keeps every heading: "People in it" must say what it is)
    let first = !!o.lead && !f.people;
    const head = (i: string, t: string, c = '', inf = ''): string => {
      if (first) {
        first = false;
        return '';
      }
      return this.host.head(i, t, c, inf);
    };
    // 0. "What is a case?" (crime-flow D3): open the first time he ever sees one, folded after.
    const lord = f.lord_cid ?? '';
    const intro = introOpen(lord);
    let html = `<div class="cf-what${intro ? ' open' : ''}"><button type="button" class="cf-whath" data-act="cf-intro" ` +
      `data-key="${esc(lord)}" aria-expanded="${intro}">${ico('chevron-right')}<span>What is a case?</span></button>` +
      (intro ? `<p class="cf-whatp">${esc(INTRO)}</p>` : '') + '</div>';
    // 1. What happened, as he knows it (the deed's own sentence, his view).
    const d = f.deed ?? { text: '', when: '' };
    html += o.lead ? '' : `<section class="mw-sec">${head('journal', 'What happened, as you know it')}` +
      (d.text ? `<p class="mw-cost">${esc(sentence(d.text))}</p>` : '<div class="lw-quiet">You know of it only as a matter before you.</div>') +
      (d.when ? `<div class="mw-dates">${esc(cap(d.when))}</div>` : '') + '</section>';
    const sus = ((f.suspects ?? []) as (CaseFile['suspects'][number] & { known?: boolean })[])
      .filter((s) => s && s.cid);
    // PEOPLE IN IT, then WHAT YOU CAN DO, high on the page where he acts (crime-flow D3); an older
    // server's file (no `people`) keeps its souls in question in their old place
    if (f.people) html += this.peopleHtml(caseId, f, sus, head) + this.actsHtml(caseId, f, sus, head);
    else if (o.lead) html += this.suspectsHtml(caseId, f, sus, head);
    // FR13 E2: an inquiry closed "no fault" may be looked into again (the same case, reopened in place)
    if (this.acts && this.settled && f.case?.reopenable && f.case?.deed_id) {
      const rs = this.said.get(`reopen|${caseId}`);
      html += `<div class="cf-act"><button type="button" class="tp-chip" data-act="cf-reopen" data-key="${esc(f.case.deed_id)}"` +
        `${this.doing ? ' disabled' : ''}>${esc(this.doing === `reopen|${caseId}` ? 'Looking into it again…' : 'Look into it again')}</button>` +
        '<span class="pmw-hint">Open the inquiry again: nothing was found the first time.</span></div>' +
        (rs ? `<span class="srch-osaid"><span class="srch-oln${rs.ok ? '' : ' srch-no'}">${esc(rs.text)}</span></span>` : '');
    }
    const fc = f.case as (CaseFile['case'] & { pardonable_staged?: boolean; pardon_label?: string }) | undefined;
    const canPardon = !!fc?.pardonable_staged && !this.onCourse;
    const pKey = `pardon|${caseId}`, ps = this.said.get(pKey);
    if (canPardon || ps) {
      const pLbl = fc?.pardon_label || 'Pardon the condemned', pArmed = this.chargeArm === pKey;
      html += (canPardon ? `<div class="cf-act"><button type="button" class="tp-chip${pArmed ? ' armed' : ''}" data-act="cf-pardon" data-key="${esc(caseId)}"${this.doing ? ' disabled' : ''}>${esc(this.doing === pKey ? 'Pardoning…' : pArmed ? 'Again to pardon' : 'Pardon…')}</button><span class="pmw-hint">${esc(pArmed ? `Again to confirm: ${pLbl}.` : pLbl)}</span></div>` : '') +
        (ps ? `<span class="srch-osaid"><span class="srch-oln${ps.ok ? '' : ' srch-no'}">${esc(ps.text)}</span></span>` : '');
    }

    // 2. What he has heard, and what his officers found - each line says
    //    whose - with his own marks and ties on each card (C5d).
    const items = f.items ?? [];
    const lines = new Map<string, string>();
    for (const it of items) {
      const l = it.key ? caseItemLine(it) : '';
      if (l) lines.set(it.key, l);
    }
    if (!lines.has(this.linkFrom)) this.linkFrom = ''; // a card gone from a fresher read
    if (!lines.has(this.putFrom)) this.putFrom = '';
    const rows = items.map((it) => this.itemHtml(caseId, it, f.board ?? NO_BOARD, lines)).filter(Boolean);
    const from = this.linkFrom && lines.get(this.linkFrom);
    html += `<section class="mw-sec">${head('voice', 'What you have learned', rows.length > 1 ? String(rows.length) : '', 'board')}` +
      (from ? `<div class="pmw-linking">${esc(`Tie “${clipLine(from)}” to which line?`)}` +
        '<button type="button" class="pmw-mark" data-act="link-cancel">Not this</button></div>' : '') +
      (rows.length ? `<div class="pmw-souls">${rows.join('')}</div>`
        : '<div class="lw-quiet">You have had no testimony on it yet, and no inquiry has reported.</div>') +
      '</section>';

    // 2b. The souls in question, each with his mark (none = unmarked).
    if (!o.lead && !f.people) html += this.suspectsHtml(caseId, f, sus, head);
    // ORDERS TRAVEL: his orders on the whole case (a charge, a withdrawal) on the road or failed -
    // the deed's page says these under "Where it stands" itself, so only the other windows here
    const road = (f.ridings ?? []).filter((m) => !m.cid);
    const lost = (f.orders_failed ?? []).filter((m) => !m.cid);
    if (!o.lead && (road.length || lost.length)) {
      html += `<section class="mw-sec">${head('scroll', 'Your orders')}` +
        road.map((m) => `<p class="pmw-hint">${esc(ridingWords(m.to_name, m.kind))}</p>`).join('') +
        lost.map((m) => `<p class="pmw-hint srch-no">${esc(failedWords(m.kind, m.reason ?? ''))}</p>`).join('') +
        '</section>';
    }

    // 3. What is lacking (the server's words, as given).
    const lack = f.lacking ?? [];
    if (lack.length) {
      html += `<section class="mw-sec">${head('warn', 'What is lacking')}` +
        `<ul class="pmw-lack">${lack.map((l) => `<li>${esc(l.words)}</li>`).join('')}</ul></section>`;
    }

    // 4. The leads still open: inquiries afoot, and questions as plain hints.
    const leads = f.leads ?? [];
    let lh = '';
    // crime-flow D3: with the acts drawn, LEADS ARE CHIPS - a soul a lead names opens what he may
    // do with them (question / search…), a question not yet answered opens "Question someone"
    const chips = this.acts && !!f.people && !this.onCourse; // the chamber's page aims no question
    for (const l of leads) {
      if (l.kind === 'ask' || !LEAD_WORDS[l.kind]) continue;
      const tgt = chips && l.target_cid && l.target_name
        ? `<button type="button" class="tp-chip cf-lead" data-act="cf-aim" data-key="${esc(l.target_cid)}" ` +
          `title="${esc(`What you can do about ${l.target_name}`)}">${esc(cap(l.target_name))}</button>` : '';
      lh += '<div class="mw-stake mw-voter"><span class="mw-sn">' +
        `<span class="mw-sname">${esc(`${cap(l.officer_name || 'An officer')} ${leadWords(l.kind, l.target_name ?? '')}`)}</span>` +
        (l.due_words ? `<span class="mw-swhy">${esc(sentence(`their report is due ${l.due_words}`))}</span>` : '') +
        (tgt ? `<span class="tp-chips cf-leadrow">${tgt}</span>` : '') + '</span></div>';
    }
    const asks = leads.flatMap((l) => (l.kind === 'ask' && l.label ? [l.label] : []));
    if (asks.length && chips) {
      lh += '<p class="pmw-hint">Not yet answered you; choose one to pick whom to ask:</p><span class="tp-chips cf-leadrow">' +
        asks.map((a) => `<button type="button" class="tp-chip cf-lead" data-act="cf-pick" data-v="question">${esc(cap(a))}</button>`).join('') +
        '</span>';
    } else if (asks.length) {
      lh += `<p class="pmw-hint">Not yet answered you: ${asks.map((a) => `<i>${esc(a)}</i>`).join(' · ')}` +
        `${this.askHint ? '<br>In a talk, “Ask about a matter…” puts one to whoever is before you.' : ''}</p>`;
    }
    if (lh) html += `<section class="mw-sec">${head('lantern', 'Leads')}${lh}</section>`;
    html += this.judgeHtml(f, head);
    return html;
  }

  /** WHO JUDGES IT (WP-JUSTICE): no man judges his own cause. On a case whose doomer would be its
   *  accused, or one he gave away: who has it, and "Give this case to…" each officer who may (the
   *  server's list: never the accused, never a party). One click; giving it again names another. */
  private judgeHtml(f: CaseFile, head: (i: string, t: string) => string): string {
    const j = f.judge;
    if (!j) return '';
    const said = this.judgeSaid.get(f.case?.id ?? '');
    const off = (o: { name: string; seat: string }): string => `${cap(o.name)}${o.seat ? `, your ${o.seat},` : ''}`;
    let h = `<section class="mw-sec">${head('court', 'Who judges it')}`;
    if (j.given) {
      h += `<p class="mw-cost">${esc(`${off(j.given)} judges this case in your stead.`)}</p>`;
    } else if (j.own_cause) {
      h += '<p class="mw-cost">No man judges his own cause: the one who would doom this case is its accused. ' +
        `It waits on you, or on an officer you give it to.${j.lord_sits ? ' Sit at the moot yourself and you hear it there.' : ''}</p>`;
    }
    const btns = j.offers.map((o) => `<button type="button" class="pmw-mark srch-order" data-act="give-case" data-key="${esc(o.cid)}"` +
      `${this.judging ? ' disabled' : ''}>${esc(this.judging === o.cid ? `Giving it to ${cap(o.name)}…` : `Give this case to ${cap(o.name)}`)}` +
      `${o.seat ? ` <i>(${esc(o.seat)})</i>` : ''}</button>`);
    if (j.given) {
      btns.push(`<button type="button" class="pmw-mark" data-act="give-case" data-key=""${this.judging ? ' disabled' : ''}>` +
        `${esc(this.judging === '-' ? 'Taking it back…' : 'Take it back')}</button>`);
    }
    if (btns.length) h += `<span class="pmw-marks">${btns.join('')}</span>`;
    else if (!j.given) h += '<p class="pmw-hint">You have no officer free of it to give it to.</p>';
    if (said) h += `<span class="srch-osaid"><span class="srch-oln srch-no">${esc(said)}</span></span>`;
    return `${h}</section>`;
  }

  /** Give the case to `cid` ('' takes it back); the answer's box is painted, a refusal said. */
  private async giveCase(caseId: string, cid: string): Promise<void> {
    const api = this.host.api();
    if (!api || this.judging) return;
    const mine = this.host.seq();
    this.judging = cid || '-';
    this.judgeSaid.delete(caseId);
    this.host.paint();
    let judge: CaseFile['judge'] | undefined;
    let why = '';
    try {
      const r = await api.caseJudge(caseId, cid);
      judge = r?.judge ?? null;
    } catch (err) {
      why = sentence(refusalOf(err, 'it cannot be given'));
    }
    this.judging = '';
    if (mine !== this.host.seq()) return;
    const f = this.files.get(caseId);
    if (why) this.judgeSaid.set(caseId, why);
    else if (f) f.judge = judge;
    this.host.paint();
  }

  /** The officers who may be sent on this case (with how an order reaches each), once a case per
   *  open: null while read; a failed read is an empty list (the chooser says no one is free). */
  private loadInvs(caseId: string): void {
    const api = this.host.api();
    if (!api || this.invs.has(caseId)) return;
    const mine = this.host.seq();
    this.invs.set(caseId, null);
    void api.caseInvestigators(caseId).then((r) => r.investigators ?? [], (err) => {
      console.warn(`${this.tag} officers unread:`, err);
      return [];
    }).then((list) => {
      if (mine !== this.host.seq()) return;
      this.invs.set(caseId, list);
      this.host.paint();
    });
  }

  /** Where he believes a soul to be (the dossier's own whereabouts), once a soul per open. */
  private loadWhere(cid: string): void {
    const api = this.host.api();
    if (!api || this.where.has(cid) || this.whereReads.has(cid)) return;
    const mine = this.host.seq();
    this.whereReads.add(cid);
    void api.playerWhereabouts(cid).then((r) => {
      const l = r.location;
      return l ? {
        text: sentence(r.kind === 'last_seen' ? `${l.text}: that is all you know` : `${l.text}: where you believe them to be`),
        room: l.nav?.room ?? '', interior: l.nav?.interior ?? '', coarse: !!l.nav?.coarse, nav: l.nav ?? null,
      } : null;
    }, () => null).then((w) => {
      this.whereReads.delete(cid);
      if (mine !== this.host.seq()) return;
      this.where.set(cid, w);
      this.host.paint();
    });
  }

  /** One act of the page: the call, then its answer said under it (`key`). An order sealed by
   *  letter shows it riding; a by-page order its one line; a refusal the server's words. A change
   *  reads the file again and tells the host (onCharged: its lists and other windows are stale). */
  private async run(key: string, caseId: string, call: () => Promise<unknown>, ok: (r: unknown) => string,
    kind = '', changes = true, letter?: { label: string; args: Record<string, string> }): Promise<void> {
    if (this.doing) return;
    const mine = this.host.seq();
    this.doing = key;
    this.said.delete(key);
    this.host.paint();
    let r: unknown = null;
    let res: { ok: boolean; text: string };
    try {
      r = await call();
      const o = r as { ok?: unknown; reason?: unknown } | null;
      res = o && typeof o === 'object' && o.ok === false && !isOrderByLetter(r)
        ? { ok: false, text: sentence(String(o.reason || 'It cannot be done just now')) }
        : { ok: true, text: sentence(pageLine(r) || ok(r)) };
    } catch (err) {
      res = { ok: false, text: sentence(refusalOf(err, 'it cannot be done just now')) };
    }
    if (this.doing === key) this.doing = '';
    if (this.byLetter(r, mine, (to) => {
      this.said.set(key, { ok: true, text: ridingWords(to, kind) });
      this.invs.delete(caseId); // who is on it, and who is free, read again (Neon N7)
      void this.loadFile(caseId, true);
      this.onCharged(caseId);
    })) return;
    // FR3 (Carbon C5): a docket decree (Close it, on an inquiry another opened) to an officer
    // away - the card's own answer rides the note, as Before You writes it; nothing is done yet
    if (letter && mine === this.host.seq() && matterByLetter(r, letter.label, letter.args)) {
      const to = (r as { letter_to?: { name?: string } }).letter_to?.name || 'them';
      this.said.set(key, { ok: true, text: `Your word is written to ${to}: seal the letter and it goes.` });
      this.host.paint();
      return;
    }
    if (mine !== this.host.seq()) return;
    this.said.set(key, res);
    if (res.ok) this.pick = '';
    // FR3 (Neon N7 / Carbon C10): an officer sent is on it now - the picker's "who is on it" and
    // "who is free" are read again, never the open's first read
    if (res.ok && changes) this.invs.delete(caseId);
    this.host.paint();
    if (res.ok && changes) {
      void this.loadFile(caseId, true);
      this.onCharged(caseId);
    }
  }

  /** The page's own acts (crime-flow D3). True when the act was one of them. */
  private pageAct(d: DOMStringMap, sc: ShownCase | null): boolean {
    const api = this.host.api();
    const cid = d.key ?? '';
    if (d.act !== 'cf-close' && d.act !== 'cf-pardon' && this.chargeArm) this.chargeArm = ''; // any other press disarms, as act()'s
    switch (d.act) {
      case 'cf-intro':
        introFold.set(d.key ?? '', !introOpen(d.key ?? ''));
        this.host.paint();
        return true;
      case 'cf-pick':
        this.pick = this.pick === d.v ? '' : d.v ?? '';
        this.aim = '';
        this.host.paint();
        return true;
      case 'cf-aim': {
        // a chooser's soul (chosen again: unchosen), or a lead's soul: the question chooser at them
        const v = d.v || 'question';
        this.aim = this.aim === cid && this.pick === v ? '' : cid;
        this.pick = v;
        this.host.paint();
        const sel = sc ? `.cf-acts[data-cf="${CSS.escape(sc.caseId)}"] .cf-aim` : '';
        if (sel) window.requestAnimationFrame(() => document.querySelector(sel)?.scrollIntoView({ block: 'nearest' }));
        return true;
      }
      case 'cf-talk': {
        // FR3 (Neon N3 / Carbon C4): the tier's own way to a talk (walk up and speak, or bring
        // them into the talk he is in) and only with one who stands here NOW - never the
        // harness's hook, never a stranger in their place, never a step across rooms
        const talkHere = window.__sovereignTalkHere;
        if (!cid || !talkHere) return true;
        const mine = this.host.seq();
        void talkHere(cid).then((ok) => {
          if (ok) {
            this.onTalk();
            return;
          }
          present.delete(cid);
          if (mine !== this.host.seq()) return;
          this.said.set(`talk|${cid}`, { ok: false, text: 'They are no longer here.' });
          this.host.paint();
        });
        return true;
      }
      case 'cf-show': {
        const w = this.where.get(cid);
        // (P3.10) the place on screen (core/placeHere): the keep frames the room, the street brings the eye to her
        if (w?.nav && isHere(w.nav)) {
          // the book steps aside first, so the framed room is seen (Neon N9; the dossier's own rule)
          this.onTalk();
          showHere(w.nav, cid);
        }
        return true;
      }
      case 'cf-council':
        if (sc) this.onMatter?.(`case:${sc.caseId}`);
        return true;
      case 'cf-course': // crime-flow E4: the chamber puts the course to the table
        if (d.v && this.tableCourses.includes(d.v)) this.onCourse?.(d.v);
        return true;
    }
    if (!api || !sc || this.doing) return d.act?.startsWith('cf-') ?? false;
    const id = sc.caseId;
    switch (d.act) {
      case 'cf-summon':
        if (cid) void this.run(`sum|${id}|${cid}`, id, () => api.caseSummon(cid, id), (r) => (r as { line?: string }).line || 'Your summons is sealed and sent', '', false);
        return true;
      case 'cf-fetch': // FR3: one within his own walls is fetched by his page, on foot (the errand)
        if (cid) {
          void this.run(`sum|${id}|${cid}`, id, () => api.errandFetch(cid).catch((err: { detail?: unknown }) => {
            const why = (err?.detail as { reason?: string } | null)?.reason ?? '';
            throw Object.assign(new Error('fetch refused'), { detail: FETCH_REFUSED[why] ?? 'Your page cannot be sent just now.' });
          }), (r) => ((r as { message?: string }).message ?? '').replace(/^\((.*)\)$/, '$1') || 'Your page goes to fetch them', '', false);
        }
        return true;
      case 'cf-inquire':
        if (cid) void this.run(`inq|${id}`, id, () => api.caseInquire(id, cid), (r) => (r as { line?: string }).line || 'They set about it', 'inquire');
        return true;
      case 'cf-audit': {
        const au = sc.f.audit;
        if (au?.auditor_cid) {
          void this.run(`aud|${id}`, id, () => api.financeAudit(au.title_id, au.auditor_cid), (r) => {
            const due = Number((r as { due_day?: unknown }).due_day) || 0;
            return `The rolls go to be gone over${due ? `; done by ${dateText(due)}` : ''}`;
          }, 'audit');
        }
        return true;
      }
      case 'cf-reopen': // FR13 E2: the existing open-case call; open_inquiry reopens the closed case in place
        if (cid) void this.run(`reopen|${id}`, id, () => api.casesOpen(cid), () => 'The matter is open again');
        return true;
      case 'cf-pardon': {
        const key = `pardon|${id}`;
        if (this.chargeArm !== key) {
          this.armCharge(key);
          this.host.paint();
          return true;
        }
        this.chargeArm = '';
        void this.run(key, id, () => this.postPardon(api, id), (r) => (r as { line?: string }).line || 'The pardon is granted');
        return true;
      }
      case 'cf-close': {
        // it cannot be unsaid: two steps, as the charge's
        const key = `close|${id}`;
        if (this.chargeArm !== key) {
          this.armCharge(key);
          this.host.paint();
          return true;
        }
        this.chargeArm = '';
        const f = sc.f;
        const done = f.case?.state === 'inquiry' ? 'The inquiry is closed' : 'The charge is withdrawn';
        void this.run(key, id, () => (f.can_withdraw ? api.justiceWithdraw(id)
          : api.mattersAct({ matter_id: `case:${id}`, verb: 'decree', args: { choice: 'close_inquiry' } })), () => done, 'withdraw',
          true, f.can_withdraw ? undefined : { label: 'Close: no fault found', args: { choice: 'close_inquiry' } });
        return true;
      }
    }
    return false;
  }

  private async postPardon(api: BackendAPI, caseId: string): Promise<unknown> {
    const res = await fetch(`${api.base}/api/cases/${encodeURIComponent(caseId)}/pardon`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const data = await res.json().catch(() => null) as { detail?: unknown; ok?: boolean; line?: string } | null;
    if (!res.ok) throw Object.assign(new Error(`POST pardon → HTTP ${res.status}`), { status: res.status, detail: data?.detail ?? null });
    return data ?? { ok: true };
  }

  /** The souls in question, each with his mark, the orders on them and the charge. */
  private suspectsHtml(caseId: string, f: CaseFile, sus: (CaseFile['suspects'][number] & { known?: boolean })[],
    head: (i: string, t: string) => string): string {
    if (!sus.length) return '';
    // An order on a soul already afoot (its lead names whom): that act is shut, never given twice.
    const afoot = new Set((f.leads ?? []).flatMap((l) => (l.kind !== 'ask' && l.target_cid ? [`${l.kind}|${l.target_cid}`] : [])));
    const marks = (f.board ?? NO_BOARD).marks ?? {};
    let html = `<section class="mw-sec">${head('known', 'Those in question')}<div class="pmw-souls">`;
    for (const s of sus) {
      const mk = marks[s.cid] ?? '';
      html += '<div class="mw-stake mw-voter pmw-item">' + faceSlot(faceCid(s.cid, s.known), s.name, 'sm') +
        `<div class="mw-sn"><span class="mw-sname">${esc(cap(s.name || 'someone'))}</span>` +
        `<span class="mw-swhy">${esc(MARK_WORDS[mk] ?? 'You have not judged them')}</span>` +
        `<span class="pmw-marks">${this.markBtn('mark', s.cid, 's', 'Suspect', mk)}` +
        `${this.markBtn('mark', s.cid, 'g', 'Guilty', mk, ' pmw-d')}${this.markBtn('mark', s.cid, 'c', 'Cleared', mk)}</span>` +
        // (the chamber's page, crime-flow E4: no order or charge fires from a row - the table decides)
        (ORDER_OPEN.has(f.case?.state ?? '') && !this.onCourse ? this.ordersHtml(caseId, s.cid, afoot, f) : '') +
        (f.proof && f.case?.state === 'inquiry' && !this.onCourse ? this.chargeHtml(caseId, s, f) : '') +
        '</div></div>';
    }
    return html + '</div></section>';
  }

  /** PEOPLE IN IT (crime-flow D3): everyone in the case as he knows them, once, their parts said;
   *  every known name opens their dossier (data-act="dossier": the host's own door). A soul in
   *  question keeps his marks; without the acts drawn, also its orders and the charge. */
  private peopleHtml(caseId: string, f: CaseFile, sus: (CaseFile['suspects'][number] & { known?: boolean })[],
    head: (i: string, t: string) => string): string {
    const people = (f.people ?? []).filter((p) => p && p.cid);
    if (!people.length) {
      return `<section class="mw-sec">${head('known', 'People in it')}` +
        '<div class="lw-quiet">No one is named in it yet. Question those who might know, or send someone to inquire.</div></section>';
    }
    const afoot = new Set((f.leads ?? []).flatMap((l) => (l.kind !== 'ask' && l.target_cid ? [`${l.kind}|${l.target_cid}`] : [])));
    const marks = (f.board ?? NO_BOARD).marks ?? {};
    let html = `<section class="mw-sec">${head('known', 'People in it')}<div class="pmw-souls">`;
    for (const p of people) {
      const s = sus.find((x) => x.cid === p.cid);
      const name = esc(cap(p.name || 'someone'));
      const roles = (p.roles ?? []).map((r) => ROLE_WORDS[r] ?? '').filter(Boolean).join(' · ');
      html += `<div class="mw-stake mw-voter pmw-item cf-person">${faceSlot(faceCid(p.cid, p.known), p.name, 'sm')}<div class="mw-sn">` +
        (p.known ? `<button type="button" class="dw-pfname cf-name" data-act="dossier" data-cid="${esc(p.cid)}" title="Open their dossier">${name}</button>`
          : `<span class="mw-sname">${name}</span>`) +
        (roles ? `<span class="mw-swhy">${esc(roles)}</span>` : '');
      if (s) {
        const mk = marks[s.cid] ?? '';
        html += `<span class="mw-swhy">${esc(MARK_WORDS[mk] ?? 'You have not judged them')}</span>` +
          `<span class="pmw-marks">${this.markBtn('mark', s.cid, 's', 'Suspect', mk)}` +
          `${this.markBtn('mark', s.cid, 'g', 'Guilty', mk, ' pmw-d')}${this.markBtn('mark', s.cid, 'c', 'Cleared', mk)}</span>`;
        if (!this.acts) {
          html += (ORDER_OPEN.has(f.case?.state ?? '') ? this.ordersHtml(caseId, s.cid, afoot, f) : '') +
            (f.proof && f.case?.state === 'inquiry' ? this.chargeHtml(caseId, s, f) : '');
        }
      }
      html += '</div></div>';
    }
    return `${html}</div></section>`;
  }

  /** WHAT YOU CAN DO (crime-flow D3; the user: "What does it actually do?"): each act a button
   *  with one plain line of what it does, in the order he meets them; a chooser opens under its
   *  act. Every order says before the click how it travels to an officer not in the room. */
  private actsHtml(caseId: string, f: CaseFile, sus: (CaseFile['suspects'][number] & { known?: boolean })[],
    head: (i: string, t: string) => string): string {
    if (!this.acts || this.settled) return '';
    if (this.onCourse) return this.tableActsHtml(caseId, head);
    const st = f.case?.state ?? '';
    const open = ORDER_OPEN.has(st);
    if (open) this.loadInvs(caseId);
    const invs = this.invs.get(caseId) ?? [];
    const busy = this.doing ? ' disabled' : '';
    const ride = (kind: string): string => {
      const m = orderOf(f.ridings ?? [], [kind]);
      return m ? ridingWords(m.to_name, m.kind) : '';
    };
    const said = (key: string): string => {
      const s = this.said.get(key);
      return s ? `<span class="srch-osaid"><span class="srch-oln${s.ok ? '' : ' srch-no'}">${esc(s.text)}</span></span>` : '';
    };
    const act = (a: string, v: string, label: string, hint: string, x: { dis?: string; title?: string; on?: boolean; armed?: boolean } = {}): string =>
      `<div class="cf-act"><button type="button" class="tp-chip${x.on ? ' active' : ''}${x.armed ? ' armed' : ''}" data-act="${a}" data-v="${esc(v)}"` +
      `${x.dis !== undefined ? ' disabled' : busy}${x.title || x.dis ? ` title="${esc(x.title || x.dis || '')}"` : ''}>${esc(label)}</button>` +
      `<span class="pmw-hint">${esc(x.dis || hint)}</span></div>`;
    let h = '';
    // 1. Question someone: the people he knows in it
    const askable = (f.people ?? []).filter((p) => p && p.cid && p.known);
    h += act('cf-pick', 'question', 'Question someone…', 'Speak with someone in it: face to face if they are here, or find or send for them.',
      { on: this.pick === 'question', ...(askable.length ? {} : { dis: 'No one you know is named in it yet.' }) });
    if (this.pick === 'question') h += this.chooserHtml(askable, 'question') + this.aimHtml(caseId, f, 'question');
    // 2. Send someone to inquire (an open inquiry only; the accused is never offered: the server bars him)
    if (st === 'inquiry') {
      const r = ride('inquire');
      const on = invs.filter((i) => i.on_it).map((i) => cap(i.name));
      h += act('cf-pick', 'inquire', 'Send someone to inquire…',
        on.length ? `${on.join(' and ')} ${on.length === 1 ? 'is' : 'are'} looking into it already; you may send another.`
          : 'An officer goes to ask about, follow the trail and report to you. You choose whom.',
        { on: this.pick === 'inquire', ...(r ? { dis: r } : {}) });
      if (this.pick === 'inquire' && !r) {
        const can = invs.filter((i) => !i.on_it);
        h += !this.invs.get(caseId) ? '<p class="pmw-hint">Reading who may be sent…</p>'
          : can.length ?'<span class="tp-chips mw-choices cf-choose">' + can.map((i) =>
            `<button type="button" class="tp-chip" data-act="cf-inquire" data-key="${esc(i.cid)}"${busy}` +
            `${reachWords(i) ? ` title="${esc(reachWords(i))}"` : ''}>${esc(cap(i.name))}${i.seat ? ` <i>(${esc(i.seat)})</i>` : ''}` +
            `${i.reach === 'keep' ? ' <i>· by your page</i>' : i.reach === 'away' ? ' <i>· by letter</i>' : ''}</button>`).join('') + '</span>'
            : '<p class="pmw-hint">You have no officer free to send.</p>';
      }
      h += said(`inq|${caseId}`);
    }
    // 3. Order an audit (a money crime from his own treasury): the whole rolls, said so
    // FR8a C6: `reach` (how the order goes, said before the click) and `riding` (an audit order on the road)
    const au = f.audit as (NonNullable<CaseFile['audit']> & { reach?: string; riding?: string }) | null | undefined;
    if (au && open) {
      const who = cap(au.auditor_name || 'Your chancellor');
      const travel = au.reach === 'keep' ? ` ${who} is not with you: your page carries the order to them.`
        : au.reach === 'away' ? ` ${who} is not with you: the order goes by sealed letter.` : '';
      h += au.due_day
        ? act('cf-audit', '', 'Order an audit', '', { dis: `The rolls are being gone over already; done by ${dateText(au.due_day)}.` })
        : au.riding
          ? act('cf-audit', '', 'Order an audit', '', { dis: ridingWords(au.riding, 'audit') })
          : act('cf-audit', '', 'Order an audit',
            `${who} goes over all the accounts of that treasury for seven days, not this matter alone, and reports what is found.${travel}`,
            au.auditor_cid ? {} : { dis: 'You have no chancellor or clerk of the rolls to go over them.' });
      h += said(`aud|${caseId}`);
    }
    // 4. Search, watch or read letters: a soul in question chosen, its three orders (with the
    //    travel line of the officers who carry them)
    if (open) {
      const travel = ['spymaster', 'marshal'].map((s) => reachWords(invs.find((i) => i.seat === s))).filter(Boolean).join(' ');
      h += act('cf-pick', 'orders', 'Search, watch or read letters…',
        `Your marshal or spymaster searches a chamber, keeps a watch on someone, or has their letters copied to you.${travel ? ` ${travel}` : ''}`,
        { on: this.pick === 'orders', ...(sus.length ? {} : { dis: 'No one is in question yet.' }) });
      if (this.pick === 'orders') h += this.chooserHtml(sus, 'orders') + this.aimHtml(caseId, f, 'orders');
    }
    if (st === 'inquiry') {
      // 5. Put it to the council: its card in Before You, where the council's motion is chosen
      if (this.onMatter) {
        h += act('cf-council', '', 'Put it to the council…', 'Opens its card in Before You, where you choose what your council weighs at its next sitting.');
      }
      // 6. Straight to the moot (skip the council): a charge laid on a soul in question
      if (f.proof) {
        h += act('cf-pick', 'moot', 'Straight to the moot (skip the council)…', 'Charge someone in it: they answer at your moot, without the council’s word.',
          { on: this.pick === 'moot', ...(sus.length ? {} : { dis: 'No one is named in it yet to charge.' }) });
        if (this.pick === 'moot') h += `<div class="cf-choose">${sus.map((s) => this.chargeHtml(caseId, s, f)).join('')}</div>`;
      }
    }
    // 7. Close it (no fault) / Withdraw the charge
    const closable = st === 'inquiry' && (f.can_withdraw || (f.choices ?? []).some((c) => c.id === 'close_inquiry'));
    if (closable || (f.can_withdraw && (st === 'accused' || st === 'bound_over'))) {
      const r = ride('withdraw');
      const armed = this.chargeArm === `close|${caseId}`;
      const label = st === 'inquiry' ? 'Close it (no fault)' : 'Withdraw the charge';
      h += act('cf-close', '', armed ? `Again to ${label.toLowerCase().replace(' (no fault)', '')}` : label,
        st !== 'inquiry' ? 'Take back the charge you laid, before it is heard.'
          : `The inquiry ends with no one blamed; the deed stays in your book.${f.can_withdraw ? ' You may open a case on it again.' : ''}`,
        { armed, ...(r ? { dis: r } : {}) });
      h += said(`close|${caseId}`);
    }
    return `<section class="mw-sec cf-acts" data-cf="${esc(caseId)}">${head('moot', 'What you can do')}${h}</section>`;
  }

  /** WHAT YOU CAN DO, AT THE TABLE (crime-flow E4): the page's own verbs, each the COURSE the
   *  council may take - pressed, the strip's chooser below opens at it, where he picks whom and
   *  puts it to a vote or decides it by his word. Only the courses the table has open now. */
  private tableActsHtml(caseId: string, head: (i: string, t: string) => string): string {
    const on = new Set(this.tableCourses);
    let h = '';
    for (const [k, label, hint] of TABLE_COURSES) {
      if (!on.has(k)) continue;
      h += `<div class="cf-act"><button type="button" class="tp-chip" data-act="cf-course" data-v="${esc(k)}">${esc(label)}</button>` +
        `<span class="pmw-hint">${esc(hint)}</span></div>`;
    }
    h = h ? '<p class="pmw-hint cf-table-note">Here your council decides: each puts the course to the table below, ' +
      'to a vote or by your own word.</p>' + h
      : `<div class="lw-quiet">${esc(this.tableWhy || 'Nothing on this case can be put to the table just now.')}</div>`;
    return `<section class="mw-sec cf-acts" data-cf="${esc(caseId)}">${head('moot', 'What you can do')}${h}</section>`;
  }

  /** A chooser's souls as chips; the one chosen lit. */
  private chooserHtml(souls: { cid: string; name: string; known?: boolean }[], pick: string): string {
    return '<span class="tp-chips mw-choices cf-choose">' + souls.map((p) =>
      `<button type="button" class="tp-chip${this.aim === p.cid ? ' active' : ''}" data-act="cf-aim" data-v="${pick}" data-key="${esc(p.cid)}">` +
      `${esc(cap(p.name || 'someone'))}</button>`).join('') + '</span>';
  }

  /** The soul chosen: to question (here: speak now; elsewhere: where he believes them to be, and
   *  "Show me where" in this building or "Send for them" beyond it - a summons, never a teleport),
   *  or the three orders on them. */
  private aimHtml(caseId: string, f: CaseFile, pick: string): string {
    const cid = this.aim;
    const p = (f.people ?? []).find((x) => x.cid === cid);
    if (!cid || !p) return '';
    const name = cap(p.name || 'them');
    if (pick === 'orders') {
      const afoot = new Set((f.leads ?? []).flatMap((l) => (l.kind !== 'ask' && l.target_cid ? [`${l.kind}|${l.target_cid}`] : [])));
      return `<div class="cf-aim">${this.ordersHtml(caseId, cid, afoot, f)}</div>`;
    }
    let h = '';
    // FR3 (Neon N3): any soul of the talk, not only the one the To chip names
    if (cid === this.talkCid || talkOrders.live?.inTalkWith(cid)) {
      h = `<p class="pmw-hint">${esc(`You are speaking with ${name} now: ask in the talk, under “Ask about a matter…”.`)}</p>`;
    } else if (present.has(cid) && window.__sovereignTalkHere) {
      h = `<button type="button" class="tp-chip dw-pri" data-act="cf-talk" data-key="${esc(cid)}">${esc(`Speak with ${name} now`)}</button>` +
        `<span class="pmw-hint">${esc(`${name} is here with you.`)}</span>`;
    } else {
      this.loadWhere(cid);
      this.loadFort();
      const w = this.where.get(cid);
      // in this very building: frame the room (his body does not move; he walks there himself)
      const here = !!w?.room && !!w.interior && w.interior === herePlace('interior');
      // (P3.10) ...or out in the street he stands on: shown there too (never a summons' within-walls)
      const show = here || (!!w?.nav && !!herePlace('settlement') && isHere(w.nav));
      // FR3 (Carbon C9): within his own walls no summons is served (the court bids him go to
      // them) - his page fetches them on foot instead; beyond them, the sealed summons
      const within = here || !!this.fort?.has(cid);
      h = `<p class="pmw-hint">${esc(w === undefined ? `Finding where ${name} may be…` : w ? w.text : `You cannot say where ${name} is.`)}</p>`;
      const dis = this.doing || this.fort === null ? ' disabled' : '';
      h += '<span class="tp-chips">' + (show ? `<button type="button" class="tp-chip" data-act="cf-show" data-key="${esc(cid)}">Show me where</button>` : '') +
        (within ? `<button type="button" class="tp-chip" data-act="cf-fetch" data-key="${esc(cid)}"${dis}>${esc(`Send your page for ${name}`)}</button>`
          : `<button type="button" class="tp-chip" data-act="cf-summon" data-key="${esc(cid)}"${dis}>${esc(`Send for ${name}`)}</button>`) + '</span>' +
        `<span class="pmw-hint">${here ? 'Go to them, or your page fetches them to you on foot.'
          : within ? 'Your page seeks them within your walls and brings them to you on foot.'
          : 'A sealed summons bids them come and answer within five days.'}</span>`;
    }
    const s = this.said.get(`sum|${caseId}|${cid}`) ?? this.said.get(`talk|${cid}`);
    if (s) h += `<span class="srch-osaid"><span class="srch-oln${s.ok ? '' : ' srch-no'}">${esc(s.text)}</span></span>`;
    return `<div class="cf-aim">${h}</div>`;
  }

  /** One card of the file: the claim worded (caseLines), whose it is, the
   *  day; then HIS marks (C5d) - believe / disbelieve, his ties to other
   *  cards, and, with its witness addressed in the talk, press / put to. */
  private itemHtml(caseId: string, it: CaseFileItem, board: CaseBoard, lines: Map<string, string>): string {
    const line = caseItemLine(it);
    if (!line) return '';
    const finding = it.kind === 'finding';
    const k = it.key ?? '';
    // testimony an officer heard comes as his report, not as words the lord heard himself (C7b)
    const heardBy = !finding && it.told_by_name ? `Testimony, as ${it.told_by_name} reports it` : '';
    const src = [finding ? 'An inquiry’s report' : (heardBy || 'Testimony'), dateText(it.day)].filter(Boolean).join(' · ');
    // his own judgement of the witness, in his name, as he reported it (never the game's verdict)
    const ob = heardBy ? (OFFICER_BELIEF[it.officer_belief ?? ''] ?? '') : '';
    let h = `<div class="mw-stake mw-voter pmw-item pmw-card${k && this.linkFrom === k ? ' pmw-from' : ''}">` +
      faceSlot(faceCid(it.by, (it as CaseFileItem & { by_known?: boolean }).by_known), it.by_name, 'sm') +
      `<div class="mw-sn"><span class="pmw-line">${esc(line)}</span><span class="mw-swhy">${esc(src)}</span>` +
      (ob ? `<span class="mw-swhy pmw-ob">${esc(`${it.told_by_name} ${ob}`)}</span>` : '');
    if (!k) return `${h}</div></div>`; // an older server keys no card: no board for it
    if (this.settled) return `${h}</div></div>`; // FR8a C3: a settled file is read-only
    const tag = board.tags?.[k] ?? '';
    h += `<span class="pmw-marks">${this.markBtn('tag', k, 'b', 'I believe it', tag)}` +
      this.markBtn('tag', k, 'd', 'I don’t believe it', tag, ' pmw-d');
    if (!this.linkFrom || this.linkFrom === k) {
      h += `<button type="button" class="pmw-mark${this.linkFrom === k ? ' on' : ''}" data-act="link-from" data-key="${esc(k)}"` +
        ' title="Tie this line to another: one contradicts or supports the other">Link…</button>';
    } else {
      h += `<button type="button" class="pmw-mark pmw-d" data-act="link" data-key="${esc(k)}" data-rel="c">Contradicts it</button>` +
        `<button type="button" class="pmw-mark" data-act="link" data-key="${esc(k)}" data-rel="s">Supports it</button>`;
    }
    h += '</span>';
    // His ties, each with the other card's line, shortened, and a way to untie
    // - a tie to a card gone from the file too (the server takes that unlink).
    const ties = (board.links ?? []).filter(([a, b]) => (a === k || b === k) && a !== b);
    if (ties.length) {
      h += '<span class="pmw-ties">';
      for (const [a, b, rel] of ties) {
        const other = lines.get(a === k ? b : a) ?? 'a line no longer in the file';
        h += `<span class="pmw-tie${rel === 'c' ? ' pmw-tie-c' : ''}" title="${esc(other)}">` +
          `<b>${rel === 'c' ? 'contradicts' : 'supports'}</b><span>${esc(clipLine(other, 60))}</span>` +
          `<button type="button" class="pmw-untie" data-act="unlink" data-a="${esc(a)}" data-b="${esc(b)}"` +
          ' title="Untie them" aria-label="Untie them">×</button></span>';
      }
      h += '</span>';
    }
    // In the talk with the one who said it: press them, or put a tied line.
    if (!finding && it.by && it.by === this.talkCid) {
      const contra = ties.filter((t) => t[2] === 'c').map(([a, b]) => (a === k ? b : a)).filter((o) => lines.has(o));
      const onPress = this.armedCase === `press_testimony|${caseId}|${k}|`;
      const onPut = this.armedCase.startsWith(`confront_testimony|${caseId}|${k}|`);
      h += '<span class="tp-chips pmw-press">' +
        `<button type="button" class="tp-chip${onPress ? ' pmw-on' : ''}" data-act="press" data-key="${esc(k)}">Press them on this</button>` +
        (contra.length ? `<button type="button" class="tp-chip${onPut ? ' pmw-on' : ''}${this.putFrom === k ? ' active' : ''}"` +
          ` data-act="put-open" data-key="${esc(k)}">Put to them…</button>` : '') + '</span>';
      if (this.putFrom === k && contra.length) {
        h += '<span class="tp-chips mw-choices pmw-put">';
        for (const o of contra) {
          const on = this.armedCase === `confront_testimony|${caseId}|${k}|${o}`;
          h += `<button type="button" class="tp-chip${on ? ' pmw-on' : ''}" data-act="put" data-key="${esc(k)}" data-ev="${esc(o)}"` +
            ` title="${esc(lines.get(o) ?? '')}">${esc(clipLine(lines.get(o) ?? '', 60))}</button>`;
        }
        h += '<button type="button" class="tp-chip mw-cancel" data-act="put-close">Not this</button></span>';
      }
    }
    return `${h}</div></div>`;
  }

  /** One of his quiet toggles (a card's tag, a soul's mark): on when his. */
  private markBtn(act: string, key: string, v: string, label: string, cur: string, cls = ''): string {
    return `<button type="button" class="pmw-mark${cls}${cur === v ? ' on' : ''}" data-act="${act}"` +
      ` data-key="${esc(key)}" data-v="${v}" aria-pressed="${cur === v ? 'true' : 'false'}"` +
      `${this.settled ? ' disabled' : ''}>${esc(label)}</button>`; // FR8a C3: settled = read-only
  }

  /** A soul's three orders (C6b): given or refused, the act is shut and its
   *  line shown; one already afoot on them (`afoot`: `kind|cid`, from the
   *  file's leads - an earlier open's order too) is shut as under way.
   *  ORDERS TRAVEL: the file's `ridings` / `orders_failed` against this soul
   *  (any open, any window): riding, shut and saying so; failed, the reason
   *  said and the act offered again. This open's own answers stand in when
   *  an older server sends neither. */
  private ordersHtml(caseId: string, cid: string, afoot: Set<string>, f: CaseFile): string {
    let h = '<span class="pmw-marks srch-orders">';
    let said = '';
    for (const [k, label, short] of ORDERS) {
      const key = `${k}|${caseId}|${cid}`;
      const ride = orderOf(f.ridings ?? [], [k], cid);
      const miss = orderOf(f.orders_failed ?? [], [k], cid);
      const o = ride ? { ok: true, text: ridingWords(ride.to_name, ride.kind) } : this.orders.get(key)
        ?? (!afoot.has(`${k}|${cid}`) && miss ? { ok: false, text: failedWords(miss.kind, miss.reason ?? ''), again: true } : undefined);
      if (o && 'again' in o) {
        // did not land: said in the rubric, the act open to be given again
        h += `<button type="button" class="pmw-mark srch-order" data-act="order" data-kind="${k}" data-key="${esc(cid)}"` +
          `${this.ordering ? ' disabled' : ''} title="${esc(o.text)}">${esc(this.ordering === key ? `${label}…` : label)}</button>`;
        said += `<span class="srch-oln srch-no"><b>${esc(short)}</b>${esc(o.text)}</span>`;
        continue;
      }
      const run = !o && afoot.has(`${k}|${cid}`);
      h += `<button type="button" class="pmw-mark srch-order${o ? (o.ok ? ' on' : ' srch-no') : run ? ' on' : ''}" data-act="order"` +
        ` data-kind="${k}" data-key="${esc(cid)}"${o || run || this.ordering ? ' disabled' : ''}` +
        `${o && (!o.ok || ride) ? ` title="${esc(o.text)}"` : run ? ' title="Already under way"' : ''}>` +
        `${esc(this.ordering === key ? `${label}…` : label)}</button>`;
      if (o) said += `<span class="srch-oln${o.ok ? '' : ' srch-no'}"><b>${esc(short)}</b>${esc(o.text)}</span>`;
      else if (run) said += `<span class="srch-oln"><b>${esc(short)}</b>Already under way.</span>`;
    }
    return `${h}</span>${said ? `<span class="srch-osaid">${said}</span>` : ''}`;
  }

  /** CHARGE THEM WITH IT (deeds book P6), on an inquiry only (no one is
   *  charged yet, so no "already charged" state), and only once the file
   *  says what he holds (`proof`): the first press shows that and arms; the
   *  second charges. A refusal says why on the soul's row. */
  private chargeHtml(caseId: string, s: { cid: string; name: string }, f: CaseFile): string {
    const key = `${caseId}|${s.cid}`;
    const name = cap(s.name || 'them');
    const said = this.charged.get(key);
    const armed = this.chargeArm === key;
    // ORDERS TRAVEL: a charge riding on the case - the file's own `ridings` (any window, any
    // open), else the deed page's word for it
    const ch = orderOf(f.ridings ?? [], ['charge', 'accuse']);
    const ride = ch ? ridingWords(ch.to_name, ch.kind) : this.rideCharge;
    const shut = !!this.charging || !!said?.ok || !!ride;
    let h = '<span class="pmw-marks pmw-charge">' +
      `<button type="button" class="pmw-mark srch-order${armed ? ' armed' : ''}" data-act="charge" data-key="${esc(s.cid)}"` +
      `${shut ? ' disabled' : ''}${ride && !said ? ` title="${esc(ride)}"` : ''}>` +
      `${esc(this.charging === key ? `Charging ${name}…` : armed ? `Again to charge ${name}` : `Charge ${name} with it…`)}</button></span>`;
    const p = f.proof;
    if (armed && p) {
      h += `<span class="srch-osaid"><span class="srch-oln">${esc(`You hold: ${proofWords(p)}.`)}</span></span>`;
    } else if (said) {
      h += `<span class="srch-osaid"><span class="srch-oln${said.ok ? '' : ' srch-no'}">${esc(said.text)}</span></span>`;
    }
    return h;
  }

  private async charge(caseId: string, cid: string): Promise<void> {
    const api = this.host.api();
    const key = `${caseId}|${cid}`;
    if (!api || this.charging) return;
    const mine = this.host.seq();
    this.charging = key;
    this.host.paint();
    let res: { ok: boolean; text: string };
    let r: unknown = null;
    try {
      r = await api.caseCharge(caseId, cid);
      // (Neon N4: by his page it is on its way, not laid yet - the page's own line)
      // (a noble's case: bound over to the shire, its quarter day named)
      const laid = (r as { line?: unknown } | null)?.line;
      res = { ok: true, text: sentence(pageLine(r)) || (typeof laid === 'string' && laid ? laid : 'The charge is laid.') };
    } catch (err) {
      res = { ok: false, text: sentence(refusalOf(err, 'the charge cannot be laid')) };
    }
    // an older open's answer frees only its own flag, never a newer charge's
    if (this.charging === key) this.charging = '';
    // ORDERS TRAVEL: nothing is laid yet - the note to his officer; sealed, the row says it rides
    if (this.byLetter(r, mine, (to) => {
      this.charged.set(key, { ok: true, text: ridingWords(to, 'charge') });
      void this.loadFile(caseId, true);
      this.onCharged(caseId);
    })) return;
    if (mine !== this.host.seq()) return;
    this.charged.set(key, res);
    this.host.paint();
    if (res.ok) {
      void this.loadFile(caseId, true);
      this.onCharged(caseId);
    }
  }

  /** Give one order; the answer's line, or the refusal, stays on the soul's row. */
  private async order(caseId: string, kind: OrderKind, cid: string): Promise<void> {
    const api = this.host.api();
    const key = `${kind}|${caseId}|${cid}`;
    if (!api || this.ordering || this.orders.has(key)) return;
    const mine = this.host.seq();
    this.ordering = key;
    this.host.paint();
    let res: { ok: boolean; text: string };
    let r: CaseOrder | OrderByLetter | null = null;
    try {
      if (kind === 'search') {
        // The marshal when the seat is held, else the spymaster (the server holds the right).
        const inv = (await api.caseInvestigators(caseId)).investigators ?? [];
        // never the officer whose own chamber it is (a search of the marshal goes to the spymaster)
        const can = inv.filter((i) => i.cid !== cid);
        const off = (can.find((i) => i.seat === 'marshal') ?? can.find((i) => i.seat === 'spymaster'))?.cid ?? '';
        if (!off) throw Object.assign(new Error('no searcher'), { detail: 'You have no marshal or spymaster to send.' });
        r = await api.searchOrder(off, cid, caseId);
      } else {
        r = await api.caseSoulOrder(kind, cid, caseId);
      }
      res = { ok: true, text: sentence((isOrderByLetter(r) ? '' : r.line) || 'It is set going') };
    } catch (err) {
      res = { ok: false, text: sentence(refusalOf(err, 'it cannot be done')) };
    }
    if (this.ordering === key) this.ordering = ''; // never a newer order's flag
    // ORDERS TRAVEL: given by letter - nothing set going yet; sealed, the act is shut and says it rides
    // (the file read again: its `ridings` carry the order from now on, in every window)
    if (this.byLetter(r, mine, (to) => {
      this.orders.set(key, { ok: true, text: ridingWords(to, kind) });
      void this.loadFile(caseId, true);
      this.onOrdered(caseId);
    })) return;
    if (mine !== this.host.seq()) return;
    this.orders.set(key, res);
    this.host.paint();
    if (res.ok) void this.loadFile(caseId, true); // a search afoot shows among the leads
  }

  /** ORDERS TRAVEL (orderByLetter.ts): `r` is an order to seal in a letter to its
   *  officer - the composer opens (this open only) and the page is drawn as it
   *  was; `sealed` runs, in this open, once the letter is sealed. False otherwise. */
  private byLetter(r: unknown, mine: number, sealed: (toName: string) => void): boolean {
    if (!isOrderByLetter(r)) return false;
    if (mine !== this.host.seq()) return true; // closed meanwhile: nothing opens over another page
    const to = r.letter_to.name;
    orderByLetter(r, () => {
      if (mine !== this.host.seq()) return;
      sealed(to);
      this.host.paint();
    });
    this.host.paint();
    return true;
  }

  /** ARM a press or a put-to (cases C5d), read against the file NOW: the
   *  card must still be a testimony by the soul addressed, and a put-to's
   *  card one he tied to it as contradicting. */
  private armCase(sc: ShownCase | null, key: string, evidence: string): void {
    const it = key ? sc?.f.items?.find((x) => x.key === key) : undefined;
    if (!sc || !it || it.kind !== 'testimony' || !it.by || it.by !== this.talkCid) {
      this.host.paint();
      return;
    }
    const line = caseItemLine(it);
    // Aimed at the soul whose testimony it is (C5d review): the server hands
    // that soul the floor, and the panel sets the chip down if they go.
    let t: ComposedToken = {
      verb: 'press_testimony', case_id: sc.caseId, item_key: key, target_cid: it.by,
      label: `Press › ${clipLine(line, 44)}`, hint: line,
    };
    if (evidence) {
      const tied = (sc.f.board?.links ?? []).some(([a, b, rel]) => rel === 'c'
        && ((a === key && b === evidence) || (a === evidence && b === key)));
      const ev = sc.f.items?.find((x) => x.key === evidence);
      if (!tied || !ev) {
        this.host.paint();
        return;
      }
      const evLine = caseItemLine(ev);
      t = {
        verb: 'confront_testimony', case_id: sc.caseId, item_key: key, evidence_key: evidence,
        target_cid: it.by, label: `Put to › ${clipLine(evLine, 44)}`, hint: `Against “${line}”: ${evLine}`,
      };
    }
    this.putFrom = '';
    this.onArm(t);
    this.host.paint();
  }

  /** The board's acts (`sc` the case on the page now, its file as read).
   *  True when the act was the board's. */
  act(d: DOMStringMap, sc: ShownCase | null): boolean {
    if (d.act?.startsWith('cf-')) return this.pageAct(d, sc);
    if (d.act === 'charge') { // deeds book P6: two steps, the proof shown between
      const cid = d.key ?? '';
      if (!sc || !cid || this.charging) return true;
      const key = `${sc.caseId}|${cid}`;
      if (this.chargeArm !== key) {
        this.armCharge(key);
        this.host.paint();
      } else {
        this.chargeArm = '';
        void this.charge(sc.caseId, cid);
      }
      return true;
    }
    // Any other press disarms a charge: the page is repainted, never left looking armed.
    if (this.chargeArm) {
      this.chargeArm = '';
      this.host.paint();
    }
    if (d.act === 'give-case') { // WP-JUSTICE: this one case to a stand-in ('' takes it back)
      if (sc && !this.judging) void this.giveCase(sc.caseId, d.key ?? '');
      return true;
    }
    if (d.act === 'order') { // a soul's order (C6b)
      const k = ORDERS.find(([x]) => x === d.kind)?.[0];
      const afoot = (sc?.f.leads ?? []).some((l) => l.kind !== 'ask' && l.kind === k && !!d.key && l.target_cid === d.key);
      if (sc && k && d.key && !afoot) void this.order(sc.caseId, k, d.key);
      return true;
    }
    switch (d.act) {
      // ---- the case board (C5d): his marks, written at once ----
      case 'tag':
      case 'mark': {
        const k = d.key ?? '';
        if (!sc || !k) return true;
        const b = sc.f.board ?? NO_BOARD;
        const cur = d.act === 'tag' ? b.tags?.[k] ?? '' : b.marks?.[k] ?? '';
        const v = cur === d.v ? '' : d.v ?? ''; // his mark again takes it off
        if (d.act === 'tag') {
          if (v === 'b' || v === 'd' || v === '') void this.boardOp(sc.caseId, { op: 'tag', key: k, value: v });
        } else if (v === 's' || v === 'g' || v === 'c' || v === '') {
          void this.boardOp(sc.caseId, { op: 'mark', cid: k, value: v });
        }
        return true;
      }
      case 'link-from':
        this.linkFrom = this.linkFrom === d.key ? '' : d.key ?? '';
        this.putFrom = '';
        this.host.paint();
        return true;
      case 'link-cancel':
        this.linkFrom = '';
        this.host.paint();
        return true;
      case 'link': {
        const a = this.linkFrom;
        const b = d.key ?? '';
        this.linkFrom = '';
        if (sc && a && b && a !== b && (d.rel === 'c' || d.rel === 's')) {
          void this.boardOp(sc.caseId, { op: 'link', a, b, rel: d.rel });
        }
        this.host.paint();
        return true;
      }
      case 'unlink':
        if (sc && d.a && d.b) void this.boardOp(sc.caseId, { op: 'unlink', a: d.a, b: d.b });
        return true;
      case 'press':
        this.armCase(sc, d.key ?? '', '');
        return true;
      case 'put-open':
        this.putFrom = this.putFrom === d.key ? '' : d.key ?? '';
        this.linkFrom = '';
        this.host.paint();
        return true;
      case 'put-close':
        this.putFrom = '';
        this.host.paint();
        return true;
      case 'put':
        if (d.ev) this.armCase(sc, d.key ?? '', d.ev);
        return true;
    }
    return false;
  }
}
