import type { CaseTopic, ComposedToken, CouncilTranscriptLine, MootPastCase, MootRising, MootState, RosterMember } from '../net/BackendAPI';
import { FolioWindow, cap, dateText, esc, faceSlot, hydrateFaces, ico, sentence, type InfoCard } from './folioWindow';
import { BOARD_INFO, CaseFileView, caseHead, escInHand, type ShownCase } from './caseFileView';
import { clipLine } from './caseLines';

/**
 * THE MOOT HEARING (cases C5i, plan §10n Client) - the council chamber's
 * pattern (CouncilChamberWindow.ts, §10l) for the lord's court.
 *
 * When a hearing goes live - he judges it, or he walked in to watch his
 * Justice judge it (DialoguePanel.setCourt feeds every state) - this opens
 * over the play area on the parley's far side, nearly the whole screen; the
 * parley column beside it stays the PEN (he types and sends there; the window
 * lets its keys by). Down the left (.mhw-cast): THE CLAIM (the charge, who brings it
 * against whom, how grave, how far the hearing has come) and THOSE BEFORE THE
 * COURT, the souls in the hall in the court's own order (the presiding
 * Justice, the chair, the accuser, the accused, the witnesses as they are
 * heard), each with a face, the part they play, how often they have spoken,
 * who has the floor and an oath that broke; the soul addressed shows what he
 * may ASK them of the matter (the case's topics, GET /api/cases/{id}/topics),
 * each arming the same ask_matter chip over the pen as the drawer's "Ask about
 * a matter…". On the right: THE CASE FILE (caseFileView.ts, as the Matters
 * window and the chamber show it) WITH press and put-to - a hearing is a
 * questioning; under it THE COURT STRIP, the parley's own .dlg-court lent
 * while the window stands up (onUp / stepsHost): the judge's "The court
 * proceeds", dooms and Adjourn, or an onlooker's "Go on" and "Leave the
 * hall"; beside it PAST CASES (batch-1129b, user 11-29: the transcript went -
 * the parley holds the talk): what THIS court has settled, newest first, from
 * GET /api/moot/past, each row opening its deed in the deeds book only when
 * the lord holds one he may open (the server gates it). The talk is still
 * read back (/api/moot/transcript) and followed (hear): the bar's "Spoke" and
 * "Has the floor" are counted from it.
 *
 * FOLDED, NOT CLOSED: the — (and Escape) folds it to a slim strip at the top
 * of the hall ("The moot sits — <case> · Open") and the hearing goes on; it
 * closes only when the court rises (rise). Mounted under #ui (the UI zoom),
 * every length in #ui's own px (folio.css .mhw-panel).
 *
 * THE COURT HAS RISEN (deeds book P4): a rising that spoke dooms (the server's
 * `dooms`, handed over by willRise just before setCourt(null)) does not close
 * the window: it turns to a result page - each doom as the server words it,
 * who was in the hall, and Close. Closing it is the old close.
 */

/** The names the result page lists before "and N more". */
const PRESENT_SHOWN = 12;

