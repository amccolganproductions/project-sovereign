import { Vector3 } from '@babylonjs/core';
import type {
  ActVerdict,
  BackendAPI,
  BodyState,
  ChatTurnPayload,
  DiceRoll,
  DoorParleyState,
  FadeResponse,
  ComposedToken,
  PlayerActPayload,
  PreTurnPayload,
  RosterMember,
  SeekerAtCourt,
  TurnAction,
  TurnDeed,
  TurnVerb,
} from '../net/BackendAPI';
import type { PagePicker } from '../ui/PagePicker';
import type { UIOverlay } from '../ui/UIOverlay';
import { emoteWordIn, stripBrackets } from '../render/wisps';
import { cleanSpeech, splitUtterance } from '../sim/speech';
import { announceTimeAdvance } from './timeBus';
import { followMode } from './followMode';
import { cinematicCamera } from './cinematicCamera';
import { railMenuItems, releaseFollow } from './npcMenu';
import { isUnidentified, setDoorPartner, TOO_DARK_TO_MAKE_OUT } from './darkSight';
import { settings } from './settings';
import { isCouncilToken, type CouncilAct } from '../ui/folioDeeds';

/** The one dice readout — parley turns and solo deeds share it. Diegetic by
 *  default: numbers appear only under the showRolls/debug gate. */
export function narrateRoll(ui: UIOverlay, roll: DiceRoll | null | undefined): void {
  if (!(settings.current.showRolls || settings.current.debugDossier) || !roll) return;
  const sign = roll.mod >= 0 ? `+${roll.mod}` : `${roll.mod}`;
  // The itemised ledger (condition cards, stress, mood, traits), zero
  // entries left out so the line stays short on a clean roll.
  const parts = (roll.breakdown ?? [])
    .filter((p) => p && p.mod !== 0)
    .map((p) => `${p.name} ${p.mod > 0 ? '+' : ''}${p.mod}`);
  const ledger = parts.length ? ` [${parts.join(', ')}]` : '';
  ui.dialogue.addNarration(
    `🎲 ${roll.ctype} (${roll.tier.replace('_', ' ')}) — rolled ${roll.roll} ${sign}${ledger} vs DC ${roll.dc} → ${roll.band.replace('_', ' ')}`,
  );
}

/**
 * THE LORD'S OWN BARS, wherever they ride home.
 *
 * Six endpoints hang `needs` on their reply (chat, the deed, end-scene, the
 * room walk, a tick and the idle drip) and every one of them goes through
 * here, so the strip and the editor's warning can never disagree about the
 * same body. The three states are DIFFERENT and the difference is
 * load-bearing:
 *
 *   undefined  the server said nothing about the bars — leave the strip
 *              exactly as it stands (a reply shape that predates this).
 *   null       the bars are not live in this world — hide the strip.
 *   payload    repaint, and arm or disarm the warning over the pen.
 *
 * The work itself is UIOverlay.applyNeeds; this is the name the core layer
 * and the tiers reach for, beside narrateRoll.
 */
export function applyNeeds(ui: UIOverlay, r: unknown): void {
  ui.applyNeeds(r);
}

/**
 * The ONE parley loop (the global parley system): every tier speaks through
 * this flow — interior halls, settlement streets, the road column. A tier
 * provides only its stagecraft (bubble anchors, wisp stage directions, what
 * happens when the column slides on); everything conversational lives here:
 *
 *  - streamed speech (SSE deltas into a growing bubble, everywhere),
 *  - the transcript's narration/spoken split,
 *  - the clock — talk costs minutes, billed server-side by the LENGTH of the
 *    exchange, and announced here so the world visibly ticks on around you,
 *  - dice readouts, drama-verb chips, the backend-synced whisper state,
 *  - the farewell close and the dossier drill-down.
 */

export type ParleyTurn = NonNullable<ChatTurnPayload['turn']>;

export interface ParleyHooks {
  /** The player's transcript label ("You", or their name when known). */
  playerName(): string;
  /** Frame-read bubble anchor over the player's wisp; null → floats. */
  playerAnchor(): Vector3 | null;
  /** Bubble-anchor factory over an NPC wisp; null → the bubble floats. */
  npcAnchor(cid: string): (() => Vector3 | null) | null;
  /** Second-chance speaker→wisp resolution when winner_id is absent. */
  cidByName?(name: string): string | null;
  /** A soul OUTSIDE the talk, named as the lord knows them (the tier's roster name, masked
   *  server-side), or null when the tier has no name for them. The `actions` carry true names,
   *  so the box names a target only from its own roster: a known bystander read "someone". */
  nameOf?(cid: string): string | null;
  /** Stage directions: mood/emote/movement for the speaker's wisp. */
  onTurn?(turn: ParleyTurn): void;
  /** The player's line is going out NOW (body authority P2b): the tier
   *  stamps the bodies its turn may move, so a body read asked before the
   *  line and answered after it is not applied over the turn. */
  onLineSent?(): void;
  /** A talk across a door (doors epic WP5): the door's state after a turn
   *  (null when it no longer stands between them). The chip row is re-read
   *  (standingChips) right after, so the door's chips follow it. */
  onDoorParley?(dp: DoorParleyState | null): void;
  /** Stage a contact block that arrived OUTSIDE a turn (the accept chip's
   *  deed) — the tier plays approach/face/emote exactly as for a turn's. */
  onContact?(c: NonNullable<ParleyTurn['contact']>): void;
  /** A held joint pose entered this turn: set BOTH bodies' postures and
   *  hold the pair (the pose epic). */
  onPoseEngaged?(p: NonNullable<ParleyTurn['pose_engaged']>): void;
  /** A held pose broken this turn: release both bodies to stand. */
  onPoseBroken?(p: NonNullable<ParleyTurn['pose_broken']>): void;
  /** THE POST-TURN BODY STATE (bed-council BA1, db/pose_churn): the turn's
   *  churn in the order the server did it, then every body it touched as
   *  the books have it. Supersedes the two hooks above when sent. */
  onBodyState?(bs: BodyState): void;
  /** An hour faded (fade_flow): the room is re-read - the server redressed
   *  her, and she must be drawn dressed (rev_bed R12.2). */
  onFaded?(): void;
  /** WALK TOGETHER: the turn's verdict on the lord's own walk - perform
   *  exactly what the armed Walk chip stood for (walking is a chip in a
   *  talk; nothing moved until now). */
  onWalkSelf?(w: NonNullable<ParleyTurn['walk_self']>): void;
  /** An accepted walk offer: walk to the place, the partner locked at his
   *  side. A decline sends neither field - nothing moves. */
  onWalkTogether?(w: NonNullable<ParleyTurn['walk_together']>): void;
  /** The turn moved nobody and left no walk offer pending (declined, lapsed, impossible): the
   *  tier's walk gate drops what the sent Walk chip was for (core/walkGate clearPending). */
  onWalkResolved?(): void;
  /** ONE armed deed's answer (the act-verdict lane), as the transcript
   *  prints it. The tier's business here is the REFUSAL: a `refused` or
   *  `impossible` verdict whose `refuser_cid` names a body in the scene
   *  plays that body's refusal, so a deed that did not happen is seen and
   *  not merely read. `accepted` and `done` stage nothing — pose_engaged
   *  and player_contact already staged them, and staging twice reads as a
   *  stutter. A `refuser_cid` of null belongs to no one body: play nothing. */
  onVerdict?(v: ActVerdict): void;
  /** The player's typed line truly enacted a deed (The Stage) — stage it:
   *  walk the wisp to the claimed furnishing, release on a stand. */
  onPlayerAct?(act: PlayerActPayload): void;
  /** The player's own *beat* named an emote ("*she smiles*", "[nod]") —
   *  play it on THEIR body: the player's prose moves the player too. */
  onPlayerBeat?(word: string): void;
  /** Ride & talk: the column moved under the words (road tier). */
  onRide?(ride: NonNullable<ChatTurnPayload['journey_ride']>): void;
  /** The parley closed — farewell, settle-out, or Take Leave. Tier cleanup. */
  onEnded(): void;
  /** Speech bubbles over the speakers (off for the road column). */
  bubbles?: boolean;
  /** Chips that stand for the whole talk (a toll keeper's "Hand over the
   *  toll", Atlas phase 4c): read afresh whenever the loop sets the chip
   *  row — after each turn and beside any momentary offer — so the context
   *  that owns them decides when they show and when they go. */
  standingChips?(): { label: string; onPick: () => void }[];
  /** Souls walking arm-in-arm / hand-in-hand with the lord right now (AFK-1129):
   *  a second soul's 'Go with' must not compete with that walk. */
  walkingHoldCids?(): string[];
  /** Narration when nobody has more to say. */
  settledLine?: string;
  /** Narration when the mind engine fails a turn. */
  errorLine?: string;
  /** Opening prompt; omit for the default, false for none (mid-scene). */
  greeting?: string | false;
  /** This box is picking up a conversation the SERVER already opened (a
   *  scene join, a solo scene that turned into a parley, an approach the
   *  server staged). Such a call must NOT close the live parley — it IS the
   *  live parley. Everything else is a NEW conversation and closes the old
   *  one first; see the note on openParley. */
  continuesScene?: boolean;
}

// ---------------------------------------------------------------------------
// THE NPC'S ACTS, AND THE MOVEMENT OF HER HEART (the turn's `actions`)
// ---------------------------------------------------------------------------
//
// A turn's `actions` is the server's account of what the speaker's acts and
// feelings did. Most of it already reaches the transcript by another road —
// a pose, a door, a turn-away, a settled handshake, a drink and a gift all
// come back as the payload's `deeds` (✦), the offer banner and the verdict
// lane — and is NOT read again here, or every line would print twice. What
// no other road carries is shown here, worded from the NPC's side:
//
//   emote    a flourish: a bow, a gaze, a smile          (the table below)
//   station  she crosses to someone / withdraws to the door
//   contact  a touch or a blow — unless the minor fence dropped it
//   follow / lead   only when the payload confirms it (`tails`, `lead_request`)
//   stat     a heart moving — a quiet notice, and the parting tally
//
// All of it is narration/UI text and may be fixed: none of it is a soul's
// spoken voice.

/** emote verb -> its phrase after the speaker's name: `bare` alone, `at`
 *  when someone is aimed at ("bows to you"). A verb without `at` drops its
 *  target ("sits"). Mirrors backend dialogue_actions._EMOTES. */
const EMOTE_PHRASES: Record<string, { bare: string; at?: string }> = {
  shy: { bare: 'looks shyly away', at: 'looks shyly at' },
  nervous: { bare: 'grows nervous' },
  fidget: { bare: 'fidgets' },
  tremble: { bare: 'trembles' },
  shiver: { bare: 'shivers' },
  weep: { bare: 'weeps' },
  sob: { bare: 'sobs' },
  laugh: { bare: 'laughs', at: 'laughs at' },
  chuckle: { bare: 'chuckles', at: 'chuckles at' },
  giggle: { bare: 'giggles', at: 'giggles at' },
  nod: { bare: 'nods', at: 'nods to' },
  wink: { bare: 'winks', at: 'winks at' },
  agree: { bare: 'nods in agreement', at: 'nods in agreement with' },
  shake: { bare: 'shakes their head' },
  refuse: { bare: 'shakes their head' },
  deny: { bare: 'shakes their head' },
  flinch: { bare: 'flinches', at: 'flinches from' },
  recoil: { bare: 'recoils', at: 'recoils from' },
  wince: { bare: 'winces' },
  gasp: { bare: 'gasps' },
  startle: { bare: 'starts' },
  proud: { bare: 'draws up proudly' },
  brighten: { bare: 'brightens' },
  beam: { bare: 'beams', at: 'beams at' },
  perk: { bare: 'perks up' },
  bristle: { bare: 'bristles', at: 'bristles at' },
  sigh: { bare: 'sighs' },
  slump: { bare: 'slumps' },
  wilt: { bare: 'wilts' },
  weary: { bare: 'looks weary' },
  bow: { bare: 'bows', at: 'bows to' },
  kneel: { bare: 'kneels', at: 'kneels before' },
  curtsey: { bare: 'curtseys', at: 'curtseys to' },
  curtsy: { bare: 'curtseys', at: 'curtseys to' },
  sit: { bare: 'sits' },
  stand: { bare: 'stands' },
  rise: { bare: 'rises' },
  gaze: { bare: 'gazes', at: 'gazes at' },
  smile: { bare: 'smiles', at: 'smiles at' },
  frown: { bare: 'frowns', at: 'frowns at' },
  glare: { bare: 'glares', at: 'glares at' },
  stare: { bare: 'stares', at: 'stares at' },
  blush: { bare: 'blushes' },
  pale: { bare: 'pales' },
  grin: { bare: 'grins', at: 'grins at' },
  scowl: { bare: 'scowls', at: 'scowls at' },
  pout: { bare: 'pouts' },
  sniff: { bare: 'sniffs', at: 'sniffs at' },
  shrug: { bare: 'shrugs' },
  stomp: { bare: 'stomps' },
  fume: { bare: 'fumes' },
  embrace: { bare: 'opens their arms', at: 'embraces' },
  hug: { bare: 'opens their arms', at: 'hugs' },
  dance: { bare: 'dances', at: 'dances with' },
  stretch: { bare: 'stretches' },
};

/** contact verb -> "touches" (the direct object follows: "slaps you"). */
const CONTACT_PHRASES: Record<string, string> = {
  touch: 'touches',
  kiss: 'kisses',
  stroke: 'strokes',
  caress: 'caresses',
  peck: 'kisses',
  punch: 'punches',
  slap: 'slaps',
  shove: 'shoves',
  kick: 'kicks',
  push: 'pushes',
};

/** What follows the direct object: "kisses you lightly on the cheek" (a
 *  peck; the server words its record line the same way). */
const CONTACT_TAILS: Record<string, string> = {
  peck: ' lightly on the cheek',
};

/** stat -> the notice, [toward you, toward another soul]; `{X}` is the soul
 *  whose heart moved, `{Y}` the one it moved toward. Stress is the soul's
 *  own and has only the first form. */
/** The event a town scene listens for when a soul has just TOLD the lord the way (Q2). */
export const PLACE_LEARNED_EVENT = 'sovereign:place-learned';

/** ASK THE WAY (Q2): a resident's accepting answer taught him a place this turn. The town scene
 *  marks it known at once, so its label and its line in the places card appear as the words are
 *  said. No toast, no narration of our own: the soul's reply IS the news. */
function announceLearnedPlace(turn: ParleyTurn | null | undefined): void {
  const lp = turn?.learned_place;
  if (!lp || !lp.settlement_id || !Number.isInteger(lp.lot) || lp.lot < 0) return;
  window.dispatchEvent(new CustomEvent(PLACE_LEARNED_EVENT, {
    detail: { settlement_id: lp.settlement_id, lot: lp.lot },
  }));
}

/** bf1105: the debug notices (a conception) show with Show rolls or the debug dossier. */
function debugConceivedOn(): boolean {
  return !!(settings.current.showRolls || settings.current.debugDossier);
}

/** bf1107 A-CONCEIVE-2: the roll's debug line either way. The server now
 *  sends {attempted, conceived, name} on every roll; an older one sent the
 *  object ({mother, name}) only when a child was got, so a truthy object with
 *  no `conceived` key still means conceived. A failed roll said nothing, and
 *  the player could not tell a roll that failed from one that never ran. */
function conceivedNotice(dc: unknown): string | null {
  if (!dc || typeof dc !== 'object') return null;
  const d = dc as { attempted?: boolean; conceived?: boolean; name?: string | null };
  if (d.attempted === false) return null;
  const got = typeof d.conceived === 'boolean' ? d.conceived : true;
  return got
    ? `[debug: conceived - ${d.name || 'she'} is with child]`
    : '[debug: no child came of it]';
}

const FEELING_TEXT: Record<string, { up: [string, string]; down: [string, string] }> = {
  opinion: {
    up: ['{X} liked that', '{X} warms to {Y}'],
    down: ['{X} disliked that', '{X} cools toward {Y}'],
  },
  trust: {
    up: ['{X} trusts you a little more', '{X} trusts {Y} a little more'],
    down: ['{X} trusts you a little less', '{X} trusts {Y} a little less'],
  },
  fear: {
    up: ['{X} grows warier of you', '{X} grows warier of {Y}'],
    down: ['{X} is less afraid of you', '{X} is less afraid of {Y}'],
  },
  attraction: {
    up: ['{X} is drawn to you', '{X} is drawn to {Y}'],
    down: ['{X} is put off', '{X} is put off by {Y}'],
  },
  esteem: {
    up: ['{X} thinks better of you', '{X} thinks better of {Y}'],
    down: ['{X} thinks less of you', '{X} thinks less of {Y}'],
  },
  stress: {
    up: ['{X} is more strained', '{X} is more strained'],
    down: ['{X} eases a little', '{X} eases a little'],
  },
};

/** The order a soul's changes read in the parting summary. */
const FEELING_ORDER = ['opinion', 'trust', 'esteem', 'fear', 'attraction', 'stress'];

/** Who an act or a feeling is aimed at, as the box may say it: the lord
 *  himself, a soul the box has a shown name for, or no one it can name. */
interface Aim {
  you: boolean;
  name: string | null;
}
type AimFn = (cid: string | null | undefined, text: string | null | undefined) => Aim;

/** What a turn's payload adds to its `turn` for these lines. */
interface TurnTrim {
  roster?: RosterMember[] | null;
  lead_request?: { cid: string; name: string; answers_request?: boolean } | null;
  tails?: { id: string; name: string }[] | null;
}

/** The longest free gaze target the deed line prints (characters). */
const GAZE_FREE_MAX = 60;

/** A GAZE's free target (a furnishing, or plain words such as "the
 *  treeline"), as the deed line may print it: only when the server's own
 *  action row flags it `free` (not a person), trimmed, whitespace collapsed,
 *  capped. Every other emote keeps aim()'s "never passed through raw" rule. */
function gazeFreeText(a: TurnAction | null | undefined): string | null {
  if (!a || a.free !== true || typeof a.target !== 'string') return null;
  const t = a.target.replace(/\s+/g, ' ').trim().slice(0, GAZE_FREE_MAX).trim();
  return t || null;
}

function emoteLine(who: string, verb: string, aim: Aim, freeText: string | null = null): string {
  const p = EMOTE_PHRASES[verb];
  if (!p) return `${who}: ${verb}`;
  const to = aim.you ? 'you' : aim.name ?? (verb === 'gaze' ? freeText : null);
  return `${who} ${to && p.at ? `${p.at} ${to}` : p.bare}`;
}

/** The act lines of one NPC turn, worded from her side — see the block note
 *  above for what is, and is not, read here. Deduplicated, in the server's
 *  order. */
