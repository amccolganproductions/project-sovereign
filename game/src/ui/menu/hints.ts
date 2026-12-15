/**
 * Whispers from the realm — the forge's loading-screen hints. Every line is
 * a real shipped feature or play technique, in the game's parchment voice.
 * Shown in random order without repeats until the pool runs dry.
 *
 * THE ONE RULE: a line goes in only when the mechanic behind it is live and
 * reachable, and it is checked against the HANDLER, never against a comment.
 * The first pass of this file was written on 2026-07-12 and never revisited;
 * by 2026-08-30 it still told the player to sneak with S (the key moved to V),
 * still named piety on a dossier that shows religion, and sold "a poor count
 * borrows courage" as if borrowing were a mechanic. It is not. Audited against
 * the live keydown handlers, panels and engines on 2026-08-30 — if you add a
 * line here, cite the code to yourself first.
 *
 * A forge runs ~3 minutes and a whisper holds for 8 s, so roughly twenty-five
 * of these are seen per world. The pool is deliberately larger than that.
 */
const HINTS: string[] = [
  // --- moving, looking, and the clock ---------------------------------
  'Press Escape to pause the realm; Backspace climbs back up a tier.',
  'Press C to read your own dossier — health, stress, religion and the traits the court sees.',
  'Press Space to spend a minute where you stand; walking bills one minute for every five paces.',
  'The Wait button passes hours or days; townsfolk keep their schedules and schemers keep scheming.',
  'Map modes paint the overworld by terrain, kingdom, duchy or county.',
  'Every keep, tavern and hovel has rooms behind its door — enter, and the household is home.',

  // --- talking ---------------------------------------------------------
  'Walk within a few paces of a soul and you may simply speak; conversation needs no menu.',
  'Type [sit], [stand], [kneel] or [warm] mid-sentence and your body obeys without breaking the talk.',
  'Press Alt+C in a parley to drop from the overhead view to an eye-level lens.',
  'Persuasion and deceit are rolled, not granted: a hidden d100 answers to your traits and their trust.',
  'Riding with company? Talk in the saddle — the road is long and tongues are loose.',

  // --- knowing, and not being known ------------------------------------
  'Names are knowledge: strangers stay nameless until someone speaks their name within earshot.',
  'Sneak (V) to move unseen. Sight breaks it; strange noises draw suspicion.',
  'Pinch out the candles and a room falls dark — a sneak is far harder to catch in shadow.',
  'Doors can stand open, closed, or locked. Through an open door, eyes and ears still work.',
  'Linger outside a door and you may overhear what was never meant for you.',
  'A change of clothes at a wardrobe can make you someone else — for a while.',
  'Steal in front of a witness and the tale will outrun you.',
  'The Journal remembers what you lived; no one else keeps that account for you.',
  'Hidden traits are real: the Chaste may not be, and the Honest may be lying about it.',

  // --- the household, and who serves it --------------------------------
  'Your page wakes you with washing water and fresh attire, and comes for you when the hall is laid.',
  'Send your page to fetch any soul under your roof, or to carry a word — they hunt the mark and return.',
  'Post your page outside the door, or dismiss them till morning, from the candle chip on the HUD.',
  'Souls have duties and private aims. Watch who slips away from their post, and when.',
  'Someone may come looking for YOU — servants ask around, and honest folk answer honestly.',
  'Click the date on the clock, or press H, for the calendar: feasts, sittings, birthdays and the day’s order.',
  'Arrange a meeting through your page or at a writing desk: name the souls, the place and the hour. Their answers come back in their own time.',

  // --- the council and the doom ----------------------------------------
  'Your council — Chancellor, Marshal, Steward, Spymaster — each know things you do not.',
  'The council sits Monday and Wednesday at nine. Stay away and they deliberate without you.',
  'A motion put to a division is voted by interest and office; the chair breaks a tie and nothing else.',
  'Press M for the Moot Roll. Leave a wrong unjudged and the steward passes doom in your stead.',
  'Blood is answered in silver: a ceorl is worth £10 in wergild, a thegn or noble £60.',
  'Accused before the hundred court, canvass your allies in parley — oath-helpers swear you clear.',

  // --- coin -------------------------------------------------------------
  'Coin is silver: twelve pence make a shilling, and twenty shillings a pound.',
  'Press G for the Economy book. Draw more than a quarter of a title’s treasury in a month and the steward bristles.',
  'Tax harshly and unrest grows; tax lightly and it settles. An empty coffer puts wages in arrears.',
  'A town merchant’s till runs dry by evening — haggle in conversation before you trade at the counter.',

  // --- faith ------------------------------------------------------------
  'Courts keep chaplains of their faith: a Bishop, a Shaman, or a High Priestess.',
  'Kneel at an altar to pray, or give alms — a shilling bestowed is a point of piety earned.',
  'An excommunicate is shut out of every rite until the holy house is paid its penance in silver.',

  // --- war ---------------------------------------------------------------
  'Press X for the War panel. When your liege calls the banners, refuse and earn his grudge — or pay scutage.',
  'Stand in the front line for glory and spoils, or further back and keep the use of your limbs.',
  'A castle under leaguer can sortie from the postern to burn the siege works, and lose the men who go.',
  'Captured lords sit in the tower until someone pays. That someone may have to be you.',
  'With fervour running hot, the holy men can be petitioned to proclaim a holy peace.',

  // --- the road ----------------------------------------------------------
  'The trip planner waits on the map table in your solar — choose the route AND where to sleep.',
  'Right-click a keep on the map to plot the road to it: waypoints, hired guards, and a dawn departure.',
  "A night at a traveler's inn is safer than a camp beneath the stars. Usually.",
  'The roads carry more than you: nobles ride to lieges, vassals and kin, and knock on doors as guests.',
  'A departing guest may ask for your company; take the HUD chip and you ride out together at first light.',
  'Right-click a soul to walk in their footsteps from room to room; the footprint chip lets them go again.',

  // --- letters ------------------------------------------------------------
  'Write letters at a desk or map table; couriers walk real rounds to carry them and fetch the replies.',
  'A letter is a thing, not a message — it waits in a post nook, where light fingers can reach it.',

  // --- mortality ----------------------------------------------------------
  'Sickness telegraphs itself: a sickbed today may be a funeral bell tomorrow.',
  'The dead stay dead — titles pass down the line of succession, so know your heirs.',
  'News rides at the speed of a horse: a day to cross the county, three from a distant realm.',
  'Save your chronicle from the pause menu before doing something gloriously unwise.',
];

/** Shuffled copy — the caller walks it in order for repeat-free rotation. */
export function shuffledHints(): string[] {
  const pool = [...HINTS];
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]];
  }
  return pool;
}
