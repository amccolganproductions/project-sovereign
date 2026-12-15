import { BackendAPI } from '../net/BackendAPI';
import { registerZoomedLayer } from '../core/settings';
import { worldDateKey } from '../core/timeBus';
import { clockPhrase, dayNo, longDate, ymdFromNo, ymdOf } from './CalendarSheet';
import { FolioWindow, esc, faceSlot, ico, sentence, type Note } from './folioWindow';

/**
 * THE OFFER FORMS (Knights epic U1) — one small folio leaf per offer kind,
 * shared by the parley's Asks drawer and the letter desk.
 *
 * The server decides WHICH offers stand (GET /api/offers is eligibility-
 * filtered: offers.eligible_for keeps only `ok` rows); this module never shows
 * one it was not sent. A chip hands one listed item to `openOfferForm`; the
 * leaf shows what will happen and the few choices the kind needs, and its
 * Confirm POSTs /api/offer {target_id, kind, detail, channel} (offers_api.py
 * OfferBody -> offers.make). The detail each kind takes is offers.make's own:
 *
 *   knighting          {day_ord, hour, guest_ids}   knights_make.schedule_ceremony
 *   household_service  {post, target_tid?} | {role}  one of detail.posts (C6b
 *                                                   'Offer a post'), else roles
 *   fostering          {direction, child_id}        'send': one of detail.child_ids
 *   concubine/proposal {}                           the guardian is the server's
 *   fealty             {}
 *   peace_terms        {war_id, basket}             peace_terms.compose's term ids
 *   ransom             {prisoner_id}                one of detail.prisoner_ids
 *   faith_petition     {petition_kind}              one of detail.kinds
 *
 * Every leaf: Confirm / Cancel. Confirm disables itself while the request
 * runs; a refusal writes the server's reason in the leaf (a soul who became
 * ineligible between the chip and the seal is refused there, by offers.make's
 * own eligibility check). An answer that comes back after the leaf was closed
 * still reaches `onDone` — the offer WAS made. Nothing here speaks for a soul:
 * labels and fixed narration only.
 */

// ---------------------------------------------------------------------------
// the shapes (backend/db/offers.py eligible_for / make; offer_eligibility.py)
// ---------------------------------------------------------------------------

export type OfferKind =
  | 'knighting' | 'concubine' | 'household_service' | 'fostering' | 'proposal'
  | 'fealty' | 'peace_terms' | 'faith_petition' | 'ransom'
  // marriage under strain P4 (db/marriage_player.py): bonds the lord ends on his own word
  | 'end_marriage' | 'put_aside_concubine' | 'ask_khul'
  // conversion V3 (db/conversion.py): ask a soul to take your faith - they answer as themselves
  | 'conversion'
  // Pillar 3 faith offers (OI-4680 / OI-767): religious vows & lawful amends
  | 'take_vows' | 'amends';

/** offer_eligibility._default_detail, per kind, as the server fills it. */
export interface OfferDetail {
  /** knighting: the household knights held and the roster's cap. */
  cap?: number;
  count?: number;
  /** concubine / proposal: who must consent, or null when the soul answers. */
  guardian?: string | null;
  /** household_service: the posts open to them (household_roles.SERVICE_TITLES). */
  roles?: string[];
  /** household_service (C6b 'Offer a post'): every post they could be
   *  offered, each through its own door (household_roles.eligible_posts_for). */
  posts?: OfferPost[];
  /** household_service: 'birth' when the envoy post is closed to them by who they are
   *  (only nobles, clergy, knights and clerks are sent abroad). */
  envoy_closed?: string;
  /** fostering: 'take' a ward (child_ids = [the target]) or 'send' one of yours. */
  direction?: 'take' | 'send' | null;
  child_ids?: string[];
  /** fealty: title ids (never shown). */
  player_top?: string | null;
  target_top?: string | null;
  /** peace_terms: the war between you. */
  war_id?: string | null;
  /** faith_petition: religion_mechanics.PETITION_KINDS open to you now. */
  kinds?: string[];
  /** ransom: your captives whose ransom this soul answers for. */
  prisoner_ids?: string[];
  /** end_marriage: how the faith ends it ('divorce' | 'repudiation') and its piety cost. */
  how?: string;
  piety?: number;
  /** end_marriage: a decree already given and not yet cried (the chip is shown, disabled). */
  decree_pending?: boolean;
  /** ask_khul: true when she is her own head (no leave to ask: it ends at once). */
  direct?: boolean;
  /** conversion: your faith and theirs, named. */
  faith_name?: string;
  their_faith_name?: string;
  /** take_vows / amends (Pillar 3). */
  house_id?: string;
  house_name?: string;
  role?: string;
  deed_id?: string;
  sin_label?: string;
  coin_d?: number;
  mode?: string;
}

/** One post of 'Offer a post' (household_roles._post). A post someone holds
 *  names him: offered to another, it goes before the council (a handoff)
 *  before anyone is put out of it. */
export interface OfferPost {
  post_key: string;
  /** council | herald | castellan | envoy | staff | service | spy */
  family: string;
  role: string;
  seat?: string;
  fort_id?: string;
  /** envoy: the courts that would receive him, and their names (C6 UI). */
  target_tids?: string[];
  targets?: { id: string; name: string }[];
  label: string;
  skill?: string;
  filled_by?: string;
  filled_name?: string;
}

/** One row of GET /api/offers (offers.eligible_for). */
export interface OfferItem {
  kind: OfferKind | string;
  ok: boolean;
  label: string;
  reason: string;
  detail: OfferDetail;
}

/** GET /api/offers?target_id=&channel= (offers_api.api_get_offers). */
export interface OffersPayload {
  ok: boolean;
  target_id: string;
  offers: OfferItem[];
  items: OfferItem[];
}

/** POST /api/offer (offers.make and the dispatchers it calls). */
export interface OfferResult {
  ok: boolean;
  status?: 'sent' | 'done' | 'refused' | 'scheduled' | 'contract' | string;
  kind?: string;
  reason?: string;
  error?: string;
  lines?: string[];
  /** fealty / peace_terms / ransom face to face. */
  accepted?: boolean;
  outcome?: string;
  arrive_day?: number;
  inst_id?: string;
  /** knighting (knights_make.schedule_ceremony). */
  event_id?: string;
  day_ord?: number;
  hour?: number;
  /** knighting refused for want of notice. */
  min_lead_days?: number;
  /** contracts. */
  contract_id?: string;
  contract_state?: string;
  sealed?: boolean;
  /** 'Offer a post' (C6b): the post is held - it went before the council. */
  deferred_to_council?: boolean;
  handoff_id?: string;
}

