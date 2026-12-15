import { planSession, stopTokens } from '../core/planSession';
import { fmtLSD } from '../core/money';
import { announceTimeAdvance } from '../core/timeBus';
import { isPlannableMode, MODE_LABEL, ROAD_LABEL, stopLabel, type TravelMode } from '../core/travelFormat';
import { isVoyage } from '../net/voyageApi';
import { innKindWord, townKnownWhole } from '../net/knownPlacesApi';
import { iconSvg } from './icons';
import { queryMatches, sortByLabel } from './listToolbar';

/** A halt's icon and words on a row: the folio's own line for the glyph that
 *  travelFormat.stopLabel writes as text (the emoji is dropped). */
const STOP_ICON: Record<string, string> = { arrive: 'arrive', inn: 'inn', settlement: 'hamlet' };
function stopFace(el: HTMLElement, stop: { type: string; name?: string | null }, tail = ''): void {
  el.replaceChildren();
  const ico = document.createElement('span');
  ico.className = 'fo-ico tp-stop-ico';
  ico.innerHTML = iconSvg(STOP_ICON[stop.type] ?? 'camp');
  const words = document.createElement('span');
  words.textContent = stopLabel(stop).replace(/^[^\p{L}\p{N}]+\s*/u, '') + tail;
  el.append(ico, words);
}
import { gotoNav } from './HUDBar';
import { afterFootTravel } from '../core/tierCrossing';
import { isTooFarToWalk } from '../net/BackendAPI';
import { landWhereHeld, rememberSallyYes, sallyAsking, withSally } from './sally';
import type {
  BackendAPI,
  HorseLook,
  LodgingKey,
  TravelAmendBody,
  TravelConfirmResult,
  TravelKnightOption,
  TravelLeg,
  TravelOptions,
  TravelPlanBody,
  TravelPreview,
  TravelRoutePref,
} from '../net/BackendAPI';

/**
 * The route dock — journey planning lives ON the map now. The world map is
 * the destination picker (right-click a pin, a keep, a house); this docked
 * panel carries the ledger half: mode, party, provisions, the itinerary
 * summary, and Depart. It reads/writes the shared planSession so the tiers'
 * route layer and this panel always agree. Replaces the old full-screen
 * TripPlannerPanel modal (a 469-row list where a map should have been).
 */

const PROVISION_CHOICES = [
  { label: 'Lean', days: 2 },
  { label: 'Standard', days: 4 },
  { label: 'Generous', days: 6 },
] as const;

// 2026-09-17 playtest: fixed 2/4/6d left longer journeys unprovisionable
// (a 7-day ride had no ration tier that covered it). Derive Lean/Standard/
// Generous from preview days so choices scale with the road, and re-clamp
// the active selection whenever the road length shifts.
function provisionChoices(prev?: TravelPreview | null): readonly { label: string; days: number }[] {
  const days = prev?.eta?.days;
  if (days != null && !Number.isNaN(days)) {
    const lean = Math.max(1, Math.ceil(days));
    return [
      { label: 'Lean', days: lean },
      { label: 'Standard', days: lean + 1 },
      { label: 'Generous', days: lean + 2 },
    ];
  }
  return PROVISION_CHOICES;
}

// The chosen tier is kept as an OFFSET (planSession.provisionTier), not as
// absolute days (2026-09-22): a hard ride that drops a day used to re-clamp
// the stored days onto the NEXT tier up, so Standard silently became
// Generous; a longer road moved Standard down to Lean the same way.
/** "+40m", "+2h", "+2h 20m" — riding minutes past the usual halt. */
function fmtExtra(min: number): string {
  const m = Math.max(0, Math.round(min));
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  const r = m % 60;
  return r ? `${h}h ${r}m` : `${h}h`;
}

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

