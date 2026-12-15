import { announceTimeAdvance } from '../core/timeBus';
import { fmtLSD } from '../core/money';
import { iconSvg } from './icons';
import { holdTownRaising } from './townRaising';
import { awaitCharter } from './charterWait';

/** The halts' pips, drawn in the folio's own line (core/travelFormat keeps
 *  the text glyphs for the planner's rows). */
const PIP_ICON: Record<string, string> = { arrive: 'arrive', inn: 'inn', settlement: 'hamlet', camp: 'camp' };

/** A folio icon ahead of a button's words. */
const ico = (name: string): string => `<span class="fo-ico">${iconSvg(name)}</span>`;
import { gotoNav } from './HUDBar';
import { landWhereHeld, withSally } from './sally';
import { departScene } from '../core/tierCrossing';
import { endActiveParley } from '../core/parley';
import { RoadEvents } from './RoadEvents';
import { DECK_STRUCT_ID, isVoyage } from '../net/voyageApi';
import { innKindWord, townKnownWhole } from '../net/knownPlacesApi';

/** The first letter up: a house's name or kind at the head of a line. */
const capFirst = (s: string): string => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
import type {
  BackendAPI,
  ChatTurnPayload,
  HudNav,
  LodgingKey,
  SeaNews,
  TickPayload,
  TravelEventInfo,
  TravelJourney,
  TravelStopInfo,
} from '../net/BackendAPI';

/** A chat turn's ride (parley.ts re-dispatches it as `sovereign:journey-ride`). */
type JourneyRide = NonNullable<ChatTurnPayload['journey_ride']>;

/** The sea's own news in a tick's lines (backend passage.roll_sea_risk: a storm, a wreck,
 *  pirates). The bar shows a tick's first three lines; these are never cut by that cap. */
const SEA_NEWS = /\bstorm\b|\bpirates?\b|onto the coast/i;
import type { DialoguePanel } from './DialoguePanel';
import type { HUDBar } from './HUDBar';
import type { UIOverlay } from './UIOverlay';

// Mirrors backend/db/travel_model.py INN_SUPPER_GOLD (2d per head for supper + beds):
// only the LEGACY price, for a halt flagged an inn that has no house behind it to
// price at. A real inn quotes its own beds and supper (info.lodging).
const INN_SUPPER_GOLD = 2;

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/**
 * The journey strip + runner: while a party journey is live this bar owns
 * the road — Ride on (auto-advance to the next interrupt), the evening
 * vignette at each stop (camp under the stars / an inn's common room), and
 * Skip to arrival. The HUD's ride-hard chip stands down while it's up.
 */
export class JourneyBar {
  private readonly el: HTMLElement;
  private readonly head: HTMLElement;
  private readonly pips: HTMLElement;
  private readonly controls: HTMLElement;
  private api: BackendAPI | null = null;
  private dialogue: DialoguePanel | null = null;
  private hud: HUDBar | null = null;
  private pushEvent: (text: string) => void = () => undefined;
  private readonly roadEvents = new RoadEvents();
  private running = false;
  private stopRequested = false;
  private atVignette = false;

  constructor(parent: HTMLElement) {
    this.el = document.createElement('div');
    this.el.className = 'journey-bar';
    this.el.style.display = 'none';
    this.head = document.createElement('div');
    this.head.className = 'jb-head';
    this.pips = document.createElement('div');
    this.pips.className = 'jb-pips';
    this.controls = document.createElement('div');
    this.controls.className = 'jb-controls';
    this.el.append(this.head, this.pips, this.controls);
    parent.appendChild(this.el);

    // Only chase the backend when a journey is plausibly live: the tick
    // carried the player's dot, an interrupt fired, or the bar is already up.
    // (An unconditional poll here piled requests onto the shared connection
    // at boot, racing the world fetches.)
    window.addEventListener('sovereign:tick', (e) => {
      const detail = (e as CustomEvent<TickPayload>).detail;
      const mine =
        !!detail?.journey_interrupt ||
        (detail?.travellers ?? []).some((t) => t.is_player) ||
        document.body.classList.contains('journey-party');
      if (mine) void this.refresh();
    });
    window.addEventListener('sovereign:journey', () => void this.refresh());
    // Ride & talk (RoadTier): a turn has passed; the town ahead is raised one step.
    window.addEventListener('sovereign:ride-talk-turn', () => void this.talkStep());
    // TALK ON DECK: the deck is an interior scene, which has no ride hook of its own; a chat
    // turn there carries the voyage forward and parley.ts re-dispatches its ride here. The
    // road tier handles its own (RoadTier.talkTo) and is never at sea.
    window.addEventListener('sovereign:journey-ride', (e) => {
      const ride = (e as CustomEvent<JourneyRide>).detail;
      if (ride) void this.deckRide(ride);
    });
    // 2026-09-17 playtest: re-render controls when tier switches (e.g. overworld <-> road).
    window.addEventListener('sovereign:tier', () => {
      // Left the deck's interior by any road (a breadcrumb, the map): no longer on deck.
      if (window.__sovereign?.tier?.() !== 'interior') this.onDeck = false;
      if (document.body.classList.contains('journey-party')) void this.refresh();
    });
  }