/** The lines kept here (the sitting's whole talk is the server's). */
const KEEP = 400;
/** A line heard while the read-back is in flight that its tail already holds is that line. */
const TAIL = 40;
const norm = (s: string): string => (s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

/** The part a soul plays at the bar - its place in the court's order
 *  (main._moot_call_case queues the presiding Justice, the chair, the
 *  accuser, the accused, the witnesses) and its words. '' = called to this
 *  sitting, not yet heard on the matter before the court. */
const PARTS: Record<string, [number, string]> = {
  judge: [0, 'Presides'], chair: [1, 'In the chair'], accuser: [2, 'Brings the charge'],
  intercessor: [2, 'Intercedes'], accused: [3, 'Stands accused'], witness: [4, 'Witness'], '': [5, 'Called to this sitting'],
};
const partOf = (p: string): [number, string] => PARTS[p] ?? PARTS[''];

/** An oath that broke before the court: justice_engine.waver_at_hearing's
 *  court word is the one moot line that speaks of an oath, and the soul who
 *  faltered is the first it names. */
const OATH = /\boath\b/i;

const BAR_INFO: InfoCard = {
  title: 'Before the court',
  what: 'Those in the hall at this hearing, and what you can tell of each of them.',
  how: [
    'The court calls the one who presides, the chair, the one who brings the charge, the accused, then the witnesses.',
    'Spoke: how often they have spoken at this sitting.',
    'Oath broken: they faltered on what they had sworn, before the court.',
    'Click a soul to address your next words to them; you may then ask them of the matter.',
  ],
};

interface BarRow { cid: string; name: string; part: string }

/** A matter with no soul left to answer it (DeedsPanel's own words). */
const MOOT_WORDS = 'Moot — no soul stands to answer it.';

const PAST_INFO: InfoCard = {
  title: 'Past cases',
  what: 'The matters this court has settled, newest first, as you know them: the charge and the doom given.',
  how: [
    'Only cases word of which has reached you are listed.',
    'A case you hold a deed on opens it in your book of deeds.',
    'Matters held over to a later sitting are not settled: they wait on the docket.',
  ],
};

type DeedsDoor = Window & { __sovereignOpenDeeds?: (about?: string, deedId?: string) => void };

export class MootHearingWindow extends FolioWindow {
  /** Arm an asking chip over the pen (a topic question, a press, a put-to). */
  onArm: (t: ComposedToken) => void = () => undefined;
  /** A soul clicked: the next line goes to them (the To chip). */
  onAddress: (cid: string) => void = () => undefined;
  /** crime-flow E6: a name in the case file's People list: that soul's dossier, over the hearing
   *  (UIOverlay's book door, as the council chamber's seats have it). */
  onDossier: (cid: string) => void = () => undefined;
  /** The window stood up (true) or folded / rose (false): the panel moves
   *  its court strip and its cast rail. */
  onUp: (up: boolean) => void = () => undefined;
  /** "Open" on the folded strip: the talk comes back first if set aside. */
  onWant: () => void = () => undefined;

  /** The sitting held ('' = none: its sitting id) and its state as last fed. */
  private sitting = '';
  private st: MootState | null = null;
  private folded = false;
  /** The talk, and the lines heard while the read-back is out (null = none out). */
  private lines: CouncilTranscriptLine[] = [];
  private heard: CouncilTranscriptLine[] | null = null;
  private talkTok = 0;
  /** The hall as the parley holds it, whom the pen's next line is for, and
   *  the topic question armed (`ask_matter|case|topic`, '' = none). */
  private cast: RosterMember[] = [];
  private addressed = '';
  private armedAsk = '';
  /** The part each soul was called to speak in, per case (the court's own
   *  beats, in the order heard), and the souls whose oath broke this sitting. */
  private readonly parts = new Map<string, Map<string, string>>();
  private readonly broken = new Set<string>();
  /** Each case's topic questions (null = the read is out). */
  private readonly topics = new Map<string, CaseTopic[] | null>();
  /** The case whose file was last painted. */
  private caseShown = '';
  /** The rising handed over for the next rise() (null: none, or it spoke no
   *  doom), and whether the result page is the one up now. */
  private rising: MootRising | null = null;
  private risenUp = false;
  /** PAST CASES: the moot sitting whose court they are (kept past the rising),
   *  the case before the court when last read, and the list (null = the read
   *  is out, undefined = never read / unreadable). */
  private pastEv = '';
  private pastAt = '';
  private past: MootPastCase[] | null | undefined = undefined;
  private pastTok = 0;
  private readonly cv: CaseFileView;
  private readonly chip: HTMLButtonElement;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'mhw-panel', prefix: 'mhw', label: 'The moot', kicker: 'The Moot' });
    // Docked, not centred: the frame's width is the dock's (folio.css).
    this.frame.style.maxWidth = '';
    this.cv = new CaseFileView({
      api: () => this.api,
      seq: () => this.seq,
      paint: () => this.paintFile(),
      head: (i, t, c, inf) => this.head(i, t, c, inf),
    }, '[moot hearing]');
    // Press / put-to on the addressed soul's own testimony (the panel aims it).
    this.cv.onArm = (t): void => this.onArm(t);
    // The folded strip: the parley chip's dress, at the top of the hall.
    this.chip = document.createElement('button');
    this.chip.type = 'button';
    this.chip.className = 'parley-chip mhw-chip';
    this.chip.style.display = 'none';
    this.chip.title = 'Lift the hearing again';
    this.chip.addEventListener('click', () => {
      this.onWant();
      this.lift();
    });
    parent.appendChild(this.chip);
    // The bench's door (look bench): the result page from a rising, no sitting needed.
    (window as Window & { __hearingFixture?: (r: MootRising) => void }).__hearingFixture = (r) => {
      this.willRise(r);
      this.rise();
    };
  }

  /** True while the hearing stands open over the hall (not folded). */
  isUp(): boolean {
    return !!this.sitting && this.isOpen();
  }

  /** Where the panel hangs its court strip while the window is up. */
  stepsHost(): HTMLElement | null {
    return this.isOpen() ? this.q('.mhw-steps') : null;
  }

  /** The parley's dock side: the hearing takes the other side of it. */
  setSide(parleyLeft: boolean): void {
    this.modal.root.classList.toggle('mhw-dock-left', parleyLeft);
    this.chip.classList.toggle('mhw-dock-left', parleyLeft);
  }

  /** The folded strip steps past the parley's cast rail (`railW` in #ui's own px, 0 = none shown). */
  stepPast(railW: number): void {
    this.chip.style.setProperty('--mhw-rail', railW > 0 ? `${railW + 14}px` : '0px');
  }

  /** The hall, the soul the pen's next line is for ('' = everyone or no
   *  one) and the asking chip armed (`ask_matter|case|topic`, or a press /
   *  put-to's `verb|case|item|evidence`). Told on every chips-row redraw. */
  setTalk(cast: RosterMember[], to: string, armed: string): void {
    const hall = (cast ?? []).filter((m) => m && m.cid);
    const ask = armed.startsWith('ask_matter|') ? armed : '';
    const press = ask ? '' : armed;
    const sig = (l: RosterMember[]): string => l.map((m) => `${m.cid}\u0001${m.name}`).join('\u0002');
    const same = to === this.addressed && ask === this.armedAsk && press === this.cv.armedCase
      && sig(hall) === sig(this.cast);
    this.cast = hall;
    this.addressed = to;
    this.armedAsk = ask;
    this.cv.talkCid = to;
    this.cv.armedCase = press;
    if (same || !this.isOpen()) return;
    this.paintLeft();
    this.paintFile();
  }

  /** Every state the court strip is drawn from (setCourt, live only). A new
   *  sitting opens the window (folded while the talk is set aside) and reads
   *  its talk back; each state after it is a beat or a turn passed, so the
   *  case's file is read again (testimony may have been given). */
  feed(st: MootState, parleyUp: boolean): void {
    if (st === this.st) return;
    const key = st.sitting_id || st.ev_id || 'sitting';
    const fresh = this.sitting !== key;
    this.st = st;
    if (fresh) {
      // A new sitting over a result page still up: the page goes first (its
      // close, with no sitting held yet, folds nothing).
      if (this.risenUp) super.close();
      this.sitting = key;
      this.lines = [];
      this.parts.clear();
      this.broken.clear();
      this.topics.clear();
      if (st.ev_id && st.ev_id !== this.pastEv) {
        this.pastEv = st.ev_id;
        this.past = undefined;
      }
      this.pastAt = st.case?.case_id ?? '';
      this.folded = !parleyUp;
      if (!this.folded) {
        this.lift();
        return;
      }
    }
    this.syncChip();
    if (!this.isOpen()) return;
    // The court moved on from a matter: it was doomed (or put by), so the roll is read again.
    const at = st.case?.case_id ?? '';
    if (at !== this.pastAt) {
      this.pastAt = at;
      void this.readPast();
    }
    this.rereadFile();
    this.paint();
  }

  /** A court beat about to be played: the part each soul was called to speak
   *  in on the case before the court (the queue's own role), and the lines of
   *  the beat - an oath that broke marks the soul it names first. */
  beat(spoke: { cid: string; role: string }[], notes: string[]): void {
    if (!this.sitting) return;
    const id = this.st?.case?.case_id ?? '';
    if (id) {
      const m = this.parts.get(id) ?? new Map<string, string>();
      for (const s of spoke) if (s.cid && s.role && !m.has(s.cid)) m.set(s.cid, s.role);
      this.parts.set(id, m);
    }
    for (const n of notes) {
      if (!OATH.test(n ?? '')) continue;
      const t = ` ${norm(n)} `;
      let who = '';
      let at = Infinity;
      for (const c of this.cast) {
        const k = norm(c.name);
        const i = k.length > 1 ? t.indexOf(` ${k} `) : -1;
        if (i >= 0 && i < at) {
          at = i;
          who = c.cid;
        }
      }
      if (who) this.broken.add(who);
    }
    if (this.isOpen()) this.paintLeft();
  }

  /** The court's rising as the server answered it (InteriorTier, just before
   *  setCourt(null)): kept for the rise() that follows only if it spoke a doom.
   *  An older server, or a sitting that decided nothing: rise() is as it was. */
  willRise(r: MootRising | null | undefined): void {
    this.rising = r && Array.isArray(r.dooms) && r.dooms.length ? r : null;
  }

  /** The court rose (or the talk closed): the window goes, strip and all -
   *  unless the rising spoke dooms, when it turns to its result page. */
  rise(): void {
    const r = this.rising;
    this.rising = null;
    // The result page up: a later rise (the talk closing after) leaves it.
    if (this.risenUp && !r) return;
    if (!this.sitting && !this.isOpen() && !r) return;
    this.sitting = '';
    this.st = null;
    this.lines = [];
    this.heard = null;
    this.folded = false;
    if (r) this.showRisen(r);
    else if (this.isOpen()) super.close();
    else this.syncChip();
  }

  /** THE COURT HAS RISEN: the strip goes home first (its slot is repainted
   *  away), then the page - only the server's fields. */
  private showRisen(r: MootRising): void {
    this.syncChip();
    this.onUp(false);
    this.show();
    this.cv.clearSteps();
    this.risenUp = true;
    // the parley has gone: the result card no longer keeps its width beside it
    this.modal.root.classList.add('mhw-risen-only');
    this.setSub('');
    const x = this.q<HTMLButtonElement>('.lw-close');
    if (x) {
      // The fold's — is the ✕ again: nothing is held to fold.
      delete x.dataset.fold;
      x.textContent = '✕';
      x.title = 'Close (Esc)';
      x.setAttribute('aria-label', 'Close');
    }
    // One row a doom: the doomed soul's name first, the doom, the matter beneath.
    const dooms = (r.dooms ?? []).map((d) => '<li>' +
      `<span class="mhw-doom-l"><b${d.accused_name ? '' : ' class="mhw-noone"'}>${esc(cap(d.accused_name || 'No one named'))}</b>` +
      `${d.doom_label ? `<span>${esc(d.doom_label)}</span>` : ''}</span>` +
      (d.label ? `<small>${esc(cap(d.label))}</small>` : '') + '</li>');
    const names = (r.attended_names ?? []).map((a) => a?.name || '').filter(Boolean).map(cap);
    const more = names.length - PRESENT_SHOWN;
    const present = names.slice(0, PRESENT_SHOWN).join(', ') + (more > 0 ? ` and ${more} more` : '');
    // a compact card in the middle of the hearing's page, sized to what it says
    this.paintPage('right', '<div class="mhw-risenwrap fw-scroll"><div class="mhw-risen">' +
      `<div class="mhw-risen-h">${ico('court')}<span>The court has risen</span></div>` +
      `<section class="lw-sec">${this.head('scroll', 'What was decided', String(dooms.length))}<ul class="mhw-dooms">${dooms.join('')}</ul></section>` +
      (present ? `<section class="lw-sec">${this.head('known', 'Who was present', String(names.length))}<p class="mhw-present">${esc(present)}</p></section>` : '') +
      (this.pastEv ? '<section class="lw-sec mhw-past mhw-past-risen"></section>' : '') +
      '<div class="tp-chips mhw-risen-foot"><button type="button" class="tp-chip" data-act="close">Close</button></div></div></div>', false);
    // the roll as it stands now the dooms are spoken
    if (this.pastEv) void this.readPast();
  }

  /** Fold to the slim strip: the hall shows, the hearing goes on. */
  fold(): void {
    if (!this.sitting) return;
    this.folded = true;
    if (this.isOpen()) super.close();
    else this.syncChip();
  }

  /** Lift it (a hearing opening, the strip's Open, the talk restored). A
   *  fresh lift reads the talk back: what was said while it was folded is
   *  the server's to give. */
  lift(): void {
    if (!this.sitting || !this.st) return;
    if (this.risenUp) super.close(); // a result page still up: a hearing is mounted afresh
    this.folded = false;
    if (this.show()) {
      this.cv.reset();
      this.cv.clearSteps();
      this.caseShown = '';
      void this.readTranscript(this.sitting);
      void this.readPast();
    }
    this.dress();
    this.syncChip();
    this.rereadFile();
    this.paint();
    this.onUp(true);
  }

  /** Escape and the — fold it while a hearing is held (Escape backs out of
   *  a tie or a put-to begun on the case board first); nothing here ends it. */
  override close(): void {
    if (escInHand() && this.isOpen() && (this.cv.linkFrom || this.cv.putFrom)) {
      this.cv.clearSteps();
      this.paintFile();
      return;
    }
    if (this.sitting) this.fold();
    else super.close();
  }

  /** Whatever shut the frame, a hearing still held is FOLDED, never lost. */
  protected override onClosed(): void {
    this.risenUp = false;
    this.modal.root.classList.remove('mhw-risen-only');
    this.cv.clearSteps();
    if (this.sitting) this.folded = true;
    this.syncChip();
    this.onUp(false);
  }

  /** The parley's own keys pass (the pen sends while the window is up). */
  protected override ownsKey(e: KeyboardEvent): boolean {
    return !(e.target as HTMLElement | null)?.closest?.('.dialogue-panel');
  }

  protected override infoCard(key: string): InfoCard | null {
    return key === 'board' ? BOARD_INFO : key === 'bar' ? BAR_INFO : key === 'past' ? PAST_INFO : null;
  }

  /** A line of the talk as the parley sets it down (its speech and its
   *  narration): kept while a hearing is held - the bar counts who spoke
   *  and who has the floor from it (the parley shows the talk itself). */
  hear(speaker: string, text: string, kind: string): void {
    const t = (text ?? '').trim();
    if (!this.sitting || !t) return;
    const l: CouncilTranscriptLine = { speaker: speaker ?? '', cid: '', text: t, kind };
    if (this.heard) this.heard.push(l);
    this.lines.push(l);
    if (this.lines.length > KEEP) this.lines.splice(0, this.lines.length - KEEP);
    if (!this.isOpen()) return;
    if (kind === 'speech') this.paintLeft(); // who spoke, and who has the floor
  }

  /** PAST CASES of this sitting's court (GET /api/moot/past): a newer read
   *  answers over an older; a failed read keeps what was shown. */
  private async readPast(): Promise<void> {
    const api = this.api;
    const ev = this.pastEv;
    if (!api || !ev) return;
    const tok = ++this.pastTok;
    const had = this.past;
    if (had === undefined) this.past = null;
    this.paintPast();
    let got: MootPastCase[] | undefined;
    try {
      const r = await api.mootPast(ev);
      got = r && r.ok ? (r.cases ?? []).filter((c) => c && c.id) : undefined;
    } catch (err) {
      console.warn('[moot hearing] past cases unread:', err);
    }
    if (tok !== this.pastTok || ev !== this.pastEv) return;
    this.past = got ?? (had || undefined);
    this.paintPast();
  }

  /** The hearing's talk so far (GET /api/moot/transcript, already only what
   *  the lord heard). A line heard from the parley while it was out is kept
   *  unless the read already holds it; a failed read keeps what was heard. */
  private async readTranscript(key: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    const tok = ++this.talkTok;
    if (!this.heard) this.heard = [];
    let got: CouncilTranscriptLine[] | null = null;
    try {
      const r = await api.mootTranscript();
      const sid = this.st?.sitting_id ?? '';
      got = r && r.ok && (!sid || !r.sitting_id || r.sitting_id === sid)
        ? (r.lines ?? []).filter((l) => l && String(l.text ?? '').trim()) : null;
    } catch (err) {
      console.warn('[moot hearing] transcript unread:', err);
    }
    if (key !== this.sitting || tok !== this.talkTok) return; // a newer read answers
    const heard = this.heard ?? [];
    this.heard = null;
    if (got) {
      const tail = new Set(got.slice(-TAIL).map((l) => norm(l.text)));
      this.lines = [...got, ...heard.filter((l) => !tail.has(norm(l.text)))].slice(-KEEP);
    }
    if (!this.isOpen()) return;
    this.paintLeft();
  }

  /** The case's topic questions, read once a sitting (a failed read leaves
   *  only "What do you know of it?", as the drawer does). */
  private async readTopics(caseId: string): Promise<void> {
    const api = this.api;
    if (!api || this.topics.has(caseId)) return;
    const key = this.sitting;
    this.topics.set(caseId, null);
    let got: CaseTopic[] = [];
    try {
      const r = await api.caseTopics(caseId);
      got = (r?.topics ?? []).filter((x) => x && x.id && x.label && x.id !== 'general');
    } catch (err) {
      console.warn('[moot hearing] topics unread:', err);
    }
    if (key !== this.sitting) return;
    this.topics.set(caseId, got);
    if (this.isOpen()) this.paintLeft();
  }

  /** A beat or a turn passed: the case before the court is read again. */
  private rereadFile(): void {
    const id = this.st?.case?.case_id ?? '';
    this.cv.keepOnly(id);
    if (id && this.cv.files.has(id)) void this.cv.loadFile(id, true);
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  /** The — in the ✕'s place, and the right page's regions, once a mount. */
  private dress(): void {
    const x = this.q<HTMLButtonElement>('.lw-close');
    if (x && !x.dataset.fold) {
      x.dataset.fold = '1';
      x.textContent = '—';
      x.title = 'Fold the hearing to watch the hall (Esc) - the court goes on';
      x.setAttribute('aria-label', 'Fold the hearing');
    }
    const right = this.q('.fw-right');
    if (right && !right.querySelector('.mhw-mid')) {
      // The strip's slot wears .folio: the parley's strip dress applies to it as it is.
      // .mhw-mid holds the claim and the bar (.mhw-cast) over the file: one scrolling
      // column when the frame is of a middling size (folio.css), the hall's own grid
      // areas when wide - so the bar lives here, not on the book's left page.
      right.innerHTML = '<div class="mhw-hall"><div class="mhw-mid"><div class="mhw-cast"></div><div class="mhw-file"></div></div>' +
        '<div class="folio mhw-steps"></div><section class="mhw-past"></section></div>';
    }
  }

  private isChurch(): boolean {
    return (this.st as { kind?: string } | null)?.kind === 'church_court';
  }

  private syncChip(): void {
    const on = !!this.sitting && this.folded && !!this.st;
    this.chip.style.display = on ? '' : 'none';
    if (!on || !this.st) return;
    const c = this.st.case;
    const what = c ? `the ${c.crime_word}${c.accused ? ` against ${c.accused}` : ''}` : 'every matter heard';
    this.chip.innerHTML = `<span class="mhw-chip-ico">${ico('court')}</span>` +
      `<span class="pc-name">${esc(`${this.isChurch() ? 'The church court sits' : 'The moot sits'} — ${clipLine(cap(what), 44)}`)}</span>` +
      '<span class="mhw-chip-open">Open</span>';
  }

  private paint(): void {
    const st = this.st;
    if (!this.isOpen() || !st) return;
    const church = this.isChurch();
    const kicker = this.q('.fo-kicker');
    if (kicker) kicker.textContent = church ? 'The Church Court' : 'The Moot';
    const chair = st.chair?.name || '';
    const judge = st.presiding?.name || '';
    // FR8a C1: for the lord who presides, `presiding` names the stand-in he gave this one matter to
    const standIn = !!judge && st.court_role === 'judge';
    const roleStr = church
      ? (st.court_role === 'accused' ? 'You stand accused' : st.court_role === 'accuser' ? 'You bring the charge'
        : (st.court_role as string) === 'intercessor' ? 'You may intercede before the court' : 'You attend the church court')
      : (st.court_role === 'judge' ? 'You sit in judgement' : 'You watch from the hall');
    this.setSub([judge ? `${cap(judge)} ${standIn ? 'judges this matter' : 'presides'}` : '', chair ? `${cap(chair)} in the chair` : '', roleStr].filter(Boolean).join(' · '));
    this.paintLeft();
    this.paintFile();
    this.paintPast();
  }

  /** THE CLAIM, then THOSE BEFORE THE COURT. */
  private paintLeft(): void {
    const st = this.st;
    if (!st || !this.isOpen()) return;
    const host = this.q('.mhw-cast');
    if (!host) return;
    const c = st.case ?? null;
    let html = `<section class="lw-sec mhw-claim-sec">${this.head('court', 'The claim')}`;
    if (c) {
      const pips = Math.max(1, Math.min(5, Math.ceil((c.severity || 0) / 2)));
      const sev = `Severity ${c.severity} of 10`;
      html += '<div class="mhw-claim">' +
        `<div class="mhw-charge">${esc(`The matter of the ${c.crime_word}`)}</div>` +
        `<div class="mhw-parties">${c.accuser ? `<b>${esc(cap(c.accuser))}</b> against ` : 'Against '}` +
        `<b>${esc(cap(c.accused || 'one unnamed'))}</b></div>` +
        `<div class="mhw-sev" title="${sev}" aria-label="${sev}">How grave${Array.from({ length: 5 }, (_, i) =>
          `<span class="court-pip${i < pips ? ' court-pip-on' : ''}"></span>`).join('')}</div>` +
        `<div class="mhw-stand">${esc(this.standing(st))}</div></div>`;
    } else {
      html += `<div class="lw-quiet">${esc(`${cap(st.chair?.name || 'The chair')} holds the court. ` +
        'Every matter set for hearing has been heard.')}</div>`;
    }
    html += '</section>';
    const rows = this.bar();
    const said = new Map<string, number>();
    for (const l of this.lines) {
      const cid = l.kind === 'speech' ? this.cidOf(l) : '';
      if (cid) said.set(cid, (said.get(cid) ?? 0) + 1);
    }
    const floor = this.floorHolder();
    html += `<section class="lw-sec">${this.head('known', 'Before the court', rows.length ? String(rows.length) : '', 'bar')}` +
      '<div class="mhw-bar">';
    for (const r of rows) html += this.soulHtml(r, c?.case_id ?? '', floor, said.get(r.cid) ?? 0);
    if (!rows.length) html += '<div class="lw-quiet">No one stands before the court yet.</div>';
    this.region(host, `${html}</div></section>`);
  }

  /** How far the hearing has come, in the court's words. */
  private standing(st: MootState): string {
    const r = st.remaining ?? 0;
    const after = r ? ` ${r === 1 ? 'One more matter waits' : `${r} more matters wait`} after it.` : '';
    if (st.awaiting_doom) {
      if (this.isChurch()) return 'All who were called have been heard. The church court prepares its doom.' + after;
      return (st.court_role === 'judge' && !st.presiding?.name
        ? 'All who were called have been heard. The doom is yours to give.'
        : `All who were called have been heard. ${cap(st.presiding?.name || 'Your Justice')} will give the court’s doom.`) + after;
    }
    const n = st.queued ?? 0;
    return (n ? `${n === 1 ? 'One is' : `${n} are`} still to be called on it.` : 'The court hears it.') + after;
  }

  /** The hall in the court's order: the presiding Justice, the chair, the
   *  parties (by the court's own beats, else by the names the claim gives),
   *  the witnesses in the order heard, then the rest of those called. */
  private bar(): BarRow[] {
    const st = this.st;
    if (!st) return [];
    const c = st.case ?? null;
    const heardAs = (c && this.parts.get(c.case_id)) || new Map<string, string>();
    const byName = (n: string | undefined): string => {
      const k = norm(n ?? '');
      return (k && this.cast.find((m) => norm(m.name) === k)?.cid) || '';
    };
    const part = new Map<string, string>();
    const put = (cid: string | null | undefined, p: string): void => {
      if (cid && !part.has(cid)) part.set(cid, p);
    };
    put(st.presiding?.cid, 'judge');
    put(st.chair?.cid, 'chair');
    for (const [cid, p] of heardAs) if (p === 'accuser' || p === 'accused') put(cid, p);
    if (c) {
      put(byName(c.accuser), 'accuser');
      put(byName(c.accused), 'accused');
    }
    for (const [cid, p] of heardAs) put(cid, p);
    const order = [...heardAs.keys()];
    const at = (cid: string): number => {
      const i = order.indexOf(cid);
      return i < 0 ? 1e6 : i;
    };
    return this.cast.map((m, i) => ({ cid: m.cid, name: m.name, part: part.get(m.cid) ?? '', i }))
      .sort((a, b) => partOf(a.part)[0] - partOf(b.part)[0] || at(a.cid) - at(b.cid) || a.i - b.i);
  }

  /** A line's soul: the server's cid, else the hall's name for them. */
  private cidOf(l: CouncilTranscriptLine): string {
    if (l.cid) return l.cid;
    const k = norm(l.speaker);
    return (k && this.cast.find((m) => norm(m.name) === k)?.cid) || '';
  }

  /** The soul who spoke last: the floor is theirs until another speaks. */
  private floorHolder(): string {
    for (let i = this.lines.length - 1; i >= 0; i--) {
      if (this.lines[i].kind === 'speech') return this.cidOf(this.lines[i]);
    }
    return '';
  }

  /** One soul at the bar; the one addressed shows what he may ask them. */
  private soulHtml(r: BarRow, caseId: string, floor: string, n: number): string {
    const on = !!r.cid && r.cid === this.addressed;
    const marks = (r.cid === floor ? '<span class="mhw-mk mhw-floor">Has the floor</span>' : '') +
      `<span class="mhw-mk">${n ? `Spoke ${n === 1 ? 'once' : `${n} times`}` : 'Not yet heard'}</span>` +
      (this.broken.has(r.cid)
        ? '<span class="mhw-mk mhw-broke" title="They faltered on their oath before the court">Oath broken</span>' : '');
    let h = `<div class="mhw-soul${on ? ' on' : ''}">` +
      `<button type="button" class="mhw-who" data-act="address" data-cid="${esc(r.cid)}"` +
      ` title="${esc(`Address your next words to ${r.name}`)}">${faceSlot(r.cid, r.name, 'sm')}` +
      `<span class="mhw-who-tx"><span class="mhw-nm">${esc(cap(r.name))}</span>` +
      `<span class="mhw-part">${esc(partOf(r.part)[1])}</span></span></button>` +
      `<span class="mhw-marks">${marks}</span>`;
    // The one who presides is the court itself: he is not asked of the matter.
    // Nor does an ONLOOKER put questions at his Justice's moot: the court is not his.
    if (on && caseId && r.part !== 'judge' && this.st?.court_role === 'judge') h += this.askHtml(r.cid, caseId);
    return `${h}</div>`;
  }

  /** The questions on the matter, put to the soul addressed (the drawer's
   *  "Ask about a matter…" second step, here on the case before the court). */
  private askHtml(cid: string, caseId: string): string {
    const t = this.topics.get(caseId);
    if (t === undefined) void this.readTopics(caseId);
    const qs = [...(t ?? []), { id: 'general', label: 'What do you know of it?' }];
    return '<div class="tp-chips mhw-ask"><span class="mhw-ask-h">Ask them</span>' + qs.map((q) => {
      const armed = this.armedAsk === `ask_matter|${caseId}|${q.id}`;
      return `<button type="button" class="tp-chip${armed ? ' pmw-on' : ''}" data-act="ask"` +
        ` data-cid="${esc(cid)}" data-topic="${esc(q.id)}">${esc(q.label)}</button>`;
    }).join('') + (t === null ? '<span class="mhw-ask-wait">…</span>' : '') + '</div>';
  }

  /** Paint one region of the right page, keeping its scroll (`keep`). */
  private region(host: HTMLElement, html: string, keep = true): void {
    if (host.querySelector('[aria-describedby]')) this.hideInfo(); // its (i) is repainted away
    const sc = host.querySelector<HTMLElement>('.fw-scroll');
    const top = keep ? (sc ?? host).scrollTop : 0;
    host.innerHTML = html;
    (host.querySelector<HTMLElement>('.fw-scroll') ?? host).scrollTop = top;
    hydrateFaces(host, this.api?.base ?? null);
  }

  /** THE CASE FILE of the matter before the court (with press and put-to). */
  private paintFile(): void {
    const host = this.q('.mhw-file');
    const c = this.st?.case ?? null;
    if (!host || !this.isOpen()) return;
    const id = c?.case_id ?? '';
    let html = '';
    if (c && id) {
      const f = this.cv.files.get(id);
      if (f) {
        html = `${caseHead(f, 'The case file', `The matter of the ${c.crime_word}`)}${this.cv.bodyHtml(id, f)}</div>`;
      } else if (f === undefined) {
        void this.cv.loadFile(id); // once - loadFile guards
        html = `<div class="lw-blank mw-quietpage">${ico('lozenge')}<div>The clerks bring the file…</div></div>`;
      } else {
        html = `<div class="lw-blank mw-quietpage">${ico('court')}<div>The clerks hold no file on it for you. ` +
          'What is said before the court is the record.</div></div>';
      }
    } else {
      html = `<div class="lw-blank mw-quietpage">${ico('court')}<div>Every matter set for hearing has been heard.</div></div>`;
    }
    this.region(host, html, id === this.caseShown);
    this.caseShown = id;
  }

  /** PAST CASES: the line, the doom (the server's words) and its day; a row
   *  with a deed the lord holds opens it, any other is plain text. Never a
   *  word of whether the charge was true - only what the court gave. */
  private paintPast(): void {
    const host = this.q('.mhw-past');
    if (!host || !this.isOpen()) return;
    const list = this.past;
    let body: string;
    if (list === null) body = '<div class="lw-quiet">The clerk finds the roll…</div>';
    else if (list === undefined) body = '<div class="lw-quiet">The roll of this court could not be read.</div>';
    else if (!list.length) body = '<div class="lw-quiet">No case has been settled at this court yet.</div>';
    else {
      body = list.map((c) => {
        const line = cap(c.line || 'A matter of justice');
        const doom = c.state === 'moot' ? MOOT_WORDS : sentence(c.doom_line || '');
        const day = dateText(c.settled_day);
        const inner = `<span class="mhw-pc-line">${esc(line)}</span>` +
          (doom ? `<span class="mhw-pc-doom">${esc(doom)}</span>` : '') +
          (day ? `<span class="mhw-pc-day">${esc(day)}</span>` : '');
        return c.deed_id
          ? `<button type="button" class="mhw-pc mhw-pc-open" data-act="past" data-deed="${esc(c.deed_id)}"` +
            ` title="${esc(`Open it in your deeds — ${line}`)}">${inner}</button>`
          : `<div class="mhw-pc">${inner}</div>`;
      }).join('');
    }
    this.region(host, `${this.head('scroll', 'Past cases', list?.length ? String(list.length) : '', 'past')}` +
      `<div class="mhw-pastlist fw-scroll">${body}</div>`);
  }

  // -------------------------------------------------------------------------
  // Acts
  // -------------------------------------------------------------------------

  /** The case before the court, with its file read (null: none). */
  private shownCase(): ShownCase | null {
    const id = this.st?.case?.case_id ?? '';
    const f = id ? this.cv.files.get(id) : null;
    return id && f ? { caseId: id, f } : null;
  }

  protected onAct(_el: HTMLElement, d: DOMStringMap): void {
    // The case board's acts (C5d) and press / put-to (C5d), as in the Matters window.
    if (this.cv.act(d, this.shownCase())) return;
    switch (d.act) {
      case 'address':
        if (d.cid) this.onAddress(d.cid);
        return;
      case 'dossier': // crime-flow E6: the case file's People names (caseFileView's data-act="dossier")
        if (d.cid) this.onDossier(d.cid);
        return;
      case 'past': {
        // A past case's deed in the deeds book: a hearing still held folds (it
        // goes on, its strip at the top of the hall); a result page closes.
        const open = (window as DeedsDoor).__sovereignOpenDeeds;
        if (!open || !d.deed) return;
        if (this.sitting) this.fold();
        else super.close();
        open(undefined, d.deed);
        return;
      }
      case 'ask': {
        // Read against the hearing NOW: the case still before the court, the
        // soul still in the hall, the question still one its trail can answer.
        const c = this.st?.case;
        const cid = d.cid ?? '';
        const topic = d.topic || 'general';
        const q = c ? (this.topics.get(c.case_id) ?? []).find((x) => x.id === topic) : undefined;
        if (!c || !cid || !this.cast.some((m) => m.cid === cid) || (topic !== 'general' && !q)) {
          this.paintLeft();
          return;
        }
        if (cid !== this.addressed) this.onAddress(cid);
        const matter = cap(`the ${c.crime_word}`);
        this.onArm(q
          ? { verb: 'ask_matter', case_id: c.case_id, topic, label: `Ask › ${matter} › ${q.label}` }
          : { verb: 'ask_matter', case_id: c.case_id, topic: 'general', label: `Ask about › ${matter}` });
        return;
      }
    }
  }
}
