/**
 * THE FOLIO'S DEED TABLES (parley-ui) — what each drawer offers, and the
 * keyword NUDGE.
 *
 * Every tile here arms a TOKEN in the shape docs/deed_channel_contract.md
 * names (`ChatRequest.tokens`); nothing in this file executes anything. The
 * nudge is CLIENT-ONLY and advisory: it reads the draft for words that sound
 * like a deed and, when nothing matching is armed, makes the matching tab
 * glow and offers a dashed suggestion chip. The player must click it to arm.
 * NOTHING EVER FIRES FROM TEXT (law 1: prose never changes the world).
 */
import type { ComposedToken, CouncilStatePayload } from '../net/BackendAPI';

/** `do` is the Body… tab (action surfaces, 2026-10-04): it opens the tier's
 *  body wheel when the tier has one, and this drawer only as a fallback (and
 *  as the home of the nudge's station and wardrobe questions). `matters` is
 *  the drama verbs, as chips. */
export type FolioTab = 'do' | 'emote' | 'offer' | 'attempt' | 'command' | 'matters';

/** THE TURN LAW (action surfaces): at most this many armed chips ride one
 *  Send — the armed drama intent counts as one. A further chip is refused;
 *  nothing is displaced. The server caps at the same number. */
export const MAX_CHIPS = 3;

/** What a tile's predicate may read (vampires R8): the lord's own nature,
 *  and whether anyone in the talk is KNOWN to him to be a vampire. */
export interface TileCtx {
  /** The player's OWN soul is a vampire (the room payload's player). */
  playerVampire: boolean;
  /** Someone in the talk is known to the lord to be a vampire. */
  knownVampire: boolean;
  /** He stands in an inn or tavern (the room payload's venue_menu is
   *  there): the house's own deeds — a toast — are on the table. */
  inVenue: boolean;
  /** The target of the offer is the lord's lover (roster member's `lover` flag). */
  lover?: boolean;
  /** A minor is party to the deed (the roster's `minor` flag: the target, or
   *  the lord himself) - THE MINOR FENCE, the same one the Offer drawer has. */
  minor?: boolean;
  /** The keeper of the shop he stands in is in the talk (the presence
   *  payload's shop): only then is there anything to haggle over (cases C6a). */
  shopKeeper?: boolean;
  /** Carrying a bottle or standing near a stocked board, cask, or room bottle (Epic S1b). */
  hasDrinkSource?: boolean;
}

export interface Tile {
  key: string;
  label: string;
  icon: string;
  /** On hover (a UI string). */
  hint?: string;
  /** Shown only when this holds (vampires R8); absent = always shown. The
   *  server fences every such deed again — this only keeps it off the
   *  table of a lord who could never make it. */
  show?: (ctx: TileCtx) => boolean;
}

/** Is this tile on the table for this lord? */
export function tileShown(t: Tile, ctx: TileCtx): boolean {
  return !t.show || t.show(ctx);
}

/** The Do drawer: the lord's own body. Station verbs open a picker of the
 *  room's furnishings; the WARDROBE verbs (clothes-values phase 2) open the
 *  wardrobe (Dress), ask before doing it in company (Undress), or wait on
 *  something taken off (Dress again); the rest arm at once. */
export const DO_TILES: (Tile & { station?: boolean; wardrobe?: boolean; door?: boolean })[] = [
  { key: 'sit', label: 'Sit', icon: 'sit', station: true },
  { key: 'lie', label: 'Lie down', icon: 'lie-down', station: true },
  { key: 'kneel', label: 'Kneel', icon: 'kneel' },
  { key: 'warm', label: 'Warm', icon: 'warm', station: true },
  { key: 'gaze', label: 'Gaze out', icon: 'gaze', station: true },
  { key: 'work', label: 'Work', icon: 'work', station: true },
  { key: 'stand', label: 'Stand', icon: 'stand' },
  // FACE AWAY / FACE TOWARDS (db/bind_gate.face): the `face` token. Outside a
  // hold it just turns the body; inside, the bind table answers.
  { key: 'face_away', label: 'Face away', icon: 'back' },
  { key: 'face_toward', label: 'Face towards', icon: 'face' },
  // Standalone eat/drink removed (Epic S1b): food & drink come from real boards, casks, bottles, or venues.
  // THE TOAST (Living Inn H): a round of ale for the company in the talk and
  // the party who stand in the room, paid once to the house. Only in a venue;
  // the server refuses it anywhere else, and with nobody to drink with.
  { key: 'toast', label: 'Raise a toast', icon: 'drink',
    hint: 'Stand the company a cup of ale — the house takes its price',
    show: (c) => c.inVenue },
  { key: 'dress', label: 'Dress', icon: 'dress', wardrobe: true },
  { key: 'undress', label: 'Undress', icon: 'undress', wardrobe: true },
  { key: 'redress', label: 'Dress again', icon: 'redress', wardrobe: true },
  { key: 'close_door', label: 'Close the door', icon: 'door', door: true },
  { key: 'bolt_door', label: 'Bar the door', icon: 'door', door: true },
  { key: 'unbolt_door', label: 'Unbar the door', icon: 'door', door: true },
  { key: 'let_go', label: 'Let go', icon: 'let-go' },
  // WALK TO... (walk-together P4): walking is a chip in a talk - a place
  // picker; the walk is performed (or proposed to a held partner) with the
  // next Send, never at once.
  { key: 'walk', label: 'Walk to…', icon: 'go-to',
    hint: 'Walk to another place - said with your next line' },
];

/** The Walk chip for a place (the picker's, the body ring's, a clicked door's
 *  or stairs' own): `place_id` is where; a clicked point rides along. */
export function walkToken(
  placeId: string, placeName: string, point?: ComposedToken['point'],
): ComposedToken {
  return {
    verb: 'walk', place_id: placeId, ...(point ? { point } : {}),
    label: `Walk to ${placeName}`,
  };
}

/** The wardrobe's three verbs — one of them a line (one family). */
export const WARDROBE_VERBS = ['dress', 'undress', 'redress'];

/** The Emote drawer: a subset of dialogue_actions._EMOTES a lord would
 *  reach for on purpose (every key here is in that set). */
export const EMOTE_TILES: Tile[] = [
  { key: 'nod', label: 'Nod', icon: 'nod' },
  { key: 'smile', label: 'Smile', icon: 'smile' },
  { key: 'grin', label: 'Grin', icon: 'grin' },
  { key: 'laugh', label: 'Laugh', icon: 'laugh' },
  { key: 'sigh', label: 'Sigh', icon: 'sigh' },
  // Bow and curtsy left the drawer (user, 2026-11-03): they are actions on
  // the person wheel (act_engine GESTURE_ACTS), with their own bends.
  { key: 'wink', label: 'Wink', icon: 'wink' },
  { key: 'shrug', label: 'Shrug', icon: 'shrug' },
  { key: 'frown', label: 'Frown', icon: 'frown' },
  { key: 'glare', label: 'Glare', icon: 'glare' },
  { key: 'blush', label: 'Blush', icon: 'blush' },
  { key: 'weep', label: 'Weep', icon: 'weep' },
];

/** Hold hands (the user, 2026-10-04): a ROMANTIC touch between grown souls,
 *  and the FRIENDLY hand of a parent with a child when a minor is party. It
 *  is drawn in the Romantic group, and in the Friendly one in its place when
 *  `offerTilesFor` is told a minor is party (db/contact_engine.is_romantic is
 *  the server's mirror). */