  connect(
    api: BackendAPI,
    dialogue: DialoguePanel,
    hud: HUDBar,
    pushEvent: (t: string) => void,
    ui?: UIOverlay,
  ): void {
    this.api = api;
    this.dialogue = dialogue;
    this.hud = hud;
    this.pushEvent = pushEvent;
    // The overlay lets a toll's "Speak with the keeper" open a real parley.
    this.roadEvents.connect(api, dialogue, pushEvent, ui);
    // Off the boot critical path — the world loads first, then we ask.
    window.setTimeout(() => void this.refresh(), 4000);
  }

  async refresh(): Promise<void> {
    if (!this.api) return;
    let j: TravelJourney | null = null;
    try {
      j = (await this.api.travelStatus()).journey;
    } catch {
      /* backend napping — leave the bar as-is */
    }
    document.body.classList.toggle('journey-party', !!j);
    // Under sail (from the status alone, so a save loaded at sea reads as the sea): the HUD's
    // location line reads this too (its own journey payload carries no mode).
    document.body.classList.toggle('journey-sea', isVoyage(j));
    if (!j) {
      this.lastJourney = null;
      this.onDeck = false;
      this.atVignette = false; // no journey, no inn night of one (a capture at the postern ended it)
      this.el.style.display = 'none';
      return;
    }
    this.el.style.display = '';
    this.render(j);
    // A journey is live and the column is on the road but no tick is running: the town ahead's
    // charter begins now. Never at a night's stop (the lord may be indoors at an inn, in a room
    // walk or a parley: a long write on the shared connection must not run under them).
    if (!this.running && j.state === 'riding') void this.kickCharter(j);
  }

  private render(j: TravelJourney): void {
    const legs = j.itinerary ?? [];
    const dayN = Math.min(j.leg_index + 1, Math.max(1, legs.length));
    const sea = isVoyage(j);
    // At sea the stores are the ship's, laid in at the quay and paid in the fare (passage.embark):
    // nothing for the lord to count, so the line reads the days under sail instead.
    this.head.textContent = sea
      ? `To ${j.to_name ?? 'the far port'} by sea — day ${dayN} of ${Math.max(1, legs.length)} under sail`
      : `To ${j.to_name ?? 'your destination'} — day ${dayN} of ${Math.max(1, legs.length)} · ${j.provisions} provisions`;
    this.headBase = this.head.textContent;
    this.lastJourney = j;
    this.pips.replaceChildren(
      ...legs.map((leg, i) => {
        const el = document.createElement('span');
        const done = j.minutes_done >= leg.m1 - 0.5;
        const current = i === Math.min(j.leg_index, legs.length - 1) && !done;
        el.className = 'jb-pip' + (done ? ' done' : current ? ' now' : '');
        if (done) el.textContent = '✓';
        else if (current) el.textContent = '●';
        // A night at sea is typed 'camp' on the server: no tent on the water.
        else el.innerHTML = ico(sea && leg.stop.type === 'camp' ? 'moon' : (PIP_ICON[leg.stop.type] ?? 'camp'));
        el.title = sea
          ? leg.stop.type === 'arrive'
            ? `the quay at ${j.to_name ?? 'the far port'}`
            : 'a night at sea'
          : leg.stop.type === 'inn' || leg.stop.type === 'settlement'
            ? (leg.stop.name ?? leg.stop.type)
            : leg.stop.type;
        return el;
      }),
    );

    this.controls.replaceChildren();
    const btn = (label: string, fn: () => void, cls = '') => {
      const b = document.createElement('button');
      b.className = 'jb-btn' + (cls ? ` ${cls}` : '');
      b.innerHTML = label;
      b.addEventListener('click', fn);
      this.controls.appendChild(b);
      return b;
    };
    if (this.running) {
      btn(ico('halt') + 'Halt', () => {
        this.stopRequested = true;
      });
    } else if (j.state === 'event') {
      btn(ico('swords') + 'Face what waits', () => void this.playEvent());
    } else if (j.state === 'at_stop') {
      if (this.atVignette) {
        btn(ico('moon') + 'Retire for the night', () => void this.retire(false));
      } else {
        btn(ico('lantern') + 'The evening', () => void this.vignette());
        btn(ico('hasten') + 'Skip to arrival', () => void this.skipToArrival());
      }
      // Edit route (2026-09-23): only at a night's halt — mid-ride the legs
      // are being ridden against and cannot be re-laid under the party.
      // Never at sea: the ship holds for the far port (the server answers 409 at_sea).
      if (!sea) btn(ico('map') + 'Edit route', () => this.editRoute(j));
    } else if (sea) {
      btn(ico('travel') + 'Sail on', () => void this.run());
      // On the deck already (its interior scene), the way back is the map, as the road's is.
      // Alone there is nobody to talk with on deck: the button stands down.
      if (window.__sovereign?.tier?.() === 'interior' && this.onDeck) {
        btn(ico('map') + 'Back to the map', () => void this.backToMap());
      } else if (j.party_size > 1) {
        btn(ico('voice') + 'Talk on deck', () => void this.talkOnDeck());
      }
      btn(ico('hasten') + 'Skip to arrival', () => void this.skipToArrival());
    } else {
      btn(ico('travel') + 'Ride on', () => void this.run());
      // 2026-09-17 playtest: inside road tier, replace "Ride & talk" with "Back to the map" to return to overworld.
      if (window.__sovereign?.tier?.() === 'road') {
        btn(ico('map') + 'Back to the map', () => void this.backToMap());
      } else {
        btn(ico('voice') + 'Ride & talk', () => void this.rideAndTalk());
      }
      btn(ico('hasten') + 'Skip to arrival', () => void this.skipToArrival());
    }
  }

