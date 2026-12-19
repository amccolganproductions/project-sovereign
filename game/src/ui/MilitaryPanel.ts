import type { BackendAPI, EconomyTitle, FinanceResult, HostOrdersCard, PendingAnswer, WarCard, WarFront, WarThreatRow, WarView } from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { fetchPendingProposals, openLetterGate, overruleBatch, proposeBatch, withdrawBatch, type PendingBatch, type ProposalOp } from '../net/officerProposals';
import { clockPhrase } from './CalendarSheet';
import { ECONOMY_INFO } from './EconomyPanel';
import { FolioWindow, dateText, esc, faceSlot, ico, sentence, titleArmsSlot, type InfoCard, type Note } from './folioWindow';
import { fetchOffers, offerNarration, openOfferForm, type OfferItem } from './offerForms';
import { openAnswerByLetter, pageLine } from './orderByLetter';
import { musterRecruit, musterState, type MusterYardState } from '../net/townServicesApi';
import { sortByLabel } from './listToolbar';

/**
 * The Military book (military options epic, plan §11; the folio uplift
 * 2026-10-20) — the marshal's roll, in the folio windows' language and the
 * Economy book's sibling: the gilt frame, the small-caps kicker over the
 * lozenge rule, a sub line, two pages.
 *
 * WRITTEN FOR THE LORD WHO HAS NEVER LED A HOST. The LEFT page is always the
 * marshal's summary: the lord and his liege, the roll at a glance (each line a
 * door to the leaf that holds it), what wants him, and the book's notices
 * (what the last acts answered). The RIGHT page turns by five icon tabs — the
 * Muster Roll, the Knights, Claims and Causes, the Wars, the Realm — each
 * opening with one sentence of what it is for. Every section carries an (i):
 * what it is, then how it works with the code's own numbers; every control
 * says what it does.
 *
 * One payload, GET /api/military/book; every act is one route whose
 * {ok, reason, lines} answer is written beside the control and in the
 * notices. Like the Economy book it never prompts and never polls: it reads on
 * open and after each act. Every field is read defensively — a missing block
 * draws an empty line, never a throw. The war's grave acts (declare, seal a
 * peace, the holy war, the Empire) are two-step armed chips.
 */

type Tab = 'muster' | 'knights' | 'claims' | 'wars' | 'realm';

const TABS: { id: Tab; label: string; icon: string; intro: string }[] = [
  { id: 'muster', label: 'Muster Roll', icon: 'banner', intro: 'County workforce shares, levy pool, household knight upkeep, and hired companies.' },
  { id: 'knights', label: 'Knights', icon: 'kneel', intro: 'Sworn household knights, duties, hedge knights, knighthood candidates, squire dubbings, and guard watch.' },
  { id: 'claims', label: 'Claims', icon: 'scroll', intro: 'Title claims you hold, officers seeking new claims abroad, and lawful causes for war.' },
  { id: 'wars', label: 'Wars', icon: 'swords', intro: 'Active wars, war score and army orders, peace terms, faith decrees, prisoners, and truces.' },
  { id: 'realm', label: 'Realm', icon: 'realms', intro: 'Your liege, county governors, duchy and kingdom progress, royal charters, and empire.' },
];

type Pool = 'fields' | 'crafts' | 'trade' | 'arms';

const POOLS: { key: Pool; label: string }[] = [
  { key: 'fields', label: 'In the fields' },
  { key: 'crafts', label: 'At the crafts' },
  { key: 'trade', label: 'In trade' },
  { key: 'arms', label: 'Under arms' },
];

const TIER_RETINUE_STEPS = [0, 25, 50, 75, 100] as const;

const MISSION_LABEL: Record<string, string> = {
  fabricate_claim: 'Search the rolls for a claim',
  forge_pretext: 'Forge a pretext',
  sanctify_cause: 'Sanctify a cause',
};

const CLAIM_KIND: Record<string, string> = {
  fabricated: 'a claim found in the rolls',
  forged: 'a forged claim',
  holy: 'a holy cause',
  succession: 'a claim of blood',
  de_jure: 'a de jure claim',
};

const NUMBER_WORDS = [
  'none', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
  'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen',
  'nineteen', 'twenty',
];

const REASON_WORDS: Record<string, string> = {
  no_officer: 'that council seat is vacant',
  short_coin: 'insufficient coin in the treasury',
  no_slot: 'no free company slot (build a barracks or muster yard)',
  no_slots: 'no free company slot (build a barracks or muster yard)',
  not_eligible: 'requirements not met',
  not_heard: 'must be heard by the council first',
  needs_hearing: 'must be heard by the council first',
  not_yours: 'that title is not yours',
  unknown_action: 'unrecognised order',
  failed: 'could not be completed',
};

const INFO: Record<string, InfoCard> = {
  retinue: ECONOMY_INFO.retinue,
  tier_retinue: ECONOMY_INFO.tier_retinue,
  drill: ECONOMY_INFO.drill,
  patrol: ECONOMY_INFO.patrol,
  walls: ECONOMY_INFO.walls,
  bill: ECONOMY_INFO.bill,
  roll: {
    title: 'The marshal’s roll',
    what: 'Summary of your military strength. Click any row to jump to its tab.',
    how: [
      'Liable to the levy: county workers under arms minus men serving in hired companies.',
      'Room for more: open company slots provided by your barracks and muster yards.',
    ],
  },
  notices: {
    title: 'The book’s notices',
    what: 'Results of the last 8 military orders given while this book was open.',
  },
  knights: {
    title: 'Household knights',
    what: 'Sworn knights and their lances of men-at-arms. No cap — keep as many as your treasury can pay on the 1st of each month.',
    how: [
      'Skill tags show your Marshal’s estimate (low-skill Marshals can misjudge; once you see a knight fight, the rating is accurate).',
      'Patrol circuits run ~10 days out and 4 days resting at home.',
      'Rides with the host: checked knights march when your army musters (only if currently in the hall, not out on patrol or escort).',
      'Letting a knight go requires them to be in the hall and lowers opinion with them and their kin.',
      'Unpaid knights sulk after 1 month and may desert from month 2.',
    ],
  },
  hedge: {
    title: 'A hedge knight',
    what: 'Landless knight hired for an upfront fee plus monthly wages.',
    how: [
      'Your Marshal sends word; a hedge knight arrives at your gate within a few days and waits 3 days in Before You (B).',
      'Max 1 invitation at a time. Past wage arrears raise their asking fee or deter them.',
    ],
  },
  worthy: {
    title: 'Those worthy of knighthood',
    what: 'Household members (age 16+, seasoned skill or better) and your Captain of the Guard eligible for knighthood.',
    how: [
      'Raising one places their dubbing in Before You (B).',
      'Equipping a new knight costs £1 (240d) for horse and harness, vacates their old post, and starts a monthly knight’s wage.',
    ],
  },
  squires: {
    title: 'Squires of age',
    what: 'Squires ready to be dubbed knights. Choose the day, hour, and guests; give the accolade in the hall at the appointed hour.',
  },
  ceremonies: {
    title: 'Dubbings appointed',
    what: 'Scheduled knighting ceremonies. Be in the hall within 2 hours of the appointed time (tracked in Before You).',
  },
  captain: {
    title: 'The Captain of the Guard',
    what: 'Commands your seat’s watch and garrison defense; holds the 6th seat on your council.',
    how: ['Appointed or dismissed in the Council window (N); guard watch intensity is set below.'],
  },
  watch: {
    title: 'The watch',
    what: 'Guard alertness and monthly guard wage level at your seat.',
    how: ['Lax: lower guard wages, fewer intruders caught. Steady: standard wages and alertness. Hard: higher wages, more intruders caught.'],
  },
  people: {
    title: 'The people of a county',
    what: 'County population and how it is split across 4 labour pools (grows 0.5%/month up to +25% land capacity; war dead are permanent).',
    how: [
      'In the fields (60% baseline): county render (+15% max above 60%, down to −50% below; < 40% causes larder shortage).',
      'At the crafts (20% baseline): construction speed (up to 25% faster above 20%, down to 50% speed below).',
      'In trade (10% baseline): local trade volume (50%–150%).',
      'Under arms (10% baseline): men available for your levy and hired companies.',
    ],
  },
  aim: {
    title: 'The steward’s aim',
    what: 'Target workforce percentages across the 4 pools (always totals 100%).',
    how: ['− / + adjusts a pool by 5% and scales the other 3 proportionally. Workforce shifts up to 5%/month on the 1st of each month.'],
  },
  levy: {
    title: 'A full muster',
    what: 'Men this county raises when war begins (workers under arms minus men in hired companies).',
    how: ['Musters take 21 days for attackers, 14 days for defenders (−7 days with an armoury, minimum 7 days). Vassals send 70% strength.'],
  },
  works: {
    title: 'War works',
    what: 'Military buildings constructed on the Economy book’s Demesne tab (50% effect below 40% condition; stables give 0% when worn).',
    how: [
      'Barracks: +1 company slot, +1 man-at-arms per lance, lower larder use.',
      'Muster yard: +1 company slot, +0.25 levy combat edge.',
      'Armoury: +0.5 levy combat edge, −7 days muster time.',
      'Stables: +25% march speed, unlocks horse companies. Walls: up to level 3.',
    ],
  },
  companies: {
    title: 'Companies',
    what: 'Standing soldier bands hired into company slots for a monthly wage.',
    how: [
      'Spears: 20 men, 200d/month. Bows: 20 men, 220d/month (needs muster yard). Horse: 10 men, 300d/month (needs stables; −15% wage with stables).',
      'Combat strength scales with Drill (50% at None, 100% at Some, 150% at Hard). Companies reduced below 50% strength in battle break and disband.',
    ],
  },
  hire: {
    title: 'Raising a company',
    what: 'Requires 1 free company slot and at least 1 month’s wage in the treasury (billed on the 1st of next month).',
  },
  claims: {
    title: 'Claims',
    what: 'Lawful right to contest another ruler’s title in war (valid for 10 years).',
    how: ['Gained via council missions, passed-over succession, or holding ≥ 50% of a duchy or kingdom. Non-kin claimants cannot be named governor of that county.'],
  },
  missions: {
    title: 'Errands abroad',
    what: 'Council officers dispatched to secure new claims for a monthly fee.',
    how: [
      'Search the rolls (Chancellor): 90 days, 120d/month (adjacent or same-duchy counties).',
      'Forge a pretext (Spymaster): 45 days, 150d/month (up to 2 counties away; −30 opinion if caught).',
      'Sanctify a cause (Chaplain): 60 days, 60d/month (different-faith neighbour while faith fervour is high).',
    ],
  },
  officers: { title: 'Sending an officer', what: 'Opens that councillor’s seat in the Council window (N) to choose a target and view odds.' },
  causes: {
    title: 'Lawful causes',
    what: 'Wars you can declare today.',
    how: [
      'All causes except border raids require council hearing (“Put it to the council”) or royal decree first.',
      '“Draw up the letter” picks war aims; “Send the herald” (press twice) starts the war immediately.',
      'Vassal-on-vassal private wars cost −10 liege opinion and cannot cross realm borders.',
    ],
  },
  wars: {
    title: 'The wars',
    what: 'Active wars across the realm and detailed command controls for your own wars.',
    how: ['“Offer terms” proposes peace (leave all unchecked for white peace). “Give them what they came for” surrenders immediately (press twice).'],
  },
  tide: {
    title: 'How the war stands',
    what: 'War score bar from “we yield” (−100) to “they yield” (+100), with the white-peace band shaded in the middle.',
    how: ['Wars still inside the white-peace band end automatically after 540 days (180 days if either treasury is empty).'],
  },
  host: {
    title: 'Your host',
    what: 'Field orders for your army (instant in the same county, or carried by rider from afar).',
    how: [
      'Advance (attacker): march on an enemy stronghold. Hold: stay put. Withdraw: march home. Lift the leaguer (besieged defender): march to break the siege.',
      'Seek / Avoid battle toggles pitched battle stance. “Take command” lets you lead in person before muster completes.',
    ],
  },
  peace: {
    title: 'Terms of peace',
    what: 'Priced peace demands capped by your earned war score (or concessions offered when losing).',
    how: ['Costs: War cause 75, Fealty 45, Treasury share 5 per 10% (max 25), Release prisoners 10, Renounce claim 30, White peace 0. Press “Seal and send” twice.'],
  },
  summons: {
    title: 'Your liege’s call',
    what: 'War summons from your liege (must be answered before muster closes).',
    how: [
      'Answer the call: lead 70% of your levy in person. Send your banners: send 70% without going yourself.',
      'Pay scutage: pay 12d per man owed from county treasury. Refuse: send nothing (−20 liege opinion).',
    ],
  },
  captive: { title: 'Held for ransom', what: 'You were captured in battle; pay ransom from purse or treasury, or wait for peace.' },
  church: {
    title: 'The faith',
    what: 'Clergy war decrees paid in piety.',
    how: [
      'Call the holy war (40 piety, requires fervour ≥ 70, 90-day cooldown): boosts same-faith war zeal 5× for 90 days.',
      'Proclaim the Holy Peace (25 piety): blocks new wars between rulers of your faith for 60 days.',
    ],
  },
  prisoners: { title: 'Prisoners and hostages', what: 'Captives held at your seat; manage ransom, release, or judgment in the Prisoners window.' },
  truces: { title: 'Truces', what: 'Active peace treaties preventing war with the named realms until expiry.' },
  liege: { title: 'Your liege', what: 'Overlord to whom you owe fealty, war service, and tribute.' },
  governors: {
    title: 'Governors',
    what: 'Administrators assigned to counties outside your primary seat.',
    how: [
      'Ungoverned extra counties yield 70% render; governed counties yield 60%–100% based on the governor’s opinion of you (80% at neutral) and add martial skill to garrison.',
      'Must be age 16+, landless, governing no other county, and hold no claim on it (unless your kin).',
    ],
  },
  duchies: { title: 'The duchies', what: 'Hold ≥ 50% of a duchy’s counties to gain a claim on it and qualify to petition your liege for its charter.' },
  kingdoms: { title: 'The kingdoms', what: 'Hold ≥ 50% of a kingdom’s duchies to gain a claim on its crown.' },
  charter: {
    title: 'A ducal charter',
    what: 'Petition your liege for a duchy title (requires ≥ 50% of its counties, liege opinion ≥ 60, and a gift of 1 year’s ducal render).',
  },
  independence: {
    title: 'Independence',
    what: 'War to break fealty with your liege (requires council hearing). Victory grants independence; defeat forfeits up to 25% of treasury and sets a 5-year truce.',
  },
  empire: {
    title: 'The Empire',
    what: 'Unite 2 or more held kingdoms under a single imperial crown (one-time decree; press twice).',
  },
};

// ---------------------------------------------------------------------------
// The payload (GET /api/military/book). Everything optional: the book draws
// whatever the server sends and a missing block reads as empty.
// ---------------------------------------------------------------------------

interface Ref {
  cid: string;
  name: string;
  /** bf1107 H-UI-1: the officer's sex when the server sends it (not yet everywhere). */
  gender?: string;
}

interface MilTitle {
  id: string;
  name: string;
  tier?: string;
  primary?: boolean;
  county_id?: string | null;
  governor?: Ref | null;
}

interface MilLord {
  cid?: string;
  name?: string;
  kind?: 'top' | 'vassal' | null;
  war_title?: string;
  liege?: { title_id: string; name: string; ruler_name: string } | null;
  independent?: boolean;
  titles?: MilTitle[];
}

type PoolNums = Partial<Record<Pool, number>>;

interface MilCounty {
  county_id: string;
  title_id?: string;
  name?: string;
  people?: {
    total?: number;
    cap?: number;
    jobs?: PoolNums;
    target?: PoolNums;
    shares?: PoolNums;
    levy_pool?: number;
    summary?: string;
  } | null;
  adders?: {
    company_slots?: number;
    levy_edge?: number;
    muster_days?: number;
    march_mult?: number;
    walls?: number;
    /** Knights II R2: the barracks keeps one more man in every lance. */
    lance_men_add?: number;
    lance_larder_save?: number;
  } | null;
  works_built?: string[];
}

type Retinue = NonNullable<EconomyTitle['arms']>;

interface MilCompany {
  id: string;
  kind: string;
  name?: string;
  /** The place's NAME; home_loc is its id. */
  home?: string;
  home_loc?: string;
  size?: number;
  size_full?: number;
  drill?: string | number;
  readiness?: number;
  bound_count?: number;
  member_cids?: string[];
  has_stables?: boolean;
}

interface MilCompanyKind {
  kind: string;
  label?: string;
  size?: number;
  wage?: number;
  needs_work?: string[];
}

interface MilCause {
  cb: string;
  def_top: string;
  line?: string;
  counsel?: string;
  private?: boolean;
  heard?: boolean | string | null;
  needs_hearing?: boolean;
  terms?: { op: string; label: string }[];
}

interface MilClaim {
  kind?: string;
  title_id?: string;
  title_name?: string;
  holder_name?: string;
  expires_in_days?: number | null;
  cb?: string;
  def_top?: string;
  heard?: boolean | string | null;
}

interface MilMission {
  id: string;
  kind?: string;
  label?: string;
  officer_cid?: string;
  target_tid?: string;
  days_left?: number;
  state?: string;
  cost_month?: number;
}

type WarOverview = Awaited<ReturnType<BackendAPI['warOverview']>>;

/** P11b structured siege status from war_view.siege_fields(). */
interface WarSiegeFields { stage?: string; approach?: string; town_name?: string; town_fallen_day?: number | null; fallen?: boolean }

type HostOrderTarget = HostOrdersCard['targets'][number] & { approaches?: string[]; town_name?: string };
type BookHostOrdersCard = Omit<HostOrdersCard, 'targets'> & {
  target_loc?: string; approach?: string; approaches?: string[]; targets: HostOrderTarget[];
};

/** A war card as the book may receive it: today's shape plus the epic's
 *  sentences (host whereabouts, siege, terms) when the server sends them. */
type BookWarCard = WarCard & {
  host?: string;
  host_line?: string;
  siege?: string | WarSiegeFields | null;
  siege_line?: string;
  terms?: string | string[];
  front?: WarFront | null;
};

interface RealmRow {
  title_id: string;
  name?: string;
  holder_name?: string;
  held?: number;
  total?: number;
  claimed?: boolean;
  mine?: boolean;
}

interface MilitaryBook {
  lord?: MilLord | null;
  muster?: {
    counties?: MilCounty[];
    retinue?: Retinue | null;
    companies?: MilCompany[];
    company_kinds?: MilCompanyKind[];
    hire_options?: { kind: string; home_loc: string; home_name?: string }[];
    slots_free?: number;
  } | null;
  claims?: {
    held?: MilClaim[];
    missions?: MilMission[];
    eligible?: Partial<Record<string, { id: string; name: string }[]>>;
    officers?: Partial<Record<'chancellor' | 'spymaster' | 'chaplain' | 'marshal', Ref | null>>;
    /** The council block {eligible, line, causes}; a bare list is read too. */
    causes?: { eligible?: boolean; line?: string; causes?: MilCause[] } | MilCause[] | null;
    win?: string;
  } | null;
  wars?: (Partial<WarOverview> & { wars?: BookWarCard[] }) | null;
  realm?: {
    duchies?: RealmRow[];
    kingdoms?: RealmRow[];
    empire?: { eligible?: boolean; held_kingdoms?: number; exists?: boolean } | null;
    independence_cause?: MilCause | null;
    governor_candidates?: { cid: string; name: string; kin?: boolean; age?: number }[];
    charter?: { duchy_tid: string; gift?: number; eligible?: boolean } | null;
  } | null;
}

interface ActResult {
  ok: boolean;
  reason?: string;
  lines?: string[];
  [key: string]: unknown;
}

interface ComposeResult extends ActResult {
  terms?: { op: string; label: string }[];
  win?: string;
  heard?: boolean | string | null;
  needs_hearing?: boolean;
  private?: boolean;
  line?: string;
  counsel?: string;
  body_max?: number;
}

/** The declaration in hand: the terms the clerk offered, the lord's picks
 *  and his own words — kept across redraws until sealed. */
interface Draft {
  terms: { op: string; label: string }[];
  checked: Set<string>;
  body: string;
  bodyMax: number;
  win: string;
}

/** A priced term as /api/statecraft/act peace_terms sends it. */
interface PeaceTerm {
  id: string;
  label: string;
  price: number;
  excludes?: string[];
  options?: { id: string; pct: number; price: number; label: string }[];
}

interface PeaceComposeResult extends ActResult {
  mode?: string;
  demand?: number;
  sentence?: string;
  eta_line?: string;
  terms?: PeaceTerm[];
}

/** The peace terms in hand for one war: kept across redraws until sealed. */
interface PeaceDraft {
  mode: string;
  demand: number;
  sentence: string;
  eta: string;
  terms: PeaceTerm[];
  checked: Set<string>;
  gold: string;
}

type FixtureHost = Window & {
  __militaryFixture?: (payload: MilitaryBook) => void;
  /** The look bench's door to the Knights leaf (GET /api/knights's shape). */
  __knightsFixture?: (payload: KnightsPayload) => void;
};

// ---------------------------------------------------------------------------
// The Knights leaf (GET /api/knights, POST /api/knights/act — knights_api.py
// _build_payload). Skills come as feeling bands only. The captain block is
// drawn only when the server sends it (captain.captain_summary).
// ---------------------------------------------------------------------------