function npcActLines(
  who: string,
  speakerCid: string | null,
  turn: ParleyTurn,
  trim: TurnTrim,
  aim: AimFn,
): string[] {
  const out: string[] = [];
  const push = (t: string): void => {
    if (t && !out.includes(t)) out.push(t);
  };
  const actions = Array.isArray(turn.actions) ? turn.actions : [];
  let sawEmote = false;
  for (const a of actions) {
    if (!a || a.ok === false) continue;
    const verb = String(a.verb ?? '').trim().toLowerCase();
    if (!verb) continue;
    switch (a.kind) {
      case 'emote':
        sawEmote = true;
        {
          // A look the server has already said is at NO person is printed as
          // its own words: aim()'s loose name match must not run on it, or a
          // soul named "Eli" is found inside "the treeline".
          const free = verb === 'gaze' ? gazeFreeText(a) : null;
          push(emoteLine(who, verb,
            free ? { you: false, name: null } : aim(a.target_id, a.target), free));
        }
        break;
      case 'station': {
        if (verb === 'approach') {
          const at = aim(a.target_id, a.target);
          push(at.you
            ? `${who} comes over to you`
            : at.name ? `${who} goes over to ${at.name}` : `${who} crosses the room`);
        } else if (verb === 'withdraw') {
          push(`${who} withdraws to the door`);
        } else if (verb === 'linger') {
          push(`${who} lingers by the door`);
        }
        break;
      }
      case 'contact': {
        // The minor fence dropped it: nothing happened, so nothing is said.
        if (turn.contact?.barred) break;
        const phrase = CONTACT_PHRASES[verb];
        if (!phrase) break;
        const tail = CONTACT_TAILS[verb] ?? '';
        const at = aim(a.target_id, a.target);
        push(at.you
          ? `${who} ${phrase} you${tail}`
          : at.name
            ? `${who} ${phrase} ${at.name}${tail}`
            : a.violent ? `${who} lashes out` : `${who} reaches out`);
        break;
      }
      case 'follow':
        // An intention until the server confirms it: the payload's `tails`
        // names who actually trails the lord after this turn.
        if (speakerCid && Array.isArray(trim.tails)) {
          const trails = trim.tails.some((x) => x.id === speakerCid);
          if (a.value === false && !trails) push(`${who} stops following you`);
          else if (a.value !== false && trails) push(`${who} falls in behind you`);
        }
        break;
      case 'lead':
        // Likewise: `lead_request` is the server's word that the ask stands.
        if (speakerCid && trim.lead_request?.cid === speakerCid) {
          push(`${who} asks you to walk with them`);
        }
        break;
      default:
        // pose / door / face / shift / handshake / consume / bite / gold ...
        // come back as `deeds`; mood, whisper, end, invite, command, attempt
        // and stat have their own readers. Nothing to add here.
        break;
    }
  }
  // The turn's one-shot emote, for a lane that carried no `actions` entry
  // for it (a payload older than the field).
  if (!sawEmote && turn.emote) {
    const verb = turn.emote.trim().toLowerCase();
    // A free gaze prints its words only on the server's `free` flag, read
    // from a gaze row in `actions`; without one, emote_at stays unprinted.
    const freeRow = verb === 'gaze'
      ? actions.find((a) => a?.kind === 'emote'
          && String(a.verb ?? '').trim().toLowerCase() === 'gaze' && a.free === true)
      : null;
    const freeText = freeRow
      ? gazeFreeText({ ...freeRow, target: turn.emote_at ?? freeRow.target })
      : null;
    push(emoteLine(who, verb, aim(null, turn.emote_at), freeText));
  }
  return out;
}

/** One heart's movement, ready to print and to tally. */
interface FeelingNotice {
  line: string;
  stat: string;
  delta: number;
  /** Counts toward the parting summary: toward the lord, or the soul's own
   *  stress (never NPC-to-NPC). */
  forSummary: boolean;
  /** The notice's tint (user, 10-20): 'good' when the heart warmed — more
   *  liking, trust, draw or esteem, or LESS fear or strain — else 'bad'. */
  tone: 'good' | 'bad';
}

/** Stats where a rise is the bad news (fear of someone, one's own strain). */
const FEELING_RISE_IS_BAD = new Set(['fear', 'stress']);

function npcFeelings(who: string, turn: ParleyTurn, aim: AimFn): FeelingNotice[] {
  const out: FeelingNotice[] = [];
  for (const a of Array.isArray(turn.actions) ? turn.actions : []) {
    if (!a || a.kind !== 'stat' || a.ok === false) continue;
    const stat = String(a.verb ?? '').trim().toLowerCase();
    const text = FEELING_TEXT[stat];
    const delta = Math.trunc(Number(a.value));
    if (!text || !Number.isFinite(delta) || delta === 0) continue;
    const form = delta > 0 ? text.up : text.down;
    const tone = (delta > 0) !== FEELING_RISE_IS_BAD.has(stat) ? 'good' : 'bad';
    if (stat === 'stress') {
      out.push({ line: form[0].replace('{X}', who), stat, delta, forSummary: true, tone });
      continue;
    }
    // A feeling needs someone it is toward; the server always names them.
    if (!a.target_id && !(a.target ?? '').trim()) continue;
    const to = aim(a.target_id, a.target);
    out.push({
      line: (to.you ? form[0] : form[1])
        .replace('{X}', who)
        .replace('{Y}', to.name ?? 'someone'),
      stat,
      delta,
      forSummary: to.you,
      tone,
    });
  }
  return out;
}

// What moved in whose heart during the OPEN talk — summed per (soul, stat),
// toward the lord and each soul's own stress only. Module state, because a
// talk picked up mid-scene (continuesScene) is the same talk; it is emptied
// by the flush below, which runs whenever the box closes.
const partingTally = new Map<string, { name: string; stat: string; delta: number }>();

function tallyFeeling(soulKey: string, name: string, stat: string, delta: number): void {
  const k = `${soulKey}\u0000${stat}`;
  const row = partingTally.get(k);
  if (row) {
    row.delta += delta;
    row.name = name;
  } else {
    partingTally.set(k, { name, stat, delta });
  }
}

/** The parting summary — ONE toast, in the corner feed the player still sees
 *  once the box is gone ("Parting — Rhiannon: opinion ↑3, attraction ↑2;
 *  Beorhtric: trust ↓1."). Empty when nothing moved, or it all netted out. */
function flushPartingSummary(ui: UIOverlay): void {
  if (partingTally.size === 0) return;
  const rows = [...partingTally.entries()];
  partingTally.clear();
  const souls = new Map<string, { name: string; stats: Map<string, number> }>();
  for (const [k, r] of rows) {
    const key = k.slice(0, k.indexOf('\u0000'));
    let soul = souls.get(key);
    if (!soul) souls.set(key, (soul = { name: r.name, stats: new Map() }));
    soul.name = r.name;
    soul.stats.set(r.stat, (soul.stats.get(r.stat) ?? 0) + r.delta);
  }
  const parts: string[] = [];
  for (const soul of souls.values()) {
    const bits = FEELING_ORDER
      .filter((st) => (soul.stats.get(st) ?? 0) !== 0)
      .map((st) => {
        const d = soul.stats.get(st) ?? 0;
        return `${st} ${d > 0 ? '↑' : '↓'}${Math.abs(d)}`;
      });
    if (bits.length) parts.push(`${soul.name}: ${bits.join(', ')}`);
  }
  if (parts.length) ui.pushEvent(`Parting — ${parts.join('; ')}.`);
}

/** Bubble anchors sit at head height; the camera wants the body under it.
 *  Matches BUBBLE_RISE in the tiers closely enough for a framing. */
const HEAD_RISE = new Vector3(0, 1.5, 0);

// Each openParley() invalidates any prior session's in-flight turns: a stale
// reply must not write into a conversation it no longer belongs to.
let parleyEpoch = 0;

// One errand picker for the whole app, exactly as the tiers keep one: the
// spoken order and the right-click open the SAME menu (loaded on first use —
// the road column never needs it).
let parleyPagePicker: PagePicker | null = null;

// The urgent cut-in's reading beat: who_next says the winner will not wait,
// and this is how long the player gets to finish the line they are reading
// before the interruption lands. Also the re-entrancy guard — an auto-play
// fired synchronously from askWhoNext would be swallowed by the in-flight
// interject guard it is nested inside.
const AUTO_BEAT_MS = 900;
// Option B idle debounce before post-turn /api/parley/who_next fires: if the
// player immediately starts typing a reply, we cancel this timer and avoid a
// wasted 10-card look-ahead bid call; if they pause 1.5 s (or click Yield), it
// runs smoothly as before.
const WHO_NEXT_IDLE_MS = 1500;
// Two cut-ins back to back, then the floor waits for the player (or the
// button): the backstop against a table of hotheads 10-ing forever. The
// server refuses a third independently.
const MAX_UNPROMPTED_CHAIN = 2;

// The active conversation's close function. Registered by openParley so that
// EVERY way out of a parley — the tiers' Escape/Backspace handlers included —
// goes through the same path: epoch bump, server close, UI teardown. The old
// way, a tier hand-rolled ui.dialogue.close() and the server never heard: it
// kept the parley alive and the player's next line silently resurrected it.
let activeCloser: ((opts?: { serverKnows?: boolean }) => void) | null = null;

/** Close the live parley properly (server included — pass serverKnows when
 *  reacting to a close the server already made). True if one was open. */
export function closeActiveParley(opts?: { serverKnows?: boolean }): boolean {
  if (!activeCloser) {
    mapOverlayHidden = false;
    savedParleyDock = null;
    return false;
  }
  activeCloser(opts);
  return true;
}

// MAP OVERLAY FREEZE: hide a live parley visually and pause its look-ahead /
// interject pumps while the ground scene is frozen beneath the map overlay,
// without posting /api/parley/leave or losing transcript/chips/hooks.
let mapOverlayHidden = false;
let activeOverlayHide: (() => void) | null = null;
let activeOverlayRestore: (() => void) | null = null;
let savedParleyDock: { right: boolean; left: boolean } | null = null;

/** True while a live parley is hidden beneath the non-destructive map overlay. */
export function isParleyHiddenForMapOverlay(): boolean {
  return mapOverlayHidden;
}

/** Hide any live parley for the map overlay without closing `/api/parley/leave`.
 *  Returns true when an active parley was hidden. */
export function hideParleyForMapOverlay(): boolean {
  if (savedParleyDock === null) {
    const b = document.body.classList;
    savedParleyDock = {
      right: b.contains('parley-dock-right'),
      left: b.contains('parley-dock-left'),
    };
    b.remove('parley-dock-right', 'parley-dock-left');
  }
  const ae = document.activeElement;
  if (ae instanceof HTMLElement && ae.closest('.dialogue-panel, .ccw-panel, .mhw-panel, .pmw-docked')) {
    ae.blur();
  }
  if (!activeOverlayHide) return false;
  if (mapOverlayHidden) return true;
  mapOverlayHidden = true;
  activeOverlayHide();
  return true;
}

/** Restore a parley hidden for the map overlay, re-enabling camera & timers. */
export function restoreParleyFromMapOverlay(): boolean {
  const dock = savedParleyDock;
  savedParleyDock = null;
  if (dock) {
    const panel = document.querySelector<HTMLElement>('.dialogue-panel');
    if (activeCloser || (panel && panel.style.display !== 'none')) {
      if (dock.right) document.body.classList.add('parley-dock-right');
      if (dock.left) document.body.classList.add('parley-dock-left');
    }
  }
  if (!mapOverlayHidden) return false;
  mapOverlayHidden = false;
  activeOverlayRestore?.();
  return true;
}

// A TALK CARRIED THROUGH A DOOR (on-foot P1.3, review R4; the player's bug 12-02: he walked
// out of the keep with his wife on his arm, mid-talk, and the box shut while the server kept
// the talk - his next hail outdoors ran /api/parley/leave and her arm dropped). When travel
// answers parley_kept and the tier changes, SceneManager SUSPENDS the live parley before the
// old scene is disposed: the camera lets go, the hooks become a stub that touches no body of
// the dying scene, and the pen is locked while the veil is up. The new tier RESUMES it with
// its own hooks once its bodies exist. A tier that cannot talk (or never resumes it within
// SUSPEND_MAX_MS) closes it properly, server included. Registered/cleared with the closer.
let activeSuspend: (() => void) | null = null;
let activeResume: ((h: ParleyHooks) => void) | null = null;
let suspendedNpc: { id: string; name: string } | null = null;
const SUSPEND_MAX_MS = 20_000;

/** Hold the live parley across a tier switch (see activeSuspend). False when none is open. */
export function suspendParleyForSwitch(): boolean {
  if (!activeSuspend) return false;
  activeSuspend();
  return true;
}

/** The soul a suspended parley was opened on, or null when no talk waits for a tier. */
export function suspendedParley(): { id: string; name: string } | null {
  return suspendedNpc;
}

/** The new tier takes the suspended talk: its hooks from now on, the pen unlocked. */
export function resumeParleyAfterSwitch(hooks: ParleyHooks): boolean {
  if (!activeResume || !suspendedNpc) return false;
  activeResume(hooks);
  return true;
}

// The active conversation's ENDER: keeps the box open on a closing line with
// the controls greyed and an inline Leave (the 4327988 mechanism a soul's
// departure uses). The council's "Close the meeting" lands here so the lord
// reads the count the sitting was for before the box goes. Registered and
// cleared with the closer.
let activeEnder: ((line: string, serverKnows: boolean) => void) | null = null;

/** End the live parley on `line`, box still up (see activeEnder). `serverKnows`
 *  is true when the server already closed the talk (an adjourned council), so
 *  the Leave button does not post a second close. False if none was open. */
export function endActiveParley(line: string, serverKnows = true): boolean {
  if (!activeEnder) return false;
  activeEnder(line, serverKnows);
  return true;
}

// The active conversation's SAY function (the activeCloser pattern): lets a
// chip speak a canned player line through the full streaming pipeline — the
// valet epic's "What news?" rides this. Registered/cleared with the closer.
let activeSay: ((text: string) => void) | null = null;

/** Speak a line in the live parley as the player. True if one was open. */
export function sayInActiveParley(text: string): boolean {
  if (!activeSay) return false;
  activeSay(text);
  return true;
}

// The active conversation's FIRST WORD (doors epic WP5): a soul who began
// the talk herself — answered his knock, stopped him in the passage — speaks
// first, as herself, through the ordinary NPC turn (/api/parley/interject
// {opener}). Nobody's line is canned. Registered/cleared with the closer.
let activeOpener: ((cid: string, opts?: OpenerOpts) => Promise<boolean>) | null = null;

// A FADE'S QUESTION WAITING OVER A RELOAD (bed-council BC, B4.5): the server
// saved the How-far / Withdraw pick with the talk; the tier re-shows it in the
// reopened box through the talk's own banner. Registered/cleared with the closer.
let activeFadeOffer: ((c: ChatTurnPayload['fade_choice']) => void) | null = null;

/** Re-show a fade choice the server still holds in the live parley's box.
 *  False when no parley is open. */
export function offerFadeInActiveParley(c: ChatTurnPayload['fade_choice']): boolean {
  if (!activeFadeOffer || !c) return false;
  activeFadeOffer(c);
  return true;
}

/** `hold` (PLAN_opener item 8, user 11-30: "start writing the message during the
 *  walk-up"): her turn is asked at once and its reply waits on this before it is
 *  shown - the walk-up's end. Resolving false drops the reply (the event went
 *  stale: another talk, another room). */
export type OpenerOpts = {
  hold?: Promise<boolean>;
  /** A walk-up that JOINED his open box: the souls already in it, admitted to the
   *  server's circle before her first word (review C7). */
  withMembers?: string[];
  /** Filled by THIS ask (review C11: one shared flag was reset by the next queued
   *  opener before the first one's arrival read it): her first word drew its own
   *  lead chips - the arrival's own must not paint over them (N11). */
  out?: { offeredLead?: boolean };
};

/** Ask the live parley's opening soul for her first word. Resolves true when
 *  she spoke; false when no parley was open or nothing came. The pen is held
 *  (the hourglass) until she has spoken or the asking is given up. */
export function openerInActiveParley(cid: string, opts: OpenerOpts = {}): Promise<boolean> {
  if (!activeOpener) return Promise.resolve(false);
  return activeOpener(cid, opts);
}

// A BOUT AT THE TABLE (arm-wrestle offer, 2026-11-02): while two bodies
// strain, the floor is theirs. The bid round's urgent cut-in waits out the
// hold (it would otherwise land mid-bout, ~0.9 s after her accept line), and
// her word on how it went comes through openerInActiveParley when the tier
// has played the bout. Visual pacing only: nothing is decided here.
let floorHeldUntil = 0;

/** Hold the live parley's floor for `ms` from now (no auto cut-in until it
 *  passes); 0 lets it go at once. The latest call wins. */
export function holdParleyFloor(ms: number): void {
  floorHeldUntil = performance.now() + Math.max(0, ms);
}

// A TAKEN CHALLENGE'S WORDS WAIT FOR ITS BODIES (final review, 2026-11-02):
// when the lord takes a soul's challenge the bout is held before her turn is
// written, so her words already answer it - and they must not stream in
// while the two still strain. The tier hands its bout here (from the
// verdict's 'before' pass); the turn's words wait for it, never longer than
// WORDS_GATE_MAX_MS (a bout that never finishes must not swallow the reply).
let wordsGate: Promise<void> | null = null;
const WORDS_GATE_MAX_MS = 6000;

/** Make the current turn's words wait for `p` (a bout being played). */
export function holdWordsFor(p: Promise<void>): void {
  wordsGate = p;
}

async function waitWordsGate(): Promise<void> {
  const g = wordsGate;
  wordsGate = null;
  if (!g) return;
  await Promise.race([g, new Promise<void>((r) => window.setTimeout(r, WORDS_GATE_MAX_MS))]);
}

// The lord's moot (Crimes & Punishment C5a): the court's own turn door. A
// court turn is minted by /api/moot/proceed (or a doom chip's reply) and not
// by the bid round, so the tier hands the payload here to be PLAYED exactly as
// an interjected NPC turn is - the narration lines first (a soul who did not
// answer the call, the doom spoken), then the speaker's line, acts, deeds and
// roster. Registered/cleared with the closer.
export interface CourtBeat {
  spoke?: boolean;
  turn?: ChatTurnPayload['turn'];
  roster?: ChatTurnPayload['roster'];
  roster_events?: ChatTurnPayload['roster_events'];
  deeds?: ChatTurnPayload['deeds'];
  /** Fixed third-person narration, in order (nobody speaks it). */
  narrations?: string[];
  /** The beat's turn failed upstream at a cloud model (no placeholder words beside the notice). */
  llm_error?: { seq: number; reason: string } | null;
}
let activeCourtBeat: ((b: CourtBeat) => Promise<boolean>) | null = null;

/** Play one court beat in the live parley. Resolves true when a soul spoke;
 *  false when no parley was open or the beat was narration only. */
export function courtBeatInActiveParley(b: CourtBeat): Promise<boolean> {
  if (!activeCourtBeat) return Promise.resolve(false);
  return activeCourtBeat(b);
}

// A SOUL STEPPED INTO THE TALK ON A PULSE (afk-1129 rev1): a fetched soul a
// step behind the page is admitted by the server's background pump, so no
// chat turn carries her. The idle pulse hands her join line and the roster
// here, applied exactly as a turn's (the server drains each join once, so
// the line is never said twice). Registered/cleared with the closer.
let activeRosterUpdate: ((b: Pick<ChatTurnPayload, 'roster' | 'roster_events'>) => void) | null = null;

/** Apply a pulse's roster + roster_events to the live parley; false when
 *  no parley is open. */