  /** The lord went on deck from this bar (Talk on deck, or the night's "Go up on deck"),
   *  and has not left it by the bar since. */
  private onDeck = false;

  /** TALK ON DECK: the ride-and-talk of a voyage. The party is seated in the ship's own room
   *  (/api/travel/column answers the deck at sea) and the deck opens as an interior scene, the
   *  way the night's halt opens its camp or inn — never RoadTier, which would walk the column
   *  over the sea floor. Each chat turn there carries the ship on (travel_api.ride_talk_advance). */
  private async talkOnDeck(): Promise<void> {
    if (!this.api) return;
    // A talk on deck moves the clock turn by turn: not while the far port's charter is being laid.
    if (!(await this.charterReady())) return;
    let building = '';
    try {
      const col = await this.api.travelColumn(true);
      building = col.building_id;
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.pushEvent(`(${detail?.message ?? 'The deck is out of reach — is the backend awake?'})`);
      console.error('[journey] deck seating failed:', err);
      await this.refresh();
      return;
    }
    this.onDeck = true;
    try {
      await window.__sovereign.goto('interior', { id: building });
    } catch (err) {
      console.error('[journey] deck scene failed:', err);
    }
    await this.refresh();
  }

  /** A chat turn's ride, from the deck (parley.ts `sovereign:journey-ride`). The road tier's
   *  own talk handles every ride on land; this answers only a voyage talked on deck. */
  private async deckRide(ride: JourneyRide): Promise<void> {
    if (window.__sovereign?.tier?.() === 'road') return;
    if (!isVoyage(this.lastJourney)) return;
    if (!ride.arrived) window.dispatchEvent(new Event('sovereign:ride-talk-turn'));
    // The turn's lines (a storm, pirates) as narration in the talk, as the road's are.
    const lines = this.withSeaNews(ride.events, 2, ride.sea_news);
    if (ride.arrived) {
      const name = ride.arrival?.name ?? 'the far port';
      this.onDeck = false;
      // The ride is heard before the turn's words are spoken (parley.ts): the quay reads after
      // the companion's last line, a beat later, as the road's gate does (RoadTier GATE_BEAT_MS).
      window.setTimeout(() => {
        for (const line of lines) this.say(line);
        this.say(`The ship comes alongside the quay at ${name}, and the lines are thrown ashore.`);
      }, 1500);
      // The voyage is over on the server: the bar goes now. He lands when the talk ends.
      await this.refresh();
      this.landWhenTalkEnds(ride.arrival?.nav ?? null);
      return;
    }
    for (const line of lines) this.say(line);
    if (ride.interrupted) {
      // Dusk: the ship lies to. The bar offers the evening.
      const dusk = 'The light goes; the ship shortens sail and lies to for the night.';
      if (ride.parley_closed === true) {
        // THE SERVER CLOSED THE TALK WITH THE INTERRUPT (P3.7 R-W3 #2; w2+3 review carbon-C07,
        // as RoadTier's shout): the deck's box is ended, read on the dusk line, its pen shut -
        // every way it closes from here is serverKnows (no second leave, no turn sent into a talk
        // the server has ended). The line and the end wait one task, so the turn the payload
        // already holds is painted first; a turn that closed the box itself is not ended twice.
        const dlg = this.dialogue;
        window.setTimeout(() => {
          if (!dlg?.isOpen) {
            this.pushEvent(dusk);
            return;
          }
          if (dlg.isEnded || !endActiveParley(dusk, true)) dlg.addNarration(dusk);
        }, 0);
      } else {
        this.say(dusk);
      }
    }
    await this.refresh();
  }

  /** Narration into the open talk, else the event feed. Fixed narration, never a soul's line. */
  private say(text: string): void {
    if (this.dialogue?.isOpen) this.dialogue.addNarration(text);
    else this.pushEvent(text);
  }

  /** The first `n` lines, and any of the sea's own news beyond them (never cut by the cap). */
  private withSeaNews(events: string[], n: number, news?: SeaNews[]): string[] {
    const head = events.slice(0, n);
    if (!isVoyage(this.lastJourney)) return head;
    // The server tags the sea's news with its kind (passage.SeaLine -> `sea_news`): read that.
    // The sentence guess stays as the fallback for a payload that carries none.
    const tagged = new Set((news ?? []).map((x) => x.text));
    const isNews = tagged.size > 0 ? (e: string): boolean => tagged.has(e) : (e: string): boolean => SEA_NEWS.test(e);
    return [...head, ...events.slice(n).filter(isNews)];
  }