const HOLD_HANDS_TILE: Tile = { key: 'hold_hands', label: 'Hold hands', icon: 'hold-hands' };

/** The unilateral tender hands (db/contact_engine.TENDER_TOUCH_VERBS): no
 *  handshake, no ask — the lord's chip lands them. Each is armed as ITS OWN
 *  verb (`touch`, `peck`, `stroke`, `caress`), never as another, and the
 *  server words it. `stroke` and `caress` are ROMANTIC (ROMANTIC_OFFERS). */
export const TENDER_HANDS = new Set(['touch', 'peck', 'stroke', 'caress']);

/** The Offer drawer, in its groups, for two GROWN souls. Offer holds only real
 *  handshakes; touch, peck, stroke and caress now live on the person wheel's
 *  Friendly/Romantic rings; stroke is folded into caress (2026-10-07, user).
 *  Read through `offerTilesFor` — a minor party takes the Romantic group away. */
export const OFFER_TILES: { group: string; rose: boolean; tiles: Tile[] }[] = [
  {
    group: 'Friendly',
    rose: false,
    tiles: [
      { key: 'hug', label: 'Hug', icon: 'hug', hint: 'A friendly hug — brief, for one turn' },
      { key: 'arm', label: 'Your arm', icon: 'offer-arm' },
      { key: 'dance', label: 'Dance', icon: 'dance-pair' },
      // 2026-10-25 (chip audit): a bystander in the room is called into the talk.
      { key: 'invite', label: 'Invite to join us', icon: 'hand',
        hint: 'Call someone standing here into the talk' },
      { key: 'offer_drink', label: 'Offer drink', icon: 'drink',
        hint: 'Pour a cup from a carried bottle, stash, or stocked board',
        show: (c) => !!c.hasDrinkSource },
    ],
  },
  {
    // GIFTS (2026-10-25, user): held out, not pressed - the one handshake; the
    // coin or the thing changes hands only if they take it.
    group: 'Gifts',
    rose: false,
    tiles: [
      { key: 'give', label: 'Give coin', icon: 'purse', hint: 'Hold out coin - they may take it, or refuse it' },
      { key: 'give_item', label: 'Give a thing', icon: 'hand', hint: 'Hold out something you carry - they may take it, or refuse it' },
    ],
  },
  {
    // A CONTEST (user, 2026-11-02): an arm-wrestle is OFFERED, never forced -
    // the soul takes it up or turns it down in her own words, and a stake is
    // risked only if she can cover it. Moved here from the Combat ring ("it's
    // not really a combat"). Both tiles send the one verb; pride is amount 0.
    group: 'A contest',
    rose: false,
    tiles: [
      { key: 'arm_wrestle', label: 'Arm-wrestle for a stake', icon: 'overpower',
        hint: 'Best of three - the stake below from each of you; the winner takes it' },
      { key: 'arm_wrestle_pride', label: 'Arm-wrestle for pride', icon: 'overpower',
        hint: 'Best of three - no coin on it' },
    ],
  },
  {
    group: 'Romantic',
    rose: true,
    tiles: [
      HOLD_HANDS_TILE,
      { key: 'embrace', label: 'Embrace', icon: 'embrace', hint: 'A romantic embrace — held until one of you lets go' },
      { key: 'kiss', label: 'Kiss', icon: 'kiss' },
      { key: 'lie_beside', label: 'Lie beside', icon: 'lie-beside' },
      { key: 'be_intimate', label: 'Be intimate', icon: 'be-intimate' },
      {
        key: 'break_up',
        label: 'End the affair',
        icon: 'leave-us',
        hint: 'End what is between you; neither of you will forget it',
        show: (c) => !!c.lover,
      },
    ],
  },
  {
    // CONSENSUAL FEEDING (vampires R6): a vampire lord asks to drink; any
    // lord (mortal or vampire sire) may bare their throat to a known vampire.
    group: 'Blood',
    rose: false,
    tiles: [
      { key: 'ask_drink', label: 'Ask to drink', icon: 'drink',
        show: (c) => c.playerVampire },
      { key: 'offer_neck', label: 'Offer your throat', icon: 'embrace',
        show: (c) => c.knownVampire },
    ],
  },
];

/** THE MINOR FENCE (2026-10-04): the Offer drawer's groups when a minor is
 *  party to the offer (the target, or the lord himself — the roster's
 *  `minor` flag). The Romantic group is not drawn at all — Lie together's
 *  greyed tile goes with it, DialoguePanel draws that inside the Romantic
 *  group — and Hold hands is drawn in the Friendly group, in the place it
 *  held there before it became romantic. Grown souls get OFFER_TILES. */
export function offerTilesFor(minor: boolean, fade: boolean = false): typeof OFFER_TILES {
  const base = !minor
    ? OFFER_TILES
    : OFFER_TILES
        // No contest with a child either: the server refuses it (a wager,
        // a strain of the arm) — the tile would only ever be turned down.
        .filter((g) => g.group !== 'Romantic' && g.group !== 'A contest')
        .map((g) => (g.group !== 'Friendly' ? g : {
          ...g,
          tiles: [...g.tiles.slice(0, 2), HOLD_HANDS_TILE, ...g.tiles.slice(2)],
        }));
  if (!fade) return base;
  return base.map((g) => ({
    ...g,
    tiles: g.tiles.map((t) => (t.key === 'be_intimate'
      ? { ...t, hint: 'Draws the curtain: an hour passes' }
      : t)),
  }));
}

/** The offers a minor party bars (db/contact_engine.is_romantic with
 *  `minor_party`): everything the Romantic group holds EXCEPT hold_hands,
 *  plus the child deed. The server refuses them whatever the client draws. */
export const ROMANTIC_OFFERS = new Set(['embrace', 'kiss', 'lie_beside',
  'be_intimate', 'lie_together', 'lie_with', 'stroke', 'caress']);

/** THE CHILD DEED (2026-09-27): in play mode, offered inside an intimate
 *  hold with its partner (or any hold when `pair.lie_together_open` holds).
 *  In fade to black, NOT drawn at all in the Offer drawer — the fade banner
 *  asks instead. */
export const LIE_TOGETHER_TILE: Tile & { hint: string } = {
  key: 'lie_together', label: 'Intercourse', icon: 'lie-with',
  hint: 'may get a child',
};

/** The Attempt drawer: mechanical trigger attempts only (bugs/inbox 20261209-154625).
 *  Persuade, Seduce, and Deceive are left to free prose & LLM judgement; Pry and
 *  Intimidate are strictly scoped to "For what they know of…" intel extraction
 *  (backend challenge.py keeps all rules for Keep quiet…, NPCs, and probes). */
export const ATTEMPT_TILES: Tile[] = [
  { key: 'extraction', label: 'Pry', icon: 'pry',
    hint: 'Press them for what they know of a matter or a soul' },
  { key: 'intimidation', label: 'Intimidate', icon: 'intimidate',
    hint: 'Lean on them for what they know of a matter or a soul' },
  { key: 'bribery', label: 'Bribe', icon: 'bribe' },
  // HAGGLE only with the shop's keeper in the talk (cases C6a): no one else here sells him
  // anything. The Toll wedge keeps its own haggle at the bar.
  { key: 'haggle', label: 'Haggle', icon: 'haggle', show: (c) => !!c.shopKeeper },
  // THE BITE (vampires R8): a vampire lord's alone.
  { key: 'bite', label: 'Bite', icon: 'drink', show: (c) => c.playerVampire },
];