/** The offer channels offers_api accepts (db/offers.VALID_CHANNELS). The
 *  Military book is its own channel: no parley is open there (R4 N5). */
export type OfferChannel = 'parley' | 'letter' | 'military';

export interface OfferFormCtx {
  targetId: string;
  targetName: string;
  channel: OfferChannel;
  /** The server's answer to a Confirm that went through (`ok` true). */
  onDone(result: OfferResult): void;
  /** Any close path of the leaf (Cancel, ✕, Escape, the veil, success). */
  onClose?(): void;
  /** A word said to their face rides the lord's NEXT LINE (user, 2026-11-03:
   *  "I want it added as a chip so I can still type something"): Confirm arms
   *  the offer as a chip over the pen instead of sending it now. True when
   *  armed; absent or false = the ordinary POST. End the Marriage only. */
  onArm?(item: OfferItem): boolean;
  /** The game's client; a default one (same base) when omitted. */
  api?: BackendAPI;
  /** Where the leaf mounts; #ui (which carries the UI-scale zoom) by default. */
  parent?: HTMLElement;
}

// ---------------------------------------------------------------------------
// PROVISIONAL: the knighting guest list and its lead time are being written by
// another builder (knights_api.py). Until they exist they 404 and the leaf
// falls back to the seat's own household and "tomorrow at the earliest". The
// shapes below follow knights_api's convention ({cid, name}); adjust here only.
// ---------------------------------------------------------------------------

interface KnightGuestRow {
  cid?: string;
  name?: string;
  road_days?: number;
  ok?: boolean;
}

interface KnightGuestsPayload {
  ok?: boolean;
  guests?: KnightGuestRow[];
  items?: KnightGuestRow[];
}

interface KnightLeadPayload {
  ok?: boolean;
  /** A python date ordinal. */
  earliest_day_ord?: number;
  /** Days from today (knights_make: max(1, guests.min_lead_days)). */
  min_lead_days?: number;
}

interface KnightGuest {
  cid: string;
  name: string;
  roadDays: number | null;
}

/** peace_terms.compose via POST /api/statecraft/act {action: 'peace_terms'}. */
interface PeaceTerm {
  id: string;
  label: string;
  price: number;
  excludes?: string[];
  options?: { id: string; pct: number; price: number; label: string }[];
}

interface PeaceCompose {
  ok: boolean;
  reason?: string;
  error?: string;
  mode?: string;
  demand?: number;
  sentence?: string;
  eta_line?: string;
  terms?: PeaceTerm[];
}

// ---------------------------------------------------------------------------
// fixed words
// ---------------------------------------------------------------------------

const ICONS: Record<string, string> = {
  knighting: 'swords',
  concubine: 'embrace',
  household_service: 'house',
  fostering: 'hand',
  proposal: 'heart',
  fealty: 'kneel',
  peace_terms: 'scroll',
  faith_petition: 'pray',
  ransom: 'purse',
  end_marriage: 'scroll',
  put_aside_concubine: 'hand',
  ask_khul: 'kneel',
  conversion: 'pray',
  take_vows: 'pray',
  amends: 'pray',
};

/** The icon an offer's chip and leaf wear. */
export function offerIcon(kind: string): string {
  return ICONS[kind] ?? 'quill';
}

/** religion_mechanics.PETITION_KINDS, as the lord would name the favour. */
const PETITION_LABELS: Record<string, string> = {
  bless: 'A blessing',
  bless_host: 'A blessing on your banners',
  absolve: 'Absolution',
  legitimize: 'Your baseborn child declared trueborn',
  adopt_law: 'Your title’s succession law rewritten',
  penance: 'Penance',
  divorce: 'Your marriage dissolved',
  annul: 'Your marriage annulled',
  shrive_host: 'Your host shriven',
  call_holy_war: 'A holy war preached',
  peace_of_god: 'The Peace of God proclaimed',
};

const petitionLabel = (k: string): string =>
  PETITION_LABELS[k] ?? sentence(k.replace(/_/g, ' ')).replace(/\.$/, '');

/** contracts.APPEAL_CONTRACT_KINDS, by offer kind. */
const APPEALABLE = new Set(['proposal', 'concubine']);

/** The first and last hour a dubbing may be set: knights_make allows 6..20,
 *  but the hall feast is laid at 16 the same day, and the leaf promises a
 *  feast FOLLOWS — so the accolade is given by 15. */
const HOUR_FIRST = 6;
const HOUR_LAST = 15;
const HOUR_DEFAULT = 11;
/** How many days the day picker reaches past the earliest. */
const DAY_SPAN = 28;
/** python date(1970, 1, 1).toordinal(): CalendarSheet.dayNo counts from it. */
const EPOCH_ORD = 719163;

// ---------------------------------------------------------------------------
// the wire
// ---------------------------------------------------------------------------

async function getJson<T>(base: string, path: string, timeoutMs = 30_000): Promise<{ status: number; body: T | null }> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}${path}`, { signal: ctl.signal });
    if (!res.ok) return { status: res.status, body: null };
    return { status: res.status, body: (await res.json()) as T };
  } catch {
    return { status: 0, body: null };
  } finally {
    clearTimeout(timer);
  }
}

async function postOffer(base: string, body: { target_id: string; kind: string; detail: Record<string, unknown>; channel: string }): Promise<OfferResult> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 120_000);
  try {
    const res = await fetch(`${base}/api/offer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: ctl.signal,
    });
    if (!res.ok) {
      let detail = '';
      try {
        const j = (await res.json()) as { detail?: unknown };
        if (typeof j.detail === 'string') detail = j.detail;
      } catch {
        /* not JSON */
      }
      return { ok: false, reason: detail || 'Your clerk could not carry the offer just now.' };
    }
    const r = (await res.json()) as OfferResult;
    return r && typeof r === 'object' ? r : { ok: false, reason: 'No answer came back.' };
  } catch {
    return { ok: false, reason: 'Your clerk could not carry the offer just now.' };
  } finally {
    clearTimeout(timer);
  }
}

/** The offers that stand to `targetId` on `channel` — only the eligible ones
 *  (the server filters). Throws when the server cannot be asked. */
export async function fetchOffers(api: BackendAPI, targetId: string, channel: OfferChannel): Promise<OfferItem[]> {
  const q = `target_id=${encodeURIComponent(targetId)}&channel=${encodeURIComponent(channel)}`;
  const r = await getJson<OffersPayload>(api.base, `/api/offers?${q}`);
  if (!r.body) throw new Error(`GET /api/offers -> HTTP ${r.status}`);
  const list = Array.isArray(r.body.offers) ? r.body.offers : Array.isArray(r.body.items) ? r.body.items : [];
  return list.filter((o) => o && (o.ok !== false || !!o.detail?.decree_pending) && typeof o.kind === 'string' && !!o.label)
    .map((o) => ({ ...o, detail: o.detail && typeof o.detail === 'object' ? o.detail : {} }));
}