  /** The ship came in while he talked on deck: once the talk is closed (whichever way), step
   *  off where the arrival law put him — the quay (the settlement tier reads the arrival). */
  private landWhenTalkEnds(nav: HudNav | null): void {
    const go = (): void => {
      if (nav && Object.keys(nav).length > 0) gotoNav(nav, { focusPlayer: true });
      else void window.__sovereign.goto('overworld', { focusPlayer: true });
    };
    let tries = 0;
    const poll = (): void => {
      // He left the deck by other means (a breadcrumb, the map): leave him where he went.
      if (window.__sovereign?.tier?.() !== 'interior') return;
      if (this.dialogue?.isOpen && tries++ < 1200) {
        window.setTimeout(poll, 500);
        return;
      }
      go();
    };
    window.setTimeout(poll, 500);
  }

  /** The saddle parley (M5): fall in with the column and talk as you ride. */
  private async rideAndTalk(): Promise<void> {
    if (!this.api) return;
    // Never the road scene at sea: the talk is on deck.
    if (isVoyage(this.lastJourney)) return this.talkOnDeck();
    // The road tier moves the clock turn by turn: not while the charter is being laid.
    if (!(await this.charterReady())) return;
    try {
      await window.__sovereign.goto('road');
    } catch (err) {
      console.error('[journey] road tier failed:', err);
    }
    await this.refresh();
  }

  /** 2026-09-17 playtest: leave the road tier and return to the overworld map. */
  private async backToMap(): Promise<void> {
    // Off the deck while the ship sails: the party is unseated from the deck room, as the road
    // scene's dispose dismounts the column. Never at a night's halt — the halt seats them on the
    // deck itself, and an "off" there would put them back at the port they sailed from.
    if (this.onDeck && this.api && isVoyage(this.lastJourney) && this.lastJourney?.state === 'riding') {
      void this.api.travelColumn(false).catch(() => undefined);
    }
    this.onDeck = false;
    try {
      await window.__sovereign.goto('overworld', { focusPlayer: true });
    } catch (err) {
      console.error('[journey] back to overworld failed:', err);
    }
    await this.refresh();
  }

  /** Edit route: the route planner, in amend mode — from tonight's halt,
   *  with no muster after it (RoutePlannerPanel listens). */
  private editRoute(j: TravelJourney): void {
    const legs = j.itinerary ?? [];
    const stop = legs[Math.max(0, Math.min(j.leg_index, legs.length - 1))]?.stop;
    const originName =
      stop && (stop.type === 'inn' || stop.type === 'settlement') && stop.name
        ? stop.name
        : 'the camp beside the road';
    window.dispatchEvent(
      new CustomEvent('sovereign:amend-journey', {
        detail: { destinationId: j.to, destinationName: j.to_name ?? j.to, originName },
      }),
    );
  }

  /** Destinations already asked about this session (built or not a town). */
  private readonly raisedAhead = new Set<string>();
  /** Destinations that turned out to be a town or village (the server named a settlement). */
  private readonly townAhead = new Set<string>();
  /** Per destination, the most buildings it has had left to people (raiseAhead). */
  private readonly raiseMost = new Map<string, number>();
  /** Per destination, the buildings still to people at the last answer. */
  private readonly raiseLeft = new Map<string, number>();
  /** The charter step in flight (or done) for a destination: true = the ride may begin. */
  private readonly charterJobs = new Map<string, Promise<boolean>>();
  /** A raise call is out (a charter step, a people step): never two at once. */
  private raiseBusy = false;
  private lastJourney: TravelJourney | null = null;
  private headBase = '';

  /** Hold the HUD's Wait and "a minute" while a build call is out (UIOverlay). */
  private holdWorld(on: boolean): void {
    holdTownRaising(on); // shared with SettlementTier's raise: one ref count
  }

  /** THE TOWN IS RAISED DURING THE RIDE (Towns, user 2026-11-12). A town or
   *  village outside the county the world was born in has no buildings, no
   *  townsfolk and no named shops until someone builds it. The RULE this keeps
   *  (commit 3e6d7c93): the world stands still under the build; a raise call is
   *  never out WHILE a tick runs. Sequential calls between ticks are fine.
   *
   *  Two parts: (1) THE CHARTER (streets drawn, every building and room laid:
   *  the long step, 45-63 s for a city, one write the probe pins) is begun the
   *  moment a journey is LIVE and no tick can be running (kickCharter, from
   *  refresh: set-out, or a game loaded mid-ride), so it overlaps the player
   *  reading the folio instead of freezing the ride; run(), the evening's
   *  retire and Ride & talk all wait for it before they let the clock move.
   *  (2) THE PEOPLE, a building a ~3 s call, nearest the arrival point first,
   *  between the legs of the ride (peopleBetweenLegs) until the raised share
   *  keeps up with the ride's, and one call after each Ride & talk turn.
   *  Halt, or Skip to arrival, leaves the rest to SettlementTier, which
   *  finishes it behind the arrival veil: never a half town with no reeve.
   *  While it runs the bar speaks in the road's own words (fixed narration). */
  private kickCharter(j: TravelJourney | null): Promise<boolean> | null {
    const to = j?.to ?? '';
    if (!this.api || !to || this.raisedAhead.has(to)) return null;
    let job = this.charterJobs.get(to);
    if (!job) {
      job = this.layCharter(to, j?.to_name ?? '');
      this.charterJobs.set(to, job);
      // A failed job (backend unreachable) is asked afresh next time.
      const mine = job;
      void job.then((ok) => {
        if (!ok && this.charterJobs.get(to) === mine) this.charterJobs.delete(to);
      });
    }
    return job;
  }