export function rosterInActiveParley(b: Pick<ChatTurnPayload, 'roster' | 'roster_events'>): boolean {
  if (!activeRosterUpdate) return false;
  activeRosterUpdate(b);
  return true;
}

// The drama verbs' new home (The Stage M5): cached per turn, surfaced on the
// PERSON's right-click menus (wisp + rail card), never as a canned row.
let activeVerbs: TurnVerb[] = [];
let activeVerbNpc: { id: string; name: string } | null = null;
/** The soul the open parley was opened on (closeParley's deferred hail
 *  release reads it, so a re-click on her keeps her hail). */
let openParleyNpcId: string | null = null;
let activeDrama: ((v: TurnVerb) => void) | null = null;

/** The live parley's gated verbs + who they aim at, or null. */
export function parleyDramaVerbs(): {
  npc: { id: string; name: string };
  verbs: TurnVerb[];
} | null {
  if (!activeDrama || !activeVerbNpc || activeVerbs.length === 0) return null;
  return { npc: activeVerbNpc, verbs: activeVerbs };
}

/** Fire (or arm) one of the cached verbs. True if a parley was live. */
export function performParleyDramaVerb(v: TurnVerb): boolean {
  if (!activeDrama) return false;
  activeDrama(v);
  return true;
}

/**
 * Open a conversation. A NEW one closes whatever was live first — properly,
 * through activeCloser, so the server hears it.
 *
 * It did not, and that was a real trap: right-clicking a second person while
 * a parley was open bumped the epoch, wiped the transcript (DialoguePanel.open
 * clears the log) and re-titled the box — while the SERVER kept the first
 * conversation, same members, same history. The newcomer was never engaged
 * (/api/chat ignored `to_npc` while a parley had members), so the first
 * partner went on answering under the second one's name, their words streamed
 * over the wrong wisp, and the abandoned talk was never closed or reckoned.
 *
 * Mid-scene opens (`continuesScene`) are exempt: the server staged those, and
 * closing "the live parley" would close the very one being picked up.
 */
