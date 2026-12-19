import type {
  AllianceTerms,
  CallOptions,
  MatchCandidates,
  MatchDowry,
  MatchSoul,
  RealmRow,
  RulerAlliance,
  RulerDiplomacy,
  RulerSheet,
  RulersIndex,
  RulersIndexRow,
  RulerTitleRef,
  DossierSkill,
  StatecraftActBody,
  StatecraftResult,
  WarningTerms,
  HolySite,
  FaithPolicyKind,
  FaithPolicyRow,
} from '../net/BackendAPI';
import { renderFamilyTree } from './FamilyTree';
import { SKILL_MID, renderRegardBars } from './regardBars';
import { FolioWindow, cap, days, esc, faceSlot, ico, sentence, titleArmsSlot } from './folioWindow';
import { zoomOf } from './uiZoom';
import { openAnswerByLetter } from './orderByLetter';
import { fmtLSD } from '../core/money';

/** THE WORD W7d: a holder the lord has never been told of comes back
 *  `known: false`, with no name and no id - "a ruler you do not know". */
const unknownLord = (h: { known?: boolean } | null | undefined): boolean => !!h && h.known === false;

/**
 * REALMS & RULERS (realm statecraft 2.3) — R, the HUD's Realms tab, and a
 * click on the world map in a political mode.
 *
 *   LEFT PAGE  — the realm tree as the heralds draw it: de facto lieges, a
 *                dotted edge where the de jure parent differs, the rank chip,
 *                the at-war mark, the lord's knowledge of each (a pip), and
 *                filters (all / neighbours / at war / your realm) and a find.
 *   RIGHT PAGE — the selected realm's card (its ruler, "Show the county",
 *                the doors to the Council: send an embassy, set a spy), then
 *                four leaves: Ruler, Family, Diplomacy, Intelligence.
 *
 * THE LAW: it shows EXACTLY what /api/rulers/{id} gives. The sheet grows by
 * the lord's knowledge tier and a missing key means NOT KNOWN — never a 0.
 * An UNKNOWN realm says it cannot count banners never seen; a REAL sheet that
 * rests on a spy's report says "a report of <date>"; hosts are bands even at
 * REAL. Nothing here computes a figure the server did not send.
 *
 * WAVE 3 (3.4, Argon F14): the Diplomacy leaf is where the house's dealings
 * live — the pact, the marriages and promises binding the two houses, the
 * truce, his steward's work (KNOWN), what rides between them — and where
 * the four instruments are drawn up, each ONCE (the Letters composer, the
 * dossier's "Seek a match", the war card's "Call an ally" and the talk's
 * Statecraft group all open these forms): Propose a match, Offer alliance,
 * Call to arms, and Break alliance (armed: it is a deed). Odds are WORDS.
 * A form drawn up face to face (via 'present') is put to him at once, and
 * its verdict is read into the talk as narration.
 */

type Filter = 'all' | 'neighbours' | 'war' | 'mine';
type Leaf = 'ruler' | 'family' | 'diplomacy' | 'intel';
type Via = 'letter' | 'envoy' | 'present';

/** The form drawn up on the Diplomacy leaf. It survives a change of realm:
 *  a match begun from a dossier carries its soul to whichever house the
 *  lord then picks; a call begun from the war card carries its war. */
/** Scarcity v2.10: the dowry named in a match offer, as a share of the customary sum. */
type DowryPick = 'none' | 'half' | 'customary' | 'generous' | 'lavish';
const DOWRY_SHARE: Record<DowryPick, number> = { none: 0, half: 0.5, customary: 1, generous: 1.5, lavish: 2 };
/** Scarcity v2.8/v2.11: the words for a report's bands. */
const UNREST_WORD: Record<string, string> = { quiet: 'quiet', grumbling: 'grumbling', thieving: 'turning to theft', riot: 'in riot' };
const DEBT_WORD: Record<string, string> = { solvent: 'none to speak of', indebted: 'in debt, and pressed for it', bankrupt: 'in the hands of creditors' };
const BARNS_WORD: Record<string, string> = { plenty: 'full', enough: 'enough', lean: 'lean', dearth: 'near empty', famine: 'empty — they starve' };
const DOWRY_WORD: Record<DowryPick, string> = { none: 'None', half: 'Half the custom', customary: 'Customary', generous: 'Generous', lavish: 'Lavish' };

type Form =
  | { kind: 'match'; via: Via; ours: string; theirs: string; matrilineal: boolean; alliance: boolean; dowry: DowryPick }
  | { kind: 'alliance'; via: Via }
  | { kind: 'call'; war: string; ally: string }
  | { kind: 'warning'; via: Via };

/** Who the form is put to face to face (the talk's Statecraft group). */
interface TalkSide {
  name: string;
  house: string;
}

export interface DiplomacyOpen {
  form?: 'match' | 'alliance' | 'call' | 'warning';
  /** The house (any title id; the leaf names its crown for pacts). */
  tid?: string | null;
  /** A soul of the lord's own house to match (the dossier's chip). */
  ours?: string;
  /** A war of the lord's to call an ally into (the war card's chip). */
  war?: string;
  via?: Via;
  /** Opened from a talk: sealed face to face, the verdict into the talk. */
  talk?: TalkSide;
}

/** Instrument kinds in the lord's words (the Letters window's own set). */
const INST_WORD: Record<string, string> = {
  match_offer: 'A proposal of marriage',
  alliance_offer: 'An offer of alliance',
  call_to_arms: 'A call to arms',
  ransom_demand: 'A ransom demand',
  price_demand: 'Terms for release',
  price_reply: 'An answer on terms of release',
  war_warning: 'A formal war warning',
  war_warning_reply: 'An answer to a war warning',
  kings_peace: 'The King’s Peace',
  kings_peace_reply: 'An answer to the King’s Peace',
  rising_demand: 'A claimant’s demand',
};

const BOND_WORD: Record<string, string> = {
  married: 'wed to',
  betrothed: 'betrothed to',
  promised: 'promised by the houses to',
};

const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'neighbours', label: 'Neighbours' },
  { id: 'war', label: 'At war' },
  { id: 'mine', label: 'Your realm' },
];

const LEAVES: { id: Leaf; label: string; icon: string }[] = [
  { id: 'ruler', label: 'Ruler', icon: 'sceptre' },
  { id: 'family', label: 'Family', icon: 'house' },
  { id: 'diplomacy', label: 'Diplomacy', icon: 'scroll' },
  { id: 'intel', label: 'Intelligence', icon: 'known' },
];

const RANK_ORDER: Record<string, number> = { Empire: 4, Kingdom: 3, Duchy: 2, County: 1 };

/** Why the lord knows a realm as well as he does (realm_knowledge._mark). */
const WHY_WORDS: Record<string, string> = {
  own: 'Your own realm: the steward’s rolls are open to you.',
  vassal: 'Sworn to you: their rolls are yours to read.',
  liege: 'Your liege’s realm: you know it as a sworn vassal does.',
  border: 'They border your lands; travellers carry word of them.',
  jure: 'By old right it lies within your realm.',
  met: 'You have met its ruler.',
  spice: 'The merchant trains bring word of it.',
  embassy: 'Your embassy has sat at their court.',
  report: 'Your spy has sent a report.',
  old_report: 'A spy’s report, grown old.',
};

const TIER_WORD: Record<string, string> = { unknown: 'Unknown', known: 'Known', real: 'Known in full' };

/** C6: the signs of a war in the making (war_engine ambition signs). */
const SIGN_WORD: Record<string, string> = {
  chest: 'their chest is being filled',
  drill: 'their levies drill',
  companies: 'they hire companies',
  envoys: 'their envoys ride to seek friends',
  arms_bought: 'they buy arms',
};
/** C6: a cause of war as a lord would say it (war_engine cb ids). */
const CAUSE_WORD: Record<string, string> = {
  cb_claim: 'a claim',
  cb_de_jure: 'old rights to the land',
  cb_succession: 'a succession',
  cb_holy_war: 'holy war',
  cb_excommunicated: 'an excommunication',
  cb_demand_fealty: 'to make a vassal of their neighbour',
  cb_border_raid: 'a quarrel on the border',
};
/** C6: who brought the word (realm_knowledge intent source). */
const SOURCE_WORD: Record<string, string> = {
  agent: 'your agent there',
  informer: 'an informer of yours',
  envoy: 'your envoy there',
  kin: 'your kin there',
  road: 'talk on the road',
  spymaster: 'your spymaster',
};
const STATION_WORD: Record<string, string> = { low: 'a servant', mid: 'one of the household', high: 'one close to its lord' };

const SKILL_LABEL: Record<string, string> = {
  diplomacy: 'Diplomacy',
  martial: 'Martial',
  stewardship: 'Stewardship',
  intrigue: 'Intrigue',
  learning: 'Learning',
};

const MAX_LIST = 120;
const MAX_VASSALS = 30;

export interface RulersLinks {
  dossier?: (cid: string) => void;
  /** Open the Council window at a seat, a matter pre-chosen. */
  council?: (o: { seat: string; kind?: string; target?: string }) => void;
  /** VIEW a county (the overworld's descent; the lord does not move). */
  viewCounty?: (countyId: string) => void;
}

/** What a map click opened the window on: the county under the pointer,
 *  and today's exact descent call for "Show the county". */
export interface MapOpen {
  countyId: string;
  countyName: string;
  go: () => void;
  /** the map mode's rank: the realm shown is the county's de facto one at it */
  rank?: 'county' | 'duchy' | 'kingdom';
}

type FixtureHost = Window & {
  __rulersOpen?: (ident?: string, leaf?: Leaf) => void;
  __rulersFixture?: (index: RulersIndex, sheet: RulerSheet, leaf?: Leaf) => void;
  __rulersDiplomacy?: (o: DiplomacyOpen) => void;
};

function pron(g: string | null | undefined): { he: string; his: string; him: string; man: string } {
  return /^f/i.test(g ?? '')
    ? { he: 'she', his: 'her', him: 'her', man: 'woman' }
    : { he: 'he', his: 'his', him: 'him', man: 'man' };
}

function rankLetter(rank: string): string {
  return (rank || '?').charAt(0).toUpperCase();
}

export class RulersPanel extends FolioWindow {
  links: RulersLinks = {};

  private index: RulersIndex | null = null;
  private indexFailed = false;
  private byId = new Map<string, RulersIndexRow>();
  private neighbours = new Set<string>();
  private filter: Filter = 'all';
  private find = '';
  private readonly expanded = new Set<string>();
  private selected: string | null = null;
  private sheet: RulerSheet | null = null;
  private sheetFailed = '';
  private sheetLoading = false;
  private leaf: Leaf = 'ruler';
  private mapOpen: (MapOpen & { ident: string; tid: string | null }) | null = null;