  /** Wait for the destination's charter before the clock moves. False: the
   *  server could not be reached (the ride must never tick into a build that
   *  may still be running). */
  private async charterReady(): Promise<boolean> {
    if (!this.api) return true;
    let j = this.lastJourney;
    if (!j) {
      try {
        j = (await this.api.travelStatus()).journey;
      } catch {
        return true;
      }
    }
    const job = this.kickCharter(j);
    return job ? await job : true;
  }

  private async layCharter(to: string, name: string): Promise<boolean> {
    if (!this.api) return true;
    const headWas = this.headBase;
    const sea = isVoyage(this.lastJourney);
    let answered = false;
    const cue = window.setTimeout(() => {
      if (answered) return;
      this.head.textContent = `${headWas} · ${sea ? 'the port ahead' : 'the road ahead'}…`;
    }, 700);
    const lines = sea
      ? [
          `The passage to ${name || 'the far port'} is a long one. The ship sails on.`,
          'League after league of grey water. The coast comes and goes on the horizon.',
        ]
      : [
          `The road to ${name || 'the town'} is a long one. You ride on.`,
          'Mile after mile. The country changes slowly about you.',
        ];
    let said = 0;
    const say = (): void => {
      // The road's own words only while the column is actually riding (never before setting out).
      if (this.running && said < lines.length) this.pushEvent(lines[said++]);
    };
    const first = window.setTimeout(say, 2500);
    const more = window.setInterval(say, 20000);
    this.holdWorld(true);
    this.raiseBusy = true;
    try {
      // A bound, not a plan: the drawing of the streets, then the laying, are two or three
      // calls. A `busy` answer (another raise holds the build) is waited out on the clock and
      // never counted as a step; if neither bound reached the charter it is NOT ready, so no
      // tick runs into a build that may still be going (charterWait.ts; commit 3e6d7c93's law).
      const api = this.api;
      const out = await awaitCharter(() => api.raiseAhead(to, { charterOnly: true }), {
        sleep: wait,
        now: () => performance.now(),
        onAnswer: (r) => {
          if (!r.busy) answered = true; // (a busy answer - a castle's estate planned - keeps "the road ahead…" cue)
          if (r.settlement_id) this.townAhead.add(to);
        },
      });
      if (out.kind === 'done') {
        this.raisedAhead.add(to);
        return true;
      }
      if (out.kind === 'charter') {
        const most = Math.max(this.raiseMost.get(to) ?? 0, out.r.left);
        this.raiseMost.set(to, most);
        this.raiseLeft.set(to, out.r.left);
        return true;
      }
      this.pushEvent(sea
        ? '(The port ahead is not yet ready; the ship waits on the tide.)'
        : '(The way ahead is not yet ready; the column waits.)');
      return false;
    } catch (err) {
      this.pushEvent(sea ? '(The sea blurs — is the backend awake?)' : '(The road blurs — is the backend awake?)');
      console.error('[journey] the place ahead was not laid out:', err);
      return false;
    } finally {
      this.raiseBusy = false;
      this.holdWorld(false);
      window.clearTimeout(cue);
      window.clearTimeout(first);
      window.clearInterval(more);
      if (this.headBase) this.head.textContent = this.headBase;
    }
  }

  /** One people step (~3 s). Returns whether the place is done (or the build failed). */
  private async peopleStep(to: string): Promise<boolean> {
    if (!this.api || this.raiseBusy) return this.raisedAhead.has(to);
    this.raiseBusy = true;
    this.holdWorld(true);
    try {
      const r = await this.api.raiseAhead(to);
      if (r.settlement_id) this.townAhead.add(to);
      if (!r.ok || r.done) {
        this.raisedAhead.add(to);
        this.raiseLeft.set(to, 0);
        return true;
      }
      if (r.busy) return false;
      const most = Math.max(this.raiseMost.get(to) ?? 0, r.left);
      this.raiseMost.set(to, most);
      this.raiseLeft.set(to, r.left);
      if (most > 0 && this.headBase) {
        const pct = Math.max(1, Math.min(99, Math.round((100 * (most - r.left)) / most)));
        this.head.textContent = `${this.headBase} · ${isVoyage(this.lastJourney) ? 'the port ahead' : 'the road ahead'} ${pct}%`;
      }
      return false;
    } catch (err) {
      console.error('[journey] a step of the town ahead failed:', err);
      return false;
    } finally {
      this.raiseBusy = false;
      this.holdWorld(false);
    }
  }