/** Attempt ctypes whose only player-facing stake is "For what they know of…". */
export const INFO_ONLY_CTYPES: readonly string[] = ['extraction', 'intimidation'];

/** The Force row in the Attempt drawer (bugs/inbox 20261209-154625): bare blows
 *  arm contact chips; Fight / Draw weapon / Restrain open the live fight engine. */
export const FORCE_TILES: (Tile & { warn?: boolean })[] = [
  { key: 'slap', label: 'Slap', icon: 'push-away', warn: true,
    hint: 'Strike them across the face — said with your next line' },
  { key: 'shove', label: 'Shove', icon: 'push-away', warn: true,
    hint: 'Shove them back — said with your next line' },
  { key: 'fight', label: 'Fight', icon: 'violence', warn: true,
    hint: 'Square up with your fists' },
  { key: 'draw_steel', label: 'Draw weapon', icon: 'swords', warn: true,
    hint: 'Draw steel — guards will not stand by' },
  { key: 'restrain', label: 'Restrain', icon: 'overpower', warn: true,
    hint: 'Lay hold of them' },
];

/** The Attempt drawer's UNDERHANDED pair (action surfaces): no stake and no
 *  challenge dice — the server runs crime_actions' own notice roll. Lift
 *  arms at once; Plant asks which carried thing first. */
export const COVERT_TILES: Tile[] = [
  { key: 'pickpocket', label: 'Lift their purse', icon: 'sneak',
    hint: 'Slip a hand to their purse — they, or anyone watching, may notice' },
  { key: 'plant', label: 'Plant something', icon: 'hand',
    hint: 'Leave something you carry on them, unseen — if you can' },
];

/** The stake bar (db/challenge.py STAKE_TIERS) — `{their}` is filled with
 *  the target's pronoun-free word ("their"). */
export const STAKES: { key: string; label: string }[] = [
  { key: 'small', label: 'A small ask' },
  { key: 'favour', label: 'A real favour' },
  { key: 'against', label: 'Against their interest' },
  { key: 'grave', label: 'A grave ask' },
];

/** THE INFO STAKE (cases C6a; db/challenge.py INFO_CTYPES): Pry, Bribe and
 *  Intimidate may be FOR what the soul knows of a matter or of a soul - a
 *  picker asks which, and the token carries `about`. The server rolls it at
 *  the favour tier, whatever the soul holds. */
export const INFO_STAKE = { key: 'info', label: 'For what they know of…' };
export const INFO_CTYPES: readonly string[] = ['extraction', 'bribery', 'intimidation'];

/** The bite's own stakes (db/challenge.py BITE_STAKES): what is taken (Drain / Kill / Turn). */
export const BITE_STAKES: { key: string; label: string; warn?: string }[] = [
  { key: 'drain', label: 'Drink, and let them live' },
  { key: 'kill', label: '⚠ Drink them dry', warn: 'Irreversible — drains them to death' },
  { key: 'turn', label: '⚠ Make them as you are', warn: 'Irreversible — turns them into a vampire' },
];

/** The Command drawer (main._COMMAND_DOS). `ask` says what the tile still
 *  needs after its target: a place, a person, a span of time, or nothing. */
export const COMMAND_TILES: (Tile & {
  ask: 'none' | 'place' | 'person' | 'minutes' | 'word' | 'text' | 'order';
  /** The first question: who is to CARRY the order (never its quarry). */
  who: string;
  /** What the order does, on hover. */
  tip: string;
  /** The `do` sent, when it is not the key (the two Wait tiles). */
  cmd?: string;
  /** A Wait tile's post. */
  where?: 'here' | 'without';
  /** An order for the lord's OWN page (the valet's duties): it goes to him
   *  without a "who?" question, and needs him at hand. */
  page?: boolean;
})[] = [
  { key: 'leave', label: 'Leave us…', icon: 'leave-us', ask: 'minutes',
    who: 'Who is to leave?', tip: 'Send them out of this room for a while' },
  { key: 'fetch', label: 'Fetch…', icon: 'fetch', ask: 'person',
    who: 'Who is to fetch?', tip: 'Send them to bring someone to you' },
  { key: 'fetch_drink', label: 'Fetch drink', icon: 'drink', ask: 'none',
    who: 'Who is to fetch drink?', tip: 'Send a servant for ale or wine from the castle cellar' },
  { key: 'go', label: 'Go to…', icon: 'go-to', ask: 'place',
    who: 'Who is to go?', tip: 'Send them to another room, to stay a while' },
  { key: 'follow_me', label: 'Follow me', icon: 'follow-me', ask: 'none',
    who: 'Who is to follow you?', tip: 'Bid them keep at your heel, room to room' },
  // GO HOME (Living Towns): away from home, one of your company takes the
  // road home alone. Drawn only while the chip menu names someone of the
  // talk who can be sent (chip_menu.go_home).
  { key: 'go_home', label: 'Go home', icon: 'house', ask: 'none',
    who: 'Who is to go home?', tip: 'Bid them leave you here and take the road home' },
  // FETCH MY ORDER (Q1): a household servant of the keep rides to the shop for one of the lord's
  // open orders, pays what is owed and brings it home. Drawn only while the chip menu names a
  // servant of the talk who may go AND an order stands open (chip_menu.fetch_order).
  { key: 'fetch_order', label: 'Fetch my order…', icon: 'satchel', ask: 'order',
    who: 'Who is to fetch it?', tip: 'Send them to the shop for an order you placed: they pay what is owed and bring it home' },
  { key: 'release', label: 'As you were', icon: 'as-you-were', ask: 'none',
    who: 'Whose order is lifted?',
    tip: 'Lift an order you gave them earlier — their hours are their own again' },
  // ASKS ITS OWN WORDS (user 11-08): it used to take the line sent with it as
  // the wish, so a stray click made a remark the lord's form of address. Now
  // the chip asks, and only its answer is the wish; the spoken line is talk.
  { key: 'address', label: 'Address me…', icon: 'address', ask: 'text',
    who: 'Who is to address you so?',
    tip: 'Tell them how to address you; a plain "my lord" or "my lady" puts it back' },
  // YOUR PAGE (the valet's errands and posts, moved here from the right-click
  // menu by the action-surfaces epic — the server calls the same helpers).
  { key: 'word', label: 'Send with a word…', icon: 'scroll', ask: 'word', page: true,
    who: 'Your page', tip: 'Send your page to carry word to someone' },
  // ARRANGE A MEETING (calendar epic P4): no token — the appointment
  // composer opens, door 'page'. Several souls, a venue, an hour.
  { key: 'arrange', label: 'Arrange a meeting…', icon: 'known', ask: 'none', page: true,
    who: 'Your page', tip: 'Have your page ask several souls to meet you at a place and an hour' },
  { key: 'help_dress', label: 'Help me dress', icon: 'dress', ask: 'none', page: true,
    who: 'Your page', tip: 'Have your page or handmaid dress you from what is within reach' },
  { key: 'attend', label: 'Attend me', icon: 'stand', ask: 'none', page: true,
    who: 'Your page', tip: 'Call your page back to your heel — leave and any post are lifted' },
  { key: 'wait_here', cmd: 'wait', where: 'here', label: 'Wait here', icon: 'post', ask: 'none',
    page: true, who: 'Your page', tip: 'Bid your page hold this room until you call' },
  { key: 'wait_without', cmd: 'wait', where: 'without', label: 'Wait without', icon: 'door',
    ask: 'none', page: true, who: 'Your page',
    tip: 'Bid your page wait without the door until you call' },
  { key: 'dismiss_page', label: 'Give leave till the morrow', icon: 'leave-us', ask: 'none',
    page: true, who: 'Your page',
    tip: 'Give your page leave till the morrow — the reminders fall silent' },
];