export function openParley(
  ui: UIOverlay,
  api: BackendAPI,
  npc: { id: string; name: string },
  hooks: ParleyHooks,
): void {
  if (!hooks.continuesScene) {
    closeActiveParley();
  } else if (mapOverlayHidden) {
    mapOverlayHidden = false;
    savedParleyDock = null;
  }
  openParleyNpcId = npc.id;
  if (!hooks.continuesScene) {
    // A new talk starts a new tally (the old one's close already flushed it).
    partingTally.clear();
  }
  // However the box closes — closeParley below, a tier swap, an entry event
  // re-opening it — the player is told how hearts moved. Set on every open:
  // one function, and flushing an empty tally is a no-op.
  ui.dialogue.onClosed = () => flushPartingSummary(ui);
  // A new talk opens on no one's offer (nor a councillor's urging).
  ui.dialogue.setOffer(null);
  ui.dialogue.setLeadOffer(null);
  const epoch = ++parleyEpoch;
  const stale = (): boolean => epoch !== parleyEpoch;
  const bubbles = hooks.bubbles !== false;
  let busy = false;
  let closeTimer: number | null = null;
  let endedServerKnows: boolean | null = null;
  // The place an accepted walk-together is under way to (the server keeps the
  // same record, idle_engine.player_walk); a second offer of it is dropped
  // (bug 20261120-223806). Per session, so a closed talk forgets it.
  let walkingTo: string | null = null;
  // The walk ends with whatever ends it: a walking hold that breaks, the
  // lord's own posture act, his arrival (sovereign:room-entered, from the
  // interior tier). Else a later offer of the same place is swallowed
  // (review Neon 6 / Carbon 5, bug 20261120-223806).
  const breakPose = (p: NonNullable<ParleyTurn['pose_broken']>): void => {
    walkingTo = null;
    hooks.onPoseBroken?.(p);
  };
  /** A turn's bodies, by ONE door (bed-council BA1): the ordered body_state
   *  when the server sent one, else the two legacy slots - engage ahead of
   *  the break, as they always ran (freshHold shields a hold that turn began). */
  const applyChurn = (src: {
    body_state?: BodyState | null;
    pose_engaged?: ParleyTurn['pose_engaged'];
    pose_broken?: ParleyTurn['pose_broken'];
  } | null | undefined): void => {
    if (!src) return;
    const bs = src.body_state;
    if (bs && hooks.onBodyState) {
      if (bs.churn.some((c) => c.broken)) walkingTo = null;
      hooks.onBodyState(bs);
      return;
    }
    if (src.pose_engaged) hooks.onPoseEngaged?.(src.pose_engaged);
    if (src.pose_broken) breakPose(src.pose_broken);
  };
  // Who is in the box right now — kept for the fetch picker, which offers the
  // souls at hand before your wider circles.
  let lastRoster: RosterMember[] = [];

  // --- the conversation camera -------------------------------------------
  //
  // Right after the epoch bump, because this is the moment the conversation
  // becomes THE conversation. The framing is a closure re-read every update
  // rather than a pair of points sampled now: the anchors move (a
  // walk-and-talk is a conversation on the hoof), and a framing frozen at
  // hello would be aimed at where they used to be standing.
  //
  // The road column returns null from both anchors and sets bubbles:false —
  // there are no wisps out there to frame — so this no-ops there by
  // construction rather than by a tier check.
  //
  // The CURRENT hooks' anchors, read each frame (R4): a talk carried through a
  // door is framed over the new tier's bodies, never the disposed tier's
  // (the factory is re-asked only when the hooks change).
  let spotOf: ParleyHooks | null = null;
  let npcSpot: (() => Vector3 | null) | null = null;
  const spotNow = (): (() => Vector3 | null) | null => {
    if (spotOf !== hooks) {
      spotOf = hooks;
      npcSpot = hooks.npcAnchor(npc.id);
    }
    return npcSpot;
  };
  const beginCamera = (): void => {
    cinematicCamera.begin(
      bubbles && spotNow()
        ? () => {
            const a = hooks.playerAnchor();
            const b = spotNow()?.() ?? null;
            // The anchors sit at head height for the bubbles; the CAMERA wants
            // the bodies, or a two-shot frames two hats.
            return a && b ? { a: a.subtract(HEAD_RISE), b: b.subtract(HEAD_RISE) } : null;
          }
        : null,
    );
  };
  beginCamera();
  // Carried across a tier switch: the talk's own state (see activeSuspend).
  let suspended = false;
  let suspendGuard: number | undefined;
  // cinematicCamera ends every framing on 'sovereign:tier' (its own listener, registered
  // first); a talk the new tier already resumed is framed again right after it.
  const onTierLanded = (): void => {
    if (!suspended && !mapOverlayHidden && !stale()) beginCamera();
  };
  window.addEventListener('sovereign:tier', onTierLanded);

  const applyClock = (t: { current_date?: string; current_time?: string }): void => {
    if (t.current_date && t.current_time) {
      ui.setClock(t.current_date, t.current_time);
      announceTimeAdvance({ date: t.current_date, time: t.current_time });
    }
  };

  // The held look-ahead, debounced on composer idle (Option B). Declared above
  // closeParley / probeInterject / send so every exit and turn cancels cleanly.
  let whoNextSeq = 0;
  let whoNextScheduleGen = 0;
  let whoNextTimer: number | null = null;
  let autoCutInTimer: number | null = null;
  let whoNextInFlight = false;
  let whoNextPausedForOverlay = false;
  let carriedOrderPending = false;
  const cancelWhoNext = (invalidateInFlight = false): void => {
    whoNextScheduleGen++;
    if (whoNextTimer !== null) { window.clearTimeout(whoNextTimer); whoNextTimer = null; }
    if (autoCutInTimer !== null) { window.clearTimeout(autoCutInTimer); autoCutInTimer = null; }
    if (invalidateInFlight) whoNextSeq++;
  };

  const closeParley = (opts: { serverKnows?: boolean } = {}): void => {
    const serverKnows = opts.serverKnows ?? (endedServerKnows ?? false);
    endedServerKnows = null;
    walkingTo = null;
    // review Neon diff2 #12: the room-entered listener dies with the parley,
    // not at the next room entry after it.
    window.removeEventListener('sovereign:room-entered', onRoomEntered);
    window.removeEventListener('sovereign:tier', onTierLanded);
    // A talk closed while carried through a door (the new tier failed, could not talk, or
    // never took it): nothing of it waits for a tier any more.
    suspended = false;
    suspendedNpc = null;
    mapOverlayHidden = false;
    savedParleyDock = null;
    whoNextPausedForOverlay = false;
    carriedOrderPending = false;
    window.clearTimeout(suspendGuard);
    cancelWhoNext(true);
    if (closeTimer !== null) {
      window.clearTimeout(closeTimer);
      closeTimer = null;
    }
    // The camera first, even before the epoch bump: this is the one reliable
    // exit — all seven documented ways out of a parley funnel through here.
    // hooks.onEnded() is NOT that: it is tier-owned, and the road tier passes
    // `() => undefined`.
    cinematicCamera.end();
    // Epoch first: a reply still in flight must not paint a bubble over a
    // conversation the player has already left.
    parleyEpoch++;
    // A bout's held floor and its words gate die with the talk.
    floorHeldUntil = 0;
    wordsGate = null;
    activeCloser = null;
    activeEnder = null;
    activeSay = null;
    activeOpener = null;
    activeFadeOffer = null;
    activeCourtBeat = null;
    activeRosterUpdate = null;
    activeSuspend = null;
    activeResume = null;
    activeOverlayHide = null;
    activeOverlayRestore = null;
    activeDrama = null;
    activeVerbs = [];
    activeVerbNpc = null;
    ui.dialogue.setDramaVerbs([], null);
    stopDoorProbe();
    // The soul behind the door is no longer behind a door we talk through.
    setDoorPartner(null);
    // A seeker's chips belong to the talk he was in (tagged groups outlive
    // a setChips, so the close must take them).
    ui.dialogue.clearTaggedChips('seeker');
    ui.dialogue.close();
    if (bubbles) ui.bubbles.clear();
    // Taking leave of a parley ends any live follow/lead (Phase 2 FIX 3).
    // The UI has a separate minimise button to hide the box while walking;
    // 'take leave' or closing the conversation is an unambiguous farewell.
    followMode.stop('leave');
    // A BOX CLOSED UNSPOKEN LETS HER GO (bugs-1130 review, Neon #2): the hail
    // post_parley_warm took outlives a talk she never joined (she becomes a
    // member only with his first line), and _box_holds_lord then held every
    // walk-up in that room back for its 240 s. The server ignores a soul who
    // did join (post_parley_release_hail: not in active_parley_members).
    // Deferred, and skipped if the box has been opened on her again
    // meanwhile: a re-click's warm and this release must not race.
    const relId = npc.id;
    if (openParleyNpcId === relId) openParleyNpcId = null;
    if (relId) {
      window.setTimeout(() => {
        if (openParleyNpcId !== relId) {
          void api.parleyReleaseHail(relId).catch(() => undefined);
        }
      }, 1500);
    }
    // Tell the server — unless this close is REACTING to a server-decided
    // end ([farewell], settle), where the state is already clear.
    if (!serverKnows) {
      // The roster refresh onEnded fires must land AFTER the server has
      // released the door lingerers and stepped their walks (a GET that
      // overlapped the POST read the page still in the room and blinked him
      // back to a corner). The hook runs whether or not the server answered.
      api.parleyLeave()
        .then((left) => {
          // A SITTING IS NOT ENDED BY ITS LORD RISING. Take Leave at a council
          // only excuses him — the register stays live and the table sits on —
          // and a lord who pressed it believing it closed the meeting must be
          // told it did not. Fixed UI text; nobody's voice.
          if (left?.council_continues) {
            ui.pushEvent(
              '(The council sits on without you. Close council ends it.)',
            );
          }
          // bf1105 (debug): the box is closing - a child got by the coupling the close ended goes
          // to the event log
          const leftNote = debugConceivedOn() ? conceivedNotice(left?.debug_conceived) : null;
          if (leftNote) ui.pushEvent(leftNote);
        })
        .catch((err) => {
          console.error('[parley] server close failed (state may linger):', err);
        })
        .finally(() => hooks.onEnded());
      return;
    }
    hooks.onEnded();
  };
  activeCloser = closeParley;
  activeSay = (text: string) => send(text, false, null);
  // The door hand-off (R4). Suspend: the old tier's hooks go BEFORE its scene is disposed -
  // a stub that names the lord as he was named and touches no body - the camera lets go,
  // the bid round's look-ahead is dropped (no line lands over the veil) and the pen waits.
  activeSuspend = (): void => {
    if (suspended) return;
    suspended = true;
    suspendedNpc = npc;
    const named = hooks.playerName();
    hooks = {
      playerName: () => named,
      playerAnchor: () => null,
      npcAnchor: () => null,
      onEnded: () => undefined,
    };
    cancelWhoNext(true);
    cinematicCamera.end();
    ui.dialogue.setSwitchLock(true);
    window.clearTimeout(suspendGuard);
    suspendGuard = window.setTimeout(() => {
      if (!suspended || stale()) return;
      console.warn('[parley] no tier took the carried talk: closing it');
      closeParley();
    }, SUSPEND_MAX_MS);
  };
  // Resume: the new tier's hooks, the camera over its bodies, the pen back (still held
  // while a reply or her first word is being written).
  activeResume = (h: ParleyHooks): void => {
    hooks = h;
    if (!suspended) return;
    suspended = false;
    suspendedNpc = null;
    window.clearTimeout(suspendGuard);
    ui.dialogue.setSwitchLock(false);
    if (busy || openerInFlight) ui.dialogue.setBusy(true);
    beginCamera();
  };
  activeOverlayHide = (): void => {
    if (whoNextTimer !== null || autoCutInTimer !== null || whoNextInFlight || carriedOrderPending) {
      whoNextPausedForOverlay = true;
    }
    cancelWhoNext(true);
    cinematicCamera.end();
  };
  activeOverlayRestore = (): void => {
    if (stale()) return;
    if (!suspended) beginCamera();
    const shouldResumeWhoNext = whoNextPausedForOverlay;
    whoNextPausedForOverlay = false;
    if (shouldResumeWhoNext && !busy && !interjectInFlight && !openerInFlight
        && endedServerKnows === null && !ui.dialogue.isEnded && !ui.dialogue.atGate) {
      scheduleWhoNext();
    }
  };

  /** The server or last departure ended the parley: keep the box open with
   *  controls greyed out and offer an inline button to exit. */
  const endTalk = (line: string, serverKnows: boolean): void => {
    endedServerKnows = serverKnows;
    if (closeTimer !== null) {
      window.clearTimeout(closeTimer);
      closeTimer = null;
    }
    ui.dialogue.setEnded(line, () => closeParley({ serverKnows }));
  };
  activeEnder = endTalk;

  /** Close the box after a beat. Keeps running for the settled path. */
  const scheduleClose = (serverKnows = true, readMs = 1800): void => {
    if (closeTimer !== null) window.clearTimeout(closeTimer);
    const fire = (): void => {
      closeTimer = null;
      if (stale() || !ui.dialogue.isOpen) return;
      if (ui.dialogue.isHovered() || mapOverlayHidden) {
        closeTimer = window.setTimeout(fire, 1000);
        return;
      }
      closeParley({ serverKnows });
    };
    closeTimer = window.setTimeout(fire, readMs);
  };

  // --- the NPC-turn door ---------------------------------------------------
  // Unprompted speech is the BID ROUND'S verdict now: who_next names the
  // winner and says whether they will wait, and only a raw 10 with the
  // interrupt flag plays itself (see askWhoNext). What lives here is
  // delivery: the door relay (a page with word, a seeker bursting in —
  // probed when the server's interject-ready hint says a directed line
  // waits), the yield button (deliberate), and the urgent cut-in (auto).
  // The old ambient pump — stirred by every clock tick, coin-flipped
  // server-side — is gone with the coin.
  let interjectInFlight = false;
  /** "Hold your tongue" pressed while a turn was still in flight (bf1107 leftover): played by
   *  scheduleWhoNext once that turn is done; his own line drops it (send). */
  let yieldQueued = false;
  let yieldQueuedCid: string | undefined;
  /** A yield already handed to the probe (yieldFloor): a second click on a floor button
   *  re-drawn while it is in flight is not a second yield (fix round, L1711). */
  let yieldInFlight = false;
  // A soul's FIRST WORD is being written (the opener): the box is busy and
  // his own sends wait, so no turn of his races the opening (B8 — a talk
  // opened after a fight; the same holds for every opener).
  let openerInFlight = false;
  let unpromptedChain = 0;

  /** The last opener probe failed in a way worth asking again (openerTurn). */
  let openerRetry = false;
  /** A first word was spoken into a talk that goes on: its look-ahead (and any yield queued
   *  meanwhile) runs once the last queued opener is done (activeOpener, round 3 C7). */
  const makeStreamBubble = (defaultId: string, defaultName: string) => {
    const sb: {
      h: {
        feed(d: string): void;
        end(t?: string): void;
        adopt?(id: string, name: string, anchor?: (() => Vector3 | null) | null): void;
        endLive?(): void;
      } | null;
      speaker: { id: string; name: string } | null;
      openedId: string | null;
      live: { feed(text: string): void; rename(name: string): void; end(): void } | null;
    } = { h: null, speaker: null, openedId: null, live: null };
    const endLive = (): void => {
      sb.live?.end();
      sb.live = null;
    };
    const onSpeaker = (s: { id: string; name: string }): void => {
      if (stale()) return;
      sb.speaker = s;
      if (sb.h) {
        sb.openedId = s.id;
        sb.h.adopt?.(s.id, s.name, hooks.npcAnchor(s.id));
      }
      sb.live?.rename(s.name);
    };
    const feed = (text: string): void => {
      if (!bubbles || stale()) return;
      if (!sb.h) {
        const openId = sb.speaker?.id ?? defaultId;
        const openName = sb.speaker?.name ?? defaultName;
        const raw = ui.bubbles.beginSay({
          id: openId,
          name: openName,
          text: '',
          anchor: hooks.npcAnchor(openId),
          whisper: false,
        });
        sb.openedId = openId;
        sb.live = ui.dialogue.beginLiveLine(openName);
        sb.h = {
          feed: raw.feed,
          end: raw.end,
          adopt: (id, name, anchor) => {
            sb.openedId = id;
            raw.adopt(id, name, anchor);
            sb.live?.rename(name);
          },
          endLive,
        };
      }
      sb.h.feed(text);
      sb.live?.feed(text);
    };
    const dismiss = (): void => {
      if (sb.h) ui.bubbles.dismiss(sb.openedId ?? defaultId);
    };
    return { sb, endLive, onSpeaker, feed, dismiss };
  };

  let openerWhoNextDue = false;
  const probeInterject = async (
    opts: { deliberate?: boolean; auto?: boolean; opener?: string; speaker_id?: string } & OpenerOpts = {},
  ): Promise<boolean> => {
    if (stale() || busy || interjectInFlight) {
      // A first word that found the lane taken is asked again, never dropped (review N5).
      if (opts.opener && !stale()) openerRetry = true;
      return false;
    }
    if (ui.dialogue.atGate) return false;
    cancelWhoNext(true);
    interjectInFlight = true;
    let shouldScheduleWhoNext = false;
    const stream = makeStreamBubble(npc.id, npc.name);
    let holdOk: boolean | null = opts.hold ? null : true;
    let streamDone = false;
    const heldDeltas: string[] = [];
    if (opts.hold) {
      void opts.hold.then((ok) => {
        holdOk = ok;
        if (!ok || stale() || streamDone) {
          heldDeltas.length = 0;
          return;
        }
        if (heldDeltas.length) stream.feed(heldDeltas.splice(0).join(''));
      }, () => {
        holdOk = false;
        heldDeltas.length = 0;
      });
    }
    try {
      hooks.onLineSent?.();
      const b = await api.parleyInterjectStream(
        {
          deliberate: opts.deliberate, auto: opts.auto, opener: opts.opener,
          speaker_id: opts.speaker_id,
          defer_word: opts.opener && opts.hold ? true : undefined,
          with_members: opts.opener && opts.withMembers?.length ? opts.withMembers : undefined,
        },
        (text) => {
          if (!bubbles || stale() || holdOk === false) return;
          if (holdOk === null) {
            heldDeltas.push(text);
            return;
          }
          stream.feed(text);
        },
        stream.onSpeaker,
      );
      streamDone = true;
      heldDeltas.length = 0;
      if (stale()) {
        stream.dismiss();
        return false;
      }
      if (b.spoke && opts.hold && !(await opts.hold)) {
        stream.dismiss();
        if (opts.opener && b.ended) void api.parleyOpenerShown(opts.opener, true).catch(() => undefined);
        return false;
      }
      if (stale()) {
        stream.dismiss();
        return false;
      }
      if (!b.spoke) {
        stream.dismiss();
        if (opts.opener && b.retryable) openerRetry = true;
        if (!opts.opener && b.retry_opener && activeOpener) {
          if (b.roster) applyRoster(b as unknown as ChatTurnPayload);
          void activeOpener(b.retry_opener);
        }
        if (b.settled) ui.dialogue.setNext({ settled: true, council_floor: [] });
        return false;
      }
      const hasJoin = (b.roster_events ?? []).some((ev) => ev.kind === 'joined');
      if (hasJoin) applyRoster(b as unknown as ChatTurnPayload);
      const shown = opts.opener && opts.hold && b.turn
        ? api.parleyOpenerShown(opts.opener).catch(() => undefined) : null;
      if (b.turn) await sayTurn(b.turn, stream.sb.h, !!b.llm_error?.reason);
      const shownRes = shown ? await shown : null;
      if (b.turn) showNpcActs(b.turn, b);
      showDeeds(turnDeeds(b));
      showVerdicts(b.verdicts, 'all', turnDeeds(b));
      if (b.turn) showNpcNotices(b.turn, b);
      if (b.act) enactPlayerAct(b.act);
      if (b.fade) {
        showFade(b.fade);
        applyClock(b);
        applyNeeds(ui, b);
        for (const line of b.world?.events ?? []) ui.pushEvent(line);
      }
      offerFade(b.fade_choice);
      if (!hasJoin) applyRoster(b as unknown as ChatTurnPayload);
      applyLeadStarted(b.turn);
      const leadOffered = offerLead(b.lead_request, b.turn, b.goto, b.ended);
      if (opts.opener && opts.out) opts.out.offeredLead = leadOffered;
      offerContact(b.turn);
      offerCouncilLead(b.turn);
      applyWalk(b.turn, { verdicts: b.verdicts });
      if (b.fetch_prompt) askFetchTarget(b.fetch_prompt);
      if (b.turn?.leave_room && !b.ended) {
        const name = b.turn.winner_name || npc.name;
        if (!departureNarrated(b.turn, b)) {
          ui.dialogue.addNarration(`${name} left the room.`);
        }
      }
      if (b.ended && !leadOffered) {
        const name = b.turn?.winner_name || npc.name;
        const line = b.turn?.leave_room
          ? `${name} left the room.`
          : '(The conversation draws to a close.)';
        endTalk(line, !(shown && !shownRes));
      } else if (b.turn && !b.ended) {
        carriedOrderPending = !!b.carried_order_pending;
        shouldScheduleWhoNext = true;
      } else {
        carriedOrderPending = false;
      }
      return true;
    } catch {
      stream.dismiss();
      if (opts.opener) openerRetry = true; // network: ask again
      return false;
    } finally {
      streamDone = true;
      heldDeltas.length = 0;
      stream.endLive();
      interjectInFlight = false;
      if (opts.opener) {
        if (shouldScheduleWhoNext) openerWhoNextDue = true;
      } else if (shouldScheduleWhoNext && !stale() && endedServerKnows === null) {
        scheduleWhoNext();
      } else {
        yieldQueued = false;
        yieldQueuedCid = undefined;
      }
    }
  };

  /** The yield itself: the floor to a chosen member or whoever wants it most. */
  const yieldFloor = (speakerId?: string): void => {
    yieldInFlight = true;
    void probeInterject({ deliberate: true, ...(speakerId ? { speaker_id: speakerId } : {}) }).then((spoke) => {
      yieldInFlight = false;
      if (!spoke && !stale() && !ui.dialogue.atGate) ui.dialogue.addNarration('(The moment passes; no one takes it up.)');
    });
  };
  const requestYield = (speakerId?: string): void => {
    if (yieldQueued || yieldInFlight) return;
    cancelWhoNext(true);
    const who = speakerId ? nameOf(speakerId) : null;
    ui.dialogue.addNarration(who ? `(You give ${who} the floor.)` : '(You hold your tongue.)');
    unpromptedChain = 0;
    if (busy || interjectInFlight || openerInFlight) {
      yieldQueued = true;
      yieldQueuedCid = speakerId;
      ui.dialogue.setNext(null);
      return;
    }
    yieldFloor(speakerId);
  };

  // The door relay's ear: the pulse (or a walk stride) says a directed line
  // waits, and the bare probe collects it. Off under webdriver (specs call
  // window.__sovereignInterject explicitly).
  const onDoorHint = (): void => {
    if (stale()) {
      stopDoorProbe(); // a leaked listener from an unclosed parley
      return;
    }
    if (navigator.webdriver) return;
    if (document.hidden || document.body.classList.contains('menu-open')
        || mapOverlayHidden || document.body.classList.contains('map-overlay-open')) return;
    void probeInterject();
  };

  const stopDoorProbe = (): void => {
    window.removeEventListener('sovereign:interject-ready', onDoorHint);
    if (window.__sovereignInterject) delete window.__sovereignInterject;
  };

  window.addEventListener('sovereign:interject-ready', onDoorHint);
  const onRoomEntered = (e: Event): void => {
    if (stale()) {
      window.removeEventListener('sovereign:room-entered', onRoomEntered);
      return;
    }
    if ((e as CustomEvent<{ room_id?: string }>).detail?.room_id === walkingTo) walkingTo = null;
  };
  window.addEventListener('sovereign:room-entered', onRoomEntered);
  window.__sovereignInterject = () => probeInterject({ deliberate: true });

  // A SOUL'S FIRST WORD, MADE SURE (PLAN_opener N5/N6, items 7-8; user 11-30:
  // "Just block the player from being able to speak first, just use the hour
  // glass animation that already exists"). The pen is held on the hourglass
  // from the ask to her line. A probe or a turn already in flight is waited out,
  // never a reason to drop her; a first word that did not come (the lock held,
  // the model found no words, the network) is asked again twice; after that the
  // box says so in plain narration - never words in her mouth - and the pen lifts.
  const sleep = (ms: number) => new Promise<void>((r) => window.setTimeout(r, ms));
  // ONE FIRST WORD AT A TIME (review N5/C13): two walk-ups, or a knock answered while
  // an opener is out, queue here - each waits for the one before, and the hourglass
  // lifts only when the LAST of them is done (a count, never one shared boolean).
  let openerChain: Promise<unknown> = Promise.resolve();
  let openersPending = 0;
  const openerTurn = async (cid: string, o: OpenerOpts): Promise<boolean> => {
    for (let attempt = 0; attempt < 3; attempt++) {
      for (let w = 0; w < 120 && (busy || interjectInFlight) && !stale(); w++) await sleep(250);
      if (stale()) return false;
      openerRetry = false;
      if (await probeInterject({ opener: cid, ...o })) return true;
      if (stale() || !openerRetry) return false;
      if (attempt < 2) await sleep(attempt === 0 ? 1500 : 3000);
    }
    if (!stale()) {
      const nm = lastRoster.find((m) => m.cid === cid)?.name ?? (cid === npc.id ? npc.name : null);
      ui.dialogue.addNarration(nm ? `(${nm} does not speak yet.)` : '(They do not speak yet.)');
    }
    return false;
  };
  activeOpener = (cid: string, o: OpenerOpts = {}): Promise<boolean> => {
    if (stale()) return Promise.resolve(false);
    openersPending++;
    openerInFlight = true;
    ui.dialogue.setBusy(true);
    const run = openerChain.then(() => openerTurn(cid, o)).catch(() => false);
    openerChain = run;
    return run.finally(() => {
      openersPending--;
      if (openersPending > 0) return;
      openerInFlight = false;
      if (!stale() && !busy) ui.dialogue.setBusy(false);
      // Her word stood in a talk that goes on: the look-ahead now, and with it a yield he
      // pressed while she spoke - kept, not dropped (C7). Else a queued yield has no turn left.
      const due = openerWhoNextDue;
      openerWhoNextDue = false;
      if (due && !stale() && !busy && endedServerKnows === null && !ui.dialogue.isEnded) {
        scheduleWhoNext();
      } else {
        yieldQueued = false;
      }
    });
  };

  // THE COURT'S TURN DOOR: play what /api/moot/* handed back. Narration
  // first, then the speaker - the same staging an interjected line gets.
  activeCourtBeat = async (b: CourtBeat): Promise<boolean> => {
    if (stale()) return false;
    for (const line of b.narrations ?? []) {
      const text = line.trim();
      if (text) ui.dialogue.addNarration(text);
    }
    if (!b.spoke || !b.turn) return false;
    const payload = b as unknown as ChatTurnPayload;
    await sayTurn(b.turn, null, !!b.llm_error?.reason);
    if (stale()) return true;
    showNpcActs(b.turn, b as unknown as TurnTrim);
    showDeeds(turnDeeds(payload));
    showNpcNotices(b.turn, b as unknown as TurnTrim);
    applyRoster(payload);
    if (!stale() && endedServerKnows === null) scheduleWhoNext();
    return true;
  };

  /** The roster snapshot + the churn lines (soul M2). The box shows who is
   *  in the conversation, and a departure is SEEN, not silently dropped. */
  const applyRoster = (t: ChatTurnPayload): void => {
    // A covert hand this turn (pickpocket / plant chip, action surfaces):
    // its feed lines, as the right-click crimes push theirs.
    for (const line of t.crime_events ?? []) ui.pushEvent(line);
    for (const ev of t.roster_events ?? []) {
      // SEIZED (C3): the arrest chip's own line already said the guards took
      // them; "withdraws" after it would read as if they walked off.
      if (ev.kind === 'left' && (t.verdicts ?? []).some(
        (v) => v.verb === 'arrest' && v.outcome === 'done' && v.target_cid === ev.cid)) continue;
      ui.dialogue.addNarration(
        ev.kind === 'joined'
          ? `— ${ev.name} joins the conversation.`
          : ev.kind === 'named'
            // Spoken OF, not to: they are still outside the talk, and the
            // next bidding round is theirs to take or to let pass.
            ? `— ${ev.name} glances over at the sound of their name.`
            : ev.how === 'walked_out'
              ? `— ${ev.name} takes their leave.`
              : ev.how === 'dismissed'
                ? `*${ev.name} withdraws.*`
                : ev.how === 'slain'
                  // A typed killing stroke that the engine recorded
                  // (2026-09-17): the roster loses them AFTER their last
                  // breath, and "drifts out" would be a lie.
                  ? `— ${ev.name} is dead.`
                  : `— ${ev.name} drifts out of the conversation.`,
      );
    }
    if (t.roster) {
      ui.dialogue.setRoster(t.roster, { skipChipRefresh: !!t.turn });
      lastRoster = t.roster;   // the fetch picker's "under this roof" list
    }
    // A TALK ACROSS A DOOR (WP5): the door may have moved this turn — the
    // tier updates its state and the chip row re-reads it.
    if ('door_parley' in t) {
      // Her masks (she is in the next room, never on our room's roster):
      // the rail card and the dossier door read darkSight.
      setDoorPartner(t.door_parley ?? null);
      if (hooks.onDoorParley) {
        hooks.onDoorParley(t.door_parley ?? null);
        ui.dialogue.setChips(hooks.standingChips?.() ?? []);
      }
    }
    // The last soul just slipped away and the parley stands open but empty
    // (a drift-out does not end it — the ended/settled paths close the box
    // themselves). Keep the box open read-only with an inline Leave button
    // (USER RULE) so the player can read the last line and leave when ready.
    if (
      t.roster && t.roster.length === 0 && !t.ended && !ui.dialogue.isEnded &&
      (t.roster_events ?? []).some((ev) => ev.kind === 'left')
    ) {
      const slain = (t.roster_events ?? []).find((ev) => ev.kind === 'left' && ev.how === 'slain');
      const leaver = (t.roster_events ?? []).find((ev) => ev.kind === 'left' && ev.name)?.name;
      const line = slain ? `— ${slain.name} is dead.`
        : leaver ? `${leaver} left the room.` : '— No one now remains in the talk.';
      endTalk(line, !!t.settled);
    }
    // IMMEDIATE DISMISS (leave-us outsider path): souls the lord sent away
    // this turn.  The tier's idle-pulse refresh is suppressed while dialogue
    // is open, so we fire a one-shot event that bypasses the gate.
    if (t.dismissed && t.dismissed.length > 0) {
      window.dispatchEvent(
        new CustomEvent('sovereign:dismiss', { detail: { cids: t.dismissed } }),
      );
    }
  };

  const handoffEscalatedFight = (t: ChatTurnPayload): boolean => {
    const ef = t.escalated_fight;
    if (!ef) return false;
    closeParley({ serverKnows: true });
    if ('ok' in ef) ui.fight.apply(ef);
    else if ('fight_id' in ef) {
      const me = Object.values(ef.fighters ?? {}).find((f) => f.is_player);
      ui.fight.apply({ ok: true, state: ef, lines: ef.log ?? [], ended: !!ef.ended, player_died: !!(ef.ended && me?.dead) });
    } else void ui.fight.sync();
    return true;
  };

  // The pulse's late join (afk-1129 rev1): her tile + one join line.
  activeRosterUpdate = (b) => {
    if (stale() || ui.dialogue.isEnded) return;
    applyRoster({ roster: b.roster, roster_events: b.roster_events } as ChatTurnPayload);
  };

  const showRoll = (turn: ParleyTurn): void => narrateRoll(ui, turn.roll);

  /** THE ACT-VERDICT LANE: what the world made of each armed token. An
   *  ordinary turn splits them around the reply — a refusal or an accepted
   *  offer reads AFTER the words that carry it, everything else lands before
   *  them ('before'/'after'). A turnless payload (a lull, a settle) has no
   *  words to split around and shows the lot in one place ('all').
   *
   *  Every line and every hook sits behind stale(): chatStream and sayTurn
   *  are both awaited, and a superseded or closed parley must take neither a
   *  transcript line nor a wisp gesture. */
  const showVerdicts = (
    list: ActVerdict[] | null | undefined,
    which: 'before' | 'after' | 'all',
    /** The payload's `deeds` (deed channel A2), when it carried them. The
     *  deeds are the transcript's record of every handshake answer and
     *  refusal, so a verdict whose outcome the deeds carry (accepted,
     *  refused, impossible, lapsed) — or whose words a deed already says —
     *  only STAGES (a refusal still plays on the refuser's body) and prints
     *  nothing: never both. A pending offer and a unilateral deed done have
     *  no deed of their own and still print. */
    deeds: TurnDeed[] | null = null,
  ): void => {
    const bare = (x: string): string =>
      x.trim().replace(/^\*+\s*/, '').replace(/\s*\*+$/, '').trim();
    const said = new Set((deeds ?? []).map((d) => bare(d.text ?? '')));
    for (const v of list ?? []) {
      if (!v) continue;
      // A bout the lord TOOK (her challenge) was held before her turn was
      // written: its bodies play BEFORE her words, which already answer it.
      const late = (v.outcome === 'accepted' || v.outcome === 'refused') && !v.bout?.from_take;
      if (which === 'before' && late) continue;
      if (which === 'after' && !late) continue;
      if (stale()) return;
      const carried = deeds !== null && (
        ['accepted', 'refused', 'impossible', 'lapsed'].includes(v.outcome)
        || said.has(bare(v.line ?? '')));
      if (!carried) ui.dialogue.addVerdict(v);
      hooks.onVerdict?.(v);
    }
  };

  /** THE DEEDS OF THE TURN (deed channel A2: the top-level `deeds` on
   *  every turn payload — chat, lull, settle, interject, armed intent):
   *  ✦ gold for a deed done, anyone's; ✧ rose for an offer declined. They
   *  render in the payload's own order — the lord's token deeds first,
   *  then the speaker's — after the words that carried them. `who` is a
   *  cid and the text already names everyone (masked); nothing is added. */
  const turnDeeds = (t: { deeds?: TurnDeed[] | null; turn?: { deeds?: TurnDeed[] | null } | null }):
      TurnDeed[] | null => {
    const d = t.deeds ?? t.turn?.deeds;
    return Array.isArray(d) ? d : null;
  };
  const showDeeds = (list: TurnDeed[] | null,
                     phase: 'before' | 'after' | 'all' = 'all'): void => {
    for (const d of list ?? []) {
      if (!d || stale()) continue;
      if (phase !== 'all' && (d.phase ?? 'after') !== phase) continue;
      ui.dialogue.addTurnDeed(d);
    }
  };
  // --- the NPC's acts, and the movement of her heart -----------------------
  //
  // Who the transcript may name. The server's `actions` carry TRUE names
  // (a stranger's included) and soul ids; the transcript names a soul only
  // as the box already does — the roster's shown name, or a speaker's — so a
  // soul the box has no name for reads as no one in particular.
  const knownNames = new Map<string, string>();
  knownNames.set(npc.id, npc.name);
  const nameOf = (cid: string | null | undefined): string | null => {
    if (!cid) return null;
    for (const m of ui.dialogue.members) if (m.cid === cid) return m.name;
    return knownNames.get(cid) ?? hooks.nameOf?.(cid) ?? null;
  };
  /** Is this the lord? By id when the HUD has told us who he is, else by
   *  the words the server uses for him ("player", "you", his own name). */
  const isYou = (cid: string | null | undefined, text: string | null | undefined): boolean => {
    const me = ui.hud?.playerId ?? null;
    if (cid && me) return cid === me;
    const t = (text ?? '').trim().toLowerCase();
    if (!t) return false;
    if (t === 'you' || t === 'player' || t === 'the player') return true;
    const mine = hooks.playerName().trim().toLowerCase();
    return mine !== '' && mine !== 'you' && t === mine;
  };
  const aim: AimFn = (cid, text) => {
    if (isYou(cid, text)) return { you: true, name: null };
    const byId = nameOf(cid);
    if (byId) return { you: false, name: byId };
    // A target the bracket lane named in words only: matched against the
    // names the box holds, never passed through raw.
    const t = (text ?? '').trim().toLowerCase();
    if (!cid && t) {
      const held = [...ui.dialogue.members.map((m) => m.name), ...knownNames.values()];
      const hit = held.find((n) => {
        const l = n.toLowerCase();
        return l && (l === t || (t.length >= 3 && (l.includes(t) || t.includes(l))));
      });
      if (hit) return { you: false, name: hit };
    }
    return { you: false, name: null };
  };
  /** The speaker, as sayTurn resolves him. */
  const speakerOf = (turn: ParleyTurn): { name: string; cid: string | null } => {
    const name = turn.winner_name || 'Someone';
    const cid =
      turn.winner_id ??
      hooks.cidByName?.(turn.winner_name) ??
      (turn.winner_name === npc.name ? npc.id : null);
    if (cid) knownNames.set(cid, name);
    return { name, cid };
  };
  const noteRoster = (trim: TurnTrim): void => {
    for (const r of trim.roster ?? []) if (r?.cid && r.name) knownNames.set(r.cid, r.name);
  };

  /** THE NPC'S ACTS as ✦ deed lines, the very style of the lord's own —
   *  worded from her side ("Rhiannon bows to you"). Read after her words and
   *  ahead of the server's own deeds, in the server's order. A turn with no
   *  speech still shows them: they are the turn. */
  const showNpcActs = (turn: ParleyTurn, trim: TurnTrim): void => {
    if (stale()) return;
    noteRoster(trim);
    const sp = speakerOf(turn);
    for (const line of npcActLines(sp.name, sp.cid, turn, trim, aim)) {
      if (stale()) return;
      ui.dialogue.addDeed(line);
    }
  };

  /** THE HEART'S MOVEMENT as quiet notices under the turn, each also summed
   *  into the parting tally (toward the lord, and her own stress). Last of
   *  the turn's lines: it is a footnote to everything above it. */
  const showNpcNotices = (turn: ParleyTurn, trim: TurnTrim): void => {
    if (stale()) return;
    noteRoster(trim);
    const sp = speakerOf(turn);
    for (const n of npcFeelings(sp.name, turn, aim)) {
      if (stale()) return;
      ui.dialogue.addNotice(n.line, n.tone);
      if (n.forSummary) tallyFeeling(sp.cid ?? `name:${sp.name}`, sp.name, n.stat, n.delta);
    }
  };

  /** Has a departure line already been shown for this turn? (3e guard:
   *  checks npcActLines and deeds before adding "<Name> left the room.") */
  const departureNarrated = (
    turn: ParleyTurn, trim: TurnTrim & Parameters<typeof turnDeeds>[0],
  ): boolean => {
    const sp = speakerOf(turn);
    const lines = npcActLines(sp.name, sp.cid, turn, trim, aim);
    if (lines.some((l) => /left the room|depart/i.test(l))) return true;
    const deeds = turnDeeds(trim);
    if ((deeds ?? []).some((d) => /left the room|depart/i.test(d.text ?? ''))) return true;
    return false;
  };

  /** A lull's or a settle's own pose churn: the lord's take or let_go
   *  still did its deed when nobody took the floor (A2). */
  const applyPoseChurn = (t: ChatTurnPayload): void => {
    if (stale()) return;
    applyChurn(t);
  };

  /** WALK TOGETHER: the lord's walk, performed once the line is said. The
   *  verdict rides `turn` on an ordinary or interjected turn and the payload
   *  itself on a lull / settle / armed-intent turn; take whichever is there. */
  const applyWalk = (
    src: { walk_self?: ParleyTurn['walk_self']; walk_together?: ParleyTurn['walk_together'];
           verdicts?: ActVerdict[] | null } | null | undefined,
    alt?: { walk_self?: ParleyTurn['walk_self']; walk_together?: ParleyTurn['walk_together'];
            verdicts?: ActVerdict[] | null } | null,
  ): void => {
    if (stale()) return;
    const self = src?.walk_self ?? alt?.walk_self ?? null;
    const together = src?.walk_together ?? alt?.walk_together ?? null;
    if (together) {
      walkingTo = together.place_id ?? null;
      hooks.onWalkTogether?.(together);
    } else if (self) {
      walkingTo = null;
      hooks.onWalkSelf?.(self);
    } else if (!(alt?.verdicts ?? src?.verdicts ?? []).some((v) => v.verb === 'walk' && v.outcome === 'pending')) {
      // No walk, and no walk offer still waiting on her answer (w3 review carbon-C16).
      hooks.onWalkResolved?.();
    }
  };

  /** Render one character turn into transcript + bubble, then its trimmings. */
  const sayTurn = async (
    turn: ParleyTurn,
    streamHandle: {
      feed(d: string): void;
      end(t?: string): void;
      adopt?(id: string, name: string, anchor?: (() => Vector3 | null) | null): void;
      /** Take the provisional streamed line out of the log. */
      endLive?(): void;
    } | null,
    /** The turn failed upstream at a cloud model (the payload's llm_error):
     *  LlmNotice says so, and the server's placeholder words and beat ("I
     *  cannot find my words.") are not the soul's - nothing is said beside it. */
    llmFailed = false,
  ): Promise<void> => {
    // The streamed line was scaffolding: the canonical lines are written
    // below, so the provisional one must be gone BEFORE the first of them
    // lands or the turn reads twice.
    streamHandle?.endLive?.();
    // The action field is the turn's OPENING beat — render it first and
    // bare, exactly like a woven *beat* (rule 1b already names the actor
    // in third person; a "Name — " label just doubled the name).
    // ...but it is still MODEL PROSE, and the hidden [bracket] channel leaks
    // into it like it leaks into speech ("...she can feel their presence like
    // a weight in the room. [bristle]"). Every other line in this file goes
    // through cleanSpeech; this one never did, so the bracket surfaced
    // verbatim in the log. Strip FIRST and drop a beat that was nothing but a
    // bracket — cleanSpeech falls back to the raw string when the strip
    // empties it, which would hand the bracket straight back.
    // Nobody asked for this word: a cut-in or a door delivery wears the
    // mark on every piece of the turn — the opening beat included, or an
    // interruption whose whole content is a beat reads as ordinary.
    const unprompted = turn.unprompted ?? undefined;
    // The model's private 'thought' key, debug only: it is never shown or
    // stored anywhere else, and it explains a line better than the line does.
    const thought = turn.forensics?.thought;
    if (settings.current.debugDossier && thought && thought.trim()) {
      ui.dialogue.addNarration(`[thought] ${thought.trim()}`);
    }
    // THE BEAT (deed channel): the NPC's one stage direction, flavour only
    // — the narrator's ❧ line. `action` is the same text under its old name
    // until Epic C retires it; it is the fallback, never a second line.
    const beatSrc = llmFailed ? '' : (turn.beat ?? '').trim()
      || (turn.action && turn.action !== 'Says' ? turn.action : '');
    if (beatSrc) {
      const beat = beatSrc
        .replace(/\[[^\]\n]{1,80}\]/g, '')
        .replace(/^<+\s*/, '')
        .replace(/\s*>+$/, '')
        .trim();
      if (beat) ui.dialogue.addNarration(cleanSpeech(beat), { unprompted, beat: true });
    }
    const speaker = {
      name: turn.winner_name,
      cid:
        turn.winner_id ??
        hooks.cidByName?.(turn.winner_name) ??
        (turn.winner_name === npc.name ? npc.id : null),
    };
    // The one who just spoke is the To chip's default for the next line.
    ui.dialogue.noteSpeaker(speaker.cid);
    // AND NOW ASK WHO IS NEXT, while the lord reads what is being said.
    //
    // bf1107 C-WHERE-3 ("It takes too long for this button to update"): this
    // call sat at the END of sayTurn, after `await ui.bubbles.say` — so the
    // ~10 s bid round began only once the ~10 s of bubbles had played, and the
    // yield button named the last round's soul (or nobody) for twenty seconds.
    // The turn has landed, so the server can bid the next round now; until it
    // answers the floor shows a neutral Hold-your-tongue (setNextPending), not
    // a stale name. An urgent cut-in still waits for the reading to end
    // (readingDone, in askWhoNext).
    //
    // The strip set below describes the round that produced THIS line —
    // useful for "who else wanted it", useless for "who takes the floor if I
    // stay quiet", which is the only question the yield button asks. The
    // server runs that round now and holds it, so the yield spends nothing
    // extra.
    // Show a neutral Hold-your-tongue while this turn's speech plays; callers
    // invoke scheduleWhoNext() once readingDone finishes and turn-in-flight
    // flags (busy / interjectInFlight / openerInFlight) clear so the 1.5 s
    // idle debounce never aborts mid-bubble.
    ui.dialogue.setNextPending();
    const spoken: string[] = [];
    const rawSpeech = llmFailed ? '' : (turn.speech ?? '').trim();
    const speech = rawSpeech ? cleanSpeech(rawSpeech).trim() : '';
    if (speech) {
      for (const seg of splitUtterance(speech)) {
        if (seg.kind === 'narration') {
          ui.dialogue.addNarration(seg.text, { unprompted, beat: true });
        } else {
          ui.dialogue.addSpeechLine(speaker.name, seg.text, {
            whisper: turn.whisper,
            unprompted,
          });
          spoken.push(seg.text);
        }
      }
    }
    // CASES C5c: the claim the soul made on the matter he asked of (the turn's
    // `testimony`, riding the turn as lead_offer does) - its dim record line
    // lands right under the words that made it, on every path that says a
    // turn (an ordinary reply, a cut-in, a parting line, the court's beat).
    if (turn.testimony) ui.dialogue.addTestimony(turn.testimony);
    // THE BODIES MOVE AS THE TURN LANDS (bed-council B3.5): a cut-in, an
    // opener or a yielded floor said its bubble FIRST (5-10 s, awaited
    // below) and only then staged its bodies, so she lay down long after the
    // transcript said so. Held-pose churn rides the turn (the pose epic),
    // BEFORE onTurn (body authority P2 review): pose_broken.bodies is the
    // book at the moment the hold ended, and a sit the same reply took
    // after it (turn.pose, applied by onTurn) must land last, or the break
    // lets go of the chair she is walking to. The ordered body_state does
    // this itself; the legacy slots keep engage ahead of the break.
    applyChurn(turn);
    hooks.onTurn?.(turn);
    if (streamHandle) {
      readingDone = Promise.resolve();
      // THE STREAM GUESSED THE SPEAKER; THE TURN KNOWS HIM.
      //
      // The bubble was opened on `npc` — whoever the parley was opened with —
      // because the first delta arrives before anyone has been told who won the
      // bid. The transcript below has always used `speaker`, which is why the
      // log read correctly while the bubble sat over the wrong head for every
      // turn of a council. Re-home it before the words are sealed.
      streamHandle.adopt?.(
        speaker.cid ?? `name:${speaker.name}`,
        speaker.name,
        speaker.cid ? hooks.npcAnchor(speaker.cid) : null,
      );
      if (spoken.length) {
        streamHandle.end(spoken.join(' '));
      } else {
        streamHandle.end('');
        ui.bubbles.dismiss(speaker.cid ?? `name:${speaker.name}`);
      }
    } else if (spoken.length && bubbles) {
      const reading = ui.bubbles.say({
        id: speaker.cid ?? `name:${speaker.name}`,
        name: speaker.name,
        text: spoken.join(' '),
        anchor: speaker.cid ? hooks.npcAnchor(speaker.cid) : null,
        whisper: !!turn.whisper,
        unprompted: !!unprompted,
      });
      // bf1107 C-WHERE-3: an urgent cut-in found by the early who_next waits
      // for these words to finish (askWhoNext).
      readingDone = Promise.resolve(reading).then(() => undefined, () => undefined);
      await reading;
      // Closed or replaced while the words were read: nothing more of this
      // turn is painted onto the box (bed-council B3.5).
      if (stale()) return;
    }
    // WHO ELSE WANTED THIS TURN. The bidding round has always come back on
    // the payload and has never been shown; the strip says who was claiming
    // the floor and offers to hand it to them without the player having to
    // invent a line to prompt it out of them.
    // By CID, not name: the bids are keyed by cid now, because two unmet
    // strangers can share one masked name and used to share one bid with it.
    ui.dialogue.setFloor(turn.bids ?? null, turn.winner_id ?? null, requestYield);
    showRoll(turn);
    // (The turn's bodies and stage directions were applied as it landed.)
    // The canned verb row is DEAD (The Stage M5, user-settled): the verbs
    // are cached for the right-click menus (the person's wisp, their rail
    // card) instead of squatting under the log turn after turn.
    // Realm Statecraft 3.4: the Statecraft group's chips open forms or answer
    // instruments — never a spoken verb, so never on the person's menus.
    activeVerbs = (turn.verbs ?? []).filter((v) => v.group !== 'statecraft');
    activeVerbNpc = { id: turn.winner_id ?? npc.id, name: turn.winner_name };
    // …and the folio's MATTERS tab (action surfaces): the same verbs as chips.
    ui.dialogue.setDramaVerbs(turn.verbs ?? [], activeVerbNpc);
    ui.dialogue.setChips(hooks.standingChips?.() ?? []);
    // THE LORD MAY ACCUSE (2026-10-12): what he may press, face to face, is
    // re-asked after every turn - a deed just pressed drops off the list.
    void refreshAccuse();
    // (Who is next was asked when the turn arrived — see the top of sayTurn.)
  };

  // The Accuse chip (user, 2026-10-12): the server says which deeds the lord
  // saw or was told of are pressable against a soul in this talk; the panel
  // draws "Accuse" (and, picked, one sub-chip per deed) beside the chips row.
  const refreshAccuse = async (): Promise<void> => {
    try {
      const r = await api.parleyAccusable();
      if (stale()) return;
      ui.dialogue.setAccusable(r.deeds ?? []);
    } catch {
      /* the chip is a nicety: no list, no chip */
    }
    // TELL OF A DEED (2026-10-19), on the same beat: what he knows that
    // someone here does not.
    try {
      const t = await api.parleyTellable();
      if (stale()) return;
      ui.dialogue.setTellable(t.deeds ?? []);
    } catch {
      /* an older server: no telling */
    }
    // PUT IT TO THEM, EVEN ALONE (C3): tellable is empty 1-on-1 (the one
    // listener knows his own deed); this list is not.
    try {
      const c = await api.parleyConfrontable();
      if (stale()) return;
      ui.dialogue.setConfrontable(c.deeds ?? []);
    } catch {
      /* an older server: Put it to rides tellable only */
    }
    // C7: the secrets he holds on souls here (Use what you know), and any
    // demand put to him by one of them (the Comply / Refuse pair). Read on
    // the same beat: it is also when a walk-up's demand reaches him.
    try {
      const lv = await api.parleyLeverage();
      if (stale()) return;
      ui.dialogue.setLeverage(lv);
    } catch {
      /* an older server: no blackmail in a talk */
    }
    // ...and who here carries word for him, or may be seized (chip_menu).
    if (!stale()) ui.dialogue.refreshCounterplay();
    // THE MATTERS OF THIS TALK (matters epic P5), on the same beat: what the
    // docket holds about a soul in the parley, as a chip group.
    try {
      const m = await api.parleyMatters();
      if (stale()) return;
      ui.dialogue.setMatterChips(m.matters ?? []);
    } catch {
      /* an older server, or none: no chips */
    }
    await refreshSeekerChips();
  };

  // A SEEKER AT HIS COURT, IN THE TALK (seekers epic, part S). A soul lodged
  // at the lord's court asking for a place: "Refuse service" while the offer
  // stands; once refused he asks guest-right - his own written plea, or the
  // fixed narration when none was written - and "Grant guest-right" / "Turn
  // out" answer it. A KNIGHT seeking a hall is not offered these here: his
  // offer and his plea are docket matters (knight_offer / knight_guest_right,
  // the Matters window of this same talk) and two doors onto one answer would
  // show twice. Hiring stays where it always was (the Offer chips, the council).
  // Only seekers the lord has heard of are listed (/api/player/seekers).
  const SEEKER_CHIPS = 'seeker';   // closeParley clears it by name
  const pleaShown = new Set<string>();
  let seekerBusy = false;
  const refreshSeekerChips = async (): Promise<void> => {
    let list: SeekerAtCourt[] = [];
    try {
      list = (await api.playerSeekers()).seekers ?? [];
    } catch {
      list = [];
    }
    if (stale()) return;
    const here = new Set(ui.dialogue.members.map((m) => m.cid));
    const chips: { label: string; onPick: () => void }[] = [];
    const many = list.filter((s) => here.has(s.cid) && !s.is_knight).length > 1;
    for (const s of list) {
      if (!here.has(s.cid) || s.is_knight) continue;
      const who = many ? ` (${s.name})` : '';
      if (s.asking_guest_right) {
        if (!pleaShown.has(s.cid)) {
          pleaShown.add(s.cid);
          sayPlea(s.cid, s.name, s.guest_right_plea);
        }
        chips.push(
          { label: `Grant guest-right${who}`, onPick: () => void answerGuestRight(s, true) },
          { label: `Turn out${who}`, onPick: () => void answerGuestRight(s, false) },
        );
      } else if (s.can_refuse) {
        chips.push({ label: `Refuse service${who}`, onPick: () => void refuseService(s) });
      }
    }
    if (chips.length) ui.dialogue.pushTaggedChips(SEEKER_CHIPS, chips);
    else ui.dialogue.clearTaggedChips(SEEKER_CHIPS);
  };
  /** His plea is HIS line (model-written, seekers._generate_guest_right_plea):
   *  spoken in the log and over his head. None written (no model) = the
   *  narrator says what he asks, never a line put in his mouth. */
  const sayPlea = (cid: string, name: string, plea: string): void => {
    const said = (plea ?? '').trim();
    if (said) {
      ui.dialogue.addSpeechLine(name, said);
      void ui.bubbles.say({ id: cid, name, text: said, anchor: hooks.npcAnchor(cid) });
    } else {
      ui.dialogue.addNarration(`(Refused service, ${name} asks guest-right for a night or two before taking the road.)`);
    }
  };
  const seekerFailed = (err: unknown, fallback: string): void => {
    const d = (err as { detail?: unknown })?.detail;
    ui.dialogue.addNarration(`(${typeof d === 'string' && d ? d : fallback})`);
  };
  const refuseService = async (s: SeekerAtCourt): Promise<void> => {
    if (seekerBusy || stale()) return;
    seekerBusy = true;
    ui.dialogue.clearTaggedChips(SEEKER_CHIPS);
    try {
      const r = await api.refuseSeeker(s.cid);
      if (stale()) return;
      ui.dialogue.addNarration(`(You refuse ${s.name} a place in your household.)`);
      pleaShown.add(s.cid);
      sayPlea(s.cid, s.name, r.plea ?? '');
    } catch (err) {
      if (!stale()) seekerFailed(err, 'It could not be done.');
    } finally {
      seekerBusy = false;
      if (!stale()) await refreshSeekerChips();
    }
  };
  const answerGuestRight = async (s: SeekerAtCourt, grant: boolean): Promise<void> => {
    if (seekerBusy || stale()) return;
    seekerBusy = true;
    ui.dialogue.clearTaggedChips(SEEKER_CHIPS);
    try {
      const r = await api.answerSeekerGuestRight(s.cid, grant);
      if (stale()) return;
      ui.dialogue.addNarration(
        `(${r.narration || (grant
          ? `You grant ${s.name} guest-right.`
          : `You turn ${s.name} from your gate.`)})`,
      );
    } catch (err) {
      if (!stale()) seekerFailed(err, 'It could not be done.');
    } finally {
      seekerBusy = false;
      if (!stale()) await refreshSeekerChips();
    }
  };

  /** bf1107 C-WHERE-3: the bubbles of the turn now being read. who_next is
   *  debounced on composer idle (WHO_NEXT_IDLE_MS), so its answer can arrive
   *  mid-reading; an urgent cut-in waits for this (the probe would refuse while
   *  the turn's own interject is still in flight, and the cut-in would be lost). */
  let readingDone: Promise<void> = Promise.resolve();
  const scheduleWhoNext = (): void => {
    if (mapOverlayHidden) { whoNextPausedForOverlay = true; cancelWhoNext(true); return; }
    // A yield pressed while the turn that just finished was in flight (sayTurn's floor):
    // it is answered now, once the words are read, instead of the look-ahead.
    const queuedYield = yieldQueued;
    const queuedCid = yieldQueuedCid;
    yieldQueued = false;
    yieldQueuedCid = undefined;
    cancelWhoNext(true);
    if (queuedYield) {
      void readingDone.then(() => {
        // Not at the road's gate (the journey is over), and not over a line he began
        // to type meanwhile ("…or interject: just type"): his words answer instead.
        if (mapOverlayHidden) { whoNextPausedForOverlay = true; return; }
        if (stale() || busy || interjectInFlight || openerInFlight
          || ui.dialogue.atGate || ui.dialogue.hasDraft()) return;
        yieldFloor(queuedCid);
      });
      return;
    }
    const dueOrder = carriedOrderPending;
    if (stale() || ui.dialogue.atGate || (!dueOrder && ui.dialogue.hasDraft())) return;
    const scheduledGen = whoNextScheduleGen;
    const scheduledSeq = whoNextSeq;
    void readingDone.then(() => {
      if (mapOverlayHidden) { whoNextPausedForOverlay = true; return; }
      if (
        scheduledGen !== whoNextScheduleGen
        || scheduledSeq !== whoNextSeq
        || stale()
        || ui.dialogue.atGate
        || (!dueOrder && ui.dialogue.hasDraft())
      ) {
        return;
      }
      whoNextTimer = window.setTimeout(() => {
        whoNextTimer = null;
        if (mapOverlayHidden) { whoNextPausedForOverlay = true; return; }
        if (
          scheduledGen !== whoNextScheduleGen
          || scheduledSeq !== whoNextSeq
          || stale()
          || busy
          || interjectInFlight
          || openerInFlight
          || ui.dialogue.atGate
        ) {
          return;
        }
        if (!dueOrder && ui.dialogue.hasDraft()) return;
        void askWhoNext();
      }, dueOrder ? 0 : WHO_NEXT_IDLE_MS);
    });
  };
  const askWhoNext = async (): Promise<void> => {
    const mine = ++whoNextSeq;
    whoNextInFlight = true;
    try {
      const w = await api.parleyWhoNext();
      // Superseded (another turn landed, or the player spoke) — a late answer
      // must never paint over a newer one.
      if (mine !== whoNextSeq || stale()) return;
      // bf1107 C-WHERE-3: no round run — the neutral in-flight floor goes.
      if (!w.asked) {
        carriedOrderPending = false;
        ui.dialogue.setNext(null);
        return;
      }
      if (w.settled || !w.winner_id) {
        carriedOrderPending = false;
        ui.dialogue.setNext({
          bids: w.bids,
          winner_id: w.winner_id,
          settled: w.settled,
          council_floor: w.council_floor,
        });
        return;
      }
      const isCarriedOrder = !!w.carried_order;
      if (!isCarriedOrder) carriedOrderPending = false;
      if (isCarriedOrder || (w.urgent && unpromptedChain < MAX_UNPROMPTED_CHAIN
          && performance.now() >= floorHeldUntil)) {
        // THE 10 DOES NOT WAIT. The bid round's own verdict: this soul is
        // breaking in. One reading-beat, then the cut-in plays itself —
        // marked as unprompted by the server's turn payload. The timer is
        // load-bearing: fired synchronously this would land inside the
        // in-flight guard of the very probe that must carry it.
        ui.dialogue.setNext({
          bids: w.bids,
          winner_id: w.winner_id,
          settled: w.settled,
          council_floor: w.council_floor,
        });
        void readingDone.then(() => {
          if (mine !== whoNextSeq || stale()) return;
          if (mapOverlayHidden) { whoNextPausedForOverlay = true; return; }
          if (autoCutInTimer !== null) window.clearTimeout(autoCutInTimer);
          autoCutInTimer = window.setTimeout(() => {
            autoCutInTimer = null;
            if (mine !== whoNextSeq || stale() || busy || (!isCarriedOrder && ui.dialogue.hasDraft())) return;
            if (mapOverlayHidden) { whoNextPausedForOverlay = true; return; }
            if (!isCarriedOrder && performance.now() < floorHeldUntil) return;
            if (isCarriedOrder) carriedOrderPending = false;
            void probeInterject({ auto: true }).then((spoke) => {
              if (spoke && !isCarriedOrder) unpromptedChain++;
            });
          }, AUTO_BEAT_MS);
        });
        return;
      }
      // An urgent winner past the chain cap still SHOWS as urgent — the
      // strip says they are about to cut in; the player holds the floor.
      ui.dialogue.setNext({
        name: w.winner_name ?? 'Someone',
        urgent: w.urgent,
        bids: w.bids,
        winner_id: w.winner_id,
        settled: w.settled,
        council_floor: w.council_floor,
      });
    } catch {
      /* the look-ahead is a nicety: a failure leaves the strip as it was
         (bar the neutral in-flight control, bf1107 C-WHERE-3) */
      carriedOrderPending = false;
      if (mine === whoNextSeq && !stale()) ui.dialogue.setNext(null);
    } finally {
      if (mine === whoNextSeq) whoNextInFlight = false;
    }
  };

  /** Situational one-shot OFFERS only (the world asking a momentary
   *  question — a walk invitation, a barred door): the strip appears,
   *  is answered, and vanishes. Ordinary talk never shows buttons. */
  const offerChips = (extra: { label: string; onPick: () => void }[]): void => {
    ui.dialogue.setChips([...extra, ...(hooks.standingChips?.() ?? [])]);
  };

  /** A drama verb chosen from a menu or the Matters tab. IN A PARLEY EVERY
   *  VERB ARMS (action surfaces, 2026-10-04): the intent chip waits for the
   *  player's own words and resolves at Send, inside the armed-intent turn —
   *  the once-instant ones (gaol, dismiss, spread, answer_call…) included;
   *  their resolver is unchanged, only WHEN it runs moved (the server marks
   *  them all `armed`). The instant path that posted /api/drama/act from
   *  here is gone with them; `v.armed` is no longer read. */
  const performDramaVerb = (v: TurnVerb): void => {
    ui.dialogue.armIntent({
      verb: v.verb,
      label: v.label,
      event_id: v.event_id,
      npc_id: activeVerbNpc?.id ?? npc.id,
    });
  };
  activeDrama = performDramaVerb;

  /** The NPC asked the player to walk with THEM ([follow me], S6) — the
   *  choice rides the chip row. Accepting ARMS a [follow] token in the
   *  dialogue box (the composer's pending-deed shape) and the lead lane is
   *  armed server-side with the player's next line; declining tells the
   *  server at once, so the leader doesn't stand waiting at a threshold.
   *  Crucially, neither movement nor follow starts until the player clicks. */
  // A two-body reach aimed at YOU ([hug <player>], an offered arm): the
  // player IS the reply (the pose epic) — the chips arm answer TOKENS,
  // and the next Send settles it. The offer waits exactly ONE player
  // turn server-side; unanswered, it lapses with a beat.
  // THE OFFER BANNER (the folio): Accept arms a `take` chip, Decline a
  // `decline` chip (the contract's answer tokens, target_cid = the
  // offerer); either rides the next Send like every deed.
  const offerContact = (turn: ParleyTurn | null | undefined): void => {
    const off = turn?.contact_offer;
    if (!off) return;
    if ((off.what ?? off.verb) === 'walk' && off.place_id && off.place_id === walkingTo) return;
    ui.dialogue.setOffer({
      from_cid: off.from_cid,
      from_name: off.from_name,
      what: off.what ?? off.verb,
      place_name: off.place_name ?? null,
      amount: off.amount ?? null,
      can_cover: off.can_cover ?? null,
      from_gender: off.from_gender ?? null,
    });
  };
  // A COUNCILLOR URGES A COURSE (cases C5b, propose_lead): the strip shows
  // "<name> urges: <course>" with Carry it / Set aside. The urging settles
  // nothing; a newer one replaces it, and a turn with none leaves it standing.
  const offerCouncilLead = (turn: ParleyTurn | null | undefined): void => {
    const lo = turn?.lead_offer;
    if (lo) ui.dialogue.setLeadOffer(lo);
  };

  /** FADE TO BLACK (db/fade_flow): the hour an accepted intimacy offer
   *  faded into — the divider, the passage, how it left them. */
  const showFade = (f: ChatTurnPayload['fade']): void => {
    if (!f || stale()) return;
    ui.dialogue.addFade(f);
    // AN HOUR HAS PASSED (bed-council R2): words still hanging over heads
    // were said before it - cleared (not for a fade read 'before' her reply:
    // those words come after the hour); and the room is re-read, so a soul
    // the fade redressed (fade_flow) is drawn in her clothes (R12.2).
    if (bubbles && f.phase !== 'before') ui.bubbles.clear();
    hooks.onFaded?.();
  };
  /** HIS OWN BODY, as the server enacted it (The Stage): the chat path's
   *  showAct (latched there, once per line) and an interject turn whose
   *  answered reach laid him somewhere (G#21) both play it here. */
  const enactPlayerAct = (a: PlayerActPayload): void => {
    if (stale()) return;
    if (a.refused || !a.ok) {
      ui.dialogue.addNarration(a.narration);
      return;
    }
    if (a.narration) ui.dialogue.addDeed(a.narration);
    narrateRoll(ui, a.roll);
    if (['sit', 'lie', 'kneel'].includes(a.act)) walkingTo = null; // he sat: the walk is over
    hooks.onPlayerAct?.(a);
  };
  /** The fade banner: the lord, the coupling's man, chooses how it ends.
   *  A pick answers at once through /api/parley/fade (no reply is
   *  generated — the talk picks up on his next line). */
  const runFade = (call: () => Promise<FadeResponse>): boolean => {
    // A fade is a turn of the talk: never alongside a reply or an onlooker's
    // cut-in (Argon 11-07), and the look-ahead of who speaks next is void
    // once the hour has passed, as it is when the lord speaks.
    if (stale() || busy || interjectInFlight || openerInFlight) return false;
    busy = true;
    // A fade is the lord's choice in the talk: a room read asked before it
    // never re-books the pair, and his body's answer is not stale.
    hooks.onLineSent?.();
    ui.dialogue.setNext(null);
    cancelWhoNext(true);
    ui.dialogue.setFadeBusy(true);
    ui.dialogue.setBusy(true);
    let ask: FadeResponse['fade_ask'] = null;
    void call()
      .then((r) => {
        if (stale()) return;
        if (r.fade_ask) {
          // LIE TOGETHER IS ASKED OF HER (user 11-08), never rolled: the
          // offer goes as a turn of the talk once this one is done (below).
          ask = r.fade_ask;
          return;
        }
        if (r.fade_choice) {
          offerFade(r.fade_choice);
          return;
        }
        showFade(r.fade);
        const rNote = debugConceivedOn() ? conceivedNotice(r.debug_conceived) : null;
        if (rNote) ui.dialogue.addNotice(rNote);
        applyChurn(r);
        applyClock(r);
        applyNeeds(ui, r);
        for (const line of r.world?.events ?? []) ui.pushEvent(line);
      })
      .catch(() => {
        if (!stale()) ui.dialogue.addNarration('(The moment will not fade just now.)');
      })
      .finally(() => {
        busy = false;
        // A yield queued behind the fade (busy above) is not kept for a later turn: the
        // hour passed, and the look-ahead it answered is void (fix round, L1711).
        yieldQueued = false;
        ui.dialogue.setFadeBusy(false);
        if (!stale() && !openerInFlight) ui.dialogue.setBusy(false);   // N4
        // Sent ALONE (no other armed chip rides it, so the turn law cannot
        // cap it), addressed to her; her reply answers it, and the hour
        // fades after it whatever she says (fade_flow.settle_ask). QUIET
        // (bug 11-15): he asked for the fade, so the scene is not played -
        // she answers behind it and only the hour shows.
        if (ask && !stale()) {
          const a = ask;
          send('', false, { cid: a.target_cid, name: a.partner_name ?? '' },
            [{ verb: 'offer', what: a.what, target_cid: a.target_cid }], true);
        }
      });
    return true;
  };
  const offerFade = (c: ChatTurnPayload['fade_choice']): void => {
    if (!c || stale()) return;
    // A pick that lands mid-turn cannot run yet: the banner comes back
    // rather than the question being lost (the server still holds it).
    ui.dialogue.setFadeChoice(c, (finish) => {
      if (!runFade(() => api.parleyFade(finish))) offerFade(c);
    });
  };
  activeFadeOffer = offerFade;
  // FADE TO BLACK ON REQUEST (user 2026-11-07): the strip's button inside a
  // played-out intimate or coupling hold. The server fades it, or first
  // asks the lord how a coupling of his ends (the same banner as above).
  ui.dialogue.fadeNowHandler = () => { runFade(() => api.parleyFadeNow()); };

  /** The armed [follow] token took, server-side, on the turn just played:
   *  the lead lane is already walking, so the client's tail starts here.
   *  This is what the accept chip used to do for itself after a successful
   *  /api/lead/request — it now happens with the player's own words. */
  const applyLeadStarted = (turn: ParleyTurn | null | undefined): void => {
    const ls = turn?.lead_started;
    if (!ls) return;
    followMode.start({ cid: ls.cid, name: ls.name, dest: ls.goto ?? null });
    ui.dialogue.addNarration(`(You fall in behind ${ls.name}.)`);
  };

  const offerLead = (
    lr: { cid: string; name: string; answers_request?: boolean } | null | undefined,
    turn: ParleyTurn | null | undefined,
    goto?: { room_id: string; room_name: string } | null,
    ended?: boolean,
  ): boolean => {
    if (!lr || !turn) return false;
    // bf1107 C-WHERE-2 ("it offered me to go to the hall, I agreed" - and
    // then offered it again on the stairs): already walking behind this soul
    // to this place (or behind them, no place named), a second 'Go with X to
    // Y' is no offer at all. Nothing is drawn; false lets an ending talk end.
    // The server drops the repeated lead too (deed_menu / parley_turn); this
    // is the client's half for an older or a racing payload.
    const tail = followMode.target;
    if (tail && tail.cid === lr.cid
        && (!goto || (tail.dest?.room_id ?? null) === goto.room_id)) {
      return false;
    }
    // bugs-1124 P4: already walking behind SOMEONE ELSE, a second soul's 'Go
    // with' chip competes with that walk. A differing place from the SAME soul
    // is the lord's own redirect (the server refuses her unprompted ones), so
    // it still draws; to be led by another, he lets go of the first. EXCEPT
    // when her lead answers HIS OWN request for a room (`answers_request`,
    // bugs-1124 R-P4 5): asking another soul to take him there is the redirect,
    // so it draws (the server's _begin_lead ends the old lead on acceptance).
    if (tail && tail.cid !== lr.cid && !lr.answers_request) return false;
    // AFK-1129 (11-24 review SHOULD): the same for a walking hold - arm in arm or
    // hand in hand with another soul, her 'Go with' competes with that walk.
    if (!lr.answers_request && (hooks.walkingHoldCids?.() ?? []).some((c) => c !== lr.cid)) return false;
    offerChips([
      {
        // "to the Council Hall", not "to the The Council Hall": rooms are
        // named as proper nouns and this sentence supplies its own article.
        label: goto
          ? `Go with ${lr.name} to the ${goto.room_name.replace(/^the /i, '')}`
          : `Fall in behind ${lr.name}`,
        onPick: () => {
          if (closeTimer !== null) {
            window.clearTimeout(closeTimer);
            closeTimer = null;
          }
          // Accepting ARMS the deed; it does not do it. Like "Take the
          // embrace", the token sits above the input until the player sends
          // their next line, and the walk begins with those words — so the
          // lord answers her offer in his own voice instead of turning on
          // his heel mid-sentence. The server starts the lead ahead of the
          // reply, and the turn payload's `lead_started` starts followMode.
          try {
            ui.dialogue.armToken({
              verb: 'follow',
              target_cid: lr.cid,
              label: goto
                ? `[go with ${lr.name} to the ${goto.room_name.replace(/^the /i, '')}]`
                : `[fall in behind ${lr.name}]`,
              room_id: goto?.room_id ?? null,
              room_name: goto?.room_name ?? null,
            });
          } catch (err) {
            console.error('[parley] follow armToken failed:', err);
          }
          offerChips([]); // answered — the strip vanishes (verbs live on menus)
        },
      },
      {
        label: 'Keep your own feet',
        onPick: () => {
          offerChips([]);
          // AWAITED: the box narrates and closes on what the SERVER did, not
          // on the click. A decline the server could not enact (no walk of
          // hers to send her on) leaves her standing here and in the talk —
          // "sets off alone" over a soul who never moved was a lie.
          void (async () => {
            let declined = false;
            try {
              declined = !!(await api.leadDecline(lr.cid))?.declined;
            } catch (err) {
              console.warn('[parley] leadDecline failed:', err);
            }
            if (stale()) return;
            if (!declined) {
              console.warn(`[parley] leadDecline: the server did not decline for ${lr.cid}`);
              // The server already ended this talk on her turn: nothing to
              // keep open.
              if (ended) {
                endTalk('(The conversation draws to a close.)', true);
              }
              return;
            }
            // The roster never carries the player (parley_roster_payload
            // skips the lord's own cid), so this is the souls still talking.
            const others = lastRoster.filter((r) => r.cid !== lr.cid);
            ui.dialogue.addNarration(`(${lr.name} sets off alone.)`);
            // The server took her out of the talk; so does the box, at once —
            // or the next line would still pin her as `to_npc` and, standing
            // in the room until her walk steps, she would be drawn straight
            // back in. Off the roster, the tier also lets her figure go.
            if (others.length > 0) {
              lastRoster = others;
              ui.dialogue.setRoster(others);
            }
            if (others.length === 0 || ended) {
              // `ended`: the server closed it on her turn. Otherwise the talk
              // is merely EMPTY there — the close must be told to it.
              endTalk(`${lr.name} left the room.`, !!ended);
            }
          })();
        },
      },
      {
        label: `Request ${lr.name} to stay`,
        onPick: () => {
          offerChips([]);
          void (async () => {
            let stayed = false;
            try {
              stayed = !!(await api.leadStay(lr.cid))?.stay;
            } catch (err) {
              console.warn('[parley] leadStay failed:', err);
            }
            if (stale()) return;
            if (!stayed) {
              console.warn(`[parley] leadStay: the server did not hold ${lr.cid}`);
              return;
            }
            ui.dialogue.addNarration(`(You ask ${lr.name} to stay; the conversation continues.)`);
          })();
        },
      },
    ]);
    return true;
  };

  /** "At once, m'lord" — the lord's own page agreed to fetch someone. The
   *  server does NOT guess the name from the spoken line (that is how "fetch
   *  her" once found Herbert Thatcher): it asks, and this opens the very
   *  picker the right-click on the page opens. One click names the quarry and
   *  posts to the same /api/errand/fetch the right-click posts to — with
   *  in_parley, so the page is released from this conversation to go. */
  const askFetchTarget = (fp: NonNullable<ChatTurnPayload['fetch_prompt']>): void => {
    // The souls in this box are the likeliest quarry and the cheapest list to
    // build; the picker adds your court and everyone you know by name below.
    // Never a shape in the dark (as the room's own picker): you cannot send
    // for a soul you cannot make out, and the page's answer would name them.
    // (IDENTITY, doors WP4: a shape whose voice he knows is named.)
    const local = lastRoster
      .filter((r) => r.cid !== fp.cid && !isUnidentified(r.cid))
      .map((r) => ({ id: r.cid, name: r.name }));
    void import('../ui/PagePicker').then(({ PagePicker }) => {
      if (stale()) return;
      (parleyPagePicker ??= new PagePicker()).open(
        api,
        { x: Math.round(window.innerWidth / 2) - 128, y: 160 },
        'fetch',
        (msg) => {
          if (msg) ui.dialogue.addNarration(msg);
        },
        local,
        { inParley: true },
      );
    });
  };

  const send = (
    message: string,
    whisper: boolean,
    addressee?: { cid: string; name: string } | null,
    /** The tokens this line carries INSTEAD of the armed ones (the fade
     *  banner's Lie together): the armed chips and matter stay armed. */
    only?: ComposedToken[],
    /** QUIET (bug 11-15, the user: "the fade should happen immediately ...
     *  it's the player saying they don't want to play the scene out"): the
     *  fade banner's Lie together is still put to HER, in her own turn (user
     *  11-08: consent is her own answer, never a roll), but behind the fade -
     *  no echo, no bubble, none of her words in the log; only the fade, the
     *  clock, the needs and the bodies land. */
    quiet = false,
  ): void => {
    void (async () => {
      if (busy || openerInFlight || stale()) return;
      if (closeTimer !== null) {
        window.clearTimeout(closeTimer);
        closeTimer = null;
      }
      // His own words change what everyone wants to say: the previous
      // look-ahead is void the moment he speaks, and a late who_next reply
      // from the old turn must not paint over the new one. His words also
      // break any run of cut-ins.
      ui.dialogue.setNext(null);
      cancelWhoNext(true);
      yieldQueued = false; // he spoke instead of holding his tongue
      yieldQueuedCid = undefined;
      unpromptedChain = 0;
      carriedOrderPending = false;
      // The armed matter rides this line (The Stage M5) — taken now so a
      // failed send doesn't leave a stale intent pointing at the next one.
      const intent = only ? null : ui.dialogue.takeIntent();
      // Composed tokens ride beside the words (the composer epic) — taken
      // the same way, and the TRANSCRIPT never shows raw brackets: the echo
      // is the stripped prose.
      const tokens = only ?? ui.dialogue.takeTokens();
      const shown = stripBrackets(message);
      // KNOCK ANSWER CHIP (action surfaces): resolving a knock from a parley
      // is armed like any other deed. It does not go to the chat server (which
      // does not know this verb); instead it dispatches to the tier's
      // resolveKnock handler.
      const knockToken = tokens.find((x) => x.verb === 'knock_answer');
      // DOOR TALK CHIP (Bid enter / Open the door): the same, client-only; the
      // act runs first, any typed words go to the talk after it.
      const doorToken = tokens.find((x) => x.verb === 'door_talk');
      // KEEP DRINK CHIP (Epic S1b: offer_drink / fetch_drink): routed to POST /api/keep/drink
      // before any accompanying spoken line reaches /api/chat.
      const keepDrinkTokens = tokens.filter((x) => x.verb === 'keep_drink');
      const chatTokens = tokens.filter((x) => x !== knockToken && x.verb !== 'door_talk' && x.verb !== 'keep_drink');
      if (doorToken && doorToken.do) {
        // The act is awaited BEFORE any word or token is sent: she must be
        // bidden in (or the door open) before the talk hears his line.
        const wait: Promise<void>[] = [];
        window.dispatchEvent(
          new CustomEvent('sovereign:door-talk', { detail: { choice: doorToken.do, wait } }),
        );
        if (wait.length > 0) {
          busy = true;
          ui.dialogue.setBusy(true);
          try {
            await Promise.all(wait);
          } catch {
            // the tier narrates its own failure
          } finally {
            busy = false;
            if (!stale() && !openerInFlight) ui.dialogue.setBusy(false);   // N4
          }
          if (stale()) return;
        }
        if (!knockToken && !shown && !intent && chatTokens.length === 0) return;
      }
      const validKeepDrinks = keepDrinkTokens.filter(
        (t): t is typeof t & { do: 'offer_drink' | 'fetch_drink' } => t.do === 'offer_drink' || t.do === 'fetch_drink',
      );
      if (validKeepDrinks.length) {
        busy = true;
        ui.dialogue.setBusy(true);
        try {
          for (const keepDrinkToken of validKeepDrinks) {
            const r = await api.keepDrink({
              action: keepDrinkToken.do,
              ...(keepDrinkToken.target_cid ? { target_cid: keepDrinkToken.target_cid } : {}),
              ...(keepDrinkToken.item_id ? { item_id: keepDrinkToken.item_id } : {}),
              ...(keepDrinkToken.text ? { want: keepDrinkToken.text } : {}),
            });
            ui.dialogue.addNarration(r.message || r.reason || (r.ok ? 'It is done.' : 'Nothing comes of it.'));
          }
          window.dispatchEvent(new Event('sovereign:room-changed'));
          window.dispatchEvent(new Event('sovereign:inventory'));
          window.dispatchEvent(new Event('sovereign:tick'));
          void ui.hud.refresh();
        } catch { ui.dialogue.addNarration('Nothing comes of it.'); } finally {
          busy = false;
          if (!stale() && !openerInFlight) ui.dialogue.setBusy(false);
        }
        if (stale() || (!knockToken && !shown && !intent && chatTokens.length === 0)) return;
      }
      if (knockToken && knockToken.do) {
        window.dispatchEvent(
          new CustomEvent('sovereign:knock-resolve', {
            detail: {
              knockId: knockToken.target_id,
              choice: knockToken.do,
              roomId: knockToken.room_id ?? '',
              doorTo: knockToken.door_to ?? '',
            },
          }),
        );
        if (!shown && !intent && chatTokens.length === 0) {
          return;
        }
      }
      // A real turn goes out from here: the offer he was answering lapses with it
      // (a bare client-only chip returned above and leaves the banner be).
      ui.dialogue.clearOffer();
      // A COUNCIL CHIP NEVER RIDES THE CHAT TURN. /api/chat would have a
      // councillor answer the lord's words, and the act the chip stands for
      // must follow them directly. So: the line (if he typed one) is spoken
      // and filed through /api/council/say, which generates nothing, and then
      // the act runs through the very endpoint its button used to call. Sent
      // alone, the chip is exactly that button.
      const councilChip = chatTokens.find((x) => isCouncilToken(x));
      if (councilChip) {
        // SOUND OUT THE TABLE carries its question in the typed line: with
        // nothing typed there is nothing to ask, and nothing is sent.
        if (councilChip.do === 'sound' && !shown.trim()) {
          ui.dialogue.addLimit('Type the question you would put to the table, then send.');
          // The send already took the chip off the composer: put it back, so
          // the question he types next still sounds out the table.
          ui.dialogue.armToken(councilChip);
          return;
        }
        busy = true;
        ui.dialogue.setBusy(true);
        try {
          if (shown) {
            ui.dialogue.addSpeechLine(hooks.playerName(), shown, {
              self: true, whisper: false, to: null,
            });
            if (bubbles) {
              void ui.bubbles.say({
                id: 'player',
                name: hooks.playerName(),
                text: shown,
                anchor: hooks.playerAnchor,
                self: true,
                whisper: false,
              });
            }
            // The sounding files the lord's question itself (with the answers,
            // in order) - it is not also a line said to the table.
            if (councilChip.do !== 'sound') try {
              const said = await api.councilSay(shown);
              // The body editor may have rewritten it: the echo already in the
              // log is corrected in place, as a chat line's is.
              if (!stale() && said.edited_from && said.line) {
                ui.dialogue.replaceLastSelfLine(said.line, said.edited_from);
              }
            } catch (err) {
              console.error('[parley] council say failed:', err);
              if (!stale()) ui.dialogue.addNarration('(The table did not hear you.)');
            }
          }
          if (stale()) return;
          const appendCouncilSpeech = (
            speech: string | null | undefined,
            speakerId: string | null | undefined,
            speakerName: string | null | undefined,
          ): void => {
            const raw = (speech ?? '').trim();
            if (!raw || stale()) return;
            const cleaned = cleanSpeech(raw).trim();
            if (!cleaned) return;
            const name = (speakerName ?? '').trim() || 'The chair';
            const spoken: string[] = [];
            for (const seg of splitUtterance(cleaned)) {
              if (seg.kind === 'narration') {
                ui.dialogue.addNarration(seg.text, { beat: true });
              } else {
                ui.dialogue.addSpeechLine(name, seg.text, {});
                spoken.push(seg.text);
              }
            }
            if (speakerId) ui.dialogue.noteSpeaker(speakerId);
            if (spoken.length && bubbles) {
              void ui.bubbles.say({
                id: speakerId ?? `name:${name}`,
                name,
                text: spoken.join(' '),
                anchor: speakerId ? hooks.npcAnchor(speakerId) : null,
                whisper: false,
              });
            }
          };
          const stripStars = (s: string): string => s.replace(/\*/g, '').trim();
          const cleanTail = (s: string): string => {
            const t = stripStars(s).replace(/^[\s—–-]+/, '').trim();
            return t ? `${t.charAt(0).toUpperCase()}${t.slice(1)}` : '';
          };
          const narrateCouncilOutcome = (out: {
            verdict?: string;
            effect_line?: string;
            applied?: unknown;
          }): void => {
            const verdict = stripStars(out.verdict ?? '');
            if (verdict) {
              ui.dialogue.addNarration(verdict, { beat: true });
            }
            const applied = out.applied;
            let tail = '';
            let reason = '';
            let failed = false;
            let succeeded = false;
            if (typeof applied === 'string') {
              tail = cleanTail(applied);
              succeeded = !!tail;
            } else if (applied && typeof applied === 'object') {
              const a = applied as {
                ok?: unknown;
                attempted?: unknown;
                tail?: unknown;
                reason?: unknown;
                line?: unknown;
              };
              if (typeof a.tail === 'string') tail = cleanTail(a.tail);
              else if (typeof a.line === 'string') tail = cleanTail(a.line);
              if (typeof a.reason === 'string') reason = stripStars(a.reason);
              failed = a.ok === false && a.attempted !== false;
              succeeded = a.ok === true;
            }
            const eff = stripStars(out.effect_line ?? '');
            const verdictLower = verdict.toLowerCase();
            const alreadyShown = (s: string): boolean => {
              const needle = s.replace(/^[\s—–-]+/, '').trim().toLowerCase();
              return !needle || (!!verdictLower && verdictLower.includes(needle));
            };

            if (failed) {
              const msg = tail
                || (reason ? `The order could not be carried out (${reason.replace(/_/g, ' ')}).` : '');
              if (msg && !alreadyShown(msg)) {
                ui.dialogue.addLimit(msg);
              }
            } else if (tail && !alreadyShown(tail)) {
              ui.dialogue.addDeed(tail);
            } else if (succeeded && eff && !alreadyShown(eff)) {
              ui.dialogue.addDeed(eff);
            } else if (!verdict && eff) {
              ui.dialogue.addNarration(eff, { beat: true });
            }
          };
          const refreshStrip = async (
            latest?: Awaited<ReturnType<BackendAPI['councilState']>> | null,
          ): Promise<void> => {
            if (stale()) return;
            if (latest) {
              ui.dialogue.updateCouncilState(latest);
              return;
            }
            try {
              const st = await api.councilState();
              if (!stale()) ui.dialogue.updateCouncilState(st);
            } catch {
              /* strip stays put if state read fails */
            }
          };

          const act = councilChip.do as CouncilAct;
          if (act === 'ratify_accept' || act === 'ratify_overrule') {
            try {
              const accept = act === 'ratify_accept';
              const out = await api.councilRatify(accept);
              if (stale()) return;
              applyClock(out);
              narrateCouncilOutcome(out);
              if (out.overruled) {
                ui.pushEvent('(You have ruled over your own council. They will remember it.)');
              }
              appendCouncilSpeech(out.speech, out.speaker_id, out.speaker_name);
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council);
            } catch (err) {
              console.error('[council] ratify failed:', err);
              if (!stale()) ui.pushEvent('(Your ruling did not land.)');
            }
          } else if (
            act === 'decree_so' || act === 'decree_down'
            || act === 'overrule_so' || act === 'overrule_down'
          ) {
            try {
              const carry = act === 'decree_so' || act === 'overrule_so';
              const overrule = act === 'overrule_so' || act === 'overrule_down';
              const opts = (councilChip.council_spec || councilChip.matter_id)
                ? {
                    ...(councilChip.council_spec ? { spec: councilChip.council_spec } : {}),
                    ...(councilChip.matter_id ? { matter_id: councilChip.matter_id } : {}),
                  }
                : undefined;
              const out = await api.councilDecree(carry, overrule, opts);
              if (stale()) return;
              applyClock(out);
              narrateCouncilOutcome(out);
              if (out.overruled) {
                ui.pushEvent('(You have ruled over your own council. They will remember it.)');
              }
              appendCouncilSpeech(out.speech, out.speaker_id, out.speaker_name);
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council ?? null);
            } catch (err) {
              console.error('[council] decree failed:', err);
              if (!stale()) ui.pushEvent('(Your word did not land.)');
            }
          } else if (act === 'cast_so' || act === 'cast_down') {
            // THE LORD'S CASTING VOTE (user 12-02): the decree's own shape -
            // the clock, the verdict, the chair's voiced carry-on, the strip.
            try {
              const out = await api.councilCastingVote(act === 'cast_so');
              if (stale()) return;
              applyClock(out);
              narrateCouncilOutcome(out);
              appendCouncilSpeech(out.speech, out.speaker_id, out.speaker_name);
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council ?? null);
            } catch (err) {
              console.error('[council] casting vote failed:', err);
              if (!stale()) ui.pushEvent('(Your casting vote did not land.)');
            }
          } else if (act === 'chair_motion') {
            try {
              const opts = (councilChip.council_spec || councilChip.matter_id)
                ? {
                    ...(councilChip.council_spec ? { spec: councilChip.council_spec } : {}),
                    ...(councilChip.matter_id ? { matter_id: councilChip.matter_id } : {}),
                  }
                : undefined;
              const out = await api.councilChairMotion(opts);
              if (stale()) return;
              if (out.motion) {
                ui.dialogue.addNarration(
                  `${out.chair?.name || 'The chair'} puts the question: ${out.motion}`,
                  { beat: true },
                );
              }
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council ?? null);
            } catch (err) {
              console.error('[council] chair motion failed:', err);
              if (!stale()) ui.pushEvent('(The chair had nothing to put.)');
            }
          } else if (act === 'next_matter') {
            try {
              const out = await api.councilNextMatter(councilChip.matter_id || undefined);
              if (stale()) return;
              applyClock(out);
              appendCouncilSpeech(out.speech, out.speaker_id, out.speaker_name);
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council);
            } catch (err) {
              console.error('[council] next matter failed:', err);
              if (!stale()) ui.pushEvent('(The table could not take up the next matter.)');
            }
          } else if (act === 'sound') {
            try {
              let any = false;
              const sounded = await api.councilSound(shown.trim(), (a) => {
                if (stale()) return;
                any = true;
                if (a.silent || !(a.line ?? '').trim()) {
                  ui.dialogue.addNarration(`${a.name} gives no answer.`, { beat: true });
                } else {
                  appendCouncilSpeech(a.line, a.cid, a.name);
                }
              });
              if (stale()) return;
              if (!any) ui.dialogue.addNarration('Nobody at the table answers.', { beat: true });
              if (sounded.current_date || sounded.current_time) applyClock(sounded);
              await refreshStrip(null);
            } catch (err) {
              console.error('[council] sounding failed:', err);
              if (!stale()) ui.pushEvent('(The table could not be sounded out just now.)');
            }
          } else if (act === 'defer') {
            try {
              const out = await api.councilDefer(councilChip.matter_id || undefined);
              if (stale()) return;
              applyClock(out);
              const line = (out.deferred?.line ?? '').trim();
              if (line) {
                ui.dialogue.addNarration(`Set aside for the next sitting: ${line}`, { beat: true });
              }
              appendCouncilSpeech(out.speech, out.speaker_id, out.speaker_name);
              ui.dialogue.setCouncilHint(null);
              await refreshStrip(out.council);
            } catch (err) {
              console.error('[council] defer failed:', err);
              if (!stale()) ui.pushEvent('(The matter could not be set aside now.)');
            }
          } else {
            await ui.dialogue.runCouncilChip(councilChip);
          }
        } finally {
          if (!stale()) {
            busy = false;
            if (!openerInFlight) ui.dialogue.setBusy(false);   // N4
          }
        }
        return;
      }
      busy = true;
      ui.dialogue.setBusy(true);
      let shouldScheduleWhoNext = false;
      // Your words are speech like anyone else's: a bubble over you.
      let localBeatFired = false;
      if (quiet) {
        // Behind the fade: nothing of the asking shows. The scene goes dark
        // at once (the click), and the hour's passage lands when her answer
        // and the narrator are done; the banner/end buttons stay hidden.
        ui.dialogue.setFadeBusy(true);
        ui.dialogue.addNarration('(The scene fades to black…)');
      } else if (shown) {
        ui.dialogue.addSpeechLine(hooks.playerName(), shown, {
          self: true, whisper, to: addressee?.name ?? null,
        });
      } else if (intent) {
        ui.dialogue.addNarration(`(You put it to them plainly: ${intent.label.toLowerCase()}.)`);
      } else if (chatTokens.length) {
        ui.dialogue.addNarration('(You act, without a word.)');
      }
      if (message || chatTokens.length) {
        // And your *beats* are a body like anyone else's: "*she smiles*"
        // plays the smile on YOUR figure, the same motion an NPC's [smile]
        // gets. Typed [brackets] count — the raw message is scanned.
        const beat = emoteWordIn(message);
        if (beat) {
          hooks.onPlayerBeat?.(beat);
          localBeatFired = true;
        }
      }
      if (bubbles && shown) {
        void ui.bubbles.say({
          id: 'player',
          name: hooks.playerName(),
          text: shown,
          anchor: hooks.playerAnchor,
          self: true,
          whisper,
        });
      }
      // Stream the reply into a bubble as it generates: the bubble opens on
      // the first delta; a wordless (all-narration) turn never opens one.
      // `speaker` is the server's own word on who is talking (the SSE
      // `speaker` event, sent before the first delta); `openedId` tracks the
      // bubble's LIVE key through adopt() so dismiss() never misses it.
      // `live` is the transcript's half of the same stream — a provisional
      // line in the log, fed the same deltas, revealed a sentence at a time.
      const bubbleNpcId = activeVerbNpc?.id ?? npc.id;
      const bubbleNpcName = activeVerbNpc?.name ?? npc.name;
      const stream = makeStreamBubble(bubbleNpcId, bubbleNpcName);
      const { sb, endLive } = stream;
      let editSeen = false;
      const showEdit = (e: { line: string; original: string }): void => {
        if (quiet || stale() || !e.line) return;
        editSeen = true;
        ui.dialogue.replaceLastSelfLine(e.line, e.original);
        if (bubbles) {
          void ui.bubbles.say({
            id: 'player',
            name: hooks.playerName(),
            text: e.line,
            anchor: hooks.playerAnchor,
            self: true,
            whisper,
          });
        }
      };
      let actShown = false;
      const showAct = (a: PlayerActPayload): void => {
        if (actShown || stale()) return;
        actShown = true;
        enactPlayerAct(a);
      };
      let preWalkSelfDone = false;
      let preWalkTogetherDone = false;
      let preDeedsApplied = false;
      let preEmoteDone = false;
      let preContactDone = false;
      let preLeadDone = false;
      let preEngagedJson: string | null = null;
      let preBrokenJson: string | null = null;
      const preVerdictKeys = new Map<string, number>();
      const verdictKey = (v: ActVerdict): string =>
        `${v.verb}|${v.target_cid ?? ''}|${v.actor_cid}|${v.outcome}|${v.line ?? ''}`;
      const unseenVerdicts = (list: ActVerdict[] | null | undefined): ActVerdict[] | null => {
        if (!list) return null;
        if (!preVerdictKeys.size) return list;
        return list.filter((v) => {
          if (!v) return false;
          const k = verdictKey(v);
          const n = preVerdictKeys.get(k) ?? 0;
          if (n > 0) {
            if (n === 1) preVerdictKeys.delete(k);
            else preVerdictKeys.set(k, n - 1);
            return false;
          }
          return true;
        });
      };
      const unseenDeeds = (list: TurnDeed[] | null): TurnDeed[] | null =>
        preDeedsApplied && list ? list.filter((d) => (d.phase ?? 'after') !== 'before') : list;
      const maskChurn = <T extends { pose_engaged?: ParleyTurn['pose_engaged']; pose_broken?: ParleyTurn['pose_broken'] }>(
        obj: T,
      ): T => {
        if (hooks.onBodyState || (preEngagedJson === null && preBrokenJson === null)) return obj;
        return {
          ...obj,
          pose_engaged: (preEngagedJson !== null && obj.pose_engaged
            && JSON.stringify(obj.pose_engaged) === preEngagedJson) ? null : obj.pose_engaged,
          pose_broken: (preBrokenJson !== null && obj.pose_broken
            && JSON.stringify(obj.pose_broken) === preBrokenJson) ? null : obj.pose_broken,
        };
      };
      const applyDoneWalk = (turn: ParleyTurn | null | undefined, payload?: ChatTurnPayload | null): void => {
        const src = turn ? {
          ...turn,
          walk_self: preWalkSelfDone ? null : turn.walk_self,
          walk_together: preWalkTogetherDone ? null : turn.walk_together,
        } : null;
        const alt = payload ? {
          ...payload,
          walk_self: preWalkSelfDone ? null : payload.walk_self,
          walk_together: preWalkTogetherDone ? null : payload.walk_together,
        } : null;
        if ((preWalkSelfDone || preWalkTogetherDone)
            && !src?.walk_self && !src?.walk_together && !alt?.walk_self && !alt?.walk_together) {
          return;
        }
        applyWalk(src, alt);
      };
      const onPreTurn = (p: PreTurnPayload): void => {
        if (quiet || stale()) return;
        if (p.player_emote && !localBeatFired) {
          hooks.onPlayerBeat?.(p.player_emote);
          preEmoteDone = true;
        }
        if (p.player_contact) {
          hooks.onContact?.(p.player_contact);
          preContactDone = true;
        }
        if (!hooks.onBodyState) {
          if (p.pose_engaged) preEngagedJson = JSON.stringify(p.pose_engaged);
          if (p.pose_broken) preBrokenJson = JSON.stringify(p.pose_broken);
        }
        applyChurn(p);
        if (p.deeds?.length) {
          showDeeds(p.deeds, 'before');
          preDeedsApplied = true;
        }
        if (p.verdicts?.length) {
          showVerdicts(p.verdicts, 'all', p.deeds ?? []);
          for (const v of p.verdicts) {
            if (!v) continue;
            const k = verdictKey(v);
            preVerdictKeys.set(k, (preVerdictKeys.get(k) ?? 0) + 1);
          }
        }
        if (p.lead_started) {
          applyLeadStarted({ lead_started: p.lead_started } as ParleyTurn);
          preLeadDone = true;
        }
        if (p.walk_together) {
          preWalkTogetherDone = true;
          applyWalk({ walk_together: p.walk_together });
        } else if (p.walk_self) {
          preWalkSelfDone = true;
          applyWalk({ walk_self: p.walk_self });
        }
      };
      try {
        const onDelta = (text: string): void => {
          if (!bubbles || quiet || stale()) return;
          stream.feed(text);
        };
        const onWorld = (w: { date: string; time: string; events?: string[] }): void => {
          if (stale()) return;
          ui.setClock(w.date, w.time);
          announceTimeAdvance({ date: w.date, time: w.time });
          for (const line of w.events ?? []) ui.pushEvent(line);
        };
        const liveMembers = ui.dialogue.members;
        let toNpc = npc.id;
        if (liveMembers.length > 0 && !ui.dialogue.hasMember(npc.id)) {
          const last = ui.dialogue.lastSpeaker;
          toNpc = last && ui.dialogue.hasMember(last) ? last : liveMembers[0].cid;
        }
        hooks.onLineSent?.();
        const t = await api.chatStream(
          message, whisper, toNpc, onDelta, showAct, intent, onWorld, stream.onSpeaker,
          chatTokens, showEdit, addressee?.cid ?? null, onPreTurn,
        );
        if (!stale() && !editSeen && typeof t.edited_from === 'string'
            && typeof t.player_message === 'string' && t.player_message.trim()) {
          showEdit({ line: t.player_message, original: t.edited_from });
        }
        if (!stale() && settings.current.debugDossier && t.debug_door) {
          console.log(`[door] ${t.debug_door}`);
        }
        const tNote = !stale() && debugConceivedOn()
          ? conceivedNotice(t.debug_conceived ?? t.turn?.debug_conceived)
          : null;
        if (tNote) ui.dialogue.addNotice(tNote);
        if (quiet) {
          endLive();
          if (stale()) return;
          if (t.player_contact) hooks.onContact?.(t.player_contact);
          applyClock(t);
          applyNeeds(ui, t);
          applyPoseChurn(t);
          if (t.turn) {
            applyChurn(t.turn);
            hooks.onTurn?.(t.turn);
          }
          showFade(t.fade);
          offerFade(t.fade_choice);
          applyRoster(t);
          if (handoffEscalatedFight(t)) return;
          applyWalk(t.turn, t);
          if (t.settled || t.ended || t.turn?.leave_room) {
            const slain = (t.roster_events ?? []).find((ev) => ev.kind === 'left' && ev.how === 'slain');
            const name = t.turn?.winner_name || npc.name;
            endTalk(slain ? `— ${slain.name} is dead.`
              : t.turn?.leave_room ? `${name} left the room.`
              : '(The conversation draws to a close.)', true);
            return;
          }
          if (!t.fade && !t.fade_choice) {
            ui.dialogue.addNarration('(The moment will not fade just now.)');
          }
          return;
        }
        if (!stale()) {
          if (t.player_emote && !localBeatFired && !preEmoteDone) {
            hooks.onPlayerBeat?.(t.player_emote);
          }
          if (t.player_contact && !preContactDone) hooks.onContact?.(t.player_contact);
        }
        if (stale()) return;
        applyClock(t);
        applyNeeds(ui, t);
        const act = t.act ?? t.turn?.player_act ?? null;
        if (act) showAct(act);
        else if (!actShown && /^\s*\*[^*]+\*\s*$/.test(message)) {
          try {
            if (!localStorage.getItem('sovereign:act-hint-shown')) {
              localStorage.setItem('sovereign:act-hint-shown', '1');
              ui.dialogue.addNarration(
                '(Some deeds the world can truly enact — name them plainly, or right-click the thing itself.)',
              );
            }
          } catch {
            /* storage denied — the hint is a nicety, not a right */
          }
        }
        if (t.journey_ride && hooks.onRide) hooks.onRide(t.journey_ride);
        if (t.journey_ride) {
          window.dispatchEvent(new CustomEvent('sovereign:journey-ride', { detail: t.journey_ride }));
        }
        const remainingVerdicts = unseenVerdicts(t.verdicts);
        if (t.lull) {
          stream.dismiss();
          endLive();
          showDeeds(unseenDeeds(turnDeeds(t)));
          showVerdicts(remainingVerdicts, 'all', turnDeeds(t));
          applyPoseChurn(maskChurn(t));
          showFade(t.fade);
          offerFade(t.fade_choice);
          ui.dialogue.addNarration(t.narration ?? '*A silence falls; no one takes it up.*');
          applyRoster(t);
          applyDoneWalk(null, t);
          return;
        }
        if (!t.turn || t.settled) {
          const sdeeds = turnDeeds(t);
          const fadeBefore = !!t.turn && t.fade?.phase === 'before';
          if (t.turn) {
            showVerdicts(remainingVerdicts, 'before', sdeeds);
            if (!preDeedsApplied) showDeeds(sdeeds, 'before');
            await waitWordsGate();
            if (stale()) return;
            if (fadeBefore) showFade(t.fade);
            await sayTurn(maskChurn(t.turn), sb.h, !!t.llm_error?.reason);
            if (stale()) return;
            showNpcActs(t.turn, t);
          }
          announceLearnedPlace(t.turn);
          if (sb.h && !t.turn) stream.dismiss();
          endLive();
          if (settings.current.debugDossier && !t.turn) {
            console.log('[door] the reply carried no turn — the box closes');
          }
          if (t.turn) {
            showDeeds(sdeeds, 'after');
            showVerdicts(remainingVerdicts, 'after', sdeeds);
          } else {
            showDeeds(unseenDeeds(sdeeds));
            showVerdicts(remainingVerdicts, 'all', sdeeds);
          }
          if (t.turn) showNpcNotices(t.turn, t);
          if (!t.turn) applyPoseChurn(maskChurn(t));
          if (!fadeBefore) showFade(t.fade);
          if (t.roster) {
            ui.dialogue.setRoster(t.roster);
            lastRoster = t.roster;
          }
          if (handoffEscalatedFight(t)) return;
          const slainList = (t.roster_events ?? []).filter((ev) => ev.kind === 'left' && ev.how === 'slain');
          const noMembers = t.roster ? t.roster.length === 0 : ui.dialogue.members.length === 0;
          const seized = (t.verdicts ?? []).some((v) => v.verb === 'arrest' && v.outcome === 'done');
          const standing = !seized && slainList.length === 0 ? (hooks.standingChips?.() ?? []) : [];
          if (slainList.length > 0 && noMembers) {
            for (const ev of slainList.slice(1)) ui.dialogue.addNarration(`— ${ev.name} is dead.`);
            endTalk(`— ${slainList[0].name} is dead.`, true);
          } else if (standing.length > 0) {
            ui.dialogue.addNarration(
              hooks.settledLine ?? '(The conversation settles; they return to their business.)',
            );
            ui.dialogue.setChips(standing);
          } else if (seized && noMembers) {
            if (t.dismissed && t.dismissed.length > 0) {
              window.dispatchEvent(new CustomEvent('sovereign:dismiss', { detail: { cids: t.dismissed } }));
            }
            endTalk('(The guards lead them away; the talk is over.)', true);
          } else if (t.turn?.leave_room || noMembers) {
            const name = t.turn?.winner_name || npc.name;
            endTalk(`${name} left the room.`, true);
          } else {
            for (const ev of slainList) ui.dialogue.addNarration(`— ${ev.name} is dead.`);
            ui.dialogue.addNarration(
              hooks.settledLine ?? '(The conversation settles; they return to their business.)',
            );
            scheduleClose();
          }
          applyDoneWalk(t.turn, t);
          return;
        }
        const deeds = turnDeeds(t);
        showVerdicts(remainingVerdicts, 'before', deeds);
        if (!preDeedsApplied) showDeeds(deeds, 'before');
        await waitWordsGate();
        if (stale()) return;
        if (t.fade && t.fade.phase === 'before') showFade(t.fade);
        await sayTurn(maskChurn(t.turn), sb.h, !!t.llm_error?.reason);
        showNpcActs(t.turn, t);
        announceLearnedPlace(t.turn);
        showDeeds(deeds, 'after');
        showVerdicts(remainingVerdicts, 'after', deeds);
        showNpcNotices(t.turn, t);
        if (t.fade && t.fade.phase !== 'before') showFade(t.fade);
        offerFade(t.fade_choice);
        applyRoster(t);
        if (handoffEscalatedFight(t)) return;
        if (t.tails) {
          window.dispatchEvent(new CustomEvent('sovereign:tails', { detail: { tails: t.tails } }));
        }
        if (!preLeadDone) applyLeadStarted(t.turn);
        const leadOffered = offerLead(t.lead_request, t.turn, t.goto, t.ended);
        offerContact(t.turn);
        offerCouncilLead(t.turn);
        applyDoneWalk(t.turn, t);
        if (t.fetch_prompt) askFetchTarget(t.fetch_prompt);
        const slainAfter = (t.roster_events ?? []).find((ev) => ev.kind === 'left' && ev.how === 'slain');
        if (t.turn?.leave_room && !t.ended && !slainAfter) {
          const name = t.turn.winner_name || npc.name;
          if (!departureNarrated(t.turn, t)) {
            ui.dialogue.addNarration(`${name} left the room.`);
          }
        }
        if (t.ended && !leadOffered) {
          const name = t.turn?.winner_name || npc.name;
          const line = slainAfter
            ? `— ${slainAfter.name} is dead.`
            : t.turn?.leave_room
              ? `${name} left the room.`
              : '(The conversation draws to a close.)';
          endTalk(line, true);
        } else if (t.turn && !t.ended) {
          carriedOrderPending = !!t.carried_order_pending;
          shouldScheduleWhoNext = true;
        } else {
          carriedOrderPending = false;
        }
      } catch (err) {
        if (!stale()) {
          stream.dismiss();
          ui.dialogue.addNarration(hooks.errorLine ?? '(No reply — is the mind engine awake?)');
        }
        console.error('[parley] chat failed:', err);
      } finally {
        // The last word on the provisional line, whatever happened above —
        // a stale bail-out returns without touching any of the branches, and
        // the log must not keep a half-spoken line for a talk that is over.
        endLive();
        if (quiet && !stale()) ui.dialogue.setFadeBusy(false);
        if (!stale()) {
          busy = false;
          // A first word queued behind this turn keeps the hourglass up (N4).
          if (!openerInFlight) ui.dialogue.setBusy(false);
          if (shouldScheduleWhoNext && endedServerKnows === null) {
            scheduleWhoNext();
          } else {
            yieldQueued = false;
          }
        }
      }
    })();
  };

  const inspect = (id: string): void => {
    // A SHAPE IN THE DARK (the room lighting epic): the rail card, its menu
    // and the panel's own inspect button all come through here, and none of
    // them may open a card on a body the player cannot put a name to —
    // IDENTITY since doors WP4: a voice he knows opens it, and the server
    // blanks what only the eye could tell (it refuses the unidentified too).
    if (isUnidentified(id)) {
      ui.dialogue.addNarration(`(${TOO_DARK_TO_MAKE_OUT}.)`);
      return;
    }
    void (async () => {
      ui.card.showLoading(npc.name);
      try {
        // The first page is asked for from a SPEAKER (via=scene: the server
        // refuses an unidentified soul); a kin link on the page is a NAME
        // already known and opens from memory.
        const openDossier = async (cid: string, via?: 'scene'): Promise<void> => {
          const d = await api.dossier(cid, via ? { via } : {});
          // The player may Escape the loading card before the chronicles
          // answer — a late payload must not resurrect a closed veil.
          if (!ui.card.isOpen()) return;
          ui.card.showDossier(d, {
            onOpen: (kid) => void openDossier(kid),
          });
        };
        await openDossier(id, 'scene');
      } catch (err) {
        ui.card.close();
        if ((err as { status?: number }).status === 409) {
          ui.dialogue.addNarration(`(${TOO_DARK_TO_MAKE_OUT}.)`);
          return;
        }
        console.error('[parley] dossier failed:', err);
      }
    })();
  };

  // FR8c C8: the hail (post_parley_warm) names the talk's soul before its first word; it goes out
  // FIRST, and the chip menu and the accuse/tell/matters lists are read again once it has landed
  // (the box's own first reads may race it).
  const warmed = npc.id ? api.parleyWarm(npc.id).catch(() => undefined) : null;
  ui.dialogue.open(npc, {
    onSend: send,
    onLeave: () => closeParley({ serverKnows: endedServerKnows ?? false }),
    onInspect: inspect,
    onComposeActivity: () => { if (!carriedOrderPending) cancelWhoNext(false); },
    onYield: requestYield,
    // The rail's card menu: the walk verbs + the dossier, same wording as
    // the 3D right-click. The roster chip self-heals on the next presence
    // refresh, so no explicit refresh is threaded here.
    onRailMenu: (cid, name, x, y, state) => {
      ui.contextMenu.show(
        x,
        y,
        name,
        railMenuItems(ui, api, { id: cid, name }, state, { openDossier: inspect }),
      );
    },
    // The rail card's ✕ — release the tail; the parley carries on. The
    // narration lands in the log (the toast alone was easy to miss).
    onUnfollow: (cid, name) => {
      ui.dialogue.addNarration(`(You bid ${name} stay — they keep their own feet; the talk goes on.)`);
      releaseFollow(ui, api, { id: cid, name });
    },
  });
  if (hooks.greeting !== false) {
    // a face without a name ("A guard") reads "a guard" mid-sentence (FR3; personOrders' own rule)
    const greeted = /^(A|An) [a-z]/.test(npc.name) ? npc.name.charAt(0).toLowerCase() + npc.name.slice(1) : npc.name;
    ui.dialogue.addNarration(hooks.greeting ?? `(Offer ${greeted} your greeting.)`);
  }
  if (hooks.standingChips) ui.dialogue.setChips(hooks.standingChips());
  void refreshAccuse();
  if (warmed) {
    void warmed.then(() => {
      if (stale()) return;
      void refreshAccuse();
    });
  }
}