  /** The share of the destination's buildings people already (0 when not yet counted). */
  private raisedShare(to: string): number {
    if (this.raisedAhead.has(to)) return 1;
    const most = this.raiseMost.get(to) ?? 0;
    return most > 0 ? (most - (this.raiseLeft.get(to) ?? most)) / most : 0;
  }

  /** The share of the ride ridden (0..1) from a journey's own minutes. */
  private rideShare(j: TravelJourney | null): number {
    const legs = j?.itinerary ?? [];
    const total = legs.length ? legs[legs.length - 1].m1 : 0;
    return j && total > 0 ? Math.max(0, Math.min(1, j.minutes_done / total)) : 0;
  }

  /** BETWEEN LEGS: people the town, nearest the gate first, until the raised
   *  share keeps up with the ride's (or it is done). Never while a tick runs:
   *  run() awaits this between its ticks. */
  private async peopleBetweenLegs(): Promise<void> {
    if (!this.api) return;
    let j: TravelJourney | null = null;
    try {
      j = (await this.api.travelStatus()).journey;
    } catch {
      return;
    }
    const to = j?.to ?? '';
    if (!to) return;
    this.lastJourney = j;
    const share = this.rideShare(j);
    for (let i = 0; i < 60 && !this.stopRequested; i++) {
      if (this.raisedAhead.has(to) || this.raisedShare(to) >= share) break;
      await this.peopleStep(to);
    }
  }

  /** RIDE & TALK: the road tier fires this after each turn (the world has
   *  advanced and nothing ticks now): one people step. */
  private async talkStep(): Promise<void> {
    if (!this.api || this.running || this.raiseBusy) return;
    const j = this.lastJourney;
    const to = j?.to ?? '';
    if (!to || this.raisedAhead.has(to)) return;
    const job = this.charterJobs.get(to);
    if (!job || !(await job)) return;
    await this.peopleStep(to);
  }

  /** Auto-advance the world until the journey interrupts (stop/arrival). */
  private async run(): Promise<void> {
    if (!this.api || this.running) return;
    this.running = true;
    this.stopRequested = false;
    await this.refresh();
    try {
      // The charter was begun when the journey went live; the clock waits for it, never the reverse.
      if (!(await this.charterReady())) return;
      for (let i = 0; i < 60 && !this.stopRequested; i++) {
        let t: TickPayload;
        try {
          t = await this.api.tick(720, false, true);
          this.hud?.applyNeeds(t);
        } catch (err) {
          this.pushEvent(isVoyage(this.lastJourney)
            ? '(The sea blurs — is the backend awake?)'
            : '(The road blurs — is the backend awake?)');
          console.error('[journey] tick failed:', err);
          break;
        }
        // The rider died on the road (Epic A): the house goes on, or ends.
        // The server holds the clock from here; the runner stops at once.
        if (t.game_over || t.succession) {
          this.running = false;
          window.dispatchEvent(t.game_over
            ? new CustomEvent('sovereign:gameover', { detail: t.game_over })
            : new CustomEvent('sovereign:succession', { detail: t.succession }));
          break;
        }
        this.hud?.setClock(t.date, t.time);
        window.dispatchEvent(new CustomEvent<TickPayload>('sovereign:tick', { detail: t }));
        announceTimeAdvance({ date: t.date, time: t.time });
        // A storm, pirates, a wreck (passage.roll_sea_risk) are tick lines like the road's own,
        // shown the same way; at sea none of them is ever cut by the three-line cap.
        const sea = isVoyage(this.lastJourney);
        for (const e of this.withSeaNews(t.events, 3, t.sea_news)) this.pushEvent(e);
        const int = t.journey_interrupt;
        // The people of the town ahead, after EVERY leg that is not the arrival (a night's stop
        // and a road event included: they used to return before this ran, so a normal ride never
        // peopled anything). No tick is running here.
        if (int?.kind !== 'arrival') await this.peopleBetweenLegs();
        if (int) {
          if (int.kind === 'arrival') {
            // A voyage ends at a quay, or (cast ashore) on the coast its storm line has named.
            this.pushEvent(sea
              ? `You come ashore at ${int.arrival?.name ?? 'the port'}.`
              : `You arrive at ${int.arrival?.name ?? 'your destination'}.`);
            this.onDeck = false;
            for (const line of int.arrival?.briefing ?? []) this.pushEvent(line);
            this.running = false;
            await this.refresh();
            if (int.arrival?.nav) gotoNav(int.arrival.nav, { focusPlayer: true });
            return;
          }
          if (int.kind === 'stop') {
            this.running = false;
            await this.refresh();
            await this.vignette();
            return;
          }
          if (int.kind === 'event') {
            this.running = false;
            await this.refresh();
            await this.playEvent(int.event);
            return;
          }
        }
        await wait(320);
      }
    } finally {
      this.running = false;
      await this.refresh();
    }
  }