interface KnightRef {
  cid: string;
  name: string;
}

/** The five words of a fighting skill (skills.BAND_SLUGS); '' = untried. */
type BandSlug = 'hopeless' | 'green' | 'seasoned' | 'veteran' | 'master' | '';

/** Who judged the word (knights_api._judge_for_leaf): the Marshal, the lord's
 *  own eye (he has seen the knight at work), or nobody (no Marshal sits). */
type JudgedBy = 'marshal' | 'self' | 'none';

interface KnightRow {
  cid: string;
  name: string;
  /** 'hall' | 'patrol' | 'escort' | 'riding' | 'with_lord' | 'captive' */
  duty: string;
  duty_label: string;
  band: string;
  band_label: string;
  /** Knights II K8: the Marshal's word for the knight's skill at arms — a
   *  word, never a number — and who judged it. */
  band_word?: string;
  band_slug?: BandSlug;
  judged_by?: JudgedBy;
  /** Knights II K4: on patrol, riding the circuit (true) or home between
   *  rounds (false); recalled = riding home on the lord's word. knights.roster
   *  carries both; the leaf reads them when the payload passes them on. */
  out?: boolean;
  recalled?: boolean;
  /** Knights II K3: the men-at-arms of the knight's lance (knights.lance_men). */
  lance_men?: number;
  squire: KnightRef | null;
  rides: boolean;
  can_let_go: boolean;
  can_assign: boolean;
}

/** A worthy man (knights_api._worthy_candidates) or a captain candidate
 *  (captain.candidates_for): the same {cid, name, role, band, band_label}. */
interface KnightCandidate {
  cid: string;
  name: string;
  role?: string;
  band?: string;
  band_label?: string;
  band_word?: string;
  band_slug?: BandSlug;
  judged_by?: JudgedBy;
}

interface KnightCeremony {
  event_id: string;
  cid: string;
  name: string;
  /** A python date ordinal. */
  day: number;
  hour: number;
  /** 'scheduled' | 'gathering' | 'open' */
  state: string;
}

interface KnightCaptain {
  cid: string | null;
  name: string;
  band: string;
  band_label: string;
  /** 'lax' | 'steady' | 'hard' */
  watch: string;
  candidates?: KnightCandidate[];
  /** Character.gender ('Male' | 'Female'), when the server sends it; the
   *  block speaks of "him"/"her" by it, and in neutral words without it. */
  gender?: string | null;
}

interface KnightsPayload {
  title_id: string;
  title_name: string;
  /** Knights II K1: no cap — always null now (the coin is the limit). */
  cap: number | null;
  count: number;
  barracks: boolean;
  /** Pence a month for all the knights. */
  cost_month?: number;
  /** The same, already written in £ s d (finance_model.fmt_lsd). */
  wage_month: string;
  knights: KnightRow[];
  muster_ids: string[];
  hedge: { sent_for: boolean; detail: string };
  worthy: KnightCandidate[];
  squires_of_age: KnightRef[];
  ceremonies: KnightCeremony[];
  /** Always {free: null} since Knights II K1. */
  room: { free: number | null };
  /** captain.captain_summary (knights_api); absent on an older server. */
  captain?: KnightCaptain | null;
  captain_candidates?: KnightCandidate[];
  /** The watch again, beside the captain block. */
  watch?: string;
}

// A knight may be a Dame (Knights II K6): every line here names no "he".
// `does` is the line under the knight's present duty; `tip` (else `does`)
// the chip's hover, which may be read from another duty.
const KNIGHT_DUTIES: { id: 'hall' | 'patrol' | 'escort'; label: string; does: string; tip?: string }[] = [
  { id: 'hall', label: 'In the hall', does: 'Stationed at your seat (joins garrison and musters).', tip: 'Stationed at your seat. If recalled from patrol, rides home first.' },
  { id: 'patrol', label: 'On patrol', does: 'Patrols county roads against outlaws (~10 days out, 4 days resting).' },
  { id: 'escort', label: 'Guard a trade train', does: 'Reserved to guard merchant trains (assign on the Economy Roads tab).' },
];

/** The duty in words, from the roster's duty and the patrol flags. */
function dutyWords(r: KnightRow): string {
  switch (r.duty) {
    case 'hall':
      return 'In the hall';
    case 'patrol':
      if (r.recalled) return 'Riding home (recalled)';
      if (r.out === true) return 'On patrol, riding';
      if (r.out === false) return 'On patrol, home between rounds';
      return 'On patrol';
    case 'escort':
      return 'Set to guard trade trains';
    case 'riding':
      return 'Riding with the host';
    case 'with_lord':
      return 'Riding with you';
    case 'captive':
      return 'Held captive';
    default:
      return r.duty_label || 'In the hall';
  }
}

/** Who judged a knight's word, as a small note beside it. */
const JUDGED_NOTE: Record<JudgedBy, string> = {
  marshal: 'the Marshal’s judgement',
  self: 'your own eye',
  none: 'untried',
};

/** The lance in words: "with three men-at-arms". */
function lanceWords(men: number | undefined): string {
  if (men == null || !Number.isFinite(men)) return '';
  const n = Math.max(0, Math.round(men));
  if (n === 0) return 'rides with no men-at-arms';
  return `with ${numberWord(n)} ${n === 1 ? 'man-at-arms' : 'men-at-arms'}`;
}

/** A skill word as a tag, coloured by its band (kn-band-*), with who judged
 *  it in its tooltip. Never a number (user, 2026-10-18). */
function bandTag(word: string | undefined, slug: string | undefined, by: JudgedBy | undefined): string {
  const w = (word || '').trim();
  if (!w) return '';
  const cls = slug ? ` kn-band kn-band-${slug}` : ' kn-band';
  const tip = by === 'self' ? 'Skill at arms, as you have seen it yourself' : by === 'none' ? 'Skill at arms: no Marshal sits to judge it' : 'Skill at arms, in your Marshal’s judgement';
  return `<span class="ew-tag${cls}" title="${esc(tip)}">${esc(w)}</span>`;
}

const WATCH_LEVELS: { id: string; label: string; does: string }[] = [
  { id: 'lax', label: 'Lax', does: 'Lower monthly guard wages; fewer intruders caught.' },
  { id: 'steady', label: 'Steady', does: 'Standard guard wages and watch alertness.' },
  { id: 'hard', label: 'Hard', does: 'Higher monthly guard wages; more intruders caught.' },
];

const CEREMONY_STATE: Record<string, string> = {
  gathering: 'the guests are gathering',
  open: 'the hour is come: give the accolade in the hall',
};

/** The book's doors to the windows of realm statecraft 2.3/2.4 (UIOverlay
 *  sets them): the Council at a seat, the Prisoners. */
export interface MilitaryLinks {
  council?: (o: { seat: string; kind?: string }) => void;
  prisoners?: (cid?: string) => void;
  /** Realm Statecraft 3.4 & Pillar 4: open Rulers sheet or Diplomacy form (call / warning). */
  rulers?: (o: { form?: 'call' | 'warning'; war?: string; tid?: string | null }) => void;
  /** A soul's dossier over the book (the Knights leaf's names). */
  dossier?: (cid: string) => void;
}

