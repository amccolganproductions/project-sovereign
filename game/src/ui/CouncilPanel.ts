import type {
  CouncilBook,
  CouncilCandidates,
  CouncilMissionKind,
  CouncilSeat,
  ChipMenu,
  HeraldState,
  MatchCandidates,
  PlayerHud,
  SpyAgentView,
  SpyStaffView,
  SpyWorkSub,
  StatecraftActBody,
  StatecraftResult,
} from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { openLetterGate } from '../net/officerProposals';
import { FolioWindow, cap, cleanStyle, dateText, days, esc, faceSlot, ico, sentence } from './folioWindow';
import { sortByLabel } from './listToolbar';
import { openAnswerByLetter, pageLine, ridingWords } from './orderByLetter';
import { mapPickSession, requestCountyMapPick, type MapPickTarget } from '../core/mapPickSession';

type TargetSort = 'nearest' | 'az' | 'odds';
const ODDS_RANK: Record<string, number> = {
  'all but certain': 0, likely: 1, 'an even chance': 2,
  'less than even': 3, unlikely: 4, 'a forlorn hope': 5,
};

/** The seat holder's pronouns. Every line of this window said he/his/him, so a woman in the seat read
 *  "At home, he watches the court" (bug inbox 11-03); the book now sends the holder's gender. Unknown
 *  reads as before. Agents and informers abroad keep the old words: their sex is not sent. */
function pronouns(h: { gender?: string } | null | undefined): { he: string; his: string; him: string; He: string; His: string } {
  return /^f/i.test(h?.gender ?? '')
    ? { he: 'she', his: 'her', him: 'her', He: 'She', His: 'Her' }
    : { he: 'he', his: 'his', him: 'him', He: 'He', His: 'His' };
}

/** bf1107 H-UI-1 (user 11-06: "Here is another 'he'" - "He is already about another matter" under
 *  a spymaster who is a woman): the server's why-not words for a seat's matter are said of the
 *  holder; for a woman in the seat they read she/her, whatever the server still writes. A man's
 *  (or an unknown) holder's words pass untouched. */
function holderWords(text: string | null | undefined, h: { gender?: string } | null | undefined): string {
  const t = text ?? '';
  if (!/^f/i.test(h?.gender ?? '')) return t;
  return t
    .replace(/\bHe\b/g, 'She').replace(/\bhe\b/g, 'she')
    .replace(/\bHis\b/g, 'Her').replace(/\bhis\b/g, 'her')
    .replace(/\bHim\b/g, 'Her').replace(/\bhim\b/g, 'her')
    .replace(/\bhimself\b/g, 'herself');
}

/** bf1107 H-REQ-1 (user 11-06: "these faces need to open the dossier on the skills page"): a
 *  candidate's face in the lists of who may serve is a door to their dossier, opened on its
 *  Standing leaf (the skills). The Appoint / Take onto the staff chips are untouched. */
function candFace(cid: string, name: string): string {
  return `<button type="button" class="cw-facebtn" data-act="dossier" data-tab="standing" data-cid="${esc(cid)}"` +
    ` title="${esc(`${name}: open the dossier, on the skills`)}" aria-label="${esc(`Open ${name}'s dossier`)}">` +
    `${faceSlot(cid, name)}</button>`;
}

/**
 * THE COUNCIL (realm statecraft 2.2/2.3) — N, the HUD's Council tab, and the
 * doors from the Rulers window ("send an embassy", "set a spy") and the
 * Military book (the claims errands).
 *
 *   LEFT PAGE  — the six seats (the Captain of the Guard the sixth since
 *                Knights II K5): each holder's face, his seat, his skill in
 *                word and number, where he is; the resident envoys; the
 *                lord's liege (the card that stood atop the old HUD list);
 *                the council's tidings.
 *   RIGHT PAGE — the chosen seat: his skill, his regard of the lord (the
 *                WORD only — no numeric regard in lists), his present matter
 *                (days left, the odds as a word, the recall), his standing
 *                duty, and every matter he could be sent on with its targets
 *                and their odds; or the envoys: those abroad (recall), and
 *                whom to post where, up to the house's three.
 *
 * Every act posts to /api/statecraft/act (start_mission, recall_mission,
 * post_envoy, recall_envoy) and the book is read again. A recall rides by
 * post: the answer says when it arrives, and the matter runs on until then.
 *
 * HIRE AND FIRE (2.5): each seat's "Appoint…" opens the souls who may take
 * it (appoint_candidates: the seat's skill only as the lord knows it, else
 * "untried"; a sitting councillor offered as a swap), one click to swear
 * him; "Dismiss" is armed two-step. A seat that falls empty (a dismissal,
 * a death, a wedding away) stays empty until the lord names someone to it;
 * nothing fills it behind his back. A man away about a matter can
 * be neither moved nor put out until he is home.
 */

/** A lodged seeker the lord has heard of (seekers epic): the dossier's own
 *  "Seeking service" standing, worn beside his name in an appointment list. */
const SEEKING_PILL = '<span class="rw-badge cw-seekpill">Seeking service</span>';

type Pick = { kind: 'seat'; seat: string } | { kind: 'envoys' } | { kind: 'herald' };

const SEAT_LABEL: Record<string, string> = {
  chancellor: 'Chancellor',
  marshal: 'Marshal',
  steward: 'Steward',
  spymaster: 'Spymaster',
  chaplain: 'Chaplain',
  // Knights II K5: the sixth seat (council_engine.SEATS).
  captain: 'Captain of the Guard',
};

const SEAT_ICON: Record<string, string> = {
  chancellor: 'scroll',
  marshal: 'swords',
  steward: 'coffers',
  spymaster: 'sneak',
  chaplain: 'council',
  captain: 'keep',
};

const PHASE_WORDS: Record<string, string> = {
  'on the road': 'on the road',
  'at their court': 'at their court',
  'at work': 'about it at home',
  recalling: 'a recall is on the road',
  caught: 'held at a foreign court',
  // officer_missions._phase names a caught officer 'held'
  held: 'held at a foreign court',
};

/** Matters an officer works AT HOME (officer_missions.HOME_KINDS that the
 *  book offers): no realm to choose, no road - one chip starts it, and a
 *  running one is stood down, not recalled by rider. Not "Errands abroad". */
const HOME_KINDS = new Set(['investigate_court', 'inquire']);

/** C6: how a task came out, as the lord is told it. */
const RESULT_WORD: Record<string, string> = {
  success: 'it went well',
  partial: 'it went in part',
  failure: 'it came to nothing',
};
/** C6a: an informer's station in the house he betrays. */
const STATION_WORD: Record<string, string> = {
  low: 'A servant',
  mid: 'One of the household',
  high: 'One close to the head of the house',
};
const INFORMER_STATE: Record<string, string> = {
  sounding: 'a go-between sounds out the informer',
  active: 'sends you word',
  paused: 'lies quiet for now',
  caught: 'taken',
  defected: 'gone over to them',
};
const SPY_WORK_CHOICES: readonly [SpyWorkSub, string][] = [
  ['', 'Auto'], ['armoury', 'Armoury'], ['stables', 'Stables'],
  ['barracks', 'Barracks'], ['granary', 'Granary'], ['walls', 'Walls'],
];
const SPY_WORK_LABEL: Record<string, string> = {
  armoury: 'armoury', stables: 'stables', barracks: 'barracks', granary: 'granary', walls: 'walls',
};
const isSpyWorkSub = (v: string | undefined): v is SpyWorkSub =>
  v === '' || v === 'armoury' || v === 'stables' || v === 'barracks' || v === 'granary' || v === 'walls';
const SPY_TASK_TIP: Record<string, string> = {
  sabotage_stores: 'Spoil or burn stored castle grain (and rattle a besieging camp).',
  sabotage_works: 'Damage military works (armoury, stables, barracks, granary, or walls).',
  foment_graft: 'Inflame corruption and unrest while siphoning coin from their chest.',
};
const ENVOY_TASK_LABEL: Record<string, string> = {
  sow_discord: 'Sow discord',
  suborn_vassal: 'Suborn vassal',
};
const ENVOY_TASK_DESC: Record<string, string> = {
  sow_discord: 'Turns this court against its chief ally or liege; exposure brings a charge of slander.',
  suborn_vassal: 'Undermines a vassal’s fealty to their liege and weakens musters; exposure brings a charge of bribery.',
};
const NUMBER_WORDS = ['none', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];
const numberWord = (n: number): string => NUMBER_WORDS[n] ?? String(n);

/** An empty seat's line. Since 2026-10-19 the lord's empty seat is never
 *  filled behind his back (council_engine.ensure_council): it waits for his
 *  Appoint. grace_days is always 0 now; the field is kept for old payloads. */
function graceText(_s: CouncilSeat): string {
  return 'Empty — it waits for you to name someone';
}

export interface CouncilLinks {
  /** bf1107 H-REQ-1: `tab` opens the dossier on that leaf (the candidates' faces: 'standing'). */
  dossier?: (cid: string, tab?: 'standing') => void;
  /** The Rulers window at a realm ('@liege' = the lord's liege's realm). */
  rulers?: (ident: string) => void;
  /** The Prisoners window. */
  prisoners?: () => void;
  /** Before You — the docket (matters epic): council business lives there. */
  matters?: () => void;
  /** The Deeds window: a deed is cried from its own sheet (deed reactions P6). */
  deeds?: () => void;
}

type FixtureHost = Window & {
  __councilOpen?: (o?: { seat?: string; kind?: string; target?: string }) => void;
  __councilFixture?: (
    book: CouncilBook,
    o?: { seat?: string; envoys?: boolean; herald?: HeraldState | null; heraldPage?: boolean; heraldList?: boolean },
  ) => void;
};

export class CouncilPanel extends FolioWindow {
  links: CouncilLinks = {};
  /** Matters falling due this week - the HUD badge's count, said on the docket button so the
   *  badge's '1' points somewhere (report 20261104-002410). */
  private dueSoon = 0;

  setDueSoon(n: number): void {
    const v = Math.max(0, n | 0);
    if (v === this.dueSoon) return;
    this.dueSoon = v;
    if (this.book && this.isOpen()) this.paintLeft();
  }