/** The offerer's pronouns from the server's `gender` ('Male'/'Female'); 'they'
 *  only when it is not known (bug inbox 2026-11-15: "offers you their bed" read
 *  as no one in particular, and the sex is known on every soul). */
export function offerPronouns(gender: string | null | undefined): { obj: string; poss: string } {
  const g = (gender ?? '').trim().toLowerCase();
  if (g === 'female' || g === 'f') return { obj: 'her', poss: 'her' };
  if (g === 'male' || g === 'm') return { obj: 'him', poss: 'his' };
  return { obj: 'them', poss: 'their' };
}

/** The noun an offer is spoken of by ("offers you an embrace").
 *  (2026-11-15) Lying beside and intercourse are told apart in plain words: the
 *  strip once said "offers you their bed" for intercourse, and the player could not
 *  tell sleep from sex. Lying beside says it is lying; intercourse says so. */
export function offerNoun(what: string, gender?: string | null): string {
  const p = offerPronouns(gender);
  return ({
    hug: 'a hug', embrace: 'an embrace', kiss: 'a kiss', dance: 'a dance',
    arm: `${p.poss} arm`, hold_hands: 'a hand to hold',
    lie_beside: `a place to lie beside ${p.obj}`,
    lie_with: 'intercourse', lie_together: 'intercourse', be_intimate: 'intimacy',
    offer_neck: `${p.poss} throat`, ask_drink: 'a drink of your blood',
    offer_drink: 'a cup of drink',
  } as Record<string, string>)[what] ?? 'something';
}

/**
 * A token's FAMILY: arming a second chip of the same family replaces the
 * first. One posture at a time (you cannot sit and lie), one offer or answer,
 * one attempt and one command (the server ignores a second of each), one
 * emote. Everything else keys on its verb.
 */
export function tokenFamily(t: ComposedToken): string {
  const v = (t.verb || '').toLowerCase();
  if (['sit', 'lie', 'kneel', 'warm', 'gaze', 'work', 'stand', 'light', 'snuff',
       'lay_mat', 'roll_mat'].includes(v)) return 'posture';
  // One turn and one shift of the hold a line (db/bind_gate).
  if (v === 'face' || v === 'shift') return v;
  if (['offer', 'take', 'decline', 'step', 'hug', 'embrace', 'kiss', 'dance',
       'arm', 'touch', 'stroke', 'caress', 'peck',
       // chip audit 2026-10-12: End the affair is a reach on the server (one
       // a turn); unlisted here it stacked beside another reach chip.
       'break_up',
       // 2026-10-25 (comb u6): a gift is held out like a hug - the server takes one offer a turn
       'give', 'give_item',
       // 2026-11-02: an arm-wrestle is an offer too - one a turn, it replaces another
       'arm_wrestle',
       // Living Towns: a loan asked of a lender is an offer too - one a turn
       'loan',
       // Q2: the way asked of a soul rides the same held channel - one reach a turn
       'ask_way', 'witch_craft_offer', 'witch_initiate', 'witch_coven_invite'].includes(v)) return 'reach';
  // ONE ATTEMPT a line (cases C5g-2a review): the server keeps a single attempt slot, so a
  // go-between (spread_for_me) and a sworn witness (swear_to) replace an armed attempt.
  if (v === 'spread_for_me' || v === 'swear_to') return 'attempt';
  if (v === 'attempt' || v === 'command' || v === 'emote') return v;
  if (v === 'keep_drink') return t.do === 'offer_drink' ? 'reach' : 'command';
  // One change of clothes a line: dress, undress or dress again.
  if (WARDROBE_VERBS.includes(v)) return 'wardrobe';
  // C5: ONE plot ask a line (the server takes the first and drops the rest):
  // asking for backing and asking for a part replace each other.
  if (v === 'plot_recruit' || v === 'plot_support') return 'plot_ask';
  // ONE asking chip a line (the server's _ask_about_done takes the first): asking
  // about someone, about a matter (cases C5b) or what is being said, pressing a soul
  // on his testimony or putting evidence to him (cases C5d: the same gate) replace each other.
  if (v === 'ask_about' || v === 'ask_news' || v === 'ask_matter'
      || v === 'press_testimony' || v === 'confront_testimony') return 'ask';
  // ONE TELLING a line (cases C5g-2a): telling a deed, a new tale and a matter of his
  // replace each other. A go-between and a sworn witness ride the attempt family (above).
  if (v === 'tell' || v === 'plant' || v === 'tell_matter') return 'telling';
  return `verb:${v}`;
}

/** The hold offers that put two bodies together (the Offer drawer's, and
 *  the bare verbs the wheel may send). */
const HOLD_OFFERS = new Set(['embrace', 'arm', 'dance', 'hold_hands', 'lie_beside',
  'be_intimate', 'lie_together', 'hug']);
/** Posture and station verbs (incl. the floor: sit/lie with target 'floor'). */
const BODY_POSTURES = new Set(['sit', 'lie', 'kneel', 'stand', 'warm', 'gaze', 'work',
  'lay_mat', 'roll_mat',
  // chip audit 2026-10-12: the server counts light/snuff as body moves
  // (tokenFamily already calls them postures); the client missed them.
  'light', 'snuff']);
/** The contempt blows (contact_engine.MEAN_VERBS; `push_away` is the
 *  server's alias for `push`). */
const CONTEMPT = new Set(['slap', 'shove', 'push', 'push_away']);

/**
 * ONE BODY MOVE A TURN (action surfaces): is this chip a movement of the
 * lord's body? Postures and stations (the floor included), the hold offers,
 * a turn / shift / let-go of a hold, a door, a contempt blow. NOT drink,
 * eat, the wardrobe, emotes, commands, attempts, drama or a peck. A second
 * body move replaces the first. The server's `_is_body_move` is the mirror.
 */
export function isBodyMove(t: ComposedToken): boolean {
  const v = (t.verb || '').toLowerCase();
  if (BODY_POSTURES.has(v)) return true;
  if (v === 'offer') return HOLD_OFFERS.has((t.what || '').toLowerCase());
  if (HOLD_OFFERS.has(v)) return true;
  if (v === 'face' || v === 'shift' || v === 'let_go') return true;
  if (v === 'door') return true;
  // Walking is a body move too (the server's `_is_body_move`): one a turn.
  if (v === 'walk') return true;
  // chip audit 2026-10-12: a pose-wheel `place` chip moves the body for the
  // server too; unlisted here, a second body move armed beside it was refused.
  if (v === 'place') return true;
  return CONTEMPT.has(v);
}

/** A chip's words when the token brought none (a door from the tier). */
export function tokenLabel(t: ComposedToken): string {
  if (t.label) return t.label;
  if (t.verb === 'door') {
    const d = (t.do || 'open').replace(/_/g, ' ');
    return `${d.charAt(0).toUpperCase()}${d.slice(1)} the door`;
  }
  return t.verb;
}

// --- the council's chips -------------------------------------------------
//
// The council strip's buttons ARM a chip, exactly as a deed tile does, and
// the lord may type a line to ride with it. Unlike a deed chip it never
// reaches /api/chat: a chat turn would make a councillor answer between the
// lord's words and the act, so parley.ts spoke the line (POST
// /api/council/say - filed, answered by no one) and then runs the act through
// the same council endpoint the button used to call. `verb: 'council'` is
// client-only; the server never sees it as a token.