  /** A road event holds the party: play the choice scene, then ride on. */
  private async playEvent(ev?: TravelEventInfo): Promise<void> {
    if (!this.api) return;
    let event = ev;
    if (!event || !event.choices) {
      try {
        event = (await this.api.travelEvent()).event;
      } catch (err) {
        console.error('[journey] event fetch failed:', err);
        return;
      }
    }
    this.roadEvents.show(event, () => void this.run());
  }

  /** The evening stop: play it, or roll straight into bed. */
  private async vignette(): Promise<void> {
    if (!this.api || !this.dialogue) return;
    let info: TravelStopInfo;
    try {
      info = await this.api.travelStop();
    } catch (err) {
      console.error('[journey] stop info failed:', err);
      return;
    }
    const isInn = info.inn || info.stop.type === 'inn';
    const isSettlement = info.stop.type === 'settlement';
    // A NIGHT AT SEA: the halt is the ship's deck (travel_api._seat_party_at_stop), no fire, no
    // inn, no beds to buy; the stores are the ship's (in the fare).
    if ((isVoyage(this.lastJourney) || info.building_id === DECK_STRUCT_ID) && !isInn && !isSettlement) {
      this.seaEvening(info);
      return;
    }
    const title = isInn
      ? `Dusk — ${info.stop.name ?? 'a roadside inn'}`
      : isSettlement
        ? `Dusk — ${info.stop.name ?? 'a settlement'}`
        : 'Dusk on the road';
    this.dialogue.openChoice(title);
    this.dialogue.addNarration(
      isInn
        ? 'Lamplight and the smell of pottage. The common room has space by the hearth.'
        : isSettlement
          ? `${info.stop.name ?? 'The village'} keeps no inn; the party builds its fire outside the walls.`
          : `The fire is lit; ${info.present.length} of you settle around it as the light dies.`,
    );
    // 2026-09-17 playtest: compute real total from party size rather than hardcoding "2g a head".
    const partySize = Math.max(1, info.party_size || info.present?.length || 1);
    const lg = info.lodging ?? null;
    const goInside = {
      label: isInn ? 'Go inside' : 'Sit by the fire',
      onPick: () => {
        this.dialogue?.close();
        this.atVignette = true;
        void window.__sovereign.goto('interior', { id: info.building_id }).then(() => this.refresh());
      },
    };
    if (lg) {
      // THE BEDS WERE BOOKED ON ARRIVAL and paid then (Living Inn phase G):
      // say what was taken, offer the supper as its own priced meal, and let
      // the lord change the lodging — a dearer one pays the difference, a
      // cheaper one is refunded it (the server states the rule, db/lodging).
      // THE HOUSE BY ITS KIND UNTIL ITS SIGN IS READ (Q6): a town's inn is named by its sign only
      // where he knows the whole town (his own realm); in a strange one it is "the inn" until he
      // has stood at its door. A roadside inn keeps the name the map gave it.
      const sign = lg.sign_name && isSettlement && await townKnownWhole(this.api, info.stop.poi_id)
        ? lg.sign_name : null;
      if (!this.dialogue) return;
      const house = sign ?? (isSettlement ? innKindWord(lg.kind) : info.stop.name ?? innKindWord(lg.kind));
      if (lg.slept === 'beds') {
        this.dialogue.addNarration(
          `${capFirst(house)}${lg.grade_label ? ` (${lg.grade_label.toLowerCase()})` : ''}: ${(lg.label ?? 'beds').toLowerCase()} for ${lg.party_size} — ${fmtLSD(lg.paid)} paid on arrival.`,
        );
      } else {
        this.dialogue.addNarration(
          `The purse would not meet ${house}'s price for a bed; the party lies on the taproom floor.`,
        );
      }
      const chips = [
        goInside,
        {
          label: `Sup at the house & retire (${fmtLSD(lg.supper)} for ${partySize})`,
          onPick: () => {
            this.dialogue?.close();
            void this.retire(true);
          },
        },
        {
          label: 'Retire — eat from the sacks',
          onPick: () => {
            this.dialogue?.close();
            void this.retire(false);
          },
        },
      ];
      for (const o of lg.options) {
        if (!o.available || (o.current && lg.slept === 'beds')) continue;
        const diff = o.diff ?? o.price - lg.paid;
        const delta = diff > 0 ? `+${fmtLSD(diff)}` : diff < 0 ? `${fmtLSD(-diff)} back` : 'same price';
        chips.push({
          label: `Change to: ${o.label} (${delta})`,
          onPick: () => void this.changeLodging(o.key),
        });
      }
      this.dialogue.setChips(chips);
      return;
    }
    const innCost = INN_SUPPER_GOLD * partySize;
    this.dialogue.setChips([
      goInside,
      {
        label: isInn ? `Buy beds & retire (${fmtLSD(innCost)} for ${partySize})` : 'Retire straight away',
        onPick: () => {
          this.dialogue?.close();
          void this.retire(isInn);
        },
      },
      // 2026-09-17 playtest: dropped the third "Stay the night here (wait it out)" chip —
      // it only closed dialogue and left the player stranded at dusk with no way forward.
    ]);
  }

