import { MapModeControl } from './MapModeControl';
import { saveSettings, settings } from '../core/settings';
import {
  TUTORIAL_ACTION_EVENT,
  TutorialController,
  emitTutorialAction,
  type TutorialActionEventDetail,
  type TutorialActionKind,
} from '../core/tutorial';
import { TutorialSystem, type CodexWindow } from './tutorial/TutorialMount';
import { SKY_CHANGE_EVENT } from '../core/weatherStore';
import { lookedAtSky } from '../render/weather';
import { FloorControl } from './FloorControl';
import { WallModeControl } from './WallModeControl';
import { DialoguePanel } from './DialoguePanel';
import { CouncilChamberWindow } from './CouncilChamberWindow';
import { MootHearingWindow } from './MootHearingWindow';
import { SpeechBubbles } from './SpeechBubbles';
import { AvatarPips } from './AvatarPips';
import { CharacterCard, type SheetRow } from './CharacterCard';
import { ContextMenu, type MenuItem } from './ContextMenu';
import { RadialMenu } from './RadialMenu';
import { HUDBar, WAIT_LABEL, gotoNav } from './HUDBar';
import { WaitPicker } from './WaitPicker';
import { RoutePlannerPanel } from './RoutePlannerPanel';
import { MusterPanel } from './MusterPanel';
import { LetterPanel } from './LetterPanel';
import { setOrderComposer } from './orderByLetter';
import { SpanBook } from './span/SpanBook';
import { LedgerPanel } from './LedgerPanel';
import { leaveBook } from '../net/statecraftBooksApi';
import { openBookInspectModal } from './bookInspectModal';
import { MilitaryPanel } from './MilitaryPanel';
import { RulersPanel } from './RulersPanel';
import { TownsPanel } from './TownsPanel';
import { CouncilPanel } from './CouncilPanel';
import { PrisonersPanel } from './PrisonersPanel';
import { MattersWindow } from './MattersWindow';
import { DeedsPanel, freshDeedCount } from './DeedsPanel';
import { IntriguePanel } from './IntriguePanel';
import type { MattersSummary } from '../net/BackendAPI';
import { installInstrumentComposer } from './instrumentComposer';
import { TradePanel } from './TradePanel';
import { MarketBoardPanel } from './MarketBoardPanel';
import { JourneyBar } from './JourneyBar';
import { WarBar } from './WarBar';
import { WarFieldScenes } from './WarField';
import { TournamentFolio } from './TournamentFolio';
import { GameOverScreen } from './GameOverScreen';
import { SuccessionScreen } from './SuccessionScreen';
import { IdleMonitor } from './IdleMonitor';
import { TokenMeter } from './TokenMeter';
import { LlmNotice } from './LlmNotice';
import { NotePopup } from './NotePopup';
import { RestPopup } from './RestPopup';
import { FightStrip } from './FightStrip';
import { BodySearch } from './BodySearch';
import { watchDressing } from './WardrobePanel';
import { mountEditorWarning } from './editorWarning';
import { announceTimeAdvance, worldDateKey } from '../core/timeBus';
import { watchPainters } from '../core/painters';
import { fmtLSD } from '../core/money';
import type {
  BackendAPI,
  GameOverPayload,
  InventoryItem,
  ReadableBook,
  SleepBedStatus,
  SuccessionPayload,
  TickPayload,
  WitchActionResult,
} from '../net/BackendAPI';
import { iconSvg } from './icons';
import { zoomOf } from './uiZoom';
import {
  COVERT_SLIP_CRAFTS, DELIVER_CRAFTS, PLACE_CRAFTS, SELF_USE_CRAFTS,
  extractCatchEvent, parseWitchItem, visibleRoomLabel, witchDeliverNarration,
  witchDestroyNarration, witchItemDetail, witchPlaceNarration,
  type ParsedWitchItem, type VisibleRoomSoul,
} from './witchItemActions';

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** The tiers that are a MAP (Codex Margins): the atlas leaf takes the left
 *  margin there, and the lord card folds to its ring. */
const MAP_TIERS = new Set(['overworld', 'county', 'road']);

/** "12d 4h", "5h 30m", "45m" — how much waiting remains. */
const fmtWait = (m: number): string => {
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  const min = m % 60;
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return min > 0 ? `${h}h ${min}m` : `${h}h`;
  return `${min}m`;
};

/** How a sky reads on the clock plaque. The UI owns how things LOOK. */
const SKY_LOOK: Record<string, { icon: string; label: string }> = {
  clear: { icon: 'sun', label: 'Clear' },
  overcast: { icon: 'cloud', label: 'Overcast' },
  rain: { icon: 'rain', label: 'Rain' },
  snow: { icon: 'snow', label: 'Snow' },
};

export interface BreadcrumbItem {
  label: string;
  action?: () => void;
}

/**
 * The DOM layer above the canvas: tier banner, breadcrumb trail, map-mode
 * chips, transition veil (also the boot screen), the top-center clock
 * plaque, and the CK3-style HUD bar along the bottom (identity, circles,
 * Wait, Satchel).
 */
export class UIOverlay {
  readonly root: HTMLElement;
  readonly mapModes: MapModeControl;
  readonly floors: FloorControl;
  /** Walls up / cutaway / down, indoors (cutaway v2, P6). */
  readonly walls: WallModeControl;
  readonly dialogue: DialoguePanel;
  /** The council chamber (cases C5f): the parley feeds it while a sitting is live. */
  readonly chamber: CouncilChamberWindow;
  /** The moot hearing (cases C5i): the parley feeds it while a hearing is live. */
  readonly hearing: MootHearingWindow;
  readonly bubbles: SpeechBubbles;
  /** Face-circles over painted souls' heads, in place of their name plate. */
  readonly pips: AvatarPips;
  readonly card: CharacterCard;
  readonly contextMenu: ContextMenu;
  /** The gesture wheel (middle-mouse): bodies and objects, icon wedges. */
  readonly radial: RadialMenu;
  readonly hud: HUDBar;
  /** The route dock — journey planning on the map (field name kept for the
   *  tier call-sites and the harness contract). */
  readonly tripPlanner: RoutePlannerPanel;
  /** The muster card — who the lord still waits on before the party rides. */
  readonly muster: MusterPanel;
  readonly letters: LetterPanel;
  /** The Span: a wait of a day or more, as a book (plans/the-span.md). */
  readonly span: SpanBook;
  readonly coffers: LedgerPanel;
  /** The Military book (X, the War tab). */
  readonly military: MilitaryPanel;
  /** Realms & Rulers (R, the Realms tab, a political map click). */
  readonly rulers: RulersPanel;
  /** The Towns book (O, the Towns tab): the seat county's towns and their reported renders. */
  readonly towns: TownsPanel;
  /** The Council window (N, the Council tab). */
  readonly council: CouncilPanel;
  /** The Prisoners window (the Military book, the Council, the war card). */
  readonly prisoners: PrisonersPanel;
  /** THE MATTERS WINDOW (one window, 11-24): free, the docket ("Before You":
   *  B, the gloss card, the Council window's head chip, every book's link to a
   *  matter); docked beside a talk by the parley's book (DialoguePanel). */
  readonly matters: MattersWindow;
  /** The Deeds window (L, the Deeds tab, a dossier's Deeds button, the
   *  Journal's "Open the deed"). */
  readonly deeds: DeedsPanel;
  /** THE INTRIGUE BOOK (C5): P, the HUD's Intrigue tab, a dossier's Scheme
   *  button, the docket's plot invitation, a ruler's known plots. */
  readonly intrigue: IntriguePanel;
  readonly trade: TradePanel;
  readonly marketBoard: MarketBoardPanel;
  readonly journeyBar: JourneyBar;
  readonly warBar: WarBar;
  readonly warField: WarFieldScenes;
  readonly warLeaguer: WarFieldScenes;
  readonly gatheringRunner: WarFieldScenes;
  readonly tournamentFolio: TournamentFolio;
  readonly idleMonitor: IdleMonitor;
  readonly tokenMeter: TokenMeter;
  /** The quiet line when the cloud model stops answering (Settings > Model). */
  readonly llmNotice: LlmNotice;
  /** A small in-character note in the player's hand (refusals, words sent
   *  back) — not parley prose, not a toast. */
  readonly note: NotePopup;
  /** "When would you have them wake you?" — the one question a night asks. */
  readonly rest: RestPopup;
  /** The fight's exchanges and the lord's five choices (Epic B). */
  readonly fight: FightStrip;
  /** Searching the dead (Epic B): a body's things, each with a Take. */
  readonly bodySearch: BodySearch;
  /** Layer 1-3 tutorial tracker, contextual tips, and Royal Codex folio. */
  readonly tutorial: TutorialSystem;
  /** F1 / ? — unified Royal Codex folio (ControlsSheet API-compatible). */
  readonly controls: CodexWindow;
  private hasWitchcraftFlag = false;
  private witchStatusChecked = false;
  private vampLord = false;
  private apiRef: BackendAPI | null = null;
  private returnBusy = false;
  private readonly banner: HTMLElement;
  private readonly breadcrumb: HTMLElement;
  private readonly weather: HTMLElement;
  /** THE ATLAS LEAF (map tiers): the tier banner as a leaf header, the map
   *  modes as a capsule row, the map key folded in beneath. */
  private readonly atlas: HTMLElement;
  private readonly atlasTitle: HTMLElement;
  private readonly atlasKicker: HTMLElement;
  private readonly atlasSub: HTMLElement;
  /** Where the overworld tier seats its MapKey (ui/MapKey.ts). */
  readonly atlasKeyHost: HTMLElement;
  private readonly veil: HTMLElement;
  private veilStatus!: HTMLElement;
  /** THE CHRONICLE (right margin): the feed, with a pinned gloss card for
   *  the notices that wait, and the toasts beneath it. */
  private feed!: HTMLElement;
  private gloss!: HTMLElement;
  private toasts!: HTMLElement;
  /** Lines pushed while the chronicle's margin was lent to a parley or the
   *  route dock — shown as a count on the tab row until the margin returns. */
  private unread = 0;
  private ticking = false;
  /** The satchel's key ring is opened to its list (one row otherwise). */
  private satchelRingOpen = false;
  /** The satchel's mail sub-view is open (one summary row otherwise). */
  private satchelMailOpen = false;
  /** Expanded deliver/place picker for one carried witch_item row in the satchel. */
  private satchelWitchOpen: { key: string; mode: 'deliver' | 'place' } | null = null;
  private satchelWitchBusy = false;
  /** Live presence from sovereign:presence (room id & masked souls visibly present). */
  private livePresence: { roomId: string; playerId: string; npcs: VisibleRoomSoul[] } = {
    roomId: '',
    playerId: '',
    npcs: [],
  };
  private roomDesk: { roomId: string; hasDesk: boolean } = { roomId: '', hasDesk: false };
  /** A BOOK READ (Q3): what the last sitting came to, shown under that book's row in the
   *  satchel (its own line, never a toast); `busy` while the sitting's hours pass. */
  private satchelBookNote: { itemId: string; text: string; busy: boolean } | null = null;
  private waiting = false;
  private cancelWait = false;
  private waitPicker!: WaitPicker;
  private gameOverScreen!: GameOverScreen;
  private successionScreen!: SuccessionScreen;
  private gameOver = false;