/** What a council chip can do across the guided 5-step sitting. */
export type CouncilAct =
  | 'division'
  | 'decree_so'
  | 'decree_down'
  | 'overrule_so'
  | 'overrule_down'
  | 'chair_motion'
  | 'put_proposal'
  | 'ratify_accept'
  | 'ratify_overrule'
  | 'next_matter'
  | 'adjourn'
  | 'sound'
  | 'defer'
  // THE LORD'S CASTING VOTE on an even count (user 12-02): Aye / Nay
  | 'cast_so'
  | 'cast_down';

export const COUNCIL_VERB = 'council';

export function isCouncilToken(t: ComposedToken): boolean {
  return t.verb === COUNCIL_VERB;
}

/** The last division counted, as the strip speaks of it. */
export interface CouncilLastCount {
  motion: string;
  tally: { for: number; against: number; abstain: number };
  standing: 'carried' | 'rejected' | 'tied';
}

/**
 * THE LAST COUNT, only while it is still the lord's to overrule: the sitting
 * stands in legacy phase 'counted' (a division of THIS matter was counted and
 * nothing has been moved since) and no motion is on the floor. Step 4 uses
 * `phase === 'counted_pending'` + `counted_pending` directly instead.
 */
export function councilLastCount(state: CouncilStatePayload | null | undefined): CouncilLastCount | null {
  if (!state?.live || state.mode === 'court' || state.motion || state.phase !== 'counted') return null;
  const lc = state.last_counted ?? null;
  if (!lc) return null;
  const t = lc.tally ?? { for: 0, against: 0, abstain: 0 };
  const v = String(lc.verdict ?? '').trim().toLowerCase();
  const standing: 'carried' | 'rejected' | 'tied' =
    v === 'carried' || v === 'rejected'
      ? v
      : t.for > t.against ? 'carried' : t.against > t.for ? 'rejected' : 'tied';
  return { motion: lc.motion, tally: t, standing };
}

/**
 * WHICH COUNCIL CHIPS CAN ACT, from the state the strip is drawn from — the
 * one gate for the buttons AND for a chip already armed (a chip armed on one
 * state is set down when the next no longer allows it).
 *   matter          — chair_motion, decree_so/_down, put_proposal (if any), adjourn
 *   debate          — division, decree_so/_down, adjourn; cast_so/_down on an even count
 *   dividing        — none (hands are going up)
 *   counted_pending — ratify_accept, ratify_overrule, adjourn
 *   between_matters — next_matter (if waiting), put_proposal (if any), adjourn
 *   counted         — legacy fallback (overrule_so/_down, chair_motion, next_matter, adjourn)
 */
export function councilGates(state: CouncilStatePayload | null | undefined): Record<CouncilAct, boolean> {
  // The lord's moot is not a council: no division, no decree, no overrule.
  const live = !!state?.live && state?.mode !== 'court';
  const phase = state?.phase ?? (state?.motion ? 'debate' : 'matter');
  const lc = councilLastCount(state);
  // set-aside rows (deferred_until) wait for a later sitting (C5f): not 'waiting' here
  const waitingAgenda = (state?.agenda ?? []).filter((a) => !a.on_floor && !((a.deferred_until ?? 0) > 0));
  const hasWaiting = !!state?.next_matter || (state?.agenda_count ?? 0) > 0 || waitingAgenda.length > 0;
  const debateMotion = live && phase === 'debate' && !!state?.motion;
  return {
    division: debateMotion,
    decree_so: debateMotion || (live && phase === 'matter'),
    decree_down: debateMotion || (live && phase === 'matter'),
    // the server's own word that a division counted even (council_tie)
    cast_so: debateMotion && !!state?.casting_open,
    cast_down: debateMotion && !!state?.casting_open,
    overrule_so: !!lc && lc.standing !== 'carried',
    overrule_down: !!lc && lc.standing !== 'rejected',
    chair_motion: live && (phase === 'matter' || phase === 'counted'),
    put_proposal: live && (phase === 'matter' || phase === 'between_matters' || phase === 'counted') && !!state?.has_proposal,
    ratify_accept: live && phase === 'counted_pending',
    ratify_overrule: live && phase === 'counted_pending',
    next_matter: live && (phase === 'between_matters' || phase === 'counted') && hasWaiting,
    adjourn: live && phase !== 'dividing',
    // Reading the room asks nothing of the count: any phase but a division
    // or a count awaiting the lord's word (user 11-21).
    sound: live && phase !== 'dividing' && phase !== 'counted_pending',
    // Set aside the matter on the floor (Steps 1-3) to the next sitting.
    defer: live && (phase === 'matter' || phase === 'debate'),
  };
}

export interface CouncilTokenOpts {
  label?: string;
  sendLabel?: string;
  spec?: Record<string, unknown> | null;
  matter_id?: string | null;
  hint?: string;
  warn?: boolean;
}

/** Short Send-button suffix for a council act ("Send · Count the hands"). */
export function councilSendLabel(t: ComposedToken): string {
  if (t.council_send_label) return `Send · ${t.council_send_label}`;
  const suffix = ({
    division: 'Count the hands',
    decree_so: 'Approve decree',
    decree_down: 'Reject decree',
    overrule_so: 'Overrule',
    overrule_down: 'Overrule',
    chair_motion: 'Put to a vote',
    put_proposal: 'Put to a vote',
    ratify_accept: 'Accept vote',
    ratify_overrule: 'Overrule',
    next_matter: 'Next matter',
    adjourn: 'Close council',
    cast_so: 'Cast: Aye',
    cast_down: 'Cast: Nay',
  } as Record<string, string>)[t.do ?? ''] ?? 'Send';
  return suffix === 'Send' ? 'Send' : `Send · ${suffix}`;
}

/** The chip a council button arms. */
export function councilToken(
  act: CouncilAct,
  state?: CouncilStatePayload | null,
  opts?: CouncilTokenOpts,
): ComposedToken {
  const cpCarried = !!state?.counted_pending?.carried;
  const defaultLabel = ({
    division: 'Count the hands',
    decree_so: 'Approve by decree',
    decree_down: 'Reject by decree',
    overrule_so: 'Overrule: rule it so',
    overrule_down: 'Overrule: rule it down',
    chair_motion: 'Put to a vote',
    put_proposal: 'Put to a vote',
    ratify_accept: 'Accept the vote',
    ratify_overrule: cpCarried ? 'Overrule: rule it down' : 'Overrule: rule it so',
    next_matter: state?.next_matter?.label
      ? `Next matter › ${state.next_matter.label}`
      : 'Next matter',
    adjourn: 'Close council',
    sound: 'Sound out the table',
    defer: 'Set the matter aside',
    cast_so: 'Casting vote: Aye',
    cast_down: 'Casting vote: Nay',
  } as Record<CouncilAct, string>)[act];
  const defaultWarn = act === 'ratify_overrule' || act === 'overrule_so' || act === 'overrule_down';
  const tok: ComposedToken = {
    verb: COUNCIL_VERB,
    do: act,
    label: opts?.label ?? defaultLabel,
  };
  if (opts?.sendLabel) tok.council_send_label = opts.sendLabel;
  if (opts?.spec) tok.council_spec = opts.spec;
  if (opts?.matter_id) tok.matter_id = opts.matter_id;
  if (opts?.hint) tok.hint = opts.hint;
  if (opts?.warn ?? defaultWarn) tok.warn = true;
  return tok;
}