  /** The evening of a night at sea: up on deck (its interior scene), or turn in. */
  private seaEvening(info: TravelStopInfo): void {
    if (!this.dialogue) return;
    const n = info.present.length;
    this.dialogue.openChoice('Dusk at sea');
    this.dialogue.addNarration(
      n > 1
        ? `The ship shortens sail and lies to for the night; ${n} of you keep the deck as the light dies.`
        : 'The ship shortens sail and lies to for the night. You keep the deck alone as the light dies.',
    );
    this.dialogue.setChips([
      {
        label: 'Go up on deck',
        onPick: () => {
          this.dialogue?.close();
          this.atVignette = true;
          this.onDeck = true;
          void window.__sovereign.goto('interior', { id: info.building_id }).then(() => this.refresh());
        },
      },
      {
        label: 'Turn in for the night',
        onPick: () => {
          this.dialogue?.close();
          void this.retire(false);
        },
      },
    ]);
  }

  /** Re-book tonight's lodging (POST /api/travel/lodging), say what it cost or
   *  gave back, and open the evening again on the new booking. */
  private async changeLodging(key: LodgingKey): Promise<void> {
    if (!this.api) return;
    this.dialogue?.close();
    try {
      const res = await this.api.travelLodging(key);
      this.pushEvent(`(${res.message})`);
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.pushEvent(`(${detail?.message ?? 'The house would not change the booking.'})`);
    }
    await this.vignette();
  }

  /** Settle the night and ride on at dawn. */
  /** Continue / autopilot through the sally port (ui/sally.ts): null when the siege stopped it (said, declined, or
   *  seen - the bar then reads the journey afresh: still halted, or ended at the halt). */
  private async sallyDoor<T>(send: (confirm: boolean) => Promise<T>, stayed?: () => void): Promise<T | null> {
    const api = this.api!;
    const res = await withSally(send, {
      toName: this.lastJourney?.to_name ?? undefined,
      say: (t) => this.pushEvent(`(${t})`),
      land: () => landWhereHeld(api),
    });
    if (!res) {
      stayed?.(); // still where he was (the inn's own buttons back), before the bar redraws
      await this.refresh();
      // seen at the postern, the journey ended at the halt: the evening's choices go with it
      if (!this.lastJourney && this.dialogue?.inChoice) this.dialogue.close();
    }
    return res;
  }

  private async retire(innSupper: boolean): Promise<void> {
    if (!this.api) return;
    const api = this.api;
    const wasAtVignette = this.atVignette;
    this.atVignette = false;
    if (!(await this.charterReady())) return;
    try {
      // (PLAN_SALLY) a halt inside besieged walls: the sally port's question first; caught ends the journey here.
      const res = await this.sallyDoor((c) => api.travelContinue(innSupper, c), () => {
        this.atVignette = wasAtVignette;
      });
      if (!res) return;
      // the talk riding on ended, closed before the map, the server knowing (P3.8)
      departScene(res, this.dialogue ? { ui: { dialogue: this.dialogue } } : undefined);
      for (const n of res.notes) this.pushEvent(n);
      this.pushEvent(isVoyage(this.lastJourney)
        ? '(The ship lies to through the dark; the sails go up at first light.)'
        : '(The party sleeps; the road waits for dawn.)');
      this.onDeck = false;
    } catch (err) {
      console.error('[journey] continue failed:', err);
      this.atVignette = wasAtVignette; // still at the halt: the inn's own buttons back
      this.sayFailure(err);
      void this.refresh();
      return;
    }
    // Back to the map for the night-and-morning ride.
    if (window.__sovereign.tier() !== 'overworld') await window.__sovereign.goto('overworld', { focusPlayer: true });
    await this.run();
  }

  private async skipToArrival(): Promise<void> {
    if (!this.api) return;
    const api = this.api;
    try {
      const res = await this.sallyDoor((c) => api.travelAutopilot(true, c));
      if (!res) return;
      // (P3.8; w2+3 review carbon-C27) as Ride on: the halt's evening box shuts before the map, and
      // a talk the server tore down with the halt is closed knowing it (its parley_closed)
      departScene(res, this.dialogue ? { ui: { dialogue: this.dialogue } } : undefined);
      this.pushEvent('(You set your mind on the destination — the days will pass as they pass.)');
    } catch (err) {
      console.error('[journey] autopilot failed:', err);
      this.sayFailure(err);
      return;
    }
    if (window.__sovereign.tier() !== 'overworld') await window.__sovereign.goto('overworld', { focusPlayer: true });
    await this.run();
  }

  /** (final review) A refusal the server worded (a road afoot that cannot be laid from the postern) is said, never
   *  only logged: he must know why the party did not move. */
  private sayFailure(err: unknown): void {
    const msg = (err as { detail?: { message?: string } } | null)?.detail?.message;
    if (typeof msg === 'string' && msg) this.pushEvent(`(${msg})`);
  }
}
