import type {
  BackendAPI,
  CircleRow,
  HudNav,
  JournalEntry,
  PageStateView,
  PlayerHud,
  RealmRow,
  StainedGarment,
} from '../net/BackendAPI';
import type { CharacterCard } from './CharacterCard';
import type { CarriedLight, SpanChronicle } from '../net/BackendAPI';
import { countWord, shortDay, ymdOfOrd } from './span/SpanCalendar';
import { isTooFarToWalk } from '../net/BackendAPI';
import { rememberSallyYes, replannedAfoot, takeSallyYes, withSally } from './sally';
import { announceTimeAdvance, noteClock, noteDate, worldDateKey, worldMinute } from '../core/timeBus';
import { fmtLSD, fmtLSDCompact } from '../core/money';
import { followMode } from '../core/followMode';
import { settings } from '../core/settings';
import { cinematicCamera } from '../core/cinematicCamera';
import { iconSvg } from './icons';
import { CalendarSheet } from './CalendarSheet';
import { AppointmentComposer } from './AppointmentComposer';
import { isNamedPerson, queryMatches, sortByLabel } from './listToolbar';
import { PagePicker } from './PagePicker';
import { wardrobePanel } from './WardrobePanel';
import { zoomOf } from './uiZoom';

/**
 * THE MARGINS OF THE PAGE (Codex Margins): who am I, where am I, who do I
 * know, who rules what, what do I remember, how do I travel. The world is
 * the text; the HUD lives in the margins. Left margin: the lord card (ring
 * portrait, name, place, needs, purse). Foot, centre: an icon-only tab row
 * that opens the folio sheets. Foot, right: the time cluster (Sneak, A
 * minute, Wait). The clock hangs as its own plaque top-centre, where a date
 * belongs. Everything is placed by the --cm-* zones in CSS.
 *
 * Navigation goes through window.__sovereign (the same contract the test
 * harness drives) so the HUD can steer tiers without touching SceneManager.
 */

/** The Wait button's resting face — shared so every restore matches. */
export const WAIT_LABEL = `Wait <span class="tick-glyph fo-ico">${iconSvg('wait')}</span>`;
export const SPAN_LABEL = `The Span <span class="tick-glyph fo-ico">${iconSvg('sun')}</span>`;

/** Two corner flourishes, mirrored — the frame's ornament. */
const corners = (): string =>
  `<span class="fo-corner fo-corner-l">${iconSvg('flourish')}</span>` +
  `<span class="fo-corner fo-corner-r">${iconSvg('flourish')}</span>`;

/** An icon and a line of words on a chip (the errand pills, the purse). */
function chipFace(el: HTMLElement, icon: string, text: string): void {
  el.replaceChildren();
  const ico = document.createElement('span');
  ico.className = 'fo-ico';
  ico.innerHTML = iconSvg(icon);
  const words = document.createElement('span');
  words.className = 'chip-words';
  words.textContent = text;
  el.append(ico, words);
}

/** The lord card folds to the ring alone — a per-browser convenience, so
 *  every storage touch is guarded and a denied storage means "open". */
const FOLD_KEY = 'sovereign:lordCard';
function readFolded(): boolean {
  try {
    return localStorage.getItem(FOLD_KEY) === 'folded';
  } catch {
    return false;
  }
}
function writeFolded(folded: boolean): void {
  try {
    localStorage.setItem(FOLD_KEY, folded ? 'folded' : 'open');
  } catch {
    /* storage denied — it simply opens next time */
  }
}

export interface VitalEntry {
  level: number;
  band?: string;
  word?: string;
}

export interface NeedsPayload {
  levels: Record<string, number>;
  bands: Record<string, string>;
  /** Full per-vital entries ({ level, band, word }) from player_needs.payload(). */
  vitals?: Record<string, VitalEntry>;
  cards: string[];
  /** Per-condition expiry/recovery countdowns (e.g. Sun-sick). */
  card_meta?: Record<string, { until_min?: number; remaining_min?: number }>;
  /** Backend sun/shelter status for vampires (immune to client weather VFX toggle). */
  sky_status?: { open_sky: boolean; sun_up: boolean; sky_sheltered: boolean; exposed: boolean } | null;
  editor_active: boolean;
  editor_cards: string[];
  events?: string[];
  /** Retired forced-rest field; kept optional for wire compatibility with older payloads. */
  forced?: { kind: 'collapse' | 'faint'; minutes: number } | null;
}

/** The four mortal vitals, and a fifth for a vampire lord: `thirst` rides the
 *  payload ONLY for a vampire (player_needs omits the key for mortals), so its
 *  row stays hidden by the absent-bar rule in setNeeds for everyone else. */
const NEED_KEYS = ['health', 'energy', 'stress', 'piety', 'thirst'] as const;

const NEED_LABELS: Record<(typeof NEED_KEYS)[number], string> = {
  health: 'Health',
  energy: 'Energy',
  stress: 'Stress',
  piety: 'Piety',
  thirst: 'Blood',
};

/**
 * What actually moves each bar — the hover's second line. Every entry here
 * names a real engine lane (conditions.py, needs.py, affect.py, religion.py,
 * endeavours.py); do not promise a remedy the engine does not pay.
 */
const NEED_HELP: Record<(typeof NEED_KEYS)[number], string> = {
  health:
    'Helped by: rest abed, a physician\'s care, and quiet days while mending. Wounds, sickness, and grave deprivation wear it down.',
  energy:
    'Helped by: sleep — retiring for the night, a stretch abed, or a halt on the road. Long hours and strenuous work draw it down.',
  stress:
    'Eased by: rest, company, a cup of wine, prayer, a bath, or a pleasant pursuit. Hardship, strain, and betrayal drive it up.',
  piety:
    'Helped by: devotion, alms, confession, and keeping faith with your creed. Sin, sacrilege, and broken vows erode it.',
  thirst:
    'Helped by: blood — feeding on a living soul, taken by force or freely given. It empties over a full month.',
};

/** Hover explanations for active condition chips on the vitals strip (native `title`, zoom-safe). */
const CARD_HELP: Record<string, string> = {
  'Sun-sick':
    'Sun-sick — lingering from earlier exposure to direct sunlight outdoors; fades indoors over a few hours.',
  Drained:
    'Drained — weakened by blood loss; recovers with rest and food.',
  Parched:
    'Parched — your blood thirst is pressing and weighs on your bearing; feed on a living soul to quiet it.',
  Ravenous:
    'Ravenous — your blood thirst is critically low. Hunger slips into your words, and at 0 thirst your health wastes away day by day until you starve.',
  Starving:
    'Starving — stricken by siege or famine dearth; secure provisions and a meal to recover.',
  Exhausted:
    'Exhausted — you have gone too long without sleep; retire abed to recover.',
  Frayed:
    'Frayed — high stress is wearing on your bearing; take comfort, company, prayer, or rest.',
  Frustrated:
    'Frustrated — an unquiet longing from days without intimacy.',
  Excommunicated:
    'Excommunicated — cast outside the Church; seek penance and reconciliation to lift the ban.',
  Drunk:
    'Drunk — inebriated from drink; wears off over a few hours.',
  Tipsy:
    'Tipsy — warmed by wine or ale; wears off soon.',
  Withdrawal:
    'Withdrawal — craving drink after going dry; eased by ale or wine.',
  Wounded:
    'Wounded — injured and in pain; seek a physician or rest to heal.',
  Ill:
    'Ill — stricken with sickness; rest or seek a physician.',
  Feverish:
    'Feverish — burning with fever; rest or seek a physician.',
  Convalescing:
    'Convalescing — recovering strength after treatment; wears off with rest.',
  Pregnant:
    'Pregnant — carrying child.',
  'Pregnant (Showing)':
    'Pregnant (Showing) — visibly with child.',
};

function readVital(
  p: NeedsPayload,
  key: string,
): { level: number; band: string; word: string } | null {
  const v = p.vitals?.[key];
  const raw = p.levels?.[key] ?? v?.level;
  if (raw === undefined || raw === null || !Number.isFinite(Number(raw))) return null;
  return {
    level: Math.max(0, Math.min(100, Math.round(Number(raw)))),
    band: p.bands?.[key] ?? v?.band ?? '',
    word: v?.word ?? '',
  };
}

function needBandClass(key: string, band: string, level: number): 'band-top' | 'band-mid' | 'band-low' {
  const b = (band ?? '').toLowerCase();
  if (key === 'stress') {
    // Inverted: low stress (<= 30 / settled / at ease) is calm (band-top); high (>= 70 / fraying / breaking) warns (band-low).
    if (b === 'fraying' || b === 'breaking' || b.includes('breaking') || b.includes('troubled') || level >= 70) {
      return 'band-low';
    }
    if (b === 'strained' || b === 'uneasy') return 'band-mid';
    if (b === 'at ease' || b === 'settled' || b === 'calm' || level <= 30) return 'band-top';
    return 'band-mid';
  }
  if (key === 'health') {
    if (b === 'hale' || b === 'healthy' || b === 'vigorous') return 'band-top';
    if (b === 'frail' || b === 'critical' || b === 'grave' || b === 'dying') return 'band-low';
    if (b === 'sound' || b === 'worn') return 'band-mid';
    return level >= 75 ? 'band-top' : level >= 20 ? 'band-mid' : 'band-low';
  }
  if (key === 'energy') {
    if (b === 'rested' || b === 'fresh') return 'band-top';
    if (b === 'exhausted' || b === 'critical' || b === 'shattered') return 'band-low';
    if (b === 'tired' || b === 'weary') return 'band-mid';
    return level >= 50 ? 'band-top' : level >= 25 ? 'band-mid' : 'band-low';
  }
  if (key === 'piety') {
    if (b === 'zealous' || b === 'devout' || b === 'pious' || b === 'faithful' || b === 'righteous') return 'band-top';
    if (b === 'impious' || b === 'cynical' || b === 'unbelieving' || b === 'excommunicated') return 'band-low';
    if (b === 'lax' || b === 'mildly pious' || b === 'worldly') return 'band-mid';
    return level >= 50 ? 'band-top' : level >= 20 ? 'band-mid' : 'band-low';
  }
  // needs.THIRST_BANDS: sated / thirsting / parched / ravenous.
  if (key === 'thirst') {
    if (b === 'sated') return 'band-top';
    if (b === 'thirsting') return 'band-mid';
    if (b === 'parched' || b === 'ravenous') return 'band-low';
    return level >= 50 ? 'band-top' : level >= 25 ? 'band-mid' : 'band-low';
  }
  return level >= 50 ? 'band-top' : level >= 25 ? 'band-mid' : 'band-low';
}

type PanelKind = 'family' | 'council' | 'court' | 'known' | 'realms' | 'journal';

const PANEL_TITLES: Record<PanelKind, string> = {
  family: 'My House',
  council: 'The Council',
  court: 'The Court',
  known: 'People I Know',
  realms: 'Realms & Rulers',
  journal: 'Journal',
};

/** The tab row's cells, in order; `future` dims a chapter not yet written
 *  (it still opens, so its data and the specs survive). Icons: ui/icons.ts. */
const GROUPS: {
  kind: PanelKind;
  icon: string;
  label: string;
  key: string;
  future?: boolean;
  /** A tab that opens a WINDOW rather than the slide-out (realm statecraft
   *  2.3): the Council window (N) and Realms & Rulers (R). UIOverlay wires
   *  the click, as it does the War tab's. */
  door?: 'council' | 'rulers';
}[] = [
  { kind: 'family', icon: 'house', label: 'House', key: 'f' },
  { kind: 'council', icon: 'council', label: 'Council', key: 'n', door: 'council' },
  { kind: 'court', icon: 'court', label: 'Court', key: 't' },
  { kind: 'known', icon: 'known', label: 'Known', key: 'k' },
  { kind: 'realms', icon: 'realms', label: 'Realms', key: 'r', door: 'rulers' },
  { kind: 'journal', icon: 'journal', label: 'Journal', key: 'j' },
  // The War tab and X open the Military book now (military options epic,
  // plan §11) — `warBtn`, wired in UIOverlay.
];

// The portrait circle lives in ui/portrait.ts now — one builder for the HUD and
// the intro both, so a painted face and its fade behave identically wherever a
// soul's circle is drawn.
import { portraitEl as buildPortrait } from './portrait';
import { setEditorWarningState } from './editorWarning';
// The House panel's tree — shared with the dossier's Family view.
import { renderFamilyTree } from './FamilyTree';
import { standInTown, townCastleEntry } from '../tiers/interiorWayOut';
import { afterFootTravel, departScene } from '../core/tierCrossing';
import { closeActiveParley } from '../core/parley';
import { herePlace, isHere, showHere } from '../core/placeHere';
import { emitTutorialAction } from '../core/tutorial';

/** API_BASE for the <img>; set once from the HUD's own api instance. */
let PORTRAIT_BASE = '';

function portraitEl(id: string, name: string, noble: boolean, big = false): HTMLElement {
  return buildPortrait(id, name, noble, { big, base: PORTRAIT_BASE });
}

const TITLE_TIER_RANK: Record<string, number> = {
  Emperor: 4,
  King: 3,
  Duke: 2,
  Count: 1,
};

function highestTitleOf(titles: PlayerHud['titles'] | undefined): PlayerHud['titles'][number] | null {
  if (!titles || titles.length === 0) return null;
  let best = titles[0];
  let bestRank = TITLE_TIER_RANK[best.tier] ?? 0;
  for (let i = 1; i < titles.length; i++) {
    const rank = TITLE_TIER_RANK[titles[i].tier] ?? 0;
    if (rank > bestRank) {
      best = titles[i];
      bestRank = rank;
    }
  }
  return best;
}

function chip(text: string, cls = ''): HTMLElement {
  const el = document.createElement('span');
  el.className = 'hud-chip ' + cls;
  el.textContent = text;
  return el;
}

const nav = () => (window.__sovereign?.ready ? window.__sovereign : null);
const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

let navApi: BackendAPI | null = null;
/** The HUD's event line, for a line gotoNav must say (the sally port's refusal on the step into a town). */
let navSay: ((text: string) => void) | null = null;

/**
 * Steer the camera/tiers to a navigation target (deepest tier we know).
 * This is LOOKING, not travelling — your character does not move, and the
 * interior tier applies its own fog of war to places you've never visited.
 * `focusPlayer` (find-me, journey arrival) lands the camera on YOUR wisp
 * instead of the overhead survey.
 */
export function gotoNav(target: HudNav | null | undefined, opts?: { focusPlayer?: boolean; keepParley?: boolean }): void {
  const s = nav();
  if (!s || !target) return;
  const focusPlayer = opts?.focusPlayer === true;
  // (on-foot P3.8) a walk that kept the talk (core/tierCrossing.afterFootTravel) carries it into
  // whichever scene the place is: every switch below takes it (SceneManager suspends it for a tier
  // that talks, and closes it properly for one that does not).
  const keepParley = opts?.keepParley === true;
  const kp = keepParley ? { keepParley: true } : {};
  // (P3.10) a room in the place on screen (core/placeHere): the keep frames it; the street shows the door of
  // the building it is in. Only a room's target - a look at a building or a town keeps its own path, and
  // find-me (focusPlayer) still lands the street's camera on him - and a walk's arrival in a building
  // only looked at from afar (the spyglass keep) builds the one he now stands in (w2+3 review carbon-C01).
  if (
    !document.body.classList.contains('map-overlay-open') &&
    target.interior &&
    target.room &&
    (!focusPlayer || herePlace('interior', { lordIn: true })) &&
    showHere(target)
  ) {
    return;
  }
  // ((final review #6) not an estate's: its scene is the fort's own (settlement == fort), his live pose kept there)
  if (target.fort && !target.interior && target.settlement && target.fort !== target.settlement && focusPlayer && navApi) {
    // (PLAN_CT2 T7b) he stands on the bare ground of a castle its town draws (a journey's or a walk's end on the
    // fort): the town is that ground, so he steps onto it before the castle gate - he is at the castle already, so
    // the castle gate even in war - and the town scene finds him there (a fort pose means nothing in the town).
    const api = navApi;
    const town = target.settlement;
    // (PLAN_SALLY) null: the sally port stopped the step (its line said, declined, or seen and landed where held).
    const say = navSay ?? undefined;
    // The step onto the town is a SECOND move: the talk walks on only if both moves kept it. A
    // step the server ended it on is closed here, the server knowing; a refused one (a barred
    // gate, the siege's no) closes it properly - the walk it was carried for did not come.
    const second: { parley_kept?: boolean; asked?: boolean } = {};
    void townCastleEntry(api, target.fort)
      .then((e) => {
        if (!e?.castle_gate) return false;
        second.asked = true;
        return standInTown(api, town, e.inside ?? e.castle_gate, say, undefined, second);
      })
      .then((stood) => {
        const kept = keepParley && (!second.asked || (stood === true && second.parley_kept === true));
        if (keepParley && !kept) {
          if (stood === true) closeActiveParley({ serverKnows: true });
          else closeActiveParley();
        }
        return stood === null ? undefined : s.goto('settlement', { id: town, focusPlayer: true, ...(kept ? kp : {}) });
      });
    return;
  }
  if (target.interior) void s.goto('interior', { id: target.interior, ...kp });
  else if (target.poi && focusPlayer) {
    // Standing in castle/POI grounds: land on your wisp in the bailey, not
    // inside the keep you aren't in. A grounds-less POI (a lone mine/inn
    // with no settlement scene) falls back to its county survey.
    void s
      .goto('settlement', { id: target.poi, focusPlayer: true, ...kp })
      .catch(() => (target.county ? s.goto('county', { id: target.county, ...kp }) : undefined));
  } else if (target.poi && navApi) {
    // Castles/mines/inns route through their keep structure.
    void navApi
      .poi(target.poi)
      .then((r) => {
        const first = r.structures[0];
        if (first) return s.goto('interior', { id: first.id, ...kp });
        if (target.county) return s.goto('county', { id: target.county, ...kp });
        return undefined;
      })
      .catch((err) => console.warn('[hud] poi navigation failed:', err));
  } else if (target.settlement) void s.goto('settlement', { id: target.settlement, focusPlayer, ...kp });
  else if (target.county) void s.goto('county', { id: target.county, ...kp });
  else if (target.x != null && target.y != null) {
    void s.goto('overworld', { ...kp }).then(() => s.view(target.x as number, target.y as number, 260));
  }
}