/** Does this armed chip already answer the suggestion? */
export function tokenMatches(t: ComposedToken, hit: NudgeHit): boolean {
  const s = hit.token;
  if (!s) {
    // A suggestion that opens a drawer is answered by any chip of its kind.
    if (hit.tab === 'attempt') return t.verb === 'attempt' && (!hit.ctype || t.ctype === hit.ctype);
    if (hit.tab === 'command') return t.verb === 'command' && (!hit.cmd || t.do === hit.cmd);
    if (hit.tab === 'do') return t.verb === hit.verb;
    if (hit.tab === 'offer') return t.verb === 'offer' && (!hit.what || t.what === hit.what);
    return false;
  }
  if (s.verb !== t.verb) return false;
  if (s.what && s.what !== t.what) return false;
  if (s.do && s.do !== t.do) return false;
  return true;
}

/** One nudge the draft set off. `token` is a ready chip (it still needs the
 *  player's click); without one the suggestion opens its drawer instead. */
export interface NudgeHit {
  tab: FolioTab;
  label: string;
  verb?: string;
  what?: string;
  cmd?: string;
  ctype?: string;
  token?: ComposedToken;
}

/**
 * THE NUDGE TABLE. Each row: the words that set it off (whole words,
 * case-blind), the tab that glows, the suggestion's label, and what a click
 * does. Rows needing a target leave `token` unset: the click opens the
 * drawer with the tile's flow, which asks whom. Emotes are only suggested
 * from the player's own *asterisk* beats.
 */