/** "the inn" -> "The inn" (a house's kind at the head of its lodging line). */
function capWord(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function tierIndex(tier: number, choices: readonly unknown[]): number {
  return Math.max(0, Math.min(choices.length - 1, Math.round(tier)));
}


/** "A", "A and B", "A, B and C". */
function andList(names: string[]): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/** What a tier buys, for the chip's hover. Only Generous changes a supper:
 *  travel_model.WELL_FED_SPARE_DAYS = 3 spare days, which N+2 leaves after
 *  every night's share — unless the packs cannot carry it (MODE_CARRY). */
function provisionHint(label: string, days: number, prev?: TravelPreview | null): string {
  if (label === 'Lean') return 'Just enough for the road — nothing to spare if it runs long';
  if (label === 'Standard') return 'A day in hand, in case the road runs long';
  const p = prev?.provisions;
  const size = prev?.party_size ?? 0;
  if (p && size > 0 && p.cap < days * size) {
    return 'Two days in hand — but the packs are full before the sacks are deep, so no richer suppers';
  }
  return 'Two days in hand: the sacks stay deep, and the party sups well each night (a little ease)';
}

export interface TripPlanOpenOptions {
  /** Preselect this destination (still changeable — the map stays live). */
  destinationId?: string;
  /** Label for the destination row (refined by the first preview). */
  destinationName?: string;
  /** The road home: pretick the party who rode out with you. */
  returnMode?: boolean;
  /** Edit route (2026-09-23): re-plan the road ahead of a party halted for
   *  the night — from tonight's halt, no muster, nothing new packed. */
  amend?: boolean;
  /** Tonight's halt, for the "from" line (amend only). */
  originName?: string;
}

export class RoutePlannerPanel {
  private readonly el: HTMLElement;
  private api: BackendAPI | null = null;
  private pushEvent: (text: string) => void = () => undefined;

  private options: TravelOptions | null = null;
  // The valet epic: your page pinned atop the companions, greyed while off duty.
  private pageCid: string | null = null;
  private pageUnavailable: string | null = null;
  private expandedNight: number | null = null;
  private previewTimer: number | null = null;
  private lastBodyKey = '';
  private busy = false;
  /** Edit route: the road the party is already on (the planner opens on it)
   *  and the amend body that means "nothing changed". Until the player
   *  changes the destination, the way, the road or a night, the preview is
   *  this road and there is nothing to take (look bench, 2026-09-23: opening
   *  the planner re-routed the journey from a camp's nearest road node, and
   *  "Take this road" with nothing changed silently took that other road). */
  private amendCurrent: TravelPreview | null = null;
  private amendBaseKey: string | null = null;
  /** Bumped by every preview shown; a slower answer for an older plan is dropped. */
  private previewSeq = 0;
  /** The household knights chosen to ride (cids from options.knights). Kept
   *  here, not in planSession: only this dock reads them, and they ride apart
   *  from the companion cap. Cleared on every open. */
  private knightPicks = new Set<string>();
  /** A knight taken off the roll since the dock opened: the server's reason,
   *  shown under the Knights row until the next pick or the next open. */
  private knightNote: string | null = null;
  /** Bumped by every open; a re-read of the roll for an older plan is dropped. */
  private openSeq = 0;
  private knightRefreshing = false;
  /** Chosen owned/hired mount item id (or stabled-here horse id when collecting inline). */
  private horseId: string | null = null;
  private collectStabled = false;

  // DOM
  private titleEl!: HTMLElement;
  private destEl!: HTMLElement;
  private viaEl!: HTMLElement;
  private modeRow!: HTMLElement;
  private mountLabel!: HTMLElement;
  private mountRow!: HTMLElement;
  private roadRow!: HTMLElement;
  private guardsRow!: HTMLElement;
  private compList!: HTMLElement;
  private compFind!: HTMLInputElement;
  private compQuery = '';
  private knightSec!: HTMLElement;
  private knightList!: HTMLElement;
  private knightHint!: HTMLElement;
  private provRow!: HTMLElement;
  private hushRow!: HTMLElement;
  private previewEl!: HTMLElement;
  private departBtn!: HTMLButtonElement;
  private dawnBtn!: HTMLButtonElement;
  private duskBtn!: HTMLButtonElement;
  private isVampire = false;
  private goldNote!: HTMLElement;

  constructor(parent: HTMLElement) {
    this.el = document.createElement('div');
    this.el.className = 'route-dock';
    this.el.style.display = 'none';
    // One scroll over one footer (2026-09-22 tidy): destination, a
    // label|control grid, the itinerary, then the companions as plain rows.
    // The itinerary used to be a flex child of this scroll box that shrank
    // to one clipped row, with the companions in a second little scroll box
    // above it; now nothing shrinks and the long list goes last. Everything
    // grows DOWNWARD — a night's chooser opens under the row you clicked, and
    // a changed road never moves the controls above it.
    this.el.innerHTML = `
      <span class="fo-corner fo-corner-l">${iconSvg('flourish')}</span>
      <span class="fo-corner fo-corner-r">${iconSvg('flourish')}</span>
      <div class="tp-head">
        <span class="tp-title">Plan a Journey</span>
        <div class="fo-div rd-head-div"><span class="fo-ico">${iconSvg('lozenge')}</span></div>
        <button class="tp-close" title="Abandon the plan">✕</button>
      </div>
      <div class="rd-body">
        <section class="rd-sec">
          <div class="tp-label">Destination</div>
          <div class="rd-dest-line">
            <div class="rd-dest"></div>
            <div class="rd-via"></div>
          </div>
        </section>
        <div class="rd-grid">
          <div class="tp-label" data-amend-hide>Mode</div>
          <div class="tp-mode-row tp-chips" data-amend-hide></div>
          <div class="tp-label tp-mount-label" data-amend-hide style="display:none">Mount</div>
          <div class="tp-mount-row" data-amend-hide style="display:none"></div>
          <div class="tp-label">Road</div>
          <div class="tp-road-row tp-chips"></div>
          <div class="tp-label tp-guards-label" data-amend-hide>Guards</div>
          <div class="tp-guards-row" data-amend-hide></div>
          <div class="tp-label" data-amend-hide>Provisions</div>
          <div class="tp-prov-row tp-chips" data-amend-hide></div>
          <div class="tp-label" data-amend-hide>Discretion</div>
          <div class="rd-hush-row" data-amend-hide></div>
        </div>
        <div class="tp-preview"></div>
        <section class="rd-sec rd-knight-sec" data-amend-hide>
          <div class="tp-label tp-knight-label">Knights</div>
          <small class="tp-note tp-knight-hint"></small>
          <div class="tp-knight-list" style="display: flex; flex-direction: column"></div>
        </section>
        <section class="rd-sec" data-amend-hide>
          <div class="tp-label tp-comp-label">Companions</div>
          <input type="search" class="fo-input tp-comp-find" placeholder="Find a companion…" aria-label="Find a companion" spellcheck="false" autocomplete="off" style="display:none;margin-bottom:6px;width:100%" />
          <div class="tp-comp-list"></div>
        </section>
      </div>
      <div class="tp-foot">
        <span class="tp-gold"></span>
        <div class="rd-go">
          <button class="tp-depart tp-depart-dawn" data-amend-hide disabled>At first light</button>
          <button class="tp-depart tp-depart-dusk" data-amend-hide disabled title="Wait until dusk and ride under cover of darkness">Set out at dusk</button>
          <button class="tp-depart tp-depart-now" disabled>Set out at once</button>
        </div>
      </div>`;
    parent.appendChild(this.el);

    this.titleEl = this.el.querySelector('.tp-title') as HTMLElement;
    this.destEl = this.el.querySelector('.rd-dest') as HTMLElement;
    this.viaEl = this.el.querySelector('.rd-via') as HTMLElement;
    this.modeRow = this.el.querySelector('.tp-mode-row') as HTMLElement;
    this.mountLabel = this.el.querySelector('.tp-mount-label') as HTMLElement;
    this.mountRow = this.el.querySelector('.tp-mount-row') as HTMLElement;
    this.roadRow = this.el.querySelector('.tp-road-row') as HTMLElement;
    this.guardsRow = this.el.querySelector('.tp-guards-row') as HTMLElement;
    this.compList = this.el.querySelector('.tp-comp-list') as HTMLElement;
    this.knightSec = this.el.querySelector('.rd-knight-sec') as HTMLElement;
    this.knightList = this.el.querySelector('.tp-knight-list') as HTMLElement;
    this.knightHint = this.el.querySelector('.tp-knight-hint') as HTMLElement;
    this.provRow = this.el.querySelector('.tp-prov-row') as HTMLElement;
    this.hushRow = this.el.querySelector('.rd-hush-row') as HTMLElement;
    this.previewEl = this.el.querySelector('.tp-preview') as HTMLElement;
    this.dawnBtn = this.el.querySelector('.tp-depart-dawn') as HTMLButtonElement;
    this.duskBtn = this.el.querySelector('.tp-depart-dusk') as HTMLButtonElement;
    this.departBtn = this.el.querySelector('.tp-depart-now') as HTMLButtonElement;
    this.goldNote = this.el.querySelector('.tp-gold') as HTMLElement;

    (this.el.querySelector('.tp-close') as HTMLElement).addEventListener('click', () => this.close());
    this.departBtn.addEventListener('click', () => void this.depart('asap'));
    this.dawnBtn.addEventListener('click', () => void this.depart('dawn'));
    this.duskBtn.addEventListener('click', () => void this.depart('dusk'));
    window.addEventListener('sovereign:needs', ((e: CustomEvent<{ thirst?: number | null }>) => {
      if (e.detail?.thirst !== undefined) this.isVampire = typeof e.detail.thirst === 'number';
    }) as EventListener);
    window.addEventListener('sovereign:presence', ((e: CustomEvent<{ player?: { is_vampire?: boolean } | null }>) => {
      if (e.detail?.player === null) this.isVampire = false;
      else if (typeof e.detail?.player?.is_vampire === 'boolean') this.isVampire = e.detail.player.is_vampire;
    }) as EventListener);
    window.addEventListener(
      'keydown',
      (e) => {
        // The sally port's card above the planner takes Escape first (its "no"); the planner stays open.
        if (e.key === 'Escape' && this.isOpen && !sallyAsking()) {
          e.stopImmediatePropagation();
          this.close();
        }
      },
      true,
    );

    // The dock renders whatever the session says — tiers set destinations
    // and vias from the map; this subscription keeps the ledger current.
    planSession.onChange(() => this.onSession());
  }

  connect(api: BackendAPI, pushEvent: (text: string) => void): void {
    this.api = api;
    this.pushEvent = pushEvent;
    // Anyone may hand the planner a destination (the War panel's "Ride to
    // the field" chip does) — the ORDINARY planner, pre-aimed, never a
    // teleport.
    window.addEventListener('sovereign:plan-journey', ((
      e: CustomEvent<{ destinationId?: string; destinationName?: string }>,
    ) => {
      this.open({
        destinationId: e.detail?.destinationId,
        destinationName: e.detail?.destinationName,
      });
    }) as EventListener);
    // Edit route (JourneyBar, at a night's halt): the same planner, amending
    // the live journey instead of mustering a new one.
    window.addEventListener('sovereign:amend-journey', ((
      e: CustomEvent<{ destinationId?: string; destinationName?: string; originName?: string }>,
    ) => {
      this.open({
        amend: true,
        destinationId: e.detail?.destinationId,
        destinationName: e.detail?.destinationName,
        originName: e.detail?.originName,
      });
    }) as EventListener);
  }

  get isOpen(): boolean {
    return this.el.style.display !== 'none';
  }

  /** Begin planning: the map becomes the picker, this dock the ledger. */
  open(opts?: TripPlanOpenOptions): void {
    if (!this.api) return;
    this.expandedNight = null;
    this.lastBodyKey = '';
    this.amendCurrent = null;
    this.amendBaseKey = null;
    // A fresh roll of knights each time: nobody rides from a plan abandoned.
    this.knightPicks.clear();
    this.knightNote = null;
    this.horseId = null;
    this.collectStabled = false;
    this.compQuery = '';
    if (this.compFind) this.compFind.value = '';
    this.openSeq++;
    const amend = opts?.amend === true;
    planSession.start({
      destination: opts?.destinationId
        ? { id: opts.destinationId, name: opts.destinationName ?? '…' }
        : undefined,
      returnMode: opts?.returnMode === true,
      amend,
      origin: amend ? { id: '', name: opts?.originName ?? "tonight's halt" } : undefined,
    });
    this.titleEl.textContent = amend ? 'Change the Road' : opts?.returnMode ? 'The Road Home' : 'Plan a Journey';
    // Amending rides the party that is already on the road: no mode, guards,
    // provisions, discretion or companions to choose, and no dawn muster.
    for (const el of this.el.querySelectorAll<HTMLElement>('[data-amend-hide]')) {
      el.style.display = amend ? 'none' : '';
    }
    this.mountLabel.style.display = this.mountRow.style.display = 'none';
    this.departBtn.textContent = this.departLabel();
    this.previewEl.innerHTML = '<div class="tp-hint">Loading the maps…</div>';
    void this.load();
    // The map is the picker: always (re)build the overworld so its tier
    // applies targeting mode (wisps stand down, right-click aims).
    void window.__sovereign?.goto('overworld', {});
  }

  close(): void {
    const wasAmend = planSession.state.amend;
    planSession.cancel(); // hides the dock via the subscription
    if (this.previewTimer !== null) window.clearTimeout(this.previewTimer);
    this.previewTimer = null;
    this.previewSeq++;
    // Edit route: the planner made the map a chart; hand it back to the live
    // journey (its road and dots) whether or not the road was changed —
    // framed on the party, not the whole-map survey (look bench, 2026-09-23).
    if (wasAmend) void window.__sovereign?.goto('overworld', { focusPlayer: true });
  }

  private departLabel(): string {
    return planSession.state.amend ? 'Take this road' : 'Set out at once';
  }

  private async load(): Promise<void> {
    if (!this.api) return;
    if (planSession.state.amend) {
      // The party is on the road: the seat's options (and its "already on
      // the road" refusal) do not apply — the journey's own are used. The
      // planner opens on the road already being ridden; nothing is re-routed
      // until the player changes something.
      this.options = null;
      try {
        const cur = await this.api.travelAmendCurrent();
        if (!planSession.state.active || !planSession.state.amend) return;
        // The chips read as the road was chosen: its road preference and its
        // "by way of" (each setter clears the nights, as a change would).
        planSession.setRoutePref(
          cur.route_pref === 'safest' || cur.route_pref === 'thrifty' ? cur.route_pref : 'fastest',
        );
        planSession.setVia(cur.via ? { id: cur.via, name: cur.amend?.via_name ?? cur.via } : null);
        this.amendCurrent = cur;
        this.amendBaseKey = JSON.stringify(this.amendBody());
      } catch (err) {
        const detail = (err as { detail?: { message?: string } }).detail;
        this.previewEl.innerHTML = `<div class="tp-error">${detail?.message ?? 'The road ahead is out of reach — is the backend awake?'}</div>`;
        this.departBtn.disabled = true;
        return;
      }
      this.onSession();
      return;
    }
    try {
      const options = await this.api.travelOptions();
      this.options = options;
      // Your page rides when bidden (valet epic): pin him atop the
      // companion list, and grey him out while he has leave or an errand.
      try {
        const ps = await this.api.pageState();
        this.pageCid = ps.page?.cid ?? null;
        this.pageUnavailable =
          ps.state === 'dismissed'
            ? 'has leave till the morrow'
            : ps.state === 'errand'
              ? 'is about an errand'
              : null;
      } catch {
        this.pageCid = null;
        this.pageUnavailable = null;
      }
      const mounts = options.mounts ?? [], stabledHere = options.stabled_here ?? [];
      this.collectStabled = false;
      this.horseId = mounts.length
        ? (options.horse_id && mounts.some((m) => m.item_id === options.horse_id)
          ? options.horse_id : (mounts.find((m) => m.primary)?.item_id ?? mounts[0]?.item_id ?? null))
        : (stabledHere.find((h) => !h.is_lame)?.item_id ?? stabledHere[0]?.item_id ?? null);
      const s = planSession.state;
      let mode = s.mode;
      const landModes = options.modes.filter(isPlannableMode);
      const blocked = !!this.horseBlocked();
      if (!landModes.includes(mode) || (mode === 'horse' && blocked)) {
        mode = landModes.find((m) => !(blocked && m === 'horse')) ?? 'foot';
      }
      if (mode !== s.mode) planSession.setMode(mode);
      if (s.returnMode) {
        // The party who rode out rides back — preticked, still yours to change.
        const lp = options.last_party;
        planSession.setParty(
          new Set(
            options.companions
              .filter((c) => lp?.companions.includes(c.id))
              .map((c) => c.id)
              .slice(0, options.caps.companions),
          ),
          Math.min(options.caps.guards, lp?.guards.length ?? 0),
        );
        // ...and the knights who rode out with him, if they still stand by.
        this.knightPicks = new Set(
          (options.knights ?? []).filter((k) => lp?.knights?.includes(k.cid)).map((k) => k.cid),
        );
      }
      this.onSession();
      // Nothing aimed yet means no road to trace: drop the "Loading the
      // maps…" line rather than leave it standing until the first pick.
      if (!planSession.state.destination) this.previewEl.replaceChildren();
      if (options.on_the_road) {
        this.previewEl.innerHTML =
          '<div class="tp-error">You are already on the road — arrive before planning anew.</div>';
        this.departBtn.disabled = true;
        // Under sail the same refusal speaks of the sea (the options carry no mode; the status does).
        const seq = this.openSeq;
        void this.api
          .travelStatus()
          .then((st) => {
            if (seq !== this.openSeq || !isVoyage(st.journey)) return;
            this.previewEl.innerHTML =
              '<div class="tp-error">You are at sea — come ashore before planning a road.</div>';
          })
          .catch(() => undefined);
      }
    } catch (err) {
      console.error('[route] options failed:', err);
      this.previewEl.innerHTML =
        '<div class="tp-error">The maps are out of reach — is the backend awake?</div>';
    }
  }

  // ------------------------------------------------------------------
  // Session-driven rendering
  // ------------------------------------------------------------------

  private onSession(): void {
    const s = planSession.state;
    this.el.style.display = s.active ? 'flex' : 'none';
    // The dock owns the right margin while it is up: the chronicle yields
    // (UIOverlay reads this class; its toasts count as unread meanwhile).
    document.body.classList.toggle('route-dock-open', s.active);
    if (!s.active) return;
    this.renderDestination();
    this.renderVia();
    this.renderRoads();
    if (!s.amend) {
      this.renderModes();
      this.renderMount();
      this.renderGuards();
      this.renderKnights();
      this.renderCompanions();
      this.renderProvisions();
    }
    this.renderGold();
    this.schedulePreview();
  }

  private renderDestination(): void {
    const s = planSession.state;
    this.destEl.replaceChildren();
    if (!s.destination) {
      const hint = document.createElement('div');
      hint.className = 'tp-hint';
      hint.textContent = 'Right-click a place on the map — a town, a castle, a single door.';
      this.destEl.appendChild(hint);
      return;
    }
    const row = document.createElement('div');
    row.className = 'rd-dest-row';
    const within = s.preview?.target?.within;
    row.innerHTML = `<b>${s.destination.name}</b>${within ? `<small> · in ${within}</small>` : ''}`;
    this.destEl.appendChild(row);
    if (s.amend) {
      // Edit route: the road starts where the party halts tonight.
      const halt = s.preview?.amend?.halt;
      const where = halt
        ? halt.type === 'camp'
          ? 'the camp beside the road'
          : (halt.name ?? s.origin?.name ?? '')
        : (s.origin?.name ?? '');
      const from = document.createElement('small');
      from.className = 'tp-note';
      from.textContent = `from tonight's halt — ${where}`;
      this.destEl.appendChild(from);
    }
  }

  private renderVia(): void {
    const s = planSession.state;
    this.viaEl.replaceChildren();
    const chip = document.createElement('button');
    if (s.via) {
      chip.className = 'tp-chip active';
      chip.textContent = `by way of ${s.via.name} ✕`;
      chip.title = 'Ride straight instead';
      chip.addEventListener('click', () => planSession.setVia(null));
    } else if (s.pickingVia) {
      chip.className = 'tp-chip active';
      chip.textContent = 'right-click a place to ride by way of…';
      chip.addEventListener('click', () => planSession.setPickingVia(false));
    } else {
      chip.className = 'tp-chip';
      chip.textContent = 'by way of…';
      chip.title = 'Bend the road through a place of your choosing';
      chip.addEventListener('click', () => planSession.setPickingVia(true));
    }
    this.viaEl.appendChild(chip);
  }

  private horseBlocked(): string {
    const opts = this.options;
    if (!opts) return '';
    if ((opts.mounts?.length ?? 0) > 0) return '';
    if (this.collectStabled && (opts.stabled_here ?? []).some((h) => (!this.horseId || h.item_id === this.horseId) && !h.is_lame)) return '';
    return opts.mount_blocked_reason || (Array.isArray(opts.mounts) ? 'No horse ready to ride.' : '');
  }

  private mountOptionText(h: HorseLook): string {
    const name = h.given_name || h.name || 'Riding horse';
    const breed = h.breed_label || (h.breed ? capWord(h.breed) : 'Rouncy');
    const spd = typeof h.speed_mult === 'number' && Number.isFinite(h.speed_mult) ? Math.round((h.speed_mult - 1) * 100) : 0;
    const meta = [breed, h.coat || '', spd > 0 ? `+${spd}%` : spd < 0 ? `${spd}%` : ''].filter(Boolean).join(', ');
    return meta ? `${name} — ${meta}` : name;
  }

  private renderModes(): void {
    const s = planSession.state;
    // The LAND modes only: a passage by sea is taken at a port's Docks, never planned here.
    const raw = (this.options?.modes ?? ['foot', 'horse']).filter(isPlannableMode);
    const blocked = this.horseBlocked();
    const modes: TravelMode[] = (blocked || (this.options?.stabled_here?.length ?? 0) > 0) && !raw.includes('horse')
      ? (raw.includes('foot') ? ['foot', 'horse', ...raw.filter((m) => m !== 'foot')] : [...raw, 'horse'])
      : raw;
    // (PLAN_SALLY) out by the sally port the server plans the trip on foot whatever is chosen: Foot shows lit, the rest shut
    const afoot = !!s.preview?.sally;
    this.modeRow.replaceChildren(
      ...modes.map((m) => {
        const horseGate = m === 'horse' && !!blocked;
        const chip = document.createElement('button');
        chip.className = 'tp-chip' + ((afoot ? m === 'foot' : m === s.mode) ? ' active' : '');
        chip.disabled = (afoot && m !== 'foot') || horseGate;
        chip.textContent = MODE_LABEL[m] ?? m;
        if (horseGate) chip.title = blocked;
        chip.addEventListener('click', () => {
          this.expandedNight = null;
          if (m === 'foot' && this.collectStabled) this.collectStabled = false;
          planSession.setMode(m);
        });
        return chip;
      }),
    );
  }

  private renderMount(): void {
    const s = planSession.state, opts = this.options;
    const mounts = opts?.mounts ?? [], stabledHere = opts?.stabled_here ?? [], blocked = this.horseBlocked();
    const show = (on: boolean) => { this.mountLabel.style.display = this.mountRow.style.display = on ? '' : 'none'; };
    const makeSelect = <T extends HorseLook>(list: T[], labelOf: (h: T) => string, aria: string, onPick: (id: string | null) => void) => {
      const sel = document.createElement('select');
      sel.className = 'tp-lodging-select tp-mount-select';
      sel.style.width = '100%';
      sel.setAttribute('aria-label', aria);
      for (const h of list) {
        const opt = document.createElement('option');
        opt.value = h.item_id ?? '';
        opt.textContent = labelOf(h);
        sel.appendChild(opt);
      }
      if (this.horseId) sel.value = this.horseId;
      sel.addEventListener('change', () => onPick(sel.value || null));
      return sel;
    };
    const appendSpareNote = (): void => {
      const spares = (s.preview?.spare_mounts_assigned ?? opts?.spare_mounts_assigned ?? [])
        .filter((x) => x?.horse_name && x?.rider_name);
      if (!spares.length || s.mode === 'foot') return;
      const note = document.createElement('small');
      note.className = 'tp-note tp-spare-mounts';
      note.style.display = 'block';
      note.textContent = `Spare mounts: ${spares.map((x) => `${x.horse_name} carries ${x.rider_name}`).join('; ')}`;
      this.mountRow.appendChild(note);
    };
    this.mountRow.replaceChildren();
    if (s.preview?.sally) { show(false); return; }

    if (mounts.length > 0) {
      if (s.mode === 'foot') { show(false); return; }
      if (!this.horseId || !mounts.some((m) => m.item_id === this.horseId)) {
        this.horseId = mounts.find((m) => m.primary)?.item_id ?? mounts[0]?.item_id ?? null;
      }
      show(true);
      this.mountRow.appendChild(makeSelect(mounts, (m) => this.mountOptionText(m), 'Choose mount', (id) => {
        this.horseId = id;
        this.schedulePreview();
      }));
      appendSpareNote();
      return;
    }

    if (stabledHere.length > 0) {
      show(true);
      if (!this.horseId || !stabledHere.some((h) => h.item_id === this.horseId)) {
        this.horseId = stabledHere.find((h) => !h.is_lame)?.item_id ?? stabledHere[0]?.item_id ?? null;
      }
      const chosen = stabledHere.find((h) => h.item_id === this.horseId) ?? stabledHere[0];
      const cost = Math.max(0, Math.round(chosen.collect_cost_d ?? 0));
      const canAfford = (opts?.gold ?? 0) >= cost, isLame = !!chosen.is_lame, canCollect = canAfford && !isLame;
      if (!canCollect && this.collectStabled) this.collectStabled = false;
      if (stabledHere.length > 1) {
        const sel = makeSelect(
          stabledHere,
          (h) => `${this.mountOptionText(h)} (${Math.max(0, Math.round(h.collect_cost_d ?? 0))}d${h.is_lame ? ', lame' : ''})`,
          'Choose stabled horse',
          (id) => {
            this.horseId = id;
            const next = stabledHere.find((h) => h.item_id === id);
            if (this.collectStabled && (next?.is_lame || (opts?.gold ?? 0) < Math.max(0, Math.round(next?.collect_cost_d ?? 0)))) {
              this.collectStabled = false;
              if (planSession.state.mode === 'horse') { planSession.setMode('foot'); return; }
            }
            this.renderModes(); this.renderMount(); this.schedulePreview();
          },
        );
        sel.style.marginBottom = '4px';
        this.mountRow.appendChild(sel);
      }
      const label = document.createElement('label');
      label.className = 'sp-check tp-collect-mount';
      label.style.cssText = 'display:flex;align-items:center;gap:6px;font:12.5px/1.3 var(--fo-sans);color:var(--fo-ink);cursor:pointer';
      label.title = this.mountOptionText(chosen);
      const cb = document.createElement('input');
      cb.type = 'checkbox'; cb.checked = this.collectStabled; cb.disabled = !canCollect;
      cb.style.cssText = 'margin:0;accent-color:var(--fo-gold)';
      const text = document.createElement('span');
      const suffix = isLame ? ' — lame' : !canAfford ? ' — short of coin' : '';
      text.textContent = `Collect ${chosen.given_name || chosen.name || 'horse'} (${cost}d) & ride${suffix}`;
      cb.addEventListener('change', () => {
        this.collectStabled = cb.checked && canCollect;
        this.horseId = chosen.item_id ?? null;
        const want = this.collectStabled ? 'horse' : planSession.state.mode === 'horse' ? 'foot' : planSession.state.mode;
        if (want !== planSession.state.mode) planSession.setMode(want);
        else { this.renderModes(); this.renderMount(); this.schedulePreview(); }
      });
      label.append(cb, text);
      this.mountRow.appendChild(label);
      if (!this.collectStabled && opts?.mount_blocked_reason) {
        const hint = document.createElement('small');
        hint.className = 'tp-note'; hint.style.display = 'block'; hint.textContent = opts.mount_blocked_reason;
        this.mountRow.appendChild(hint);
      } else if (this.collectStabled) {
        appendSpareNote();
      }
      return;
    }

    if (blocked) {
      show(true);
      const hint = document.createElement('small');
      hint.className = 'tp-note tp-mount-blocked'; hint.textContent = blocked;
      this.mountRow.appendChild(hint);
      return;
    }
    show(false);
  }

  /** Fastest roads, bend around bandit country (county banditry), or ride
   *  around the toll houses (Spare the purse). */
  private renderRoads(): void {
    const s = planSession.state;
    const prefs: [TravelRoutePref, string, string][] = [
      ['fastest', 'Fastest', 'The quickest roads, whatever passes through'],
      ['safest', 'Safer', 'Bend around lawless counties — hours for quieter roads'],
      ['thrifty', 'Spare the purse', 'Ride around the toll houses — a longer road for a lighter toll'],
    ];
    this.roadRow.replaceChildren(
      ...prefs.map(([id, label, title]) => {
        const chip = document.createElement('button');
        chip.className = 'tp-chip' + (id === s.routePref ? ' active' : '');
        chip.textContent = label;
        chip.title = title;
        chip.addEventListener('click', () => {
          this.expandedNight = null;
          planSession.setRoutePref(id);
        });
        return chip;
      }),
    );
  }

  private renderGuards(): void {
    const s = planSession.state;
    const cap = this.options?.caps.guards ?? 0;
    this.guardsRow.innerHTML = '';
    const minus = document.createElement('button');
    minus.className = 'tp-step';
    minus.textContent = '−';
    const count = document.createElement('span');
    count.className = 'tp-count';
    count.textContent = `${s.guards}`;
    const plus = document.createElement('button');
    plus.className = 'tp-step';
    plus.textContent = '+';
    const note = document.createElement('small');
    note.className = 'tp-note';
    note.textContent = this.options?.at_seat
      ? `up to ${cap} — half the garrison keeps the walls`
      : this.options?.last_party
        ? `your escort — up to ${cap}`
        : 'muster guards from your own castle';
    minus.addEventListener('click', () =>
      planSession.setParty(s.companions, Math.max(0, planSession.state.guards - 1)),
    );
    plus.addEventListener('click', () =>
      planSession.setParty(s.companions, Math.min(cap, planSession.state.guards + 1)),
    );
    this.guardsRow.append(minus, count, plus, note);
  }

  /** The seat's household knights free to ride (travel_api._seat_knights; on
   *  the road home, the knights who rode out). A row of their own: they ride
   *  apart from the companion cap. A knight on another duty, or away at war,
   *  is left out by the server and so is not listed; with none free, the row
   *  is not shown at all. */
  private knightOptions(): TravelKnightOption[] {
    return this.options?.knights ?? [];
  }

  private renderKnights(): void {
    const knights = sortByLabel(this.knightOptions(), (k) => k.name);
    // Picks the roll no longer lists (a fresh read dropped him) never ride.
    const listed = new Set(knights.map((k) => k.cid));
    for (const c of [...this.knightPicks]) if (!listed.has(c)) this.knightPicks.delete(c);
    this.knightSec.style.display = knights.length || this.knightNote ? '' : 'none';
    const label = this.el.querySelector('.tp-knight-label') as HTMLElement;
    label.textContent = knights.length ? `Knights (${this.knightPicks.size}/${knights.length})` : 'Knights';
    this.knightHint.replaceChildren();
    if (this.knightNote) {
      const bad = document.createElement('span');
      bad.className = 'tp-error';
      bad.textContent = this.knightNote;
      this.knightHint.append(bad, document.createElement('br'));
    }
    if (knights.length) {
      const cap = this.options?.caps.companions ?? 0;
      this.knightHint.append(
        this.options?.at_seat
          ? `Free in the hall — they ride apart and do not count against your ${cap > 0 ? `${cap} ` : ''}companions.`
          : 'The knights who rode out with you — they do not count against your companions.',
      );
    }
    this.knightList.replaceChildren(
      ...knights.map((k) => {
        const row = document.createElement('button');
        const picked = this.knightPicks.has(k.cid);
        row.className = 'tp-comp' + (picked ? ' active' : '');
        row.setAttribute('role', 'checkbox');
        row.setAttribute('aria-checked', String(picked));
        const box = document.createElement('span');
        box.className = 'tp-check';
        const name = document.createElement('span');
        name.className = 'tp-comp-name';
        name.textContent = k.name;
        const tag = document.createElement('small');
        tag.className = 'tp-comp-role' + (k.kin ? ' kin' : '');
        tag.textContent = k.band_label ?? (this.options?.at_seat ? k.role : 'rode out with you');
        row.append(box, name, tag);
        row.title = `${k.name} — ${k.role || 'Household Knight'}`;
        row.addEventListener('click', () => {
          if (this.knightPicks.has(k.cid)) this.knightPicks.delete(k.cid);
          else this.knightPicks.add(k.cid);
          this.knightNote = null;
          this.renderKnights();
          this.schedulePreview();
        });
        return row;
      }),
    );
  }

  /** Re-read the roll after the server refused a knight (he went on another
   *  duty, or to the wars, since the dock opened): drop whoever it no longer
   *  lists, and say so beside the row with the server's own words. A dock
   *  closed or reopened meanwhile ignores the answer. */
  private async refreshKnights(reason: string | null): Promise<void> {
    if (!this.api || this.knightRefreshing || !this.knightPicks.size) return;
    const mine = this.openSeq;
    this.knightRefreshing = true;
    try {
      const fresh = await this.api.travelOptions();
      if (mine !== this.openSeq || !planSession.state.active || planSession.state.amend) return;
      const before = this.knightOptions();
      const free = new Set((fresh.knights ?? []).map((k) => k.cid));
      const gone = [...this.knightPicks].filter((c) => !free.has(c));
      if (!gone.length) return; // the refusal was not his: leave the dock as it stands
      this.options = fresh;
      const names = gone.map((c) => before.find((k) => k.cid === c)?.name ?? 'A knight');
      this.knightNote =
        `${reason ? `${reason} ` : ''}${andList(names)} ${gone.length === 1 ? 'is' : 'are'} no longer free to ride.`;
      this.onSession(); // re-renders, drops the gone picks, re-previews the smaller party
    } catch (err) {
      console.warn('[route] knights re-read failed:', err);
    } finally {
      this.knightRefreshing = false;
    }
  }

  private renderCompanions(): void {
    const s = planSession.state;
    const cap = this.options?.caps.companions ?? 0;
    const label = this.el.querySelector('.tp-comp-label') as HTMLElement;
    label.textContent = `Companions (${s.companions.size}/${cap})`;
    const raw = [...(this.options?.companions ?? [])];
    const pageRow = this.pageCid ? raw.find((c) => c.id === this.pageCid) : undefined;
    const rest = sortByLabel(raw.filter((c) => c.id !== this.pageCid), (c) => c.name);
    const ordered = pageRow ? [pageRow, ...rest] : rest;
    if (!this.compFind) {
      this.compFind = this.el.querySelector('.tp-comp-find') as HTMLInputElement;
      this.compFind.addEventListener('input', () => {
        this.compQuery = this.compFind.value;
        this.renderCompanions();
      });
      this.compFind.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
    }
    this.compFind.style.display = ordered.length > 10 ? '' : 'none';
    const list = ordered.length > 10 && this.compQuery.trim()
      ? ordered.filter((c) => queryMatches(`${c.name} ${c.role}`.toLowerCase(), this.compQuery))
      : ordered;
    this.compList.replaceChildren(
      ...list.map((c) => {
        const row = document.createElement('button');
        const picked = s.companions.has(c.id);
        const isPage = c.id === this.pageCid;
        const offDuty = isPage ? this.pageUnavailable : null;
        row.className = 'tp-comp' + (picked ? ' active' : '');
        row.setAttribute('role', 'checkbox');
        row.setAttribute('aria-checked', String(picked));
        // A drawn box (theme.css .tp-check), the name, and who they are to
        // you set right beside it — not a faint tag at the far margin.
        const box = document.createElement('span');
        box.className = 'tp-check';
        const name = document.createElement('span');
        name.className = 'tp-comp-name';
        name.textContent = c.name;
        const tag = document.createElement('small');
        tag.className = 'tp-comp-role' + (offDuty ? ' off' : isPage ? ' page' : c.kin ? ' kin' : '');
        tag.textContent = offDuty ?? (isPage ? 'your page' : c.kin ? (c.role || 'Kin') : c.role);
        row.append(box, name, tag);
        row.title = c.name;
        if (offDuty) {
          row.disabled = true;
          return row;
        }
        row.addEventListener('click', () => {
          const next = new Set(planSession.state.companions);
          if (picked) next.delete(c.id);
          else if (next.size < cap) next.add(c.id);
          planSession.setParty(next, planSession.state.guards);
        });
        return row;
      }),
    );
  }

  private renderProvisions(): void {
    const s = planSession.state;
    const choices = provisionChoices(s.preview);
    const tier = tierIndex(s.provisionTier, choices);
    // The days follow the TIER as the road's length moves under it.
    if (choices[tier] && choices[tier].days !== s.provisionDays) {
      planSession.setProvisionDays(choices[tier].days);
      return;
    }
    this.provRow.replaceChildren(
      ...choices.map((p, i) => {
        const chip = document.createElement('button');
        chip.className = 'tp-chip' + (i === tier ? ' active' : '');
        // Two lines, so three tiers sit abreast in the grid's control column.
        const name = document.createElement('span');
        name.textContent = p.label;
        const days = document.createElement('small');
        days.textContent = `${p.days} day${p.days === 1 ? '' : 's'}`;
        chip.append(name, days);
        chip.title = provisionHint(p.label, p.days, s.preview);
        chip.addEventListener('click', () => planSession.setProvisionTier(i, p.days));
        return chip;
      }),
    );
    // Discretion has its own grid row beside provisions: a public trip is
    // keep talk from the moment the household starts packing; under wraps,
    // only the riders know a road is planned at all.
    const hush = document.createElement('button');
    hush.className = 'tp-chip' + (s.secret ? ' active' : '');
    hush.textContent = s.secret ? '🤫 Under wraps' : 'Keep it under wraps';
    hush.title = 'Only those riding will know of the journey';
    hush.addEventListener('click', () => planSession.setSecret(!s.secret));
    this.hushRow.replaceChildren(hush);
  }

  private renderGold(): void {
    if (planSession.state.amend) {
      this.goldNote.textContent = 'No new muster — the party, its guards and its stores ride on';
      return;
    }
    const gold = this.options?.gold ?? 0;
    const cost = planSession.state.preview?.provisions?.cost_gold ?? 0;
    this.goldNote.textContent =
      cost > 0 ? `${fmtLSD(cost)} from a purse of ${fmtLSD(gold)}` : `Purse: ${fmtLSD(gold)}`;
  }

  // ------------------------------------------------------------------
  // Preview
  // ------------------------------------------------------------------

  private body(): TravelPlanBody {
    const s = planSession.state;
    return {
      target_id: s.destination?.id ?? '',
      mode: s.mode,
      route_pref: s.routePref,
      companions: [...s.companions],
      // Only knights the roll still lists (sorted: one plan, one key); one
      // already bidden as a companion rides as that (the server's own rule).
      knights: this.knightOptions()
        .map((k) => k.cid)
        .filter((c) => this.knightPicks.has(c) && !s.companions.has(c))
        .sort(),
      guards: s.guards,
      provision_days: s.provisionDays,
      // a halt id, each inn night's lodging riding in it ("<id>#<lodging>")
      stops: stopTokens(s.stopChoices, s.lodgingChoices),
      via: s.via?.id ?? null,
      ...(s.mode !== 'foot' && this.horseId ? {
        horse_id: this.horseId,
        ...(this.collectStabled && (this.options?.stabled_here?.length ?? 0) > 0 ? { collect_stabled: true } : {}),
      } : {}),
    };
  }

  /** Edit route: only the road is chosen — the rest is the live journey's. */
  private amendBody(): TravelAmendBody {
    const s = planSession.state;
    return {
      target_id: s.destination?.id ?? '',
      route_pref: s.routePref,
      stops: stopTokens(s.stopChoices, s.lodgingChoices),
      via: s.via?.id ?? null,
    };
  }

  /** Re-preview only when the PLAN changed — a preview landing (setPreview)
   *  re-fires the subscription and must not chase its own tail. */
  private schedulePreview(): void {
    const s = planSession.state;
    if (!s.destination || (!s.amend && this.options?.on_the_road)) return;
    // Edit route: nothing is traced before the journey's own road is in.
    if (s.amend && this.amendBaseKey === null) return;
    const key = JSON.stringify(s.amend ? this.amendBody() : this.body());
    if (key === this.lastBodyKey) return;
    this.lastBodyKey = key;
    if (this.previewTimer !== null) window.clearTimeout(this.previewTimer);
    this.previewTimer = null;
    if (s.amend && key === this.amendBaseKey) {
      // Nothing changed (or changed back): the road already being ridden.
      this.showCurrentRoad();
      return;
    }
    this.previewTimer = window.setTimeout(() => void this.fetchPreview(), 300);
  }

  /** Edit route, unchanged: the journey's own road is the preview, and
   *  there is nothing to take. */
  private showCurrentRoad(): void {
    const cur = this.amendCurrent;
    if (!cur) return;
    this.previewSeq++;
    this.previewEl.classList.remove('tp-tracing');
    planSession.setPreview(cur); // the route layer draws the road ahead
    this.renderPreview(cur);
    this.renderDestination();
    this.renderGold();
  }

  private async fetchPreview(): Promise<void> {
    if (!this.api || !planSession.state.destination) return;
    const my = ++this.previewSeq;
    // A standing itinerary stays up, dimmed, while the road is retraced:
    // blanking it to one line collapsed the card and yanked the companion
    // rows beneath it up under the cursor at every tick of a box.
    if (this.previewEl.querySelector('.tp-legs')) this.previewEl.classList.add('tp-tracing');
    else this.previewEl.innerHTML = '<div class="tp-hint">Tracing the roads…</div>';
    this.departBtn.disabled = true;
    try {
      const prev = planSession.state.amend
        ? await this.api.travelAmendPreview(this.amendBody())
        : await this.api.travelPreview(this.body());
      if (my !== this.previewSeq) return; // a newer road is already shown
      // A preview may name the target better than a map slot did.
      const s = planSession.state;
      if (prev.target?.name && s.destination && s.destination.name !== prev.target.name) {
        s.destination.name = prev.target.name;
      }
      planSession.setPreview(prev); // the route layer draws from this
      this.renderPreview(prev);
      this.renderDestination();
      this.renderGold();
      // The server refused a knight (gone to another duty or to the wars
      // since the dock opened): re-read the roll so he comes off the list.
      const knightErr = (prev.errors ?? []).find((e) => /knight/i.test(e));
      if (!planSession.state.amend && knightErr && this.knightPicks.size) void this.refreshKnights(knightErr);
    } catch (err) {
      if (my !== this.previewSeq) return;
      const detail = (err as { detail?: { message?: string } }).detail;
      this.previewEl.innerHTML = `<div class="tp-error">${detail?.message ?? 'No road reaches that place.'}</div>`;
      planSession.setPreview(null);
    } finally {
      if (my === this.previewSeq) this.previewEl.classList.remove('tp-tracing');
    }
  }

  /** (PLAN_SALLY S3b) Out of besieged walls: the server's band line (never a number) and the trip set afoot. */
  private sallyLines(prev: TravelPreview): string[] {
    const s = prev.sally;
    if (!s) return [];
    return [
      `<div class="tp-warn tp-sally"><b>By the sally port${s.fort_name ? ` of ${esc(s.fort_name)}` : ''}.</b> ${esc(s.line)}</div>`,
      '<div class="tp-hint">The trip goes on foot: no horse or cart passes the postern.</div>',
    ];
  }

  private renderPreview(prev: TravelPreview): void {
    if (prev.trivial) {
      // Too near for a muster — offer the plain walk instead of a dead end.
      this.previewEl.innerHTML = this.sallyLines(prev).join('')
        + `<div class="tp-hint">${prev.message ?? 'Too near to plan — simply travel there.'}</div>`;
      const go = document.createElement('button');
      go.className = 'tp-depart';
      go.textContent = 'Simply travel there';
      go.addEventListener('click', () => void this.travelSimply());
      this.previewEl.appendChild(go);
      this.departBtn.disabled = true;
      this.dawnBtn.disabled = true;
      this.duskBtn.disabled = true;
      return;
    }
    const parts: string[] = [];
    // Edit route, nothing changed yet: this is the road being ridden.
    const current = prev.amend?.current === true;
    if (prev.eta) {
      const days = prev.eta.days;
      parts.push(
        `<div class="tp-eta"><b>${days} day${days === 1 ? '' : 's'} of road</b><span>arriving ${prev.eta.arrive_date} · ${prev.eta.arrive_time}</span></div>`,
      );
    }
    parts.push(...this.sallyLines(prev));
    if (current) {
      parts.push(
        '<div class="tp-hint">The road you ride now — change the destination, the way, the road or a night’s halt to lay a new one.</div>',
      );
    }
    if (!prev.amend) parts.push(this.partyLine(!!prev.sally));
    parts.push('<div class="tp-legs"></div>');
    for (const b of prev.borders ?? []) {
      const tone = b.stance === 'open' ? 'tp-hint' : b.stance === 'wary' ? 'tp-warn' : 'tp-error';
      parts.push(`<div class="${tone}">🛡 Border into ${b.to_name ?? 'a foreign realm'} — ${b.stance}</div>`);
    }
    parts.push(...this.tollLines(prev));
    parts.push(...this.tripCostLines(prev));
    // One provisions line (look bench, 2026-09-23: it printed twice): when
    // the sacks run short the server's ⚠ warning below says so, numbers and
    // all, so the plain line is only for a road they cover.
    const p = prev.provisions;
    if (p && p.packed >= p.needed) {
      parts.push(
        prev.amend
          ? // Edit route: nothing is packed — the sacks already riding are
            // weighed against the road (tonight's supper counted in).
            `<div class="tp-hint tp-prov-note">Provisions: ${p.packed} person-days in hand of ${p.needed} needed</div>`
          : // cost_gold is pence (the footer's fmtLSD reads the same field).
            `<div class="tp-hint tp-prov-note">Provisions: ${p.packed} person-days packed of ${p.needed} needed${p.cost_gold > 0 ? ` · ${fmtLSD(p.cost_gold)}` : ' · from the larder'}</div>`,
      );
    }
    if (this.isVampire) {
      parts.push(
        '<div class="tp-warn">⚠ Open-road travel by day risks direct sunlight (sunburn &amp; sun-sickness) — set out at dusk to ride under cover of night.</div>',
      );
    }
    for (const w of prev.warnings ?? []) parts.push(`<div class="tp-warn">⚠ ${w}</div>`);
    for (const e of prev.errors ?? []) parts.push(`<div class="tp-error">✕ ${e}</div>`);
    this.previewEl.innerHTML = parts.join('');
    // Edit route numbers the days as the journey does: tonight is day N
    // (the journey bar's "day N of M"), so the road ahead starts at N + 1.
    const dayBase = prev.amend ? (prev.amend.day ?? 0) : 0;
    this.renderLegs(this.previewEl.querySelector('.tp-legs') as HTMLElement, prev.legs ?? [], dayBase);
    this.departBtn.disabled = !prev.ok || this.busy || current;
    this.departBtn.title = current ? 'Nothing to take yet — this is the road you ride' : '';
    this.dawnBtn.disabled = !prev.ok || this.busy;
    this.duskBtn.disabled = !prev.ok || this.busy;
  }

  /** Who rides, on one line of the plan: the companions bidden, the knights
   *  (apart from them), the guards. Names as the dock lists them. `afoot`: the sally port has set the trip on foot
   *  (sallyLines), so nobody rides. */
  private partyLine(afoot = false): string {
    const s = planSession.state;
    const comps = (this.options?.companions ?? []).filter((c) => s.companions.has(c.id)).map((c) => esc(c.name));
    const riding = new Set(this.body().knights ?? []);
    const knights = this.knightOptions().filter((k) => riding.has(k.cid)).map((k) => esc(k.name));
    const bits: string[] = [];
    if (comps.length) bits.push(andList(comps));
    if (knights.length) bits.push(`${andList(knights)} <small>(${knights.length === 1 ? 'knight' : 'knights'})</small>`);
    if (s.guards > 0) bits.push(`${s.guards} guard${s.guards === 1 ? '' : 's'}`);
    return bits.length
      ? `<div class="tp-hint tp-party">${afoot ? 'Walking' : 'Riding'} with you: ${bits.join(' · ')}</div>`
      : `<div class="tp-hint tp-party">${afoot ? 'You go alone, on foot.' : 'You ride alone.'}</div>`;
  }

  /** The road's coin on one line: the inn nights' beds and suppers and the
   *  tolls, against what the packing leaves in the purse. The warning when it
   *  falls short is the server's own (it rides in `warnings`), so the line only
   *  takes the warning's colour. */
  private tripCostLines(prev: TravelPreview): string[] {
    const c = prev.trip_cost;
    if (!c || c.beds + c.suppers + c.tolls <= 0) return [];
    const bits: string[] = [];
    if (c.beds > 0) bits.push(`beds ${fmtLSD(c.beds)}`);
    if (c.suppers > 0) bits.push(`suppers ${fmtLSD(c.suppers)}`);
    if (c.tolls > 0) bits.push(`tolls ${fmtLSD(c.tolls)}`);
    const tone = c.short_by > 0 ? 'tp-warn' : 'tp-hint';
    return [
      `<div class="${tone} tp-tripcost">🪙 On the road: ${bits.join(' · ')} — ${fmtLSD(c.total)} from a purse of ${fmtLSD(Math.max(0, c.purse))}</div>`,
    ];
  }

  /** The toll bars on the road (db/tolls.py), one line each beside the
   *  borders, and what they come to: a pass gate, a bridge, a King's Road
   *  march. Everyone pays, save in his own lands: those toll houses wave
   *  him through. */
  private tollLines(prev: TravelPreview): string[] {
    const tolls = prev.tolls ?? [];
    if (!tolls.length) return [];
    const heads = Math.max(1, prev.party_size ?? 1);
    const lines: string[] = [];
    let total = 0;
    for (const t of tolls) {
      // "Oakford Bridge Toll House" reads "Oakford Bridge" in the ledger.
      const name = esc(t.name.replace(/ Toll House$/, ''));
      if (t.own) {
        lines.push(`<div class="tp-hint tp-toll">🪙 Toll — ${name}, your own, no toll</div>`);
      } else {
        const cost = t.per_head * heads;
        total += cost;
        lines.push(
          `<div class="tp-hint tp-toll">🪙 Toll — ${name}, ${fmtLSD(t.per_head)} × ${heads} = ${fmtLSD(cost)}</div>`,
        );
      }
    }
    if (total > 0) {
      lines.push(`<div class="tp-hint tp-toll tp-toll-total">Tolls on this road: ${fmtLSD(total)}</div>`);
    }
    return lines;
  }

  /** Day rows; nights with a real choice open a chooser AND can put their
   *  alternatives on the map ("Swap on map" — the route layer shows them). */
  private renderLegs(host: HTMLElement, legs: TravelLeg[], dayBase = 0): void {
    const legRows = (l: TravelLeg, i: number): HTMLElement[] => {
      // One day per row: "Day N" in the margin, the night's halt on the
      // first line, the day's riding under it (theme.css .tp-leg grid).
      const row = document.createElement('div');
      row.className = 'tp-leg';
      const day = document.createElement('span');
      day.className = 'tp-leg-day';
      day.textContent = `Day ${l.leg + dayBase}`;
      row.appendChild(day);
      // County road-law along the day's riding: warn where it's lawless.
      // The 40/60 cutpoints are display-only bands over the server's 0-100
      // banditry scale (travel_events.py consumes it continuously, ~b/40
      // weight) — retune these if worldgen's banditry assignment changes.
      // TODO(banditry-fog-of-war): server will null this out for counties
      // the lord has no knowledge of — render those as unknown roads
      // ("roads unknown to you"), not as safe.
      // 2026-09-17 playtest: null banditry means unknown county territory;
      // warn as unknown rather than silently reading as safe.
      // Scarcity v2.11: the number comes only from a marshal of high martial; otherwise the band.
      const band = (l as { banditry_band?: string | null }).banditry_band ?? null;
      const b = l.banditry ?? (band === 'overrun' ? 75 : band === 'lawless' ? 60 : band === 'uneasy' ? 40 : band === 'quiet' ? 0 : null);
      const danger =
        b == null
          ? 'roads unknown to you'
          : b >= 60
            ? 'lawless roads'
            : b >= 40
              ? 'unquiet roads'
              : '';
      const road = document.createElement('span');
      road.className = 'tp-leg-road';
      road.textContent = `${Math.round(l.minutes / 60)}h on ${ROAD_LABEL[l.road] ?? l.road}`;
      if (danger) {
        const d = document.createElement('span');
        d.className = 'tp-leg-danger' + (b == null ? ' unknown' : b >= 60 ? ' lawless' : ' unquiet');
        d.innerHTML = ` · ${b != null && b >= 40 ? `<span class="fo-ico tp-stop-ico">${iconSvg('swords')}</span>` : ''}`;
        d.append(danger);
        road.appendChild(d);
      }
      // Ride hard: this day pushes on past its usual halt (travel_model) —
      // a line of its own under the riding, so neither note breaks.
      if (l.hard) {
        const h = document.createElement('span');
        h.className = 'tp-leg-hard';
        h.textContent = `Ride hard · +${fmtExtra(l.hard_min ?? 0)} past the usual halt`;
        h.title = 'Saddle-sore tonight and wearier tomorrow — the whole party feels it';
        road.appendChild(h);
      }
      // (The riding line goes in LAST, after the halt: the grid draws it
      // under the halt, and innerText then reads in the order you see.)

      // An arrival keeps a chooser only when a hard ride reached the gate
      // (its night's halts stay listed, so the day can be taken back).
      const alts = l.alternatives ?? [];
      const canChoose = alts.length >= 2;
      if (!canChoose) {
        const stopEl = document.createElement('span');
        stopEl.className = 'tp-leg-stop';
        stopFace(stopEl, l.stop);
        row.append(stopEl, road);
        return [row];
      }

      const pickBtn = document.createElement('button');
      pickBtn.className = 'tp-stop-pick tp-leg-stop' + (this.expandedNight === i ? ' open' : '');
      stopFace(pickBtn, l.stop, ' ▾');
      pickBtn.title = 'Choose where to halt for this night';
      pickBtn.addEventListener('click', () => {
        this.expandedNight = this.expandedNight === i ? null : i;
        const prev = planSession.state.preview;
        if (prev) this.renderPreview(prev);
      });
      row.appendChild(pickBtn);

      const mapBtn = document.createElement('button');
      const onMap = planSession.state.swapNight === i;
      mapBtn.className = 'tp-stop-pick tp-leg-map' + (onMap ? ' open' : '');
      mapBtn.innerHTML = `<span class="fo-ico">${iconSvg('map')}</span>`;
      mapBtn.setAttribute('aria-label', 'Show this night’s choices on the map');
      mapBtn.title = 'Show this night’s choices on the map';
      mapBtn.addEventListener('click', () => planSession.setSwapNight(onMap ? null : i));
      row.append(mapBtn, road);
      if (this.expandedNight !== i) return [row];

      const dayStart = legs.slice(0, i).reduce((s, x) => s + x.minutes, 0);
      const chooser = document.createElement('div');
      chooser.className = 'tp-alts';
      const altButton = (a: (typeof alts)[number]): HTMLButtonElement => {
        const b = document.createElement('button');
        b.className = 'tp-alt' + (a.hard ? ' hard' : '') + (a.id === l.choice ? ' active' : '');
        const ride = Math.max(0, a.minute - dayStart) / 60;
        const detour = a.detour_min > 0 ? ` · ${a.detour_min}m off the road` : '';
        const past = a.hard ? ` · +${fmtExtra(a.extra_min ?? 0)} past the halt` : '';
        const label = a.type === 'arrive' ? `On to ${a.name} tonight` : a.name;
        b.innerHTML = `<span>${label}</span><small>${ride.toFixed(1)}h ride${past}${detour}</small>`;
        b.addEventListener('click', () => {
          this.expandedNight = null;
          planSession.setStopChoice(i, a.id);
        });
        return b;
      };
      const hardAlts = alts.filter((a) => a.hard);
      for (const a of alts) if (!a.hard) chooser.appendChild(altButton(a));
      if (hardAlts.length) {
        // Ride hard: the halts just out of the day's reach, set apart and
        // priced — the day's toll is paid once, at the halt (player_needs).
        const head = document.createElement('div');
        head.className = 'tp-alts-hard';
        head.innerHTML =
          '<b>Ride hard</b><span> — push on past the usual halt</span>' +
          '<small>⚠ Saddle-sore tonight and wearier tomorrow — the whole party feels it</small>';
        chooser.appendChild(head);
        for (const a of hardAlts) chooser.appendChild(altButton(a));
      }
      return [row, chooser];
    };
    // A night under a roof also carries its LODGING: the house, and how the
    // party beds down in it, priced for this party (backend db/lodging.py).
    host.replaceChildren(
      ...legs.flatMap((l, i) => {
        const rows = legRows(l, i);
        const lodging = this.lodgingBlock(l, i);
        if (lodging) rows.splice(1, 0, lodging);
        return rows;
      }),
    );
  }

  /** One inn night's lodging: the sign and grade, a select of the four
   *  lodgings with the party's price (greyed when the house cannot give it),
   *  the rooms free, and the supper. Edit route pins the road's halts before
   *  the first change, so re-laying the nights keeps the inns already chosen. */
  private lodgingBlock(l: TravelLeg, i: number): HTMLElement | null {
    const lg = l.lodging;
    if (!lg) return null;
    const box = document.createElement('div');
    box.className = 'tp-lodging';
    const house = document.createElement('div');
    house.className = 'tp-lodging-house';
    // A TOWN'S INN BY ITS KIND UNTIL ITS SIGN IS READ (Q6): its painted name only where he knows
    // the whole town (his own realm, townKnownWhole); a roadside inn keeps the map's name for it.
    const inTown = l.stop.type === 'settlement';
    const called = inTown ? capWord(innKindWord(lg.kind)) : (l.stop.name ?? 'An inn');
    house.innerHTML =
      `<b>${esc(called)}</b><span> · ${esc(lg.grade_label)}${lg.built ? '' : ' (not yet raised)'}</span>`;
    box.appendChild(house);
    if (inTown && lg.sign_name && this.api) {
      const signName = lg.sign_name;
      void townKnownWhole(this.api, l.stop.poi_id).then((all) => {
        const b = house.querySelector('b');
        if (all && b && house.isConnected) b.textContent = signName;
      });
    }

    const row = document.createElement('div');
    row.className = 'tp-lodging-row';
    const sel = document.createElement('select');
    sel.className = 'tp-lodging-select';
    sel.title = 'How the party beds down for the night';
    for (const o of lg.options) {
      const opt = document.createElement('option');
      opt.value = o.key;
      opt.textContent = o.available
        ? `${o.label} — ${fmtLSD(o.price)}`
        : `${o.label} — none free`;
      opt.disabled = !o.available;
      sel.appendChild(opt);
    }
    sel.value = lg.choice;
    sel.addEventListener('change', () => {
      const pick = sel.value as LodgingKey;
      const s = planSession.state;
      if (s.amend) {
        // Re-laying the road must keep the halts already chosen: pin them.
        const prev = s.preview;
        (prev?.legs ?? []).forEach((leg, k) => {
          if (!s.stopChoices[k] && leg.choice) planSession.pinStopChoice(k, leg.choice);
        });
      }
      planSession.setLodgingChoice(i, pick);
    });
    row.appendChild(sel);
    const free = document.createElement('small');
    free.textContent = lg.built
      ? `${lg.rooms_free} of ${lg.rooms_total} chamber${lg.rooms_total === 1 ? '' : 's'} free`
      : `about ${lg.rooms_free} chamber${lg.rooms_free === 1 ? '' : 's'}`;
    row.appendChild(free);
    box.appendChild(row);

    const meal = document.createElement('small');
    meal.className = 'tp-lodging-supper';
    meal.textContent = `Supper at the house: ${fmtLSD(lg.supper)} (${fmtLSD(lg.supper_each)} a head) · ${fmtLSD(lg.total)} the night`;
    box.appendChild(meal);
    if (lg.applied !== lg.choice) {
      const note = document.createElement('small');
      note.className = 'tp-lodging-note';
      note.textContent = `The house cannot give that tonight — it would offer ${lg.options.find((o) => o.key === lg.applied)?.label.toLowerCase() ?? 'less'}.`;
      box.appendChild(note);
    }
    return box;
  }

  // ------------------------------------------------------------------
  // Depart
  // ------------------------------------------------------------------

  /** Confirm the plan. "At first light" makes the household READY and the
   *  lord walks to the muster at dawn to set out. "Set out at once" musters
   *  NOW and takes him straight down to it (goToMuster) — the journey itself
   *  starts from the muster panel once his party has gathered (playtest
   *  2026-09-22: "set out at once can close the panel and move my character
   *  to the muster point, where I can wait for the other people"). */
  private async depart(when: 'asap' | 'dawn' | 'dusk'): Promise<void> {
    if (planSession.state.amend) {
      await this.takeNewRoad();
      return;
    }
    const prev = planSession.state.preview;
    if (!this.api || !prev?.ok || this.busy) return;
    this.busy = true;
    this.departBtn.disabled = true;
    this.dawnBtn.disabled = true;
    this.duskBtn.disabled = true;
    this.departBtn.textContent = 'Making ready…';
    try {
      const body = this.body();
      body.plan_token = prev.plan_token;
      body.depart = when;
      body.secret = planSession.state.secret;
      const api = this.api;
      let yes = false;
      const res = await withSally((c) => { yes = c; return api.travelConfirm(c ? { ...body, sally_confirm: true } : body); }, {
        toName: planSession.state.destination?.name,
        say: (t) => { this.previewEl.innerHTML = `<div class="tp-error">${esc(t)}</div>` + this.previewEl.innerHTML; },
      });
      // ASKED ONCE: his yes stands for this trip's set_out (sally.ts takeSallyYes); a plain confirm clears it.
      rememberSallyYes(res && yes ? res.trip_id : null);
      if (res && body.collect_stabled) {
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        window.dispatchEvent(new CustomEvent('sovereign:stables-changed'));
      }
      if (!res) {
        // The siege said no, or he stayed within the walls: the plan stands, and may be confirmed again.
        this.departBtn.disabled = false;
        this.dawnBtn.disabled = false;
        this.duskBtn.disabled = false;
        return;
      }
      if (when === 'asap') {
        await this.goToMuster(res);
        return;
      }
      this.close();
      this.pushEvent(`(${res.message})`);
      // No goto: the walk to the muster is the point.
      window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.previewEl.innerHTML =
        `<div class="tp-error">${detail?.message ?? 'The plan came apart — try again.'}</div>` +
        this.previewEl.innerHTML;
      // A knight who went to another duty since the preview: off the roll,
      // with the server's reason beside it.
      if (this.knightPicks.size) void this.refreshKnights(detail?.message ?? null);
    } finally {
      this.busy = false;
      this.departBtn.textContent = this.departLabel();
    }
  }

  /** Edit route: swap the road ahead of the halted party for the previewed
   *  one (/api/travel/plan/amend). Nobody musters, nothing is charged; the
   *  evening goes on where it is and the party rides the new road at dawn. */
  private async takeNewRoad(): Promise<void> {
    const prev = planSession.state.preview;
    // The road already ridden is not a road to take (it carries no token,
    // and the amend without one would re-route it from tonight's halt).
    if (!this.api || !prev?.ok || this.busy || prev.amend?.current) return;
    this.busy = true;
    this.departBtn.disabled = true;
    this.departBtn.textContent = 'Changing the road…';
    try {
      const res = await this.api.travelAmend({ ...this.amendBody(), plan_token: prev.plan_token });
      this.close();
      this.pushEvent(`(${res.message})`);
      window.dispatchEvent(new CustomEvent('sovereign:journey'));
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.previewEl.innerHTML =
        `<div class="tp-error">${detail?.message ?? 'The road would not change — try again.'}</div>` +
        this.previewEl.innerHTML;
    } finally {
      this.busy = false;
      this.departBtn.textContent = this.departLabel();
    }
  }

  /** "Set out at once", after the confirm: close the dock and move the lord
   *  to the muster by the one move door (/api/room/travel — a courtyard room
   *  walks the rooms, a fort or settlement node steps him outdoors), then
   *  land the camera wherever the server says he now stands, as find-me
   *  does: the courtyard's interior, or the grounds at the gate. Nobody
   *  rides yet — the muster panel (MusterPanel) lists who is still coming
   *  and holds the word to go. A barred door or a refused walk leaves the
   *  plan standing and him where he was; the HUD chip still points the way.
   *  The dock closes FIRST: an open plan session loads every scene as a
   *  targeting chart, with nobody in it. */
  private async goToMuster(res: TravelConfirmResult): Promise<void> {
    const api = this.api;
    if (!api) return;
    const m = res.pending.muster;
    this.close();
    let moved = false;
    try {
      await api.travel(m.node);
      moved = true;
      this.pushEvent(`(You go down to ${m.name} — the household makes ready, and your party gathers there.)`);
    } catch (err) {
      const d = (err as { detail?: { narration?: string; detail?: string } | string }).detail;
      const why = typeof d === 'string' ? d : (d?.narration ?? d?.detail);
      console.warn('[route] could not go down to the muster:', err);
      this.pushEvent(`(${res.message}${why ? ` ${why}` : ''})`);
    }
    window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
    if (moved) {
      window.dispatchEvent(new Event('sovereign:moved'));
      announceTimeAdvance();
    }
    try {
      const hud = await api.playerHud();
      gotoNav(hud.location?.nav, { focusPlayer: true });
    } catch (err) {
      console.warn('[route] muster landing skipped:', err);
    }
  }

  /** The trivial case: no muster, no retinue — just walk there. */
  private async travelSimply(): Promise<void> {
    const dest = planSession.state.destination;
    if (!this.api || !dest) return;
    const api = this.api;
    try {
      const r = await withSally((c) => api.playerTravel(dest.id, 'foot', c), {
        toName: dest.name,
        say: (t) => this.pushEvent(`(${t})`),
        land: () => landWhereHeld(api),
      });
      if (!r) {
        this.close(); // refused, stayed, or seen: the dock has nothing left to do
        return;
      }
      this.close();
      if (r.journey) {
        this.pushEvent(`(You take the road for ${dest.name}.)`);
        window.dispatchEvent(new CustomEvent('sovereign:journey'));
        // Frame the party on the road, not the map's middle (2026-11-15).
        void window.__sovereign?.goto('overworld', { focusPlayer: true });
      } else {
        this.pushEvent(`(You make your way to ${dest.name}.)`);
        // (on-foot P3.8, G#13) the one post-walk hand-off: an inn, a keep or a street, each in its own
        // scene by the place he came to (never the settlement tier whatever it was), the talk with him
        afterFootTravel(r, { say: this.pushEvent });
      }
    } catch (err) {
      if (isTooFarToWalk(err)) {
        // The walk door says it is a journey after all (the dock's trivial
        // test reads the same rule, so this is a race or an edge): plan it,
        // here, aimed at the same place.
        this.pushEvent('(Too far to simply walk — plan the journey.)');
        this.open({ destinationId: dest.id, destinationName: dest.name });
        return;
      }
      console.error('[route] simple travel failed:', err);
      this.pushEvent('(The road refuses you — try again.)');
    }
  }
}