export class HUDBar {
  readonly root: HTMLElement;
  /** Wait menu button (left slot in the time capsule; mid-wait cancel brake). */
  readonly waitBtn: HTMLButtonElement;
  /** The Span button (right slot in the time capsule; opens Span intent). */
  readonly spanBtn: HTMLButtonElement;
  /** Quiet 1-minute advance callback fired by the Space hotkey outside parley. */
  onQuickMinute: (() => void) | null = null;
  readonly sneakBtn: HTMLButtonElement;
  private readonly sneakBadge: HTMLElement;
  private sneaking = false;
  private lightLevel: string | null = null;
  private carryingLight = false;
  private stains: StainedGarment[] = [];
  private carriedStains: StainedGarment[] = [];
  private vampFlag = false;
  private lastNeeds: NeedsPayload | null = null;
  /** Is the lord skulking right now (the HUD toggle's own state)? A barred
   *  door's "Slip in" chip reads it (doors epic WP3). */
  get isSneaking(): boolean {
    return this.sneaking;
  }
  get isVampire(): boolean {
    return this.vampFlag || this.hud?.player?.is_vampire === true;
  }
  stainedWorn(): readonly StainedGarment[] {
    return this.stains;
  }
  stainedCarried(): readonly StainedGarment[] {
    return this.carriedStains;
  }
  allStained(): StainedGarment[] {
    const seen = new Set<string>();
    const out: StainedGarment[] = [];
    for (const s of [...this.stains, ...this.carriedStains]) {
      if (s.item_id && !seen.has(s.item_id)) { seen.add(s.item_id); out.push(s); }
    }
    return out;
  }
  /** The lord's own character id, once the first HUD read has landed (null
   *  before). The parley reads it to tell "toward you" from "toward another
   *  soul" in a turn's feeling changes — the turn payload names souls by id
   *  and never says which one is the player. */
  get playerId(): string | null {
    return this.hud?.player.id ?? null;
  }
  get playerName(): string | null {
    return this.hud?.player.name ?? null;
  }
  get seatName(): string | null {
    return this.hud?.home?.name ?? null;
  }
  /** What the lord would draw (Epic B): null before the first read or from
   *  an older backend; weapon 'fists' when he carries none. */
  get arms(): { weapon: string; label: string } | null {
    return this.hud?.arms ?? null;
  }
  /** His own wound or sickness as last read (Epic B): null = not known. */
  get condition(): { line: string; worst: number } | null {
    return this.hud?.condition ?? null;
  }
  readonly satchelBtn: HTMLButtonElement;
  readonly coffersBtn: HTMLButtonElement;
  /** The War tab: opens the Military book (UIOverlay wires the click). */
  readonly warBtn: HTMLButtonElement;
  /** The Deeds tab (L): opens the Deeds window (UIOverlay wires the click). */
  readonly deedsBtn: HTMLButtonElement;
  /** The Intrigue tab (P): opens the Intrigue Book (C5; UIOverlay wires it). */
  readonly intrigueBtn: HTMLButtonElement;
  /** The Towns tab (O): opens the Towns book (Living Towns; UIOverlay wires it). */
  readonly townsBtn: HTMLButtonElement;
  /** The Council tab (N): opens the Council window (UIOverlay wires it). */
  readonly councilBtn!: HTMLButtonElement;
  /** B — the docket (matters epic); UIOverlay wires it. */
  onMatters: (() => void) | null = null;
  /** The Before You tab (deeds book P4): B's own door, beside the Council
   *  tab. Its click is B's (onMatters); it carries the due-soon badge. */
  readonly mattersBtn!: HTMLButtonElement;
  private mattersBadge: HTMLElement | null = null;
  private deedsBadge: HTMLElement | null = null;
  private deedsTitle = '';
  private warBadge: HTMLElement | null = null;
  private warTitle = '';
  private readonly captiveChip: HTMLButtonElement;
  /** The Realms tab (R): opens Realms & Rulers (UIOverlay wires it). */
  readonly realmsBtn!: HTMLButtonElement;
  private readonly uiParent: HTMLElement;
  private readonly coinChip: HTMLButtonElement;
  /** The light in the lord's hand (room lighting, WP-INV) — shown only while
   *  one burns. See setCarriedLight. */
  private readonly lightChip: HTMLButtonElement;
  private carried: CarriedLight | null = null;
  private carriedTimer: number | null = null;
  /** The game date the carried light was last looked at on (the restock). */
  private carriedDay: string | null = null;
  /** Game-time (minutes) of the last whole-world weather fetch, and its date. */
  private wxStamp: number | null = null;
  private wxDate: string | null = null;
  /** The clock plaque, top-centre. Public so the overlay can seat the sky
   *  readout beside the date (the weather glyph lives on the plaque). */
  readonly clockEl: HTMLElement;
  /** The calendar sheet the plaque's date opens (and H). */
  readonly calendar: CalendarSheet;
  /** The appointment composer (calendar epic P4): the page, the desks and
   *  the calendar's day view all open it. */
  readonly appointments: AppointmentComposer;
  private readonly nameEl: HTMLElement;
  private readonly subEl: HTMLElement;
  private readonly locEl: HTMLElement;
  private readonly portraitHost: HTMLElement;
  private readonly needsStrip: HTMLElement;
  /** The in-flow placeholder that reserves the plate's width in the bar's row
   *  (see .hud-needs-col in theme.css). Hidden with the plate so an unarmed
   *  HUD costs .hud-left nothing at all. */
  private readonly needsCol: HTMLElement;
  private readonly needsCardsEl: HTMLElement;
  private readonly needRows: Map<
    string,
    { row: HTMLElement; fill: HTMLElement; band: HTMLElement }
  > = new Map();
  /** Whom the player's own circle currently depicts — guards a per-tick rebuild. */
  private portraitKey = '';
  private readonly panel: HTMLElement;
  private readonly panelTitle: HTMLElement;
  private readonly panelBody: HTMLElement;
  private readonly travelChip: HTMLButtonElement;
  /** The place on screen the player may travel to (setTravelTarget). Kept so
   *  the hud refresh, which takes the Hasten whip down when no ride is on,
   *  puts the Travel chip back instead of hiding it (bug inbox 10-29: a
   *  place seen from afar said "Travel here" with no chip to do it). */
  private travelTarget: { id: string; name: string } | null = null;
  private readonly pendingChip: HTMLButtonElement;
  private readonly followChip: HTMLButtonElement;
  private readonly tailChip: HTMLButtonElement;
  private readonly cinemaChip: HTMLButtonElement;
  /** The errand strip above the tab row — every standing chip's one home. */
  private readonly errands: HTMLElement;
  /** The chronicle's unread count on the tab row (setUnread). */
  private readonly unreadEl: HTMLElement;
  /** The lines the chronicle set aside while its margin was lent out (a
   *  parley or the route dock), newest first. The badge counts them; the
   *  Journal shows them at its head until it is next opened (bug inbox
   *  10-29: the badge counted toasts that vanished, with nothing to read). */
  private setAside: string[] = [];
  /** The set-aside lines the open Journal shows (taken when it opened). */
  private journalAside: string[] = [];
  /** The Before You tab's own name and key: setMattersDue adds to it, never
   *  replaces it (bug inbox 10-20: a quiet week blanked the tooltip — then
   *  on the Council tab, which carried the badge until deeds book P4). */
  private mattersTitle = '';
  private tails: { id: string; name: string }[] = [];
  /** PAGE QUICK MENU (user 11-08 / bug 155656): standing button beside the purse. */
  private readonly pageChip: HTMLButtonElement;
  private pageState: PageStateView | null = null;
  private pagePop: HTMLElement | null = null;
  private readonly pagePicker = new PagePicker();
  private pageCallable = false;
  private pageCalling = false;
  private pageChipAt = 0;
  /** While he walks to you, the face is looked at again shortly. */
  private pageWatch: number | null = null;
  private readonly inviteChip: HTMLButtonElement;
  private readonly inviteYes: HTMLButtonElement;
  private readonly inviteNo: HTMLButtonElement;
  private invite: { name: string; home_name: string } | null = null;
  private inviteAnswering = false;
  private pending: import('../net/BackendAPI').TravelPendingInfo | null = null;
  private canSetOut = false;
  /** Two clicks within a breath cancel the plan (no modal to build). */
  private cancelArmedAt = 0;
  /** The pending chip's set_out is in flight (its sally card or roll): a second click waits. */
  private settingOut = false;
  /** The Journal's two leaves. Deeds and All are gone (bug inbox 2026-10-20):
   *  deeds live in the Deeds window only. */
  private journalTab: 'conversations' | 'chronicle' = 'conversations';
  private circleQuery = '';
  private courtSort: 'az' | 'role' = 'az';
  private knownSort: 'home' | 'az' = 'home';

  /** The player's keep and whether they stand away from it — for the
   *  satchel map's "road home" default. Null while the HUD is cold. */
  homeTarget(): { id: string; name: string; away: boolean } | null {
    const h = this.hud;
    if (!h?.home) return null;
    const away = !h.location.chain.some((l) => l.id === h.home!.id);
    return { id: h.home.id, name: h.home.name, away };
  }
  private api: BackendAPI | null = null;
  private hud: PlayerHud | null = null;
  private open: PanelKind | null = null;
  private mapOverlayBusy = false;