  // ---- wave 3: the Diplomacy leaf's form (one at a time) -------------------
  private form: Form | null = null;
  private talk: TalkSide | null = null;
  /** The match form's read, for the house it was asked of ('' = ours only). */
  private cands: (MatchCandidates & { forTid: string }) | null = null;
  private candsFailed = false;
  /** The odds word for the form as it stands, by a key of its terms. */
  private odds: { key: string; word: string; reason?: string } | null = null;
  private terms: (AllianceTerms & { forTid: string; via: Via }) | null = null;
  private warnTerms: (WarningTerms & { forTid: string }) | null = null;
  private calls: CallOptions | null = null;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'rulers-panel', prefix: 'rw', label: 'Realms and rulers', kicker: 'Realms & Rulers' });
    const host = window as FixtureHost;
    host.__rulersOpen = (ident, leaf) => {
      if (leaf) this.leaf = leaf;
      this.open(ident);
    };
    host.__rulersFixture = (index, sheet, leaf) => this.fixture(index, sheet, leaf);
    host.__rulersDiplomacy = (o) => this.openDiplomacy(o);
  }

  protected onClosed(): void {
    // A form left half-drawn is torn up with the window; a talk that opened
    // it hears nothing (nothing was put to him).
    this.form = null;
    this.talk = null;
    this.odds = null;
    this.terms = null;
    this.warnTerms = null;
  }

  /**
   * THE ONE DOOR to the wave-3 forms (Argon F14): the Letters composer's
   * instrument rows, the dossier's "Seek a match", the war card's "Call an
   * ally" and the talk's Statecraft group all come here. With no house the
   * leaf opens on the lord's own realm and the form asks which house.
   */
  openDiplomacy(o: DiplomacyOpen): void {
    if (!this.api) return;
    this.leaf = 'diplomacy';
    this.talk = o.talk ?? null;
    const via: Via = o.talk ? 'present' : o.via ?? 'letter';
    if (o.form === 'match') {
      this.form = { kind: 'match', via, ours: o.ours ?? '', theirs: '', matrilineal: false, alliance: false, dowry: 'customary' };
    } else if (o.form === 'alliance') {
      this.form = { kind: 'alliance', via };
    } else if (o.form === 'call') {
      this.form = { kind: 'call', war: o.war ?? '', ally: '' };
    } else if (o.form === 'warning') {
      this.form = { kind: 'warning', via };
    } else {
      this.form = null;
    }
    this.odds = null;
    this.terms = null;
    this.warnTerms = null;
    this.notes.delete('form');
    this.formToTop = true;
    if (o.tid) {
      // The last sheet shown is not this house's: never read a form (or a
      // talk's house) against it while the new one is fetched.
      if (this.sheet?.id !== o.tid) this.sheet = null;
      this.open(o.tid);
    } else {
      // No house named: the lord's own realm, and the form asks which.
      this.selected = null;
      this.sheet = null;
      this.open();
    }
    void this.loadForm();
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  /** Open at a realm: a TitleNode id, or a County/Duchy/Kingdom LocationNode
   *  id (the server resolves it). With none, the lord's own realm. */
  open(ident?: string | null, opts?: { map?: MapOpen }): void {
    if (!this.api) return;
    // '@liege': the lord's liege's realm, once the roll says which it is.
    const wantLiege = ident === '@liege';
    if (wantLiege) ident = null;
    // conversion: the county faith policies are read afresh each time the window opens
    // (a county won, a month's tally, a docket answer since the last look)
    this.faithPol = null;
    this.faithPolNote = '';
    const fresh = this.show();
    if (fresh) {
      this.find = '';
      this.filter = 'all';
    }
    this.mapOpen = opts?.map ? { ...opts.map, ident: ident ?? '', tid: null } : null;
    const mine = ++this.seq;
    this.paint();
    void this.loadIndex(mine, ident ?? null, wantLiege);
    if (ident) void this.loadSheet(ident, mine);
  }

  private fixture(index: RulersIndex, sheet: RulerSheet, leaf?: Leaf): void {
    this.show();
    this.seq++;
    this.setIndex(index, []);
    this.sheet = sheet;
    this.sheetFailed = '';
    this.selected = sheet.id;
    this.expandTo(sheet.id);
    if (leaf) this.leaf = leaf;
    this.paint();
  }

  private setIndex(ix: RulersIndex, realms: RealmRow[]): void {
    this.index = ix;
    this.indexFailed = false;
    this.byId = new Map(ix.titles.map((t) => [t.id, t] as const));
    this.neighbours = new Set(realms.filter((r) => r.relation === 'neighbour').map((r) => r.id));
    for (const t of ix.titles) if (t.why === 'border') this.neighbours.add(t.id);
    // The roots stand open, and the road from them to the lord's own seats.
    for (const r of ix.roots) this.expanded.add(r);
    for (const t of ix.me.titles) this.expandTo(t);
  }

  private async loadIndex(mine: number, ident: string | null, wantLiege = false): Promise<void> {
    if (!this.api) return;
    try {
      const [ix, realms] = await Promise.all([
        this.api.rulersIndex(),
        this.api.playerRealms().then((r) => r.realms).catch((): RealmRow[] => []),
      ]);
      if (mine !== this.seq) return;
      this.setIndex(ix, realms);
    } catch (err) {
      console.warn('[rulers] index unread:', err);
      if (mine !== this.seq) return;
      this.indexFailed = !this.index;
    }
    // No realm asked for: the lord's own, highest seat first.
    if (wantLiege && this.index?.me.liege) {
      void this.loadSheet(this.index.me.liege, mine);
    } else if (!ident && !this.selected) {
      const own = this.topOfMine();
      if (own) void this.loadSheet(own, mine);
    } else if (!ident && this.selected) {
      void this.loadSheet(this.selected, mine);
    }
    this.paint();
  }

  private topOfMine(): string | null {
    const ix = this.index;
    if (!ix) return null;
    const mine = ix.me.titles
      .map((t) => this.byId.get(t))
      .filter((t): t is RulersIndexRow => !!t)
      .sort((a, b) => (RANK_ORDER[b.rank] ?? 0) - (RANK_ORDER[a.rank] ?? 0));
    return mine[0]?.id ?? ix.me.titles[0] ?? null;
  }

  private async loadSheet(ident: string, mine = this.seq): Promise<void> {
    if (!this.api) return;
    this.sheetLoading = true;
    this.sheetFailed = '';
    this.paintRight();
    try {
      const rank = this.mapOpen && this.mapOpen.ident === ident ? this.mapOpen.rank : undefined;
      const s = await this.api.rulerSheet(ident, rank);
      if (mine !== this.seq) return;
      this.sheet = s;
      this.selected = s.id;
      if (this.mapOpen && this.mapOpen.ident === ident) this.mapOpen.tid = s.id;
      this.expandTo(s.id);
    } catch (err) {
      if (mine !== this.seq) return;
      const status = (err as { status?: number }).status;
      this.sheetFailed =
        status === 404 || /404/.test(String(err))
          ? 'No such realm is known to the heralds.'
          : 'The heralds cannot find that roll just now.';
      if (this.sheet && this.sheet.id !== ident) this.sheet = null;
    } finally {
      if (mine === this.seq) this.sheetLoading = false;
    }
    this.paint();
    // The chosen row into view on the tree.
    const row = this.q(`.rw-row[data-id="${CSS.escape(this.selected ?? '')}"]`);
    row?.scrollIntoView({ block: 'nearest' });
    // A form in hand follows the lord to the house he chose.
    if (this.form && mine === this.seq) void this.loadForm();
  }

  // -------------------------------------------------------------------------
  // The wave-3 forms: their reads
  // -------------------------------------------------------------------------

  /** The house the form is addressed to: the sheet's realm when it is a
   *  foreign one (a match goes to the title's own holder, a pact to his
   *  crown), else '' (the form asks which house). */
  private formHouse(): string {
    const s = this.sheet;
    const dz = s?.diplomacy;
    if (!s || !dz || dz.mine || !dz.can_propose) return '';
    return s.id;
  }

  private async loadForm(): Promise<void> {
    const api = this.api;
    const f = this.form;
    if (!api || !f || !this.isOpen()) return;
    const house = this.formHouse();
    // Face to face is with ONE house: a form carried to another realm on the
    // roll goes by letter, not to the soul still standing in the hall.
    const dz = this.sheet?.diplomacy;
    if (this.talk && dz && house && dz.realm_top !== this.talk.house) {
      this.talk = null;
      if (f.kind !== 'call') f.via = 'letter';
    }
    try {
      if (f.kind === 'match') {
        if (!this.cands || this.cands.forTid !== house) {
          this.cands = null;
          this.candsFailed = false;
          this.paintRight();
          const r = await api.matchCandidates(house || null);
          if (this.form !== f || this.formHouse() !== house) return;
          this.cands = { ...r, forTid: house };
          this.candsFailed = !r.ok;
          if (house) f.theirs = r.theirs.some((t) => t.cid === f.theirs) ? f.theirs : '';
          if (f.via === 'envoy' && !(r.envoy && r.envoy.at_court)) f.via = 'letter';
          this.odds = null;
          this.paintRight();
        }
        await this.loadOdds();
      } else if (f.kind === 'alliance') {
        if (!house) {
          this.terms = null;
          this.paintRight();
          return;
        }
        if (!this.terms || this.terms.forTid !== house || this.terms.via !== f.via) {
          const r = await api.allianceTerms(house, f.via);
          if (this.form !== f || this.formHouse() !== house) return;
          this.terms = { ...r, forTid: house, via: f.via };
          if (f.via === 'envoy' && !(r.envoy && r.envoy.at_court)) {
            f.via = 'letter';
            this.terms.via = 'letter';
          }
          this.paintRight();
        }
      } else if (f.kind === 'warning') {
        const tgt = dz?.realm_top || house;
        if (!tgt) {
          this.warnTerms = null;
          this.paintRight();
          return;
        }
        if (!this.warnTerms || this.warnTerms.forTid !== tgt) {
          const r = await api.warningTerms(tgt);
          if (this.form !== f) return;
          this.warnTerms = { ...r, forTid: tgt };
          if (f.via === 'envoy' && !(r.envoy && r.envoy.at_court)) f.via = 'letter';
          this.paintRight();
        }
      } else if (f.kind === 'call') {
        const r = await api.callOptions();
        if (this.form !== f) return;
        this.calls = r;
        // A house picked on the roll is the ally the call goes to.
        const dz = this.sheet?.diplomacy;
        if (dz && dz.allied && !dz.mine) f.ally = dz.realm_top;
        if (!f.war && r.wars.length === 1) f.war = r.wars[0].war_id;
        this.paintRight();
      }
    } catch (err) {
      console.warn('[rulers] form read failed:', err);
      if (f.kind === 'match') this.candsFailed = true;
      this.paintRight();
    }
  }

  /** The odds word for the match as it now stands (the boxes, the way). */
  private async loadOdds(): Promise<void> {
    const api = this.api;
    const f = this.form;
    if (!api || !f || f.kind !== 'match') return;
    const house = this.formHouse();
    const pair = this.pair();
    if (!house || !pair || !pair.ok) {
      if (this.odds) {
        this.odds = null;
        this.paintRight();
      }
      return;
    }
    const key = [house, f.ours, f.theirs, f.matrilineal, f.alliance, f.via, f.dowry].join('|');
    if (this.odds?.key === key) return;
    // The plain letter's odds come with the candidates; anything else asks.
    if (!f.matrilineal && !f.alliance && f.via === 'letter' && f.dowry === 'customary' && pair.odds?.word) {
      this.odds = { key, word: pair.odds.word };
      this.paintRight();
      return;
    }
    try {
      const r = await api.matchOdds({
        action: 'match_odds', target_tid: house, ours_cid: f.ours, theirs_cid: f.theirs,
        matrilineal: f.matrilineal, alliance: f.alliance, via: f.via, dowry_d: this.dowrySum(f),
      });
      if (this.form !== f) return;
      this.odds = { key, word: r.word ?? '', reason: r.pair_ok === false ? r.reason : undefined };
    } catch {
      this.odds = { key, word: '' };
    }
    this.paintRight();
  }

  /** The dowry terms for the chosen pair, patrilineal or matrilineal. */
  private dowryTerms(f: Extract<Form, { kind: 'match' }>): MatchDowry | null {
    const pr = this.pair();
    if (!pr) return null;
    return (f.matrilineal ? pr.dowry_matrilineal : pr.dowry) ?? null;
  }

  /** The sum the offer names: the pick's share of the custom, held to what the payer can meet. */
  private dowrySum(f: Extract<Form, { kind: 'match' }>): number | null {
    const t = this.dowryTerms(f);
    if (!t) return null;
    if (f.dowry === 'none') return 0;
    return Math.max(0, Math.min(t.max_d, Math.round(t.suggested_d * DOWRY_SHARE[f.dowry])));
  }

  private dowryHtml(f: Extract<Form, { kind: 'match' }>): string {
    const t = this.dowryTerms(f);
    if (!t) return '';
    const sum = this.dowrySum(f) ?? 0;
    const side = t.you_pay ? 'Your house pays it' : 'Their house pays it';
    const chips = (Object.keys(DOWRY_SHARE) as DowryPick[])
      .map((k) => {
        const v = k === 'none' ? 0 : Math.round(t.suggested_d * DOWRY_SHARE[k]);
        const over = v > t.max_d;
        return `<button type="button" class="tp-chip${f.dowry === k ? ' on' : ''}" data-act="form-dowry" data-dowry="${k}" ${over ? 'disabled' : ''} title="${esc(over ? 'more than the payer’s chest could meet' : fmtLSD(v))}">${esc(DOWRY_WORD[k])}</button>`;
      })
      .join('');
    const lean = t.you_pay
      ? 'the more you offer, the warmer they look on it'
      : 'the more you ask, the colder they look on it; below the custom, they may take it as a slight on their daughter';
    return `<div class="rw-dowry"><div class="rw-dowry-h">The dowry: <b>${esc(sum ? fmtLSD(sum) : 'none named')}</b> — ${esc(side.toLowerCase())}, at the wedding</div>` +
      `<div class="tp-chips">${chips}</div>` +
      `<div class="rw-pickhint">The custom for this match is about ${esc(fmtLSD(t.suggested_d))}; ${esc(lean)}.</div></div>`;
  }

  private pair(): MatchCandidates['pairs'][number] | null {
    const f = this.form;
    if (!f || f.kind !== 'match' || !this.cands || !f.ours || !f.theirs) return null;
    return this.cands.pairs.find((p) => p.ours === f.ours && p.theirs === f.theirs) ?? null;
  }

  private expandTo(tid: string): void {
    let cur = this.byId.get(tid)?.liege ?? null;
    let hops = 0;
    while (cur && hops < 10) {
      this.expanded.add(cur);
      cur = this.byId.get(cur)?.liege ?? null;
      hops++;
    }
  }

  private realmTopOf(tid: string): string {
    let cur = tid;
    let hops = 0;
    while (hops < 10) {
      const up = this.byId.get(cur)?.liege;
      if (!up || !this.byId.has(up)) break;
      cur = up;
      hops++;
    }
    return cur;
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  /** Every faith's holy sites, read once (they never move once named). */
  private holy: HolySite[] | null = null;
  private holyReading = false;

  private loadHoly(): void {
    const api = this.api;
    if (this.holyReading || !api) return;
    this.holyReading = true;
    void api.holySites()
      .then((r) => {
        this.holy = r.sites ?? [];
        this.paint();
      })
      .catch(() => { this.holy = []; });
  }

  /** Conversion V1: the faith policy of the lord's own counties, read once and again after a choice. */
  private faithPol: FaithPolicyRow[] | null = null;
  private faithPolReading = false;
  private faithPolNote = '';

  private loadFaithPol(force = false): void {
    const api = this.api;
    if (!api || (this.faithPolReading && !force)) return;
    this.faithPolReading = true;
    void api.faithPolicies()
      .then((r) => {
        this.faithPol = r.counties ?? [];
        this.faithPolReading = false;
        this.paint();
      })
      .catch(() => { this.faithPol = []; this.faithPolReading = false; });
  }

  /** The policy chips on a held county whose folk keep another faith (and on one already pressed). */
  private faithPolHtml(row: FaithPolicyRow): string {
    const WORD: Record<FaithPolicyKind, [string, string]> = {
      tolerate: ['Tolerate', 'Let the county keep its own faith. No one is pressed, and no unrest comes of it.'],
      encourage: ['Encourage', 'Make your faith the county’s and favour it. The folk turn faster; while most keep their old faith they grumble a little.'],
      enforce: ['Enforce', 'Your faith by force. The folk turn fastest, but the county is shaken, grows restless while most hold out, and some flee to lands that keep their faith. Their faith will not forget it.'],
    };
    const folk = row.folk.slice(0, 3).map((f) => `${f.name} ${Math.round(f.share * 100)}%`).join(', ');
    let html = `<p class="rw-prose">${esc(`Your faith in ${row.county}:`)} <b>${esc(WORD[row.policy][0].toLowerCase())}</b>.` +
      `${folk ? ` ${esc(`Its folk: ${folk}.`)}` : ''}</p>`;
    html += '<div class="tp-chips rw-pactchips">' +
      (Object.keys(WORD) as FaithPolicyKind[]).map((k) =>
        `<button type="button" class="tp-chip${row.policy === k ? ' active' : ''}" data-act="faith-pol" data-tid="${esc(row.title_id)}" data-pol="${k}" title="${esc(WORD[k][1])}">${esc(WORD[k][0])}</button>`,
      ).join('') + '</div>';
    // Conversion O1: a chapel of his faith as a slow seed, whatever the policy
    if (row.chapel) {
      html += `<p class="rw-prose">${esc(`A chapel of the ${row.chapel.faith_name} stands here, drawing the folk to it little by little.`)}</p>`;
    } else if (row.chapel_why_not === '') {
      const cost = row.chapel_cost_d ? ` (${fmtLSD(row.chapel_cost_d)})` : '';
      html += '<div class="tp-chips rw-pactchips">' +
        `<button type="button" class="tp-chip" data-act="faith-chapel" data-tid="${esc(row.title_id)}" ` +
        `title="${esc('A chapel of your faith, slowly drawing the folk to it. No one is pressed, and no unrest comes of it.')}">` +
        `${ico('pray')}<span>${esc(`Found a chapel of your faith${cost}`)}</span></button></div>`;
    }
    if (this.faithPolNote) html += `<div class="lw-note ofr-note">${esc(this.faithPolNote)}</div>`;
    return html;
  }

  private paint(): void {
    if (!this.isOpen()) return;
    this.paintSub();
    this.paintLeft();
    this.paintRight();
  }

  private paintSub(): void {
    const ix = this.index;
    if (!ix) {
      this.setSub(this.indexFailed ? 'The heralds’ roll cannot be found just now' : 'Unrolling the heralds’ roll…');
      return;
    }
    const n = ix.titles.length;
    const wars = ix.titles.filter((t) => t.at_war && !(t.liege && this.byId.get(t.liege)?.at_war)).length;
    const bits = [`${n} realm${n === 1 ? '' : 's'} on the roll`];
    bits.push(wars ? `${wars} at war` : 'the realms at peace');
    this.setSub(bits.join(' · '));
  }

  private paintLeft(): void {
    const ix = this.index;
    let html =
      '<div class="rw-tools">' +
      `<div class="fo-cap rw-filters" role="tablist">${FILTERS.map(
        (f) => `<button type="button" class="fo-copt${this.filter === f.id ? ' on' : ''}" data-act="filter" data-f="${f.id}">${f.label}</button>`,
      ).join('')}</div>` +
      `<input class="appt-input rw-find" type="search" placeholder="Find a realm or a ruler" aria-label="Find a realm or a ruler" value="${esc(this.find)}">` +
      '</div>';
    if (!ix) {
      html += `<div class="lw-wait">${this.indexFailed ? 'The heralds’ roll cannot be found just now.' : 'Unrolling the heralds’ roll…'}</div>`;
      this.paintPage('left', html);
      return;
    }
    html += `<div class="rw-list fw-scroll">${this.listHtml()}</div>`;
    html +=
      '<div class="rw-legend">' +
      '<span><i class="rw-pip rw-pip-unknown"></i>unknown</span>' +
      '<span><i class="rw-pip rw-pip-known"></i>known</span>' +
      '<span><i class="rw-pip rw-pip-real"></i>known in full</span>' +
      `<span class="rw-legend-war">${ico('swords')}at war</span>` +
      '</div>';
    const host = this.paintPage('left', html);
    // Keep the caret in the find box across a redraw.
    if (host && document.activeElement === document.body && this.find) {
      const inp = host.querySelector<HTMLInputElement>('.rw-find');
      inp?.focus({ preventScroll: true });
      inp?.setSelectionRange(this.find.length, this.find.length);
    }
  }

  private listHtml(): string {
    const ix = this.index;
    if (!ix) return '';
    const q = this.find.trim().toLowerCase();
    if (q) {
      const hits = ix.titles.filter(
        (t) =>
          t.name.toLowerCase().includes(q) ||
          t.label.toLowerCase().includes(q) ||
          (t.holder?.name ?? '').toLowerCase().includes(q),
      );
      return this.flat(hits, 'No realm or ruler answers to that name.');
    }
    if (this.filter === 'neighbours') {
      return this.flat(
        ix.titles.filter((t) => this.neighbours.has(t.id) && !t.held),
        'No neighbour borders your lands.',
      );
    }
    if (this.filter === 'war') {
      return this.flat(
        ix.titles.filter((t) => t.at_war && !(t.liege && this.byId.get(t.liege)?.at_war)),
        'No realm is at war that the heralds know of.',
      );
    }
    if (this.filter === 'mine') {
      const own = this.topOfMine();
      if (!own) return '<div class="lw-quiet">You hold no land of your own.</div>';
      const top = this.realmTopOf(own);
      return this.tree([top], 0);
    }
    return this.tree(ix.roots, 0) || '<div class="lw-quiet">The roll is empty.</div>';
  }

  private flat(rows: RulersIndexRow[], empty: string): string {
    if (!rows.length) return `<div class="lw-quiet">${esc(empty)}</div>`;
    const sorted = [...rows].sort(
      (a, b) => (RANK_ORDER[b.rank] ?? 0) - (RANK_ORDER[a.rank] ?? 0) || a.name.localeCompare(b.name),
    );
    const shown = sorted.slice(0, MAX_LIST);
    let html = shown.map((r) => this.rowHtml(r, 0, false, true)).join('');
    if (sorted.length > shown.length) {
      html += `<div class="lw-quiet">And ${sorted.length - shown.length} more — narrow the search.</div>`;
    }
    return html;
  }

  private tree(ids: string[], depth: number): string {
    let html = '';
    for (const id of ids) {
      const r = this.byId.get(id);
      if (!r) continue;
      const kids = r.vassals.filter((v) => this.byId.has(v));
      const open = this.expanded.has(id);
      html += this.rowHtml(r, depth, kids.length > 0 ? (open ? 'open' : 'shut') : false, false);
      if (kids.length && open && depth < 6) html += this.tree(kids, depth + 1);
    }
    return html;
  }

  private rowHtml(r: RulersIndexRow, depth: number, twist: 'open' | 'shut' | false, flat: boolean): string {
    const on = this.selected === r.id;
    const dj = r.de_jure && r.de_jure !== r.liege ? this.byId.get(r.de_jure) : null;
    const rel =
      r.relation === 'mine' ? 'Yours' : r.relation === 'liege' ? 'Your liege' : r.relation === 'vassal' ? 'Your vassal' : '';
    const holder = r.vacant ? 'the seat stands empty'
      : unknownLord(r.holder) ? 'a ruler you do not know' : r.holder?.name ?? '';
    const parent = flat && r.liege ? this.byId.get(r.liege) : null;
    const sub = [rel, holder, flat && parent ? `under ${parent.name}` : '', r.religion?.name ?? '']
      .filter(Boolean)
      .join(' · ');
    const title = [
      `${r.label}`,
      dj ? `De jure, it belongs under ${dj.label}` : '',
      `What you know of it: ${TIER_WORD[r.knowledge] ?? r.knowledge}`,
    ]
      .filter(Boolean)
      .join('\n');
    return (
      `<div class="rw-node" style="--d:${depth}">` +
      (twist
        ? `<button type="button" class="rw-twist" data-act="twist" data-id="${esc(r.id)}" aria-label="${twist === 'open' ? 'Fold' : 'Unfold'} its vassals" aria-expanded="${twist === 'open'}">${twist === 'open' ? '▾' : '▸'}</button>`
        : '<span class="rw-twist rw-twist-none"></span>') +
      `<button type="button" class="lw-row rw-row${on ? ' on' : ''}${dj ? ' rw-dj' : ''} rw-rel-${r.relation || 'none'}" data-act="pick" data-id="${esc(r.id)}" title="${esc(title)}">` +
      `<span class="rw-rank rw-rank-${esc(rankLetter(r.rank))}" aria-label="${esc(r.rank)}">${esc(rankLetter(r.rank))}</span>` +
      titleArmsSlot(r.id, 22) +
      `<span class="lw-rn"><span class="lw-name">${esc(r.name)}</span><span class="lw-role">${esc(sub)}</span></span>` +
      '<span class="rw-marks">' +
      (r.at_war ? `<span class="rw-war" title="At war">${ico('swords')}</span>` : '') +
      `<i class="rw-pip rw-pip-${esc(r.knowledge)}" title="${esc(TIER_WORD[r.knowledge] ?? '')}"></i>` +
      '</span></button></div>'
    );
  }

  // ---- the right page ------------------------------------------------------

  private paintRight(): void {
    if (!this.isOpen()) return;
    const s = this.sheet;
    if (!s) {
      const words = this.sheetFailed
        ? this.sheetFailed
        : this.sheetLoading
          ? 'The heralds unroll their roll…'
          : 'Choose a realm on the roll.';
      this.paintPage('right', `<div class="lw-blank">${ico('realms')}<div>${esc(words)}</div></div>`, false);
      return;
    }
    const host = this.paintPage(
      'right',
      this.cardHtml(s) +
        `<div class="rw-tabs"><div class="fo-cap" role="tablist">${LEAVES.map(
          (l) =>
            `<button type="button" class="fo-copt${this.leaf === l.id ? ' on' : ''}" data-act="leaf" data-leaf="${l.id}">${ico(l.icon)}<span>${l.label}</span></button>`,
        ).join('')}</div></div>` +
        `<div class="rw-leaf fw-scroll">${this.leafHtml(s)}</div>`,
    );
    if (host && this.leaf === 'family') this.drawFamily(host, s);
    // A form just opened stands at the head of the leaf: bring it into view.
    if (host && this.formToTop && this.form) {
      this.formToTop = false;
      const leaf = host.querySelector<HTMLElement>('.rw-leaf');
      if (leaf) leaf.scrollTop = 0;
    }
  }

  private formToTop = false;

  private cardHtml(s: RulerSheet): string {
    const h = s.holder;
    const age = h?.age != null ? (h.minor ? `a child of ${h.age}` : `aged ${h.age}`) : '';
    const who = !h ? 'The seat stands empty'
      : unknownLord(h) ? 'Who holds it is not known to you'
      : [h.name, age].filter(Boolean).join(', ');
    const marks: string[] = [];
    if (s.held) marks.push('<span class="rw-badge rw-badge-mine">Your realm</span>');
    else if (s.serves) marks.push('<span class="rw-badge rw-badge-liege">Your liege</span>');
    if (s.wars.length) marks.push(`<span class="rw-badge rw-badge-war">${ico('swords')}At war</span>`);
    marks.push(`<span class="rw-badge rw-know rw-know-${esc(s.knowledge.tier)}"><i class="rw-pip rw-pip-${esc(s.knowledge.tier)}"></i>${esc(TIER_WORD[s.knowledge.tier] ?? '')}</span>`);
    const county = this.countyFor(s);
    const chips: string[] = [];
    if (county) {
      chips.push(`<button type="button" class="tp-chip rw-chip" data-act="county" title="View the county on the map — you do not ride there">${ico('map')}<span>Show the county</span></button>`);
    }
    if (h && !unknownLord(h) && this.links.dossier) {
      chips.push(`<button type="button" class="tp-chip rw-chip" data-act="dossier" data-cid="${esc(h.id)}">${ico('known')}<span>Dossier</span></button>`);
    }
    if (this.foreign(s) && this.links.council) {
      chips.push(`<button type="button" class="tp-chip rw-chip" data-act="council" data-seat="chancellor" data-kind="embassy">${ico('scroll')}<span>Send an embassy</span></button>`);
      chips.push(`<button type="button" class="tp-chip rw-chip" data-act="council" data-seat="spymaster" data-kind="spy_on_realm">${ico('sneak')}<span>Set a spy</span></button>`);
    }
    return (
      '<div class="rw-card">' +
      // the roll names the holder: his arms need no meeting (heraldry P3)
      (!h ? `<span class="rw-vacant">${ico('sceptre')}</span>`
        : unknownLord(h) ? faceSlot('', '', 'lg', false) : faceSlot(h.id, h.name, 'lg', true, true)) +
      '<div class="rw-card-tx">' +
      `<div class="rw-card-kind">${esc(s.rank)}</div>` +
      `<div class="lw-tname rw-card-name">${esc(s.label)}</div>` +
      `<div class="lw-ttitle">${esc(who)}</div>` +
      `<div class="rw-badges">${marks.join('')}</div>` +
      '</div>' +
      // the title's own arms: the realm's, whoever holds it (heraldry P3)
      `<div class="rw-card-arms">${titleArmsSlot(s.id, 72)}</div>` +
      '</div>' +
      (chips.length ? `<div class="rw-cardchips tp-chips">${chips.join('')}</div>` : '') +
      this.noteHtml('card')
    );
  }

  /** A realm outside the lord's own (neither his, his liege's nor sworn
   *  to him): the only kind an embassy or a spy is sent to. */
  private foreign(s: RulerSheet): boolean {
    if (s.held || s.serves) return false;
    const top = this.byId.get(this.realmTopOf(s.id));
    return !(top && (top.held || top.serves));
  }

  /** The county "Show the county" views: the one clicked on the map when
   *  this is the realm that click opened, else the realm's own seat. */
  private countyFor(s: RulerSheet): { id: string; name: string; viaMap: boolean } | null {
    const m = this.mapOpen;
    if (m && m.tid === s.id) return { id: m.countyId, name: m.countyName, viaMap: true };
    return s.county ? { id: s.county.id, name: s.county.name, viaMap: false } : null;
  }

  private leafHtml(s: RulerSheet): string {
    switch (this.leaf) {
      case 'family':
        return '<div class="rw-family"></div>';
      case 'diplomacy':
        return this.diplomacyLeaf(s);
      case 'intel':
        return this.intelLeaf(s);
      default:
        return this.rulerLeaf(s);
    }
  }

  private sec(icon: string, title: string, body: string): string {
    return `<section class="rw-sec">${this.head(icon, title)}${body}</section>`;
  }

  private quiet(text: string): string {
    return `<div class="lw-quiet">${esc(text)}</div>`;
  }

  private rulerLeaf(s: RulerSheet): string {
    const h = s.holder;
    const p = pron(h?.gender);
    const known = 'army' in s || 'skills' in s;
    let html = '';
    // The ruler and his temper.
    let who: string;
    if (!h) who = this.quiet('The seat stands empty; no one holds it now.');
    else if (unknownLord(h)) who = this.quiet('You have not been told who holds it. A traveller, a letter or an envoy may name them.');
    else if (s.temperament) who = `<p class="rw-prose">${esc(cap(p.he))} is ${esc(s.temperament)}.</p>`;
    else if (h.minor) who = this.quiet(`${cap(p.he)} is a child yet; ${p.his} temper is not formed.`);
    else if (known) who = this.quiet(`${cap(p.his)} temper is not known to you — you have not learned the ${p.man}.`);
    else who = this.quiet(`You know nothing of ${p.him} but ${p.his} name.`);
    html += this.sec('sceptre', 'The ruler', who);

    // The five gifts.
    if (h) {
      const skills = s.skills;
      html += this.sec(
        'quill',
        'Gifts',
        skills && skills.length
          ? this.skillsHtml(skills)
          : this.quiet(`${cap(p.his)} gifts are unknown to you; an embassy at ${p.his} court would learn them.`),
      );
    }

    // Faith, at every level of the tree.
    const r = s.religion;
    let faith = r.state
      ? `<p class="rw-prose">The realm keeps <b>${esc(r.state.name)}</b>.</p>`
      : this.quiet('The realm keeps no faith the heralds name.');
    if (r.heretic) faith += `<p class="rw-prose rw-warn">${esc(cap(p.he))} keeps another faith than ${p.his} liege.</p>`;
    if (r.folk) {
      faith += `<p class="rw-prose">${esc(r.folk.sentence)} The faithful are ${esc(r.folk.fervour)}.</p>`;
    } else if (!('folk' in r) && !known) {
      faith += this.quiet('What the folk believe is not known to you.');
    }
    if (r.shares && r.shares.length) {
      faith +=
        '<div class="rw-shares">' +
        r.shares
          .slice(0, 5)
          .map(
            (x) =>
              `<div class="rw-share"><span class="rw-share-n">${esc(x.name)}</span>` +
              `<span class="rw-share-bar"><i style="width:${Math.max(2, Math.min(100, x.pct))}%"></i></span>` +
              `<span class="rw-share-p">${esc(x.pct)}%</span></div>`,
          )
          .join('') +
        '</div>';
    }
    const others = r.levels.filter((l) => l.title_id !== s.id && l.religion);
    if (others.length) {
      faith +=
        '<div class="rw-levels">' +
        others
          .map(
            (l) =>
              `<div class="rw-level"><span class="rw-level-r">${esc(l.rank)} of ${esc(l.name)}</span><span class="rw-level-f">${esc(l.religion?.name ?? '')}</span></div>`,
          )
          .join('') +
        '</div>';
    }
    // Plan v2.18 B: the holy places the realm's faith sends its pilgrims to
    if (r.state) {
      const sites = (this.holy ?? []).filter((x) => x.faith === r.state!.id);
      if (sites.length) {
        faith +=
          '<div class="rw-levels">' +
          sites
            .map(
              (x) =>
                `<div class="rw-level"><span class="rw-level-r">${x.rank === 'great' ? 'Its great holy house' : 'A shrine'}: ${esc(x.name)}</span>` +
                `<span class="rw-level-f">${esc(x.relic)}, in ${esc(x.county_name)}</span></div>`,
            )
            .join('') +
          '</div>';
      } else if (this.holy === null) {
        this.loadHoly();
      }
    }
    // Conversion V1: on a county the lord holds, how he treats the faith of its folk
    if (s.held) {
      const row = (this.faithPol ?? []).find((x) => x.title_id === s.id);
      if (row && (!row.same_faith || row.policy !== 'tolerate')) faith += this.faithPolHtml(row);
      else if (this.faithPol === null) this.loadFaithPol();
    }
    html += this.sec('council', 'Faith', faith);

    // What leaves their roads.
    if ('exports' in s) {
      const ex = s.exports ?? [];
      html += this.sec(
        'coffers',
        'Trade',
        ex.length ? `<p class="rw-prose">Their roads carry ${esc(listWords(ex))}.</p>` : this.quiet('Nothing of theirs comes to market that you know of.'),
      );
    }
    return html;
  }

  private skillsHtml(skills: DossierSkill[]): string {
    // The same fuzzy bands as the dossier — a feeling, never a number (user,
    // 2026-10-18). renderRegardBars builds DOM; this panel is an HTML string.
    const host = document.createElement('div');
    host.className = 'rw-skills';
    renderRegardBars(host, skills.map((k) => ({
      label: SKILL_LABEL[k.name] ?? cap(k.name),
      state: k.tier,
      band: k.band ? { lo: k.band[0], hi: k.band[1] } : null,
      word: k.word ?? (k.tier === 'stranger' ? 'A rough guess' : ''),
    })), { mid: SKILL_MID });
    return host.outerHTML;
  }

  private refRow(t: RulerTitleRef | null, aside = ''): string {
    if (!t) return '';
    return (
      `<button type="button" class="lw-row rw-ref" data-act="pick" data-id="${esc(t.id)}">` +
      `<span class="rw-rank rw-rank-${esc(rankLetter(t.rank))}">${esc(rankLetter(t.rank))}</span>` +
      `<span class="lw-rn"><span class="lw-name">${esc(t.label || t.name)}</span><span class="lw-role">${esc(
        [t.holder_name, aside].filter(Boolean).join(' · '),
      )}</span></span>` +
      `<i class="rw-pip rw-pip-${esc(t.knowledge)}" title="${esc(TIER_WORD[t.knowledge] ?? '')}"></i></button>`
    );
  }

  private diplomacyLeaf(s: RulerSheet): string {
    const p = pron(s.holder?.gender);
    // The form in hand, or — once sealed — what became of it.
    let html = this.form ? this.formHtml(s) : this.noteHtml('form');
    // Between the lord's house and theirs (wave 3): every tier.
    const dz = s.diplomacy ?? null;
    if (dz && !dz.mine && dz.ruler && !s.held) {
      html += this.sec('hand', 'Your house and theirs', this.dealingsHtml(s, dz));
    } else if (dz && (dz.mine || s.held) && !this.form) {
      // His own realm: the instruments begin here and ask which house. Worded
      // as sent OUT (bug inbox 10-20: on his own page "Call to arms" read as
      // calling himself); the call waits on a war of his own to call into.
      const atWar = s.wars.length > 0;
      html += this.sec(
        'scroll',
        'Instruments to other houses',
        '<div class="tp-chips rw-doors">' +
          `<button type="button" class="tp-chip" data-act="form-open" data-form="match">${ico('house')}<span>Propose a match to a house…</span></button>` +
          `<button type="button" class="tp-chip" data-act="form-open" data-form="alliance">${ico('hand')}<span>Offer a house alliance…</span></button>` +
          `<button type="button" class="tp-chip" data-act="form-open" data-form="call" ${atWar ? '' : 'disabled'} title="${esc(atWar ? 'Call your allies into a war of yours' : 'You have no war to call your allies into')}">${ico('swords')}<span>Call your allies to arms…</span></button>` +
          '</div>' +
          this.quiet('Each names the house it goes to, is drawn up here and sealed; it rides by its own courier, or is put into their hands by your envoy.'),
      );
    }
    // Wars — heraldry: public at every tier.
    const wars = s.wars.length
      ? s.wars
          .map((w) => {
            const foe = w.against ? w.against.label || w.against.name : 'a foe';
            const leader = w.leader ? w.leader.label || w.leader.name : '';
            const line = w.as_ally
              ? `Fights beside ${leader || 'an ally'} against ${foe}`
              : w.role === 'attacker'
                ? `Wars upon ${foe}`
                : `Defends against ${foe}`;
            const bits = [cap(w.cause), w.since ? `since ${w.since}` : '', w.via_liege ? 'through their liege' : '']
              .filter(Boolean)
              .join(' · ');
            const names = (xs: (RulerTitleRef | null)[] | undefined): string =>
              (xs ?? [])
                .filter((x): x is RulerTitleRef => !!x && x.id !== s.id)
                .map((x) => x.label || x.name)
                .join(', ');
            const ours = names(w.allies?.ours);
            const theirs = names(w.allies?.theirs);
            return (
              `<div class="rw-war-row${w.holy ? ' rw-holy' : ''}">` +
              `<div class="rw-war-line">${ico('swords')}<span>${esc(line)}</span>${w.holy ? '<span class="rw-badge rw-badge-war">holy war</span>' : ''}</div>` +
              `<div class="lw-role">${esc(bits)}</div>` +
              (ours ? `<div class="lw-role rw-war-allies">${ico('hand')}With them: ${esc(ours)}</div>` : '') +
              (theirs ? `<div class="lw-role rw-war-allies">${ico('hand')}Against them besides: ${esc(theirs)}</div>` : '') +
              (w.goal && w.goal.id !== w.against?.id ? `<div class="lw-role">For ${esc(w.goal.label || w.goal.name)}</div>` : '') +
              (w.against ? `<div class="rw-war-foe">${this.refRow(w.against)}</div>` : '') +
              (w.can_kings_peace
                ? `<div class="tp-chips"><button type="button" class="tp-chip rw-break" data-act="kings-peace" data-war="${esc(w.id)}" title="Order warring vassals to lay down arms under the King’s Peace">Order to stand down (King’s Peace)</button></div>${this.noteHtml(`kp:${w.id}`)}`
                : '') +
              '</div>'
            );
          })
          .join('')
      : this.quiet('At peace — no war that the heralds know of.');
    html += this.sec('swords', 'Wars', wars);

    // The liege chain and the old right.
    const hz = s.hierarchy;
    let fealty = hz.chain.length
      ? hz.chain.map((t, i) => this.refRow(t, i === 0 ? 'their liege' : `above ${p.him}`)).join('')
      : this.quiet(`${cap(p.he)} answers to no one.`);
    if (hz.de_jure && hz.de_jure.id !== hz.liege?.id) {
      fealty += `<div class="rw-dj-note">By old right it belongs under another:</div>${this.refRow(hz.de_jure, 'de jure')}`;
    }
    html += this.sec('sceptre', 'Fealty', fealty);

    // Vassals.
    const vs = hz.vassals;
    html += this.sec(
      'realms',
      vs.length ? `Vassals (${vs.length})` : 'Vassals',
      vs.length
        ? vs.slice(0, MAX_VASSALS).map((t) => this.refRow(t)).join('') +
            (vs.length > MAX_VASSALS ? this.quiet(`And ${vs.length - MAX_VASSALS} more.`) : '')
        : this.quiet('No one holds land of them.'),
    );

    // Their alliances (derived: a pact holds while a marriage binds them).
    // On the lord's own sheet these are HIS, with the doors on each row.
    let pacts: string;
    if (dz?.crown && dz.crown !== s.id) {
      pacts =
        this.quiet(`Pacts are sworn by the crown, not by this seat: ${dz.crown_name}.`) +
        `<div class="tp-chips rw-pactchips"><button type="button" class="tp-chip" data-act="pick" data-id="${esc(dz.crown)}">${ico('sceptre')}<span>${esc(dz.crown_name)}</span></button></div>`;
    } else if (!('alliances' in s)) {
      pacts = this.quiet('Their friendships are beyond your knowing.');
    } else if (!(s.alliances ?? []).length) {
      pacts = this.quiet(s.held ? 'No alliance binds your house to another.' : 'No alliance binds them that you know of.');
    } else {
      pacts = (s.alliances ?? []).map((a) => this.allianceRow(a, !!s.held)).join('');
    }
    html += this.sec('hand', s.held ? 'Your alliances' : 'Their alliances', pacts);
    return html;
  }

  /** One standing pact: the ally, the bond it rests on, since when; on the
   *  lord's own sheet the doors (call to arms, break — armed). */
  private allianceRow(a: RulerAlliance, mine: boolean): string {
    const bond =
      a.via_bond.length === 2 ? this.bondLine({ a: a.via_bond[0], b: a.via_bond[1], kind: a.bond_kind }) : '';
    let html =
      '<div class="rw-pact">' +
      this.refRow(a, a.since ? `allied since ${a.since}` : 'allied') +
      (bond ? `<div class="rw-pact-bond">${ico('hand')}<span>${esc(bond)}</span></div>` : '');
    if (mine) {
      const chips: string[] = [];
      chips.push(
        `<button type="button" class="tp-chip" data-act="form-open" data-form="call" data-tid="${esc(a.title_id)}" ${a.can_call ? '' : 'disabled'} title="${esc(a.can_call ? 'Call the ally into a war of yours' : 'No war of yours the ally can be called into now')}">${ico('swords')}<span>Call to arms…</span></button>`,
      );
      if (a.can_break) {
        chips.push(
          `<button type="button" class="tp-chip rw-break" data-act="break" data-tid="${esc(a.title_id)}" title="A deed: they will remember who broke it">Break the alliance</button>`,
        );
      }
      html += `<div class="tp-chips rw-pactchips">${chips.join('')}</div>` + this.noteHtml(`break:${a.title_id}`);
    }
    return html + '</div>';
  }

  // ---- the house's dealings with the lord's (wave 3) -----------------------

  private bondLine(b: { a: string; b: string; kind: string }): string {
    return `${cap(b.a)} ${b.a === 'you' ? 'are' : 'is'} ${BOND_WORD[b.kind] ?? 'bound to'} ${b.b}.`;
  }

  /** "Your house and theirs": the pact or its want, the bonds, the truce,
   *  the envoy, what rides between them, their answers awaiting the lord,
   *  his steward's work (KNOWN), and the four doors. */
  private dealingsHtml(s: RulerSheet, dz: RulerDiplomacy): string {
    const p = pron(s.holder?.gender);
    const rows: string[] = [];
    if (dz.allied) {
      rows.push(`<div class="rw-deal rw-deal-ally">${ico('hand')}<span>Your houses stand allied.</span></div>`);
    } else {
      rows.push(`<div class="rw-deal">${ico('hand')}<span>No pact binds your houses.</span></div>`);
    }
    for (const b of dz.bonds) {
      rows.push(`<div class="rw-deal rw-deal-bond">${ico('house')}<span>${esc(this.bondLine(b))}</span></div>`);
    }
    if (dz.truce) {
      rows.push(`<div class="rw-deal">${ico('scroll')}<span>A truce holds between you until ${esc(dz.truce.until)}.</span></div>`);
    }
    if (dz.envoy) {
      rows.push(
        `<div class="rw-deal">${ico('post')}<span>${esc(dz.envoy.at_court ? `Your envoy ${dz.envoy.name} sits at ${p.his} court.` : `Your envoy ${dz.envoy.name} is on the road to ${p.his} court.`)}</span></div>`,
      );
    }
    if (dz.focus) {
      rows.push(`<div class="rw-deal rw-deal-focus">${ico('coffers')}<span>${esc(dz.focus.line)}</span></div>`);
    }
    for (const o of dz.pending_out) {
      const when = o.riding ? (o.days_left > 0 ? `on the road, ${days(o.days_left)} yet` : 'arriving') : `awaiting ${p.his} answer`;
      rows.push(
        `<div class="rw-deal rw-deal-out">${ico('travel')}<span><b>${esc(INST_WORD[o.kind] ?? 'An instrument')}</b> — ${esc(when)}.</span></div>`,
      );
    }
    if (dz.warning_out && !dz.pending_out.some((o) => o.kind === 'war_warning')) {
      const wo = dz.warning_out;
      const ww = wo.riding ? (wo.days_left > 0 ? `on the road, ${days(wo.days_left)} yet` : 'arriving') : wo.answer ? `answered (${wo.answer.replace(/_/g, ' ')})` : `awaiting ${p.his} answer`;
      rows.push(`<div class="rw-deal rw-deal-out">${ico('warn')}<span><b>A formal war warning</b> — ${esc(ww)}.</span></div>`);
    }
    let html = `<div class="rw-deals">${rows.join('')}</div>`;
    // Their instruments awaiting the lord: the book card's answer chips.
    for (const pi of dz.pending_in) {
      html +=
        `<div class="rw-await">` +
        `<div class="rw-await-h">${ico('quill')}<span>${esc(INST_WORD[pi.kind] ?? 'An instrument')} awaits your answer</span></div>` +
        `<p class="rw-prose">${esc(pi.line)}</p>` +
        `<div class="tp-chips">${pi.answers
          .map((a) => `<button type="button" class="tp-chip" data-act="answer" data-inst="${esc(pi.inst_id)}" data-kind="${esc(pi.kind)}" data-choice="${esc(a.id)}">${esc(a.label)}</button>`)
          .join('')}</div>` +
        this.noteHtml(`answer:${pi.inst_id}`) +
        '</div>';
    }
    // The four doors.
    const on = (k: string): string => (this.form?.kind === k ? ' active' : '');
    const chips: string[] = [];
    chips.push(
      `<button type="button" class="tp-chip${on('match')}" data-act="form-open" data-form="match" ${dz.can_propose ? '' : 'disabled'}>${ico('house')}<span>Propose a match…</span></button>`,
    );
    if (!dz.allied) {
      chips.push(
        `<button type="button" class="tp-chip${on('alliance')}" data-act="form-open" data-form="alliance" ${dz.offer_why ? 'disabled' : ''} title="${esc(dz.offer_why ? sentence(dz.offer_why) : 'Offer them a pact of your two houses')}">${ico('hand')}<span>Offer alliance…</span></button>`,
      );
    } else {
      const callable = dz.calls.some((c) => !c.why);
      chips.push(
        `<button type="button" class="tp-chip${on('call')}" data-act="form-open" data-form="call" ${callable ? '' : 'disabled'} title="${esc(callable ? 'Call them into a war of yours' : dz.calls.length ? sentence(dz.calls[0].why) : 'You have no war to call them into')}">${ico('swords')}<span>Call to arms…</span></button>`,
      );
      if (dz.can_break) {
        chips.push(
          `<button type="button" class="tp-chip rw-break" data-act="break" data-tid="${esc(dz.realm_top)}" title="A deed: they will remember who broke it">Break the alliance</button>`,
        );
      }
    }
    if (dz.can_warn || dz.warn_why || s.war_intent) {
      chips.push(
        `<button type="button" class="tp-chip${on('warning')}" data-act="form-open" data-form="warning" ${dz.can_warn ? '' : 'disabled'} title="${esc(dz.can_warn ? 'Warn them off their war preparations' : sentence(dz.warn_why || 'Sure word of their war aim is needed first'))}">${ico('warn')}<span>Send a warning…</span></button>`,
      );
    }
    html += `<div class="tp-chips rw-doors">${chips.join('')}</div>`;
    if (!dz.allied && dz.offer_why && dz.can_propose) {
      html += `<div class="rw-why">${esc(sentence(dz.offer_why))}${dz.offer_why === 'no marriage binds your houses' ? ' A match that asks an alliance besides is the usual road.' : ''}</div>`;
    }
    html += this.noteHtml(`break:${dz.realm_top}`);
    return html;
  }

  // ---- the forms ------------------------------------------------------------

  private formHtml(s: RulerSheet): string {
    const f = this.form;
    if (!f) return '';
    let body: string;
    if (f.kind === 'match') body = this.matchFormHtml(s, f);
    else if (f.kind === 'alliance') body = this.allianceFormHtml(s, f);
    else if (f.kind === 'warning') body = this.warningFormHtml(s, f);
    else body = this.callFormHtml(s, f);
    return `<section class="rw-form rw-form-${f.kind}">${body}${this.noteHtml('form')}</section>`;
  }

  private formHead(title: string, sub: string): string {
    return (
      '<div class="rw-form-h">' +
      `<div class="rw-form-t">${ico('scroll')}<span>${esc(title)}</span></div>` +
      `<button type="button" class="lw-close rw-form-x" data-act="form-close" title="Set it aside" aria-label="Set it aside">✕</button>` +
      '</div>' +
      (sub ? `<div class="rw-form-sub">${esc(sub)}</div>` : '')
    );
  }

  /** Where the form will be sealed: a talk (face to face), our envoy, or a
   *  letter — the chips for the ways open, the ETA under them. */
  private viaHtml(f: { via: Via }, envoy: { name: string; at_court: boolean } | null | undefined, eta: string): string {
    if (this.talk) {
      return `<div class="rw-via">${ico('hand')}<span>Face to face with ${esc(this.talk.name)} — it is put to them now.</span></div>`;
    }
    const chip = (v: Via, label: string, on: boolean, dis = false): string =>
      `<button type="button" class="tp-chip${on ? ' active' : ''}" data-act="form-via" data-via="${v}" ${dis ? 'disabled' : ''}>${esc(label)}</button>`;
    let html = '<div class="rw-field"><div class="rw-field-k">How it goes</div><div class="tp-chips">';
    html += chip('letter', 'By letter', f.via === 'letter');
    if (envoy) {
      html += chip(
        'envoy',
        envoy.at_court ? `By your envoy, ${envoy.name}` : `Your envoy ${envoy.name} is still on the road`,
        f.via === 'envoy',
        !envoy.at_court,
      );
    }
    html += '</div></div>';
    if (f.via === 'letter' && eta) html += `<div class="rw-eta">${ico('travel')}<span>${esc(eta)}</span></div>`;
    if (f.via === 'envoy') html += `<div class="rw-eta">${ico('post')}<span>Your envoy puts it into their hands; the answer comes at once.</span></div>`;
    return html;
  }

  private soulChip(c: MatchSoul, act: string, on: boolean, why = ''): string {
    const age = c.age != null ? `${c.age}` : '';
    return (
      `<button type="button" class="tp-chip rw-soul${on ? ' active' : ''}${why ? ' rw-soul-off' : ''}" data-act="${act}" data-cid="${esc(c.cid)}" ${why ? 'disabled' : ''} title="${esc(why ? sentence(why) : c.name)}">` +
      faceSlot(c.cid, c.name, 'sm') +
      `<span class="rw-soul-tx"><span class="rw-soul-n">${esc(c.name)}</span>` +
      `<span class="rw-soul-a">${esc([age ? `aged ${age}` : '', c.gender ? c.gender.toLowerCase() : ''].filter(Boolean).join(', '))}</span>` +
      (why ? `<span class="rw-soul-why">${esc(sentence(why))}</span>` : '') +
      '</span></button>'
    );
  }

  /** The houses the lord may pick from without the roll: his neighbours and
   *  the realms he knows first, then the free crowns (a letter rides to a
   *  house he cannot judge; the odds will say so). */
  private housePicker(): string {
    const ix = this.index;
    if (!ix) return this.quiet('Unrolling the heralds’ roll…');
    const mine = new Set(ix.me.titles);
    const pool = ix.titles.filter(
      (t) => !t.vacant && !t.held && !mine.has(t.id) && t.relation !== 'vassal' && t.relation !== 'mine',
    );
    const near = (t: RulersIndexRow): number => (this.neighbours.has(t.id) || t.knowledge !== 'unknown' ? 0 : 1);
    const top = pool
      .filter((t) => near(t) === 0 || !t.liege)
      .sort(
        (a, b) =>
          near(a) - near(b) ||
          (RANK_ORDER[b.rank] ?? 0) - (RANK_ORDER[a.rank] ?? 0) ||
          a.name.localeCompare(b.name),
      )
      .slice(0, 14);
    return (
      '<div class="rw-field"><div class="rw-field-k">To which house</div>' +
      '<div class="rw-pickhint">Choose a realm on the roll to the left, or one of these:</div>' +
      `<div class="tp-chips rw-houses">${top
        .map(
          (t) =>
            `<button type="button" class="tp-chip" data-act="pick" data-id="${esc(t.id)}"><span class="rw-rank rw-rank-${esc(rankLetter(t.rank))}">${esc(rankLetter(t.rank))}</span><span>${esc(t.name)}</span>${t.holder && !unknownLord(t.holder) ? `<span class="rw-house-r">${esc(t.holder.name)}</span>` : ''}</button>`,
        )
        .join('') || '<span class="lw-quiet">No house you know of borders you.</span>'}</div></div>`
    );
  }

  private matchFormHtml(s: RulerSheet, f: Extract<Form, { kind: 'match' }>): string {
    const house = this.formHouse();
    const c = this.cands;
    const sub = house
      ? `To ${s.holder?.name || 'the ruler'}, for a match with the house of ${s.name}`
      : 'Choose the soul of your house, and the house to ask.';
    let html = this.formHead('A proposal of marriage', sub);
    if (!c) {
      return html + this.quiet(this.candsFailed ? 'The clerk cannot find the rolls just now.' : 'The clerk lays out the rolls…');
    }
    // Ours.
    html += '<div class="rw-field"><div class="rw-field-k">Of your house</div>';
    html += c.ours.length
      ? `<div class="tp-chips rw-souls">${c.ours.map((o) => this.soulChip(o, 'form-ours', o.cid === f.ours)).join('')}</div>`
      : this.quiet('No one of your close kin is free to be matched — all are wed, promised, or spoken for abroad.');
    html += '</div>';
    if (f.ours && !c.ours.some((o) => o.cid === f.ours)) {
      html += `<div class="rw-why">The one you came for is not free to be matched — wed, promised, or a proposal for them is already abroad.</div>`;
    }
    if (!house) return html + this.housePicker();
    // Theirs: greyed with the reason against the chosen soul of ours.
    html += `<div class="rw-field"><div class="rw-field-k">Of theirs</div>`;
    if (!c.theirs.length) {
      html += this.quiet('No one of their close kin is free to be matched.');
    } else {
      html += `<div class="tp-chips rw-souls">${c.theirs
        .map((t) => {
          const pr = f.ours ? c.pairs.find((x) => x.ours === f.ours && x.theirs === t.cid) : null;
          // The plain sentence, never the bare code phrase (bug inbox 10-21 eve:
          // "no rite joins them" did not say the two were both men).
          const why = pr && !pr.ok ? pr.reason_text || pr.reason || 'they cannot be matched' : '';
          return this.soulChip(t, 'form-theirs', t.cid === f.theirs, why);
        })
        .join('')}</div>`;
      if (!f.ours) html += '<div class="rw-pickhint">Choose your own first: who of theirs may be promised depends on it.</div>';
    }
    html += '</div>';
    // The terms.
    const ourSoul = c.ours.find((o) => o.cid === f.ours);
    const theirSoul = c.theirs.find((t) => t.cid === f.theirs);
    html +=
      '<div class="rw-field"><div class="rw-field-k">The terms</div><div class="rw-boxes">' +
      `<label class="rw-box"><input type="checkbox" data-act="form-box" data-box="matrilineal" ${f.matrilineal ? 'checked' : ''}><span>Matrilineal — the groom takes the bride’s house and name</span></label>` +
      `<label class="rw-box"><input type="checkbox" data-act="form-box" data-box="alliance" ${f.alliance ? 'checked' : ''}><span>And an alliance — the two houses to stand together</span></label>` +
      '</div>' + this.dowryHtml(f) + '</div>';
    html += this.viaHtml(f, c.envoy, c.eta_line);
    // The odds and the seal.
    const pr = this.pair();
    let odds = '';
    if (pr && pr.ok) {
      const w = this.odds?.word;
      odds = w ? oddsHtml(w) : 'Weighing the odds…';
      if (this.odds?.reason) odds = esc(sentence(this.odds.reason));
    }
    const ready = !!(pr && pr.ok && !this.busy);
    const who =
      ourSoul && theirSoul
        ? `${ourSoul.cid === this.index?.me.id ? 'Your own hand' : ourSoul.name} for ${theirSoul.name}`
        : 'Choose the two to be promised.';
    html +=
      '<div class="rw-seal">' +
      `<div class="rw-seal-l"><div class="rw-seal-who${ourSoul && theirSoul ? '' : ' rw-none'}">${esc(who)}</div>${odds ? `<div class="rw-odds">${odds}</div>` : ''}</div>` +
      `<button type="button" class="tp-chip rw-seal-go" data-act="form-seal" ${ready ? '' : 'disabled'}>${this.talk ? 'Put it to them' : f.via === 'envoy' ? 'Send it by the envoy' : 'Seal and send'}</button>` +
      '</div>';
    return html;
  }

  private allianceFormHtml(s: RulerSheet, f: Extract<Form, { kind: 'alliance' }>): string {
    const house = this.formHouse();
    let html = this.formHead('An offer of alliance', house ? `To ${s.holder?.name || 'the ruler'}, for a pact between your house and ${s.name}` : 'Choose the house to offer it.');
    if (!house) return html + this.housePicker();
    const t = this.terms;
    if (!t) return html + this.quiet('The clerk draws up the pact…');
    if (t.why) {
      return (
        html +
        `<div class="rw-why">${esc(sentence(t.why))}</div>` +
        (t.why === 'no marriage binds your houses'
          ? `<div class="tp-chips"><button type="button" class="tp-chip" data-act="form-open" data-form="match">${ico('house')}<span>Propose a match instead…</span></button></div>`
          : '')
      );
    }
    if (t.bond) {
      html += `<div class="rw-deal rw-deal-bond">${ico('house')}<span>${esc(`${this.bondLine(t.bond)} The pact rests on that bond, and holds while it does.`)}</span></div>`;
    }
    html += this.viaHtml(f, t.envoy, t.eta_line);
    html +=
      '<div class="rw-seal">' +
      `<div class="rw-seal-l"><div class="rw-seal-who">A pact of your two houses</div>${t.odds ? `<div class="rw-odds">${oddsHtml(t.odds)}</div>` : ''}</div>` +
      `<button type="button" class="tp-chip rw-seal-go" data-act="form-seal" ${this.busy ? 'disabled' : ''}>${this.talk ? 'Put it to them' : f.via === 'envoy' ? 'Send it by the envoy' : 'Seal and send'}</button>` +
      '</div>';
    return html;
  }

  private warningFormHtml(s: RulerSheet, f: Extract<Form, { kind: 'warning' }>): string {
    const house = this.formHouse();
    let html = this.formHead('A formal war warning', house ? `To ${s.holder?.name || 'the ruler'} of ${s.name}, confronting their war preparations` : 'Choose the realm to warn.');
    if (!house) return html + this.housePicker();
    const t = this.warnTerms;
    if (!t) return html + this.quiet('The clerk weighs the word in hand…');
    if (!t.ok && t.why) return html + `<div class="rw-why">${esc(sentence(t.why))}</div>`;
    if (t.target_of_ambition) {
      html += `<div class="rw-deal">${ico('warn')}<span>Your word names ${esc(t.target_of_ambition)} as their intended target.</span></div>`;
    }
    html += this.viaHtml(f, t.envoy, t.eta_line ?? '');
    html +=
      '<div class="rw-seal">' +
      `<div class="rw-seal-l"><div class="rw-seal-who">Warn ${esc(t.target_name || s.name)} to stand down</div></div>` +
      `<button type="button" class="tp-chip rw-seal-go" data-act="form-seal" ${this.busy ? 'disabled' : ''}>${this.talk ? 'Put it to them' : f.via === 'envoy' ? 'Send it by the envoy' : 'Seal and send'}</button>` +
      '</div>';
    return html;
  }

  private callFormHtml(_s: RulerSheet, f: Extract<Form, { kind: 'call' }>): string {
    let html = this.formHead('A call to arms', 'Call an ally into a war of yours. Refusing breaks the pact; an ally bound to both sides stands aside.');
    const c = this.calls;
    if (!c) return html + this.quiet('The marshal lays out the wars…');
    if (!c.wars.length) return html + this.quiet('You lead no war to call an ally into.');
    if (!c.allies.length) return html + this.quiet('No house stands allied to yours.');
    html += '<div class="rw-field"><div class="rw-field-k">The war</div><div class="tp-chips">';
    html += c.wars
      .map((w) => `<button type="button" class="tp-chip${w.war_id === f.war ? ' active' : ''}" data-act="form-war" data-war="${esc(w.war_id)}">${ico('swords')}<span>${esc(w.line)}</span></button>`)
      .join('');
    html += '</div></div>';
    html += '<div class="rw-field"><div class="rw-field-k">The ally</div><div class="tp-chips">';
    html += c.allies
      .map((a) => {
        const why = f.war ? a.why[f.war] ?? '' : '';
        return `<button type="button" class="tp-chip${a.tid === f.ally ? ' active' : ''}${why ? ' rw-soul-off' : ''}" data-act="form-ally" data-tid="${esc(a.tid)}" ${why ? 'disabled' : ''} title="${esc(why ? sentence(why) : a.name)}">${ico('hand')}<span>${esc(a.name)}</span>${why ? `<span class="rw-soul-why">${esc(sentence(why))}</span>` : ''}</button>`;
      })
      .join('');
    html += '</div></div>';
    const out = c.out.filter((o) => o.war_id === f.war);
    if (out.length) {
      html += out
        .map((o) => `<div class="rw-deal rw-deal-out">${ico('travel')}<span>${esc(o.state === 'riding' ? `Your call rides to ${o.name}.` : `${o.name} has your call and has not yet answered.`)}</span></div>`)
        .join('');
    }
    const ally = c.allies.find((a) => a.tid === f.ally);
    const ok = !!(f.war && ally && !(ally.why[f.war] ?? ''));
    html +=
      '<div class="rw-seal">' +
      `<div class="rw-seal-l"><div class="rw-seal-who${ok ? '' : ' rw-none'}">${esc(ok ? `${ally!.name}, to your banners` : 'Choose the war and the ally.')}</div></div>` +
      `<button type="button" class="tp-chip rw-seal-go" data-act="form-seal" ${ok && !this.busy ? '' : 'disabled'}>Seal and send</button>` +
      '</div>';
    return html;
  }

  private intelLeaf(s: RulerSheet): string {
    const t = s.knowledge.tier;
    const why = WHY_WORDS[s.knowledge.why] ?? '';
    const p = pron(s.holder?.gender);
    let html =
      `<div class="rw-intel-tier rw-know-${esc(t)}">` +
      `<i class="rw-pip rw-pip-${esc(t)}"></i>` +
      `<div><div class="rw-intel-word">${esc(TIER_WORD[t] ?? t)}</div>` +
      (why ? `<div class="lw-role">${esc(why)}</div>` : '') +
      '</div></div>';

    const askChips =
      this.foreign(s) && this.links.council
        ? '<div class="tp-chips rw-askchips">' +
          `<button type="button" class="tp-chip" data-act="council" data-seat="chancellor" data-kind="embassy">${ico('scroll')}<span>Send an embassy</span></button>` +
          `<button type="button" class="tp-chip" data-act="council" data-seat="spymaster" data-kind="spy_on_realm">${ico('sneak')}<span>Set a spy</span></button>` +
          '</div>'
        : '';

    // C6: word of their war preparation, and the lord's own people there -
    // shown at every tier (an informer's report on a court he never saw).
    html += this.warIntentHtml(s) + this.yourPeopleHtml(s);

    if (t === 'unknown') {
      html += this.sec(
        'war',
        'Their strength',
        '<p class="rw-prose rw-unknown">We cannot count banners we have never seen.</p>' +
          this.quiet(`Of ${p.his} host, ${p.his} coffers and ${p.his} councillors you know nothing. An embassy at ${p.his} court, or a spy among ${p.his} people, would tell you.`) +
          askChips,
      );
      return html;
    }

    // KNOWN and REAL: the bands (hosts stay a band even at REAL).
    const band = (label: string, v: string | null | undefined, missing: string): string =>
      `<div class="rw-fig"><span class="rw-fig-k">${esc(label)}</span><span class="rw-fig-v${v ? '' : ' rw-fig-none'}">${esc(v ? cap(v) : missing)}</span></div>`;
    const f = s.figures;
    const reportLine = f?.mode === 'report' && f.report ? cap(f.report.line) : '';
    html += this.sec(
      'war',
      'Their strength',
      (reportLine ? `<div class="rw-report">${ico('scroll')}<span>${esc(reportLine)}${f?.report ? ` — ${esc(days(f.report.age_days))} old` : ''}</span></div>` : '') +
        '<div class="rw-figs">' +
        band('Their host', s.army, 'not known') +
        band('Their coffers', s.wealth, 'not known') +
        '</div>' +
        (t === 'known'
          ? this.quiet('The heralds give the shape of it, not the count. A spy’s report would give the numbers.') + askChips
          : ''),
    );

    if (t === 'real' && f) {
      const num = (label: string, v: string | number | null | undefined, missing = 'not in the report'): string =>
        `<div class="rw-fig"><span class="rw-fig-k">${esc(label)}</span><span class="rw-fig-v${v == null ? ' rw-fig-none' : ''}">${esc(v == null ? missing : String(v))}</span></div>`;
      let rows =
        num('Treasury', f.treasury_s) +
        num('Levy to be raised', f.levy_pool != null ? `${f.levy_pool} men` : null) +
        num('Knights of the household', f.knights) +
        num(
          'Companies',
          f.companies == null
            ? null
            : f.companies.length
              ? f.companies.map((c) => `${c.name || c.label}${c.size ? ` (${c.size})` : ''}`).join(', ')
              : 'none',
        ) +
        num('Their folk', f.unrest_band ? UNREST_WORD[f.unrest_band] ?? f.unrest_band : f.unrest == null ? null : f.unrest > 0 ? 'restless' : 'quiet') +
        num('Food in store', f.stores_months == null ? null : f.stores_months < 1 ? 'less than a month' : `about ${Math.round(f.stores_months)} month${Math.round(f.stores_months) === 1 ? '' : 's'}`) +
        (f.debt ? num('Their debts', DEBT_WORD[f.debt.status] ?? f.debt.status) + (f.debt.project_loan ? num('A loan', 'borrowed for a work, repaid monthly') : '') : '') +
        (f.prices?.length ? num('Dear in their markets', f.prices.map((p) => `${p.name} at ${fmtLSD(p.price_d)}`).join(', ')) : '');
      if (f.renders) rows += num(`Renders, the month of ${f.renders.date}`, f.renders.net_s);
      else if (f.mode === 'live') rows += num('Renders', null, 'no month reckoned yet');
      if (f.works) {
        const built = f.works.built.map((w) => w.name);
        rows += num('Works standing', built.length ? built.join(', ') : 'none');
        if (f.works.active) rows += num('Works in hand', f.works.active.name);
      }
      html += this.sec(
        'coffers',
        f.mode === 'live' ? 'From their own rolls' : 'What the report counts',
        `<div class="rw-figs">${rows}</div>`,
      );
    }
    html += this.tradeHtml(s) + this.secretsHtml(s) + this.knownPlotsHtml(s);
    return html;
  }

  /** WORD OF WAR (C6): the standing report of this realm's preparation, at
   *  the level it reached him - a rumour, the signs (aim unknown), or sure
   *  (aim, cause). Who brought it, when it was seen and when it reached him:
   *  word is old the day it arrives. Nothing when no word has come. */
  private warIntentHtml(s: RulerSheet): string {
    const w = s.war_intent;
    if (!w) return '';
    const signs = (w.signs ?? []).map((k) => SIGN_WORD[k]).filter(Boolean);
    let head = '';
    let body = '';
    if (w.level === 'sure') {
      const tgt = w.target_name || 'a realm not named to you';
      head = `They mean war on ${tgt}`;
      const why = w.cause ? CAUSE_WORD[w.cause] ?? w.cause.replace(/^cb_/, '').replace(/_/g, ' ') : '';
      body = `${why ? `Their cause: ${why}. ` : ''}${w.stage === 'ready' ? 'They are ready to march.' : 'They are still gathering for it.'}`;
    } else if (w.level === 'signs') {
      head = 'Signs of a war in the making';
      body = `${w.stage === 'ready' ? 'They look ready to march' : 'They are gathering for something'}; against whom, the signs do not say.`;
    } else {
      head = 'A rumour that they arm';
      body = 'For what, or against whom, no one says.';
    }
    const src = SOURCE_WORD[w.source] ?? 'word from abroad';
    const by = w.carrier?.name ? `, carried by ${w.carrier.name}` : '';
    const when = [w.seen_date ? `seen ${w.seen_date}` : '', w.reached_date ? `reached you ${w.reached_date}` : ''].filter(Boolean).join('; ');
    const stale = !w.fresh || (w.age_days ?? 0) > 30;
    return this.sec(
      'war',
      'Word of war',
      `<div class="rw-report rw-intent rw-intent-${esc(w.level)}">${ico(w.level === 'sure' ? 'swords' : 'scroll')}<span><b>${esc(head)}.</b> ${esc(body)}</span></div>` +
        (signs.length ? `<div class="rw-figs"><div class="rw-fig"><span class="rw-fig-k">What shows</span><span class="rw-fig-v">${esc(cap(signs.join('; ')))}</span></div></div>` : '') +
        this.quiet(`${cap(src)}${by}${when ? ` — ${when}` : ''}.${stale ? ' It is old word now; they may be further on.' : ''}`) +
        (s.diplomacy?.can_warn ? `<div class="tp-chips"><button type="button" class="tp-chip" data-act="warn-open">${ico('warn')}<span>Send a warning…</span></button></div>` : ''),
    );
  }

  /** YOUR PEOPLE THERE (C6): the agents and informers the lord keeps at this
   *  court (each opens the Intrigue Book's Spies leaf), and the plots there
   *  his people have learned of. Nothing when he keeps no one there. */
  private yourPeopleHtml(s: RulerSheet): string {
    const y = s.your_spies;
    if (!y || (!y.agents.length && !y.informers.length)) return '';
    const rows = [
      ...y.agents.map((a) =>
        `<button type="button" class="lw-row dw-row" data-act="spies" title="Open the Intrigue Book at Spies">` +
        `<span class="dw-glyph">${ico('sneak')}</span><span class="dw-rw"><span class="dw-line">${esc(a.name)}</span>` +
        `<span class="dw-meta">${esc([a.task_label ? `Your agent: ${a.task_label.toLowerCase()}` : 'Your agent', a.odds && a.state === 'running' ? `the odds ${a.odds.word}` : ''].filter(Boolean).join(' · '))}</span></span></button>`),
      ...y.informers.map((i) =>
        `<button type="button" class="lw-row dw-row" data-act="spies" title="Open the Intrigue Book at Spies">` +
        `<span class="dw-glyph">${ico('voice-whisper')}</span><span class="dw-rw"><span class="dw-line">${esc(i.name)}</span>` +
        `<span class="dw-meta">${esc(`Your informer${STATION_WORD[i.station] ? `, ${STATION_WORD[i.station]}` : ''}`)}</span></span></button>`),
    ].join('');
    const n = y.known_plots.length;
    return this.sec(
      'sneak',
      'Your people there',
      `<div class="rw-plots">${rows}</div>` +
        (n ? this.quiet(`They have learned of ${n === 1 ? 'a plot' : `${n} plots`} at this court; ${n === 1 ? 'it is' : 'they are'} in the Intrigue Book.`) : ''),
    );
  }

  /** PLOTS KNOWN AT THIS COURT (C5, KNOWN and above): only those the lord
   *  has learned, and only those he knows to be in them; each opens the
   *  Intrigue Book on it. */
  private knownPlotsHtml(s: RulerSheet): string {
    const xs = s.known_plots ?? [];
    if (!xs.length) return '';
    const nm = (n: { name: string; known: boolean } | null | undefined): string =>
      n && n.known && n.name ? n.name : 'someone unknown to you';
    const rows = xs.map((p) => {
      const who = (p.known_members ?? []).filter((m) => m.known && m.name).map((m) => m.name);
      return (
        `<button type="button" class="lw-row dw-row" data-act="plot" data-id="${esc(p.id)}" title="Open it in the Intrigue Book">` +
        `<span class="dw-glyph">${ico(p.kind === 'kill' ? 'die' : 'voice-whisper')}</span>` +
        '<span class="dw-rw">' +
        `<span class="dw-line">${esc(`${p.aim_label}, against ${nm(p.target)}`)}</span>` +
        `<span class="dw-meta">${esc(who.length ? `Known to be in it: ${who.join(', ')}` : 'You know none of those in it')}</span>` +
        '</span></button>'
      );
    }).join('');
    return this.sec('sneak', 'Plots known at this court', `<div class="rw-plots">${rows}</div>`);
  }

  /** Scarcity v2.8: the embassy's picture of their trade, in words. */
  private tradeHtml(s: RulerSheet): string {
    const tr = s.trade;
    if (!tr) return '';
    const list = (xs: { name: string }[]) => (xs.length ? xs.map((x) => x.name).join(', ') : '');
    const fig = (k: string, v: string) => `<div class="rw-fig"><span class="rw-fig-k">${esc(k)}</span><span class="rw-fig-v">${esc(cap(v))}</span></div>`;
    const rows = [
      tr.gluts.length ? fig('They have plenty of', list(tr.gluts)) : '',
      tr.lacks.length ? fig('They lack', list(tr.lacks)) : '',
      tr.craves.length ? fig('Their towns crave', list(tr.craves)) : '',
      tr.barns ? fig('Their barns', BARNS_WORD[tr.barns] ?? tr.barns) : '',
    ].join('');
    if (!rows) return '';
    return this.sec(
      'satchel',
      'Their trade, as the embassy saw it',
      `<div class="rw-report">${ico('scroll')}<span>${esc(cap(`the chancellor’s account of ${tr.date}`))}${tr.fresh ? '' : ' — an old account now'}</span></div><div class="rw-figs">${rows}</div>`,
    );
  }

  /** Scarcity v2.8: what the spymaster dug up at their court. */
  private secretsHtml(s: RulerSheet): string {
    const xs = s.secrets ?? [];
    if (!xs.length) return '';
    const items = xs
      .map((x) => `<li><b>${esc(x.about_name || 'one of their court')}</b> — ${esc((x.kind_label || x.kind.replace(/_/g, ' ')).toLowerCase())}<span class="rw-dim"> · learned ${esc(x.date)}</span></li>`)
      .join('');
    return this.sec(
      'pry',
      'What the spymaster found',
      `<ul class="rw-secrets">${items}</ul>${this.quiet('The full tale is in their dossier, under what they hide.')}`,
    );
  }

  private drawFamily(host: HTMLElement, s: RulerSheet): void {
    const el = host.querySelector<HTMLElement>('.rw-family');
    if (!el) return;
    if (!s.family) {
      el.innerHTML = `<div class="lw-quiet">${!s.holder ? 'The seat stands empty; there is no house to draw.'
        : unknownLord(s.holder) ? 'You do not know who holds it, nor their house.' : 'Their house is not known to you.'}</div>`;
      return;
    }
    const dossier = this.links.dossier;
    try {
      renderFamilyTree(el, s.family, {
        onOpen: (id) => dossier?.(id),
        focusId: s.holder?.id,
        portraitBase: this.api?.base,
        emptyClass: 'lw-quiet',
        mode: 'inline',
      });
      // A wide house runs off the page: bring the ruler himself into view.
      requestAnimationFrame(() => {
        const sc = el.querySelector<HTMLElement>('.hud-chart-scroll');
        const f = el.querySelector<HTMLElement>('.hud-tree-focus, .hud-face-root');
        if (!sc || !f) return;
        // Rects are screen px, scroll offsets the zoomed box's own: divide
        // (bug inbox 10-21 scaling sweep: overscrolled past him at scale 2).
        const z = zoomOf(sc);
        const a = f.getBoundingClientRect();
        const b = sc.getBoundingClientRect();
        sc.scrollLeft += (a.left + a.width / 2 - (b.left + b.width / 2)) / z;
        sc.scrollTop += (a.top + a.height / 2 - (b.top + b.height / 2)) / z;
      });
    } catch (err) {
      console.warn('[rulers] family tree:', err);
      el.innerHTML = '<div class="lw-quiet">Their house cannot be drawn just now.</div>';
    }
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    switch (d.act) {
      case 'plot':
        // C5: a plot known at this court, in the Intrigue Book (above this one)
        if (d.id) window.dispatchEvent(new CustomEvent('sovereign:open-intrigue', { detail: { plot: d.id } }));
        return;
      case 'spies':
        // C6: your people there, in the Intrigue Book's Spies leaf
        window.dispatchEvent(new CustomEvent('sovereign:open-intrigue', { detail: { leaf: 'spies' } }));
        return;
      case 'filter':
        this.filter = (d.f as Filter) ?? 'all';
        this.find = '';
        this.paintLeft();
        return;
      case 'twist': {
        const id = d.id ?? '';
        if (this.expanded.has(id)) this.expanded.delete(id);
        else this.expanded.add(id);
        this.paintLeft();
        return;
      }
      case 'pick': {
        const id = d.id ?? '';
        if (!id) return;
        if (id === this.selected && this.sheet) return;
        this.selected = id;
        this.notes.delete('card');
        if (!this.form) this.notes.delete('form');
        this.paintLeft();
        void this.loadSheet(id);
        return;
      }
      case 'leaf':
        this.leaf = (d.leaf as Leaf) ?? 'ruler';
        this.paintRight();
        return;
      case 'county': {
        const s = this.sheet;
        if (!s) return;
        const c = this.countyFor(s);
        if (!c) return;
        const m = this.mapOpen;
        this.close();
        if (c.viaMap && m) m.go();
        else this.links.viewCounty?.(c.id);
        return;
      }
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        return;
      case 'council': {
        const s = this.sheet;
        if (!s || !d.seat) return;
        this.links.council?.({ seat: d.seat, kind: d.kind, target: this.realmTopOf(s.id) });
        return;
      }
      default:
        this.onFormAct(el, d);
    }
  }

  // ---- the wave-3 forms: acting ---------------------------------------------

  private onFormAct(el: HTMLElement, d: DOMStringMap): void {
    const f = this.form;
    switch (d.act) {
      case 'form-open': {
        const kind = d.form as Form['kind'];
        const via: Via = this.talk ? 'present' : 'letter';
        const keepOurs = f && f.kind === 'match' ? f.ours : '';
        if (kind === 'match') this.form = { kind, via, ours: keepOurs, theirs: '', matrilineal: false, alliance: false, dowry: 'customary' };
        else if (kind === 'alliance') this.form = { kind, via };
        else if (kind === 'warning') this.form = { kind, via };
        else if (kind === 'call') this.form = { kind, war: f && f.kind === 'call' ? f.war : '', ally: d.tid ?? '' };
        this.odds = null;
        this.terms = null;
        this.warnTerms = null;
        this.notes.delete('form');
        this.formToTop = true;
        this.paintRight();
        void this.loadForm();
        return;
      }
      case 'warn-open':
        this.leaf = 'diplomacy';
        this.form = { kind: 'warning', via: this.talk ? 'present' : 'letter' };
        this.warnTerms = null;
        this.notes.delete('form');
        this.formToTop = true;
        this.paintRight();
        void this.loadForm();
        return;
      case 'kings-peace':
        if (!d.war || !this.armed(el, 'Again — command them to lay down arms')) return;
        void this.run(`kp:${d.war}`, { action: 'demand_kings_peace', war_id: d.war, via: 'letter' }, 'The King’s Peace is commanded.');
        return;
      case 'form-close':
        this.form = null;
        this.notes.delete('form');
        this.paintRight();
        return;
      case 'form-ours':
        if (f?.kind !== 'match' || !d.cid) return;
        f.ours = f.ours === d.cid ? '' : d.cid;
        // A soul of theirs who cannot be promised to the new choice is let go.
        if (f.theirs && this.cands?.pairs.some((p) => p.ours === f.ours && p.theirs === f.theirs && !p.ok)) f.theirs = '';
        this.paintRight();
        void this.loadOdds();
        return;
      case 'form-theirs':
        if (f?.kind !== 'match' || !d.cid) return;
        f.theirs = f.theirs === d.cid ? '' : d.cid;
        this.paintRight();
        void this.loadOdds();
        return;
      case 'form-dowry': {
        if (f?.kind !== 'match' || !d.dowry) return;
        f.dowry = d.dowry as DowryPick;
        this.paintRight();
        void this.loadOdds();
        return;
      }
      case 'form-box': {
        if (f?.kind !== 'match') return;
        const on = (el as HTMLInputElement).checked;
        if (d.box === 'matrilineal') f.matrilineal = on;
        if (d.box === 'alliance') f.alliance = on;
        this.paintRight();
        void this.loadOdds();
        return;
      }
      case 'form-via':
        if (!f || f.kind === 'call' || this.talk) return;
        f.via = (d.via as Via) ?? 'letter';
        this.paintRight();
        void (f.kind === 'match' ? this.loadOdds() : this.loadForm());
        return;
      case 'form-war':
        if (f?.kind !== 'call' || !d.war) return;
        f.war = d.war;
        this.paintRight();
        return;
      case 'form-ally':
        if (f?.kind !== 'call' || !d.tid) return;
        f.ally = d.tid;
        this.paintRight();
        return;
      case 'form-seal':
        if (!f) return;
        if (!this.armed(el, this.talk ? 'Again to put it to them' : 'Again to seal it')) return;
        void this.seal(f);
        return;
      case 'break': {
        const tid = d.tid ?? '';
        if (!tid) return;
        if (!this.armed(el, 'Again to break it — they will remember')) return;
        void this.run(`break:${tid}`, { action: 'break_alliance', ally_tid: tid }, 'The pact is broken.');
        return;
      }
      case 'answer': {
        const inst = d.inst ?? '', choice = d.choice ?? '', kind = d.kind ?? '';
        if (!inst || !choice) return;
        const direct = () => this.run(`answer:${inst}`, { action: 'answer', inst_id: inst, choice }, 'Your answer is given.').then((r) => {
          if (r.ok && (kind === 'price_demand' || kind === 'rising_demand')) window.dispatchEvent(new CustomEvent('sovereign:moved'));
        });
        void openAnswerByLetter({ source: 'statecraft', ref_id: inst, choice }, direct, () => {
          if (kind === 'price_demand' || kind === 'rising_demand') window.dispatchEvent(new CustomEvent('sovereign:moved'));
          if (this.selected) void this.loadSheet(this.selected); else this.paintRight();
        }, { base: this.api?.base, label: el.textContent?.trim() || choice,
          onError: (why) => { this.notes.set(`answer:${inst}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        return;
      }
      case 'faith-pol': {
        const tid = d.tid ?? '';
        const pol = d.pol as FaithPolicyKind | undefined;
        const row = (this.faithPol ?? []).find((x) => x.title_id === tid);
        if (!tid || !pol || !row || row.policy === pol || !this.api) return;
        if (pol === 'enforce' && !this.armed(el, 'Again to enforce it — the county will not forget')) return;
        const api = this.api;
        this.faithPolNote = '';
        void api.setFaithPolicy(tid, pol)
          .then((r) => {
            this.faithPolNote = r.ok ? '' : (r.reason ? sentence(r.reason) : 'It could not be done.');
            this.loadFaithPol(true);
            // the county's official faith may have changed with the policy: read its sheet again
            if (r.ok && this.selected) void this.loadSheet(this.selected);
          })
          .catch(() => {
            this.faithPolNote = 'Your clerk could not carry the order just now.';
            this.paintRight();
          });
        return;
      }
      case 'faith-chapel': {
        const tid = d.tid ?? '';
        if (!tid || !this.api) return;
        if (!this.armed(el, 'Again to found it — the coin is spent at once')) return;
        const api = this.api;
        this.faithPolNote = '';
        void api.foundChapel(tid)
          .then((r) => {
            this.faithPolNote = r.ok ? (r.lines ?? []).join(' ') : (r.reason ? sentence(r.reason) : 'It could not be done.');
            this.loadFaithPol(true);
          })
          .catch(() => {
            this.faithPolNote = 'Your clerk could not carry the order just now.';
            this.paintRight();
          });
        return;
      }
    }
  }

  /** Post an act, write its answer beside the control, and read the sheet
   *  again so the pact, the bonds and the doors stand as the act left them. */
  private async run(key: string, body: StatecraftActBody, okText: string): Promise<StatecraftResult> {
    let r: StatecraftResult;
    if (!this.api || this.busy) return { ok: false, lines: [] };
    this.busy = true;
    this.paintRight();
    try {
      r = await this.api.statecraftAct(body);
    } catch {
      r = { ok: false, reason: 'the clerks dropped the ledger', lines: [] };
    } finally {
      this.busy = false;
    }
    this.answerNote(key, r, okText);
    if (this.selected) await this.loadSheet(this.selected);
    else this.paintRight();
    return r;
  }

  private async seal(f: Form): Promise<void> {
    const s = this.sheet;
    const house = this.formHouse();
    let body: StatecraftActBody;
    let okText: string;
    if (f.kind === 'match') {
      if (!house || !f.ours || !f.theirs) return;
      body = {
        action: 'propose_match', target_tid: house, ours_cid: f.ours, theirs_cid: f.theirs,
        matrilineal: f.matrilineal, alliance: f.alliance, via: f.via, dowry_d: this.dowrySum(f),
      };
      okText = 'The proposal is sealed.';
    } else if (f.kind === 'alliance') {
      if (!house) return;
      body = { action: 'offer_alliance', ally_tid: s?.diplomacy?.realm_top || house, via: f.via };
      okText = 'The offer is sealed.';
    } else if (f.kind === 'warning') {
      const tgt = s?.diplomacy?.realm_top || house;
      if (!tgt) return;
      body = { action: 'send_warning', target_tid: tgt, via: f.via };
      okText = 'The warning is sealed.';
    } else {
      if (!f.war || !f.ally) return;
      body = { action: 'call_to_arms', war_id: f.war, ally_tid: f.ally };
      okText = 'The call is sealed.';
    }
    const talk = this.talk;
    const r = await this.run('form', body, okText);
    if (!r.ok) return;
    // Sealed: the form is done with. A proposal put face to face goes back
    // to the talk, its answer read there as narration (never as his words).
    this.form = null;
    this.cands = null;
    this.odds = null;
    this.terms = null;
    this.warnTerms = null;
    if (talk) {
      const lines = r.lines?.length ? r.lines : [okText];
      window.dispatchEvent(new CustomEvent('sovereign:talk-narration', { detail: { lines } }));
      this.talk = null;
      this.close();
      return;
    }
    this.paintRight();
  }

  protected onInput(e: Event): void {
    const t = e.target as HTMLElement | null;
    if (!t || !t.classList.contains('rw-find')) return;
    this.find = (t as HTMLInputElement).value;
    const list = this.q('.rw-list');
    if (list) {
      list.innerHTML = this.listHtml();
      list.scrollTop = 0;
    }
  }
}

/** The odds as words: "The odds: <b>fair</b>"; an UNKNOWN house's "you
 *  cannot judge their mind" stands as its own sentence. */
function oddsHtml(word: string): string {
  return /^you /i.test(word) ? esc(sentence(word)) : `The odds: <b>${esc(word)}</b>`;
}

/** "wool, iron and salt". */
function listWords(xs: string[]): string {
  const w = xs.map((x) => x.toLowerCase());
  if (w.length <= 1) return w.join('');
  return `${w.slice(0, -1).join(', ')} and ${w[w.length - 1]}`;
}