  private book: CouncilBook | null = null;
  private bookFailed = false;
  private liege: PlayerHud['liege'] = null;
  private pick: Pick = { kind: 'seat', seat: 'chancellor' };
  /** The target chosen for each matter, by kind. */
  private readonly targetOf = new Map<string, string>();
  private readonly targetSort = new Map<string, TargetSort>();
  private envoyCid = '';
  private envoyCourt = '';
  /** A target asked for by another window that this book does not offer. */
  private askedFor: { kind: string; target: string } | null = null;
  /** The seat whose Appoint list is open ('' = none), and the list. */
  private appointSeat = '';
  private cands: CouncilCandidates | null = null;
  private candsFailed = false;
  /** THE HERALD (deed reactions P6): a household office beside the seats -
   *  read with the book; null while unread or on an older server. */
  private herald: HeraldState | null = null;
  private heraldListOpen = false;
  // ---- C6: the spymaster's staff ------------------------------------------
  /** Placing a rostered agent: who, where, what (plus ledger/muster_roll or work sub-target). */
  private spyPlace: { agent: string; court: string; task: string; target: 'ledger' | 'muster_roll'; work: SpyWorkSub } = {
    agent: '', court: '', task: '', target: 'ledger', work: '',
  };
  /** New orders for one agent abroad (his id), the task chosen (plus book/work sub-target). */
  private spyOrder: { agent: string; task: string; target: 'ledger' | 'muster_roll'; work: SpyWorkSub } | null = null;
  /** The court an informer is to be sounded out at. */
  private infCourt = '';
  /** A court asked for by the Rulers window ("Set a spy"). */
  private spyAsked = '';
  // ---- C6: envoy tasks --------------------------------------------------------
  /** The task being written for one envoy abroad; `from` is the purse a
   *  gift comes from - the lord chooses it each time, never defaulted. */
  private envTask: {
    envoy: string; task: string; target: string; gift: number; from: '' | 'title' | 'purse'; ours: string; theirs: string;
    /** Answering his 'shall I go on?' rather than a fresh order. */
    answer?: boolean;
  } | null = null;
  private matchFor: { tid: string; c: MatchCandidates | null; failed: boolean } | null = null;
  /** C6 carriers.tidings_for: councillors holding a report he has not yet
   *  asked to hear (the chip menu's list, read with the book). */
  private tidings: NonNullable<ChipMenu['tidings']> = {};

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'council-panel', prefix: 'cw', label: 'The council', kicker: 'The Council' });
    const host = window as FixtureHost;
    host.__councilOpen = (o) => this.open(o);
    host.__councilFixture = (book, o) => {
      this.show();
      this.seq++;
      this.book = book;
      this.bookFailed = false;
      if (o?.herald !== undefined) this.herald = o.herald;
      if (o?.envoys) this.pick = { kind: 'envoys' };
      else if (o?.heraldPage) {
        this.pick = { kind: 'herald' };
        this.heraldListOpen = !!o.heraldList;
      } else if (o?.seat) this.pick = { kind: 'seat', seat: o.seat };
      this.paint();
    };
  }

  toggle(): void {
    if (mapPickSession.active) { mapPickSession.cancel(); return; }
    if (this.isOpen()) this.close(); else this.open();
  }

  /** Open at a seat, a matter and its target pre-chosen (the Rulers
   *  window's "send an embassy" / "set a spy", the Military book). */
  open(o?: { seat?: string; kind?: string; target?: string; envoys?: boolean; herald?: boolean }): void {
    if (!this.api) return;
    if (mapPickSession.active) mapPickSession.cancel();
    this.show();
    if (o?.envoys) this.pick = { kind: 'envoys' };
    else if (o?.herald) {
      this.pick = { kind: 'herald' };
      this.heraldListOpen = true;
    } else if (o?.seat) this.pick = { kind: 'seat', seat: o.seat };
    this.askedFor = null;
    this.spyAsked = '';
    if (o?.kind === 'spy_on_realm' && o.target) {
      // C6: the travelling spy gave way to the spymaster's staff - "Set a
      // spy" opens his staff page with that court already chosen.
      this.pick = { kind: 'seat', seat: 'spymaster' };
      this.spyPlace.court = o.target;
      this.infCourt = o.target;
      this.spyAsked = o.target;
    } else if (o?.kind && o.target) {
      this.targetOf.set(o.kind, o.target);
      this.askedFor = { kind: o.kind, target: o.target };
    }
    const mine = ++this.seq;
    this.paint();
    void this.load(mine);
  }

  private async load(mine = this.seq): Promise<void> {
    if (!this.api) return;
    const api = this.api;
    try {
      const [b, hud, he, cm] = await Promise.all([
        api.councilBook(),
        api.playerHud().catch((): null => null),
        api.herald().catch((): null => null),
        api.parleyChipMenu().catch((): null => null),
      ]);
      if (mine !== this.seq) return;
      this.tidings = cm?.tidings ?? {};
      this.book = b;
      this.bookFailed = !!b.error && !b.seats.length;
      if (hud) this.liege = hud.liege;
      this.herald = he;
    } catch (err) {
      console.warn('[council] book unread:', err);
      if (mine !== this.seq) return;
      this.bookFailed = !this.book;
    }
    this.paint();
    // Opened for a matter (the Rulers window's "send an embassy"): bring it
    // into view, its court already chosen.
    const ask = this.askedFor;
    if (ask) {
      this.q(`.cw-matter[data-kind="${CSS.escape(ask.kind)}"]`)?.scrollIntoView({ block: 'start' });
      this.q('.cw-matter[data-kind] .cw-target.active')?.scrollIntoView({ block: 'nearest' });
    }
    if (this.spyAsked) {
      this.q('.cw-spyplace')?.scrollIntoView({ block: 'start' });
      this.spyAsked = '';
    }
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private seat(name: string): CouncilSeat | null {
    return this.book?.seats.find((s) => s.seat === name) ?? null;
  }

  private paint(): void {
    if (!this.isOpen()) return;
    this.paintSub();
    this.paintLeft();
    this.paintRight();
  }

  private paintSub(): void {
    const b = this.book;
    if (!b) {
      this.setSub(this.bookFailed ? 'The council’s roll cannot be found just now' : 'Calling the council…');
      return;
    }
    const filled = b.seats.filter((s) => s.holder).length;
    const away = b.seats.filter((s) => s.task || (s as CouncilSeat & { away_status?: string }).away_status).length;
    const bits = [`${filled} of ${b.seats.length || 6} seats filled`];
    if (away) bits.push(`${away} about a matter`);
    const env = b.envoys?.abroad.length ?? 0;
    if (env) bits.push(`${env} envoy${env === 1 ? '' : 's'} abroad`);
    this.setSub(bits.join(' · '));
  }

  private paintLeft(): void {
    const b = this.book;
    if (!b) {
      this.paintPage('left', `<div class="lw-wait">${this.bookFailed ? 'The council’s roll cannot be found just now.' : 'Calling the council…'}</div>`);
      return;
    }
    // The council's BUSINESS - what waits on the lord and what is on the
    // agenda - lives in the docket (matters epic, A4.3: N leads to it).
    let html = this.links.matters
      ? `<button type="button" class="fo-btn cw-docket${this.dueSoon ? ' cw-docket-due' : ''}" data-act="matters">${ico('lozenge')}<span>Before you — the matters and the agenda</span>` +
        (this.dueSoon ? `<span class="cw-due">${this.dueSoon === 1 ? 'one falls due this week' : `${this.dueSoon} fall due this week`}</span>` : '') +
        '</button>'
      : '';
    html += `<section class="lw-sec">${this.head('council', 'The seats')}`;
    if (!b.seats.length) {
      html += '<div class="lw-quiet">You keep no council yet.</div>';
    }
    for (const s of b.seats) {
      const on = this.pick.kind === 'seat' && this.pick.seat === s.seat;
      const h = s.holder;
      const awayStatus = ((s as CouncilSeat & { away_status?: string }).away_status ?? '').trim();
      const where = awayStatus
        ? awayStatus
        : s.task
          ? `${s.task.label}${s.task.target_name ? ` · ${cleanStyle(s.task.target_name)}` : ''}`
          : h
            ? cap(s.duty)
            : graceText(s);
      // A word, never the number (user, 2026-10-18: a skill is a feeling).
      const skill = s.skill ? cap(s.skill.word) : '';
      html +=
        `<button type="button" class="lw-row cw-seat${on ? ' on' : ''}${h ? '' : ' cw-empty'}" data-act="seat" data-seat="${esc(s.seat)}">` +
        (h ? faceSlot(h.cid, h.name) : `<span class="cw-noface">${ico(SEAT_ICON[s.seat] ?? 'council')}</span>`) +
        `<span class="lw-rn"><span class="lw-name">${esc(SEAT_LABEL[s.seat] ?? cap(s.seat))}</span>` +
        `<span class="cw-who">${esc(h ? h.name : 'The seat stands empty')}</span>` +
        (awayStatus ? `<span class="rw-badge cw-awaybadge">${esc(awayStatus)}</span>` : '') +
        `<span class="lw-role">${esc([skill, where].filter(Boolean).join(' — '))}</span></span>` +
        (s.task || awayStatus ? `<span class="cw-away" title="${esc(awayStatus || (s.task ? (PHASE_WORDS[s.task.phase] ?? s.task.phase) : ''))}">${ico('travel')}</span>` : '') +
        // C6: he holds word for the lord that he has not asked to hear
        (h && this.tidings[h.cid] ? `<span class="cw-away cw-tide" title="${esc(`${h.name} holds word for you. Speak with ${pronouns(h).him} and ask to hear it.`)}">${ico('letter')}</span>` : '') +
        '</button>';
    }
    html += '</section>';

    // The resident envoys.
    const env = b.envoys;
    if (env) {
      const on = this.pick.kind === 'envoys';
      html +=
        `<section class="lw-sec">${this.head('post', 'Resident envoys', `${env.abroad.length} of ${env.max}`)}` +
        `<button type="button" class="lw-row cw-envrow${on ? ' on' : ''}" data-act="envoys">` +
        `<span class="cw-noface">${ico('post')}</span>` +
        `<span class="lw-rn"><span class="lw-name">${env.abroad.length ? esc(env.abroad.map((e) => cleanStyle(e.court)).join(', ')) : 'None abroad'}</span>` +
        `<span class="lw-role">${esc(env.abroad.length ? `${env.abroad.length} at foreign courts` : env.available ? 'A household soul may be posted' : sentence(env.why_not))}</span></span>` +
        '</button></section>';
    }

    // THE HERALD (deed reactions P6): a household office, not a council
    // seat - appointed here, beside the seats and the envoys.
    const he = this.herald;
    if (he) {
      const on = this.pick.kind === 'herald';
      const h = he.herald;
      const line = !h
        ? 'No herald sits — appoint one'
        : he.cry
          ? `Out on a cry at ${he.cry.place_name}`
          : h.free
            ? 'At court, ready to ride'
            : sentence(h.why || 'away');
      html +=
        `<section class="lw-sec">${this.head('banner', 'Your herald')}` +
        `<button type="button" class="lw-row cw-seat cw-heraldrow${on ? ' on' : ''}${h ? '' : ' cw-empty'}" data-act="herald">` +
        (h ? faceSlot(h.cid, h.name) : `<span class="cw-noface">${ico('banner')}</span>`) +
        '<span class="lw-rn"><span class="lw-name">Herald</span>' +
        `<span class="cw-who">${esc(h ? h.name : 'The office stands empty')}</span>` +
        `<span class="lw-role">${esc(line)}</span></span>` +
        (he.cry ? `<span class="cw-away" title="On the road">${ico('travel')}</span>` : '') +
        '</button></section>';
    }

    // The liege: he stands apart from the council he does not sit on.
    const lg = this.liege;
    html += `<section class="lw-sec">${this.head('sceptre', 'Your liege')}`;
    if (lg?.id) {
      html +=
        '<div class="lw-row cw-liege">' +
        faceSlot(lg.id, lg.name ?? '?') +
        `<span class="lw-rn"><span class="lw-name">${esc(lg.name ?? 'Unknown')}</span><span class="lw-role">${esc(lg.realm ?? '')}</span></span>` +
        '</div>' +
        '<div class="tp-chips cw-liegechips">' +
        (this.links.dossier ? `<button type="button" class="tp-chip" data-act="dossier" data-cid="${esc(lg.id)}">Dossier</button>` : '') +
        (this.links.rulers ? '<button type="button" class="tp-chip" data-act="liege-realm">Liege’s realm</button>' : '') +
        '</div>';
    } else {
      html += '<div class="lw-quiet">You answer to no liege.</div>';
    }
    html += '</section>';

    // Tidings — newest first (council + dungeon, OI-2958).
    const seen = new Set<string>();
    const tid: string[] = [];
    for (const line of [...(b.tidings ?? []), ...(b.dungeon_tidings ?? [])].reverse()) {
      const s = line?.trim();
      if (!s || seen.has(s)) continue;
      seen.add(s);
      tid.push(s);
      if (tid.length >= 8) break;
    }
    html += `<section class="lw-sec">${this.head('scroll', 'Tidings')}`;
    html += tid.length
      ? `<ul class="cw-tidings">${tid.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>`
      : '<div class="lw-quiet">No word from the council’s errands.</div>';
    if (this.links.prisoners) {
      html += `<button type="button" class="fo-btn cw-prisoners" data-act="prisoners">${ico('door')}<span>The prisoners</span></button>`;
    }
    html += '</section>';
    this.paintPage('left', html);
  }

  private paintRight(): void {
    const b = this.book;
    if (!b) {
      this.paintPage('right', `<div class="lw-blank">${ico('council')}<div>${this.bookFailed ? 'The council’s roll cannot be found just now.' : 'Calling the council…'}</div></div>`, false);
      return;
    }
    if (this.pick.kind === 'envoys') {
      this.paintPage('right', this.envoysPage(b));
      return;
    }
    if (this.pick.kind === 'herald') {
      this.paintPage('right', this.heraldPage());
      return;
    }
    const s = this.seat(this.pick.seat) ?? b.seats[0] ?? null;
    if (!s) {
      this.paintPage('right', `<div class="lw-blank">${ico('council')}<div>You keep no council yet. Name souls to its seats, and they will sit.</div></div>`, false);
      return;
    }
    this.paintPage('right', this.seatPage(s));
  }

  private seatPage(s: CouncilSeat): string {
    const h = s.holder;
    const label = SEAT_LABEL[s.seat] ?? cap(s.seat);
    let html =
      '<div class="lw-thead cw-thead">' +
      (h ? faceSlot(h.cid, h.name, 'lg') : `<span class="cw-noface cw-noface-lg">${ico(SEAT_ICON[s.seat] ?? 'council')}</span>`) +
      `<div class="lw-tn"><div class="cw-seatname">${esc(label)}</div>` +
      `<div class="lw-tname">${esc(h ? h.name : 'The seat stands empty')}</div>` +
      (h && s.regard ? `<div class="lw-ttitle">${esc(cap(s.regard.word))}</div>` : '') +
      '</div>' +
      (h && this.links.dossier ? `<button type="button" class="fo-btn" data-act="dossier" data-cid="${esc(h.cid)}">${ico('known')}<span>Dossier</span></button>` : '') +
      '</div>';
    html += this.hireChips(s);
    html += '<div class="cw-leaf fw-scroll">';
    if (this.appointSeat === s.seat) html += this.candidatesHtml(s);

    if (!h) {
      html +=
        `<div class="lw-blank cw-emptyseat">${ico(SEAT_ICON[s.seat] ?? 'council')}<div>No one sits as ${esc(label.toLowerCase())}. Until one does, its matters wait and its duty lapses.</div>` +
        `<div class="cw-grace">${esc(graceText(s))}.</div></div>` +
        this.watchHtml(s) +
        // agents already abroad outlive an empty seat: they are still his
        (s.seat === 'spymaster' ? this.staffHtml(s) : '') +
        '</div>';
      return html;
    }

    const p = pronouns(h);
    // The skill and the duty.
    html += '<section class="cw-sec">';
    if (s.skill) {
      html +=
        `<div class="cw-skill"><span class="cw-skill-n">${esc(cap(s.skill.name))}</span>` +
        `<span class="cw-skill-w">${esc(cap(s.skill.word))}</span></div>`;
    }
    const awayStatus = ((s as CouncilSeat & { away_status?: string }).away_status ?? '').trim();
    html +=
      `<div class="cw-duty">${ico(s.on_duty && !awayStatus ? 'house' : 'travel')}<span>${esc(
        awayStatus ? awayStatus : s.on_duty ? `At home, ${p.he} ${s.duty}.` : sentence(s.duty),
      )}</span></div></section>`;
    html += this.watchHtml(s);

    // C6: word he holds for the lord, not yet asked for (the talk's chip).
    if (this.tidings[h.cid]) {
      const n = this.tidings[h.cid].count;
      html += `<div class="cw-why cw-strain cw-tidehint">${ico('letter')}<span>${esc(`${h.name} holds ${n === 1 ? 'a report' : 'reports'} for you from abroad. Speak with ${p.him} and ask to hear ${p.his} news.`)}</span></div>`;
    }

    // His present matter.
    const t = s.task;
    html += `<section class="cw-sec">${this.head('travel', `${p.His} present matter`)}`;
    if (!t) {
      html += `<div class="lw-quiet">${p.He} is about no matter of yours.</div>`;
    } else {
      const left =
        t.state === 'caught' || t.phase === 'held'
          ? '' // a prisoner abroad is home when he is ransomed, not soon
          : t.state === 'running' || t.phase === 'recalling'
          ? t.days_left > 0
            ? `${days(t.days_left)} left`
            : 'its end is near'
          : t.days_left > 0
            ? `home in ${days(t.days_left)}`
            : 'home soon';
      // A sweep of his own court names no realm and is stood down, not
      // recalled: he never left the keep (C3).
      const home = HOME_KINDS.has(t.kind);
      // bf1107 H-UI-2 (user 11-06: "'look into a matter' tells me nothing"): a tale looked into
      // names what and whom (missions_book sends a specific label and target_name); only the
      // sweep of the court, which has no target, keeps its bare label. Still stood down, not recalled.
      const showTarget = !!t.target_name && (!home || t.kind === 'look_into');
      html +=
        '<div class="cw-task">' +
        `<div class="cw-task-l">${esc(cap(t.label))}${showTarget ? ` — <b>${esc(cleanStyle(t.target_name))}</b>` : ''}</div>` +
        `<div class="lw-role">${esc([PHASE_WORDS[t.phase] ?? t.phase, left].filter(Boolean).join(' · '))}</div>` +
        (t.odds ? `<div class="cw-odds">The odds: <b>${esc(t.odds)}</b></div>` : '') +
        (t.can_recall
          ? `<div class="tp-chips cw-chips"><button type="button" class="tp-chip" data-act="recall" data-home="${home ? (t.kind === 'inquire' ? 'inquire' : '1') : ''}" data-id="${esc(t.mission_id)}">${home ? 'Stand down' : `Recall ${p.him}`}</button></div>`
          : t.phase === 'recalling'
            ? `<div class="lw-quiet">The recall is on the road; the matter runs on until it reaches ${p.him}.</div>`
            : '') +
        this.noteHtml(`recall:${t.mission_id}`) +
        '</div>';
    }
    html += '</section>';

    // The matters he works at home (C3: the spymaster's sweep of the court).
    const homeKinds = s.missions.filter((m) => HOME_KINDS.has(m.kind));
    const abroad = s.missions.filter((m) => !HOME_KINDS.has(m.kind));
    // a sweep already running is shown above as his present matter
    const homeShown = homeKinds.filter((m) => !(t && t.kind === m.kind));
    if (homeShown.length) {
      html += `<section class="cw-sec">${this.head('lantern', 'At your own court')}`;
      for (const m of homeShown) html += this.homeMissionHtml(s, m);
      html += '</section>';
    }
    // C6: the spymaster's staff - his agents abroad, his informers, who
    // else might serve. C5: his seat is the Intrigue Book's other door.
    if (s.seat === 'spymaster') {
      html += this.staffHtml(s);
      html += `<button type="button" class="fo-btn cw-deedsbtn" data-act="intrigue">${ico('sneak')}<span>Open the Intrigue Book</span></button>`;
    }
    // The matters he could be sent on.
    html += `<section class="cw-sec">${this.head('scroll', 'Errands abroad')}`;
    if (!abroad.length) html += `<div class="lw-quiet">${p.His} seat sends ${p.him} on no errand; ${p.he} serves at home.</div>`;
    for (const m of abroad) html += this.missionHtml(s, m);
    html += '</section></div>';
    return html;
  }

  /** The Captain of the Guard's seat (Knights II K5): how hard the watch is
   *  kept is set in the Military book, beside the household knights — one
   *  surface for the setting; this seat only points to it. */
  private watchHtml(s: CouncilSeat): string {
    if (s.seat !== 'captain') return '';
    return (
      `<section class="cw-sec">${this.head('lantern', 'The watch')}` +
      '<div class="cw-duty"><span>How hard the guard keeps watch on your seat is set in the Military book, beside your household knights.</span></div>' +
      '<div class="tp-chips cw-chips"><button type="button" class="tp-chip" data-act="watch">Set the watch…</button></div></section>'
    );
  }

  /** The seat's own chips: Appoint… (the list) and Dismiss (armed). A man
   *  away about a matter can be neither moved nor put out: the why instead. */
  private hireChips(s: CouncilSeat): string {
    const label = (SEAT_LABEL[s.seat] ?? cap(s.seat)).toLowerCase();
    const why = s.move_why ?? '';
    const open = this.appointSeat === s.seat;
    let html =
      '<div class="tp-chips cw-hire">' +
      `<button type="button" class="tp-chip${open ? ' active' : ''}" data-act="${open ? 'appoint-close' : 'appoint-open'}" data-seat="${esc(s.seat)}" ${why ? 'disabled' : ''}>` +
      `${open ? 'Close the list' : s.holder ? 'Appoint another…' : 'Appoint…'}</button>`;
    if (s.holder) {
      html += `<button type="button" class="tp-chip cw-dismiss" data-act="dismiss" data-seat="${esc(s.seat)}" ${why || this.busy ? 'disabled' : ''} title="${esc(`Put ${s.holder.name} out of the ${label}'s seat`)}">Dismiss</button>`;
    }
    html += '</div>';
    if (why) html += `<div class="cw-why cw-hirewhy">${esc(sentence(why))}</div>`;
    html += this.noteHtml(`dismiss:${s.seat}`) + this.noteHtml(`appoint:${s.seat}`);
    return html;
  }

  /** The souls who may take the seat, best known first, the untried after. */
  private candidatesHtml(s: CouncilSeat): string {
    const label = (SEAT_LABEL[s.seat] ?? cap(s.seat)).toLowerCase();
    const c = this.cands && this.cands.seat === s.seat ? this.cands : null;
    let html = `<section class="cw-sec cw-cands">${this.head('council', `Who may sit as ${label}`, c ? `${c.candidates.length + c.more}` : '')}`;
    if (!c) {
      html += `<div class="lw-quiet">${this.candsFailed ? 'The roll of the court cannot be found just now.' : 'Calling the court…'}</div></section>`;
      return html;
    }
    if (!c.candidates.length) {
      html += '<div class="lw-quiet cw-cands-none">No grown soul at your court may take this seat.</div></section>';
      return html;
    }
    const skill = cap(c.skill || '');
    html += '<div class="cw-candlist">';
    for (const p of c.candidates) {
      const sk = p.known && p.word ? `${skill} — ${p.word}` : `${skill} untried`;
      const swap = p.swap ? `swap with the ${(SEAT_LABEL[p.swap] ?? cap(p.swap)).toLowerCase()}` : '';
      html +=
        `<div class="lw-row cw-cand${p.why_not ? ' cw-cand-off' : ''}">` +
        candFace(p.cid, p.name) +
        `<span class="lw-rn"><span class="lw-name">${esc(p.name)}</span>` +
        `<span class="lw-role${p.known ? '' : ' cw-untried'}">${esc(sk)}</span>` +
        (p.seeking_service ? SEEKING_PILL : '') +
        (swap || p.why_not ? `<span class="cw-candnote">${esc(p.why_not ? sentence(p.why_not) : cap(swap))}</span>` : '') +
        '</span>' +
        `<button type="button" class="tp-chip cw-send" data-act="appoint" data-seat="${esc(s.seat)}" data-cid="${esc(p.cid)}" ${p.why_not || this.busy ? 'disabled' : ''}>${p.swap ? 'Swap' : 'Appoint'}</button>` +
        '</div>';
    }
    html += '</div>';
    if (c.more) html += `<div class="lw-quiet">…and ${c.more} more of the household, untried or less able.</div>`;
    html += '</section>';
    return html;
  }

  private async loadCandidates(seat: string): Promise<void> {
    if (!this.api) return;
    this.cands = null;
    this.candsFailed = false;
    this.paintRight();
    try {
      const r = await this.api.councilCandidates(seat);
      if (this.appointSeat !== seat) return;
      this.cands = r.ok ? r : null;
      this.candsFailed = !r.ok;
    } catch (err) {
      console.warn('[council] candidates unread:', err);
      if (this.appointSeat !== seat) return;
      this.candsFailed = true;
    }
    this.paintRight();
  }

  /** A matter worked at home (investigate_court): its one target is his
   *  own court, so there is nothing to choose - one chip starts it. The
   *  odds word is drawn against a fixed baseline (never a plot), so it says
   *  how able he is, not whether there is anything to find. */
  private homeMissionHtml(s: CouncilSeat, m: CouncilMissionKind): string {
    const cost = `${fmtLSD(m.cost_month)} a month`;
    let html =
      `<div class="cw-matter${m.available ? '' : ' cw-matter-off'}" data-kind="${esc(m.kind)}">` +
      `<div class="cw-matter-h"><span class="cw-matter-n">${esc(cap(m.label))}</span><span class="cw-cost">${esc(cost)}</span></div>`;
    if (!m.available) {
      html += `<div class="cw-why">${esc(sentence(holderWords(m.why_not, s.holder)))}</div></div>`;   // bf1107 H-UI-1
      return html;
    }
    const p = pronouns(s.holder);
    const home = m.targets[0];
    if (!home) {
      html += `<div class="cw-why">There is no court of yours for ${p.him} to watch.</div></div>`;
      return html;
    }
    const who = s.holder?.name ?? p.He;
    html +=
      `<div class="cw-duty"><span>${esc(`${who} sets ${p.his} informants among your household and listens for treason. ${p.He} stays at home, and ${p.his} watch on the gates and the cells is kept as before.`)}</span></div>` +
      '<div class="cw-go">' +
      `<span class="cw-go-l">${home.odds ? `How able ${p.he} is at it: ${esc(home.odds)}` : ''}</span>` +
      `<button type="button" class="tp-chip cw-send" data-act="start-home" data-kind="${esc(m.kind)}" data-id="${esc(home.id)}" ${this.busy ? 'disabled' : ''}>${esc(cap(m.label))}</button>` +
      '</div>' +
      this.noteHtml(`start:${m.kind}`) +
      '</div>';
    return html;
  }

  private missionHtml(s: CouncilSeat, m: CouncilMissionKind): string {
    const cost = `${fmtLSD(m.cost_month)} a month${m.travel ? ', and the road there' : ''}`;
    let html =
      `<div class="cw-matter${m.available ? '' : ' cw-matter-off'}" data-kind="${esc(m.kind)}">` +
      `<div class="cw-matter-h"><span class="cw-matter-n">${esc(cap(m.label))}</span><span class="cw-cost">${esc(cost)}</span></div>`;
    if (!m.available) {
      html += `<div class="cw-why">${esc(sentence(holderWords(m.why_not, s.holder)))}</div></div>`;   // bf1107 H-UI-1
      return html;
    }
    const p = pronouns(s.holder);
    const chosen = this.targetOf.get(m.kind) ?? '';
    const asked = this.askedFor && this.askedFor.kind === m.kind ? this.askedFor.target : '';
    if (asked && !m.targets.some((t) => t.id === asked)) {
      html += `<div class="cw-why">The realm you chose is not among the courts ${p.he} could reach.</div>`;
    }
    const sortKey = `m:${m.kind}`;
    html +=
      this.pickBarHtml(sortKey, m.targets.some((t) => !!t.odds), 'mission', m.kind, m.targets.length) +
      '<div class="tp-chips cw-targets">' +
      this.orderTargets(sortKey, m.targets)
        .map(
          (t) =>
            `<button type="button" class="tp-chip cw-target${t.id === chosen ? ' active' : ''}" data-act="target" data-kind="${esc(m.kind)}" data-id="${esc(t.id)}">` +
            `<span>${esc(cleanStyle(t.name))}</span>${t.odds ? `<span class="cw-todds">${esc(t.odds)}</span>` : ''}</button>`,
        )
        .join('') +
      '</div>';
    const pick = m.targets.find((t) => t.id === chosen);
    html +=
      '<div class="cw-go">' +
      (pick
        ? `<span class="cw-go-l">${esc(s.holder?.name ?? p.He)} to ${esc(cleanStyle(pick.name))}${pick.odds ? ` — the odds ${esc(pick.odds)}` : ''}</span>`
        : '<span class="cw-go-l cw-go-none">Choose the court.</span>') +
      `<button type="button" class="tp-chip cw-send" data-act="start" data-kind="${esc(m.kind)}" ${pick && !this.busy ? '' : 'disabled'}>Send ${p.him}</button>` +
      '</div>' +
      this.noteHtml(`start:${m.kind}`) +
      '</div>';
    return html;
  }

  // -------------------------------------------------------------------------
  // C6: the spymaster's staff (spy_staff.book_view)
  // -------------------------------------------------------------------------

  private staff(): SpyStaffView | null {
    const sp = this.book?.spies;
    return sp && Array.isArray(sp.agents) ? (sp as SpyStaffView) : null;
  }

  /** Where an agent stands, as the lord knows it - never ahead of the word
   *  that brings it (a finished task with no report come yet reads as work). */
  private agentWhere(a: SpyAgentView): string {
    const court = cleanStyle(a.target_name) || 'their court';
    const today = this.book?.day ?? 0;
    switch (a.state) {
      case 'roster':
        return 'At home, on your staff';
      case 'travelling': {
        const n = a.arrive_day && today ? a.arrive_day - today : 0;
        return `On the road to ${court}${n > 0 ? `, there in ${days(n)}` : ''}`;
      }
      case 'running':
        return `At ${court}; ${a.days_left > 0 ? `the report is due in ${days(a.days_left)}` : 'the report is due'}`;
      case 'awaiting_orders':
        return a.awaiting_ready
          ? `At ${court}; ${RESULT_WORD[a.last_result] ?? 'the task is done'} - it waits on your word`
          : `At ${court}; the task should be done, but no word of it has come yet`;
      case 'recalling':
        return `At ${court}; your recall rides after the agent`;
      case 'riding_home':
        return `Riding home from ${court}`;
      case 'caught':
        return `Taken at ${court}`;
      case 'defected':
        return `Gone over to ${court}`;
      default:
        return sentence(a.state);
    }
  }

  /** THE STAFF (C6a): the span in words, those abroad with their task, the
   *  odds as a word and the chips the state allows; informers; the
   *  composers for a placing, an informer, and who else might serve. */
  private staffHtml(s: CouncilSeat): string {
    const sp = this.staff();
    const pr = pronouns(s.holder);
    if (!sp) {
      return `<section class="cw-sec">${this.head('sneak', `${pr.His} staff`)}<div class="lw-quiet">The staff’s roll cannot be read just now.</div></section>`;
    }
    const off = this.busy ? 'disabled' : '';
    const who = s.holder?.name ?? 'Your spymaster';
    const abroad = sp.agents.filter((a) => a.state !== 'roster');
    const roster = sp.agents.filter((a) => a.state === 'roster');
    // the span: how many he can keep a hand on, in words
    let html = `<section class="cw-sec cw-staff">${this.head('sneak', `${pr.His} staff`, s.holder ? `${numberWord(sp.active_count)} abroad · ${pr.he} can keep ${numberWord(sp.span)}` : '')}`;
    if (!s.holder) {
      html += '<div class="cw-why">With no spymaster, no agent can be sent, and those abroad work without a hand to guide them.</div>';
    } else if (!sp.at_home) {
      html += `<div class="cw-why">${esc(`${who} is away. Until ${pr.he} is home no agent can be sent, and ${pr.his} hand on those abroad slackens.`)}</div>`;
    }
    if (sp.overload > 0) {
      html += `<div class="cw-why cw-strain">${ico('warn')}<span>${esc(`More than ${who} can keep a hand on: every task goes harder, and every agent abroad is easier caught.`)}</span></div>`;
    }
    html += `<div class="cw-sub">Agents abroad</div>`;
    if (!abroad.length) html += '<div class="lw-quiet">You have placed no agent at another court.</div>';
    for (const a of abroad) html += this.agentRowHtml(a, off);
    html += '</section>';

    // Place an agent: one of the roster, a court, a task.
    html += `<section class="cw-sec cw-spyplace">${this.head('travel', 'Send an agent', `${fmtLSD(sp.agent_stipend)} a month each`)}`;
    if (!roster.length) {
      html += '<div class="lw-quiet">No one waits on your staff to be sent. Take someone onto it below.</div>';
    } else {
      const p = this.spyPlace;
      if (!roster.some((a) => a.id === p.agent)) p.agent = roster.length === 1 ? roster[0].id : '';
      if (p.court && !sp.courts.some((c) => c.id === p.court)) {
        html += `<div class="cw-why">The court you chose is not one ${pr.he} can reach.</div>`;
        p.court = '';
      }
      html +=
        '<div class="cw-envpick"><div class="cw-envcol"><div class="cw-sub">Who goes</div><div class="tp-chips cw-targets">' +
        roster.map((a) => `<button type="button" class="tp-chip${a.id === p.agent ? ' active' : ''}" data-act="spy-who" data-id="${esc(a.id)}">${esc(a.name)}</button>`).join('') +
        '</div></div><div class="cw-envcol"><div class="cw-sub">To which court</div>' +
        this.pickBarHtml('spy:place', false, 'spy-place', '', sp.courts.length) +
        '<div class="tp-chips cw-targets cw-courts">' +
        this.orderTargets('spy:place', sp.courts).map((c) => `<button type="button" class="tp-chip${c.id === p.court ? ' active' : ''}" data-act="spy-court" data-id="${esc(c.id)}">${esc(cleanStyle(c.name))}</button>`).join('') +
        '</div></div></div>' +
        `<div class="cw-sub cw-sub-gap">To do what</div>${this.spyTaskChips('spy-task', p.task)}` +
        (p.task === 'copy_book' ? this.spyBookTargetChips('spy-book', p.target) : '') +
        (p.task === 'sabotage_works' ? this.spyWorkTargetChips('spy-work', p.work) : '');
      const ag = roster.find((a) => a.id === p.agent);
      const ct = sp.courts.find((c) => c.id === p.court);
      const tk = sp.tasks.find((t) => t.id === p.task);
      const ok = !!(ag && ct && tk) && !!s.holder && sp.at_home;
      html +=
        '<div class="cw-go">' +
        `<span class="cw-go-l${ag && ct && tk ? '' : ' cw-go-none'}">${esc(
          ag && ct && tk
            ? `${ag.name} to ${cleanStyle(ct.name)}: ${tk.label.toLowerCase()}${this.spyTaskDetail(tk.id, p.target, p.work)}`
            : 'Choose the agent, the court and the task.',
        )}</span>` +
        `<button type="button" class="tp-chip cw-send" data-act="spy-place" ${ok && !this.busy ? '' : 'disabled'}>Send the agent</button>` +
        '</div>' +
        '<div class="lw-quiet">The agent rides as a guest of no account; reports come home by carrier, at the speed of the road. Caught, the agent is theirs to question.</div>' +
        this.noteHtml('spy:place');
    }
    if (roster.length) {
      html += `<div class="cw-sub cw-sub-gap">On your staff, at home</div><div class="cw-candlist">` +
        roster.map((a) =>
          '<div class="lw-row cw-cand">' + candFace(a.cid, a.name) +
          `<span class="lw-rn"><span class="lw-name">${esc(a.name)}</span><span class="lw-role">At home, ready to be sent</span></span></div>` +
          this.noteHtml(`spy:appoint:${a.cid}`)).join('') +
        '</div>';
    }
    html += '</section>';

    // Informers: souls in another house who carry word in secret.
    const infs = sp.informers;
    html += `<section class="cw-sec">${this.head('voice-whisper', 'Informers', infs.length ? numberWord(infs.length) : '')}`;
    if (!infs.length) html += '<div class="lw-quiet">No one carries you word in secret.</div>';
    for (const i of infs) {
      const live = i.state === 'sounding' || i.state === 'active' || i.state === 'paused';
      html +=
        '<div class="lw-row cw-envoy">' +
        faceSlot(i.cid, i.name) +
        `<span class="lw-rn"><span class="lw-name">${esc(i.name)}</span>` +
        `<span class="lw-role">${esc(`${STATION_WORD[i.station] ?? 'A soul'} at ${cleanStyle(i.target_name) || 'their court'} · ${INFORMER_STATE[i.state] ?? i.state}`)}</span>` +
        (live ? `<span class="cw-candnote">${esc(`${fmtLSD(i.stipend_d)} a month`)}</span>` : '') +
        '</span>' +
        (live ? `<button type="button" class="tp-chip" data-act="inf-dismiss" data-id="${esc(i.id)}" ${off}>Let the informer go</button>` : '') +
        '</div>' + this.noteHtml(`inf:${i.id}`);
    }
    html += `<div class="cw-sub cw-sub-gap">Sound out an informer</div>`;
    if (this.infCourt && !sp.courts.some((c) => c.id === this.infCourt)) this.infCourt = '';
    html +=
      this.pickBarHtml('spy:inf', false, 'spy-inf', '', sp.courts.length) +
      `<div class="tp-chips cw-targets cw-courts">${this.orderTargets('spy:inf', sp.courts).map((c) =>
        `<button type="button" class="tp-chip${c.id === this.infCourt ? ' active' : ''}" data-act="inf-court" data-id="${esc(c.id)}">${esc(cleanStyle(c.name))}</button>`).join('')}</div>` +
      '<div class="cw-go">' +
      `<span class="cw-go-l${this.infCourt ? '' : ' cw-go-none'}">${esc(this.infCourt
        ? `${who} sends a go-between, with coin, to ${cleanStyle(sp.courts.find((c) => c.id === this.infCourt)?.name ?? '')}. Word of an answer comes back by the road.`
        : 'Choose the court.')}</span>` +
      `<button type="button" class="tp-chip cw-send" data-act="inf-recruit" ${this.infCourt && s.holder && sp.at_home && !this.busy ? '' : 'disabled'}>Send a go-between</button>` +
      '</div>' + this.noteHtml('inf:recruit') + '</section>';

    // Who else might serve: the spymaster's own judgement of them.
    const cands = sp.candidates.filter((c) => !c.on_roster).slice(0, 8);
    html += `<section class="cw-sec cw-cands">${this.head('council', 'Who might serve on the staff')}`;
    if (!cands.length) {
      html += '<div class="lw-quiet cw-cands-none">No one of your household is fit and free to take it.</div>';
    } else {
      html += '<div class="cw-candlist">';
      for (const c of cands) {
        html +=
          '<div class="lw-row cw-cand">' + candFace(c.cid, c.name) +
          `<span class="lw-rn"><span class="lw-name">${esc(c.name)}</span>` +
          `<span class="lw-role">${esc([c.role, c.intrigue_word ? `${cap(c.intrigue_word)} in intrigue, by ${s.holder ? pronouns(s.holder).his : 'your'} reckoning` : ''].filter(Boolean).join(' — '))}</span></span>` +
          `<button type="button" class="tp-chip cw-send" data-act="spy-appoint" data-cid="${esc(c.cid)}" ${off}>Take onto the staff</button>` +
          '</div>' + this.offerHtml(c.cid);
      }
      html += '</div>';
    }
    html += '</section>';
    return html;
  }

  /** One agent abroad: where he stands, the odds as a word, his chips. */
  private agentRowHtml(a: SpyAgentView, off: string): string {
    const working = a.state === 'running' || a.state === 'awaiting_orders' || a.state === 'travelling';
    const taskBit = a.task_label
      ? (a.task === 'kill' && a.task_target_name && !a.task_label.includes(a.task_target_name)
        ? `${a.task_label} (${a.task_target_name})` : a.task_label)
      : '';
    const bits = [taskBit, this.agentWhere(a)].filter(Boolean);
    let html =
      `<div class="cw-task cw-agent${a.state === 'caught' || a.state === 'defected' ? ' cw-agent-lost' : ''}">` +
      '<div class="lw-row cw-envoy">' + faceSlot(a.cid, a.name) +
      `<span class="lw-rn"><span class="lw-name">${esc(a.name)}</span><span class="lw-role">${esc(bits.join(' · '))}</span></span></div>`;
    if (a.odds && (a.state === 'running' || (a.state === 'awaiting_orders' && !a.awaiting_ready))) {
      html += `<div class="cw-odds">The odds: <b>${esc(a.odds.word)}</b></div>`;
    }
    if (a.order_pending) html += '<div class="cw-odds">Your new orders ride to the agent; until they come, all stands as it was.</div>';
    if (a.state === 'caught') {
      html += '<div class="cw-why">Their court holds the agent, and may make the agent talk. An envoy of yours there may treat for the ransom.</div>';
    } else if (a.state === 'defected') {
      html += '<div class="cw-why">The agent serves them now, and knows whatever the errand was to learn.</div>';
    }
    if (working) {
      const o = this.spyOrder?.agent === a.id ? this.spyOrder : null;
      html +=
        '<div class="tp-chips cw-chips">' +
        (a.order_pending ? '' : `<button type="button" class="tp-chip${o ? ' active' : ''}" data-act="spy-order-open" data-id="${esc(a.id)}">${o ? 'Not now' : 'New orders…'}</button>`) +
        `<button type="button" class="tp-chip" data-act="spy-recall" data-id="${esc(a.id)}" ${off}>Call the agent home</button>` +
        '</div>';
      if (o) {
        const sp = this.staff();
        const tk = sp?.tasks.find((t) => t.id === o.task);
        html +=
          this.spyTaskChips('spy-order-task', o.task) +
          (o.task === 'copy_book' ? this.spyBookTargetChips('spy-order-book', o.target) : '') +
          (o.task === 'sabotage_works' ? this.spyWorkTargetChips('spy-order-work', o.work) : '') +
          '<div class="cw-go">' +
          `<span class="cw-go-l${tk ? '' : ' cw-go-none'}">${esc(tk ? `${tk.label}${this.spyTaskDetail(tk.id, o.target, o.work, a)}. The order rides by the road.` : 'Choose the task.')}</span>` +
          `<button type="button" class="tp-chip cw-send" data-act="spy-order" data-id="${esc(a.id)}" ${tk && !this.busy ? '' : 'disabled'}>Send the order</button>` +
          '</div>';
      }
    }
    return html + this.noteHtml(`spy:${a.id}`) + '</div>';
  }

  private spyTaskChips(act: string, chosen: string): string {
    const sp = this.staff();
    return '<div class="tp-chips cw-targets">' +
      (sp?.tasks ?? []).map((t) => {
        const tip = t.desc || SPY_TASK_TIP[t.id] || '';
        return `<button type="button" class="tp-chip${t.id === chosen ? ' active' : ''}${t.id === 'kill' ? ' cw-dismiss' : ''}" data-act="${act}" data-id="${esc(t.id)}"${tip ? ` title="${esc(tip)}"` : ''}>${esc(t.label)}</button>`;
      }).join('') +
      '</div>';
  }

  private spyBookTargetChips(act: string, chosen: 'ledger' | 'muster_roll'): string {
    return '<div class="cw-sub cw-sub-gap">Which book</div><div class="tp-chips cw-targets">' +
      ([['ledger', 'Ledger'], ['muster_roll', 'Muster Roll']] as const).map(([id, label]) =>
        `<button type="button" class="tp-chip${id === chosen ? ' active' : ''}" data-act="${act}" data-id="${id}">${label}</button>`).join('') +
      '</div>';
  }

  private spyWorkTargetChips(act: string, chosen: SpyWorkSub): string {
    return '<div class="cw-sub cw-sub-gap">Which work</div><div class="tp-chips cw-targets">' +
      SPY_WORK_CHOICES.map(([id, label]) =>
        `<button type="button" class="tp-chip${id === chosen ? ' active' : ''}" data-act="${act}" data-id="${id}">${label}</button>`).join('') +
      '</div>';
  }

  private spyTaskDetail(taskId: string, book: 'ledger' | 'muster_roll', work: SpyWorkSub, a?: SpyAgentView): string {
    if (taskId === 'copy_book') return ` (${book === 'muster_roll' ? 'muster roll' : 'ledger'})`;
    if (taskId === 'sabotage_works') return ` (${SPY_WORK_LABEL[work] ?? 'auto'})`;
    if (taskId === 'kill') return this.killTargetPhrase(a);
    return '';
  }

  private killTargetPhrase(a?: SpyAgentView): string {
    const named = (a?.task === 'kill' || !a?.task) ? (a?.task_target_name ?? '').trim() : '';
    if (named) return `, aimed at ${named}`;
    const raw = a?.task === 'kill' ? (a.task_target ?? '').trim() : '';
    if (raw && raw.toLowerCase() !== 'ruler') {
      if (/^(ch_[0-9a-z]+|[0-9a-f]{8}-[0-9a-f-]{27})$/i.test(raw)) return ', aimed at a named target';
      return `, aimed at ${/^(marshal|captain|castellan)$/i.test(raw) ? `their ${raw.toLowerCase()}` : raw}`;
    }
    return ', aimed at their ruler';
  }

  /** An enriched soul must be OFFERED the post (spy_staff.appoint_to_roster
   *  says needs_offer): the way to it, beside the chip that was refused. */
  private offerHtml(cid: string): string {
    if (this.offerNeeded !== cid) return this.noteHtml(`spy:appoint:${cid}`);
    return (
      `<div class="lw-note">${esc('This must be put to the candidate: speak, or write, and choose Offer a post. It may be refused.')}</div>` +
      (this.links.dossier ? `<div class="tp-chips cw-chips"><button type="button" class="tp-chip" data-act="dossier" data-cid="${esc(cid)}">Dossier</button></div>` : '')
    );
  }

  private offerNeeded = '';

  // -------------------------------------------------------------------------
  // C6: envoy tasks
  // -------------------------------------------------------------------------

  /** One envoy's task: what he is about, an order riding, a finished task
   *  asking leave - and the composer when it is open for him. */
  private envoyTaskHtml(env: NonNullable<CouncilBook['envoys']>, e: NonNullable<CouncilBook['envoys']>['abroad'][number]): string {
    if (e.state !== 'posted') return '';
    const t = e.task ?? {};
    const off = this.busy ? 'disabled' : '';
    let html = '<div class="cw-envtask">';
    if (t.awaiting_continue) {
      html +=
        `<div class="cw-task-l">${esc(`${cap(t.task_label || 'The task')}: ${RESULT_WORD[t.last_outcome ?? ''] ?? 'done'}.`)} <b>The envoy asks your leave to go on.</b></div>` +
        '<div class="tp-chips cw-chips">' +
        (t.task === 'carry_gifts'
          ? `<button type="button" class="tp-chip" data-act="env-open" data-id="${esc(e.envoy_id)}" data-task="carry_gifts" data-answer="1">Press on, with a new gift…</button>`
          : `<button type="button" class="tp-chip cw-send" data-act="env-continue" data-id="${esc(e.envoy_id)}" ${off}>Press on</button>`) +
        `<button type="button" class="tp-chip" data-act="env-polite" data-id="${esc(e.envoy_id)}" ${off}>Let the envoy keep court</button>` +
        `<button type="button" class="tp-chip" data-act="env-open" data-id="${esc(e.envoy_id)}" data-answer="1">Another task…</button>` +
        '</div>';
    } else if (t.pending_task) {
      const lbl = env.tasks?.find((k) => k.key === t.pending_task)?.label ?? ENVOY_TASK_LABEL[t.pending_task] ?? 'your order';
      html += `<div class="cw-odds">${esc(`Your order - ${lbl.toLowerCase()} - rides to the envoy${t.pending_effective_day ? `; it reaches the envoy about ${dateText(t.pending_effective_day)}` : ''}.`)}</div>`;
    } else if (t.task) {
      html +=
        `<div class="cw-odds">${esc(`${cap(t.task_label || ENVOY_TASK_LABEL[t.task] || t.task)}${t.due_day ? `, until about ${dateText(t.due_day)}` : ''}. The report comes home by the road.`)}</div>`;
    }
    const open = this.envTask?.envoy === e.envoy_id;
    if (!t.awaiting_continue && !t.pending_task) {
      // bf1107 H-UI-1 (user 11-06: "Here is another 'he'"): him/her by the envoy's sex when the
      // book sends it; unknown, 'the envoy' rather than a guessed 'him'.
      const setTask = e.gender ? `Set ${pronouns(e).him} a task…` : 'Set the envoy a task…';
      html += `<div class="tp-chips cw-chips"><button type="button" class="tp-chip${open ? ' active' : ''}" data-act="${open ? 'env-close' : 'env-open'}" data-id="${esc(e.envoy_id)}">${open ? 'Not now' : t.task && t.task !== 'improve_relations' ? 'Another task…' : setTask}</button></div>`;
    }
    if (open) html += this.envComposerHtml(env, e);
    return html + this.noteHtml(`envtask:${e.envoy_id}`) + '</div>';
  }

  private envComposerHtml(env: NonNullable<CouncilBook['envoys']>, e: NonNullable<CouncilBook['envoys']>['abroad'][number]): string {
    const f = this.envTask!;
    const kinds = env.tasks ?? [];
    let html =
      `<div class="cw-envcomp"><div class="cw-sub">${f.answer ? 'Your answer: what is done next' : 'The task'}</div><div class="tp-chips cw-targets">` +
      kinds.map((k) => {
        const lbl = k.label || ENVOY_TASK_LABEL[k.key] || k.key;
        const tip = k.desc || ENVOY_TASK_DESC[k.key] || '';
        return `<button type="button" class="tp-chip${k.key === f.task ? ' active' : ''}" data-act="env-task" data-task="${esc(k.key)}"${tip ? ` title="${esc(tip)}"` : ''}>${esc(lbl)}</button>`;
      }).join('') +
      '</div>';
    const k = kinds.find((x) => x.key === f.task);
    let ready = !!k;
    const kLabel = k ? (k.label || ENVOY_TASK_LABEL[k.key] || k.key) : '';
    let what = k ? `${kLabel}, for about ${days(k.days)}` : '';
    const kDesc = k ? (k.desc || ENVOY_TASK_DESC[k.key] || '') : '';
    if (kDesc) html += `<div class="lw-quiet">${esc(kDesc)}</div>`;
    if (k?.key === 'carry_gifts') {
      const min = env.gift_min_d ?? 120;
      const p = env.purses ?? {};
      const steps = [min, min * 2, min * 4, min * 8];
      html +=
        '<div class="cw-sub cw-sub-gap">The gift</div><div class="tp-chips">' +
        steps.map((d) => `<button type="button" class="tp-chip${d === f.gift ? ' active' : ''}" data-act="env-gift" data-d="${d}">${esc(fmtLSD(d))}</button>`).join('') +
        '</div><div class="cw-sub cw-sub-gap">From which purse</div><div class="tp-chips cw-purse">' +
        `<button type="button" class="tp-chip${f.from === 'title' ? ' active' : ''}" data-act="env-from" data-from="title">The realm’s chest <span class="cw-todds">${esc(fmtLSD(p.title_d ?? 0))}</span></button>` +
        `<button type="button" class="tp-chip${f.from === 'purse' ? ' active' : ''}" data-act="env-from" data-from="purse">Your own purse <span class="cw-todds">${esc(fmtLSD(p.purse_d ?? 0))}</span></button>` +
        '</div>';
      const bal = f.from === 'title' ? p.title_d ?? 0 : f.from === 'purse' ? p.purse_d ?? 0 : 0;
      if (f.from && f.gift && bal < f.gift) html += '<div class="cw-why">That purse cannot cover the gift.</div>';
      ready = !!f.gift && !!f.from && bal >= f.gift;
      what = f.gift && f.from ? `${fmtLSD(f.gift)} from ${f.from === 'title' ? 'the realm’s chest' : 'your own purse'}, handed over when the order reaches the envoy` : 'Choose the gift and the purse it comes from.';
    } else if (k?.key === 'befriend_courtier' || k?.key === 'ransom_captive') {
      const xs = sortByLabel((k.key === 'befriend_courtier' ? e.courtiers : e.captives) ?? [], (x) => x.name);
      html += `<div class="cw-sub cw-sub-gap">${k.key === 'befriend_courtier' ? 'Whom to befriend' : 'Whose ransom'}</div>`;
      html += xs.length
        ? `<div class="tp-chips cw-targets">${xs.map((x) => `<button type="button" class="tp-chip${x.cid === f.target ? ' active' : ''}" data-act="env-target" data-cid="${esc(x.cid)}">${esc(x.name)}</button>`).join('')}</div>`
        : `<div class="cw-why">${esc(k.key === 'befriend_courtier' ? 'You know no one at that court by name to point the envoy to.' : 'They hold no one there whose name you know.')}</div>`;
      ready = !!f.target && xs.some((x) => x.cid === f.target);
      const nm = xs.find((x) => x.cid === f.target)?.name;
      what = nm ? `${k.label}: ${nm}` : 'Choose the soul.';
    } else if (k?.key === 'sound_out_match') {
      const m = this.matchFor?.tid === e.to_tid ? this.matchFor : null;
      if (!m || (!m.c && !m.failed)) {
        html += '<div class="lw-quiet">Your clerk lists who might be matched…</div>';
        ready = false;
      } else if (!m.c) {
        html += '<div class="cw-why">Who might be matched cannot be listed just now.</div>';
        ready = false;
      } else {
        const c = m.c;
        html +=
          '<div class="cw-envpick"><div class="cw-envcol"><div class="cw-sub">One of yours</div><div class="tp-chips cw-targets">' +
          sortByLabel(c.ours, (x) => x.name).map((x) => `<button type="button" class="tp-chip${x.cid === f.ours ? ' active' : ''}" data-act="env-ours" data-cid="${esc(x.cid)}">${esc(x.name)}</button>`).join('') +
          '</div></div><div class="cw-envcol"><div class="cw-sub">One of theirs</div><div class="tp-chips cw-targets">' +
          sortByLabel(c.theirs, (x) => x.name).map((x) => `<button type="button" class="tp-chip${x.cid === f.theirs ? ' active' : ''}" data-act="env-theirs" data-cid="${esc(x.cid)}">${esc(x.name)}</button>`).join('') +
          '</div></div></div>';
        if (!c.ours.length || !c.theirs.length) html += '<div class="cw-why">There is no one unwed on one side or the other to sound out.</div>';
        const pair = c.pairs.find((p) => p.ours === f.ours && p.theirs === f.theirs);
        if (pair && !pair.ok) html += `<div class="cw-why">${esc(sentence(pair.reason_text || pair.reason || 'they cannot be matched'))}</div>`;
        ready = !!f.ours && !!f.theirs && (!pair || pair.ok);
        const a = c.ours.find((x) => x.cid === f.ours)?.name;
        const b = c.theirs.find((x) => x.cid === f.theirs)?.name;
        what = a && b ? `The envoy sounds out a match between ${a} and ${b}, quietly; no offer is made` : 'Choose one of yours and one of theirs.';
      }
    }
    html +=
      '<div class="cw-go">' +
      `<span class="cw-go-l${k && ready ? '' : ' cw-go-none'}">${esc(k ? what : 'Choose the task.')}</span>` +
      `<button type="button" class="tp-chip cw-send" data-act="env-send" data-id="${esc(e.envoy_id)}" ${ready && !this.busy ? '' : 'disabled'}>${f.answer ? 'Send your answer' : 'Send the order'}</button>` +
      '</div>' +
      '<div class="lw-quiet">The order rides to the envoy, who takes it up the day it comes.</div></div>';
    return html;
  }

  private async loadMatch(tid: string): Promise<void> {
    if (!this.api || this.matchFor?.tid === tid) return;
    this.matchFor = { tid, c: null, failed: false };
    try {
      const r = await this.api.matchCandidates(tid);
      if (this.matchFor?.tid !== tid) return;
      this.matchFor = { tid, c: r.ok === false ? null : r, failed: r.ok === false };
    } catch {
      if (this.matchFor?.tid === tid) this.matchFor = { tid, c: null, failed: true };
    }
    this.paintRight();
  }

  private envSend(id: string): void {
    const f = this.envTask;
    if (!f || f.envoy !== id || !f.task) return;
    const body: StatecraftActBody = f.answer
      ? { action: 'continue_envoy_task', envoy_id: id, continue_task: false, task: f.task }
      : { action: 'set_envoy_task', envoy_id: id, task: f.task };
    // pressing on with a gift is the same task, the gift named again
    const env = this.book?.envoys?.abroad.find((x) => x.envoy_id === id);
    if (f.answer && env?.task?.task === f.task) body.continue_task = true;
    if (f.task === 'carry_gifts') {
      body.gift_d = f.gift;
      if (f.from) body.gift_from = f.from;
    }
    if (f.task === 'befriend_courtier' || f.task === 'ransom_captive') body.task_target = f.target;
    if (f.task === 'sound_out_match') {
      body.ours_cid = f.ours;
      body.theirs_cid = f.theirs;
    }
    const direct = () => this.run(`envtask:${id}`, body, 'The order rides to the envoy.').then(() => {
      if (this.notes.get(`envtask:${id}`)?.ok) { this.envTask = null; this.paintRight(); }
    });
    if (f.answer) {
      const { action: _a, envoy_id: _e, ...rest } = body;
      void openAnswerByLetter({ source: 'envoy_continue', ref_id: id, choice: body.continue_task ? 'continue' : f.task, args: rest },
        direct, () => { this.envTask = null; void this.load(); },
        { base: this.api?.base, label: f.task.replace(/_/g, ' '),
          onError: (why) => { this.notes.set(`envtask:${id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
      return;
    }
    void direct();
  }

  private envoysPage(b: CouncilBook): string {
    const env = b.envoys;
    let html =
      '<div class="lw-thead cw-thead">' +
      `<span class="cw-noface cw-noface-lg">${ico('post')}</span>` +
      '<div class="lw-tn"><div class="cw-seatname">Resident envoys</div>' +
      `<div class="lw-tname">${env ? `${env.abroad.length} of ${env.max} abroad` : 'None'}</div>` +
      (env ? `<div class="lw-ttitle">Each draws ${esc(fmtLSD(env.stipend))} a month, keeps a court known to you and sends word home.</div>` : '') +
      '</div></div><div class="cw-leaf fw-scroll">';
    if (!env) return html + '<div class="lw-quiet">The house keeps no envoys.</div></div>';

    html += `<section class="cw-sec">${this.head('post', 'Abroad')}`;
    if (!env.abroad.length) html += '<div class="lw-quiet">No envoy of yours sits at a foreign court.</div>';
    for (const e of env.abroad) {
      const where = e.at_court ? `at court${e.since ? ` since ${dateText(e.since)}` : ''}` : 'on the road there';
      html +=
        '<div class="lw-row cw-envoy">' +
        faceSlot(e.cid, e.name) +
        `<span class="lw-rn"><span class="lw-name">${esc(e.name)}</span><span class="lw-role">${esc(`${cleanStyle(e.court)} · ${where}`)}</span></span>` +
        (e.can_recall
          ? `<button type="button" class="tp-chip" data-act="envoy-recall" data-id="${esc(e.envoy_id)}">Recall</button>`
          : `<span class="lw-eta">${esc(e.state === 'recalled' ? 'coming home' : e.state)}</span>`) +
        '</div>' +
        this.noteHtml(`envoy:${e.envoy_id}`) +
        this.envoyTaskHtml(env, e);
    }
    html += '</section>';

    // The chancellor's suggestion (C6b; it waits in Before You too).
    const sug = env.suggestion;
    if (sug) {
      const who = env.candidates.find((c) => c.cid === sug.candidate_cid)?.name ?? 'a soul of your household';
      const court = cleanStyle(env.courts.find((c) => c.id === sug.target_tid)?.name ?? '') || 'a court that would receive the envoy';
      const chan = this.seat('chancellor')?.holder?.name ?? 'Your chancellor';
      html +=
        `<section class="cw-sec">${this.head('scroll', 'Your chancellor suggests')}` +
        `<div class="cw-task"><div class="cw-task-l">${esc(`${chan} would send ${who} to keep your name at the court of ${court}.`)}</div>` +
        (sug.expires_day ? `<div class="cw-odds">${esc(`Unanswered, it lapses about ${dateText(sug.expires_day)}.`)}</div>` : '') +
        // ONE door: the docket card asks the soul through 'Offer a post'
        // (matters._act_envoy_suggestion) - this page points to it.
        (this.links.matters
          ? `<button type="button" class="fo-btn cw-deedsbtn" data-act="matters">${ico('lozenge')}<span>Answer it in Before You</span></button>`
          : '') +
        '</div></section>';
    }

    html += `<section class="cw-sec">${this.head('quill', 'Post an envoy')}`;
    if (!env.available) {
      html += `<div class="cw-why">${esc(sentence(env.why_not))}</div>`;
    } else {
      if (!env.candidates.some((c) => c.cid === this.envoyCid)) this.envoyCid = '';
      if (!env.courts.some((c) => c.id === this.envoyCourt)) this.envoyCourt = '';
      html +=
        '<div class="cw-envpick"><div class="cw-envcol"><div class="cw-sub">Who goes</div><div class="tp-chips cw-targets">' +
        sortByLabel(env.candidates, (c) => c.name)
          .map((c) => {
            // his pool and the lord's own reading of his tongue (C6b), never a number
            const tip = [c.pool_label, c.diplomacy_word ? `${cap(c.diplomacy_word)} in diplomacy` : 'tongue untried'].filter(Boolean).join(' · ');
            return `<button type="button" class="tp-chip${c.cid === this.envoyCid ? ' active' : ''}" data-act="envoy-who" data-cid="${esc(c.cid)}" title="${esc(tip)}"><span>${esc(c.name)}</span>${c.pool_label ? `<span class="cw-todds">${esc(c.diplomacy_word ? cap(c.diplomacy_word) : c.pool_label)}</span>` : ''}</button>`;
          })
          .join('') +
        '</div></div><div class="cw-envcol"><div class="cw-sub">To which court</div>' +
        this.pickBarHtml('envoy', false, 'envoy', '', env.courts.length) +
        '<div class="tp-chips cw-targets cw-courts">' +
        this.orderTargets('envoy', env.courts)
          .map((c) => `<button type="button" class="tp-chip${c.id === this.envoyCourt ? ' active' : ''}" data-act="envoy-court" data-id="${esc(c.id)}">${esc(cleanStyle(c.name))}</button>`)
          .join('') +
        '</div></div></div>' +
        '<div class="cw-go">' +
        `<span class="cw-go-l${this.envoyCid && this.envoyCourt ? '' : ' cw-go-none'}">${esc(
          this.envoyCid && this.envoyCourt
            ? `${env.candidates.find((c) => c.cid === this.envoyCid)?.name ?? ''} to ${cleanStyle(env.courts.find((c) => c.id === this.envoyCourt)?.name ?? '')}`
            : 'Choose the envoy and the court.',
        )}</span>` +
        `<button type="button" class="tp-chip cw-send" data-act="envoy-post" ${this.envoyCid && this.envoyCourt && !this.busy ? '' : 'disabled'}>Post the envoy</button>` +
        '</div>' +
        this.noteHtml('envoy:post');
    }
    html += '</section></div>';
    return html;
  }

  /** THE HERALD's page (deed reactions P6): who holds the office, a cry in
   *  flight, and Appoint… - the same hire chips and list as a seat's. */
  private heraldPage(): string {
    const he = this.herald;
    const h = he?.herald ?? null;
    const wage = he?.wage ? `${fmtLSD(he.wage)} a month` : '';
    let html =
      '<div class="lw-thead cw-thead">' +
      (h ? faceSlot(h.cid, h.name, 'lg') : `<span class="cw-noface cw-noface-lg">${ico('banner')}</span>`) +
      '<div class="lw-tn"><div class="cw-seatname">Herald</div>' +
      `<div class="lw-tname">${esc(h ? h.name : 'The office stands empty')}</div>` +
      `<div class="lw-ttitle">${esc(h ? `Cries aloud what you would have known${wage ? `; the wage is ${wage}` : ''}.` : 'A herald cries aloud what you would have known, and rides as your envoy.')}</div>` +
      '</div>' +
      (h && this.links.dossier ? `<button type="button" class="fo-btn" data-act="dossier" data-cid="${esc(h.cid)}">${ico('known')}<span>Dossier</span></button>` : '') +
      '</div>';
    const riding = !!he?.cry;
    html +=
      '<div class="tp-chips cw-hire">' +
      `<button type="button" class="tp-chip${this.heraldListOpen ? ' active' : ''}" data-act="herald-list" ${riding ? 'disabled' : ''}>` +
      `${this.heraldListOpen ? 'Close the list' : h ? 'Appoint another…' : 'Appoint…'}</button></div>`;
    if (riding) html += '<div class="cw-why cw-hirewhy">The herald is out on a cry; another may be named when the cry is done.</div>';
    html += this.noteHtml('herald:appoint');
    html += '<div class="cw-leaf fw-scroll">';
    if (this.heraldListOpen && !riding) {
      const c = he?.candidates ?? [];
      html += `<section class="cw-sec cw-cands">${this.head('council', 'Who may be your herald', c.length ? String(c.length) : '')}`;
      if (!c.length) {
        html += '<div class="lw-quiet cw-cands-none">No grown soul of your household is free to take the office.</div>';
      } else {
        html += '<div class="cw-candlist">';
        for (const p of c) {
          html +=
            '<div class="lw-row cw-cand">' +
            candFace(p.cid, p.name) +
            `<span class="lw-rn"><span class="lw-name">${esc(p.name)}</span>` +
            (p.role ? `<span class="lw-role">${esc(cap(p.role))}</span>` : '') +
            (p.seeking_service ? SEEKING_PILL : '') +
            '</span>' +
            `<button type="button" class="tp-chip cw-send" data-act="herald-appoint" data-cid="${esc(p.cid)}" ${this.busy ? 'disabled' : ''}>Appoint</button>` +
            '</div>';
        }
        html += '</div>';
      }
      html += '</section>';
    }
    if (!h) {
      return html + `<div class="lw-blank cw-emptyseat">${ico('banner')}<div>No one holds the office. Until one does, nothing of yours is cried abroad, and only your chancellor rides as your envoy.</div></div></div>`;
    }
    html += `<section class="cw-sec">${this.head('travel', 'Present matter')}`;
    const cry = he?.cry;
    if (cry) {
      const when = cry.days > 0 ? `due there in ${days(cry.days)}` : 'due there today';
      html +=
        '<div class="cw-task">' +
        `<div class="cw-task-l">${esc(cap(cry.kind_label))} — <b>${esc(cry.place_name)}</b></div>` +
        `<div class="lw-role">${esc(`On the road · ${when}${cry.arrive_day ? ` (${dateText(cry.arrive_day)})` : ''}`)}</div>` +
        '</div>';
    } else if (!h.free) {
      html += `<div class="cw-why">${esc(sentence(h.why || 'The herald is away'))}</div>`;
    } else {
      html += '<div class="lw-quiet">The herald is about no cry of yours.</div>';
    }
    html += '</section>';
    html +=
      `<section class="cw-sec">${this.head('banner', 'Having a deed cried')}` +
      '<p class="cw-duty cw-heraldhow"><span>Open a deed you know in the Deeds window, and send the herald from its page to cry it at your seat or a town or castle of your lands. Everyone there hears it at once.</span></p>' +
      (this.links.deeds ? `<button type="button" class="fo-btn cw-deedsbtn" data-act="deeds">${ico('scroll')}<span>The Deeds window</span></button>` : '') +
      '</section></div>';
    return html;
  }

  private async appointHerald(cid: string): Promise<void> {
    if (!this.api || this.busy || !cid) return;
    this.busy = true;
    this.paintRight();
    try {
      const r = await this.api.heraldAppoint(cid);
      if (openLetterGate(r, () => {
        this.notes.set('herald:appoint', { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', 'appoint'), ok: true });
        this.heraldListOpen = false;
        this.paintRight();
      })) {
        this.busy = false;
        this.paintRight();
        return;
      }
      const pl = pageLine(r);
      this.answerNote('herald:appoint', pl ? { ...r, ok: true, lines: [pl] } : r, 'The herald is named.');
      if (r.ok || pl) this.heraldListOpen = false;
    } catch (err) {
      const d = (err as { detail?: string })?.detail;
      this.notes.set('herald:appoint', { text: typeof d === 'string' && d ? sentence(d) : 'It could not be done just now.', ok: false });
    }
    this.busy = false;
    await this.load();
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  private async run(key: string, body: StatecraftActBody, okText: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paintRight();
    let r: StatecraftResult;
    try {
      r = await this.api.statecraftAct(body);
    } catch (err) {
      const d = (err as { detail?: string })?.detail;
      r = { ok: false, reason: typeof d === 'string' && d ? d : 'the clerks dropped the ledger', lines: [] };
    } finally {
      this.busy = false;
    }
    if (openLetterGate(r, () => {
      this.notes.set(key, { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', body.action), ok: true });
      this.appointSeat = '';
      this.paintRight();
    })) {
      this.paintRight();
      return;
    }
    const pl = pageLine(r);
    if (pl) r = { ...r, ok: true, lines: [pl] };
    // the spy staff's acts answer in one `line` (C6a), the rest in `lines`
    if (r.ok && !r.lines?.length && r.line) r = { ...r, lines: [r.line] };
    this.answerNote(key, r, okText);
    await this.load();
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    switch (d.act) {
      case 'seat':
        this.pick = { kind: 'seat', seat: d.seat ?? 'chancellor' };
        if (this.appointSeat !== this.pick.seat) this.appointSeat = '';
        this.paint();
        return;
      case 'appoint-open':
        if (!d.seat) return;
        this.appointSeat = d.seat;
        void this.loadCandidates(d.seat);
        return;
      case 'appoint-close':
        this.appointSeat = '';
        this.paintRight();
        return;
      case 'appoint': {
        const seat = d.seat ?? '';
        const cid = d.cid ?? '';
        if (!seat || !cid) return;
        const who = this.cands?.candidates.find((c) => c.cid === cid)?.name ?? 'The new councillor';
        const key = `appoint:${seat}`;
        void this.run(key, { action: 'appoint', seat, cid }, `${who} is sworn.`).then(() => {
          if (this.notes.get(key)?.ok) {
            this.appointSeat = '';
            this.paintRight();
          } else if (this.appointSeat === seat) {
            void this.loadCandidates(seat);
          }
        });
        return;
      }
      case 'dismiss': {
        const seat = d.seat ?? '';
        if (!seat) return;
        // By name, never "he": a councillor (the captain, a knight) may be a woman.
        if (!this.armed(el, 'Again to dismiss')) return;
        this.appointSeat = '';
        const who = this.seat(seat)?.holder?.name || 'The councillor';
        void this.run(`dismiss:${seat}`, { action: 'dismiss', seat }, `${who} is put out of the seat.`);
        return;
      }
      case 'envoys':
        this.pick = { kind: 'envoys' };
        this.paint();
        return;
      // deed reactions P6: the herald
      case 'herald':
        this.pick = { kind: 'herald' };
        this.paint();
        return;
      case 'herald-list':
        this.heraldListOpen = !this.heraldListOpen;
        this.paintRight();
        return;
      case 'herald-appoint':
        void this.appointHerald(d.cid ?? '');
        return;
      case 'deeds':
        this.links.deeds?.();
        return;
      case 'intrigue':
        window.dispatchEvent(new CustomEvent('sovereign:open-intrigue', { detail: { leaf: 'spies' } }));
        return;
      case 'dossier':
        // bf1107 H-REQ-1: a candidate's face names the leaf (standing: the skills)
        if (d.cid) this.links.dossier?.(d.cid, d.tab === 'standing' ? 'standing' : undefined);
        return;
      case 'liege-realm':
        this.links.rulers?.('@liege');
        return;
      case 'prisoners':
        this.links.prisoners?.();
        return;
      case 'matters':
        this.links.matters?.();
        return;
      // The captain's seat: the watch is the Military book's (its Knights leaf).
      case 'watch':
        window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'knights' } }));
        return;
      case 'sort-targets':
        if (d.key && (d.mode === 'nearest' || d.mode === 'az' || d.mode === 'odds')) {
          this.targetSort.set(d.key, d.mode);
          this.paintRight();
        }
        return;
      case 'pick-map':
        this.openMapPick(d.pick ?? '', d.kind ?? '');
        return;
      case 'target':
        if (!d.kind || !d.id) return;
        this.targetOf.set(d.kind, d.id);
        this.notes.delete(`start:${d.kind}`);
        this.paintRight();
        return;
      case 'start': {
        const kind = d.kind ?? '';
        const target = this.targetOf.get(kind);
        const seat = this.pick.kind === 'seat' ? this.seat(this.pick.seat) : null;
        if (!kind || !target || !seat?.holder) return;
        void this.run(
          `start:${kind}`,
          { action: 'start_mission', kind, target_tid: target, officer_cid: seat.holder.cid },
          `${seat.holder.name} sets about it.`,
        ).then(() => this.targetOf.delete(kind));
        return;
      }
      case 'start-home': {
        const kind = d.kind ?? '';
        const seat = this.pick.kind === 'seat' ? this.seat(this.pick.seat) : null;
        if (!kind || !d.id || !seat?.holder) return;
        void this.run(
          `start:${kind}`,
          { action: 'start_mission', kind, target_tid: d.id, officer_cid: seat.holder.cid },
          `${seat.holder.name} sets about it.`,
        );
        return;
      }
      case 'recall':
        if (!d.id) return;
        if (d.home) {
          // A sweep at home is called off by word of mouth (instant while he
          // and the lord are in one county; the server says when not).
          if (!this.armed(el, 'Again to stand the officer down')) return;
          void this.run(`recall:${d.id}`, { action: 'recall_mission', mission_id: d.id }, d.home === 'inquire' ? 'The inquiry is set aside.' : 'The informants are called off.');
          return;
        }
        if (!this.armed(el, 'Again to send the recall')) return;
        void this.run(`recall:${d.id}`, { action: 'recall_mission', mission_id: d.id }, 'A rider goes after the officer with the recall.');
        return;
      case 'envoy-who':
        this.envoyCid = d.cid ?? '';
        this.paintRight();
        return;
      case 'envoy-court':
        this.envoyCourt = d.id ?? '';
        this.paintRight();
        return;
      case 'envoy-post':
        if (!this.envoyCid || !this.envoyCourt) return;
        void this.run('envoy:post', { action: 'post_envoy', envoy_cid: this.envoyCid, target_tid: this.envoyCourt }, 'The envoy makes ready for the road.').then(() => {
          this.envoyCid = '';
          this.envoyCourt = '';
          this.paintRight();
        });
        return;
      case 'envoy-recall':
        if (!d.id) return;
        if (!this.armed(el, 'Again to recall the envoy')) return;
        void this.run(`envoy:${d.id}`, { action: 'recall_envoy', envoy_id: d.id }, 'A letter of recall rides to the envoy.');
        return;
      // ---- C6: envoy tasks ----
      case 'env-open': {
        if (!d.id) return;
        const env = this.book?.envoys?.abroad.find((x) => x.envoy_id === d.id);
        this.envTask = { envoy: d.id, task: d.task ?? '', target: '', gift: 0, from: '', ours: '', theirs: '', answer: d.answer === '1' };
        this.notes.delete(`envtask:${d.id}`);
        if (this.envTask.task === 'sound_out_match' && env) void this.loadMatch(env.to_tid);
        this.paintRight();
        return;
      }
      case 'env-close':
        this.envTask = null;
        this.paintRight();
        return;
      case 'env-task': {
        if (!this.envTask) return;
        this.envTask = { ...this.envTask, task: d.task ?? '', target: '', ours: '', theirs: '' };
        const env = this.book?.envoys?.abroad.find((x) => x.envoy_id === this.envTask?.envoy);
        if (this.envTask.task === 'sound_out_match' && env) void this.loadMatch(env.to_tid);
        this.paintRight();
        return;
      }
      case 'env-gift':
        if (this.envTask) this.envTask.gift = Number(d.d) || 0;
        this.paintRight();
        return;
      case 'env-from':
        if (this.envTask) this.envTask.from = d.from === 'purse' ? 'purse' : 'title';
        this.paintRight();
        return;
      case 'env-target':
        if (this.envTask) this.envTask.target = d.cid ?? '';
        this.paintRight();
        return;
      case 'env-ours':
        if (this.envTask) this.envTask.ours = d.cid ?? '';
        this.paintRight();
        return;
      case 'env-theirs':
        if (this.envTask) this.envTask.theirs = d.cid ?? '';
        this.paintRight();
        return;
      case 'env-send':
        if (d.id) this.envSend(d.id);
        return;
      case 'env-continue':
        if (!d.id) return;
        void openAnswerByLetter({ source: 'envoy_continue', ref_id: d.id, choice: 'continue', args: { continue_task: true } },
          () => this.run(`envtask:${d.id}`, { action: 'continue_envoy_task', envoy_id: d.id, continue_task: true }, 'Your answer rides to the envoy.'),
          () => { void this.load(); },
          { base: this.api?.base, label: 'Press on',
            onError: (why) => { this.notes.set(`envtask:${d.id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        return;
      case 'env-polite':
        if (!d.id) return;
        void openAnswerByLetter({ source: 'envoy_continue', ref_id: d.id, choice: 'improve_relations', args: { continue_task: false, task: 'improve_relations' } },
          () => this.run(`envtask:${d.id}`, { action: 'continue_envoy_task', envoy_id: d.id, continue_task: false, task: 'improve_relations' }, 'Your answer rides to the envoy.'),
          () => { void this.load(); },
          { base: this.api?.base, label: 'Let the envoy keep court',
            onError: (why) => { this.notes.set(`envtask:${d.id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        return;
      // ---- C6: the spymaster's staff ----
      case 'spy-who':
        this.spyPlace.agent = d.id ?? '';
        this.paintRight();
        return;
      case 'spy-court':
        this.spyPlace.court = d.id ?? '';
        this.paintRight();
        return;
      case 'spy-task':
        this.spyPlace.task = d.id ?? '';
        this.paintRight();
        return;
      case 'spy-book':
        this.spyPlace.target = d.id === 'muster_roll' ? 'muster_roll' : 'ledger';
        this.paintRight();
        return;
      case 'spy-work':
        this.spyPlace.work = isSpyWorkSub(d.id) ? d.id : '';
        this.paintRight();
        return;
      case 'spy-place': {
        const p = this.spyPlace;
        if (!p.agent || !p.court || !p.task) return;
        if (p.task === 'kill' && !this.armed(el, 'Again: send the agent to kill')) return;
        const extra = p.task === 'copy_book'
          ? { task_target: p.target, task_sub: p.target }
          : p.task === 'sabotage_works' && p.work ? { task_sub: p.work } : {};
        void this.run('spy:place', { action: 'place_spy_agent', agent_id: p.agent, target_tid: p.court, task: p.task, ...extra }, 'The agent rides for their court.').then(() => {
          if (this.notes.get('spy:place')?.ok) this.spyPlace = { agent: '', court: '', task: '', target: 'ledger', work: '' };
          this.paintRight();
        });
        return;
      }
      case 'spy-order-open':
        this.spyOrder = this.spyOrder?.agent === d.id ? null : { agent: d.id ?? '', task: '', target: 'ledger', work: '' };
        this.paintRight();
        return;
      case 'spy-order-task':
        if (this.spyOrder) this.spyOrder.task = d.id ?? '';
        this.paintRight();
        return;
      case 'spy-order-book':
        if (this.spyOrder) this.spyOrder.target = d.id === 'muster_roll' ? 'muster_roll' : 'ledger';
        this.paintRight();
        return;
      case 'spy-order-work':
        if (this.spyOrder) this.spyOrder.work = isSpyWorkSub(d.id) ? d.id : '';
        this.paintRight();
        return;
      case 'spy-order': {
        const o = this.spyOrder;
        if (!o || o.agent !== d.id || !o.task) return;
        const extra = o.task === 'copy_book' ? { task_target: o.target, task_sub: o.target }
          : o.task === 'sabotage_works' && o.work ? { task_sub: o.work } : {};
        void openAnswerByLetter({ source: 'spy_order', ref_id: o.agent, choice: o.task, args: { task: o.task, ...extra } },
          () => this.run(`spy:${o.agent}`, { action: 'order_spy_agent', agent_id: o.agent, task: o.task, ...extra }, 'Your order rides to the agent.').then(() => {
            if (this.notes.get(`spy:${o.agent}`)?.ok) this.spyOrder = null;
            this.paintRight();
          }),
          () => { this.spyOrder = null; void this.load(); },
          { base: this.api?.base, label: o.task.replace(/_/g, ' '),
            onError: (why) => { this.notes.set(`spy:${o.agent}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        return;
      }
      case 'spy-recall':
        if (!d.id) return;
        void openAnswerByLetter({ source: 'spy_stand_down', ref_id: d.id, choice: 'stand_down' },
          () => this.run(`spy:${d.id}`, { action: 'stand_down_spy', agent_id: d.id }, 'Word to come home rides to the agent; until it arrives, the agent stays.'),
          () => { void this.load(); },
          { base: this.api?.base, line: 'Standing down your agent', label: 'Call the agent home',
            onError: (why) => { this.notes.set(`spy:${d.id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        return;
      case 'inf-court':
        this.infCourt = d.id ?? '';
        this.paintRight();
        return;
      case 'inf-recruit':
        if (!this.infCourt) return;
        void this.run('inf:recruit', { action: 'recruit_informer', target_tid: this.infCourt }, 'A go-between is sent quietly; word will come.').then(() => {
          if (this.notes.get('inf:recruit')?.ok) this.infCourt = '';
          this.paintRight();
        });
        return;
      case 'inf-dismiss':
        if (!d.id) return;
        if (!this.armed(el, 'Again to let the informer go')) return;
        void this.run(`inf:${d.id}`, { action: 'dismiss_informer', informer_id: d.id }, 'You pay the informer no more.');
        return;
      case 'spy-appoint': {
        const cid = d.cid ?? '';
        if (!cid) return;
        this.offerNeeded = '';
        void this.runSpyAppoint(cid);
        return;
      }
    }
  }

  /** Take a soul onto the staff: a placeholder answers by the formula at
   *  once; an enriched soul must be OFFERED the post (needs_offer) - the
   *  answer says how, beside the chip. */
  private async runSpyAppoint(cid: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paintRight();
    let r: StatecraftResult;
    try {
      r = await this.api.statecraftAct({ action: 'appoint_spy', cid });
    } catch (err) {
      const d = (err as { detail?: string })?.detail;
      r = { ok: false, reason: typeof d === 'string' && d ? d : 'the clerks dropped the ledger', lines: [] };
    }
    this.busy = false;
    if (openLetterGate(r, () => {
      this.notes.set(`spy:appoint:${cid}`, { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', 'appoint_spy'), ok: true });
      this.paintRight();
    })) {
      this.paintRight();
      return;
    }
    const pl = pageLine(r);
    if (pl) r = { ...r, ok: true, lines: [pl] };
    if (r.needs_offer) this.offerNeeded = cid;
    else this.answerNote(`spy:appoint:${cid}`, { ...r, lines: r.lines ?? (r.line ? [r.line] : []) }, 'Taken onto the staff.');
    await this.load();
  }

  private orderTargets<T extends { id: string; name: string; odds?: string | null }>(key: string, items: readonly T[]): T[] {
    const mode = this.targetSort.get(key) ?? 'nearest';
    if (mode === 'az') return sortByLabel(items, (t) => cleanStyle(t.name));
    if (mode === 'odds') {
      return [...items].sort((a, b) => (ODDS_RANK[(a.odds ?? '').trim().toLowerCase()] ?? 99) - (ODDS_RANK[(b.odds ?? '').trim().toLowerCase()] ?? 99));
    }
    return [...items];
  }

  private pickBarHtml(key: string, hasOdds: boolean, pick: string, kind: string, count: number): string {
    if (count <= 0) return '';
    const raw = this.targetSort.get(key) ?? 'nearest';
    const cur: TargetSort = !hasOdds && raw === 'odds' ? 'nearest' : raw;
    const modes: Array<[TargetSort, string]> = hasOdds ? [['nearest', 'Nearest'], ['az', 'A–Z'], ['odds', 'Odds']] : [['nearest', 'Nearest'], ['az', 'A–Z']];
    const sorts = count > 1
      ? `<div class="cw-sortgrp" role="group" aria-label="Sort targets">${modes.map(([m, lbl]) =>
          `<button type="button" class="cw-sortbtn${cur === m ? ' on' : ''}" data-act="sort-targets" data-key="${esc(key)}" data-mode="${m}" aria-pressed="${cur === m}">${lbl}</button>`).join('')}</div>`
      : '<span></span>';
    return `<div class="cw-pickbar">${sorts}<button type="button" class="tp-chip cw-mappick" data-act="pick-map" data-pick="${esc(pick)}"${kind ? ` data-kind="${esc(kind)}"` : ''}>${ico('map')}<span>Pick on map</span></button></div>`;
  }

  private openMapPick(pick: string, kind: string): void {
    const launch = (title: string, xs: readonly { id: string; name: string; odds?: string | null }[], selectedId: string, apply: (tid: string) => void, scrollSel: string) => {
      if (!xs.length) return;
      const eligible = new Map<string, MapPickTarget>(xs.map((x) => [x.id, { titleId: x.id, name: cleanStyle(x.name), odds: x.odds ?? undefined }]));
      requestCountyMapPick({
        title, eligible, selectedId: selectedId || null,
        onPick: (tid) => { apply(tid); this.paintRight(); window.requestAnimationFrame(() => this.q(scrollSel)?.scrollIntoView({ block: 'nearest' })); },
      });
    };
    if (pick === 'mission') {
      const m = this.pick.kind === 'seat' ? this.seat(this.pick.seat)?.missions.find((x) => x.kind === kind) : undefined;
      if (!m) return;
      launch(`${cap(m.label)} — pick a ${m.kind === 'embassy' || m.kind === 'convert_court' ? 'court' : 'county'}`, m.targets, this.targetOf.get(m.kind) ?? '',
        (tid) => { this.targetOf.set(m.kind, tid); this.notes.delete(`start:${m.kind}`); }, `.cw-matter[data-kind="${CSS.escape(m.kind)}"] .cw-target.active`);
    } else if (pick === 'spy-place') {
      launch('Send an agent — pick a court', this.staff()?.courts ?? [], this.spyPlace.court, (tid) => { this.spyPlace.court = tid; }, '.cw-spyplace [data-act="spy-court"].active');
    } else if (pick === 'spy-inf') {
      launch('Sound out an informer — pick a court', this.staff()?.courts ?? [], this.infCourt, (tid) => { this.infCourt = tid; }, '[data-act="inf-court"].active');
    } else if (pick === 'envoy') {
      launch('Post an envoy — pick a court', this.book?.envoys?.courts ?? [], this.envoyCourt, (tid) => { this.envoyCourt = tid; }, '[data-act="envoy-court"].active');
    }
  }
}