/** What to write in the talk log (or the letter desk's note) for an offer
 *  that went through: the server's own lines; else one fixed line by status
 *  (a knighting comes back with none). Never a line in the soul's mouth. */
export function offerNarration(r: OfferResult, item: OfferItem, targetName: string): string[] {
  const lines = (r.lines ?? []).filter((l) => typeof l === 'string' && l.trim());
  if (lines.length) return lines;
  const who = targetName || 'They';
  if (r.status === 'scheduled' || item.kind === 'knighting') {
    const when = whenText(r.day_ord ?? null, r.hour ?? null);
    return [`The dubbing of ${who} is set down${when ? ` for ${when}` : ''}. ${who} keeps vigil in the chapel the night before.`];
  }
  if (r.deferred_to_council) return [`${who} accepts. The post is still another's: it goes before your council first.`];
  if (r.status === 'contract') return [`Your offer has been sent to ${who} — track it in Before You.`];
  if (r.status === 'sent') {
    const noun: Record<string, string> = {
      fealty: 'demand of fealty', peace_terms: 'terms of peace', ransom: 'ransom demand',
      faith_petition: 'petition',
      end_marriage: 'word', ask_khul: 'asking',
      take_vows: 'urge to religious vows', amends: 'offer of amends',
    };
    return [`Your ${noun[item.kind] ?? 'offer'} rides to ${who}.`];
  }
  if (r.status === 'refused' || r.accepted === false) return [`${who} refuses.`];
  if (item.kind === 'faith_petition') return ['The holy men grant your petition.'];
  if (r.accepted) return [`${who} accepts.`];
  return [];
}

/** 'Offer a post': the families, in the order the form lists them. */
const POST_FAMILIES: [string, string][] = [
  ['council', 'A seat at your council'],
  ['envoy', 'An envoy abroad'],
  ['castellan', 'A castle to keep'],
  ['herald', 'Your herald'],
  ['spy', 'The spymaster’s staff'],
  ['staff', 'A post at court'],
  ['service', 'Personal service'],
];
const POST_FAMILY_OF: Record<string, string> = {
  council: 'council', envoy: 'envoy', castellan: 'castellan', herald: 'herald', spy: 'spy', staff: 'staff', service: 'service',
};

function whenText(dayOrd: number | null, hour: number | null): string {
  if (dayOrd == null || !Number.isFinite(dayOrd)) return '';
  const d = longDate(ymdFromNo(dayOrd - EPOCH_ORD));
  return hour == null ? d : `${d}, at ${clockPhrase(hour * 60).replace(/^Noon$/, 'noon')}`;
}

// ---------------------------------------------------------------------------
// the leaf
// ---------------------------------------------------------------------------

interface LeafState {
  item: OfferItem;
  ctx: OfferFormCtx;
  busy: boolean;
  note: Note | null;
  /** Names of the souls the detail names by id (dossier, knowledge-masked). */
  names: Map<string, string>;
  // knighting
  todayOrd: number | null;
  dateFailed: boolean;
  /** undefined = still asking; null = no guest list (404 / failed). */
  guests: KnightGuest[] | null | undefined;
  guestIds: Set<string>;
  earliest: number | null;
  leadSeq: number;
  /** The earliest day is being asked again (the guests changed). */
  leadBusy: boolean;
  day: number | null;
  /** The day was chosen in the picker (not merely the earliest set by default). */
  dayPicked: boolean;
  hour: number;
  // the rest
  role: string;
  /** 'Offer a post' (C6b): the chosen post_key, and an envoy's court. */
  post: string;
  postTid: string;
  childId: string;
  prisonerId: string;
  petition: string;
  peace: { mode: string; demand: number; sentence: string; eta: string; terms: PeaceTerm[]; checked: Set<string>; gold: string } | null;
  peaceFailed: string;
}

