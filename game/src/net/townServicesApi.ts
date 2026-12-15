import type { BackendAPI, HorseLook, StablesState } from './BackendAPI';

/**
 * The wire for the town's in-building services of towns M2 (the mill's measure, the port's customs
 * ledger, taking ship at the Docks, the town muster yard). Kept beside BackendAPI rather than in
 * it (other builders edit that file in parallel); it uses the same base URL and the same fetch
 * discipline: a GET that is not 2xx throws, a POST that is not 2xx throws an Error carrying the
 * FastAPI `detail` (so a caller reads `err.detail.message` exactly as it does for BackendAPI).
 *
 * Every route gates on the lord's LIVE room server side; these types mirror the return dicts of
 * backend/db/mill_counter.py, db/customs.py, db/passage.py and db/town_muster.py.
 */

async function getJSON<T>(api: BackendAPI, path: string, timeoutMs = 30_000): Promise<T> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(`${api.base}${path}`, { signal: ctl.signal });
    if (!res.ok) throw new Error(`GET ${path} → HTTP ${res.status}`);
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

async function postJSON<T>(api: BackendAPI, path: string, body: unknown, timeoutMs = 60_000): Promise<T> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(`${api.base}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
      signal: ctl.signal,
    });
    if (!res.ok) {
      let detail: unknown = null;
      try {
        detail = ((await res.json()) as { detail?: unknown })?.detail ?? null;
      } catch {
        /* not JSON */
      }
      const err = new Error(`POST ${path} → HTTP ${res.status}`) as Error & { status?: number; detail?: unknown };
      err.status = res.status;
      err.detail = detail;
      throw err;
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

const q = (structureId?: string): string => (structureId ? `?structure_id=${encodeURIComponent(structureId)}` : '');

// ---- The mill's measure (db/mill_counter.state_for / watch_measure) -------------------------

export interface MillState {
  ok: boolean;
  here: boolean;
  open?: boolean;
  can_watch: boolean;
  watched_today?: boolean;
  own_county?: boolean;
  structure_id?: string;
  name?: string;
  subcat?: string;
  town?: string;
  county_id?: string;
  miller?: { id: string; cid: string; name: string } | null;
  reason?: string;
}

export interface MillMeasureResult {
  ok: boolean;
  /** The measure was short. */
  found: boolean;
  deed: string | null;
  /** The hall case opened (his own county only). */
  case: string | null;
  own_county: boolean;
  reason?: string;
  structure_id?: string;
  miller_cid?: string;
}

export function millState(api: BackendAPI, structureId?: string): Promise<MillState> {
  return getJSON(api, `/api/mill/state${q(structureId)}`);
}

export function millMeasure(api: BackendAPI, structureId?: string): Promise<MillMeasureResult> {
  return postJSON(api, '/api/mill/measure', { structure_id: structureId ?? null });
}

// ---- The customs ledger (db/customs.ledger / search_ship) ---------------------------------

export interface CustomsLanding {
  landing_id: string;
  cog_id: string;
  master: string;
  master_name: string;
  day: number;
  date: string;
  days_ago: number;
  good: string;
  good_name: string;
  units: number | null;
  /** "12 of wool", or "cargo not recorded". */
  cargo: string;
  customs_d: number;
  /** £sd, or "exempt". */
  customs_s: string;
  exempt: boolean;
  searched: boolean;
  searchable: boolean;
  outcome: '' | 'clean' | 'smuggled';
  deed_id: string;
  case_id: string;
}

export interface CustomsLedger {
  ok: boolean;
  here: boolean;
  open: boolean;
  /** not_customs | not_inside | wrong_county | no_officer | no_player | '' */
  code: string;
  reason: string;
  not_here: boolean;
  not_yours: boolean;
  no_officer: boolean;
  structure_id: string;
  structure_name: string;
  subcategory: string;
  town_id: string;
  town_name: string;
  county_id: string;
  county_name: string;
  officer: { cid: string; name: string; role: string } | null;
  entries: CustomsLanding[];
}

export interface CustomsSearchResult {
  ok: boolean;
  code?: string;
  reason?: string;
  landing_id?: string;
  master_name?: string;
  cargo?: string;
  customs_d?: number;
  exempt?: boolean;
  smuggled?: boolean;
  clean?: boolean;
  outcome?: 'clean' | 'smuggled';
  deed_id?: string;
  case_id?: string;
  message?: string;
}

export function customsLedger(api: BackendAPI, structureId?: string): Promise<CustomsLedger> {
  return getJSON(api, `/api/customs/ledger${q(structureId)}`);
}

export function customsSearch(api: BackendAPI, structureId: string, landingId: string): Promise<CustomsSearchResult> {
  return postJSON(api, '/api/customs/search', { structure_id: structureId, landing_id: landingId });
}

// ---- Take ship (db/passage.options / embark) ----------------------------------------------

export interface PassageDestination {
  id: string;
  name: string;
  rank?: string | null;
  county?: string | null;
  days: number;
  minutes: number;
  /** Pence, for the whole party. */
  fare: number;
  can_afford: boolean;
}

export interface PassageOptions {
  ok: boolean;
  /** A refusal code: not_in_docks | not_a_port | no_dockmaster | on_the_road | pending_exists |
   *  carrying_lots | captive | besieged | no_destinations | null. */
  reason: string | null;
  message: string | null;
  structure_id: string | null;
  port: { id: string; name: string } | null;
  fare_per_head_day: number;
  /** The dockmaster. The server sends his raw name (passage.options, not masked): the panel names
   *  him only when `known` says the lord knows it (Q6); to a stranger he is "the dockmaster". */
  master: { id: string; name: string; known?: boolean } | null;
  party: { companions: string[]; knights: string[]; guards: string[]; size: number };
  gold: number;
  destinations: PassageDestination[];
}

export interface PassageEmbarkResult {
  ok: boolean;
  trip_id: string;
  fare: number;
  paid_to: string;
  paid_to_name: string;
  heads: number;
  journey: {
    to: string;
    to_name: string;
    days: number;
    minutes_total: number;
    mode: string;
    party_size: number;
    provisions: number;
    /** Minutes the ship waits at the quay for first light (0 by day). */
    sails_in_minutes: number;
  };
  wall_minutes: number;
  /** The talk was closed by the embarking itself, before the ship took the party (P3.7). */
  parley_closed?: boolean;
}

export function passageOptions(api: BackendAPI, structureId?: string): Promise<PassageOptions> {
  return getJSON(api, `/api/passage/options${q(structureId)}`);
}

/** A refusal is an HTTP error whose `detail` is {reason, message}; nothing moved. */
export function passageEmbark(api: BackendAPI, destId: string, structureId?: string): Promise<PassageEmbarkResult> {
  return postJSON(api, '/api/passage/embark', { dest_id: destId, structure_id: structureId ?? null });
}

// ---- The town muster yard (db/town_muster.state_for / recruit) -----------------------------

export interface MusterHireOption {
  kind: string;
  label: string;
  size: number;
  wage: number;
  surcharge: number;
  needs_work: string[];
  home_loc: string;
  home_name: string;
  county_id: string;
  ok: boolean;
  blocked: boolean;
  reason: string;
  why_not: string;
}

export interface MusterYardState {
  ok: boolean;
  here: boolean;
  not_here?: boolean;
  open: boolean;
  held?: boolean;
  /** not_here | not_barracks | not_settlement | no_county | not_your_county | no_sergeant |
   *  night | besieged | '' */
  code: string;
  reason: string;
  structure_id?: string;
  name?: string;
  settlement_id?: string;
  settlement_name?: string;
  town?: string;
  county_id?: string;
  county_name?: string;
  sergeant?: { cid: string; name: string; role: string } | null;
  title_id?: string;
  /** military_api.county_muster_row: the Military book's own county shape. */
  county?: Record<string, unknown> | null;
  levy_share?: number;
  levy_target?: number;
  levy_pool?: number;
  companies?: { id: string; kind: string; name?: string; home?: string; home_loc?: string;
                size?: number; size_full?: number; drill?: string | number }[];
  company_kinds?: { kind: string; label?: string; size?: number; wage?: number; needs_work?: string[] }[];
  hire_options?: MusterHireOption[];
  slots_free?: number;
  treasury?: number;
}

export interface MusterRecruitResult {
  ok: boolean;
  code: string;
  reason: string;
  line: string;
  treasury?: number;
}

export function musterState(api: BackendAPI, structureId?: string): Promise<MusterYardState> {
  return getJSON(api, `/api/muster/state${q(structureId)}`);
}

export function musterRecruit(api: BackendAPI, structureId: string, kind: string): Promise<MusterRecruitResult> {
  return postJSON(api, '/api/muster/recruit', { structure_id: structureId, kind });
}

// ---- The barber (db/town_services.barber_view / cut_hair; bugs 20261120-220110) ------------

export interface BarberState {
  here: boolean;
  open?: boolean;
  reason?: string;
  length?: string;
  length_words?: string;
  /** Why this head is not the barber's to cut (a tonsure, a balding head), else null. */
  locked?: string | null;
  cuts?: { length: string; words: string }[];
  price?: number;
  purse?: number;
}

export interface BarberCutResult {
  ok: boolean;
  reason?: string;
  paid?: number;
  length?: string;
  minutes?: number;
  date?: string | null;
  time?: string | null;
  refresh?: boolean;
  coin?: number;
  /** What passed while the clock moved (player_api.post_player_barber, at most 4). */
  events?: string[];
}

export function barberState(api: BackendAPI): Promise<BarberState> {
  return getJSON(api, '/api/player/barber');
}

export function barberCut(api: BackendAPI, length: string): Promise<BarberCutResult> {
  return postJSON(api, '/api/player/barber', { length });
}

// ---- Construction site inspection, injury choice & abandoned works -------------------------
export interface WorkSiteCrew { cid: string; name: string; role: string; status: string }
export interface WorkSiteInjury { cid: string; name: string; role: string; day: number; resolved?: boolean }
export interface WorkSiteAbandoned {
  key: string; name?: string; place_id?: string | null; site_id?: string | null; slot_index?: number | null;
  stage?: number; build_stage?: number; weeks_done?: number; weeks?: number; got?: Record<string, number>; abandoned_day?: number;
}
export interface WorkSiteState {
  ok: boolean; county_id?: string; site_id?: string; place_id?: string; own_county?: boolean; present?: boolean;
  active: boolean; work_key?: string; work_name?: string; where_text?: string; weeks_done?: number; weeks?: number;
  build_stage?: number; frost_slow?: boolean; stalled?: boolean; stall_reason?: string; crew?: WorkSiteCrew[];
  can_inspect?: boolean; inspected_today?: boolean; injury?: WorkSiteInjury | null; abandoned?: WorkSiteAbandoned[]; reason?: string;
}
export interface WorkSiteInspectResult {
  ok: boolean; found: boolean; already_caught?: boolean; kind?: string; actor_cid?: string; deed?: string | null; case?: string | null; reason?: string;
}
export interface WorkSiteInjuryResult {
  ok: boolean; choice?: 'care' | 'press'; paid_d?: number; victim_cid?: string; witnesses?: number; reason?: string;
}
export interface WorkSiteAbandonedResult {
  ok: boolean; county_id?: string; key?: string; returned?: Record<string, number>; remaining?: number; reason?: string; message?: string;
}

export function fetchSiteState(api: BackendAPI, opts: { siteId?: string; countyId?: string }): Promise<WorkSiteState> {
  const sp = new URLSearchParams();
  if (opts.siteId) sp.set('site_id', opts.siteId);
  if (opts.countyId) sp.set('county_id', opts.countyId);
  return getJSON(api, `/api/works/site/state${sp.toString() ? `?${sp}` : ''}`);
}
export function inspectSiteWorks(api: BackendAPI, opts: { siteId?: string; countyId?: string }): Promise<WorkSiteInspectResult> {
  return postJSON(api, '/api/works/site/inspect', { site_id: opts.siteId ?? '', county_id: opts.countyId ?? '' });
}
export function resolveSiteInjury(api: BackendAPI, opts: { siteId?: string; countyId?: string; choice: 'care' | 'press' }): Promise<WorkSiteInjuryResult> {
  return postJSON(api, '/api/works/site/injury', { site_id: opts.siteId ?? '', county_id: opts.countyId ?? '', choice: opts.choice });
}
export function actAbandonedSite(api: BackendAPI, opts: { countyId: string; index?: number; action: 'salvage' | 'resume' }): Promise<WorkSiteAbandonedResult> {
  return postJSON(api, '/api/works/site/abandoned', { county_id: opts.countyId, index: opts.index ?? 0, action: opts.action });
}

// ---- Pilgrimage, Monastery, Hermitage & Franchise services (Epic 2) -----------------------
export interface PilgrimageVow {
  site_loc_id: string; site_name: string; relic: string; faith: string; county_id: string;
  kind: string; style: string; sworn_day: number; due_day: number; status: string;
}
export interface PilgrimageSite { site_id: string; name: string; relic: string; faith: string; rank: string; county_id: string }
export interface PilgrimageState {
  ok: boolean; active_vow: PilgrimageVow | null; completed_count: number; available_sites: PilgrimageSite[];
  at_vow_site: boolean; has_badge: boolean; relic_present: boolean; site_id?: string; reason?: string;
}
export interface PilgrimageActResult {
  ok: boolean; reason?: string; vow?: PilgrimageVow; alms_d?: number; piety_delta?: number;
  absolved_count?: number; badge_id?: string; item_id?: string; seen?: boolean; already?: boolean;
}
export interface MonasteryState {
  ok: boolean; sid: string; name: string; faith: string; reason?: string; can_hospitality: boolean;
  scriptorium_books: { key: string; label: string; price_d: number; days: number }[];
  active_orders: { id: string; book_key: string; label: string; status: string; progress: number }[];
  library_books: { key: string; label: string; read: boolean }[];
  eligible_kin: { cid: string; name: string; relation: string; role: string }[];
}
export interface MonasteryActResult {
  ok: boolean; reason?: string; job_id?: string; title?: string; paid?: number; refunded?: number;
  days?: number; name?: string; sitting?: number; sittings?: number; finished?: boolean; alms_paid?: number; piety_delta?: number; role?: string;
}
export interface HermitageState {
  ok: boolean; sid: string; name: string; hermit_cid: string | null; hermit_name: string | null; vacant: boolean; acts: string[]; reason?: string;
}
export interface HermitageActResult {
  ok: boolean; reason?: string; act?: string; vacant?: boolean; alms_paid?: number; piety_delta?: number; absolved_deed_id?: string | null; note?: string;
}
export interface FranchiseState {
  ok: boolean; sid: string; kind: string; tier: number; vacant: boolean; entry_fine_d: number;
  keeper_cid: string | null; keeper_name: string | null; own_county: boolean; can_claim: boolean;
  candidates: { cid: string; name: string; relation: string; fine_d: number }[]; reason?: string;
}
export interface FranchiseActResult {
  ok: boolean; reason?: string; refused?: boolean; paid?: number; fine_d?: number; waived?: boolean; keeper_cid?: string; keeper_name?: string; kind?: string; tier?: number;
}
export const pilgrimageState = (api: BackendAPI, siteId?: string): Promise<PilgrimageState> => getJSON(api, `/api/pilgrimage/state${siteId ? `?site_id=${encodeURIComponent(siteId)}` : ''}`);
export const pilgrimageSwear = (api: BackendAPI, site_id: string, kind: string, style: string): Promise<PilgrimageActResult> => postJSON(api, '/api/pilgrimage/swear', { site_id, kind, style });
export const pilgrimageComplete = (api: BackendAPI, site_id: string, alms_d: number, seek_absolution: boolean): Promise<PilgrimageActResult> => postJSON(api, '/api/pilgrimage/complete', { site_id, alms_d, seek_absolution });
export const pilgrimageAbandon = (api: BackendAPI): Promise<PilgrimageActResult> => postJSON(api, '/api/pilgrimage/abandon', {});
export const pilgrimageStealRelic = (api: BackendAPI, site_id: string, room_id: string): Promise<PilgrimageActResult> => postJSON(api, '/api/pilgrimage/relic/steal', { site_id, room_id });
export const monasteryState = (api: BackendAPI, sid: string): Promise<MonasteryState> => getJSON(api, `/api/monastery/state?sid=${encodeURIComponent(sid)}`);
export const monasteryOrderCopy = (api: BackendAPI, sid: string, book_key: string): Promise<MonasteryActResult> => postJSON(api, '/api/monastery/scriptorium/order', { sid, book_key });
export const monasteryCancelCopy = (api: BackendAPI, sid: string, job_id: string): Promise<MonasteryActResult> => postJSON(api, '/api/monastery/scriptorium/cancel', { sid, job_id });
export const monasteryStudy = (api: BackendAPI, sid: string, book_key: string): Promise<MonasteryActResult> => postJSON(api, '/api/monastery/library/study', { sid, book_key });
export const monasteryHospitality = (api: BackendAPI, sid: string, alms_d: number): Promise<MonasteryActResult> => postJSON(api, '/api/monastery/hospitality', { sid, alms_d });
export const monasteryVows = (api: BackendAPI, sid: string, kin_cid: string): Promise<MonasteryActResult> => postJSON(api, '/api/monastery/vows', { sid, kin_cid });
export const hermitageState = (api: BackendAPI, sid: string): Promise<HermitageState> => getJSON(api, `/api/hermitage/state?sid=${encodeURIComponent(sid)}`);
export const hermitageAct = (api: BackendAPI, sid: string, act: string, alms_d?: number): Promise<HermitageActResult> => postJSON(api, '/api/hermitage/act', alms_d !== undefined ? { sid, act, alms_d } : { sid, act });
export function franchiseState(api: BackendAPI, sid?: string, countyId?: string): Promise<FranchiseState> {
  const sp = new URLSearchParams();
  if (sid) sp.set('sid', sid);
  if (countyId) sp.set('county_id', countyId);
  return getJSON(api, `/api/franchise/state${sp.toString() ? `?${sp}` : ''}`);
}
export const franchiseClaim = (api: BackendAPI, sid: string): Promise<FranchiseActResult> => postJSON(api, '/api/franchise/claim', { sid });
export const franchiseAppoint = (api: BackendAPI, sid: string, candidate_cid: string, waive?: boolean): Promise<FranchiseActResult> => postJSON(api, '/api/franchise/appoint', waive !== undefined ? { sid, candidate_cid, waive } : { sid, candidate_cid });

// ---- Outlaw sites, Lighthouse & Shipwreck POIs (Epic 3) -----------------------------------
export interface OutlawSiteState {
  ok: boolean; sid: string; kind: string; present: boolean; cleared: boolean; reason?: string;
  crew: { cid: string; name: string; role: string }[];
  stash: { id: string; name: string; price_d: number }[];
  can_raid: boolean; can_parley: boolean; can_fence: boolean;
}
export interface OutlawActResult {
  ok: boolean; reason?: string; cleared?: boolean; mode?: string; action?: string;
  paid?: number; collected?: number; pence?: number; item_id?: string; name?: string;
  captured?: string[] | number; dispersed?: number; revealed?: { id: string; name?: string; kind?: string }[]; cove_id?: string;
}
export interface LighthouseLogEntry { day: number; kind: string; text: string }
export interface LighthouseState {
  ok: boolean; sid: string; present: boolean; staffed: boolean; fuel_days: number;
  lit: boolean; doused_by: string | null; log_entries: LighthouseLogEntry[]; reason?: string;
}
export interface LighthouseActResult {
  ok: boolean; reason?: string; fuel_days?: number; lit?: boolean; paid?: number; used_item?: string; used_item_name?: string;
  witnessed?: boolean; deed_id?: string; log_entries?: LighthouseLogEntry[]; entries?: LighthouseLogEntry[];
  revealed_cove?: { id?: string; name?: string; sid?: string } | string | null; revealed_cove_name?: string | null;
  revealed?: { id?: string; name?: string } | string | null; cove_revealed?: boolean;
}
export interface ShipwreckRecord { wid: string; county: string; day: number; status: string; goods: Record<string, number>; wreckers_present?: boolean }
export interface ShipwreckState {
  ok: boolean; poi_id: string; present: boolean; own_county: boolean; wreckers_present: boolean;
  wrecks: ShipwreckRecord[]; cargo: { id: string; name: string }[]; corpse_name: string | null; reason?: string;
}
export interface ShipwreckActResult {
  ok: boolean; reason?: string; action?: string; wid?: string; value_d?: number; piety_delta?: number;
  case_id?: string; note?: string; message?: string;
}
export const outlawState = (api: BackendAPI, sid: string): Promise<OutlawSiteState> => getJSON(api, `/api/outlaw/state?sid=${encodeURIComponent(sid)}`);
export const outlawRaid = (api: BackendAPI, sid: string): Promise<OutlawActResult> => postJSON(api, '/api/outlaw/raid', { sid });
export const outlawParley = (api: BackendAPI, sid: string, mode: 'bribe' | 'extort', pence: number): Promise<OutlawActResult> => postJSON(api, '/api/outlaw/parley', { sid, mode, pence });
export const outlawFence = (api: BackendAPI, sid: string, action: 'buy' | 'sell', item_id: string, pence: number): Promise<OutlawActResult> => postJSON(api, '/api/outlaw/fence', { sid, action, item_id, pence });
export const outlawSweep = (api: BackendAPI, county_id: string): Promise<OutlawActResult> => postJSON(api, '/api/outlaw/sweep', { county_id });
export const lighthouseState = (api: BackendAPI, sid: string): Promise<LighthouseState> => getJSON(api, `/api/lighthouse/state?sid=${encodeURIComponent(sid)}`);
export const lighthouseSupply = (api: BackendAPI, sid: string, days = 14): Promise<LighthouseActResult> => postJSON(api, '/api/lighthouse/supply', { sid, days });
export const lighthouseDouse = (api: BackendAPI, sid: string, order_keeper = false): Promise<LighthouseActResult> => postJSON(api, '/api/lighthouse/douse', { sid, order_keeper });
export const lighthouseReadLog = (api: BackendAPI, sid: string): Promise<LighthouseActResult> => postJSON(api, '/api/lighthouse/log', { sid });
export const shipwreckState = (api: BackendAPI, poiId: string): Promise<ShipwreckState> => getJSON(api, `/api/shipwreck/state?poi_id=${encodeURIComponent(poiId)}`);
export const shipwreckAct = (api: BackendAPI, poi_id: string, wid: string, action: 'claim' | 'return' | 'catch_wreckers'): Promise<ShipwreckActResult> => postJSON(api, '/api/shipwreck/act', { poi_id, wid, action });

// ---- Wild site verbs & Castle estate features (Epic 4) ------------------------------------
export type WildVerbArchetype = 'extractive' | 'frontier' | 'barter' | 'clandestine' | 'none';
export type EstateFeatureKey = 'fishponds' | 'deer_park' | 'dovecote';
export interface WildVerbWeather { flood: boolean; ice: boolean; storm: boolean; label: string }
export interface WildVerbBarterItem { key: string; name: string; price_d: number }
export interface WildVerbStashItem { id: string; name: string }
export interface WildVerbsState {
  ok: boolean; sid: string; kind: string; archetype: WildVerbArchetype; present: boolean; own_county: boolean;
  weather_status: WildVerbWeather; carter_note: string | null; barter_items: WildVerbBarterItem[];
  stash_items: WildVerbStashItem[]; salvaged: boolean; actions: string[]; requisition_goods?: string[]; reason?: string;
}
export interface WildVerbActResult {
  ok: boolean; reason?: string; message?: string; note?: string; found?: boolean; skim?: boolean; caught?: boolean;
  deed_id?: string | null; case_id?: string | null; good?: string; qty?: number; paid_d?: number; paid?: number;
  item_id?: string; item_name?: string; name?: string; sightings?: string[];
  revealed?: { id?: string; name?: string; kind?: string } | { id?: string; name?: string; kind?: string }[] | string | null;
  witnessed?: boolean; poached?: boolean; sacrilege?: boolean; spotted?: boolean;
}
export interface EstateState {
  ok: boolean; fort_id: string; present: boolean; own_county: boolean;
  features: { fishponds: boolean; deer_park: boolean; dovecote: boolean }; used_today: string[]; reason?: string;
}
export interface EstateActResult {
  ok: boolean; reason?: string; message?: string; note?: string; feature?: EstateFeatureKey;
  good?: string; qty?: number; item_id?: string; item_name?: string; witnessed?: boolean; poached?: boolean; tidings?: string[];
}
export const wildVerbsState = (api: BackendAPI, sid: string): Promise<WildVerbsState> => getJSON(api, `/api/wild/verbs/state?sid=${encodeURIComponent(sid)}`);
export const wildVerbsInspect = (api: BackendAPI, sid: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/inspect', { sid });
export const wildVerbsRequisition = (api: BackendAPI, sid: string, good: string, qty: number): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/requisition', { sid, good, qty });
export const wildVerbsHunt = (api: BackendAPI, sid: string, companion_cid?: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/hunt', companion_cid ? { sid, companion_cid } : { sid });
export const wildVerbsRanger = (api: BackendAPI, sid: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/ranger', { sid });
export const wildVerbsCrossing = (api: BackendAPI, sid: string, act: 'night_bribe' | 'sightings' | 'shelter', bribe_d?: number): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/crossing', bribe_d !== undefined ? { sid, act, bribe_d } : { sid, act });
export const wildVerbsBarter = (api: BackendAPI, sid: string, item_key: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/barter', { sid, item_key });
export const wildVerbsStash = (api: BackendAPI, sid: string, action: 'deposit' | 'take', item_id: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/stash', { sid, action, item_id });
export const wildVerbsRendezvous = (api: BackendAPI, sid: string, partner_cid: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/rendezvous', { sid, partner_cid });
export const wildVerbsSalvage = (api: BackendAPI, sid: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/salvage', { sid });
export const wildVerbsShelter = (api: BackendAPI, sid: string): Promise<WildVerbActResult> => postJSON(api, '/api/wild/verbs/shelter', { sid });
export const estateState = (api: BackendAPI, fortId: string): Promise<EstateState> => getJSON(api, `/api/estate/state?fort_id=${encodeURIComponent(fortId)}`);
export const estateAct = (api: BackendAPI, fort_id: string, feature: EstateFeatureKey, companion_cid?: string): Promise<EstateActResult> => postJSON(api, '/api/estate/act', companion_cid ? { fort_id, feature, companion_cid } : { fort_id, feature });

// ---- Stables named horses, primary mount & mount hire (Epic 2.5 Part A) -------------------
export type StablesStateDetail = StablesState & { can_collect?: boolean; hire_deposit?: number; hire_rate?: number };
export interface StablesMountResult { ok: boolean; reason?: string; item_id?: string; name?: string; horse?: HorseLook }
export interface StablesHireResult extends StablesMountResult {
  paid?: number; deposit?: number; rate_d?: number; keeper?: string | null; coin?: number;
}
export interface StablesReturnHiredResult {
  ok: boolean; reason?: string; item_id?: string; name?: string;
  days?: number; fee?: number; deposit?: number; refund?: number; paid?: number; keeper?: string | null; coin?: number;
}
export const stablesRename = (api: BackendAPI, itemId: string, name: string): Promise<StablesMountResult> =>
  postJSON(api, '/api/stables/rename', { item_id: itemId, name });
export const stablesPrimary = (api: BackendAPI, itemId: string): Promise<StablesMountResult> =>
  postJSON(api, '/api/stables/primary', { item_id: itemId });
export const stablesHire = (api: BackendAPI): Promise<StablesHireResult> => postJSON(api, '/api/stables/hire', {});
export const stablesReturnHired = (api: BackendAPI, itemId: string): Promise<StablesReturnHiredResult> =>
  postJSON(api, '/api/stables/return_hired', { item_id: itemId });