  constructor(
    parent: HTMLElement,
    private readonly card: CharacterCard,
    private readonly notify: (text: string) => void,
    /** A margin notice that waits (UIOverlay.pushPrompt with no buttons): the
     *  moot morning is announced this way, never as a toast. */
    private readonly sticky?: {
      push: (text: string, key: string) => void;
      clear: (key: string) => void;
    },
  ) {
    this.uiParent = parent;
    // THE SHEET. A panel rises from the tab row as a folio leaf: the gilt
    // double rule, two corner flourishes, a small-caps title over a lozenge.
    this.panel = document.createElement('div');
    this.panel.className = 'hud-panel fo-frame';
    this.panel.style.display = 'none';
    this.panel.innerHTML =
      corners() +
      '<div class="hud-panel-head"><span class="hud-panel-title"></span>' +
      `<span class="fo-div"><span class="fo-ico">${iconSvg('lozenge')}</span></span>` +
      '<button class="hud-panel-close" title="Close (Esc)">✕</button></div>' +
      '<div class="hud-panel-body"></div>';
    parent.appendChild(this.panel);
    this.panelTitle = this.panel.querySelector('.hud-panel-title') as HTMLElement;
    this.panelBody = this.panel.querySelector('.hud-panel-body') as HTMLElement;
    (this.panel.querySelector('.hud-panel-close') as HTMLButtonElement).addEventListener('click', () =>
      this.closePanel(),
    );

    // THE ERRAND STRIP. Every standing errand — a road to take, a plan
    // waiting on its hour, a tail, a page at his post, a guest's ask — is one
    // pill in one strip above the tab row. The strip lays them out; nothing
    // here computes a position.
    this.errands = document.createElement('div');
    this.errands.className = 'hud-errands';
    parent.appendChild(this.errands);

    // Captive pill (W2a): crisp alert in the errand strip opening the Wars ransom card.
    this.captiveChip = document.createElement('button');
    this.captiveChip.className = 'hud-travel hud-captive fo-pill';
    this.captiveChip.style.cssText = 'display:none;border-color:var(--fo-rubric,#c45444);color:var(--fo-rubric,#d9725a);';
    this.captiveChip.addEventListener('click', () =>
      window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'wars' } })),
    );
    this.errands.appendChild(this.captiveChip);

    // "Travel here" — shown whenever the camera is somewhere the character
    // is not (tiers set the target; SceneManager clears it on every switch).
    this.travelChip = document.createElement('button');
    this.travelChip.className = 'hud-travel fo-pill';
    this.travelChip.style.display = 'none';
    this.errands.appendChild(this.travelChip);

    // (The old "road home" chip is retired — the road home lives in the
    // satchel's map now, where a lord would actually keep it.)

    // The standing plan: departure hour, then the muster call, then the ride.
    // (One chip, three tenses — it replaces nothing and forgets nothing.)
    this.pendingChip = document.createElement('button');
    this.pendingChip.className = 'hud-travel hud-pending fo-pill';
    this.pendingChip.style.display = 'none';
    this.pendingChip.addEventListener('click', () => void this.onPendingClick());
    this.errands.appendChild(this.pendingChip);
    window.addEventListener('sovereign:pending-trip', () => void this.refresh());

    // The tail (travel epic M4): who you are trailing. The tiers walk you;
    // this chip is the standing state and the way out.
    this.followChip = document.createElement('button');
    this.followChip.className = 'hud-travel hud-follow fo-pill';
    this.followChip.style.display = 'none';
    this.followChip.title = 'Stop following';
    this.followChip.addEventListener('click', () => followMode.stop('you let them go'));
    this.errands.appendChild(this.followChip);
    window.addEventListener('sovereign:follow', (e) => {
      const t = (e as CustomEvent<{ target: { name: string } | null }>).detail?.target;
      if (t) {
        chipFace(this.followChip, 'follow', `Following ${t.name}`);
        this.followChip.style.display = '';
      } else {
        this.followChip.style.display = 'none';
      }
    });

    // The reverse tail: souls keeping to YOUR heels ([follow] agreed in
    // parley). Click bids them all stay.
    this.tailChip = document.createElement('button');
    this.tailChip.className = 'hud-travel hud-follow fo-pill';
    this.tailChip.style.display = 'none';
    this.tailChip.title = 'Bid them stay';
    this.tailChip.addEventListener('click', () => {
      // Once they are released the street re-reads them (its following_you was stale until
      // the next poll, swarm S5.7); the keep's roster takes it on its next read.
      void Promise.allSettled(this.tails.map((t) => this.api?.followRelease(t.id)))
        .then(() => window.dispatchEvent(new Event('sovereign:refresh-life')));
      this.tails = [];
      this.tailChip.style.display = 'none';
    });
    this.errands.appendChild(this.tailChip);
    window.addEventListener('sovereign:tails', (e) => {
      const tails =
        (e as CustomEvent<{ tails: { id: string; name: string }[] }>).detail?.tails ?? [];
      this.tails = tails;
      if (tails.length) {
        chipFace(
          this.tailChip,
          'follow',
          `${tails.map((t) => t.name).join(', ')} follow${tails.length === 1 ? 's' : ''} you`,
        );
        this.tailChip.style.display = '';
      } else {
        this.tailChip.style.display = 'none';
      }
    });

    // The conversation camera. Shown only while a conversation is open —
    // there is nothing to frame otherwise — and clickable, because that is
    // the affordance that always works. It is a segment of the time capsule,
    // bottom-right, beside Sneak (the taskbar it used to ride is retired).
    //
    // The KEY is Alt+C, not C, and the reason is worth writing down: the
    // dialogue input holds focus for most of a parley, so a plain letter
    // would type itself into the player's own reply. Alt+letter inserts
    // nothing, and this listener is capture-phase on the window so it runs
    // BEFORE DialoguePanel's stopPropagation. (Plain C is also long since
    // spoken for — it opens your own dossier, twenty lines below.)
    this.cinemaChip = document.createElement('button');
    this.cinemaChip.className = 'fo-copt hud-cinema';
    this.cinemaChip.innerHTML = `<span class="fo-ico">${iconSvg('cinema')}</span>`;
    this.cinemaChip.style.display = 'none';
    this.cinemaChip.addEventListener('click', () => cinematicCamera.toggle());
    const paintCinema = (): void => {
      if (!cinematicCamera.armed) {
        this.cinemaChip.style.display = 'none';
        return;
      }
      const on = cinematicCamera.active;
      // The icon IS the button; the words live in the tooltip.
      this.cinemaChip.title = on
        ? 'Cinematic view is ON — back to the strategy view (Alt+C)'
        : 'Cinematic view is off — drop to eye level (Alt+C)';
      this.cinemaChip.setAttribute('aria-pressed', on ? 'true' : 'false');
      this.cinemaChip.classList.toggle('on', on);
      this.cinemaChip.style.display = '';
    };
    window.addEventListener('sovereign:cinematic', paintCinema);
    window.addEventListener(
      'keydown',
      (e) => {
        if (!e.altKey || e.ctrlKey || e.metaKey) return;
        if (e.key.toLowerCase() !== 'c') return;
        if (document.body.classList.contains('menu-open')) return;
        if (!cinematicCamera.armed) return;
        e.preventDefault();
        cinematicCamera.toggle();
      },
      true,
    );

    // CALL THE PAGE (user 11-08). It replaces the valet chip that showed
    // only for a page holding a post or on leave: after a "leave us" the page
    // read as attending and the chip never came, so there was no way to call
    // him back. This button stands on the lord's card beside the purse
    // whenever he has a page, and he always comes on his own feet: at once
    // from earshot, otherwise sent for (/api/page/call). Never a teleport.
    // It goes in the purse row below.
    this.pageChip = document.createElement('button');
    this.pageChip.className = 'hud-findme hud-page-call';
    this.pageChip.style.display = 'none';
    this.pageChip.addEventListener('click', () => void this.togglePageMenu());
    window.addEventListener('sovereign:page-changed', () => void this.refreshPageChip(true));

    // The road shared (travel epic M6): a guest's ask for your company.
    // One chip to read it; two buttons to answer it.
    this.inviteChip = document.createElement('button');
    this.inviteChip.className = 'hud-travel hud-invite fo-pill';
    this.inviteChip.style.display = 'none';
    this.inviteChip.addEventListener('click', () => {
      this.inviteAnswering = true;
      this.inviteChip.style.display = 'none';
      this.inviteYes.style.display = '';
      this.inviteNo.style.display = '';
    });
    this.errands.appendChild(this.inviteChip);
    this.inviteYes = document.createElement('button');
    this.inviteYes.className = 'hud-travel hud-invite hud-invite-yes fo-pill';
    this.inviteYes.textContent = '✓ Ride along';
    this.inviteYes.style.display = 'none';
    this.inviteYes.addEventListener('click', () => void this.answerInvite(true));
    this.errands.appendChild(this.inviteYes);
    this.inviteNo = document.createElement('button');
    this.inviteNo.className = 'hud-travel hud-invite hud-invite-no fo-pill';
    this.inviteNo.textContent = '✗ Beg off';
    this.inviteNo.style.display = 'none';
    this.inviteNo.addEventListener('click', () => void this.answerInvite(false));
    this.errands.appendChild(this.inviteNo);

    // THE PAGE. .hud-bar is no longer a band: it is the foot of the page, a
    // zero-height anchor whose three children sit in the margins — the lord
    // card (left), the tab row (centre), the time cluster (right). The CSS
    // zones (--cm-*) place them; nothing is measured here.
    this.root = document.createElement('div');
    this.root.className = 'hud-bar';
    parent.appendChild(this.root);

    // --- left margin: THE LORD CARD -----------------------------------
    // A folio leaf: the ring portrait, the name in small caps, the title
    // line, a lozenge rule, the place with find-me and the keep, the needs as
    // gilt bars with their condition chips, then the purse and the lantern.
    // It folds to the ring alone (remembered), and folds itself when a
    // parley opens (below, off the body's dock class) with the fold button
    // left working, so the player can open it again mid-talk (user,
    // 2026-11-03). The parley's own fold is never written to storage.
    const left = document.createElement('div');
    left.className = 'hud-left fo-frame';
    left.innerHTML = corners();

    const fold = document.createElement('button');
    fold.className = 'hud-fold';
    fold.type = 'button';
    const paintFold = (folded: boolean): void => {
      left.classList.toggle('hud-folded', folded);
      fold.innerHTML = `<span class="fo-ico">${iconSvg(folded ? 'chevron-right' : 'chevron-left')}</span>`;
      fold.title = folded ? 'Unfold the lord card' : 'Fold the lord card to the ring';
      fold.setAttribute('aria-expanded', String(!folded));
    };
    const docked = (): boolean =>
      document.body.classList.contains('parley-dock-right') ||
      document.body.classList.contains('parley-dock-left');
    paintFold(readFolded());
    fold.addEventListener('click', () => {
      const folded = !left.classList.contains('hud-folded');
      paintFold(folded);
      // A click mid-parley is for this talk only: the remembered fold is the
      // player's choice OUT of a talk, restored when it closes.
      if (!docked()) writeFolded(folded);
    });
    // A parley opening folds the card once (an edge, not a hold: a click to
    // unfold mid-talk stands); closing it restores the remembered fold.
    let wasDocked = docked();
    if (wasDocked) paintFold(true);
    new MutationObserver(() => {
      const now = docked();
      if (now === wasDocked) return;
      wasDocked = now;
      paintFold(now ? true : readFolded());
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });

    const head = document.createElement('div');
    head.className = 'hud-head';
    this.portraitHost = document.createElement('button');
    this.portraitHost.className = 'hud-portrait-btn';
    this.portraitHost.title = 'Your character (C)';
    this.portraitHost.addEventListener('click', () => void this.openSelf());
    const idBox = document.createElement('div');
    idBox.className = 'hud-id';
    this.nameEl = document.createElement('div');
    this.nameEl.className = 'hud-name';
    this.nameEl.textContent = '…';
    this.subEl = document.createElement('div');
    this.subEl.className = 'hud-sub';
    idBox.append(this.nameEl, this.subEl);
    head.append(this.portraitHost, idBox);

    const rule = document.createElement('div');
    rule.className = 'fo-div hud-rule';
    rule.innerHTML = `<span class="fo-ico">${iconSvg('lozenge')}</span>`;

    const locRow = document.createElement('div');
    locRow.className = 'hud-locrow';
    this.locEl = document.createElement('span');
    this.locEl.className = 'hud-loc';
    const findBtn = document.createElement('button');
    findBtn.className = 'hud-findme';
    findBtn.innerHTML = `<span class="fo-ico">${iconSvg('find-me')}</span>`;
    findBtn.title = 'Go to my location';
    findBtn.addEventListener('click', () => this.findMe());
    // Your keep, one click away: view the castle grounds — if you aren't
    // there, the scene offers "Travel here" as always (looking ≠ visiting).
    const keepBtn = document.createElement('button');
    keepBtn.className = 'hud-findme hud-keep';
    keepBtn.innerHTML = `<span class="fo-ico">${iconSvg('keep')}</span>`;
    keepBtn.title = 'Your keep';
    keepBtn.addEventListener('click', () => {
      const home = this.hud?.home;
      if (home) keepBtn.title = `Your keep — ${home.name}`;
      this.goKeep();
    });
    locRow.append(this.locEl, findBtn, keepBtn);

    // THE VITALS. Four labelled gilt bars (Health, Energy, Stress, Piety — plus
    // a fifth Thirst bar for a vampire lord), each row: the vital's name, the
    // track, the band word. The plate keeps the card's full inner width (222px,
    // never less than 220px), so nothing truncates; the condition chips wrap
    // beneath it and the card grows upward.
    this.needsCol = document.createElement('div');
    this.needsCol.className = 'hud-needs-col';
    this.needsCol.hidden = true;
    this.needsStrip = document.createElement('div');
    this.needsStrip.className = 'hud-needs';
    this.needsStrip.hidden = true;
    for (const key of NEED_KEYS) {
      const row = document.createElement('div');
      row.className = 'hud-need';
      row.style.display = 'none';
      const nameEl = document.createElement('span');
      nameEl.className = 'hud-need-name';
      nameEl.textContent = NEED_LABELS[key];
      const trackEl = document.createElement('div');
      trackEl.className = 'hud-need-track';
      const fillEl = document.createElement('div');
      fillEl.className = 'hud-need-fill';
      // The band word in the lord's own vocabulary — "sore", "tired",
      // "frustrated". The bar says how far down he is; this says what it
      // feels like.
      const bandEl = document.createElement('span');
      bandEl.className = 'hud-need-band';
      trackEl.appendChild(fillEl);
      row.append(nameEl, trackEl, bandEl);
      this.needsStrip.appendChild(row);
      this.needRows.set(key, { row, fill: fillEl, band: bandEl });
    }
    this.needsCardsEl = document.createElement('div');
    this.needsCardsEl.className = 'hud-needs-cards';
    this.needsStrip.appendChild(this.needsCardsEl);
    this.needsCol.appendChild(this.needsStrip);

    // The purse, always in the corner of your eye (finances epic M1), and
    // the light in hand beside it (room lighting, WP-INV).
    const purseRow = document.createElement('div');
    purseRow.className = 'hud-purse';
    this.coinChip = document.createElement('button');
    this.coinChip.className = 'hud-findme hud-coin';
    chipFace(this.coinChip, 'purse', '…');
    this.coinChip.title = 'The Coffers (G)';
    this.coinChip.addEventListener('click', () => this.coffersBtn.click());
    this.lightChip = document.createElement('button');
    this.lightChip.className = 'hud-findme hud-light';
    this.lightChip.style.display = 'none';
    // The satchel is where a light is put out, so a click opens the satchel.
    this.lightChip.addEventListener('click', () => this.satchelBtn.click());
    purseRow.append(this.coinChip, this.lightChip, this.pageChip);
    window.addEventListener('sovereign:carried-light', (e) => {
      const c = (e as CustomEvent<{ carried: CarriedLight | null }>).detail?.carried ?? null;
      this.setCarriedLight(c);
    });

    left.append(fold, head, rule, locRow, this.needsCol, purseRow);

    // --- foot, centre: THE TAB ROW ------------------------------------
    // Three semantic clusters — People, Statecraft, Records — followed by the
    // main vertical divider and personal Satchel. Moot's duplicate button is
    // retired; M still opens Deeds at the court / cases-in-hand tab.
    const center = document.createElement('div');
    center.className = 'hud-center fo-tabrow';
    const tab = (icon: string, title: string, label: string): HTMLButtonElement => {
      const b = document.createElement('button');
      b.className = 'hud-group fo-tab';
      b.innerHTML = `<span class="hud-group-glyph fo-ico">${iconSvg(icon)}</span>`;
      b.title = title;
      b.dataset.label = label;
      return b;
    };
    const gap = (): HTMLSpanElement => {
      const g = document.createElement('span');
      g.className = 'fo-tab-gap';
      return g;
    };
    let journalBtn: HTMLButtonElement | null = null;
    const groupTab = (kind: PanelKind): HTMLButtonElement => {
      const g = GROUPS.find((x) => x.kind === kind)!;
      const b = tab(g.icon, `${PANEL_TITLES[g.kind]} (${g.key.toUpperCase()})`, g.label);
      if (g.door) {
        b.dataset.tab = g.door;
        if (g.door === 'council') (this as { councilBtn: HTMLButtonElement }).councilBtn = b;
        else (this as { realmsBtn: HTMLButtonElement }).realmsBtn = b;
        return b;
      }
      b.dataset.panel = g.kind;
      if (g.kind === 'journal') journalBtn = b;
      b.addEventListener('click', () => void this.toggle(g.kind));
      return b;
    };

    // Cluster 1 — People: House (F), Court (T), Known (K), Realms (R)
    center.append(groupTab('family'), groupTab('court'), groupTab('known'), groupTab('realms'), gap());

    // Cluster 2 — Statecraft: Council (N), Economy (G), Towns (O), War (X), Intrigue (P)
    this.coffersBtn = tab('coffers', 'The Economy — the steward’s account (G)', 'Economy');
    this.coffersBtn.dataset.tab = 'coffers';
    this.townsBtn = tab('town', 'The Towns — your county’s towns, and what their reeves account for (O)', 'Towns');
    this.townsBtn.dataset.tab = 'towns';
    this.warBtn = tab('war', 'The Military — the muster, the claims, the wars and the realm (X)', 'War');
    this.warBtn.dataset.tab = 'military';
    this.intrigueBtn = tab('sneak', 'Intrigue — your schemes, and those you know of (P)', 'Intrigue');
    this.intrigueBtn.dataset.tab = 'intrigue';
    center.append(groupTab('council'), this.coffersBtn, this.townsBtn, this.warBtn, this.intrigueBtn, gap());

    // Cluster 3 — Records: Before You (B), Deeds (L), Journal (J)
    const mb = tab('quill', 'Before You — the matters that await you (B)', 'Before You');
    mb.dataset.tab = 'matters';
    mb.addEventListener('click', () => this.onMatters?.());
    (this as { mattersBtn: HTMLButtonElement }).mattersBtn = mb;
    this.mattersTitle = mb.title;
    this.deedsBtn = tab('scroll', 'Deeds — every deed you know of (L)', 'Deeds');
    this.deedsBtn.dataset.tab = 'deeds';
    center.append(mb, this.deedsBtn, groupTab('journal'));

    // Main divider + Personal: Satchel (I)
    const sep = document.createElement('span');
    sep.className = 'fo-tab-sep';
    this.satchelBtn = tab('satchel', 'Satchel (I)', 'Satchel');
    this.satchelBtn.dataset.tab = 'satchel';
    center.append(sep, this.satchelBtn);

    this.unreadEl = document.createElement('span');
    this.unreadEl.className = 'hud-unread';
    this.unreadEl.style.display = 'none';
    this.unreadEl.title = 'Lines the chronicle set aside — open the Journal (J)';
    (journalBtn ?? center).appendChild(this.unreadEl);

    // --- foot, right: THE TIME CLUSTER ------------------------------------
    // Sneak, A minute and Wait as joined capsule segments; the cinema toggle
    // joins at the left when it is armed. The clock hangs top-centre as its
    // own plaque — easy to find, always on.
    const right = document.createElement('div');
    right.className = 'hud-right';
    this.clockEl = document.createElement('div');
    this.clockEl.className = 'hud-clock';
    this.clockEl.innerHTML =
      '<span class="clock-date">—</span>' +
      `<span class="clock-sep"><span class="fo-ico">${iconSvg('lozenge')}</span></span>` +
      '<span class="clock-time">—</span>';
    parent.appendChild(this.clockEl);
    // THE DATE OPENS THE CALENDAR. Only the date takes the pointer — the rest
    // of the plaque still lets clicks through to the scene (theme.css). The
    // sheet is made HERE, before the hotkey listener below, so its capture
    // handler runs first: while it is up it owns Escape, and neither the
    // panel beneath nor the pause menu hears that key.
    // The appointment composer sits ABOVE the calendar, so it is made first:
    // its capture listener then takes Esc before the calendar's does.
    this.appointments = new AppointmentComposer(parent);
    this.calendar = new CalendarSheet(parent, { dossierOpen: () => this.card.isOpen() });
    const origCalOpen = this.calendar.open.bind(this.calendar);
    this.calendar.open = (opts) => {
      origCalOpen(opts);
      if (this.calendar.isOpen) emitTutorialAction('open_calendar');
    };
    CalendarSheet.setArrangeHandler((iso) => this.appointments.open({ door: 'page', date: iso }));
    // VISITS (11-05): the letter he writes is the invitation; the overlay that owns the
    // letter book opens it (UIOverlay listens), the calendar steps aside
    CalendarSheet.setInviteVisitHandler((iso) => {
      this.calendar.close();
      window.dispatchEvent(new CustomEvent('sovereign:visit-invite', { detail: { iso } }));
    });
    const dateEl = this.clockEl.querySelector('.clock-date') as HTMLElement;
    dateEl.title = 'The calendar (H)';
    dateEl.setAttribute('role', 'button');
    dateEl.addEventListener('click', () => this.calendar.toggle());
    this.sneakBtn = document.createElement('button');
    this.sneakBtn.className = 'tick-button hud-turn hud-sneak fo-copt';
    this.sneakBtn.innerHTML = `Sneak <span class="tick-glyph fo-ico">${iconSvg('sneak')}</span>`;
    this.sneakBtn.title =
      'Sneak — move unseen until you are caught or stand tall (V). Sight breaks it; noises where none should be draw suspicion. Knocking, hailing, or talking announces you.';
    this.sneakBadge = document.createElement('span');
    this.sneakBadge.className = 'hud-sneak-badge';
    this.sneakBadge.style.display = 'none';
    window.addEventListener('sovereign:room-light', ((e: CustomEvent<{ level?: string | null; held?: string | null }>) => {
      if (e.detail && 'level' in e.detail) this.lightLevel = e.detail.level ?? null;
      if (e.detail && 'held' in e.detail) this.carryingLight = !!e.detail.held;
      this.paintSneakBadge();
    }) as EventListener);
    window.addEventListener('sovereign:carried-light', ((e: CustomEvent<{ carried?: { light?: string } | null }>) => {
      this.carryingLight = !!e.detail?.carried?.light;
      this.paintSneakBadge();
    }) as EventListener);
    this.waitBtn = document.createElement('button');
    this.waitBtn.className = 'tick-button hud-turn hud-wait fo-copt';
    this.waitBtn.innerHTML = WAIT_LABEL;
    this.waitBtn.title =
      'Wait — pass minutes or hours, or retire to bed until morning (press Space to pass one minute).';
    this.spanBtn = document.createElement('button');
    this.spanBtn.className = 'tick-button hud-turn hud-span fo-copt';
    this.spanBtn.innerHTML = SPAN_LABEL;
    this.spanBtn.title = 'The Span — let days or weeks pass while your household keeps its routine.';
    const syncSpanState = (): void => {
      const b = document.body.classList;
      const reason = b.contains('journey-party')
        ? 'You are on the road — use the travel bar instead.'
        : b.contains('parley-dock-right') || b.contains('parley-dock-left')
          ? 'Finish your parley before keeping a span.'
          : null;
      this.spanBtn.classList.toggle('hud-span-off', !!reason);
      this.spanBtn.setAttribute('aria-disabled', reason ? 'true' : 'false');
      this.spanBtn.title = reason ?? 'The Span — let days or weeks pass while your household keeps its routine.';
    };
    syncSpanState();
    new MutationObserver(syncSpanState).observe(document.body, { attributes: true, attributeFilter: ['class'] });
    const timeCap = document.createElement('div');
    timeCap.className = 'hud-timecap fo-cap';
    timeCap.append(this.cinemaChip, this.sneakBadge, this.sneakBtn, this.waitBtn, this.spanBtn);
    right.append(timeCap);

    this.root.append(left, center, right);

    // Hotkeys (never while typing or while a menu screen is up; Escape
    // closes the open panel first).
    window.addEventListener(
      'keydown',
      (e) => {
        if (document.body.classList.contains('menu-open')) return;
        // The Controls sheet owns the keyboard while it is up (its own capture
        // handler closes it on Esc; the panel beneath must not also react).
        if (document.body.classList.contains('controls-open')) return;
        // So does the calendar (its handler, registered first, closes it on Esc).
        if (document.body.classList.contains('calendar-open')) return;
        // And the Span's book (SpanBook.onKey; the pause menu's Esc stays).
        if (document.body.classList.contains('span-book-open')) return;
        // And the fresh-world tutorial welcome card (its own Escape dismisses it).
        if (document.querySelector('.tut-welcome-veil')) return;
        const t = e.target as HTMLElement | null;
        if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
        if (e.key === 'Escape') {
          // The dossier (and its overlays) sit ABOVE the panel and take Escape
          // first — their own handlers close them. Only a bare panel closes here.
          if (this.card.isOpen()) return;
          // So does a book opened over the panel (the Journal's "Open the
          // deed"): the book's own handler shuts it, the panel the next Esc.
          const fwSel = document.body.classList.contains('map-overlay-open')
            ? '.fw-panel:not(.ccw-panel):not(.mhw-panel):not(.pmw-docked)'
            : '.fw-panel';
          if ([...document.querySelectorAll<HTMLElement>(fwSel)].some((b) => b.style.display === 'flex')) return;
          if (this.open) {
            e.stopImmediatePropagation();
            this.closePanel();
            return;
          }
        }
        if (e.ctrlKey || e.altKey || e.metaKey) return;
        if (e.key === 'Tab' && !e.shiftKey) {
          if (e.repeat) {
            e.preventDefault();
            e.stopImmediatePropagation();
            return;
          }
          if (
            document.body.classList.contains('bug-open')
            || document.body.classList.contains('appt-open')
            || document.body.classList.contains('codex-open')
            || (t && t.tagName === 'SELECT')
          ) {
            return;
          }
          const onOverlay = document.body.classList.contains('map-overlay-open');
          const modalUp = [
            '.char-card-veil',
            '.fw-panel:not(.ccw-panel):not(.mhw-panel):not(.pmw-docked)',
            '.trip-planner', '.letter-panel', '.hud-panel', '.wardrobe-panel',
            '.srch-panel', '.body-search', '.rest-pop', '.tut-codex-veil',
            '.tut-welcome-veil', '.tut-ctx-card', '.intro-layer', '.sally-pop', '.wait-pop', '.wait-sheet', '.hud-page-pop',
          ].some((sel) =>
            Array.from(document.querySelectorAll<HTMLElement>(sel)).some(
              (n) => n.style.display !== 'none' && !n.hidden && (!onOverlay || getComputedStyle(n).display !== 'none'),
            ),
          );
          if (modalUp) return;
          const s = nav();
          if (!s) return;
          if (s.mapOverlay?.active()) {
            e.preventDefault();
            e.stopImmediatePropagation();
            if (this.mapOverlayBusy) return;
            if (s.mapOverlay.info()?.stale) {
              s.mapOverlay.commit();
              emitTutorialAction('return_from_map');
              if (this.hud) gotoNav(this.hud.location.nav, { focusPlayer: true });
              return;
            }
            this.mapOverlayBusy = true;
            void s.mapOverlay.returnToBase()
              .then((ok) => {
                if (ok) emitTutorialAction('return_from_map');
              })
              .finally(() => {
                this.mapOverlayBusy = false;
              });
            return;
          }
          const curTier = s.tier();
          if (curTier === 'interior' || curTier === 'settlement') {
            e.preventDefault();
            e.stopImmediatePropagation();
            if (this.mapOverlayBusy) return;
            this.mapOverlayBusy = true;
            emitTutorialAction('open_map_overlay');
            void s.goto('overworld', { focusPlayer: true, mapOverlay: true })
              .finally(() => {
                this.mapOverlayBusy = false;
              });
            return;
          }
        }
        // SPACE SPENDS A MINUTE — but never mid-parley. A conversation has its
        // own clock (a turn costs a minute per sixty words) and its own text
        // box, and a stray space in a talk must stay a stray space. The typing
        // guard above already covers the input itself; this covers a parley
        // that is open with focus anywhere else on the page.
        if (e.key === ' ' || e.code === 'Space') {
          if (
            document.body.classList.contains('parley-dock-right')
            || document.body.classList.contains('parley-dock-left')
          ) {
            return;
          }
          e.preventDefault();          // else the page scrolls under the scene
          e.stopImmediatePropagation();
          this.onQuickMinute?.();
          return;
        }
        const key = e.key.toLowerCase();
        if (key === 'c') void this.openSelf();
        else if (key === 'i') this.satchelBtn.click();
        else if (key === 'g') this.coffersBtn.click();
        else if (key === 'o') this.townsBtn.click();
        else if (key === 'x') this.warBtn.click();
        else if (key === 'l') this.deedsBtn.click();
        else if (key === 'p') this.intrigueBtn.click();
        else if (key === 'm') this.openMoot();
        else if (key === 'v') this.sneakBtn.click();
        else if (key === 'b') this.onMatters?.();
        else {
          const g = GROUPS.find((x) => x.key === key);
          if (g?.door === 'council') this.councilBtn.click();
          else if (g?.door === 'rulers') this.realmsBtn.click();
          else if (g) void this.toggle(g.kind);
        }
      },
      true,
    );
  }

  /** The chronicle set `n` lines aside while its margin was lent out (see
   *  UIOverlay.pushEvent); 0 clears the badge. */
  /** The Before You tab's count of matters that fall due within the week
   *  (matters epic: the pulse's summary); 0 hides it. */
  setMattersDue(n: number): void {
    const btn = this.mattersBtn;
    if (!btn) return;
    if (!this.mattersBadge) {
      const b = document.createElement('span');
      b.className = 'hud-tab-badge';
      if (getComputedStyle(btn).position === 'static') btn.style.position = 'relative';
      btn.appendChild(b);
      this.mattersBadge = b;
    }
    const el = this.mattersBadge;
    if (n <= 0) {
      el.style.display = 'none';
      el.textContent = '';
      btn.title = this.mattersTitle;
      return;
    }
    el.textContent = n > 9 ? '9+' : String(n);
    el.style.display = '';
    btn.title = `${this.mattersTitle} — ${n === 1 ? 'a matter falls due this week' : `${n} matters fall due this week`}`;
  }

  /** The Deeds tab's count of deeds new to him since he last closed the
   *  book (deeds book P4), in the Before You badge's markup; 0 hides it. */
  setDeedsNew(n: number): void {
    const btn = this.deedsBtn;
    if (!btn) return;
    if (!this.deedsBadge) {
      const b = document.createElement('span');
      b.className = 'hud-tab-badge';
      if (getComputedStyle(btn).position === 'static') btn.style.position = 'relative';
      btn.appendChild(b);
      this.deedsBadge = b;
      this.deedsTitle = btn.title;
    }
    const el = this.deedsBadge;
    if (n <= 0) {
      el.style.display = 'none';
      el.textContent = '';
      btn.title = this.deedsTitle;
      return;
    }
    el.textContent = n > 9 ? '9+' : String(n);
    el.style.display = '';
    btn.title = `${this.deedsTitle} — ${n === 1 ? 'a deed new to you' : `${n} deeds new to you`}`;
  }

  /** Update the War tab alert badge and captive errand pill from PlayerHud. */
  private applyWarAlert(h: PlayerHud): void {
    const btn = this.warBtn;
    if (!this.warBadge) {
      const b = document.createElement('span');
      b.className = 'hud-tab-badge';
      if (getComputedStyle(btn).position === 'static') btn.style.position = 'relative';
      btn.appendChild(b);
      this.warBadge = b;
      this.warTitle = btn.title;
    }
    const wa = h.war_alert;
    const urgent = !!(wa && (wa.under_siege || wa.captive));
    const count = wa ? (wa.pending_offers || 0) + (wa.active_wars || 0) : 0;
    if (wa && (urgent || count > 0)) {
      this.warBadge.textContent = urgent ? '!' : count > 9 ? '9+' : String(count);
      this.warBadge.style.display = '';
      this.warBadge.style.background = urgent ? '#c93c2e' : '';
      this.warBadge.style.color = urgent ? '#fff5eb' : '';
      btn.title = wa.headline || this.warTitle;
    } else {
      this.warBadge.style.display = 'none';
      this.warBadge.textContent = '';
      btn.title = this.warTitle;
    }
    const cap = h.captivity;
    if (cap) {
      const pd = cap.price_demand;
      chipFace(this.captiveChip, 'warn', `Captive of ${cap.captor_name} · ${pd ? pd.price_label || 'Terms demanded' : fmtLSDCompact(cap.ransom_pence)}`);
      this.captiveChip.title = pd
        ? `Held at ${cap.where_name} (${cap.days_held}d) — ${pd.price_label || 'captor demands terms'}; open Military book to answer`
        : `Held at ${cap.where_name} (${cap.days_held}d) — open Military book to pay ransom`;
      this.captiveChip.style.display = '';
    } else {
      this.captiveChip.style.display = 'none';
    }
  }

  /** THE MOOT (deeds book P9: the old Moot Roll retired into the book): the
   *  tab, its key M, and Before You's justice door open the Deeds book at the
   *  court - In hand unfolded, every case and the next sitting's line. */
  openMoot(): void {
    // no Journal or My House sheet left open under the book (as toggle() shuts the last)
    if (this.open) this.closePanel();
    (window as Window & { __sovereignOpenCourt?: () => void }).__sovereignOpenCourt?.();
  }

  /** A chronicle line the player could not see (UIOverlay.pushEvent while
   *  the margin is yielded): kept for the Journal's head. */
  noteSetAside(text: string): void {
    this.setAside.unshift(text);
    if (this.setAside.length > 30) this.setAside.length = 30;
  }

  setUnread(n: number): void {
    if (n <= 0) {
      this.unreadEl.style.display = 'none';
      this.unreadEl.textContent = '';
      return;
    }
    this.unreadEl.textContent = n > 99 ? '99+' : String(n);
    this.unreadEl.style.display = '';
  }

  /** Wire the API and start listening for world changes. */
  connect(api: BackendAPI): void {
    this.api = api;
    navApi = api;
    navSay = this.notify;
    PORTRAIT_BASE = api.base;
    this.sneakBtn.addEventListener('click', () => void this.toggleSneak());
    this.calendar.connect(api);
    this.appointments.connect(api);
    void this.refresh();
    void this.refreshPageChip(true);
    // Time moves without a tick (sleep, walking, talk, waiting all announce
    // 'sovereign:time'), and a tick's own payload carries the weather map. So
    // the sky is re-read here when the date rolls or 15+ game-minutes have
    // passed since the last map: wake to today's sky, watch the fog lift.
    window.addEventListener('sovereign:time', () => {
      if (this.weatherStale()) void this.refresh(true);
    });
    window.addEventListener('sovereign:tick', () => {
      this.weatherStale(); // the tick payload carries the map: just note the moment
      void this.refresh();
      void this.refreshPageChip();
    });
    window.addEventListener('sovereign:moved', () => void this.refresh());
    // The Call button's face (here, coming, abed) follows time and feet, not
    // only the tick, which rarely fires indoors.
    window.addEventListener('sovereign:time', () => void this.refreshPageChip());
    window.addEventListener('sovereign:moved', () => void this.refreshPageChip());
    // 'On an errand' ends on the server's pulse, not on a tick or a step.
    window.addEventListener('sovereign:idle-pulse', () => void this.refreshPageChip());
    window.addEventListener('sovereign:tier', () => void this.refresh());
    // Coin spent or won at an inn (a room, a cup, dice): the purse chip reads
    // it at once instead of on the next tick.
    window.addEventListener('sovereign:coin', () => void this.refresh());
    // The light in hand burns only while the clock moves: re-read it after
    // any spend of time, while one is lit (nothing else can change it but
    // the satchel, which reports its own result) — and once when the game
    // date turns, lit or not, for the household's daily restock line.
    void this.refreshCarriedLight();
    window.addEventListener('sovereign:time', () => this.scheduleCarriedLight());
    window.addEventListener('sovereign:tick', () => this.scheduleCarriedLight());
  }

  /** Show (or hide) the carried-light chip. Public so the room poll can
   *  feed it once /api/room carries the player's light. */
  setCarriedLight(c: CarriedLight | null): void {
    this.carried = c;
    if (!c) {
      this.lightChip.style.display = 'none';
      return;
    }
    chipFace(this.lightChip, 'lantern', c.label);
    this.lightChip.title = `${c.label} — ${c.words}. Open the satchel to put it out.`;
    this.lightChip.style.display = '';
  }

  private scheduleCarriedLight(): void {
    // The stores restock once a game day and say so on the next read — which
    // never came while nothing was lit (code review C4). A new date polls once.
    const day = worldDateKey();
    const newDay = day !== null && this.carriedDay !== null && day !== this.carriedDay;
    if (day !== null) this.carriedDay = day;
    if (!this.carried && !newDay) return;
    if (this.carriedTimer !== null) window.clearTimeout(this.carriedTimer);
    this.carriedTimer = window.setTimeout(() => {
      this.carriedTimer = null;
      void this.refreshCarriedLight();
    }, 600);
  }

  /** Re-read the light in hand. A candle burnt down, or the household's
   *  daily restock, comes back as a line for the feed. */
  private async refreshCarriedLight(): Promise<void> {
    if (!this.api) return;
    try {
      const r = await this.api.carriedLight();
      const was = this.carried;
      this.setCarriedLight(r.carried);
      // Burnt down (or lit) since the last word: the scene's flame follows,
      // as it does the satchel's (bug 20261202-220725 — the street has no room
      // read to notice a candle that went out).
      if ((was?.item_id ?? null) !== (r.carried?.item_id ?? null) || was?.light !== r.carried?.light) {
        window.dispatchEvent(new CustomEvent('sovereign:carried-light', { detail: { carried: r.carried } }));
      }
      for (const e of (r.events ?? []).slice(0, 3)) this.notify(e);
    } catch (err) {
      console.warn('[hud] carried light unread:', err);
    }
  }

  /** The Call button's face: always shown while the lord has a page.
   *  Gently throttled; it rides every tick, time step and move. */
  private async refreshPageChip(force = false): Promise<void> {
    if (!this.api) return;
    const now = Date.now();
    if (!force && now - this.pageChipAt < 3_000) return;
    this.pageChipAt = now;
    try {
      const s = await this.api.pageState();
      this.pageState = s;
      if (!s.page) {
        this.pageChip.style.display = 'none';
        this.pageCallable = false;
        this.closePageMenu();
        return;
      }
      const name = s.page.name;
      let face = `Call ${name}`;
      let title = `Call ${name} or give page orders`;
      let callable = true;
      if (s.state === 'asleep') {
        face = `${name} is abed`;
        title = `${name} is off duty until the morning`;
        callable = false;
      } else if (s.state === 'errand') {
        face = `${name} is on an errand`;
        title = `${name} will come back when the errand is done`;
        callable = false;
      } else if (s.walking_to_you) {
        face = `${name} is coming`;
        title = `${name} is on the way to you — click for page orders`;
      } else if (s.in_room && s.state === 'attending') {
        face = `${name} attends you`;
        title = `${name} is here with you — click for page orders`;
      }
      this.pageCallable = callable;
      chipFace(this.pageChip, 'page', face);
      this.pageChip.title = title;
      this.pageChip.classList.toggle('hud-page-idle', !callable);
      this.pageChip.classList.toggle('hud-page-coming', !!s.walking_to_you);
      this.pageChip.setAttribute('aria-disabled', 'false');
      this.pageChip.style.display = '';
      if (s.walking_to_you && this.pageWatch === null) {
        this.pageWatch = window.setTimeout(() => {
          this.pageWatch = null;
          void this.refreshPageChip(true);
        }, 4_000);
      }
    } catch {
      /* the button keeps its last face */
    }
  }

  private readonly onPagePopAway = (e: PointerEvent): void => {
    const t = e.target as Node | null;
    if (this.pagePop && t && !this.pagePop.contains(t) && !this.pageChip.contains(t)) {
      this.closePageMenu();
    }
  };
  private readonly onPagePopKey = (e: KeyboardEvent): void => {
    if (e.key === 'Escape' && this.pagePop) {
      e.stopImmediatePropagation();
      this.closePageMenu();
    }
  };

  private closePageMenu(): void {
    this.pagePop?.remove();
    this.pagePop = null;
    window.removeEventListener('pointerdown', this.onPagePopAway, true);
    window.removeEventListener('keydown', this.onPagePopKey, true);
  }

  private async togglePageMenu(): Promise<void> {
    if (this.pagePop) { this.closePageMenu(); return; }
    if (!this.api) return;
    await this.refreshPageChip(true);
    const s = this.pageState;
    if (!s?.page) return;
    const api = this.api;
    const name = s.page.name;
    const busy = s.state === 'asleep' ? `${name} is abed until the morning`
      : s.state === 'errand' ? `${name} is away on an errand` : null;
    const inRoom = !!s.in_room && s.state === 'attending';
    const posted = s.state === 'waiting' || s.state === 'dismissed' || s.state === 'away';
    const chipRect = this.pageChip.getBoundingClientRect();
    const needRoom = `Call ${name} into the room first`;
    const items: [string, boolean, string, () => void][] = [
      ...(!inRoom ? [[`Call ${name}`, !!busy, busy ?? `Call ${name} to you`, () => void this.callPage()] as [string, boolean, string, () => void]] : []),
      ['Send with a word…', !!busy, busy ?? `Send ${name} to carry a message`, () =>
        this.pagePicker.open(api, { x: chipRect.left, y: chipRect.top }, 'word', (msg) => {
          if (msg) this.notify(`(${msg})`);
          window.dispatchEvent(new Event('sovereign:time'));
          void this.refreshPageChip(true);
        })],
      ['Arrange a meeting…', !!busy, busy ?? `Have ${name} arrange a meeting`, () => this.appointments.open({ door: 'page' })],
      ['Help me dress', !!busy || !inRoom, busy ?? (!inRoom ? needRoom : `Dress with ${name}'s help`), () =>
        wardrobePanel().open(api, { mode: 'chamber', onNarration: (t) => this.notify(t) })],
      ['Attend me', !!busy || !posted, busy ?? (!posted ? `${name} already attends you` : `Bid ${name} attend you again`), () =>
        void this.runPageAction(() => api.pageAttend())],
      ['Wait here', !!busy || !inRoom, busy ?? (!inRoom ? needRoom : `Post ${name} here`), () =>
        void this.runPageAction(() => api.pageWait('here'))],
      ['Wait without', !!busy || !inRoom, busy ?? (!inRoom ? needRoom : `Post ${name} outside the door`), () =>
        void this.runPageAction(() => api.pageWait('without'))],
      ['Give leave till the morrow', !!busy || s.state === 'dismissed',
        busy ?? (s.state === 'dismissed' ? `${name} already has leave until morning` : `Dismiss ${name} until morning`),
        () => void this.runPageAction(() => api.pageDismiss())],
    ];
    const pop = document.createElement('div');
    pop.className = 'ctx-menu hud-page-pop';
    const head = document.createElement('div');
    head.className = 'ctx-title';
    head.textContent = `${name} — ${s.page.kind === 'handmaid' ? 'Your handmaid' : 'Your page'}`;
    pop.appendChild(head);
    for (const [label, disabled, tip, run] of items) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `ctx-item${disabled ? ' ctx-item-disabled' : ''}`;
      btn.textContent = label;
      btn.title = tip;
      if (disabled) btn.setAttribute('aria-disabled', 'true');
      btn.addEventListener('click', () => {
        if (disabled) { this.notify(`(${tip}.)`); return; }
        this.closePageMenu();
        run();
      });
      pop.appendChild(btn);
    }
    this.uiParent.appendChild(pop);
    const z = zoomOf(this.uiParent);
    pop.style.left = `${Math.max(8, Math.min(window.innerWidth / z - pop.offsetWidth - 8, chipRect.left / z))}px`;
    pop.style.top = `${Math.max(8, chipRect.top / z - pop.offsetHeight - 8)}px`;
    this.pagePop = pop;
    window.addEventListener('pointerdown', this.onPagePopAway, true);
    window.addEventListener('keydown', this.onPagePopKey, true);
  }

  private async runPageAction(fn: () => Promise<{ narration?: string }>): Promise<void> {
    if (this.pageCalling) return;
    this.pageCalling = true;
    try {
      const r = await fn();
      if (r.narration) this.notify(`(${r.narration})`);
      window.dispatchEvent(new Event('sovereign:time'));
      window.dispatchEvent(new Event('sovereign:page-changed'));
    } catch (err) {
      const msg = (err as { detail?: { message?: string; reason?: string } }).detail?.message;
      this.notify(`(${msg ?? 'Your page could not carry out that order right now.'})`);
    } finally {
      this.pageCalling = false;
      void this.refreshPageChip(true);
    }
  }

  /** Call the page (/api/page/call): his answer is a narration line. */
  private async callPage(): Promise<void> {
    if (!this.api || this.pageCalling) return;
    emitTutorialAction('call_page');
    if (!this.pageCallable) {
      this.notify(`(${this.pageChip.title}.)`);
      return;
    }
    this.pageCalling = true;
    this.pageChip.disabled = true;
    try {
      const r = await this.api.pageCall();
      this.notify(`(${r.narration})`);
      window.dispatchEvent(new Event('sovereign:time'));
    } catch (err) {
      const reason = ((err as { detail?: { reason?: string } }).detail ?? {}).reason;
      const why: Record<string, string> = {
        page_busy: '(Your page is about an errand, and will come when it is done.)',
        page_asleep: '(Your page is abed at this hour.)',
        page_away: '(Your page is not within call.)',
      };
      this.notify(why[reason ?? ''] ?? '(The call went unheard.)');
    } finally {
      this.pageCalling = false;
      this.pageChip.disabled = false;
      void this.refreshPageChip(true);
    }
  }

  /** Reflect sneak state on the button and let the tiers restyle the wisp. */
  private applySneak(on: boolean, announce = true): void {
    document.body.classList.toggle('hud-sneaking', on);
    if (this.sneaking === on) { this.paintSneakBadge(); return; }
    this.sneaking = on;
    this.sneakBtn.classList.toggle('hud-sneak-on', on);
    this.paintSneakBadge();
    if (announce) window.dispatchEvent(new CustomEvent('sovereign:sneak', { detail: { sneaking: on } }));
  }

  /** Compact light-exposure readout beside Sneak (Shadow / Dim / Lit / Beacon). */
  private paintSneakBadge(): void {
    const lv = (this.lightLevel ?? '').toLowerCase();
    const darkish = lv === 'pitch' || lv === 'dark' || lv === 'dim';
    if (!this.sneaking && !darkish) { this.sneakBadge.style.display = 'none'; return; }
    const [label, tone, tip] = this.carryingLight
      ? ['Beacon', 'beacon', 'You carry a lit light — a lantern, candle, or torch gives you away even in the dark.']
      : lv === 'pitch' || lv === 'dark'
        ? ['Shadow', 'shadow', 'Deep shadow — witnesses cannot put a face to you here.']
        : lv === 'dim'
          ? ['Dim', 'dim', 'Dim light — a raised hood conceals your face on a brief glance.']
          : ['Lit', 'lit', 'Well lit — you stand in plain sight.'];
    this.sneakBadge.textContent = label;
    this.sneakBadge.dataset.light = tone;
    this.sneakBadge.title = tip;
    this.sneakBadge.style.display = '';
  }

  private async toggleSneak(): Promise<void> {
    if (!this.api) return;
    this.sneakBtn.disabled = true;
    try {
      const r = await this.api.sneak(!this.sneaking);
      this.applySneak(r.sneaking);
      emitTutorialAction('toggle_sneak', { sneaking: r.sneaking });
      if (r.narration) this.notify(`(${r.narration})`);
      // Rosters re-poll: appearing/vanishing from the world happens now.
      window.dispatchEvent(new Event('sovereign:time'));
    } catch (err) {
      const status = (err as { status?: number }).status;
      this.notify(
        status === 409
          ? '(Not now — end the parley, or get off the road.)'
          : '(You cannot skulk just now.)',
      );
    } finally {
      this.sneakBtn.disabled = false;
    }
  }

  setClock(rawDate: string, rawTime: string): void {
    // The HUD owns how the clock LOOKS, because the endpoints do not agree and
    // several of them cannot be made to. /api/room sends "2 Jan, 1066" and
    // "03:10 PM"; /api/tick sends "1066-01-02" and "15:10" — and its 24-hour
    // time is a contract a dozen specs parse, so it stays. Normalizing here is
    // the one place that fixes every path at once: the HUD used to flip to an
    // ISO date and a 24-hour time after a Wait, then back again on the next
    // room read. Anything unparseable passes through untouched — never show
    // worse than we were given.
    const date = HUDBar.prettyDate(rawDate);
    const time = HUDBar.prettyTime(rawTime);
    // AND TELL THE REST OF THE CLIENT. This is the plaque — whatever hour it
    // shows IS the hour, from every endpoint, on every path. It was writing
    // that hour to the DOM and nowhere else, so `worldMinute()` stayed null
    // through a whole boot and the day/night system sat on its noon fallback
    // with the true time printed three inches above it.
    //
    // The half-fix for that was to make the atmosphere POLL the clock instead
    // of only listening for advances — necessary but not sufficient, because
    // polling a value nobody has ever written still returns null. The clock
    // only became real once something advanced it, so a keep entered at ten
    // at night rendered at noon until the player did something.
    //
    // Here, not in announceTimeAdvance: that fires on ADVANCE, and the first
    // hud fetch of a session is not an advance, it is the truth arriving.
    noteClock(rawTime);
    noteDate(rawDate); // the day's weather seeds off it
    const d = this.clockEl.querySelector('.clock-date') as HTMLElement;
    const t = this.clockEl.querySelector('.clock-time') as HTMLElement;
    const changed = d.textContent !== date || t.textContent !== time;
    d.textContent = date;
    t.textContent = time;
    if (changed) {
      // A brief gleam draws the eye to the new hour.
      this.clockEl.classList.remove('clock-flash');
      void this.clockEl.offsetWidth; // restart the animation
      this.clockEl.classList.add('clock-flash');
    }
  }

  private static readonly MONTHS = [
    '', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];

  /** "1066-01-02" → "2 Jan, 1066". Already-pretty dates pass through. */
  private static prettyDate(raw: string): string {
    const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw ?? '');
    if (!iso) return raw;
    const month = HUDBar.MONTHS[parseInt(iso[2], 10)] ?? iso[2];
    return `${parseInt(iso[3], 10)} ${month}, ${parseInt(iso[1], 10)}`;
  }

  /** "15:10" → "03:10 PM". Already-styled times pass through unchanged. */
  private static prettyTime(raw: string): string {
    const m = /^(\d{1,2}):(\d{2})(?:\s*(AM|PM))?\s*$/i.exec(raw ?? '');
    if (!m) return raw;
    if (m[3]) return raw.trim().toUpperCase();
    const h24 = parseInt(m[1], 10) % 24;
    const ampm = h24 < 12 ? 'AM' : 'PM';
    const h12 = h24 % 12 || 12;
    return `${String(h12).padStart(2, '0')}:${m[2]} ${ampm}`;
  }

  /**
   * Offer (or withdraw) the "Travel here" action for the place currently on
   * screen. Tiers call this when the view is somewhere the character is not.
   */
  setTravelTarget(target: { id: string; name: string } | null): void {
    this.travelTarget = target;
    if (this.hud?.journey) return; // the chip belongs to the ride while riding
    if (!target) {
      this.travelChip.style.display = 'none';
      return;
    }
    chipFace(this.travelChip, 'travel', `Travel to ${target.name}`);
    this.travelChip.style.display = '';
    this.travelChip.onclick = () => {
      this.travelChip.style.display = 'none';
      // Real journeys are PLANNED on the map now (and mustered); the
      // planner's trivial case still offers the plain walk one click in.
      window.dispatchEvent(
        new CustomEvent('sovereign:plan-journey', {
          detail: { destinationId: target.id, destinationName: target.name },
        }),
      );
    };
  }

  /** The moot morning's margin notice (Crimes & Punishment C5b): on the day
   *  the lord's moot sits, from the first hud read until it has risen, one
   *  sticky card in the chronicle's margin - the server's words ("The moot
   *  sits at nine in the great hall."), raised once a day, so a card the lord
   *  waved away stays away. The room's own "Convene the moot" card takes over
   *  once he stands in the hall (InteriorTier clears this one). */
  private mootMorning: { opens: number; ends: number; line: string } | null = null;
  private mootMorningDay: string | null = null;
  private mootNoticeDay: string | null = null;
  private mootNoticeUp = false;
  static readonly MOOT_MORNING_KEY = 'moot-morning';

  private async checkMootMorning(): Promise<void> {
    if (!this.api || !this.sticky) return;
    const day = worldDateKey();
    const minute = worldMinute();
    if (!day || minute === null) return;
    if (this.mootMorningDay !== day) {
      this.mootMorningDay = day;
      this.mootMorning = null;
      try {
        const m = (await this.api.justiceCases()).moot;
        if (m && m.days_away === 0 && m.morning_line &&
            m.opens_minute !== undefined && m.ends_minute !== undefined) {
          this.mootMorning = { opens: m.opens_minute, ends: m.ends_minute, line: m.morning_line };
        }
      } catch {
        /* the court's roll is out of reach: no notice, and no error for it */
      }
    }
    const mm = this.mootMorning;
    if (!mm || minute >= mm.ends) {
      if (this.mootNoticeUp) {
        this.sticky.clear(HUDBar.MOOT_MORNING_KEY);
        this.mootNoticeUp = false;
      }
      return;
    }
    if (this.mootNoticeDay === day) return;
    this.mootNoticeDay = day;
    this.mootNoticeUp = true;
    this.sticky.push(mm.line, HUDBar.MOOT_MORNING_KEY);
  }

  /** True (and stamps now) when the date rolled or 15+ game-minutes passed
   *  since the last whole-world weather read. */
  private weatherStale(): boolean {
    const d = worldDateKey();
    const m = worldMinute();
    if (d === null || m === null) return false;
    const day = Math.floor(Date.parse(`${d}T00:00:00Z`) / 60000);
    if (!Number.isFinite(day)) return false;
    const abs = day + m;
    const stale =
      this.wxStamp === null || this.wxDate !== d || abs < this.wxStamp || abs - this.wxStamp >= 15;
    if (stale) {
      this.wxStamp = abs;
      this.wxDate = d;
    }
    return stale;
  }

  async refresh(withMap = false): Promise<void> {
    if (!this.api) return;
    try {
      this.hud = await this.api.playerHud(withMap);
    } catch (err) {
      console.warn('[hud] refresh failed:', err);
      return;
    }
    const h = this.hud;
    // The hud payload now carries `needs` (playtest 2026-09-17: a fresh boot
    // into a halted camp showed no plate until a minute had passed, because
    // only ticks and turns fed it). undefined leaves the plate alone.
    this.applyNeeds(h);
    this.applyWarAlert(h);
    if (h.game_over) {
      // A reloaded browser lands on a dead player: converge on the screen.
      window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: h.game_over }));
      return;
    }
    if (h.succession) {
      // The lord is dead and the seat waits (Epic A): converge on that screen.
      window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: h.succession }));
      return;
    }
    // THE FIGHT (Epic B): the strip converges on the server's word, as the
    // succession does — a reload mid-fight restores it, and a fight that has
    // gone server-side (he walked out, it was abandoned) closes it. Absent
    // (an older backend) says nothing either way.
    if (h.fight !== undefined) {
      window.dispatchEvent(new CustomEvent('sovereign:fight', { detail: h.fight ?? null }));
    }
    // Sneak can end server-side (you were SEEN) — the next refresh must say so.
    const nowSneaking = !!h.sneaking;
    if (this.sneaking && !nowSneaking) this.notify('(You have been seen — you move openly again.)');
    if (h.light_level !== undefined) this.lightLevel = h.light_level ?? null;
    if (h.carrying_light !== undefined) this.carryingLight = !!h.carrying_light;
    if (typeof h.player.is_vampire === 'boolean') this.vampFlag = h.player.is_vampire;
    const nextStains = h.stained_worn ?? h.player.stained_worn;
    if (nextStains !== undefined) {
      this.stains = nextStains;
      if (this.lastNeeds) this.setNeeds(this.lastNeeds);
    }
    const nextCarried = h.stained_carried ?? h.player.stained_carried;
    if (nextCarried !== undefined) {
      this.carriedStains = nextCarried;
      if (this.lastNeeds) this.setNeeds(this.lastNeeds);
    }
    const hasHood = h.has_hood ?? h.player.has_hood;
    const hoodUp = h.hood_up ?? h.player.hood_up;
    if (hasHood !== undefined || hoodUp !== undefined || nextStains !== undefined || nextCarried !== undefined) {
      window.dispatchEvent(new CustomEvent('sovereign:wardrobe-state', {
        detail: { has_hood: hasHood, hood_up: hoodUp, stained_worn: this.stains, stained_carried: this.carriedStains },
      }));
    }
    this.applySneak(nowSneaking);
    // refresh() fires on EVERY tick, move and tier change. Rebuilding the
    // portrait each time was free while it was a letter in a coloured circle;
    // with an <img> it would re-request the player's face for the rest of the
    // session. Rebuild only when the soul it depicts actually changes.
    const face = `${h.player.id}|${h.player.name}|${h.player.is_noble}`;
    if (face !== this.portraitKey) {
      this.portraitKey = face;
      this.portraitHost.replaceChildren(
        portraitEl(h.player.id, h.player.name, h.player.is_noble, true));
    }
    const topTitle = highestTitleOf(h.titles);
    const pName = h.player.name || 'Your character';
    this.portraitHost.title = topTitle?.name
      ? `${pName} - ${topTitle.name} (C)`
      : `${pName} (C)`;
    this.nameEl.textContent = h.player.name;
    chipFace(this.coinChip, 'purse', fmtLSDCompact(h.player.gold));
    const bits: string[] = [];
    if (h.titles.length > 0) bits.push(h.titles.map((t) => t.name).join(', '));
    if (h.liege?.name) bits.push(`Liege: ${h.liege.name}`);
    this.subEl.textContent = bits.join(' · ') || (h.religion ?? '');
    if (h.journey) {
      // Under sail the line reads the sea (JourneyBar's journey-sea class: the HUD payload has no
      // mode; a HUD drawn before the bar's first status reads "road" until the next refresh).
      // The server's own flags first (by_sea / mode on the HUD journey); the body class is the
      // fallback for a payload from a backend that predates them.
      const atSea = h.journey.by_sea === true || h.journey.mode === 'ship'
        || document.body.classList.contains('journey-sea');
      this.locEl.textContent = `${atSea ? 'At sea, bound for' : 'On the road to'} ${h.journey.to_name} — ${
        h.journey.days_remaining >= 1
          ? `${h.journey.days_remaining} days`
          : `${h.journey.hours_remaining}h`
      } remain`;
      // "Hasten", not "Ride hard" (2026-09-22): ride hard is now the
      // planner's pace choice (a longer day, for a price); this chip only
      // hurries the clock along the road as planned.
      this.locEl.title = 'End turns to travel, or hasten on';
      // The chip becomes the whip.
      chipFace(this.travelChip, 'hasten', `Hasten to ${h.journey.to_name}`);
      this.travelChip.style.display = '';
      this.travelChip.onclick = () => void this.rideHard();
      this.pendingChip.style.display = 'none';
    } else {
      // The whip goes out with the road (playtest 2026-09-17). This branch
      // hid the pending and invite chips but never the travel one, so "Ride
      // hard to <somewhere>" sat in the HUD for the rest of the session after
      // the party had already dismounted at the gate.
      this.travelChip.style.display = 'none';
      this.travelChip.onclick = null;
      if (this.travelTarget) this.setTravelTarget(this.travelTarget);
      const chain = h.location.chain;
      // A point's open-air scene and its one room share the point's name
      // ("Tonsea Riverbank" three times over): name a place once.
      const placeText = chain.map((l) => l.name)
        .filter((n, i, all) => i === 0 || n !== all[i - 1])
        .slice(0, 3).join(' · ') || 'Whereabouts unknown';
      this.locEl.textContent = (h.location.presumed ? '≈ ' : '') + placeText;
      this.locEl.title = chain.map((l) => `${l.name} (${l.type})`).join(' ‹ ');

      // The standing plan speaks through one chip in three tenses.
      let musterPanelUp = false;
      try {
        const p = await this.api.travelPending();
        this.pending = p.pending;
        this.canSetOut = p.can_set_out;
        musterPanelUp = p.can_set_out && p.muster_status != null;
      } catch {
        this.pending = null;
        this.canSetOut = false;
      }
      // Standing AT the muster at its hour, the muster panel (MusterPanel)
      // is the one voice — who has come, who is still on the way, and the
      // word to go — so the chip steps aside rather than say it twice. (No
      // rows to show, and the chip's own "Set out" stays the way to go.)
      if (this.pending && !musterPanelUp) {
        this.pendingChip.style.display = '';
        if (this.canSetOut) chipFace(this.pendingChip, 'travel', 'Set out with your party');
        else if (this.pending.mustered) {
          chipFace(this.pendingChip, 'banner', `Party mustered — go to ${this.pending.muster.name}`);
        } else chipFace(this.pendingChip, 'wait', `You ride at dawn — ${this.pending.to_name}`);
        this.pendingChip.title = this.canSetOut
          ? 'The party waits on your word'
          : 'Click twice to disband the planned journey';
      } else {
        this.pendingChip.style.display = 'none';
      }

      // A guest's standing ask (travel M6) — read it, then answer it.
      try {
        this.invite = (await this.api.travelInvite()).invite;
      } catch {
        this.invite = null;
      }
      if (this.invite && !this.inviteAnswering) {
        chipFace(
          this.inviteChip,
          'known',
          `${this.invite.name} asks your company — the road to ${this.invite.home_name}`,
        );
        this.inviteChip.title = 'Click to answer';
        this.inviteChip.style.display = '';
        this.inviteYes.style.display = 'none';
        this.inviteNo.style.display = 'none';
      } else if (!this.invite) {
        this.inviteAnswering = false;
        this.inviteChip.style.display = 'none';
        this.inviteYes.style.display = 'none';
        this.inviteNo.style.display = 'none';
      }
    }
    this.setClock(h.date, h.time);
    void this.checkMootMorning();
  }

  /** Answer a guest's ride ask: yes plans your own dawn road with them. */
  private async answerInvite(accept: boolean): Promise<void> {
    if (!this.api) return;
    this.inviteAnswering = false;
    this.inviteYes.style.display = 'none';
    this.inviteNo.style.display = 'none';
    try {
      const r = await this.api.travelInviteAnswer(accept);
      this.notify(r.message);
      if (r.accepted) window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.notify(`(${detail?.message ?? 'The road could not be planned.'})`);
    }
    await this.refresh();
  }

  /** Set out when the party waits; otherwise a doubled click disbands. */
  private async onPendingClick(): Promise<void> {
    if (!this.api || !this.pending) return;
    if (this.canSetOut) {
      if (this.settingOut) return; // a second click while the set_out (its one roll) is in flight
      this.settingOut = true;
      try {
        const api = this.api;
        const dest = this.pending;
        const res = await withSally((c) => api.travelSetOut({ sallyConfirm: c }), {
          toName: dest.to_name,
          asked: takeSallyYes(dest.trip_id), // his yes at the planner's confirm (ASKED ONCE)
          say: (t) => this.notify(`(${t})`),
          land: () => this.landHere(),
        });
        if (!res || replannedAfoot(res, this.notify, dest.to)) {
          await this.refresh();
          return;
        }
        departScene(res); // the talk the set-out ended, closed before the map (P3.8)
        this.notify(
          `The party rides for ${res.journey.to_name} — ${res.journey.party_size} souls, ${res.journey.days} day${res.journey.days === 1 ? '' : 's'} of road.`,
        );
        window.dispatchEvent(new CustomEvent('sovereign:journey'));
        const s = nav();
        // Frame the party on the road, not the map's middle (bug
        // 20261109-195831, 2026-11-15).
        if (s) void s.goto('overworld', { focusPlayer: true });
        await this.refresh();
      } catch (err) {
        const detail = (err as { detail?: { message?: string } }).detail;
        this.notify(`(${detail?.message ?? 'The party is not ready.'})`);
      } finally {
        this.settingOut = false;
      }
      return;
    }
    const now = Date.now();
    if (now - this.cancelArmedAt < 4000) {
      this.cancelArmedAt = 0;
      try {
        const r = await this.api.travelPendingCancel();
        rememberSallyYes(null); // the plan is gone: its yes goes with it (ASKED ONCE)
        this.notify(
          r.refunded > 0
            ? `(The journey is set aside — ${fmtLSD(r.refunded)} back in the purse.)`
            : '(The journey is set aside.)',
        );
      } catch {
        /* already gone */
      }
      await this.refresh();
    } else {
      this.cancelArmedAt = now;
      this.notify('(Click again to disband the planned journey.)');
    }
  }

  /** Auto-advance turns (idle-AI skipped) until the journey completes. */
  private async rideHard(): Promise<void> {
    if (!this.api) return;
    this.travelChip.style.display = 'none';
    const s = nav();
    // Watch yourself cross the map: framed on the party (2026-11-15).
    if (s) await s.goto('overworld', { focusPlayer: true });
    for (let i = 0; i < 40; i++) {
      const hud = await this.api.playerHud();
      const j = hud.journey;
      if (!j) break;
      const stride = Math.min(720, Math.max(60, j.minutes_remaining));
      try {
        const t = await this.api.tick(stride, false, true);
        this.applyNeeds(t);
        this.setClock(t.date, t.time);
        window.dispatchEvent(new CustomEvent('sovereign:tick', { detail: t }));
        announceTimeAdvance({ date: t.date, time: t.time });
      } catch (err) {
        console.error('[hud] ride-hard tick failed:', err);
        break;
      }
      await wait(350); // let the traveller dot visibly advance
    }
    await this.refresh();
    if (!this.hud?.journey) {
      const arrivedAt = this.hud?.location.chain[0]?.name ?? 'your destination';
      this.notify(`You arrive — ${arrivedAt} lies before you.`);
      window.dispatchEvent(new Event('sovereign:moved'));
      gotoNav(this.hud?.location.nav ?? null, { focusPlayer: true });
    }
  }

  /** Your keep, one click: view the castle grounds (the atlas leaf calls this too). */
  goKeep(): void {
    const home = this.hud?.home;
    const s = nav();
    if (!home || !s) {
      this.notify('(You hold no keep to return to.)');
      return;
    }
    // (PLAN_CT2 T7b) a keep its town lays out is viewed in the TOWN (a look: he does not move)
    void (this.api ? townCastleEntry(this.api, home.id) : Promise.resolve(null)).then((e) =>
      s.goto('settlement', { id: e?.town_id ?? home.id, focusPlayer: true }));
  }

  findMe(): void {
    const ov = window.__sovereign?.mapOverlay;
    if (ov?.active()) {
      if (this.mapOverlayBusy) return;
      if (ov.info()?.stale) {
        ov.commit();
        emitTutorialAction('return_from_map');
        if (this.hud) gotoNav(this.hud.location.nav, { focusPlayer: true });
        return;
      }
      this.mapOverlayBusy = true;
      void ov.returnToBase()
        .then((ok) => {
          if (ok) emitTutorialAction('return_from_map');
        })
        .finally(() => {
          this.mapOverlayBusy = false;
        });
      return;
    }
    if (!this.hud) return;
    gotoNav(this.hud.location.nav, { focusPlayer: true });
  }

  private async openSelf(): Promise<void> {
    if (!this.api || !this.hud) return;
    emitTutorialAction('open_dossier');
    // The panel stays up beneath the card: closing the card lands the reader
    // right back on the roster they came from.
    this.card.showLoading(this.hud.player.name);
    try {
      this.card.showDossier(await this.api.dossier(this.hud.player.id), {
        onOpen: (id) => void this.openDossier(id),
        youId: this.hud.player.id,
      });
    } catch (err) {
      this.card.close();
      console.error('[hud] own dossier failed:', err);
    }
  }

  private async openDossier(cid: string): Promise<void> {
    if (!this.api) return;
    // Deliberately does NOT close the panel: cycling a family from the house
    // roster used to cost a re-open per soul — close the card, and the roster
    // is still there, next kin one click away.
    this.card.showLoading('…');
    try {
      this.card.showDossier(await this.api.dossier(cid), {
        onOpen: (id) => void this.openDossier(id),
        youId: this.hud?.player.id,
      });
    } catch (err) {
      this.card.close();
      console.error('[hud] dossier failed:', err);
    }
  }

  /** A dead lord's journal, read from the book in the satchel (Epic A): the
   *  journal sheet, in his words and his names for people, under the book's
   *  own title. The Journal button still opens the player's own. */
  async openJournalItem(itemId: string): Promise<void> {
    if (!this.api) return;
    this.open = 'journal';
    for (const b of this.root.querySelectorAll<HTMLElement>('.hud-group')) {
      b.classList.remove('hud-group-on');
    }
    this.panelTitle.textContent = 'A Journal';
    this.panelBody.innerHTML = '<div class="hud-empty">Turning the pages…</div>';
    this.panel.style.display = '';
    try {
      const j = await this.api.journalItem(itemId);
      if (!j.ok) {
        const empty = document.createElement('div');
        empty.className = 'hud-empty';
        empty.textContent = j.narration ?? 'The pages will not open.';
        this.panelBody.replaceChildren(empty);
        return;
      }
      this.panelTitle.textContent = j.name ?? 'A Journal';
      this.renderJournal(j.entries);
    } catch (err) {
      this.panelBody.innerHTML = '<div class="hud-empty">The pages will not open.</div>';
      console.error('[hud] journal item failed:', err);
    }
  }

  private closePanel(): void {
    this.open = null;
    this.panel.style.display = 'none';
    for (const b of this.root.querySelectorAll('.hud-group')) b.classList.remove('hud-group-on');
  }

  private async toggle(kind: PanelKind): Promise<void> {
    if (this.open === kind) {
      this.closePanel();
      return;
    }
    this.open = kind;
    this.circleQuery = '';
    for (const b of this.root.querySelectorAll<HTMLElement>('.hud-group')) {
      b.classList.toggle('hud-group-on', b.dataset.panel === kind);
    }
    this.panelTitle.textContent = PANEL_TITLES[kind];
    this.panelBody.innerHTML = '<div class="hud-empty">Consulting the chronicles…</div>';
    this.panel.style.display = '';
    if (!this.api) return;
    try {
      if (kind === 'realms') this.renderRealms((await this.api.playerRealms()).realms);
      else if (kind === 'journal') {
        // The Spans list (the Span's closed Chronicles) rides the same sheet;
        // a failure there must not cost the chronicle its page. (Deeds live
        // in the Deeds window now: no /api/justice/deeds here.)
        const [j, spans] = await Promise.all([
          this.api.playerJournal(),
          this.api
            .spanIntent()
            .then((i) => i.history ?? [])
            .catch((): SpanChronicle[] => []),
        ]);
        // Opening the Journal reads what was set aside: the lines move to
        // its head and the badge goes (UIOverlay resets its own count on
        // 'sovereign:journal-read').
        this.journalAside = this.setAside;
        this.setAside = [];
        this.renderJournal(j.entries, spans);
        this.setUnread(0);
        window.dispatchEvent(new CustomEvent('sovereign:journal-read'));
      }
      else if (kind === 'family') {
        // The House panel is the family CHART now — two generations either
        // side, spouses knotted, in-laws and all, from the same endpoint any
        // dossier uses. It draws INLINE here: the panel body is wide enough,
        // and it brings its own scroller for a chart wider still.
        const me = this.hud?.player.id;
        if (!me) return;
        renderFamilyTree(
          this.panelBody,
          // debug lifts the fog: an all-placeholder house draws
          // something rather than an empty panel.
          await this.api.characterTree(me, settings.current.debugDossier), {
          onOpen: (id) => void this.openDossier(id),
          youId: me,
          // Your own face is a face like any other here: `openDossier` draws
          // the lord's card the same way the portrait button does.
          selfOpens: true,
          portraitBase: this.api.base,
          mode: 'inline',
        });
      }
      else this.renderCircle((await this.api.playerCircle(kind)).rows, kind);
    } catch (err) {
      this.panelBody.innerHTML = '<div class="hud-empty">The chronicles are out of reach — is the backend awake?</div>';
      console.error(`[hud] panel ${kind} failed:`, err);
    }
  }

  private renderCircle(rows: CircleRow[], kind?: PanelKind): void {
    this.panelBody.replaceChildren();
    if (rows.length === 0) {
      this.panelBody.innerHTML = '<div class="hud-empty">No one — yet.</div>';
      return;
    }
    const listHost = document.createElement('div');
    listHost.className = 'hud-circle-list';
    const isKnown = kind === 'known';
    const isCourt = kind === 'court';
    const paint = (): void => {
      listHost.replaceChildren();
      const q = this.circleQuery;
      const filtered = q.trim()
        ? rows.filter((r) => queryMatches(`${r.name} ${r.relation ?? ''} ${r.home ?? ''} ${r.roles.join(' ')}`.toLowerCase(), q))
        : rows;
      if (!filtered.length) {
        listHost.innerHTML = '<div class="hud-empty">No match.</div>';
        return;
      }
      if (isKnown) {
        this.renderKnown(filtered, listHost);
        return;
      }
      const shown = isCourt
        ? (() => {
            const named = filtered.filter((r) => isNamedPerson(r.name));
            const anon = filtered.filter((r) => !isNamedPerson(r.name));
            return this.courtSort === 'az'
              ? [...sortByLabel(named, (r) => r.name), ...sortByLabel(anon, (r) => r.name)]
              : [...named, ...anon];
          })()
        : sortByLabel(filtered, (r) => r.name);
      for (const row of shown) listHost.appendChild(this.circleRowEl(row));
    };
    if (rows.length >= 6 || isCourt || isKnown) {
      const bar = document.createElement('div');
      bar.className = 'lt-bar hud-circle-bar';
      bar.innerHTML = '<label class="dw-search"><input type="search" class="fo-input" placeholder="Find a name…" aria-label="Find a name" spellcheck="false" autocomplete="off" /></label>'
        + (isCourt || isKnown
          ? `<div class="dw-filters dw-sorts" role="group" aria-label="Sort"><span class="dw-sortl">Sort</span>`
            + (isCourt
              ? `<button type="button" class="dw-filter${this.courtSort === 'az' ? ' on' : ''}" data-sort="az">A–Z</button>`
                + `<button type="button" class="dw-filter${this.courtSort === 'role' ? ' on' : ''}" data-sort="role">By role</button>`
              : `<button type="button" class="dw-filter${this.knownSort === 'home' ? ' on' : ''}" data-sort="home">By home</button>`
                + `<button type="button" class="dw-filter${this.knownSort === 'az' ? ' on' : ''}" data-sort="az">A–Z</button>`)
            + '</div>'
          : '');
      const inp = bar.querySelector('input')!;
      inp.value = this.circleQuery;
      inp.addEventListener('input', () => { this.circleQuery = inp.value; paint(); });
      inp.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
      bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((b) => b.addEventListener('click', () => {
        const s = b.dataset.sort;
        if (isCourt && (s === 'az' || s === 'role')) this.courtSort = s;
        if (isKnown && (s === 'home' || s === 'az')) this.knownSort = s;
        bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((x) => x.classList.toggle('on', x.dataset.sort === s));
        paint();
      }));
      this.panelBody.appendChild(bar);
    }
    this.panelBody.appendChild(listHost);
    paint();
  }

  /** One list row — shared by every circle panel. */
  private circleRowEl(row: CircleRow): HTMLElement {
    const el = document.createElement('div');
    el.className = 'hud-row';
    // Fog of war: courtiers you have never spoken to are half-known.
    if (!row.met && !row.relation) el.classList.add('hud-row-dim');
    el.appendChild(portraitEl(row.id, row.name, row.is_noble));
    const mid = document.createElement('div');
    mid.className = 'hud-row-mid';
    const line1 = document.createElement('div');
    line1.className = 'hud-row-name';
    line1.textContent = row.name;
    if (row.deceased) line1.appendChild(chip('†', 'chip-dead'));
    if (row.relation) line1.appendChild(chip(row.relation, 'chip-rel'));
    for (const r of row.roles.filter((x) => x !== row.relation && x !== 'Resident').slice(0, 2)) {
      line1.appendChild(chip(r, 'chip-role'));
    }
    // No numeric regard in lists — feelings live in the dossier's fuzzy bars.
    const line2 = document.createElement('div');
    line2.className = 'hud-row-sub';
    line2.textContent = row.deceased
      ? 'Deceased'
      : !row.met && !row.relation
        ? 'You have not yet spoken'
        : (row.location?.text ?? 'Whereabouts unknown');
    mid.append(line1, line2);
    el.appendChild(mid);
    el.appendChild(this.rowActions(row.id, row.name, row.location?.nav ?? null));
    return el;
  }

  /** The Known ledger: those you know well, then mere acquaintances — each
   *  grouped by where they live. */
  private renderKnown(rows: CircleRow[], host: HTMLElement = this.panelBody): void {
    const sections = [
      { title: 'Known well', list: rows.filter((r) => r.tier >= 2) },
      { title: 'Acquaintances', list: rows.filter((r) => r.tier < 2) },
    ];
    for (const sec of sections) {
      if (sec.list.length === 0) continue;
      const head = document.createElement('div');
      head.className = 'hud-known-section';
      head.textContent = sec.title;
      host.appendChild(head);
      if (this.knownSort === 'az') {
        for (const r of sortByLabel(sec.list, (x) => x.name)) host.appendChild(this.circleRowEl(r));
        continue;
      }
      const byHome = new Map<string, CircleRow[]>();
      for (const r of sec.list) {
        const key = r.home ?? 'Home unknown to you';
        const list = byHome.get(key);
        if (list) list.push(r);
        else byHome.set(key, [r]);
      }
      const homes = [...byHome.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
      for (const [home, homeRows] of homes) {
        if (homes.length > 1 || home !== 'Home unknown to you') {
          const sub = document.createElement('div');
          sub.className = 'hud-known-home';
          sub.textContent = home;
          host.appendChild(sub);
        }
        for (const r of sortByLabel(homeRows, (x) => x.name)) host.appendChild(this.circleRowEl(r));
      }
    }
  }

  private renderRealms(realms: RealmRow[]): void {
    this.panelBody.replaceChildren();
    let lastTier = '';
    for (const r of realms) {
      if (r.tier !== lastTier) {
        lastTier = r.tier;
        const h = document.createElement('div');
        h.className = 'hud-tier-head';
        h.textContent = r.tier === 'King' ? 'Kingdoms' : r.tier === 'Duke' ? 'Duchies' : 'Counties';
        this.panelBody.appendChild(h);
      }
      const el = document.createElement('div');
      el.className = 'hud-row';
      const mid = document.createElement('div');
      mid.className = 'hud-row-mid';
      const line1 = document.createElement('div');
      line1.className = 'hud-row-name';
      line1.textContent = r.name;
      if (r.relation === 'mine') line1.appendChild(chip('YOURS', 'chip-mine'));
      else if (r.relation === 'liege') line1.appendChild(chip('YOUR LIEGE', 'chip-liege'));
      else if (r.relation === 'neighbour') line1.appendChild(chip('NEIGHBOUR', 'chip-neighbour'));
      const line2 = document.createElement('div');
      line2.className = 'hud-row-sub';
      // The Word W7d: a ruler he was never told of is no ruler known to him.
      const ruler = r.holder && r.holder.known !== false ? r.holder : null;
      line2.textContent = ruler
        ? `Ruled by ${ruler.name}`
        : 'No ruler known to you' + (r.capital ? ` · seat: ${r.capital.name}` : '');
      mid.append(line1, line2);
      el.appendChild(mid);

      const actions = document.createElement('div');
      actions.className = 'hud-row-actions';
      if (ruler) {
        const holderId = ruler.id;
        actions.appendChild(this.actionBtn('Ruler', () => void this.openDossier(holderId)));
      }
      if (r.capital?.x != null) {
        const cap = r.capital;
        actions.appendChild(
          this.actionBtn('Map', () => {
            const s = nav();
            if (!s) return;
            void s.goto('overworld').then(() => s.view(cap.x as number, cap.y as number, 260));
          }),
        );
        actions.appendChild(this.actionBtn('Travel', () => void this.travelTo(cap.id, r.name)));
      }
      el.appendChild(actions);
      this.panelBody.appendChild(el);
    }
  }

  private renderJournal(entries: JournalEntry[], spans: SpanChronicle[] = []): void {
    this.panelBody.replaceChildren();

    // A blank chronicle still holds the Chronicle tab when a span has been kept.
    if (entries.length === 0 && spans.length === 0) {
      this.panelBody.innerHTML = '<div class="hud-empty">Your chronicle is blank — go live a little.</div>';
      return;
    }

    // Two leaves now (bug inbox 2026-10-20): the Deeds and All tabs are gone —
    // deeds live in the Deeds window only. A leaf that is gone falls back to
    // the Chronicle.
    if ((this.journalTab as string) !== 'conversations') this.journalTab = 'chronicle';

    if (this.journalAside.length) {
      const aside = document.createElement('div');
      aside.className = 'hud-journal-list';
      const h = document.createElement('div');
      h.className = 'hud-journal-year';
      h.textContent = 'While you were talking';
      aside.appendChild(h);
      for (const line of this.journalAside) {
        const el = document.createElement('div');
        el.className = 'hud-journal-entry';
        const body = document.createElement('div');
        body.className = 'hud-journal-body';
        body.textContent = line;
        el.appendChild(body);
        aside.appendChild(el);
      }
      this.panelBody.appendChild(aside);
    }

    const isConv = (e: JournalEntry) =>
      e.type === 'short_term' ||
      (!!e.summary && (e.summary.startsWith('Witnessed Conversation:') || e.summary.includes('\n- ')));

    const convEntries = entries.filter(isConv);
    const chronicleEntries = entries.filter((e) => !isConv(e));

    const tabsContainer = document.createElement('div');
    tabsContainer.className = 'hud-journal-tabs';

    const tabs: Array<{ id: 'conversations' | 'chronicle'; label: string; count: number }> = [
      { id: 'conversations', label: 'Previous Conversations', count: convEntries.length },
      { id: 'chronicle', label: 'Chronicle', count: chronicleEntries.length + spans.length },
    ];

    for (const t of tabs) {
      const btn = document.createElement('button');
      btn.className = `hud-journal-tab ${this.journalTab === t.id ? 'active' : ''}`;
      btn.dataset.tab = t.id;
      btn.textContent = `${t.label} (${t.count})`;
      btn.addEventListener('click', () => {
        this.journalTab = t.id;
        this.renderJournal(entries, spans);
      });
      tabsContainer.appendChild(btn);
    }
    this.panelBody.appendChild(tabsContainer);

    const displayEntries: JournalEntry[] =
      this.journalTab === 'conversations' ? convEntries : chronicleEntries;

    // THE SPANS (plans/the-span.md §2): every kept Chronicle, newest first;
    // a click reopens it in the Span's book.
    if (this.journalTab === 'chronicle' && spans.length) {
      this.panelBody.appendChild(this.renderSpanList(spans));
      if (displayEntries.length === 0) return;
    }

    if (displayEntries.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'hud-empty';
      empty.textContent =
        this.journalTab === 'conversations'
          ? 'No previous conversations recorded yet.'
          : 'No chronicle entries recorded yet.';
      this.panelBody.appendChild(empty);
      return;
    }

    const listContainer = document.createElement('div');
    listContainer.className = 'hud-journal-list';

    if (this.journalTab === 'conversations') {
      for (const e of displayEntries) listContainer.appendChild(this.journalEntryEl(e, isConv(e), false));
    } else {
      // THE CHRONICLE BY YEAR (bug inbox 2026-10-20): the dated entries banded
      // by the trailing year of their date, in the server's order; the
      // standings out of the years before play (edge_history) in one section
      // at the foot, whose rows then carry no date line of their own.
      const before = displayEntries.filter((e) => e.type === 'edge_history');
      const years = new Map<string, JournalEntry[]>();
      for (const e of displayEntries) {
        if (e.type === 'edge_history') continue;
        const y = /(\d{3,4})\s*$/.exec(e.date ?? '')?.[1] ?? '';
        const band = years.get(y);
        if (band) band.push(e);
        else years.set(y, [e]);
      }
      const bandHead = (text: string, cls = ''): HTMLElement => {
        const h = document.createElement('div');
        h.className = `hud-journal-year${cls ? ` ${cls}` : ''}`;
        h.textContent = text;
        return h;
      };
      for (const [y, rows] of years) {
        listContainer.appendChild(bandHead(y || 'Of no certain day'));
        for (const e of rows) listContainer.appendChild(this.journalEntryEl(e, false, false));
      }
      if (before.length) {
        listContainer.appendChild(bandHead('From the years before', 'hud-journal-before'));
        for (const e of before) listContainer.appendChild(this.journalEntryEl(e, false, true));
      }
    }

    this.panelBody.appendChild(listContainer);
  }

  /** One Journal entry: its head (when, where, with whom), its gist with the
   *  whole of it in place, and — when the memory was dealt from a deed — a
   *  door to that deed in the Deeds window. `before`: a standing out of the
   *  years before play, under its own section head, so no date line. */
  private journalEntryEl(e: JournalEntry, isVerbatim: boolean, before: boolean): HTMLElement {
    const el = document.createElement('div');
    el.className = isVerbatim ? 'hud-journal-entry hud-conversation-entry' : 'hud-journal-entry';

    const head = document.createElement('div');
    head.className = 'hud-journal-head';
    const metaParts = [before ? null : e.date, e.place, e.about.length ? `with ${e.about.join(', ')}` : null].filter(Boolean);
    head.textContent = metaParts.join(' · ');

    if (isVerbatim) {
      const tag = document.createElement('span');
      tag.className = 'hud-journal-badge';
      tag.textContent = ' · verbatim';
      head.appendChild(tag);
    }

    if (metaParts.length || isVerbatim) el.appendChild(head);

    if (isVerbatim) {
      el.appendChild(this.renderVerbatimTranscript(e.summary));
      return el;
    }
    const body = document.createElement('div');
    body.className = 'hud-journal-body';
    body.textContent = e.summary;
    el.appendChild(body);
    const links = document.createElement('div');
    links.className = 'hud-journal-links';
    // The summary is the memory's gist; the whole of it opens in place
    // (bug inbox 10-20: "are these the entire length of the entries?").
    const full = e.narrative;
    if (full) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'hud-journal-more';
      more.textContent = 'Read it whole';
      more.addEventListener('click', () => {
        const open = el.classList.toggle('hud-journal-open');
        body.textContent = open ? full : e.summary;
        more.textContent = open ? 'Only the gist' : 'Read it whole';
      });
      links.appendChild(more);
    }
    const deedId = e.deed_id;
    if (deedId) {
      const deed = document.createElement('button');
      deed.type = 'button';
      deed.className = 'hud-journal-more hud-journal-deed';
      deed.textContent = 'Open the deed';
      deed.title = 'All you know of the deed this memory comes from';
      deed.addEventListener('click', () => {
        (window as Window & { __sovereignOpenDeeds?: (about?: string, deedId?: string) => void })
          .__sovereignOpenDeeds?.(undefined, deedId);
      });
      links.appendChild(deed);
    }
    if (links.childElementCount) el.appendChild(links);
    return el;
  }

  private renderSpanList(spans: SpanChronicle[]): HTMLElement {
    const box = document.createElement('div');
    box.className = 'hud-journal-spans';
    const head = document.createElement('div');
    head.className = 'hud-journal-spans-head';
    head.textContent = 'Spans';
    box.appendChild(head);
    for (const c of [...spans].reverse()) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'hud-journal-span';
      const end = c.start_day + c.days_done;
      const when = document.createElement('span');
      when.className = 'hud-journal-span-when';
      when.textContent = c.start_day
        ? `${shortDay(c.start_day)} – ${shortDay(end)} ${ymdOfOrd(end).y}`
        : c.dates;
      const len = document.createElement('span');
      len.className = 'hud-journal-span-len';
      len.textContent = `${countWord(c.days_done)} day${c.days_done === 1 ? '' : 's'}`;
      const gist = document.createElement('span');
      gist.className = 'hud-journal-span-gist';
      gist.textContent = c.paragraph || c.pursuits[0] || c.house[0] || c.realm[0] || c.world[0] || '';
      b.append(when, len, gist);
      b.title = 'Reread this span’s Chronicle';
      b.addEventListener('click', () =>
        window.dispatchEvent(new CustomEvent('sovereign:open-span-chronicle', { detail: { id: c.id } })),
      );
      box.appendChild(b);
    }
    return box;
  }

  private renderVerbatimTranscript(rawSummary: string): HTMLElement {
    const container = document.createElement('div');
    container.className = 'hud-verbatim-transcript';

    let text = rawSummary || '';
    if (text.startsWith('Witnessed Conversation:\n')) {
      text = text.slice('Witnessed Conversation:\n'.length);
    } else if (text.startsWith('Witnessed Conversation:')) {
      text = text.slice('Witnessed Conversation:'.length);
    }

    const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);

    for (const line of lines) {
      const turnEl = document.createElement('div');
      turnEl.className = 'hud-verbatim-turn';

      // The speaker may carry a bracketed time — "Count Baldwin (2:06 PM):" —
      // whose colon is not the speaker's: a bracket is taken whole.
      const match = line.match(/^(?:-\s*)?((?:[^:(]|\([^)]*\))+):\s*(.*)$/);
      if (match) {
        const speaker = match[1].trim();
        const speech = match[2].trim();

        const speakerEl = document.createElement('span');
        speakerEl.className = 'hud-verbatim-speaker';
        speakerEl.textContent = speaker;

        const speechEl = document.createElement('span');
        speechEl.className = 'hud-verbatim-text';
        speechEl.textContent = speech;

        turnEl.append(speakerEl, speechEl);
      } else {
        const textEl = document.createElement('span');
        textEl.className = 'hud-verbatim-text';
        textEl.textContent = line.startsWith('- ') ? line.slice(2) : line;
        turnEl.appendChild(textEl);
      }
      container.appendChild(turnEl);
    }

    return container;
  }


  private rowActions(cid: string, name: string, navTarget: HudNav | null): HTMLElement {
    const actions = document.createElement('div');
    actions.className = 'hud-row-actions';
    actions.appendChild(this.actionBtn('Dossier', () => void this.openDossier(cid)));
    if (navTarget) {
      actions.appendChild(this.actionBtn('Go to', () => void this.goToSoul(cid, name, navTarget)));
      const dest = navTarget.settlement ?? navTarget.interior;
      // Travel is for somewhere ELSE: the place you already stand in (the
      // keep, its grounds, the settlement round it) has no road to walk, and
      // the chip used to answer a 404 (mirrors CharacterCard.updateWhereButton,
      // which turns the same case into "Show").
      // (P3.10) ...nor the place on screen (core/placeHere): the street he stands in, its buildings.
      if (dest && !this.isHere(dest) && !isHere(navTarget)) {
        actions.appendChild(this.actionBtn('Travel', () => void this.travelTo(dest, name)));
      }
    }
    return actions;
  }

  /** Is `placeId` the interior you are in, or any place your own location
   *  chain runs through (structure, fortification, settlement)? */
  private isHere(placeId: string): boolean {
    if (herePlace('interior') === placeId) return true;
    return !!this.hud?.location.chain.some((l) => l.id === placeId);
  }

  /** Souls whose GO TO is being resolved: a second press while the first is
   *  in flight is swallowed (two requests would frame twice and toast twice). */
  private goToPending = new Set<string>();

  /**
   * GO TO on a row: take the view to where you BELIEVE they are, by their
   * habits — not merely to the door of whatever building the row names. The
   * lists carry only the building line (the likely room costs a castle-rota
   * read per soul, and circle_probe bounds their queries), so the room is
   * asked for here, for this one soul, at click time — the same believed room
   * the dossier's Whereabouts shows, framed by the same hook (`Show`). It
   * says what it is doing, in the dossier's own words, and that it is belief.
   */
  private async goToSoul(cid: string, name: string, rowNav: HudNav): Promise<void> {
    if (this.goToPending.has(cid)) return;
    if (!this.api) { gotoNav(rowNav); return; }
    this.goToPending.add(cid);
    try {
      let loc: { text: string; nav: HudNav } | null = null;
      let kind: 'habit' | 'last_seen' | null = null;
      try {
        const r = await this.api.playerWhereabouts(cid);
        loc = r.location;
        kind = r.kind;
      } catch {
        // The ask failed: the row's own building-level target still works.
        gotoNav(rowNav);
        return;
      }
      if (!loc) {
        this.notify(`(You cannot say where ${name} is.)`);
        return;
      }
      const t = loc.nav;
      this.notify(
        kind === 'last_seen'
          ? `(${loc.text} — that is all you know of ${name}.)`
          : `(${loc.text} — where you believe ${name} to be.)`,
      );
      const s = nav();
      const onMapOverlay = document.body.classList.contains('map-overlay-open');
      // A believed room: frame it in this interior, or enter that interior
      // already standing in it. Anything coarser falls to the ordinary target.
      if (t.interior && t.room) {
        this.closePanel();
        if (!onMapOverlay && isHere(t)) {
          // (P3.10) the place on screen: the keep frames the room, the street brings the eye to her
          if (showHere(t, cid)) return;
        } else if (s) {
          // Another building: go and look (gotoNav's contract - your body
          // does not move, and `enteredRoomId` would claim it did), then
          // frame the believed room once that interior has built.
          try {
            await s.goto('interior', { id: t.interior });
            if (herePlace('interior') === t.interior) showHere(t);
          } catch { /* the tier refused: nothing more to frame */ }
          return;
        }
      }
      // (P3.10) out in the street he stands on: the eye goes to her, never a reload of the street
      if (!onMapOverlay && showHere(t, cid)) {
        this.closePanel();
        return;
      }
      // Here, but not drawn (beyond the street's crowd, last seen somewhere on this ground): the
      // line above told him where he believes her - the scene he stands in is never reloaded for
      // it (a fade, his talk closed, the same street back: w2+3 review carbon-C24).
      if (!onMapOverlay && isHere(t)) return;
      gotoNav(t);
    } finally {
      this.goToPending.delete(cid);
    }
  }

  private actionBtn(label: string, onClick: () => void): HTMLButtonElement {
    const b = document.createElement('button');
    b.className = 'hud-action';
    b.textContent = label;
    b.addEventListener('click', onClick);
    return b;
  }

  /** After a capture at the sally port: the HUD shows him captive, the camera lands where he is held. */
  private async landHere(): Promise<void> {
    await this.refresh();
    try {
      const hud = await this.api?.playerHud();
      gotoNav(hud?.location?.nav, { focusPlayer: true });
    } catch (err) {
      console.warn('[hud] sally landing skipped:', err);
    }
  }

  async travelTo(targetId: string, label: string): Promise<void> {
    if (!this.api) return;
    const api = this.api;
    try {
      // A besieged lord's walls: the sally port's question, a refusal's line, or the watch's answer - never the
      // planner fallback below (a siege 423 is not a road problem).
      const r = await withSally((c) => api.playerTravel(targetId, 'foot', c), {
        toName: label,
        say: (t) => this.notify(`(${t})`),
        land: () => this.landHere(),
        // only once the sally question is answered and the watch did not see him; never when he is already there
        onGo: (res) => {
          if (!(res as { already_here?: boolean } | null)?.already_here) this.notify(`Setting out for ${label}…`);
        },
      });
      if (!r) {
        await this.refresh();
        return;
      }

      // Already standing in the place named: nothing moved, say so quietly.
      if (r.already_here) {
        this.notify('(You are already there.)');
        return;
      }

      // A stroll within the same settlement — instant, as before.
      if (!r.journey) {
        this.notify(`You make your way to ${label}.`);
        // the one post-walk hand-off: its events, the clock, the talk carried into the place (P3.8)
        afterFootTravel(r, { say: this.notify });
        return;
      }

      // A real journey: you are ON THE ROAD now. End turns to travel, or
      // ride hard (the chip has become the whip).
      const dur = r.journey.days >= 1 ? `${r.journey.days} days` : `${r.journey.hours} hours`;
      this.notify(`You set out for ${r.journey.to_name} — ${dur} of road ahead.`);
      window.dispatchEvent(new Event('sovereign:moved'));
      await this.refresh();
      const s = nav();
      // Your traveller is on the map: frame him, not its middle (2026-11-15).
      if (s) void s.goto('overworld', { focusPlayer: true });
    } catch (err) {
      if (isTooFarToWalk(err)) {
        // A journey, not a walk: the ordinary planner, aimed at the place —
        // the same door as the HUD's travel chip (journey-ghost). The preview
        // names the place; `label` may be a person's or a realm's name.
        this.closePanel();
        window.dispatchEvent(
          new CustomEvent('sovereign:plan-journey', { detail: { destinationId: targetId } }),
        );
        return;
      }
      const status = (err as { message?: string })?.message ?? '';
      if (status.includes('409')) {
        // (JourneyBar sets journey-sea from the journey status: the HUD's own payload has no mode.)
        this.notify(document.body.classList.contains('journey-sea')
          ? '(You are at sea — hasten on or end turns.)'
          : '(You are already on the road — hasten on or end turns.)');
      } else {
        this.notify(`(No road takes you to ${label}.)`);
      }
      console.error('[hud] travel failed:', err);
    }
  }

  /**
   * The player's four mortal vitals on the HUD (health, energy, stress, piety),
   * plus a vampire lord's fifth (thirst), shown only when the payload carries it.
   * Hidden until the first non-null payload; setNeeds(null) hides it again.
   */
  setNeeds(p: NeedsPayload | null): void {
    this.lastNeeds = p;
    if (!p) {
      this.needsStrip.hidden = true;
      this.needsCol.hidden = true;
      return;
    }
    this.needsStrip.hidden = false;
    this.needsCol.hidden = false;

    for (const key of NEED_KEYS) {
      const entry = this.needRows.get(key);
      if (!entry) continue;

      const vital = readVital(p, key);
      if (!vital) {
        entry.row.style.display = 'none';
        continue;
      }

      entry.row.style.display = '';
      entry.fill.style.width = `${vital.level}%`;

      entry.row.classList.remove('band-top', 'band-mid', 'band-low');
      entry.row.classList.add(needBandClass(key, vital.band, vital.level));
      entry.band.textContent = vital.band || vital.word;
      const desc = vital.word || vital.band;
      entry.row.title =
        (desc ? `${NEED_LABELS[key]} — ${desc} (${vital.level}/100)` : `${NEED_LABELS[key]} — ${vital.level}/100`) +
        `\n${NEED_HELP[key]}`;
    }

    if (p.editor_active) {
      this.needsStrip.classList.add('hud-needs-warn');
    } else {
      this.needsStrip.classList.remove('hud-needs-warn');
    }

    // Editor conditions lead (e.g. Drunk, Exhausted, Frayed, Parched) because
    // they are acting on the lord's tongue, followed by remaining condition chips.
    const editorSet = p.editor_active ? new Set(p.editor_cards ?? []) : new Set<string>();
    const seen = new Set<string>();
    const allCards: string[] = [];
    for (const card of [...(p.editor_active ? p.editor_cards ?? [] : []), ...(p.cards ?? [])]) {
      if (!card || seen.has(card)) continue;
      seen.add(card);
      allCards.push(card);
    }
    const chips = allCards.map((card) => {
      const el = document.createElement('span');
      const warn = editorSet.has(card) || card === 'Sun-sick' || card === 'Ravenous';
      el.className = 'hud-chip chip-bearing' + (warn ? ' chip-warn' : '');
      const rem = card === 'Sun-sick' ? p.card_meta?.['Sun-sick']?.remaining_min : undefined;
      const remText = typeof rem === 'number' && rem > 0
        ? (rem >= 60 ? `${Math.ceil(rem / 60)}h` : `${Math.max(1, Math.round(rem))}m`)
        : '';
      el.textContent = remText ? `${card} (${remText})` : card;
      const help = CARD_HELP[card];
      if (help) el.title = remText ? `${help} (${remText} indoors remaining.)` : help;
      else if (editorSet.has(card)) el.title = `${card} — weighing heavily on your bearing and speech.`;
      return el;
    });
    if (this.stains.length > 0 || this.carriedStains.length > 0) {
      const wornBlood = this.stains.some((s) => s.kind === 'blood');
      const carriedBlood = this.carriedStains.some((s) => s.kind === 'blood');
      const el = document.createElement('span');
      el.className = 'hud-chip chip-bearing chip-warn';
      const carriedN = this.carriedStains.length;
      if (this.stains.length > 0) {
        el.textContent = wornBlood ? 'Bloodstained' : 'Soiled';
        const carriedNote = carriedN > 0
          ? ` You also carry ${carriedN} stained ${carriedN === 1 ? 'garment' : 'garments'}.`
          : '';
        el.title = (wornBlood
          ? 'Your worn garments bear bloodstains — wash them at a tub, well, or stream, change clothes, or burn them in a hearth.'
          : 'Your worn garments are visibly soiled — wash them at a tub, well, or stream, or change clothes.') + carriedNote;
      } else {
        el.textContent = carriedBlood ? 'Carrying bloodstain' : 'Carrying soiled clothes';
        el.title = carriedBlood
          ? `You carry ${carriedN} bloodstained ${carriedN === 1 ? 'garment' : 'garments'} — wash at a tub, well, or stream, drop in a laundry basket, or burn in a hearth.`
          : `You carry ${carriedN} soiled ${carriedN === 1 ? 'garment' : 'garments'} — wash at water or leave in a laundry basket.`;
      }
      chips.push(el);
    }
    this.needsCardsEl.replaceChildren(...chips);
  }

  /** A response that MAY carry `needs`: undefined leaves the strip alone,
   *  null hides it, a payload repaints it and arms the editor warning. The
   *  one door for every reply site (UIOverlay.applyNeeds delegates here). */
  applyNeeds(r: unknown): void {
    if (!r || typeof r !== 'object') return;
    const n = (r as { needs?: NeedsPayload | null }).needs;
    if (n === undefined) return;
    this.setNeeds(n);
    setEditorWarningState({
      active: Boolean(n?.editor_active),
      cards: n?.editor_cards ?? [],
    });
    const th = n ? (n.vitals?.thirst?.level ?? n.levels?.thirst ?? null) : null;
    if (n !== null) this.vampFlag = typeof th === 'number';
    window.dispatchEvent(new CustomEvent('sovereign:needs', {
      detail: {
        thirst: th,
        sky_status: n?.sky_status ?? null,
        is_vampire: typeof th === 'number',
      },
    }));
  }

  showNeedsEvents(events: string[]): void {
    for (const ev of events) {
      if (ev) this.notify(ev);
    }
  }
}