const NUDGE_ROWS: {
  re: RegExp;
  hit: Omit<NudgeHit, 'token'> & { token?: ComposedToken };
  beatOnly?: boolean;
}[] = [
  { re: /\b(bring|fetch|get|pour)\s+(?:me|us|a|an|some|the)?\s*(?:a\s+|some\s+)?(?:cup|goblet|horn|jug|flagon|bottle)?(?:\s+of)?\s*(?:wine|ale|mead|beer|drink)\b/i,
    hit: { tab: 'command', label: 'Fetch drink?', cmd: 'fetch_drink' } },
  { re: /\b(sit|be seated|take a seat|sit down)\b/i,
    hit: { tab: 'do', label: 'Sit?', verb: 'sit' } },
  { re: /\blie down\b|\blay me down\b/i,
    hit: { tab: 'do', label: 'Lie down?', verb: 'lie' } },
  { re: /\bkneel\b/i,
    hit: { tab: 'do', label: 'Kneel?', verb: 'kneel',
           token: { verb: 'kneel', label: 'Kneel' } } },
  { re: /\b(stand up|get up)\b/i,
    hit: { tab: 'do', label: 'Rise?', verb: 'stand',
           token: { verb: 'stand', label: 'Rise' } } },
  { re: /\bwarm (myself|my hands|by the fire)\b/i,
    hit: { tab: 'do', label: 'Warm yourself?', verb: 'warm' } },
  // THE WARDROBE (clothes-values phase 2). No row carries a ready chip: Dress
  // opens the wardrobe, Undress asks first in company.
  { re: /\b(undress|disrobe|strip|take off (my|these|the) (clothes|things|gown|tunic|cloak))\b/i,
    hit: { tab: 'do', label: 'Undress?', verb: 'undress' } },
  { re: /\b(dress again|put (my|the) clothes back on|dress myself again)\b/i,
    hit: { tab: 'do', label: 'Dress again?', verb: 'redress' } },
  { re: /\b(get dressed|dress myself|change (my )?clothes|put on (my|a|the)|change into|clothe myself|my (gown|cloak|mantle|tunic|kirtle|hood|surcoat))\b/i,
    hit: { tab: 'do', label: 'Dress?', verb: 'dress' } },
  { re: /\blet (you |her |him |them )?go\b|\brelease you\b/i,
    hit: { tab: 'do', label: 'Let go?', verb: 'let_go',
           token: { verb: 'let_go', label: 'Let go' } } },
  { re: /\bkiss(?:\s+(?:me|you)\b|\s*$|[.!?,;]|\s*\*)/i, hit: { tab: 'offer', label: 'Kiss?', what: 'kiss' } },
  { re: /\b(?:embrace|hold me(?!\s+(?:to|responsible|accountable|liable|back|down|up|dear|in)\b))/i, hit: { tab: 'offer', label: 'Embrace?', what: 'embrace' } },
  { re: /\bhug\b/i, hit: { tab: 'offer', label: 'Hug?', what: 'hug' } },
  { re: /\bdance\b/i, hit: { tab: 'offer', label: 'Dance?', what: 'dance' } },
  { re: /\b(my arm|take my arm|your arm)\b/i, hit: { tab: 'offer', label: 'Your arm?', what: 'arm' } },
  { re: /\bhold (my |your )?hands?\b/i, hit: { tab: 'offer', label: 'Hold hands?', what: 'hold_hands' } },
  { re: /\blie with\b|\bto bed\b|\bmy bed\b/i, hit: { tab: 'offer', label: 'Intercourse?', what: 'lie_together' } },
  { re: /\b(fetch|bring (me|him|her|them)|send for|summon)\b(?![^.!?,;]*\b(?:wine|ale|mead|beer|drink|cup|goblet|horn|jug|flagon|bottle)\b)/i,
    hit: { tab: 'command', label: 'Fetch?', cmd: 'fetch' } },
  { re: /\b(leave us|leave the room|get out|begone|go away|out with you|wait outside|leave me)\b/i,
    hit: { tab: 'command', label: 'Leave us?', cmd: 'leave' } },
  { re: /\bgo (to|and wait in|down to|up to)\b/i,
    hit: { tab: 'command', label: 'Go to?', cmd: 'go' } },
  { re: /\b(follow me|come with me|walk with me|attend me)\b/i,
    hit: { tab: 'command', label: 'Follow me?', cmd: 'follow_me' } },
  { re: /\b(as you were|at ease|carry on)\b/i,
    hit: { tab: 'command', label: 'As you were?', cmd: 'release' } },
  { re: /\b(call me|address me as|you will call me)\b/i,
    hit: { tab: 'command', label: 'Address me?', cmd: 'address' } },
  { re: /\b(or else|i warn you|you will regret|threaten)\b/i,
    hit: { tab: 'attempt', label: 'Intimidate?', ctype: 'intimidation' } },
  { re: /\b(bribe|coin for you|silver for you|i('ll| will) pay you|a purse)\b/i,
    hit: { tab: 'attempt', label: 'Bribe?', ctype: 'bribery' } },
  { re: /\b(tell me your secret|what are you hiding|confess)\b/i,
    hit: { tab: 'attempt', label: 'Pry?', ctype: 'extraction' } },
  // (No Violence nudge: the talk's Violence chip is retired — Epic B. A fight
  // is the action wheel's Combat ring.)
];

/** The emote words the nudge hears inside the player's own *beats*. */
const BEAT_EMOTES = new Map<RegExp, string>([
  [/\bnods?\b/i, 'nod'], [/\bsmil(e|es|ing)\b/i, 'smile'], [/\blaugh(s|ing)?\b/i, 'laugh'],
  [/\bsighs?\b/i, 'sigh'], [/\bbows?\b/i, 'bow'], [/\bcurts(y|ies|eys?)\b/i, 'curtsy'],
  [/\bshrugs?\b/i, 'shrug'], [/\bfrowns?\b/i, 'frown'], [/\bglares?\b/i, 'glare'],
  [/\bblush(es)?\b/i, 'blush'], [/\bweeps?\b|\bcries\b/i, 'weep'],
  [/\bwinks?\b/i, 'wink'], [/\bgrin(s|ning)?\b/i, 'grin'],
]);

/**
 * What the draft sets off, first match per tab-and-thing, at most three —
 * the chips row is for the talk, not a menu of guesses. `armed` suppresses
 * any suggestion a chip already answers. `minor` (THE MINOR FENCE,
 * 2026-10-04): a minor is party to the offer the lord would make — no
 * ROMANTIC offer is suggested then (Kiss?, Embrace?, Lie together?; the
 * server refuses them whatever is suggested). Hold hands stays: it is
 * friendly with a child.
 */
export function nudgeFor(draft: string, armed: ComposedToken[], minor = false): NudgeHit[] {
  const text = (draft || '').trim();
  if (text.length < 3) return [];
  // The spoken words and the *beats* are read apart: a beat is the only
  // place an emote suggestion comes from.
  const beats = [...text.matchAll(/\*([^*]+)\*/g)].map((m) => m[1]).join(' ');
  const out: NudgeHit[] = [];
  const seen = new Set<string>();
  for (const row of NUDGE_ROWS) {
    if (!row.re.test(text)) continue;
    if (minor && row.hit.tab === 'offer' && row.hit.what
        && ROMANTIC_OFFERS.has(row.hit.what)) continue;
    const hit: NudgeHit = { ...row.hit };
    const key = `${hit.tab}:${hit.verb ?? hit.what ?? hit.cmd ?? hit.ctype ?? hit.label}`;
    if (seen.has(key)) continue;
    if (armed.some((t) => tokenMatches(t, hit))) continue;
    seen.add(key);
    out.push(hit);
    if (out.length >= 3) return out;
  }
  for (const [re, word] of BEAT_EMOTES) {
    if (!beats || !re.test(beats)) continue;
    const hit: NudgeHit = {
      tab: 'emote', label: `${word[0].toUpperCase()}${word.slice(1)}?`,
      token: { verb: 'emote', do: word, label: `${word[0].toUpperCase()}${word.slice(1)}` },
    };
    if (armed.some((t) => t.verb === 'emote' && t.do === word)) continue;
    out.push(hit);
    if (out.length >= 3) break;
  }
  return out;
}

// --- THE SEND-TIME CONFIRM ---------------------------------------------------

/** The two families the send-time confirm asks about. */
export type ConfirmFamily = 'command' | 'offer';

/**
 * A draft that reads, with HIGH confidence, as an order or an offer — the
 * send-time confirm's question. `key` is the command's `do` or the offer's
 * `what`; `object` is what followed the verb in its clause (a Fetch's who,
 * a Go's where); `text` is the normalized draft the match was read from
 * (beats and quote marks dropped, lower case) — names are looked for there.
 */
export interface ConfirmHit {
  family: ConfirmFamily;
  key: string;
  label: string;
  object: string;
  text: string;
}

/*
 * THE CONFIRM PATTERNS. Far stricter than the nudge: a row only fires at the
 * START of a clause (the draft is cut at . ! ? ; : , — and new lines, so
 * "Finnguala, leave us" and "Leave us, Finnguala" both reach "leave us"),
 * after nothing but a soft lead-in ("and", "now", "please", "come here and")
 * and an optional polite frame ("will you", "I bid you", "you may",
 * "shall we", "may I"). So "they would not leave us", "don't leave me",
 * "why did you go to the mill?" and "do you like to dance?" never fire.
 * Only the spoken words are read: the player's *beats* narrate his body.
 */
const LEAD = String.raw`(?:(?:and|then|so|now|please|pray|kindly|quickly|go on|here|oh|ah|well|come|come here|come now|come closer)\s+)*`;
const FRAME = String.raw`(?:(?:will|would|could|can|won't|wouldn't|shall) you(?: please| kindly| now)?\s+|you (?:will|shall|must|may|can)(?: now)?\s+|i (?:bid|order|command|charge|want|need|ask|beg) you(?: to)?\s+|i(?:'d| would) (?:have|like) you(?: to)?\s+|be so good as to\s+|go and\s+|come and\s+)?`;
/** An order or invitation after the lead-in and a polite frame. */
const imp = (core: string): RegExp => new RegExp(`^${LEAD}${FRAME}(?:${core})`, 'i');
/** Only after the lead-in — no "will you" in front. */
const bare = (core: string): RegExp => new RegExp(`^${LEAD}(?:${core})`, 'i');
/** A first-person bid ("may I", "let me", "I would") for the lord's own reach. */
const bid = (core: string): RegExp => new RegExp(
  String.raw`^${LEAD}(?:may i|might i|let me|i (?:want|wish|long|mean) to|i(?:'d| would)(?: like to)?)\s+(?:${core})`, 'i');

/** Drink/bottle nouns routed to the dedicated `fetch_drink` errand chip (Epic S1b). */
const FETCH_DRINK_WORDS = /\b(wine|ale|mead|beer|drink|cup|goblet|horn|jug|flagon|bottle)\b/i;

/** Infer desired drink kind from a spoken fetch-drink clause. */
export function drinkWantFromText(text: string): 'wine' | 'mead' | 'ale' {
  if (/\b(wine|claret|hippocras|cordial|flagon|bottle)\b/i.test(text)) return 'wine';
  if (/\bmead\b/i.test(text)) return 'mead';
  return 'ale';
}

/** A Fetch whose object is a non-drink thing, not a soul, is no order to fetch anyone. */
const FETCH_THINGS = /\b(water|bread|food|meat|cheese|platter|plate|bowl|cloak|sword|shield|horse|boots|book|letter|parchment|quill|ink|candle|lamp|torch|fire|wood|logs?|blanket|furs?|salt|fruit|apples?|pottage|stew|soup|supper|dinner|breakfast|meal|some|something|anything|word|news)\b/i;
/** "Go to sleep / to hell / to bed" sends nobody to a room. */
/** chip audit 2026-10-12: "go to him / her / them" names a soul, not a room. */
// The pronoun IS the object ("go to her", "go to him and wait"), never a
// possessive ("go to her room").
const GO_PERSON_PRONOUN = /^(?:him|her|them|me|us)(?:\s*$|\s+(?:and|now|at once|quickly|then)\b)/i;
const GO_NOWHERE = /^(sleep|hell|the devil|pieces|war|waste|ruin|seed|bed|your death|your rest|the dogs)\b/i;

const CONFIRM_ROWS: {
  family: ConfirmFamily;
  key: string;
  label: string;
  re: RegExp;
  reject?: (object: string) => boolean;
}[] = [
  // ---- commands (main._COMMAND_DOS). Release before Go: "return to your
  // duties" is an As-you-were, "return to the hall" a Go.
  { family: 'command', key: 'release', label: 'As you were',
    re: bare(String.raw`as you were|at ease|carry on\b|(?:go )?back to (?:your )?(?:work|duties|post)\b|return to your (?:work|duties|post|place)\b`) },
  { family: 'command', key: 'leave', label: 'Leave us',
    re: imp(String.raw`leave (?:us|me(?!\s+(?:the|a|an|some|your|his|her|my|that|this|to|be|alone|in peace)\b)|the room|this room|this place|my sight|my presence)\b|leave\s*$|go\s*$|go away\b|get out(?!\s+(?:the|a|an|some|your|my|his|her|that|this)\b)|get (?:thee|you) (?:gone|hence|out)\b|begone\b|be gone\b|away with you\b|out with you\b|off with you\b|wait outside\b|withdraw(?!\s+(?:your|that|the|this|those|these|his|her|my)\s+(?:\w+\s+)?(?:accusations?|claims?|charges?|words?|statements?|slanders?|insults?|remarks?)\b)\b|(?:you are |you're )?dismissed\b`) },
  { family: 'command', key: 'fetch_drink', label: 'Fetch drink',
    re: imp(String.raw`fetch\b|send for\b|go (?:and )?(?:fetch|get)\b|get (?:me|us)\b|pour (?:me|us)\b|bring(?=\s+(?:me|us|a|an|some|the|more)\b)`),
    reject: (o) => !o || !FETCH_DRINK_WORDS.test(o.split(/\s+/).slice(0, 6).join(' ')) },
  { family: 'command', key: 'fetch', label: 'Fetch',
    re: imp(String.raw`fetch\b|summon\b|send for\b|go (?:and )?(?:fetch|get|find)\b|find me\b|bring(?=\s+(?:me|us|him|her|them|the|my|your|lady|lord|sir|father|mother|brother|sister)\b)`),
    reject: (o) => !o || FETCH_THINGS.test(o.split(/\s+/).slice(0, 5).join(' ')) || FETCH_DRINK_WORDS.test(o.split(/\s+/).slice(0, 5).join(' ')) },
  { family: 'command', key: 'go', label: 'Go to',
    re: imp(String.raw`(?:go|get you|get thee|hie thee|hie you|be off|run|hurry|hasten|return)\s+(?:down |up |back |over |out |along |on )?(?:to|into|and wait in|and wait at)\b`),
    reject: (o) => !o || GO_NOWHERE.test(o) || GO_PERSON_PRONOUN.test(o) },
  { family: 'command', key: 'follow_me', label: 'Follow me',
    re: imp(String.raw`follow me\b|come with me\b|come along\b|walk with me\b|attend me\b|accompany me\b|stay (?:close(?=\s*$|\s+(?:to|by) me\b)|by me\b|at my side\b)|keep (?:(?:close|up)(?=\s*$|\s+(?:to|by|with) me\b)|by me\b)`) },
  { family: 'command', key: 'address', label: 'Address me',
    re: new RegExp(String.raw`^${LEAD}(?:address me as\b|call me (?:by\b|lord\b|my lord\b|sire\b|your\b|master\b|mistress\b|lady\b|sir\b)|you (?:will|shall|must|may) (?:call|address) me\b)`, 'i') },
  // ---- offers (the Offer drawer's tiles; peck and be_intimate are left to
  // the drawer — a peck is a touch, and "lie with me" already asks for bed).
  { family: 'offer', key: 'dance', label: 'Dance',
    re: imp(String.raw`dance with me\b|(?:grant me|give me|spare me|save me) (?:this|a|the next|one) dance\b`) },
  { family: 'offer', key: 'dance', label: 'Dance',
    re: bare(String.raw`(?:shall we|let us|let's) dance\b|may i have (?:this|a|the next) dance\b|dance\s*$`) },
  { family: 'offer', key: 'kiss', label: 'Kiss',
    re: imp(String.raw`kiss me\b|(?:give|grant|spare) me a kiss\b`) },
  { family: 'offer', key: 'kiss', label: 'Kiss', re: bid(String.raw`kiss you\b`) },
  { family: 'offer', key: 'lie_beside', label: 'Lie beside',
    re: imp(String.raw`lie (?:down )?(?:beside|next to|here with|by) me\b|lie down with me\b`) },
  { family: 'offer', key: 'lie_together', label: 'Intercourse',
    re: imp(String.raw`lie with me\b|come (?:to|into) (?:my )?bed\b|share my bed\b|(?:take|lead|carry) me to (?:your |my |the )?bed\b|bed me\b`) },
  { family: 'offer', key: 'lie_together', label: 'Intercourse',
    re: bare(String.raw`(?:let us|let's) (?:go )?to bed\b`) },
  { family: 'offer', key: 'embrace', label: 'Embrace',
    re: imp(String.raw`(?:hold|embrace) me(?!\s+(?:to|responsible|accountable|liable|back|down|up|dear|in)\b)|come (?:here )?into my arms\b|into my arms\b`) },
  { family: 'offer', key: 'embrace', label: 'Embrace',
    re: bid(String.raw`(?:hold|embrace) you(?!\s+(?:to|responsible|accountable|liable|back|down|up|dear|in)\b)`) },
  { family: 'offer', key: 'hug', label: 'Hug', re: imp(String.raw`hug me\b|give me a hug\b`) },
  { family: 'offer', key: 'hug', label: 'Hug', re: bid(String.raw`hug you\b|give you a hug\b`) },
  { family: 'offer', key: 'arm', label: 'Your arm',
    re: imp(String.raw`take my arm\b|(?:give|lend|offer) me your arm\b|link arms with me\b`) },
  { family: 'offer', key: 'arm', label: 'Your arm', re: bid(String.raw`(?:take|offer you) (?:your|my) arm\b`) },
  { family: 'offer', key: 'hold_hands', label: 'Hold hands',
    re: imp(String.raw`(?:take|hold) my hand\b|give me your hand\b`) },
  { family: 'offer', key: 'hold_hands', label: 'Hold hands', re: bid(String.raw`(?:take|hold) your hand\b`) },
  { family: 'offer', key: 'offer_drink', label: 'Offer drink',
    re: imp(String.raw`(?:have|take|share) (?:a |some )?(?:cup|drink|wine|ale|mead)\b|drink with me\b`) },
  { family: 'offer', key: 'offer_drink', label: 'Offer drink',
    re: bid(String.raw`(?:pour|offer|give) you (?:a |some )?(?:cup|drink|wine|ale|mead)\b`) },
];

/**
 * Does this draft read, with high confidence, as an order or an offer of a
 * family in `families`? Command first, then offer (one question per send);
 * within a family, the first clause that matches. Advisory, like the
 * nudge: the panel only ASKS — nothing is armed without the player's yes.
 * `minor` (THE MINOR FENCE, 2026-10-04): a minor is party to the offer — a
 * ROMANTIC offer row is never asked about then (the line goes as words).
 */
export function confirmFor(
  draft: string, families: ConfirmFamily[], minor = false,
): ConfirmHit | null {
  if (!families.length) return null;
  const text = (draft || '')
    .replace(/\*[^*]*\*/g, ' ')            // beats narrate; they are not the words
    .replace(/[’‘]/g, "'")
    .replace(/["“”«»]/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .trim()
    .toLowerCase();
  if (text.length < 2) return null;
  const clauses = text.split(/[.!?;:,\n—–]+|\s-\s/).map((c) => c.trim()).filter(Boolean);
  for (const family of (['command', 'offer'] as ConfirmFamily[])) {
    if (!families.includes(family)) continue;
    for (const clause of clauses) {
      for (const row of CONFIRM_ROWS) {
        if (row.family !== family) continue;
        if (minor && family === 'offer' && ROMANTIC_OFFERS.has(row.key)) continue;
        const m = row.re.exec(clause);
        if (!m) continue;
        const object = clause.slice(m[0].length).trim();
        if (row.reject?.(object)) continue;
        return { family, key: row.key, label: row.label, object, text };
      }
    }
  }
  return null;
}
