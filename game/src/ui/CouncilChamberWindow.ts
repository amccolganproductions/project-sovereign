import type { ComposedToken, CouncilMinutes, CouncilStatePayload, Matter } from '../net/BackendAPI';
import { FolioWindow, cap, esc, faceSlot, hydrateFaces, ico, sentence, type InfoCard } from './folioWindow';
import { BOARD_INFO, CaseFileView, caseHead, caseIdOf, escInHand, type ShownCase } from './caseFileView';
import { clipLine } from './caseLines';
import { councilGates, councilToken } from './folioDeeds';
import { MATTER_INFO, matterPage, type PageMatter } from './matterPageView';

/**
 * THE COUNCIL CHAMBER (cases C5f, plan §4a "The council gets its own window"
 * and §10l; user 11-22: "an almost full screen window, which can be
 * minimised to see the 3d scene").
 *
 * The parley panel is a poor fit for a sitting of ten. When the formal
 * sitting goes live (DialoguePanel.setCouncil feeds every state) this opens
 * over the play area on the parley's far side - nearly the whole screen,
 * the parley column beside it staying the PEN: he still types and sends
 * there, and the chamber lets its keys by (ownsKey). Inside: the AGENDA down
 * the left page (deferred items marked; "Take it up next" arms the strip's
 * own next_matter chip); the TABLE across the top (each seated soul's face,
 * how often they have spoken, a wants-the-floor mark, the lean AS HE CAN
 * KNOW IT - for / against / unknown, its why on hover - and the vote once
 * cast; a seat clicked addresses the next line); the MATTER in the middle -
 * the Matters window's own page (matterPageView.ts, user 11-24: one matter
 * page), the table's leans in its Who stands where and no verbs; for a case
 * the same case file (caseFileView.ts), with no press or put-to (a talk's);
 * under it the STEP CONTROLS, which are the parley's own council strip,
 * lent: the panel hangs its strip here while the chamber is up (onUp /
 * stepsHost), so every act, chooser, urging and councilToken arming is the
 * strip's, unchanged; and on the right the MINUTES OF THE LAST SITTING
 * (WP-MINUTES, user 11-29: the running transcript is the parley's own log) -
 * the previous risen sitting of this council, read from /api/council/minutes
 * each time the chamber is lifted.
 *
 * FOLDED, NOT CLOSED: the — (and Escape) folds it to a slim strip at the
 * top of the hall ("The council sits — <matter> · Open") and the sitting
 * goes on, the council strip back above the pen; one click lifts it again.
 * It closes only when the sitting rises (rise). ONE SITTING is its
 * sitting_id (C5f review): a new one resets it whole, and his fold is kept
 * by it, so a step out for a private word and back finds it as he left it.
 * Mounted under #ui (the UI zoom), every length in #ui's own px (folio.css
 * .ccw-panel).
 */