class OfferLeaf extends FolioWindow {
  private st: LeafState | null = null;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'ofr-panel', prefix: 'ofr', label: 'An offer', kicker: 'An Offer' });
    // Under #ui the zoom is inherited; anywhere else it must be registered.
    if (!parent.closest('#ui, #menu')) registerZoomedLayer(this.modal.root);
  }

  open(item: OfferItem, ctx: OfferFormCtx, api: BackendAPI): void {
    // A leaf already up for another offer is set aside (its close is told).
    const prior = this.st;
    if (prior && this.isOpen()) {
      this.st = null;
      try {
        prior.ctx.onClose?.();
      } catch (err) {
        console.warn('[offer] onClose threw:', err);
      }
    }
    this.connect(api, () => undefined);
    const det = item.detail ?? {};
    const roles = det.roles ?? [];
    const kids = det.child_ids ?? [];
    const prisoners = det.prisoner_ids ?? [];
    const kinds = det.kinds ?? [];
    this.st = {
      item,
      ctx,
      busy: false,
      note: null,
      names: new Map(),
      todayOrd: null,
      dateFailed: false,
      guests: undefined,
      guestIds: new Set(),
      earliest: null,
      leadSeq: 0,
      leadBusy: false,
      day: null,
      dayPicked: false,
      hour: HOUR_DEFAULT,
      role: roles[0] ?? '',
      // the post is the lord's choice: none is chosen for him
      post: '',
      postTid: '',
      childId: det.direction === 'send' ? kids[0] ?? '' : ctx.targetId,
      prisonerId: prisoners[0] ?? '',
      petition: kinds[0] ?? '',
      peace: null,
      peaceFailed: '',
    };
    this.show();
    const kicker = this.q('.fo-kicker');
    if (kicker) kicker.textContent = item.label;
    this.setSub(
      ctx.channel === 'letter'
        ? `By letter, to ${ctx.targetName}`
        : ctx.channel === 'military'
          ? `From the roll of your hall — ${ctx.targetName}`
          : `Face to face with ${ctx.targetName}`,
    );
    this.paint();
    void this.load(this.st);
  }

  protected override onClosed(): void {
    const st = this.st;
    this.st = null;
    try {
      st?.ctx.onClose?.();
    } catch (err) {
      console.warn('[offer] onClose threw:', err);
    }
  }

  // ---- reading what the leaf needs ------------------------------------------

  private live(st: LeafState): boolean {
    return this.st === st && this.isOpen();
  }

  private async load(st: LeafState): Promise<void> {
    const det = st.item.detail ?? {};
    const ids = new Set<string>();
    if (det.guardian) ids.add(det.guardian);
    if (st.item.kind === 'fostering' && det.direction === 'send') for (const c of det.child_ids ?? []) ids.add(c);
    if (st.item.kind === 'ransom') for (const c of det.prisoner_ids ?? []) ids.add(c);
    const jobs: Promise<void>[] = [...ids].map((cid) => this.loadName(st, cid));
    if (st.item.kind === 'knighting') jobs.push(this.loadKnighting(st));
    if (st.item.kind === 'peace_terms') jobs.push(this.loadPeace(st));
    await Promise.all(jobs);
  }

  private async loadName(st: LeafState, cid: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    try {
      const d = await api.dossier(cid);
      if (d && typeof d.name === 'string' && d.name) st.names.set(cid, d.name);
    } catch {
      /* the fallback words stand ("their guardian", "your child") */
    }
    if (this.live(st)) this.paint();
  }

  private async loadKnighting(st: LeafState): Promise<void> {
    const api = this.api;
    if (!api) return;
    // Today, as the world reckons it: the calendar's own read, else the HUD's.
    let todayIso: string | null = null;
    try {
      const cal = await api.calendar(undefined, 1);
      todayIso = cal?.today?.iso ?? null;
    } catch {
      todayIso = null;
    }
    const ymd = ymdOf(todayIso ?? worldDateKey());
    if (ymd) st.todayOrd = dayNo(ymd) + EPOCH_ORD;
    else st.dateFailed = true;
    // The guests who may be asked (extra query keys are ignored by FastAPI).
    const q = `cid=${encodeURIComponent(st.ctx.targetId)}&candidate_id=${encodeURIComponent(st.ctx.targetId)}`;
    const g = await getJson<KnightGuestsPayload | KnightGuestRow[]>(api.base, `/api/knights/guests?${q}`);
    if (!g.body) {
      st.guests = null;
    } else {
      const rows = Array.isArray(g.body) ? g.body : g.body.guests ?? g.body.items ?? [];
      st.guests = rows
        .filter((r) => r && typeof r.cid === 'string' && r.cid && r.ok !== false && r.cid !== st.ctx.targetId)
        .map((r) => ({
          cid: r.cid as string,
          name: r.name || 'a guest',
          roadDays: typeof r.road_days === 'number' && Number.isFinite(r.road_days) ? r.road_days : null,
        }));
    }
    await this.loadLead(st);
  }

  /** The earliest day the dubbing may be set, for the guests ticked now. */
  private async loadLead(st: LeafState): Promise<void> {
    const api = this.api;
    const mine = ++st.leadSeq;
    const today = st.todayOrd;
    let earliest = today === null ? null : today + 1;
    if (api && st.guests !== null && today !== null) {
      const ids = [...st.guestIds].join(',');
      const q = `guest_ids=${encodeURIComponent(ids)}&cid=${encodeURIComponent(st.ctx.targetId)}`;
      const r = await getJson<KnightLeadPayload>(api.base, `/api/knights/lead?${q}`);
      if (mine !== st.leadSeq) return;
      const b = r.body;
      if (b && typeof b.earliest_day_ord === 'number' && Number.isFinite(b.earliest_day_ord)) {
        earliest = Math.max(today + 1, Math.round(b.earliest_day_ord));
      } else if (b && typeof b.min_lead_days === 'number' && Number.isFinite(b.min_lead_days)) {
        earliest = today + Math.max(1, Math.round(b.min_lead_days));
      }
    }
    if (mine !== st.leadSeq) return;
    st.leadBusy = false;
    st.earliest = earliest;
    // The day follows the earliest unless the player chose one that still
    // stands. It must also stay inside the picker's span: unticking a far guest
    // pulled the earliest back while the day stayed a month out, and the
    // select showed "tomorrow" over a vigil booked weeks away (R4 N2).
    if (
      earliest !== null &&
      (!st.dayPicked || st.day === null || st.day < earliest || st.day >= earliest + DAY_SPAN)
    ) {
      st.day = earliest;
    }
    if (this.live(st)) this.paint();
  }

  private async loadPeace(st: LeafState): Promise<void> {
    const api = this.api;
    const war = st.item.detail?.war_id ?? '';
    if (!api || !war) {
      st.peaceFailed = 'The war between you cannot be found.';
      if (this.live(st)) this.paint();
      return;
    }
    try {
      const r = (await api.statecraftAct({ action: 'peace_terms', war_id: war })) as unknown as PeaceCompose;
      if (r.ok) {
        st.peace = {
          mode: r.mode ?? 'demand',
          demand: Number(r.demand) || 0,
          sentence: typeof r.sentence === 'string' ? r.sentence : '',
          eta: typeof r.eta_line === 'string' ? r.eta_line : '',
          terms: Array.isArray(r.terms) ? r.terms : [],
          checked: new Set(),
          gold: '',
        };
      } else {
        st.peaceFailed = sentence(r.reason || r.error || 'the terms cannot be drawn up');
      }
    } catch {
      st.peaceFailed = 'The clerk cannot draw up the terms just now.';
    }
    if (this.live(st)) this.paint();
  }

  // ---- drawing --------------------------------------------------------------

  private nameOf(st: LeafState, cid: string, fallback: string): string {
    return st.names.get(cid) || fallback;
  }

  private field(label: string, inner: string): string {
    return `<div class="rw-field"><span class="rw-field-k">${esc(label)}</span>${inner}</div>`;
  }

  private select(f: string, opts: { value: string; label: string }[], cur: string, disabled = false): string {
    return `<select class="ew-select ofr-select" data-f="${f}"${disabled ? ' disabled' : ''}>` +
      opts.map((o) => `<option value="${esc(o.value)}"${o.value === cur ? ' selected' : ''}>${esc(o.label)}</option>`).join('') +
      '</select>';
  }

  private line(icon: string, text: string, cls = 'rw-eta'): string {
    return `<div class="${cls} ofr-line">${ico(icon)}<span>${esc(text)}</span></div>`;
  }

  private paint(): void {
    const st = this.st;
    if (!st || !this.isOpen()) return;
    const { item, ctx } = st;
    let body = '';
    switch (item.kind) {
      case 'knighting': body = this.knightingHtml(st); break;
      case 'concubine':
      case 'proposal':
      case 'household_service':
      case 'fostering': body = this.contractHtml(st); break;
      case 'conversion': body = this.conversionHtml(st); break;
      case 'fealty':
      case 'peace_terms':
      case 'ransom':
      case 'faith_petition':
      case 'end_marriage':
      case 'put_aside_concubine':
      case 'ask_khul':
      case 'take_vows':
      case 'amends': body = this.statecraftHtml(st); break;
      default: body = `<p class="rw-prose ofr-what">${esc(`You make ${ctx.targetName} this offer.`)}</p>`;
    }
    const block = this.blocked(st);
    const note = st.note
      ? `<div class="lw-note ${st.note.ok ? 'ok' : 'err'} ofr-note" role="status">${esc(st.note.text)}</div>`
      : block && block !== 'wait'
        ? `<div class="lw-note err ofr-note">${esc(block)}</div>`
        : '';
    const dis = st.busy || !!block;
    const html =
      '<div class="fw-scroll ofr-scroll">' +
      `<div class="ofr-head">${faceSlot(ctx.targetId, ctx.targetName, 'lg')}` +
      `<div class="ofr-head-tx"><div class="rw-form-t">${ico(offerIcon(item.kind))}<span>${esc(item.label)}</span></div>` +
      `<div class="rw-form-sub">${esc(ctx.targetName)}</div></div></div>` +
      body +
      note +
      '<div class="rw-seal ofr-seal">' +
      `<button type="button" class="tp-chip ofr-cancel" data-act="close">Cancel</button>` +
      `<button type="button" class="tp-chip rw-seal-go ofr-go" data-act="confirm"${dis ? ' disabled' : ''}` +
      `${st.busy ? ' aria-busy="true"' : ''}>${st.busy ? 'Sending…' : 'Confirm'}</button>` +
      '</div></div>';
    this.paintPage('right', html);
  }

  /** Why Confirm is shut now: '' when open; 'wait' while particulars load. */
  private blocked(st: LeafState): string {
    const det = st.item.detail ?? {};
    // a chip the server lists but refuses (a divorce decree the herald has not cried): the reason, no Confirm
    if (st.item.ok === false) return st.item.reason || 'It cannot be done now.';
    switch (st.item.kind) {
      case 'knighting':
        if (st.dateFailed) return 'The day cannot be reckoned just now.';
        if (st.day === null || st.earliest === null || st.leadBusy) return 'wait';
        return '';
      case 'household_service': {
        const posts = det.posts ?? [];
        if (posts.length) {
          const p = posts.find((x) => x.post_key === st.post);
          if (!p) return 'Choose the post.';
          if (p.family === 'envoy' && (p.target_tids ?? []).length > 1 && !st.postTid) return 'Choose the court for the envoy.';
          return '';
        }
        return (det.roles ?? []).length && !st.role ? 'Choose the post.' : '';
      }
      case 'fostering':
        return det.direction === 'send' && !st.childId ? 'Choose the child.' : '';
      case 'ransom':
        return (det.prisoner_ids ?? []).length && !st.prisonerId ? 'Choose the prisoner.' : '';
      case 'faith_petition':
        return (det.kinds ?? []).length && !st.petition ? 'Choose the favour.' : '';
      case 'peace_terms': {
        if (st.peaceFailed) return st.peaceFailed;
        const p = st.peace;
        if (!p) return 'wait';
        if (p.mode !== 'concession' && peacePrice(p) > p.demand) return 'You ask more than your arms have earned.';
        return '';
      }
      default:
        return '';
    }
  }

  private knightingHtml(st: LeafState): string {
    const who = st.ctx.targetName;
    let html =
      `<p class="rw-prose ofr-what">${esc(
        `${who} keeps vigil in the chapel the night before. On the day you give the accolade in the great hall ` +
        'before the witnesses; a feast follows, and your herald proclaims the new knight.',
      )}</p>`;
    // the day and the hour
    const today = st.todayOrd;
    if (today === null || st.earliest === null) {
      html += `<div class="lw-note ofr-note">${esc(st.dateFailed ? 'The day cannot be reckoned just now.' : 'Your clerk opens the almanac…')}</div>`;
    } else {
      const days: { value: string; label: string }[] = [];
      for (let o = st.earliest; o < st.earliest + DAY_SPAN; o++) {
        const rel = o === today + 1 ? ' (tomorrow)' : '';
        days.push({ value: String(o), label: `${longDate(ymdFromNo(o - EPOCH_ORD))}${rel}` });
      }
      const hours: { value: string; label: string }[] = [];
      for (let h = HOUR_FIRST; h <= HOUR_LAST; h++) hours.push({ value: String(h), label: clockPhrase(h * 60) });
      html += '<div class="ofr-when">' +
        this.field('The day', this.select('day', days, String(st.day ?? st.earliest), st.busy)) +
        this.field('The hour', this.select('hour', hours, String(st.hour), st.busy)) +
        '</div>';
      if (st.leadBusy) {
        html += this.line('minute', 'Your clerk reckons how long your guests need to ride in…');
      } else if (st.earliest > today + 1) {
        html += this.line('minute', st.guestIds.size
          ? 'Your guests need time to receive word and ride in; no earlier day will serve.'
          : 'No earlier day will serve.');
      }
    }
    // the witnesses
    if (st.guests === undefined) {
      html += this.field('Witnesses', `<div class="lw-note ofr-note">${esc('Your clerk lists who may be asked…')}</div>`);
    } else if (st.guests === null || !st.guests.length) {
      html += this.field('Witnesses', `<div class="ofr-quiet">${esc('Your own household stands witness.')}</div>`);
    } else {
      const boxes = st.guests.map((g) => {
        const on = st.guestIds.has(g.cid);
        const ride = g.roadDays !== null && g.roadDays > 0 ? `<span class="ofr-aside">${esc(`${g.roadDays} day${g.roadDays === 1 ? '' : 's'}’ ride`)}</span>` : '';
        return `<label class="rw-box"><input type="checkbox" data-f="guest" value="${esc(g.cid)}"${on ? ' checked' : ''}${st.busy ? ' disabled' : ''} />` +
          `<span>${esc(g.name)}</span>${ride}</label>`;
      }).join('');
      html += this.field('Guests to ask',
        `<div class="ofr-quiet">${esc('Your own household stands witness. Any you ask besides must have word in time to ride in.')}</div>` +
        `<div class="rw-boxes ofr-guests">${boxes}</div>`);
    }
    return html;
  }

  /** 'OFFER A POST' (C6b): every post open to them, by family - each one
   *  a chip; one held by another names him, and says that offering it puts
   *  him out of it only through the council. An envoy names his court. */
  private postsHtml(st: LeafState, posts: OfferPost[]): string {
    const dis = st.busy ? ' disabled' : '';
    let html = '';
    for (const [fam, label] of POST_FAMILIES) {
      const xs = posts.filter((p) => (POST_FAMILY_OF[p.family] ?? 'service') === fam);
      if (!xs.length) continue;
      html += this.field(label, '<div class="tp-chips ofr-posts">' + xs.map((p) =>
        `<button type="button" class="tp-chip${p.post_key === st.post ? ' active' : ''}" data-act="post" data-key="${esc(p.post_key)}"${dis}` +
        ` title="${esc(p.filled_name ? `Held now by ${p.filled_name}` : 'Empty')}">` +
        `<span>${esc(p.label)}</span>${p.filled_name ? `<span class="ofr-aside">${esc(p.filled_name)}</span>` : ''}</button>`).join('') +
        '</div>');
    }
    const p = posts.find((x) => x.post_key === st.post);
    if (p) {
      const who = st.ctx.targetName;
      if (p.filled_name) {
        html += this.line('warn',
          `${p.filled_name} holds it now. If ${who} accepts, nothing moves yet: it goes before your council, and only then is ${p.filled_name} put out of it.`);
      }
      if (p.family === 'envoy') {
        const ts = p.targets?.length ? p.targets : (p.target_tids ?? []).map((id) => ({ id, name: id }));
        if (ts.length === 1 && !st.postTid) st.postTid = ts[0].id;
        html += this.field('To which court', '<div class="tp-chips ofr-posts">' + ts.map((t) =>
          `<button type="button" class="tp-chip${t.id === st.postTid ? ' active' : ''}" data-act="post-court" data-id="${esc(t.id)}"${dis}>${esc(t.name)}</button>`).join('') + '</div>');
        html += this.line('travel', 'If the post is accepted, the envoy rides there as your resident envoy, and the tasks are set from the Council window.');
      } else if (p.family === 'spy') {
        html += this.line('sneak', 'If the post is accepted, the agent joins your spymaster’s staff, to be sent where you choose. Caught abroad, the agent is theirs to question.');
      }
    }
    return html;
  }

  private contractHtml(st: LeafState): string {
    const { item, ctx } = st;
    const det = item.detail ?? {};
    const who = ctx.targetName;
    let what = '';
    let agree = '';
    let fields = '';
    if (item.kind === 'concubine') {
      what = `You offer to take ${who} as your concubine.`;
      agree = det.guardian
        ? `${this.nameOf(st, det.guardian, 'Their guardian')} must give consent for ${who}.`
        : `${who} must agree.`;
    } else if (item.kind === 'proposal') {
      what = `You ask for ${who}’s hand in marriage.`;
      agree = det.guardian
        ? `${this.nameOf(st, det.guardian, 'Their guardian')}, who has the arranging of the match, must agree.`
        : `${who} must agree.`;
    } else if (item.kind === 'household_service') {
      what = `You offer ${who} a place in your household.`;
      agree = `${who} must agree — or the guardian or parent who answers for them.`;
      const posts = det.posts ?? [];
      const roles = det.roles ?? [];
      if (posts.length) {
        fields += this.postsHtml(st, posts);
        if (det.envoy_closed === 'birth') {
          fields += this.line('quill', 'Only those of noble birth, the clergy, knights and clerks may be sent abroad as envoys.');
        }
      } else if (roles.length) {
        fields += this.field('The post', this.select('role', roles.map((r) => ({ value: r, label: r })), st.role, st.busy));
      }
    } else {
      // fostering
      if (det.direction === 'send') {
        const kids = det.child_ids ?? [];
        what = `You offer to send a child of yours to be fostered in ${who}’s household.`;
        if (kids.length > 1) {
          fields += this.field('The child', this.select('child', kids.map((c) => ({ value: c, label: this.nameOf(st, c, 'Your child') })), st.childId, st.busy));
        } else if (kids.length === 1) {
          fields += this.field('The child', `<div class="rw-seal-who">${esc(this.nameOf(st, kids[0], 'Your child'))}</div>`);
        }
        agree = `${who} must agree to take ${st.childId ? this.nameOf(st, st.childId, 'the child') : 'the child'} as a ward.`;
      } else {
        what = `You offer to take ${who} into your household as a ward.`;
        agree = 'The child’s parents, or the head of the house they live under, must agree.';
      }
    }
    let html = `<p class="rw-prose ofr-what">${esc(what)}</p>` + fields;
    html += this.line('quill', agree, 'rw-via');
    const directConcubine = item.kind === 'concubine' && ctx.channel === 'parley'
      && (!det.guardian || det.guardian === ctx.targetId) && !!ctx.onArm;
    html += this.line('minute', directConcubine
      ? 'In a talk, it rides your next words and she answers or asks time to think; otherwise track it in Before You.'
      : ctx.channel === 'letter'
        ? 'Your letter rides by courier. The answer comes later, by word or letter — and it may be refused.'
        : 'The offer is tracked in Before You while you await their answer.');
    if (APPEALABLE.has(item.kind)) {
      html += this.line('warn', 'One who is unwilling may appeal against it to their liege before it binds.');
    }
    return html;
  }

  /** Conversion V3: ask a soul to take your faith. They answer as themselves - face to face at
   *  once or after a while; by letter, their answer rides back. */
  private conversionHtml(st: LeafState): string {
    const { item, ctx } = st;
    const det = item.detail ?? {};
    const who = ctx.targetName;
    const mine = det.faith_name ?? 'your faith';
    const theirs = det.their_faith_name ?? 'their own faith';
    let html = `<p class="rw-prose ofr-what">${esc(`You ask ${who} to leave ${theirs} and take ${mine} as their own.`)}</p>`;
    html += `<p class="ofr-quiet">${esc('The answer is theirs alone. A convert is reckoned anew by every faith that knows them; a refusal is not asked again for a season.')}</p>`;
    html += this.line(ctx.channel !== 'letter' ? 'pray' : 'send', ctx.channel !== 'letter'
      ? 'You ask it to their face.'
      : 'Your letter carries the asking; their answer comes back by letter.');
    return html;
  }

  private statecraftHtml(st: LeafState): string {
    const { item, ctx } = st;
    const det = item.detail ?? {};
    const who = ctx.targetName;
    // The server answers at once on every channel but a letter
    // (offers._dispatch_statecraft: imm = channel != 'letter').
    const now = ctx.channel !== 'letter';
    let html = '';
    if (item.kind === 'fealty') {
      html += `<p class="rw-prose ofr-what">${esc(`You demand that ${who} swear fealty to you, and hold their lands beneath yours.`)}</p>`;
      html += this.line(now ? 'kneel' : 'send', now
        ? 'Face to face, the answer is given at once.'
        : 'Your herald carries the demand; the answer comes back by letter.');
    } else if (item.kind === 'ransom') {
      const ps = det.prisoner_ids ?? [];
      const sel = st.prisonerId ? this.nameOf(st, st.prisonerId, 'your prisoner') : 'your prisoner';
      html += `<p class="rw-prose ofr-what">${esc(`You name to ${who} the price of ${sel}’s freedom. The price follows the captive’s worth.`)}</p>`;
      if (ps.length > 1) {
        html += this.field('The prisoner', this.select('prisoner', ps.map((c) => ({ value: c, label: this.nameOf(st, c, 'A prisoner') })), st.prisonerId, st.busy));
      }
      html += this.line(now ? 'purse' : 'send', now
        ? 'If the purse is theirs, they pay or refuse here and now; if not, the demand rides to whoever must pay.'
        : 'Your herald carries the demand to whoever must pay.');
    } else if (item.kind === 'faith_petition') {
      const kinds = det.kinds ?? [];
      html += `<p class="rw-prose ofr-what">${esc(`You ask ${who}, a cleric of your faith, for a favour of the faith. It is paid for in piety, and sometimes in gold.`)}</p>`;
      if (kinds.length > 1) {
        html += this.field('The favour', this.select('petition', kinds.map((k) => ({ value: k, label: petitionLabel(k) })), st.petition, st.busy));
      } else if (kinds.length === 1) {
        html += this.field('The favour', `<div class="rw-seal-who">${esc(petitionLabel(kinds[0]))}</div>`);
      }
      if (!now) html += this.line('send', 'Your letter carries the petition.');
    } else if (item.kind === 'end_marriage') {
      // marriage under strain P4: no consent is asked - the faith's door is his word
      const piety = det.piety ? ` It costs you ${det.piety} piety.` : '';
      html += `<p class="rw-prose ofr-what">${esc(det.how === 'repudiation'
        ? `You repudiate ${who}. By your faith a husband’s word ends the marriage.${piety}`
        : `You end your marriage to ${who}, as your faith allows either of you to do.${piety}`)}</p>`;
      html += `<p class="ofr-quiet">${esc('It stands once your herald has cried it, a few hours on: till then you are wed. The one who married into the house then goes home. A dowry goes back to the house that paid it, unless the fault was theirs. The children stay.')}</p>`;
      html += this.line(now ? 'scroll' : 'send', now ? 'You say it to their face.' : 'Your letter carries it.');
    } else if (item.kind === 'put_aside_concubine') {
      html += `<p class="rw-prose ofr-what">${esc(`You put ${who} aside. She leaves your keeping and your house, free to marry.`)}</p>`;
      html += `<p class="ofr-quiet">${esc('Her children by you stay with you, and keep their standing.')}</p>`;
      html += this.line(now ? 'hand' : 'send', now ? 'You tell her to her face.' : 'Your letter carries it.');
    } else if (item.kind === 'ask_khul') {
      html += `<p class="rw-prose ofr-what">${esc(det.direct
        ? 'You end your marriage by khul’: you buy your freedom by giving up the dowry your house paid.'
        : `You ask ${who}, the head of your house, for leave to be quit of your husband by khul’. If it is given, the dowry your house paid stays with your husband.`)}</p>`;
      if (!det.direct) {
        html += this.line(now ? 'kneel' : 'send', now
          ? 'Face to face, the answer comes at once.'
          : 'Your letter carries the asking; the answer comes back by letter.');
      }
    } else if (item.kind === 'take_vows') {
      html += `<p class="rw-prose ofr-what">${esc(`You urge ${who} to renounce the world and profess religious vows${det.house_name ? ` at ${det.house_name}` : ''}.`)}</p>`;
      html += `<p class="ofr-quiet">${esc('Their consent decides whether a vows ceremony is set down in the chapel; once professed, they leave inheritance and marriage behind.')}</p>`;
      html += this.line(now ? 'pray' : 'send', now ? 'Face to face, they answer in their own words.' : 'Your letter carries the urging; they answer by letter.');
    } else if (item.kind === 'amends') {
      html += `<p class="rw-prose ofr-what">${esc(`You offer ${who} lawful amends${det.sin_label ? ` for ${det.sin_label}` : ''}${det.coin_d ? ` (${det.coin_d}d)` : ''}.`)}</p>`;
      html += this.line(now ? 'pray' : 'send', now ? 'Accepted here, the offence is reconciled.' : 'Your letter carries the offer of amends.');
    } else {
      html += this.peaceHtml(st, who, now);
    }
    return html;
  }

  private peaceHtml(st: LeafState, who: string, now: boolean): string {
    const p = st.peace;
    let html = '';
    if (!p) {
      return st.peaceFailed ? '' : `<div class="lw-note ofr-note">${esc('Your clerk draws up the terms on the table…')}</div>`;
    }
    const give = p.mode === 'concession';
    html += `<p class="rw-prose ofr-what">${esc(give ? `You offer ${who} terms to end the war.` : `You put to ${who} the terms on which the war may end.`)}</p>`;
    if (p.sentence) html += `<p class="ofr-quiet">${esc(p.sentence)}</p>`;
    const rows = p.terms.map((t) => {
      if (t.options) {
        const opts = [{ value: '', label: 'none' }, ...t.options.map((o) => ({ value: o.id, label: `${o.label} (${o.price})` }))];
        return `<label class="rw-box ofr-term"><span>${esc(t.label)}</span>${this.select('pgold', opts, p.gold, st.busy)}</label>`;
      }
      const on = p.checked.has(t.id);
      return `<label class="rw-box ofr-term"><input type="checkbox" data-f="pterm" value="${esc(t.id)}"${on ? ' checked' : ''}${st.busy ? ' disabled' : ''} />` +
        `<span>${esc(sentence(t.label).replace(/\.$/, ''))} (${t.price})</span></label>`;
    }).join('');
    html += this.field(give ? 'The terms you grant' : 'The terms you ask',
      `<div class="rw-boxes">${rows || `<span class="ofr-quiet">${esc('Nothing is left to ask but a white peace.')}</span>`}</div>`);
    const price = peacePrice(p);
    const standing = give
      ? `They press you at ${Math.abs(p.demand)}; the terms you grant are priced against that. Price ${price}.`
      : `Your arms have earned ${p.demand}; the terms you ask are priced against that. Price ${price}.`;
    html += `<div class="ofr-quiet${!give && price > p.demand ? ' ofr-over' : ''}">${esc(standing)}</div>`;
    if (!peaceBasket(p).length) html += `<div class="ofr-quiet">${esc('With nothing chosen, you offer a white peace.')}</div>`;
    html += this.line(now ? 'scroll' : 'send', now
      ? 'Face to face, they accept or refuse at once.'
      : (p.eta || 'Your herald carries the terms.'));
    return html;
  }

  // ---- acting ----------------------------------------------------------------

  protected override onInput(e: Event): void {
    const st = this.st;
    const el = e.target as HTMLInputElement | HTMLSelectElement | null;
    const f = el?.dataset?.f;
    if (!st || !el || !f || st.busy) return;
    const v = el.value;
    switch (f) {
      case 'day': st.day = Number(v) || st.day; st.dayPicked = true; break;
      case 'hour': st.hour = Number(v) || st.hour; break;
      case 'role': st.role = v; break;
      case 'child': st.childId = v; this.paint(); break;
      case 'prisoner': st.prisonerId = v; this.paint(); break;
      case 'petition': st.petition = v; break;
      case 'guest':
        if ((el as HTMLInputElement).checked) st.guestIds.add(v);
        else st.guestIds.delete(v);
        st.note = null;
        // Hold the seal until the new earliest day is known.
        st.leadBusy = true;
        this.paint();
        void this.loadLead(st);
        break;
      case 'pterm':
        if (st.peace) {
          if ((el as HTMLInputElement).checked) {
            st.peace.checked.add(v);
            // A term that excludes others takes their ticks away.
            const t = st.peace.terms.find((x) => x.id === v);
            for (const x of t?.excludes ?? []) st.peace.checked.delete(x);
          } else {
            st.peace.checked.delete(v);
          }
        }
        this.paint();
        break;
      case 'pgold':
        if (st.peace) st.peace.gold = v;
        this.paint();
        break;
      default:
        break;
    }
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    if (d.act === 'confirm' && !(el as HTMLButtonElement).disabled) void this.confirm();
    const st = this.st;
    if (!st || st.busy) return;
    if (d.act === 'post') {
      st.post = d.key ?? '';
      st.postTid = '';
      st.note = null;
      this.paint();
    } else if (d.act === 'post-court') {
      st.postTid = d.id ?? '';
      this.paint();
    }
  }

  private detailOf(st: LeafState): Record<string, unknown> {
    const det = st.item.detail ?? {};
    switch (st.item.kind) {
      case 'knighting':
        return { day_ord: st.day, hour: st.hour, guest_ids: [...st.guestIds] };
      case 'household_service':
        if ((det.posts ?? []).length) return st.post ? { post: st.post, ...(st.postTid ? { target_tid: st.postTid } : {}) } : {};
        return st.role ? { role: st.role } : {};
      case 'fostering':
        return det.direction === 'send'
          ? { direction: 'send', child_id: st.childId }
          : { direction: 'take', child_id: st.ctx.targetId };
      case 'ransom':
        return st.prisonerId ? { prisoner_id: st.prisonerId } : {};
      case 'faith_petition':
        return st.petition ? { petition_kind: st.petition } : {};
      case 'peace_terms':
        return { war_id: det.war_id ?? '', basket: st.peace ? peaceBasket(st.peace) : [] };
      case 'take_vows':
        return det.house_id ? { house_id: det.house_id } : {};
      case 'amends':
        return { ...(det.deed_id ? { deed_id: det.deed_id } : {}), ...(det.coin_d ? { coin_d: det.coin_d } : {}), ...(det.mode ? { mode: det.mode } : {}) };
      default:
        return {};
    }
  }

  private async confirm(): Promise<void> {
    const st = this.st;
    const api = this.api;
    if (!st || !api || st.busy || this.blocked(st)) return;
    // Ending a marriage, urging vows, amends, or offering concubinage directly
    // face to face rides his next line as a chip, and they answer that line.
    const directConcubine = st.item.kind === 'concubine'
      && (!st.item.detail?.guardian || st.item.detail.guardian === st.ctx.targetId);
    if ((st.item.kind === 'end_marriage' || st.item.kind === 'take_vows' || st.item.kind === 'amends' || directConcubine) && st.ctx.channel === 'parley' && st.ctx.onArm) {
      let armed = false;
      try {
        armed = st.ctx.onArm(st.item);
      } catch (err) {
        console.warn('[offer] onArm threw:', err);
      }
      if (armed) {
        if (this.live(st)) this.close();
        return;
      }
    }
    st.busy = true;
    st.note = null;
    this.paint();
    const r = await postOffer(api.base, {
      target_id: st.ctx.targetId,
      kind: st.item.kind,
      detail: this.detailOf(st),
      channel: st.ctx.channel,
    });
    st.busy = false;
    if (r.ok) {
      window.dispatchEvent(new CustomEvent('sovereign:matters-changed'));
      // The offer is made whether or not the leaf is still up to see it.
      try {
        st.ctx.onDone(r);
      } catch (err) {
        console.warn('[offer] onDone threw:', err);
      }
      if (this.live(st)) this.close();
      return;
    }
    if (!this.live(st)) return;
    // Too little notice for the guests: the server names the days it needs.
    if (typeof r.min_lead_days === 'number' && st.todayOrd !== null) {
      const need = st.todayOrd + Math.max(1, Math.round(r.min_lead_days));
      st.earliest = Math.max(st.earliest ?? need, need);
      if (st.day === null || st.day < st.earliest) st.day = st.earliest;
    }
    st.note = { text: sentence(r.reason || r.error || 'it could not be done'), ok: false };
    this.paint();
  }
}

