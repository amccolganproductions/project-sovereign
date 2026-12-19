import {
  isIntimateFade,
  type AccusableDeed,
  type ConfrontableDeed,
  type TellableDeed,
  type ActVerdict,
  type BackendAPI,
  type BidCard,
  type ChipMenu,
  type CircleRow,
  type ComposedToken,
  type CouncilLeadOffer,
  type CouncilMatterChoice,
  type CouncilMotionEffect,
  type CouncilStatePayload,
  type FadeChoice,
  type FadePayload,
  type FightMove,
  type FightResult,
  type KnownCase,
  type Matter,
  type MootBeat,
  type MootState,
  type ParleyMatter,
  type PlayerClaim,
  type PlotAsk,
  type SwearMode,
  type SwearingState,
  type RosterMember,
  type SelfPair,
  type TurnDeed,
  type TurnTestimony,
  type TurnVerb,
  type VenueMenuRow,
} from '../net/BackendAPI';
import {
  changeForAct,
  isBind,
  isIntimate,
  roleOf,
  rule as bindRule,
  shiftContextOf,
  shiftLabel,
} from '../core/bindRules';
import { ParleyRail, givenName, railName } from './ParleyRail';
import type { KnownDeed, KnownDeedAct, MattersWindow, ParleyMatterPick } from './MattersWindow';
import type { CouncilChamberWindow } from './CouncilChamberWindow';
import type { MootHearingWindow } from './MootHearingWindow';
import { testimonyLine } from './caseLines';
import { renderBeats } from './richText';
import { mountEditorWarning } from './editorWarning';
import { fightRefusal } from './FightStrip';
import { closeActiveParley } from '../core/parley';
import { zFloat, type ZHandle } from './zorder';
import { settings } from '../core/settings';
import { isDoorPartner } from '../core/darkSight';
import { fmtLSD } from '../core/money';
import { cap, dateText } from './folioWindow';
import { isNamedPerson, queryMatches, sortByLabel, toolbarHtml } from './listToolbar';
import { blackmailPrices, complyLabel, type BlackmailDeed, type ParleyLeverage } from '../net/intrigue';
import { iconSvg } from './icons';
import { emitTutorialAction } from '../core/tutorial';
import {
  ATTEMPT_TILES,
  BITE_STAKES,
  COMMAND_TILES,
  COVERT_TILES,
  DO_TILES,
  EMOTE_TILES,
  FORCE_TILES,
  INFO_CTYPES,
  INFO_ONLY_CTYPES,
  INFO_STAKE,
  LIE_TOGETHER_TILE,
  MAX_CHIPS,
  OFFER_TILES,
  ROMANTIC_OFFERS,
  STAKES,
  TENDER_HANDS,
  WARDROBE_VERBS,
  confirmFor,
  councilGates,
  councilLastCount,
  councilSendLabel,
  councilToken,
  drinkWantFromText,
  isBodyMove,
  walkToken,
  isCouncilToken,
  nudgeFor,
  offerNoun,
  offerTilesFor,
  tileShown,
  tokenFamily,
  tokenLabel,
  type ConfirmFamily,
  type ConfirmHit,
  type CouncilAct,
  type FolioTab,
  type NudgeHit,
  type TileCtx,
} from './folioDeeds';
import { closeParleyWardrobe, wardrobePanel } from './WardrobePanel';
import { AppointmentComposer } from './AppointmentComposer';
import { talkOrders } from './personOrders';

export interface DialogueCallbacks {
  /** `addressee` (deed channel A3c): whom the line is for at a table of two
   *  or more — a member's cid or "all" — with the chip's word for them;
   *  null in a one-on-one. */
  onSend: (
    message: string,
    whisper: boolean,
    addressee?: { cid: string; name: string } | null,
  ) => void;
  onLeave: () => void;
  onInspect: (npcId: string) => void;
  /** Right-click on a rail card: the walk verbs + the dossier. */
  onRailMenu?: (
    cid: string,
    name: string,
    x: number,
    y: number,
    state: { followingYou: boolean },
  ) => void;
  /** The rail card's ✕ on a "walks with you" chip — release the tail
   *  WITHOUT ending the parley. */
  onUnfollow?: (cid: string, name: string) => void;
  /** Fired when the player types printable text in the pen — lets parley.ts
   *  cancel a pending debounced /api/parley/who_next look-ahead bid. */
  onComposeActivity?: () => void;
  /** Hand the floor directly to a member (or whoever wants it most when omitted). */
  onYield?: (cid?: string) => void;
  /** Choice scenes only: the input row's prompt (e.g. the oration's pen). */
  placeholder?: string;
  /** Choice scenes only: pre-filled input ("I kneel and pray") — the player
   *  keeps authorship; nothing sends until they choose to. */
  prefill?: string;
}

/** One furnishing the Do drawer may seat you at (the tier's own stations,
 *  slot-qualified — a clicked chair is THAT chair). `label` is where it
 *  stands, in words ("the chair by the hearth"); the "Where?" ask shows it
 *  (an empty one falls back to `name`). */
export interface FolioStation {
  id: string;
  name: string;
  label: string;
  verbs: string[];
}

/**
 * What the folio's drawers need to know of the room, handed in by the tier
 * that owns the room (InteriorTier). A tier that provides nothing (the road,
 * a street) still gets the drawers; the station and place pickers say so.
 */
export interface FolioDoor {
  beyondId: string;
  name: string;
  state: 'open' | 'closed' | 'barred' | 'locked' | 'unknown';
  canBar: boolean;
  bolt: 'yours' | 'far_side' | null;
  act(verb: 'open_door' | 'close_door' | 'bolt_door' | 'unbolt_door'): void;
}

export interface FolioProvider {
  /** The furnishings in the player's room, one entry per free place. */
  stations?(): FolioStation[];
  /** Doors of the player's current room, for Body Ring & Parley Do drawer. */
  doors?(): FolioDoor[];
  /** Rooms a command may send someone to (`go`), or fetch them from. */
  places?(): { id: string; name: string }[];
  /** Where his own feet may take him (Walk to...), when that is more than `places` (a street's
   *  unraised lots, `lot:<i>`, which a walk knows and a `go` does not: core/streetPlaces).
   *  Absent = `places`. */
  walkPlaces?(): { id: string; name: string }[];
  /** Souls a Fetch may name — beyond the ones in earshot. */
  people?(): { cid: string; name: string }[];
  /** Light up one furnishing in the room while its "Where?" option is
   *  hovered; null puts the light out. */
  highlightStation?(id: string | null): void;
  /** PICK IN THE ROOM: while the "Where?" ask stands, a click on a
   *  furnishing offering one of `verbs` answers it (`onPick` with its
   *  station id and spatial label). Ended by cancelPickStation. */
  pickStation?(verbs: string[], onPick: (id: string, label: string) => void): void;
  cancelPickStation?(): void;
  /** The Body… tab: open the tier's body wheel anchored to this element
   *  (in a parley its picks arm chips through armToken). Absent = the old
   *  Do drawer opens instead. */
  openBodyWheel?(anchor: HTMLElement): void;
  /** the Action… tile: the partner's person wheel, or a ring of members first */
  openActionWheel?(anchor: HTMLElement): void;
  /** What a sit or a lie "here" is on: 'floor' indoors, 'ground' under the open sky (on-foot
   *  P2.3). Absent = the floor. */
  groundNoun?(): 'floor' | 'ground';
}

/** The lord's own body, as the room last reported it (the state strip). */
export interface SelfState {
  posture: string | null;
  line: string | null;
  pair: SelfPair | null;
  /** The lord's own cid (whose side of a hold's shape he is on). */
  me?: string | null;
}

/** The rose frame: a kiss, an embrace, or any INTIMATE hold (2026-09-27). */
function roseHold(p: SelfPair | null | undefined): boolean {
  return !!p && (p.verb === 'kiss' || p.verb === 'embrace' || isIntimate(p.nature));
}

/** THE CHILD DEED'S GATE on the client (bf1107 same_sex_intercourse_and_
 *  repeat_intimate_leaks, user 11-07: Intercourse was offered to a same-sex
 *  partner). Only the SERVER's lie_together_open opens it: the server gates
 *  it on the hold AND on opposite sex, which the client cannot judge, so an
 *  absent flag is shut - never re-opened from the hold's nature alone. */
function lieTogetherOpen(p: SelfPair | null | undefined): boolean {
  return !!p && p.lie_together_open === true;
}

/** A press or put-to on a case file card (cases C5d): an asking chip, one a line. */
function isCaseChip(t: ComposedToken): boolean {
  return t.verb === 'press_testimony' || t.verb === 'confront_testimony';
}

/** A case chip aimed at ONE soul (C5d review): a press, a put-to, a sworn
 *  witness, a go-between. It goes to that soul or not at all. */
function isAimedCaseChip(t: ComposedToken): boolean {
  return !!t.target_cid && (isCaseChip(t) || t.verb === 'swear_to' || t.verb === 'spread_for_me');
}

/** Capitalise the first character of a string. */
function capitalise(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

/** A kind of place as the "Ask the way" row says it (Q2): "Inn" -> "An inn" / "an inn",
 *  "House of worship" -> "A house of worship". UI words only. */
function kindWithArticle(kind: string, capital: boolean): string {
  const k = (kind || '').trim().toLowerCase();
  const a = /^[aeiou]/.test(k) ? 'an' : 'a';
  const s = `${a} ${k}`;
  return capital ? capitalise(s) : s;
}

/** How the lord has a deed he may tell (The Word W4c): who told him, and
 *  whether it is only hearsay to him. Never whether it is true - a rumour
 *  looks exactly like the truth from where he stands. '' when he did it or
 *  saw it (nothing worth a line). UI words only. */
function howYouKnow(d: Pick<TellableDeed, 'belief' | 'told_by'>): string {
  const by = (d.told_by ?? '').trim();
  if (d.belief === 'heard') return by ? `Hearsay, from ${by}` : 'Hearsay';
  return by ? `Told you by ${by}` : '';
}

// THE TESTIMONY'S RECORD LINE (cases C5c) lives in caseLines.ts now
// (testimonyLine): the Matters window's case file words testimony the same way.

/** The strip's words for a hold's SHAPE, naming both people, subject first
 *  ("${N} holds you from behind"; "you hold ${N} from behind"). UI only. */
function shapePhrase(p: SelfPair, me: string | null | undefined, partnerName?: string): string {
  const v = p.variant ?? null;
  if (!v) return '';
  const myRole = roleOf(v, p.variant_by ?? null, me ?? '');
  if (!myRole) return '';
  const names = (p.names ?? []).map(railName).filter(Boolean)
    .map((n) => n.replace(/^(A|An|The) /, (w) => w.toLowerCase()));
  const N = partnerName ?? (names.join(' and ') || 'them');
  switch (myRole) {
    case 'held_from_behind': return `${N} holds you from behind`;
    case 'holding_from_behind': return `you hold ${N} from behind`;
    case 'at_side': return `side by side with ${N}`;
    case 'spooned_front': return `${N} curled behind you`;
    case 'spooned_behind': return `curled behind ${N}`;
    case 'kneeling_forward': return `on all fours, ${N} behind you`;
    case 'kneeling_behind': return `kneeling behind ${N}`;
    case 'kneeling_before': return `kneeling before ${N}`;
    case 'seated':
    case 'standing': return `${N} kneels before you`;
    case 'kneeling_at_waist': return `kneeling, arms round ${N}'s waist`;
    case 'held_at_waist': return `${N} kneels, arms round your waist`;
    // The lap's turn rides along: across it, facing, or back to back.
    case 'lap_host': return `${N} on your lap`
      + (v === 'lap_facing' ? ', facing you' : v === 'lap_away' ? ', facing away' : '');
    case 'on_lap': return `on ${N}'s lap`
      + (v === 'lap_facing' ? `, facing ${N}` : v === 'lap_away' ? ', facing away' : '');
    case 'on_top': return `on top of ${N}`;
    case 'beneath': return v === 'astride' ? `${N} astride you` : `${N} on top of you`;
    case 'astride': return `astride ${N}`;
    case 'beside': return `beside ${N}`;
    case 'kneeling': return 'kneeling together';
    case 'spinning': return `turning under ${N}'s arm`;
    case 'turning': return `turning ${N}`;
    default: return '';
  }
}

// "Until I call" sent 0, which the server read as no span and filled with
// order_engine.DEFAULT_MINUTES -- the same hour as "An hour". It is the
// server's ceiling instead (order_engine.MAX_MINUTES: nobody is banished by
// chat); "As you were" still calls them back sooner.
const UNTIL_I_CALL_MIN = 480;
const SIDE_KEY = 'sovereign:parley-side';
const INPUT_H_KEY = 'sovereign:parley-input-h';
/** (on-foot P3.10, G#30) The ears line when he whispers in a talk of more than one soul: the circle still
 *  hears it (never the old "no one else will hear", which is false there). */
const WHISPER_CIRCLE_HEARS = 'You will whisper it: those in this talk will hear, no one beyond it.';
/** The header's words while a sitting is live (the kicker is "Parley" otherwise),
 *  and the header button's: at a council Take Leave only EXCUSES the lord. */
const COUNCIL_KICKER = 'The Council';
/** ...and the lord's moot's (Crimes & Punishment C5a). */
const COURT_KICKER = 'The Moot';
/** ...and the SHIRE's (C7): the same strip, a different court. */
const SHIRE_KICKER = 'The Shire';
const CHURCH_KICKER = 'The Church Court';
/** The parley header while the swearing of fealty / a crowning sits (Epic A). */
const SWEARING_KICKER = 'The Swearing';
const CORONATION_KICKER = 'The Crowning';
const LEAVE_LABEL = 'Take Leave';
const EXCUSE_LABEL = 'Excuse yourself';
const STEP_OUT_LABEL = 'Step out';
const STEP_OUT_TITLE = 'Leave the hall; the council continues without you';
const COUNCIL_ARMED_PLACEHOLDER = 'Add your words (optional), then press Send…';
/** Non-council deed tabs folded behind the compact "Actions ▸" toggle during formal council. */
const COUNCIL_FOLDED_TABS = new Set<FolioTab | 'action'>([
  'action', 'do', 'offer', 'attempt', 'command',
]);
/** The Matters window's least width beside the full cast rail, in #ui's own
 *  px; under it the rail slims (fitMattersRail). Its two pages stack under
 *  560 (folio.css, the frame's container query). */
const PMW_ROOM = 560;
/** The chips-row group for "Hear <Name>'s news" (C3). */
const NEWS_CHIPS = 'news';
/** The chips-row group for answering a demand put to him here (C7). */
const DEMAND_CHIPS = 'blackmail';
/** The chips-row group for offering to stand godfather at a baptism (Living Towns). */
const RITE_CHIPS = 'rite';
/** The chips-row group for witchcraft initiation, coven invite & craft offers/commissions. */
const WITCH_CHIPS = 'witch';
/** The chips-row group for sponsoring or joining an active NPC pilgrim. */
const PILGRIM_CHIPS = 'pilgrim';
/** The chips-row group for Pillar 3 faith actions (confession, vows, amends). */
const FAITH_CHIPS = 'faith';
/** The chips-row group for Wave 3 gathering parley actions (favour, tilt, wager, slip away, warn). */
const GATHERING_CHIPS = 'gathering';
/** The chips-row group for a soul waiting at the door (`door:*` matters). */
const DOOR_MATTER_CHIPS = 'door-matter';

/** A chip on the chips row, in a tagged group. */
type TaggedChip = { label: string; onPick: () => void; disabled?: boolean; hint?: string; cls?: string };

/** "Don't ask again" for the send-time confirm, one flag per family. */
const CONFIRM_OFF_KEY = 'sovereign:folio-confirm-off:';

/** Has the player ticked "Don't ask again" for this family? (Storage may be
 *  denied: then the confirm simply keeps asking.) */
function confirmOff(fam: ConfirmFamily): boolean {
  try {
    return localStorage.getItem(CONFIRM_OFF_KEY + fam) === '1';
  } catch {
    return false;
  }
}

function setConfirmOff(fam: ConfirmFamily, off: boolean): void {
  try {
    if (off) localStorage.setItem(CONFIRM_OFF_KEY + fam, '1');
    else localStorage.removeItem(CONFIRM_OFF_KEY + fam);
  } catch {
    /* storage denied — the tick holds for nothing, and the bar asks again */
  }
}

/** What the send-time confirm already knows of the deed it would arm: its
 *  target, and a Fetch's who, a Go's where, a Leave's span — each only
 *  when the line or the To chip makes it unambiguous. */
interface DeedPreset {
  cid?: string;
  name?: string;
  whoCid?: string;
  placeId?: string;
  minutes?: number;
  drinkWant?: string;
}
/** The romantic binds: while the lord holds one of these the frame blushes. */
const ROSE_BINDS = new Set(['embrace', 'kiss', 'lie_beside', 'lie_with', 'be_intimate',
                            'lie_together']);

// The ending of a coupling, not of the talk: a new player read 'Withdraw' as
// leaving the room (10-01).
const WITHDRAW_TIP = 'End the lovemaking by drawing back before the end: less chance of a child. The talk goes on.';
const FINISH_TIP = 'End the lovemaking to the finish: it may get a child. The talk goes on.';
/** Put to a vote is one act in two beats (bug inbox 11-30): said on its button. */
const VOTE_BEATS = 'The chair states the motion and the table may speak to it; then the same button counts the hands.';
/** crime-flow E3: a case's choice as the server sends it - its COURSE (the chooser's first step)
 *  and whom / which (its second); `lead` = the course's first, the one a councillor may urge. */
type CourseChoice = CouncilMatterChoice & { course?: string; who?: string; lead?: boolean };
/** The courses on a case before the table, as the strip's first step names them (server
 *  main._extract_matter_choices: inquire / audit / search / watch / letters / charge / dismiss / close). */
const COURSE_WORDS: Record<string, string> = {
  inquire: 'Send someone to inquire', audit: 'Order an audit', search: 'Search a chamber',
  watch: 'Have someone watched', letters: 'Read their letters', charge: 'Charge before the moot',
  dismiss: 'Dismiss from office', close: 'Close it: no fault',
};
/** ...and what its second step asks. */
const COURSE_PICK: Record<string, string> = {
  inquire: 'Whom to send', audit: 'Who goes over the rolls', search: 'Whose chamber', watch: 'Whom to watch',
  letters: 'Whose letters', charge: 'Whom to charge', dismiss: 'Whom to dismiss', close: 'Close it',
};

/** Build one icon-led button. `label` shows unless `iconOnly`. */
function iconButton(cls: string, icon: string, label: string, iconOnly = false): HTMLButtonElement {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.innerHTML = `<span class="fo-ico">${iconSvg(icon)}</span>`;
  if (iconOnly) {
    b.setAttribute('aria-label', label);
    b.title = label;
  } else {
    const s = document.createElement('span');
    s.className = 'fo-lbl';
    s.textContent = label;
    b.appendChild(s);
  }
  return b;
}

/**
 * The parley window — THE FOLIO (parley-ui, the user's approved design):
 * a gilt-framed side panel at the screen edge, the cast cards floating
 * beside it over the room. The conversation owns the space: every deed the
 * lord can do rests collapsed in one slim row of icon tabs (Do, Emote,
 * Offer, Attempt, Command, Voice) and opens a compact drawer only when
 * asked. EVERY deed arms a chip above the input and fires on Send — an
 * empty Send with chips armed is a silent deed; nothing ever fires from
 * the typed words, which only NUDGE (a glowing tab, a dashed suggestion
 * the player must click).
 *
 * Everything that happens in a parley lands in the log in order — the
 * narrator's ❧ beats, spoken lines by name, ✦ deeds, ✧ declined offers, ⟩
 * cut-ins — so a bubble that yields the stage is never lost. The live
 * presentation of speech stays in the bubbles above the speakers.
 *
 * The window minimizes to a dock-edge chip without ending the conversation
 * and flips sides with the ⇄ button (persisted; the event feed mirrors to
 * the opposite edge via the body class).
 */
export class DialoguePanel {
  private readonly root: HTMLElement;
  private readonly log: HTMLElement;
  /** The reader is at the log's foot (see the ResizeObserver in the ctor). */
  private logPinned = true;
  private readonly title: HTMLElement;
  private readonly kicker: HTMLElement;
  private readonly where: HTMLElement;
  private readonly dividerGlyph: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly sendBtn: HTMLButtonElement;
  private readonly whisperBtn: HTMLButtonElement;
  private readonly minBtn: HTMLButtonElement;
  private readonly leaveBtn: HTMLButtonElement;
  private readonly sideBtn: HTMLButtonElement;
  private readonly chip: HTMLElement;
  private readonly chipName: HTMLElement;
  private readonly chipBadge: HTMLElement;
  private readonly rail: ParleyRail;
  private readonly z: ZHandle;
  private whisperOn = false;
  private chips!: HTMLElement;
  /** The council strip: the question, the count, and the sitting's verbs. */
  private council!: HTMLElement;
  /** The lord's moot strip (Crimes & Punishment C5a): the called case, "The
   *  court proceeds", the judge's chips and Adjourn. A court-mode register
   *  draws THIS, never the council's strip. */
  private court!: HTMLElement;
  /** What the court strip was last drawn from, its handlers, and whether a
   *  court beat is in flight (the buttons are disabled while one generates). */
  private courtState: MootState | null = null;
  private courtVerbs: {
    onProceed: () => Promise<void>;
    onDoom: (verb: string) => Promise<void>;
    onAdjourn: () => Promise<void>;
    onLeave?: () => Promise<void>;
  } | null = null;
  private courtBusy = false;
  /** The swearing of fealty's strip (Epic A, A9): who stands before the lord,
   *  "Call the next to swear", the lord's answer to each oath, and the end. */
  private swearing!: HTMLElement;
  private swearingState: SwearingState | null = null;
  private swearingVerbs: {
    onProceed: () => Promise<void>;
    onAnswer: (choice: 'raise' | 'seize' | 'release') => Promise<void>;
    onClose: () => Promise<void>;
  } | null = null;
  private swearingBusy = false;
  private riteStrip: { kind: 'wedding' | 'homage'; kicker: string; title: string; detail?: string; actions: { label: string; title: string; cls?: string; run: () => Promise<void> }[] } | null = null;
  /** The chair's own read on whether the meeting should move on: 'move_motion',
   *  'divide', or null. Set from each turn's payload, rendered by setCouncil. */
  private councilHint: string | null = null;
  /** The look-ahead: who the NEXT bidding round says has the floor. */
  private nextSpeaker: { name: string; cid?: string | null; urgent?: boolean } | null = null;
  /** bf1107 C-WHERE-3: the look-ahead is being asked (a turn just landed and
   *  who_next is in flight). The floor shows a neutral Hold-your-tongue, never
   *  the last round's name. */
  private nextPending = false;
  /** The last floor the server sent, so the look-ahead can repaint it. */
  private lastFloor: {
    bids: Record<string, BidCard> | null;
    winner: string | null;
    onYield?: (cid?: string) => void;
  } | null = null;
  /** The floor strip: who bid for this turn, and the way to let them have it. */
  private floor!: HTMLElement;
  private state: 'closed' | 'open' | 'min' = 'closed';
  /** Called at the end of EVERY close() — the one place all the ways out of
   *  a talk meet (closeParley, a tier swap, an entry event). The parley sets
   *  it to hand the player a parting summary of how hearts moved. */
  onClosed: (() => void) | null = null;
  /** A parley (open) or a choice scene (openChoice): only a parley arms deeds. */
  private mode: 'parley' | 'choice' = 'parley';
  private unread = 0;
  private side: 'right' | 'left';
  private railMembers = 0;
  private currentNpc: { id: string; name: string } | null = null;
  /** The live roster, mirrored from setRoster. Read by the tiers' right-click
   *  menus: someone already IN this talk is not offered a way into it. */
  private memberList: RosterMember[] = [];
  /** THE MINOR FENCE (2026-10-04): the members the server's roster flags
   *  `minor` — romance is barred with them (a child, an unknown age, or the
   *  lord himself a child). Mirrored from setRoster; the Offer drawer reads
   *  it. Empty until the first server roster of a talk arrives — the server
   *  fences every offer whatever the drawer draws. */
  private minorIds = new Set<string>();
  /** Soul cids the lord has an IS_LOVER edge with. Mirrored from setRoster;
   *  the Offer drawer reads it to show the "End the affair" tile. */
  private loverIds = new Set<string>();
  private callbacks: DialogueCallbacks | null = null;
  private intentRow!: HTMLElement;
  /** ARMED INTENT (The Stage M5): a word-shaped verb waiting on the
   *  player's own words. Cleared by send, ✕, Escape, open and close. */
  private armedIntent: {
    verb: string;
    label: string;
    event_id: string;
    npc_id: string;
  } | null = null;
  /** THE CHIPS ROW: the To chip, the armed deed chips (×-removable), the
   *  voice chip and the nudge's dashed suggestions. Deeds are structured,
   *  never string-spliced into the input. A drama intent and deed chips are
   *  mutually exclusive (arming one disarms the other). */
  private tokensRow!: HTMLElement;
  private armedTokens: ComposedToken[] = [];
  /** (P3.10) the chips that rode a Send (takeTokens), and how many times the box has closed: the
   *  walk gate's `then` lands only for its own chip, sent in the box it was armed in (core/walkGate). */
  private sentTokens = new WeakSet<ComposedToken>();
  private closes = 0;
  get closeCount(): number {
    return this.closes;
  }
  wasSent(t: ComposedToken): boolean {
    return this.sentTokens.has(t);
  }
  /** The Do drawer's "the wheel…" tile — the tier opens the composer wheel. */
  composeHandler: (() => void) | null = null;
  /** The Asks drawer's "Show me your wares" (user 11-11): the interior tier opens the counter
   *  of the shop the lord stands in. Shown only while its keeper is in the talk. */
  shopHandler: (() => void) | null = null;
  /** The Asks drawer's "Have my hair cut" (bugs 20261120-220110): the tier opens the barber's
   *  window. Shown only in a barber's shop while the barber is in the talk. */
  barberHandler: (() => void) | null = null;
  /** Force row (bugs/inbox 20261209-154625): hands a started fight result to FightStrip
   *  so narration lines and turn-1 end outcomes (e.g. immediate Restrain) render cleanly. */
  fightHandler: ((r: FightResult, first?: FightMove) => void) | null = null;
  /** The shop he stands in, from the room's presence (its keeper and whether it is shut);
   *  `barber` for a Barber-Surgeon's, whose service is the cut, not wares. */
  private shopHere: { keeperId: string | null; shut: string | null; barber?: boolean } | null = null;
  /** Open market stallholder CIDs within earshot while standing at an open market ring. */
  private stallKeeperIds = new Set<string>();
  /** FADE TO BLACK ON REQUEST (user 2026-11-07): the parley skips an
   *  intimate or coupling hold ahead an hour (/api/parley/fade_now). The
   *  strip draws its button only under 'play it out' and only while set. */
  fadeNowHandler: (() => void) | null = null;
  /** A fade request is in flight: the strip shows the hold alone (no End,
   *  Withdraw or Finish to arm against an hour already passing). */
  private fadeBusy = false;
  /** The room, as the tier knows it — stations, places, people. */
  folio: FolioProvider = {};
  private lastPlayerLineEl: HTMLElement | null = null;
  private _ended = false;
  /** A talk carried through a door (core/parley suspendParleyForSwitch): the pen waits out
   *  the veil, whatever a turn's own busy says. */
  private switchLocked = false;
  /** THE WAY IN AT THE GATE (bug 20261109-201328, 2026-11-15): a ride talk
   *  that reached its destination keeps the box up so the last line can be
   *  read, but the pen is shut and the seal becomes "Enter <town>". Before
   *  this the player kept sending turns into a road that no longer existed.
   *  null: the seal is Send, as ever. */
  private gateway: { label: string; onPick: () => void } | null = null;

  // --- the folio's own state -------------------------------------------
  private readonly stateStrip: HTMLElement;
  private readonly offerBanner: HTMLElement;
  /** FADE TO BLACK: the Withdraw/Finish banner, and what a pick does. */
  private readonly fadeBanner: HTMLElement;
  private fadePick: ((finish: 'withdraw' | 'finish') => void) | null = null;
  private readonly tabs: HTMLElement;
  private readonly drawer: HTMLElement;
  private readonly tabBtns = new Map<FolioTab | 'action', HTMLButtonElement>();
  private actionsToggleBtn!: HTMLButtonElement;
  private councilActionsExpanded = false;
  private activeTab: FolioTab | null = null;
  /** The Attempt drawer's chosen type (the stake bar waits on it). */
  private attemptCtype: string | null = null;
  private bribeAmount = 12;
  /** The Gifts group's purse (2026-10-25): a shilling unless he names another sum. */
  private giftAmount = 12;
  /** The arm-wrestle's stake, pence from EACH side (the Offer drawer's
   *  'A contest' row). Pride is its own tile, never a 0 typed here. */
  private stakeAmount = 6;
  /** The soul's offer now on the banner (setOffer), so a set-down answer
   *  can put it back. */
  private lastOffer: Parameters<DialoguePanel['setOffer']>[0] = null;
  /** The conversation chips' lists (GET /api/parley/chip_menu), read when the Offer or Matters
   *  drawer opens; null = not read for this talk yet. */
  private chipMenu: ChipMenu | null = null;
  private chipMenuSeq = 0;
  /** The debt picked in Matters' "What you owe", and the sum to pay on it. */
  private repayPick: { cid: string; name: string; debt_key: string; label: string; owed_d: number } | null = null;
  private repayAmount = 0;
  /** ASK THE WAY (Q2): the Asks drawer's row of kinds is open. Drawn afresh from the chip menu on
   *  every render, so a kind found meanwhile simply leaves the row. */
  private askWayOpen = false;
  /** A GO-BETWEEN (cases C5g-2a): the matter picked in "Ask them to spread it…",
   *  waiting on the sum (the bribe's purse) before it arms. */
  private goBetween: { deed_id: string; label: string } | null = null;
  /** FETCH MY ORDER (Q1): the servant the Command drawer's order list is for. The list itself is
   *  drawn from the live chip menu, so an order that comes ready or is taken up meanwhile shows so. */
  private orderPick: { cid: string; name: string } | null = null;
  /** WHOM THE LINE IS FOR. `picked` is the player's own choice (a cast card,
   *  the To menu) and holds until the line is sent; otherwise a name typed
   *  in the draft wins, then the last NPC to speak. */
  private addressPicked: string | null = null;
  private lastSpeakerCid: string | null = null;
  private selfState: SelfState | null = null;
  /** Who the lord walks WITH, arm and hand both (the room's player block):
   *  two or more and his arms are full, whichever holds they are. */
  private walkingPartners: string[] = [];
  /** VAMPIRES (R8): the lord's OWN nature — the room payload's player
   *  (`is_vampire`, riding the sovereign:presence dispatch) or, failing
   *  that, a thirst bar in his needs (a mortal has none). */
  private vampFromRoom = false;
  private vampFromThirst = false;
  /** V9: hours left on the lord's failed-bite cooldown (the room payload's
   *  player) — the Bite tile shows barred while it stands. */
  private biteBarredHours = 0;
  /** Souls the room says the lord KNOWS to be vampires (`known_vampire`
   *  on a presence npc) — the Offer your throat tile. */
  private knownVampireIds = new Set<string>();
  /** Babies Epic: carried babe context reflected in the parley state strip. */
  private carriedBabeName: string | null = null;
  private memberCarrying = new Map<string, string>();
  /** The house's board while he stands in an inn or tavern (the room's
   *  venue_menu, via sovereign:presence): the Raise a toast tile shows and
   *  Drink / Eat ask which item, priced. Null anywhere else. */
  private venueMenu: VenueMenuRow[] | null = null;
  private roomDrinkSource = false;
  private carriedBottle = false;
  private place: string | null = null;
  private nudges: NudgeHit[] = [];
  private toMenu: HTMLElement | null = null;
  /** THE SEND-TIME CONFIRM: the bar above the pen, and what it asks about.
   *  Up only between a Send and the player's answer; see requestSend. */
  private confirmBar!: HTMLElement;
  private confirmHit: ConfirmHit | null = null;
  private confirmPreset: DeedPreset = {};
  private confirmArmBtn: HTMLButtonElement | null = null;
  /** "Arm it and send" is running a drawer flow (whom / where / how long):
   *  the chip of this family, once armed, sends the waiting line at once.
   *  Any fold of the drawer cancels it; the draft stays in the pen. */
  private pendingSend: ConfirmFamily | null = null;
  /** THE TURN LAW's voice: why a chip was refused or set aside (a fourth
   *  chip; a matter that cannot ride with an attempt or an order). Shown in
   *  the chips row for a few seconds. UI words only. */
  private chipNote: string | null = null;
  private chipNoteTimer = 0;
  /** THE MATTERS TAB: the live turn's drama verbs (parley.ts feeds them
   *  from turn.verbs) and the soul they are put to. */
  private dramaVerbs: TurnVerb[] = [];
  private dramaNpc: { id: string; name: string } | null = null;
  /** "Give an order…" (openCommand): the soul the Command tab's orders go
   *  to without a "who?" question, until a chip is armed or the tab folds. */
  private commandFor: string | null = null;
  /** The wheel's "Offer…" (openOffer): the soul the Offer tab's tiles go to
   *  without a "whom?" question, until a chip is armed or the tab folds. */
  private offerFor: string | null = null;
  /** The lord's own page, if the room shows him at hand (`serves_you` on a
   *  presence npc), and his duty state — the Command tab's page orders. */
  private pageCid: string | null = null;
  private pageState: string | null = null;
  /** The page's id as last seen in any room — Attend me reaches a page
   *  posted without the door, who is no longer in the roster. */
  private pageKnownId: string | null = null;
  /** What the lord's attendant is called in the Command drawer's caption. */
  private pageWord: 'page' | 'handmaid' = 'page';
  /** PICK IN THE ROOM: a "Where?" ask has handed the tier a pick; the seq
   *  tells a late answer from a superseded ask. */
  private stationPickLive = false;
  private stationPickSeq = 0;

  constructor(parent: HTMLElement) {
    this.side = localStorage.getItem(SIDE_KEY) === 'left' ? 'left' : 'right';

    this.root = document.createElement('div');
    this.root.className = 'dialogue-panel folio';
    this.root.style.display = 'none';
    this.root.innerHTML = `
      <span class="folio-corner folio-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>
      <span class="folio-corner folio-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>
      <div class="dlg-header">
        <span class="dlg-actions">
          <button class="dlg-btn dlg-inspect" type="button">Character</button>
          <button class="dlg-btn dlg-leave" type="button">Take Leave</button>
          <button class="dlg-btn dlg-side" type="button"
                  title="Dock to the other side" aria-label="Dock to the other side">⇄</button>
          <button class="dlg-btn dlg-min" type="button"
                  title="Set the talk aside (it carries on)" aria-label="Set the talk aside">—</button>
        </span>
        <div class="dlg-kicker">Parley</div>
        <div class="dlg-divider" aria-hidden="true"><span class="dlg-rule"></span><span class="dlg-divider-glyph"></span><span class="dlg-rule"></span></div>
        <div class="dlg-sub"><span class="dlg-title"></span><span class="dlg-where"></span></div>
      </div>
      <div class="dlg-log" aria-live="polite"></div>
      <div class="dlg-floor" style="display:none"></div>
      <div class="dlg-council" style="display:none"></div>
      <div class="dlg-court" style="display:none"></div>
      <div class="dlg-swearing" style="display:none"></div>
      <div class="dlg-state" style="display:none"></div>
      <div class="dlg-offer" style="display:none"></div>
      <div class="dlg-offer rose dlg-fade-banner" style="display:none"></div>
      <div class="dlg-chips" style="display:none"></div>
      <div class="dlg-intent" style="display:none"></div>
      <div class="dlg-tabs" role="tablist" aria-label="Deeds"></div>
      <div class="dlg-drawer" style="display:none"></div>
      <div class="dlg-compose-area">
        <div class="dlg-grip" title="Drag to make the pen taller or shorter" aria-hidden="true"></div>
        <div class="dlg-tokens" style="display:none"></div>
        <div class="dlg-confirm" role="group" aria-live="polite" style="display:none"></div>
        <div class="dlg-inputrow">
          <label class="dlg-sr" for="dlg-pen">What you say</label>
          <textarea id="dlg-pen" class="dlg-input" rows="3" maxlength="1000"
                    placeholder="Speak…" autocomplete="off" spellcheck="true"></textarea>
          <button class="dlg-send" type="button" aria-label="Send" title="Send (Enter)"><span class="dlg-send-ico">${iconSvg('send')}</span><span class="dlg-send-wait" aria-hidden="true">${iconSvg('wait')}</span><span class="dlg-send-gate"></span><span class="dlg-send-council"></span></button>
        </div>
      </div>`;
    parent.appendChild(this.root);

    // The minimized talk: a dock-edge chip naming the company, counting
    // the lines that landed while it was set aside.
    this.chip = document.createElement('button');
    this.chip.className = 'parley-chip';
    this.chip.style.display = 'none';
    this.chip.innerHTML =
      `<span class="pc-icon">🗨</span><span class="pc-name"></span>` +
      `<span class="pc-badge" style="display:none"></span>`;
    this.chip.title = 'Return to the conversation';
    this.chip.addEventListener('click', () => this.restore());
    parent.appendChild(this.chip);
    this.chipName = this.chip.querySelector('.pc-name') as HTMLElement;
    this.chipBadge = this.chip.querySelector('.pc-badge') as HTMLElement;

    this.rail = new ParleyRail(parent, {
      onInspect: (cid) => this.callbacks?.onInspect(cid),
      onMenu: (cid, name, x, y, state) =>
        this.callbacks?.onRailMenu?.(cid, name, x, y, state),
      onUnfollow: (cid, name) => this.callbacks?.onUnfollow?.(cid, name),
      onCount: (n) => {
        this.railMembers = n;
        this.rail.setVisible(this.state === 'open' && n > 0);
        this.fitMattersRail(); // a soul joined or left: the page steps past the rail as it now stands
        this.chamber?.stepPast(this.rail.root.offsetWidth); // ...and the folded chamber's strip
      },
      // The title of a one-on-one follows the card: a presence refresh that
      // puts the room in (or out of) the dark renames both at once.
      onRendered: () => this.refreshTitle(),
      // Clicking a cast card at a table of two or more sets the To chip.
      onAddress: (cid) => this.setAddressee(cid),
      onSelf: (s) => this.setSelfState(s),
    });

    this.log = this.root.querySelector('.dlg-log') as HTMLElement;
    // THE LOG STAYS PINNED (bug 20261120-222035): every append scrolls the
    // log to its foot at once, but a strip BELOW the log (council step card,
    // floor, offer, drawer) often grows a moment later and shrinks the log's
    // box - leaving the newest line clipped under the fold. While the reader
    // sits at the foot, any change in the log's box keeps it at the foot; a
    // reader who scrolled up to reread is left where they are.
    this.log.addEventListener('scroll', () => {
      this.logPinned =
        this.log.scrollTop + this.log.clientHeight >= this.log.scrollHeight - 8;
    }, { passive: true });
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => {
        if (this.logPinned) this.log.scrollTop = this.log.scrollHeight;
      }).observe(this.log);
    }
    this.title = this.root.querySelector('.dlg-title') as HTMLElement;
    this.kicker = this.root.querySelector('.dlg-kicker') as HTMLElement;
    this.where = this.root.querySelector('.dlg-where') as HTMLElement;
    this.dividerGlyph = this.root.querySelector('.dlg-divider-glyph') as HTMLElement;
    this.dividerGlyph.innerHTML = iconSvg('lozenge');
    this.input = this.root.querySelector('.dlg-input') as HTMLTextAreaElement;
    this.sendBtn = this.root.querySelector('.dlg-send') as HTMLButtonElement;
    this.chips = this.root.querySelector('.dlg-chips') as HTMLElement;
    this.council = this.root.querySelector('.dlg-council') as HTMLElement;
    this.court = this.root.querySelector('.dlg-court') as HTMLElement;
    this.swearing = this.root.querySelector('.dlg-swearing') as HTMLElement;
    this.floor = this.root.querySelector('.dlg-floor') as HTMLElement;
    this.intentRow = this.root.querySelector('.dlg-intent') as HTMLElement;
    this.tokensRow = this.root.querySelector('.dlg-tokens') as HTMLElement;
    this.confirmBar = this.root.querySelector('.dlg-confirm') as HTMLElement;
    this.stateStrip = this.root.querySelector('.dlg-state') as HTMLElement;
    this.offerBanner = this.root.querySelector('.dlg-offer') as HTMLElement;
    this.fadeBanner = this.root.querySelector('.dlg-fade-banner') as HTMLElement;
    this.tabs = this.root.querySelector('.dlg-tabs') as HTMLElement;
    this.drawer = this.root.querySelector('.dlg-drawer') as HTMLElement;
    this.minBtn = this.root.querySelector('.dlg-min') as HTMLButtonElement;
    this.leaveBtn = this.root.querySelector('.dlg-leave') as HTMLButtonElement;
    this.sideBtn = this.root.querySelector('.dlg-side') as HTMLButtonElement;

    // THE TAB ROW: icon-only, labelled for the ear and the tooltip. The
    // Voice tab is the old 🤫 toggle (it keeps its class, so its specs and
    // its latch keep working) and opens no drawer.
    // Action surfaces (2026-10-04): the Do tab is BODY… — it opens the
    // tier's body wheel (the old drawer only when the tier has none) — and
    // MATTERS holds the drama verbs as chips.
    // Wheel poses (2026-10-07): the Action… tab opens the partner's person
    // wheel (or a ring of members first).
    const TABS: [FolioTab | 'action' | 'voice', string, string][] = [
      ['action', 'embrace', 'Action…'],
      ['do', 'hand', 'Body…'],
      ['emote', 'face', 'Emote'],
      ['offer', 'heart', 'Offer'],
      ['attempt', 'die', 'Attempt'],
      ['command', 'sceptre', 'Command'],
      // 'Matters' (deeds book P4): the tab opens the docked Matters page, the
      // talk's asks on it (crime-flow G: no drawer), so it is named for what it opens.
      // It was 'Asks' (matters epic A5). The key stays 'matters'.
      ['matters', 'scroll', 'Matters'],
      ['voice', 'voice', 'Voice: normal'],
    ];
    // Compact toggle that folds non-council deed tabs (Action, Body, Offer,
    // Attempt, Command) during formal council so players stay focused on the
    // sitting while still letting them expand all deeds on click.
    this.actionsToggleBtn = document.createElement('button');
    this.actionsToggleBtn.type = 'button';
    this.actionsToggleBtn.className = 'dlg-tab dlg-tab-actions-toggle';
    this.actionsToggleBtn.textContent = 'Actions ▸';
    this.actionsToggleBtn.title = 'Show or hide Body, Offer, Attempt, and Command deeds';
    this.actionsToggleBtn.setAttribute('aria-expanded', 'false');
    this.actionsToggleBtn.addEventListener('click', () => {
      this.setCouncilActionsExpanded(!this.councilActionsExpanded);
    });
    this.tabs.appendChild(this.actionsToggleBtn);

    let whisperBtn: HTMLButtonElement | null = null;
    for (const [key, icon, label] of TABS) {
      const b = iconButton(
        key === 'voice' ? 'dlg-tab dlg-whisper-toggle' : `dlg-tab dlg-tab-${key}`,
        icon, label, true);
      if (key !== 'voice' && COUNCIL_FOLDED_TABS.has(key)) {
        b.classList.add('dlg-tab-council-fold');
      }
      b.setAttribute('role', 'tab');
      // The label shows at once from data-label (CSS); a native title too
      // would draw a second, late tooltip over the chips row.
      b.removeAttribute('title');
      b.dataset.tab = key;
      // The tooltip label, drawn by CSS from data-label: the native title
      // is slow to appear and the design wants the word at once.
      b.dataset.label = label;
      if (key === 'voice') {
        whisperBtn = b;
      } else {
        this.tabBtns.set(key, b);
        b.setAttribute('aria-expanded', 'false');
        if (key === 'action') {
          b.addEventListener('click', () => {
            const wheel = this.folio.openActionWheel;
            if (!wheel) {
              this.toggleTab('offer');
              return;
            }
            this.toggleTab(null);
            this.mattersWin?.closeDocked(); // a wheel is another tab: the page folds with the drawer
            wheel.call(this.folio, b);
          });
        } else if (key === 'do') {
          b.addEventListener('click', () => {
            const wheel = this.folio.openBodyWheel;
            if (!wheel) {
              this.toggleTab('do');
              return;
            }
            this.toggleTab(null);
            this.mattersWin?.closeDocked();
            wheel.call(this.folio, b);
          });
        } else if (key === 'matters') {
          // THE BOOK BRINGS UP THE PAGE (cases C5e-1, user 11-22: "That book
          // button simply brings up the page"; 11-23: "Window always, deeds
          // in it"): in a talk the whole Matters window ALWAYS docks beside
          // the parley - even with no matter and no case (the deeds he knows,
          // his claims, or one calm line). ONE CLICK EITHER WAY (C5e-1
          // review): the page up, the book folds it; the page down (its ✕,
          // Escape, a pick, "Fold the page", a minimise, another tab), the
          // book brings it back - never a second click to undo a stale fold.
          // ONE PAGE, NO DRAWER (crime-flow G, the user 12-01: the drawer "still is a thing ...
          // it was meant to bring up the new complete page"): the book opens the docked page
          // alone; the talk's asks are ON it ("With <name>"). Refused at a road's gate.
          b.addEventListener('click', () => {
            if (this.gateway) return;
            if (this.mattersWin?.isDocked()) {
              this.mattersWin.closeDocked();
              return;
            }
            this.openAsksPage();
          });
        } else {
          b.addEventListener('click', () => this.toggleTab(key));
        }
      }
      if (key === 'matters') {
        // Matters is context-gated: hidden until a turn carries drama verbs.
        b.style.display = 'none';
      }
      this.tabs.appendChild(b);
    }
    this.whisperBtn = whisperBtn as unknown as HTMLButtonElement;

    // ORDERS ON THE PERSON (crime-flow G, personOrders.ts): the dossier and the wheel ask the
    // talk whether its soul is in it, and in a talk arm its own chips (arrest, a key asked
    // back, the justice) rather than act around it.
    talkOrders.live = {
      inTalkWith: (cid) => this.inParley && !this.gateway && this.memberList.some((m) => m.cid === cid),
      arrestable: (cid) => this.arrestables().find((a) => a.cid === cid)
        ?? null,
      armToken: (t) => this.armToken(t),
      armJustice: (cid, dismiss) => {
        const want = dismiss ? 'dismiss_justice' : 'appoint_justice';
        const v = this.dramaNpc?.id === cid ? this.dramaVerbs.find((x) => x.verb === want) : undefined;
        if (!v || this.gateway) return false;
        this.armIntent({ verb: v.verb, label: v.label, event_id: v.event_id, npc_id: cid });
        return true;
      },
      say: (line) => this.addNarration(line),
    };

    this.z = zFloat(this.root, this.chip, this.rail.root);
    this.applySide();

    // The seal asks the confirm (when the line reads like an order or an
    // offer and no chip says so); a second click on the seal while the bar
    // is up only puts focus on its "Arm it and send" — a double-click must
    // never arm a deed the player did not choose.
    this.sendBtn.addEventListener('click', () => {
      // At the gate the seal is the way in, not a Send (2026-11-15).
      const g = this.gateway;
      if (g) {
        if (!this.sendBtn.disabled) g.onPick();
        return;
      }
      this.requestSend(false);
    });
    this.input.addEventListener('keydown', (e) => {
      // Enter sends; Shift+Enter is a new line in the pen. With the confirm
      // bar up, Enter is its "Arm it and send" (a held, auto-repeating Enter
      // is not an answer).
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (!e.repeat || !this.confirmHit) this.requestSend(true);
      }
      // THE ESCAPE ORDER in the pen, top layer first:
      //   1. the confirm bar is up  -> "Just words" (the line goes as typed);
      //   2. an armed intent        -> lowered, nothing more;
      //   3. a drawer or To menu    -> folded (this also cancels an
      //      "Arm it and send" flow waiting on whom/where/how long: the
      //      draft stays in the pen, unsent);
      //   4. otherwise              -> MenuManager's pause.
      // (1) and (2) may meet now (R4 lifted: the bar asks about an OFFER
      // over an armed matter): the bar, the top layer, answers first.
      if (e.key === 'Escape' && this.confirmHit) {
        e.preventDefault();
        e.stopPropagation();
        this.confirmJustWords();
        return;
      }
      // Escape lowers an ARMED INTENT and nothing more. It used to leave the
      // conversation outright from here — one keystroke, from a field that
      // holds focus after every turn, ending the talk and settling its
      // Reckoning with no confirmation. Leaving is Backspace or "Take Leave";
      // Escape now falls through to the pause menu like everywhere else.
      if (e.key === 'Escape' && this.armedIntent) {
        this.disarmIntent();
        e.stopPropagation();
        return;
      }
      // Escape also cancels an armed council action chip without leaving the box.
      if (e.key === 'Escape') {
        const councilIdx = this.armedTokens.findIndex((x) => isCouncilToken(x));
        if (councilIdx >= 0) {
          this.disarmToken(councilIdx);
          e.stopPropagation();
          return;
        }
      }
      // An open drawer or To menu folds first — the talk stays up.
      if (e.key === 'Escape' && (this.activeTab || this.toMenu)) {
        this.closeToMenu();
        this.toggleTab(null);
        e.stopPropagation();
        return;
      }
      if (e.key === 'Escape') return; // let MenuManager's capture handler pause
      // Printable keystrokes signal the player is composing a reply (cancels
      // any pending debounced /api/parley/who_next look-ahead bid).
      if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.length === 1) {
        this.callbacks?.onComposeActivity?.();
      }
      e.stopPropagation(); // typing must not pan the camera
    });
    // THE NUDGE and the auto-addressee both read the draft as it is typed.
    // A changed draft also withdraws the confirm's question: it was about
    // the line as it stood.
    this.input.addEventListener('input', () => {
      if (this.input.value.trim().length > 0) {
        this.callbacks?.onComposeActivity?.();
      }
      if (this.confirmHit) this.hideConfirm();
      this.refreshNudge();
    });
    // The confirm bar's own keys: Enter is "Arm it and send" (except on
    // "Just words", which Enter clicks natively), Escape is "Just words".
    // No key leaks to the world beneath (the tiers bind keys on window).
    this.confirmBar.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        this.confirmJustWords();
        return;
      }
      if (e.key === 'Enter') {
        const onWords = !!(e.target as HTMLElement)?.closest?.('.dlg-confirm-words');
        if (e.repeat) e.preventDefault();
        else if (!onWords) {
          e.preventDefault();
          this.confirmArm();
        }
      }
      e.stopPropagation();
    });
    // The drawer folds on Escape when focus sits on one of its tiles (the
    // confirm's flow puts it there) — and cancels that flow with it.
    this.drawer.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && this.activeTab) {
        e.preventDefault();
        e.stopPropagation();
        this.toggleTab(null);
        this.input.focus();
      }
    });
    this.whisperBtn.addEventListener('click', () => {
      this.setWhisper(!this.whisperOn);
      this.input.focus();
    });
    this.minBtn.addEventListener('click', () => this.minimize());
    // Escape restores a minimized talk from ANYWHERE — after clicking the
    // — button the keyboard focus sits on DOM, not the canvas, so the
    // tiers' scene-level handlers never hear the key. Capture phase, but
    // deferring to any layer above (menus, the dossier veil, popups):
    // Escape peels the topmost layer, and the chip is the bottom one.
    // VAMPIRES (R8): what the tile predicates read. Narrow local casts —
    // the room payload's player `is_vampire` and an npc's `known_vampire`
    // are optional fields a mortal's payload never carries.
    window.addEventListener('sovereign:presence', ((e: CustomEvent<{
      npcs?: { id?: string; known_vampire?: boolean; serves_you?: boolean;
               page_state?: string | null; role?: string; stall_id?: string | null;
               carrying_infant_name?: string | null }[];
      player?: { is_vampire?: boolean; bite_barred_hours?: number;
                 walking_partners?: string[] | null; carrying_infant_name?: string | null } | null;
      /** The house's board when he stands in an inn or tavern (the Living
       *  Inn); absent or null anywhere else (the settlement tier sends none). */
      venue_menu?: VenueMenuRow[] | null;
      /** The shop he stands in: the interior's, or the street's open-air market while he stands
       *  at its ring (MKT-b: SettlementTier's /life `shop`); null anywhere else. */
      shop?: { keeper?: { id?: string } | null; shut?: string | null; kind?: string } | null;
      room_id?: string | null;
    }>) => {
      const d = e.detail ?? {};
      if (d.room_id !== undefined && (d.room_id ?? null) !== this.presenceRoomId) { this.presenceRoomId = d.room_id ?? null; this.confessHoly = null; if (this.state !== 'closed' && this.chipMenu) this.renderFaithChips(); }
      this.venueMenu = Array.isArray(d.venue_menu) ? d.venue_menu : null;
      if (d.player === null) this.roomDrinkSource = false;
      const openKeeper = (s: { keeperId: string | null; shut: string | null } | null): string | null =>
        (s && !s.shut ? s.keeperId : null);
      const wasOpen = openKeeper(this.shopHere);
      const wasStallKeepers = this.stallKeeperIds;
      this.shopHere = d.shop ? { keeperId: d.shop.keeper?.id ?? null, shut: d.shop.shut ?? null,
                                 barber: d.shop.kind === 'barber' } : null;
      this.stallKeeperIds = new Set(
        d.shop && !d.shop.shut
          ? (d.npcs ?? []).filter((n) => !!n.stall_id && !!n.id).map((n) => n.id as string)
          : [],
      );
      // (MKT gate C3) WALKED AWAY MID-HAGGLE: the keeper is no longer an open shop where he stands (he left the
      // market's ring, the counter shut, the keeper went) - an armed haggle is set down (it would roll the dice
      // for a price no counter here keeps), and the open drawer or page drawn again (its haggle tile, its wares).
      const nowOpen = openKeeper(this.shopHere);
      const keepersChanged = nowOpen !== wasOpen
        || wasStallKeepers.size !== this.stallKeeperIds.size
        || [...this.stallKeeperIds].some((c) => !wasStallKeepers.has(c));
      const shopRedraw = keepersChanged && this.state !== 'closed';
      if (shopRedraw) {
        const stale = this.armedTokens.filter((t) => t.verb === 'attempt' && t.ctype === 'haggle'
          && t.target_cid !== nowOpen && !(t.target_cid && this.stallKeeperIds.has(t.target_cid)));
        if (stale.length) {
          this.armedTokens = this.armedTokens.filter((t) => !stale.includes(t));
          if (this.armedTokens.length === 0 && !this.armedIntent) {
            this.input.placeholder = this.whisperOn ? 'Whisper…' : 'Speak…';
          }
          this.refreshNudge();
          this.showChipNote('Your haggle is set down — no counter stands open to you here now.');
        }
      }
      // The lord's own page, at hand or not (the Command tab's page orders).
      const page = (d.npcs ?? []).find((n) => n.serves_you === true && !!n.id);
      this.pageCid = page?.id ?? null;
      if (page?.id) this.pageKnownId = page.id;
      if (page) this.pageState = page.page_state ?? null;
      if (page) this.pageWord = /handmaid/i.test(page.role ?? '') ? 'handmaid' : 'page';
      if (d.player === null) {
        this.vampFromRoom = false;
        this.biteBarredHours = 0;
        this.carriedBabeName = null;
      } else if (d.player) {
        if (typeof d.player.is_vampire === 'boolean') this.vampFromRoom = d.player.is_vampire;
        this.carriedBabeName = d.player.carrying_infant_name ?? null;
        this.biteBarredHours = Math.max(0, d.player.bite_barred_hours ?? 0);
      }
      this.memberCarrying.clear();
      for (const n of d.npcs ?? []) {
        if (n.id && n.carrying_infant_name) this.memberCarrying.set(n.id, n.carrying_infant_name);
      }
      if (this.mode === 'parley' && this.state !== 'closed') this.renderState();
      this.walkingPartners = d.player?.walking_partners ?? [];
      this.knownVampireIds = new Set((d.npcs ?? [])
        .filter((n) => n.known_vampire === true && !!n.id).map((n) => n.id as string));
      // (MKT gate C3) ...drawn again once the rest of this presence is read (the page, the vampire tiles)
      if (shopRedraw && (this.activeTab || this.asksUp())) this.renderDrawer();
    }) as EventListener);
    // Realm Statecraft 3.4: a match or an alliance put face to face from the
    // Statecraft group comes back as NARRATION — the house's answer, fixed
    // text; never a line in the other soul's mouth.
    window.addEventListener('sovereign:talk-narration', ((e: CustomEvent<{ lines?: string[] }>) => {
      if (this.state === 'closed') return;
      for (const l of e.detail?.lines ?? []) if (l) this.addNarration(l);
      // The group itself is asked again with the next turn (an alliance now
      // sealed drops its chip there).
    }) as EventListener);
    window.addEventListener('sovereign:drink-source', ((e: CustomEvent<{ hasSource?: boolean }>) => {
      const next = !!e.detail?.hasSource;
      if (next !== this.roomDrinkSource) { this.roomDrinkSource = next; if (this.state !== 'closed' && this.activeTab === 'offer') this.renderDrawer(); }
    }) as EventListener);
    window.addEventListener('sovereign:inventory', () => { if (this.state !== 'closed') this.refreshCarriedBottle(); });
    window.addEventListener('sovereign:needs', ((e: CustomEvent<{ thirst?: number | null }>) => {
      const t = e.detail?.thirst;
      this.vampFromThirst = typeof t === 'number';
    }) as EventListener);
    window.addEventListener(
      'keydown',
      (e) => {
        if (e.key !== 'Escape' || this.state !== 'min') return;
        if (document.body.classList.contains('menu-open') || document.body.classList.contains('map-overlay-open')) return;
        const layerOpen = ['.char-card-veil', '.note-pop', '.ctx-menu', '.radial-menu'].some(
          (sel) => {
            const el = document.querySelector<HTMLElement>(sel);
            return !!el && el.style.display !== 'none';
          },
        );
        if (layerOpen) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        this.restore();
      },
      { capture: true },
    );
    this.sideBtn.addEventListener('click', () => {
      this.side = this.side === 'right' ? 'left' : 'right';
      try {
        localStorage.setItem(SIDE_KEY, this.side);
      } catch {
        /* storage denied — the in-memory side still applies */
      }
      this.applySide();
    });
    (this.root.querySelector('.dlg-leave') as HTMLButtonElement).addEventListener('click', () => {
      if (this.leaveTheHall()) return; // an onlooker at his Justice's moot: one way out
      this.callbacks?.onLeave();
    });
    (this.root.querySelector('.dlg-inspect') as HTMLButtonElement).addEventListener('click', () => {
      if (this.currentNpc) this.callbacks?.onInspect(this.currentNpc.id);
    });

    // THE PEN IS RESIZABLE. A grip above the chips row: drag up for a taller
    // pen, down for a shorter one. The height is this viewer's own and is
    // remembered (storage may be denied: the default then simply applies).
    this.initPenHeight();

    // A click anywhere else folds the To menu.
    document.addEventListener('pointerdown', (e) => {
      if (this.toMenu && !this.toMenu.contains(e.target as Node)
          && !(e.target as HTMLElement)?.closest?.('.dlg-to')) {
        this.closeToMenu();
      }
    }, true);
  }

  /** Wire the backend (portrait URLs for the rail; the wardrobe). */
  connect(api: BackendAPI): void {
    this.api = api;
    this.rail.connect(api);
    void api.getIntimacyMode().catch(() => {});
  }

  /** Intimate scenes setting: fade to black (default, true) vs play it out (false). */
  private isFadeMode(): boolean {
    return isIntimateFade(this.api);
  }

  /** The docked side, painted onto every piece + the body mirror class. */
  private applySide(): void {
    const left = this.side === 'left';
    this.root.classList.toggle('dock-left', left);
    this.chip.classList.toggle('dock-left', left);
    this.rail.setSide(left);
    this.mattersWin?.setSide(left); // the Matters window docks on the parley's far side
    this.chamber?.setSide(left);    // ...and so does the council chamber (cases C5f)
    this.syncBodyClass();
    this.hearing?.setSide(left);    // ...and the moot hearing (cases C5i)
  }

  /** While a parley is up, the body carries the dock side so the event
   *  feed (which lives top-right) can yield the edge. */
  private syncBodyClass(): void {
    document.body.classList.toggle(
      'parley-dock-right',
      this.state !== 'closed' && this.side === 'right',
    );
    document.body.classList.toggle(
      'parley-dock-left',
      this.state !== 'closed' && this.side === 'left',
    );
  }

  open(npc: { id: string; name: string }, callbacks: DialogueCallbacks): void {
    this._ended = false;
    this.root.classList.remove('dlg-ended');
    this.setGateway(null); // a new talk is on no road's gate
    this.matterList = [];
    this.mattersWasUp = false;
    this.mattersWin?.closeDocked(); // ...and their page: the last talk's matters are not this one's
    // WALKING UP TO TALK FOLDS THE DOCKET (AFK-1129): a free Before You book left
    // up over everything would stand over the talk he has just begun. Only here -
    // closeDocked() leaves the free view alone on a tab switch, deliberately.
    if (this.mattersWin?.isFree()) this.mattersWin.close();
    window.addEventListener('sovereign:matters-changed', this.onMattersChanged);
    this.chamber?.rise();     // ...nor its chamber (C5f review): a sitting's state comes back by its own feed
    this.clearTaggedChips(DOOR_MATTER_CHIPS);
    this.input.disabled = false;
    this.sendBtn.disabled = false;
    this.currentNpc = npc;
    this.callbacks = callbacks;
    this.mode = 'parley';
    this.root.classList.remove('folio-choice');
    this.kicker.textContent = 'Parley';
    this.title.textContent = npc.name;
    this.addressPicked = null;
    this.lastSpeakerCid = npc.id;
    this.setRoster(null); // a new conversation names one soul until told otherwise
    this.log.replaceChildren();
    this.lastPlayerLineEl = null;
    (this.root.querySelector('.dlg-compose-area') as HTMLElement).style.display = '';
    (this.root.querySelector('.dlg-inspect') as HTMLElement).style.display = '';
    this.tabs.style.display = '';
    this.whisperBtn.style.display = '';
    this.minBtn.style.display = '';
    this.setOffer(null);
    this.setFadeChoice(null);
    this.setCouncilActionsExpanded(false);
    this.toggleTab(null);
    this.state = 'open';
    // The strip and the sub-title read the state: drawn once it is open.
    this.renderState();
    this.renderWhere();
    this.unread = 0;
    this.root.style.display = '';
    this.chip.style.display = 'none';
    this.rail.setMembers([{ cid: npc.id, name: npc.name }]);
    this.rail.setVisible(true);
    this.syncBodyClass();
    this.z.raise();
    this.setWhisper(false); // a new conversation opens at a normal voice
    this.disarmIntent();    // no armed matter follows into a new talk
    this.hideConfirm();     // nor a question about the last one's line
    this.setDramaVerbs([], null); // no drama verbs yet; Matters tab hidden
    // A NEW BOX IS NEVER BORN BUSY. parley.ts disables the input for the
    // length of a turn and re-enables it only if its own epoch survived;
    // a parley opened over a still-streaming turn (a walk-and-talk
    // re-open, a hail while a reply was in flight) left the old epoch's
    // `disabled` on this shared input, and nothing ever cleared it — the
    // Speak box stayed dead through every close and re-open until the
    // page itself was reloaded (MonPoke, 2026-09-05).
    this.setBusy(false);
    emitTutorialAction('parley_open', { npcId: npc.id });
  }

  close(): void {
    const wasParley = this.state !== 'closed' && this.mode === 'parley';
    this.closes++;
    this._ended = false;
    this.switchLocked = false;
    this.root.classList.remove('dlg-ended');
    this.setGateway(null);
    this.input.disabled = false;
    this.sendBtn.disabled = false;
    this.hideConfirm();
    // A wardrobe opened over this talk has nothing left to arm a chip in.
    closeParleyWardrobe();
    this.wardrobeLast = null;
    this.state = 'closed';
    this.setBusy(false); // whatever turn was running, its lock dies with the box
    this.root.style.display = 'none';
    this.chip.style.display = 'none';
    this.currentNpc = null;
    this.callbacks = null;
    this.disarmIntent();
    this.armedTokens = [];
    this.chipNote = null;
    this.setDramaVerbs([], null);
    this.addressPicked = null;
    this.lastSpeakerCid = null;
    this.nudges = [];
    this.closeToMenu();
    this.setCouncilActionsExpanded(false);
    this.toggleTab(null);
    this.setOffer(null);
    this.setFadeChoice(null);
    this.renderTokens();
    this.accuseDeeds = [];   // an accusation is for the talk it was offered in
    this.tellDeeds = [];     // and so is a telling (2026-10-19)
    this.confrontDeeds = []; // and a putting-to (C3)
    this.clearTaggedChips(NEWS_CHIPS);
    this.clearTaggedChips(RITE_CHIPS);
    this.clearTaggedChips(WITCH_CHIPS);
    this.clearTaggedChips(PILGRIM_CHIPS);
    this.clearTaggedChips(FAITH_CHIPS);
    this.clearTaggedChips(GATHERING_CHIPS);
    this.closeSinPicker(); this.confessHoly = null; this.confessHolySeq++;
    this.leverage = null;    // C7: what he holds here, and what is asked of him, is this talk's
    this.clearTaggedChips(DEMAND_CHIPS);
    this.matterList = [];    // so are the talk's matters (matters epic P5)
    this.knownCases = [];    // and the matters he may ask about (cases C5b): never a stale list
    this.askDeeds = [];      // ...nor the crimes not yet a case (crime-flow C3)
    this.knownCasesSeq++;    // in the next talk before its own read lands
    this.matterTopicSeq++;   // ...nor a topic list read for a matter of the closed talk (C5c review)
    this.clearTaggedChips(DOOR_MATTER_CHIPS);
    // ...and their window: an arm picked in it is dropped with the talk, unsent
    // (armedTokens cleared above).
    this.mattersWasUp = false;
    this.mattersWin?.closeDocked();
    window.removeEventListener('sovereign:matters-changed', this.onMattersChanged);
    this.setChips([]);
    this.nextSpeaker = null; // a look-ahead must not leak into the next talk
    this.nextPending = false;
    this.setCourt(null);     // no hearing survives the box closing either
    this.setSwearing(null);  // nor a swearing (it resumes from the server)
    this.setRiteStrip(null);
    this.setCouncil(null);   // no sitting survives the box closing
    this.setFloor(null, null); // nor does a contested floor
    this.setRoster([]);
    if (wasParley) emitTutorialAction('parley_leave');
    this.memberList = [];
    this.minorIds = new Set();
    this.loverIds = new Set();
    this.rail.setMembers([]);
    this.rail.setVisible(false);
    this.unread = 0;
    this.lastPlayerLineEl = null;
    this.syncBodyClass();
    // Told LAST, whoever closed the box: parley.ts's own teardown, a tier
    // swap, an entry event that re-opens it. The parting summary rides this.
    try {
      this.onClosed?.();
    } catch (err) {
      console.error('[dialogue] onClosed hook failed:', err);
    }
  }

  /** Set the talk aside — the parley (and its pumps) carry on underneath. */
  minimize(): void {
    if (this.state !== 'open') return;
    this.hideConfirm(); // the draft waits in the pen; Send asks again
    // A pick-in-the-room must not outlive the box on screen: a furnishing
    // clicked on the walk is a walk, not an answer.
    this.endStationPick();
    this.state = 'min';
    // The Matters window docks beside the box (cases C5e-1): it goes with it.
    this.mattersWasUp = !!this.mattersWin?.isDocked();
    this.mattersWin?.closeDocked();
    this.setHearingAside(true); // the moot hearing folds with it (cases C5i)
    this.root.style.display = 'none';
    this.rail.setVisible(false);
    // ...and the council chamber folds to its strip (cases C5f); it comes
    // back with the talk if it was up.
    this.chamber?.parleyAway(true);
    this.chipName.textContent = this.title.textContent || 'In parley';
    this.unread = 0;
    this.renderBadge();
    this.chip.style.display = '';
  }

  /** Bring the set-aside talk back. */
  restore(): void {
    if (this.state !== 'min') return;
    this.state = 'open';
    this.chip.style.display = 'none';
    this.root.style.display = '';
    this.rail.setVisible(this.railMembers > 0);
    this.chamber?.parleyAway(false, this.rail.root.offsetWidth); // up again if it was; its strip past the rail
    this.unread = 0;
    this.renderBadge();
    this.z.raise();
    this.setHearingAside(false); // ...and comes back with it if it was up (C5i)
    if (this.mattersWasUp) this.openMattersWindow(); // ...and so does the Matters window
    this.mattersWasUp = false;
    this.input.focus();
  }

  private renderBadge(): void {
    this.chipBadge.style.display = this.unread > 0 ? '' : 'none';
    this.chipBadge.textContent = String(this.unread);
  }

  private noteUnread(): void {
    if (this.state !== 'min') return;
    this.unread += 1;
    this.renderBadge();
  }

  /**
   * The named participants of this conversation (soul epic M2). A snapshot
   * replaced wholesale each turn from the server's roster payload — never
   * folded from events, so it cannot drift. Names arrive server-masked;
   * clicking a name opens their dossier. The header chip row is hidden for
   * one-on-ones (the title already names the only other soul); the rail
   * keeps a card even then — the portrait IS the point.
   *
   * `null` means "no snapshot yet" (a conversation just opened): the one
   * named soul carries the rail until the server speaks. An EMPTY ARRAY is
   * a real snapshot — a soul who drifted out takes their card with them.
   *
   * THE HEADER CHIP ROW IS GONE. It predates the mini-dossier rail and was
   * the only way to see who was in the room; the rail now carries every
   * participant down the side of the column WITH THEIR PORTRAIT, which is
   * strictly more of the same information. Two lists of the same names, one
   * of them faceless, is one list too many: "seeing as we have the parley
   * participants in the mini dossiers on the left of the parley window now,
   * we don't need the participants as buttons on the top anymore."
   *
   * The rail keeps the click-to-inspect the chips carried.
   */
  private chipMenuInFlight = false;

  /** Read the chip lists afresh (who could be invited, what is owed), then redraw an open drawer. */
  private refreshChipMenu(): void {
    const api = this.api;
    if (!api || this.chipMenuInFlight) return;
    this.chipMenuInFlight = true;
    const mine = ++this.chipMenuSeq;
    void api.parleyChipMenu().then((m) => {
      if (mine !== this.chipMenuSeq) return;
      this.chipMenu = m;
      // C3: word a soul here carries for him rides the chips row
      this.renderNewsChips();
      // Living Towns: a parent at a baptism, in the church - he may offer to stand godfather
      this.renderRiteChips();
      // Witchcraft: structured initiation, coven invite & craft offer/commission chips
      this.renderWitchChips();
      this.renderPilgrimChips();
      this.renderFaithChips();
      this.renderGatheringChips();
      // a debt owed to someone here is a matter of the talk: the Asks tab shows for it (comb u1)
      this.syncAsksTab();
      if (this.asksUp() || this.activeTab === 'offer'
          || this.activeTab === 'command') this.renderDrawer();
    }).catch(() => { /* the chips stay as they were */ })
      .finally(() => { this.chipMenuInFlight = false; });
  }

  /** Debts the lord owes to souls in this talk (the chip menu's list), counted for the Asks tab. */
  private owedCount(): number {
    return Object.values(this.chipMenu?.debts_to ?? {}).reduce((n, ds) => n + (ds?.length ?? 0), 0)
      // a lender in the talk (Living Towns: "Ask for a loan") is a matter of the talk too
      + Object.keys(this.chipMenu?.loan_from ?? {}).length;
  }

  setRoster(members: RosterMember[] | null, opts?: { skipChipRefresh?: boolean }): void {
    // Who is in the talk changed: what can be invited and what is owed to whom with it - read afresh,
    // so "What you owe" is there without another matter open (comb u1)
    if (!opts?.skipChipRefresh) this.chipMenu = null;
    this.repayPick = null;
    // FR3 (Neon N1): a fresh 1-on-1 talk (null: the one soul it opened on) reads it too - the
    // dossier's and the wheel's Arrest ask the talk's chip menu before the first word is said
    if (!opts?.skipChipRefresh && (members !== null ? members.length > 0 : !!this.currentNpc)) {
      this.refreshChipMenu();
    }
    if (members === null) {
      this.memberList = this.currentNpc
        ? [{ cid: this.currentNpc.id, name: this.currentNpc.name }]
        : [];
      this.minorIds = new Set();
      this.loverIds = new Set();
      this.rail.setMembers(this.memberList);
      this.dropStrayCaseChips();
      this.mattersWin?.deedsChanged();
      return;
    }
    this.memberList = members;
    this.minorIds = new Set(members.filter((m) => m.minor === true).map((m) => m.cid));
    this.loverIds = new Set(members.filter((m) => m.lover === true).map((m) => m.cid));
    this.rail.setMembers(members);
    // A soul who left takes the To chip's pick with them.
    if (this.addressPicked && this.addressPicked !== 'all'
        && !members.some((m) => m.cid === this.addressPicked)) {
      this.addressPicked = null;
    }
    // ...and the case chips armed on them (C5d review).
    this.dropStrayCaseChips();
    this.renderTokens();
    // C7: a demand is answered only to the one who put it, while they are here
    if (this.leverage) this.renderDemandChips();
    // The roster can shrink AFTER the turn's floor strip was drawn (some
    // paths apply the roster last): a table that just became a one-on-one
    // takes its floor down with it.
    if (members.length <= 1) this.floor.replaceChildren();
    // The TITLE still tells you the shape of the talk — one name for a
    // one-on-one, a count for a table.
    if (members.length === 1) this.title.textContent = this.rail.nameFor(members[0]);
    else if (members.length > 1) this.title.textContent = `${members.length} in parley`;
  }

  /**
   * A ONE-ON-ONE'S TITLE IS ITS ONE CARD'S NAME (the room lighting epic).
   * The roster that names the talk arrives only with a turn, but the light
   * changes between turns — a candle struck, the lamps put out for the
   * night — and the rail card follows the room's presence refresh at once.
   * The title used to keep "A figure in the dark" (or a name) until someone
   * spoke; it reads the card's own answer now (ParleyRail.nameFor). A table
   * is titled by its count, and a choice scene by its own title: neither is
   * touched.
   */
  private refreshTitle(): void {
    if (!this.title || this.state === 'closed' || !this.currentNpc) return;
    if (this.memberList.length !== 1) return;
    this.title.textContent = this.rail.nameFor(this.memberList[0]);
  }

  /**
   * The player's OWN voice. Latched: it changes only from the 🤫 button and
   * the per-conversation reset in open() — the backend no longer overwrites
   * it with the NPC's whisper state after each turn, so a whispered walk
   * stays whispered until the player speaks up.
   */
  setWhisper(on: boolean): void {
    this.whisperOn = on;
    this.whisperBtn.classList.toggle('on', on);
    // The Voice tab wears its state: the scroll of speech, or the one low line.
    const ico = this.whisperBtn.querySelector('.fo-ico');
    if (ico) ico.innerHTML = iconSvg(on ? 'voice-whisper' : 'voice');
    this.whisperBtn.setAttribute('aria-label', on ? 'Voice: whisper' : 'Voice: normal');
    // The tab's own label (CSS tooltip) says what a click will do.
    this.whisperBtn.dataset.label = on
      ? 'Whispering — click to speak up'
      : 'Voice: normal — click to whisper';
    this.whisperBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    this.renderTokens();
    // C5: the Asks drawer says who will hear a scheme put; it follows the voice.
    // C7: so does a price put on a secret.
    if (this.asksUp() && (this.plotAsks().length || this.leverageTargets().length)) this.renderDrawer();
  }

  /** True when the player currently has non-whitespace text drafted in the pen. */
  hasDraft(): boolean {
    return (this.input?.value ?? '').trim().length > 0;
  }

  get whisper(): boolean {
    return this.whisperOn;
  }

  /**
   * Contextual action chips — the server decides WHEN a verb exists; this
   * row only renders what it was handed. Empty array hides the row.
   */
  setChips(chips: { label: string; onPick: () => void; disabled?: boolean; title?: string }[]): void {
    this.chips.replaceChildren();
    if (!chips.length) {
      this.chips.style.display = 'none';
      this.repaintTagged();
      return;
    }
    for (const c of chips) {
      const btn = document.createElement('button');
      btn.className = 'dlg-btn dlg-chip';
      btn.textContent = c.label;
      // A verb the matter has but the lord cannot take now (no council sits
      // to put it to): shown, not offered, its reason on hover.
      if (c.title) btn.title = c.title;
      if (c.disabled) {
        btn.disabled = true;
        btn.style.opacity = '0.5';
        btn.style.cursor = 'default';
      } else {
        btn.addEventListener('click', () => c.onPick());
      }
      this.chips.appendChild(btn);
    }
    this.chips.style.display = '';
    this.repaintTagged();
    this.markGateChips(); // at the gate only the way in stays live (2026-11-15)
  }

  /** Tagged groups are remembered, so a setChips elsewhere (which rewrites
   *  the row) does not drop a pending door knock until the next pulse
   *  (review 10-12). The accuse group paints itself. */
  private taggedGroups = new Map<string, TaggedChip[]>();

  private repaintTagged(): void {
    for (const [tag, cs] of this.taggedGroups) {
      if (tag !== 'accuse' && tag !== 'matters') this.renderTagged(tag, cs);
    }
  }

  /** THE MATTERS OF THIS TALK (matters epic P5; bug inbox 10-21 eve, the
   *  user's design 10-22): the docket's matters about a soul in the parley.
   *  NO STRIP — the bare "Seal it / Refuse / Not now / Leave it" chips said
   *  nothing of what the matter was or who asked it. The Asks tab (the book)
   *  wears their count and, clicked, opens the Matters window beside the
   *  parley (the docket's own cards, filtered to the talk; cases C5e-1: no
   *  "Matters" button in the drawer any more). A decision picked there ARMS
   *  a `matter` chip over the pen: it rides the next Send with the lord's
   *  words (armToken, the path Tell uses), or alone on an empty Send. Called
   *  by parley.ts after every turn. */
  setMatterChips(list: ParleyMatter[]): void {
    this.matterList = list;
    // An armed decision on a matter no longer offered (settled from the
    // docket meanwhile, or put off) is set down: it must not ride stale.
    const stale = this.armedTokens.filter(
      (t) => t.verb === 'matter' && !list.some((m) => m.id === t.matter_id));
    if (stale.length) {
      this.armedTokens = this.armedTokens.filter((t) => !stale.includes(t));
      if (this.armedTokens.length === 0 && !this.armedIntent) {
        this.input.placeholder = this.whisperOn ? 'Whisper…' : 'Speak…';
      }
      this.showChipNote('That matter no longer waits on you here — your choice on it is set down.');
    }
    this.renderDoorMatterChips();
    this.syncAsksTab();
    // FR3 (Neon N5 / Carbon C6): the page now stays up across turns, so the matters he may ask
    // about are read again with every turn and every matter changed elsewhere ("Not yet a case"
    // becomes the case, with its topics) - PLAN §10: knownCases refreshes mid-talk
    if (this.inParley && this.asksUp()) this.refreshKnownCases();
    // The page stays up with the docket emptied (11-23: the window always
    // stands in a talk): the deeds he knows, his claims, or its one calm line.
    this.mattersWin?.update(list);
  }

  /** DOOR MATTERS ON THE CHIPS ROW (bug inbox 2026-11-20 report 111741):
   *  when a page brings word of someone waiting at the door (`door:*` matter),
   *  offer its enabled choices ("Admit them", "Have them wait", "Send them
   *  away") directly on the parley bar as tagged chips that arm the `matter`
   *  token over the pen, while keeping the matter in the Matters window too. */
  private renderDoorMatterChips(): void {
    const doors = this.matterList.filter((m) => m.id.startsWith('door:'));
    if (!doors.length || this.state === 'closed') {
      this.clearTaggedChips(DOOR_MATTER_CHIPS);
      return;
    }
    const chips: TaggedChip[] = [];
    for (const m of doors) {
      const who = m.line.replace(/\s+waits at the door$/i, '').trim();
      const hint = m.full || m.line;
      for (const v of m.verbs ?? []) {
        if (!v.enabled) continue;
        chips.push({
          label: doors.length > 1 && who ? `${v.label} (${who})` : v.label,
          hint,
          onPick: (): void => this.armMatter({ matter: m, verb: v, choice: null }),
        });
      }
    }
    if (!chips.length) {
      this.clearTaggedChips(DOOR_MATTER_CHIPS);
      return;
    }
    this.pushTaggedChips(DOOR_MATTER_CHIPS, chips);
  }

  private matterList: ParleyMatter[] = [];
  // KEYS IN THE TALK (bug inbox 2026-11-15: off the pen, into the Matters drawer) are an order
  // on the PERSON since crime-flow G (personOrders.ts: the dossier's Orders, the wheel's);
  // in a talk "Ask for the key back" still arms its chip here (talkOrders.armToken).

  /** THE MATTERS WINDOW (one window, 11-24), mounted by UIOverlay: the book
   *  opens it DOCKED beside the talk on the talk's matters; every docket door
   *  opens it free over everything, and the talk's own closes never touch that. */
  private mattersWin: MattersWindow | null = null;
  private mattersWasUp = false;
  /** A MATTER SETTLED ELSEWHERE while a talk is open (Before You, a letter; review 11-24):
   *  the talk's matters are read again, and a matter chip armed on one gone is set down
   *  (setMatterChips). Listened for from open() to close(). */
  private readonly onMattersChanged = (): void => {
    const api = this.api;
    const npc = this.currentNpc;
    if (!api || !this.inParley) return;
    void api.parleyMatters().then((r) => {
      if (this.inParley && this.currentNpc === npc) this.setMatterChips(r.matters ?? []);
    }, () => undefined);
  };

  setMatters(w: MattersWindow): void {
    this.mattersWin = w;
    w.setSide(this.side === 'left');
    w.onList = (l): void => {
      if (this.state !== 'closed') this.setMatterChips(l);
    };
    w.onPick = (p): void => this.armMatter(p);
    w.onArm = (t): void => this.armCaseChip(t);
    // C5g-2a: a sworn witness asked from a case file, the souls a new
    // matter may name, and a claim brought (a new case to ask about).
    w.onSwear = (caseId, matter, mode, amount): void => this.armSwear(caseId, matter, mode, amount);
    w.namedSouls = (): Promise<{ cid: string; name: string; group: string }[]> => this.namedSouls();
    w.onBrought = (): void => this.refreshKnownCases();
    w.knownDeeds = (): KnownDeed[] => this.knownDeeds(); // "Deeds you know" (11-23)
    w.penEscape = (): boolean => this.matterEscape();
    // crime-flow G: "With <name>" - the talk's souls (as the rail names them) and its To pick
    w.talkMembers = (): { cid: string; name: string }[] => (this.inParley ? this.memberList : [])
      .map((m) => ({ cid: m.cid, name: railName(this.rail.nameFor(m)) }));
    w.onAddress = (cid): void => this.setAddressee(cid);
    w.onShut = (): void => {
      // The pen takes the keyboard back from the page - never from a tab
      // the player has just pressed (a switch of tab folds the page too).
      const a = document.activeElement as HTMLElement | null;
      if (this.state === 'open' && (!a || a === document.body || a.closest('.pmw-panel'))) {
        this.input.focus();
      }
      this.fitMattersRail(); // the rail is its own again
      this.litBook();
      // crime-flow G: a question the page's asks had open goes with it - a card click must not
      // answer a "Whom?" no longer on screen
      if (!this.activeTab) this.dropAsks();
    };
    // FR3 (Neon N10 / Carbon C12): the chips over the pen, so the page lights a deed act armed
    w.armedTalk = (): ComposedToken[] => this.armedTokens;
    // A docket door's book took the page's place over the talk: shut, the page comes back.
    w.onRedock = (): void => {
      if (this.state === 'open') this.openMattersWindow();
    };
  }

  /** THE COUNCIL CHAMBER (cases C5f), mounted by UIOverlay: setCouncil feeds
   *  it every live state and raises it as a sitting opens; while it stands
   *  up it holds the council strip and the cast rail stands down (its table
   *  is the cast). It folds with the talk set aside (parleyAway). */
  private chamber: CouncilChamberWindow | null = null;

  setChamber(w: CouncilChamberWindow): void {
    this.chamber = w;
    w.setSide(this.side === 'left');
    w.onArm = (t): void => this.armChamberChip(t);
    w.onAddress = (cid): void => this.setAddressee(cid);
    w.onGiveFloor = (cid): void => this.giveFloor(cid);
    w.onWant = (): void => this.restore(); // a talk set aside comes back with it
    w.onUp = (up): void => this.placeCouncilStrip(up);
    w.penEscape = (): boolean => this.penEscape();
    w.onCourse = (course): boolean => this.openCouncilCourse(course); // crime-flow E4
  }

  /** THE ESCAPE ORDER in the pen (the input's keydown, steps 1-3), for an
   *  Escape the chamber caught first (it is a book; its capture handler runs
   *  before the pen's): the confirm bar, an armed intent, an armed council
   *  chip, then a drawer or the To menu. True when one was lowered. */
  private penEscape(): boolean {
    if (this.state !== 'open') return false;
    if (this.confirmHit) this.confirmJustWords();
    else if (this.armedIntent) this.disarmIntent();
    else if (this.armedTokens.some((x) => isCouncilToken(x))) {
      this.disarmToken(this.armedTokens.findIndex((x) => isCouncilToken(x)));
    } else if (this.activeTab || this.toMenu) {
      this.closeToMenu();
      this.toggleTab(null);
    } else return false;
    return true;
  }

  /** THE MATTERS WINDOW's narrower Escape: lowers ONLY a transient step that
   *  is up (the confirm bar, the To menu, a drawer question); never an idle
   *  drawer, an armed chip or the intent. True when one was lowered; with
   *  nothing up the window folds. */
  private matterEscape(): boolean {
    if (this.state !== 'open') return false;
    if (this.confirmHit) this.confirmJustWords();
    else if (this.toMenu) this.closeToMenu();
    else if (this.drawerAsk || this.drawerText || this.undressAsk || this.drawerNote || this.goBetween
      || this.askWayOpen || this.pendingPersonPick) {
      this.undressAsk = null;
      this.dropAsks();
      this.renderDrawer();
    } else return false;
    return true;
  }

  /** FR3 (Carbon C8): every pick the page's asks hold - a question, its "Whom?", a read still out
   *  (`drawerNote` is the token the async asks check on landing: cleared, they stand down), the
   *  go-between and the way - dropped, so nothing answers a step no longer on screen. */
  private dropAsks(): void {
    this.drawerAsk = null;
    this.askQuery = '';
    this.askSort = 'group';
    this.drawerText = null;
    this.drawerNote = null;
    this.goBetween = null;
    this.askWayOpen = false;
    this.pendingPersonPick = null;
    this.endStationPick();
  }

  /** The strip goes where the sitting is shown: into the chamber while it
   *  stands up (the same buttons, the same arming), back above the pen when
   *  it folds or the sitting rises. ONE WINDOW IN THE DOCK (C5f review): the
   *  chamber standing up shuts the Matters window, which shares its place. */
  private placeCouncilStrip(up: boolean): void {
    const host = up ? this.chamber?.stepsHost() ?? null : null;
    if (host) this.mattersWin?.closeDocked();
    if (host) {
      if (this.council.parentElement !== host) host.appendChild(this.council);
    } else if (this.council.parentElement !== this.root) {
      this.root.insertBefore(this.council, this.court);
    }
    this.rail.root.classList.toggle('pr-chamber', !!host);
    this.chamber?.stepPast(this.rail.root.offsetWidth);
    // The chamber sits BESIDE the talk: the pen keeps the keyboard.
    if (host && this.state === 'open') this.input.focus({ preventScroll: true });
  }

  /** A council chip from the chamber (its agenda's next-matter pick),
   *  armed as the strip's own are. */
  private armChamberChip(t: ComposedToken): void {
    const st = this.councilStateData;
    if (!st || !this.councilVerbs) return;
    this.councilChooserOpen = null;
    this.armToken(t);
    this.setCouncil(st, this.councilVerbs);
  }

  /** `${matter}|${verb}|${choice}` of the matter chip armed, '' if none. */
  private armedMatterKey(): string {
    const t = this.armedTokens.find((x) => x.verb === 'matter');
    return t ? `${t.matter_id ?? ''}|${t.matter_verb ?? ''}|${t.matter_choice ?? ''}` : '';
  }

  /** THE BOOK'S ONE PAGE (crime-flow G): the docked page with the talk's asks on it - the book
   *  tab, "Gossip…" (openAsks), a step that asks its question there (Keep quiet…, an arrest on
   *  suspicion). Refused at a road's gate (setGateway folds the page). */
  private openAsksPage(): void {
    if (this.gateway) return;
    if (this.mattersWin?.isDocked()) {
      if (this.activeTab) this.toggleTab(null); // a drawer and the page never stand together
      return;
    }
    this.openMattersWindow();
  }

  /** The asks are drawn on the page: it is docked and no drawer is open. */
  private asksUp(): boolean {
    return !this.activeTab && !!this.mattersWin?.isDocked();
  }

  /** Where a group's own notes go: the open drawer, else the page's asks (renderDrawer's host). */
  private drawHost(): HTMLElement {
    return this.activeTab ? this.drawer : this.asksHost() ?? this.drawer;
  }

  /** The page's "With <name>" slot while it is docked (null otherwise). */
  private asksHost(): HTMLElement | null {
    return this.mattersWin?.asksHost() ?? null;
  }

  /** The book (the Asks tab): the window, on the talk's matters, docked
   *  beside the parley on its far side (cases C5e-1), the talk's asks on it
   *  (crime-flow G: no drawer beside it).
   *  `claims` (C5g-2a, "Your claims…"): opened on his own claims. */
  private openMattersWindow(claims = false): void {
    if (this.state !== 'open' || !this.callbacks || !this.api || !this.mattersWin) return;
    // A docket door's book is up over everything (one Matters window, 11-24): it keeps the window.
    if (this.mattersWin.isFree()) return;
    if (this.gateway) return;
    // A drawer open folds: the page carries the asks (and an open drawer would close the page).
    if (this.activeTab) this.toggleTab(null);
    // ONE WINDOW IN THE DOCK (C5f review): the council chamber folds to its
    // strip (the council strip back above the pen, the rail back) - lifted
    // again, it reads the case file anew, marks made here and all.
    if (this.chamber?.isUp()) this.chamber.fold();
    // ...and so does the moot hearing, which hangs in the same place (AFK-1129:
    // the two overlapped on the parley's far side); its strip comes home.
    if (this.hearing?.isUp()) this.hearing.fold();
    this.mattersWin.setSide(this.side === 'left');
    this.syncCaseTalk();
    this.mattersWin.openDocked(this.matterList, this.armedMatterKey(), claims);
    this.fitMattersRail();
    this.litBook();
    // the asks, drawn now and again as their reads land (what he may ask of a matter, the
    // chip menu's debts, loans and schemes) - as the drawer read them each time it opened
    this.drawerAsk = null;
    this.drawerText = null;
    this.drawerNote = null;
    this.pendingPersonPick = null;
    this.askWayOpen = false;
    this.goBetween = null;
    this.renderDrawer();
    this.refreshKnownCases();
    this.refreshChipMenu();
    // The page sits BESIDE the talk: the pen keeps the keyboard (a raised
    // book takes it; its keys pass while the pen has it, Escape still folds it).
    this.input.focus({ preventScroll: true });
  }

  /** The book stays lit while its page is up, its drawer folded or not (an
   *  arm folds the drawer, 11-23): the book pressed then folds the page. */
  private litBook(): void {
    this.tabBtns.get('matters')?.classList.toggle('active', !!this.mattersWin?.isDocked());
  }

  /** THE CAST STAYS IN SIGHT (C5e-1 review: the page lay over the cast rail
   *  - who is in the talk, the earshot pills, the addressee picks). While
   *  the Matters window is up it steps past the rail. Where that would leave
   *  the page under PMW_ROOM of #ui's own px (UI scale 2 at 1080p: ~470),
   *  the rail SLIMS to faces and names (.pr-slim - a card still addresses
   *  its soul, the To picker in the header the same) and the page steps
   *  past that. The rail is restored when the page folds. */
  private fitMattersRail(): void {
    const w = this.mattersWin;
    const rail = this.rail.root;
    rail.classList.remove('pr-slim');
    if (!w?.isDocked()) return;
    // offsetWidth is #ui's own px (the rail and the page are both its
    // children), 0 while the rail is hidden.
    if (w.stepPast(rail.offsetWidth) >= PMW_ROOM || !rail.offsetWidth) return;
    rail.classList.add('pr-slim');
    w.stepPast(rail.offsetWidth);
  }

  /** THE CASE FILE BESIDE THE TALK (cases C5d): whom the line goes to now
   *  ('' for everyone or no talk) and the press / put-to chip armed, so a
   *  card offers "Press them on this" only on the addressed soul's own
   *  testimony. Told on every chips-row redraw; the window repaints on a change. */
  private syncCaseTalk(): void {
    if (!this.mattersWin) return;
    const t = this.armedTokens.find(isCaseChip);
    this.mattersWin.setTalk(this.offersTarget(),
      t ? `${t.verb}|${t.case_id ?? ''}|${t.item_key ?? ''}|${t.evidence_key ?? ''}` : '');
  }

  /** ARM A PRESS OR A PUT-TO from the case file (cases C5d); the window stays
   *  up, so the answer lands there. One a line: a press, a put-to and any ask
   *  replace each other (tokenFamily 'ask', the server's one asking gate);
   *  armToken says so when one is set down. */
  private armCaseChip(t: ComposedToken): void {
    if (this.state === 'closed' || !this.callbacks || this.gateway) return;
    this.armToken(t);
  }

  /** A CASE CHIP GOES TO ITS SOUL OR NOT AT ALL (C5d review): a press, a
   *  put-to, a sworn witness or a go-between is set down, with a note, when
   *  the soul it was armed on leaves the talk or a To PICK turns from them
   *  (one who joins a one-on-one does not). Read on a roster change and a
   *  To pick only, never on a redraw: the send clears the pick before it
   *  takes the chips. */
  private dropStrayCaseChips(): void {
    const here = new Set(this.memberList.map((m) => m.cid));
    const to = this.memberList.length >= 2 && this.addressPicked ? this.resolveAddressee().cid : null;
    const stray = this.armedTokens.filter((t) => isAimedCaseChip(t)
      && (!here.has(t.target_cid ?? '') || (to !== null && to !== t.target_cid)));
    if (!stray.length) return;
    this.armedTokens = this.armedTokens.filter((t) => !stray.includes(t));
    const left = !here.has(stray[0].target_cid ?? '');
    this.refreshNudge();
    this.showChipNote(`${stray[0].label ?? 'Your deed'} is set down — ${
      left ? 'the one it was for has left the talk' : 'your words are for another now'}.`);
  }

  /** ARM a decision on a matter as a chip over the pen. The payload is the
   *  server's `matter` token exactly as before (main.py's matter chip);
   *  `warn` = a witnessed, irrevocable act, tinted as the armed deeds are.
   *  The server takes one matter a line, so a second decision — on this
   *  matter or another — replaces the first (tokenFamily 'verb:matter'). */
  private armMatter(p: ParleyMatterPick): void {
    if (this.state === 'closed' || !this.callbacks) return;
    const m = p.matter;
    if (!this.matterList.some((x) => x.id === m.id)) {
      this.showChipNote('That matter no longer waits on you here.');
      return;
    }
    const gist = m.line.length > 44 ? `${m.line.slice(0, 42)}…` : m.line;
    const label = p.choice
      ? `${p.verb.label}: ${p.choice.label} › ${gist}`
      : `${p.verb.label} › ${gist}`;
    const warn = !!(p.choice ? (p.choice.armed ?? p.verb.armed) : p.verb.armed);
    const prior = this.armedTokens.find((x) => x.verb === 'matter');
    const t: ComposedToken = {
      verb: 'matter', matter_id: m.id, matter_verb: p.verb.id,
      matter_choice: p.choice?.id ?? null, target_cid: m.cid, label, warn,
    };
    this.armToken(t);
    if (prior && prior.matter_id !== m.id && this.armedTokens.includes(t)) {
      this.showChipNote(`One matter a line — ${prior.label ?? 'the other'} is set down.`);
    }
  }

  /** THE LORD ACCUSES (2026-10-12). The server lists the deeds he saw or was
   *  told of that he may press against a soul of this talk; with any, an
   *  "Accuse" chip rides the chips row (it survives setChips, which rewrites
   *  the row) and, picked, becomes one sub-chip per deed - labelled with the
   *  journal's own sentence - and a way back. A deed picked arms an `accuse`
   *  chip over the pen (house rule 10-30); the lord can add words or send it
   *  empty, and the server presses and narrates it. */
  setAccusable(deeds: AccusableDeed[]): void {
    // A witnessed act no law names is not an accusation (the server would
    // refuse it); it rides this talk as a MATTER chip instead, where the lord
    // may confront, tell, keep the secret or look away.
    this.accuseDeeds = deeds.filter((d) => d.pressable !== false);
    this.syncAsksTab();
  }

  /** TELL OF A DEED (user, 2026-10-19): the deeds the lord knows that some
   *  listener here does not. They live with Accuse in the Asks tab's
   *  "Deeds you know", the one way in (bug inbox 10-20: a "Deeds…" chip on
   *  the chips row only opened the tab already open, and read as dead). */
  setTellable(deeds: TellableDeed[]): void {
    this.tellDeeds = deeds;
    this.syncAsksTab();
  }

  /** PUT IT TO THEM, EVEN ALONE (C3): the deeds he may charge a soul of
   *  this talk with to their face. Tellable needs a listener who does not
   *  know the deed, and a plotter knows his own - so 1-on-1 it was empty
   *  for the one soul who could answer. Read on the same beat as Tell. */
  setConfrontable(deeds: ConfrontableDeed[]): void {
    this.confrontDeeds = deeds;
    this.syncAsksTab();
  }

  /** USE WHAT YOU KNOW (C7): the secrets he holds on souls here, and any
   *  demand one of them has put to HIM. Read on the Tell beat. The demands
   *  ride the chips row as their own Comply / Refuse pair (ruling c7.1 A:
   *  never the docket's generic chips); the secrets live in the Asks drawer. */
  setLeverage(lv: ParleyLeverage | null): void {
    this.leverage = lv;
    this.renderDemandChips();
    this.syncAsksTab();
  }

  /** His secrets on souls still in this talk, with a price to name. */
  private leverageTargets(): { cid: string; name: string; deeds: BlackmailDeed[] }[] {
    const here = new Set(this.memberList.map((m) => m.cid));
    return (this.leverage?.targets ?? [])
      .filter((t) => here.has(t.target_cid))
      .map((t) => ({
        cid: t.target_cid,
        name: t.target_name,
        // "That they tell all they know of…" is always open (C6a), so any hold may be pressed
        deeds: (t.deeds ?? []).filter((d) => !d.active_demand_id),
      }))
      .filter((t) => t.deeds.length > 0);
  }

  /** A DEMAND PUT TO HIM, in this talk (C7): its own pair on the chips row -
   *  yield (greyed, with why, when he cannot meet it) or refuse. Each ARMS
   *  over the pen like any deed; the answer goes with his next line. The
   *  hover line is the demand's whole terms, refusal's cost included. */
  private renderDemandChips(): void {
    const here = new Set(this.memberList.map((m) => m.cid));
    const list = (this.leverage?.demands_on_you ?? [])
      .filter((d) => d.status === 'open' && here.has(d.from_cid));
    if (!list.length || this.state === 'closed') {
      this.clearTaggedChips(DEMAND_CHIPS);
      return;
    }
    const chips: TaggedChip[] = [];
    for (const d of list) {
      const nm = this.shortName(d.from_cid) === 'them' ? railName(d.from_name || 'them') : this.shortName(d.from_cid);
      const yieldLbl = complyLabel(d, fmtLSD);
      chips.push({
        label: list.length > 1 ? `${yieldLbl} (${nm})` : yieldLbl,
        disabled: !d.can_comply,
        hint: d.can_comply ? d.terms : `${d.why_cannot || 'You cannot meet it.'} ${d.terms}`,
        onPick: () => this.armToken({
          verb: 'blackmail_answer', bm_id: d.id, choice: 'comply',
          label: `Yield to ${nm} › ${d.demand_line}`, hint: d.terms,
        }),
      });
      chips.push({
        label: list.length > 1 ? `Refuse ${nm}` : 'Refuse their price',
        cls: 'dlg-chip-warn',
        hint: `Refused, ${nm} means to carry what they know to those it would hurt most. ${d.terms}`,
        onPick: () => this.armToken({
          verb: 'blackmail_answer', bm_id: d.id, choice: 'refuse',
          label: `Refuse ${nm}'s price`, warn: true,
          hint: 'They mean to carry what they know to those it would hurt most',
        }),
      });
    }
    this.pushTaggedChips(DEMAND_CHIPS, chips);
  }

  /** USE WHAT YOU KNOW (C7), in the Asks drawer: one tile per soul here he
   *  holds a secret on. Picked: which secret, then the price (coin in three
   *  weights, their silence on something of his, their voice in his council,
   *  a favour) - and the chip ARMS over the pen; the soul answers on their
   *  own turn, in their own voice. Who will hear it is said beneath, and
   *  that a price put on a secret, overheard, is extortion. */
  private renderLeverage(caption: (text: string) => void, row: (cls?: string) => HTMLElement): boolean {
    const list = this.leverageTargets();
    const asked = (this.leverage?.demands_on_you ?? []).filter((d) => d.status === 'open'
      && this.memberList.some((m) => m.cid === d.from_cid));
    // A demand put to HIM: its terms, plainly, beside the chips row's pair.
    for (const d of asked) {
      caption(`What ${railName(d.from_name || 'they')} asks of you`);
      const n = document.createElement('div');
      n.className = 'dlg-drawer-note dlg-bm-terms';
      n.textContent = `${d.terms}${d.can_comply ? '' : ` ${d.why_cannot || 'You cannot meet it.'}`} Answer it with the chips above: yield, or refuse.`;
      this.drawHost().appendChild(n);
    }
    if (!list.length) return asked.length > 0;
    caption('Use what you know');
    const r = row('dlg-bm-row');
    const armed = this.armedTokens.find((t) => t.verb === 'blackmail');
    for (const t of list) {
      const nm = this.shortName(t.cid) === 'them' ? railName(t.name) : this.shortName(t.cid);
      const n = t.deeds.length;
      r.appendChild(this.tile('pry', `Press ${nm}`, () => this.pickLeverage(t.cid, nm, t.deeds), {
        on: armed?.target_cid === t.cid,
        cls: 'dlg-tile-ends',
        hint: `You hold ${n === 1 ? 'a secret' : `${n} secrets`} over ${nm}. Name your price for keeping it.`,
      }));
    }
    const others = this.memberList.length > 1 || (this.chipMenu?.invitable?.length ?? 0) > 0;
    const ears = document.createElement('div');
    ears.className = 'dlg-drawer-note dlg-plot-ears dlg-bm-ears';
    ears.textContent = (this.whisper
      ? this.whisperEars()
      : others
        ? 'Spoken aloud, anyone here may overhear it, and a price put on a secret is extortion: a crime they can carry to a court. '
          + this.whisperKeeps()
        : 'Spoken aloud, but no one else is within earshot just now.')
      + ' They answer in their own time. Refused, what you know goes to those it would hurt most; paid, it does not leave you, and they will not love you for it.';
    this.drawHost().appendChild(ears);
    return true;
  }

  /** (on-foot P3.10, G#30) A whisper keeps a word from the street, not from the talk: with more than one
   *  soul in it, the talk's circle still hears (backend main._room_audience("whisper")). */
  private whisperEars(): string {
    return this.memberList.length > 1 ? WHISPER_CIRCLE_HEARS : 'You will whisper it: no one else will hear.';
  }

  /** ...and what a whisper would keep, said before he whispers: the talk's circle hears one (same test). */
  private whisperKeeps(): string {
    return this.memberList.length > 1
      ? 'Whisper (the Voice tab) to keep it within this talk.'
      : 'Whisper (the Voice tab) to keep it between you.';
  }

  /** The secret, then the price: two questions in the drawer, then the chip. */
  private pickLeverage(cid: string, nm: string, deeds: BlackmailDeed[]): void {
    const price = (d: BlackmailDeed): void => {
      const prices = blackmailPrices(d, fmtLSD);
      const again = d.extort_count > 0
        ? ` You have pressed them on it ${d.extort_count === 1 ? 'once' : `${d.extort_count} times`} before.` : '';
      // THAT THEY TELL (cases C6a): a fifth price, always open - what they know of a matter or
      // a soul, picked next (blackmail._validate_kind checks the subject, not demand_options).
      const TELL = '\u0001tell';
      const kept = d.sentence.replace(/[.]+$/, '');
      this.ask(`Your price for keeping it${again}`, [
        ...prices.map((p) => ({ value: p.key, label: p.label, group: p.group })),
        { value: TELL, label: 'That they tell all they know of…', group: 'What they know' },
      ], (key) => {
        if (key === TELL) {
          this.pickInfoAbout(cid, 'That they tell all they know of which matter, or of whom?', (about, words) =>
            this.armToken({
              verb: 'blackmail', target_cid: cid, deed_id: d.deed_id, demand: 'tell', about,
              label: `Press ${nm} › all they know of ${this.aboutGist(words)}`, warn: true,
              hint: `That they tell all they know of ${words}, for keeping quiet that ${kept}`,
            }));
          return;
        }
        const p = prices.find((x) => x.key === key);
        if (!p) return;
        this.armToken({
          verb: 'blackmail', target_cid: cid, deed_id: p.spec.deed_id, demand: p.spec.demand,
          ...(p.spec.amount ? { amount: p.spec.amount } : {}),
          ...(p.spec.silence_deed_id ? { silence_deed_id: p.spec.silence_deed_id } : {}),
          ...(p.spec.title_id ? { title_id: p.spec.title_id, motion_key: p.spec.motion_key, vote_side: p.spec.vote_side } : {}),
          ...(p.spec.plot_id ? { plot_id: p.spec.plot_id } : {}),
          label: `Press ${nm} › ${p.short}`, warn: true,
          hint: `For keeping quiet that ${kept}`,
        });
      });
    };
    if (deeds.length === 1) {
      price(deeds[0]);
      return;
    }
    this.ask(`What do you hold over ${nm}?`, deeds.map((d) => ({ value: d.deed_id, label: d.sentence })), (id) => {
      const d = deeds.find((x) => x.deed_id === id);
      if (d) price(d);
    });
  }

  /** Re-read the chip lists (news, arrest, debts) after a turn (C3). */
  refreshCounterplay(): void {
    if (this.state === 'closed') return;
    this.refreshChipMenu();
  }

  /** STAND GODFATHER (Living Towns, town_rites.godfather_asks): at the font, in the church, a parent of
   *  the child being baptised. A chip on the top row; it arms over the pen and the parent answers on
   *  her own turn, in her own words (accept or decline) - never a roll, never a typed line. */
  private renderRiteChips(): void {
    const asks = Object.entries(this.chipMenu?.rite_asks ?? {}).filter(
      ([cid, a]) => !!a && !!a.rite_id && this.memberList.some((m) => m.cid === cid));
    const gpAsks = Object.entries(this.chipMenu?.godparent_asks ?? this.chipMenu?.ask_godparent ?? {})
      .filter(([cid, a]) => !!a?.child_id && this.memberList.some((m) => m.cid === cid));
    if ((!asks.length && !gpAsks.length) || this.state === 'closed') {
      this.clearTaggedChips(RITE_CHIPS);
      return;
    }
    const chips = asks.map(([cid, a]) => {
      const nm = this.shortName(cid);
      const child = a.child_name || 'the child';
      return {
        label: `Stand godfather to ${child}`,
        hint: `Offer to be ${child}'s godfather; ${nm} answers in their own words`,
        onPick: (): void => this.armToken({
          verb: 'stand_godfather', target_cid: cid,
          label: `Stand godfather › ${child}`,
          hint: `${nm} answers in their own words`,
        }),
      };
    });
    for (const [cid, a] of gpAsks) {
      const nm = this.shortName(cid);
      const child = a.child_name || 'your child';
      chips.push({
        label: `Ask to stand godparent to ${child}`,
        hint: `Ask ${nm} to stand godparent to ${child}; they answer in their own words`,
        onPick: (): void => this.armToken({
          verb: 'ask_godparent', target_cid: cid, child_id: a.child_id,
          label: `Ask godparent › ${child}`,
          hint: `${nm} answers in their own words`,
        }),
      });
    }
    this.pushTaggedChips(RITE_CHIPS, chips);
  }

  /** WITCHCRAFT PARLEY CHIPS (W3A): surface chip_menu.witch_parley options as structured tokens. */
  private renderWitchChips(): void {
    const wp = this.chipMenu?.witch_parley;
    if (!wp || this.state === 'closed' || this.isCouncilLive()) { this.clearTaggedChips(WITCH_CHIPS); return; }
    const here = new Set(this.memberList.map((m) => m.cid)), chips: TaggedChip[] = [];
    for (const cid of (wp.initiate_targets ?? []).filter((c) => here.has(c))) {
      const lbl = wp.is_witch ? `Initiate ${this.shortName(cid)}` : `Seek initiation from ${this.shortName(cid)}`;
      chips.push({ label: lbl, hint: 'Structured witchcraft initiation vow', onPick: () => this.armToken({ verb: 'witch_initiate', target_cid: cid, label: lbl }) });
    }
    for (const cid of (wp.coven_targets ?? []).filter((c) => here.has(c))) {
      const lbl = `Invite ${this.shortName(cid)} to coven`;
      chips.push({ label: lbl, hint: 'Form or join a local circle of craft', onPick: () => this.armToken({ verb: 'witch_coven_invite', target_cid: cid, label: lbl }) });
    }
    const crafts = wp.crafts ?? [];
    for (const cid of (wp.craft_targets ?? []).filter((c) => here.has(c))) {
      if (!crafts.length) break;
      const nm = this.shortName(cid), lbl = wp.is_witch ? `Offer craft to ${nm}…` : `Commission craft from ${nm}…`;
      chips.push({
        label: lbl, hint: 'Choose a preparation to offer or commission',
        onPick: () => {
          if (this.activeTab !== 'offer') this.toggleTab('offer');
          this.ask(wp.is_witch ? `Offer which craft to ${nm}?` : `Commission which craft from ${nm}?`,
            crafts.map((c) => ({ value: c, label: c.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase()) })),
            (craft, cLbl) => this.armToken({ verb: 'witch_craft_offer', target_cid: cid, craft, label: `${wp.is_witch ? 'Offer craft' : 'Commission'} › ${cLbl} · ${nm}` }));
        },
      });
    }
    if (!chips.length) this.clearTaggedChips(WITCH_CHIPS); else this.pushTaggedChips(WITCH_CHIPS, chips);
  }

  /** PILGRIM PARLEY CHIPS (Epic 2): surface chip_menu.pilgrim_parley options as structured tokens. */
  private renderPilgrimChips(): void {
    const pp = this.chipMenu?.pilgrim_parley;
    if (!pp || !pp.targets?.length || this.state === 'closed' || this.isCouncilLive()) {
      this.clearTaggedChips(PILGRIM_CHIPS); return;
    }
    const here = new Set(this.memberList.map((m) => m.cid)), chips: TaggedChip[] = [];
    const spon = pp.chips?.find((c) => c.verb === 'sponsor_pilgrim');
    const pence = spon?.pence ?? 24;
    for (const t of pp.targets.filter((x) => here.has(x.cid))) {
      const nm = this.shortName(t.cid) || t.name || 'pilgrim';
      const dest = t.site ? ` toward ${t.site}` : '';
      chips.push({
        label: `Sponsor ${nm} (${pence}d)`,
        hint: `Give ${pence}d toward ${nm}'s pilgrimage${dest}`,
        onPick: () => this.armToken({ verb: 'sponsor_pilgrim', target_cid: t.cid, amount: pence, label: `Sponsor pilgrimage (${pence}d) › ${nm}` }),
      });
      chips.push({
        label: `Travel with ${nm}`,
        hint: `Join ${nm} on the pilgrimage road${dest}`,
        onPick: () => this.armToken({ verb: 'join_pilgrim', target_cid: t.cid, label: `Travel together › ${nm}` }),
      });
    }
    if (!chips.length) this.clearTaggedChips(PILGRIM_CHIPS); else this.pushTaggedChips(PILGRIM_CHIPS, chips);
  }

  /** Pillar 3 faith parley chips (Confession, Religious Vows, Law Amends) + #ui-mounted Sin-Picker Drawer. */
  private sinDrawer: HTMLElement | null = null;
  private presenceRoomId: string | null = null;
  private roomHolyHint: { roomId: string | null; inHoly: boolean | null; reason?: string } = { roomId: null, inHoly: null };
  private confessHoly: { key: string; inHoly: boolean; reason: string } | null = null;
  private confessHolySeq = 0;
  private closeSinPicker(): void { this.sinDrawer?.remove(); this.sinDrawer = null; }

  private static readonly CONFESS_HOLY_MSG = 'Confession must be heard in a chapel or church.';
  private static readonly CONFESS_COPY_MAP: Record<string, string> = {
    not_holy_place: 'Confession must be heard in a chapel or church.', captive_barred: 'You are held captive and cannot freely approach the altar.',
    faith_no_confession: 'Your faith keeps no rite of confession.', faith_no_atonement: 'Your faith keeps no rite of atonement.',
    not_same_faith_clergy: 'Confession must be heard by clergy of your own faith.', deed_not_eligible: 'That sin cannot be confessed or is already absolved.',
    not_doer: 'You may only confess your own sins.', insufficient_coin: 'Your purse cannot cover that penance.',
    penance_fast: 'a penance fast', public_penance: 'public penance', guard_sergeant: 'Captain of the Guard',
  };
  private humanizeConfessCopy(raw: string | null | undefined, fallback = ''): string {
    const t = (raw ?? '').trim();
    if (!t) return fallback;
    const hit = DialoguePanel.CONFESS_COPY_MAP[t.replace(/^\*+\s*/, '').replace(/\s*\*+$/, '').trim().toLowerCase()];
    return hit ?? t.replace(/\b(not_holy_place|captive_barred|not_same_faith_clergy|faith_no_confession|penance_fast|public_penance|guard_sergeant)\b/gi,
      (m) => DialoguePanel.CONFESS_COPY_MAP[m.toLowerCase()] ?? m);
  }
  setHolyPlaceHint(roomId: string | null, inHoly: boolean | null, reason?: string): void {
    const changed = roomId !== this.roomHolyHint.roomId || inHoly !== this.roomHolyHint.inHoly;
    this.roomHolyHint = { roomId, inHoly, reason };
    if (roomId !== null && roomId !== this.presenceRoomId) { this.presenceRoomId = roomId; this.confessHoly = null; }
    if (changed && this.state !== 'closed' && this.chipMenu) this.renderFaithChips();
  }

  openConfessionPicker(targetCid: string, targetName: string, mode: 'confess' | 'amends' = 'confess'): void {
    this.closeSinPicker();
    if (!this.api) return;
    const nm = this.shortName(targetCid) || targetName || (mode === 'amends' ? 'them' : 'the priest');
    const mk = <K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, txt = '', css = ''): HTMLElementTagNameMap[K] => {
      const e = document.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; if (css) e.style.cssText = css; return e;
    };
    const box = mk('div', 'dlg-drawer dlg-sin-picker', '', 'margin:6px 10px;padding:8px 10px;border:1px solid rgba(200,175,130,.35);border-radius:6px;background:rgba(20,16,12,.92);max-height:240px;overflow-y:auto;');
    const head = mk('div', '', '', 'display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-weight:600;');
    const close = mk('button', 'dlg-btn', 'Close'); close.type = 'button'; close.addEventListener('click', () => this.closeSinPicker());
    head.append(mk('span', '', mode === 'amends' ? `Make amends to ${nm}` : `Confess a sin to ${nm}`), close);
    const warn = mk('div', '', '', 'display:none;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;padding:5px 8px;border:1px solid rgba(220,160,80,.45);border-radius:4px;font-size:12px;');
    const list = mk('div', '', '', 'display:flex;flex-direction:column;gap:5px;');
    const note = (t: string): void => { list.replaceChildren(mk('div', 'dlg-drawer-note', t)); };
    note('Searching your conscience…');
    box.append(head, warn, list);
    this.root.insertBefore(box, this.offerBanner);
    this.sinDrawer = box;
    void fetch(`${this.api.base}/api/confession/sins?priest_id=${encodeURIComponent(targetCid)}`).then((r) => r.json())
      .then((d: { in_holy_place?: boolean; holy_place_reason?: string; sins?: { deed_id: string; label: string; severity: number; secret: boolean; knowers_count: number }[]; bystanders?: { id: string; name: string }[] }) => {
        if (this.sinDrawer !== box) return;
        if (mode === 'confess' && d.in_holy_place === false) {
          const why = this.humanizeConfessCopy(d.holy_place_reason, DialoguePanel.CONFESS_HOLY_MSG);
          this.confessHoly = { key: `${this.presenceRoomId ?? ''}|${targetCid}`, inHoly: false, reason: why };
          this.renderFaithChips(); note(why); return;
        }
        const byst = (d.bystanders ?? []).filter((b) => b?.name);
        if (mode === 'confess' && byst.length && !this.whisperOn) {
          warn.style.display = 'flex';
          const wb = mk('button', 'dlg-btn dlg-chip', 'Speak in a whisper'); wb.type = 'button';
          wb.addEventListener('click', () => { this.setWhisper(true); warn.replaceChildren(); warn.style.display = 'none'; });
          warn.replaceChildren(mk('span', '', `In earshot: ${byst.map((b) => b.name).join(', ')} — they may overhear`), wb);
        }
        const sins = d.sins ?? [];
        if (!sins.length) { note('No unabsolved sins weigh on your conscience.'); return; }
        list.replaceChildren(...sins.map((s) => {
          const b = mk('button', 'dlg-pill', '', 'display:flex;justify-content:space-between;align-items:center;text-align:left;width:100%;gap:8px;padding:6px 8px;');
          b.type = 'button';
          b.append(mk('span', '', s.label || 'Unnamed sin'), mk('span', '', `Sev ${s.severity}/10 · ${s.secret ? 'Secret' : 'Public'} · ${s.knowers_count} know`, 'opacity:.8;font-size:11px;white-space:nowrap;'));
          b.addEventListener('click', () => { this.armToken({ verb: mode, target_cid: targetCid, deed_id: s.deed_id, label: `${mode === 'amends' ? 'Make amends' : 'Confess'} › ${s.label} · ${nm}` }); this.closeSinPicker(); });
          return b;
        }));
      }).catch(() => { if (this.sinDrawer === box) note('Could not read your conscience right now.'); });
  }

  private renderFaithChips(): void {
    const cm = this.chipMenu as {
      faith_parley?: { in_holy_place?: boolean; holy_place_reason?: string; confessors?: { cid: string; name: string }[]; vow_targets?: { cid: string; name: string }[]; amends_targets?: { cid: string; name: string }[] };
      concubine_pending?: { cid: string; name: string; iid: string }[];
    } | null;
    if (!cm || this.state === 'closed' || this.isCouncilLive()) { this.clearTaggedChips(FAITH_CHIPS); return; }
    const fp = cm.faith_parley;
    const here = new Set(this.memberList.map((m) => m.cid)), chips: TaggedChip[] = [];
    const confessors = (fp?.confessors ?? []).filter((x) => here.has(x.cid));
    const fpHoly = typeof fp?.in_holy_place === 'boolean' ? fp.in_holy_place : null;
    const probeKey = `${this.presenceRoomId ?? ''}|${confessors[0]?.cid ?? ''}`;
    if (confessors.length && fpHoly === null && this.api && this.confessHoly?.key !== probeKey) {
      const seq = ++this.confessHolySeq;
      void fetch(`${this.api.base}/api/confession/sins?priest_id=${encodeURIComponent(confessors[0].cid)}`).then((r) => r.json())
        .then((d: { in_holy_place?: boolean; holy_place_reason?: string }) => {
          if (seq !== this.confessHolySeq || this.state === 'closed') return;
          this.confessHoly = { key: probeKey, inHoly: d.in_holy_place !== false, reason: this.humanizeConfessCopy(d.holy_place_reason, DialoguePanel.CONFESS_HOLY_MSG) };
          this.renderFaithChips();
        }).catch(() => undefined);
    }
    const hintMatches = this.roomHolyHint.roomId === this.presenceRoomId;
    const inHoly = fpHoly ?? (this.confessHoly?.key === probeKey ? this.confessHoly.inHoly : null) ?? (hintMatches ? this.roomHolyHint.inHoly : null) ?? true;
    const holyReason = this.humanizeConfessCopy(fp?.holy_place_reason || (this.confessHoly?.key === probeKey ? this.confessHoly.reason : '') || (hintMatches ? this.roomHolyHint.reason : ''), DialoguePanel.CONFESS_HOLY_MSG);
    for (const c of confessors) { const nm = this.shortName(c.cid) || c.name; chips.push({ label: `Confess to ${nm}…`, hint: inHoly ? 'Choose an unabsolved sin to confess under the seal' : holyReason, disabled: !inHoly, onPick: () => this.openConfessionPicker(c.cid, nm, 'confess') }); }
    for (const a of (fp?.amends_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(a.cid) || a.name; chips.push({ label: `Make amends › ${nm}…`, hint: 'Atone for a sin by lawful restitution', onPick: () => this.openConfessionPicker(a.cid, nm, 'amends') }); }
    for (const cp of (cm.concubine_pending ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(cp.cid) || cp.name; chips.push({ label: `Ask ${nm}'s answer`, hint: 'Ask for her decision on your offer of concubinage', onPick: () => this.armToken({ verb: 'offer_concubine', target_cid: cp.cid, label: `Ask concubine answer › ${nm}` }) }); }
    if (!chips.length) this.clearTaggedChips(FAITH_CHIPS); else this.pushTaggedChips(FAITH_CHIPS, chips);
  }

  /** Wave 3 gathering parley chips (bestow favour, challenge tilt, propose wager, slip away, warn accident). */
  private renderGatheringChips(): void {
    const gp = this.chipMenu?.gathering_parley;
    if (!gp || this.state === 'closed' || this.isCouncilLive()) { this.clearTaggedChips(GATHERING_CHIPS); return; }
    const here = new Set(this.memberList.map((m) => m.cid)), chips: TaggedChip[] = [];
    for (const t of (gp.favour_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(t.cid) || t.name; chips.push({ label: `Bestow favour › ${nm}`, hint: 'Tie your token to their helm in the lists', onPick: () => this.armToken({ verb: 'bestow_favour', target_cid: t.cid, label: `Bestow favour › ${nm}` }) }); }
    for (const t of (gp.tilt_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(t.cid) || t.name; chips.push({ label: `Challenge ${nm} to tilt`, hint: 'Challenge them to a pass in the lists', onPick: () => this.armToken({ verb: 'challenge_tilt', target_cid: t.cid, label: `Challenge to tilt › ${nm}` }) }); }
    for (const t of (gp.wager_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(t.cid) || t.name; chips.push({ label: `Wager with ${nm} (24d)`, hint: 'Lay 24d on the tilt', onPick: () => this.armToken({ verb: 'propose_wager', target_cid: t.cid, pick_cid: t.cid, amount: 24, label: `Propose wager (24d) › ${nm}` }) }); }
    for (const t of (gp.slip_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(t.cid) || t.name; chips.push({ label: `Slip away with ${nm}`, hint: 'Draw aside from the hunting camp beyond earshot', onPick: () => this.armToken({ verb: 'propose_slip_away', target_cid: t.cid, label: `Slip away › ${nm}` }) }); }
    for (const t of (gp.warn_targets ?? []).filter((x) => here.has(x.cid))) { const nm = this.shortName(t.cid) || t.name; chips.push({ label: `Warn ${nm} of peril`, hint: 'Warn them of a rigged lance or ambush in the wood', onPick: () => this.armToken({ verb: 'warn_accident', target_cid: t.cid, label: `Warn of peril › ${nm}` }) }); }
    if (!chips.length) this.clearTaggedChips(GATHERING_CHIPS); else this.pushTaggedChips(GATHERING_CHIPS, chips);
  }

  /** HEAR THEIR NEWS (C3): a soul of the talk carries word for him (an
   *  informer, his spymaster back from a find). A chip on the top row; it
   *  arms over the pen and the bearer speaks the report on his own turn. */
  private renderNewsChips(): void {
    const news = (this.chipMenu?.pending_news ?? []).filter((n) => n && n.cid);
    const inCouncil = this.isCouncilLive();
    // C6: the "has tidings" seal on the rail rides the same list as the chip
    // (a report from abroad held for him reads so on its hover line). During a
    // formal council sitting, household news chips stay hidden so off-topic
    // gossip cannot derail the sitting; the rail badge stays passive.
    const tide = new Map<string, string>();
    if (this.state !== 'closed') {
      for (const n of news) {
        if (inCouncil) {
          tide.set(n.cid, 'Holds private word — speak after the sitting.');
          continue;
        }
        const t = this.chipMenu?.tidings?.[n.cid];
        const chip = `Hear ${this.possessive(n.cid, n.name)} news`;
        tide.set(n.cid, t?.count
          ? `${t.count === 1 ? 'A report' : 'Reports'} from abroad, held for you until you ask: "${chip}".`
          : `Word held for you until you ask: "${chip}".`);
      }
    }
    this.rail.setTidings(tide);
    if (inCouncil || !news.length || this.state === 'closed') {
      this.clearTaggedChips(NEWS_CHIPS);
      return;
    }
    this.pushTaggedChips(NEWS_CHIPS, news.map((n) => {
      const nm = this.possessive(n.cid, n.name);
      return {
        label: `Hear ${nm} news`,
        onPick: (): void => this.armToken({ verb: 'hear_news', target_cid: n.cid, label: `Hear ${nm} news` }),
      };
    }));
  }

  /** "Ser Aldric's" / "the steward's" - a name as the chips row says it. */
  private possessive(cid: string, fallback: string): string {
    let nm = this.shortName(cid);
    if (nm === 'them') nm = railName(fallback || 'them');
    return /s$/.test(nm) ? `${nm}'` : `${nm}'s`;
  }

  /** C5: what his own scheme lets him put to each soul of this talk
   *  (chip_menu.plot_asks) - the server leaves out the quarry, a child, one
   *  already in it, asked or refused. */
  private plotAsks(): { cid: string; ask: PlotAsk }[] {
    const a = this.chipMenu?.plot_asks ?? {};
    const here = new Set(this.memberList.map((m) => m.cid));
    return Object.entries(a)
      .filter(([cid, v]) => !!v && !!v.plot_id && here.has(cid))
      .map(([cid, ask]) => ({ cid, ask }));
  }

  /** PUT YOUR SCHEME TO THEM (C5): "Back it" and one "Join" per task the
   *  scheme has, for each soul here it may be put to. A chip ARMS over the
   *  pen like every deed (one plot ask a line); the soul answers it on their
   *  own turn, in their own voice. Who will hear it is said plainly beneath:
   *  the Voice tab's whisper keeps it between the two of them. */
  private renderPlotAsks(caption: (text: string) => void, row: (cls?: string) => HTMLElement): boolean {
    const list = this.plotAsks();
    if (!list.length) return false;
    const first = list[0].ask;
    caption(`Your scheme: ${first.aim_label.toLowerCase()}, against ${first.target_name || 'your quarry'}`);
    for (const { cid, ask } of list) {
      const nm = this.shortName(cid);
      if (list.length > 1) caption(`Put it to ${nm}`);
      const r = row('dlg-plot-row');
      const on = (verb: string, job = ''): boolean =>
        this.armedTokens.some((t) => t.verb === verb && t.target_cid === cid && (t.job ?? '') === job);
      if (ask.can_seek_support) {
        r.appendChild(this.tile('hold-hands', `Ask ${nm} to back it`, () => this.armToken({
          verb: 'plot_support', target_cid: cid, plot_id: ask.plot_id,
          label: `Seek backing › ${nm}`, warn: true,
          hint: 'Their name to it, quietly - not their hand',
        }), { on: on('plot_support'), cls: 'dlg-tile-ends', hint: 'Their name to it, quietly - not their hand' }));
      }
      if (ask.can_recruit) {
        for (const j of ask.jobs ?? []) {
          const fit = j.fit ? 'They seem suited to it' : 'They seem ill-suited to it';
          r.appendChild(this.tile('hand', `Join: ${j.label.toLowerCase()}${j.fit ? '' : ' (ill-suited)'}`, () => this.armToken({
            verb: 'plot_recruit', target_cid: cid, plot_id: ask.plot_id, job: j.key,
            label: `Recruit › ${nm} › ${j.label.toLowerCase()}`, warn: true, hint: fit,
          }), { on: on('plot_recruit', j.key), cls: 'dlg-tile-ends', hint: `Ask ${nm} to take this part. ${fit}.` }));
        }
      }
    }
    // The room's ears, plainly: who will hear it as it stands.
    const others = this.memberList.length > 1 || (this.chipMenu?.invitable?.length ?? 0) > 0;
    const ears = document.createElement('div');
    ears.className = 'dlg-drawer-note dlg-plot-ears';
    ears.textContent = this.whisper
      ? this.whisperEars()
      : others
        ? `Spoken aloud, anyone here may overhear it. ${this.whisperKeeps()}`
        : 'Spoken aloud. No one else is within earshot just now.';
    this.drawHost().appendChild(ears);
    return true;
  }

  /** The souls of this talk the Go home order may be put to (chip_menu.go_home). */
  private goHomeIds(): string[] {
    const here = new Set(this.memberList.map((m) => m.cid));
    return (this.chipMenu?.go_home ?? []).filter((cid) => here.has(cid));
  }

  /** The household servants of THIS talk who may be sent for an order (chip_menu.fetch_order) -
   *  none while no order stands open, so the tile is not drawn then (Q1). */
  private fetchServantIds(): string[] {
    const fo = this.chipMenu?.fetch_order;
    if (!fo || !(fo.orders ?? []).length) return [];
    const here = new Set(this.memberList.map((m) => m.cid));
    return (fo.servants ?? []).filter((cid) => here.has(cid));
  }

  /** The kinds of place of this town he has not yet found (chip_menu.ask_way; Q2). */
  private askWayKinds(): string[] {
    return (this.chipMenu?.ask_way?.kinds ?? []).filter((k) => typeof k === 'string' && !!k.trim());
  }

  /** The souls of this talk he may have seized (chip_menu.arrestable). */
  private arrestables(): { cid: string; lawful: boolean; deed_id: string; warning: string; cause: string }[] {
    const a = this.chipMenu?.arrestable ?? {};
    const here = new Set(this.memberList.map((m) => m.cid));
    return Object.entries(a)
      .filter(([cid, v]) => !!v && here.has(cid))
      .map(([cid, v]) => ({ cid, lawful: !!v.lawful, deed_id: v.deed_id || '', warning: v.warning || '', cause: v.cause || '' }));
  }

  /** The Asks tab shows while a matter stands open OR a deed may be told
   *  or pressed here OR the docket holds a matter of this talk OR the server
   *  lists an offer to the addressed soul (Knights U1); it folds when
   *  none remains. The docket's matters are counted on it as a badge (bug
   *  inbox 10-21 eve: the book carries the count; no badge at zero). */
  private syncAsksTab(): void {
    const docket = this.matterList.length;
    // In a talk the tab always stands: "Ask about…" lives in it (The Word).
    const any = this.inParley || this.dramaVerbs.length > 0 || this.tellDeeds.length > 0
      || this.accuseDeeds.length > 0 || this.confrontDeeds.length > 0 || docket > 0
      || this.owedCount() > 0
      // C5: his scheme may be put to a soul here
      || this.plotAsks().length > 0
      // C7: a secret he holds on a soul here, or a demand one has put to him
      || this.leverageTargets().length > 0
      || (this.leverage?.demands_on_you ?? []).some((d) => d.status === 'open');
    if (!any) this.mattersWin?.closeDocked();
    const b = this.tabBtns.get('matters');
    if (b) {
      b.classList.toggle('has', any);
      b.style.display = any ? '' : 'none';
      let badge = b.querySelector<HTMLElement>('.dlg-tab-badge');
      if (docket && !badge) {
        badge = document.createElement('span');
        badge.className = 'dlg-tab-badge';
        badge.setAttribute('aria-hidden', 'true');
        b.appendChild(badge);
      }
      if (badge) {
        badge.textContent = docket ? String(docket) : '';
        badge.style.display = docket ? '' : 'none';
      }
      b.setAttribute('aria-label', docket
        ? `Matters — ${docket} matter${docket === 1 ? '' : 's'} of this talk`
        : 'Matters');
    }
    if (this.asksUp()) this.renderDrawer();
    this.mattersWin?.deedsChanged(); // the page's "Deeds you know" reads the same lists (11-23)
  }

  /** "Deeds you know", each deed once, with Tell (some listener does not
   *  know it) and Accuse (its doer stands here, and a law names it) as it
   *  allows. Tell and Accuse ARM chips over the pen (bug inbox 10-20; house
   *  rule 10-30), so the lord can say it in his own words — an empty pen
   *  still sends it as the silent deed. IN THE MATTERS WINDOW (11-23, the
   *  user: "Window always, deeds in it"), no longer the Asks drawer: the
   *  window reads this at every paint, and each act runs here. */
  private knownDeeds(): KnownDeed[] {
    type Row = { text: string; tell: TellableDeed | null; accuse: AccusableDeed | null; confront: ConfrontableDeed[] };
    const byId = new Map<string, Row>();
    for (const d of this.tellDeeds) byId.set(d.deed_id, { text: d.text, tell: d, accuse: null, confront: [] });
    for (const d of this.accuseDeeds) {
      const cur = byId.get(d.deed_id);
      if (cur) cur.accuse = d;
      else byId.set(d.deed_id, { text: d.text, tell: null, accuse: d, confront: [] });
    }
    // C3: what he may put to them even alone (one row per deed and doer).
    for (const d of this.confrontDeeds) {
      const cur = byId.get(d.deed_id);
      if (cur) cur.confront.push(d);
      else byId.set(d.deed_id, { text: d.text, tell: null, accuse: null, confront: [d] });
    }
    const here = new Set(this.memberList.map((m) => m.cid));
    const armed = (f: (t: ComposedToken) => boolean): boolean => this.armedTokens.some(f);
    const out: KnownDeed[] = [];
    for (const [id, d] of byId) {
      // HOW HE HAS IT (The Word W4c): who told him, and whether he believes
      // it - never whether it is TRUE (that is not his to see).
      const how = d.tell
        ? howYouKnow(d.tell)
        : d.confront[0] ? howYouKnow({ belief: d.confront[0].belief, told_by: '' }) : '';
      const gist = d.text.length > 40 ? `${d.text.slice(0, 38)}…` : d.text;
      const acts: KnownDeedAct[] = [];
      if (d.tell) {
        acts.push({
          key: 'tell', label: 'Tell', warn: false,
          title: 'Tell it - everyone in earshot will hear, unless you whisper',
          on: armed((t) => t.verb === 'tell' && t.deed_id === id),
          run: () => this.armToken({ verb: 'tell', deed_id: id, label: `Tell › ${gist}`, hint: d.text }),
        });
        acts.push({
          key: 'hush', label: 'Keep quiet…', warn: false,
          title: 'Bid someone here keep it to themselves - ask, pay or threaten',
          on: armed((t) => t.verb === 'attempt' && t.stake === 'silence' && t.deed_id === id),
          // Its questions (how? whom?) are asked on the page itself (crime-flow G).
          run: () => {
            this.openAsksPage();
            this.askSilence(id, gist);
          },
        });
      }
      // PUT IT TO THEM (The Word W6b1; C3 even 1-on-1): each doer of it who
      // stands in this talk, once - from the tellable doers and the
      // confrontable rows alike (deduped by deed and doer).
      const accused: string[] = [];
      for (const cid of d.tell?.doers ?? []) if (here.has(cid) && !accused.includes(cid)) accused.push(cid);
      for (const c of d.confront) if (here.has(c.doer_id) && !accused.includes(c.doer_id)) accused.push(c.doer_id);
      for (const cid of accused) {
        const nm = this.shortName(cid);
        acts.push({
          key: `put:${cid}`, label: `Put it to ${nm}`, warn: true,
          title: 'Charge them with it to their face - they may own it, or deny it',
          on: armed((t) => t.verb === 'put_to' && t.deed_id === id && t.target_cid === cid),
          run: () => this.armToken({
            verb: 'put_to', deed_id: id, target_cid: cid,
            label: `Put it to ${nm} › ${gist}`, warn: true,
          }),
        });
      }
      if (d.accuse) {
        const a = d.accuse;
        acts.push({
          key: 'accuse', label: `Accuse ${a.doer}`, warn: true,
          title: 'Lay it before a court, to their face',
          on: armed((t) => t.verb === 'accuse' && t.deed_id === a.deed_id && t.target_cid === a.doer_id),
          run: () => this.armToken({
            verb: 'accuse', deed_id: a.deed_id, target_cid: a.doer_id,
            label: `Accuse › ${a.doer}`, warn: true,
          }),
        });
      }
      // (No Arrest on a deed row: crime-flow G moved it to the PERSON - the dossier's Orders and
      // the wheel's, which arm the talk's own arrest chip; FR3 retired this duplicate.)
      out.push({
        id, text: d.text, how, acts, kind: d.confront[0]?.kind,
        belief: d.tell?.belief ?? d.confront[0]?.belief, toldBy: !!d.tell?.told_by,
        via: d.tell?.via ?? d.confront[0]?.via, // the how-I-know stamp (absent on an older server)
      });
    }
    return out;
  }

  /**
   * Chips that ride BESIDE the standing row without replacing it (setChips
   * rewrites the whole row): a tagged group, idempotent - a repeat call with
   * the same tag swaps that group only. The door knock uses it, re-applied on
   * each pulse, since a setChips elsewhere may have wiped the row.
   */
  pushTaggedChips(tag: string, chips: TaggedChip[]): void {
    this.clearTaggedChips(tag);
    if (chips.length) this.taggedGroups.set(tag, chips);
    this.renderTagged(tag, chips);
  }

  private renderTagged(tag: string, chips: TaggedChip[]): void {
    for (const el of Array.from(this.chips.querySelectorAll(`[data-chip-tag="${tag}"]`))) el.remove();
    for (const c of chips) {
      const btn = document.createElement('button');
      btn.className = 'dlg-btn dlg-chip' + (c.cls ? ` ${c.cls}` : '');
      btn.dataset.chipTag = tag;
      btn.textContent = c.label;
      // C7: a chip that cannot be taken says why on its hover line
      if (c.hint) btn.title = c.hint;
      if (c.disabled) btn.disabled = true;
      btn.addEventListener('click', () => c.onPick());
      this.chips.appendChild(btn);
    }
    if (chips.length) this.chips.style.display = '';
  }

  hasTaggedChips(tag: string): boolean {
    return this.chips.querySelector(`[data-chip-tag="${tag}"]`) !== null;
  }

  clearTaggedChips(tag: string): void {
    this.taggedGroups.delete(tag);
    for (const el of Array.from(this.chips.querySelectorAll(`[data-chip-tag="${tag}"]`))) el.remove();
    if (!this.chips.children.length) this.chips.style.display = 'none';
  }

  /**
   * THE SITTING, ON SCREEN.
   *
   * A council was a parley with different rules and no face — the question on
   * the floor, the division, and the verdict all lived on the server and were
   * rendered nowhere, so the lord argued a matter out and never saw it put,
   * counted, or carried. This is that state, above the input, for as long as
   * a sitting is live.
   *
   * `null` hides the strip (no council sits). Idempotent: called after every
   * turn with the whole state, and it rebuilds rather than diffing — the row
   * is a dozen nodes and a rewrite is cheaper than the bookkeeping.
   */
  /**
   * ASK FOR A LINE OF TEXT, IN THE WORLD'S OWN FACE.
   *
   * The motion box was `window.prompt` — a browser chrome dialog with the
   * page's URL in it, dropped over a 1066 hall. It also blocks the whole
   * renderer thread while it is open, which stops the wisps mid-drift.
   *
   * Resolves with the typed string, or null if the lord thought better of it.
   */
  askText(opts: {
    title: string;
    hint?: string;
    value?: string;
    placeholder?: string;
    confirm?: string;
  }): Promise<string | null> {
    return new Promise((resolve) => {
      const veil = document.createElement('div');
      veil.className = 'dlg-modal-veil';
      const box = document.createElement('div');
      box.className = 'dlg-modal';

      const h = document.createElement('div');
      h.className = 'dlg-modal-title';
      h.textContent = opts.title;
      box.appendChild(h);

      if (opts.hint) {
        const hint = document.createElement('div');
        hint.className = 'dlg-modal-hint';
        hint.textContent = opts.hint;
        box.appendChild(hint);
      }

      const field = document.createElement('textarea');
      field.className = 'dlg-modal-field';
      field.rows = 3;
      field.value = opts.value ?? '';
      field.placeholder = opts.placeholder ?? '';
      box.appendChild(field);
      // The lord's body speaks before he does: a council motion or any other
      // free text typed here goes through the editor when he is in a state,
      // so the standing warning sits above the field (hidden when he is not).
      const warn = mountEditorWarning(box, { before: field });

      const row = document.createElement('div');
      row.className = 'dlg-modal-acts';
      const cancel = document.createElement('button');
      cancel.className = 'dlg-btn dlg-chip';
      cancel.textContent = 'Never mind';
      const ok = document.createElement('button');
      ok.className = 'dlg-btn dlg-chip dlg-modal-ok';
      ok.textContent = opts.confirm ?? 'Put it';
      row.append(cancel, ok);
      box.appendChild(row);
      veil.appendChild(box);

      let done = false;
      const close = (val: string | null): void => {
        if (done) return;
        done = true;
        window.removeEventListener('keydown', onKey, true);
        warn.destroy();
        veil.remove();
        resolve(val);
      };
      // Capture phase: the tiers bind Escape for the pause menu and the parley
      // close, and a modal that let those through would vanish AND close the
      // conversation underneath it.
      const onKey = (e: KeyboardEvent): void => {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          close(null);
        } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
          e.preventDefault();
          e.stopPropagation();
          close(field.value);
        }
      };
      window.addEventListener('keydown', onKey, true);
      cancel.addEventListener('click', () => close(null));
      ok.addEventListener('click', () => close(field.value));
      veil.addEventListener('click', (e) => {
        if (e.target === veil) close(null);
      });

      // Inside #ui, which carries the UI-scale zoom: on <body> the box drew at
      // 1x (bug inbox 10-21 scaling sweep). True modal veil: sits at fixed
      // z-index: 70 in theme.css above the zFloat band (never enrolled in
      // zFloat, so clicking the parley cannot lift it over the modal).
      (document.getElementById('ui') ?? document.body).appendChild(veil);
      field.focus();
      field.select();
    });
  }

  /**
   * OPEN THE DIVISION — the board, before a single hand has gone up.
   *
   * Returns a live handle: `vote()` adds each councillor as their answer
   * arrives, `close()` stamps the count. The poll is one model call per soul
   * and takes real seconds, and this is what those seconds are FOR — the table
   * declaring itself one voice at a time, with the count moving as you watch.
   * A spinner over the same wait would be the same cost and none of the drama.
   */
  openDivision(motion: string, chairName: string, expected: number): {
    vote(v: { cid?: string; name: string; vote: string | null; why: string; silent: boolean }): void;
    close(d: { standing: string; tally: { for: number; against: number; abstain: number };
               tied: boolean; unrecorded: number; awaiting_ratification?: boolean }): void;
  } {
    const wrap = document.createElement('div');
    wrap.className = 'dlg-division dlg-division-live';

    const q = document.createElement('div');
    q.className = 'dlg-division-q';
    q.textContent = `“${motion}”`;
    wrap.appendChild(q);

    const call = document.createElement('div');
    call.className = 'dlg-division-call';
    call.textContent = `${chairName}: “All those in favour — raise your hands.”`;
    wrap.appendChild(call);

    const hands = document.createElement('div');
    hands.className = 'dlg-division-hands';
    wrap.appendChild(hands);

    const running = document.createElement('div');
    running.className = 'dlg-division-running';
    const counts = { for: 0, against: 0, abstain: 0, silent: 0 };
    const paint = (): void => {
      running.textContent =
        `${counts.for} for · ${counts.against} against`
        + (counts.abstain ? ` · ${counts.abstain} abstaining` : '')
        + ` · ${Math.max(0, expected - counts.for - counts.against
          - counts.abstain - counts.silent)} yet to answer`;
    };
    paint();
    wrap.appendChild(running);

    this.log.appendChild(wrap);
    this.log.scrollTop = this.log.scrollHeight;
    // THE DIVISION IN THE CHAMBER (C5f review): the strip shows the table
    // dividing (no step to press mid-count) until the count's own state
    // lands, and the chamber's transcript and seats follow the hands.
    const cst = this.councilStateData;
    if (cst) this.setCouncil({ ...cst, phase: 'dividing' }, this.councilVerbs ?? undefined);
    this.chamber?.hear('', `${q.textContent} ${call.textContent}`, 'narration');

    return {
      vote: (v): void => {
        const row = document.createElement('div');
        const key = (v.vote ?? '') as 'for' | 'against' | 'abstain' | '';
        row.className = 'dlg-division-hand'
          + (key ? ` dlg-division-hand-${key}` : ' dlg-division-hand-silent');
        const mark = v.silent || !key
          ? '·' : key === 'for' ? '✋' : key === 'against' ? '✋' : '—';
        const said = v.silent
          ? 'says nothing'
          : key === 'abstain' ? 'raises no hand' : key;
        row.textContent = `${mark} ${v.name} — ${said}`
          + (v.why ? `  “${v.why}”` : '');
        hands.appendChild(row);
        this.chamber?.handUp(v.cid ?? '', v.silent || !key ? 'abstain' : key, row.textContent ?? '');
        if (v.silent || !key) counts.silent += 1;
        else counts[key] += 1;
        paint();
        this.log.scrollTop = this.log.scrollHeight;
      },
      close: (d): void => {
        wrap.classList.remove('dlg-division-live');
        wrap.classList.add(`dlg-division-${d.tied ? 'tied' : d.standing}`);
        running.remove();
        const verdict = document.createElement('div');
        verdict.className = 'dlg-division-verdict';
        const tail = d.awaiting_ratification ? ' — awaiting your word.' : '.';
        verdict.textContent = d.tied
          ? `The table is EVEN — ${d.tally.for} all. The question stands.`
          : d.standing === 'carried'
            ? `CARRIED — ${d.tally.for} for, ${d.tally.against} against${tail}`
            : `REJECTED — ${d.tally.against} against, ${d.tally.for} for${tail}`;
        wrap.appendChild(verdict);
        this.chamber?.hear('', verdict.textContent ?? '', 'narration');
        if (d.unrecorded > 0) {
          const quiet = document.createElement('div');
          quiet.className = 'dlg-division-quiet';
          quiet.textContent = `${d.unrecorded} gave no answer at all.`;
          wrap.appendChild(quiet);
          this.chamber?.hear('', quiet.textContent, 'narration');
        }
        this.log.scrollTop = this.log.scrollHeight;
      },
    };
  }

  /**
   * THE HANDS GOING UP, ALL AT ONCE — the non-streaming form, kept for the
   * one-shot division a background council uses.
   */
  showDivision(d: {
    motion: string;
    standing: string;
    tally: { for: number; against: number; abstain: number };
    tied: boolean;
    chair: { name: string };
    yeas: string[];
    nays: string[];
    abstained: string[];
    verdict: string;
  }): void {
    const wrap = document.createElement('div');
    wrap.className = `dlg-division dlg-division-${d.tied ? 'tied' : d.standing}`;

    const q = document.createElement('div');
    q.className = 'dlg-division-q';
    q.textContent = `“${d.motion}”`;
    wrap.appendChild(q);

    const side = (
      label: string, names: string[], cls: string,
    ): HTMLElement => {
      const r = document.createElement('div');
      r.className = `dlg-division-side dlg-division-${cls}`;
      const l = document.createElement('span');
      l.className = 'dlg-division-label';
      l.textContent = label;
      const n = document.createElement('span');
      n.className = 'dlg-division-names';
      n.textContent = names.length ? names.join(', ') : '—';
      const c = document.createElement('span');
      c.className = 'dlg-division-count';
      c.textContent = String(names.length);
      r.append(l, n, c);
      return r;
    };

    wrap.appendChild(side('Yeas, hands up', d.yeas, 'yea'));
    wrap.appendChild(side('Nays, hands up', d.nays, 'nay'));
    if (d.abstained.length) {
      wrap.appendChild(side('Hands down', d.abstained, 'abstain'));
    }

    const verdict = document.createElement('div');
    verdict.className = 'dlg-division-verdict';
    verdict.textContent = d.tied
      ? `The table is even — ${d.tally.for} all.`
      : d.standing === 'carried'
        ? `CARRIED — ${d.tally.for} for, ${d.tally.against} against.`
        : `REJECTED — ${d.tally.against} against, ${d.tally.for} for.`;
    wrap.appendChild(verdict);

    this.log.appendChild(wrap);
    this.log.scrollTop = this.log.scrollHeight;
  }

  /**
   * THE LORD'S MOOT STRIP (Crimes & Punishment C5a): the called case's header
   * line, "The court proceeds", the judge's chips (only when `court_role` is
   * 'judge' - the server also gates them) and Adjourn. The council's twin, in
   * the same strip style; `null` hides it. The buttons are disabled while a
   * beat generates (one model turn can take a while). CASES C5i: an ONLOOKER
   * at his Justice's moot gets "Go on" (onProceed) and "Leave the hall"
   * (onLeave), never a doom; and every live moot state feeds the hearing
   * window, which borrows this strip while it stands up (placeCourtStrip).
   */
  setCourt(
    state: MootState | null,
    verbs?: {
      onProceed: () => Promise<void>;
      onDoom: (verb: string) => Promise<void>;
      onAdjourn: () => Promise<void>;
      onLeave?: () => Promise<void>;
    },
  ): void {
    this.courtState = state?.live ? state : null;
    this.courtVerbs = this.courtState ? (verbs ?? this.courtVerbs) : null;
    if (!this.courtState) {
      this.hearing?.rise(); // the court rose (or the box closed): the strip comes home
      this.court.replaceChildren();
      this.court.style.display = 'none';
      this.courtBusy = false;
      if (this.kicker.textContent === COURT_KICKER
          || this.kicker.textContent === SHIRE_KICKER
          || this.kicker.textContent === CHURCH_KICKER) this.kicker.textContent = 'Parley';
      // The council strip is not drawing: the header goes back to a talk's.
      if (!this.council || this.council.style.display === 'none') {
        this.leaveBtn.textContent = LEAVE_LABEL;
        this.leaveBtn.title = '';
        this.root.classList.remove('folio-council');
      }
      return;
    }
    if (this.mode === 'parley') {
      const k = (state as { kind?: string } | null)?.kind;
      this.kicker.textContent = k === 'shire' ? SHIRE_KICKER : k === 'church_court' ? CHURCH_KICKER : COURT_KICKER;
    }
    // Take Leave of a moot only EXCUSES the judge (it rises on its own clock).
    this.leaveBtn.textContent = EXCUSE_LABEL;
    this.leaveBtn.title = '';
    this.root.classList.add('folio-council');
    this.renderCourt();
    // THE MOOT HEARING (cases C5i): opened as a hearing goes live (folded
    // while the talk is set aside), fed every state after. The shire is the
    // doomsmen's vote, not a hearing: it keeps the strip above the pen.
    if (this.courtState.kind === 'shire') this.hearing?.rise();
    else this.hearing?.feed(this.courtState, this.state === 'open');
  }

  /** THE MOOT HEARING WINDOW (cases C5i), mounted by UIOverlay: setCourt
   *  feeds it every live state; while it stands up it holds the court strip
   *  and the cast rail stands down (its "Before the court" is the cast).
   *  `hearingWasUp`: it was up when the talk was set aside. */
  private hearing: MootHearingWindow | null = null;
  private hearingWasUp = false;

  setHearing(w: MootHearingWindow): void {
    this.hearing = w;
    w.setSide(this.side === 'left');
    w.onArm = (t): void => this.armCaseChip(t); // a topic question, a press, a put-to
    w.onAddress = (cid): void => this.setAddressee(cid);
    w.onWant = (): void => this.restore(); // a talk set aside comes back with it
    w.onUp = (up): void => this.placeCourtStrip(up);
  }

  /** The court strip goes where the hearing is shown: into the window while
   *  it stands up (the same buttons, the same busy law), back above the pen
   *  when it folds or the court rises. */
  private placeCourtStrip(up: boolean): void {
    const host = up ? this.hearing?.stepsHost() ?? null : null;
    // ONE WINDOW IN THE DOCK (AFK-1129), as the chamber has it: the hearing
    // standing up shuts the Matters page, which shares its place.
    if (host) this.mattersWin?.closeDocked();
    if (host) {
      if (this.court.parentElement !== host) host.appendChild(this.court);
    } else if (this.court.parentElement !== this.root) {
      this.root.insertBefore(this.court, this.swearing);
    }
    this.rail.root.classList.toggle('pr-hearing', !!host);
    this.hearing?.stepPast(this.rail.root.offsetWidth);
    // The window sits BESIDE the talk: the pen keeps the keyboard.
    if (host && this.state === 'open') this.input.focus({ preventScroll: true });
  }

  /** The talk set aside (true) or brought back: the hearing folds with it,
   *  and is lifted again only if it was up. */
  private setHearingAside(aside: boolean): void {
    if (aside) {
      this.hearingWasUp = !!this.hearing?.isUp();
      this.hearing?.fold();
      return;
    }
    if (this.hearingWasUp) this.hearing?.lift();
    this.hearingWasUp = false;
  }

  /** The hall, the To chip and the asking chip armed, told to the hearing on
   *  every chips-row redraw (its soul's questions and the file's press follow
   *  whom the line goes to). */
  private syncHearing(): void {
    if (!this.hearing) return;
    const t = this.armedTokens.find((x) => isCaseChip(x) || x.verb === 'ask_matter');
    const armed = !t ? '' : t.verb === 'ask_matter' ? `ask_matter|${t.case_id ?? ''}|${t.topic ?? ''}`
      : `${t.verb}|${t.case_id ?? ''}|${t.item_key ?? ''}|${t.evidence_key ?? ''}`;
    this.hearing.setTalk(this.mode === 'parley' ? this.memberList : [], this.offersTarget(), armed);
  }

  /** A court beat about to be played (InteriorTier): the hearing learns the
   *  part each soul was called to speak in (the queue's role) and reads the
   *  beat's lines for an oath that broke at the call. */
  noteCourtBeat(b: MootBeat): void {
    if (!this.hearing) return;
    const spoke = (b.turns?.length ? b.turns : [b]).flatMap((t) =>
      (t.turn?.winner_id && t.role ? [{ cid: t.turn.winner_id, role: t.role }] : []));
    this.hearing.beat(spoke, [...(b.case_notes ?? []), ...(b.narrations ?? [])]);
  }

  /** The header's "Excuse yourself" for an ONLOOKER at his Justice's moot
   *  (cases C5i) is the strip's "Leave the hall" - the moot leave, under the
   *  same busy law - so he has one way out. False for anyone else (a judge is
   *  excused by the talk's own leave). */
  private leaveTheHall(): boolean {
    const st = this.courtState;
    const leave = this.courtVerbs?.onLeave;
    if (!st || !leave || st.kind === 'shire' || st.court_role === 'judge' || !st.can_leave) return false;
    if (this.courtBusy) return true;
    this.courtBusy = true;
    this.renderCourt();
    void leave().finally(() => {
      this.courtBusy = false;
      if (this.courtState) this.renderCourt();
    });
    return true;
  }

  private renderCourt(): void {
    const state = this.courtState;
    this.court.replaceChildren();
    if (!state) {
      this.court.style.display = 'none';
      return;
    }
    this.court.style.display = '';
    const verbs = this.courtVerbs;
    // The moot's strip drives for its judge. THE SHIRE (C7) has no judge: the
    // lord is a doomsman / the accuser / the accused / a witness, and the
    // strip drives for him in any of those parts (the server gates the votes).
    const shire = state.kind === 'shire';
    const church = (state as { kind?: string }).kind === 'church_court';
    const judge = shire ? state.court_role !== 'spectator' : church ? true : state.court_role === 'judge';
    const line = document.createElement('div');
    line.className = 'council-line court-case';
    const c = state.case;
    if (c) {
      // The council's own line, word for word in type: the matter in italics
      // (the motion's place), the two parties in the tally's quiet voice, and
      // the severity as a mark in the standing's small caps.
      const head = document.createElement('span');
      head.className = 'council-motion court-case-head';
      head.textContent = `The matter of the ${c.crime_word}`;
      line.appendChild(head);
      const who = document.createElement('span');
      who.className = 'council-tally';
      who.textContent = c.accuser
        ? ` — ${c.accuser} against ${c.accused || 'the accused'}`
        : ` — against ${c.accused || 'the accused'}`;
      line.appendChild(who);
      const mark = document.createElement('span');
      mark.className = 'council-standing court-sev';
      mark.title = `Severity ${c.severity} of 10`;
      mark.setAttribute('aria-label', `Severity ${c.severity} of 10`);
      const pips = Math.max(1, Math.min(5, Math.ceil((c.severity || 0) / 2)));
      mark.append(' · ');
      for (let i = 0; i < 5; i++) {
        const pip = document.createElement('span');
        pip.className = i < pips ? 'court-pip court-pip-on' : 'court-pip';
        mark.appendChild(pip);
      }
      line.appendChild(mark);
      if (state.remaining) {
        const more = document.createElement('span');
        more.className = 'council-tally';
        more.textContent = ` · ${state.remaining} more to hear`;
        line.appendChild(more);
      }
      if (state.presiding?.name) {
        const by = document.createElement('span'); // CASES C5i: his Justice holds the court
        by.className = 'council-tally';
        by.textContent = ` · ${state.presiding.name} presides`;
        line.appendChild(by);
      }
    } else {
      line.classList.add('council-nomotion');
      line.textContent = `${state.chair?.name || 'The chair'} holds the court. `
        + 'Every matter set for hearing has been heard.';
    }
    this.court.appendChild(line);
    // CASES C5i: an ONLOOKER at his Justice's moot has acts of his own (below).
    const onlooker = !judge && !shire && !!state.can_leave;
    if (!verbs || (!judge && !onlooker)) return;

    const row = document.createElement('div');
    row.className = 'council-acts court-acts';
    const btn = (label: string, title: string, fn: () => Promise<void>, cls = ''): HTMLButtonElement => {
      const b = document.createElement('button');
      b.className = `dlg-btn dlg-chip ${cls}`.trim();
      b.textContent = label;
      b.title = title;
      b.disabled = this.courtBusy;
      b.addEventListener('click', () => {
        if (this.courtBusy) return;
        this.courtBusy = true;
        this.renderCourt();            // grey every button while it runs
        void fn().finally(() => {
          this.courtBusy = false;
          if (this.courtState) this.renderCourt();
        });
      });
      return b;
    };
    if (onlooker) {
      // He watches; the presiding Justice drives: "Go on" asks the next soul
      // called (past the last, the Justice gives the doom) - never a doom chip.
      const judgeName = state.presiding?.name || 'Your Justice';
      if (c) {
        row.appendChild(btn(
          'Go on',
          state.awaiting_doom
            ? `${judgeName} gives the court's doom on this matter`
            : 'The next soul called on this matter speaks',
          () => verbs.onProceed(),
          'council-divide',
        ));
      }
      if (verbs.onLeave) {
        const leave = verbs.onLeave;
        row.appendChild(btn(
          'Leave the hall',
          `Go when you like: ${judgeName} settles what is left without you`,
          () => leave(),
          'council-close',
        ));
      }
      this.court.appendChild(row);
      return;
    }
    // FR8a C1: he presides but gave this matter to a stand-in (`presiding` names them only then, for the
    // judge): no doom chip rides; "Go on" asks the stand-in for the doom once the hearing is done.
    const standIn = state.presiding?.name || '';
    if (c && standIn && state.awaiting_doom) {
      row.appendChild(btn(
        'Go on',
        `${standIn} gives the court's doom on this matter`,
        () => verbs.onProceed(),
        'council-divide',
      ));
    } else if (c && !state.awaiting_doom) {
      row.appendChild(btn(
        'The court proceeds',
        'The next soul called on this matter speaks',
        () => verbs.onProceed(),
        'council-divide',
      ));
    }
    let thinNote = '';
    if (c) {
      for (const chip of state.chips ?? []) {
        if (chip.kind === 'adjourn') continue;
        const trial = chip.verb === 'vote_trial';
        const thinWarn = chip.thin_proof ? (chip.warning || 'Thin proof: the hall will question a doom here.') : '';
        if (thinWarn && !thinNote) thinNote = thinWarn;
        const cls = chip.kind === 'next_week'
          ? ''
          : chip.thin_proof ? 'council-decree council-overrule' : 'council-decree';
        const b = btn(
          chip.label,
          thinWarn || (trial
            ? 'Refuse the doomsmen: you fight your accuser, or their champion, and the field settles the matter'
            : chip.kind === 'next_week'
              ? 'Put the matter off to the next moot'
              : shire
                ? 'Cast your voice: the doomsmen vote and the sheriff pronounces'
                : church
                  ? 'Speak before the church court or hear its ecclesiastical doom'
                  : 'Speak this doom on the accused'),
          () => verbs.onDoom(chip.verb),
          cls,
        );
        if (chip.thin_proof) b.dataset.thinProof = '1';
        row.appendChild(b);
      }
    }
    if (!shire && !church) {
      row.appendChild(btn(
        'Adjourn the moot',
        'Rise the court: the Chancellor dooms what is left and the hall is theirs again',
        () => verbs.onAdjourn(),
        'council-close',
      ));
    } else if (church && verbs.onLeave) {
      const leave = verbs.onLeave;
      row.appendChild(btn('Leave the court', 'Step out of the ecclesiastical court', () => leave(), 'council-close'));
    }
    if (thinNote) {
      const warn = document.createElement('div');
      warn.className = 'council-tally court-thin-warn';
      warn.textContent = thinNote;
      this.court.appendChild(warn);
    }
    this.court.appendChild(row);
  }

  /**
   * THE SWEARING OF FEALTY (Epic A, A9): the moot's twin strip. The line says
   * who stands before the lord and how many are still to come; the verbs are
   * "Call the next to swear", the lord's answer to the oath just given (bid
   * them rise - or, to a refusal, have them seized or let them go) and the end
   * of the swearing. `null` hides it; buttons grey while a beat generates.
   */
  setSwearing(
    state: SwearingState | null,
    verbs?: {
      onProceed: () => Promise<void>;
      onAnswer: (choice: 'raise' | 'seize' | 'release') => Promise<void>;
      onClose: () => Promise<void>;
    },
  ): void {
    this.swearingState = state?.live ? state : null;
    this.swearingVerbs = this.swearingState ? (verbs ?? this.swearingVerbs) : null;
    if (!this.swearingState) {
      this.swearing.replaceChildren();
      this.swearing.style.display = 'none';
      this.swearingBusy = false;
      if (this.kicker.textContent === SWEARING_KICKER
          || this.kicker.textContent === CORONATION_KICKER) this.kicker.textContent = 'Parley';
      return;
    }
    if (this.mode === 'parley') {
      this.kicker.textContent = state?.type === 'coronation' ? CORONATION_KICKER : SWEARING_KICKER;
    }
    this.renderSwearing();
  }

  private renderSwearing(): void {
    const state = this.swearingState;
    this.swearing.replaceChildren();
    if (!state) {
      this.swearing.style.display = 'none';
      return;
    }
    this.swearing.style.display = '';
    const roster = state.roster ?? [];
    const nameOf = (v: SwearingState['lord']): string =>
      (typeof v === 'string' ? v : v?.name) ?? '';
    const current = roster.find((m) => m.cid === state.current) ?? null;
    const awaiting = !!(current && current.verdict && !current.answered);
    const toCome = roster.filter((m) => !m.verdict).length;
    const sworn = roster.filter((m) => m.verdict === 'sworn' || m.verdict === 'grudging').length;
    const refused = roster.filter((m) => m.verdict === 'refused').length;

    const line = document.createElement('div');
    line.className = 'council-line swearing-line';
    const head = document.createElement('span');
    head.className = 'council-motion';
    head.textContent = current
      ? `${current.name} stands before you`
      : state.type === 'coronation' ? 'The crowning, and the oaths' : 'The swearing of fealty';
    line.appendChild(head);
    const tally = document.createElement('span');
    tally.className = 'council-tally';
    const bits = [`${sworn} sworn`];
    if (refused) bits.push(`${refused} refused`);
    if (toCome) bits.push(`${toCome} to come`);
    tally.textContent = ` — ${bits.join(' · ')}`;
    line.appendChild(tally);
    const regent = nameOf(state.regent ?? null);
    if (regent) {
      const r = document.createElement('span');
      r.className = 'council-standing';
      r.textContent = ` · ${regent} at your side`;
      line.appendChild(r);
    }
    this.swearing.appendChild(line);

    const verbs = this.swearingVerbs;
    if (!verbs) return;
    const row = document.createElement('div');
    row.className = 'council-acts swearing-acts';
    const btn = (label: string, title: string, fn: () => Promise<void>, cls = ''): HTMLButtonElement => {
      const b = document.createElement('button');
      b.className = `dlg-btn dlg-chip ${cls}`.trim();
      b.textContent = label;
      b.title = title;
      b.disabled = this.swearingBusy;
      b.addEventListener('click', () => {
        if (this.swearingBusy) return;
        this.swearingBusy = true;
        this.renderSwearing();
        void fn().finally(() => {
          this.swearingBusy = false;
          if (this.swearingState) this.renderSwearing();
        });
      });
      return b;
    };
    if (awaiting && current) {
      if (current.verdict === 'refused') {
        row.appendChild(btn('Have them seized', `The guards take ${current.name}`,
          () => verbs.onAnswer('seize'), 'council-decree'));
        row.appendChild(btn('Let them go', `${current.name} walks out; the grudge stands`,
          () => verbs.onAnswer('release')));
      } else {
        row.appendChild(btn('Bid them rise', current.verdict === 'delay'
          ? `Grant ${current.name} leave to swear another day`
          : `Accept ${current.name}'s oath`,
        () => verbs.onAnswer('raise'), 'council-decree'));
      }
    } else if (toCome) {
      row.appendChild(btn('Call the next to swear', 'The next soul comes forward and speaks',
        () => verbs.onProceed(), 'council-divide'));
    }
    row.appendChild(btn(
      toCome ? 'End the swearing' : 'The swearing is done',
      toCome ? 'Close the hall: the rest swear by letter' : 'Close the hall',
      () => verbs.onClose(), 'council-close',
    ));
    this.swearing.appendChild(row);
  }

  /** Reuse .dlg-swearing formal strip for staged Wedding & Liege-Hall Homage beats. */
  setRiteStrip(spec: { kind: 'wedding' | 'homage'; kicker: string; title: string; detail?: string; actions: { label: string; title: string; cls?: string; run: () => Promise<void> }[] } | null): void {
    this.riteStrip = spec;
    if (!spec) {
      if (!this.swearingState) { this.swearing.replaceChildren(); this.swearing.style.display = 'none'; this.swearingBusy = false; if (this.kicker.textContent === 'The Wedding' || this.kicker.textContent === 'Liege Homage') this.kicker.textContent = 'Parley'; }
      return;
    }
    this.swearingState = null; if (this.mode === 'parley') this.kicker.textContent = spec.kicker; this.renderRiteStrip();
  }
  private renderRiteStrip(): void {
    const spec = this.riteStrip; this.swearing.replaceChildren();
    if (!spec) { this.swearing.style.display = 'none'; return; }
    this.swearing.style.display = '';
    const line = document.createElement('div'); line.className = 'council-line swearing-line';
    const head = document.createElement('span'); head.className = 'council-motion'; head.textContent = spec.title; line.appendChild(head);
    if (spec.detail) { const d = document.createElement('span'); d.className = 'council-tally'; d.textContent = ` — ${spec.detail}`; line.appendChild(d); }
    this.swearing.appendChild(line);
    const row = document.createElement('div'); row.className = 'council-acts swearing-acts';
    for (const act of spec.actions) {
      const b = document.createElement('button'); b.className = `dlg-btn dlg-chip ${act.cls ?? ''}`.trim(); b.textContent = act.label; b.title = act.title; b.disabled = this.swearingBusy;
      b.addEventListener('click', () => { if (this.swearingBusy) return; this.swearingBusy = true; this.renderRiteStrip(); void act.run().finally(() => { this.swearingBusy = false; if (this.riteStrip) this.renderRiteStrip(); }); });
      row.appendChild(b);
    }
    this.swearing.appendChild(row);
  }

  /** The chair's timing hint from the last turn ('move_motion' | 'divide'). */
  setCouncilHint(hint: string | null | undefined): void {
    this.councilHint = hint ?? null;
  }

  /** True while a formal council sitting strip is live (never true for moot/court). */
  private isCouncilLive(): boolean {
    return this.councilVerbs != null || !!this.councilStateData?.live;
  }

  /** Fold or expand non-council deed tabs (Action, Body, Offer, Attempt, Command)
   *  behind the compact "Actions ▸" toggle during formal council. */
  private setCouncilActionsExpanded(open: boolean): void {
    this.councilActionsExpanded = open;
    if (this.tabs) {
      this.tabs.classList.toggle('council-actions-open', open);
    }
    if (this.actionsToggleBtn) {
      this.actionsToggleBtn.textContent = open ? 'Actions ▾' : 'Actions ▸';
      this.actionsToggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    if (!open && this.activeTab && COUNCIL_FOLDED_TABS.has(this.activeTab)) {
      this.toggleTab(null);
    }
  }

  /** Update the council strip from a fresh server state while preserving the
   *  existing tier verbs (used by parley.ts after ratify/decree/next_matter). */
  updateCouncilState(state: CouncilStatePayload | null): void {
    if (!state || !state.live || state.at_board === false || state.mode === 'court') {
      this.setCouncil(null);
      return;
    }
    this.setCouncil(state, this.councilVerbs ?? undefined);
  }

  setCouncil(
    state: CouncilStatePayload | null,
    verbs?: {
      onMotion: () => void;
      // The five chip verbs resolve when their act is done, so a council chip
      // sent with a line (runCouncilChip) can hold the box until it lands.
      onAdjourn: () => Promise<void>;
      onDivision: () => Promise<void>;
      onDecree: (carry: boolean) => Promise<void>;
      onChairMotion: () => Promise<void>;
      /** The lord's word over the LAST counted division, once the motion is
       *  off the floor (`state.last_counted`). */
      onOverrule?: (carry: boolean) => Promise<void>;
    },
  ): void {
    // THE LORD'S MOOT IS NOT A COUNCIL (C5a): a court-mode register draws no
    // council strip - no division, no decree, no overrule. Its own strip is
    // setCourt.
    const st = state?.mode === 'court' ? null : state;
    const wasLive = this.isCouncilLive();
    this.council.replaceChildren();
    this.councilVerbs = st?.live ? (verbs ?? null) : null;
    this.councilStateData = st?.live ? st : null;
    this.dropStaleCouncilChip(st);
    if (!st?.live) {
      this.council.style.display = 'none';
      this.councilHint = null;
      this.lastCouncilPhase = null;
      this.councilChooserOpen = null;
      this.councilCourse = null;
      this.councilWithdrawBusy = false;
      this.leadOffer = null;   // the sitting rose: no urging outlives it
      this.chamber?.rise();    // ...nor its chamber (cases C5f): the strip comes home
      this.root.classList.remove('folio-council-live');
      this.setCouncilActionsExpanded(false);
      if (this.kicker.textContent === COUNCIL_KICKER) {
        this.kicker.textContent = 'Parley';
      }
      // ...unless the lord's MOOT is what is sitting: its header is its own.
      if (!this.courtState?.live) {
        this.leaveBtn.textContent = LEAVE_LABEL;
        this.leaveBtn.title = '';
        this.root.classList.remove('folio-council');
      }
      if (wasLive) this.renderNewsChips();
      this.syncComposerChrome();
      return;
    }
    this.council.style.display = '';
    // THE COUNCIL CHAMBER (cases C5f): opened as the sitting goes live (folded
    // while the talk is set aside), fed every state after; it borrows this
    // strip while it stands up (placeCouncilStrip). An ended talk holds none.
    if (this._ended) this.chamber?.rise();
    else this.chamber?.feed(st, !!verbs, this.state === 'open');
    // A strip button pressed in the chamber was just redrawn away: the pen keeps the keyboard.
    if (this.chamber?.isUp() && this.state === 'open' && document.activeElement === document.body) {
      this.input.focus({ preventScroll: true });
    }
    if (this.mode === 'parley') this.kicker.textContent = COUNCIL_KICKER;
    // STEP OUT vs CLOSE COUNCIL: header leaves the hall while council sits on;
    // the strip's "Close council" ends the sitting and dismisses everyone.
    this.leaveBtn.textContent = STEP_OUT_LABEL;
    this.leaveBtn.title = STEP_OUT_TITLE;
    this.root.classList.add('folio-council', 'folio-council-live');
    if (!wasLive) {
      // Fold non-council deed tabs by default on entering formal council and
      // hide any pending household news chips so off-topic gossip cannot derail.
      this.setCouncilActionsExpanded(false);
      this.renderNewsChips();
    }

    const rawPhase = st.phase || (st.motion ? 'debate' : 'matter');
    if (rawPhase !== this.lastCouncilPhase) {
      this.councilChooserOpen = null;
      this.councilCourse = null;
      this.lastCouncilPhase = rawPhase;
    }
    // a course picked on another matter, or one no longer open on this one, is gone
    const courseMatter = st.matter_id || st.matter_card?.id || '';
    if (this.councilCourse && (this.councilCourse.matter !== courseMatter || !this.councilChooserOpen
        || !(st.matter_choices ?? []).some((c) => (c as CourseChoice).course === this.councilCourse?.course))) {
      this.councilCourse = null;
    }

    // An item set aside to a later sitting (cases C5f: the agenda is the
    // sitting's real queue now, deferred rows included) is not waiting.
    const waitingAgenda = (st.agenda ?? []).filter((a) => !a.on_floor && !((a.deferred_until ?? 0) > 0));
    const agendaCount = typeof st.agenda_count === 'number'
      ? st.agenda_count
      : waitingAgenda.length;
    const activeMatterId = st.matter_id || st.matter_card?.id || '';
    const choices = (st.matter_choices ?? []).filter((c) => c && c.label);
    const gates = councilGates(st);
    const lastCount = councilLastCount(st);
    const chair = st.chair?.name || 'The chair';
    // CASES C5b: an urging holds only on its own matter, while it is still
    // discussed (Steps 1-2) and the course is still open - never into the
    // next matter, a vote, or a settled one.
    const lead = this.leadOffer;
    if (lead && (rawPhase !== 'matter' || !gates.decree_so || !lead.matter_id
        || (lead.matter_id !== st.matter_id && lead.matter_id !== st.matter_card?.id)
        || (choices.length > 0 && !choices.some((c) => c.id === lead.choice_id)))) {
      this.leadOffer = null;
    }
    const urged = this.leadOffer;

    // --- Compact Step Pill Header ----------------------------------------
    const head = document.createElement('div');
    head.className = 'council-head';
    const stepPill = document.createElement('span');
    let stepText = 'STEP 1–2 · DISCUSSION';
    let stepMod = 'council-step-matter';
    if (rawPhase === 'dividing') {
      stepText = 'STEP 3 · VOTING';
      stepMod = 'council-step-debate';
    } else if (rawPhase === 'debate') {
      stepText = 'STEP 3 · PUT TO A VOTE';
      stepMod = 'council-step-debate';
    } else if (rawPhase === 'counted_pending') {
      stepText = 'STEP 4 · VOTE COUNTED';
      stepMod = 'council-step-pending';
    } else if (rawPhase === 'between_matters' || rawPhase === 'counted') {
      stepText = 'STEP 5 · NEXT MATTER';
      stepMod = 'council-step-between';
    }
    stepPill.className = `council-step-pill ${stepMod}`;
    stepPill.textContent = stepText;
    head.appendChild(stepPill);

    if (rawPhase === 'matter' && agendaCount > 0) {
      const agPill = document.createElement('span');
      agPill.className = 'council-agenda-pill';
      agPill.textContent = `Agenda: ${agendaCount} more waiting`;
      agPill.title = 'Queued matters waiting for Step 5 once this matter is settled';
      head.appendChild(agPill);
    } else if (st.chair?.name) {
      const chTag = document.createElement('span');
      chTag.className = 'council-chair-tag';
      chTag.textContent = `Chair: ${st.chair.name}`;
      head.appendChild(chTag);
    }
    this.council.appendChild(head);

    // Helper for strip buttons (all step actions arm a chip over the pen).
    const btn = (
      label: string, title: string, fn: () => void, cls = '', actTag?: string,
    ): HTMLButtonElement => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = `dlg-btn dlg-chip ${cls}`.trim();
      b.textContent = label;
      b.title = title;
      if (actTag) b.dataset.councilAct = actTag;
      b.addEventListener('click', fn);
      return b;
    };

    const repaint = (): void => this.setCouncil(st, verbs);
    const armCouncil = (
      act: CouncilAct,
      opts?: Parameters<typeof councilToken>[2],
    ): void => {
      this.councilChooserOpen = null;
      this.councilCourse = null;
      this.armToken(councilToken(act, st, opts));
      repaint();
    };

    // --- Phase Bodies & Guided Buttons -----------------------------------
    if (rawPhase === 'matter') {
      // STEPS 1–2: DISCUSSION
      const facts = (st.matter_facts ?? [])
        .map((f) => String(f ?? '').trim())
        .filter(Boolean)
        .slice(0, 4);
      const matterTitle = (st.matter_card?.line || st.matter || '').trim();
      if (st.matter_card || matterTitle || facts.length) {
        this.council.appendChild(
          this.councilMatterCard(st.matter_card ?? null, facts, matterTitle, activeMatterId),
        );
      } else {
        const line = document.createElement('div');
        line.className = 'council-line council-nomotion';
        line.textContent = `${chair} holds the chair. Open floor — speak or raise a topic.`;
        this.council.appendChild(line);
      }

      if (this.councilHint === 'move_motion') {
        const nudge = document.createElement('div');
        nudge.className = 'council-hint';
        nudge.textContent = '⟩ The matter has been talked around — ready to put to a vote.';
        this.council.appendChild(nudge);
      }

      if (st.decided?.length) {
        const settled = document.createElement('div');
        settled.className = 'council-settled';
        settled.textContent = `Settled: ${st.decided.join('; ')}`;
        this.council.appendChild(settled);
      }

      // A COUNCILLOR'S URGING (cases C5b): what is urged, and what it would
      // do - his to carry in one click or pass over. Urging decides nothing.
      if (urged && verbs) {
        const eff = (choices.find((c) => c.id === urged.choice_id)?.effect_line ?? '').trim();
        const box = document.createElement('div');
        box.className = 'council-urge';
        const say = document.createElement('div');
        say.className = 'council-urge-say';
        const who = document.createElement('span');
        who.className = 'council-urge-line';
        who.textContent = `${urged.by_name || 'A councillor'} urges: ${urged.label}`;
        say.appendChild(who);
        if (eff) {
          const sub = document.createElement('span');
          sub.className = 'council-choice-eff';
          sub.textContent = eff;
          say.appendChild(sub);
        }
        box.appendChild(say);
        const acts = document.createElement('div');
        acts.className = 'council-urge-acts';
        // crime-flow E5: the urged course put to the TABLE (the chair puts it, the hands are
        // counted) beside carrying it by his own word
        const urgeVote = `Put to a vote › ${urged.label}`;
        acts.appendChild(btn('Put it to a vote',
          `Have the chair put it to the table. ${VOTE_BEATS}`,
          () => armCouncil('chair_motion', {
            label: urgeVote,
            sendLabel: 'Put to a vote',
            spec: urged.spec,
            matter_id: urged.matter_id || activeMatterId || null,
            hint: eff || `${urged.by_name || 'A councillor'} urged it`,
          }), 'council-divide'));
        acts.appendChild(btn('Carry it',
          eff ? `Decree it by your own word: ${eff}` : 'Decree it by your own word',
          () => this.carryLead(urged, st, eff || undefined), 'council-decree'));
        acts.appendChild(btn('Pass it over', 'Pass over the urging - the matter stays before the table',
          () => {
            // Passing over an urging he had already armed to carry (or to put to a vote) DISARMS
            // that chip too: a hidden banner must never leave its act waiting on the next Send.
            const carried = this.armedTokens.filter((t) => isCouncilToken(t)
              && ((t.do === 'decree_so' && (t.label || '').startsWith('Carry › '))
                || (t.do === 'chair_motion' && t.label === urgeVote))
              && (!urged.matter_id || t.matter_id === urged.matter_id));
            if (carried.length) {
              this.armedTokens = this.armedTokens.filter((t) => !carried.includes(t));
              this.renderTokens();
            }
            this.leadOffer = null;
            repaint();
          }));
        box.appendChild(acts);
        this.council.appendChild(box);
      }

      if (verbs) {
        const row = document.createElement('div');
        row.className = 'council-acts';
        const singleMotion = choices.length === 0
          && (!!st.has_proposal || !!activeMatterId || !!st.matter_card);
        const legacyProposalOnly = !!st.has_proposal && !activeMatterId && !st.matter_card;

        // 1. Put to a vote… (primary)
        if (choices.length > 0) {
          row.appendChild(btn(
            this.councilChooserOpen === 'vote' ? 'Put to a vote ▴' : 'Put to a vote…',
            `Choose which motion to put to the council. ${VOTE_BEATS}`,
            () => {
              this.councilChooserOpen = this.councilChooserOpen === 'vote' ? null : 'vote';
              repaint();
            },
            'council-divide' + (this.councilChooserOpen === 'vote' ? ' council-btn-open' : ''),
            'chair_motion',
          ));
        } else if (singleMotion) {
          const effTip = (st.effect_line ?? '').trim();
          row.appendChild(btn(
            'Put to a vote',
            // ONE ACT IN TWO BEATS (bug inbox 11-30: "can probably be merged"): the
            // chair states the motion and the table may speak to it, then this
            // same slot counts the hands. The server keeps the two steps.
            (effTip ? `Put this matter to a vote (${effTip}).` : 'Put this matter to a vote.')
              + ` ${VOTE_BEATS} Add words if you wish, then press Send.`,
            () => {
              if (legacyProposalOnly) {
                this.proposeMatterId = '';
                armCouncil('put_proposal', { sendLabel: 'Put to a vote' });
              } else {
                armCouncil('chair_motion', {
                  matter_id: activeMatterId || null,
                  sendLabel: 'Put to a vote',
                  hint: effTip || undefined,
                });
              }
            },
            'council-divide',
            legacyProposalOnly ? 'put_proposal' : 'chair_motion',
          ));
        } else {
          row.appendChild(btn(
            this.councilChooserOpen === 'vote' ? 'Put to a vote ▴' : 'Put to a vote…',
            `Have the chair frame a motion from the table's talk. ${VOTE_BEATS}`,
            () => {
              this.councilChooserOpen = this.councilChooserOpen === 'vote' ? null : 'vote';
              repaint();
            },
            'council-divide' + (this.councilChooserOpen === 'vote' ? ' council-btn-open' : ''),
            'chair_motion',
          ));
        }

        // 2. Decide without a vote ▾
        row.appendChild(btn(
          this.councilChooserOpen === 'decree' ? 'Decide without a vote ▴' : 'Decide without a vote ▾',
          'Settle this matter directly by your own word, bypassing a vote',
          () => {
            this.councilChooserOpen = this.councilChooserOpen === 'decree' ? null : 'decree';
            repaint();
          },
          'council-decree' + (this.councilChooserOpen === 'decree' ? ' council-btn-open' : ''),
          'decree',
        ));

        // SOUND OUT THE TABLE (user 11-21): a question, and the answers come
        // in - nothing is voted, nothing enacted. The question is typed.
        if (gates.sound) row.appendChild(btn(
          'Sound out the table',
          'Ask the table a question — type it, then Send. Each councillor answers; nothing is voted or decided',
          () => armCouncil('sound', {
            sendLabel: 'Ask the table',
            hint: 'Type your question, then Send',
          }),
          'council-sound',
          'sound',
        ));

        // SET THE MATTER ASIDE until the next sitting (report 221621).
        if (gates.defer && (activeMatterId || st.matter_card || matterTitle)) {
          row.appendChild(btn(
            'Set aside',
            'Defer this matter to the next sitting and move on',
            () => armCouncil('defer', {
              matter_id: activeMatterId || null,
              sendLabel: 'Set aside',
            }),
            'council-defer',
            'defer',
          ));
        }

        // 3. Close council (subdued secondary while business remains)
        if (gates.adjourn) {
          row.appendChild(btn(
            'Close council',
            'End the sitting and dismiss everyone',
            () => armCouncil('adjourn'),
            'council-close',
            'adjourn',
          ));
        }
        this.council.appendChild(row);

        // Inline chooser for Step 2 ("Put to a vote…" or "Decide without a vote ▾")
        if (this.councilChooserOpen === 'vote') {
          const pick = document.createElement('div');
          pick.className = 'council-chooser';
          const hdr = document.createElement('div');
          hdr.className = 'council-chooser-hdr';
          hdr.textContent = choices.length > 0
            ? 'Choose the motion to put to a vote:'
            : 'How would you put this to a vote?';
          pick.appendChild(hdr);
          if (choices.length > 0) {
            this.councilChoicesInto(pick, hdr, choices, 'vote', (ch) => {
              armCouncil('chair_motion', {
                label: `Put to a vote › ${ch.label}`,
                sendLabel: 'Put to a vote',
                spec: ch.spec,
                matter_id: activeMatterId || null,
                hint: ch.effect_line || undefined,
              });
            }, repaint);
          } else {
            const askChair = document.createElement('button');
            askChair.type = 'button';
            askChair.className = 'dlg-btn dlg-chip council-choice-item';
            askChair.innerHTML = `<span class="council-choice-lbl">Ask the chair to put a motion</span>`
              + `<span class="council-choice-eff">The chair frames a question from the table's discussion</span>`;
            askChair.addEventListener('click', () => {
              armCouncil('chair_motion', { sendLabel: 'Put to a vote' });
            });
            pick.appendChild(askChair);
          }
          // (The custom advisory question is gone - user 11-21: a question
          // the lord asks only to read the room is "Sound out the table".)
          this.council.appendChild(pick);
        } else if (this.councilChooserOpen === 'decree') {
          const pick = document.createElement('div');
          pick.className = 'council-chooser';
          const hdr = document.createElement('div');
          hdr.className = 'council-chooser-hdr';
          hdr.textContent = 'Decree directly by your own word (bypasses vote):';
          pick.appendChild(hdr);
          if (choices.length > 0) {
            this.councilChoicesInto(pick, hdr, choices, 'decree', (ch) => {
              armCouncil('decree_so', {
                label: `Decree › ${ch.label}`,
                sendLabel: 'Decree',
                spec: ch.spec,
                matter_id: activeMatterId || null,
                hint: ch.effect_line || 'Enact directly by your own word',
              });
            }, repaint);
          } else {
            const effTip = (st.effect_line ?? '').trim();
            const approve = document.createElement('button');
            approve.type = 'button';
            approve.className = 'dlg-btn dlg-chip council-choice-item council-decree';
            const al = document.createElement('span');
            al.className = 'council-choice-lbl';
            al.textContent = 'Approve by decree';
            approve.appendChild(al);
            const ae = document.createElement('span');
            ae.className = 'council-choice-eff';
            ae.textContent = effTip || 'Carry this matter directly by your own word';
            approve.appendChild(ae);
            approve.addEventListener('click', () => {
              armCouncil('decree_so', {
                matter_id: activeMatterId || null,
                sendLabel: 'Approve decree',
                hint: effTip || undefined,
              });
            });
            pick.appendChild(approve);

            const reject = document.createElement('button');
            reject.type = 'button';
            reject.className = 'dlg-btn dlg-chip council-choice-item council-decree';
            reject.innerHTML = `<span class="council-choice-lbl">Reject by decree</span>`
              + `<span class="council-choice-eff">Set this matter aside by your own word</span>`;
            reject.addEventListener('click', () => {
              armCouncil('decree_down', {
                matter_id: activeMatterId || null,
                sendLabel: 'Reject decree',
              });
            });
            pick.appendChild(reject);
          }
          this.council.appendChild(pick);
        }
      }
    } else if (rawPhase === 'debate' || rawPhase === 'dividing') {
      // STEP 3: MOTION ON THE FLOOR (or actively dividing)
      const line = document.createElement('div');
      line.className = 'council-line';
      const q = document.createElement('span');
      q.className = 'council-motion';
      q.textContent = `“${st.motion || st.matter || ''}”`;
      line.appendChild(q);

      // ELIMINATE PHANTOM 0–0 EVEN TALLY: only show tally/standing when at
      // least one vote has actually been cast (e.g. tied division 4–4).
      const t = st.tally ?? { for: 0, against: 0, abstain: 0 };
      const totalVotes = (t.for || 0) + (t.against || 0) + (t.abstain || 0);
      if (totalVotes > 0) {
        const count = document.createElement('span');
        count.className = 'council-tally';
        count.textContent =
          ` — ${t.for} for, ${t.against} against`
          + (t.abstain ? `, ${t.abstain} abstaining` : '')
          + (st.unspoken ? `, ${st.unspoken} yet to answer` : '');
        line.appendChild(count);
        // "tied" only once every hand is in and the count is even: mid-division
        // ("5 yet to answer") an undecided count has no standing word yet.
        const word = st.standing === 'carried'
          ? ' · standing CARRIED'
          : st.standing === 'rejected'
            ? ' · standing REJECTED'
            : !st.unspoken && t.for === t.against ? ' · tied' : '';
        if (word) {
          const verdict = document.createElement('span');
          verdict.className = `council-standing council-${st.standing || 'undecided'}`;
          verdict.textContent = word;
          line.appendChild(verdict);
        }
      }
      this.council.appendChild(line);

      if (totalVotes > 0) {
        const cast = (st.votes ?? []).filter((v) => v.vote);
        if (cast.length) {
          const who = document.createElement('div');
          who.className = 'council-cast';
          who.textContent = cast.map((v) => `${v.name}: ${v.vote}`).join(' · ');
          this.council.appendChild(who);
        }
      }

      const eff = this.councilEffectStrip(
        st.motion_effect,
        st.effect_line,
        st.matter_card?.line,
      );
      if (eff) this.council.appendChild(eff);

      if (rawPhase === 'debate' && this.councilHint === 'divide') {
        const nudge = document.createElement('div');
        nudge.className = 'council-hint';
        nudge.textContent = '⟩ The argument has run its course — ready to count the hands.';
        this.council.appendChild(nudge);
      }

      if (rawPhase === 'dividing') {
        const wait = document.createElement('div');
        wait.className = 'council-hint';
        wait.textContent = 'The table is dividing — each councillor answers in turn…';
        this.council.appendChild(wait);
      } else if (verbs) {
        const v = verbs;
        // 0. THE EVEN TABLE IS HIS TO DECIDE (user 12-02: "Can't have two
        // deciding votes!"): the division counted tied, the chair's hand among
        // the rest - the lord casts the deciding vote, minuted as his casting
        // vote with the tally kept. Not an overrule: "Decide without a vote"
        // below stays the lane for ruling over the table.
        if (gates.cast_so || gates.cast_down) {
          const cast = document.createElement('div');
          cast.className = 'council-acts council-casting';
          const lbl = document.createElement('span');
          lbl.className = 'council-casting-lbl';
          lbl.textContent = 'Cast the deciding vote:';
          cast.appendChild(lbl);
          if (gates.cast_so) cast.appendChild(btn(
            'Aye',
            'The table is even: your casting vote carries the motion (minuted as your casting vote, no overrule)',
            () => armCouncil('cast_so', { sendLabel: 'Cast: Aye' }),
            'council-divide',
            'cast_so',
          ));
          if (gates.cast_down) cast.appendChild(btn(
            'Nay',
            'The table is even: your casting vote lets the motion fall (minuted as your casting vote, no overrule)',
            () => armCouncil('cast_down', { sendLabel: 'Cast: Nay' }),
            'council-divide',
            'cast_down',
          ));
          this.council.appendChild(cast);
        }
        const row = document.createElement('div');
        row.className = 'council-acts';

        // 1. ✋ Count the hands (primary — arms division chip): the second beat
        // of Put to a vote, in the same slot (bug inbox 11-30).
        if (gates.division) {
          row.appendChild(btn(
            '✋ Count the hands',
            'The motion is put: now the hands go up and are counted. Add words if you wish, then press Send',
            () => armCouncil('division'),
            'council-divide',
            'division',
          ));
        }

        // 2. Decide without a vote ▾ (Approve / Reject by decree)
        if (gates.decree_so || gates.decree_down) {
          row.appendChild(btn(
            this.councilChooserOpen === 'decree' ? 'Decide without a vote ▴' : 'Decide without a vote ▾',
            'Rule on this motion directly by your own word',
            () => {
              this.councilChooserOpen = this.councilChooserOpen === 'decree' ? null : 'decree';
              repaint();
            },
            'council-decree' + (this.councilChooserOpen === 'decree' ? ' council-btn-open' : ''),
            'decree',
          ));
        }

        // 3. Back to discussion (direct withdraw_motion, no speech sent!)
        const backBtn = btn(
          this.councilWithdrawBusy ? 'Returning…' : 'Back to discussion',
          'Take this motion off the floor and return to Step 2 without losing the matter',
          () => { void this.withdrawMotion(v); },
          'council-back',
        );
        backBtn.disabled = this.councilWithdrawBusy;
        row.appendChild(backBtn);

        // Read the room on the motion before the hands go up, or set the
        // whole matter aside (the motion is withdrawn with it).
        if (gates.sound) row.appendChild(btn(
          'Sound out the table',
          'Ask the table a question — type it, then Send. Each councillor answers; nothing is voted',
          () => armCouncil('sound', {
            sendLabel: 'Ask the table',
            hint: 'Type your question, then Send',
          }),
          'council-sound',
          'sound',
        ));
        if (gates.defer) row.appendChild(btn(
          'Set aside',
          'Withdraw the motion and defer this matter to the next sitting',
          () => armCouncil('defer', {
            matter_id: activeMatterId || null,
            sendLabel: 'Set aside',
          }),
          'council-defer',
          'defer',
        ));

        this.council.appendChild(row);

        if (this.councilChooserOpen === 'decree') {
          const pick = document.createElement('div');
          pick.className = 'council-chooser';
          const effTip = (st.effect_line ?? '').trim();
          const approve = document.createElement('button');
          approve.type = 'button';
          approve.className = 'dlg-btn dlg-chip council-choice-item council-decree';
          const al = document.createElement('span');
          al.className = 'council-choice-lbl';
          // never "Break tie": the even table's one deciding vote is the
          // casting vote above; a decree is the lord's word over the table
          al.textContent = 'Approve by decree';
          approve.appendChild(al);
          const ae = document.createElement('span');
          ae.className = 'council-choice-eff';
          ae.textContent = effTip || 'Carry the motion by your own word';
          approve.appendChild(ae);
          approve.addEventListener('click', () => {
            armCouncil('decree_so', {
              sendLabel: 'Approve decree',
              hint: effTip || undefined,
            });
          });
          pick.appendChild(approve);

          const reject = document.createElement('button');
          reject.type = 'button';
          reject.className = 'dlg-btn dlg-chip council-choice-item council-decree';
          reject.innerHTML = '<span class="council-choice-lbl">Reject by decree</span>'
            + `<span class="council-choice-eff">Kill the motion by your own word</span>`;
          reject.addEventListener('click', () => {
            armCouncil('decree_down', { sendLabel: 'Reject decree' });
          });
          pick.appendChild(reject);
          this.council.appendChild(pick);
        }
      }
    } else if (rawPhase === 'counted_pending') {
      // STEP 4: VOTE COUNTED — AWAITING LORD'S ACCEPT OR OVERRULE
      const cp = st.counted_pending ?? {
        question: st.motion || st.matter || '',
        carried: st.standing === 'carried',
        standing: st.standing || 'undecided',
        tally: st.tally ?? { for: 0, against: 0, abstain: 0 },
        effect_line: st.effect_line ?? '',
        binding: !!st.motion_effect?.binding || Boolean((st.effect_line ?? '').trim()),
        matter_id: st.matter_id,
      };
      const banner = document.createElement('div');
      banner.className = `council-vote-banner ${cp.carried ? 'council-vote-carried' : 'council-vote-rejected'}`;
      if (cp.question) {
        const q = document.createElement('div');
        q.className = 'council-vote-q';
        q.textContent = `“${cp.question}”`;
        banner.appendChild(q);
      }
      const abst = cp.tally.abstain ? `, ${cp.tally.abstain} abstaining` : '';
      const advice = cp.carried ? 'CARRY' : 'REJECT';
      const headline = document.createElement('div');
      headline.className = 'council-vote-headline';
      headline.textContent =
        `Vote counted: ${cp.tally.for} for, ${cp.tally.against} against${abst} — Council advises: ${advice}`;
      banner.appendChild(headline);

      const effLine = (cp.effect_line || st.effect_line || '').trim();
      const effEl = document.createElement('div');
      effEl.className = 'council-vote-effect';
      if (!cp.binding) {
        effEl.textContent = 'Advisory only — binds no order.';
      } else if (cp.carried) {
        effEl.textContent = effLine
          ? `Effect if accepted: ${effLine}`
          : 'Effect if accepted: Enacts the order on this matter.';
      } else {
        effEl.textContent = effLine
          ? `Effect if accepted: Motion rejected — ${effLine} will not be enacted.`
          : 'Effect if accepted: Motion rejected — no order is enacted.';
      }
      banner.appendChild(effEl);
      this.council.appendChild(banner);

      if (verbs) {
        const row = document.createElement('div');
        row.className = 'council-acts';
        // 1. Accept the vote (primary)
        row.appendChild(btn(
          'Accept the vote',
          'Accept the council’s count and settle this matter — add words if you wish, then press Send',
          () => armCouncil('ratify_accept'),
          'council-divide',
          'ratify_accept',
        ));
        // 2. Overrule
        const overruleLabel = cp.carried ? 'Overrule: rule it down' : 'Overrule: rule it so';
        row.appendChild(btn(
          overruleLabel,
          'Rule against your council’s count — they will remember it',
          () => armCouncil('ratify_overrule', { label: overruleLabel, sendLabel: 'Overrule', warn: true }),
          'council-decree council-overrule',
          'ratify_overrule',
        ));
        this.council.appendChild(row);
      }
    } else {
      // STEP 5: BETWEEN MATTERS (and legacy 'counted' fallback)
      const nextM = st.next_matter
        ?? (waitingAgenda[0]
          ? { id: waitingAgenda[0].matter_id, label: waitingAgenda[0].line, line: waitingAgenda[0].line }
          : null);
      const hasWaiting = !!nextM || agendaCount > 0;

      if (lastCount) {
        const lc = document.createElement('div');
        lc.className = 'council-lastcount';
        const lt = lastCount.tally;
        lc.textContent =
          `Last counted: “${lastCount.motion}” — ${lt.for} for, ${lt.against} against`
          + (lt.abstain ? `, ${lt.abstain} abstaining` : '')
          + ' · '
          + (lastCount.standing === 'carried' ? 'CARRIED'
            : lastCount.standing === 'rejected' ? 'REJECTED'
              : 'tied');
        this.council.appendChild(lc);
      }
      if (st.decided?.length) {
        const settled = document.createElement('div');
        settled.className = 'council-settled';
        settled.textContent = `Settled: ${st.decided.join('; ')}`;
        this.council.appendChild(settled);
      } else if (!lastCount) {
        const note = document.createElement('div');
        note.className = 'council-line council-nomotion';
        // Nothing decided at this sitting (the last matter was set aside, or
        // none came): never claim business was settled that was only put off.
        const decidedAny = (st.decided?.length ?? 0) > 0;
        note.textContent = hasWaiting
          ? (decidedAny
            ? 'Matter settled. Take up the next matter, sound out the table, or close the council.'
            : 'Take up the next matter, sound out the table, or close the council.')
          : (decidedAny
            ? 'All council business is settled. Sound out the table or close the council.'
            : 'No further matter waits. Sound out the table or close the council.');
        this.council.appendChild(note);
      }

      if (verbs) {
        const v = verbs;
        const row = document.createElement('div');
        row.className = 'council-acts';

        // Legacy 'counted' overrule buttons if an older server omits counted_pending
        if (lastCount && v.onOverrule) {
          if (gates.overrule_so) {
            row.appendChild(btn(
              'Overrule: rule it so',
              'Carry the last motion by your own word, whatever the table counted',
              () => armCouncil('overrule_so'),
              'council-decree council-overrule',
              'overrule_so',
            ));
          }
          if (gates.overrule_down) {
            row.appendChild(btn(
              'Overrule: rule it down',
              'Kill the last motion by your own word, whatever the table counted',
              () => armCouncil('overrule_down'),
              'council-decree council-overrule',
              'overrule_down',
            ));
          }
        }

        // 1. Next matter (if any waiting)
        if (hasWaiting && gates.next_matter) {
          if (agendaCount > 1 && waitingAgenda.length > 1) {
            row.appendChild(btn(
              this.councilChooserOpen === 'next'
                ? `Choose next matter (${agendaCount}) ▴`
                : `Choose next matter (${agendaCount}) ▾`,
              'Pick which queued matter to bring before the council next',
              () => {
                this.councilChooserOpen = this.councilChooserOpen === 'next' ? null : 'next';
                repaint();
              },
              'council-divide' + (this.councilChooserOpen === 'next' ? ' council-btn-open' : ''),
              'next_matter',
            ));
          } else if (nextM) {
            const shortLbl = nextM.label.length > 42
              ? `${nextM.label.slice(0, 41)}…`
              : nextM.label;
            row.appendChild(btn(
              `Next matter: ${shortLbl}`,
              `Bring the next matter to the floor: ${nextM.line}`,
              () => armCouncil('next_matter', {
                matter_id: nextM.id || null,
                label: `Next matter › ${nextM.label}`,
                sendLabel: 'Next matter',
                hint: nextM.line,
              }),
              'council-divide',
              'next_matter',
            ));
          } else {
            row.appendChild(btn(
              'Next matter',
              'Bring the next queued matter before the council',
              () => armCouncil('next_matter'),
              'council-divide',
              'next_matter',
            ));
          }
        }

        // Read the room between matters: a question, the answers come in.
        if (gates.sound) row.appendChild(btn(
          'Sound out the table',
          'Ask the table a question — type it, then Send. Each councillor answers; nothing is voted',
          () => armCouncil('sound', {
            sendLabel: 'Ask the table',
            hint: 'Type your question, then Send',
          }),
          'council-sound',
          'sound',
        ));

        // (Raise another topic… - the custom advisory question put to a vote -
        // is retired: user 11-21, "the sound out button and the actual vote
        // button". Sound out the table, above, is the open question.)

        // 3. Close council (highlighted primary when no agenda items remain!)
        if (gates.adjourn) {
          row.appendChild(btn(
            'Close council',
            'End the sitting and dismiss everyone',
            () => armCouncil('adjourn'),
            hasWaiting ? 'council-close' : 'council-divide council-close council-close-primary',
            'adjourn',
          ));
        }

        this.council.appendChild(row);

        // Inline picker when multiple matters wait in Step 5
        if (this.councilChooserOpen === 'next' && waitingAgenda.length > 1) {
          const pick = document.createElement('div');
          pick.className = 'council-chooser';
          const hdr = document.createElement('div');
          hdr.className = 'council-chooser-hdr';
          hdr.textContent = 'Choose the next matter to bring to the table:';
          pick.appendChild(hdr);
          waitingAgenda.forEach((a, i) => {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'dlg-btn dlg-chip council-choice-item';
            const lbl = document.createElement('span');
            lbl.className = 'council-choice-lbl';
            lbl.textContent = `${i + 1}. ${a.line}`;
            item.appendChild(lbl);
            item.addEventListener('click', () => {
              armCouncil('next_matter', {
                matter_id: a.matter_id,
                label: `Next matter › ${a.line}`,
                sendLabel: 'Next matter',
                hint: a.line,
              });
            });
            pick.appendChild(item);
          });
          this.council.appendChild(pick);
        }
      }
    }

    this.syncCouncilArmedButtons();
    this.syncComposerChrome();
  }

  /** Step 3 -> Step 2 direct withdraw without sending speech. */
  private async withdrawMotion(
    verbs: NonNullable<Parameters<DialoguePanel['setCouncil']>[1]>,
  ): Promise<void> {
    const api = this.api;
    if (!api || this.councilWithdrawBusy) return;
    this.councilWithdrawBusy = true;
    // Clear any armed Step-3 council chip (e.g. Call the vote) silently so it
    // does not trigger a "council moved on" warning when returning on purpose.
    const hadCouncil = this.armedTokens.some((t) => isCouncilToken(t));
    if (hadCouncil) {
      this.armedTokens = this.armedTokens.filter((t) => !isCouncilToken(t));
      this.renderTokens();
    }
    if (this.councilStateData) this.setCouncil(this.councilStateData, verbs);
    try {
      const res = await api.councilWithdrawMotion();
      this.councilWithdrawBusy = false;
      this.setCouncilHint(null);
      if (res?.council?.live && res.council.at_board !== false) {
        this.setCouncil(res.council, verbs);
      } else {
        const st = await api.councilState();
        this.updateCouncilState(st);
      }
    } catch (err) {
      console.error('[council] withdraw motion failed:', err);
      this.councilWithdrawBusy = false;
      this.addNarration('(Could not set the motion aside.)');
      if (this.councilStateData) this.setCouncil(this.councilStateData, verbs);
    }
  }

  /** Highlight whichever council strip button matches the currently armed chip. */
  private syncCouncilArmedButtons(): void {
    const armed = this.armedTokens.find((t) => isCouncilToken(t)) ?? null;
    const act = armed?.do ?? '';
    this.council?.querySelectorAll<HTMLButtonElement>('[data-council-act]').forEach((b) => {
      const tag = b.dataset.councilAct ?? '';
      const match = !!act && (
        tag === act
        || (tag === 'decree' && (act === 'decree_so' || act === 'decree_down'))
      );
      b.classList.toggle('council-btn-armed', match);
    });
  }

  /** WHAT THE QUESTION CARRIES: concrete plain-English `effect_line` when
   *  binding, or clear "Advisory only — binds no order" when not binding. */
  private councilEffectStrip(
    eff: CouncilMotionEffect | null | undefined,
    effectLine?: string | null,
    fallbackMatterLine?: string | null,
  ): HTMLElement | null {
    const cleanLine = (effectLine ?? '').trim();
    const binding = eff ? !!eff.binding : cleanLine.length > 0;
    if (!eff && !cleanLine) return null;
    const box = document.createElement('div');
    box.className = `council-effect ${binding ? 'council-effect-binding' : 'council-effect-free'}`;
    const kick = document.createElement('div');
    kick.className = 'cef-kick';
    kick.textContent = binding ? 'If carried' : 'Advisory only';
    box.appendChild(kick);
    const body = document.createElement('div');
    body.className = 'cef-body';
    if (!binding) {
      body.textContent = 'Advisory only — binds no order.';
      box.appendChild(body);
      return box;
    }
    if (cleanLine) {
      body.textContent = cleanLine;
      box.appendChild(body);
    } else if (eff?.court) {
      const acc = eff.accused || 'the accused';
      const who = acc.charAt(0).toUpperCase() + acc.slice(1);
      const when = eff.date ? ` on ${eff.date}` : '';
      body.textContent = eff.court === 'hall'
        ? `${who} answers before your moot${eff.date ? ` at its sitting${when}` : ' at its next sitting'}.`
        : eff.court === 'shire'
          ? `${who} is bound over to the shire court${eff.date ? ` on ${eff.quarter || 'the quarter-day'}, ${eff.date}` : ''}.`
          : `${who} is referred to the church court${eff.date ? ` on Sunday${when}` : ''}.`;
      box.appendChild(body);
    } else {
      body.textContent = fallbackMatterLine
        ? `Enacts: ${fallbackMatterLine}`
        : 'Enacts the binding order set down for this matter.';
      box.appendChild(body);
      return box;
    }
    if (eff?.court) {
      const how = (s: string): string =>
        s === 'saw' ? 'saw it' : s === 'evidence' ? 'holds the proof' : 'was told of it';
      const ws = eff.witnesses ?? [];
      const called = ws.filter((w) => w.summoned);
      const rest = ws.filter((w) => !w.summoned);
      const line = (label: string, group: typeof ws): void => {
        if (!group.length) return;
        const row = document.createElement('div');
        row.className = 'cef-wit';
        row.textContent = `${label}: ${group.map((w) => `${w.name} (${how(w.standing)})`).join(' · ')}`;
        box.appendChild(row);
      };
      line('Summoned', called);
      line(called.length ? 'Also on the record' : 'On their word', rest);
      if (!ws.length) {
        const row = document.createElement('div');
        row.className = 'cef-wit';
        row.textContent = eff.lord_saw
          ? 'No witness is called but you: you saw it yourself.'
          : 'No witness is named: the charge rests on your word alone.';
        box.appendChild(row);
      }
    }
    return box;
  }

  private councilMatterCard(
    m: Matter | null,
    facts: string[] = [],
    fallbackTitle = '',
    fallbackId = '',
  ): HTMLElement {
    const card = document.createElement('div');
    card.className = 'council-matter-card';
    const kick = document.createElement('div');
    kick.className = 'cmc-kick';
    kick.textContent = m?.source_label || 'Before the council';
    card.appendChild(kick);
    const titleRaw = (m?.line || fallbackTitle || '').trim();
    const ttl = document.createElement('div');
    ttl.className = 'cmc-ttl';
    ttl.textContent = titleRaw ? titleRaw.charAt(0).toUpperCase() + titleRaw.slice(1) : '';
    card.appendChild(ttl);
    const norm = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const shownFacts = facts.filter((f) => norm(f) !== norm(titleRaw)).slice(0, 4);
    if (shownFacts.length) {
      const ul = document.createElement('ul');
      ul.className = 'cmc-facts';
      for (const f of shownFacts) {
        const li = document.createElement('li');
        li.className = 'cmc-fact';
        li.textContent = f;
        ul.appendChild(li);
      }
      card.appendChild(ul);
    } else if (m?.lede && norm(m.lede) !== norm(titleRaw)) {
      const lede = document.createElement('div');
      lede.className = 'cmc-lede';
      lede.textContent = m.lede;
      card.appendChild(lede);
    }
    if (m) {
      const side = (which: string): string => {
        const groups = new Map<string, string[]>();
        for (const s of m.stakes ?? []) {
          if (s.side !== which) continue;
          const g = groups.get(s.why ?? '') ?? [];
          g.push(s.name);
          groups.set(s.why ?? '', g);
        }
        return [...groups].map(([why, names]) => `${names.join(', ')}${why ? ` (${why})` : ''}`).join('; ');
      };
      const pro = side('for');
      const con = side('against');
      if (pro || con || m.unknown_stakes) {
        const st = document.createElement('div');
        st.className = 'cmc-stakes';
        const bits: string[] = [];
        if (pro) bits.push(`For: ${pro}`);
        if (con) bits.push(`Against: ${con}`);
        if (m.unknown_stakes) {
          bits.push(m.unknown_stakes === 1 ? 'one more unnamed' : `${m.unknown_stakes} more unnamed`);
        }
        st.textContent = bits.join(' · ');
        card.appendChild(st);
      }
    }
    const matterId = m?.id || fallbackId;
    const open = document.createElement('button');
    open.type = 'button';
    open.className = 'cmc-open';
    open.textContent = 'Before You ›';
    open.title = 'Open the full matter in Before You';
    open.addEventListener('click', () => {
      window.dispatchEvent(new CustomEvent('sovereign:open-matters', {
        detail: matterId ? { id: matterId } : {},
      }));
    });
    card.appendChild(open);
    return card;
  }

  /** The agenda item "Put…" was armed for ('' = the front). */
  private proposeMatterId = '';
  /** Current live council payload (null when no council sits). */
  private councilStateData: CouncilStatePayload | null = null;
  /** Last rendered council phase — resets inline choosers on phase transitions. */
  private lastCouncilPhase: string | null = null;
  /** Which compact inline chooser is expanded in the council strip, if any. */
  private councilChooserOpen: 'vote' | 'decree' | 'next' | null = null;
  /** crime-flow E3: the course picked in a case's two-step chooser (step 1), on that matter;
   *  null = step 1 (the courses). Kept across vote <-> decree, dropped with the chooser. */
  private councilCourse: { matter: string; course: string } | null = null;
  /** Guard against double-clicking Step 3's "Back to discussion". */
  private councilWithdrawBusy = false;
  /** CASES C5b: the course a councillor urged on the matter before the table
   *  (turn.lead_offer). Only on that matter and only while it is discussed:
   *  setCouncil drops it once the matter, the step or the sitting moves on. */
  private leadOffer: CouncilLeadOffer | null = null;

  /** A councillor urged a course (parley.ts, from the turn): the strip shows
   *  it with Carry it / Set aside; a newer one replaces it. `null` clears it.
   *  One urging on another matter than the table's is stale on arrival. */
  setLeadOffer(o: CouncilLeadOffer | null): void {
    const st = this.councilStateData;
    if (o && (!st?.live || !o.label || !o.spec?.kind)) o = null;
    if (!o && !this.leadOffer) return;
    this.leadOffer = o && !o.matter_id
      ? { ...o, matter_id: st?.matter_id || st?.matter_card?.id || '' }
      : o;
    if (st?.live) this.setCouncil(st, this.councilVerbs ?? undefined);
  }

  /** "Carry it": the urged course is ARMED as the lord's own decree (the council
   *  chip parley.ts runs on Send: POST /api/council/decree {carry, spec,
   *  matter_id}) - like every other strip button it waits over the pen, so he
   *  may say his words with it; nothing is decided for him. The urging stays
   *  until the chip goes. */
  private carryLead(lead: CouncilLeadOffer, st: CouncilStatePayload, hint?: string): void {
    if (this.gateway || !this.callbacks) return;
    this.councilChooserOpen = null;
    const tok = councilToken('decree_so', st, {
      label: `Carry › ${lead.label}`,
      sendLabel: 'Carry it',
      spec: lead.spec,
      matter_id: lead.matter_id || st.matter_id || st.matter_card?.id || null,
      hint: hint || `${lead.by_name || 'A councillor'} urged it`,
    });
    this.armToken(tok);
  }

  /** A matter's choices into a chooser (Step 2's "Put to a vote…" / "Decide without a vote"). A
   *  plain card: its flat list, as ever. A CASE before the table (crime-flow E3: its choices carry
   *  a `course`): two steps - the course first, then whom / which, each with its effect line - so
   *  a dozen pairings never stand in one list. `hdr` is the chooser's head, worded per step. */
  private councilChoicesInto(
    pick: HTMLElement, hdr: HTMLElement, choices: CouncilMatterChoice[], mode: 'vote' | 'decree',
    arm: (ch: CouncilMatterChoice) => void, repaint: () => void,
  ): void {
    const cls = `dlg-btn dlg-chip council-choice-item${mode === 'decree' ? ' council-decree' : ''}`;
    const item = (label: string, sub: string, fn: () => void, extra = ''): HTMLButtonElement => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = `${cls}${extra}`;
      const main = document.createElement('span');
      main.className = 'council-choice-lbl';
      main.textContent = label;
      b.appendChild(main);
      if (sub) {
        const s = document.createElement('span');
        s.className = 'council-choice-eff';
        s.textContent = sub;
        b.appendChild(s);
      }
      b.addEventListener('click', fn);
      return b;
    };
    const cc = choices as CourseChoice[];
    if (!cc.some((c) => c.course)) {
      for (const ch of choices) pick.appendChild(item(ch.label, ch.effect_line || '', () => arm(ch)));
      return;
    }
    const st = this.councilStateData;
    const matter = st?.matter_id || st?.matter_card?.id || '';
    const course = this.councilCourse && this.councilCourse.matter === matter ? this.councilCourse.course : '';
    const mine = course ? cc.filter((c) => c.course === course) : [];
    if (!mine.length) {
      // STEP 1: the courses, in the case page's order, each saying what it comes to
      hdr.textContent = mode === 'vote'
        ? 'What shall the table vote on? Choose the course:'
        : 'Decide by your own word (no vote). Choose the course:';
      const order = [...new Set(cc.map((c) => c.course || ''))].filter(Boolean);
      for (const k of order) {
        const of = cc.filter((c) => c.course === k);
        const names = of.map((c) => c.who || c.label).filter(Boolean);
        const sub = of.length === 1 ? (of[0].effect_line || '') : `${COURSE_PICK[k] ?? 'Choose which'}: ${names.join(', ')}`;
        pick.appendChild(item(`${COURSE_WORDS[k] ?? cap(k)}${of.length > 1 ? '…' : ''}`, sub, () => {
          if (of.length === 1) {
            arm(of[0]); // one way to do it: its effect is said already, nothing more to choose
            return;
          }
          this.councilCourse = { matter, course: k };
          repaint();
        }));
      }
      return;
    }
    // STEP 2: whom / which, under the course chosen; a way back to the courses
    hdr.textContent = `${COURSE_WORDS[course] ?? cap(course)} — ${(COURSE_PICK[course] ?? 'which').toLowerCase()}?` +
      (mode === 'decree' ? ' (by your own word, no vote)' : '');
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'dlg-btn dlg-chip council-course-back';
    back.textContent = '‹ Another course';
    back.title = 'Back to the courses open on this case';
    back.addEventListener('click', () => {
      this.councilCourse = null;
      repaint();
    });
    hdr.appendChild(back);
    for (const ch of mine) pick.appendChild(item(cap(ch.who || ch.label), ch.effect_line || '', () => arm(ch)));
  }

  /** crime-flow E4: the chamber's case page put a COURSE to the table ("What you can do" there
   *  arms no order): the strip's chooser opens at that course - to a vote, unless "Decide without
   *  a vote" is the one open - and he picks whom. False when the step offers no such course. */
  openCouncilCourse(course: string): boolean {
    const st = this.councilStateData;
    const v = this.councilVerbs;
    if (!st?.live || !v || (st.phase || (st.motion ? 'debate' : 'matter')) !== 'matter'
        || !(st.matter_choices ?? []).some((c) => (c as CourseChoice).course === course)) {
      return false;
    }
    this.councilChooserOpen = this.councilChooserOpen === 'decree' ? 'decree' : 'vote';
    this.councilCourse = { matter: st.matter_id || st.matter_card?.id || '', course };
    this.setCouncil(st, v);
    window.requestAnimationFrame(() => this.council.querySelector('.council-chooser')?.scrollIntoView({ block: 'nearest' }));
    return true;
  }

  /** The strip's verbs and the state it was last drawn from — what a council
   *  chip runs against (runCouncilChip). Null while no sitting is live. */
  private councilVerbs: Parameters<DialoguePanel['setCouncil']>[1] | null = null;

  /**
   * A council chip armed on one state is SET DOWN when the next no longer
   * lets it act (the matter was counted, the motion went, the sitting rose).
   * The buttons are gated the same way; this is the same gate on the chip.
   */
  private dropStaleCouncilChip(state: CouncilStatePayload | null): void {
    const gates = councilGates(state);
    const held = this.armedTokens.filter((t) => isCouncilToken(t));
    // ...and a chip armed for ANOTHER matter (a carried urging, cases C5b) is stale once the
    // table has moved to the next matter, even where the same act is still open.
    const curMatter = state?.matter_id || state?.matter_card?.id || null;
    const stale = held.filter((t) => !gates[(t.do ?? '') as CouncilAct]
      || (!!t.matter_id && !!curMatter && t.matter_id !== curMatter));
    if (!stale.length) return;
    this.armedTokens = this.armedTokens.filter((t) => !stale.includes(t));
    if (state?.live) {
      this.showChipNote('The council has moved on — that action no longer holds.');
    } else {
      this.refreshNudge();
    }
  }

  /**
   * RUN ONE COUNCIL CHIP — fallback path for division, adjourn, legacy
   * overrule, and put_proposal (parley.ts handles ratify, next_matter,
   * chair_motion, and decree directly so Chancellor speech lands in log).
   */
  async runCouncilChip(t: ComposedToken): Promise<void> {
    const v = this.councilVerbs;
    if (!v) return;
    switch (t.do as CouncilAct) {
      case 'division': return v.onDivision();
      case 'decree_so': return v.onDecree(true);
      case 'decree_down': return v.onDecree(false);
      case 'overrule_so': return v.onOverrule?.(true);
      case 'overrule_down': return v.onOverrule?.(false);
      case 'chair_motion': return v.onChairMotion();
      case 'put_proposal': return this.putProposal(v);
      case 'adjourn': return v.onAdjourn();
      default: return;
    }
  }

  /** 'Put the proposal': the business the lord queued in the book goes to the
   *  table as the question. The strip repaints from the server's state with
   *  the verbs it was handed (the question now stands, so the chips change). */
  private async putProposal(
    v: NonNullable<Parameters<DialoguePanel['setCouncil']>[1]>,
  ): Promise<void> {
    const api = this.api;
    if (!api) return;
    try {
      const id = this.proposeMatterId;
      this.proposeMatterId = '';
      const out = await api.councilPropose(id || undefined);
      this.addNarration(`*The question is put to the table: ${out.motion}*`);
      this.setCouncilHint(null);
      const st = await api.councilState();
      if (st.live && st.at_board !== false) this.setCouncil(st, v);
    } catch (err) {
      console.error('[council] proposal failed:', err);
      this.addNarration('(The table would not hear the proposal.)');
    }
  }

  /**
   * WHO WANTS THE FLOOR.
   *
   * There has always been a real bidding system: one arbiter call scores
   * every carded soul 0–10 for how badly they want to speak, with a motive
   * and an interrupt flag, weighed against who just spoke, how long each has
   * sat silent, and (at a council) the running tally. The winner takes the
   * turn. Every byte of it was returned to the client on `bids` and rendered
   * NOWHERE — so a room of ten looked exactly like a room of one, and the
   * player could not tell an eager table from a bored one, nor know that the
   * steward had been trying to get a word in for four turns.
   *
   * `bids` is the round that just resolved, name-keyed, as the server sends
   * it. `winner` took this turn; anyone else at or above the floor of 4 was
   * claiming it and did not get it — those are the people worth showing.
   *
   * Two faces:
   *   * PLAIN — a diegetic line ("Aldith and the steward look to speak") and
   *     one button that hands them the turn without the player having to
   *     invent something to say. That button is the interject lane, which
   *     already exists and already lets a member speak unprompted.
   *   * DEBUG — every soul's raw number and motive, so the system can be
   *     watched working.
   */
  /** `bids` is keyed by CID, each card carrying its own masked `name` — two
   *  unmet strangers who both read as "a young woman" used to share one key,
   *  and one bid silently overwrote the other. `winner` is the winning CID. */
  /**
   * WHO TAKES THE FLOOR IF THE LORD SAYS NOTHING.
   *
   * The strip below answers "who else wanted the turn that just happened".
   * This answers the only question the yield button actually asks, and it is a
   * different question — the server runs the next bidding round while the
   * player reads, and hands the answer here.
   *
   * Null clears it (he has started typing, or the round settled). When bids
   * are provided (from who_next), updates lastFloor so the floor-debug display
   * shows the bids for the upcoming turn rather than the turn just spoken.
   */
  setNext(next: {
    name?: string;
    urgent?: boolean;
    bids?: Record<string, BidCard> | null;
    winner_id?: string | null;
    settled?: boolean;
    council_floor?: { cid: string; strength: number }[] | null;
  } | null): void {
    this.nextPending = false;
    // THE CHAMBER READS THE SAME ROUND (inbox 11-26 "this and the council
    // window do not match"): its "Would speak" marks were the state fetched
    // at the turn, a round behind the urge list below. A shallow copy, so the
    // chamber's feed() sees a new state and repaints; the strip is not rebuilt.
    if (Array.isArray(next?.council_floor) && this.councilStateData?.live && !this._ended) {
      this.councilStateData = { ...this.councilStateData, floor: next.council_floor };
      this.chamber?.feed(this.councilStateData, !!this.councilVerbs, this.state === 'open');
    }
    this.nextSpeaker = next && next.name && !next.settled
      ? { name: next.name, cid: next.winner_id ?? null, urgent: next.urgent }
      : null;
    if (next?.bids !== undefined) {
      const winner = next.settled ? null : (next.winner_id ?? null);
      if (this.lastFloor) {
        this.lastFloor.bids = next.bids;
        this.lastFloor.winner = winner;
      } else {
        this.lastFloor = { bids: next.bids, winner, onYield: this.callbacks?.onYield };
      }
    }
    // Re-render from the last floor the server sent, so the line and the
    // button label pick the answer up without waiting for another turn.
    if (this.lastFloor) {
      this.setFloor(this.lastFloor.bids, this.lastFloor.winner,
                    this.lastFloor.onYield ?? this.callbacks?.onYield);
    }
  }

  giveFloor(cid: string): void {
    if (!cid || this._ended || this.state === 'closed') return;
    (this.lastFloor?.onYield ?? this.callbacks?.onYield)?.(cid);
  }

  /** bf1107 C-WHERE-3 ("It takes too long for this button to update"): a
   *  turn has landed and the next round is being bid. The last look-ahead is
   *  void at once (it named who would speak AFTER the turn now being read);
   *  until setNext answers, the floor offers a plain Hold-your-tongue. */
  setNextPending(): void {
    this.nextSpeaker = null;
    this.nextPending = true;
    if (this.councilStateData?.live && !this._ended && this.councilStateData.floor?.length) {
      this.councilStateData = { ...this.councilStateData, floor: [] };
      this.chamber?.feed(this.councilStateData, !!this.councilVerbs, this.state === 'open');
    }
    if (this.lastFloor) {
      this.setFloor(this.lastFloor.bids, this.lastFloor.winner, this.lastFloor.onYield);
    }
  }

  setFloor(
    bids: Record<string, BidCard> | null,
    winner: string | null,
    onYield?: (cid?: string) => void,
  ): void {
    this.lastFloor = { bids, winner, onYield };
    this.floor.replaceChildren();
    // At the road's gate there is no floor to yield: "Hold your tongue" would
    // ask the companion for a turn on a road that is gone (2026-11-15).
    if (this.gateway) {
      this.floor.style.display = 'none';
      return;
    }
    // A ROUND THAT OUTLIVED ITS TABLE. The bids come from the round that
    // chose this turn; when that turn was a member walking out, the roster
    // has already shrunk to one, and the strip would still name the last
    // soul standing as "likeliest to speak next" over a Hold-your-tongue
    // button — a one-on-one dressed as a table (seen 2026-09-10 when Bodil
    // took her leave). One soul in the box needs no floor.
    if (this.memberList.length <= 1) return;
    const debug = settings.current.debugDossier;
    // Probe window onto the two inputs that decide whether this strip appears
    // — the bids the turn carried and whether the debug gate is open. "The
    // strip is blank" has several causes that look identical in the DOM.
    try {
      window.__sovereignLastBids = bids;
      window.__sovereignDebugOn = debug;
    } catch {
      /* no window (headless render tests) — the strip still builds */
    }
    const rows = Object.entries(bids ?? {})
      .map(([cid, b]) => ({
        cid,
        name: String(b?.name ?? cid),
        bid: Number(b?.bid ?? 0) || 0,
        motive: String(b?.motive ?? ''),
        interrupt: !!b?.interrupt,
      }))
      .sort((a, b) => b.bid - a.bid);
    // A bypassed round (one-on-one, direct address) carries a single
    // fabricated bid and says nothing about anyone's appetite — there is no
    // floor to contest, so there is nothing honest to show (even in debug mode).
    const contenders = rows.filter((r) => r.cid !== winner && r.bid >= 4);
    const isBypassed =
      rows.length <= 1 ||
      (rows.length === 1 &&
        (rows[0].motive.includes('bypassed') ||
          rows[0].motive.includes('One-on-one') ||
          rows[0].motive.includes('Addressed directly')));

    const addFloorChip = (row: HTMLElement, label: string, cid?: string): void => {
      const btn = document.createElement('button');
      btn.className = 'dlg-btn dlg-chip';
      btn.textContent = label;
      btn.title = 'Hold your tongue and give them the floor';
      btn.addEventListener('click', () => {
        row.querySelectorAll('button').forEach((b) => { b.disabled = true; });
        onYield?.(cid);
      });
      row.appendChild(btn);
    };
    let shownNext = false;
    // THE LOOK-AHEAD OUTRANKS THE POST-MORTEM. If the server has told us who
    // takes the floor next, the strip shows THAT even when nobody contested
    // the round just gone — a quiet round with a known next speaker is exactly
    // the case the player wants the button for.
    if (this.nextSpeaker && onYield) {
      this.floor.style.display = '';
      const line = document.createElement('div');
      line.className = 'floor-line floor-next';
      // `urgent` here means the cut-in chain is spent: the soul WOULD break
      // in, but the floor is being held for the player. Say so plainly.
      line.textContent = this.nextSpeaker.urgent
        ? `⚡ ${this.nextSpeaker.name} is about to cut in.`
        : `⟩ ${this.nextSpeaker.name} looks to speak.`;
      this.floor.appendChild(line);
      const row = document.createElement('div');
      row.className = 'floor-acts';
      addFloorChip(row, `Let ${this.nextSpeaker.name} speak`, this.nextSpeaker.cid ?? undefined);
      const nextCid = this.nextSpeaker.cid ?? winner;
      for (const c of rows.filter((r) => r.cid !== nextCid && r.bid >= 4)) {
        addFloorChip(row, `Let ${c.name} speak`, c.cid);
      }
      const hint = document.createElement('span');
      hint.className = 'floor-interject';
      hint.textContent = '…or interject: just type.';
      row.appendChild(hint);
      this.floor.appendChild(row);
      shownNext = true;
      if (!debug) return;
    } else if (this.nextPending && onYield) {
      // bf1107 C-WHERE-3: the next round is still being bid — a neutral yield
      // in the strip's place, naming nobody (the last round's front-runner is
      // stale the moment a new turn lands).
      this.floor.style.display = '';
      const row = document.createElement('div');
      row.className = 'floor-acts';
      const yieldBtn = document.createElement('button');
      yieldBtn.className = 'dlg-btn dlg-chip';
      yieldBtn.textContent = 'Hold your tongue';
      yieldBtn.title = 'Give the floor to whoever wants it most';
      yieldBtn.addEventListener('click', () => {
        yieldBtn.disabled = true;
        onYield();
      });
      row.appendChild(yieldBtn);
      const hint = document.createElement('span');
      hint.className = 'floor-interject';
      hint.textContent = '…or interject: just type.';
      row.appendChild(hint);
      this.floor.appendChild(row);
      shownNext = true;
      if (!debug) return;
    } else if (!rows.length || isBypassed || (!debug && !contenders.length)) {
      this.floor.style.display = 'none';
      return;
    }
    this.floor.style.display = '';

    if (!shownNext && contenders.length) {
      const line = document.createElement('div');
      line.className = 'floor-line';
      const names = contenders.map((c) => c.name);
      const who =
        names.length === 1
          ? names[0]
          : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
      const eager = contenders.some((c) => c.interrupt || c.bid >= 8);
      // NAME THE FRONT-RUNNER. The strip used to give an undifferentiated
      // list, which answers "is the table restless" but not the question the
      // lord is actually holding his tongue over: WHO takes the floor if I say
      // nothing. `contenders` is already sorted by bid and already excludes
      // the soul who just spoke, so its head is the likeliest next voice.
      //
      // Said as a likelihood, never a promise — the next round is bid afresh,
      // and a soul who has sat silent longer can still come over the top of
      // him on the silence ladder. Overstating it would be worse than the
      // vagueness it replaces.
      const next = contenders[0];
      const others = contenders.slice(1).map((c) => c.name);
      const tail = others.length
        ? ` (${others.join(', ')} also want${others.length === 1 ? 's' : ''} the floor)`
        : '';
      line.textContent = eager
        ? `⟩ ${next.name} is pressing to speak next${tail}.`
        : `⟩ ${next.name} looks likeliest to speak next${tail}.`;
      // The plain list is still the honest reading when nobody stands out.
      if (contenders.length > 1 && contenders[1].bid >= next.bid) {
        line.textContent = eager
          ? `⟩ ${who} ${names.length === 1 ? 'is pressing' : 'are pressing'} to speak.`
          : `⟩ ${who} ${names.length === 1 ? 'looks' : 'look'} to speak.`;
      }
      this.floor.appendChild(line);

      if (onYield) {
        const row = document.createElement('div');
        row.className = 'floor-acts';
        for (const [idx, c] of contenders.entries()) {
          addFloorChip(row, idx === 0 ? `Hold your tongue — let ${c.name} speak` : `Let ${c.name} speak`, c.cid);
        }
        this.floor.appendChild(row);
      }
    }

    if (debug) {
      const tbl = document.createElement('div');
      tbl.className = 'floor-debug';
      for (const r of rows) {
        const el = document.createElement('div');
        el.className = 'floor-bid' + (r.cid === winner ? ' floor-bid-won' : '');
        el.textContent =
          `${r.cid === winner ? '★' : '·'} ${r.name} — ${r.bid}/10` +
          (r.interrupt ? ' ⚡interrupt' : '') +
          (r.motive ? ` — ${r.motive}` : '');
        tbl.appendChild(el);
      }
      this.floor.appendChild(tbl);
    }
  }

  /**
   * Open without a speaking partner — a scene offering choices. Optional
   * callbacks wire Take Leave (so a long scene can close WITHOUT losing
   * its server-side phase — the caller re-offers a way back in) and the
   * input row (a word added to a scene that is not a parley, e.g. the
   * oration). Omitted callbacks keep the old inert behaviour.
   */
  openChoice(title: string, callbacks?: Partial<DialogueCallbacks>): void {
    this._ended = false;
    this.root.classList.remove('dlg-ended');
    this.currentNpc = null;
    this.callbacks = callbacks
      ? {
          onSend: callbacks.onSend ?? (() => undefined),
          onLeave: callbacks.onLeave ?? ((): void => this.close()),
          onInspect: callbacks.onInspect ?? (() => undefined),
        }
      : null;
    this.mode = 'choice';
    this.root.classList.add('folio-choice');
    this.kicker.textContent = '';
    this.title.textContent = title;
    this.where.textContent = '';
    this.log.replaceChildren();
    this.lastPlayerLineEl = null;
    // No deeds in a scene: no tabs, no drawer, no state strip or offer.
    this.hideConfirm();
    this.tabs.style.display = 'none';
    this.toggleTab(null);
    this.setOffer(null);
    this.armedTokens = [];
    this.stateStrip.style.display = 'none';
    // A choice scene only keeps its pen when someone gave it words to take
    // (the oration); otherwise the dead input row just crowds the chips.
    (this.root.querySelector('.dlg-compose-area') as HTMLElement).style.display =
      callbacks?.onSend ? '' : 'none';
    this.renderTokens();
    // No speaking partner: no Character button, no whisper, no rail, no
    // minimize — a scene is not a parley, and a chip promising an ongoing
    // talk would lie.
    (this.root.querySelector('.dlg-inspect') as HTMLElement).style.display = 'none';
    this.whisperBtn.style.display = 'none';
    this.minBtn.style.display = 'none';
    this.setWhisper(false);
    this.input.placeholder = callbacks?.placeholder ?? 'Speak…';
    this.state = 'open';
    this.root.style.display = '';
    this.chip.style.display = 'none';
    this.rail.setMembers([]);
    this.rail.setVisible(false);
    this.syncBodyClass();
    this.z.raise();
    if (callbacks?.onSend) {
      this.input.value = callbacks.prefill ?? '';
      this.input.focus();
    }
  }

  /** True while a conversation/scene is live — minimized included: a talk
   *  set aside is still a talk (resurrect guards and pumps key off this). */
  get isOpen(): boolean {
    return this.state !== 'closed';
  }

  /** Open as a scene of choices (openChoice), not a parley. */
  get inChoice(): boolean {
    return this.isOpen && this.mode === 'choice';
  }

  /** Who is in this conversation right now (player excluded, as the server
   *  sends it). Empty when nothing is open. */
  get members(): { cid: string; name: string }[] {
    return this.state === 'closed' ? [] : this.memberList;
  }

  /** Is this soul already in the live talk? */
  hasMember(cid: string): boolean {
    return this.members.some((m) => m.cid === cid);
  }

  /** A soul who walked up JOINS the open talk (bug inbox 20261130-005113): the box, its own
   *  soul and the pen stay as they were. A line half-typed keeps the soul it was for — pinned
   *  as the To pick, which holds until it is sent — so the newcomer's first word cannot take it. */
  addMember(m: RosterMember): void {
    if (this.state === 'closed' || this.hasMember(m.cid)) return;
    if (this.hasDraft() && this.addressPicked === null) {
      const r = this.resolveAddressee();
      if (r.cid && r.cid !== 'all') this.addressPicked = r.cid;
    }
    this.setRoster([...this.memberList, m]);
  }

  /** Is this soul a minor in the live talk? Null when not in this.memberList. */
  /** The pointer rests on the box (a closing talk waits while it does). */
  isHovered(): boolean {
    return this.root.matches(':hover');
  }

  isMinor(cid: string): boolean | null {
    if (!this.memberList.some((m) => m.cid === cid)) return null;
    return this.minorIds.has(cid);
  }

  /** The To pick the PLAYER made (a card, the To menu, 'all', a pinned draft), or null when
   *  the line goes to the default (review C7). */
  get pickedAddressee(): string | null {
    return this.state === 'closed' ? null : this.addressPicked;
  }

  /** The NPC who spoke last in this talk (the To chip's default), or null. */
  get lastSpeaker(): string | null {
    return this.state === 'closed' ? null : this.lastSpeakerCid;
  }

  get isMinimized(): boolean {
    return this.state === 'min';
  }

  get isEnded(): boolean {
    return this._ended;
  }

  /** True while a live PARLEY (not a choice scene) is up — minimized
   *  included. The tiers route every deed through armToken while this holds;
   *  outside it deeds fire at once, as ever. */
  get inParley(): boolean {
    return this.state !== 'closed' && this.mode === 'parley' && this.currentNpc !== null;
  }

  /** A parley a deed can still ride: not ENDED (its box left up for reading, pen shut) and not
   *  at the road's gate. The walk gates ask this (w1 review U10: an ended box armed walk chips
   *  no Send could carry, and the street froze its departed members); a door's hand-off of the
   *  talk (core/tierCrossing) keeps its own inParley/isEnded tests. */
  get inLiveParley(): boolean {
    return this.inParley && !this._ended && !this.gateway;
  }

  /** Lock (or free) the pen while a tier switch carries the talk (on-foot P1.3, R4). */
  setSwitchLock(on: boolean): void {
    this.switchLocked = on;
    this.setBusy(on);
  }

  setBusy(busy: boolean): void {
    if (this.switchLocked) busy = true;
    // A turn began under the question (a pump's reply): the line cannot go
    // now, so the bar steps down; the draft stays and Send asks again.
    if (busy && this.confirmHit) this.hideConfirm();
    if (this.gateway) {
      // At the gate the pen stays shut whatever a turn does; the way in waits
      // out a reply still being written (the hourglass), then is live.
      this.input.disabled = true;
      this.sendBtn.disabled = busy;
      this.sendBtn.classList.toggle('busy', busy);
      this.sendBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
      return;
    }
    if (this._ended) {
      this.sendBtn.disabled = true;
      this.input.disabled = true;
      this.sendBtn.classList.toggle('busy', busy);
      this.sendBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
      return;
    }
    this.sendBtn.disabled = busy;
    this.input.disabled = busy;
    // The strip's Fade to black waits out a turn, as Send does.
    this.stateStrip?.querySelectorAll<HTMLButtonElement>('.dlg-state-fade')
      .forEach((b) => { b.disabled = busy; });
    this.sendBtn.classList.toggle('busy', busy);
    this.sendBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
    // Disabling the input drops keyboard focus; restore it once the turn is
    // done so the player can keep typing without clicking back in — unless
    // the talk is set aside (stealing focus from the walk would be rude).
    if (!busy && this.state === 'open') this.input.focus();
  }

  /** Narrator text — stage directions, scene beats, system asides. */
  addNarration(
    text: string,
    opts: {
      unprompted?: 'cuts_in' | 'at_the_door';
      /** The NPC's `beat` (or a *beat* lifted out of their speech): the
       *  narrator's ❧ line — flavour, it changes nothing. */
      beat?: boolean;
    } = {},
  ): void {
    // Suppress consecutive duplicate narration — e.g. multi-leg walks
    // emitting "*You walk on together, the talk unbroken.*" once per room.
    // Deliberate repetition that is not immediately adjacent survives.
    const last = this.log.lastElementChild;
    if (
      last instanceof HTMLElement &&
      last.classList.contains('dlg-narration') &&
      !last.classList.contains('dlg-deed') &&
      last.textContent === text
    ) {
      return;
    }
    const el = document.createElement('div');
    el.className = 'dlg-narration'
      + (opts.beat ? ' dlg-beat' : '')
      + (opts.unprompted ? ' dlg-unprompted' : '');
    // A beat reads as prose, never as raw markdown.
    const clean = this.humanizeConfessCopy(text, text);
    el.textContent = opts.beat
      ? clean.trim().replace(/^\*+\s*/, '').replace(/\s*\*+$/, '')
      : clean;
    this.hearing?.hear('', el.textContent ?? '', 'narration'); // the moot hearing's transcript follows (C5i)
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.chamber?.hear('', el.textContent ?? '', 'narration'); // the chamber's transcript follows (C5f)
    this.noteUnread();
  }

  /** One deed of the turn (deed-a2's `deeds` list): ✦ gold when it was
   *  done, anyone's; ✗ when an OFFER was declined; a quiet unmarked line
   *  when it simply could not be (a LIMIT: the turn law, full hands, a
   *  stale chip) - never silent. Rose is romance's colour, never a
   *  refusal's (user, 2026-11-03). */
  addTurnDeed(d: TurnDeed): void {
    const text = this.humanizeConfessCopy((d.text ?? '').trim().replace(/^\*+\s*/, '').replace(/\s*\*+$/, ''));
    if (!text) return;
    if ((d.style === 'declined' && d.limit) || d.offer === 'impossible') {
      this.addLimit(text);
      return;
    }
    if (d.offer === 'accepted') {
      this.addVerdict({ outcome: 'accepted', line: text } as ActVerdict);
      return;
    }
    if (d.style === 'declined') {
      const el = document.createElement('div');
      el.className = 'dlg-narration dlg-deed dlg-deed-declined';
      el.textContent = text;
      this.log.appendChild(el);
      this.log.scrollTop = this.log.scrollHeight;
      this.chamber?.hear('', text, 'narration'); // the chamber's transcript follows (C5f review)
      this.noteUnread();
      return;
    }
    this.addDeed(text);
  }

  /** A narration line carrying ONE clickable choice — "the parley stands
   *  empty" hands the player the way out right where they are reading,
   *  without sending them hunting for the header's Take Leave. */
  addNarrationAction(
    text: string,
    label: string,
    onClick: () => void,
    trailing?: string,
  ): void {
    const el = document.createElement('div');
    el.className = 'dlg-narration';
    el.appendChild(document.createTextNode(text + ' '));
    const btn = document.createElement('button');
    btn.className = 'dlg-btn dlg-inline-action';
    btn.textContent = label;
    btn.addEventListener('click', onClick);
    el.appendChild(btn);
    if (trailing) el.appendChild(document.createTextNode(' ' + trailing));
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.noteUnread();
  }

  /** THE WAY IN AT THE GATE (bug 20261109-201328, 2026-11-15). The road's
   *  ride talk reached its destination: the talk stays readable, the pen is
   *  shut (no more turns into a road that is gone) and the seal becomes
   *  `g.label` ("Enter <town>"), whose pick is the gate chip's own. While a
   *  reply is still being written the seal keeps its hourglass and waits.
   *  open() and close() clear it; null restores Send. */
  setGateway(g: { label: string; onPick: () => void } | null): void {
    this.gateway = g;
    if (g) this.mattersWin?.closeDocked(); // the road's gate folds the deed page too
    this.root.classList.toggle('dlg-gate', g !== null);
    const label = this.sendBtn.querySelector('.dlg-send-gate');
    if (label) label.textContent = g?.label ?? '';
    this.sendBtn.setAttribute('aria-label', g ? g.label : 'Send');
    this.sendBtn.title = g ? g.label : 'Send (Enter)';
    this.markGateChips();
    if (!g) {
      this.syncComposerChrome();
      return; // open()/close() reset the pen and the seal themselves
    }
    this.root.classList.remove('dlg-council-armed');
    this.sendBtn.classList.remove('dlg-send-council-warn');
    this.hideConfirm(); // a held question about a line that will never go
    this.input.disabled = true;
    this.sendBtn.disabled = this.sendBtn.classList.contains('busy');
    // THE REST OF THE BOX GOES QUIET TOO (diff review, 2026-11-15): with only
    // the pen shut, a deed drawer, an offer's Accept or a Keys tile still
    // armed a chip over it, and the seal then entered the town and threw the
    // chip away unsent; "Hold your tongue" still asked for another turn on a
    // road that was gone. No more turns go, so nothing may be armed for one:
    // the drawer folds, the armed chips are set down, the floor strip goes.
    // The theme freezes what is left to read (theme.css, .dlg-gate).
    this.toggleTab(null);
    if (this.armedTokens.length) {
      this.armedTokens = [];
      this.renderTokens();
    }
    this.disarmIntent();
    this.floor.replaceChildren();
    this.floor.style.display = 'none';
  }

  /** At the gate: no deed, offer or floor yield may begin a turn (setGateway). */
  get atGate(): boolean {
    return this.gateway !== null;
  }

  /** The chip row's own way in ("Enter <town>", the road's standing gate
   *  chip) stays live at the gate; every other chip there is frozen by the
   *  theme. Marked by label: the road hands the same chip to both. */
  private markGateChips(): void {
    const label = this.gateway?.label ?? null;
    this.chips.querySelectorAll<HTMLButtonElement>('.dlg-chip').forEach((b) => {
      b.classList.toggle('dlg-chip-gate', label !== null && b.textContent === label);
    });
  }

  /** The talk ended on an NPC departure or close: freeze the controls,
   *  narrate the parting, and offer an inline exit button. The box stays
   *  open until the player leaves. */
  setEnded(line: string, onExit: () => void): void {
    this._ended = true;
    this.mattersWin?.closeDocked(); // a frozen talk keeps no live deed buttons beside it
    const el = document.createElement('div');
    el.className = 'dlg-narration';
    el.appendChild(document.createTextNode(line + ' '));
    const btn = document.createElement('button');
    btn.className = 'dlg-btn dlg-ended-exit';
    btn.textContent = 'Leave the parley';
    btn.addEventListener('click', onExit);
    el.appendChild(btn);
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.noteUnread();
    this.root.classList.add('dlg-ended');
    this.chamber?.rise(); // the council strip comes home to be frozen with the rest (C5f review)
    this.input.disabled = true;
    // A farewell at the gate still leaves the way in live (its pick runs the
    // same close path as "Leave the parley").
    this.sendBtn.disabled = this.gateway ? this.sendBtn.classList.contains('busy') : true;
    // The talk is over: no hour of it is left to fade, and no banner to answer.
    this.setFadeChoice(null);
    this.stateStrip?.querySelectorAll<HTMLButtonElement>('.dlg-state-fade')
      .forEach((b) => { b.disabled = true; });
  }

  /**
   * ARM ONE DEED CHIP — THE ONE PATH. In a parley every deed comes here:
   * the drawer's tiles, the state strip, the offer banner, the nudge's
   * suggestions, and the tiers' right-click menus and middle-click wheels
   * (InteriorTier's `deed()`). The chip rides above the pen and fires with
   * the next Send; an empty Send with chips armed is a silent deed.
   *
   * THE TURN LAW (action surfaces, 2026-10-04), in this order:
   *   1. REPLACEMENT first. A second chip of the same FAMILY replaces the
   *      first (one posture, one offer or answer, one attempt, one command,
   *      one emote — folioDeeds' tokenFamily), and a second BODY MOVE
   *      replaces the first (folioDeeds' isBodyMove: one movement a turn).
   *   2. THE MATTER. A drama intent rides with body, emote, offer and dress
   *      chips, but not with an attempt or an order (the armed-intent turn
   *      never resolves those): such a chip sets the intent aside, with a
   *      note.
   *   3. THE CAP. At most MAX_CHIPS ride a Send, the intent counting as one.
   *      A chip past the cap is refused with a note and displaces nothing.
   * The drawer folds: the conversation keeps its space.
   */
  armToken(t: ComposedToken): void {
    // At the road's gate no turn will carry it (setGateway, 2026-11-15): a
    // chip armed there was thrown away unsent by the seal's way in. The
    // theme freezes the doors to it; a keyboard press or a late wheel pick
    // stops here.
    if (this.gateway) return;
    // Read before the fold below: folding the drawer cancels a waiting
    // "Arm it and send" flow, and this chip may be the one it waits on.
    const pend = this.pendingSend;
    this.pendingSend = null;
    // A COUNCIL CHIP STANDS ALONE. It never rides the chat turn (parley.ts
    // speaks the line, then does the act), so it cannot share a Send with a
    // deed or an armed matter: arming either kind sets the other down.
    const councilIn = isCouncilToken(t);
    if (this.armedTokens.some((x) => isCouncilToken(x) !== councilIn)
        || (councilIn && this.armedIntent)) {
      this.armedTokens = this.armedTokens.filter((x) => isCouncilToken(x) === councilIn);
      if (councilIn && this.armedIntent) this.disarmIntent();
      this.showChipNote(councilIn
        ? `The council's word goes alone — your other deeds are set down.`
        : `A deed cannot ride with the council's word — it is set down.`);
    }
    // chip audit 2026-10-12: a Take of an NPC's WALK offer and a `walk` chip are
    // two conflicting moves; the later one sets the earlier down.
    const answersWalk = (x: ComposedToken): boolean =>
      (x.verb === 'take' || x.verb === 'decline')
      && /^(Go together|Stay) ›/.test(x.label ?? '');
    if (t.verb === 'walk' && this.armedTokens.some(answersWalk)) {
      this.armedTokens = this.armedTokens.filter((x) => !answersWalk(x));
      this.showChipNote(`Your answer to the walk offered is set down — you walk where you chose.`);
    } else if (answersWalk(t) && this.armedTokens.some((x) => x.verb === 'walk')) {
      this.armedTokens = this.armedTokens.filter((x) => x.verb !== 'walk');
      this.showChipNote(`Your own walk is set down — you answer the walk offered.`);
    }
    const fam = tokenFamily(t);
    const body = isBodyMove(t);
    const kept = this.armedTokens.filter(
      (x) => tokenFamily(x) !== fam && !(body && isBodyMove(x)));
    // ONE ASKING CHIP A LINE (the server's _ask_about_done takes the first): an
    // ask, a press or a put-to set down by another is said (C5d review).
    const askOut = fam === 'ask'
      ? this.armedTokens.find((x) => tokenFamily(x) === 'ask' && x.label !== t.label) : undefined;
    // A go-between and a sworn witness are attempts too (cases C5g-2a: the dice decide).
    const clashes = t.verb === 'attempt' || t.verb === 'command'
      || t.verb === 'spread_for_me' || t.verb === 'swear_to';
    const intentStays = !!this.armedIntent && !clashes;
    if (kept.length + 1 + (intentStays ? 1 : 0) > MAX_CHIPS) {
      this.showChipNote(`${MAX_CHIPS} deeds are all one turn will carry — set one down first.`);
      return;
    }
    if (this.armedIntent && clashes) {
      const lbl = this.armedIntent.label;
      this.disarmIntent();
      this.showChipNote(`${lbl} is set aside — a matter cannot ride with ${
        t.verb === 'command' ? 'an order' : 'an attempt'}.`);
    }
    // An ANSWER to a soul's offer set down by another offer chip (one reach a
    // turn): the offer is still before him, so its banner comes back.
    const answerDropped = this.armedTokens.some((x) => !kept.includes(x)
      && (x.verb === 'take' || x.verb === 'decline') && t.verb !== 'take' && t.verb !== 'decline');
    this.armedTokens = [...kept, t];
    if (answerDropped && this.lastOffer) {
      this.setOffer(this.lastOffer);
      this.showChipNote('Your answer to the offer is set down — it is still before you.');
    }
    if (askOut) this.showChipNote(`One asking a line — ${askOut.label ?? 'the other'} is set down.`);
    // A case chip aimed at one soul holds the To chip on them (C5d review): a
    // name typed or another voice does not turn the line from them; a To pick
    // or their leaving sets the chip down (dropStrayCaseChips).
    if (isAimedCaseChip(t) && this.memberList.length >= 2
        && this.memberList.some((m) => m.cid === t.target_cid)) {
      this.addressPicked = t.target_cid ?? null;
    }
    this.toggleTab(null);
    this.refreshNudge();
    this.syncComposerChrome();
    this.input.focus();
    emitTutorialAction('parley_chip', { verb: t.verb });
    if (pend) {
      // The confirm's flow finished: the SAME line goes, with this chip, in
      // the same turn. A chip of another family (a posture from the wheel
      // meanwhile) is just armed, and the flow keeps waiting.
      if (fam === (pend === 'command' ? 'command' : 'reach')) this.sendNow();
      else this.pendingSend = pend;
    }
  }

  /** ARM ONE DEED AND SEND IT AT ONCE — an empty send, the silent deed
   *  (V9: the right-click "Feed on them" arms the Bite attempt at its
   *  stake and it goes as it stands, so the roll, the outcome and the
   *  reply play in the parley). No-op while no conversation is open. */
  sendDeedNow(t: ComposedToken): void {
    if (!this.callbacks) return;
    this.armToken(t);
    // Refused by the turn law (three chips already armed): nothing goes —
    // the armed chips must not be sent without the deed that was asked for.
    if (!this.armedTokens.includes(t)) return;
    // The deed goes silent; a line the lord was drafting waits in the pen.
    const draft = this.input.value;
    this.input.value = '';
    this.sendNow();
    if (draft && !this.input.value) this.input.value = draft;
  }

  disarmToken(index: number): void {
    const gone = this.armedTokens[index];
    this.armedTokens.splice(index, 1);
    // A put chip set down forgets the agenda item it was armed for.
    if (gone && isCouncilToken(gone) && gone.do === 'put_proposal') this.proposeMatterId = '';
    this.refreshNudge();
    this.syncComposerChrome();
  }

  /** Set down every armed chip of one verb: a tier's deed gone stale (a
   *  `door_talk` whose door has shut, or whose soul has walked off). Unlike
   *  takeTokens it leaves the other chips, the offer and the draft alone. */
  disarmVerb(verb: string): void {
    for (let i = this.armedTokens.length - 1; i >= 0; i--) {
      if (this.armedTokens[i].verb === verb) this.disarmToken(i);
    }
  }

  /** How many chips this Send carries now — the armed intent counts. */
  private chipCount(): number {
    return this.armedTokens.length + (this.armedIntent ? 1 : 0);
  }

  /** The turn law's note in the chips row, for a few seconds. */
  private showChipNote(text: string): void {
    this.chipNote = text;
    window.clearTimeout(this.chipNoteTimer);
    this.chipNoteTimer = window.setTimeout(() => {
      this.chipNote = null;
      this.renderTokens();
    }, 4500);
    this.renderTokens();
  }

  /** The offer the lord was answering is answered (or lapses) with the turn
   *  that goes out; called by the send path only when one does. */
  clearOffer(): void {
    this.setOffer(null);
  }

  /** The composed tokens, taken and cleared — called by the send path. */
  takeTokens(): ComposedToken[] {
    const t = this.armedTokens;
    if (t.length) {
      this.armedTokens = [];
      for (const x of t) this.sentTokens.add(x);
    }
    this.chipNote = null;
    // (The offer is cleared by clearOffer() where a real turn goes out: a bare
    // client-only chip answers nothing.)
    this.refreshNudge();
    this.syncComposerChrome();
    return t;
  }

  /** The chips row: To, the armed deeds, the voice, the nudge's guesses. */
  private renderTokens(): void {
    if (!this.tokensRow) return;
    this.tokensRow.replaceChildren();
    const parley = this.mode === 'parley' && this.state !== 'closed';
    const to = parley ? this.resolveAddressee() : { cid: null, how: null };
    // The quill on the cast card follows the To chip, whoever set it.
    this.rail.setAddressed(this.memberList.length >= 2 ? to.cid : null);
    this.chamber?.setAddressed(this.memberList.length >= 2 ? to.cid : null); // ...and on the chamber's seat
    if (parley && this.memberList.length >= 2) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dlg-to' + (to.how === 'named' ? ' dlg-to-named' : '');
      b.innerHTML = `<span class="fo-ico">${iconSvg('quill')}</span>`;
      const s = document.createElement('span');
      s.textContent = `To ${to.cid ? this.shortName(to.cid) : 'no one'} ▾`;
      b.appendChild(s);
      b.title = to.how === 'named'
        ? 'Your words name them — click to address someone else'
        : 'Whom your words are for — click to change';
      b.setAttribute('aria-haspopup', 'menu');
      b.addEventListener('click', () => {
        if (this.toMenu) this.closeToMenu();
        else this.openToMenu();
      });
      this.tokensRow.appendChild(b);
    }
    this.armedTokens.forEach((t, i) => {
      const councilTok = isCouncilToken(t);
      const chip = document.createElement('span');
      chip.className = 'dlg-token-chip'
        + (councilTok ? ' dlg-token-council' : '')
        + (t.warn ? ' dlg-token-warn' : '')
        + (t.rose ? ' dlg-token-rose' : '');
      if (t.hint) chip.title = t.hint;
      else if (councilTok) chip.title = 'Armed council action — add optional words below, then press Send';
      const label = tokenLabel(t).replace(/^\[|\]$/g, '');
      if (councilTok) {
        const tag = document.createElement('span');
        tag.className = 'dlg-token-council-tag';
        tag.textContent = 'ARMED';
        chip.appendChild(tag);
      }
      chip.appendChild(document.createTextNode(
        `${label.charAt(0).toUpperCase()}${label.slice(1)} `));
      const x = document.createElement('button');
      x.type = 'button';
      x.className = 'dlg-intent-x dlg-token-x';
      x.textContent = '×';
      x.title = councilTok ? 'Cancel armed council action' : 'Set the deed down';
      x.setAttribute('aria-label', councilTok ? `Cancel: ${label}` : `Set down: ${label}`);
      x.addEventListener('click', () => this.disarmToken(i));
      chip.appendChild(x);
      // A decision on a matter (bug inbox 10-21 eve): the whole chip sets it
      // down — she changed her mind. The × is the same act; it is skipped
      // here so one click never sets down two chips.
      if (t.verb === 'matter') {
        chip.classList.add('dlg-token-matter');
        chip.title = 'Your choice rides your next words — click to set it down';
        chip.addEventListener('click', (e) => {
          if ((e.target as HTMLElement | null)?.closest('.dlg-token-x')) return;
          this.disarmToken(i);
        });
      }
      this.tokensRow.appendChild(chip);
    });
    if (parley && this.chipNote) {
      const n = document.createElement('span');
      n.className = 'dlg-chip-note';
      n.setAttribute('role', 'status');
      n.textContent = this.chipNote;
      this.tokensRow.appendChild(n);
    }
    if (parley && this.whisperOn) {
      const w = document.createElement('span');
      w.className = 'dlg-voice-chip';
      w.textContent = 'Whispering';
      this.tokensRow.appendChild(w);
    }
    if (parley) {
      for (const hit of this.nudges) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'dlg-suggest';
        b.textContent = hit.label;
        b.title = 'Your words read like a deed — click to arm it (nothing happens unless you do)';
        b.addEventListener('click', () => this.takeSuggestion(hit));
        this.tokensRow.appendChild(b);
      }
    }
    this.tokensRow.style.display = this.tokensRow.childElementCount ? '' : 'none';
    this.syncCouncilArmedButtons();
    this.syncComposerChrome();
    this.syncCaseTalk(); // the case file beside the talk follows the To chip (C5d)
    this.mattersWin?.deedsChanged(); // ...its deeds their armed chips and the doers here (11-23)
    this.syncHearing();  // ...and the moot hearing's file and questions (C5i)
  }

  /** Keep the pen placeholder and Send button unmistakably synced with any
   *  armed council action (arm-then-Send clarity). */
  private syncComposerChrome(): void {
    if (!this.sendBtn || !this.input) return;
    const councilTok = this.armedTokens.find((t) => isCouncilToken(t)) ?? null;
    if (!this.gateway) {
      const armed = !!councilTok && this.mode === 'parley' && this.state !== 'closed';
      this.root.classList.toggle('dlg-council-armed', armed);
      this.sendBtn.classList.toggle('dlg-send-council-warn', armed && !!councilTok?.warn);
      const lbl = this.sendBtn.querySelector('.dlg-send-council');
      if (armed && councilTok) {
        const sendText = councilSendLabel(councilTok);
        if (lbl) lbl.textContent = sendText;
        this.sendBtn.setAttribute('aria-label', sendText);
        this.sendBtn.title = `${sendText} (Enter)`;
      } else {
        if (lbl) lbl.textContent = '';
        this.sendBtn.setAttribute('aria-label', 'Send');
        this.sendBtn.title = 'Send (Enter)';
      }
    }
    if (this.mode === 'parley') {
      if (councilTok) {
        this.input.placeholder = COUNCIL_ARMED_PLACEHOLDER;
      } else if (this.armedIntent) {
        this.input.placeholder = 'Say it in your own words — or send empty to speak it plainly…';
      } else if (this.armedTokens.length) {
        this.input.placeholder = 'Add words to the deed — or send it as it stands…';
      } else {
        this.input.placeholder = this.whisperOn ? 'Whisper…' : 'Speak…';
      }
    }
  }

  // --- whom the words are for ------------------------------------------

  /** The name a soul goes by in the chips row: the card's own short name. */
  private shortName(cid: string): string {
    if (cid === 'all') return 'everyone';
    const m = this.memberList.find((x) => x.cid === cid)
      ?? this.rail.presentOthers().find((x) => x.cid === cid);
    if (!m) return 'them';
    // A masked stranger is a description: mid-sentence it takes a small
    // article ("To a castellan"), a name keeps its capital.
    return railName(this.rail.nameFor(m)).replace(/^(A|An|The) /, (w) => w.toLowerCase());
  }

  /**
   * WHOM THE LINE IS FOR, and why: the player's pick, else a member the
   * draft names (first named wins), else the last NPC to speak, else the
   * first member. Only a talk of two or more NPCs addresses anyone.
   */
  private resolveAddressee(): { cid: string | null; how: 'picked' | 'named' | 'last' | null } {
    const members = this.memberList;
    if (members.length === 0) return { cid: null, how: null };
    if (this.addressPicked === 'all') return { cid: 'all', how: 'picked' };
    if (this.addressPicked && members.some((m) => m.cid === this.addressPicked)) {
      return { cid: this.addressPicked, how: 'picked' };
    }
    const draft = this.input?.value ?? '';
    if (draft && members.length >= 2) {
      let best: { cid: string; at: number } | null = null;
      for (const m of members) {
        const nm = railName(this.rail.nameFor(m));
        // A masked stranger is a description ("a young woman"): only the
        // whole phrase names them; a name is matched as a whole word.
        // chip audit 2026-10-12: the given name ("Alice" for "Lady Alice") names her
        // too; the earliest match of the two counts.
        for (const n of [nm, givenName(nm)]) {
          if (!n) continue;
          const esc = n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
          const hit = new RegExp(`(^|[^\\p{L}])${esc}(?![\\p{L}])`, 'iu').exec(draft);
          if (hit && (!best || hit.index < best.at)) best = { cid: m.cid, at: hit.index };
        }
      }
      if (best) return { cid: best.cid, how: 'named' };
    }
    if (this.lastSpeakerCid && members.some((m) => m.cid === this.lastSpeakerCid)) {
      return { cid: this.lastSpeakerCid, how: 'last' };
    }
    return { cid: members[0].cid, how: 'last' };
  }

  /** The To chip's pick — a cast card click, the To menu, or 'all'. A pick
   *  holds until the line is sent. A one-on-one addresses no one. */
  setAddressee(cid: string | 'all' | null): void {
    // A person-ask open in the drawer takes the card as its answer.
    if (cid && cid !== 'all' && this.pendingPersonPick?.(cid)) return;
    if (this.memberList.length < 2) return;
    this.addressPicked = cid;
    this.dropStrayCaseChips(); // turned from the soul a case chip was for (C5d review)
    this.renderTokens();
    this.input.focus();
  }

  /** The NPC who just spoke — the To chip's default for the next line. */
  noteSpeaker(cid: string | null | undefined): void {
    if (!cid) return;
    this.lastSpeakerCid = cid;
    this.renderTokens();
  }

  /**
   * The addressee to send with this line (deed channel A3c), or null for a
   * one-on-one: `cid` is a member's cid or "all", `name` the chip's word.
   * Taking it resets the pick — the next line starts from the default.
   */
  takeAddressee(): { cid: string; name: string } | null {
    if (this.mode !== 'parley' || this.memberList.length < 2) {
      this.addressPicked = null;
      return null;
    }
    const r = this.resolveAddressee();
    this.addressPicked = null;
    if (!r.cid) return null;
    return { cid: r.cid, name: this.shortName(r.cid) };
  }

  private openToMenu(): void {
    this.closeToMenu();
    const area = this.root.querySelector('.dlg-compose-area') as HTMLElement;
    const menu = document.createElement('div');
    menu.className = 'dlg-to-menu';
    menu.setAttribute('role', 'menu');
    const cur = this.resolveAddressee().cid;
    const opts = [
      ...this.memberList.map((m) => ({ cid: m.cid, name: railName(this.rail.nameFor(m)) })),
      { cid: 'all', name: 'Everyone' },
    ];
    for (const o of opts) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dlg-to-opt' + (o.cid === cur ? ' on' : '');
      b.setAttribute('role', 'menuitem');
      b.textContent = o.name;
      b.addEventListener('click', () => {
        this.closeToMenu();
        this.setAddressee(o.cid);
      });
      menu.appendChild(b);
    }
    area.appendChild(menu);
    this.toMenu = menu;
  }

  private closeToMenu(): void {
    this.toMenu?.remove();
    this.toMenu = null;
  }

  // --- the nudge --------------------------------------------------------

  /** Re-read the draft: which tabs glow, which suggestions show. Advisory
   *  only — a suggestion arms nothing until clicked. */
  private refreshNudge(): void {
    // THE MINOR FENCE: with a minor party to the offer the drawer is aimed at,
    // no romantic offer is suggested (Kiss?, Embrace?, Lie together?).
    // chip audit 2026-10-12: with the chip cap full nothing could be armed from
    // a suggestion, so none is shown.
    this.nudges = this.mode === 'parley' && this.state !== 'closed'
        && this.chipCount() < MAX_CHIPS
      ? nudgeFor(this.input?.value ?? '', this.armedTokens, this.offerMinor())
      : [];
    for (const [key, b] of this.tabBtns) {
      b.classList.toggle('nudge', this.nudges.some((h) => h.tab === key));
    }
    this.renderTokens();
  }

  /** A suggestion clicked: arm it when it is whole, else open its drawer. */
  private takeSuggestion(hit: NudgeHit): void {
    if (hit.token) {
      const t: ComposedToken = { ...hit.token };
      if (t.verb === 'emote') {
        const to = this.deedTarget();
        t.target_cid = to?.cid ?? null;
        if (to) t.label = `${t.label} › ${to.name}`;
      }
      this.armToken(t);
      return;
    }
    if (hit.tab === 'offer' && hit.what) {
      this.openTab('offer');
      this.pickOffer(hit.what);
      return;
    }
    if (hit.tab === 'attempt') {
      this.attemptCtype = hit.ctype ?? null;
      this.openTab('attempt');
      if (this.attemptCtype && INFO_ONLY_CTYPES.includes(this.attemptCtype)) {
        this.armAttempt(INFO_STAKE.key, INFO_STAKE.label);
      }
      return;
    }
    if (hit.tab === 'command' && hit.cmd) {
      this.openTab('command');
      const tile = COMMAND_TILES.find((c) => c.key === hit.cmd);
      if (tile) this.runCommand(tile);
      return;
    }
    if (hit.tab === 'do' && hit.verb && WARDROBE_VERBS.includes(hit.verb)) {
      this.openTab('do');
      this.pickWardrobe(hit.verb);
      return;
    }
    if (hit.tab === 'do' && hit.verb) {
      this.openTab('do');
      this.pickStation(hit.verb);
      return;
    }
    this.openTab(hit.tab);
  }

  // --- the send-time confirm -------------------------------------------

  /**
   * A SEND (the seal, or Enter). A line that reads, with high confidence, as
   * an ORDER or an OFFER — while no chip of that family is armed — does not
   * go yet: the confirm bar asks whether to arm the deed with it (a player
   * who typed "Leave us" and forgot the chip; arming it next turn is too
   * late, the talk has moved on). It never asks over an empty (silent)
   * send, an armed intent, a line with no match, a family ticked "Don't ask
   * again", or when there is no one present to take the deed. The question
   * is all it adds: nothing arms without the player's yes, and nothing ever
   * fires from the text itself.
   *
   * With a matter armed (R4 lifted) it still asks about an offer — the two
   * ride together — but never about an order, which cannot ride with one.
   */
  private requestSend(fromKey: boolean): void {
    if (this.confirmHit) {
      if (fromKey) this.confirmArm();
      else this.confirmArmBtn?.focus();
      return;
    }
    const text = this.input.value.trim();
    if (text && this.inParley && this.state === 'open'
        && !this.sendBtn.disabled && this.callbacks
        && !this.armedTokens.some((x) => isCouncilToken(x))) {
      const found = this.findConfirm(text);
      if (found) {
        this.showConfirm(found.hit, found.preset);
        return;
      }
    }
    this.sendNow();
  }

  /** The line goes as it stands, with whatever chips are armed. */
  private sendNow(): void {
    this.hideConfirm();
    const text = this.input.value.trim();
    // An ARMED intent — or an armed deed chip — may send empty: a silent deed.
    // At the gate nothing more is said: the seal is the way in (2026-11-15).
    if (this.gateway) return;
    if ((!text && !this.armedIntent && this.armedTokens.length === 0)
        || this.sendBtn.disabled || !this.callbacks) return;
    // Whom it is for is read BEFORE the pen is cleared: a name typed in
    // the line is one of the ways the To chip is set.
    const to = this.takeAddressee();
    this.input.value = '';
    this.closeToMenu();
    this.callbacks.onSend(text, this.whisperOn, to);
    if (this.inParley) emitTutorialAction('parley_send');
    this.refreshNudge();
  }

  /** The families still open to a question, and the one the line reads as. */
  private findConfirm(text: string): { hit: ConfirmHit; preset: DeedPreset } | null {
    const armedFams = new Set(this.armedTokens.map(tokenFamily));
    const fams: ConfirmFamily[] = [];
    // THE CAP: a family whose chip would be refused is not asked about (an
    // offer may still replace an armed body move — checked once the offer is
    // known, below). Nor is an order over an armed matter: it cannot ride
    // with one.
    const full = this.chipCount() >= MAX_CHIPS;
    // An order needs someone at hand to take it; an offer, someone in the talk.
    // Nor over an armed decision on a docket matter (bug inbox 10-21 eve): "Very
    // well, begin the yard" is the lord's word ON the decision, not an order.
    if (!armedFams.has('command') && !confirmOff('command') && this.presentPeople().length
        && !this.armedIntent && !armedFams.has('verb:matter') && !full) {
      fams.push('command');
    }
    // The offer family is the server's one reach a turn: an armed answer to
    // THEIR offer (take / decline) or any touch already fills it.
    if (!armedFams.has('reach') && !confirmOff('offer') && this.memberList.length) {
      fams.push('offer');
    }
    // THE MINOR FENCE: a romantic offer is never asked about when a minor is
    // party to it — the soul the drawer is aimed at (confirmFor), or the one
    // the line names (below, once the preset knows whom). The line goes as
    // words; the server refuses a romantic offer at a child either way.
    const hit = confirmFor(text, fams, this.offerMinor());
    if (!hit) return null;
    // "Come with me" over an armed arm / hand / walk chip: the walking hold
    // IS the follow (she walks at his side) — asking for a Follow me too is
    // redundant (playtest 2026-10-12).
    if (hit.key === 'follow_me' && this.armedTokens.some((x) => {
      const v = (x.verb || '').toLowerCase();
      const w = (x.what || '').toLowerCase();
      return v === 'arm' || v === 'hold_hands' || v === 'walk'
        || (v === 'offer' && (w === 'arm' || w === 'hold_hands'));
    })) return null;
    if (hit.family === 'offer' && full
        && !(isBodyMove({ verb: 'offer', what: hit.key })
             && this.armedTokens.some((x) => isBodyMove(x)))) {
      return null;
    }
    const preset = this.presetFor(hit);
    // ...and over one ALREADY on his arm / in his hand: she walks with him.
    const held = this.selfState?.pair;
    if (hit.key === 'follow_me' && held
        && (held.verb === 'arm' || held.verb === 'hold_hands')
        && !!preset.cid && held.partners.includes(preset.cid)) return null;
    if (hit.family === 'offer' && ROMANTIC_OFFERS.has(hit.key)
        && preset.cid && this.minorIds.has(preset.cid)) return null;
    // chip audit 2026-10-12: the server refuses Lie together outside the hold
    // the Offer drawer gates it on - do not ask what will be refused.
    if (hit.key === 'lie_together'
        && !lieTogetherOpen(held)) return null;
    // ...and an offer of the very hold he is already in with her ("take my arm"
    // while she is on it) asks for nothing.
    if (hit.family === 'offer' && held && held.verb === hit.key
        && !!preset.cid && held.partners.includes(preset.cid)) return null;
    // ...and "Follow me" to one already following him.
    if (hit.key === 'follow_me' && preset.cid && this.rail.isFollowing(preset.cid)) return null;
    // A Go with nowhere known to send them, or a Fetch with no one to be
    // fetched, cannot be armed at all — so it is not asked.
    if (hit.key === 'go' && !(this.folio.places?.() ?? []).length) return null;
    // chip audit 2026-10-12: "go to Alice" names a soul, not a room - unless a
    // place also matches (presetFor), it sends nobody anywhere.
    if (hit.key === 'go' && !preset.placeId) {
      const souls = [...this.presentPeople(), ...(this.folio.people?.() ?? [])];
      if (this.namesIn(hit.object, souls).length) return null;
    }
    if (hit.key === 'fetch') {
      const pool = [...this.presentPeople(), ...(this.folio.people?.() ?? [])];
      if (!pool.some((p) => p.cid !== preset.cid)) return null;
    }
    if (hit.key === 'offer_drink' && !this.hasDrinkSource()) return null;
    return { hit, preset };
  }

  /** Those of `list` the text names, each as a whole word or phrase. */
  private namesIn(text: string, list: { cid: string; name: string }[]): { cid: string; name: string }[] {
    if (!text) return [];
    const out: { cid: string; name: string }[] = [];
    for (const p of list) {
      const nm = (p.name || '').trim();
      if (!nm || out.some((o) => o.cid === p.cid)) continue;
      // chip audit 2026-10-12: "Alice, take my arm" for "Lady Alice" - the
      // given name names her too.
      const named = [nm, givenName(nm)].some((n) => {
        const esc = n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        return n.length > 0 && new RegExp(`(^|[^\\p{L}])${esc}(?![\\p{L}])`, 'iu').test(text);
      });
      if (named) out.push(p);
    }
    return out;
  }

  /**
   * What the confirm can fill in without asking — ONLY the unambiguous:
   * the To chip's explicit pick; else the one soul the line names (a Fetch's
   * object and a Go's destination are read apart, so "Fetch Aelfric" names
   * the one fetched, not the one sent); else the only soul there is (or the
   * one in a one-on-one). A To chip that merely defaulted to the last
   * speaker is a guess, and a guess is asked. Unfilled parts run the
   * drawer's own flow when the player says yes.
   */
  private presetFor(hit: ConfirmHit): DeedPreset {
    const pool = hit.family === 'command'
      ? this.presentPeople()
      : this.memberList.map((m) => ({ cid: m.cid, name: railName(this.rail.nameFor(m)) }));
    const preset: DeedPreset = {};
    const reads = hit.object ? hit.text.replace(hit.object, ' ') : hit.text;
    let target: { cid: string; name: string } | undefined;
    if (this.addressPicked && this.addressPicked !== 'all') {
      target = pool.find((p) => p.cid === this.addressPicked);
    } else if (this.addressPicked !== 'all') {
      const named = this.namesIn(reads, pool);
      if (named.length === 1) target = named[0];
      else if (named.length === 0) {
        if (pool.length === 1) target = pool[0];
        else if (this.memberList.length === 1) {
          target = pool.find((p) => p.cid === this.memberList[0].cid);
        }
      }
    }
    if (target) {
      preset.cid = target.cid;
      const short = this.shortName(target.cid);
      preset.name = short === 'them' ? target.name : short;
    }
    if (hit.key === 'fetch_drink') {
      preset.drinkWant = drinkWantFromText(hit.object || hit.text);
    } else if (hit.key === 'fetch') {
      const whoPool = [...this.presentPeople(), ...(this.folio.people?.() ?? [])]
        .filter((p) => p.cid !== preset.cid);
      const who = this.namesIn(hit.object, whoPool);
      if (who.length === 1) preset.whoCid = who[0].cid;
    } else if (hit.key === 'go') {
      const places = (this.folio.places?.() ?? []).filter((p) => {
        const nm = (p.name || '').toLowerCase().replace(/^the\s+/, '').trim();
        // chip audit 2026-10-12: whole-word, not substring ("shall" is not "hall").
        return nm.length > 2 && this.namesIn(hit.object, [{ cid: p.id, name: nm }]).length > 0;
      });
      if (places.length === 1) preset.placeId = places[0].id;
    } else if (hit.key === 'leave') {
      if (/\buntil i (?:call|send for|summon)\b/.test(hit.text)) preset.minutes = UNTIL_I_CALL_MIN;
      else if (/\b(?:an|one) hour\b/.test(hit.text)) preset.minutes = 60;
      else if (/\b(?:a while|a little while|a moment|a spell)\b/.test(hit.text)) preset.minutes = 30;
    }
    return preset;
  }

  /** Raise the bar: "This reads like an order — Leave us › Finnguala." */
  private showConfirm(hit: ConfirmHit, preset: DeedPreset): void {
    this.closeToMenu();
    this.toggleTab(null);
    this.confirmHit = hit;
    this.confirmPreset = preset;
    const bar = this.confirmBar;
    bar.replaceChildren();
    const noun = hit.family === 'command' ? 'order' : 'offer';
    const text = document.createElement('div');
    text.className = 'dlg-confirm-text';
    text.id = 'dlg-confirm-text';
    const kicker = document.createElement('span');
    kicker.className = 'dlg-confirm-kicker';
    kicker.textContent = `This reads like an ${noun}`;
    const what = document.createElement('span');
    what.className = 'dlg-confirm-what';
    what.textContent = ` — ${hit.label}${preset.name ? ` › ${preset.name}.` : '…'}`;
    text.append(kicker, what);
    const acts = document.createElement('div');
    acts.className = 'dlg-confirm-acts';
    const arm = document.createElement('button');
    arm.type = 'button';
    arm.className = 'dlg-confirm-arm';
    arm.textContent = 'Arm it and send';
    arm.title = `Arm the ${noun} and send your words with it (Enter)`;
    arm.addEventListener('click', () => this.confirmArm());
    const words = document.createElement('button');
    words.type = 'button';
    words.className = 'dlg-confirm-words';
    words.textContent = 'Just words';
    words.title = 'Send it as you wrote it, with no deed (Escape)';
    words.addEventListener('click', () => this.confirmJustWords());
    const tick = document.createElement('label');
    tick.className = 'dlg-confirm-tick';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = confirmOff(hit.family);
    box.addEventListener('change', () => setConfirmOff(hit.family, box.checked));
    tick.append(box, document.createTextNode(` Don't ask again for ${noun}s`));
    acts.append(arm, words, tick);
    bar.append(text, acts);
    bar.setAttribute('aria-labelledby', 'dlg-confirm-text');
    bar.style.display = '';
    this.confirmArmBtn = arm;
    arm.focus();
  }

  private hideConfirm(): void {
    if (!this.confirmBar) return;
    this.confirmHit = null;
    this.confirmPreset = {};
    this.confirmArmBtn = null;
    const hadFocus = this.confirmBar.contains(document.activeElement);
    this.confirmBar.style.display = 'none';
    this.confirmBar.replaceChildren();
    if (hadFocus && this.state === 'open') this.input.focus();
  }

  /** "Arm it and send": arm the chip — through the drawer's own flow when it
   *  still needs whom / where / how long — then send the SAME line with it. */
  private confirmArm(): void {
    const hit = this.confirmHit;
    const preset = this.confirmPreset;
    if (!hit) return;
    this.hideConfirm();
    if (hit.family === 'command') {
      const tile = COMMAND_TILES.find((c) => c.key === hit.key);
      if (!tile) return;
      this.openTab('command');
      this.pendingSend = 'command';
      this.runCommand(tile, preset);
    } else {
      this.openTab('offer');
      this.pendingSend = 'offer';
      this.pickOffer(hit.key, preset);
    }
    // Still waiting: a question stands in the drawer. Put the keyboard on
    // its first answer (Escape there folds it and cancels the send).
    if (this.pendingSend && this.activeTab) {
      this.drawer.querySelector<HTMLButtonElement>('.dlg-drawer-ask .dlg-pill')?.focus();
    }
  }

  /** "Just words": the line goes as typed, no deed. */
  private confirmJustWords(): void {
    if (!this.confirmHit) return;
    this.hideConfirm();
    this.sendNow();
  }

  // --- the drawer -------------------------------------------------------

  /** A question the drawer is asking (Whom? Where? How long?). */
  private drawerAsk: {
    prompt: string;
    /** `title`: the option's whole wording, shown on hover (a garment's full phrase). */
    options: { value: string; label: string; group?: string; title?: string }[];
    pick: (value: string, label: string) => void;
    /** The options are people: a cast card click answers it too. */
    people?: boolean;
    /** Hovering an option (null on leaving it) — the station ask lights
     *  the furnishing in the room. */
    hover?: (value: string | null) => void;
  } | null = null;
  private askQuery = '';
  private askSort: 'group' | 'az' = 'group';
  /** A line of words the drawer asks for (Send with a word): a small pen,
   *  and what its Arm does with the text (empty allowed when `optional`). */
  private drawerText: {
    prompt: string;
    placeholder: string;
    optional: boolean;
    submit: (text: string) => void;
  } | null = null;
  private drawerNote: string | null = null;
  /** THE WARDROBE (clothes-values phase 2): the backend, for the wardrobe
   *  the Dress tile opens; whether something was taken off (Dress again is
   *  greyed until it was — null while unknown); and the Undress-in-company
   *  question standing in the drawer. */
  private api: BackendAPI | null = null;
  private wardrobeLast: boolean | null = null;
  private undressAsk: string | null = null;

  /** The deeds the lord may press (Accuse), and whether its sub-chips show. */
  private accuseDeeds: AccusableDeed[] = [];
  private tellDeeds: TellableDeed[] = [];
  /** C3: the deeds he may put to a soul of the talk, one row per (deed,
   *  doer) - present even 1-on-1, where tellDeeds is empty. */
  private confrontDeeds: ConfrontableDeed[] = [];
  /** C7: the secrets he holds on souls of this talk (with their prices) and
   *  the demands put to him by those present (GET /api/parley/leverage). */
  private leverage: ParleyLeverage | null = null;

  /** The rail's card click, routed to an open person-ask first. */
  private pendingPersonPick: ((cid: string) => boolean) | null = null;

  private openTab(tab: FolioTab): void {
    if (this.isCouncilLive() && !this.councilActionsExpanded && COUNCIL_FOLDED_TABS.has(tab)) {
      this.setCouncilActionsExpanded(true);
    }
    if (this.activeTab !== tab) this.toggleTab(tab);
  }

  /** Open a tab's drawer (or fold it: the same tab again, or null). */
  private toggleTab(tab: FolioTab | null): void {
    if (tab !== null && this.activeTab === tab) tab = null;
    // At the road's gate the deed drawers stay folded (setGateway, 2026-11-15).
    if (this.gateway) tab = null;
    // Any fold or switch of the drawer abandons a confirm flow in progress.
    this.pendingSend = null;
    // ANOTHER TAB, ANOTHER PAGE (C5e-1 review): the Matters window goes when
    // the player opens another drawer. A bare fold (null) keeps it: arming a
    // chip folds the drawer, and a press or put-to armed from the case file
    // must leave the page up for the answer (C5d).
    if (tab) this.mattersWin?.closeDocked();
    this.activeTab = tab;
    this.drawerAsk = null;
    this.drawerText = null;
    this.drawerNote = null;
    this.undressAsk = null;
    this.pendingPersonPick = null;
    this.endStationPick();
    // "Give an order…" holds only while the Command tab stays open.
    if (tab !== 'command') this.commandFor = null;
    if (tab !== 'offer') this.offerFor = null;
    this.askWayOpen = false;
    this.goBetween = null;
    this.orderPick = null;
    if (tab === 'do') this.refreshWardrobeLast();
    if (tab === 'offer') this.refreshCarriedBottle();
    if (tab !== 'attempt') this.attemptCtype = null;
    for (const [k, b] of this.tabBtns) {
      const on = k === tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-expanded', on ? 'true' : 'false');
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    }
    this.litBook();
    if (!this.drawer) return;
    if (!tab) {
      this.drawer.style.display = 'none';
      this.drawer.replaceChildren();
      // the asks on the docked page lose their question too (an arm folds it)
      if (this.asksUp()) this.renderDrawer();
      return;
    }
    // The Offer and Command drawers read who may be sent for an order, and how each order stands (Q1).
    if (tab === 'offer' || tab === 'command') this.refreshChipMenu();
    this.renderDrawer();
  }

  private tile(icon: string, label: string, onPick: () => void,
               opts: { on?: boolean; disabled?: boolean; rose?: boolean; cls?: string; hint?: string } = {}): HTMLButtonElement {
    const b = iconButton(
      'dlg-tile' + (opts.on ? ' on' : '') + (opts.rose ? ' rose' : '') + (opts.cls ? ` ${opts.cls}` : ''),
      icon, label);
    if (opts.disabled) b.disabled = true;
    if (opts.hint) b.title = opts.hint;
    b.addEventListener('click', onPick);
    return b;
  }

  /** Rebuild the open drawer: its tiles, then any question it is asking. */
  private renderDrawer(): void {
    const tab = this.activeTab;
    this.drawer.replaceChildren();
    // THE TALK'S ASKS ARE ON THE PAGE (crime-flow G): with no drawer open and the docked page
    // up, what the Matters drawer held is drawn into its "With <name>" slot instead - the same
    // tiles, the same step-2 questions (whom? which matter? how?), the same arming.
    const page = tab ? null : this.asksHost();
    if (!tab && !page) return;
    const host = page ?? this.drawer;
    if (page) {
      page.replaceChildren();
    } else if (tab) {
      this.drawer.style.display = '';
      this.drawer.dataset.tab = tab;
      // The tab bar is icon-only; the open tab's name is the drawer's head
      // (theme.css .dlg-drawer::before). "Body…" is the wheel's ask, not a title.
      this.drawer.dataset.title = (this.tabBtns.get(tab)?.dataset.label ?? '').replace(/…$/, '');
    }
    const row =(cls = ''): HTMLElement => {
      const r = document.createElement('div');
      r.className = `dlg-drawer-row ${cls}`.trim();
      host.appendChild(r);
      return r;
    };
    const caption = (text: string): void => {
      const c = document.createElement('div');
      c.className = 'dlg-drawer-caption';
      c.textContent = text;
      host.appendChild(c);
    };

    if (tab === 'do') {
      const r = row();
      const pair = this.selfState?.pair ?? null;
      const paired = !!pair;
      // THE BIND TABLE (core/bindRules — the server's mirror): while held,
      // a change the table BLOCKS is greyed out, and one that ENDS the hold
      // wears the warning tint.
      const held = pair && isBind(pair.verb) ? pair : null;
      const verdict = (key: string): string | null => {
        if (!held) return null;
        const change = key === 'face_away' || key === 'face_toward' ? key : changeForAct(key);
        if (!change) return null;
        return bindRule(held.verb, change, { nature: held.nature, variant: held.variant }).effect;
      };
      const doCtx = this.tileCtx();
      for (const t of DO_TILES) {
        if (!tileShown(t, doCtx)) continue;
        if (t.key === 'let_go') {
          if (!paired) continue;
          // A COUPLING's end is the MAN's choice (withdraw | finish), rendered
          // on the state strip; anyone else's, and any other hold's, is a plain end.
          if (pair?.nature === 'coupling' && pair.finish_choice) {
            continue;
          }
          const lbl = isIntimate(pair?.nature) ? 'End' : t.label;
          r.appendChild(this.tile(t.icon, lbl, () => this.armToken({ verb: 'let_go', label: lbl })));
          continue;
        }
        if (t.key === 'walk') {
          r.appendChild(this.tile(t.icon, t.label, () => this.pickWalkPlace(), { hint: t.hint }));
          continue;
        }
        if (t.wardrobe) {
          const noLast = t.key === 'redress' && this.wardrobeLast !== true;
          r.appendChild(this.tile(t.icon, t.label, () => this.pickWardrobe(t.key), {
            disabled: noLast,
            hint: noLast ? 'Nothing has been taken off' : undefined,
          }));
          continue;
        }
        if (t.door) {
          const doors = this.folio.doors?.() ?? [];
          const verb = t.key as 'close_door' | 'bolt_door' | 'unbolt_door';
          const cand = verb === 'close_door' ? doors.filter((d) => d.state === 'open')
            : verb === 'unbolt_door' ? doors.filter((d) => d.state === 'barred' && d.bolt === 'yours')
            : doors.filter((d) => d.state === 'open' || d.state === 'closed');
          if (!cand.length) continue;
          const usable = verb === 'bolt_door' ? cand.filter((d) => d.canBar) : cand;
          const armDoor = (d: FolioDoor): void => this.armToken({
            verb: 'door', do: verb.replace(/_door$/, ''), door_to: d.beyondId, label: `${t.label} › ${d.name}`,
          });
          r.appendChild(this.tile(t.icon, t.label, () => {
            if (usable.length === 1) { armDoor(usable[0]); return; }
            this.ask('Which door?', usable.map((d) => ({ value: d.beyondId, label: d.name })), (id) => {
              const hit = usable.find((d) => d.beyondId === id);
              if (hit) armDoor(hit);
            });
          }, { disabled: usable.length === 0, hint: usable.length === 0 ? 'the bar is on the other side' : undefined }));
          continue;
        }
        const eff = verdict(t.key);
        const blocked = eff === 'blocked';
        const ends = eff === 'ends';
        r.appendChild(this.tile(t.icon, t.label, () => {
          if (t.key === 'face_away' || t.key === 'face_toward') {
            const to = this.deedTarget();
            const away = t.key === 'face_away';
            this.armToken({
              verb: 'face', do: away ? 'away' : 'toward', target_cid: to?.cid ?? null,
              label: to ? `${t.label} › ${to.name}` : t.label,
            });
          } else if (t.station) this.pickStation(t.key);
          else if ((t.key === 'drink' || t.key === 'eat') && this.venueMenu?.length) this.pickBoard(t.key);
          else this.armToken({ verb: t.key, label: t.key === 'stand' ? 'Rise' : t.label });
        }, {
          disabled: blocked,
          cls: ends ? 'dlg-tile-ends' : undefined,
          hint: blocked ? 'Not while you are held' : ends ? 'This ends the hold' : undefined,
        }));
      }
      // THE SHIFT: the positions the hold's context allows now (a lap, lying
      // together, a standing embrace, kneeling together) — the server's list.
      const shifts = pair?.shift_dos ?? [];
      if (shifts.length) {
        caption('Shift');
        const sr = row();
        // ONE label source with the wheel's Pose ring (bindRules.shiftLabel).
        const ctx = pair ? shiftContextOf(pair, this.selfState?.posture) : null;
        for (const d of shifts) {
          const lbl = shiftLabel(ctx, d);
          sr.appendChild(this.tile('embrace', lbl, () => this.armToken(
            { verb: 'shift', do: d, label: `Shift › ${lbl.toLowerCase()}` }), { rose: roseHold(pair) }));
        }
      }
      if (this.composeHandler) {
        r.appendChild(this.tile('more', 'The wheel…', () => {
          this.toggleTab(null);
          this.composeHandler?.();
        }, { cls: 'dlg-compose' }));
      }
    } else if (tab === 'emote') {
      const r = row();
      for (const t of EMOTE_TILES) {
        r.appendChild(this.tile(t.icon, t.label, () => {
          const to = this.deedTarget();
          this.armToken({
            verb: 'emote', do: t.key, target_cid: to?.cid ?? null,
            label: to ? `${t.label} › ${to.name}` : t.label,
          });
        }));
      }
    } else if (tab === 'offer') {
      const offerWho = this.offerFor
        ? this.presentPeople().find((p) => p.cid === this.offerFor) : undefined;
      if (offerWho) caption(`Offers for ${offerWho.name}`);
      const ctx = this.tileCtx(offerWho?.cid);
      // THE MINOR FENCE: with a minor party the Romantic group is not drawn
      // at all (Lie together's greyed tile is drawn inside it, so it goes
      // too) and Hold hands is drawn in the Friendly group instead.
      const fade = this.isFadeMode();
      for (const g of offerTilesFor(this.offerMinor(), fade)) {
        const tiles = g.tiles.filter((t) => tileShown(t, ctx));
        if (!tiles.length) continue;
        caption(g.group);
        const r = row(g.rose ? 'rose' : '');
        // chip audit 2026-10-12: the server refuses a contact offer through a
        // door, and a third arm / hand once he walks with two.
        const offerTo = offerWho?.cid ?? this.offerFor ?? this.deedTarget()?.cid ?? null;
        const throughDoor = isDoorPartner(offerTo);
        const sp0 = this.selfState?.pair ?? null;
        const armsFull = (!!sp0 && (sp0.verb === 'arm' || sp0.verb === 'hold_hands')
          && sp0.partners.length >= 2) || this.walkingPartners.length >= 2;
        for (const t of tiles) {
          let hint = (fade && t.key === 'be_intimate')
            ? 'Draws the curtain: an hour passes'
            : t.hint;
          let barred = false;
          if (throughDoor) {
            barred = true;
            hint = 'Not through a door';
          } else if (armsFull && (t.key === 'arm' || t.key === 'hold_hands')) {
            barred = true;
            hint = 'Your arms are full';
          } else if (t.key === 'be_intimate' && isIntimate(sp0?.nature)) {
            // bf1107 same_sex_intercourse_and_repeat_intimate_leaks (user
            // 11-07): already intimate in this hold - a second Be intimate
            // arms a reach the server can only refuse.
            barred = true;
            hint = 'You are already intimate';
          } else if (t.key === 'invite' && this.chipMenu && (!this.chipMenu.invitable || this.chipMenu.invitable.length === 0)) {
            barred = true;
            hint = 'No one else is here to call over';
          }
          r.appendChild(this.tile(t.icon, t.label, () => this.pickOffer(t.key),
            { rose: g.rose, hint, disabled: barred }));
        }
        if (g.group === 'Gifts') {
          // Give coin asks an amount, as a bribe does: the purse rides the chip.
          const purse = row('dlg-purse');
          const l = document.createElement('label');
          l.textContent = 'Coin to give';
          const n = document.createElement('input');
          n.type = 'number';
          n.min = '1';
          n.max = '9999';
          n.value = String(this.giftAmount);
          n.className = 'dlg-purse-n';
          n.addEventListener('input', () => {
            this.giftAmount = Math.min(9999, Math.max(1, Math.floor(Number(n.value) || 0)));
          });
          n.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
          const unit = document.createElement('span');
          unit.textContent = 'pence';
          l.appendChild(n);
          purse.append(l, unit);
        }
        if (g.group === 'A contest') {
          // The stake rides the chip, as the gift's coin does. The player's
          // own purse is the server's to check; hers is never shown here.
          const purse = row('dlg-purse');
          const l = document.createElement('label');
          l.textContent = 'Stake, each';
          const n = document.createElement('input');
          n.type = 'number';
          n.min = '1';
          n.max = '9999';
          n.value = String(this.stakeAmount);
          n.className = 'dlg-purse-n';
          n.addEventListener('input', () => {
            this.stakeAmount = Math.min(9999, Math.max(1, Math.floor(Number(n.value) || 0)));
          });
          n.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
          const unit = document.createElement('span');
          unit.textContent = 'pence';
          l.appendChild(n);
          purse.append(l, unit);
        }
        // THE CHILD DEED: in play mode, only inside a hold with its partner.
        // Under fade to black, NOT drawn at all (the banner asks instead).
        const sp = this.selfState?.pair ?? null;
        // Drawn greyed outside such a hold so the player can see it exists
        // and why it is shut (playtest 2026-10-04: it was invisible until
        // Be intimate, which read as missing). A disabled button still
        // shows its title on hover.
        if (g.rose && !fade) {
          const live = lieTogetherOpen(sp);
          const lt = this.tile(LIE_TOGETHER_TILE.icon, LIE_TOGETHER_TILE.label,
            () => this.pickOffer(LIE_TOGETHER_TILE.key), {
              rose: true, cls: 'dlg-tile-hinted', disabled: !live || throughDoor,
              hint: live ? LIE_TOGETHER_TILE.hint : 'Only within an intimate hold — Be intimate first',
            });
          const h = document.createElement('span');
          h.className = 'dlg-tile-hint';
          h.textContent = live ? LIE_TOGETHER_TILE.hint : 'be intimate first';
          lt.appendChild(h);
          r.appendChild(lt);
        }
      }
    } else if (tab === 'attempt') {
      const r = row('dlg-drawer-grid');
      // Haggle needs the keeper of the shop or an open market stallholder in this talk (cases C6a).
      const keeper = this.shopHere?.keeperId;
      const hasStallKeeper = !this.shopHere?.shut && [...this.stallKeeperIds].some((c) => this.hasMember(c));
      const attemptCtx = { ...this.tileCtx(), shopKeeper: (!!keeper && this.hasMember(keeper)) || hasStallKeeper };
      const shown = ATTEMPT_TILES.filter((t) => tileShown(t, attemptCtx));
      if (this.attemptCtype && !shown.some((t) => t.key === this.attemptCtype)) {
        this.attemptCtype = null;
      }
      const attemptTo = this.deedTarget()?.cid ?? null;
      const attemptThroughDoor = isDoorPartner(attemptTo);
      for (const t of shown) {
        // V9: a failed bite bars the next for a day — the tile stays on the
        // table, barred, with the hours left (the server refuses it too).
        const doorBlocked = t.key === 'bite' && attemptThroughDoor;
        const barred = t.key === 'bite' && this.biteBarredHours > 0;
        if ((barred || doorBlocked) && this.attemptCtype === 'bite') this.attemptCtype = null;
        r.appendChild(this.tile(t.icon, barred ? `${t.label} (${this.biteBarredHours}h)` : t.label, () => {
          const next = this.attemptCtype === t.key ? null : t.key;
          this.attemptCtype = next;
          this.drawerAsk = null;
          this.renderDrawer();
          if (next && INFO_ONLY_CTYPES.includes(next)) {
            this.armAttempt(INFO_STAKE.key, INFO_STAKE.label);
          }
        }, {
          on: this.attemptCtype === t.key,
          disabled: barred || doorBlocked,
          hint: doorBlocked
            ? 'Not through a door'
            : barred
              ? `Your last bite failed — ${this.biteBarredHours} hours before you can try again`
              : t.hint,
        }));
      }
      if (this.attemptCtype && !INFO_ONLY_CTYPES.includes(this.attemptCtype)) {
        const bite = this.attemptCtype === 'bite';
        caption(bite ? 'What will you take?' : 'How great is the ask?');
        const bar = row('dlg-stakes');
        bar.setAttribute('role', 'group');
        for (const s of bite ? BITE_STAKES : STAKES) {
          const b = document.createElement('button');
          b.type = 'button';
          const warn = (s as { warn?: string }).warn;
          b.className = 'dlg-stake' + (warn ? ' dlg-tile-ends' : '');
          b.textContent = s.label;
          if (warn) b.title = warn;
          b.addEventListener('click', () => this.armAttempt(s.key, s.label));
          bar.appendChild(b);
        }
        if (INFO_CTYPES.includes(this.attemptCtype)) {
          // THE INFO STAKE (cases C6a): for what they know of a matter or a soul - picked next.
          // Its own slim bar under the four: a fifth segment would crush them at UI scale 2.
          const ib = row('dlg-stakes');
          ib.setAttribute('role', 'group');
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'dlg-stake';
          b.textContent = INFO_STAKE.label;
          b.title = 'Ask it for what they know of one of your matters, or of someone';
          b.addEventListener('click', () => this.armAttempt(INFO_STAKE.key, INFO_STAKE.label));
          ib.appendChild(b);
        }
        if (this.attemptCtype === 'bribery') {
          // A bribe asks an amount: the purse rides the chip.
          const purse = row('dlg-purse');
          const l = document.createElement('label');
          l.textContent = 'The purse';
          const n = document.createElement('input');
          n.type = 'number';
          n.min = '1';
          n.max = '9999';
          n.value = String(this.bribeAmount);
          n.className = 'dlg-purse-n';
          n.addEventListener('input', () => {
            const v = Math.max(1, Math.floor(Number(n.value) || 0));
            this.bribeAmount = v;
          });
          // Escape passes to the drawer, which folds (the pause menu no
          // longer takes it while the keyboard is in the folio).
          n.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
          const unit = document.createElement('span');
          unit.textContent = 'pence';
          l.appendChild(n);
          purse.append(l, unit);
        }
      }
      // FORCE / VIOLENCE (bugs/inbox 20261209-154625): bare blows arm chips;
      // Fight / Draw weapon / Restrain enter the live fight engine directly.
      caption('Force');
      const fr = row();
      for (const t of FORCE_TILES) {
        fr.appendChild(this.tile(t.icon, t.label, () => this.pickForce(t.key), {
          cls: t.warn ? 'dlg-tile-ends' : undefined,
          disabled: attemptThroughDoor,
          hint: attemptThroughDoor ? 'Not through a door' : t.hint,
        }));
      }
      // THE UNDERHANDED PAIR (action surfaces): no stake, no dice — the
      // server's own notice roll decides whether a hand is felt or seen.
      caption('Underhanded');
      const ur = row();
      for (const t of COVERT_TILES) {
        ur.appendChild(this.tile(t.icon, t.label, () => this.pickCovert(t.key), { hint: t.hint }));
      }
    } else if (tab === 'command') {
      const forWho = this.commandFor
        ? this.presentPeople().find((p) => p.cid === this.commandFor) : undefined;
      if (forWho) caption(`Orders for ${forWho.name}`);
      const r = row();
      for (const t of COMMAND_TILES.filter((c) => !c.page)) {
        // Go home only while someone of the talk can be sent (or the one the
        // orders are for, when "Give an order…" named them).
        if (t.key === 'go_home') {
          const can = this.goHomeIds();
          if (!can.length || (forWho && !can.includes(forWho.cid))) continue;
        }
        // Fetch my order only while a servant of the talk may go and an order stands open (Q1).
        if (t.key === 'fetch_order') {
          const can = this.fetchServantIds();
          if (!can.length || (forWho && !can.includes(forWho.cid))) continue;
        }
        r.appendChild(this.tile(t.icon, t.label, () => {
          // The order list open: the same tile folds it again.
          if (t.key === 'fetch_order' && this.orderPick) {
            this.orderPick = null;
            this.renderDrawer();
            return;
          }
          this.runCommand(t);
        }, {
          hint: t.tip,
          on: t.key === 'fetch_order' && !!this.orderPick,
        }));
      }
      if (this.orderPick) this.renderOrderPick(caption, row);
      // YOUR PAGE (bugs/inbox 20261209-155656): show only when the page is in the
      // conversation or in the room AND not targeting a specific other non-page NPC.
      const knownPageId = this.pageCid ?? this.pageKnownId;
      const pageInTalk = !!knownPageId && this.memberList.some((m) => m.cid === knownPageId);
      const pagePresent = !!this.pageCid || pageInTalk;
      const showPageRow = pagePresent && (!forWho || forWho.cid === knownPageId);
      if (showPageRow) {
        caption(this.pageWord === 'handmaid' ? 'Your handmaid' : 'Your page');
        const pr = row();
        // 'away' (user 11-08): sent off with a "leave us" — Attend me calls him
        // back, as the HUD's Call button does.
        const posted = this.pageState === 'waiting' || this.pageState === 'dismissed'
          || this.pageState === 'away';
        for (const t of COMMAND_TILES.filter((c) => c.page)) {
          // Carrying word / arranging / calling / dismissing work away from heel;
          // posts and Help me dress require the page to be present and attending.
          const needsHere = t.key === 'help_dress' || t.key === 'wait_here' || t.key === 'wait_without';
          const shut = (!pagePresent && needsHere) || (pagePresent && (t.key === 'attend' ? !posted
            : t.key !== 'word' && t.key !== 'arrange' && t.key !== 'help_dress' && posted));
          pr.appendChild(this.tile(t.icon, t.label, () => this.runCommand(t), {
            disabled: shut,
            hint: shut ? (!pagePresent ? 'Your page is not at hand'
              : t.key === 'attend' ? 'Your page already attends you'
                : 'Your page is posted or on leave — bid them attend you first') : t.tip,
          }));
        }
      }
    } else if (page) {
      // THE MATTERS (action surfaces): the drama verbs the server opened this
      // turn, each a chip — it arms the matter, and the next Send speaks it.
      // (crime-flow G: on the docked page now. Appointing or dismissing the justice is an
      // order on the PERSON - the dossier's Orders and the wheel's, which arm this same chip in
      // a talk - so it is not drawn twice here.)
      const verbs = this.dramaVerbs.filter((v) => v.group !== 'statecraft'
        && v.verb !== 'appoint_justice' && v.verb !== 'dismiss_justice');
      const statecraft = this.dramaVerbs.filter((v) => v.group === 'statecraft');
      // ASK ABOUT… (The Word W4c): what do they know of someone? Any soul
      // the lord can name, here or not (the Fetch roster); the reply is the
      // NPC's to give or keep back, and it may tell him a deed of that soul.
      if (this.inParley) {
        caption('In the talk');
        const ar = row('dlg-askabout-row');
        ar.appendChild(this.tile('voice', 'Ask about…', () => this.askAbout(), {
          hint: 'Ask what they know of someone',
        }));
        // ASK ABOUT A MATTER… (cases C5b): an open matter he knows of, as he
        // asks after a person. Drawn only while he knows of one.
        if (this.knownCases.length || this.askDeeds.length) {
          ar.appendChild(this.tile('voice', 'Ask about a matter…', () => this.askMatter(), {
            hint: 'Ask what they know of a matter you know of',
          }));
        }
        // WHAT IS BEING SAID? (Living Towns WP-P5 T2): the talk of the place,
        // no subject. What they tell is what they truly know, or nothing.
        ar.appendChild(this.tile('voice', 'What is being said?', () =>
          this.armToken({ verb: 'ask_news', label: 'What is being said?' }), {
          hint: 'Ask for the talk of the place',
        }));
        // SPREAD WORD… (The Word W6; cases C5g-2a): one of his matters - a
        // claim of his own, a deed he knows - or a new tale, told to everyone
        // in earshot. True or not is his secret to keep.
        ar.appendChild(this.tile('voice', 'Spread word…', () => this.spreadWord(), {
          hint: 'Tell one of your matters, or a new tale - everyone in earshot will hear it, unless you whisper',
        }));
        // A GO-BETWEEN (C5g-2a): pay the one addressed to spread it for him;
        // those who hear it have it from them.
        ar.appendChild(this.tile('bribe', 'Ask them to spread it…', () => this.spreadForMe(), {
          on: !!this.goBetween,
          hint: 'Pay the one you speak to to spread a tale of yours - those who hear it will have it from them',
        }));
        // HIS CLAIMS (C5g-2a): the page of them, beside the talk - whom he has
        // told, bringing one before the council or the court, a new matter.
        ar.appendChild(this.tile('scroll', 'Your claims…', () => this.openMattersWindow(true), {
          hint: 'Your own claims: whom you have told, a new matter, or bringing one before the council or the court',
        }));
        // ASK THE WAY (Q2): in a strange town, the kinds of place he has not yet found. Only the
        // kind is asked ("an inn"): he cannot name what he has never seen. Drawn only while one
        // is left to find; the soul answers in their own words, or does not know.
        const kinds = this.askWayKinds();
        if (!kinds.length) this.askWayOpen = false;
        if (kinds.length) {
          ar.appendChild(this.tile('go-to', 'Ask the way…', () => {
            this.askWayOpen = !this.askWayOpen;
            this.drawerAsk = null;
            this.pendingPersonPick = null;
            this.renderDrawer();
          }, { on: this.askWayOpen, hint: 'Ask the way to a kind of place you have not yet found here' }));
        }
        if (this.askWayOpen && kinds.length) {
          caption('Ask the way to…');
          const bar = row('dlg-stakes');
          bar.setAttribute('role', 'group');
          for (const k of kinds) {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'dlg-stake';
            b.textContent = kindWithArticle(k, true);
            b.addEventListener('click', () => this.armAskWay(k));
            bar.appendChild(b);
          }
        }
        if (this.goBetween) this.renderGoBetween(caption, row);
        // SHOW ME YOUR WARES (user 11-11): the keeper of the shop he stands in, in this talk,
        // lays out the counter. A door to the panel, never a typed line; the talk stays open.
        const sh = this.shopHere;
        if (sh?.barber && sh.keeperId && this.barberHandler && this.hasMember(sh.keeperId)) {
          // THE BARBER (bugs 20261120-220110): the cut, done in the talk; the window says the fee.
          ar.appendChild(this.tile('haggle', 'Have my hair cut', () => {
            this.toggleTab(null);
            this.barberHandler?.();
          }, sh.shut ? { disabled: true, hint: sh.shut } : { hint: 'Have the barber cut it shorter' }));
        } else if (!sh?.barber && sh?.keeperId && this.shopHandler && this.hasMember(sh.keeperId)) {
          ar.appendChild(this.tile('haggle', 'Show me your wares', () => {
            this.toggleTab(null);
            this.shopHandler?.();
          }, sh.shut
            ? { disabled: true, hint: sh.shut }
            : { hint: 'See what the counter holds' }));
        }
      }
      // THE DOCKET'S MATTERS OF THIS TALK (bug inbox 10-21 eve) are no longer
      // a "Matters" button here (cases C5e-1, user 11-22: "do away with the
      // small matters block"): the book itself, wearing their count, opens
      // their window beside the parley (the tab's click, in the constructor).
      // So do "Deeds you know" (11-23: "Window always, deeds in it"), and the
      // window, not this drawer, says when nothing stands (its one calm line).
      // C5: his own scheme, put to a soul here (beside the deed chips)
      this.renderPlotAsks(caption, row);
      // C7: the secrets he holds on souls here, and a demand put to him
      this.renderLeverage(caption, row);
      this.renderOwed(caption, row);
      this.renderLoans(caption, row);
      // ORDERS ON THE PERSON (crime-flow G, PLAN D6): Call the guards, Keys and the Offers
      // forms left this group (the user 12-01: "they shouldn't be here"); they are the
      // dossier's Orders and the wheel's, and in this talk they still arm its chips. One door.
      if (this.inParley && this.memberList.length && this.callbacks) {
        const or = row('dlg-matters');
        or.appendChild(this.tile('sceptre', 'Their orders…', () => this.withMember('Whose orders?',
          (cid) => this.callbacks?.onInspect(cid)), {
          hint: 'Arrest, give or ask back a key, the justice, offers: on their dossier',
        }));
      }
      if (verbs.length && this.dramaNpc) {
        caption(`Put to ${railName(this.dramaNpc.name)}`);
        const r = row('dlg-matters');
        const npc = this.dramaNpc;
        for (const v of verbs) {
          const on = this.armedIntent?.verb === v.verb && this.armedIntent.event_id === v.event_id;
          r.appendChild(this.tile('scroll', v.label, () => this.armIntent({
            verb: v.verb, label: v.label, event_id: v.event_id, npc_id: npc.id,
          }), {
            on,
            cls: v.warn ? 'dlg-tile-ends' : undefined,
            hint: v.warn ?? undefined,
          }));
        }
      }
      if (statecraft.length && this.dramaNpc) this.renderStatecraft(statecraft, this.dramaNpc, row, caption);
    }

    if (this.undressAsk) {
      // UNDRESS IN COMPANY: asked in the drawer, before the chip is armed.
      const box = document.createElement('div');
      box.className = 'dlg-undress-confirm';
      box.setAttribute('role', 'group');
      const q = document.createElement('span');
      q.className = 'dlg-undress-q';
      q.textContent = this.undressAsk;
      const no = document.createElement('button');
      no.type = 'button';
      no.className = 'dlg-offer-decline';
      no.textContent = 'Not here';
      no.addEventListener('click', () => {
        this.undressAsk = null;
        this.renderDrawer();
      });
      const yes = document.createElement('button');
      yes.type = 'button';
      yes.className = 'dlg-offer-accept';
      yes.textContent = 'Undress';
      yes.addEventListener('click', () => {
        this.undressAsk = null;
        this.armToken({ verb: 'undress', label: 'Undress' });
      });
      const btns = document.createElement('span');
      btns.className = 'dlg-undress-btns';
      btns.append(no, yes);
      box.append(q, btns);
      host.appendChild(box);
    }
    if (this.drawerNote) {
      const n = document.createElement('div');
      n.className = 'dlg-drawer-note';
      n.textContent = this.drawerNote;
      host.appendChild(n);
    }
    const ask = this.drawerAsk;
    if (ask) {
      caption(ask.prompt);
      const multiGroup = new Set(ask.options.map((o) => o.group).filter(Boolean)).size > 1;
      const showBar = ask.options.length >= 10 || (!!ask.people && ask.options.length >= 8);
      const listHost = document.createElement('div');
      listHost.className = 'dlg-ask-list';
      const paintOpts = (): void => {
        listHost.replaceChildren();
        const filtered = this.askQuery.trim()
          ? ask.options.filter((o) => queryMatches(`${o.label} ${o.group ?? ''}`.toLowerCase(), this.askQuery))
          : ask.options;
        if (!filtered.length) {
          const empty = document.createElement('div');
          empty.className = 'dlg-drawer-note';
          empty.textContent = 'No match.';
          listHost.appendChild(empty);
          return;
        }
        const shown = this.askSort === 'az' && multiGroup ? sortByLabel(filtered, (o) => o.label) : filtered;
        let r = document.createElement('div');
        r.className = 'dlg-drawer-row dlg-drawer-ask';
        listHost.appendChild(r);
        let group: string | undefined;
        for (const o of shown) {
          if (this.askSort === 'group' && o.group && o.group !== group) {
            group = o.group;
            const g = document.createElement('div');
            g.className = 'dlg-drawer-sub';
            g.textContent = o.group;
            if (r.childElementCount) {
              listHost.appendChild(g);
              r = document.createElement('div');
              r.className = 'dlg-drawer-row dlg-drawer-ask';
              listHost.appendChild(r);
            } else listHost.insertBefore(g, r);
          }
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'dlg-pill';
          b.textContent = o.label;
          if (o.title) b.title = o.title;
          b.addEventListener('click', () => {
            this.drawerAsk = null;
            this.pendingPersonPick = null;
            this.endStationPick();
            ask.pick(o.value, o.label);
          });
          if (ask.hover) {
            const on = (): void => ask.hover?.(o.value);
            const off = (): void => ask.hover?.(null);
            b.addEventListener('mouseenter', on);
            b.addEventListener('focus', on);
            b.addEventListener('mouseleave', off);
            b.addEventListener('blur', off);
          }
          r.appendChild(b);
        }
      };
      if (showBar) {
        const wrap = document.createElement('div');
        wrap.innerHTML = toolbarHtml({
          cls: 'dlg-ask-bar',
          search: { value: this.askQuery, placeholder: 'Find…', aria: 'Filter choices' },
          sorts: multiGroup ? {
            act: 'ask-sort', attr: 'sort', on: this.askSort,
            items: [{ key: 'group', label: 'By group' }, { key: 'az', label: 'A–Z' }],
          } : undefined,
        });
        const bar = wrap.firstElementChild as HTMLElement;
        const find = bar.querySelector<HTMLInputElement>('input')!;
        find.addEventListener('input', () => { this.askQuery = find.value; paintOpts(); });
        find.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
        bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((b) => b.addEventListener('click', () => {
          this.askSort = b.dataset.sort === 'az' ? 'az' : 'group';
          bar.querySelectorAll<HTMLButtonElement>('[data-sort]').forEach((x) => {
            const on = x.dataset.sort === this.askSort;
            x.classList.toggle('on', on);
            x.setAttribute('aria-pressed', String(on));
          });
          paintOpts();
        }));
        host.appendChild(bar);
      }
      host.appendChild(listHost);
      paintOpts();
    }
    const txt = this.drawerText;
    if (txt) {
      caption(txt.prompt);
      const r = row('dlg-drawer-text');
      const n = document.createElement('input');
      n.type = 'text';
      n.maxLength = 300;
      n.className = 'dlg-drawer-pen';
      n.placeholder = txt.placeholder;
      const go = document.createElement('button');
      go.type = 'button';
      go.className = 'dlg-pill dlg-drawer-pen-go';
      go.textContent = 'Arm it';
      const submit = (): void => {
        const v = n.value.trim();
        if (!v && !txt.optional) {
          n.focus();
          return;
        }
        this.drawerText = null;
        txt.submit(v);
      };
      go.addEventListener('click', submit);
      // Escape passes to the drawer, which folds; Enter arms; every other key
      // stays in this little pen (the pause menu and the tiers never hear it).
      n.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') return;
        e.stopPropagation();
        if (e.key === 'Enter') {
          e.preventDefault();
          submit();
        }
      });
      r.append(n, go);
      window.setTimeout(() => n.focus(), 0);
    }
  }

  /**
   * THE STATECRAFT GROUP (Realm Statecraft 3.4): face to face with one who
   * can bind his house — the ruler, his resident envoy, a visiting embassy —
   * Propose a match and Offer alliance open the Rulers window's form for that
   * house with the proposal put to them at once; the verdict comes back into
   * this log as narration (sovereign:talk-narration). His house's offers
   * awaiting the lord (or a call to arms, to the marshal) are answered here
   * as the summons is. These chips never ARM a line: nothing is spoken for
   * the lord, and nothing here writes the other soul's words.
   */
  private renderStatecraft(
    chips: TurnVerb[],
    npc: { id: string; name: string },
    row: (cls?: string) => HTMLElement,
    caption: (text: string) => void,
  ): void {
    caption('Statecraft');
    const forms = chips.filter((c) => c.form === 'match' || c.form === 'alliance');
    if (forms.length) {
      const r = row('dlg-matters dlg-statecraft');
      for (const c of forms) {
        r.appendChild(this.tile(c.form === 'match' ? 'house' : 'hand', `${c.label}…`, () => {
          window.dispatchEvent(new CustomEvent('sovereign:statecraft-form', {
            detail: { form: c.form, house: c.house, name: railName(npc.name) },
          }));
        }, { hint: c.form === 'match' ? 'Draw up the match and put it to them here' : 'Offer a pact of your two houses, here and now' }));
      }
    }
    // Answers awaiting the lord: grouped by instrument, its terms read first.
    const byInst = new Map<string, TurnVerb[]>();
    for (const c of chips) {
      if (c.form !== 'answer' || !c.inst_id) continue;
      const g = byInst.get(c.inst_id) ?? [];
      g.push(c);
      byInst.set(c.inst_id, g);
    }
    for (const [inst, answers] of byInst) {
      const line = answers[0]?.line ?? '';
      if (line) {
        const n = document.createElement('div');
        n.className = 'dlg-drawer-note dlg-sc-terms';
        n.textContent = line;
        this.drawHost().appendChild(n);
      }
      const r = row('dlg-matters dlg-statecraft');
      for (const a of answers) {
        const needsArm = a.choice === 'yield_crown' || (a.kind === 'price_demand' && a.choice === 'accept');
        const b = this.tile('quill', a.label, () => {
          if (needsArm && !this.armStatecraftChip(b, a.label)) return;
          void this.answerStatecraft(inst, a.choice ?? '');
        }, { disabled: this.scBusy });
        r.appendChild(b);
      }
    }
  }

  private scBusy = false;

  /** Two-step arming for irreversible parley statecraft answers (preserves the tile icon). */
  private armStatecraftChip(el: HTMLButtonElement, origLabel: string): boolean {
    if (el.dataset.armed === '1') return true;
    const lbl = el.querySelector<HTMLElement>('.fo-lbl');
    el.dataset.armed = '1';
    el.classList.add('armed');
    if (lbl) lbl.textContent = 'Again to seal it';
    window.setTimeout(() => {
      if (!el.isConnected) return;
      el.dataset.armed = '';
      el.classList.remove('armed');
      if (lbl) lbl.textContent = origLabel;
    }, 6000);
    return false;
  }

  /** Answer an instrument from the talk: the server's lines are narration. */
  private async answerStatecraft(instId: string, choice: string): Promise<void> {
    if (!this.api || !instId || !choice || this.scBusy) return;
    this.scBusy = true;
    this.renderDrawer();
    let lines: string[] = [];
    try {
      const r = await this.api.statecraftAct({ action: 'answer', inst_id: instId, choice });
      lines = r.ok ? r.lines ?? [] : [`(${r.reason || r.error || 'It could not be answered.'})`];
      if (r.ok) {
        this.dramaVerbs = this.dramaVerbs.filter((v) => v.inst_id !== instId);
        window.dispatchEvent(new CustomEvent('sovereign:moved'));
        if (r.game_over) {
          window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: r.game_over }));
        } else if (r.succession) {
          window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: r.succession }));
        }
      }
    } catch {
      lines = ['(The answer could not be carried just now.)'];
    } finally {
      this.scBusy = false;
    }
    for (const l of lines) this.addNarration(l);
    if (this.asksUp()) this.renderDrawer();
  }

  /** Whom the line is for: the addressed soul ('' for "everyone"); the case file's talk
   *  (syncCaseTalk). (crime-flow G: the offers to them are the dossier's Orders now.) */
  private offersTarget(): string {
    if (this.state === 'closed' || this.mode !== 'parley') return '';
    const to = this.resolveAddressee().cid;
    if (to && to !== 'all') return to;
    return '';
  }

  /** Ask a question in the drawer; a person-ask also takes a card click. */
  private ask(prompt: string, options: { value: string; label: string; group?: string; title?: string }[],
              pick: (value: string, label: string) => void, people = false,
              hover?: (value: string | null) => void, preserveOrder = false): void {
    this.drawerNote = null;
    this.drawerText = null;
    this.askQuery = '';
    this.askSort = 'group';
    this.endStationPick();
    let ordered = options;
    if (!preserveOrder && options.length > 1) {
      const byGroup = new Map<string, typeof options>();
      for (const o of options) {
        const k = o.group ?? '';
        const list = byGroup.get(k);
        if (list) list.push(o);
        else byGroup.set(k, [o]);
      }
      ordered = [...byGroup.values()].flatMap((g) => sortByLabel(g, (o) => o.label));
    }
    this.drawerAsk = { prompt, options: ordered, pick, people, hover };
    this.pendingPersonPick = people
      ? (cid: string): boolean => {
          const o = options.find((x) => x.value === cid);
          if (!o) return false;
          this.drawerAsk = null;
          this.pendingPersonPick = null;
          pick(o.value, o.label);
          return true;
        }
      : null;
    this.renderDrawer();
    // A question asked at the foot of a full drawer (the Asks tab under its
    // deeds) brings itself into view: its choices were below the fold (W6 bench).
    const page = this.activeTab ? null : this.asksHost();
    const cap = [...(page ?? this.drawer).querySelectorAll<HTMLElement>('.dlg-drawer-caption')]
      .find((c) => c.textContent === prompt);
    // on the page (crime-flow G) the question is brought into the page's own scroll
    if (page && cap) cap.scrollIntoView({ block: 'nearest' });
    else if (cap) {
      const off = cap.getBoundingClientRect().top - this.drawer.getBoundingClientRect().top;
      if (off > this.drawer.clientHeight / 2) this.drawer.scrollTop += off - 8;
    }
  }

  private note(text: string): void {
    this.drawerAsk = null;
    this.drawerText = null;
    this.pendingPersonPick = null;
    this.endStationPick();
    this.drawerNote = text;
    this.renderDrawer();
  }

  /** Close a pick-in-the-room the tier holds for a "Where?" ask (any fold,
   *  answer or new question ends it), and put out the hover light. */
  private endStationPick(): void {
    if (!this.stationPickLive) return;
    this.stationPickLive = false;
    this.stationPickSeq++;
    this.folio.cancelPickStation?.();
    this.folio.highlightStation?.(null);
  }

  /** Everyone at hand: the talk's members, then those within earshot. */
  private presentPeople(): { cid: string; name: string }[] {
    const seen = new Set<string>();
    const out: { cid: string; name: string }[] = [];
    for (const m of [...this.memberList, ...this.rail.presentOthers()]) {
      if (seen.has(m.cid)) continue;
      seen.add(m.cid);
      out.push({ cid: m.cid, name: railName(this.rail.nameFor(m)) });
    }
    return out;
  }

  /** The member a deed is aimed at without asking: the To chip's soul, or
   *  the only one in the talk. Null when that is everyone, or no one. */
  private deedTarget(): { cid: string; name: string } | null {
    if (this.memberList.length === 1) {
      const m = this.memberList[0];
      return { cid: m.cid, name: railName(this.rail.nameFor(m)) };
    }
    const r = this.resolveAddressee();
    if (!r.cid || r.cid === 'all') return null;
    return { cid: r.cid, name: this.shortName(r.cid) };
  }

  /** Aim a deed at a member: the To chip's soul, else ask. */
  private withMember(prompt: string, then: (cid: string, name: string) => void): void {
    const t = this.deedTarget();
    if (t) {
      then(t.cid, t.name);
      return;
    }
    const opts = this.memberList.map((m) => ({ value: m.cid, label: railName(this.rail.nameFor(m)) }));
    if (!opts.length) {
      this.note('There is no one in the talk.');
      return;
    }
    this.ask(prompt, opts, then, true);
  }

  /** What the tile predicates read (vampires R8). */
  private tileCtx(targetCid?: string | null): TileCtx {
    const who = targetCid ?? this.offerFor ?? this.deedTarget()?.cid ?? null;
    return {
      playerVampire: this.vampFromRoom || this.vampFromThirst,
      knownVampire: who
        ? this.knownVampireIds.has(who)
        : this.memberList.some((m) => this.knownVampireIds.has(m.cid)),
      inVenue: this.venueMenu !== null,
      hasDrinkSource: this.hasDrinkSource(),
      lover: this.offerLover(targetCid),
      minor: targetCid ? this.minorIds.has(targetCid) : this.offerMinor(),
    };
  }

  /** Is the target of the offer the lord's lover?
   *  If aimed at someone specific (offerFor, deedTarget), asks if they are a lover.
   *  With no one picked in a table talk, true if any member is a lover (the pick asks whom). */
  private offerLover(targetCid?: string | null): boolean {
    const t = targetCid ?? this.offerFor ?? this.deedTarget()?.cid ?? null;
    if (t) return this.loverIds.has(t);
    return this.memberList.length > 0
      && this.memberList.some((m) => this.loverIds.has(m.cid));
  }

  /** THE MINOR FENCE: is a minor party to the offer the drawer is for? The
   *  soul the drawer is aimed at (the wheel's named one, the To chip, the one
   *  in the talk); with no one picked, only when EVERY member of the talk is
   *  flagged — a mixed table keeps the full set and the pick asks whom (the
   *  server refuses a romantic offer at a child either way). */
  private offerMinor(): boolean {
    const t = this.offerFor ?? this.deedTarget()?.cid ?? null;
    if (t) return this.minorIds.has(t);
    return this.memberList.length > 0
      && this.memberList.every((m) => this.minorIds.has(m.cid));
  }

  private pickOffer(what: string, preset: DeedPreset = {}): void {
    const tile = (what === LIE_TOGETHER_TILE.key ? { ...LIE_TOGETHER_TILE, rose: true } : undefined)
      ?? OFFER_TILES.flatMap((g) => g.tiles.map((t) => ({ ...t, rose: g.rose })))
        .find((t) => t.key === what);
    if (!tile) return;
    // bf1107 same_sex_intercourse_and_repeat_intimate_leaks (user 11-07): a
    // suggestion ("lie with" typed -> Intercourse?) reaches here without the
    // drawer's tile, so the same gates hold: no Intercourse the server has
    // not opened, no second Be intimate inside an intimate hold. The drawer
    // is open by then and its greyed tile says why.
    if (what === LIE_TOGETHER_TILE.key && !lieTogetherOpen(this.selfState?.pair)) return;
    if (what === 'be_intimate' && isIntimate(this.selfState?.pair?.nature)) return;
    if (what === 'invite') {
      this.pickInvite();
      return;
    }
    const arm = (cid: string, name: string): void => {
      const minor = this.minorIds.has(cid);
      if (what === 'give') {
        // A GIFT IS OFFERED (2026-10-25): the coin moves only if they take it.
        const n = Math.max(1, this.giftAmount);
        this.armToken({ verb: 'give', target_cid: cid, amount: n, label: `Give ${n}d › ${name}` });
        return;
      }
      if (what === 'give_item') {
        this.pickGiftItem(cid, name);
        return;
      }
      if (what === 'arm_wrestle' || what === 'arm_wrestle_pride') {
        // A CONTEST IS OFFERED (2026-11-02): she takes it up, or not, in
        // her own words; the bout is only rolled if she does.
        const n = what === 'arm_wrestle' ? Math.max(1, this.stakeAmount) : 0;
        this.armToken({
          verb: 'arm_wrestle', target_cid: cid, amount: n,
          label: n > 0 ? `Arm-wrestle for ${n}d › ${name}` : `Arm-wrestle for pride › ${name}`,
        });
        return;
      }
      if (minor && ROMANTIC_OFFERS.has(what)) {
        // The drawer never draws these for a child; a pick that asked whom
        // can still land on one. Never armed (the server would refuse it).
        // Stroke and caress are among them (a lover's hand).
        this.note('That is not for a child.');
        return;
      }
      if (TENDER_HANDS.has(what)) {
        // The unilateral tender hands (touch, peck, stroke, caress): the
        // existing touch lane, no handshake. Armed as their OWN verb - the
        // verb armed is the verb the server's tender-touch branch receives.
        this.armToken({
          verb: what, target_cid: cid, label: `${tile.label} › ${name}`,
          rose: what === 'peck' ? true : tile.rose,
        });
        return;
      }
      if (what === 'break_up') {
        this.armToken({
          verb: 'break_up', target_cid: cid, label: `${tile.label} › ${name}`,
          rose: tile.rose,
          hint: tile.hint,
        });
        return;
      }
      if (what === 'offer_drink') {
        this.armToken({ verb: 'keep_drink', do: 'offer_drink', target_cid: cid, label: `Offer drink › ${name}` });
        return;
      }
      this.armToken({
        verb: 'offer', what, target_cid: cid,
        // Hold hands is friendly, not rose, when a minor is party.
        label: `${tile.label} › ${name}`, rose: tile.rose && !minor,
      });
    };
    // The send-time confirm already knows whom (a member it named, or the
    // one in the talk): no question.
    if (preset.cid && preset.name) {
      arm(preset.cid, preset.name);
      return;
    }
    // The wheel's "Offer…" named them (openOffer): no question either.
    const forWho = this.offerFor
      ? this.presentPeople().find((p) => p.cid === this.offerFor) : undefined;
    if (forWho) {
      if (what === 'offer_neck' && !this.knownVampireIds.has(forWho.cid)) {
        this.note('You have no reason to think they drink blood.');
        return;
      }
      arm(forWho.cid, forWho.name);
      return;
    }
    if (what === 'offer_neck') {
      const vamps = this.memberList.filter((m) => this.knownVampireIds.has(m.cid));
      if (!vamps.length) {
        this.note('No one here is known to drink blood.');
        return;
      }
      if (vamps.length === 1) {
        arm(vamps[0].cid, railName(this.rail.nameFor(vamps[0])));
        return;
      }
      this.ask('Offer your throat to whom?',
        vamps.map((m) => ({ value: m.cid, label: railName(this.rail.nameFor(m)) })), arm, true);
      return;
    }
    this.withMember('Offer to whom?', arm);
  }

  /** Give a thing: which carried thing (the satchel the Plant chooser reads, and the BOUGHT
   *  clothes he carries or wears - one on his back comes off it), then armed. The server refuses
   *  the household's own clothes and the light kit out loud. A garment shows its short line; the
   *  whole of it on hover. */
  private pickGiftItem(cid: string, name: string): void {
    const api = this.api;
    if (!api) {
      this.note('Your satchel cannot be reached here.');
      return;
    }
    const looking = 'You feel through what you carry…';
    this.note(looking);
    void api.inventory('player', { garments: true }).then((inv) => {
      if (this.activeTab !== 'offer' || this.drawerNote !== looking) return;
      const things = inv.items.filter((it) => !it.garment);
      const clothes = inv.items.filter((it) => it.garment);
      const carry = [...things, ...clothes];
      if (!carry.length) {
        this.note('You carry nothing to give.');
        return;
      }
      const short = new Map(carry.map((it) => [it.id, it.name]));
      this.ask('What will you hold out?', carry.map((it) => (it.garment ? {
        value: it.id,
        label: it.worn ? `${it.name} (worn)` : it.name,
        group: 'Clothes',
        title: it.worn ? `${it.phrase ?? it.name} - on your back now` : (it.phrase ?? it.name),
      } : { value: it.id, label: it.name })),
        (id, itemName) => this.armToken({
          verb: 'give_item', target_cid: cid, item_id: id,
          label: `Give ${(short.get(id) ?? itemName).toLowerCase()} › ${name}`,
        }));
    }).catch(() => {
      if (this.activeTab === 'offer' && this.drawerNote === looking) this.note('Your satchel defeats you.');
    });
  }

  /** Invite to join us: whom, of those standing here outside the talk (the chip menu's list). */
  private pickInvite(): void {
    const api = this.api;
    const choose = (m: ChipMenu): void => {
      const list = m.invitable ?? [];
      if (!list.length) {
        this.note('There is no one else here to call over.');
        return;
      }
      this.ask('Who will you call over?', list.map((p) => ({ value: p.cid, label: p.name })),
        (cid, name) => this.armToken({ verb: 'invite', target_cid: cid, label: `Invite ${name} to join you` }), true);
    };
    if (this.chipMenu) {
      choose(this.chipMenu);
      return;
    }
    if (!api) return;
    void api.parleyChipMenu().then((m) => {
      this.chipMenu = m;
      if (this.activeTab === 'offer') choose(m);
    }).catch(() => this.note('You look about you, and cannot tell who is free.'));
  }

  /** LOANS IN PERSON (Living Towns): a Market Warden or a moneylender in the talk may be ASKED for a
   *  loan. One tile per sum the server offers (whole pounds, at most three), each naming the monthly
   *  rate his regard of the lord sets; picking one arms the `loan` token - nothing is lent until he
   *  answers in his own words. A lender who will not now (a loan of that kind still owed, a purse too
   *  thin) shows a greyed tile whose hint says why. */
  private renderLoans(caption: (text: string) => void, row: (cls?: string) => HTMLElement): boolean {
    const lenders = this.chipMenu?.loan_from ?? {};
    const people = this.presentPeople();
    let any = false;
    for (const [cid, l] of Object.entries(lenders)) {
      const name = people.find((p) => p.cid === cid)?.name ?? l.name;
      any = true;
      caption(`Ask ${railName(name)} for a loan`);
      const r = row('dlg-matters');
      if (!l.ok || !l.sums.length) {
        r.appendChild(this.tile('purse', 'Ask for a loan', () => undefined,
          { disabled: true, hint: l.why || 'They will not lend now.' }));
        continue;
      }
      for (const s of l.sums) {
        r.appendChild(this.tile('purse', `${fmtLSD(s)} · ${l.rate_pct}% a month`, () => this.armToken({
          verb: 'loan', target_cid: cid, amount: s, label: `Ask ${name} for ${fmtLSD(s)}`,
        }), { hint: l.kind === 'moneylender'
          ? 'He lends at usury, and the church calls it a sin. The rate follows what he thinks of you.'
          : 'The Warden lends from his own purse. The rate follows what he thinks of you.' }));
      }
    }
    return any;
  }

  /** ASK THE WAY (Q2): the kind is picked; now whom (the To chip's soul, the one in the talk, or
   *  asked). Arms `{verb: ask_way, target_cid, kind}` over the pen like a loan asked: nothing is
   *  learned until the soul's own reply - a stranger to the town will not know it. */
  private armAskWay(kind: string): void {
    const what = kindWithArticle(kind, false);
    this.withMember(`Ask whom the way to ${what}?`, (cid, name) => {
      // Found meanwhile (another soul told him, or he read its sign): the kind left the list.
      if (!this.askWayKinds().some((k) => k.toLowerCase() === kind.toLowerCase())) {
        this.note(`You know your way to ${what} here now.`);
        return;
      }
      this.armToken({
        verb: 'ask_way', target_cid: cid, kind,
        label: `Ask the way › ${what} · ${name}`,
        hint: `${name} answers in their own words, if they know the town`,
      });
    });
  }

  /** FETCH MY ORDER (Q1): the lord's open orders for the servant picked, grouped by shop and town,
   *  each with what is owed and when it is ready. One already being fetched is shown so and cannot
   *  be picked. Drawn from the live chip menu: it follows an order that comes ready, lapses or is
   *  taken up while the list is open. */
  private renderOrderPick(caption: (text: string) => void, row: (cls?: string) => HTMLElement): void {
    const pick = this.orderPick;
    if (!pick) return;
    // The servant left the talk, or may no longer be sent: the question is gone with him.
    if (!this.fetchServantIds().includes(pick.cid)) {
      this.orderPick = null;
      const n = document.createElement('div');
      n.className = 'dlg-drawer-note';
      n.textContent = `${pick.name} cannot be sent for an order just now.`;
      this.drawer.appendChild(n);
      return;
    }
    const orders = [...(this.chipMenu?.fetch_order?.orders ?? [])].sort((a, b) => {
      const wa = [a.shop, a.settlement].filter(Boolean).join(', ');
      const wb = [b.shop, b.settlement].filter(Boolean).join(', ');
      return wa.localeCompare(wb, undefined, { sensitivity: 'base' })
        || (a.what || '').localeCompare(b.what || '', undefined, { sensitivity: 'base' });
    });
    caption(`What is ${pick.name} to fetch?`);
    let r = row('dlg-drawer-ask');
    let group = '';
    for (const o of orders) {
      const where = [o.shop, o.settlement].filter(Boolean).join(', ');
      if (where && where !== group) {
        group = where;
        const g = document.createElement('div');
        g.className = 'dlg-drawer-sub';
        g.textContent = where;
        if (r.childElementCount) {
          this.drawer.appendChild(g);
          r = row('dlg-drawer-ask');
        } else {
          this.drawer.insertBefore(g, r);
        }
      }
      const what = capitalise(o.what || 'your order');
      const short = what.length > 44 ? `${what.slice(0, 43).trimEnd()}…` : what;
      const when = o.being_fetched ? 'being fetched'
        : o.ready ? 'ready' : (dateText(o.due_day) ? `ready ${dateText(o.due_day)}` : 'not yet ready');
      const owed = o.owed > 0 ? `${fmtLSD(o.owed)} owed` : 'paid';
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dlg-pill';
      b.textContent = `${short} · ${owed} · ${when}`;
      b.title = o.being_fetched
        ? `${what}: someone is already on the road for it`
        : `${what}${where ? ` — ${where}` : ''}. ${o.owed > 0 ? `${pick.name} carries the ${fmtLSD(o.owed)} owed and pays it` : 'Nothing more is owed'}${o.ready ? '' : '; if it is not ready, they wait in the town until it is'}.`;
      if (o.being_fetched) {
        b.disabled = true;
      } else {
        b.addEventListener('click', () => {
          this.orderPick = null;
          this.armToken({
            verb: 'command', do: 'fetch_order', target_cid: pick.cid, order_id: o.order_id,
            label: `Fetch my order › ${pick.name} · ${short.toLowerCase()}`,
          });
        });
      }
      r.appendChild(b);
    }
    if (!orders.length) {
      const n = document.createElement('div');
      n.className = 'dlg-drawer-note';
      n.textContent = 'No order of yours stands open at any shop.';
      this.drawer.appendChild(n);
    }
  }

  /** Matters' "What you owe": each debt to a soul in the talk, a sum, and a Pay chip that arms
   *  the repay token (a creditor does not refuse payment: it settles at once). */
  private renderOwed(caption: (text: string) => void, row: (cls?: string) => HTMLElement): boolean {
    const owed = this.chipMenu?.debts_to ?? {};
    const people = this.presentPeople();
    let any = false;
    for (const [cid, debts] of Object.entries(owed)) {
      if (!debts.length) continue;
      const who = people.find((p) => p.cid === cid);
      const name = who?.name ?? 'them';
      any = true;
      caption(`What you owe ${railName(name)}`);
      const r = row('dlg-matters');
      for (const d of debts) {
        const on = this.repayPick?.debt_key === d.debt_key;
        r.appendChild(this.tile('purse', `${d.label} — ${d.owed_d}d`, () => {
          this.repayPick = on ? null : { cid, name, debt_key: d.debt_key, label: d.label, owed_d: d.owed_d };
          this.repayAmount = d.owed_d;
          this.renderDrawer();
        }, { on }));
      }
      if (this.repayPick && this.repayPick.cid === cid) {
        const pick = this.repayPick;
        const pr = row('dlg-purse');
        const l = document.createElement('label');
        l.textContent = 'Pay';
        const n = document.createElement('input');
        n.type = 'number';
        n.min = '1';
        n.max = String(pick.owed_d);
        n.value = String(Math.min(this.repayAmount || pick.owed_d, pick.owed_d));
        n.className = 'dlg-purse-n';
        n.addEventListener('input', () => {
          this.repayAmount = Math.max(1, Math.min(pick.owed_d, Math.floor(Number(n.value) || 0)));
        });
        n.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
        const unit = document.createElement('span');
        unit.textContent = `pence of ${pick.owed_d}`;
        l.appendChild(n);
        const go = document.createElement('button');
        go.type = 'button';
        go.className = 'dlg-stake';
        go.textContent = 'Pay it';
        go.addEventListener('click', () => {
          const amt = Math.max(1, Math.min(pick.owed_d, this.repayAmount || pick.owed_d));
          this.armToken({
            verb: 'repay', target_cid: pick.cid, debt_key: pick.debt_key, amount: amt,
            label: `Pay ${pick.name} ${amt}d · ${pick.label.toLowerCase()}`,
          });
          this.repayPick = null;
          this.renderDrawer();
        });
        pr.append(l, unit, go);
      }
    }
    return any;
  }

  private armAttempt(stake: string, stakeLabel: string): void {
    const ctype = this.attemptCtype;
    if (!ctype) return;
    const tile = ATTEMPT_TILES.find((t) => t.key === ctype);
    this.withMember('Try it on whom?', (cid, name) => {
      // chip audit 2026-10-12: pickOffer's minor fence, for the one attempt
      // that is romantic - a mixed-age group could aim Seduce at a child.
      if (ctype === 'bite' && isDoorPartner(cid)) {
        this.note('Not through a door.');
        return;
      }
      if (ctype === 'seduction' && this.minorIds.has(cid)) {
        this.note('That is not for a child.');
        return;
      }
      if (stake === INFO_STAKE.key) {
        // THE INFO STAKE (cases C6a): what they know of WHAT, asked next; the purse is
        // read when it is picked (it stays open above the question meanwhile).
        this.pickInfoAbout(cid, 'For what they know of which matter, or of whom?', (about, words) => {
          const purse = ctype === 'bribery' ? Math.max(1, this.bribeAmount) : null;
          this.armToken({
            verb: 'attempt', ctype, stake, target_cid: cid, about,
            ...(purse !== null ? { amount: purse } : {}),
            label: `${tile?.label ?? ctype} ${name}${purse !== null ? ` · ${purse}d` : ''} › for what they know of ${this.aboutGist(words)}`,
            hint: `For what they know of ${words}`,
            warn: ctype === 'intimidation',
          });
        }, () => this.attemptCtype === ctype);
        return;
      }
      const purse = ctype === 'bribery' ? Math.max(1, this.bribeAmount) : null;
      this.armToken({
        verb: 'attempt', ctype, stake, target_cid: cid,
        ...(purse !== null ? { amount: purse } : {}),
        label: `${tile?.label ?? ctype} ${name}${purse !== null ? ` · ${purse}d` : ''} › ${stakeLabel.toLowerCase()}`,
        warn: ctype === 'intimidation' || ctype === 'bite',
      });
    });
  }

  /** WHAT THEY KNOW OF… (cases C6a): the subject of an info attempt, or of a
   *  blackmail demand that they tell - one of the open matters he knows of
   *  (GET /api/cases/known, read now, labelled as "Ask about a matter…"
   *  labels them), or a soul he can name: those of the talk, and the suspects
   *  his case files name (GET /api/cases/{id}/file). Never the target himself
   *  (the server refuses that too). A failed read still offers the talk's
   *  souls; a drawer that moved on meanwhile is not asked over. */
  private infoAboutSeq = 0;

  private pickInfoAbout(targetCid: string, prompt: string,
                        pick: (about: { kind: 'case' | 'person'; id: string }, words: string) => void,
                        still: () => boolean = () => true): void {
    const api = this.api;
    const tab = this.activeTab;
    const mine = ++this.infoAboutSeq;
    const thinking = 'You call your matters to mind…';
    const offer = (cases: KnownCase[], suspects: { cid: string; name: string }[],
                   circle: { cid: string; name: string }[] = []): void => {
      if (mine !== this.infoAboutSeq || !this.inParley) return;
      // the one asked walked out while the matters were read (C6a review): no question for him
      if (!this.hasMember(targetCid)) {
        this.drawerNote = null;
        this.renderDrawer();
        return;
      }
      if (this.activeTab !== tab || this.drawerNote !== thinking) return;
      if (!still()) {
        // Another attempt picked meanwhile (the tile row stays live): no question for the old one.
        this.drawerNote = null;
        this.renderDrawer();
        return;
      }
      const opts: { value: string; label: string; group: string }[] = [];
      const words = new Map<string, string>();
      for (const c of cases) {
        opts.push({ value: `case:${c.case_id}`, label: capitalise(c.label), group: 'Your matters' });
        words.set(`case:${c.case_id}`, c.label);
      }
      const seen = new Set<string>([targetCid]);
      const soul = (group: string, cid: string, name: string): void => {
        if (!cid || seen.has(cid) || !isNamedPerson(name)) return;
        seen.add(cid);
        opts.push({ value: `person:${cid}`, label: name, group });
        words.set(`person:${cid}`, name);
      };
      for (const m of this.memberList) soul('In the talk', m.cid, railName(this.rail.nameFor(m)));
      for (const s of suspects) soul('Named in your matters', s.cid, s.name);
      // any soul he knows by name may be asked after (C6a review: an uncharged inquiry names no one yet)
      for (const c of circle) soul('Others you know', c.cid, c.name);
      if (!opts.length) {
        this.note('Nothing comes to mind that they could tell you of.');
        return;
      }
      this.ask(prompt, opts, (v) => {
        const at = v.indexOf(':');
        pick({ kind: v.slice(0, at) === 'case' ? 'case' : 'person', id: v.slice(at + 1) }, words.get(v) ?? '');
      });
      // The keyboard follows the question when nothing else holds it (the pen keeps its own).
      const a = document.activeElement;
      const typing = a instanceof HTMLInputElement || a instanceof HTMLTextAreaElement;   // the purse box keeps it
      if (!typing && (!a || a === document.body || this.drawer.contains(a))) {
        this.drawer.querySelector<HTMLButtonElement>('.dlg-drawer-ask .dlg-pill')?.focus();
      }
    };
    this.note(thinking);
    if (!api) {
      offer([], []);
      return;
    }
    // ONE request for the matters (the known list carries each case's named souls), plus his circles
    const alive = (rows: CircleRow[] | undefined): { cid: string; name: string }[] =>
      (rows ?? []).filter((r) => r && r.id && !r.deceased && isNamedPerson(r.name, r.named))
        .map((r) => ({ cid: r.id, name: r.name }));
    void Promise.all([
      api.casesKnown(true),
      api.playerCircle('court').catch(() => null),
      api.playerCircle('known').catch(() => null),
    ])
      .then(([r, court, known]) => {
        const cases = (r?.cases ?? []).filter((c) => c && c.case_id && c.label);
        offer(cases, cases.flatMap((c) => (c.suspects ?? []).filter((s) => s && s.cid && s.known !== false)),
          [...alive(court?.rows), ...alive(known?.rows)]);
      })
      .catch(() => offer([], []));
  }

  /** A subject's words cut to a chip's length (the hint keeps them whole). */
  private aboutGist(words: string): string {
    return words.length > 40 ? `${words.slice(0, 38)}…` : words;
  }

  /** A command: its target (any soul at hand — a cast card answers too),
   *  then whatever the order still needs. */
  private runCommand(tile: (typeof COMMAND_TILES)[number], preset: DeedPreset = {}): void {
    // Another order begun: an order list still open is set aside.
    this.orderPick = null;
    if (tile.page) {
      this.runPageCommand(tile);
      return;
    }
    // Go home goes only to a soul of the talk the server named for it.
    // ...and Fetch my order only to a household servant of the talk it names (Q1).
    const goHome = tile.key === 'go_home' ? new Set(this.goHomeIds())
      : tile.key === 'fetch_order' ? new Set(this.fetchServantIds()) : null;
    const people = this.presentPeople().filter((p) => !goHome || goHome.has(p.cid));
    if (!people.length) {
      this.note(tile.key === 'fetch_order' ? 'No one here can be sent for an order.'
        : goHome ? 'No one here can be sent home.' : 'There is no one here to command.');
      return;
    }
    const finish = (cid: string, name: string): void => {
      if (tile.key === 'fetch_drink') {
        const armDrink = (want: string): void => this.armToken({ verb: 'keep_drink', do: 'fetch_drink', target_cid: cid, text: want, label: `Fetch ${want} › ${name}` });
        if (preset.drinkWant) { armDrink(preset.drinkWant); return; }
        this.ask('What drink?', [{ value: 'ale', label: 'Ale' }, { value: 'wine', label: 'Wine' }, { value: 'mead', label: 'Mead' }], armDrink);
        return;
      }
      const base = { verb: 'command', do: tile.cmd ?? tile.key, target_cid: cid };
      const short = tile.label.replace('…', '');
      if (tile.ask === 'order') {
        // The order is picked in the drawer, from the live list (renderOrderPick).
        this.drawerAsk = null;
        this.pendingPersonPick = null;
        this.orderPick = { cid, name };
        this.renderDrawer();
      } else if (tile.ask === 'none') {
        this.armToken({ ...base, label: `${short} › ${name}` });
      } else if (tile.ask === 'text') {
        // Address me…: the form of address is asked here, in its own pen —
        // the server takes THIS text as the wish, never the spoken line.
        this.drawerText = {
          prompt: `How should ${name} address you?`,
          placeholder: 'A name, a title, a word — or "my lord" to put it back',
          optional: false,
          submit: (text) => this.armToken({
            ...base, text,
            label: `${short} › ${name} · “${text.length > 24 ? `${text.slice(0, 24)}…` : text}”`,
          }),
        };
        this.renderDrawer();
      } else if (tile.ask === 'place') {
        const places = (this.folio.places?.() ?? []);
        if (!places.length) {
          this.note('You know of nowhere here to send them.');
          return;
        }
        const armAt = (pid: string, pname: string): void => {
          this.armToken({ ...base, place_id: pid, label: `${short} › ${name} › ${pname}` });
        };
        const known = places.find((p) => p.id === preset.placeId);
        if (known) {
          armAt(known.id, known.name);
          return;
        }
        this.ask('Where?', places.map((p) => ({ value: p.id, label: p.name })), armAt);
      } else if (tile.ask === 'person') {
        const armWho = (who: string, whoName: string): void => {
          this.armToken({ ...base, who_cid: who, label: `${short} ${whoName} › ${name}` });
        };
        this.askQuarry('Fetch whom?', cid, preset.whoCid, armWho,
          'There is no one you could have fetched.', undefined, [], true);
      } else {
        const spans = [
          { value: String(UNTIL_I_CALL_MIN), label: 'Until I call' },
          { value: '30', label: 'A while' },
          { value: '60', label: 'An hour' },
        ];
        const armFor = (v: string, lab: string): void => {
          const minutes = Number(v) || 0;
          this.armToken({
            ...base, ...(minutes ? { minutes } : {}),
            label: `${short} › ${name}${minutes ? ` · ${lab.toLowerCase()}` : ''}`,
          });
        };
        const span = spans.find((o) => preset.minutes !== undefined && Number(o.value) === preset.minutes);
        if (span) {
          armFor(span.value, span.label);
          return;
        }
        this.ask('For how long?', spans, armFor);
      }
    };
    // The send-time confirm already knows whom — or "Give an order…" named
    // them (openCommand): no question.
    const preCid = preset.cid ?? this.commandFor ?? undefined;
    const pre = preCid ? people.find((p) => p.cid === preCid) : undefined;
    if (pre) {
      finish(pre.cid, pre.name);
      return;
    }
    if (people.length === 1) {
      finish(people[0].cid, people[0].name);
      return;
    }
    // The addressee leads the list: the likeliest one the order is for. The
    // talk's own members, then — under their own heading — anyone else in
    // earshot: a page need not be in the talk to be sent on an errand.
    const lead = this.resolveAddressee().cid;
    const inTalk = new Set(this.memberList.map((m) => m.cid));
    const opts = [...people]
      .sort((a, b) => Number(inTalk.has(b.cid)) - Number(inTalk.has(a.cid))
        || Number(b.cid === lead) - Number(a.cid === lead))
      .map((p) => ({
        value: p.cid, label: p.name,
        group: inTalk.has(p.cid) ? 'In the talk' : 'Within earshot',
      }));
    // Group-dismiss sentinels for 'leave' commands: dismiss everyone outside
    // the talk, or all servants in the room (members included).  Hidden when
    // the set they name would be empty (from the client's perspective).
    if (tile.key === 'leave') {
      const outsiders = opts.filter((o) => o.group === 'Within earshot');
      if (people.length > 0) {
        opts.unshift({
          value: '@servants', label: 'All servants',
          group: 'Everyone',
        });
      }
      if (outsiders.length > 0) {
        opts.unshift({
          value: '@outsiders', label: 'Everyone not in the talk',
          group: 'Everyone',
        });
      }
    }
    this.ask(tile.who, opts, finish, true, undefined, true);
  }

  /**
   * THE QUARRY: the same roster as the right-click "Fetch whom?"
   * (ui/PagePicker) — the souls at hand and next door, then the court, then
   * everyone known — never `exclude` (the one who is to go for them). Fetch
   * and Send with a word both ask it.
   */
  private askQuarry(prompt: string, exclude: string, presetWho: string | undefined,
                    pick: (who: string, whoName: string) => void, none: string,
                    keep?: (name: string) => boolean,
                    lead: { value: string; label: string; group: string }[] = [],
                    inFort = false): void {
    const pool = new Map<string, { name: string; group: string }>();
    const add = (group: string, rows: { cid: string; name: string; named?: boolean }[]): void => {
      for (const p of rows) {
        if (p.cid !== exclude && !pool.has(p.cid) && isNamedPerson(p.name, p.named) && (!keep || keep(p.name))) {
          pool.set(p.cid, { name: p.name, group });
        }
      }
    };
    add('Here and near', [...this.presentPeople(), ...(this.folio.people?.() ?? [])]);
    const tab = this.activeTab;
    const offer = (): void => {
      if (presetWho && pool.has(presetWho)) {
        pick(presetWho, (pool.get(presetWho) as { name: string }).name);
        return;
      }
      if (!pool.size && !lead.length) {
        this.note(none);
        return;
      }
      this.ask(prompt,
        [...lead, ...[...pool].map(([value, p]) => ({ value, label: p.name, group: p.group }))], pick);
      if (this.pendingSend) {
        this.drawer.querySelector<HTMLButtonElement>('.dlg-drawer-ask .dlg-pill')?.focus();
      }
    };
    // A quarry already at hand needs no wait on the circles.
    if (presetWho && pool.has(presetWho)) {
      offer();
      return;
    }
    const api = this.api;
    if (!api) {
      offer();
      return;
    }
    const calling = 'Calling the names to mind…';
    this.note(calling);
    // bf1107 D-SERV-4 ("Fetch shows people who are not present in the
    // castle"): a page's errand (fetch, a word carried) reaches only the fort
    // roster he stands in — errand_engine refuses anyone else as 'not_here'.
    // Those askers (inFort) keep the circles' names but only for souls on
    // that roster. An older server without the read: the list as it was.
    const present: Promise<Set<string> | null> = inFort
      ? api.playerFortPresent().then((r) => new Set(r.ids ?? []), () => null)
      : Promise.resolve(null);
    void Promise.all([api.playerCircle('court'), api.playerCircle('known'), present])
      .then(([court, known, here]) => {
        const alive = (rows: CircleRow[]): { cid: string; name: string; named?: boolean }[] =>
          rows.filter((r) => !r.deceased && isNamedPerson(r.name, r.named) && (!here || here.has(r.id)))
            .map((r) => ({ cid: r.id, name: r.name, named: r.named }));
        add(here ? 'In the castle' : 'Of the court', alive(court.rows));
        add(here ? 'In the castle' : 'Known to you', alive(known.rows));
      })
      .catch(() => {
        /* the souls at hand still make an honest list */
      })
      .finally(() => {
        // Closed, or another deed begun, while the names were fetched.
        if (this.mode !== 'parley' || this.activeTab !== tab
            || this.drawerNote !== calling) return;
        offer();
      });
  }

  /**
   * AN ORDER FOR YOUR PAGE (the valet's duties, moved here from the
   * right-click menu): it goes to him without a "who?" question. Send with
   * a word asks whom, then the words (optional — left empty, the token
   * carries none and the server decides). Attend me reaches him posted
   * without the door too (his last-known id); the rest need him at hand.
   */
  private runPageCommand(tile: (typeof COMMAND_TILES)[number], asked = false): void {
    // bf1107 D-SERV-2 ("I can't dismiss my page?"): the orders the server
    // gives a page who is NOT at hand (valet_engine.page_dismiss and
    // page_attend need no presence; a word runs through errand_engine's
    // own fort roster; a meeting is the composer's) reach him by his
    // last-known id too. Only the posts and the dressing need him here.
    const farOk = tile.key === 'attend' || tile.key === 'dismiss_page'
      || tile.key === 'word' || tile.key === 'arrange';
    const pid = farOk ? (this.pageCid ?? this.pageKnownId) : this.pageCid;
    if (!pid) {
      // Never seen in a room this session: ask the server who he is, once.
      if (farOk && !asked && this.api) {
        void this.api.pageState().then((s) => {
          if (s.page?.cid) {
            this.pageKnownId = s.page.cid;
            this.pageWord = s.page.kind === 'handmaid' ? 'handmaid' : 'page';
            this.pageState = s.state ?? this.pageState;
          }
          this.runPageCommand(tile, true);
        }).catch(() => this.runPageCommand(tile, true));
        return;
      }
      this.note(this.pageKnownId ? 'Your page is not at hand.' : 'You keep no page here.');
      return;
    }
    // HELP ME DRESS (user, 2026-11-03: "the maid is supposed to be able to
    // dress me"; bf1104c report 170101: a tile here, not a chip standing
    // over the pen in every talk): open the wardrobe in parley mode so "Put
    // these on" arms a `dress` chip over the pen and the attendant responds
    // in the talk (bug inbox 2026-11-20 report 111036).
    if (tile.key === 'help_dress') {
      const api = this.api;
      if (!api) {
        this.note('The wardrobe cannot be opened here.');
        return;
      }
      this.toggleTab(null);
      wardrobePanel().open(api, {
        mode: 'parley',
        left: this.side === 'left',
        onArm: (worn, label) => this.armToken({ verb: 'dress', worn, label }),
      });
      return;
    }
    // ARRANGE A MEETING: the composer, not a token. The page carries the
    // asks; the server is told which door the lord used.
    if (tile.key === 'arrange') {
      AppointmentComposer.open({ door: 'page' });
      return;
    }
    const base = { verb: 'command', do: tile.cmd ?? tile.key, target_cid: pid };
    const short = tile.label.replace('…', '');
    if (tile.ask === 'word') {
      this.askQuarry('Carry word to whom?', pid, undefined, (who, whoName) => {
        this.drawerText = {
          prompt: `The words for ${whoName}`,
          placeholder: 'The words they are to carry (optional)…',
          optional: true,
          submit: (text) => this.armToken({
            ...base, who_cid: who, ...(text ? { text } : {}),
            label: `Word to ${whoName}${text ? ` · “${text.length > 24 ? `${text.slice(0, 24)}…` : text}”` : ''}`,
          }),
        };
        this.renderDrawer();
        // In the castle only: errand_engine's word runs on the fort roster
        // too (bf1107 D-SERV-4).
      }, 'There is no one your page could carry word to.', undefined, [], true);
      return;
    }
    this.armToken({
      ...base, ...(tile.where ? { where: tile.where } : {}),
      label: `${short} › your page`,
    });
  }

  /** Force row (bugs/inbox 20261209-154625): Slap/Shove arm contact tokens;
   *  Fight / Draw weapon / Restrain start a live fight through the fight API. */
  private pickForce(key: string): void {
    this.withMember('Against whom?', (cid, name) => {
      if (isDoorPartner(cid)) {
        this.note('Not through a door.');
        return;
      }
      if (key === 'slap' || key === 'shove') {
        const lbl = key === 'slap' ? 'Slap' : 'Shove';
        this.armToken({ verb: key, target_cid: cid, label: `${lbl} › ${name}`, warn: true });
        return;
      }
      const api = this.api;
      if (!api) return;
      const mode: 'fists' | 'steel' = key === 'draw_steel' ? 'steel' : 'fists';
      const first: FightMove | undefined = key === 'restrain' ? 'restrain' : undefined;
      void (async () => {
        try {
          const r = await api.fightStart(cid, mode);
          if (!r.ok || !r.state) {
            this.note(fightRefusal(r.reason).replace(/^\((.*)\)$/, '$1'));
            return;
          }
          if (!closeActiveParley({ serverKnows: true })) this.close();
          if (this.fightHandler) {
            this.fightHandler(r, first);
          } else {
            let st = r.state;
            if (first && !r.ended) {
              const mv = await api.fightMove(first).catch(() => null);
              if (mv?.state) st = mv.state;
            }
            window.dispatchEvent(new CustomEvent('sovereign:fight', { detail: st }));
          }
          window.dispatchEvent(new Event('sovereign:time'));
        } catch {
          this.note('Your hand stays itself — the world did not answer.');
        }
      })();
    });
  }

  /** The Attempt drawer's underhanded pair: Lift arms at once on its mark;
   *  Plant asks which carried thing first (the right-click Plant's own
   *  inventory call). No stake — the server rolls its own notice. */
  private pickCovert(kind: string): void {
    if (kind === 'pickpocket') {
      this.withMember('Whose purse?', (cid, name) => this.armToken({
        verb: 'attempt', ctype: 'pickpocket', target_cid: cid,
        label: `Lift the purse › ${name}`, warn: true,
      }));
      return;
    }
    this.withMember('Plant it on whom?', (cid, name) => {
      const api = this.api;
      if (!api) {
        this.note('Your satchel cannot be reached here.');
        return;
      }
      const looking = 'You feel through what you carry…';
      this.note(looking);
      void api.inventory('player').then((inv) => {
        if (this.activeTab !== 'attempt' || this.drawerNote !== looking) return;
        const carry = inv.items;
        if (!carry.length) {
          this.note('You carry nothing worth planting.');
          return;
        }
        this.ask('What leaves your sleeve?', carry.map((it) => ({ value: it.id, label: it.name })),
          (id, itemName) => this.armToken({
            verb: 'attempt', ctype: 'plant', target_cid: cid, item_id: id,
            label: `Plant ${itemName.toLowerCase()} › ${name}`, warn: true,
          }));
      }).catch(() => {
        if (this.activeTab === 'attempt' && this.drawerNote === looking) {
          this.note('Your satchel defeats you.');
        }
      });
    });
  }

  /**
   * "GIVE AN ORDER…" (the right-click, action surfaces): open the Command
   * tab with its orders aimed at `cid` — no "who?" question while the tab
   * stays open; at a table of two or more the To chip names them too.
   * No-op outside a live parley (the tier opens the talk first).
   */
  openCommand(cid: string): void {
    if (!this.inParley) return;
    if (this.state === 'min') this.restore();
    if (this.memberList.length >= 2 && this.memberList.some((m) => m.cid === cid)) {
      this.addressPicked = cid;
      this.dropStrayCaseChips();
      this.renderTokens();
    }
    if (this.activeTab === 'command') this.toggleTab(null);
    this.toggleTab('command');
    this.commandFor = cid;
    this.renderDrawer();
  }

  /**
   * THE WHEEL'S "OFFER…" (action surfaces): open the Offer tab with its
   * offers aimed at `cid` — no "whom?" question while the tab stays open;
   * at a table of two or more the To chip names them too. No-op outside a
   * live parley.
   */
  openOffer(cid: string): void {
    if (!this.inParley) return;
    if (this.state === 'min') this.restore();
    if (this.memberList.length >= 2 && this.memberList.some((m) => m.cid === cid)) {
      this.addressPicked = cid;
      this.dropStrayCaseChips();
      this.renderTokens();
    }
    if (this.activeTab === 'offer') this.toggleTab(null);
    this.toggleTab('offer');
    this.offerFor = cid;
    this.renderDrawer();
  }

  /**
   * THE WHEEL'S "GOSSIP…" (The Word W4c): the book's one docked page, aimed
   * at `cid` (crime-flow G: "With <name>" and its asks, then "Deeds you know"
   * and their Tell; no drawer). No-op outside a live parley (the tier opens
   * the talk first).
   */
  openAsks(cid: string): void {
    if (!this.inParley) return;
    if (this.state === 'min') this.restore();
    if (this.memberList.length >= 2 && this.memberList.some((m) => m.cid === cid)) {
      this.addressPicked = cid;
      this.dropStrayCaseChips();
      this.renderTokens();
    }
    this.openAsksPage();
  }

  /** Open the Attempt tab pre-selected on Haggle aimed at a shopkeeper or market stallholder. */
  openHaggle(cid: string): void {
    if (!this.inParley) return;
    if (this.state === 'min') this.restore();
    if (this.memberList.length >= 2 && this.memberList.some((m) => m.cid === cid)) {
      this.addressPicked = cid;
      this.dropStrayCaseChips();
      this.renderTokens();
    }
    this.openTab('attempt');
    this.attemptCtype = 'haggle';
    this.renderDrawer();
  }

  /** ASK ABOUT… (The Word W4c): pick anyone the lord can name — here, of
   *  the court, or known to him — and arm the ask; the next Send puts it. */
  private askAbout(): void {
    // Only souls he can NAME: "A guard" / "An under-cook" (a face without a
    // name) is no one to ask after - and the server refuses it (W4c bench).
    this.askQuarry('Ask what they know of whom?', '', undefined, (who, whoName) => {
      this.armToken({ verb: 'ask_about', who_cid: who, label: `Ask about › ${whoName}` });
    }, 'You can call no one to mind to ask after.');
  }

  /** CASES C5b: the open matters the lord knows of (GET /api/cases/known),
   *  read each time the Matters drawer opens - never on a render. A failed
   *  read offers no matter rather than a stale one. */
  private knownCases: KnownCase[] = [];
  /** crime-flow C3: crimes he knows in his lands that are no case yet (asking opens one). */
  private askDeeds: { deed_id: string; label: string }[] = [];
  private knownCasesSeq = 0;

  private refreshKnownCases(): void {
    const api = this.api;
    const mine = ++this.knownCasesSeq;
    const settle = (list: KnownCase[], deeds: { deed_id: string; label: string }[]): void => {
      if (mine !== this.knownCasesSeq) return;
      const key = (l: KnownCase[], d: { deed_id: string; label: string }[]): string =>
        [...l.map((c) => `${c.case_id}\u0001${c.label}`), ...d.map((x) => `d:${x.deed_id}\u0001${x.label}`)].join('\u0002');
      const changed = key(list, deeds) !== key(this.knownCases, this.askDeeds);
      this.knownCases = list;
      this.askDeeds = deeds;
      if (changed && this.asksUp()) this.renderDrawer();
    };
    if (!api || !this.inParley) {
      settle([], []);
      return;
    }
    void api.casesAskable()
      .then((r) => settle((r?.cases ?? []).filter((c) => c && c.case_id && c.label),
        (r?.deeds ?? []).filter((d) => d && d.deed_id && d.label)))
      .catch(() => settle([], []));
  }

  /** ASK ABOUT A MATTER… (cases C5b): pick one of the open matters he knows
   *  of and arm the ask, as Ask about… arms one for a person; the next Send
   *  puts it, and the answer is the soul's to give or keep back. */
  private askMatter(): void {
    const cases = this.knownCases;
    const deeds = this.askDeeds;
    if (!cases.length && !deeds.length) {
      this.note('No matter comes to mind to ask after.');
      return;
    }
    // crime-flow C3: the cases first, then the crimes not yet a case - asking after one opens
    // its case on Send (his own lands only), so there is no trail to ask a topic of yet
    const DEED = '\u0001deed:';
    this.ask('Ask what they know of which matter?', [
      ...cases.map((c) => ({ value: c.case_id, label: c.label, group: 'Cases' })),
      ...deeds.map((d) => ({ value: DEED + d.deed_id, label: `Not yet a case: ${d.label}`, group: 'Not yet a case',
        title: 'Asking after it opens a case on it' })),
    ], (value, label) => {
      if (!value.startsWith(DEED)) {
        this.askMatterTopic(value, label);
        return;
      }
      const matter = label.replace(/^Not yet a case: /, '');
      this.armToken({ verb: 'ask_matter', deed_id: value.slice(DEED.length), topic: 'general', label: `Ask about › ${matter}` });
    });
  }

  /** ...and THE QUESTION PUT ON IT (cases C5c): the ones its trail can
   *  answer (GET /api/cases/{id}/topics, read now, labels the server's),
   *  then "What do you know of it?" - C5b's plain ask (topic 'general').
   *  A failed read still offers the plain ask; a talk or drawer that moved
   *  on meanwhile is not asked over. */
  private matterTopicSeq = 0;

  private askMatterTopic(caseId: string, matter: string): void {
    const api = this.api;
    const tab = this.activeTab;
    const mine = ++this.matterTopicSeq;
    const thinking = 'You turn the matter over…';
    const offer = (topics: { id: string; label: string }[]): void => {
      if (mine !== this.matterTopicSeq || !this.inParley) return;
      if (api && (this.activeTab !== tab || this.drawerNote !== thinking)) return;
      const general = 'general';
      this.ask(`What will you ask of ${matter}?`, [
        ...sortByLabel(topics, (t) => t.label).map((t) => ({ value: t.id, label: t.label })),
        { value: general, label: 'What do you know of it?' },
      ], (topic, topicLabel) => this.armToken(topic === general
        ? { verb: 'ask_matter', case_id: caseId, topic: general, label: `Ask about › ${matter}` }
        : { verb: 'ask_matter', case_id: caseId, topic, label: `Ask › ${matter} › ${topicLabel}` }),
      false, undefined, true);
    };
    if (!api) {
      offer([]);
      return;
    }
    this.note(thinking);
    void api.caseTopics(caseId)
      .then((r) => offer((r?.topics ?? []).filter((t) => t && t.id && t.label && t.id !== 'general')))
      .catch(() => offer([]));
  }

  /** HIS MATTERS, PICKED (cases C5g-2a): his own claims (GET /api/claims,
   *  read now) and the deeds he may tell here, each once; with `withNew`,
   *  "A new tale…" too (today's plant flow). A failed read still offers the
   *  deeds; a drawer that moved on meanwhile is not asked over. */
  private pickMatter(prompt: string, withNew: boolean,
                     pick: (deedId: string, label: string, claim: boolean) => void): void {
    const api = this.api;
    const tab = this.activeTab;
    const thinking = 'You call your matters to mind…';
    const NEW = '\u0001new';
    const offer = (claims: PlayerClaim[]): void => {
      if (this.activeTab !== tab || this.drawerNote !== thinking) return;
      const mine = new Set<string>();
      const opts: { value: string; label: string; group: string; title?: string }[] = [];
      for (const c of claims) {
        if (!c?.deed_id || !c.label || mine.has(c.deed_id)) continue;
        mine.add(c.deed_id);
        const told = (c.told ?? []).map((t) => t.name).filter(Boolean);
        opts.push({ value: c.deed_id, label: capitalise(c.label), group: 'Your claims',
          title: told.length ? `You have told ${told.join(', ')}` : 'You have told no one yet' });
      }
      for (const d of this.tellDeeds) {
        if (mine.has(d.deed_id) || !d.text) continue;
        opts.push({ value: d.deed_id, label: d.text, group: 'Deeds you know', title: howYouKnow(d) || undefined });
      }
      if (withNew) opts.push({ value: NEW, label: 'A new tale…', group: 'Make one up' });
      if (!opts.length) {
        this.note('No matter of yours comes to mind to spread.');
        return;
      }
      this.ask(prompt, opts, (v, l) => (v === NEW ? this.plantNewTale() : pick(v, l, mine.has(v))));
    };
    this.note(thinking);
    if (!api) {
      offer([]);
      return;
    }
    void api.claims().then((r) => offer(r?.claims ?? [])).catch(() => offer([]));
  }

  /** SPREAD WORD… (cases C5g-2a): one of his matters, told to the talk's
   *  hearers (`tell_matter`), or a new tale made up on the spot. */
  private spreadWord(): void {
    this.pickMatter('Spread word of which matter?', true, (deedId, label, claim) => {
      const gist = label.length > 40 ? `${label.slice(0, 38)}…` : label;
      this.armToken({ verb: 'tell_matter', deed_id: deedId, label: `Spread word › ${gist}`, hint: label, warn: claim });
    });
  }

  /** ASK THEM TO SPREAD IT… (cases C5g-2a): a go-between - the soul
   *  addressed, never "everyone" - and one of his matters; the sum is asked
   *  next (renderGoBetween), then the chip arms. */
  private spreadForMe(): void {
    if (this.goBetween) {
      this.goBetween = null;
      this.renderDrawer();
      return;
    }
    const t = this.deedTarget();
    if (!t) {
      this.note('Turn to one soul first - the go-between is the one you speak to.');
      return;
    }
    this.pickMatter(`Have ${t.name} spread which matter?`, false, (deedId, label) => {
      this.goBetween = { deed_id: deedId, label };
      this.renderDrawer();
    });
  }

  /** The go-between's sum: the bribe's purse (its amount is shared), then
   *  "Pay them to spread it" arms `spread_for_me` on the soul addressed NOW. */
  private renderGoBetween(caption: (text: string) => void, row: (cls?: string) => HTMLElement): void {
    const pick = this.goBetween;
    if (!pick) return;
    const gist = pick.label.length > 40 ? `${pick.label.slice(0, 38)}…` : pick.label;
    const t = this.deedTarget();
    caption(t ? `What will you pay ${t.name} to spread “${gist}”?` : 'Turn to one soul to pay them to spread it');
    if (!t) return;
    const pr = row('dlg-purse');
    const l = document.createElement('label');
    l.textContent = 'The purse';
    const n = document.createElement('input');
    n.type = 'number';
    n.min = '1';
    n.max = '9999';
    n.value = String(this.bribeAmount);
    n.className = 'dlg-purse-n';
    n.addEventListener('input', () => {
      this.bribeAmount = Math.max(1, Math.min(9999, Math.floor(Number(n.value) || 0)));
    });
    n.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); });
    const unit = document.createElement('span');
    unit.textContent = 'pence';
    l.appendChild(n);
    const go = document.createElement('button');
    go.type = 'button';
    go.className = 'dlg-stake';
    go.textContent = 'Pay them to spread it';
    go.title = 'A covert act: the dice decide, and they will know who paid them';
    go.addEventListener('click', () => {
      const to = this.deedTarget();
      if (!to) {
        this.note('Turn to one soul first - the go-between is the one you speak to.');
        return;
      }
      const amt = Math.max(1, this.bribeAmount);
      this.goBetween = null;
      this.armToken({
        verb: 'spread_for_me', deed_id: pick.deed_id, amount: amt, target_cid: to.cid,
        label: `Pay ${to.name} · ${amt}d › spread: ${gist}`, hint: pick.label, warn: true,
      });
    });
    pr.append(l, unit, go);
  }

  /** SWEAR TO IT (cases C5g-2a), from the case file beside the talk: the
   *  soul addressed now is asked, paid or threatened to swear to the case.
   *  Never "everyone": the chip is refused with a note. */
  private armSwear(caseId: string, matter: string, mode: SwearMode, amount: number): void {
    if (this.state === 'closed' || !this.callbacks || this.gateway) return;
    const t = this.deedTarget();
    if (!t) {
      this.showChipNote('Turn to one soul first - the one you would have swear to it.');
      return;
    }
    const purse = mode === 'bribery' ? Math.max(1, Math.floor(amount) || 1) : null;
    const how = mode === 'bribery' ? 'Pay' : mode === 'intimidation' ? 'Threaten' : 'Ask';
    const gist = matter.length > 40 ? `${matter.slice(0, 38)}…` : matter;
    this.armToken({
      verb: 'swear_to', case_id: caseId, mode, target_cid: t.cid,
      ...(purse !== null ? { amount: purse } : {}),
      label: `${how} ${t.name}${purse !== null ? ` · ${purse}d` : ''} › swear to: ${gist}`,
      hint: matter, warn: mode !== 'persuasion',
    });
  }

  /** The souls he can NAME for a new matter (the Matters window's "+ New
   *  matter"): the quarry's own roster - at hand, of the court, known to him. */
  private async namedSouls(): Promise<{ cid: string; name: string; group: string }[]> {
    const pool = new Map<string, { name: string; group: string }>();
    const add = (group: string, rows: { cid: string; name: string; named?: boolean }[]): void => {
      for (const p of rows) {
        if (p.cid && isNamedPerson(p.name, p.named) && !pool.has(p.cid)) pool.set(p.cid, { name: p.name, group });
      }
    };
    add('Here and near', [...this.presentPeople(), ...(this.folio.people?.() ?? [])]);
    const api = this.api;
    if (api) {
      try {
        const [court, known] = await Promise.all([api.playerCircle('court'), api.playerCircle('known')]);
        const alive = (rows: CircleRow[]): { cid: string; name: string; named?: boolean }[] =>
          rows.filter((r) => !r.deceased && isNamedPerson(r.name, r.named))
            .map((r) => ({ cid: r.id, name: r.name, named: r.named }));
        add('Of the court', alive(court.rows));
        add('Known to you', alive(known.rows));
      } catch {
        /* the souls at hand still make an honest list */
      }
    }
    return [...pool].map(([cid, p]) => ({ cid, ...p }));
  }

  /** A NEW TALE (The Word W6; "A new tale…" of Spread word): whom it is about (a soul he can name),
   *  what they did (any tale in the catalogue - user, 10-26: "let's see what
   *  happens"), and, for a tale that names a second soul, whom it was done
   *  with or to (or no one named: the tale says "someone"). Arms the chip;
   *  the next Send speaks it. */
  private plantNewTale(): void {
    this.askQuarry('Spread word of whom?', '', undefined, (who, whoName) => {
      const api = this.api;
      if (!api) {
        this.note('No tale comes to mind here.');
        return;
      }
      const tab = this.activeTab;
      const thinking = 'You turn the tale over…';
      this.note(thinking);
      void api.deedKinds().then(({ kinds }) => {
        if (this.activeTab !== tab || this.drawerNote !== thinking) return;
        if (!kinds.length) {
          this.note('No tale comes to mind.');
          return;
        }
        const byKind = new Map(kinds.map((k) => [k.kind, k]));
        this.ask(`That ${whoName}…`, kinds.map((k) => ({
          value: k.kind, label: k.label,
          group: k.shame ? 'Shameful' : 'Other tales',
        })), (kind, kindLabel) => {
          const arm = (partner: string, partnerName: string): void => this.armToken({
            verb: 'plant', who_cid: who, kind,
            ...(partner ? { partner_cid: partner } : {}),
            label: `Spread word › ${whoName}: ${kindLabel.toLowerCase()}`
              + (partnerName ? ` (${partnerName})` : ''),
            warn: true,
          });
          const second = byKind.get(kind)?.second_role ?? '';
          if (!second) {
            arm('', '');
            return;
          }
          const prompt = second === 'victim' ? 'Against whom?'
            : second === 'beneficiary' ? 'For whom?' : 'With whom?';
          // "No one named": the tale says "someone" in their place.
          this.askQuarry(prompt, who, undefined,
            (cid, nm) => arm(cid, cid ? nm : ''), 'You can call no one else to mind.', undefined,
            [{ value: '', label: 'No one named', group: 'Leave it vague' }]);
        });
      }).catch(() => {
        if (this.activeTab === tab && this.drawerNote === thinking) {
          this.note('The tale will not come together.');
        }
      });
    }, 'You can call no one to mind to speak of.');
  }

  /** KEEP IT QUIET (The Word W4c): ask, pay or threaten a soul in the talk
   *  to keep a deed to themselves — an attempt with the 'silence' stake, the
   *  dice decide. The deed is the lord's to name; whether THEY know it is
   *  theirs to show. */
  private askSilence(deedId: string, gist: string): void {
    this.ask('How do you bid them keep it?', [
      { value: 'persuasion', label: 'Ask it of them' },
      { value: 'bribery', label: `Pay them (${Math.max(1, this.bribeAmount)}d)` },
      { value: 'intimidation', label: 'Threaten them' },
    ], (ctype) => {
      this.withMember('Whom do you bid keep quiet?', (cid, name) => {
        const purse = ctype === 'bribery' ? Math.max(1, this.bribeAmount) : null;
        const how = ctype === 'bribery' ? 'Pay' : ctype === 'intimidation' ? 'Threaten' : 'Ask';
        this.armToken({
          verb: 'attempt', ctype, stake: 'silence', deed_id: deedId, target_cid: cid,
          ...(purse !== null ? { amount: purse } : {}),
          label: `${how} ${name}${purse !== null ? ` · ${purse}d` : ''} › keep quiet: ${gist}`,
          warn: ctype === 'intimidation',
        });
      });
    });
  }

  /**
   * THE MATTERS TAB's feed (parley.ts, where turn.verbs is read): the drama
   * verbs open this turn and the soul they are put to. An empty list (or a
   * closed talk) empties the tab and hides its button (the tab bar stays
   * uncrowded until a matter actually stands open). If the Matters drawer is
   * open when the verbs empty out, fold it before hiding. An armed matter no
   * longer offered stays armed — the server answers it at Send as it stands.
   */
  setDramaVerbs(verbs: TurnVerb[], npc: { id: string; name: string } | null): void {
    const list = npc ? verbs : [];
    // (syncAsksTab folds the tab only when no matter AND no deed remains.)
    this.dramaVerbs = list;
    this.dramaNpc = npc;
    this.syncAsksTab();
  }

  // --- the wardrobe (clothes-values phase 2) -------------------------------

  /** Whether Dress again has anything to put back — asked of the server when
   *  the Do drawer opens (the answer re-draws the drawer if it is open). */
  private hasDrinkSource(): boolean { return this.venueMenu !== null || this.roomDrinkSource || this.carriedBottle; }

  private refreshCarriedBottle(): void {
    if (!this.api || this.mode !== 'parley') return;
    void this.api.inventory('player').then((inv) => {
      const has = (inv.items ?? []).some((it) =>
        /wine|spiced wine|mead|cordial|flagon|bottle|jug/i.test(`${it.name ?? ''} ${it.blob ?? ''}`) && !/"cups_left"\s*:\s*0\b/.test(it.blob ?? ''));
      if (has !== this.carriedBottle) { this.carriedBottle = has; if (this.state !== 'closed' && this.activeTab === 'offer') this.renderDrawer(); }
    }).catch(() => undefined);
  }

  private refreshWardrobeLast(): void {
    const api = this.api;
    if (!api || this.mode !== 'parley') return;
    void api.getWardrobe().then((v) => {
      const was = this.wardrobeLast;
      this.wardrobeLast = !!v.has_last;
      if (was !== this.wardrobeLast && this.activeTab === 'do') this.renderDrawer();
    }).catch(() => {
      /* Dress again stays as it was */
    });
  }

  /** Names for "Undress here, before …?" — the souls at hand, masked as
   *  the folio masks them. */
  private companyPhrase(): string | null {
    const people = this.presentPeople().map((p) => p.name);
    if (!people.length) return null;
    if (people.length === 1) return people[0];
    if (people.length === 2) return `${people[0]} and ${people[1]}`;
    const rest = people.length - 1;
    const words = ['', 'one other', 'two others', 'three others', 'four others',
      'five others', 'six others'];
    return `${people[0]} and ${words[rest] ?? `${rest} others`}`;
  }

  /** A wardrobe tile: Dress opens the wardrobe over the talk (only what is
   *  within reach; its choice ARMS the chip), Undress asks first when anyone
   *  is present, Dress again arms at once. */
  private pickWardrobe(verb: string): void {
    if (verb === 'dress') {
      const api = this.api;
      if (!api) {
        this.note('The wardrobe cannot be opened here.');
        return;
      }
      this.toggleTab(null);
      wardrobePanel().open(api, {
        mode: 'parley',
        left: this.side === 'left',
        onArm: (worn, label) => this.armToken({ verb: 'dress', worn, label }),
      });
      return;
    }
    if (verb === 'undress') {
      const who = this.companyPhrase();
      if (who) {
        this.drawerAsk = null;
        this.pendingPersonPick = null;
        this.drawerNote = null;
        this.undressAsk = `Undress here, before ${who}?`;
        this.renderDrawer();
        return;
      }
      this.armToken({ verb: 'undress', label: 'Undress' });
      return;
    }
    if (verb === 'redress') {
      this.armToken({ verb: 'redress', label: 'Dress again' });
    }
  }

  /**
   * THE HOUSE'S BOARD (Living Inn H): in an inn or tavern Drink and Eat ask
   * which cup or bite — each priced as the house prices it — instead of
   * arming a bare cup (which the house would fill with its default).
   */
  private pickBoard(kind: 'drink' | 'eat'): void {
    const rows = (this.venueMenu ?? []).filter((r) => r.kind === kind);
    const word = kind === 'drink' ? 'Drink' : 'Eat';
    if (!rows.length) {
      this.armToken({ verb: kind, label: word });
      return;
    }
    this.ask(
      kind === 'drink' ? 'What will you drink?' : 'What will you eat?',
      rows.map((r) => ({ value: r.key, label: `${r.label} — ${r.price_text}` })),
      (key) => {
        const r = rows.find((x) => x.key === key);
        if (!r) return;
        this.armToken({
          verb: kind, item: r.key,
          label: `${word} — ${r.label.toLowerCase()} (${r.price_text})`,
        });
      },
    );
  }

  /** WALK TO... : the place picker (folio.walkPlaces(), else places(), the command `go`
   *  chip's own list). Arms a Walk chip; nothing moves until Send. */
  private pickWalkPlace(): void {
    const places = this.folio.walkPlaces?.() ?? this.folio.places?.() ?? [];
    if (!places.length) {
      this.note('You know of nowhere to walk from here.');
      return;
    }
    this.ask('Where?', places.map((p) => ({ value: p.id, label: p.name })), (pid, pname) => {
      this.armToken(walkToken(pid, pname));
    });
  }

  /**
   * A Do verb that needs a furnishing: the room's own, slot-qualified.
   * WHERE TO SIT OR LIE (action surfaces 6B/6C): each option names where the
   * furnishing stands (the tier's spatial `label`), hovering one lights it
   * in the room, sit and lie always offer THE FLOOR (target_id 'floor'), and
   * while the ask stands a click on a furnishing in the room answers it
   * (folio.pickStation — the mirror of the cast card's pendingPersonPick).
   */
  private pickStation(verb: string): void {
    const sts = (this.folio.stations?.() ?? []).filter((s) => s.verbs.includes(verb));
    const tile = DO_TILES.find((t) => t.key === verb);
    const say = tile?.label ?? verb;
    const floorOk = verb === 'sit' || verb === 'lie';
    // the floor indoors, the ground out of doors (the tier's word: folio.groundNoun)
    const ground = this.folio.groundNoun?.() ?? 'floor';
    if (!sts.length && !floorOk) {
      this.note(`There is nothing here to ${verb === 'warm' ? 'warm yourself by' : verb === 'gaze' ? 'look out of' : 'work at'}.`);
      return;
    }
    const where = (s: FolioStation): string => {
      const w = (s.label || s.name || 'a furnishing').trim();
      return `${w.charAt(0).toLowerCase()}${w.slice(1)}`;
    };
    const arm = (id: string, label: string): void => {
      if (id === 'floor') {
        this.armToken({ verb, target_id: 'floor', label: `${say} › on the ${ground}` });
        return;
      }
      const w = label.trim();
      this.armToken({ verb, target_id: id, label: `${say} › ${w.charAt(0).toLowerCase()}${w.slice(1)}` });
    };
    if (sts.length === 1 && !floorOk) {
      arm(sts[0].id, where(sts[0]));
      return;
    }
    const opts = sortByLabel(sts.map((s) => ({ value: s.id, label: where(s) })), (o) => o.label);
    if (floorOk) opts.push({ value: 'floor', label: ground === 'ground' ? 'The ground' : 'The floor' });
    this.ask('Where?', opts, arm, false,
      (id) => this.folio.highlightStation?.(id && id !== 'floor' ? id : null), true);
    // Pick in the room: a furnishing clicked while this ask stands answers
    // it. ask() ended any earlier pick; the seq tells a late answer from a
    // superseded ask.
    const pick = this.folio.pickStation;
    if (pick && sts.length) {
      const seq = ++this.stationPickSeq;
      this.stationPickLive = true;
      pick.call(this.folio, [verb], (id, label) => {
        if (seq !== this.stationPickSeq || !this.stationPickLive) return;
        // The tier has already ended its pick: only the light is put out.
        this.stationPickLive = false;
        this.stationPickSeq++;
        this.folio.highlightStation?.(null);
        this.drawerAsk = null;
        arm(id, label);
      });
    }
  }

  // --- the offer banner ---------------------------------------------------

  /**
   * An NPC's offer TO the lord (turn.contact_offer): a banner with Accept
   * and Decline. Answering ARMS the answer chip (take/decline) — it rides
   * the next Send like every deed, so he answers in his own words. `null`
   * takes the banner down (answered, lapsed, or a new talk).
   */
  setOffer(o: {
    from_cid: string; from_name: string; what: string; place_name?: string | null;
    /** An arm-wrestle's stake, pence from each hand (0 = for pride). */
    amount?: number | null;
    /** False when the lord's own purse cannot cover that stake. */
    can_cover?: boolean | null;
    /** The offerer's gender, for her own pronoun in the line (2026-11-15). */
    from_gender?: string | null;
    deed_id?: string | null; label?: string | null; penance_kind?: string | null; days?: number | null;
  } | null): void {
    const el = this.offerBanner;
    if (!el) return;
    el.replaceChildren();
    this.lastOffer = o && this.mode === 'parley' ? o : null;
    if (!o || this.mode !== 'parley') {
      el.style.display = 'none';
      return;
    }
    const rose = ROSE_BINDS.has(o.what);
    el.classList.toggle('rose', rose);
    // A WALK OFFER (walk-together P2): she would walk him somewhere; nobody
    // moves until he answers. Accept = "Go together", decline = "Stay".
    const isWalk = o.what === 'walk';
    // A CHALLENGE (arm-wrestle, 2026-11-02): she would wrestle him, for her
    // stake or for pride; the bout is held only if he takes it up.
    const isBout = o.what === 'arm_wrestle';
    const isPenance = o.what === 'penance';
    const stake = Math.max(0, Math.floor(o.amount ?? 0));
    const ico = document.createElement('span');
    ico.className = 'fo-ico';
    ico.innerHTML = iconSvg(
      isWalk ? 'go-to'
      : isBout ? 'overpower'
      : isPenance ? 'pray'
      : o.what.startsWith('lie') || o.what === 'be_intimate' ? 'bed-pair'
      : ({ hug: 'hug', embrace: 'embrace', kiss: 'kiss', dance: 'dance-pair',
           arm: 'offer-arm', hold_hands: 'hold-hands' } as Record<string, string>)[o.what] ?? 'heart');
    const txt = document.createElement('span');
    txt.className = 'dlg-offer-text';
    const who = railName(o.from_name);
    txt.textContent = isWalk
      ? `${who} would walk with you${o.place_name ? ` to ${o.place_name}` : ''}`
      : isBout
        ? `${who} challenges you to arm-wrestle ${stake > 0 ? `for ${stake}d each` : 'for pride'}`
      : isPenance
        ? `${who} names your penance: ${this.humanizeConfessCopy(o.label || o.penance_kind, 'penance')}${stake > 0 ? ` (${stake}d)` : ''}${o.days ? ` (${o.days}d fast)` : ''}`
      : o.what === 'ask_drink'
        ? `${who} asks to drink from you`
        : `${who} offers you ${offerNoun(o.what, o.from_gender)}`;
    const isFade = this.isFadeMode();
    const isIntimateOffer = o.what === 'be_intimate' || o.what === 'lie_together';
    const warningSuffix = (isFade && isIntimateOffer) ? ' — an hour passes' : '';
    const acc = document.createElement('button');
    acc.type = 'button';
    acc.className = 'dlg-offer-accept';
    acc.textContent = isWalk ? 'Go together' : isPenance ? 'Accept penance' : `Accept${warningSuffix}`;
    acc.addEventListener('click', () => {
      this.armToken({
        verb: 'take', target_cid: o.from_cid, ...(o.deed_id ? { deed_id: o.deed_id } : {}),
        label: isWalk
          ? `Go together › ${who}${o.place_name ? ` › ${o.place_name}` : ''}`
          : isBout
            ? `Take up the bout${stake > 0 ? ` (${stake}d)` : ''} › ${who}`
          : isPenance
            ? `Accept penance › ${who}`
            : `Accept ${offerNoun(o.what, o.from_gender)} › ${who}${warningSuffix}`,
        rose,
      });
      el.style.display = 'none';
    });
    const dec = document.createElement('button');
    dec.type = 'button';
    dec.className = 'dlg-offer-decline';
    dec.textContent = isWalk ? 'Stay' : isPenance ? 'Refuse penance' : 'Decline';
    dec.addEventListener('click', () => {
      this.armToken({ verb: 'decline', target_cid: o.from_cid, ...(o.deed_id ? { deed_id: o.deed_id } : {}), label: `${isWalk ? 'Stay' : isPenance ? 'Refuse penance' : 'Decline'} › ${who}` });
      el.style.display = 'none';
    });
    if ((isBout || isPenance) && stake > 0 && o.can_cover === false) {
      acc.disabled = true;
      acc.title = 'Your purse cannot cover the stake';
    }
    el.append(ico, txt, acc, dec);
    el.style.display = '';
  }

  // --- fade to black --------------------------------------------------------

  /**
   * THE FADE BANNER (db/fade_flow): the lord is the man of a coupling that
   * is about to fade, and how it ends is his to choose. A pick calls
   * `onPick` at once (the hour is not a deed that waits for Send); `null`
   * takes the banner down.
   */
  setFadeChoice(c: FadeChoice | null, onPick?: (finish: 'withdraw' | 'finish') => void): void {
    const el = this.fadeBanner;
    if (!el) return;
    el.replaceChildren();
    this.fadePick = c && onPick ? onPick : null;
    if (!c || !onPick || this.mode !== 'parley') {
      el.style.display = 'none';
      if (this.stateStrip) this.renderState();
      return;
    }
    const ico = document.createElement('span');
    ico.className = 'fo-ico';
    ico.innerHTML = iconSvg('heart');
    const txt = document.createElement('span');
    txt.className = 'dlg-offer-text';
    txt.textContent = c.text;
    const choose = (finish: 'withdraw' | 'finish'): void => {
      const pick = this.fadePick;
      this.setFadeChoice(null);
      pick?.(finish);
    };
    const fin = document.createElement('button');
    fin.type = 'button';
    fin.className = 'dlg-offer-accept';
    fin.textContent = c.finish;
    if (c.finish_hint) fin.title = c.finish_hint;
    fin.addEventListener('click', () => choose('finish'));
    const wd = document.createElement('button');
    wd.type = 'button';
    wd.className = 'dlg-offer-decline';
    wd.textContent = c.withdraw;
    if (c.withdraw_hint) wd.title = c.withdraw_hint;
    wd.addEventListener('click', () => choose('withdraw'));
    // NOT NOW (Argon 11-07): the banner hides the strip's own endings, so
    // without a way to put it down the scene could not go on being played
    // out. Taken down, the strip's Fade to black asks again later.
    const later = document.createElement('button');
    later.type = 'button';
    later.className = 'dlg-fade-later';
    later.textContent = 'Not now';
    later.title = 'Go on playing the scene out';
    later.addEventListener('click', () => this.setFadeChoice(null));
    el.append(ico, txt, wd, fin, later);
    el.style.display = '';
    this.renderState();
  }

  /**
   * THE FADE ITSELF: an hour passes (a divider), the passage in the
   * narrator's ❧ voice, then how it left them. The hold ended with the
   * hour server-side, so the rose frame fades out here rather than waiting
   * for the room to say so.
   */
  addFade(f: FadePayload): void {
    const bare = (x: string | null | undefined): string =>
      (x ?? '').trim().replace(/^\*+\s*/, '').replace(/\s*\*+$/, '');
    const passage = bare(f.passage);
    if (!passage) return;
    const hours = Math.max(1, Math.round((f.minutes || 60) / 60));
    const div = document.createElement('div');
    div.className = 'dlg-fade-divider';
    const label = document.createElement('span');
    label.textContent = hours === 1 ? 'An hour passes' : `${hours} hours pass`;
    div.appendChild(label);
    this.log.appendChild(div);
    const p = document.createElement('div');
    p.className = 'dlg-narration dlg-beat dlg-fade-passage';
    p.textContent = passage;
    this.log.appendChild(p);
    const after = bare(f.after);
    if (after) {
      const a = document.createElement('div');
      a.className = 'dlg-narration dlg-beat dlg-fade-after';
      a.textContent = after;
      this.log.appendChild(a);
    }
    this.log.scrollTop = this.log.scrollHeight;
    this.noteUnread();
    this.setFadeChoice(null);
    if (this.selfState?.pair) this.selfState = { ...this.selfState, pair: null };
    this.dropHoldBound();
    this.root.classList.add('folio-rose-fading');
    this.renderState();
    window.setTimeout(() => this.root.classList.remove('folio-rose-fading'), 1800);
  }

  // --- the state strip ------------------------------------------------------

  /** The lord's own body, as the room reports it (sovereign:presence). */
  setSelfState(s: SelfState | null): void {
    this.selfState = s;
    // The hold a fade banner asks about ended some other way (a let-go, an
    // interruption): the question goes with it, or its pick 409s.
    const n = s?.pair?.nature;
    if (this.fadePick && n !== 'intimate' && n !== 'coupling') {
      this.setFadeChoice(null);
      return;   // setFadeChoice re-rendered the strip
    }
    this.renderState();
  }

  /** parley.ts's runFade: a fade request starts / settles. */
  setFadeBusy(on: boolean): void {
    this.fadeBusy = on;
    this.renderState();
  }

  /** After a faded hour the hold is gone: chips armed against it (End,
   *  Withdraw, Finish, a shift, the intimate offers) would ride the next
   *  line into nothing, and an open Do or Offer drawer still draws it. */
  private dropHoldBound(): void {
    const holdBound = (t: ComposedToken): boolean =>
      t.verb === 'let_go' || t.verb === 'shift'
      || (t.verb === 'offer' && (t.what === 'lie_together' || t.what === 'be_intimate'));
    const before = this.armedTokens.length;
    this.armedTokens = this.armedTokens.filter((t) => !holdBound(t));
    if (this.armedTokens.length !== before) this.renderTokens();
    if (this.activeTab === 'do' || this.activeTab === 'offer') this.renderDrawer();
  }

  private renderState(): void {
    const el = this.stateStrip;
    if (!el) return;
    const s = this.selfState;
    const rose = roseHold(s?.pair);
    // THE ROSE: the frame, the flourishes, the strip and the cast blush while
    // the lord is in a kiss, an embrace or an intimate bind.
    this.root.classList.toggle('folio-rose', rose && this.mode === 'parley');
    this.rail.setRose(rose && this.mode === 'parley');
    this.dividerGlyph.innerHTML = iconSvg(rose ? 'heart' : 'lozenge');
    el.replaceChildren();
    const carryBits: string[] = [];
    if (this.carriedBabeName) carryBits.push(`Holding ${this.carriedBabeName}`);
    for (const m of this.memberList) {
      const b = this.memberCarrying.get(m.cid);
      if (b) carryBits.push(`${this.shortName(m.cid)} holds ${b}`);
    }
    const carryNote = carryBits.join(' · ');
    if ((!s && !carryNote) || this.mode !== 'parley' || this.state === 'closed') {
      el.style.display = 'none';
      return;
    }
    const line = (s?.line ?? '').split(', ')[0].trim();
    const ico = document.createElement('span');
    ico.className = 'fo-ico';
    const txt = document.createElement('span');
    txt.className = 'dlg-state-text';
    const sep = (): HTMLElement => {
      const x = document.createElement('span');
      x.className = 'dlg-state-sep';
      x.textContent = ' › ';
      return x;
    };
    let btn: HTMLButtonElement | null = null;
    if (s?.pair) {
      const v = s.pair.verb;
      ico.innerHTML = iconSvg(
        v === 'kiss' ? 'kiss' : v === 'dance' ? 'dance-pair' : v === 'arm' ? 'offer-arm'
        : v === 'hold_hands' ? 'hold-hands' : v.startsWith('lie') || v === 'be_intimate' ? 'lie-with'
        : 'embrace');
      const nature = s.pair.nature ?? 'tender';
      const words = nature === 'coupling' ? 'As lovers'
        : nature === 'intimate' ? 'Intimate'
        : ({
          embrace: 'In an embrace', hug: 'In a hug', kiss: 'In a kiss', dance: 'Dancing',
          arm: 'Arm in arm', hold_hands: 'Hand in hand', lie_beside: 'Lying beside',
          lie_with: 'Abed together', be_intimate: 'Abed together',
        } as Record<string, string>)[v] ?? 'Held';
      const names = (s.pair.names ?? []).map(railName).filter(Boolean)
        .map((n) => n.replace(/^(A|An|The) /, (w) => w.toLowerCase()));
      const partnerName = names.join(' and ') || 'them';
      // The hold's SHAPE, naming both people, subject first;
      // else the body's own posture line.
      const shape = shapePhrase(s.pair, s.me, partnerName);
      if (shape && shape.toLowerCase().includes(partnerName.toLowerCase())) {
        txt.append(document.createTextNode(`${words} — ${capitalise(shape)}`));
      } else {
        const detail = shape || (line && s.posture && s.posture !== 'stand' ? line : '');
        txt.append(
          document.createTextNode(words), sep(),
          document.createTextNode(`with ${partnerName}`
            + (detail ? ` · ${detail}` : '')));
      }
      const mk = (label: string, tok: ComposedToken, cls = '', hint?: string): HTMLButtonElement => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `dlg-state-act dlg-state-letgo${cls ? ` ${cls}` : ''}`;
        b.textContent = label;
        if (hint) b.title = hint;
        b.addEventListener('click', () => this.armToken(tok));
        return b;
      };
      // While a fade banner waits, or a fade is in flight, the strip shows
      // the hold alone: the choice is the banner's, and End / Withdraw /
      // Finish beside it would arm a second ending (10-01 playtest: the
      // pair stood twice on screen; Argon 11-07: they came back mid-fade).
      if (this.fadeBusy || (this.fadePick && (nature === 'intimate' || nature === 'coupling'))) {
        el.append(ico, txt);
        el.style.display = '';
        return;
      }
      // FADE TO BLACK ON REQUEST (user 2026-11-07): under 'play it out', an
      // intimate or coupling hold may be skipped ahead an hour — the same
      // fade the setting gives. Under the fade setting such a hold only
      // stands when it survived a switch of the setting mid-scene (or a
      // reload), and the button is then its only way to fade (Argon 11-07).
      const fadeNow = this.fadeNowHandler;
      const fadeBtn = (nature === 'intimate' || nature === 'coupling') && fadeNow
        ? ((): HTMLButtonElement => {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'dlg-state-act dlg-state-letgo dlg-state-fade';
          b.textContent = 'Fade to black';
          b.title = 'Skip ahead: an hour passes, told in a few lines. The talk goes on.';
          b.disabled = this.sendBtn.disabled;
          b.addEventListener('click', () => fadeNow());
          return b;
        })()
        : null;
      // A COUPLING's MAN chooses how it ends; anyone else simply ends it.
      if (nature === 'coupling' && s.pair.finish_choice) {
        // (A waiting fade banner owns this choice: handled above.)
        el.append(ico, txt);
        if (fadeBtn) el.appendChild(fadeBtn);
        el.append(
          mk('Withdraw', { verb: 'let_go', finish: 'withdraw', label: 'Withdraw' }, '', WITHDRAW_TIP),
          mk('Finish', { verb: 'let_go', finish: 'finish', label: 'Finish' }, 'rose', FINISH_TIP));
        el.style.display = '';
        return;
      }
      const lbl = nature === 'tender' ? 'Let go' : 'End';
      btn = mk(lbl, { verb: 'let_go', label: lbl });
      if (fadeBtn) {
        el.append(ico, txt, fadeBtn, btn);
        el.style.display = '';
        return;
      }
    } else if (s?.posture && s.posture !== 'stand') {
      const p = s.posture;
      ico.innerHTML = iconSvg(({
        seat: 'chair', rest: 'lie-down', kneel: 'kneel', warm: 'warm', gaze: 'gaze', work: 'work',
      } as Record<string, string>)[p] ?? 'post');
      const words = ({
        seat: 'Seated', rest: 'Lying down', kneel: 'Kneeling', warm: 'Warming',
        gaze: 'At the window', work: 'At work',
      } as Record<string, string>)[p] ?? 'Standing';
      const detail = line.replace(
        /^(seated|lying|kneeling|standing close|standing|busy about the work)\s*/i, '').trim();
      txt.append(document.createTextNode(words));
      if (detail && !/^(down|resting)$/i.test(detail)) {
        txt.append(sep(), document.createTextNode(detail));
      }
      if (carryNote) txt.append(document.createTextNode(` · ${carryNote}`));
      btn = iconButton('dlg-state-act dlg-state-rise', 'rise', 'Rise', true);
      btn.addEventListener('click', () => this.armToken({ verb: 'stand', label: 'Rise' }));
    } else if (carryNote) {
      ico.innerHTML = iconSvg('hand');
      txt.append(document.createTextNode(carryNote));
    } else {
      el.style.display = 'none';
      return;
    }
    el.append(ico, txt);
    if (btn) el.appendChild(btn);
    el.style.display = '';
  }

  // --- the sub-title: where and when ------------------------------------

  /** The room the talk stands in, for the folio's italic sub-title. */
  setPlace(name: string | null): void {
    this.place = name && name.trim() ? name.trim() : null;
    this.renderWhere();
  }

  private renderWhere(): void {
    if (!this.where) return;
    if (this.mode !== 'parley') {
      this.where.textContent = '';
      return;
    }
    // Where only: the hour is already on the clock at the top of the screen.
    this.where.textContent = this.place ? ` · ${this.place}` : '';
  }

  // --- the pen ---------------------------------------------------------

  private initPenHeight(): void {
    let h = 0;
    try {
      h = Number(localStorage.getItem(INPUT_H_KEY)) || 0;
    } catch {
      h = 0; /* storage denied — the default height applies */
    }
    if (h >= 44 && h <= 360) this.input.style.height = `${h}px`;
    const grip = this.root.querySelector('.dlg-grip') as HTMLElement;
    grip.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      // #ui is zoomed by uiScale: the pointer moves in screen pixels, the
      // height is set in layout pixels.
      const rect = this.input.getBoundingClientRect();
      const ratio = rect.height / (this.input.offsetHeight || rect.height) || 1;
      const startY = e.clientY;
      const startH = this.input.offsetHeight;
      grip.setPointerCapture(e.pointerId);
      const move = (ev: PointerEvent): void => {
        const next = Math.round(Math.min(360, Math.max(44, startH + (startY - ev.clientY) / ratio)));
        this.input.style.height = `${next}px`;
      };
      const up = (): void => {
        grip.removeEventListener('pointermove', move);
        grip.removeEventListener('pointerup', up);
        grip.removeEventListener('pointercancel', up);
        try {
          localStorage.setItem(INPUT_H_KEY, String(this.input.offsetHeight));
        } catch {
          /* storage denied — the height holds for this session only */
        }
      };
      grip.addEventListener('pointermove', move);
      grip.addEventListener('pointerup', up);
      grip.addEventListener('pointercancel', up);
    });
  }

  /** The gilt drop capital: the first letter of a line that opens on
   *  spoken words (never a beat's). */
  private dropCap(body: HTMLElement): void {
    const first = body.firstChild;
    if (!first || first.nodeType !== Node.TEXT_NODE) return;
    const txt = first.textContent ?? '';
    const m = /^(\s*)(\p{Lu}|\p{Ll})/u.exec(txt);
    if (!m) return;
    const cap = document.createElement('span');
    cap.className = 'dlg-dropcap';
    // A line that opens lower-case (a stranger's "a figure in mail…") still
    // gets a capital initial (bug inbox 10-21: a lowercase drop-cap).
    cap.textContent = m[2].toUpperCase();
    first.textContent = txt.slice(m[0].length);
    body.insertBefore(cap, first);
  }

  /** Arm a word-shaped verb (The Stage M5): the chip rides above the input,
   *  the placeholder asks for the player's own words, and the next send
   *  carries the intent to the server. */
  armIntent(i: { verb: string; label: string; event_id: string; npc_id: string }): void {
    if (this.gateway) return; // no turn at the gate to carry it (2026-11-15)
    // R4 IS LIFTED (action surfaces): a matter rides WITH body, emote, offer
    // and dress chips — the server runs the tokens first, then the matter.
    // Not with an attempt or an order (the armed-intent turn never resolves
    // those): arming the matter sets them down, with a note. A new matter
    // replaces the old one; the cap counts it as one chip.
    const clash = this.armedTokens.filter(
      (t) => t.verb === 'attempt' || t.verb === 'command' || isCouncilToken(t),
    );
    const kept = this.armedTokens.filter(
      (t) => t.verb !== 'attempt' && t.verb !== 'command' && !isCouncilToken(t),
    );
    if (kept.length + 1 > MAX_CHIPS) {
      this.showChipNote(`${MAX_CHIPS} deeds are all one turn will carry — set one down first.`);
      return;
    }
    if (clash.length) {
      this.armedTokens = kept;
      const hadCouncil = clash.some((t) => isCouncilToken(t));
      this.showChipNote(hadCouncil
        ? `The council action is set down — it cannot ride with a drama ask.`
        : `${clash.map((t) => tokenLabel(t)).join(', ')} set down — a matter cannot ride with ${
          clash.some((t) => t.verb === 'attempt') ? 'an attempt' : 'an order'}.`);
      this.refreshNudge();
    }
    this.toggleTab(null);
    this.armedIntent = i;
    this.intentRow.replaceChildren();
    const chip = document.createElement('span');
    chip.className = 'dlg-intent-chip';
    chip.textContent = `⚔ ${i.label} `;
    const x = document.createElement('button');
    x.className = 'dlg-btn dlg-intent-x';
    x.textContent = '✕';
    x.title = 'Lower the matter';
    x.addEventListener('click', () => this.disarmIntent());
    chip.appendChild(x);
    this.intentRow.appendChild(chip);
    this.intentRow.style.display = '';
    this.syncComposerChrome();
    this.input.focus();
    emitTutorialAction('parley_chip', { verb: i.verb });
    if (this.asksUp()) this.renderDrawer(); // the page's "Put to" tile shows it chosen (crime-flow G)
  }

  disarmIntent(): void {
    this.armedIntent = null;
    this.intentRow.style.display = 'none';
    this.syncComposerChrome();
    if (this.asksUp()) this.renderDrawer();
  }

  /** Put words in the player's mouth WITHOUT sending them — the valet's
   *  "What news?" and its kin prefill; the player shapes and sends. */
  prefillInput(text: string): void {
    this.input.value = text;
    this.input.focus();
    this.input.setSelectionRange(text.length, text.length);
  }

  /** The armed intent, taken and cleared — called by the send path. */
  takeIntent(): { verb: string; label: string; event_id: string; npc_id: string } | null {
    const i = this.armedIntent;
    if (i) this.disarmIntent();
    return i;
  }

  /** A deed the world truly ENACTED (The Stage) — gold, glyph-led. This is
   *  the transcript's whole teaching grammar: gold ✦ means the world moved;
   *  grey italic means it was only words. */
  addDeed(text: string): void {
    const el = document.createElement('div');
    el.className = 'dlg-narration dlg-deed dlg-deed-act';
    el.textContent = text;
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.chamber?.hear('', text, 'narration'); // the chamber's transcript follows (C5f review)
    this.noteUnread();
  }

  /** What could not be (a limit, not anyone's refusal): the turn law, full
   *  hands, a stale chip, a moment that passed. Seen, but quiet and
   *  unmarked - no ✗, which is an offer's answer. */
  addLimit(text: string): void {
    const clean = this.humanizeConfessCopy(text, text);
    const el = document.createElement('div');
    el.className = 'dlg-narration dlg-limit';
    el.textContent = clean;
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.chamber?.hear('', clean, 'narration'); // the chamber's transcript follows (C5f review)
    this.noteUnread();
  }

  /** A QUIET NOTICE: a heart moved this turn ("Rhiannon liked that"). Not a
   *  deed (nothing in the world happened), not narration (it is the box's
   *  own aside): small italic, a soft glyph, tucked under the turn it
   *  belongs to and easy to read past. A `tone` tints it a muted green
   *  (the heart warmed) or red (it cooled). */
  addNotice(text: string, tone?: 'good' | 'bad'): void {
    const t = text.trim();
    if (!t) return;
    const el = document.createElement('div');
    el.className = tone ? `dlg-notice dlg-notice-${tone}` : 'dlg-notice';
    el.textContent = t;
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.noteUnread();
  }

  /** A TESTIMONY ON THE RECORD (cases C5c): what the soul just claimed on
   *  the matter he asked about, as one dim § line under the words that made
   *  the claim (testimonyLine). Plain transcript history - it scrolls with
   *  the talk and is never a toast. */
  addTestimony(t: TurnTestimony): void {
    const line = testimonyLine(t);
    if (!line) return;
    const el = document.createElement('div');
    el.className = 'dlg-testimony';
    el.textContent = line;
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.noteUnread();
  }

  /** ONE armed deed's answer (the act-verdict lane): what the world made of
   *  a composed token. Narration-voiced — it IS stage direction — but led by
   *  a glyph that says at a glance whether it happened (✓), was refused or
   *  could not be (✗), or is still hanging in the air (…). Before this, a
   *  refused or impossible deed printed nothing and read as a dead button. */
  addVerdict(v: ActVerdict): void {
    // ✓ / ✗ belong to OFFERS alone - the other soul accepted or refused
    // (user, 2026-11-03). A deed that simply happened is a ✦ deed line; one
    // that could not be is a quiet unmarked line.
    const bare = this.humanizeConfessCopy((v.line ?? '').trim().replace(/^\*+\s*/, '').replace(/\s*\*+$/, ''));
    if (v.outcome === 'done') {
      if (bare) this.addDeed(bare);
      return;
    }
    if (v.outcome === 'impossible' || v.outcome === 'lapsed') {
      if (bare) this.addLimit(bare);
      return;
    }
    const ok = v.outcome === 'accepted';
    const no = v.outcome === 'refused';
    const glyph = ok ? '✓' : no ? '✗' : '…';
    const mod = ok ? 'dlg-verdict-ok' : no ? 'dlg-verdict-no' : 'dlg-verdict-wait';
    // The server's beat arrives asterisk-wrapped ("*Aldith holds out a
    // hand…*"); the box shows prose, never raw markdown.
    const line = bare;
    const el = document.createElement('div');
    el.className = `dlg-narration dlg-verdict ${mod}`;
    const g = document.createElement('span');
    g.className = 'dlg-verdict-glyph';
    g.textContent = glyph;
    el.appendChild(g);
    el.appendChild(document.createTextNode(' ' + line));
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    this.chamber?.hear('', `${glyph} ${line}`, 'narration'); // the chamber's transcript follows (C5f review)
    this.noteUnread();
  }

  /** A spoken line for the transcript (the bubble is the live show). */
  addSpeechLine(
    name: string,
    text: string,
    opts: {
      self?: boolean;
      whisper?: boolean;
      /** Nobody asked for this word: a cut-in ('cuts_in') or a delivered
       *  door relay ('at_the_door'). Rendered with a gold left rule and a
       *  `⟩` before the name — a marker, never a colour (colour already
       *  carries whisper and self). */
      unprompted?: 'cuts_in' | 'at_the_door';
      /** The player's own line: whom it was FOR ("You → Isabella"). */
      to?: string | null;
    } = {},
  ): void {
    const el = document.createElement('div');
    el.className =
      'dlg-line ' +
      (opts.self ? 'dlg-player' : 'dlg-npc') +
      (opts.whisper ? ' dlg-whisper' : '') +
      (opts.unprompted ? ' dlg-unprompted' : '') +
      (opts.unprompted === 'cuts_in' ? ' dlg-cutin' : '') +
      (opts.unprompted === 'at_the_door' ? ' dlg-unprompted-door' : '');
    el.innerHTML = `<span class="dlg-name"></span><span class="dlg-text"></span>`;
    const nameEl = el.querySelector('.dlg-name') as HTMLElement;
    nameEl.textContent = name;
    // THE ARROW OF ADDRESS: the lord's line says whom it was for. A span of
    // its own, so the name's own text stays the name.
    if (opts.self && opts.to) {
      const to = document.createElement('span');
      to.className = 'dlg-to-mark';
      to.textContent = ` → ${opts.to}`;
      nameEl.appendChild(to);
    }
    const body = el.querySelector('.dlg-text') as HTMLElement;
    if (opts.whisper) body.appendChild(document.createTextNode('(whispers) '));
    // Most turns arrive with narration already split off into addNarration.
    // Some do not — a scene line carried into the box, a council opening —
    // and those used to show their asterisks. Same renderer as the ear. The
    // player's own *asterisks* stay flavour: they render as beats in his
    // line, exactly as an NPC's do. The folio sets speech bare (no quotes):
    // the name above it already says who speaks.
    renderBeats(body, text, false);
    // THE GILT DROP CAPITAL on an NPC's speech — only when the line opens on
    // spoken words (a line that opens on a beat, or a whisper, keeps its
    // first letter plain).
    if (!opts.self && !opts.whisper) this.dropCap(body);
    // The moot hearing's transcript follows the court's talk (C5i) - a whisper is not the court's.
    if (!opts.whisper) this.hearing?.hear(name, text, opts.self ? 'lord' : 'speech');
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;
    if (opts.self) this.lastPlayerLineEl = el;
    if (!opts.self) this.noteUnread();
    // The chamber's transcript follows the table's talk (C5f) - a whisper is not the table's.
    if (!opts.whisper) this.chamber?.hear(name, text, opts.self ? 'lord' : 'speech');
  }

  /**
   * Replace the text of the player's last spoken transcript line in place.
   * Returns true if replaced, false otherwise.
   */
  replaceLastSelfLine(text: string, original?: string): boolean {
    if (!this.lastPlayerLineEl || !this.log.contains(this.lastPlayerLineEl)) {
      return false;
    }
    const body = this.lastPlayerLineEl.querySelector('.dlg-text') as HTMLElement | null;
    if (!body) return false;
    body.replaceChildren();
    if (this.lastPlayerLineEl.classList.contains('dlg-whisper')) {
      body.appendChild(document.createTextNode('(whispers) '));
    }
    // NEVER QUOTED. The solo scene's echo is a `dlg-deed` narration line
    // (quotes once turned "I kneel and pray" into something the lord said
    // out loud), and the folio sets spoken lines bare under their name.
    renderBeats(body, text, false);
    // ...and the chamber's transcript says what was truly said (a whisper was never its line).
    if (!this.lastPlayerLineEl.classList.contains('dlg-whisper')) this.chamber?.rewriteMine(text);
    this.lastPlayerLineEl.classList.add('dlg-edited');
    if (original) {
      this.lastPlayerLineEl.title = 'as you meant it: ' + original;
    }
    return true;
  }

  /** A line still being spoken — the transcript's half of the stream.
   *
   *  The bubble over the head fills character by character while the box sat
   *  empty until the whole turn had generated, so the log ran seconds behind
   *  the mouth. This drops in ONE provisional line, dressed as any NPC speech
   *  line, and reveals what has arrived a SECTION at a time: a part sentence
   *  is held back until its full stop lands, so the reader is never chasing
   *  a half-thought across the page.
   *
   *  It is scaffolding, not record. `end()` takes the element away again and
   *  `sayTurn` writes the canonical lines exactly as it always has — so
   *  nothing is doubled, and a stream that dies leaves no orphan behind.
   *  Callers MUST end it on every exit path; end() is safe to call twice. */
  beginLiveLine(
    name: string,
    opts: { whisper?: boolean } = {},
  ): { feed(text: string): void; rename(name: string): void; end(): void } {
    const el = document.createElement('div');
    el.className = 'dlg-line dlg-npc dlg-live' + (opts.whisper ? ' dlg-whisper' : '');
    el.innerHTML =
      '<span class="dlg-name"></span><span class="dlg-text"></span>' +
      '<span class="dlg-live-mark"></span>';
    const nameEl = el.querySelector('.dlg-name') as HTMLElement;
    const body = el.querySelector('.dlg-text') as HTMLElement;
    const mark = el.querySelector('.dlg-live-mark') as HTMLElement;
    nameEl.textContent = name;
    mark.textContent = '(still speaking…)';
    this.log.appendChild(el);
    this.log.scrollTop = this.log.scrollHeight;

    // Everything fed so far, and how much of it has been let through. A
    // section ends at a full stop, bang, question or ellipsis — with any
    // closing quote allowed to ride along — followed by a breath or by the
    // end of what has arrived. Deltas may split mid-word, so the whole
    // revealed prefix is re-rendered rather than appended to.
    // The closing asterisk of a beat counts among the marks a sentence may
    // end with: rule 1b asks for the full stop INSIDE the asterisks, so
    // "*She pauses.* Words" must reveal at the asterisk, not wait for the
    // next spoken sentence to close (Gemini review, 2026-09-17).
    const SECTION = /[.!?…]["'”’»)\]*]*(?=\s|$)/g;
    let buf = '';
    let shown = 0;
    let done = false;

    const reveal = (): void => {
      SECTION.lastIndex = shown;
      let cut = shown;
      for (let m = SECTION.exec(buf); m !== null; m = SECTION.exec(buf)) {
        cut = m.index + m[0].length;
      }
      if (cut <= shown) return;
      shown = cut;
      body.replaceChildren();
      if (opts.whisper) body.appendChild(document.createTextNode('(whispers) '));
      renderBeats(body, buf.slice(0, shown).trim(), false);
      this.log.scrollTop = this.log.scrollHeight;
    };

    return {
      feed: (text: string): void => {
        if (done) return;
        buf += text;
        reveal();
      },
      rename: (n: string): void => {
        if (done) return;
        nameEl.textContent = n;
      },
      end: (): void => {
        if (done) return;
        done = true;
        el.remove();
      },
    };
  }
}