export class MilitaryPanel extends FolioWindow {
  links: MilitaryLinks = {};
  private view: MilitaryBook | null = null;
  private failed = false;
  private tab: Tab = 'muster';
  /** The book's notice area: the last answers' lines, newest last. */
  private notices: Note[] = [];
  private readonly drafts = new Map<string, Draft>();
  /** Peace terms being composed, by war id. */
  private readonly peaceDrafts = new Map<string, PeaceDraft>();
  /** War ids whose host Orders… chip set is open. */
  private readonly ordersOpen = new Set<string>();
  /** Unsubmitted Advance target/approach picks per war (survive redraws). */
  private readonly hostPick = new Map<string, { target?: string; approach?: string }>();
  /** Calls to arms awaiting the lord's answer (statecraft pending list). */
  private callAsks: PendingAnswer[] = [];
  /** The Knights leaf's payload (GET /api/knights), read when the leaf is up. */
  private knights: KnightsPayload | null = null;
  private knightsFailed = false;
  /** Bumped by every knights read and act: a late answer is dropped. */
  private kSeq = 0;
  /** The knight whose "Let him go" confirm is open. */
  private letGoAsk = '';
  /** The squire whose knighting offer is being asked for. */
  private offerAsk = '';
  private knightSort: 'az' | 'mettle' = 'az';
  private staged = new Map<string, ProposalOp>();
  private pendingBatches: PendingBatch[] = [];
  private propBanner: { text: string; ok: boolean } | null = null;
  /** THE TOWN MUSTER YARD (towns M2/P6): set while the book was opened from a town Barracks —
   *  the Muster Roll leaf then shows THAT county's muster from GET /api/muster/state (companies,
   *  levy share, and every hire option the yard could raise, a blocked one with its reason),
   *  and "Raise it" goes to /api/muster/recruit. Null in the book's ordinary use, where blocked
   *  options stay hidden as they always were. The server gates every read and act on his
   *  standing in the barracks, so the scope holds no authority of its own. */
  private yard: { structureId: string } | null = null;
  private yardView: MusterYardState | null = null;
  private yardFailed = false;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'military-panel', prefix: 'mb', label: 'The Military', kicker: 'The Military' });
    // The Economy book's tokens and components (.ew-*) dress this book too:
    // the two are siblings and must read as one hand.
    this.frame.classList.add('ew');
    this.frame.addEventListener('change', (e) => this.onChange(e));
    // The live smoke's door, as the Economy book has one.
    (window as FixtureHost).__militaryFixture = (payload: MilitaryBook) => {
      this.show();
      this.seq++;
      this.renderFromPayload(payload);
    };
    // The bench's Knights leaf: the payload drawn as if read, any read in
    // flight dropped (kSeq), the leaf turned to.
    (window as FixtureHost).__knightsFixture = (payload: KnightsPayload) => {
      this.kSeq++;
      this.knights = payload;
      this.knightsFailed = false;
      this.tab = 'knights';
      this.render();
    };
    // A door from books that hold no handle on this one (the Economy book's
    // Arms leaf sends the lord here: one surface for the knights).
    window.addEventListener('sovereign:open-military', ((e: CustomEvent<{ tab?: string } | undefined>) => {
      const tab = TABS.find((x) => x.id === e.detail?.tab)?.id;
      this.openAt({ tab });
    }) as EventListener);
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else void this.open();
  }

  /** Open at a leaf, with a composer already drawn up: the Letters window's
   *  instrument tab sends peace and declarations through THIS book's own
   *  composers (one door each), never through a letter. */
  openAt(o: { tab?: Tab; peaceWar?: string; compose?: { cb: string; top: string } }): void {
    if (o.tab) this.tab = o.tab;
    void this.open().then(async () => {
      if (o.peaceWar && !this.peaceDrafts.has(o.peaceWar)) await this.openPeace(o.peaceWar);
      if (o.compose && !this.drafts.has(draftKey(o.compose.cb, o.compose.top))) {
        await this.compose(o.compose.cb, o.compose.top);
      }
    });
  }

  /** Opened from a town Barracks ("Inspect the muster"): the Muster Roll scoped to the county the
   *  yard stands in. `structureId` may be '' — the server then reads the barracks he stands in. */
  openMuster(structureId = ''): Promise<void> {
    this.yard = { structureId };
    this.yardView = null;
    this.yardFailed = false;
    this.tab = 'muster';
    return this.open();
  }

  /** The barracks scene is gone (he walked out): a scoped book closes with it. */
  closeMusterScope(): void {
    if (this.yard && this.isOpen()) this.close();
    this.yard = null;
    this.yardView = null;
  }

  open(): Promise<void> {
    if (!this.api) return Promise.resolve();
    if (this.show()) {
      this.notices = [];
      this.propBanner = null;
    }
    this.render();
    return this.refresh();
  }

  renderFromPayload(v: MilitaryBook): void {
    this.view = v ?? {};
    this.failed = false;
    this.render();
  }

  protected override infoCard(key: string): InfoCard | null {
    return INFO[key] ?? null;
  }

  protected override onClosed(): void {
    // A confirm left open is not carried into the next open.
    this.letGoAsk = '';
    this.offerAsk = '';
    this.hostPick.clear();
    // The yard's scope is the one open's: the book opened from the HUD is the whole roll again.
    this.yard = null;
    this.yardView = null;
    this.yardFailed = false;
  }

  // -------------------------------------------------------------------------
  // The wire — BackendAPI's base, the same fetch discipline as its helpers
  // -------------------------------------------------------------------------

  private async getBook(): Promise<MilitaryBook> {
    const api = this.api;
    if (!api) throw new Error('no api');
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 15_000);
    try {
      const res = await fetch(`${api.base}/api/military/book`, { signal: ctl.signal });
      if (!res.ok) throw new Error(`GET /api/military/book → HTTP ${res.status}`);
      return (await res.json()) as MilitaryBook;
    } finally {
      clearTimeout(timer);
    }
  }

  /** POST a route; an HTTP refusal comes back as {ok:false, reason}. */
  private async post<T extends ActResult>(path: string, body: unknown): Promise<T> {
    const api = this.api;
    if (!api) return { ok: false, reason: 'The clerk is not at the desk.' } as T;
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 120_000);
    try {
      const res = await fetch(`${api.base}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: ctl.signal,
      });
      if (!res.ok) {
        let detail = '';
        try {
          const d = ((await res.json()) as { detail?: unknown })?.detail;
          if (typeof d === 'string') detail = d;
        } catch {
          /* not JSON */
        }
        return { ok: false, reason: detail || 'The clerk cannot answer.' } as T;
      }
      return (await res.json()) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  private militaryAct(action: string, params: Record<string, unknown> = {}): Promise<ActResult> {
    return this.post('/api/military/act', { action, ...params });
  }

  /** GET /api/knights: the Knights leaf's whole payload. */
  private async getKnights(): Promise<KnightsPayload> {
    const api = this.api;
    if (!api) throw new Error('no api');
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 30_000);
    try {
      const res = await fetch(`${api.base}/api/knights`, { signal: ctl.signal });
      if (!res.ok) throw new Error(`GET /api/knights → HTTP ${res.status}`);
      return (await res.json()) as KnightsPayload;
    } finally {
      clearTimeout(timer);
    }
  }

  /** Read the Knights leaf afresh; a read overtaken by another, or by an act,
   *  or landing after the book closed, is dropped. */
  private async loadKnights(): Promise<void> {
    if (!this.api) return;
    const my = ++this.kSeq;
    const seq = this.seq;
    try {
      const k = await this.getKnights();
      if (my !== this.kSeq || seq !== this.seq) return;
      this.knights = k && typeof k === 'object' ? k : null;
      this.knightsFailed = !this.knights;
    } catch {
      if (my !== this.kSeq || seq !== this.seq) return;
      this.knightsFailed = true;
    }
    this.render();
  }

  /** Read the yard's muster afresh (scoped open only); a read landing after the book closed or
   *  was reopened is dropped. A refusal (not his county, no sergeant, the night) is a payload
   *  like any other: the leaf shows its reason. */
  private async loadYard(): Promise<void> {
    const api = this.api;
    const yard = this.yard;
    if (!api || !yard) return;
    const seq = this.seq;
    try {
      const s = await musterState(api, yard.structureId);
      if (seq !== this.seq || this.yard !== yard) return;
      this.yardView = s && typeof s === 'object' ? s : null;
      this.yardFailed = !this.yardView;
    } catch {
      if (seq !== this.seq || this.yard !== yard) return;
      this.yardFailed = true;
    }
    this.render();
  }

  private async refresh(withKnights = this.tab === 'knights'): Promise<void> {
    if (!this.api) return;
    if (withKnights) void this.loadKnights();
    if (this.yard) void this.loadYard();
    try {
      // The calls to arms awaiting the lord (Realm Statecraft 3.2/3.4): the
      // pending list is ONE list; this book shows the ones whose war it holds.
      const [book, pend, batches] = await Promise.all([
        this.getBook(),
        this.api.statecraftPending().catch((): null => null),
        fetchPendingProposals(this.api, 'military').catch((): PendingBatch[] => []),
      ]);
      if (book.wars?.captive && !book.wars.captivity) {
        const ov = await this.api.warOverview().catch((): null => null);
        if (ov?.captivity) book.wars.captivity = ov.captivity;
      }
      this.pendingBatches = batches;
      this.callAsks = (pend?.pending ?? []).filter((p) => p.kind === 'call_to_arms');
      this.renderFromPayload(book);
    } catch {
      if (this.view) {
        this.render();
        return;
      }
      this.failed = true;
      this.render();
    }
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private render(): void {
    if (!this.isOpen()) return;
    const v = this.view;
    if (!v) {
      const msg = this.failed ? 'The muster rolls cannot be found.' : 'Fetching the muster rolls…';
      this.setSub(msg);
      this.paintPage('left', `<div class="lw-wait">${esc(msg)}</div>`, false);
      this.paintPage('right', `<div class="lw-blank">${ico('swords')}<div>${esc(msg)}</div></div>`, false);
      return;
    }
    this.setSub(this.subLine(v));
    let left: string;
    try {
      left = this.leftPage(v);
    } catch {
      left = `<section class="lw-sec">${this.head('swords', 'The marshal’s roll')}</section>`;
    }
    this.paintPage('left', left);
    this.paintPage('right', this.rightPage(v));
  }

  private subLine(v: MilitaryBook): string {
    const lord = v.lord ?? {};
    const bits: string[] = [];
    const seat = lord.titles?.find((t) => t.id === lord.war_title)?.name ?? lord.titles?.find((t) => t.primary)?.name;
    if (seat) bits.push(seat);
    const mine = v.wars?.my_wars ?? [];
    bits.push(mine.length ? `${numberWord(mine.length)} war${mine.length === 1 ? '' : 's'} of your own` : 'at peace');
    if (v.wars?.captive || v.wars?.captivity) bits.push('held for ransom');
    const want = this.wanting(v);
    if (want) bits.push(`${numberWord(want)} answer${want === 1 ? '' : 's'} awaited`);
    return capital(bits.join(' · '));
  }

  /** What waits on the lord's word in the Wars leaf: the calls to arms, the
   *  crowns' peace offers, an unanswered summons, his own ransom. */
  private wanting(v: MilitaryBook): number {
    const w = v.wars ?? {};
    let n = this.callAsks.length;
    for (const m of w.my_wars ?? []) n += (m.peace_offers ?? []).length;
    if (w.your_part && !w.your_part.answered && !w.your_part.closed) n++;
    if (w.captive || w.captivity) n++;
    return n;
  }

  private note(key: string): string {
    return this.noteHtml(key);
  }

  /** The marshal's summary — always open on the left. */
  private leftPage(v: MilitaryBook): string {
    const lord = v.lord ?? {};
    const m = v.muster ?? {};
    const counties = m.counties ?? [];
    const people = counties.reduce((s, c) => s + num(c.people?.total), 0);
    const levy = counties.reduce((s, c) => s + num(c.people?.levy_pool), 0);
    const companies = m.companies ?? [];
    const men = companies.reduce((s, c) => s + num(c.size), 0);
    const ret = m.retinue;
    const claims = v.claims ?? {};
    const wars = v.wars?.wars ?? [];
    const mine = v.wars?.my_wars ?? [];

    let html = '';
    // 1. Who you are and whom you answer to.
    const seat = lord.titles?.find((t) => t.id === lord.war_title) ?? lord.titles?.find((t) => t.primary) ?? null;
    if (lord.name) {
      html +=
        '<div class="mb-lord">' +
        (lord.cid ? faceSlot(lord.cid, lord.name, 'lg') : '') +
        '<div class="mb-lordw">' +
        `<div class="mb-lordn">${esc(lord.name)}</div>` +
        (seat ? `<div class="mb-lordt">${titleArmsSlot(seat.id, 20)}<span>${esc(seat.name)}</span></div>` : '') +
        '</div></div>';
    }
    html += `<p class="mb-liege">${esc(liegeLine(lord))}</p>`;

    // 2. The roll at a glance: each line a door to its leaf.
    const rows: { icon: string; label: string; value: string; tab: Tab }[] = [];
    if (counties.length) rows.push({ icon: 'hamlet', label: 'People of your counties', value: String(people), tab: 'muster' });
    if (counties.length) rows.push({ icon: 'banner', label: 'Liable to the levy', value: `${levy} men`, tab: 'muster' });
    if (ret) rows.push({ icon: 'swords', label: 'Household knights', value: String(num(ret.retinue)), tab: 'knights' });
    if (ret?.tier_retinue && num(ret.tier_retinue.max_banners) > 0) {
      rows.push({
        icon: 'banner',
        label: 'Standing retinue',
        value: `${num(ret.tier_retinue.banners)} / ${num(ret.tier_retinue.max_banners)} banners`,
        tab: 'muster',
      });
    }
    rows.push({
      icon: 'swords',
      label: 'Companies in your pay',
      value: companies.length ? `${companies.length} (${men} men)` : 'none',
      tab: 'muster',
    });
    if (m.slots_free != null) rows.push({ icon: 'keep', label: 'Room for more', value: String(num(m.slots_free)), tab: 'muster' });
    rows.push({ icon: 'scroll', label: 'Claims held', value: String((claims.held ?? []).length), tab: 'claims' });
    rows.push({ icon: 'travel', label: 'Errands abroad', value: String((claims.missions ?? []).length), tab: 'claims' });
    rows.push({ icon: 'war', label: 'Wars of your own', value: String(mine.length), tab: 'wars' });
    html +=
      `<section class="lw-sec ew-sec">${this.head('swords', 'The marshal’s roll', '', 'roll')}` +
      '<div class="mb-stats">' +
      rows
        .map(
          (r) =>
            `<button type="button" class="mb-stat" data-act="tab" data-tab="${r.tab}" title="Open ${esc(tabLabel(r.tab))}">` +
            `${ico(r.icon)}<span class="mb-statl">${esc(r.label)}</span><b>${esc(r.value)}</b></button>`,
        )
        .join('') +
      '</div></section>';

    // 3. What wants you.
    const alerts: string[] = [];
    const isCaptive = !!(v.wars?.captive || v.wars?.captivity);
    if (isCaptive) {
      const pd = v.wars?.captivity?.price_demand;
      const cLine = v.wars?.captivity?.cause === 'hostage'
        ? 'You are held as a hostage.'
        : pd ? `Your captor demands terms: ${pd.price_label || pd.price}.` : 'You are held for ransom.';
      alerts.push(`<button type="button" class="ew-alert bad" data-act="tab" data-tab="wars">${ico('warn')}<span>${esc(cLine)}</span>${ico('chevron-right', 'ew-go')}</button>`);
    }
    const threats = v.wars?.threats ?? [];
    if (threats.length) {
      const sureN = threats.filter((t) => t.level === 'sure').length;
      const tLine = threats.length === 1 ? `${threats[0].attacker_name} shows signs of war.` : `${capital(numberWord(threats.length))} neighbours show signs of war.`;
      alerts.push(`<button type="button" class="ew-alert${sureN ? ' bad' : ''}" data-act="tab" data-tab="wars">${ico('warn')}<span>${esc(tLine)}</span>${ico('chevron-right', 'ew-go')}</button>`);
    }
    const want = this.wanting(v) - (isCaptive ? 1 : 0);
    if (want) {
      alerts.push(
        `<button type="button" class="ew-alert" data-act="tab" data-tab="wars">${ico('letter')}<span>${capital(numberWord(want))} answer${want === 1 ? '' : 's'} awaited in the Wars.</span>${ico('chevron-right', 'ew-go')}</button>`,
      );
    }
    if (wars.length) {
      alerts.push(
        `<button type="button" class="ew-alert" data-act="tab" data-tab="wars">${ico('war')}<span>${wars.length === 1 ? 'A war is' : `${capital(numberWord(wars.length))} wars are`} afoot in the realm.</span>${ico('chevron-right', 'ew-go')}</button>`,
      );
    }
    if (ret?.arrears_months) {
      alerts.push(
        `<button type="button" class="ew-alert bad" data-act="tab" data-tab="muster">${ico('coffers')}<span>The knights are ${ret.arrears_months} month${ret.arrears_months > 1 ? 's' : ''} unpaid.</span>${ico('chevron-right', 'ew-go')}</button>`,
      );
    }
    if (alerts.length) {
      html += `<section class="lw-sec ew-sec">${this.head('warn', 'Wants your eye', String(alerts.length))}<div class="ew-alerts">${alerts.join('')}</div></section>`;
    }

    // 4. The book's notices.
    html += `<section class="lw-sec ew-sec">${this.head('journal', 'The book’s notices', '', 'notices')}`;
    html += this.notices.length
      ? `<ul class="ew-tidings">${[...this.notices]
          .reverse()
          .map((n) => `<li class="${n.ok ? '' : 'neg'}">${esc(n.text)}</li>`)
          .join('')}</ul>`
      : '<div class="lw-quiet">No orders given since the book was opened.</div>';
    html += '</section>';
    return html;
  }

  private rightPage(v: MilitaryBook): string {
    const want = this.wanting(v);
    let html = '<div class="fo-tabrow ew-tabs mb-tabs" role="tablist">';
    for (const x of TABS) {
      const n = x.id === 'wars' ? want : 0;
      html +=
        `<button type="button" class="fo-tab ew-tab${x.id === this.tab ? ' active' : ''}" data-act="tab" data-tab="${x.id}" role="tab" aria-selected="${x.id === this.tab}">` +
        `${ico(x.icon)}<span class="ew-tabl">${esc(x.label)}</span>${n ? `<span class="ew-dot" title="${n} awaiting your answer">${n}</span>` : ''}</button>`;
    }
    html += '</div>';
    const meta = TABS.find((x) => x.id === this.tab) ?? TABS[0];
    html += `<p class="ew-intro">${esc(meta.intro)}</p>`;
    let leaf: string;
    try {
      if (this.tab === 'muster') leaf = this.musterLeaf(v);
      else if (this.tab === 'knights') leaf = this.knightsLeaf();
      else if (this.tab === 'claims') leaf = this.claimsLeaf(v);
      else if (this.tab === 'wars') leaf = this.warsLeaf(v);
      else leaf = this.realmLeaf(v);
    } catch {
      leaf = '<div class="lw-quiet">This leaf of the roll is blotted and cannot be read.</div>';
    }
    return html + `<div class="ew-leaf fw-scroll mb-leaf">${this.proposalsTopHtml()}${leaf}</div>${this.proposalBarHtml()}`;
  }

  private stageOp(key: string, op: ProposalOp | null): void {
    if (!op) this.staged.delete(key);
    else this.staged.set(key, op);
    this.propBanner = null;
    this.render();
  }

  private stagedTag(key: string): string {
    const op = this.staged.get(key);
    return op ? `<div class="ew-pending ew-staged">${ico('quill')}<span>Staged for Marshal: ${esc(op.label)}</span></div>` : '';
  }

  private proposalsTopHtml(): string {
    let html = '';
    if (this.propBanner) {
      html += `<div class="ew-prop-banner ${this.propBanner.ok ? 'ok' : 'bad'}">${ico(this.propBanner.ok ? 'voice' : 'warn')}<span>${esc(this.propBanner.text)}</span></div>`;
    }
    for (const b of this.pendingBatches) {
      const sum = b.summary || (b.ops ?? []).map((o) => o.label).join('; ');
      if (b.status === 'pushed_back') {
        html +=
          '<div class="ew-card ew-alarm ew-pushback">' +
          `<div class="ew-ch">${ico('warn')}<span class="ew-cht">${esc(b.officer_name || 'Your Marshal')} pushes back</span><span class="ew-tag">${esc(b.officer_role || 'Marshal')}</span></div>` +
          (sum ? `<div class="ew-fine">Proposed orders: ${esc(sum)}</div>` : '') +
          `<p class="ew-p ew-quote">“${esc(b.reply)}”</p>` +
          '<div class="ew-act">' +
          `<button type="button" class="tp-chip ew-grave" data-act="batch-overrule" data-batch="${esc(b.batch_id)}" ${this.busy ? 'disabled' : ''}>Overrule — Do as ordered</button>` +
          `<button type="button" class="tp-chip" data-act="batch-withdraw" data-batch="${esc(b.batch_id)}" ${this.busy ? 'disabled' : ''}>Withdraw / Revise</button>` +
          '</div></div>';
      } else if (b.status === 'in_transit') {
        html += `<div class="ew-prop-banner ok">${ico('send')}<span>In transit to ${esc(b.officer_name || 'your Marshal')}${sum ? `: ${esc(sum)}` : ''}.</span></div>`;
      }
    }
    return html;
  }

  private proposalBarHtml(): string {
    const n = this.staged.size;
    if (!n) return '';
    const labels = [...this.staged.values()].map((o) => o.label).join(' · ');
    return (
      '<div class="ew-prop-bar">' +
      `<div class="ew-prop-info"><b>${n} pending ${n === 1 ? 'order' : 'orders'} for Marshal</b><span>${esc(labels)}</span></div>` +
      '<div class="ew-prop-btns">' +
      `<button type="button" class="tp-chip ew-gold" data-act="prop-send" ${this.busy ? 'disabled' : ''}>Send Proposal</button>` +
      `<button type="button" class="tp-chip" data-act="prop-discard" ${this.busy ? 'disabled' : ''}>Discard</button>` +
      '</div></div>'
    );
  }

  // ---- 1. The Muster Roll -------------------------------------------------

  /** The town muster yard's leaf (scoped open): this county's people and levy, the companies
   *  whose home lies in it, and what the yard could raise — a blocked option SHOWN, greyed, with
   *  the server's reason. A refusal of the whole yard is said plainly, nothing else drawn. */
  private yardLeaf(): string {
    const s = this.yardView;
    const back =
      '<div class="ew-act"><span class="ew-does">This leaf shows the one county whose barracks you stand in.</span>' +
      '<button type="button" class="ew-link" data-act="yard-leave">Your whole muster roll</button></div>';
    if (!s) {
      const msg = this.yardFailed ? 'The sergeant’s roll cannot be read just now.' : 'The sergeant fetches the roll…';
      return `<section class="ew-sec2">${this.head('banner', 'The muster yard')}<div class="lw-quiet">${esc(msg)}</div></section>`;
    }
    const place = s.town || s.settlement_name || '';
    const title = place ? `The muster yard of ${place}` : 'The muster yard';
    if (!s.ok) {
      return (
        `<section class="ew-sec2">${this.head('banner', title)}` +
        `<div class="ew-fact">${ico('warn')}<span>${esc(sentenceOf(s.reason || 'The yard will not muster for you.'))}</span></div>` +
        '</section>' + back
      );
    }
    let html = `<section class="ew-sec2">${this.head('banner', title)}`;
    const bits: string[] = [];
    if (s.county_name) bits.push(s.county_name);
    if (s.sergeant?.name) bits.push(`${s.sergeant.name} keeps the roll`);
    if (s.treasury != null) bits.push(`the county’s coffers ${fmtLSD(num(s.treasury))}`);
    if (bits.length) html += `<p class="ew-p">${esc(capital(bits.join(' · ')))}.</p>`;
    html += `<div class="ew-fact">${ico('banner')}<span><b>${num(s.levy_share)}%</b> of the county under arms` +
      `${s.levy_target != null ? `, the steward’s aim ${num(s.levy_target)}%` : ''}</span>${this.info('levy')}</div>`;
    // The county's own block (the Military book's shape: county_muster_row), aim controls and all.
    const c = s.county as MilCounty | null | undefined;
    if (c && c.county_id) {
      html += `</section><section class="ew-sec2">${this.head('hamlet', 'The people of the county', '', 'people')}${this.countyBlock(c)}</section>`;
    } else {
      html += `<div class="ew-fact">${ico('banner')}<span>A full muster would raise <b>${num(s.levy_pool)}</b> men</span></div></section>`;
    }

    const kinds = s.company_kinds ?? [];
    const kindOf = (k: string): MilCompanyKind | undefined => kinds.find((x) => x.kind === k);
    const list = s.companies ?? [];
    const slots = num(s.slots_free);
    html += `<section class="ew-sec2">${this.head('banner', 'Companies of this county', list.length ? String(list.length) : '', 'companies')}`;
    html += list.length
      ? list
          .map((co) => {
            const k = kindOf(co.kind);
            const size = co.size_full ? `${num(co.size)} of ${num(co.size_full)} men` : `${num(co.size)} men`;
            return (
              '<div class="ew-card">' +
              `<div class="ew-ch">${ico('banner')}<span class="ew-cht">${esc(co.name || k?.label || words(co.kind))}</span><span class="ew-chr">${esc(size)}</span></div>` +
              `<p class="ew-p">${esc(`${k?.label ?? words(co.kind)}${co.home ? ` of ${co.home}` : ''}`)}</p></div>`
            );
          })
          .join('')
      : '<div class="lw-quiet">No company of yours has its home in this county.</div>';

    const hire = s.hire_options ?? [];
    html += `<div class="ew-subh">${ico('page')}<span>What this yard can raise</span>${this.info('hire')}</div>`;
    html += `<div class="ew-fine">${slots > 0 ? `Room for ${slots} more ${slots === 1 ? 'company' : 'companies'} in your pay.` : 'No room for another company; the war works make room.'}</div>`;
    if (!hire.length) {
      html += '<div class="lw-quiet">The yard raises nothing.</div>';
    } else {
      html += '<div class="mb-hires">';
      html += hire
        .map((o, i) => {
          const bits: string[] = [];
          if (o.size) bits.push(`${o.size} men`);
          if (o.wage) bits.push(`${fmtLSD(o.wage)} a month`);
          if (o.surcharge) bits.push(`${fmtLSD(o.surcharge)} to bring in their arms`);
          const why = o.ok ? '' : sentenceOf(o.why_not || words(o.reason) || 'it cannot be raised');
          return (
            '<div class="mb-hire">' +
            `<div class="mb-hiren">${esc(o.label || words(o.kind))} <span>raised at ${esc(o.home_name || place)}</span></div>` +
            (bits.length ? `<div class="ew-fine">${esc(bits.join(' · '))}</div>` : '') +
            (why ? `<div class="ew-fine">${ico('warn')}<span>${esc(why)}</span></div>` : '') +
            `<button type="button" class="tp-chip" data-act="yard-raise" data-i="${i}" ${o.ok && !this.busy ? '' : 'disabled'} title="${esc(o.ok ? 'Raise this company into your pay' : why)}">Raise it</button>` +
            this.note(`yard:${i}`) +
            '</div>'
          );
        })
        .join('');
      html += '</div>';
    }
    return html + '</section>' + back;
  }

  private musterLeaf(v: MilitaryBook): string {
    if (this.yard) return this.yardLeaf();
    const m = v.muster ?? {};
    const counties = m.counties ?? [];
    let html = `<section class="ew-sec2">${this.head('hamlet', 'The people of your counties', counties.length > 1 ? String(counties.length) : '', 'people')}`;
    html += counties.length
      ? counties.map((c) => this.countyBlock(c)).join('')
      : '<div class="lw-quiet">No county answers to your muster.</div>';
    html += '</section>';

    html += `<section class="ew-sec2">${this.head('swords', 'Household knights', '', 'retinue')}`;
    html += this.retinueBlock(m.retinue ?? null);
    html += '</section>';

    html += this.companiesBlock(m);
    return html;
  }

  private countyBlock(c: MilCounty): string {
    const p = c.people ?? null;
    const name = c.name ?? c.county_id;
    let html = `<section class="ew-county mb-county"><div class="ew-cohead">${ico('hamlet')}<span>${esc(name)}</span></div>`;
    if (!p) {
      html += '<div class="lw-quiet">The reeve has not yet counted the people.</div>';
      return html + this.addersBlock(c) + '</section>';
    }
    html +=
      `<div class="ew-fact">${ico('house')}<span>The people <b>${num(p.total)}</b>${p.cap ? ` of ${num(p.cap)} the land will feed` : ''}</span></div>` +
      (p.cap ? progress(num(p.total), num(p.cap)) : '');
    if (p.summary) html += `<p class="ew-p">${esc(p.summary)}</p>`;

    const jobs = p.jobs ?? {};
    const shares = pctMap(p.shares ?? {});
    const target = pctMap(p.target ?? {});
    html += `<div class="mb-poolh"><span>Work</span><span>Folk</span><span>Current &amp; aim</span><span>Aim</span></div>`;
    html += '<div class="mb-pools">';
    for (const pool of POOLS) {
      const share = shares[pool.key];
      const stAim = this.staged.get(`workforce_aim:${c.county_id}:${pool.key}`)?.args.aim as number | undefined;
      const aim = stAim ?? target[pool.key];
      const base = aim ?? share ?? 0;
      const down = Math.max(0, base - 5);
      const up = Math.min(100, base + 5);
      const lower = pool.label.toLowerCase();
      html +=
        '<div class="mb-pool">' +
        `<span class="mb-pooln">${pool.label}</span>` +
        `<span class="mb-poolf">${num(jobs[pool.key])}</span>` +
        `<span class="mb-share" title="${esc(`${share == null ? 'Not counted' : `${share}% now`}${aim == null ? '' : ` · aim ${aim}%`}`)}">` +
        `<span class="mb-sbar"><i style="width:${clampPct(share ?? 0)}%"></i>${aim == null ? '' : `<s style="left:${clampPct(aim)}%"></s>`}</span>` +
        `<em>${share == null ? '' : `${share}%`}</em></span>` +
        '<span class="mb-step">' +
        `<button type="button" class="tp-chip mb-sbtn" data-act="target" data-county="${esc(c.county_id)}" data-pool="${pool.key}"
          data-pct="${down}" ${base > 0 ? '' : 'disabled'} title="${esc(base > 0 ? `Lower aim for ${lower} to ${down}%` : 'Already at 0%')}" aria-label="Lower the aim">−</button>` +
        `<span class="mb-aim">${aim == null ? '—' : `${aim}%`}</span>` +
        `<button type="button" class="tp-chip mb-sbtn" data-act="target" data-county="${esc(c.county_id)}" data-pool="${pool.key}"
          data-pct="${up}" ${base < 100 ? '' : 'disabled'} title="${esc(base < 100 ? `Raise aim for ${lower} to ${up}%` : 'Already at 100%')}" aria-label="Raise the aim">+</button>` +
        '</span></div>';
    }
    html += '</div>';
    html += POOLS.map((pool) => this.stagedTag(`workforce_aim:${c.county_id}:${pool.key}`)).join('');
    html += `<div class="ew-fine">Workforce shifts up to 5% per month toward the aim.${this.info('aim')}</div>`;
    html += this.note(`target:${c.county_id}`);
    html += `<div class="ew-fact">${ico('banner')}<span>A full muster would raise <b>${num(p.levy_pool)}</b> men</span>${this.info('levy')}</div>`;
    return html + this.addersBlock(c) + '</section>';
  }

  private addersBlock(c: MilCounty): string {
    const built = c.works_built ?? [];
    const lines = adderLines(c.adders ?? null);
    if (!built.length && !lines.length) {
      return `<div class="ew-fine">${ico('keep')}<span>No war work stands here.</span>${this.info('works')}</div>`;
    }
    return (
      (built.length
        ? `<div class="ew-fact">${ico('keep')}<span>Built for war: ${built.map((b) => `<span class="ew-tag">${esc(words(b))}</span>`).join(' ')}</span>${this.info('works')}</div>`
        : '') +
      lines.map((l) => `<div class="ew-fine">${esc(capital(l))}.</div>`).join('')
    );
  }

  /** The household knights, drill and the knights out of the hall — drawn as
   *  the Economy book's Arms leaf draws them. No cap since Knights II K1:
   *  a count and what it costs, never pips. */
  private retinueBlock(a: Retinue | null): string {
    if (!a) return '<div class="lw-quiet">The marshal keeps no roll of household knights.</div>';
    const pending = a.retinue_next != null && a.retinue_next !== a.retinue;
    const bill = a.bill ?? { retinue: 0, drill: 0, total: 0 };
    const after = a.bill_after ?? bill;
    const have = num(a.retinue);
    const cost = num(a.cost_month ?? bill.retinue);

    let html = '<div class="ew-card">';
    html += `<div class="ew-ch">${ico('swords')}<span class="ew-cht">Knights you keep</span><span class="ew-chr"><b>${have}</b> ${have === 1 ? 'knight' : 'knights'}</span></div>`;
    if (pending) html += `<div class="ew-pending">${ico('minute')}<span>${num(a.retinue_next)} once the next account is struck.</span></div>`;
    html += `<div class="ew-fact">${ico('coffers')}<span>Their wages: <b>${esc(fmtLSD(cost))}</b> a month, lances and all</span></div>`;
    // One surface for the knights: they are taken, posted and let go by name
    // on the Knights leaf, never by count here.
    html +=
      '<div class="ew-act">' +
      `<span class="ew-does">Base wage: ${esc(fmtLSD(num(a.wage_each)))}/month per knight, plus lance men-at-arms. Hire, assign, or dismiss knights on the Knights leaf.</span>` +
      '<button type="button" class="ew-link" data-act="tab" data-tab="knights">Open the Knights leaf</button></div>' +
      `<div class="ew-fine">${num(a.in_hall)} in the hall${a.barracks ? ' · barracks add +1 man per lance' : ''}</div>` +
      this.note('arms:retinue') +
      '</div>';

    const tid = this.armsTitle();
    const tr = a.tier_retinue && num(a.tier_retinue.max_banners) > 0 ? a.tier_retinue : null;
    if (tr) {
      const nowPct = num(tr.pct);
      const nextPct = tr.pct_next != null ? num(tr.pct_next) : null;
      const stPct = this.staged.get(`tier_retinue:${tid}`)?.args.pct as number | undefined;
      const chosenPct = stPct ?? nextPct ?? nowPct;
      const maxB = num(tr.max_banners);
      const actB = num(tr.banners);
      const wageEach = num(tr.wage_per_banner);
      const costNow = num(tr.cost_month);
      const chosenB = Math.round((maxB * chosenPct) / 100);
      const chosenCost = chosenB * wageEach;
      const missed = num(tr.missed_months);
      const stepTip = (p: number): string => {
        const b = Math.round((maxB * p) / 100);
        return `${p}% (${b} banners · ${fmtLSD(b * wageEach)}/month)`;
      };
      html +=
        `<div class="ew-card"><div class="ew-ch">${ico('banner')}<span class="ew-cht">Standing Retinue</span>${this.info('tier_retinue')}<span class="ew-chr"><b>${actB}</b> / ${maxB} banners</span></div>` +
        `<div class="ew-fact">${ico('coffers')}<span>Monthly upkeep: <b>${esc(fmtLSD(costNow))}</b>/month (${nowPct}% · ${esc(fmtLSD(wageEach))}/banner)</span></div>` +
        `<div class="fo-cap ew-cap" role="radiogroup" aria-label="Standing Retinue">${TIER_RETINUE_STEPS
          .map(
            (p) =>
              `<button type="button" class="fo-copt${p === chosenPct ? ' on' : ''}" data-act="tier-retinue" data-v="${p}" role="radio" aria-checked="${p === chosenPct}" title="${esc(stepTip(p))}">${p}%</button>`,
          )
          .join('')}</div>` +
        `<div class="ew-does">${chosenPct}% muster: ${chosenB} of ${maxB} banners (${esc(fmtLSD(chosenCost))}/month). Applies on the 1st of next month.</div>` +
        (nextPct != null && nextPct !== nowPct && stPct === undefined
          ? `<div class="ew-pending">${ico('minute')}<span>${nowPct}% until the 1st of next month, then ${nextPct}% (${esc(fmtLSD(num(tr.cost_month_after)))}/month).</span></div>`
          : '') +
        (missed > 0
          ? `<div class="ew-fact bad">${ico('warn')}<span>Arrears erosion: ${missed} month${missed === 1 ? '' : 's'} unpaid — standing retinue at ${Math.round(num(tr.erosion_mult) * 100)}% strength.</span></div>`
          : '') +
        this.stagedTag(`tier_retinue:${tid}`) +
        '</div>';
    }

    // Drill: a capsule, the chosen level's consequence beneath it.
    const levels = a.drill_levels ?? [];
    const now = a.drill;
    const stDrill = this.staged.get(`drill:${tid}`)?.args.drill as string | undefined;
    const then = stDrill ?? a.drill_next ?? a.drill;
    const doesOf = (l: { key: string; cost: number; edge: number }): string =>
      `${fmtLSD(l.cost)}/month${l.edge ? ` · combat edge ${l.edge > 0 ? '+' : ''}${l.edge}` : ' · no combat edge'}.`;
    const shown = levels.find((l) => l.key === then) ?? levels.find((l) => l.key === now);
    html +=
      `<div class="ew-card"><div class="ew-ch">${ico('banner')}<span class="ew-cht">Drill</span>${this.info('drill')}</div>` +
      (levels.length
        ? `<div class="fo-cap ew-cap mb-drill" role="radiogroup" aria-label="Drill">${levels
            .map(
              (l) =>
                `<button type="button" class="fo-copt${l.key === then ? ' on' : ''}" data-act="drill" data-v="${esc(l.key)}" role="radio" aria-checked="${l.key === then}" title="${esc(doesOf(l))}">${esc(capital(l.key))}</button>`,
            )
            .join('')}</div>`
        : '<div class="lw-quiet">The marshal names no drill.</div>') +
      (shown ? `<div class="ew-does">${esc(doesOf(shown))}</div>` : '') +
      (then !== now && !stDrill
        ? `<div class="ew-pending">${ico('minute')}<span>${esc(capital(now))} until the 1st of next month, then ${esc(then.toLowerCase())}.</span></div>`
        : '') +
      this.stagedTag(`drill:${tid}`) +
      this.note('arms:drill') +
      '</div>';

    // Read-only (R4 N1): an integer "Send them" here posted a bare count and
    // reshuffled the per-knight duties set by name on the Knights leaf.
    html +=
      `<div class="ew-card"><div class="ew-ch">${ico('travel')}<span class="ew-cht">Out of the hall</span>${this.info('patrol')}</div>` +
      '<div class="ew-act">' +
      `<span class="ew-does"><b>${num(a.patrol)}</b> on patrol · <b>${num(a.escort)}</b> to guard trade trains · <b>${num(a.in_hall)}</b> in the hall</span>` +
      '<button type="button" class="ew-link" data-act="tab" data-tab="knights">Post them on the Knights leaf</button></div>' +
      '<div class="ew-does">Patrols cut county road banditry (stronger lances cut more). Escort knights wait at the hall until assigned to a trade train. Away knights still draw wages and do not join a field muster.</div>' +
      '</div>';

    html += `<div class="ew-fact">${ico('keep')}<span>Walls <b>${num(a.walls)}</b> of ${num(a.walls_max)}</span>${this.info('walls')}</div>`;

    const trNow = tr ? num(tr.cost_month) : 0;
    const trAfter = tr ? num(tr.cost_month_after) : 0;
    html +=
      `<div class="mb-billh">${this.head('coffers', 'The bill', '', 'bill')}</div>` +
      '<table class="ew-table"><thead><tr><th></th><th>The coming account</th><th>After your changes</th></tr></thead><tbody>' +
      `<tr><td>The knights’ wages</td><td>${esc(fmtLSD(num(bill.retinue)))}</td><td>${esc(fmtLSD(num(after.retinue)))}</td></tr>` +
      (tr ? `<tr><td>Standing retinue</td><td>${esc(fmtLSD(trNow))}</td><td>${esc(fmtLSD(trAfter))}</td></tr>` : '') +
      `<tr><td>Drill</td><td>${esc(fmtLSD(num(bill.drill)))}</td><td>${esc(fmtLSD(num(after.drill)))}</td></tr>` +
      `<tr class="ew-total"><td>All told</td><td>${esc(fmtLSD(num(bill.total) + trNow))}</td><td>${esc(fmtLSD(num(after.total) + trAfter))}</td></tr>` +
      '</tbody></table>';
    if (a.arrears_months) html += `<div class="ew-fact bad">${ico('warn')}<span>The knights are ${a.arrears_months} month${a.arrears_months > 1 ? 's' : ''} unpaid.</span></div>`;
    for (const f of a.facts ?? []) html += `<div class="ew-fine">${esc(capital(f))}.</div>`;
    return html;
  }

  private companiesBlock(m: NonNullable<MilitaryBook['muster']>): string {
    const kinds = m.company_kinds ?? [];
    const kindOf = (k: string): MilCompanyKind | undefined => kinds.find((x) => x.kind === k);
    const slots = num(m.slots_free);
    const list = m.companies ?? [];
    let html = `<section class="ew-sec2">${this.head('banner', 'Companies', list.length ? String(list.length) : '', 'companies')}`;
    html += `<div class="ew-fine">${slots > 0 ? `Room for ${slots} more ${slots === 1 ? 'company' : 'companies'}.` : 'No free company slots; build war works to add slots.'}</div>`;
    html += list.length
      ? list
          .map((c) => {
            const k = kindOf(c.kind);
            const size = c.size_full ? `${num(c.size)} of ${num(c.size_full)} men` : `${num(c.size)} men`;
            const bits = [`${k?.label ?? words(c.kind)}${c.home ? ` of ${c.home}` : ''}`];
            if (c.drill != null && c.drill !== '') bits.push(`drill ${String(c.drill)}`);
            if (typeof c.readiness === 'number') {
              bits.push(`readiness ${c.readiness <= 1 ? Math.round(c.readiness * 100) : Math.round(c.readiness)}%`);
            }
            const bound = typeof c.bound_count === 'number' ? c.bound_count : c.member_cids?.length;
            if (typeof bound === 'number' && bound > 0) bits.push(`${bound} sworn`);
            if (k?.wage) {
              const disc = c.kind === 'horse' && c.has_stables;
              const wage = disc ? Math.round(k.wage * 0.85) : k.wage;
              bits.push(`${fmtLSD(wage)}/month${disc ? ' (stables −15%)' : ''}`);
            }
            return (
              '<div class="ew-card">' +
              `<div class="ew-ch">${ico('banner')}<span class="ew-cht">${esc(c.name || k?.label || words(c.kind))}</span><span class="ew-chr">${esc(size)}</span></div>` +
              `<p class="ew-p">${esc(bits.join(' · '))}</p>` +
              '<div class="ew-act">' +
              `<button type="button" class="tp-chip" data-act="disband" data-id="${esc(c.id)}" title="Pay off and disband this company">Disband</button>` +
              '<span class="ew-does">Pays final wages and disbands the company.</span></div>' +
              this.stagedTag(`company_disband:${c.id}`) +
              this.note(`disband:${c.id}`) +
              '</div>'
            );
          })
          .join('')
      : '<div class="lw-quiet">No company is in your pay.</div>';

    const hire = m.hire_options ?? [];
    if (hire.length) {
      html += `<div class="ew-subh">${ico('page')}<span>Companies to be raised</span>${this.info('hire')}</div>`;
      html += '<div class="mb-hires">';
      html += hire
        .map((o, i) => {
          const k = kindOf(o.kind);
          const bits: string[] = [];
          if (k?.size) bits.push(`${k.size} men`);
          if (k?.wage) bits.push(`${fmtLSD(k.wage)}/month`);
          if (k?.needs_work?.length) bits.push(`requires ${k.needs_work.map(words).join(', ')}`);
          return (
            '<div class="mb-hire">' +
            `<div class="mb-hiren">${esc(k?.label ?? words(o.kind))} <span>raised at ${esc(o.home_name ?? o.home_loc)}</span></div>` +
            (bits.length ? `<div class="ew-fine">${esc(bits.join(' · '))}</div>` : '') +
            `<button type="button" class="tp-chip" data-act="hire" data-i="${i}" ${slots > 0 ? '' : 'disabled'} title="${esc(slots > 0 ? 'Raise this company into your pay' : 'No free company slots')}">Raise it</button>` +
            this.stagedTag(`company_raise:${o.kind}:${o.home_loc}:${i}`) +
            this.note(`hire:${i}`) +
            '</div>'
          );
        })
        .join('');
      html += '</div>';
    }
    return html + '</section>';
  }

  // ---- 1b. The Knights ----------------------------------------------------

  /** A soul's name: a door to the dossier when the book has one. */
  private who(cid: string, name: string, sm = false): string {
    const n = esc(name || 'one whose name is not written');
    return cid && this.links.dossier
      ? `<button type="button" class="mb-who${sm ? ' sm' : ''}" data-act="dossier" data-cid="${esc(cid)}" title="Open the dossier">${n}</button>`
      : `<span class="mb-who plain${sm ? ' sm' : ''}">${n}</span>`;
  }

  private knightsLeaf(): string {
    const k = this.knights;
    if (!k) {
      return this.knightsFailed
        ? '<div class="lw-quiet">The roll of knights cannot be read just now.</div>' +
            '<div class="ew-act"><button type="button" class="tp-chip" data-act="kn-reload">Read it again</button></div>'
        : '<div class="lw-wait">Reading the roll of knights…</div>';
    }
    if (!k.title_id) return '<div class="lw-quiet">No ruler holds the hall, and no knight is sworn to it.</div>';
    const off = this.busy ? 'disabled' : '';
    const BAND_RANK: Record<string, number> = { master: 5, veteran: 4, seasoned: 3, green: 2, hopeless: 1 };
    const rawKnights = k.knights ?? [];
    const knights = this.knightSort === 'mettle'
      ? [...rawKnights].sort((a, b) => (BAND_RANK[b.band_slug ?? ''] ?? 0) - (BAND_RANK[a.band_slug ?? ''] ?? 0) || a.name.localeCompare(b.name))
      : sortByLabel(rawKnights, (r) => r.name);
    const count = num(k.count);
    // No cap since Knights II K1: the count, and what the knights cost.
    const cost = k.cost_month != null ? fmtLSD(num(k.cost_month)) : k.wage_month || fmtLSD(0);

    // The roll: how many, what they cost, then each knight.
    let html = `<section class="ew-sec2">${this.head('swords', 'Your household knights', knights.length ? String(knights.length) : '', 'knights')}`;
    html += '<div class="ew-card">';
    html += `<div class="ew-ch">${ico('swords')}<span class="ew-cht">Knights you keep</span><span class="ew-chr"><b>${count}</b> ${count === 1 ? 'knight' : 'knights'}</span></div>`;
    html +=
      `<p class="ew-p">No cap on household knights: keep as many as your treasury can pay. Each knight’s wage covers their lance of men-at-arms${
        k.barracks ? ' (+1 man per lance from your barracks)' : ''
      }.</p>` +
      `<div class="ew-fact">${ico('coffers')}<span>Their wages: <b>${esc(cost)}</b> a month</span></div>`;
    html += '</div>';
    html += this.note('kn:roll');
    if (knights.length >= 6) {
      html += `<div class="dw-filters dw-sorts" style="margin:0 0 8px"><span class="dw-sortl">Sort</span>` +
        `<button type="button" class="dw-filter${this.knightSort === 'az' ? ' on' : ''}" data-act="kn-sort" data-sort="az">A–Z</button>` +
        `<button type="button" class="dw-filter${this.knightSort === 'mettle' ? ' on' : ''}" data-act="kn-sort" data-sort="mettle">Mettle</button></div>`;
    }
    html += knights.length
      ? knights.map((r) => this.knightRow(r, off)).join('')
      : '<div class="lw-quiet">No knight is sworn to your hall.</div>';
    html += '</section>';

    // Send for a hedge knight: what it does, in one plain line.
    const sent = !!k.hedge?.sent_for;
    const why = sent ? 'A hedge knight has already been sent for.' : '';
    html += `<section class="ew-sec2">${this.head('send', 'Send for a hedge knight', '', 'hedge')}`;
    html +=
      '<div class="ew-card">' +
      '<p class="ew-p">Your Marshal sends word for a landless knight. One arrives at your gate within a few days asking a hiring fee; hire or turn them away in Before You.</p>' +
      '<div class="ew-act">' +
      `<button type="button" class="tp-chip" data-act="kn-send" ${why || this.busy ? 'disabled' : ''} title="${esc(why || 'Have your Marshal send for a hedge knight')}">Send for a hedge knight</button>` +
      (why ? `<span class="ew-does">${esc(why)}</span>` : '') +
      '</div>' +
      this.stagedTag('knight_send_for') +
      (sent && k.hedge.detail
        ? `<div class="ew-fact">${ico('keep')}<span>${esc(k.hedge.detail)}</span>` +
          '<button type="button" class="ew-link" data-act="kn-matters">Before You</button></div>'
        : '') +
      this.note('kn:hedge') +
      '</div></section>';

    // Men worthy of knighthood.
    const worthy = sortByLabel(k.worthy ?? [], (w) => w.name);
    const wage = this.view?.muster?.retinue?.wage_each;
    const wageWords = wage != null && num(wage) > 0 ? `, then ${fmtLSD(num(wage))}/month plus lance wages` : ', then monthly knight wages';
    html += `<section class="ew-sec2">${this.head('banner', 'Those worthy of knighthood', worthy.length ? String(worthy.length) : '', 'worthy')}`;
    html += this.note('kn:worthy');
    html += worthy.length
      ? worthy
          .map(
            (w) =>
              '<div class="ew-card">' +
              `<div class="ew-ch mb-kh">${faceSlot(w.cid, w.name, 'sm', false)}<span class="mb-kw">${this.who(w.cid, w.name)}` +
              `<span class="mb-kmeta">${w.role ? `<span>${esc(w.role)}</span>` : ''}${bandTag(w.band_word ?? w.band_label, w.band_slug ?? w.band, w.judged_by)}</span></span></div>` +
              '<div class="ew-act">' +
              `<button type="button" class="tp-chip ew-gold" data-act="kn-raise" data-cid="${esc(w.cid)}" data-name="${esc(w.name)}" ${off}>Raise to knighthood</button>` +
              `<span class="ew-does">Commends them for knighthood (dubbed in Before You). Costs horse and harness upfront${esc(wageWords)}.</span></div>` +
              this.stagedTag(`knight_raise:${w.cid}`) +
              '</div>',
          )
          .join('')
      : '<div class="lw-quiet">No household member is seasoned enough at arms for knighthood yet.</div>';
    html += '</section>';

    // Squires of age: the knighting is the server's offer, drawn up in its leaf.
    const squires = sortByLabel(k.squires_of_age ?? [], (s) => s.name);
    html += `<section class="ew-sec2">${this.head('kneel', 'Squires of age', squires.length ? String(squires.length) : '', 'squires')}`;
    html += this.note('kn:squires');
    html += squires.length
      ? squires
          .map((s) => {
            const asking = this.offerAsk === s.cid;
            return (
              `<div class="mb-prow">${faceSlot(s.cid, s.name, 'sm', false)}<span>${this.who(s.cid, s.name)}</span>` +
              `<button type="button" class="tp-chip" data-act="kn-dub" data-cid="${esc(s.cid)}" data-name="${esc(s.name)}" ${this.offerAsk || this.busy ? 'disabled' : ''}` +
              ` title="Choose the day, the hour and the guests">${asking ? 'Asking the clerk…' : 'Set the dubbing…'}</button></div>`
            );
          })
          .join('')
      : '<div class="lw-quiet">No squire of yours is yet of age for the spurs.</div>';
    html += '</section>';

    // Dubbings appointed.
    const cers = k.ceremonies ?? [];
    html += `<section class="ew-sec2">${this.head('minute', 'Dubbings appointed', cers.length ? String(cers.length) : '', 'ceremonies')}`;
    html += cers.length
      ? cers
          .map((c) => {
            const when = [dateText(num(c.day)), clockPhrase(num(c.hour) * 60)].filter(Boolean).join(', ');
            const st = CEREMONY_STATE[c.state] ?? '';
            return (
              `<div class="mb-prow">${ico('kneel')}<span>The dubbing of ${this.who(c.cid, c.name)}` +
              `<span class="mb-kwhen">${esc(capital(when))}${st ? ` · ${esc(st)}` : ''}</span></span>` +
              '<button type="button" class="ew-link" data-act="kn-matters">Before You</button></div>'
            );
          })
          .join('')
      : '<div class="lw-quiet">No dubbing is appointed.</div>';
    html += '</section>';

    // The Captain of the Guard and the watch: only when the server sends them.
    if (k.captain && typeof k.captain === 'object') {
      const c = { ...k.captain, watch: k.captain.watch || k.watch || '' };
      html += this.captainBlock(c, off);
    }
    return html;
  }

  private knightRow(r: KnightRow, off: string): string {
    // The Marshal's word for the knight (K8) and who judged it, the lance in
    // words. Never a number, never "he": a knight may be a Dame.
    const by = r.judged_by;
    const judged = by && by !== 'none' ? `<span class="kn-judged">${esc(JUDGED_NOTE[by])}</span>` : '';
    const lance = lanceWords(r.lance_men);
    let html = '<div class="ew-card mb-knight">';
    html +=
      `<div class="ew-ch mb-kh">${faceSlot(r.cid, r.name, 'sm', true)}<span class="mb-kw">${this.who(r.cid, r.name)}` +
      `<span class="mb-kmeta">${bandTag(r.band_word ?? r.band_label, r.band_slug ?? r.band, by)}${judged}` +
      `${lance ? `<span class="kn-lance">${esc(lance)}</span>` : ''}</span></span>` +
      `<span class="ew-chr">${esc(dutyWords(r))}</span></div>`;
    if (r.squire?.cid) html += `<div class="ew-fine">Squire: ${this.who(r.squire.cid, r.squire.name, true)}</div>`;
    if (r.can_assign) {
      const stDuty = this.staged.get(`knight_duty:${r.cid}`)?.args.duty as string | undefined;
      const curDuty = stDuty ?? r.duty;
      const duty = KNIGHT_DUTIES.find((x) => x.id === curDuty);
      const stRide = this.staged.get(`knight_muster:${r.cid}`)?.args.ride as boolean | undefined;
      const rides = stRide ?? !!r.rides;
      html +=
        '<div class="ew-act">' +
        `<div class="fo-cap ew-cap" role="radiogroup" aria-label="Duty">${KNIGHT_DUTIES.map(
          (x) =>
            `<button type="button" class="fo-copt${x.id === curDuty ? ' on' : ''}" data-act="kn-duty" data-cid="${esc(r.cid)}" data-v="${x.id}" role="radio" aria-checked="${x.id === curDuty}" title="${esc(x.tip ?? x.does)}" ${off}>${esc(x.label)}</button>`,
        ).join('')}</div>` +
        `<label class="mb-term${rides ? ' on' : ''}" title="Checked: joins field musters"><input type="checkbox" class="mil-kride" data-cid="${esc(r.cid)}" ${rides ? 'checked' : ''} ${off} />Rides with the host</label>` +
        '</div>' +
        (duty ? `<div class="ew-does">${esc(duty.does)}${rides ? ' Joins field musters.' : ' Stays behind during field musters.'}</div>` : '');
    } else {
      html +=
        r.duty === 'captive'
          ? '<div class="ew-fine">Held captive: duty cannot change until freed.</div>'
          : '<div class="ew-fine">Away from the keep: duty can change once back at the hall.</div>';
    }
    if (r.can_let_go) {
      html +=
        this.letGoAsk === r.cid
          ? '<div class="mb-ask">' +
            `<div class="mb-askl">${ico('warn')}<span>Dismissing ${esc(r.name || 'this knight')} pays out the month, sends them away, and lowers their and their kin’s esteem for you.</span></div>` +
            '<div class="ew-act">' +
            `<button type="button" class="tp-chip ew-grave" data-act="kn-letgo-yes" data-cid="${esc(r.cid)}" ${off}>Let go</button>` +
            `<button type="button" class="tp-chip" data-act="kn-letgo-no" ${off}>Keep in service</button></div></div>`
          : `<div class="ew-act"><button type="button" class="tp-chip ew-grave" data-act="kn-letgo" data-cid="${esc(r.cid)}" ${off}>Let go…</button></div>`;
    }
    html += this.stagedTag(`knight_duty:${r.cid}`) + this.stagedTag(`knight_muster:${r.cid}`) + this.stagedTag(`knight_let_go:${r.cid}`);
    html += this.note(`kn:${r.cid}`);
    return html + '</div>';
  }

  /** The captain and the watch. The captain sits on the council since
   *  Knights II K5: appointed and dismissed from that seat in the Council
   *  window (one surface), while the watch is set here (one surface too). */
  private captainBlock(c: KnightCaptain, off: string): string {
    let html = `<section class="ew-sec2">${this.head('keep', 'The Captain of the Guard', '', 'captain')}`;
    html += '<div class="ew-card">';
    if (c.cid) {
      const pr = objectPronoun(c.gender);
      const skillTip = pr ? `${pr === 'her' ? 'Her' : 'His'} skill at arms` : 'Skill at arms';
      html +=
        `<div class="ew-ch mb-kh">${faceSlot(c.cid, c.name, 'sm', false)}<span class="mb-kw">${this.who(c.cid, c.name)}` +
        `<span class="mb-kmeta">${c.band_label ? `<span class="ew-tag" title="${esc(skillTip)}">${esc(c.band_label)}</span>` : ''}</span></span></div>`;
    } else {
      html += `<div class="ew-fact">${ico('warn')}<span>No Captain of the Guard appointed; keep security is weaker.</span></div>`;
    }
    html +=
      '<div class="ew-act">' +
      '<span class="ew-does">The Captain of the Guard sits on your council. Appoint or dismiss the captain in the Council window.</span>' +
      `<button type="button" class="ew-link" data-act="council-seat" data-seat="captain" ${off}>The captain’s seat</button></div>`;
    html += '</div>';

    // The watch: three levels, one fixed line each.
    const curWatch = (this.staged.get('knight_watch')?.args.level as string | undefined) ?? c.watch;
    const now = WATCH_LEVELS.find((x) => x.id === curWatch) ?? null;
    html +=
      `<div class="ew-card"><div class="ew-ch">${ico('lantern')}<span class="ew-cht">The watch</span>${this.info('watch')}</div>` +
      `<div class="fo-cap ew-cap" role="radiogroup" aria-label="The watch">${WATCH_LEVELS.map(
        (x) =>
          `<button type="button" class="fo-copt${x.id === curWatch ? ' on' : ''}" data-act="kn-watch" data-v="${x.id}" role="radio" aria-checked="${x.id === curWatch}" title="${esc(x.does)}" ${off}>${esc(x.label)}</button>`,
      ).join('')}</div>` +
      `<div class="ew-does">${esc(now?.does ?? 'Choose guard watch intensity.')}</div>` +
      this.stagedTag('knight_watch') +
      this.note('kn:watch') +
      '</div>';
    return html + '</section>';
  }

  // ---- 2. Claims and Causes -----------------------------------------------

  private claimsLeaf(v: MilitaryBook): string {
    const c = v.claims ?? {};
    const officers = c.officers ?? {};
    const officerName = (cid: string | undefined): string => {
      for (const o of Object.values(officers)) if (o && o.cid === cid) return o.name;
      return 'an officer';
    };
    // bf1107 H-UI-1 (user 11-06: "Here is another 'he'"): the recall says him/her by the
    // officer's sex; unknown, it names the errand instead of guessing 'him'.
    const callOff = (cid: string | undefined): string => {
      for (const o of Object.values(officers)) {
        if (o && o.cid === cid && o.gender) return /^f/i.test(o.gender) ? 'Call her off' : 'Call him off';
      }
      return 'Call off the errand';
    };
    const heldList = c.held ?? [];
    let html = `<section class="ew-sec2">${this.head('scroll', 'Claims held', heldList.length ? String(heldList.length) : '', 'claims')}`;
    html += heldList.length
      ? heldList
          .map((x) => {
            const sub = [x.holder_name ? `Held by ${x.holder_name}` : '', x.expires_in_days != null ? `lapses in ${num(x.expires_in_days)} days` : '']
              .filter(Boolean)
              .join(' · ');
            return (
              '<div class="ew-card">' +
              `<div class="ew-ch">${x.title_id ? titleArmsSlot(x.title_id, 20) : ico('scroll')}<span class="ew-cht">${esc(capital(CLAIM_KIND[x.kind ?? ''] ?? words(x.kind ?? 'a claim')))} on ${esc(x.title_name ?? x.title_id ?? 'a title')}</span>` +
              `<span class="ew-tag${isHeard(x.heard) ? ' mb-ok' : ''}">${esc(heardWord(x.heard))}</span></div>` +
              (sub ? `<p class="ew-p">${esc(sub)}</p>` : '') +
              '</div>'
            );
          })
          .join('')
      : '<div class="lw-quiet">You hold no claim on another’s land.</div>';
    html += '</section>';

    const missions = c.missions ?? [];
    html += `<section class="ew-sec2">${this.head('travel', 'Errands abroad', missions.length ? String(missions.length) : '', 'missions')}`;
    html += missions.length
      ? missions
          .map((m) => {
            const bits = [`${officerName(m.officer_cid)} goes about it`];
            if (m.cost_month) bits.push(`${fmtLSD(m.cost_month)} a month`);
            if (m.state) bits.push(words(m.state));
            return (
              '<div class="ew-card">' +
              `<div class="ew-ch">${ico('quill')}<span class="ew-cht">${esc(m.label ?? MISSION_LABEL[m.kind ?? ''] ?? words(m.kind ?? 'an errand'))}</span>` +
              `<span class="ew-chr">${m.days_left != null ? `${num(m.days_left)} days left` : ''}</span></div>` +
              `<p class="ew-p">${esc(bits.join(' · '))}</p>` +
              '<div class="ew-act">' +
              `<button type="button" class="tp-chip" data-act="mission-cancel" data-id="${esc(m.id)}" title="Call the officer home; the errand ends unfinished">${callOff(m.officer_cid)}</button></div>` +
              this.note(`mission:${m.id}`) +
              '</div>'
            );
          })
          .join('')
      : '<div class="lw-quiet">No officer is about such business.</div>';

    // Setting a councillor to a matter is the Council window's now (realm
    // statecraft 2.3): one chip per seat opens it there, where every matter
    // he could be sent on stands with its targets and the odds in words.
    const seatChip = (seat: 'chancellor' | 'spymaster' | 'chaplain', label: string): string => {
      const o = officers[seat] ?? null;
      return `<button type="button" class="tp-chip" data-act="council-seat" data-seat="${seat}" title="${esc(
        o ? `${o.name}, your ${seat} — open the seat in the Council window` : `The office of ${seat} stands empty`,
      )}">${ico('council')}<span>${esc(label)}</span></button>`;
    };
    html +=
      `<div class="ew-subh">${ico('council')}<span>Send an officer</span>${this.info('officers')}</div>` +
      '<div class="ew-act">' +
      seatChip('chancellor', 'The chancellor…') +
      seatChip('spymaster', 'The spymaster…') +
      seatChip('chaplain', 'The chaplain…') +
      '</div>' +
      '<div class="ew-does">Claims are searched for, pretexts forged and causes sanctified from the Council window, seat by seat.</div>';
    html += '</section>';

    const block = c.causes ?? null;
    const causeList = Array.isArray(block) ? block : block?.causes ?? [];
    const causesEmpty = (!Array.isArray(block) && block?.line) || 'There is no lawful cause for war today.';
    html += `<section class="ew-sec2">${this.head('war', 'Lawful causes', causeList.length ? String(causeList.length) : '', 'causes')}`;
    if (c.win) html += `<div class="ew-fact">${ico('known')}<span>${esc(c.win)}</span></div>`;
    html += causeList.length ? causeList.map((x) => this.causeBlock(x)).join('') : `<div class="lw-quiet">${esc(causesEmpty)}</div>`;
    return html + '</section>';
  }

  /** One cause: its line and counsel, the council chip, and the composer. */
  private causeBlock(c: MilCause): string {
    const key = draftKey(c.cb, c.def_top);
    const heard = isHeard(c.heard);
    const mustHear = !!c.needs_hearing && !heard;
    const draft = this.drafts.get(key);
    let body: string;
    if (mustHear) {
      body =
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip" data-act="council" data-cb="${esc(c.cb)}" data-top="${esc(c.def_top)}"
          title="The council hears it and votes; only a heard cause may be sent by herald">${ico('council')}<span>Put it to the council</span></button>` +
        '<span class="ew-does">The council must hear it before a herald may carry it.</span></div>' +
        this.note(`council:${key}`);
    } else if (!draft) {
      body =
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip" data-act="compose" data-cb="${esc(c.cb)}" data-top="${esc(c.def_top)}" title="Choose the terms and write the letter; nothing is sent yet">${ico('quill')}<span>Draw up the letter</span></button>` +
        '</div>' +
        this.note(`compose:${key}`);
    } else {
      const terms = draft.terms
        .map(
          (t) =>
            `<label class="mb-term${draft.checked.has(t.op) ? ' on' : ''}">` +
            `<input type="checkbox" class="mil-term" data-key="${esc(key)}" value="${esc(t.op)}" ${draft.checked.has(t.op) ? 'checked' : ''} /><span>${esc(t.label)}</span></label>`,
        )
        .join('');
      body =
        '<div class="mb-compose">' +
        `<div class="ew-subh">${ico('scroll')}<span>The terms you will demand</span></div>` +
        `<div class="ew-terms">${terms || '<span class="lw-quiet">The cause carries no terms.</span>'}</div>` +
        `<div class="ew-subh">${ico('quill')}<span>In your own words</span><span class="mb-countw mil-count" data-key="${esc(key)}">${draft.body.length}/${draft.bodyMax}</span></div>` +
        `<textarea class="ew-input mb-text mil-body" data-key="${esc(key)}" maxlength="${draft.bodyMax}" rows="4">${esc(draft.body)}</textarea>` +
        (draft.win ? `<div class="ew-fact">${ico('known')}<span>${esc(draft.win)}</span></div>` : '') +
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip ew-grave" data-act="declare" data-cb="${esc(c.cb)}" data-top="${esc(c.def_top)}"
          data-arm="Seal it — this is war" title="Press twice: the herald rides and the war begins">Send the herald</button>` +
        `<button type="button" class="tp-chip" data-act="draft-drop" data-cb="${esc(c.cb)}" data-top="${esc(c.def_top)}" title="Throw the letter away; nothing is sent">Tear it up</button>` +
        '</div>' +
        this.note(`declare:${key}`) +
        '</div>';
    }
    return (
      '<div class="ew-card">' +
      `<div class="ew-ch">${ico('war')}<span class="ew-cht">${esc(c.line ?? words(c.cb))}</span>${c.private ? '<span class="ew-tag">a private war</span>' : ''}</div>` +
      (c.counsel ? `<p class="ew-p">${esc(c.counsel)}</p>` : '') +
      (c.needs_hearing ? `<div class="ew-fine mb-heard${heard ? ' pos' : ''}">${ico('council')}<span>${esc(capital(heardWord(c.heard)))}</span></div>` : '') +
      body +
      '</div>'
    );
  }

  // ---- 3. The Wars --------------------------------------------------------

  /** The AI crowns' offers waiting on the lord, with their answer chips. */
  private peaceOffersBlock(mine: { war_id: string; peace_offers?: { inst_id: string; line: string; answers: { id: string; label: string }[] }[] } | undefined): string {
    const offers = mine?.peace_offers ?? [];
    if (!offers.length) return '';
    return offers
      .map(
        (o) =>
          '<div class="mb-ask">' +
          `<div class="mb-askl">${ico('letter')}<span>${esc(o.line)}</span></div>` +
          `<div class="ew-act">${o.answers
            .map(
              (a) =>
                `<button type="button" class="tp-chip" data-act="peace-answer" data-inst="${esc(o.inst_id)}" data-choice="${esc(a.id)}" data-war="${esc(mine?.war_id ?? '')}">${esc(a.label)}</button>`,
            )
            .join('')}</div>${this.note(`peace:${o.inst_id}`)}` +
          '</div>',
      )
      .join('');
  }

  /** Realm Statecraft 3.2/3.4 on the war card: the allies on each side's
   *  line, "you fight as an ally" when the lord is one, the calls he has out
   *  (riding, or awaiting the ally's word), and the calls to arms awaiting
   *  HIS answer for this war. Names only — never a count of banners. */
  private alliesBlock(warId: string, v: WarView | null | undefined, asks: PendingAnswer[]): string {
    const parts: string[] = [];
    if (v?.ally_line) parts.push(`<div class="ew-fine mil-ally-line">${esc(v.ally_line)}</div>`);
    const ours = v?.allies?.ours ?? [];
    const theirs = v?.allies?.theirs ?? [];
    if (ours.length) parts.push(`<div class="ew-fact">${ico('house')}<span>With us: ${esc(listWords(ours))}.</span></div>`);
    if (theirs.length) parts.push(`<div class="ew-fact">${ico('house')}<span>With them: ${esc(listWords(theirs))}.</span></div>`);
    for (const p of v?.calls?.pending ?? []) {
      parts.push(`<div class="ew-fine mil-call-pend">${ico('minute')}<span>${esc(p.line)}</span></div>`);
    }
    for (const a of asks) {
      parts.push(
        '<div class="mb-ask mil-call-ask">' +
          `<div class="mb-askl">${ico('letter')}<span>${esc(a.line)}</span></div>` +
          `<div class="ew-act">${a.answers
            .map(
              (x) =>
                `<button type="button" class="tp-chip" data-act="peace-answer" data-inst="${esc(a.inst_id)}" data-choice="${esc(x.id)}" data-war="${esc(warId)}">${esc(x.label)}</button>`,
            )
            .join('')}</div>${this.note(`peace:${a.inst_id}`)}` +
          '</div>',
      );
    }
    return parts.length ? `<div class="mil-allies">${parts.join('')}</div>` : '';
  }

  /** Realm Statecraft 1.4: the host's order as a sentence, the rider's ETA
   *  (or "at your side"), and the Orders… chip set. Every order posts to
   *  /api/statecraft/act host_order; the server decides courier vs word. */
  private hostBlock(warId: string, h: BookHostOrdersCard | null | undefined): string {
    if (!h) return '';
    const lines = [h.line, h.riding_line, h.at_side ? h.at_side_line : h.eta_line]
      .filter((x): x is string => typeof x === 'string' && !!x)
      .map((x, i) => (i ? `<div class="ew-fine">${esc(x)}</div>` : `<div class="mb-hostl">${esc(x)}</div>`))
      .join('');
    const head = `<div class="ew-subh">${ico('banner')}<span>Your host</span>${this.info('host')}</div>`;
    if (!h.mustered) {
      const take = h.can_take_command
        ? `<div class="ew-act"><button type="button" class="tp-chip" data-act="take-command" data-war="${esc(warId)}" title="Lead the host yourself">Take command</button></div>${this.note(`host:${warId}`)}`
        : this.note(`host:${warId}`);
      return `<div class="mil-host mb-host">${head}${lines}${take}</div>`;
    }
    const open = this.ordersOpen.has(warId);
    const chips: string[] = [
      `<button type="button" class="tp-chip${open ? ' active' : ''}" data-act="orders-toggle" data-war="${esc(warId)}" title="${open ? 'Fold the orders away' : 'Choose an order for the host'}">${open ? 'Close the orders' : 'Orders…'}</button>`,
    ];
    let set = '';
    if (open) {
      const verbs: string[] = [];
      const kinds = h.kinds ?? [];
      const targets = h.targets ?? [];
      if (kinds.includes('advance') && targets.length) {
        const pick = this.hostPick.get(warId);
        const pickedLoc =
          (pick?.target && targets.some((t) => t.loc_id === pick.target) && pick.target) ||
          (h.target_loc && targets.some((t) => t.loc_id === h.target_loc) && h.target_loc) ||
          (targets.find((t) => t.goal) ?? targets[0]).loc_id;
        const opts = targets
          .map((t) => `<option value="${esc(t.loc_id)}"${t.loc_id === pickedLoc ? ' selected' : ''}>${esc(t.name)}${t.goal ? ' (the prize)' : ''}</option>`)
          .join('');
        verbs.push(`<label class="ew-lab">Advance on <select class="ew-select mil-htarget" data-war="${esc(warId)}">${opts}</select></label>`);
        const activeTarget = targets.find((t) => t.loc_id === pickedLoc) ?? targets[0];
        const approaches = activeTarget?.approaches?.length ? activeTarget.approaches : (h.approaches ?? []);
        if (approaches.length > 1) {
          const pickedApp = (pick?.approach && approaches.includes(pick.approach) && pick.approach) ||
            (h.approach && approaches.includes(h.approach) && h.approach) || approaches[0];
          const appOpts = approaches.map((a) => {
            const lab = a === 'outer_gate' ? 'Outer gate (bypass town)' : activeTarget?.town_name ? `Town walls (${activeTarget.town_name})` : 'Town walls';
            return `<option value="${esc(a)}"${a === pickedApp ? ' selected' : ''}>${esc(lab)}</option>`;
          }).join('');
          verbs.push(`<label class="ew-lab">Approach <select class="ew-select mil-happroach" data-war="${esc(warId)}">${appOpts}</select></label>`);
        }
        verbs.push(`<button type="button" class="tp-chip" data-act="host-order" data-war="${esc(warId)}" data-kind="advance" title="March on the place chosen">Advance</button>`);
      }
      for (const k of ['hold', 'withdraw', 'relieve']) {
        if (!kinds.includes(k)) continue;
        const label = k === 'hold' ? 'Hold where you stand' : k === 'withdraw' ? 'Withdraw home' : 'Lift the leaguer';
        const tip = k === 'hold' ? 'The host stays where it is' : k === 'withdraw' ? 'The host marches home' : 'March to break the siege on your stronghold';
        verbs.push(`<button type="button" class="tp-chip" data-act="host-order" data-war="${esc(warId)}" data-kind="${k}" title="${tip}">${label}</button>`);
      }
      const avoid = h.stance === 'avoid';
      verbs.push(
        `<button type="button" class="tp-chip" data-act="host-order" data-war="${esc(warId)}" data-kind="${esc(h.kind ?? 'hold')}" data-stance="${avoid ? 'seek' : 'avoid'}" title="${avoid ? 'The host will offer battle' : 'The host will keep out of a pitched battle'}">${avoid ? 'Seek battle' : 'Avoid battle'}</button>`,
      );
      set = `<div class="ew-act mb-orders">${verbs.join('')}</div>`;
    }
    return `<div class="mil-host mb-host">${head}${lines}<div class="ew-act">${chips.join('')}</div>${set}${this.note(`host:${warId}`)}</div>`;
  }

  /** Realm Statecraft 1.9: the war as a picture — the tide (a bar on the terms
   *  scale, the white-peace band shaded), the war's clock, the balance of
   *  banners as two facing bars, and the edge in words. Sentences and bar
   *  positions only; the server never sends a count of men. */
  private warView(v: WarView | null | undefined): string {
    if (!v) return '';
    const pos = (x: number): number => Math.max(0, Math.min(100, (x + 100) / 2));
    const band = v.tide.white_band;
    const tide = `<div class="wv-tide">
        <div class="wv-bar" role="img" aria-label="${esc(v.tide.tide_line)}">
          <span class="wv-band" style="left:${pos(-band)}%;width:${pos(band) - pos(-band)}%"></span>
          <span class="wv-mid"></span>
          <span class="wv-mark" style="left:${pos(v.tide.demand)}%"></span>
        </div>
        <div class="wv-ends"><span>we yield</span><span class="wv-white">white peace</span><span>they yield</span></div>
        <div class="wv-line">${esc(v.tide.tide_line)}</div>
      </div>`;
    const c = v.clock;
    const clock = `<div class="wv-clock">
        <div class="wv-head">The war's clock</div>
        <div class="wv-line"><strong>${esc(c.line)}</strong> ${esc(c.stage_line)}</div>
        <div class="wv-line wv-muted">${esc(c.fatigue_line)}</div>
        ${c.broke_line ? `<div class="wv-line wv-warn">${esc(c.broke_line)}</div>` : ''}
      </div>`;
    const b = v.balance;
    let balance: string;
    if (b.unknown || b.ours == null || b.theirs == null) {
      balance = `<div class="wv-balance"><div class="wv-head">The banners</div><div class="wv-line wv-muted">${esc(b.line)}</div></div>`;
    } else {
      const top = Math.max(b.ours, b.theirs, 0.0001);
      balance = `<div class="wv-balance">
        <div class="wv-head">The banners</div>
        <div class="wv-faceoff" role="img" aria-label="${esc(b.line)}">
          <span class="wv-side wv-ours"><i style="width:${((b.ours / top) * 100).toFixed(1)}%"></i></span>
          <span class="wv-gap"></span>
          <span class="wv-side wv-theirs"><i style="width:${((b.theirs / top) * 100).toFixed(1)}%"></i></span>
        </div>
        <div class="wv-ends"><span>ours</span><span>theirs</span></div>
        <div class="wv-line">${esc(b.line)}</div>
      </div>`;
    }
    const list = (head: string, xs: string[]): string =>
      `<div class="wv-col"><div class="wv-head">${head}</div>${
        xs.length ? xs.map((x) => `<div class="wv-line">${esc(x)}</div>`).join('') : '<div class="wv-line wv-muted">Nothing of note.</div>'
      }</div>`;
    const edge = `<div class="wv-edge">${list('With us', v.edge.ours)}${list('With them', v.edge.theirs)}</div>`;
    return `<div class="ew-subh">${ico('war')}<span>How the war stands</span>${this.info('tide')}</div><div class="wv">${tide}${clock}${balance}${edge}</div>`;
  }

  private peacePrice(d: PeaceDraft): number {
    let total = 0;
    for (const t of d.terms) {
      if (t.options) {
        const o = t.options.find((x) => x.id === d.gold);
        if (o) total += o.price;
      } else if (d.checked.has(t.id)) {
        total += t.price;
      }
    }
    return total;
  }

  private peaceBasket(d: PeaceDraft): string[] {
    const out: string[] = [];
    for (const t of d.terms) {
      if (t.options) {
        if (d.gold) out.push(d.gold);
      } else if (d.checked.has(t.id)) {
        out.push(t.id);
      }
    }
    return out;
  }

  /** The inline composer: a tick per term, the running price against the
   *  demand, the rider's time, and the seal. */
  private peaceComposer(warId: string): string {
    const d = this.peaceDrafts.get(warId);
    if (!d) return '';
    const price = this.peacePrice(d);
    const give = d.mode === 'concession';
    const rows = d.terms
      .map((t) => {
        if (t.options) {
          const opts = t.options
            .map((o) => `<option value="${esc(o.id)}" ${d.gold === o.id ? 'selected' : ''}>${esc(o.label)} (${o.price})</option>`)
            .join('');
          return `<label class="mb-term${d.gold ? ' on' : ''}"><span>${esc(t.label)}</span>
            <select class="ew-select mil-pgold" data-war="${esc(warId)}"><option value="">none</option>${opts}</select></label>`;
        }
        const on = d.checked.has(t.id);
        return `<label class="mb-term${on ? ' on' : ''}">
          <input type="checkbox" class="mil-pterm" data-war="${esc(warId)}" value="${esc(t.id)}" ${on ? 'checked' : ''} /><span>${esc(capital(t.label))} (${t.price})</span></label>`;
      })
      .join('');
    const standing = give
      ? `They press you at ${Math.abs(d.demand)}; the terms you grant are priced against that.`
      : `Your arms have earned ${d.demand}; the terms you ask are priced against that.`;
    const over = !give && price > d.demand;
    return (
      '<div class="mb-compose">' +
      `<div class="ew-subh">${ico('scroll')}<span>${give ? 'The terms you will grant' : 'The terms you will ask'}</span>${this.info('peace')}</div>` +
      (d.sentence ? `<p class="ew-p">${esc(d.sentence)}</p>` : '') +
      `<div class="ew-terms">${rows || '<span class="lw-quiet">Nothing is left to ask but a white peace.</span>'}</div>` +
      `<div class="ew-fine${over ? ' neg' : ''}">${esc(standing)} Price ${price}.</div>` +
      (d.eta ? `<div class="ew-fine">${ico('minute')}<span>${esc(d.eta)}</span></div>` : '') +
      '<div class="ew-act">' +
      `<button type="button" class="tp-chip ew-grave" data-act="peace-send" data-war="${esc(warId)}" data-arm="Seal it — send the herald" ${over ? 'disabled' : ''} title="${esc(over ? 'You ask more than your arms have earned' : 'Press twice: the herald rides with these terms')}">Seal and send</button>` +
      `<button type="button" class="tp-chip" data-act="peace-close" data-war="${esc(warId)}" title="Throw the terms away; nothing is sent">Tear it up</button>` +
      '</div>' +
      this.note(`peace-compose:${warId}`) +
      '</div>'
    );
  }

  /** Ask the clerk for the terms on the table and open the composer. */
  private async openPeace(warId: string): Promise<void> {
    if (this.busy || !this.api) return;
    this.busy = true;
    try {
      const r = await this.post<PeaceComposeResult>('/api/statecraft/act', { action: 'peace_terms', war_id: warId });
      if (r.ok) {
        this.peaceDrafts.set(warId, {
          mode: r.mode ?? 'demand',
          demand: num(r.demand),
          sentence: typeof r.sentence === 'string' ? r.sentence : '',
          eta: typeof r.eta_line === 'string' ? r.eta_line : '',
          terms: Array.isArray(r.terms) ? r.terms : [],
          checked: new Set(),
          gold: '',
        });
        this.notes.delete(`peace-compose:${warId}`);
      } else {
        const text = reasonText(r.reason);
        this.notes.set(`war:${warId}`, { text, ok: false });
        this.notice(text, false);
      }
    } catch {
      this.notes.set(`war:${warId}`, { text: 'The clerk cannot be found.', ok: false });
    } finally {
      this.busy = false;
    }
    this.render();
  }

  private warsLeaf(v: MilitaryBook): string {
    const w = v.wars ?? {};
    const wars = (w.wars ?? []) as BookWarCard[];
    const myWars = w.my_wars ?? [];
    const parts: string[] = [];

    const cap = w.captivity ?? null;
    if (cap) {
      const leftDays = cap.days_left ?? cap.days_left_deadline;
      const held = `Held ${num(cap.days_held)} day${num(cap.days_held) === 1 ? '' : 's'}`;
      const dl = leftDays != null ? ` · ${num(leftDays)} day${num(leftDays) === 1 ? '' : 's'} left` : '';
      const placeLbl = cap.place === 'cell' ? 'In the cells' : cap.place === 'chamber' ? 'Confined to chamber' : cap.place === 'house' ? 'Under house arrest' : cap.place === 'seat' ? 'Held at seat' : '';
      const placeTag = placeLbl ? `<span class="ew-tag${cap.place === 'cell' ? ' bad' : ''}">${esc(placeLbl)}</span>` : '';
      const pd = cap.price_demand ?? null;
      const pdId = pd?.inst_id || pd?.id || '';
      const pdHtml = pd && pdId
        ? (() => {
            const ans = pd.answers?.length ? pd.answers : [
              { id: 'accept', label: `Accept: ${pd.price_label || pd.price}` },
              ...(pd.counter_gold > 0 ? [{ id: 'counter_ransom', label: `Counter with ${fmtLSD(pd.counter_gold)}` }] : []),
              { id: 'refuse', label: 'Refuse' },
            ];
            const chips = ans.map((a) => {
              const arm = a.id === 'accept' ? ` data-arm="Again — accept ${esc(pd.price_label || 'these terms')}"`
                : a.id === 'refuse' ? ' data-arm="Again — refuse their terms"' : '';
              const cls = a.id === 'accept' ? 'tp-chip ew-grave' : a.id === 'counter_ransom' ? 'tp-chip ew-gold' : 'tp-chip';
              return `<button type="button" class="${cls}" data-act="price-answer" data-inst="${esc(pdId)}" data-choice="${esc(a.id)}"${arm} ${this.busy ? 'disabled' : ''}>${esc(a.label)}</button>`;
            }).join('');
            return `<p class="ew-p"><b>Terms demanded: ${esc(pd.price_label || pd.price)}</b>${pd.line ? ` — ${esc(pd.line)}` : ''}</p>` +
              `<div class="ew-act">${chips}</div>${this.note(`price:${pdId}`)}`;
          })()
        : '';
      const pTip = cap.can_pay_personal
        ? `Pay ${fmtLSD(cap.ransom_pence)} from your personal purse`
        : `Short coin: personal purse holds ${fmtLSD(cap.personal_purse)} of ${fmtLSD(cap.ransom_pence)}`;
      const tTip = cap.can_pay_treasury
        ? `Pay ${fmtLSD(cap.ransom_pence)} from your county treasury`
        : `Short coin: county treasury holds ${fmtLSD(cap.county_treasury)} of ${fmtLSD(cap.ransom_pence)}`;
      const ransomAct = cap.ransom_locked
        ? `<div class="ew-fine">${cap.cause === 'hostage'
            ? 'You are held as a hostage under the terms of peace until your term ends.'
            : 'Coin ransom is locked until you answer your captor’s demand.'}</div>`
        : '<div class="ew-act">' +
          `<button type="button" class="tp-chip ew-gold" data-act="pay-ransom" data-source="personal" ${cap.can_pay_personal && !this.busy ? '' : 'disabled'} title="${esc(pTip)}">Pay from personal purse</button>` +
          `<button type="button" class="tp-chip ew-gold" data-act="pay-ransom" data-source="treasury" ${cap.can_pay_treasury && !this.busy ? '' : 'disabled'} title="${esc(tTip)}">Pay from county treasury</button>` +
          '</div>';
      const ca = cap.cell_actions ?? null;
      const cellAct = ca
        ? (() => {
            const smTargets = ca.smuggle_targets ?? [];
            const cryDis = !ca.can_cry_out || this.busy;
            const smDis = !ca.can_smuggle || !smTargets.length || this.busy;
            const escDis = !ca.can_bribe_escape || this.busy;
            const smTip = ca.can_smuggle && smTargets.length
              ? 'Bribe the gaoler to smuggle a letter out'
              : (ca.smuggle_why || 'No one available to write to');
            const selHtml = smTargets.length
              ? `<select class="ew-select mil-smuggle-to" aria-label="Smuggle letter to"${smDis ? ' disabled' : ''}>` +
                smTargets.map((t) => `<option value="${esc(t.cid)}">${esc(t.rel ? `${t.name} (${t.rel})` : t.name)}</option>`).join('') +
                '</select>'
              : '';
            return (
              '<div class="ew-act">' +
              `<button type="button" class="tp-chip" data-act="captive-cry" ${cryDis ? 'disabled' : ''} title="${esc(ca.can_cry_out ? 'Cry out to the gaoler and passing guards' : (ca.cry_why || 'Cannot cry out right now'))}">Cry out</button>` +
              selHtml +
              `<button type="button" class="tp-chip" data-act="captive-smuggle" ${smDis ? 'disabled' : ''} title="${esc(smTip)}">Smuggle letter (${num(ca.smuggle_cost_d)}d)</button>` +
              `<button type="button" class="tp-chip ew-grave" data-act="captive-escape" data-arm="Again — bribe to escape (${num(ca.escape_cost_d)}d)" ${escDis ? 'disabled' : ''} title="${esc(ca.can_bribe_escape ? 'Bribe the gaoler to slip the lock and flee' : (ca.escape_why || 'Cannot bribe to escape right now'))}">Bribe to escape (${num(ca.escape_cost_d)}d)</button>` +
              '</div>' +
              this.note('war:captive_act')
            );
          })()
        : '';
      parts.push(
        '<div class="ew-card ew-alarm mb-captivity">' +
          `<div class="ew-ch">${ico('warn')}<span class="ew-cht">${pd ? 'Captor’s demand' : cap.cause === 'hostage' ? 'Held as hostage' : 'Held for ransom'}</span>${placeTag}<span class="ew-chr">${esc(fmtLSD(cap.ransom_pence))}</span>${this.info('captive')}</div>` +
          `<p class="ew-p">Captor: ${this.who(cap.captor_cid, cap.captor_name, true)} · Held at <b>${esc(cap.where_name || 'a keep')}</b></p>` +
          `<div class="ew-fine">${esc(held + dl)}</div>` +
          `<div class="ew-fact">${ico('coffers')}<span>Personal purse: <b>${esc(fmtLSD(cap.personal_purse))}</b> · County treasury: <b>${esc(fmtLSD(cap.county_treasury))}</b></span></div>` +
          pdHtml + ransomAct + this.note('war:pay_own_ransom') + cellAct +
          '</div>',
      );
    } else if (w.captive) {
      parts.push(
        '<div class="ew-card ew-alarm">' +
          `<div class="ew-ch">${ico('warn')}<span class="ew-cht">Held for ransom</span>${this.info('captive')}</div>` +
          '<p class="ew-p">You are held for ransom. The road home comes with the coin, the peace, or the appointed day.</p>' +
          '<div class="ew-act">' +
          '<button type="button" class="tp-chip ew-gold" data-act="war" data-action="pay_own_ransom" title="Pay the ransom and go free">Pay your own ransom</button></div>' +
          this.note('war:pay_own_ransom') +
          '</div>',
      );
    }

    const yp = w.your_part;
    if (yp) {
      const chips: string[] = [];
      if (!yp.answered && !yp.closed) {
        const wAttr = ` data-war="${esc(yp.war_id)}"`;
        chips.push(
          `<button type="button" class="tp-chip ew-gold" data-act="war" data-action="answer_call"${wAttr} title="Ride to your liege’s war with your men">Answer the call</button>`,
          `<button type="button" class="tp-chip" data-act="war" data-action="send_banners"${wAttr} title="Send your men without going yourself">Send your banners</button>`,
          `<button type="button" class="tp-chip" data-act="war" data-action="beg_off"${wAttr} title="Pay coin in place of service">Pay scutage</button>`,
          `<button type="button" class="tp-chip ew-grave" data-act="war" data-action="refuse"${wAttr} title="Refuse your liege’s summons">Refuse</button>`,
        );
      }
      if (yp.front?.target_id && !yp.front.at_front) {
        chips.push(`<button type="button" class="tp-chip" data-act="ride" data-target="${esc(yp.front.target_id)}" title="Plan the journey to the field">${ico('travel')}<span>Ride to the field</span></button>`);
      }
      if (yp.can_bless) {
        chips.push('<button type="button" class="tp-chip" data-act="war" data-action="bless_host" title="A holy man blesses the banners before the fight">Have the banners blessed</button>');
      }
      parts.push(
        '<div class="ew-card ew-alarm mil-your-part">' +
          `<div class="ew-ch">${ico('letter')}<span class="ew-cht">${esc(yp.line ?? '')}</span><span class="ew-tag">your part</span>${this.info('summons')}</div>` +
          (yp.front?.line ? `<p class="ew-p">${esc(yp.front.line)}</p>` : '') +
          (chips.length ? `<div class="ew-act">${chips.join('')}</div>` : '') +
          this.note('war:summons') +
          '</div>',
      );
    }

    // A call to arms for a war the heralds' list does not carry: its own card.
    const loose = this.callAsks.filter((a) => !wars.some((c) => c.id === (a.payload ?? {}).war_id));
    if (loose.length) {
      parts.push(
        '<div class="ew-card ew-alarm mil-your-part">' +
          `<div class="ew-ch">${ico('letter')}<span class="ew-cht">A call to arms</span><span class="ew-tag">your answer</span></div>` +
          this.alliesBlock('', null, loose) +
          '</div>',
      );
    }

    const threats = (w.threats ?? []) as WarThreatRow[];
    if (threats.length) {
      const signWord: Record<string, string> = { chest: 'filling war chest', drill: 'drilling levies', companies: 'hiring companies', envoys: 'seeking allies', arms_bought: 'buying arms' };
      const tCards = threats.map((t) => {
        const sList = (t.signs ?? []).map((k) => signWord[k] ?? k).join(', ');
        const tgt = t.level === 'sure' ? `Aim: ${t.target_name || 'your lands'}${t.cause ? ` (${t.cause.replace(/^cb_/, '').replace(/_/g, ' ')})` : ''}.` : 'Their aim is not yet certain.';
        const dates = [t.source ? `via ${t.source}` : '', t.carrier_name ? `by ${t.carrier_name}` : '', t.seen_date ? `seen ${t.seen_date}` : '', t.reached_date ? `reached ${t.reached_date}` : ''].filter(Boolean).join(' · ');
        const wo = t.warning_out;
        const woLine = wo ? (wo.riding ? `Warning on the road (${wo.days_left}d).` : wo.answer ? `Warning answered: ${wo.answer.replace(/_/g, ' ')}.` : 'Warning awaits their answer.') : '';
        const tChips: string[] = [];
        if (this.links.rulers) tChips.push(`<button type="button" class="tp-chip" data-act="threat-ruler" data-tid="${esc(t.attacker_top)}">Open in Rulers</button>`);
        if (t.can_warn && this.links.rulers) tChips.push(`<button type="button" class="tp-chip ew-grave" data-act="threat-warn" data-tid="${esc(t.attacker_top)}">Send a warning…</button>`);
        return '<div class="ew-card">' +
          `<div class="ew-ch">${ico('warn')}<span class="ew-cht">${esc(t.attacker_name)}</span><span class="ew-tag${t.level === 'sure' ? ' bad' : ''}">${esc(t.level)}</span></div>` +
          `<p class="ew-p">${esc(tgt)}${sList ? ` Signs: ${esc(sList)}.` : ''}</p>` +
          (dates ? `<div class="ew-fine">${esc(dates)}${t.fresh === false ? ' · old word' : ''}</div>` : '') +
          (woLine ? `<div class="ew-fine">${esc(woLine)}</div>` : '') +
          (tChips.length ? `<div class="ew-act">${tChips.join('')}</div>` : '') +
          '</div>';
      }).join('');
      parts.push(`<section class="ew-sec2">${this.head('warn', 'Threats', String(threats.length))}${tCards}</section>`);
    }

    const cards = wars
      .map((card) => {
        const mine = myWars.find((m) => m.war_id === card.id);
        const extra = [card.host_line ?? card.host, card.siege_line ?? siegeLine(card.siege)]
          .filter((x): x is string => typeof x === 'string' && !!x)
          .map((x) => `<div class="ew-fine">${esc(x)}</div>`)
          .join('');
        const terms = Array.isArray(card.terms) ? card.terms.join('; ') : card.terms;
        const chips: string[] = [];
        // A war he fights as an ALLY (3.2): the orders and the terms are the
        // leader's — no suing, no terms, no calls of his own.
        if (mine && !mine.ally) {
          if (mine.status !== 'herald') {
            chips.push(`<button type="button" class="tp-chip" data-act="peace-open" data-war="${esc(mine.war_id)}" title="Choose the terms of a peace (leave blank for white peace); nothing is sent yet">Offer terms…</button>`);
            if (mine.losing_badly) {
              chips.push(
                `<button type="button" class="tp-chip ew-grave" data-act="war" data-action="capitulate" data-war="${esc(mine.war_id)}" data-arm="Yield — surrender the war" title="Press twice: yield and give them what they came for">Give them what they came for</button>`,
              );
            }
          }
          const calls = mine.view?.calls;
          if (calls?.has_allies && this.links.rulers) {
            chips.push(
              `<button type="button" class="tp-chip" data-act="call-ally" data-war="${esc(mine.war_id)}" ${calls.can_call ? '' : 'disabled'} title="${esc(calls.can_call ? 'Call an ally of your house into this war' : 'No ally of yours can be called into this war now')}">Call an ally…</button>`,
            );
          }
        }
        if (card.front?.target_id && !card.front.at_front) {
          chips.push(`<button type="button" class="tp-chip" data-act="ride" data-target="${esc(card.front.target_id)}" title="Plan the journey to the host">${ico('travel')}<span>Ride to the host</span></button>`);
        }
        if ((w.prisoners ?? []).some((p) => (p as { war_id?: string }).war_id === card.id)) {
          chips.push('<button type="button" class="tp-chip" data-act="prisoners" title="Open the Prisoners window">The prisoners of this war</button>');
        }
        if (card.can_kings_peace) {
          chips.push(`<button type="button" class="tp-chip ew-grave" data-act="kings-peace" data-war="${esc(card.id)}" data-arm="Again — command them to lay down arms" title="Order warring vassals to lay down arms under the King’s Peace">Order to stand down (King’s Peace)</button>`);
        }
        const factors = (mine?.view?.factors?.length ? mine.view.factors : card.factors) ?? [];
        const factorTags = factors.length
          ? `<div class="ew-terms" aria-label="Active war factors">${factors
              .map((f) => {
                const cls = f.tone === 'good' ? ' mb-ok' : f.tone === 'bad' ? ' bad' : ' kn-band-veteran';
                return `<span class="ew-tag${cls}" data-factor="${esc(f.key)}">${esc(f.label)}</span>`;
              })
              .join('')}</div>`
          : '';
        return (
          `<div class="ew-card mb-war${mine ? ' mine' : ''}">` +
          `<div class="ew-ch">${ico('swords')}<span class="ew-cht">${esc(card.line ?? '')}</span>${card.holy ? '<span class="ew-tag bad">holy war</span>' : ''}</div>` +
          (card.state ? `<p class="ew-p">${esc(card.state)}</p>` : '') +
          extra +
          (terms ? `<div class="ew-fine">They fight for: ${esc(terms)}</div>` : '') +
          (card.front?.line ? `<div class="ew-fine">${ico('travel')}<span>${esc(card.front.line)}</span></div>` : '') +
          factorTags +
          (mine?.demand_line && !mine.view ? `<div class="ew-fine">${esc(mine.demand_line)}</div>` : '') +
          (mine ? this.warView(mine.view) : '') +
          this.alliesBlock(card.id, mine?.view, this.callAsks.filter((a) => (a.payload ?? {}).war_id === card.id)) +
          (mine ? this.hostBlock(mine.war_id, mine.host) : '') +
          this.peaceOffersBlock(mine) +
          (mine ? this.peaceComposer(mine.war_id) : '') +
          (chips.length ? `<div class="ew-act">${chips.join('')}</div>` : '') +
          this.note(`war:${card.id}`) +
          '</div>'
        );
      })
      .join('');
    parts.push(
      `<section class="ew-sec2">${this.head('swords', 'The wars', wars.length ? String(wars.length) : '', 'wars')}` +
        (cards || '<div class="lw-quiet">The realm is at peace — for now.</div>') +
        '</section>',
    );

    // The church: its own container, war or no war.
    const church = w.church ?? null;
    const churchLines = church?.lines?.length ? church.lines : ['The holy men watch the roads and say nothing yet.'];
    const churchChips: string[] = [];
    if (church?.call_holy_war) {
      churchChips.push(
        '<button type="button" class="tp-chip ew-grave" data-act="war" data-action="call_holy_war" data-arm="Preach it — this is war" title="Press twice: the holy war is preached">Call the holy war</button>',
      );
    }
    if (church?.peace_of_god) {
      churchChips.push('<button type="button" class="tp-chip" data-act="war" data-action="peace_of_god" title="Proclaim the faith’s truce">Proclaim the Holy Peace</button>');
    }
    parts.push(
      `<section class="ew-sec2">${this.head('pray', 'The faith', '', 'church')}` +
        '<div class="mil-church">' +
        churchLines.map((l) => `<p class="ew-p">${esc(l)}</p>`).join('') +
        (churchChips.length ? `<div class="ew-act">${churchChips.join('')}</div>` : '') +
        this.note('war:church') +
        '</div></section>',
    );

    // Prisoners: ONE door — the Prisoners window holds every fate (2.4).
    const held = w.prisoners ?? [];
    parts.push(
      `<section class="ew-sec2">${this.head('court', 'Prisoners and hostages', held.length ? String(held.length) : '', 'prisoners')}` +
        (held.length
          ? held
              .map(
                (p) =>
                  '<div class="mb-prow">' +
                  ico('court') +
                  `<span>${esc(p.line)}</span>` +
                  `<button type="button" class="tp-chip" data-act="prisoners" data-cid="${esc(p.cid)}" title="Ransom, release or worse — in the Prisoners window">Fate…</button>` +
                  '</div>',
              )
              .join('')
          : '<div class="lw-quiet">No one is held under your roof.</div>') +
        '<div class="ew-act"><button type="button" class="tp-chip" data-act="prisoners" title="Open the Prisoners window">The prisoners</button></div>' +
        '</section>',
    );

    const truces = w.truces ?? [];
    parts.push(
      `<section class="ew-sec2">${this.head('scroll', 'Truces', truces.length ? String(truces.length) : '', 'truces')}` +
        (truces.length
          ? `<ul class="ew-tidings">${truces.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>`
          : '<div class="lw-quiet">No truce binds you.</div>') +
        '</section>',
    );
    return parts.join('');
  }

  // ---- 4. The Realm -------------------------------------------------------

  private realmLeaf(v: MilitaryBook): string {
    const lord = v.lord ?? {};
    const r = v.realm ?? {};
    const candidates = r.governor_candidates ?? [];
    let html =
      `<section class="ew-sec2">${this.head('sceptre', 'Your liege', '', 'liege')}` +
      `<div class="ew-fact">${lord.liege?.title_id ? titleArmsSlot(lord.liege.title_id, 20) : ico('sceptre')}<span>${esc(liegeLine(lord))}</span></div>` +
      '</section>';

    const titles = lord.titles ?? [];
    html += `<section class="ew-sec2">${this.head('keep', 'Titles and their governors', titles.length ? String(titles.length) : '', 'governors')}`;
    html += titles.length
      ? titles
          .map((t) => {
            const gov = t.governor ?? null;
            let ctl: string;
            if (t.primary) {
              ctl = '<div class="ew-fine">Your own seat; you govern it yourself.</div>';
            } else if (gov) {
              ctl =
                `<div class="ew-act"><span class="mb-gov">${ico('house')}<span>Governed by ${esc(gov.name)}</span></span>` +
                `<button type="button" class="tp-chip" data-act="recall" data-tid="${esc(t.id)}" title="Call ${esc(gov.name)} home; the county stands without a governor">Recall the governor</button></div>`;
            } else if (candidates.length) {
              ctl =
                '<div class="ew-act"><span class="ew-tag bad">No governor</span>' +
                `<select class="ew-select mil-gov" data-tid="${esc(t.id)}" aria-label="Choose a governor">${candidates
                  .map(
                    (c) =>
                      `<option value="${esc(c.cid)}">${esc(c.name)}${c.kin ? ' (kin)' : ''}${c.age != null ? `, ${num(c.age)}` : ''}</option>`,
                  )
                  .join('')}</select>` +
                `<button type="button" class="tp-chip" data-act="appoint" data-tid="${esc(t.id)}" title="Send the one chosen to govern this county">Name as governor</button></div>`;
            } else {
              ctl = '<div class="ew-fine">No governor, and no one at hand to name.</div>';
            }
            return (
              '<div class="ew-card">' +
              `<div class="ew-ch">${titleArmsSlot(t.id, 22)}<span class="ew-cht">${esc(t.name)}</span><span class="ew-chr">${esc(t.tier ?? '')}${t.primary ? ' · your seat' : ''}</span></div>` +
              ctl +
              this.note(`gov:${t.id}`) +
              '</div>'
            );
          })
          .join('')
      : '<div class="lw-quiet">You hold no title.</div>';
    html += '</section>';

    const progressRows = (rows: RealmRow[] | undefined, unit: string): string =>
      (rows ?? [])
        .map((d) => {
          const marks = [d.mine ? 'yours' : '', d.claimed ? 'you have a claim' : ''].filter(Boolean).join(' · ');
          return (
            '<div class="mb-reach">' +
            `<div class="mb-reachh">${titleArmsSlot(d.title_id, 20)}<span>You hold ${num(d.held)} of ${num(d.total)} ${unit} of ${esc(d.name ?? d.title_id)}${
              d.holder_name && !d.mine ? ` <em>— held by ${esc(d.holder_name)}</em>` : ''
            }</span>${marks ? `<span class="ew-tag mb-ok">${esc(marks)}</span>` : ''}</div>` +
            (num(d.total) > 0 ? progress(num(d.held), num(d.total)) : '') +
            '</div>'
          );
        })
        .join('');
    const duchies = progressRows(r.duchies, 'counties');
    const kingdoms = progressRows(r.kingdoms, 'duchies');
    html +=
      `<section class="ew-sec2">${this.head('realms', 'The duchies', '', 'duchies')}` +
      (duchies || '<div class="lw-quiet">No duchy is within your reach.</div>') +
      '</section>';
    if (kingdoms) html += `<section class="ew-sec2">${this.head('realms', 'The kingdoms', '', 'kingdoms')}${kingdoms}</section>`;

    const ch = r.charter ?? null;
    if (ch) {
      const dname = (r.duchies ?? []).find((d) => d.title_id === ch.duchy_tid)?.name ?? 'the duchy';
      html +=
        '<div class="ew-card">' +
        `<div class="ew-ch">${ico('letter')}<span class="ew-cht">A charter for ${esc(dname)}</span>${this.info('charter')}${ch.gift ? `<span class="ew-chr">gift: <b>${esc(fmtLSD(num(ch.gift)))}</b></span>` : ''}</div>` +
        '<p class="ew-p">Send a petition and 1 year’s render as a gift to the king asking for the duchy charter. The king may refuse.</p>' +
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip" data-act="charter" data-tid="${esc(ch.duchy_tid)}" ${ch.eligible ? '' : 'disabled'} title="${esc(ch.eligible ? 'Send the petition and gift to the king' : 'Hold at least 50% of its counties first')}">Petition for the charter</button>` +
        (ch.eligible ? '' : '<span class="ew-does">Requires at least 50% of the duchy’s counties.</span>') +
        '</div>' +
        this.note('charter') +
        '</div>';
    }

    const ind = r.independence_cause ?? null;
    if (ind) html += `<section class="ew-sec2">${this.head('war', 'Independence', '', 'independence')}${this.causeBlock(ind)}</section>`;

    const emp = r.empire ?? null;
    if (emp?.exists) {
      html += `<section class="ew-sec2">${this.head('sceptre', 'The Empire', '', 'empire')}<div class="ew-fact pos">${ico('sceptre')}<span>The Empire is proclaimed.</span></div></section>`;
    } else if (emp) {
      const n = num(emp.held_kingdoms);
      html +=
        `<section class="ew-sec2">${this.head('sceptre', 'The Empire', '', 'empire')}` +
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip ew-grave" data-act="empire" data-arm="Seal it — an Empire" ${emp.eligible ? '' : 'disabled'} title="${esc(emp.eligible ? 'Press twice: unite your crowns into an Empire' : 'Requires 2 kingdoms')}">Proclaim the Empire</button>` +
        `<span class="ew-does">${emp.eligible ? `You hold ${n} kingdoms.` : `You hold ${n} kingdom${n === 1 ? '' : 's'}; an Empire requires 2.`}</span>` +
        '</div>' +
        this.note('empire') +
        '</section>';
    }
    return html;
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  /** One route, its answer written beside the control and in the notices,
   *  then the book redrawn from a fresh read. */
  private async act(key: string, call: () => Promise<ActResult>, okText = 'It is done.', feed = false): Promise<void> {
    if (this.busy || !this.api) return;
    this.busy = true;
    try {
      const r = (await call()) ?? { ok: false };
      if (openLetterGate(r, () => {
        this.notes.set(key, { text: 'Sealed and sent by courier.', ok: true });
        this.notice('Sealed and sent by courier.', true);
        void this.refresh();
      })) {
        this.busy = false;
        this.render();
        return;
      }
      const pg = pageLine(r);
      const lines = (r.lines ?? []).filter((l) => typeof l === 'string' && l);
      if (r.ok || pg) {
        const text = pg || (lines.length ? lines.join(' ') : okText);
        this.notes.set(key, { text, ok: true });
        this.notice(text, true);
        if (feed) for (const l of lines) this.pushEvent(l);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
      } else {
        const text = reasonText(r.reason ?? (r as FinanceResult).error);
        this.notes.set(key, { text, ok: false });
        this.notice(text, false);
      }
    } catch {
      this.notes.set(key, { text: 'The marshal is not at the rolls.', ok: false });
    } finally {
      this.busy = false;
    }
    await this.refresh();
  }

  private notice(text: string, ok: boolean): void {
    this.notices.push({ text, ok });
    if (this.notices.length > 8) this.notices = this.notices.slice(-8);
  }

  private async sendProposals(): Promise<void> {
    if (this.busy || !this.api || !this.staged.size) return;
    const ops = [...this.staged.values()];
    const tid = this.armsTitle();
    this.busy = true;
    this.render();
    try {
      const r = await proposeBatch(this.api, 'military', tid, ops);
      if (openLetterGate(r, () => {
        this.staged.clear();
        this.propBanner = { text: 'Orders sealed and sent by courier.', ok: true };
        this.notice('Orders sealed and sent by courier.', true);
        void this.refresh(true);
      })) {
        this.busy = false;
        this.render();
        return;
      }
      const pg = pageLine(r);
      if (r.status === 'accepted') {
        this.staged.clear();
        const text = r.reply ? `${r.officer_name || 'Marshal'}: “${r.reply}”` : 'Your Marshal accepts the orders.';
        this.propBanner = { text, ok: true };
        this.notice(text, true);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
      } else if (r.status === 'in_transit' || pg) {
        this.staged.clear();
        const text = pg || r.reply || `A page carries your orders to ${r.officer_name || 'your Marshal'}.`;
        this.propBanner = { text, ok: true };
        this.notice(text, true);
      } else if (r.status === 'pushed_back') {
        this.staged.clear();
        if (r.batch) {
          this.pendingBatches = [r.batch, ...this.pendingBatches.filter((b) => b.batch_id !== r.batch!.batch_id)];
        }
        this.propBanner = null;
      } else if (!r.ok) {
        this.propBanner = { text: reasonText(r.reason ?? r.error), ok: false };
      } else {
        this.staged.clear();
        this.propBanner = { text: r.reply ? `${r.officer_name || 'Marshal'}: “${r.reply}”` : 'Orders sent to your Marshal.', ok: true };
      }
    } catch {
      this.propBanner = { text: 'Could not reach your Marshal.', ok: false };
    } finally {
      this.busy = false;
    }
    await this.refresh(true);
  }

  private async decideBatch(batchId: string, op: 'overrule' | 'withdraw'): Promise<void> {
    if (this.busy || !this.api || !batchId) return;
    this.busy = true;
    this.render();
    try {
      const r = op === 'overrule'
        ? await overruleBatch(this.api, 'military', batchId)
        : await withdrawBatch(this.api, 'military', batchId);
      if (openLetterGate(r, () => {
        this.propBanner = { text: 'Sealed and sent by courier.', ok: true };
        void this.refresh(true);
      })) {
        this.busy = false;
        this.render();
        return;
      }
      if (r.ok !== false) {
        const text = r.reply
          ? `${r.officer_name || 'Marshal'}: “${r.reply}”`
          : op === 'overrule'
            ? 'Overruled — your Marshal carries out the orders.'
            : 'Proposal withdrawn.';
        this.propBanner = { text, ok: true };
        this.notice(text, true);
        if (op === 'overrule') window.dispatchEvent(new CustomEvent('sovereign:coin'));
      } else {
        this.propBanner = { text: reasonText(r.reason ?? r.error), ok: false };
      }
    } catch {
      this.propBanner = { text: 'Could not reach your Marshal.', ok: false };
    } finally {
      this.busy = false;
    }
    await this.refresh(true);
  }

  /** "Set the dubbing…": ask the server which offers stand to the squire, and open
   *  its knighting leaf. The server lists only what is open to him; when the
   *  knighting is not among them, say so and read the roll again. */
  private async knightSquire(cid: string, name: string): Promise<void> {
    const api = this.api;
    if (!api || !cid || this.offerAsk || this.busy) return;
    const seq = this.seq;
    this.offerAsk = cid;
    this.notes.delete('kn:squires');
    this.render();
    let item: OfferItem | undefined;
    let failed = false;
    try {
      item = (await fetchOffers(api, cid, 'military')).find((o) => o.kind === 'knighting');
    } catch {
      failed = true;
    }
    this.offerAsk = '';
    if (seq !== this.seq || !this.isOpen()) return;
    if (!item) {
      const text = failed
        ? 'The clerk could not be asked just now.'
        : `The knighting is not open to ${name || 'the squire'} now.`;
      this.notes.set('kn:squires', { text, ok: false });
      this.render();
      if (!failed) void this.loadKnights();
      return;
    }
    this.render();
    const offer = item;
    openOfferForm(offer, {
      targetId: cid,
      targetName: name,
      // The Military book is its own channel: no parley is open here (R4 N5).
      channel: 'military',
      api,
      // Under #ui (the book's own parent), which carries the UI-scale zoom.
      parent: this.modal.root.parentElement ?? undefined,
      onDone: (res) => {
        // The offer was made whether or not the book is still up to see it.
        const lines = offerNarration(res, offer, name);
        for (const l of lines) this.pushEvent(l);
        if (!this.isOpen()) return;
        const text = lines.join(' ') || 'The dubbing is appointed.';
        this.notes.set('kn:squires', { text, ok: true });
        this.notice(text, true);
        void this.loadKnights();
      },
      onClose: () => {
        if (this.isOpen()) this.frame.focus({ preventScroll: true });
      },
    });
  }

  /** A two-step button: the first press arms it for six seconds. */
  private arm(el: HTMLElement): boolean {
    return this.armed(el, el.dataset.arm ?? 'Again to seal it');
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    // The town muster yard's own acts (scoped open): they read the yard's payload, not the book's.
    if (d.act === 'yard-leave') {
      this.yard = null;
      this.yardView = null;
      this.render();
      void this.refresh();
      return;
    }
    if (d.act === 'yard-raise') {
      const s = this.yardView;
      const o = s?.hire_options?.[Number(d.i ?? -1)];
      const api = this.api;
      if (!s || !o || !o.ok || !api || this.busy) return;
      const sid = s.structure_id ?? this.yard?.structureId ?? '';
      void this.act(`yard:${d.i}`, async () => {
        const r = await musterRecruit(api, sid, o.kind);
        // The yard's answer in the book's words: a refusal carries the server's own reason (the
        // sergeant gone, the night, the coffers), shown beside the control.
        return { ok: !!r?.ok, reason: r?.reason || r?.line, lines: r?.line ? [r.line] : [] };
      }, `${o.label || 'The company'} is raised at ${o.home_name || 'the yard'}.`);
      return;
    }
    if (!this.view) return;
    const v = this.view;
    switch (d.act) {
      case 'tab':
        this.tab = (d.tab as Tab) ?? 'muster';
        this.render();
        this.q('.fw-right .fw-scroll')?.scrollTo(0, 0);
        // The Knights leaf reads its own roll, fresh each time it is turned to.
        if (this.tab === 'knights') void this.loadKnights();
        return;
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        return;
      case 'kn-reload':
        this.knightsFailed = false;
        this.render();
        void this.loadKnights();
        return;
      case 'kn-sort':
        if (d.sort === 'az' || d.sort === 'mettle') { this.knightSort = d.sort; this.render(); }
        return;
      case 'kn-matters':
        window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: {} }));
        return;
      case 'prop-send':
        void this.sendProposals();
        return;
      case 'prop-discard':
        this.staged.clear();
        this.propBanner = null;
        this.render();
        return;
      case 'batch-overrule':
        if (d.batch) void this.decideBatch(d.batch, 'overrule');
        return;
      case 'batch-withdraw':
        if (d.batch) void this.decideBatch(d.batch, 'withdraw');
        return;
      case 'kn-duty': {
        const cid = d.cid ?? '';
        const dutyObj = KNIGHT_DUTIES.find((x) => x.id === d.v);
        const row = this.knights?.knights?.find((r) => r.cid === cid);
        if (!cid || !dutyObj || !row) return;
        const who = row.name || 'Knight';
        this.stageOp(
          `knight_duty:${cid}`,
          dutyObj.id === row.duty ? null : { kind: 'knight_duty', label: `${who} → ${dutyObj.label}`, args: { cid, duty: dutyObj.id } },
        );
        return;
      }
      case 'kn-letgo':
        this.letGoAsk = d.cid ?? '';
        this.render();
        return;
      case 'kn-letgo-no':
        this.letGoAsk = '';
        this.render();
        return;
      case 'kn-letgo-yes': {
        const cid = d.cid ?? '';
        if (!cid) return;
        const name = this.knights?.knights?.find((r) => r.cid === cid)?.name || 'Knight';
        this.letGoAsk = '';
        const key = `knight_let_go:${cid}`;
        this.stageOp(key, this.staged.has(key) ? null : { kind: 'knight_let_go', label: `Let go ${name}`, args: { cid } });
        return;
      }
      case 'kn-send': {
        const key = 'knight_send_for';
        this.stageOp(key, this.staged.has(key) ? null : { kind: 'knight_send_for', label: 'Send for a hedge knight', args: {} });
        return;
      }
      case 'kn-raise': {
        const cid = d.cid ?? '';
        if (!cid) return;
        const key = `knight_raise:${cid}`;
        this.stageOp(
          key,
          this.staged.has(key) ? null : { kind: 'knight_raise', label: `Raise ${d.name || 'candidate'} to knighthood`, args: { cid } },
        );
        return;
      }
      case 'kn-dub':
        void this.knightSquire(d.cid ?? '', d.name ?? '');
        return;
      case 'kn-watch': {
        const level = WATCH_LEVELS.find((x) => x.id === d.v);
        if (!level) return;
        const cur = this.knights?.captain?.watch || this.knights?.watch;
        this.stageOp(
          'knight_watch',
          level.id === cur ? null : { kind: 'knight_watch', label: `Watch: ${level.label}`, args: { level: level.id } },
        );
        return;
      }
      case 'target': {
        const county = d.county ?? '';
        const pool = (d.pool ?? '') as Pool;
        const pct = Number(d.pct ?? 0);
        const co = v.muster?.counties?.find((x) => x.county_id === county);
        const orig = co?.people?.target ? pctMap(co.people.target)[pool] : undefined;
        const poolLabel = POOLS.find((x) => x.key === pool)?.label ?? pool;
        this.stageOp(
          `workforce_aim:${county}:${pool}`,
          pct === orig
            ? null
            : {
                kind: 'workforce_aim',
                label: `${co?.name ?? county} ${poolLabel.toLowerCase()} → ${pct}%`,
                args: { county_id: county, role: pool, pool, aim: pct, pct },
              },
        );
        return;
      }
      case 'hire': {
        const o = v.muster?.hire_options?.[Number(d.i ?? -1)];
        if (!o) return;
        const tid = this.armsTitle();
        const k = v.muster?.company_kinds?.find((x) => x.kind === o.kind);
        const key = `company_raise:${o.kind}:${o.home_loc}:${d.i}`;
        this.stageOp(
          key,
          this.staged.has(key)
            ? null
            : {
                kind: 'company_raise',
                label: `Raise ${k?.label ?? words(o.kind)} at ${o.home_name ?? o.home_loc}`,
                args: { title_id: tid, company_id: `${o.kind}:${o.home_loc}`, kind: o.kind, home_loc: o.home_loc },
              },
        );
        return;
      }
      case 'disband': {
        const id = d.id ?? '';
        const tid = this.armsTitle();
        const co = v.muster?.companies?.find((x) => x.id === id);
        const key = `company_disband:${id}`;
        this.stageOp(
          key,
          this.staged.has(key)
            ? null
            : { kind: 'company_disband', label: `Disband ${co?.name || 'company'}`, args: { title_id: tid, company_id: id } },
        );
        return;
      }
      case 'drill': {
        const drill = d.v ?? '';
        const ret = v.muster?.retinue;
        if (!drill) return;
        const tid = this.armsTitle();
        const orig = ret?.drill_next ?? ret?.drill;
        this.stageOp(
          `drill:${tid}`,
          drill === orig ? null : { kind: 'drill', label: `Drill: ${capital(drill)}`, args: { title_id: tid, drill } },
        );
        return;
      }
      case 'tier-retinue': {
        const pct = d.v != null && d.v !== '' ? Number(d.v) : NaN;
        const tr = v.muster?.retinue?.tier_retinue;
        if (!Number.isFinite(pct) || !tr || num(tr.max_banners) <= 0) return;
        const tid = this.armsTitle();
        const orig = tr.pct_next != null ? num(tr.pct_next) : num(tr.pct);
        this.stageOp(
          `tier_retinue:${tid}`,
          pct === orig
            ? null
            : { kind: 'tier_retinue', label: `Standing retinue: ${pct}%`, args: { title_id: tid, pct, tier_retinue_pct: pct } },
        );
        return;
      }
      case 'council-seat':
        if (d.seat) this.links.council?.({ seat: d.seat });
        return;
      case 'prisoners':
        this.links.prisoners?.(d.cid);
        return;
      case 'mission-cancel': {
        const id = d.id ?? '';
        void this.act(`mission:${id}`, () => this.militaryAct('cancel_mission', { mission_id: id }), 'The officer is called home.');
        return;
      }
      case 'council': {
        const key = draftKey(d.cb ?? '', d.top ?? '');
        void this.act(`council:${key}`, () =>
          this.militaryAct('put_to_council', { cb: d.cb, def_top: d.top }),
          'It goes before the council.',
        );
        return;
      }
      case 'compose':
        void this.compose(d.cb ?? '', d.top ?? '');
        return;
      case 'draft-drop':
        this.drafts.delete(draftKey(d.cb ?? '', d.top ?? ''));
        this.render();
        return;
      case 'declare': {
        if (!this.arm(el)) return;
        const cb = d.cb ?? '';
        const top = d.top ?? '';
        const key = draftKey(cb, top);
        const draft = this.drafts.get(key);
        if (!draft) return;
        const terms = draft.terms.map((t) => t.op).filter((op) => draft.checked.has(op));
        void this.act(
          `declare:${key}`,
          async () => {
            const r = await this.post<ActResult>('/api/war/act', {
              action: 'declare',
              cb,
              def_top: top,
              terms,
              body: draft.body.slice(0, draft.bodyMax),
            });
            if (r.ok) this.drafts.delete(key);
            return r;
          },
          'The herald rides.',
          true,
        );
        return;
      }
      case 'pay-ransom': {
        const src = d.source === 'treasury' ? 'treasury' : 'personal';
        const api = this.api;
        if (!api) return;
        void this.act('war:pay_own_ransom', async () => {
          const r = await api.payRansom(src);
          return { ok: !!r?.ok, reason: r?.reason || (!r?.ok ? r?.message : undefined), lines: r?.message ? [r.message] : [] };
        }, 'Your ransom is paid and you go free.', true);
        return;
      }
      case 'captive-cry':
      case 'captive-smuggle':
      case 'captive-escape': {
        const api = this.api;
        if (!api || this.busy) return;
        if (d.act === 'captive-escape' && !this.arm(el)) return;
        const action: 'cry_out' | 'bribe_letter' | 'bribe_escape' =
          d.act === 'captive-cry' ? 'cry_out' : d.act === 'captive-smuggle' ? 'bribe_letter' : 'bribe_escape';
        const body: { action: 'cry_out' | 'bribe_letter' | 'bribe_escape'; target_cid?: string } = { action };
        if (action === 'bribe_letter') {
          const sel = this.frame.querySelector('.mil-smuggle-to') as HTMLSelectElement | null;
          const target = sel?.value ?? '';
          if (!target) return;
          body.target_cid = target;
        }
        void this.act('war:captive_act', async () => {
          const r = await api.dungeonCaptiveAct(body);
          if (r?.escaped) window.dispatchEvent(new CustomEvent('sovereign:moved'));
          return {
            ok: !!r?.ok,
            reason: r?.why_not || (!r?.ok ? r?.line : undefined),
            lines: r?.line ? [r.line] : [],
          };
        }, 'It is done.', true);
        return;
      }
      case 'price-answer': {
        const inst = d.inst ?? '', choice = d.choice ?? '';
        if (!inst || !choice) return;
        const direct = () => this.act(`price:${inst}`, async () => {
          const r = await this.post<ActResult>('/api/statecraft/act', { action: 'answer', inst_id: inst, choice });
          if (r.ok) window.dispatchEvent(new CustomEvent('sovereign:moved'));
          return r;
        }, 'Your answer is given.', true);
        void openAnswerByLetter({ source: 'statecraft', ref_id: inst, choice }, direct,
          () => { window.dispatchEvent(new CustomEvent('sovereign:moved')); void this.refresh(); },
          { base: this.api?.base, line: 'Terms for release', label: el.textContent?.trim() || choice,
            onError: (why) => { this.notes.set(`price:${inst}`, { text: sentence(why), ok: false }); this.render(); } });
        return;
      }
      case 'kings-peace': {
        const warId = d.war ?? '';
        if (!warId || !this.arm(el)) return;
        void this.act(`war:${warId}`, () => this.post<ActResult>('/api/statecraft/act', { action: 'demand_kings_peace', war_id: warId, via: 'letter' }), 'The King’s Peace is commanded.', true);
        return;
      }
      case 'threat-ruler':
        if (d.tid) this.links.rulers?.({ tid: d.tid });
        return;
      case 'threat-warn':
        if (d.tid) this.links.rulers?.({ form: 'warning', tid: d.tid });
        return;
      case 'war': {
        const action = d.action ?? '';
        const params: { war_id?: string; cid?: string } = {};
        if (d.war) params.war_id = d.war;
        if (d.cid) params.cid = d.cid;
        const key = warNoteKey(action, d.war, d.cid);
        const api = this.api;
        if (!api) return;
        if (action === 'answer_call' || action === 'send_banners' || action === 'beg_off' || action === 'refuse') {
          const warId = d.war || this.view?.wars?.your_part?.war_id || '';
          void openAnswerByLetter({ source: 'statecraft', ref_id: `summons:${warId}`, choice: action },
            () => this.act(key, () => api.warAct(action, params), 'It is done.', true),
            () => { this.notes.set('war:summons', { text: 'Your answer is sealed and rides to your liege.', ok: true }); void this.refresh(); },
            { base: api.base, line: this.view?.wars?.your_part?.line || 'The summons to war', label: el.textContent?.trim() || action,
              onError: (why) => { this.notes.set('war:summons', { text: sentence(why), ok: false }); this.render(); } });
          return;
        }
        if (d.arm && !this.arm(el)) return;
        void this.act(key, () => api.warAct(action, params), 'It is done.', true);
        return;
      }
      case 'orders-toggle': {
        const warId = d.war ?? '';
        if (this.ordersOpen.has(warId)) this.ordersOpen.delete(warId);
        else this.ordersOpen.add(warId);
        this.render();
        return;
      }
      case 'host-order': {
        const warId = d.war ?? '';
        const kind = d.kind ?? '';
        if (!warId || !kind) return;
        const body: Record<string, unknown> = { action: 'host_order', war_id: warId, kind };
        if (kind === 'advance' && !d.stance) {
          const sel = this.frame.querySelector(`.mil-htarget[data-war="${cssEsc(warId)}"]`) as HTMLSelectElement | null;
          if (sel?.value) body.target_loc = sel.value;
          const app = this.frame.querySelector(`.mil-happroach[data-war="${cssEsc(warId)}"]`) as HTMLSelectElement | null;
          if (app?.value) body.approach = app.value;
        }
        if (d.stance) body.stance = d.stance;
        void this.act(`host:${warId}`, async () => {
          const r = await this.post<ActResult>('/api/statecraft/act', body);
          if (r.ok) this.hostPick.delete(warId);
          return r;
        }, 'The order is given.', true);
        return;
      }
      case 'take-command': {
        const warId = d.war ?? '';
        if (!warId) return;
        void this.act(
          `host:${warId}`,
          () => this.post<ActResult>('/api/statecraft/act', { action: 'take_command', war_id: warId }),
          'You will lead them.',
          true,
        );
        return;
      }
      case 'peace-open':
        void this.openPeace(d.war ?? '');
        return;
      case 'peace-close':
        this.peaceDrafts.delete(d.war ?? '');
        this.render();
        return;
      case 'peace-send': {
        if (!this.arm(el)) return;
        const warId = d.war ?? '';
        const draft = this.peaceDrafts.get(warId);
        if (!draft) return;
        const basket = this.peaceBasket(draft);
        void this.act(
          `peace-compose:${warId}`,
          async () => {
            const r = await this.post<ActResult>('/api/statecraft/act', {
              action: 'offer_peace',
              war_id: warId,
              basket,
            });
            if (r.ok) this.peaceDrafts.delete(warId);
            return r;
          },
          'The herald rides.',
          true,
        );
        return;
      }
      case 'peace-answer': {
        const inst = d.inst ?? '', choice = d.choice ?? '';
        if (!inst || !choice) return;
        void openAnswerByLetter({ source: 'statecraft', ref_id: inst, choice },
          () => this.act(`peace:${inst}`, () => this.post<ActResult>('/api/statecraft/act', { action: 'answer', inst_id: inst, choice }), 'It is answered.', true),
          () => { void this.refresh(); },
          { base: this.api?.base, label: el.textContent?.trim() || choice,
            onError: (why) => { this.notes.set(`peace:${inst}`, { text: sentence(why), ok: false }); this.render(); } });
        return;
      }
      case 'call-ally':
        // The one call form lives on the Rulers window's Diplomacy leaf.
        if (d.war) this.links.rulers?.({ form: 'call', war: d.war });
        return;
      case 'ride': {
        const target = d.target ?? '';
        if (!target) return;
        this.close();
        window.dispatchEvent(new CustomEvent('sovereign:plan-journey', { detail: { destinationId: target } }));
        return;
      }
      case 'appoint': {
        const tid = d.tid ?? '';
        const sel = this.frame.querySelector(`.mil-gov[data-tid="${cssEsc(tid)}"]`) as HTMLSelectElement | null;
        const cid = sel?.value ?? '';
        if (!cid) return;
        void this.act(`gov:${tid}`, () => this.militaryAct('appoint_governor', { tid, cid }), 'The governor rides to take up the county.');
        return;
      }
      case 'recall': {
        const tid = d.tid ?? '';
        void this.act(`gov:${tid}`, () => this.militaryAct('recall_governor', { tid }), 'The governor is called home.');
        return;
      }
      case 'charter':
        void this.act('charter', () => this.militaryAct('petition_charter', { duchy_tid: d.tid }), 'The letter goes to the king.');
        return;
      case 'empire':
        if (!this.arm(el)) return;
        void this.act('empire', () => this.militaryAct('proclaim_empire'), 'The Empire is proclaimed.', true);
        return;
    }
  }

  /** Ask the clerk for the cause's terms and open the composer. */
  private async compose(cb: string, top: string): Promise<void> {
    if (this.busy || !this.api) return;
    const key = draftKey(cb, top);
    this.busy = true;
    try {
      const r = await this.post<ComposeResult>('/api/war/act', { action: 'compose', cb, def_top: top });
      if (r.ok) {
        const terms = Array.isArray(r.terms) ? r.terms : [];
        this.drafts.set(key, {
          terms,
          checked: new Set(terms.length ? [terms[0].op] : []),
          body: '',
          bodyMax: num(r.body_max) || 600,
          win: typeof r.win === 'string' ? r.win : '',
        });
        this.notes.delete(`compose:${key}`);
      } else {
        const text = reasonText(r.reason);
        this.notes.set(`compose:${key}`, { text, ok: false });
        this.notice(text, false);
      }
    } catch {
      this.notes.set(`compose:${key}`, { text: 'The clerk cannot be found.', ok: false });
    } finally {
      this.busy = false;
    }
    this.render();
  }

  private onChange(e: Event): void {
    const el = e.target as HTMLInputElement | HTMLSelectElement;
    if (!this.view) return;
    if (el.classList.contains('mil-kride')) {
      const box = el as HTMLInputElement;
      const cid = box.dataset.cid ?? '';
      const k = this.knights;
      if (!cid || !k || this.busy) {
        box.checked = !box.checked;
        return;
      }
      const row = k.knights?.find((r) => r.cid === cid);
      const who = row?.name || 'Knight';
      this.stageOp(
        `knight_muster:${cid}`,
        box.checked === !!row?.rides
          ? null
          : { kind: 'knight_muster', label: `${who}: ${box.checked ? 'rides with host' : 'stays behind'}`, args: { cid, ride: box.checked } },
      );
      return;
    }
    if (el.classList.contains('mil-pterm') || el.classList.contains('mil-pgold')) {
      const draft = this.peaceDrafts.get(el.dataset.war ?? '');
      if (!draft) return;
      if (el.classList.contains('mil-pgold')) {
        draft.gold = (el as HTMLSelectElement).value;
      } else {
        const box = el as HTMLInputElement;
        if (box.checked) {
          draft.checked.add(box.value);
          // the title taken and the title held in fealty exclude each other
          const t = draft.terms.find((x) => x.id === box.value);
          for (const other of t?.excludes ?? []) draft.checked.delete(other);
        } else {
          draft.checked.delete(box.value);
        }
      }
      this.render();
      return;
    }
    if (el.classList.contains('mil-term')) {
      const draft = this.drafts.get(el.dataset.key ?? '');
      if (!draft) return;
      if ((el as HTMLInputElement).checked) draft.checked.add(el.value);
      else draft.checked.delete(el.value);
      el.closest('label')?.classList.toggle('on', (el as HTMLInputElement).checked);
      return;
    }
    if (el.classList.contains('mil-htarget') || el.classList.contains('mil-happroach')) {
      const warId = el.dataset.war ?? '';
      if (!warId) return;
      const prev = this.hostPick.get(warId) ?? {};
      if (el.classList.contains('mil-htarget')) {
        this.hostPick.set(warId, { ...prev, target: el.value });
        this.render();
      } else {
        this.hostPick.set(warId, { ...prev, approach: el.value });
      }
      return;
    }
    if (el.classList.contains('mil-drill')) {
      const drill = el.value;
      const tid = this.armsTitle();
      const ret = this.view.muster?.retinue;
      const orig = ret?.drill_next ?? ret?.drill;
      this.stageOp(
        `drill:${tid}`,
        drill === orig ? null : { kind: 'drill', label: `Drill: ${capital(drill)}`, args: { title_id: tid, drill } },
      );
    }
  }

  protected override onInput(e: Event): void {
    const el = e.target as HTMLTextAreaElement;
    if (!el.classList?.contains('mil-body')) return;
    const key = el.dataset.key ?? '';
    const draft = this.drafts.get(key);
    if (!draft) return;
    draft.body = el.value.slice(0, draft.bodyMax);
    const count = this.frame.querySelector(`.mil-count[data-key="${cssEsc(key)}"]`);
    if (count) count.textContent = `${draft.body.length}/${draft.bodyMax}`;
  }

  /** The seal the Arms routes act for: the retinue's own, else the primary. */
  private armsTitle(): string {
    const v = this.view;
    const ret = v?.muster?.retinue;
    if (ret?.title_id) return ret.title_id;
    const titles = v?.lord?.titles ?? [];
    return (titles.find((t) => t.primary) ?? titles[0])?.id ?? '';
  }
}