function peacePrice(p: NonNullable<LeafState['peace']>): number {
  let total = 0;
  for (const t of p.terms) {
    if (t.options) {
      const o = t.options.find((x) => x.id === p.gold);
      if (o) total += o.price;
    } else if (p.checked.has(t.id)) {
      total += t.price;
    }
  }
  return total;
}

function peaceBasket(p: NonNullable<LeafState['peace']>): string[] {
  const out: string[] = [];
  for (const t of p.terms) {
    if (t.options) {
      if (p.gold) out.push(p.gold);
    } else if (p.checked.has(t.id)) {
      out.push(t.id);
    }
  }
  return out;
}

/** One leaf per mount point, built on first use. */
const LEAVES = new WeakMap<HTMLElement, OfferLeaf>();
let defaultApi: BackendAPI | null = null;

/** Open the leaf for one listed offer (an item of GET /api/offers). */
export function openOfferForm(item: OfferItem, ctx: OfferFormCtx): void {
  const parent = ctx.parent ?? document.getElementById('ui') ?? document.body;
  const api = ctx.api ?? (defaultApi ??= new BackendAPI());
  let leaf = LEAVES.get(parent);
  if (!leaf) {
    leaf = new OfferLeaf(parent);
    LEAVES.set(parent, leaf);
  }
  leaf.open(item, ctx, api);
}