const norm = (s: string): string => (s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
/** A sitting's key: its sitting_id (monotonic, the same across a step-out), else an older server's ev_id. */
const sittingKey = (id: number | null | undefined, ev?: string): string =>
  id !== null && id !== undefined ? `s${id}` : (ev || 'sitting');
type AgendaRow = NonNullable<CouncilStatePayload['agenda']>[number];
/** Between matters (Step 5) nothing is before the table. */
const betweenMatters = (st: CouncilStatePayload): boolean => st.phase === 'between_matters' || st.phase === 'counted';
/** Where an agenda row stands: before the table, set aside (any truthy
 *  deferred_until - a matter put off at this sitting is a 1), taken up at
 *  this sitting, or waiting (the only one "Take it up next" may pick). */
const agendaState = (st: CouncilStatePayload, a: AgendaRow): 'here' | 'later' | 'heard' | 'wait' => {
  const front = st.matter_id || st.matter_card?.id || '';
  if (!betweenMatters(st) && (front ? a.matter_id === front : !!a.on_floor)) return 'here';
  return a.deferred_until ? 'later' : a.on_floor ? 'heard' : 'wait';
};
const AGENDA_WORDS = { here: 'Before the table', later: 'Set aside for a later sitting', heard: 'Taken up at this sitting', wait: 'Waiting' };
const LEAN_WORDS: Record<string, string> = { for: 'Leans for', against: 'Leans against', unknown: 'Lean unknown' };
const VOTE_WORDS: Record<string, string> = { for: 'Voted for', against: 'Voted against', abstain: 'Held their peace' };
/** A minuted matter's verdict, in the clerk's words. */
const MINUTE_VERDICT: Record<string, string> = {
  carried: 'Carried', rejected: 'Rejected', tied: 'Evenly divided', undecided: 'Not decided', deferred: 'Put off',
};

const TABLE_INFO: InfoCard = {
  title: 'The table',
  what: 'Who sits at your council, and what you can tell of each of them at this sitting.',
  how: [
    'Spoke: how often they have spoken since the sitting opened.',
    'Would speak: they want the floor now — click to let them speak next.',
    'A lean is only what you know: a stake of theirs you know of, or what they told you when you sounded out the table. The rest you cannot tell.',
    'A vote shows once it is cast.',
    'Click a seat to address your next words to them.',
  ],
};

export class CouncilChamberWindow extends FolioWindow {
  /** Arm a council chip over the pen (the agenda's next-matter pick). */
  onArm: (t: ComposedToken) => void = () => undefined;
  /** A seat clicked: the next line goes to that soul (the To chip). */
  onAddress: (cid: string) => void = () => undefined;
  /** A seat's "Would speak" badge clicked: grant that councillor the floor next. */
  onGiveFloor: (cid: string) => void = () => undefined;
  /** A seat's scroll: that soul's dossier, over the chamber (UIOverlay's book door). */
  onDossier: (cid: string) => void = () => undefined;
  /** The chamber stood up (true) or folded / rose (false): the panel moves
   *  its council strip and its cast rail. */
  onUp: (up: boolean) => void = () => undefined;
  /** "Open" on the folded strip: the talk comes back first if set aside. */
  onWant: () => void = () => undefined;
  /** ESCAPE BELONGS TO THE PEN FIRST (C5f review): the panel lowers its own
   *  transient state - the confirm bar, an armed intent or council chip, a
   *  drawer or the To menu - and says so (true) before the chamber folds. */
  penEscape: () => boolean = () => false;
  /** crime-flow E4: a course from the case page's "What you can do" - the strip's chooser opens
   *  at it (DialoguePanel.openCouncilCourse); false when the step offers no such course. */
  onCourse: (course: string) => boolean = () => false;

  /** The sitting held ('' = none: its sittingKey), its state as last fed, and
   *  whether the panel has the strip's acts (a sitting at the board). */
  private sitting = '';
  private st: CouncilStatePayload | null = null;
  private canAct = false;
  private folded = false;
  /** His own fold, by sitting: kept through a rise, so the same sitting fed
   *  again (back from a private word) opens as he left it. */
  private kept = { id: '', folded: false };
  /** The talk set aside (parleyAway), and whether the chamber was up then. */
  private parked = false;
  private wasUp = false;
  /** Hands up while a division streams (cid -> for / against / abstain). */
  private readonly hands = new Map<string, string>();
  /** The last risen sitting's minutes (null = none minuted, undefined = not
   *  read yet), and the token of the read in flight. */
  private minutes: CouncilMinutes | null | undefined = undefined;
  private minTok = 0;
  /** Whom the pen's next line is for (the quill on a seat). */
  private addressed = '';
  /** The matter last painted, and the turn the case's file was last read on. */
  private matterShown = '';
  private fileSig = '';
  private readonly cv: CaseFileView;
  private readonly chip: HTMLButtonElement;

  constructor(parent: HTMLElement) {
    super(parent, {
      cls: 'ccw-panel', prefix: 'ccw', label: 'The council chamber', kicker: 'The Council Chamber',
    });
    // Docked, not centred: the frame's width is the dock's (folio.css).
    this.frame.style.maxWidth = '';
    this.frame.addEventListener('click', (e) => {
      if ((e.target as HTMLElement | null)?.closest('[data-act="give-floor"]')) e.stopPropagation();
    });
    this.frame.addEventListener('keydown', (e) => {
      const gf = (e.key === 'Enter' || e.key === ' ')
        ? (e.target as HTMLElement | null)?.closest<HTMLElement>('[data-act="give-floor"]') : null;
      if (gf) { e.preventDefault(); e.stopPropagation(); this.onAct(gf, gf.dataset); }
    });
    this.cv = new CaseFileView({
      api: () => this.api,
      seq: () => this.seq,
      paint: () => this.paintMatter(),
      head: (i, t, c, inf) => this.head(i, t, c, inf),
    }, '[council chamber]');
    this.cv.askHint = false; // a sitting asks no one from a talk: the leads keep their questions, not the hint
    // crime-flow E4: the case page's "What you can do", in the chamber, puts each act to the TABLE
    // (the strip's chooser at that course) - no order fires from here, and the souls in question
    // keep only his marks (no orders or charge on their rows), so nothing appears twice
    this.cv.acts = true;
    this.cv.onCourse = (course): void => {
      if (!this.onCourse(course)) this.paintMatter(); // the step moved on meanwhile: the page says so
    };
    // FR3: a case changed in another window (the Deeds book, a letter sealed): the case before the
    // table is read again, so the chamber's page says what the others do
    window.addEventListener('sovereign:matters-changed', () => {
      const caseId = this.st?.matter_card ? caseIdOf(this.st.matter_card) : '';
      if (caseId && this.isUp() && this.cv.files.has(caseId)) void this.cv.loadFile(caseId, true);
    });
    // The folded strip: the parley chip's dress, at the top of the hall.
    this.chip = document.createElement('button');
    this.chip.type = 'button';
    this.chip.className = 'parley-chip ccw-chip';
    this.chip.style.display = 'none';
    this.chip.title = 'Lift the council chamber again';
    this.chip.addEventListener('click', () => {
      this.onWant();
      this.lift();
    });
    parent.appendChild(this.chip);
  }

  /** True while the chamber stands open over the hall (not folded). */
  isUp(): boolean {
    return !!this.sitting && this.isOpen();
  }

  /** Where the panel hangs its council strip while the chamber is up. */
  stepsHost(): HTMLElement | null {
    return this.isOpen() ? this.q('.ccw-steps') : null;
  }

  /** The parley's dock side: the chamber takes the other side of it. */
  setSide(parleyLeft: boolean): void {
    this.modal.root.classList.toggle('ccw-dock-left', parleyLeft);
    this.chip.classList.toggle('ccw-dock-left', parleyLeft);
  }

  /** The folded strip steps past the parley's cast rail (`railW` in #ui's own px, 0 = none shown). */
  stepPast(railW: number): void {
    this.chip.style.setProperty('--ccw-rail', railW > 0 ? `${railW + 14}px` : '0px');
  }

  /** The talk set aside (DialoguePanel.minimize) or brought back (restore,
   *  `railW` the rail shown again): the chamber folds with it - its strip
   *  docked at the screen's edge (.ccw-parley-min), the parley being gone -
   *  and comes back with it only if it was up. Not his fold: `kept` stays. */
  parleyAway(away: boolean, railW = 0): void {
    this.chip.classList.toggle('ccw-parley-min', away);
    if (!away) this.stepPast(railW);
    if (away === this.parked) return;
    this.parked = away;
    if (away) {
      this.wasUp = this.isUp();
      if (this.isOpen()) super.close(); // onClosed: folded, the strip home
      return;
    }
    if (this.wasUp) this.lift();
    this.wasUp = false;
  }

  /** The pen's To chip (DialoguePanel.renderTokens): the quill on that seat. */
  setAddressed(cid: string | null): void {
    const c = cid && cid !== 'all' ? cid : '';
    if (c === this.addressed) return;
    this.addressed = c;
    if (this.isOpen()) this.paintTable();
  }

  /** Every state the council strip is drawn from (setCouncil, live only).
   *  A new sitting opens the chamber (folded while the talk is set aside, or
   *  as he left this one) and reads its talk back - even over an open
   *  chamber, whose old reads are then dropped; a repaint of the same state
   *  is nothing new. */
  feed(st: CouncilStatePayload, canAct: boolean, parleyUp: boolean): void {
    if (st === this.st && canAct === this.canAct) return;
    const sid = sittingKey(st.sitting_id, st.ev_id);
    const fresh = this.sitting !== sid;
    this.st = st;
    this.canAct = canAct;
    if (st.phase !== 'dividing') this.hands.clear(); // the count's own state has the votes
    if (parleyUp && this.parked) { // the talk is back by another door (a talk opened anew)
      this.parked = this.wasUp = false;
      this.chip.classList.remove('ccw-parley-min');
    }
    if (fresh) {
      this.sitting = sid;
      const keptFold = this.kept.id === sid && this.kept.folded;
      this.folded = keptFold || !parleyUp;
      if (this.parked) this.wasUp = !keptFold;
      if (!this.folded) {
        if (!this.isOpen()) {
          this.lift();
          return;
        }
        this.anew();
      } else if (this.isOpen()) super.close();
    }
    this.syncChip();
    if (!this.isOpen()) return;
    this.rereadFile();
    this.paint();
  }

  /** The sitting rose (or the talk closed or ended): the chamber goes, and
   *  whatever state it was in, the strip is handed back above the pen and
   *  the rail restored. His fold stays kept for this sitting_id. */
  rise(): void {
    if (!this.sitting && !this.isOpen()) return;
    this.sitting = '';
    this.st = null;
    this.minutes = undefined; // this sitting is the last one now: read anew at the next lift
    this.minTok++;
    this.hands.clear();
    this.folded = false;
    if (this.isOpen()) super.close();
    else {
      this.syncChip();
      this.onUp(false);
    }
  }

  /** Fold to the slim strip: the hall shows, the sitting goes on. */
  fold(): void {
    if (!this.sitting) return;
    this.folded = true;
    this.kept = { id: this.sitting, folded: true };
    if (this.isOpen()) super.close();
    else this.syncChip();
  }

  /** Lift it (a sitting opening, the strip's Open, the talk restored) -
   *  once: lifting an open chamber does nothing again. A lift reads the
   *  last sitting's minutes anew (the clerk's words may have landed since). */
  lift(): void {
    if (!this.sitting || !this.st) return;
    this.folded = false;
    this.kept = { id: this.sitting, folded: false };
    if (this.isOpen()) return;
    this.show();
    this.anew();
    this.dress();
    this.syncChip();
    this.rereadFile();
    this.paint();
    this.onUp(true);
  }

  /** Read the sitting anew: no case view, file turn or matter kept, `seq`
   *  bumped (an older open's case-file fetch is dropped), the minutes re-read. */
  private anew(): void {
    this.seq++;
    this.cv.reset();
    this.cv.clearSteps();
    this.fileSig = '';
    this.matterShown = '';
    void this.readMinutes();
  }

  /** Escape and the — fold it while a sitting is held (Escape lowers the
   *  pen's own transient state first, then backs out of a tie begun on the
   *  case board); nothing here ends the sitting. */
  override close(): void {
    if (escInHand() && this.isOpen() && this.penEscape()) return;
    if (escInHand() && this.isOpen() && (this.cv.linkFrom || this.cv.putFrom)) {
      this.cv.clearSteps();
      this.paintMatter();
      return;
    }
    if (this.sitting) this.fold();
    else super.close();
  }

  /** Whatever shut the frame, a sitting still held is FOLDED, never lost. */
  protected override onClosed(): void {
    this.cv.clearSteps();
    if (this.sitting) this.folded = true;
    this.syncChip();
    this.onUp(false);
  }

  /** The parley's own keys pass (the pen sends while the chamber is up). */
  protected override ownsKey(e: KeyboardEvent): boolean {
    return !(e.target as HTMLElement | null)?.closest?.('.dialogue-panel');
  }

  protected override infoCard(key: string): InfoCard | null {
    return key === 'board' ? BOARD_INFO : key === 'table' ? TABLE_INFO : MATTER_INFO[key] ?? null;
  }

  /** A line of the talk as the parley sets it down. The chamber no longer
   *  keeps a transcript (WP-MINUTES: the parley's own log is the talk); the
   *  feed stays so the panel's callers stand as they are. */
  hear(_speaker: string, _text: string, _kind: string): void {
    // nothing kept: the minutes are the last risen sitting's, not this one's
  }

  /** The lord's last line as it was truly said (DialoguePanel.replaceLastSelfLine).
   *  Nothing here holds his lines now; kept for the panel's call. */
  rewriteMine(_text: string): void {
    // nothing kept (see hear)
  }

  /** A hand up as the division streams (DialoguePanel.openDivision): on its
   *  seat at once. */
  handUp(cid: string, vote: string, _line: string): void {
    if (!this.sitting) return;
    if (cid) this.hands.set(cid, vote);
    if (cid && this.isOpen()) this.paintTable();
  }

  /** The last risen sitting's minutes (GET /api/council/minutes). A read
   *  overtaken by a newer one, or by the sitting rising, is dropped; a failed
   *  read keeps what was shown. */
  private async readMinutes(): Promise<void> {
    const api = this.api;
    if (!api) return;
    const tok = ++this.minTok;
    let got: CouncilMinutes | null | undefined;
    try {
      const r = await api.councilMinutes();
      if (r && r.ok) got = r.minutes ?? null;
    } catch (err) {
      console.warn('[council chamber] minutes unread:', err);
    }
    if (tok !== this.minTok || got === undefined) return;
    this.minutes = got;
    if (this.isOpen()) this.paintMinutes();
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
      x.title = 'Fold the chamber to watch the hall (Esc) - the sitting goes on';
      x.setAttribute('aria-label', 'Fold the chamber');
    }
    const right = this.q('.fw-right');
    if (right && !right.querySelector('.ccw-mid')) {
      // The strip's slot wears .folio: the parley's strip dress applies to it as it is.
      // .ccw-mid holds the table over the matter: one scrolling column when the
      // frame is of a middling size (folio.css), the hall's own grid areas when wide.
      right.innerHTML = '<div class="ccw-hall"><div class="ccw-mid"><div class="ccw-table"></div><div class="ccw-matter"></div></div>' +
        '<div class="folio ccw-steps"></div>' +
        `<div class="ccw-mins">${this.head('quill', 'Minutes of the last sitting')}` +
        '<div class="ccw-mins-body fw-scroll"></div></div></div>';
    }
  }

  private syncChip(): void {
    const on = !!this.sitting && this.folded && !!this.st;
    this.chip.style.display = on ? '' : 'none';
    if (!on || !this.st) return;
    const what = (this.st.matter_card?.line || this.st.matter || '').trim();
    this.chip.innerHTML = `<span class="ccw-chip-ico">${ico('council')}</span>` +
      `<span class="pc-name">${esc(`The council sits — ${what ? clipLine(cap(what), 44) : 'the floor is open'}`)}</span>` +
      '<span class="ccw-chip-open">Open</span>';
  }

  private paint(): void {
    const st = this.st;
    if (!this.isOpen() || !st) return;
    const chair = st.chair?.name || '';
    const n = (st.seated ?? []).length;
    this.setSub([chair ? `${cap(chair)} in the chair` : '', n ? `${n} at the table` : ''].filter(Boolean).join(' · '));
    this.paintAgenda();
    this.paintTable();
    this.paintMatter();
    this.paintMinutes();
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

  /** THE AGENDA: the sitting's queue in order - the matter before the table,
   *  those taken up, those waiting (the next-matter pick, when the step
   *  allows it), and those set aside for a later sitting. */
  private paintAgenda(): void {
    const st = this.st;
    if (!st) return;
    const pickable = this.canAct && councilGates(st).next_matter;
    const items = (st.agenda ?? []).filter((a) => a && a.line);
    let html = `<section class="lw-sec">${this.head('scroll', 'The agenda', items.length ? String(items.length) : '')}<div class="ccw-agenda">`;
    items.forEach((a, i) => {
      const k = agendaState(st, a);
      html += `<div class="ccw-ag${k === 'here' ? ' on' : ''}${k === 'later' || k === 'heard' ? ' ccw-ag-off' : ''}">` +
        `<span class="ccw-ag-n">${i + 1}</span><span class="ccw-ag-tx"><span class="ccw-ag-line">${esc(cap(a.line))}</span>` +
        `<span class="ccw-ag-st">${esc(AGENDA_WORDS[k])}</span>` +
        (pickable && k === 'wait'
          ? `<button type="button" class="tp-chip ccw-ag-pick" data-act="next" data-id="${esc(a.matter_id)}"` +
            ` title="${esc(`Bring it to the floor next: ${a.line}`)}">Take it up next</button>` : '') +
        '</span></div>';
    });
    if (!items.length) {
      const now = betweenMatters(st) ? '' : (st.matter_card?.line || st.matter || '').trim();
      html += now
        ? `<div class="ccw-ag on"><span class="ccw-ag-n">1</span><span class="ccw-ag-tx"><span class="ccw-ag-line">${esc(cap(now))}</span>` +
          '<span class="ccw-ag-st">Before the table</span></span></div>'
        : '<div class="lw-quiet">Nothing is set down for the table. The floor is open.</div>';
    }
    html += '</div></section>';
    if (st.decided?.length) {
      html += `<section class="lw-sec">${this.head('quill', 'Settled at this sitting')}` +
        `<ul class="ccw-settled">${st.decided.map((d) => `<li>${esc(sentence(d))}</li>`).join('')}</ul></section>`;
    }
    this.paintPage('left', html);
  }

  /** THE TABLE: each seated soul, and only what he can tell of them. */
  private paintTable(): void {
    const host = this.q('.ccw-table');
    const st = this.st;
    if (!host || !st) return;
    const by = <T extends { cid: string }>(rows: T[] | undefined): Map<string, T> =>
      new Map((rows ?? []).filter((r) => r && r.cid).map((r) => [r.cid, r]));
    const spoken = by(st.spoken);
    const floor = by(st.floor);
    const said = by(st.soundings);
    const lean = by(st.leans);
    const vote = by(st.votes);
    // The floor rows are claimants only (the server's settle floor): every
    // one present would speak, the strongest marked.
    const top = Math.max(0, ...(st.floor ?? []).map((f) => Number(f?.strength) || 0));
    const chair = st.chair?.cid || '';
    let html = `${this.head('council', 'The table', '', 'table')}<div class="ccw-seats">`;
    for (const s of st.seated ?? []) {
      if (!s?.cid) continue;
      const marks: string[] = [];
      if (st.spoken) {
        const n = spoken.get(s.cid)?.count ?? 0;
        marks.push(`<span class="ccw-mk">${n ? `Spoke ${n === 1 ? 'once' : `${n} times`}` : 'Not yet spoken'}</span>`);
      }
      const f = floor.get(s.cid);
      if (f !== undefined) {
        marks.push(`<span role="button" tabindex="0" class="ccw-mk ccw-floor${(Number(f.strength) || 0) >= top ? ' ccw-floor-top' : ''}"` +
          ` data-act="give-floor" data-cid="${esc(s.cid)}" style="cursor:pointer"` +
          ` title="${esc(`Let ${s.name} speak next`)}">✋ Would speak</span>`);
      }
      // NOTHING HE COULD NOT KNOW (plan 10l.1): the server sends a lean only
      // from a stake he knows of or his own sounding; the rest is unknown.
      if (st.leans) {
        const l = lean.get(s.cid);
        const k = l?.lean === 'for' || l?.lean === 'against' ? l.lean : 'unknown';
        const why = l?.why ? sentence(l.why) : 'You cannot tell how they lean.';
        marks.push(`<span class="ccw-mk ccw-lean ccw-lean-${k}" title="${esc(why)}">${LEAN_WORDS[k]}</span>`);
      }
      const v = this.hands.get(s.cid) ?? vote.get(s.cid)?.vote ?? ''; // a hand as it goes up, else the count's
      if (v && VOTE_WORDS[v]) marks.push(`<span class="ccw-mk ccw-vote ccw-vote-${v}">${VOTE_WORDS[v]}</span>`);
      const line = said.get(s.cid)?.line ?? '';
      // his tie to them, then his office at this table (inbox 11-26: "would be
      // nice if their roles were shown"; 11-30: "other roles, like mother, sister, wife")
      const roles = [s.kin, s.office].filter((r): r is string => !!r).map(cap).join(' · ');
      html += `<button type="button" class="ccw-seat${s.cid === this.addressed ? ' on' : ''}" data-act="address"` +
        ` data-cid="${esc(s.cid)}" title="${esc(`Address your next words to ${s.name}`)}">` +
        faceSlot(s.cid, s.name, 'sm') +
        `<span class="ccw-seat-tx"><span class="ccw-seat-nm">${esc(cap(s.name))}${s.cid === chair ? '<i> · in the chair</i>' : ''}</span>` +
        (roles ? `<span class="ccw-seat-of">${esc(roles)}</span>` : '') +
        `<span class="ccw-marks">${marks.join('')}</span>` +
        (line ? `<span class="ccw-said" title="${esc(line)}">${esc(`“${clipLine(line, 90)}”`)}</span>` : '') +
        '</span>' +
        // their dossier (bug inbox 11-30), as the parley rail's card has it; a
        // span, as a button may not hold a button - the click finds its data-act first
        `<span class="ccw-dos" role="button" data-act="dossier" data-cid="${esc(s.cid)}"` +
        ` title="${esc(`Open ${s.name}'s dossier`)}" aria-label="Open their dossier">${ico('scroll')}</span>` +
        '</button>';
    }
    if (!(st.seated ?? []).length) html += '<div class="lw-quiet">No one is seated yet.</div>';
    this.region(host, `${html}</div>`);
  }

  /** THE MATTER before the table: a case's file (the board, no press or
   *  put-to: those are a talk's), else the matter's card. */
  private paintMatter(): void {
    const host = this.q('.ccw-matter');
    const st = this.st;
    if (!host || !st || !this.isOpen()) return;
    const m = st.matter_card ?? null;
    const id = m?.id || st.matter_id || st.matter || '';
    const caseId = m ? caseIdOf(m) : '';
    let html = '';
    if (m && caseId) {
      const f = this.cv.files.get(caseId);
      if (f) {
        this.tableCourses(st);
        html = `${caseHead(f, m.source_label || '', m.line)}${this.cv.bodyHtml(caseId, f)}</div>`;
      } else if (f === undefined) {
        void this.cv.loadFile(caseId); // once - loadFile guards
        html = `<div class="lw-blank mw-quietpage">${ico('lozenge')}<div>The clerks bring the file…</div></div>`;
      }
    }
    this.region(host, html || this.matterHtml(st, m), id === this.matterShown);
    this.matterShown = id;
  }

  /** crime-flow E4: the courses the table may take on the case NOW (the strip's own choices, by
   *  course), or none with why: only in the matter's discussion, and only with the strip's acts. */
  private tableCourses(st: CouncilStatePayload): void {
    const phase = st.phase || (st.motion ? 'debate' : 'matter');
    const courses = [...new Set((st.matter_choices ?? [])
      .map((c) => String((c as { course?: unknown }).course ?? '')).filter(Boolean))];
    this.cv.tableCourses = this.canAct && phase === 'matter' ? courses : [];
    this.cv.tableWhy = !this.canAct ? 'Only from the board can a course be put to the table.'
      : phase === 'debate' || phase === 'dividing' ? 'A motion stands before the table: count the hands, decide it, or take it back to discussion first.'
        : phase === 'counted_pending' ? 'The table has voted: accept the vote or overrule it first.'
          : courses.length ? '' : 'The table has no course on this case open just now.';
  }

  /** A turn passed (the step or its count moved): the case before the table
   *  is read again - a turn may have added testimony. */
  private rereadFile(): void {
    const st = this.st;
    const caseId = st?.matter_card ? caseIdOf(st.matter_card) : '';
    const sig = `${caseId}|${st?.phase ?? ''}|${st?.turns_in_phase ?? ''}`;
    if (sig === this.fileSig) return;
    this.fileSig = sig;
    this.cv.keepOnly(caseId);
    if (caseId && this.cv.files.has(caseId)) void this.cv.loadFile(caseId, true);
  }

  /** The matter's page - the Matters window's own (matterPageView.ts), with
   *  what the sitting adds: its facts, and the table's leans in Who stands
   *  where. No verbs (the step controls below are his acts here), and a door
   *  to the whole matter in Before You. */
  private matterHtml(st: CouncilStatePayload, m: Matter | null): string {
    const title = (m?.line || st.matter || '').trim();
    if (!title) {
      return `<div class="lw-blank mw-quietpage">${ico('council')}<div>${esc(
        `${cap(st.chair?.name || 'The chair')} holds the chair. The floor is open: speak, or raise a matter.`)}</div></div>`;
    }
    // Before the table, it is set aside no longer; with no card, the bare line.
    const page: PageMatter = m
      ? { ...m, id: m.id || st.matter_id || '', line: title, deferred_until: 0 }
      : { id: st.matter_id || '', line: title, verbs: [], source_label: 'Before the council', glyph: 'council' };
    page.facts = st.matter_facts ?? [];
    // NOTHING HE COULD NOT KNOW (plan 10l.1): every seat, its lean only as the server sends it.
    if (st.leans) {
      const lean = new Map(st.leans.filter((l) => l && l.cid).map((l) => [l.cid, l]));
      page.leans = (st.seated ?? []).filter((s) => s?.cid).map((s) => ({
        cid: s.cid, name: s.name, lean: lean.get(s.cid)?.lean ?? 'unknown', why: lean.get(s.cid)?.why ?? '',
      }));
    }
    return matterPage(page, {
      head: (i, t, c, inf) => this.head(i, t, c, inf), note: () => '', today: 0, open: '', verbs: false, beforeYou: true,
    });
  }

  /** THE MINUTES OF THE LAST SITTING (WP-MINUTES): its day and room, the
   *  chair and who sat, each matter - what was moved, the verdict, who stood
   *  where - then the clerk's words once they have landed. */
  private paintMinutes(): void {
    const host = this.q('.ccw-mins-body');
    if (!host) return;
    const m = this.minutes;
    if (m === undefined) {
      this.region(host, '<div class="lw-quiet">The clerk finds the book…</div>');
      return;
    }
    if (!m) {
      this.region(host, '<div class="lw-quiet">No sitting of this council has been minuted yet.</div>');
      return;
    }
    const names = (xs: string[] | undefined): string => (xs ?? []).filter(Boolean).map((n) => cap(n)).join(', ');
    const when = m.day ? `${m.day} ${m.month ?? ''} ${m.year ?? ''}`.trim() : '';
    let html = `<div class="ccw-mins-when">${esc([when, m.title ? cap(m.title) : ''].filter(Boolean).join(' · '))}</div>`;
    if (m.chair) html += `<div class="ccw-mins-row"><span class="ccw-mins-k">In the chair</span>${esc(cap(m.chair))}</div>`;
    if (m.sat?.length) html += `<div class="ccw-mins-row"><span class="ccw-mins-k">Sat</span>${esc(names(m.sat))}</div>`;
    const items = (m.items ?? []).filter((it) => it && (it.motion || it.matter));
    for (const it of items) {
      const moved = (it.motion || it.matter || '').trim();
      const v = it.verdict || '';
      const word = (MINUTE_VERDICT[v] ?? cap(v)) + (it.by_lord ? " by the lord's own word" : '')
        + (it.casting === 'lord' ? " on the lord's casting vote, the table even"
          : it.casting === 'chair' ? " on the chair's casting vote, the table even" : '');
      const hands = [
        it.for?.length ? `For: ${names(it.for)}` : '',
        it.against?.length ? `Against: ${names(it.against)}` : '',
        it.abstained?.length ? `Abstained: ${names(it.abstained)}` : '',
      ].filter(Boolean);
      html += '<div class="ccw-mins-item">' +
        (it.matter && it.motion && norm(it.matter) !== norm(it.motion)
          ? `<div class="ccw-mins-matter">${esc(sentence(cap(it.matter)))}</div>` : '') +
        `<div class="ccw-mins-motion">${esc(sentence(cap(moved)))}</div>` +
        `<div class="ccw-mins-verdict ccw-mins-v-${esc(v || 'none')}">${esc(word)}` +
        (it.advised ? '<i> · the table’s advice, laid before you</i>' : '') + '</div>' +
        (hands.length ? `<div class="ccw-mins-hands">${esc(hands.join(' · '))}</div>` : '') +
        '</div>';
    }
    if (!items.length) html += '<div class="lw-quiet">Nothing was put to the table.</div>';
    const text = (m.text ?? '').trim();
    if (text) {
      // a sitting he did not sit is told in the chair's letter, its note the words
      const whose = items.length && items.every((it) => it.advised) ? 'From the chair’s letter' : 'The clerk’s account';
      html += `<div class="ccw-mins-text"><span class="ccw-mins-k">${whose}</span>${text.split(/\n\s*\n/).map((p) => `<p>${esc(p.trim())}</p>`).join('')}</div>`;
    }
    this.region(host, html);
  }

  // -------------------------------------------------------------------------
  // Acts
  // -------------------------------------------------------------------------

  /** The case before the table, with its file read (null: none). */
  private shownCase(): ShownCase | null {
    const m = this.st?.matter_card;
    const caseId = m ? caseIdOf(m) : '';
    const f = caseId ? this.cv.files.get(caseId) : null;
    return caseId && f ? { caseId, f } : null;
  }

  protected onAct(_el: HTMLElement, d: DOMStringMap): void {
    // The case board's acts (C5d): his marks and ties, as in the Matters window.
    if (this.cv.act(d, this.shownCase())) return;
    switch (d.act) {
      case 'address':
        if (d.cid) this.onAddress(d.cid);
        return;
      case 'give-floor':
        if (d.cid) this.onGiveFloor(d.cid);
        return;
      case 'dossier':
        if (d.cid) this.onDossier(d.cid);
        return;
      case 'next': {
        // Read against the state NOW: the step must still allow it, and the
        // item still wait (not before the table, set aside or taken up).
        const st = this.st;
        const a = (st?.agenda ?? []).find((x) => x.matter_id === d.id);
        if (!st || !a || !this.canAct || !councilGates(st).next_matter || agendaState(st, a) !== 'wait') {
          this.paint();
          return;
        }
        // The strip's own chooser chip (DialoguePanel.setCouncil, Step 5).
        this.onArm(councilToken('next_matter', st, {
          matter_id: a.matter_id, label: `Next matter › ${a.line}`, sendLabel: 'Next matter', hint: a.line,
        }));
        return;
      }
      case 'before-you':
        window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: d.id ? { id: d.id } : {} }));
        return;
    }
  }
}