  constructor() {
    const root = document.getElementById('ui');
    if (!root) throw new Error('#ui overlay element missing from index.html');
    this.root = root;

    // Mount TutorialSystem FIRST inside #ui so its capture-phase Escape & key
    // listeners (Codex -> Welcome -> Contextual) run ahead of every folio/modal
    // panel registered below (and still after BugReporter in main.ts).
    const tutCtrl = new TutorialController({
      getContextFlags: () => ({
        isVampire: this.vampLord || this.hud?.isVampire === true,
        hasWitchcraft: this.hasWitchcraftFlag || this.isWitchPanelVisible(),
      }),
      readTipsEnabled: () => settings.current.tutorialTips,
      writeTipsEnabled: (v) => saveSettings({ tutorialTips: v }),
    });
    this.tutorial = new TutorialSystem(root, tutCtrl);
    this.controls = this.tutorial.codex;

    this.banner = document.createElement('div');
    this.banner.className = 'tier-banner';
    root.appendChild(this.banner);

    this.breadcrumb = document.createElement('div');
    this.breadcrumb.className = 'breadcrumb';
    root.appendChild(this.breadcrumb);

    // THE SKY, under the breadcrumb, top-left as asked for.
    //
    // Weather is DERIVED from the date and the place and is never stored —
    // which is precisely why it needed saying out loud. Reported from play:
    // "Here's a pic of the outside looking like a really foggy day. Is there
    // weather? Maybe you can put the weather in the top left of the UI so we
    // can see if it matches." A winter afternoon that comes out murky is
    // either a storm working or the lighting broken, and a player had no way
    // to tell those apart.
    //
    // It lives here rather than on the HUD bar because the HUD bar is at the
    // BOTTOM of the screen — the first attempt put it beside the purse, which
    // is the bottom-left corner, not the top-left one.
    //
    // CODEX MARGINS: the readout rides the clock plaque now, beside the date,
    // where a glance at the hour takes in the sky too (seated there once the
    // HUD exists, below). It keeps its class: a probe reads it by name.
    this.weather = document.createElement('div');
    this.weather.className = 'sky-chip';
    this.weather.style.display = 'none';
    // The chip reports the sky ON SCREEN: the 3D rig's county (or the ?sky=
    // look-dev sky), falling back to the VIEWER's county — and nothing when the graphics setting has weather off.
    let vampSky: { open_sky: boolean; sun_up: boolean; sky_sheltered: boolean; exposed: boolean } | null = null;
    const paintSky = () => {
      const v = lookedAtSky();
      const d = v && settings.current.weather ? { sky: v.sky, strength: v.strength, lying: v.lying } : v ? { sky: 'clear', strength: 0, lying: 0 } : null;
      const look = d?.sky ? SKY_LOOK[d.sky] : null;
      if (!look) {
        this.weather.style.display = 'none';
        return;
      }
      // SNOW LYING IS NOT SNOW FALLING, and the chip has to be able to say so
      // — the report drew that distinction itself. A clear morning after a
      // blizzard is a white world under a blue sky, and "Clear" alone would
      // read as a bug the moment you looked at the ground.
      const lying = Math.max(0, Math.min(1, d?.lying ?? 0));
      const lyingBit = lying > 0.05 && d?.sky !== 'snow' ? ' · snow lying' : '';
      const tempNum = typeof v?.temp === 'number' && Number.isFinite(v.temp) ? Math.round(v.temp) : null;
      const tempBit = tempNum !== null ? ` · ${tempNum}°C` : '';
      // Vampire shelter readout uses backend `sky_status` so disabling client weather VFX never lies.
      const [sunBit, sunTip, sunDanger] = !this.vampLord || !vampSky ? ['', '', false]
        : !vampSky.open_sky ? [' · Sheltered', ' — sheltered indoors from the sun', false]
        : vampSky.exposed ? [' · Open Sky', ' — direct unshielded sunlight outdoors (-2 HP/hr and sun-sickness)', true]
        : vampSky.sun_up && vampSky.sky_sheltered ? [' · Cloud-shielded', ' — heavy cloud shields you from direct sunlight', false]
        : ['', '', false];
      // A drizzle and a downpour share a `sky`; the strength tells them apart
      // and rides the tooltip rather than spending a word in the corner.
      const k = Math.max(0, Math.min(1, d?.strength ?? 0));
      const grade = k < 0.45 ? 'A light ' : k > 0.8 ? 'A heavy ' : 'A steady ';
      const text = look.label + tempBit + lyingBit + sunBit;
      if (this.weather.dataset.sky !== d?.sky || this.weather.textContent !== text) {
        this.weather.dataset.sky = d?.sky ?? '';
        this.weather.dataset.temp = tempNum !== null ? String(tempNum) : '';
        this.weather.innerHTML =
          `<span class="fo-ico">${iconSvg(look.icon)}</span><span class="sky-label"></span>`;
        (this.weather.lastElementChild as HTMLElement).textContent = text;
      }
      this.weather.classList.toggle('sky-sun-warn', sunDanger);
      this.weather.title =
        (d?.sky === 'clear'
          ? 'A clear sky, over your county'
          : grade + look.label.toLowerCase() + ' over your county') +
        (tempNum !== null ? ` (${tempNum}°C)` : '') +
        (lyingBit ? ' — with snow still lying on the ground' : '') +
        sunTip;
      this.weather.style.display = '';
    };
    window.addEventListener('sovereign:needs', ((e: CustomEvent<{
      thirst?: number | null;
      sky_status?: { open_sky: boolean; sun_up: boolean; sky_sheltered: boolean; exposed: boolean } | null;
    }>) => {
      const th = e.detail?.thirst;
      if (th !== undefined) {
        this.vampLord = typeof th === 'number';
        this.tutorial.controller.refreshContextFlags();
        if (
          this.vampLord
          && this.tutorial.controller.snapshot.worldId !== null
          && window.__sovereign?.ready
          && !document.body.classList.contains('menu-open')
        ) {
          this.tutorial.controller.triggerContextual('first_vampire');
        }
      }
      if (e.detail && 'sky_status' in e.detail) vampSky = e.detail.sky_status ?? null;
      paintSky();
    }) as EventListener);
    window.addEventListener(SKY_CHANGE_EVENT, paintSky);
    window.addEventListener('sovereign:settings', paintSky);
    paintSky();

    // THE ATLAS LEAF. On the map tiers the left margin is the atlas's: the
    // tier's name as a leaf header, the map modes as a capsule row, the key
    // folded beneath. Hidden on every other tier (body.cm-map-tier, CSS).
    this.atlas = document.createElement('div');
    this.atlas.className = 'atlas-leaf fo-frame';
    this.atlas.innerHTML =
      `<span class="fo-corner fo-corner-l">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r">${iconSvg('flourish')}</span>` +
      '<div class="al-head"><div class="al-kicker"></div><div class="al-title"></div>' +
      `<div class="fo-div"><span class="fo-ico">${iconSvg('lozenge')}</span></div>` +
      '<div class="al-sub"></div></div>' +
      '<div class="al-modes"></div><div class="al-acts"></div><div class="al-key"></div>';
    root.appendChild(this.atlas);
    // Find-me and your keep: the lord card folds to its ring on the map tiers,
    // which took the HUD's own pair with it. Same handlers, one logic.
    const acts = this.atlas.querySelector('.al-acts') as HTMLElement;
    for (const [icon, title, go] of [
      ['find-me', 'Go to my location', () => this.hud.findMe()],
      ['keep', 'Your keep', () => this.hud.goKeep()],
    ] as const) {
      const b = document.createElement('button');
      b.className = 'hud-findme';
      b.innerHTML = `<span class="fo-ico">${iconSvg(icon)}</span>`;
      b.title = title;
      b.addEventListener('click', go);
      acts.appendChild(b);
    }
    const returnBtn = document.createElement('button');
    returnBtn.type = 'button';
    returnBtn.className = 'al-return-btn';
    returnBtn.style.display = 'none';
    returnBtn.addEventListener('click', () => {
      if (this.returnBusy) return;
      const ov = window.__sovereign?.mapOverlay;
      if (ov?.active()) {
        if (ov.info()?.stale) {
          ov.commit();
          emitTutorialAction('return_from_map');
          this.hud.findMe();
          return;
        }
        this.returnBusy = true;
        void ov.returnToBase()
          .then((ok) => {
            if (ok) emitTutorialAction('return_from_map');
          })
          .finally(() => {
            this.returnBusy = false;
          });
      } else {
        this.hud.findMe();
      }
    });
    acts.appendChild(returnBtn);
    window.addEventListener('sovereign:map-overlay', ((e: CustomEvent<{
      active?: boolean;
      info?: { label?: string } | null;
    }>) => {
      const label = e.detail?.info?.label;
      if (e.detail?.active && label) {
        returnBtn.textContent = `Return to ${label}`;
        returnBtn.title = `Return straight to ${label} (Tab)`;
        returnBtn.style.display = '';
      } else {
        returnBtn.style.display = 'none';
      }
    }) as EventListener);
    this.atlasTitle = this.atlas.querySelector('.al-title') as HTMLElement;
    this.atlasKicker = this.atlas.querySelector('.al-kicker') as HTMLElement;
    this.atlasSub = this.atlas.querySelector('.al-sub') as HTMLElement;
    this.atlasKeyHost = this.atlas.querySelector('.al-key') as HTMLElement;
    this.mapModes = new MapModeControl(this.atlas.querySelector('.al-modes') as HTMLElement);
    // Idempotent: SceneManager calls setMapTier as a switch BEGINS (the single
    // source of truth); this event only reconciles after the tier is settled.
    const markTier = (): void => this.setMapTier(window.__sovereign?.tier?.() ?? '');
    window.addEventListener('sovereign:tier', markTier);
    this.floors = new FloorControl(root);
    this.walls = new WallModeControl(root);
    this.bubbles = new SpeechBubbles(root);
    this.pips = new AvatarPips(root);
    this.dialogue = new DialoguePanel(root);
    // Under #ui with the parley it stands beside (the UI-scale zoom).
    this.chamber = new CouncilChamberWindow(root);
    this.dialogue.setChamber(this.chamber);
    this.hearing = new MootHearingWindow(root); // ...and the moot hearing, the same way (C5i)
    this.dialogue.setHearing(this.hearing);
    // THE WARNING SITS OVER THE PEN. The panel builds its whole DOM in its
    // constructor, so the input row is already here; mounting once from
    // outside keeps DialoguePanel ignorant of the editor entirely. One mount
    // serves the parley box AND the solo deed scene — they are the same row.
    try {
      const inputRow = root.querySelector('.dlg-inputrow') as HTMLElement | null;
      if (inputRow?.parentElement) {
        mountEditorWarning(inputRow.parentElement, { before: inputRow });
      }
    } catch {
      /* a missing warning must never cost the overlay its boot */
    }
    this.card = new CharacterCard(root);
    this.card.close();
    this.contextMenu = new ContextMenu(root);
    this.radial = new RadialMenu(root);

    // THE CHRONICLE, right margin: a leaf header, the gloss (the notices
    // that wait), then the toasts. It shows itself only while it has a line
    // to show (CSS :has), and lends its margin to a parley or the route dock.
    this.feed = document.createElement('div');
    this.feed.className = 'events-feed';
    this.feed.innerHTML =
      '<div class="chron-head"><span class="chron-kicker">Chronicle</span>' +
      `<span class="fo-div"><span class="fo-ico">${iconSvg('lozenge')}</span></span></div>` +
      '<div class="chron-gloss"></div><div class="chron-toasts"></div>';
    this.gloss = this.feed.querySelector('.chron-gloss') as HTMLElement;
    this.toasts = this.feed.querySelector('.chron-toasts') as HTMLElement;
    root.appendChild(this.feed);

    this.hud = new HUDBar(root, this.card, (text) => this.pushEvent(text), {
      // the moot morning: a notice that waits in the margin, no buttons
      push: (text, key) => this.pushPrompt(text, [], key),
      clear: (key) => this.clearPrompt(key),
    });
    // The sky sits on the plaque, beside the date.
    this.hud.clockEl.appendChild(this.weather);
    // When the chronicle's margin comes back, the count it kept goes.
    new MutationObserver(() => {
      if (!this.chronicleYielded() && this.unread) {
        this.unread = 0;
        this.hud.setUnread(0);
      }
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
    // Opening the Journal reads the set-aside lines: the count starts again.
    window.addEventListener('sovereign:journal-read', () => { this.unread = 0; });
    this.waitPicker = new WaitPicker(root);
    this.tripPlanner = new RoutePlannerPanel(root);
    this.muster = new MusterPanel(root);
    this.letters = new LetterPanel(root);
    // VISITS (11-05): the calendar's "Invite someone on this day" - a fresh letter
    // with a visit set for that day (CalendarSheet -> HUDBar -> here)
    window.addEventListener('sovereign:visit-invite', (e) => {
      const iso = (e as CustomEvent<{ iso?: string }>).detail?.iso;
      if (iso) this.letters.openCompose({ visitIso: iso });
    });
    this.span = new SpanBook(root);
    this.coffers = new LedgerPanel(root);
    this.military = new MilitaryPanel(root);
    this.rulers = new RulersPanel(root);
    this.towns = new TownsPanel(root);
    this.council = new CouncilPanel(root);
    this.prisoners = new PrisonersPanel(root);
    this.matters = new MattersWindow(root);
    this.dialogue.setMatters(this.matters); // the parley's book docks the same window
    this.deeds = new DeedsPanel(root);
    // crime-flow D4: the Deeds book's case pages arm the live talk's chips exactly as the
    // docked Matters view does (the same onArm), and learn whom the talk addresses from the
    // same setTalk the parley already calls on the Matters window.
    this.deeds.onArm = (t) => this.matters.onArm(t);
    {
      const mwTalk = this.matters.setTalk.bind(this.matters);
      this.matters.setTalk = (cid: string, armed: string): void => {
        mwTalk(cid, armed);
        this.deeds.setTalk(cid, armed);
      };
    }
    this.intrigue = new IntriguePanel(root);
    this.trade = new TradePanel(root);
    this.marketBoard = new MarketBoardPanel(root);
    this.journeyBar = new JourneyBar(root);
    this.warBar = new WarBar(root);
    this.warField = new WarFieldScenes();
    this.warLeaguer = new WarFieldScenes();
    this.gatheringRunner = new WarFieldScenes();
    this.tournamentFolio = new TournamentFolio(root);
    this.idleMonitor = new IdleMonitor(root);
    this.tokenMeter = new TokenMeter(root);
    this.llmNotice = new LlmNotice(root);
    this.note = new NotePopup(root);
    this.rest = new RestPopup(root);
    this.fight = new FightStrip(root);
    this.dialogue.fightHandler = (r, first) => {
      this.fight.apply(r);
      if (first && r.ok && r.state && !r.ended) this.fight.move(first);
    };
    this.bodySearch = new BodySearch(root);
    const guideBtn = document.createElement('button');
    guideBtn.type = 'button';
    guideBtn.className = 'hud-guide-btn';
    guideBtn.textContent = '?';
    guideBtn.title = 'Royal Codex & Guide (F1 / ?)';
    guideBtn.setAttribute('aria-label', 'Royal Codex and Guide');
    guideBtn.addEventListener('click', () => this.tutorial.codex.open({ tab: 'guide' }));
    this.hud.clockEl.appendChild(guideBtn);
    this.wireTutorialHooks();

    this.veil = document.createElement('div');
    this.veil.className = 'veil';
    this.veil.innerHTML =
      '<div class="veil-title">Project Sovereign</div><div class="veil-rule"></div>' +
      '<div class="veil-status"></div>';
    root.appendChild(this.veil);
    this.veilStatus = this.veil.querySelector('.veil-status') as HTMLElement;

    // The end of a life sits above even the veil; detectors converge here
    // (tick payloads, HUD boot refresh after a browser reload).
    this.gameOverScreen = new GameOverScreen(root);
    window.addEventListener('sovereign:gameover', ((e: CustomEvent<GameOverPayload>) => {
      this.showGameOver(e.detail ?? {});
    }) as EventListener);
    // ...and where it used to fall, the next life (Epic A, The Heir).
    this.successionScreen = new SuccessionScreen(root);
    window.addEventListener('sovereign:succession', ((e: CustomEvent<SuccessionPayload>) => {
      if (e.detail) this.showSuccession(e.detail);
    }) as EventListener);

    // A reply carrying the lord's bars from somewhere with no handle on this
    // overlay (the room walk, inside BackendAPI). The direct applyNeeds calls
    // elsewhere stay exactly as they are — this is the door for the rest.
    window.addEventListener('sovereign:needs', ((e: CustomEvent<unknown>) => {
      this.applyNeeds(e.detail);
    }) as EventListener);
  }

  private showGameOver(p: GameOverPayload): void {
    this.gameOver = true;
    this.cancelWait = true;
    this.gameOverScreen.show(p);
  }

  /** The lord died and the seat waits on the player. The server holds the
   *  clock until he takes it up, so ticks and waits stop here as they do at
   *  game over; taking up the seat reloads the client for the new lord. */
  private showSuccession(p: SuccessionPayload): void {
    this.gameOver = true;
    this.cancelWait = true;
    this.successionScreen.show(p);
  }

  /** A far town is being built (JourneyBar.raiseAhead, SettlementTier): the world must not
   *  tick under the build, so Wait and "a minute" do nothing until it is done. */
  private raisingTown(): boolean {
    return document.body.classList.contains('town-raising');
  }

  /** Status line on the veil ("Approaching the gates…") — null hides it. */
  setVeilStatus(text: string | null): void {
    this.veilStatus.textContent = text ?? '';
    this.veilStatus.classList.toggle('veil-status-live', !!text);
  }

  /** Wire the HUD bar (Wait, Satchel, live identity) once the API exists. */
  connectTick(api: BackendAPI): void {
    this.apiRef = api;
    this.hud.connect(api);
    this.successionScreen.connect(api);
    this.card.connect(api, (text) => this.pushEvent(text));
    this.dialogue.connect(api); // the rail's portrait URLs
    this.chamber.connect(api, (text) => this.pushEvent(text));
    this.hearing.connect(api, (text) => this.pushEvent(text));
    // The same faces, in the world: beside the name in a speech bubble, and
    // over the head of anyone who has been painted.
    this.bubbles.setPortraitBase(api.base);
    this.pips.setPortraitBase(api.base);
    this.tripPlanner.connect(api, (text) => this.pushEvent(text));
    this.muster.connect(api, (text) => this.pushEvent(text));
    this.letters.connect(api, (text) => this.pushEvent(text));
    // ORDERS TRAVEL (user 11-26): an order whose officer is elsewhere is a sealed note to him -
    // the composer over the page it came from (which stays as it was), the order attached as a
    // matter's answer is; a letter set aside for the Matters window takes it as answerByLetter does.
    setOrderComposer((a) => {
      if (this.letters.isParked()) this.letters.resumeCompose(a);
      else this.letters.openCompose({ to: a.cid, answering: a });
    });
    this.coffers.connect(api, (text) => this.pushEvent(text));
    this.span.connect({
      api,
      letters: this.letters,
      openCouncil: () => this.council.open(),
      openEconomy: () => this.coffers.open(),
      openMilitary: () => void this.military.open(),
      openDeed: (deedId: string) => this.deeds.open({ deedId }),
      setClock: (date, time) => this.setClock(date, time),
      pushEvent: (text) => this.pushEvent(text),
      claimClock: () => this.claimClock(),
      releaseClock: () => this.releaseClock(),
    });
    this.trade.connect(api, (text) => this.pushEvent(text));
    this.marketBoard.connect(api);
    this.hud.coffersBtn.addEventListener('click', () => this.coffers.toggle());
    this.military.connect(api, (text) => this.pushEvent(text));
    this.hud.warBtn.addEventListener('click', () => this.military.toggle());
    this.connectStatecraftWindows(api);
    this.journeyBar.connect(api, this.dialogue, this.hud, (text) => this.pushEvent(text), this);
    this.warField.connect(api, this.dialogue, (text) => this.pushEvent(text));
    const onSceneFight = (fight: import('../net/BackendAPI').FightState | null): void => {
      const me = fight ? Object.values(fight.fighters).find((f) => f.is_player) : null;
      if (fight) this.fight.apply({ ok: true, state: fight, lines: [], ended: !!fight.ended, player_died: !!(fight.ended && me?.dead) });
      else void this.fight.sync();
      void this.hud.refresh();
    };
    this.warLeaguer.connect(api, this.dialogue, (text) => this.pushEvent(text), (action, words) => api.warLeaguerAct(action, words), onSceneFight);
    this.warBar.connect(api, this.warField, this.warLeaguer, (text) => this.pushEvent(text));
    this.gatheringRunner.connect(api, this.dialogue, (text) => this.pushEvent(text), (a, w) => this.warBar.actGathering(a, w), onSceneFight);
    this.tournamentFolio.connect(api, (text) => this.pushEvent(text));
    this.tournamentFolio.onStepIntoLists = () => void this.warBar.resumeGathering('tournament');
    this.warBar.connectGathering(this.gatheringRunner, () => this.tournamentFolio.open());
    this.idleMonitor.connect(api);
    this.tokenMeter.connect(api);
    this.llmNotice.connect(api);
    this.fight.connect(api, (text) => this.pushEvent(text), () => void this.hud.refresh());
    // A thing taken from the dead lands in his satchel and may be his new
    // blade: the HUD (the Draw wedge reads it) and an open satchel re-read.
    this.bodySearch.connect(api, (text) => this.pushEvent(text), () => {
      void this.hud.refresh();
      window.dispatchEvent(new Event('sovereign:inventory'));
    });
    this.hud.waitBtn.addEventListener('click', () => {
      if (this.waiting) {
        this.cancelWait = true; // mid-wait, the button is the brake
        return;
      }
      if (this.raisingTown()) return;
      this.openWaitMenu(api);
    });
    this.hud.spanBtn.addEventListener('click', () => {
      if (this.ticking || this.waiting || this.gameOver || this.raisingTown()) return;
      const b = document.body.classList;
      if (b.contains('journey-party')) {
        this.pushEvent('(You are on the road — use the travel bar instead.)');
        return;
      }
      if (b.contains('parley-dock-right') || b.contains('parley-dock-left')) {
        this.pushEvent('(Finish your parley before keeping a span.)');
        return;
      }
      if (this.fight.live) {
        this.pushEvent('(You cannot keep a span while a fight is under way.)');
        return;
      }
      void this.span.openIntent(7);
    });
    // Space outside parley spends a quiet single minute of the world.
    this.hud.onQuickMinute = () => {
      if (this.ticking || this.waiting || this.gameOver || this.raisingTown()) return;
      void this.runTick(api, 1);
    };
    this.hud.satchelBtn.addEventListener('click', () => void this.openSatchel(api));
    // Something came into the satchel from outside it (a forage, a catch in the
    // wild — Open Country phase 6): an open satchel re-reads in place. Only the
    // satchel's own card is redrawn, never a soul's dossier that happens to be up.
    window.addEventListener('sovereign:inventory', () => {
      const t = this.card.shownTitle();
      if (t === 'Satchel' || t === 'Satchel · Mail') void this.openSatchel(api, false);
    });
    window.addEventListener('sovereign:coat-changed', () => {
      watchDressing(api);
      if (this.card.shownTitle() === 'Satchel') void this.openSatchel(api, false);
    });
    window.addEventListener('sovereign:presence', ((e: CustomEvent<{
      room_id?: string | null;
      player?: { id?: string } | null;
      npcs?: { id: string; name?: string | null; display_name?: string | null; unidentified?: boolean }[];
    }>) => {
      const d = e.detail;
      const pid = d?.player?.id || this.hud.playerId || this.livePresence.playerId;
      this.livePresence = {
        roomId: typeof d?.room_id === 'string' ? d.room_id : '',
        playerId: pid,
        npcs: (d?.npcs ?? [])
          .filter((n) => !!n.id && n.id !== pid)
          .map((n) => ({
            id: n.id,
            label: visibleRoomLabel(n),
            unidentified: n.unidentified === true,
          })),
      };
      if (this.roomDesk.roomId !== this.livePresence.roomId) this.roomDesk = { roomId: this.livePresence.roomId, hasDesk: false };
      if (this.card.shownTitle() === 'Satchel' && this.satchelWitchOpen) {
        void this.openSatchel(api, false);
      }
    }) as EventListener);
    window.addEventListener('sovereign:room-desk', ((e: CustomEvent<{ roomId?: string; hasDesk?: boolean }>) => {
      this.roomDesk = { roomId: e.detail?.roomId ?? '', hasDesk: !!e.detail?.hasDesk };
      if (this.card.shownTitle() === 'Satchel') void this.openSatchel(api, false);
    }) as EventListener);
    window.addEventListener('sovereign:witch-changed', () => this.syncWitchStatus(true));
    window.addEventListener('sovereign:tier', () => {
      if (!this.witchStatusChecked && window.__sovereign?.ready) {
        this.syncWitchStatus();
      }
    });
  }

  /** Fetch `/api/witch/status` so the spoiler-gated Codex entry reflects live status. */
  syncWitchStatus(force = false): void {
    if (!this.apiRef || (this.witchStatusChecked && !force)) return;
    this.witchStatusChecked = true;
    void this.apiRef.getWitchStatus().then((r) => {
      if (r?.ok && r.is_witch) {
        this.hasWitchcraftFlag = true;
        this.tutorial.controller.refreshContextFlags();
      }
    }).catch(() => {
      this.witchStatusChecked = false;
    });
  }

  private isWitchPanelVisible(): boolean {
    const el = document.querySelector<HTMLElement>('.wd-witch');
    return !!el && el.style.display !== 'none' && !el.hidden;
  }

  private wireTutorialHooks(): void {
    const tut = this.tutorial.controller;
    const hit = (action: TutorialActionKind, guideId?: string): void => {
      emitTutorialAction(action);
      if (guideId) tut.triggerContextual(guideId);
    };
    const afterOpen = <T extends object, K extends keyof T>(obj: T, key: K, fn: () => void): void => {
      const orig = obj[key] as unknown as (...args: unknown[]) => unknown;
      if (typeof orig !== 'function') return;
      (obj as Record<string, unknown>)[key as string] = (...args: unknown[]) => {
        const res = orig.apply(obj, args);
        fn();
        return res;
      };
    };

    afterOpen(this.matters, 'open', () => hit('open_matters'));
    afterOpen(this.council, 'open', () => hit('open_council', 'first_council_window'));
    afterOpen(this.coffers, 'open', () => hit('open_economy', 'first_economy'));
    afterOpen(this.deeds, 'open', () => hit('open_deeds', 'first_deeds'));
    afterOpen(this.intrigue, 'open', () => hit('open_intrigue', 'first_intrigue'));
    afterOpen(this.towns, 'open', () => hit('open_towns', 'first_towns_book'));
    afterOpen(this.military, 'open', () => hit('open_military', 'first_military'));
    afterOpen(this.military, 'openAt', () => hit('open_military', 'first_military'));
    afterOpen(this.span, 'openIntent', () => hit('open_span', 'first_span'));
    afterOpen(this.tripPlanner, 'open', () => hit('open_route_planner', 'first_route_planner'));
    for (const k of ['openHome', 'openCompose', 'openReader', 'openCarried', 'openPending'] as const) {
      afterOpen(this.letters, k, () => hit('open_letters', 'first_letters'));
    }
    afterOpen(this.tournamentFolio, 'open', () => hit('open_gathering', 'first_gathering'));
    afterOpen(this.gatheringRunner, 'begin', () => hit('open_gathering', 'first_gathering'));
    afterOpen(this.trade, 'open', () => emitTutorialAction('trade_or_inn'));
    afterOpen(this.marketBoard, 'open', () => emitTutorialAction('trade_or_inn'));
    afterOpen(this.radial, 'show', () => emitTutorialAction('world_interact'));
    afterOpen(this.tutorial.codex, 'open', () => this.syncWitchStatus());

    const origChamberFeed = this.chamber.feed.bind(this.chamber);
    this.chamber.feed = (st, canAct, parleyUp) => {
      const wasOpen = this.chamber.isOpen();
      origChamberFeed(st, canAct, parleyUp);
      if (!wasOpen && this.chamber.isOpen()) hit('open_council_chamber', 'first_council_chamber');
    };
    const origHearingFeed = this.hearing.feed.bind(this.hearing);
    this.hearing.feed = (st, parleyUp) => {
      const wasOpen = this.hearing.isOpen();
      origHearingFeed(st, parleyUp);
      if (!wasOpen && this.hearing.isOpen()) hit('open_moot_hearing', 'first_moot_hearing');
    };

    window.addEventListener(TUTORIAL_ACTION_EVENT, ((e: CustomEvent<TutorialActionEventDetail>) => {
      if (tut.snapshot.worldId === null) return;
      const k = e.detail?.kind;
      if (k === 'parley_open') tut.triggerContextual('first_parley');
      else if (k === 'enter_settlement') tut.triggerContextual('first_settlement');
      else if (k === 'toggle_sneak' && e.detail?.detail?.sneaking !== false) tut.triggerContextual('first_sneak');
    }) as EventListener);

    window.addEventListener('sovereign:witchcraft-open', () => {
      this.hasWitchcraftFlag = true;
      tut.refreshContextFlags();
      if (tut.snapshot.worldId !== null) tut.triggerContextual('first_witchcraft');
    });
    window.addEventListener('sovereign:settings', () => {
      tut.setTipsEnabled(settings.current.tutorialTips);
    });
  }

  /**
   * The windows of realm statecraft 2.3/2.4 — Realms & Rulers, the Council,
   * the Prisoners — and every door between them, the HUD, the Military book
   * and the Letters window's instrument tab.
   */
  private connectStatecraftWindows(api: BackendAPI): void {
    const push = (text: string): void => this.pushEvent(text);
    this.rulers.connect(api, push);
    this.council.connect(api, push);
    this.prisoners.connect(api, push);
    this.matters.connect(api, push);
    this.deeds.connect(api, push);
    this.intrigue.connect(api, push);

    // A soul's dossier over a book. The books are modal veils (z 70) and the
    // dossier lives in the float band below them, so while it is up the
    // books step down beneath it, and back up when it closes.
    // The Span's book (z 66) steps down too (bf1104c,
    // report 173107): a dossier opened from a letter read during the Span
    // fell under the Span book, which looked like the letter had closed.
    const books = (): HTMLElement[] => [...document.querySelectorAll<HTMLElement>('.fw-panel, .letter-panel, .bk-root.sb-root')];
    // bf1107 H-REQ-1: `tab` (the council's candidates: 'standing') opens the first card on that leaf
    const dossier = (cid: string, tab?: 'standing'): void => {
      for (const b of books()) b.style.zIndex = '44';
      const veil = document.querySelector<HTMLElement>('.char-card-veil');
      if (veil) {
        const mo = new MutationObserver(() => {
          if (veil.style.display !== 'none') return;
          for (const b of books()) b.style.zIndex = '';
          mo.disconnect();
        });
        mo.observe(veil, { attributes: true, attributeFilter: ['style'] });
      }
      const open = async (id: string, leaf?: 'standing'): Promise<void> => {
        this.card.showLoading('…');
        try {
          this.card.showDossier(await api.dossier(id), {
            onOpen: (next) => void open(next),
            youId: this.hud.playerId ?? undefined,
            tab: leaf,
          });
        } catch (err) {
          this.card.close();
          console.error('[statecraft] dossier failed:', err);
        }
      };
      void open(cid, tab);
    };
    const viewCounty = (id: string): void => {
      const s = window.__sovereign;
      if (s?.ready) void s.goto('county', { id });
    };
    // the council chamber's seats (bug inbox 11-30: "dossier buttons on these character cards")
    this.chamber.onDossier = (cid) => dossier(cid);
    this.hearing.onDossier = (cid) => dossier(cid); // crime-flow E6: the hearing's case file names

    this.rulers.links = {
      dossier,
      viewCounty,
      council: (o) => this.council.open({ seat: o.seat, kind: o.kind, target: o.target }),
    };
    this.council.links = {
      dossier,
      rulers: (ident) => this.rulers.open(ident),
      prisoners: () => this.prisoners.open(),
      matters: () => this.matters.open(),
      // deed reactions P6: a deed is cried from its own sheet
      deeds: () => this.deeds.open(),
    };
    this.prisoners.links = { dossier };
    // THE TOWNS BOOK (Living Towns): a head opens his dossier over it; the county's account
    // opens the Economy book on top of it.
    this.towns.connect(api, push);
    this.towns.links = { dossier, economy: () => this.coffers.open() };
    this.hud.townsBtn.addEventListener('click', () => this.towns.toggle());
    // THE DEEDS WINDOW (bug inbox 2026-10-20): a party's name opens their
    // dossier above it; the dossier's own Deeds button (CharacterCard) shuts
    // the card and comes back through the door below, re-filtering a window
    // that is already up.
    this.deeds.links = {
      dossier,
      // deed reactions P6: a match lives in Before You (the Deeds window
      // flags it); no herald sits - the Council window names one
      matters: (id) => this.matters.open({ id }),
      herald: () => this.council.open({ herald: true }),
    };
    this.hud.deedsBtn.addEventListener('click', () => this.deeds.toggle());
    // THE DEEDS TAB'S COUNT (deeds book review): the rows new to him since he
    // last closed the book. Read with the pulse's docket summary at most once
    // a game day, and again when a matter changes (sovereign:matters-changed);
    // never while the book is up; the book's own close sets it from what it read.
    this.deeds.onSeen = (n) => this.hud.setDeedsNew(n);
    let deedsDay: string | null = null;
    let deedsReading = false;
    const readDeedsNew = (force: boolean): void => {
      const lord = this.hud.playerId;
      const day = worldDateKey() ?? '';
      if (!lord || deedsReading || this.deeds.isOpen() || (!force && day === deedsDay)) return;
      deedsDay = day;
      deedsReading = true;
      api.deeds().then((v) => this.hud.setDeedsNew(freshDeedCount(v, lord)),
        (err) => console.warn('[deeds] the count of new deeds could not be read:', err))
        .finally(() => { deedsReading = false; });
    };
    (window as Window & { __sovereignOpenDeeds?: (about?: string, deedId?: string) => void })
      .__sovereignOpenDeeds = (about?: string, deedId?: string) => this.deeds.open({ about, deedId });
    // THE INTRIGUE BOOK (C5): its doors to the books its pages name, and the
    // doors INTO it from code with no handle on it (the dossier's Scheme
    // button, a ruler's known plots, the docket's foot link) by window event.
    this.intrigue.links = {
      dossier,
      matters: (id) => this.matters.open({ id }),
      letter: (id) => {
        this.intrigue.close();
        this.letters.openReader(id);
      },
      deeds: (deedId) => this.deeds.open({ deedId }),
      council: () => this.council.open({ seat: 'spymaster' }),
      // C6: what an agent or informer there has learned - the realm's sheet
      rulers: (tid) => this.rulers.open(tid),
      // C7: put a price on a secret by letter - the composer, to them
      write: (cid) => {
        this.intrigue.close();
        this.letters.openCompose({ to: cid });
      },
      // a strike drew steel: the strip takes the screen (it would on the
      // next HUD read; this does not wait for it)
      fight: () => {
        void this.fight.sync();
        void this.hud.refresh();
      },
    };
    this.hud.intrigueBtn.addEventListener('click', () => this.intrigue.toggle());
    window.addEventListener('sovereign:open-intrigue', ((e: CustomEvent<{
      plot?: string; target?: string; name?: string; leaf?: 'plots' | 'spies';
    } | undefined>) => {
      const d = e.detail ?? {};
      this.intrigue.open({
        plot: d.plot ?? null,
        target: d.target ? { cid: d.target, name: d.name ?? '' } : null,
        leaf: d.leaf,
      });
    }) as EventListener);
    // bf1107 H-REQ-3: a dossier's Write button - the composer, addressed to them
    window.addEventListener('sovereign:open-letter', ((e: CustomEvent<{ to?: string } | undefined>) => {
      const to = e.detail?.to;
      if (to) this.letters.openCompose({ to });
    }) as EventListener);
    // a letter's writer, opened from the Letters window (report 20261103-233715)
    this.letters.links = {
      dossier,
      // bf1105 (user 11-04): a letter's matters are weighed in the Matters window, which tells
      // all of each; the letter is set aside and opens again with the answer added
      answerInMatters: (o) => {
        this.letters.close();
        this.matters.openAnswering(o);
      },
      // bf1104d (user 11-04): "a button to go to the matters page ... that exact matter" -
      // Before You opens over the letter at that card (the last book in the DOM is on top)
      openMatter: (id) => this.matters.open({ id }),
    };
    this.matters.links = {
      dossier,
      council: () => this.council.open(),
      // a deed he knows: its sheet in the Deeds window, over the Matters window (Escape comes back)
      deeds: (deedId) => this.deeds.open({ deedId: deedId ?? null }),
      // deed reactions P6: a match told by letter - the composer, to them,
      // the match attached (the docket steps aside for the Letters window)
      letter: (cid, iid) => {
        this.matters.close();
        this.letters.openCompose({ to: cid, contract: iid });
      },
      // bf1104 WP-A (user 11-04): a decision is WRITTEN to the matter's person - the
      // composer, to them, the answer attached and its line set down; nothing is done
      // until he seals it, and it holds when the letter arrives.
      answerByLetter: (a) => {
        this.matters.close();
        // bf1105: a letter set aside to weigh its matters takes the answer and opens again as
        // he left it; otherwise a new letter to the matter's person, as before
        if (this.letters.isParked()) this.letters.resumeCompose(a);
        else this.letters.openCompose({ to: a.cid, answering: a });
      },
      backToLetter: () => {
        if (this.letters.isParked()) this.letters.resumeCompose();
      },
      // a statecraft instrument is answered on its own page, with a line beneath the seal
      pending: (instId) => {
        this.matters.close();
        this.letters.openPending(instId);
      },
      // A matter's own book: the full record behind its one line.
      source: (source, m) => {
        // The book takes over from the docket: the Moot Roll is a HUD panel and
        // opened UNDER the docket window (user, 2026-10-19).
        this.matters.close();
        if (source === 'finance') this.coffers.open();
        else if (source === 'statecraft') {
          if (m.id.startsWith('inst:')) this.letters.openPending(m.id.slice(5));
          else this.letters.openHome();
        } else if (source === 'justice') this.hud.openMoot();
        else if (source === 'dungeon') this.prisoners.open();
        else if (source === 'military') void this.military.open();
        else if (source === 'intrigue') {
          const pid = (m as { ref?: { plot_id?: unknown } }).ref?.plot_id;
          this.intrigue.open({ plot: typeof pid === 'string' ? pid : null });
        } else if (source === 'spies') this.intrigue.open({ leaf: 'spies' });
        // C7: a demand on him - the Leverage bucket, at that demand
        else if (source === 'blackmail') {
          const bm = (m as { ref?: { bm_id?: unknown } }).ref?.bm_id;
          this.intrigue.open({ lev: typeof bm === 'string' ? `on:${bm}` : null });
        }
        else if (source === 'envoys') this.council.open({ envoys: true });
      },
    };
    this.hud.onMatters = () => this.matters.toggle();
    // THE DOCKET'S SUMMARY rides every pulse (BackendAPI.idlePulse raises it):
    // ONE gloss card, never one per matter (the gloss has no cap and no
    // scroll), and the HUD Council tab's count of what falls due this week.
    // Dismissing the card holds until the docket grows or something new falls
    // due — the signature is kept per viewer, so it survives a reload.
    window.addEventListener('sovereign:matters', ((e: CustomEvent<MattersSummary>) => {
      this.applyMattersSummary(e.detail);
      readDeedsNew(false);
    }) as EventListener);
    window.addEventListener('sovereign:matters-changed', () => readDeedsNew(true));
    // The council strip's matter card, the calendar: open the docket at one.
    window.addEventListener('sovereign:open-matters', ((e: CustomEvent<{ id?: string; agenda?: boolean } | undefined>) => {
      this.matters.open({ id: e.detail?.id, agenda: e.detail?.agenda });
    }) as EventListener);
    this.military.links = {
      council: (o) => this.council.open({ seat: o.seat, kind: o.kind }),
      prisoners: (cid) => this.prisoners.open(cid),
      // Realm Statecraft 3.4 & Pillar 4: "Call an ally", "Send a warning", or jump to a realm sheet.
      rulers: (o) => {
        if (o.form) this.rulers.openDiplomacy(o);
        else this.rulers.open(o.tid);
      },
      // Knights epic: the Knights leaf's names open a soul's dossier over the book.
      dossier,
    };
    // Realm Statecraft 3.4 (Argon F14): every other door to the wave-3 forms
    // rides a window event, from code that holds no handle on the window —
    // the dossier's "Seek a match", the talk's Statecraft group.
    window.addEventListener('sovereign:seek-match', ((e: CustomEvent<{ cid?: string } | undefined>) => {
      this.rulers.openDiplomacy({ form: 'match', ours: e.detail?.cid });
    }) as EventListener);
    window.addEventListener('sovereign:statecraft-form', ((e: CustomEvent<{
      form?: 'match' | 'alliance'; house?: string; name?: string;
    } | undefined>) => {
      const d = e.detail ?? {};
      if (!d.form) return;
      this.rulers.openDiplomacy({
        form: d.form, tid: d.house || null,
        talk: d.house ? { name: d.name ?? 'them', house: d.house } : undefined,
      });
    }) as EventListener);
    this.hud.councilBtn.addEventListener('click', () => this.council.toggle());
    this.hud.realmsBtn.addEventListener('click', () => this.rulers.toggle());
    // Doors from code that holds no handle on the windows (the HUD's war
    // slide-out, the bench).
    window.addEventListener('sovereign:open-prisoners', ((e: CustomEvent<{ cid?: string } | undefined>) => {
      this.prisoners.open(e.detail?.cid);
    }) as EventListener);

    // The Letters window's instrument tab: each instrument by its own door.
    installInstrumentComposer({
      peace: (warId) => this.military.openAt({ tab: 'wars', peaceWar: warId }),
      declare: (cb, top) => this.military.openAt({ tab: 'claims', compose: { cb, top } }),
      council: (o) => this.council.open(o),
      rulers: (o) => this.rulers.openDiplomacy(o),
      closeLetters: () => this.letters.close(),
    });
  }

  /** The docket's summary → the one gloss card and the HUD's count. */
  private applyMattersSummary(s: MattersSummary | null | undefined): void {
    if (!s) return;
    this.hud.setMattersDue(s.due_soon);
    this.council.setDueSoon(s.due_soon);
    const KEY = 'sovereign.matters.dismissed';
    const sig = `${s.count}|${s.due_soon}`;
    const store = (v: string | null): void => {
      try {
        if (v === null) window.localStorage.removeItem(KEY);
        else window.localStorage.setItem(KEY, v);
      } catch {
        /* storage unavailable: dismissal lasts this sitting only */
      }
    };
    if (s.count <= 0) {
      // A cleared docket forgets the dismissal: the next matter is news.
      store(null);
      this.clearPrompt('matters');
      return;
    }
    let dismissed = '';
    try {
      dismissed = window.localStorage.getItem(KEY) ?? '';
    } catch {
      /* storage unavailable: the card simply shows */
    }
    // Held while the docket is no bigger and nothing more falls due than when
    // the lord set the card aside. As matters are settled the mark comes DOWN
    // with them (Argon W2), so a new one after a quiet spell shows again.
    if (dismissed) {
      const [c, d] = dismissed.split('|').map((x) => Number(x) || 0);
      if (s.count <= c && s.due_soon <= d) {
        if (s.count < c || s.due_soon < d) store(sig);
        this.clearPrompt('matters');
        return;
      }
    }
    const n = s.count === 1 ? 'One matter waits on you' : `${s.count} matters wait on you`;
    const soon = s.due_soon
      ? s.due_soon === 1
        ? ' — one falls due within the week.'
        : ` — ${s.due_soon} fall due within the week.`
      : '.';
    const text = `${n}${soon}`;
    const shown = this.feed.querySelector<HTMLElement>('.event-prompt[data-prompt-key="matters"] .prompt-text');
    if (shown && shown.textContent === text) return; // the same card: leave it be
    this.pushPrompt(
      text,
      [{ label: 'Open the docket', onPick: () => this.matters.open() }],
      'matters',
      () => store(sig),
    );
  }

  /** Seat a folio icon at the head of the action button the card just gained
   *  (CharacterCard.addAction takes a label only, and the dossier stays as it is). */
  private iconLastAction(icon: string): void {
    const btns = document.querySelectorAll('.cc-action');
    const btn = btns[btns.length - 1];
    if (!btn) return;
    const ic = document.createElement('span');
    ic.className = 'fo-ico';
    ic.innerHTML = iconSvg(icon);
    btn.prepend(ic);
  }

  /**
   * The satchel. Duplicate names aggregate into a count ("Tallow Candle ×3");
   * the lord's lights group by name AND state, so a lit candle and two unlit
   * ones are two rows, each saying its state in words and offering "Light it"
   * / "Put it out" on its own row (room lighting, WP-INV). `loading` false
   * re-renders in place after a light was lit or put out.
   */
  private async openSatchel(api: BackendAPI, loading = true): Promise<void> {
    if (loading) {
      this.satchelMailOpen = false;
      this.satchelWitchOpen = null;
      this.card.showLoading('Satchel');
    }
    // A fresh opening forgets the last sitting's line (one still passing keeps it).
    if (loading && !this.satchelBookNote?.busy) this.satchelBookNote = null;
    try {
      // The books he may sit to (Q3) and carried winter coat ride beside the satchel's read;
      // an older server, or a failure, simply omits them cleanly.
      const [inv, shelf, wd] = await Promise.all([
        api.inventory('player'),
        api.books().catch(() => null),
        api.getWardrobe().catch(() => null),
      ]);
      if (inv.notice) this.pushEvent(inv.notice);
      const rows: SheetRow[] = [{ label: 'Coin', value: fmtLSD(inv.gold) }];
      const books = new Map<string, ReadableBook>((shelf?.ok ? shelf.books : []).map((b) => [b.item_id, b]));
      // THE RING (inn & arrival, user 11-12: "should keys be on a keyring so as
      // to not flood the satchel?"): every key is its own item (one may be
      // given, stolen or demanded back alone), but the satchel shows ONE row,
      // opened to the list on demand.
      const keyItems = inv.items.filter((i) => i.bonus === 'key');
      const isStatecraftBook = (i: InventoryItem): boolean => i.bonus === 'statecraft_book' || (() => { try { return !!i.blob && JSON.parse(i.blob)?.kind === 'statecraft_book'; } catch { return false; } })();
      const statecraftBooks = inv.items.filter(isStatecraftBook) as (InventoryItem & { book_type?: string })[];
      // A book he may read has its own row (its progress and its Read), never a merged count.
      const generalItems = inv.items.filter((i) => !i.id.startsWith('ltr_') && i.bonus !== 'key'
        && !books.has(i.id) && !isStatecraftBook(i));
      const letterItems = inv.items.filter((i) => i.id.startsWith('ltr_'));
      if (this.satchelMailOpen) {
        const mailRows: SheetRow[] = [{
          label: 'Satchel',
          value: `${letterItems.length} / 10 letters carried`,
          actions: [{ label: '← Back to Satchel', onClick: () => { this.satchelMailOpen = false; void this.openSatchel(api, false); } }],
        }];
        if (!letterItems.length) {
          mailRows.push({ label: '(none)', value: 'You carry no letters on your person.' });
        } else {
          for (const item of letterItems) {
            const m = item.letter_meta;
            const who = m ? (m.dir === 'out' ? `To ${m.recipient}` : `From ${m.sender}`) : item.name;
            const info = m ? [m.date, m.sealed ? 'sealed' : 'opened'].filter(Boolean).join(' · ') : '';
            mailRows.push({
              label: who,
              value: info,
              actions: [{ label: 'Read', onClick: () => { this.card.close(); this.letters.openReader(item.id, 'satchel'); } }],
            });
          }
        }
        this.card.showRows('Satchel · Mail', mailRows);
        this.card.addAction('Open Mail Folio', () => this.letters.openCarried());
        this.iconLastAction('letter');
        return;
      }
      if (keyItems.length) {
        rows.push({
          label: 'Ring of Keys',
          value: `${keyItems.length} key${keyItems.length > 1 ? 's' : ''}`,
          actions: [{
            label: this.satchelRingOpen ? 'Close the ring' : 'Look',
            onClick: () => { this.satchelRingOpen = !this.satchelRingOpen; void this.openSatchel(api, false); },
          }],
        });
        if (this.satchelRingOpen) {
          for (const k of [...keyItems].sort((a, b) => a.name.localeCompare(b.name))) {
            let kb: { room_id?: string; issuer?: string } = {};
            try { kb = typeof k.blob === 'string' ? JSON.parse(k.blob) : (k.blob ?? {}); } catch { kb = {}; }
            // CHANGE THE LOCK (W2c): a door of his own keep — every older key
            // to it (a stolen one, a copy) goes dead; he is cut a new one.
            const actions: NonNullable<SheetRow['actions']> = kb.issuer === 'office' && kb.room_id
              ? [{
                  label: 'Change the lock',
                  title: 'Have the smith refit this lock: every other key to it goes dead',
                  onClick: () => void api.changeLock(kb.room_id as string)
                    .then((r) => this.pushEvent(r.ok ? '(The lock is refitted; the old keys to it turn nothing now.)'
                                                    : `(${r.reason ?? 'It cannot be done just now.'})`))
                    .finally(() => {
                      window.dispatchEvent(new CustomEvent('sovereign:keys-changed'));
                      void this.openSatchel(api, false);
                    }),
                }]
              : [];
            rows.push({ label: `· ${k.name}`, value: '', actions });
          }
        }
      }

      const playerId = inv.character_id || this.hud.playerId || this.livePresence.playerId || '';
      const roomId = this.livePresence.roomId;
      const roomTargets = this.livePresence.npcs.filter((n) => n.id && n.id !== playerId);
      const groups = new Map<string, { item: InventoryItem; ids: string[]; witch: ParsedWitchItem | null }>();
      for (const item of generalItems) {
        const w = parseWitchItem(item);
        // Placed or steeping witch items live in the room/station, not carried in the satchel.
        if (w && (w.placed || w.inStation)) continue;
        // Food is its own row, by what it fills: the Eat button must name an
        // item that IS food, and two goods of one name need not both be.
        const key = item.light
          ? `light|${item.name}|${item.light.lit ? 'lit' : 'unlit'}|${item.light.words}`
          : w
            ? `witch|${w.craft}|${w.activeWard ? '1' : '0'}|${w.sympathetic ? '1' : '0'}|${w.fullMoon ? '1' : '0'}|${w.boundTo}`
            : `item|${item.name}|${item.food ?? ''}`;
        const g = groups.get(key);
        if (g) g.ids.push(item.id);
        else groups.set(key, { item, ids: [item.id], witch: w });
      }
      if (this.satchelWitchOpen && !groups.has(this.satchelWitchOpen.key)) {
        this.satchelWitchOpen = null;
      }
      for (const [gKey, { item, ids, witch }] of groups.entries()) {
        const label = ids.length > 1 ? `${item.name} ×${ids.length}` : item.name;
        const st = item.light;
        if (st) {
          const actions: NonNullable<SheetRow['actions']> = [];
          if (st.can_snuff) {
            actions.push({ label: 'Put it out', onClick: () => void this.carryLight(api, ids[0], 'snuff') });
          } else if (st.can_light) {
            actions.push({ label: 'Light it', onClick: () => void this.carryLight(api, ids[0], 'light') });
          }
          rows.push({ label, value: st.words, actions });
        } else if (witch) {
          const itemId = ids[0];
          const actions: NonNullable<SheetRow['actions']> = [];
          const isOpenMode = (m: 'deliver' | 'place'): boolean =>
            this.satchelWitchOpen?.key === gKey && this.satchelWitchOpen.mode === m;
          const toggleMode = (m: 'deliver' | 'place'): void => {
            this.satchelWitchOpen = isOpenMode(m) ? null : { key: gKey, mode: m };
            void this.openSatchel(api, false);
          };
          if (SELF_USE_CRAFTS.has(witch.craft)) {
            actions.push({
              label: 'Drink',
              title: `Use ${item.name} yourself`,
              onClick: () => void this.deliverWitchFromSatchel(api, itemId, item.name, witch.craft, playerId, null, roomId, false),
            });
          } else if (witch.craft === 'ward_charm' && !witch.activeWard) {
            actions.push({
              label: 'Wear',
              title: 'Keep this ward upon your person against hexes',
              onClick: () => void this.deliverWitchFromSatchel(api, itemId, item.name, witch.craft, playerId, null, roomId, false),
            });
          }
          if (DELIVER_CRAFTS.has(witch.craft)) {
            const dLbl = isOpenMode('deliver')
              ? 'Close'
              : witch.craft === 'slow_poison'
                ? 'Slip…'
                : COVERT_SLIP_CRAFTS.has(witch.craft)
                  ? 'Deliver…'
                  : 'Offer…';
            actions.push({
              label: dLbl,
              title: 'Choose someone present in this room',
              onClick: () => toggleMode('deliver'),
            });
          }
          if (PLACE_CRAFTS.has(witch.craft)) {
            actions.push({
              label: isOpenMode('place') ? 'Close' : 'Place in room',
              title: 'Hide or set this in the current chamber',
              onClick: () => toggleMode('place'),
            });
          }
          actions.push({
            label: witch.craft === 'hex_poppet' ? 'Burn / Destroy' : 'Destroy',
            title: 'Destroy this witching item immediately',
            onClick: () => void this.destroyWitchFromSatchel(api, itemId, item.name),
          });
          rows.push({ label, value: witchItemDetail(item, witch), actions });
          if (isOpenMode('deliver')) {
            if (!roomTargets.length) {
              rows.push({ label: '· No one else here', value: 'Must share a room to deliver' });
            } else {
              for (const s of roomTargets) {
                const sLabel = visibleRoomLabel({ id: s.id, display_name: s.label, unidentified: s.unidentified });
                const subActions: NonNullable<SheetRow['actions']> = [];
                if (witch.craft !== 'slow_poison') {
                  subActions.push({
                    label: 'Offer',
                    title: `Offer ${item.name} openly to ${sLabel}`,
                    onClick: () => void this.deliverWitchFromSatchel(api, itemId, item.name, witch.craft, s.id, sLabel, roomId, false),
                  });
                }
                if (COVERT_SLIP_CRAFTS.has(witch.craft)) {
                  subActions.push({
                    label: 'Slip covertly',
                    title: `Slip ${item.name} unseen (uses sneak & darkness)`,
                    onClick: () => void this.deliverWitchFromSatchel(api, itemId, item.name, witch.craft, s.id, sLabel, roomId, true),
                  });
                }
                rows.push({ label: `· ${sLabel}`, value: '', actions: subActions });
              }
            }
          } else if (isOpenMode('place')) {
            if (!roomId) {
              rows.push({ label: '· Nowhere to place it', value: 'Step inside a chamber first' });
            } else {
              rows.push({
                label: '· Place in room',
                value: 'Choose a spot',
                actions: [
                  {
                    label: 'Bedside',
                    title: 'Tuck beside the bed',
                    onClick: () => void this.placeWitchFromSatchel(api, itemId, item.name, roomId, 'bedside'),
                  },
                  {
                    label: 'Floor',
                    title: 'Set upon the floor',
                    onClick: () => void this.placeWitchFromSatchel(api, itemId, item.name, roomId, 'floor'),
                  },
                ],
              });
            }
          }
        } else {
          // EAT, exactly where the server says the item is food (`food` is the
          // hunger it fills; null for everything else). One bite of the stack.
          const actions: NonNullable<SheetRow['actions']> = [];
          if (item.food != null) {
            actions.push({
              label: 'Eat',
              title: 'Eat one — it eases your hunger',
              onClick: () => void this.eatFromSatchel(api, ids[0]),
            });
          }
          rows.push({
            label,
            value: `worth ${fmtLSD(item.value)}${item.bonus ? ` · ${item.bonus}` : ''}`,
            actions,
          });
        }
      }
      for (const sb of statecraftBooks) {
        let bt = sb.book_type ?? '';
        if (!bt && sb.blob) { try { bt = JSON.parse(sb.blob)?.book_type ?? ''; } catch { bt = ''; } }
        const kindWord = bt === 'hidden_tally' ? 'Private tally' : bt === 'rival_copy' ? 'Copied intel' : bt === 'muster_roll' ? 'Muster roll' : 'Steward’s ledger';
        const riskTip = 'Carrying exposes your books to theft on the road';
        const actions: NonNullable<SheetRow['actions']> = [{
          label: 'Inspect', title: riskTip,
          onClick: () => { this.card.close(); openBookInspectModal(api, sb.id, { title: sb.name, onOpenEconomy: () => this.coffers.open(), onOpenMilitary: () => void this.military.open() }); },
        }];
        if (roomId && this.roomDesk.hasDesk && this.roomDesk.roomId === roomId) {
          actions.push({
            label: 'Set on desk', title: `Set on desk · ${riskTip}`,
            onClick: () => void leaveBook(api, sb.id, roomId).then((r) => {
              this.pushEvent(`(${r.message || (r.ok ? `You set ${sb.name} upon the desk.` : (r.reason || 'Could not set it down.'))})`);
              window.dispatchEvent(new Event('sovereign:room-changed')); window.dispatchEvent(new Event('sovereign:inventory')); window.dispatchEvent(new Event('sovereign:tick')); void this.openSatchel(api, false);
            }).catch(() => this.pushEvent('(Could not set the book down just now.)')),
          });
        }
        rows.push({ label: sb.name, value: `${kindWord} · road theft risk`, actions });
      }
      // HIS BOOKS (Q3): each with how far he has read it, and Read while he may sit to it. A book a
      // servant holds for him here at the castle is listed too, said so. Never a skill number.
      const inTalk = this.dialogue.isOpen;
      for (const b of books.values()) {
        const held = !inv.items.some((i) => i.id === b.item_id);
        const note = this.satchelBookNote?.itemId === b.item_id ? this.satchelBookNote : null;
        const progress = b.state === 'read' ? 'Read through'
          : b.state === 'started' ? `${b.done} of ${b.sittings} sittings read`
            : `Unread · ${b.sittings} sittings`;
        const why = !b.can_read && b.state !== 'read' && b.reason ? ` · ${b.reason.replace(/[.]\s*$/, '')}` : '';
        const bits = [progress, b.subject ? `on ${b.subject}` : '', held ? 'kept for you here' : ''].filter(Boolean);
        const actions: NonNullable<SheetRow['actions']> = [];
        if (b.can_read && !inTalk && !note?.busy) {
          actions.push({
            label: b.state === 'started' ? 'Read on' : 'Read',
            title: 'Sit to it for two hours',
            onClick: () => void this.readFromSatchel(api, b),
          });
        }
        rows.push({
          label: b.name,
          value: `${bits.join(' · ')}${why}${b.can_read && inTalk ? ' · not while you are in a talk' : ''}`,
          actions,
        });
        if (note) rows.push({ label: '', value: note.text });
      }
      const coatCard = wd?.ok
        ? (wd.items.find((c) => c.gid === 'winter_coat' && (c.reach === 'worn' || c.reach === 'carried'))
          ?? wd.items.find((c) => c.gid === 'winter_coat'))
        : undefined;
      if (coatCard) {
        const wornNow = coatCard.reach === 'worn';
        const actions: NonNullable<SheetRow['actions']> = [];
        if (!inTalk && (wornNow || coatCard.selectable)) {
          actions.push({
            label: wornNow ? 'Take off' : 'Put on',
            title: wornNow ? 'Slip off your winter coat and carry it' : 'Put on your winter coat',
            onClick: () => {
              void api.dressWardrobe({ outer: wornNow ? null : coatCard.item_id })
                .then((res) => {
                  if (res?.narration) this.pushEvent(`(${res.narration})`);
                  watchDressing(api);
                  void this.openSatchel(api, false);
                })
                .catch((e) => this.pushEvent(`(${e instanceof Error ? e.message : 'Could not change coat.'})`));
            },
          });
        }
        rows.push({
          label: coatCard.name || 'Winter coat',
          value: `${coatCard.reach_label}${inTalk ? ' · use Dress in talk' : ''}`,
          actions,
        });
      }
      rows.push({
        label: 'Mail',
        value: `${letterItems.length} / 10 carried`,
        actions: [{ label: 'Open', onClick: () => { this.satchelMailOpen = true; void this.openSatchel(api, false); } }],
      });
      if (!keyItems.length && !groups.size && !statecraftBooks.length && !books.size && !letterItems.length && !coatCard) {
        rows.push({ label: '(empty)', value: 'Nothing but lint.' });
      }
      this.card.showRows('Satchel', rows);

      // A dead lord's journal (Epic A, the heir's satchel): read in his words.
      for (const item of generalItems.filter((i) => i.bonus === 'journal')) {
        this.card.addAction(`Read ${item.name}`, () => {
          this.card.close();
          void this.hud.openJournalItem(item.id);
        });
        this.iconLastAction('letter');
      }

      // The map unfolds into the journey planner — home preselected
      // when you are away (the road home lives in your satchel now).
      if (inv.items.some((i) => i.bonus === 'map')) {
        this.card.addAction('Unfold the map', () => {
          const home = this.hud.homeTarget();
          this.tripPlanner.open(
            home && home.away
              ? { destinationId: home.id, destinationName: home.name, returnMode: true }
              : undefined,
          );
        });
        this.iconLastAction('map');
      }
    } catch (err) {
      this.card.close();
      this.pushEvent('(Your satchel is out of reach — is the backend awake?)');
      console.error('[satchel] failed:', err);
    }
  }

  /** "Light it" / "Put it out" on one of the lord's lights: the line goes
   *  where an act's line goes (the parley's transcript when one is open, the
   *  feed otherwise), the HUD chip follows, and the satchel re-reads. */
  private async carryLight(api: BackendAPI, itemId: string, action: 'light' | 'snuff'): Promise<void> {
    try {
      const r = await api.carryLight(itemId, action);
      if (this.dialogue.isOpen) {
        if (r.ok) this.dialogue.addDeed(r.narration);
        else this.dialogue.addNarration(r.narration);
      } else {
        this.pushEvent(`(${r.narration})`);
      }
      for (const e of (r.events ?? []).slice(0, 4)) this.pushEvent(e);
      window.dispatchEvent(new CustomEvent('sovereign:carried-light', { detail: { carried: r.carried } }));
    } catch (err) {
      this.pushEvent('(The light will not answer — is the backend awake?)');
      console.error('[satchel] light failed:', err);
    }
    if (this.card.isOpen()) await this.openSatchel(api, false);
  }

  /** "Eat" on one food item of the satchel (Open Country phase 6): the line
   *  goes where an act's line goes (the parley's transcript when one is open,
   *  the feed otherwise), the HUD re-reads his bars (hunger rose; a bad
   *  mushroom's day of sickness shows as a trait), and the satchel re-reads —
   *  the item is gone. A refusal is the server's line of fiction, with nothing
   *  moved. */
  private async eatFromSatchel(api: BackendAPI, itemId: string): Promise<void> {
    try {
      const r = await api.eatItem(itemId);
      if (this.dialogue.isOpen) {
        if (r.ok) this.dialogue.addDeed(r.narration);
        else this.dialogue.addNarration(r.narration);
      } else {
        this.pushEvent(`(${r.narration})`);
      }
      if (r.ok) window.dispatchEvent(new Event('sovereign:moved'));
    } catch (err) {
      this.pushEvent('(You cannot eat it just now — is the backend awake?)');
      console.error('[satchel] eat failed:', err);
    }
    if (this.card.isOpen()) await this.openSatchel(api, false);
  }

  /** Emit narration, catch confrontation, and HUD/room/3D-item refreshes after a witch_item action. */
  private finishWitchAction(r: WitchActionResult, line: string): void {
    if (this.dialogue.isOpen) {
      if (r.ok) this.dialogue.addDeed(line);
      else this.dialogue.addNarration(line);
    } else {
      this.pushEvent(`(${line})`);
    }
    for (const evLine of (r.events ?? []).slice(0, 4)) this.pushEvent(evLine);
    const catchEv = extractCatchEvent(r);
    if (catchEv) {
      this.satchelWitchOpen = null;
      this.card.close();
      window.dispatchEvent(new CustomEvent('sovereign:caught-sneaking', { detail: catchEv }));
    }
    void this.hud.refresh();
    window.dispatchEvent(new Event('sovereign:witch-changed'));
    window.dispatchEvent(new Event('sovereign:moved'));
    window.dispatchEvent(new Event('sovereign:tick'));
  }

  private async deliverWitchFromSatchel(
    api: BackendAPI,
    itemId: string,
    itemName: string,
    craft: string,
    targetCid: string,
    targetLabel: string | null,
    roomId: string,
    covert: boolean,
  ): Promise<void> {
    if (this.satchelWitchBusy) return;
    this.satchelWitchBusy = true;
    try {
      const r = await api.deliverWitchItem(itemId, {
        ...(targetCid ? { target_cid: targetCid } : {}),
        ...(roomId ? { room_id: roomId } : {}),
        covert,
      });
      if (r.ok) this.satchelWitchOpen = null;
      this.finishWitchAction(r, witchDeliverNarration(itemName, craft, r, targetLabel, covert));
    } catch (err) {
      this.pushEvent('(You cannot use that just now — is the backend awake?)');
      console.error('[satchel] witch deliver failed:', err);
    } finally {
      this.satchelWitchBusy = false;
      if (this.card.shownTitle() === 'Satchel') await this.openSatchel(api, false);
    }
  }

  private async placeWitchFromSatchel(
    api: BackendAPI,
    itemId: string,
    itemName: string,
    roomId: string,
    spot: 'bedside' | 'floor',
  ): Promise<void> {
    if (this.satchelWitchBusy) return;
    this.satchelWitchBusy = true;
    try {
      const r = await api.placeWitchItem(itemId, { room_id: roomId, spot });
      if (r.ok) this.satchelWitchOpen = null;
      this.finishWitchAction(r, witchPlaceNarration(itemName, spot, r));
    } catch (err) {
      this.pushEvent('(You cannot place that here just now — is the backend awake?)');
      console.error('[satchel] witch place failed:', err);
    } finally {
      this.satchelWitchBusy = false;
      if (this.card.shownTitle() === 'Satchel') await this.openSatchel(api, false);
    }
  }

  private async destroyWitchFromSatchel(api: BackendAPI, itemId: string, itemName: string): Promise<void> {
    if (this.satchelWitchBusy) return;
    this.satchelWitchBusy = true;
    try {
      const r = await api.destroyWitchItem(itemId);
      if (r.ok) this.satchelWitchOpen = null;
      this.finishWitchAction(r, witchDestroyNarration(itemName, r));
    } catch (err) {
      this.pushEvent('(It resists your hand just now — is the backend awake?)');
      console.error('[satchel] witch destroy failed:', err);
    } finally {
      this.satchelWitchBusy = false;
      if (this.card.shownTitle() === 'Satchel') await this.openSatchel(api, false);
    }
  }

  /** READ A BOOK (Q3): one sitting - two hours on the clock, no coin. The server's own line says
   *  what came of it (and, on the last sitting, the lesson as a feeling, never a number); it is
   *  written under the book's row. A refusal (on the road, in a Span, read through) says why,
   *  quietly, in the same place. */
  private async readFromSatchel(api: BackendAPI, b: ReadableBook): Promise<void> {
    if (this.satchelBookNote?.busy) return;
    this.satchelBookNote = { itemId: b.item_id, text: 'You sit down to read…', busy: true };
    if (this.card.isOpen()) await this.openSatchel(api, false);
    let text: string;
    try {
      const r = await api.readBook(b.item_id);
      if (r.ok) {
        text = r.line || 'You read for a space.';
        const c = r.clock;
        if (c && typeof c.date === 'string' && typeof c.time === 'string') {
          announceTimeAdvance({ date: c.date, time: c.time });
        } else {
          announceTimeAdvance();
        }
        window.dispatchEvent(new Event('sovereign:moved'));
      } else {
        text = r.reason || 'You cannot sit to it just now.';
      }
    } catch (err) {
      console.error('[satchel] read failed:', err);
      text = 'The letters swim; you cannot read just now.';
    }
    this.satchelBookNote = { itemId: b.item_id, text, busy: false };
    // The satchel was shut meanwhile: the line still reaches him, in the chronicle.
    if (this.card.isOpen()) await this.openSatchel(api, false);
    else this.pushEvent(`(${text})`);
  }

  /** The Wait menu (bug 162849): Wait X minutes, Wait X hours, or Sleep until morning. */
  private openWaitMenu(api: BackendAPI): void {
    if (this.ticking || this.waiting) return;
    void Promise.all([
      api.nextEngagement().catch(() => null),
      api.sleepBedStatus().catch(() => null),
    ]).then(([next, sleepSt]) => this.showWaitMenu(api, next, sleepSt));
  }

  private showWaitMenu(
    api: BackendAPI,
    next: { minute: number; label: string; kind: string; minutes_until: number } | null,
    sleepSt: SleepBedStatus | null,
  ): void {
    if (this.ticking || this.waiting || this.raisingTown()) return;
    const rect = this.hud.waitBtn.getBoundingClientRect();
    const b = document.body.classList;
    const onRoad = b.contains('journey-party');
    const inParley = b.contains('parley-dock-right') || b.contains('parley-dock-left');
    const items: MenuItem[] = [];
    const lead = next ? Math.floor(next.minutes_until) - 30 : 0;
    if (next && lead > 0 && lead < 1440) {
      const what = next.label || (next.kind === 'moot' ? 'the moot' : next.kind === 'council' ? 'the council' : 'your appointment');
      items.push({ label: `Until half an hour before ${what}`, action: () => void this.runWait(api, lead) });
    }
    items.push(
      { label: 'Wait X minutes…', action: () => this.waitPicker.open('minutes', (m) => void this.runWait(api, m)) },
      { label: 'Wait X hours…', action: () => this.waitPicker.open('hours', (m) => void this.runWait(api, m), { vampire: this.hud.isVampire }) },
    );
    const sleepReason = onRoad ? 'You are on the road — make camp from the travel bar instead.'
      : inParley ? 'Finish your parley before retiring for the night.'
        : this.fight.live ? 'You cannot sleep while a fight is under way.'
          : sleepSt?.ok ? null : (sleepSt?.reason || 'No bed of yours is at hand.');
    items.push(!sleepReason && sleepSt
      ? { label: 'Sleep until morning…', hint: `${sleepSt.room_name ?? 'Your bedchamber'} · wake ${sleepSt.wake_label}`, action: () => void this.runSleepUntilMorning(api, sleepSt) }
      : { label: 'Sleep until morning…', disabled: true, hint: sleepReason, title: sleepReason });

    const z = zoomOf(this.root);
    this.contextMenu.show(rect.left, rect.top, 'Wait', items);
    // Anchor cleanly above [Wait] from its measured rendered height so it never overlaps at any scale.
    const menuEl = Array.from(this.root.querySelectorAll<HTMLElement>('.ctx-menu[role="menu"]'))
      .find((el) => el.style.display !== 'none');
    if (menuEl) {
      menuEl.style.left = `${Math.max(8, Math.min(window.innerWidth / z - menuEl.offsetWidth - 8, rect.left / z))}px`;
      menuEl.style.top = `${Math.max(8, rect.top / z - menuEl.offsetHeight - 8)}px`;
    }
  }

  private async runSleepUntilMorning(api: BackendAPI, st: SleepBedStatus): Promise<void> {
    if (this.ticking || this.waiting || this.gameOver || this.raisingTown()) return;
    const roomName = st.room_name || 'your bedchamber';
    const ok = await this.waitPicker.confirmSleep({ roomName, wakeLabel: st.wake_label, wakeMinute: st.wake_minute });
    if (!ok || this.ticking || this.waiting || this.gameOver || this.raisingTown()) return;
    this.waiting = true;
    this.hud.waitBtn.disabled = true;
    this.hud.waitBtn.classList.add('turning');
    try {
      this.pushEvent(`(You retire to ${roomName} for the night.)`);
      const r = await api.endScene(st.wake_minute, false, { goToBed: true });
      this.applyNeeds(r);
      if (r?.current_date && r?.current_time) {
        this.setClock(r.current_date, r.current_time);
        announceTimeAdvance({ date: r.current_date, time: r.current_time });
      }
      if (r?.bed_nav) gotoNav(r.bed_nav, { focusPlayer: true });
      window.dispatchEvent(new Event('sovereign:moved'));
      void this.hud.refresh();
      if (r?.woken_by_ambush && r.fight) {
        for (const e of r.events ?? []) this.pushEvent(e);
        const me = Object.values(r.fight.fighters).find((f) => f.is_player);
        this.fight.apply({ ok: true, state: r.fight, lines: [], ended: !!r.fight.ended, player_died: !!(r.fight.ended && me?.dead) });
        return;
      }
      for (const e of r?.events ?? []) this.pushEvent(e);
      this.pushEvent(`(You wake in ${roomName} at ${st.wake_label}.)`);
      void watchPainters(api);
    } catch (err) {
      const refusal = err as { status?: number; detail?: { message?: string } };
      this.pushEvent(refusal.status === 409 && refusal.detail?.message
        ? `(${refusal.detail.message})` : '(Sleep would not come — the world did not answer.)');
    } finally {
      this.waiting = false;
      this.hud.waitBtn.disabled = false;
      this.hud.waitBtn.classList.remove('turning');
      this.hud.waitBtn.innerHTML = WAIT_LABEL;
    }
  }

  /** The Span claims the world's clock for its life: runTick and runWait
   *  refuse while it is held. False when a tick or wait is under way. */
  claimClock(): boolean {
    if (this.ticking || this.waiting || this.gameOver) return false;
    this.waiting = true;
    return true;
  }

  releaseClock(): void {
    this.waiting = false;
    this.cancelWait = false;
  }

  /** The lord's own vitals off any reply that carries them. `undefined` means
   *  the server said nothing — leave the strip alone; `null` hides it. */
  applyNeeds(r: unknown): void {
    this.hud.applyNeeds(r);
  }

  async runTick(api: BackendAPI, minutes = 60, demoJourney = false): Promise<TickPayload | null> {
    if (this.ticking || this.waiting || this.gameOver) return null;
    this.ticking = true;
    this.hud.waitBtn.disabled = true;
    // The label stays put: swapping in "The world turns…" wrapped the button
    // and grew the whole HUD bar for the length of the tick. The hourglass
    // breathes instead (.tick-button.turning).
    this.hud.waitBtn.classList.add('turning');
    try {
      const t = await api.tick(minutes, demoJourney);
      if (t.game_over) {
        this.showGameOver(t.game_over);
        return t;
      }
      if (t.succession) {
        this.showSuccession(t.succession);
        return t;
      }
      this.setClock(t.date, t.time);
      this.applyNeeds(t);
      for (const e of t.events.slice(0, 6)) this.pushEvent(e);
      window.dispatchEvent(new CustomEvent<TickPayload>('sovereign:tick', { detail: t }));
      announceTimeAdvance({ date: t.date, time: t.time });
      emitTutorialAction('advance_time');
      return t;
    } catch (err) {
      this.pushEvent('(The world could not advance — is the backend awake?)');
      console.error('[tick] failed:', err);
      return null;
    } finally {
      this.ticking = false;
      this.hud.waitBtn.disabled = false;
      this.hud.waitBtn.classList.remove('turning');
      this.hud.waitBtn.innerHTML = WAIT_LABEL;
    }
  }

  /**
   * Wait out a chosen span in day-sized strides. The server clamps a tick to
   * 24h — and schedules/journeys only resolve per call — so a long wait is
   * many honest ticks, not one giant leap. Idle-AI (the LLM flavor act) runs
   * only on the final stride: one act per wait, however long.
   */
  async runWait(
    api: BackendAPI,
    totalMinutes: number,
    activity?: string | null,
    opts: { alreadyBegun?: boolean } = {},
  ): Promise<void> {
    if (this.ticking || this.waiting || this.gameOver || this.raisingTown()) return;
    // An occupied wait is armed first: the server prices the activity's
    // drift — or refuses the pairing (reading in a pitch-dark stable).
    if (activity && !opts.alreadyBegun) {
      try {
        const b = await api.pastimeBegin(activity, Math.round(totalMinutes));
        if (!b.ok) {
          this.pushEvent(`(${b.reason ?? 'Not here, and not now.'})`);
          return;
        }
        // An occupied wait long enough to be a night's sleep hands the GPU to
        // the painters. No-op unless a drain actually started.
        void watchPainters(api);
      } catch (err) {
        this.pushEvent('(The hours would not take shape — is the backend awake?)');
        console.error('[wait] pastime begin failed:', err);
        return;
      }
    }
    const occupied = !!activity || !!opts.alreadyBegun;
    const label = activity
      ? activity.charAt(0).toUpperCase() + activity.slice(1, 28) + (activity.length > 28 ? '…' : '')
      : 'Waiting';
    this.waiting = true;
    this.cancelWait = false;
    let remaining = Math.max(1, Math.round(totalMinutes));
    let strides = 0;
    let interrupted = false;
    /** Woken out of the pastime into a plot's fight (Epic C, C2). */
    let ambushed = false;
    let lastTick: TickPayload | null = null;
    // The button never changes size (look bench, 2026-09-23): "Waiting — 6d
    // 0h left (click to stop)" grew it from 107 to 307 px and shoved Sneak
    // and A minute along the bar, and a one-hour wait looked idle. It wears
    // the minute path's turning hourglass for the whole wait and stays the
    // brake; what is left rides in a chip ABOVE it, out of the layout.
    const btn = this.hud.waitBtn;
    const idleTitle = btn.title;
    btn.classList.add('turning');
    btn.title = 'Click to stop';
    const left = document.createElement('span');
    left.className = 'tick-wait-left';
    const showLeft = () => {
      left.textContent = `${occupied ? `${label} — ` : ''}${fmtWait(remaining)} left`;
    };
    showLeft();
    btn.appendChild(left);
    // A wait of a day or more is walked in one-day strides; every stride of it
    // (the short last one too) is a long skip, which a council call never stops
    // (bug inbox 10-21 eve, user: the stop is for skips of less than a day).
    const longWait = remaining >= 1440;
    try {
      while (remaining > 0 && !this.cancelWait) {
        const stride = Math.min(1440, remaining);
        const isLast = remaining - stride <= 0;
        let t: TickPayload;
        try {
          t = await api.tick(stride, false, !isLast, longWait);
        } catch (err) {
          this.pushEvent('(The world could not advance — is the backend awake?)');
          console.error('[wait] tick failed:', err);
          break;
        }
        this.applyNeeds(t);
        if (t.game_over) {
          // You did not survive the wait. The clock stops mid-span.
          this.showGameOver(t.game_over);
          return;
        }
        if (t.succession) {
          // ...or you did not, and the house goes on (Epic A).
          this.showSuccession(t.succession);
          return;
        }
        lastTick = t;
        remaining -= stride;
        strides++;
        this.setClock(t.date, t.time);
        showLeft();
        // The pastime broke mid-span — the world pulled you out of it.
        if (occupied && t.pastime_interrupt && t.pastime_interrupt.kind !== 'complete') {
          if (t.pastime_interrupt.note) this.pushEvent(`(${t.pastime_interrupt.note})`);
          interrupted = true;
          ambushed = t.pastime_interrupt.kind === 'ambushed';
          break;
        }
        // Long waits fire many strides; only every 4th wakes the listeners
        // (the final state is announced once below).
        if (!isLast && strides % 4 === 0) {
          window.dispatchEvent(new CustomEvent<TickPayload>('sovereign:tick', { detail: t }));
          announceTimeAdvance({ date: t.date, time: t.time });
        }
      }
      if (lastTick) {
        window.dispatchEvent(new CustomEvent<TickPayload>('sovereign:tick', { detail: lastTick }));
        announceTimeAdvance({ date: lastTick.date, time: lastTick.time });
        emitTutorialAction('advance_time');
        for (const e of lastTick.events.slice(0, 6)) this.pushEvent(e);
        const waited = Math.round(totalMinutes) - remaining;
        if (waited >= 1440) {
          const days = Math.round(waited / 1440);
          this.pushEvent(
            this.cancelWait ? `(You stir after ${days} day${days === 1 ? '' : 's'}.)` : `(${days} day${days === 1 ? '' : 's'} pass.)`,
          );
        }
      }
      // Woken to steel: the strip opens on the fight now (the HUD read the
      // tick sets off would converge on it too — this does not wait for it),
      // and the hours' vignette is not staged over it.
      if (ambushed) void this.fight.sync();
      if (occupied) await this.closePastime(api, interrupted || this.cancelWait, ambushed);
    } finally {
      this.waiting = false;
      this.cancelWait = false;
      btn.classList.remove('turning');
      btn.title = idleTitle;
      btn.innerHTML = WAIT_LABEL; // the chip goes with it
    }
  }

  /** The occupied wait closes with ONE vignette of the hours — in the scene
   *  panel when it is free, as a toast when a conversation holds the stage. */
  private async closePastime(api: BackendAPI, interrupted: boolean, ambushed = false): Promise<void> {
    try {
      const end = await api.pastimeEnd(interrupted);
      // Woken by a plot's blades: the pastime is closed on the server, but
      // no "The hours pass" panel with a Rise chip is put over the fight —
      // the wake line already said how the hours ended.
      if (ambushed || !end.vignette) return;
      if (!this.dialogue.isOpen) {
        this.dialogue.openChoice('The hours pass');
        this.dialogue.addNarration(end.vignette);
        // Rising nudges the clock listeners: the tier refreshes /api/room,
        // which is where a waiting morning valet (valet epic) makes his
        // entrance. Escape works too — any later refresh delivers him.
        this.dialogue.setChips([
          {
            label: 'Rise',
            onPick: () => {
              this.dialogue.close();
              announceTimeAdvance();
            },
          },
        ]);
      } else {
        this.pushEvent(`(${end.vignette})`);
      }
    } catch (err) {
      console.error('[wait] pastime end failed:', err);
    }
  }

  setClock(date: string, time: string): void {
    this.hud.setClock(date, time);
  }

  /** Is the chronicle's margin lent out right now (a parley docked on
   *  either side, or the route dock up)? Its toasts hide; the count shows. */
  private chronicleYielded(): boolean {
    const b = document.body.classList;
    return b.contains('parley-dock-right') || b.contains('route-dock-open');
  }

  pushEvent(text: string): void {
    const el = document.createElement('div');
    el.className = 'event-toast';
    el.textContent = text;
    this.toasts.prepend(el);
    while (this.toasts.children.length > 6) this.toasts.lastChild?.remove();
    if (this.chronicleYielded()) {
      this.hud.noteSetAside(text);
      this.hud.setUnread(++this.unread);
    }
    setTimeout(() => {
      el.classList.add('event-fade');
      setTimeout(() => el.remove(), 900);
    }, 9000);
  }

  /**
   * A notice that WAITS for you — the toast's opposite number.
   *
   * pushEvent fades after nine seconds, which is right for "the bell rang"
   * and wrong for "will you join them?": an offer that expires on a timer is
   * an offer the player never sees, and the only way to take it was to find a
   * docked panel at the edge of the screen. From play: "I still can't see the
   * button to join a parley. If it's that notification in the top right, it
   * disappears too quickly. I want a notification with buttons that stays
   * there until I pick something."
   *
   * So: same corner, same feed, no timer. It leaves only when a button is
   * pressed or it is dismissed by hand.
   *
   * `key` makes it idempotent. The room payload re-offers the same choice on
   * every six-second refresh, and without a key the corner would fill with
   * identical cards; with one, a repeat call REPLACES the live card (handlers
   * and all) rather than stacking beside it.
   */
  pushPrompt(
    text: string,
    actions: { label: string; hint?: string; onPick: () => void }[],
    key?: string,
    /** What the Dismiss button does besides clearing the card (the door
     *  knock maps it to Ignore). Omitted = Dismiss only clears. */
    onDismiss?: () => void,
  ): void {
    if (key) this.clearPrompt(key);
    const el = document.createElement('div');
    el.className = 'event-toast event-prompt';
    if (key) el.dataset.promptKey = key;

    const body = document.createElement('div');
    body.className = 'prompt-text';
    body.textContent = text;
    el.appendChild(body);

    const row = document.createElement('div');
    row.className = 'prompt-acts';
    for (const a of actions) {
      const b = document.createElement('button');
      b.className = 'prompt-act';
      b.textContent = a.label;
      if (a.hint) b.title = a.hint;
      b.addEventListener('click', () => {
        // The card goes the moment a choice is made — a prompt still on
        // screen after you answered it reads as an answer that did not take.
        el.remove();
        a.onPick();
      });
      row.appendChild(b);
    }
    const dismiss = document.createElement('button');
    dismiss.className = 'prompt-act prompt-dismiss';
    dismiss.textContent = 'Dismiss';
    dismiss.title = 'Clear this notice';
    dismiss.addEventListener('click', () => {
      el.remove();
      onDismiss?.();
    });
    row.appendChild(dismiss);
    el.appendChild(row);

    // The gloss is the sticky notices' own card: never culled by the
    // six-toast cap, and never hidden while the margin is lent out — an
    // unanswered question must outlive the chatter.
    this.gloss.prepend(el);
  }

  /** Is the sticky notice with this key on screen right now? False once it was
   *  answered, cleared — or dismissed by hand, which is the only way a caller
   *  can learn the player waved it away (Dismiss reports to nobody). */
  hasPrompt(key: string): boolean {
    return this.feed.querySelector(`.event-prompt[data-prompt-key="${key}"]`) !== null;
  }

  /** Rewrite a showing notice's text in place — its buttons, position and
   *  handlers untouched. A repeat pushPrompt REPLACES the card (and brings back
   *  one the player dismissed), which is wrong when only a count moved.
   *  False when no such notice is showing: the caller then does nothing. */
  updatePrompt(key: string, text: string): boolean {
    const body = this.feed.querySelector<HTMLElement>(
      `.event-prompt[data-prompt-key="${key}"] .prompt-text`,
    );
    if (!body) return false;
    if (body.textContent !== text) body.textContent = text;
    return true;
  }

  /** Take a sticky notice down (its moment passed, the room changed). */
  clearPrompt(key: string): void {
    for (const el of Array.from(
      this.feed.querySelectorAll<HTMLElement>(`.event-prompt[data-prompt-key="${key}"]`),
    )) {
      el.remove();
    }
  }

  /** The "where am I" trail: World ▸ County ▸ Town ▸ Building. */
  setBreadcrumb(items: BreadcrumbItem[]): void {
    this.breadcrumb.replaceChildren(
      ...items.flatMap((item, i) => {
        const nodes: HTMLElement[] = [];
        if (i > 0) {
          const sep = document.createElement('span');
          sep.className = 'crumb-sep';
          sep.textContent = '›';
          nodes.push(sep);
        }
        const el = document.createElement(item.action ? 'button' : 'span');
        el.className = 'crumb' + (item.action ? ' crumb-link' : '');
        el.textContent = item.label;
        if (item.action) el.addEventListener('click', item.action);
        nodes.push(el);
        return nodes;
      }),
    );
  }

  setBanner(title: string, sub?: string): void {
    const h1 = document.createElement('h1');
    h1.textContent = title;
    this.banner.replaceChildren(h1);
    if (sub) {
      const s = document.createElement('div');
      s.className = 'sub';
      s.textContent = sub;
      this.banner.appendChild(s);
    }
    // The atlas leaf wears the same words as its header on the map tiers.
    // "Tier II · County — 7 holdings" splits into its kicker ("Tier II") and
    // an italic line under the rule ("County — 7 holdings").
    const m = /^\s*(tier\s+[ivx]+)\s*[·•-]\s*(.*)$/i.exec(sub ?? '');
    this.atlasKicker.textContent = m ? m[1].replace(/^tier/i, 'Tier') : '';
    this.atlasTitle.textContent = title;
    const rest = (m ? m[2] : sub ?? '').trim();
    this.atlasSub.textContent = rest;
    this.atlasSub.hidden = !rest;
  }

  /** Cover the scene (used while a tier is torn down and rebuilt). */
  async fadeOut(ms = 240): Promise<void> {
    this.veil.style.display = 'flex';
    this.veil.getBoundingClientRect(); // force reflow so the transition runs
    this.veil.style.transitionDuration = `${ms}ms`;
    this.veil.style.opacity = '1';
    await wait(ms + 40);
  }

  /** Reveal the scene once its first frame is warm. */
  /** Map tiers wear the Codex Margins chrome; set as a tier switch begins so
   *  the old banner / lord card never show through the fade. */
  setMapTier(name: string): void {
    document.body.classList.toggle('cm-map-tier', MAP_TIERS.has(name));
  }

  async fadeIn(ms = 380): Promise<void> {
    this.veil.style.transitionDuration = `${ms}ms`;
    this.veil.style.opacity = '0';
    await wait(ms + 40);
    this.veil.style.display = 'none';
  }
}