// ---------------------------------------------------------------------------
// Small readers
// ---------------------------------------------------------------------------

function tabLabel(t: Tab): string {
  return TABS.find((x) => x.id === t)?.label ?? t;
}

/** Human-readable siege line for both legacy strings and P11b structured objects. */
function siegeLine(s: string | WarSiegeFields | null | undefined): string {
  if (!s) return '';
  if (typeof s === 'string') return s;
  const t = (s.town_name || '').trim();
  if (s.fallen) return t ? `The keep above ${t} has fallen.` : 'The stronghold has fallen.';
  if (s.stage === 'town') return t ? `Siege lies before the town walls of ${t}.` : 'Siege lies before the town walls.';
  if (s.approach === 'outer_gate') return t ? `Siege presses the castle’s outer gate above ${t}.` : 'Siege presses the castle’s outer gate.';
  if (s.town_fallen_day) return t ? `The town walls of ${t} have fallen; siege lies before the keep.` : 'The town walls have fallen; siege lies before the keep.';
  return t ? `Siege lies before the keep of ${t}.` : 'Siege lies before the keep.';
}

function cssEsc(s: string): string {
  return s.replace(/["\\]/g, '\\$&');
}

function capital(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

/** "him" / "her" from a Character.gender ('Male' / 'Female', any case);
 *  null when the server sent none, and the caller words it neutrally. */
function objectPronoun(gender: unknown): 'him' | 'her' | null {
  const g = typeof gender === 'string' ? gender.trim().toLowerCase() : '';
  if (g === 'female' || g === 'f' || g === 'woman') return 'her';
  if (g === 'male' || g === 'm' || g === 'man') return 'him';
  return null;
}

/** "A, B and C" (the war card's allies). */
function listWords(xs: string[]): string {
  if (xs.length <= 1) return xs.join('');
  return `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;
}

function num(x: unknown): number {
  const n = Number(x);
  return Number.isFinite(n) ? n : 0;
}

function clampPct(x: number): number {
  return Math.max(0, Math.min(100, x));
}

/** A gilt bar of done over of (the Economy book's own). */
function progress(done: number, of: number): string {
  const p = of > 0 ? Math.round(clampPct((done / of) * 100)) : 0;
  return `<span class="ew-bar gold"><i style="width:${p}%"></i></span>`;
}

function numberWord(n: number): string {
  return n >= 0 && n < NUMBER_WORDS.length && Number.isInteger(n) ? NUMBER_WORDS[n] : String(n);
}

/** A server token ('no_officer') in the marshal's words. */
function words(token: string): string {
  if (!token) return '';
  if (REASON_WORDS[token]) return REASON_WORDS[token];
  return /^[a-z0-9_:]+$/.test(token) ? token.replace(/[_:]/g, ' ') : token;
}

/** A server's plain reason as a sentence: capitalised, with its full stop. */
function sentenceOf(s: string): string {
  const t = capital(String(s ?? '').trim());
  return !t || /[.!?]$/.test(t) ? t : `${t}.`;
}

function reasonText(reason: unknown): string {
  return capital(words(String(reason ?? ''))) || 'It cannot be done.';
}

function draftKey(cb: string, top: string): string {
  return `${cb}|${top}`;
}

function warNoteKey(action: string, war?: string, cid?: string): string {
  if (cid) return `war:prisoner:${cid}`;
  if (war) return `war:${war}`;
  if (action === 'call_holy_war' || action === 'peace_of_god') return 'war:church';
  if (action === 'pay_own_ransom') return 'war:pay_own_ransom';
  return 'war:summons';
}

function isHeard(h: unknown): boolean {
  return h === true || (typeof h === 'string' && h !== '' && h !== 'no' && h !== 'none');
}

function heardWord(h: unknown): string {
  if (h === 'carried') return 'heard — the council carried it';
  if (h === 'decreed') return 'heard — decreed on your word';
  if (isHeard(h)) return 'heard by the council';
  return 'not yet heard by the council';
}

/** Shares or targets as whole percents, whether sent as fractions or not. */
function pctMap(m: PoolNums): PoolNums {
  const vals = Object.values(m).map(num);
  const fractions = vals.length > 0 && vals.reduce((s, x) => s + x, 0) <= 1.01;
  const out: PoolNums = {};
  for (const [k, val] of Object.entries(m) as [Pool, number][]) {
    out[k] = Math.round(fractions ? num(val) * 100 : num(val));
  }
  return out;
}

function liegeLine(lord: MilLord): string {
  if (lord.independent) return 'You answer to no one; your seal is your own.';
  if (lord.liege) {
    return `You hold of ${lord.liege.ruler_name || 'your liege'}, ${lord.liege.name}.`;
  }
  if (lord.kind === 'top') return 'No liege stands above you.';
  return 'Your liege is not written in the roll.';
}

/** What the county's war works add, in words. */
function adderLines(a: MilCounty['adders']): string[] {
  if (!a) return [];
  const out: string[] = [];
  const slots = num(a.company_slots);
  if (slots) out.push(`room for ${slots} ${slots === 1 ? 'company' : 'companies'}`);
  const edge = num(a.levy_edge);
  if (edge) out.push(`levy combat edge ${edge > 0 ? '+' : ''}${edge}`);
  const days = num(a.muster_days);
  if (days) {
    out.push(days < 0 ? `muster time −${Math.abs(days)} days` : `muster time +${Math.abs(days)} days`);
  }
  const march = num(a.march_mult);
  if (march && march !== 1) {
    out.push(march > 1 ? `host march speed +${Math.round((march - 1) * 100)}%` : `host march speed −${Math.round((1 - march) * 100)}%`);
  }
  const walls = num(a.walls);
  if (walls) out.push(`walls +${walls} ${walls === 1 ? 'course' : 'courses'}`);
  const lance = num(a.lance_men_add);
  if (lance) out.push(`+${lance} ${lance === 1 ? 'man-at-arms' : 'men-at-arms'} per knight’s lance`);
  if (num(a.lance_larder_save)) out.push('knight lances draw less food from the larder');
  return out;
}
