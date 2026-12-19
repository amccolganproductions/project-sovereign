"""Dialogue-prompt sections built OUTSIDE main.py - their fixed wording, as named templates.

PROMPT EDITOR v2, phase P5. The sister of dialogue_dynamic_prompts.py ("ddp"): same rules, for the
sections of the dialogue prompt that other modules build (scene_context, trait_play,
lifecycle_engine, religion_catalog, soul, war_engine, council_session, deeds, post_engine,
deed_menu, jealousy_heat). The code in those modules keeps the logic, the data and the glue; the
fixed wording lives HERE as plain string literals with `{slot}` placeholders, filled with
`ddx.fill()` (ddp's fill).

RULES (as ddp): a template is a plain literal (no f-string, no `+`, no .format); no whitespace at
its edges (the indent and the newline that frame a line stay in code); live data arrives through
`{slot}`; code reads a template THROUGH THE MODULE (`ddx.DYN_X`), never `from ... import`, so a
saved edit reaches the next turn. Callers import this module INSIDE the function that uses it,
so it can never create an import cycle (this module imports only ddp).

EXT_REGISTRY lists every template once (id, name, group, const, slots, when, module) for the
editor's Dynamic tabs. Keep it in prompt order.
"""
from dialogue_dynamic_prompts import fill  # noqa: F401  (re-exported: callers use ddx.fill)

_MODULE = "dialogue_dynamic_ext"
EXT_REGISTRY = []


def _reg(group, items):
    """items: (id, name, const, slots, when) tuples, in prompt order."""
    for (tid, name, const, slots, when) in items:
        EXT_REGISTRY.append({"id": tid, "name": name, "group": group, "const": const,
                             "slots": tuple(slots), "when": when, "module": _MODULE})


# ============================================================================
# SECTION 0 - THE SCENE & its furnishings (scene_context.scene_prompt_block)
# ============================================================================
DYN_SCENE_HEADER = "THE SCENE (where this is happening — ground every reaction in it):"

DYN_SCENE_LOC_CAMP = (
    "- Location: outdoors, a camp beside the road{dest}, open country.")

DYN_SCENE_LOC_DECK = (
    "- Location: outdoors, on the open deck of a ship under sail{dest}. "
    "Planks underfoot, the rail, the mast and its rigging, water on every "
    "side. No walls, no door, no hearth, no horse.")

DYN_SCENE_AROUND_DECK = (
    "- Around you: the ship's rail, coiled rope, the mast, the crew at "
    "their work, the sea. Name no furnishing of a room; there is none.")

DYN_SCENE_LOC_BRIDGE = (
    "- Location: outdoors, halted at {name}, where "
    "the road to {dest} crosses a river: a chain hangs across "
    "the bridge-end from the toll house door. Open country on "
    "either hand; the toll house is the only building.")

DYN_SCENE_LOC_FERRY = (
    "- Location: outdoors, halted at {name}, where "
    "the road to {dest} meets a river too wide to bridge: the "
    "ferry raft lies moored to its rope at the jetty, and the "
    "fare is paid at the toll house by the landing. Open water "
    "ahead, open country behind; the toll house is the only "
    "building.")

DYN_SCENE_LOC_KINGSROAD = (
    "- Location: outdoors, halted at {name} on the "
    "King's Road to {dest}: a barrier lies across the way "
    "beside the toll house. Open country on either hand; the "
    "toll house is the only building.")

DYN_SCENE_LOC_PASS = (
    "- Location: outdoors, halted at {name} on the "
    "pass road to {dest}: a bar of iron-bound oak lies across "
    "the road. Bare hillside on either hand; the gatehouse is "
    "the only building.")

DYN_SCENE_LOC_HIGHWAY = (
    "- Location: outdoors, on the highway{dest}, open country "
    "passing on either hand. There are no walls, no doors "
    "and no rooms here.")

DYN_SCENE_LOC_WILD_BUILDING = (
    "- Location: outdoors, in the open before {here}{near}. "
    "{here_cap} stands here, its door "
    "leading inside; all round is open country.")

DYN_SCENE_LOC_WILD_NEAR = (
    "- Location: outdoors, at {here}, in the open country "
    "of {near}. There are no walls, no doors and no rooms here.")

DYN_SCENE_LOC_WILD_PLAIN = (
    "- Location: outdoors, in the open country of {here}. "
    "There are no walls, no doors and no rooms here.")

DYN_SCENE_LOC_OUTDOORS = "- Location: outdoors, in {where}."

DYN_SCENE_LOC_INSIDE = "- Location: inside {building}{settlement}."

DYN_SCENE_LOC_ROOM_OF = "- Location: {room} of {structure}{settlement}."

DYN_SCENE_LOC_PLAIN = "- Location: {where}."

DYN_SCENE_LOC_IN_IT = "You are in it now."

DYN_SCENE_UNDERFOOT = "- Underfoot: {floor}. The walls are {wall}."

DYN_SCENE_UNDERFOOT_FLOOR = "- Underfoot: {floor}."

DYN_SCENE_LOC_CELL_NOTE = (
    "- Cold stone and iron bars; there is no hearth, no fire, "
    "and no warmth here.")

DYN_SCENE_AROUND_COLUMN_HALT = (
    "- Around you: the column of riders reined in, the horses "
    "under you, the keeper's bar across the road. Name no "
    "furnishing; there is none.")

DYN_SCENE_AROUND_COLUMN = (
    "- Around you: the column of riders, the horses under "
    "you, the road ahead. Name no furnishing; there is none.")

DYN_SCENE_OBJECTS = "- Here in the room you can see: {objects}."

DYN_SCENE_NO_OBJECTS = (
    "- Here in the room you can see: nothing worth remarking "
    "— bare walls and floor. Name no furnishing you have not "
    "been shown.")

DYN_SCENE_OBJECTS_OPEN = "- Around you in the open you can see: {objects}."

DYN_SCENE_OBJECTS_OPEN_NONE = (
    "- Around you in the open: nothing worth remarking. Name nothing you "
    "have not been shown.")

DYN_SCENE_ROOMS_HERE = "- Rooms of this building, from where you stand: {rooms}."

DYN_SCENE_TIME = "- Time: {clock} — {phase}."

DYN_SCENE_ROAD_CAMP = (
    "- ON THE ROAD: a night camp beside the highway — {leg}. Firelight, "
    "saddles for pillows, a watch set against the dark. Talk is looser "
    "out here than at court; rank thins by the fire.")

DYN_SCENE_SEA_DECK = (
    "- AT SEA: aboard a ship, {leg}. No one rides or walks anywhere; the "
    "ship carries all of you and there is nowhere to go but the deck. "
    "Talk happens at the rail over wind and water. Talk is looser out "
    "here than at court.")

DYN_SCENE_ROAD_HALT = (
    "- ON THE ROAD: halted at the toll bar — {leg}. The riders sit "
    "their horses, reined in before the bar; the keeper stands on foot "
    "beside it. No one rides on until the toll is settled.")

DYN_SCENE_ROAD_RIDING = (
    "- ON THE ROAD: riding in the column — {leg}. Conversation happens "
    "in the saddle, over hoofbeats: short exchanges, eyes on the "
    "treeline. Talk is looser out here than at court.")

DYN_SCENE_PUBLIC = "- This is a public establishment; anyone may come and go."

DYN_SCENE_PRIVATE_HOME = "- This roof is the private home of: {names}."

DYN_SCENE_SLEEP_HALL = (
    "- This room is where the household lives and works by day; "
    "{names} also sleep(s) here at night.")

DYN_SCENE_SLEEP_CHAMBER = (
    "- This very room is a private sleeping chamber — {names} sleep(s) here.")

DYN_SCENE_PLAYER_LIVES = "- {player} lives here; this is their own home."

DYN_SCENE_YOU_HALL = (
    "- YOU ({npc}) live here — this is the room you live, work and sleep in.")

DYN_SCENE_YOU_BEDCHAMBER = (
    "- YOU ({npc}) live here — and this room is YOUR OWN bedchamber.")

DYN_SCENE_YOU_ROOF = "- YOU ({npc}) live under this roof; this is YOUR home."

DYN_SCENE_YOU_GUEST = "- You ({npc}) are a guest under this roof yourself."

DYN_SCENE_CAME_UNINVITED = "walked in uninvited and unannounced just now"

DYN_SCENE_CAME_PRESENT = "is present uninvited"

DYN_SCENE_INTRUSION_BEDROOM = (
    "- INTRUSION: {rank}, {came} — into a private BEDCHAMBER, at {phase}. "
    "In this age that is a shocking violation of the household. React to it before anything else: "
    "an occupant would startle, cover themselves, demand explanation or stammer deference depending "
    "on their station and fear; nobody would calmly chat as if this were normal.")

DYN_SCENE_INTRUSION_HOME = (
    "- INTRUSION: {rank}, {came} — into a private home that is not theirs. "
    "A great lord crossing a commoner's threshold is extraordinary: the household would drop what "
    "they hold, bow, fluster, fear for what it means, or bristle at the trespass if bold. An equal "
    "or superior would take offense at the discourtesy. React to the entrance itself; do not treat "
    "the visit as expected.")

DYN_SCENE_INTRUSION_TONE = (
    "- Let rank, fear, and personality set the TONE of the reaction (terror, awe, indignation, "
    "suspicion, hospitality under duress) — but the entrance MUST be acknowledged.")

_reg("Section 0 - the scene and its furnishings", [
    ("scene_header", "The scene - header", "DYN_SCENE_HEADER", (),
     "always - the heading over the scene block"),
    ("scene_loc_camp", "Location - a camp beside the road", "DYN_SCENE_LOC_CAMP", ("dest",),
     "only on the road, at a night camp (dest is ' to <place>' or empty)"),
    ("scene_loc_deck", "Location - the deck of a ship", "DYN_SCENE_LOC_DECK", ("dest",),
     "only at sea, on a voyage (dest is ' bound for <port>' or empty)"),
    ("scene_around_deck", "Around you - the ship's deck", "DYN_SCENE_AROUND_DECK", (),
     "only at sea, on a voyage"),
    ("scene_sea_deck", "At sea - aboard the ship", "DYN_SCENE_SEA_DECK", ("leg",),
     "only at sea, on a voyage"),
    ("scene_loc_bridge", "Location - halted at a bridge toll", "DYN_SCENE_LOC_BRIDGE", ("name", "dest"),
     "only on the road, halted at a toll bridge"),
    ("scene_loc_ferry", "Location - halted at a ferry toll", "DYN_SCENE_LOC_FERRY", ("name", "dest"),
     "only on the road, halted at a ferry's toll house"),
    ("scene_loc_kingsroad", "Location - halted at the King's Road bar", "DYN_SCENE_LOC_KINGSROAD", ("name", "dest"),
     "only on the road, halted at a barrier on the King's Road"),
    ("scene_loc_pass", "Location - halted at a pass bar", "DYN_SCENE_LOC_PASS", ("name", "dest"),
     "only on the road, halted at a bar across a pass road"),
    ("scene_loc_highway", "Location - riding the highway", "DYN_SCENE_LOC_HIGHWAY", ("dest",),
     "only on the road, riding (dest is ' to <place>' or empty)"),
    ("scene_loc_wild_building", "Location - open ground before a landmark", "DYN_SCENE_LOC_WILD_BUILDING",
     ("here", "near", "here_cap"),
     "only in open country at a landmark's own ground (near is ', in the open country of <place>' or empty)"),
    ("scene_loc_wild_near", "Location - open country of a place", "DYN_SCENE_LOC_WILD_NEAR", ("here", "near"),
     "only in open country at a named point inside a differently named settlement"),
    ("scene_loc_wild_plain", "Location - open country", "DYN_SCENE_LOC_WILD_PLAIN", ("here",),
     "only in open country with no settlement to name"),
    ("scene_loc_outdoors", "Location - outdoors", "DYN_SCENE_LOC_OUTDOORS", ("where",),
     "only when the scene is outdoors and is not open country or the road"),
    ("scene_loc_inside", "Location - inside a building", "DYN_SCENE_LOC_INSIDE", ("building", "settlement"),
     "only when the soul stands in the building itself, or in a one-room landmark (settlement is ', in <place>' or empty)"),
    ("scene_loc_room_of", "Location - a room of a building", "DYN_SCENE_LOC_ROOM_OF",
     ("room", "structure", "settlement"),
     "only indoors in a named room of a named building"),
    ("scene_loc_plain", "Location - just the place name", "DYN_SCENE_LOC_PLAIN", ("where",),
     "only when the scene has no building to name"),
    ("scene_loc_in_it", "Location - you are in it now", "DYN_SCENE_LOC_IN_IT", (),
     "appended to the indoor Location lines (inside / a room of / the place name) on a soul's own "
     "scene block; never on the road, in open country or outdoors"),
    ("scene_underfoot", "Underfoot - the floor and the walls", "DYN_SCENE_UNDERFOOT", ("floor", "wall"),
     "only in a roofed room whose stored style (or the generators' own fallback) gives a floor and "
     "walls with words; right after the Location line"),
    ("scene_underfoot_floor", "Underfoot - the floor only", "DYN_SCENE_UNDERFOOT_FLOOR", ("floor",),
     "only in a roofed room whose floor has words but whose walls have none"),
    ("scene_loc_cell_note", "Dungeon cell - no hearth", "DYN_SCENE_LOC_CELL_NOTE", (),
     "only in a dungeon cell or gaol room"),
    ("scene_around_column_halt", "Around you - the column halted", "DYN_SCENE_AROUND_COLUMN_HALT", (),
     "only for riders halted at a toll bar"),
    ("scene_around_column", "Around you - the column riding", "DYN_SCENE_AROUND_COLUMN", (),
     "only for riders on the road"),
    ("scene_objects", "What you can see in the room", "DYN_SCENE_OBJECTS", ("objects",),
     "only when the room has furnishings to list (at most 8)"),
    ("scene_no_objects", "What you can see - nothing", "DYN_SCENE_NO_OBJECTS", (),
     "only when the room has no furnishings and no further rooms are in view"),
    ("scene_objects_open", "What you can see in the open", "DYN_SCENE_OBJECTS_OPEN", ("objects",),
     "only outdoors (street/grounds) when there are objects to list (at most 8)"),
    ("scene_objects_open_none", "What you can see in the open - nothing", "DYN_SCENE_OBJECTS_OPEN_NONE", (),
     "only outdoors (street/grounds) when there are no objects and no further rooms are in view"),
    ("scene_rooms_here", "Rooms of this building", "DYN_SCENE_ROOMS_HERE", ("rooms",),
     "only when other rooms of the building are in view (at most 10)"),
    ("scene_time", "The clock line", "DYN_SCENE_TIME", ("clock", "phase"),
     "only where the clock rides the cached block (the dialogue path renders the clock separately)"),
    ("scene_road_camp", "On the road - a night camp", "DYN_SCENE_ROAD_CAMP", ("leg",),
     "only on the road, at a camp"),
    ("scene_road_halt", "On the road - halted at the bar", "DYN_SCENE_ROAD_HALT", ("leg",),
     "only on the road, halted at a toll bar"),
    ("scene_road_riding", "On the road - riding in the column", "DYN_SCENE_ROAD_RIDING", ("leg",),
     "only on the road, riding"),
    ("scene_public", "A public establishment", "DYN_SCENE_PUBLIC", (),
     "only in a public building (an inn, a market...)"),
    ("scene_private_home", "A private home", "DYN_SCENE_PRIVATE_HOME", ("names",),
     "only under a private roof with residents (at most 6 named)"),
    ("scene_sleep_hall", "Where the household also sleeps", "DYN_SCENE_SLEEP_HALL", ("names",),
     "only in a hall where residents also sleep at night"),
    ("scene_sleep_chamber", "A private sleeping chamber", "DYN_SCENE_SLEEP_CHAMBER", ("names",),
     "only in a room where residents sleep"),
    ("scene_player_lives", "The player lives here", "DYN_SCENE_PLAYER_LIVES", ("player",),
     "only when the player is a resident of the roof"),
    ("scene_you_hall", "You live and sleep in this hall", "DYN_SCENE_YOU_HALL", ("npc",),
     "only when the speaking soul is a resident who also sleeps in this hall"),
    ("scene_you_bedchamber", "This is your bedchamber", "DYN_SCENE_YOU_BEDCHAMBER", ("npc",),
     "only when the speaking soul sleeps in this room"),
    ("scene_you_roof", "This is your home", "DYN_SCENE_YOU_ROOF", ("npc",),
     "only when the speaking soul is a resident of the roof but does not sleep in this room"),
    ("scene_you_guest", "You are a guest here", "DYN_SCENE_YOU_GUEST", ("npc",),
     "only in a private home the speaking soul does not live in"),
    ("scene_came_uninvited", "Intrusion - walked in uninvited", "DYN_SCENE_CAME_UNINVITED", (),
     "only for an intruder who has just walked in (fills the 'came' slot of the intrusion lines)"),
    ("scene_came_present", "Intrusion - present uninvited", "DYN_SCENE_CAME_PRESENT", (),
     "only for an intruder who has been there a while (fills the 'came' slot of the intrusion lines)"),
    ("scene_intrusion_bedroom", "Intrusion - into a bedchamber", "DYN_SCENE_INTRUSION_BEDROOM",
     ("rank", "came", "phase"),
     "only when the player is in a private bedchamber that is not theirs"),
    ("scene_intrusion_home", "Intrusion - into a private home", "DYN_SCENE_INTRUSION_HOME",
     ("rank", "came"),
     "only when the player is in a private home that is not theirs"),
    ("scene_intrusion_tone", "Intrusion - let rank set the tone", "DYN_SCENE_INTRUSION_TONE", (),
     "only after an intrusion line"),
])

# ============================================================================
# HOW YOUR TRAITS PLAY (db/trait_play.play_block). The per-trait lines are DATA:
# trait_play.VISIBLE / HIDDEN stay dicts in that module and are NOT lifted here.
# ============================================================================
DYN_TRAIT_HEADER_SECOND = (
    "HOW YOUR TRAITS PLAY (behaviour, never labels to announce):")

DYN_TRAIT_HEADER_THIRD = "HOW THEIR TRAITS PLAY:"

DYN_TRAIT_VISIBLE = "- {trait}: {note}"

DYN_TRAIT_HIDDEN = (
    "- {trait} (hidden — never name aloud or confess unasked): {note}")

_reg("How your traits play", [
    ("trait_header_second", "Traits - header (the soul's own prompt)", "DYN_TRAIT_HEADER_SECOND", (),
     "only when the soul carries a trait that has a note (the per-trait notes are data in trait_play.py)"),
    ("trait_header_third", "Traits - header (about another soul)", "DYN_TRAIT_HEADER_THIRD", (),
     "only in a dossier of another soul who carries a trait that has a note"),
    ("trait_visible", "Traits - a visible trait's line", "DYN_TRAIT_VISIBLE", ("trait", "note"),
     "once per visible trait that has a note"),
    ("trait_hidden", "Traits - a hidden trait's line", "DYN_TRAIT_HIDDEN", ("trait", "note"),
     "once per hidden trait that has a note"),
])

# ============================================================================
# PREGNANCY STATUS (db/lifecycle_engine.pregnancy_prompt_line)
# ============================================================================
DYN_PREG_KNOWN = (
    "* YOU ARE WITH CHILD — {months} months gone{by}. You are certain of it now. It colours what you want, what "
    "you fear, and what you can afford to risk.")

DYN_PREG_SHOWS = (
    "IT SHOWS. Your body has told the world for you: anyone "
    "with eyes can see it, and there is no hiding it further, "
    "whatever it costs you.")

DYN_PREG_HIDDEN = (
    "But it does NOT show yet — your gown still hides it, and "
    "no one can read it off you. Whether you tell, hide, or hold "
    "it a while longer is still yours to choose; and if the child "
    "is one you dare not own, you know exactly how few months you "
    "have left before your body tells them for you.")

DYN_PREG_SUSPECT = (
    "* YOU SUSPECT YOU ARE WITH CHILD. You have missed your courses "
    "twice now, you are sick in the mornings, and you have begun to "
    "fear — or hope — that you are carrying{child}. You are NOT certain, and it does not yet show. This is the "
    "heaviest thing you carry, and you have told no one — you have "
    "been carrying it entirely alone.")

DYN_PREG_SUSPECT_CONFIDE = (
    "You trust this person deeply, and holding this uncertainty alone weighs "
    "heavily on you. If they ask after your health, press you, or the talk "
    "turns private and tender, confide your suspicion haltingly in your own "
    "voice rather than boldly; if pressed a second time, stop deflecting and "
    "admit what you fear or hope.")

DYN_PREG_SUSPECT_GUARD = (
    "You do not trust this person enough to share this suspicion. Keep it "
    "private; if pressed about your health, brush the question off briefly "
    "with an ordinary excuse of your own.")

DYN_PREG_UNAWARE = (
    "* Mild, unattributed bodily unease lately: you tire sooner than usual and "
    "food sits uneasily on some mornings, with no clear cause in mind.")

_reg("Pregnancy status", [
    ("preg_known", "Pregnancy - she knows", "DYN_PREG_KNOWN", ("months", "by"),
     "only for a pregnant woman who has quickened (by is ', by <father>' or empty)"),
    ("preg_shows", "Pregnancy - it shows", "DYN_PREG_SHOWS", (),
     "only after the 'she knows' line, once the pregnancy shows"),
    ("preg_hidden", "Pregnancy - it does not show yet", "DYN_PREG_HIDDEN", (),
     "only after the 'she knows' line, while the pregnancy does not show"),
    ("preg_suspect", "Pregnancy - she suspects", "DYN_PREG_SUSPECT", ("child",),
     "only for a pregnant woman in the suspecting months (child is \" <father>'s child\" or ' a child')"),
    ("preg_suspect_confide", "Pregnancy - suspects, trusts the listener", "DYN_PREG_SUSPECT_CONFIDE", (),
     "only after the 'she suspects' line, when she trusts the person she is speaking with"),
    ("preg_suspect_guard", "Pregnancy - suspects, guards it", "DYN_PREG_SUSPECT_GUARD", (),
     "only after the 'she suspects' line, when she does not trust the listener enough"),
    ("preg_unaware", "Pregnancy - she does not know yet", "DYN_PREG_UNAWARE", (),
     "only for a pregnant woman before she suspects (unattributed mild physical cues only)"),
])

# ============================================================================
# SECTION 1.2 - YOUR SOUL (db/soul.soul_block) and the taste cue (db/soul.taste_cue).
# The soul sheet's own text (likes, wound, faces...) is data and arrives in slots.
# ============================================================================
DYN_SOUL_HEADER = "SECTION 1.2: YOUR SOUL"

DYN_SOUL_VALUES = (
    "* You HOLD DEAR: {values} (you warm to those who embody these and cool "
    "toward those who trample them).")

DYN_SOUL_SHORT = (
    "* You FALL SHORT of {short}: a quiet shame — you flinch or bristle "
    "when touched on it, and notice when others embody it.")

DYN_SOUL_TASTES = (
    "* Small likes: {likes}. Small dislikes: {dislikes}. Never recite as a "
    "list, but react with genuine pleasure or irritation whenever one is "
    "named, offered, or present.")

DYN_SOUL_WOUND = "* The old hurt that shaped you: {wound}"

DYN_SOUL_IDENTITY = (
    "* Unanswered question (undercurrent only — NEVER say aloud): "
    "\"{question}\"")

DYN_SOUL_PUBLIC = "* Your PUBLIC face: {face}"

DYN_SOUL_PRIVATE = (
    "* Your PRIVATE face: {face} It shows only "
    "alone, or with someone deeply trusted.")

DYN_SOUL_NEVER = (
    "* You would NEVER: {never} If pushed toward "
    "it, refuse plainly and wear the cost.")

DYN_SOUL_EXTREMIS_HEADER = (
    "YOUR WAYS IN EXTREMIS (behaviour when the scene turns):")

DYN_SOUL_SITUATIONAL = "- under {state}: {text}"

DYN_SOUL_EASE = ("THE EASE ON YOU — nothing presses on you just now. You are unhurried "
                 "and easy in company: talk may wander, idle and jest in your own "
                 "manner, and it needs no purpose to be worth the having.")

DYN_TASTE_HIT = "{phrase} (one of your own {kind})"

DYN_TASTE_CUE = (
    "WHAT TOUCHES YOUR OWN TASTES THIS TURN: what was just said or "
    "done touches {hits}.")

_reg("Section 1.2 - your soul", [
    ("soul_header", "Your soul - header", "DYN_SOUL_HEADER", (),
     "only when the soul has a written sheet (stable, in the system prompt)"),
    ("soul_values", "Your soul - what you hold dear", "DYN_SOUL_VALUES", ("values",),
     "only when the soul holds values"),
    ("soul_short", "Your soul - where you fall short", "DYN_SOUL_SHORT", ("short",),
     "only when a held value is one the soul's own traits fall short of"),
    ("soul_tastes", "Your soul - small likes and dislikes", "DYN_SOUL_TASTES", ("likes", "dislikes"),
     "only when the sheet lists likes or dislikes"),
    ("soul_wound", "Your soul - the old hurt", "DYN_SOUL_WOUND", ("wound",),
     "only when the sheet names a wound"),
    ("soul_identity", "Your soul - the unanswered question", "DYN_SOUL_IDENTITY", ("question",),
     "only when the sheet carries an identity question"),
    ("soul_public", "Your soul - the public face", "DYN_SOUL_PUBLIC", ("face",),
     "only when the sheet carries a public face"),
    ("soul_private", "Your soul - the private face", "DYN_SOUL_PRIVATE", ("face",),
     "only when the sheet carries a private face"),
    ("soul_never", "Your soul - what you would never do", "DYN_SOUL_NEVER", ("never",),
     "only when the sheet carries a never-would"),
    ("soul_extremis_header", "Your soul - ways in extremis: header", "DYN_SOUL_EXTREMIS_HEADER", (),
     "always, with a written sheet - the heading over the situational reactions"),
    ("soul_situational", "Your soul - one situational reaction", "DYN_SOUL_SITUATIONAL", ("state", "text"),
     "once per situational state (pressure, shame, grief) the sheet fills"),
    ("soul_ease", "Your soul - at ease", "DYN_SOUL_EASE", (),
     "only when stress is low, not wound above the soul's rest, and the mood is not a dark one (volatile)"),
    ("taste_hit", "Taste cue - one touched taste", "DYN_TASTE_HIT", ("phrase", "kind"),
     "once per like or dislike that the newest turn touches (kind is likes / dislikes)"),
    ("taste_cue", "Taste cue - the per-turn line", "DYN_TASTE_CUE", ("hits",),
     "only when what was just said or done touches one of the soul's own likes or dislikes (volatile, per turn)"),
])

# ============================================================================
# FAITH & MORAL CODE (db/religion_catalog.faith_moral_block). The fixed frame is lifted;
# each faith's acting directive, its moral-code lists and its own words for "wrongs /
# allowed / virtues" (_MORAL_WORDS_*) are DATA and arrive in slots.
# ============================================================================
DYN_FAITH_HEAD = "- FAITH ({faith}): {directive}"

DYN_FAITH_NORMAL = (
    "(Your baseline moral code unless your traits pull against it):")

DYN_FAITH_PERMITTED = "* PERMITTED & LAWFUL: {text}"

DYN_FAITH_LINE = "* {label}: {text}"

DYN_FAITH_HOLY_PARISH = "the holy man of your own district is {title}"

DYN_FAITH_HOLY_PRELATE = "the greatest of them {title}"

DYN_FAITH_HOLY_COURT = "the one who serves a lord's hall {title}"

DYN_FAITH_HOLY_HOUSES = "you worship at the {houses}"

DYN_FAITH_HOLY_HEAD = "the head of your faith is {head}"

DYN_FAITH_HOLY_PLACE = "its holy place is {place}"

DYN_FAITH_HOLY_SWEAR = "you swear by {names}"

DYN_FAITH_HOLY = (
    "* YOUR FAITH'S CLERGY & PLACES (use only these terms for your faith): {holy}.")

_reg("Faith and moral code", [
    ("faith_head", "Faith - the faith line", "DYN_FAITH_HEAD", ("faith", "directive"),
     "only for a soul whose faith has a moral code (the acting directive is data in religion_catalog.py)"),
    ("faith_normal", "Faith - the moral code is normal life", "DYN_FAITH_NORMAL", (),
     "with the faith line"),
    ("faith_permitted", "Faith - what is permitted", "DYN_FAITH_PERMITTED", ("text",),
     "only when the faith's moral code lists what is permitted"),
    ("faith_line", "Faith - one moral list (allowed / wrongs / honours)", "DYN_FAITH_LINE", ("label", "text"),
     "once per list the faith's code carries; the label is the faith's own word for it (data)"),
    ("faith_holy_parish", "Faith - the holy man of the district", "DYN_FAITH_HOLY_PARISH", ("title",),
     "only when the faith names a parish cleric (title is 'a <title>' / 'an <title>')"),
    ("faith_holy_prelate", "Faith - the greatest of them", "DYN_FAITH_HOLY_PRELATE", ("title",),
     "only when the faith names a prelate"),
    ("faith_holy_court", "Faith - the one who serves a lord's hall", "DYN_FAITH_HOLY_COURT", ("title",),
     "only when the faith names a court cleric"),
    ("faith_holy_houses", "Faith - where you worship", "DYN_FAITH_HOLY_HOUSES", ("houses",),
     "only when the faith names its houses of worship"),
    ("faith_holy_head", "Faith - the head of the faith", "DYN_FAITH_HOLY_HEAD", ("head",),
     "only when the faith has a head"),
    ("faith_holy_place", "Faith - its holy place", "DYN_FAITH_HOLY_PLACE", ("place",),
     "only when the faith has a holy place"),
    ("faith_holy_swear", "Faith - what you swear by", "DYN_FAITH_HOLY_SWEAR", ("names",),
     "only when the faith has dedications (at most 4)"),
    ("faith_holy", "Faith - your own holy men and houses", "DYN_FAITH_HOLY", ("holy",),
     "only when at least one of the pieces above applies"),
])

# ============================================================================
# NEWS OF THE REALM AT WAR (db/war_engine: context_block, letter_war_block, score_sentence)
# ============================================================================
DYN_WAR_HEADER_TALK = "NEWS OF THE REALM AT WAR (heard of, far off unless it touches you):"

DYN_WAR_HEADER_LETTER = (
    "NEWS OF THE REALM AT WAR (what is known at every hearth, and in your own "
    "lands first):")

DYN_WAR_LINE = "{atk} wars upon {defender}. {score}"

DYN_WAR_HOLY = "They call it holy."

DYN_WAR_YOURS = "(Your own realm is in this war.)"

DYN_WAR_THEIRS = "(The realm of the one you write to is in this war.)"

DYN_WAR_SCORE_YOUNG = "The war is young."

DYN_WAR_SCORE_VERY_WELL = "The war goes very well for {side}."

DYN_WAR_SCORE_WELL = "The war goes well for {side}."

_reg("News of the realm at war", [
    ("war_header_talk", "War news - header (the parley)", "DYN_WAR_HEADER_TALK", (),
     "only when a raging war's word has had time to travel (the parley's block; at most 2 wars, 1 in a brief prompt)"),
    ("war_header_letter", "War news - header (a letter)", "DYN_WAR_HEADER_LETTER", (),
     "only in a letter's writing prompt, when a raging war is known to the writer"),
    ("war_line", "War news - one war", "DYN_WAR_LINE", ("atk", "defender", "score"),
     "once per war shown"),
    ("war_holy", "War news - they call it holy", "DYN_WAR_HOLY", (),
     "only after a war line, when the war is holy"),
    ("war_yours", "War news - your own realm is in it", "DYN_WAR_YOURS", (),
     "only in a letter, when the writer's own realm is a party"),
    ("war_theirs", "War news - the reader's realm is in it", "DYN_WAR_THEIRS", (),
     "only in a letter, when the reader's realm is a party"),
    ("war_score_young", "War news - the war is young", "DYN_WAR_SCORE_YOUNG", (),
     "only after a war line whose score is level"),
    ("war_score_very_well", "War news - it goes very well for a side", "DYN_WAR_SCORE_VERY_WELL", ("side",),
     "only after a war line whose score is lopsided"),
    ("war_score_well", "War news - it goes well for a side", "DYN_WAR_SCORE_WELL", ("side",),
     "only after a war line whose score leans one way"),
])

# ============================================================================
# THE SITTING SO FAR (db/council_session.tally_block). The MOTION ON THE FLOOR text is built
# in main.py (run_dialogue_generation), not here - it is another builder's lift.
# ============================================================================
DYN_SITTING_HEADER = (
    "THE SITTING SO FAR — who has held the floor. This is the room in "
    "front of you, not hearsay, and you may refer to it plainly.")

DYN_SITTING_CHAIR = (
    "CHAIRS this sitting, and it is their office to keep "
    "it to the matter and call on those who have not spoken")

DYN_SITTING_GUEST = (
    "a GUEST of this sitting, the head of {town}, seated for its walls: "
    "they may speak to anything before the table, and their vote counts "
    "on that town's walls alone")

DYN_SITTING_NOT_SPOKEN = "{who} — has not spoken yet"

DYN_SITTING_JUST_SPOKE = "{who} — just spoke ({spoke} in all)"

DYN_SITTING_SPOKEN = "{who} — spoken {spoke}, last {waited} {turns} ago"

DYN_SITTING_SETTLED = "SETTLED ALREADY: {decided}"

DYN_SITTING_VOTE = (
    "THE VOTE STANDS: {ayes} for, "
    "{nays} against, {abstain} abstaining.")

_reg("The sitting so far (council)", [
    ("sitting_header", "The sitting - header", "DYN_SITTING_HEADER", (),
     "only at a seated council, when there is any tally to show"),
    ("sitting_chair", "The sitting - who chairs", "DYN_SITTING_CHAIR", (),
     "only on the chair's own row (joined after ' — ')"),
    ("sitting_guest", "The sitting - a town's head as guest", "DYN_SITTING_GUEST", ("town",),
     "only on a guest's own row (joined after ' — '): a town's head seated for its walls (P10)"),
    ("sitting_not_spoken", "The sitting - has not spoken", "DYN_SITTING_NOT_SPOKEN", ("who",),
     "once per councillor who has not spoken yet"),
    ("sitting_just_spoke", "The sitting - just spoke", "DYN_SITTING_JUST_SPOKE", ("who", "spoke"),
     "once per councillor who spoke on the latest turn"),
    ("sitting_spoken", "The sitting - spoken, and how long ago", "DYN_SITTING_SPOKEN",
     ("who", "spoke", "waited", "turns"),
     "once per councillor who has spoken but not on the latest turn (turns is 'turn' / 'turns')"),
    ("sitting_settled", "The sitting - settled already", "DYN_SITTING_SETTLED", ("decided",),
     "once per matter already decided (at most 4)"),
    ("sitting_vote", "The sitting - the vote stands", "DYN_SITTING_VOTE", ("ayes", "nays", "abstain"),
     "only when votes have been cast on a motion"),
])

# ============================================================================
# WHAT YOU KNOW OF OTHERS' DEEDS (db/deeds.known_block) - the header only; the deed lines
# are built from data. Other probes match this header text, which is unchanged.
# ============================================================================
DYN_DEEDS_KNOWN_HEADER = (
    "WHAT YOU KNOW OF OTHERS' DEEDS (yours to speak of or to keep, as "
    "your nature and your stake decide; nothing beyond these lines is "
    "known to you):")

_reg("What you know of others' deeds", [
    ("deeds_known_header", "Deeds you know of - header", "DYN_DEEDS_KNOWN_HEADER", (),
     "only when the soul knows of any deed of another (the deed lines themselves are built from the world)"),
])

# ============================================================================
# WHAT IS LAID AT YOUR DOOR (db/deeds.charges_block, bug 11-22) - a wrong of
# this soul's that others know of, or a tale told of them that they have
# heard. Each line ends with DYN_MENU_ACCUSED_TRUE or _FALSE (the truth only
# the soul holds).
# ============================================================================
DYN_CHARGES_HEADER = (
    "WHAT IS LAID AT YOUR DOOR (a wrong of yours that others know of, or a "
    "tale told of you; the truth after each is yours alone):")

DYN_CHARGES_LORD_KNOWS = "The lord knows of it."

DYN_CHARGES_OTHERS_KNOW = "It is known beyond you."

_reg("What is laid at your door", [
    ("charges_header", "Laid at your door - header", "DYN_CHARGES_HEADER", (),
     "only when a wrong of this soul's is known to the lord or to more than a few, or a tale of them has reached them"),
    ("charges_lord_knows", "Laid at your door - the lord knows", "DYN_CHARGES_LORD_KNOWS", (),
     "after the wrong's line, when the lord holds it"),
    ("charges_others_know", "Laid at your door - known beyond you", "DYN_CHARGES_OTHERS_KNOW", (),
     "after the wrong's line, when the lord does not hold it"),
])

# ============================================================================
# A HUSHED KNOWER (cases C4): after a deed's line in WHAT YOU KNOW OF OTHERS' DEEDS, when someone
# has bought, begged or frightened the knower's silence (KNOWS_DEED.hushed_by / hush_how). A
# soul who did not know he was hushed spoke freely of it.
# ============================================================================
DYN_DEED_HUSH_THREATENED = "{who} has threatened you to keep quiet about it."

DYN_DEED_HUSH_ASKED = "{who} has begged you to keep quiet about it."

DYN_DEED_HUSH_PAID = "{who} has paid you to keep quiet about it."

DYN_DEED_HUSH_SEAL = "{who} confessed this to you under the sacred seal; you are bound not to speak of it."

_reg("A hushed knower", [
    ("deed_hush_threatened", "Hushed - by a threat", "DYN_DEED_HUSH_THREATENED", ("who",),
     "after a known deed's line, when its knower was threatened to silence and the hush still holds"),
    ("deed_hush_asked", "Hushed - by a plea", "DYN_DEED_HUSH_ASKED", ("who",),
     "after a known deed's line, when its knower was asked to keep it quiet and the hush still holds"),
    ("deed_hush_paid", "Hushed - by a bribe", "DYN_DEED_HUSH_PAID", ("who",),
     "after a known deed's line, when its knower was paid for silence and the hush still holds"),
    ("deed_hush_seal", "Hushed - by the seal of confession", "DYN_DEED_HUSH_SEAL", ("who",),
     "after a known deed's line, when it was confessed under the sacramental seal"),
])

# ============================================================================
# MATTERS UNDER INQUIRY OR CHARGE THAT TOUCH YOU (cases C4, db/case_trail.case_block): for each
# OPEN case on a deed this soul holds (or a charge laid against them), the parts of the deed's
# trail that this soul itself holds - where it was at that hour and who was there, the render it
# handed in or the roll it read, the keys - and the truth line for the doer or the wrongly
# charged (DYN_MENU_ACCUSED_TRUE / _FALSE; not repeated in a court scene, whose directive gives
# it). Ends with DYN_CASE_CLOSED. The 11-22 council invented key registers, rolls and years of
# service where these facts were missing.
# ============================================================================
DYN_CASE_HEADER = (
    "MATTERS UNDER INQUIRY OR CHARGE THAT TOUCH YOU (only what you hold yourself; others may "
    "hold more, or less, and none of it is proof until it is weighed):")

DYN_CASE_MATTER = "The matter of {what}, {when}: {standing}."

DYN_CASE_STANDING_INQUIRY = "it is under inquiry, and no one is charged with it yet"

DYN_CASE_STANDING_CHARGED = "{accused} stands charged with it, brought by {accuser}"

DYN_CASE_STANDING_CHARGED_NOACC = "{accused} stands charged with it"

DYN_CASE_STANDING_YOU_CHARGED = "you stand charged with it, brought by {accuser}"

DYN_CASE_STANDING_YOU_CHARGED_NOACC = "you stand charged with it"

# Appended to a charged matter whose case is bound over to the shire ({day}: the quarter day it sits,
# shire_session.sitting_words)
DYN_CASE_AT_SHIRE = "It is bound over to the shire court, which sits on {day}."

DYN_CASE_WHEN_UNKNOWN = "on a day not set down"

DYN_CASE_PRESENT = "You were at {place} at that hour; there with you: {who}."

DYN_CASE_RENDER_PAID = "You know that {place} paid {real} in render."

DYN_CASE_ROLL_SHORT = "The month's roll enters that render at {entered}."

DYN_CASE_ROLL_BOOKED = "The roll enters a draw of {entered} on {when}, set down as \"{label}\" by {by}."

DYN_CASE_KEYS = "Those who held keys to the treasury chest then: {who}."

DYN_CASE_DOOR_KEY = "The door was opened with a key taken from {owner}."

DYN_CASE_SWORN_FALSE = (
    "You have agreed to swear before the court {story}. It is not true, and you know it; what you "
    "were given or told to do it is yours to remember.")

DYN_CASE_SWORN_TRUE = "You have agreed to swear before the court {story}."

DYN_SWORN_STORY_SAW = "that you saw {accused} at it"

DYN_CASE_CLOSED = (
    "These are all the keys, rolls, witnesses and papers in these matters that you know of: name "
    "no others, and give no sum, day or count of people beyond what is written here.")

_reg("Matters that touch you", [
    ("case_header", "Matters - header", "DYN_CASE_HEADER", (),
     "only when an open case (inquiry or charge) stands on a deed this soul holds, or against them"),
    ("case_matter", "Matters - one matter", "DYN_CASE_MATTER", ("what", "when", "standing"),
     "once per open matter (at most 3); standing is one of the three lines below"),
    ("case_standing_inquiry", "Matters - under inquiry", "DYN_CASE_STANDING_INQUIRY", (),
     "the standing of an inquiry with no one charged"),
    ("case_standing_charged", "Matters - charged, with accuser", "DYN_CASE_STANDING_CHARGED",
     ("accused", "accuser"), "the standing of a charged case whose accuser is known"),
    ("case_standing_charged_noacc", "Matters - charged", "DYN_CASE_STANDING_CHARGED_NOACC",
     ("accused",), "the standing of a charged case with no named accuser"),
    ("case_standing_you_charged", "Matters - you are charged, with accuser", "DYN_CASE_STANDING_YOU_CHARGED",
     ("accuser",), "the standing of a charged case, to the accused himself"),
    ("case_standing_you_charged_noacc", "Matters - you are charged", "DYN_CASE_STANDING_YOU_CHARGED_NOACC",
     (), "the standing of a charged case with no named accuser, to the accused himself"),
    ("case_at_shire", "Matters - bound over to the shire", "DYN_CASE_AT_SHIRE", ("day",),
     "appended to a charged matter whose case is bound over to the shire court (day: the quarter day it sits)"),
    ("case_when_unknown", "Matters - day not set down", "DYN_CASE_WHEN_UNKNOWN", (),
     "the matter's when, if the deed's day is not on record"),
    ("case_present", "Matters - you were there", "DYN_CASE_PRESENT", ("place", "who"),
     "when this soul is on the deed's roster of who was there at that hour, and others were too"),
    ("case_render_paid", "Matters - the render the town paid", "DYN_CASE_RENDER_PAID",
     ("place", "real"), "a soul of the town who knows what it paid, for a render a reeve cut short"),
    ("case_roll_short", "Matters - the roll's render figure", "DYN_CASE_ROLL_SHORT", ("entered",),
     "the clerk or chancellor who knows the roll, for a render entered short"),
    ("case_roll_booked", "Matters - the roll's entry", "DYN_CASE_ROLL_BOOKED",
     ("entered", "when", "label", "by"), "the clerk or chancellor who knows the roll, for a draw booked under a heading"),
    ("case_keys", "Matters - the chest's keyholders then", "DYN_CASE_KEYS", ("who",),
     "a soul who held a key then, or sits at the lord's council"),
    ("case_door_key", "Matters - the stolen key", "DYN_CASE_DOOR_KEY", ("owner",),
     "the key's owner, or one who saw the door opened"),
    ("case_sworn_false", "Matters - sworn to a lie", "DYN_CASE_SWORN_FALSE", ("story",),
     "a witness who agreed (bought, frightened or persuaded) to swear to what he did not see (cases C5g-2)"),
    ("case_sworn_true", "Matters - sworn to what you saw", "DYN_CASE_SWORN_TRUE", ("story",),
     "a witness who agreed to swear to what he truly saw"),
    ("sworn_story_saw", "Matters - the sworn story", "DYN_SWORN_STORY_SAW", ("accused",),
     "the story a sworn witness agreed to tell (also his prepared answer in testimony)"),
    ("case_closed", "Matters - closed world", "DYN_CASE_CLOSED", (),
     "once, after the matters"),
])

# ============================================================================
# BINDING OVER (cases C5h): the council is the private inquiry, the moot the public trial; to bind a man
# over to answer is itself a mark (plan §4f.7, user 11-22 "COUNCIL FIRST, MOOT SECOND"). The table weighs
# what bears the charge out (as the lord's case holds it) against that cost; a lord who binds on talk alone
# pays in his household's eyes.
# ============================================================================
DYN_TABLE_PRESS_PROOF = "What bears it out, as the matter stands before you: {proof}."

DYN_TABLE_PROOF_SAW = "{n} who say they saw it"

DYN_TABLE_PROOF_SAW_ONE = "one who says they saw it"

DYN_TABLE_PROOF_SWORN = "{n} sworn to it"

DYN_TABLE_PROOF_FOUND = "what an inquiry found"

DYN_TABLE_PROOF_TALK = "nothing but talk"

DYN_TABLE_PRESS_COST = "To bind a man over marks him and his kin, even if he is cleared."

DYN_BIND_THIN_MEMORY = "The lord bound {accused} over to answer on little more than talk."

# CASES C6c: the lord SUMMONS a soul beyond his reach to come and answer. The form is the clerk's sealed schedule
# (narration, never anyone's voice; the sender's own words are the model-written cover beneath it).
DYN_SUMMONS_FORM = (
    "By the lord's word: {name} is bidden to come to {keep} within {days} days and answer in the matter of "
    "{matter}.")

DYN_SUMMONED_MEMORY = "The lord summoned me to come and answer in the matter of {matter}."

# CASES C8: COLD CASES and a man FOUND SLAIN. An inquiry nobody has worked for a long while goes cold (new evidence
# warms it); a killing no one saw opens an inquiry when the body is found - the death is known, not the hand.
DYN_CASE_COLD = "It has gone cold: no one has looked into it for a long while."

DYN_FOUND_SLAIN = "{victim} was found slain, and no one knows by whose hand."

_reg("Matters - cold cases and the found dead", [
    ("case_cold", "Matters - a case gone cold", "DYN_CASE_COLD", (),
     "beside the matter line in the case block, for an inquiry nobody has worked in sixty days (cases C8)"),
    ("found_slain", "Word - a man found slain", "DYN_FOUND_SLAIN", ("victim",),
     "the household word that a killing no one saw has been found (cases C8); the inquiry stands on it"),
])

# DEEDS BOOK P9: cases that used to END IN SILENCE now send the lord word, once, by an officer. These are the
# FACTS the bearer carries (his spoken opening is the model's own); the journal line is built from them.
DYN_GRIEVANCE_LAPSING = (
    "The grievance {accuser} brought against {accused} over {what} has stood unanswered. If no one takes it up "
    "it will fall away within a few days.")

DYN_GRIEVANCE_LAPSING_NOACC = (
    "The grievance against {accused} over {what} has stood unanswered. If no one takes it up it will fall away "
    "within a few days.")

DYN_INQUIRY_WENT_COLD = "The inquiry into {what} has gone cold: no one has worked it in sixty days."

DYN_INQUIRY_WENT_COLD_VICTIM = (
    "The inquiry into {what}, a wrong done to {victim}, has gone cold: no one has worked it in sixty days.")

# No man is judge in his own cause: the chancellor or justice who would have doomed a case is its accused, so
# it was held back. The lord is told once that it waits on him.
DYN_OWN_CAUSE_HELD = (
    "{accused} is the one accused over {what}, and so could not sit in judgement on it. It waits until you "
    "hear it yourself.")

_reg("Word - cases that end unheard", [
    ("own_cause_held", "Word - a judge accused in his own court", "DYN_OWN_CAUSE_HELD", ("accused", "what"),
     "the officer's word, once, when the judge of a case is its accused and the case is held for the lord"),
    ("grievance_lapsing", "Word - a grievance about to lapse", "DYN_GRIEVANCE_LAPSING",
     ("accuser", "accused", "what"),
     "the officer's word, once, a few days before an unpressed grievance the lord knows of falls away"),
    ("grievance_lapsing_noacc", "Word - a grievance about to lapse, no accuser", "DYN_GRIEVANCE_LAPSING_NOACC",
     ("accused", "what"), "the same when no one stands as accuser"),
    ("inquiry_went_cold", "Word - an inquiry gone cold", "DYN_INQUIRY_WENT_COLD", ("what",),
     "the officer's word, once, on the day an inquiry of the lord's goes cold (sixty days unworked)"),
    ("inquiry_went_cold_victim", "Word - an inquiry gone cold, the wronged named", "DYN_INQUIRY_WENT_COLD_VICTIM",
     ("what", "victim"), "the same when the wronged soul is known"),
])

# CASES C7b: THE INVESTIGATOR QUESTIONS A SOUL (a voiced scene when the lord is by; the dice otherwise). The asker's
# directive; the one asked carries the ordinary testimony block for {topic}.
DYN_QUESTION_SCENE_ASKER = (
    "You are looking into {matter} for your lord, and you have come to ask {name} {topic_words}. Ask it in your "
    "own manner; hear what they say, and judge it for yourself.")

DYN_QUESTION_TOPIC_WORDS = {
    "what_saw": "what they saw of it",
    "whereabouts": "where they were at that hour",
    "who_with": "who they were with at that hour",
    "keys": "who held the keys",
    "the_record": "what the rolls show",
}

_reg("Matters - the investigator asks", [
    ("question_scene_asker", "Investigator - questioning a soul", "DYN_QUESTION_SCENE_ASKER",
     ("matter", "name", "topic_words"),
     "the investigator's directive in a voiced questioning scene (cases C7b); topic_words from DYN_QUESTION_TOPIC_WORDS"),
])

# CASES C7a: THE CULPRIT COVERS HIS TRACKS. An alibi agreed between a doer and one close to him: each soul's case
# block carries what was agreed (it is not true), and his testimony menu offers it as a plain claim.
DYN_CASE_ALIBI_MINE = (
    "You mean to say you were at {place} with {other} at that hour. It is not true, and {other} has agreed to "
    "say the same.")

DYN_CASE_ALIBI_THEIRS = (
    "You have agreed to say that {doer} was with you at {place} at that hour. It is not true.")

_reg("Matters - an agreed alibi", [
    ("case_alibi_mine", "Matters - your agreed alibi", "DYN_CASE_ALIBI_MINE", ("place", "other"),
     "the doer's own case block once he and an accomplice agreed an alibi (cases C7a)"),
    ("case_alibi_theirs", "Matters - the alibi you agreed to give", "DYN_CASE_ALIBI_THEIRS", ("doer", "place"),
     "the accomplice's case block: he agreed to give the doer an alibi"),
])

# CASES C6c: TORTURE AIMED AT A CASE. What pain draws out may be true or false: the guilty may own it, a witness
# may tell what he saw, an innocent may "own" what he never did to make it stop (a `coerced` tale). The narration
# for one who holds out and for one who truly knows nothing is the SAME line (never an oracle on guilt). Plain
# sentences: the dungeon panel shows them as its other lines; the court wraps the recantation as narration.
DYN_TORTURE_OWNS = "Under the pain, {name} owns to {matter}."

DYN_TORTURE_TELLS = "Under the pain, {name} tells what they saw of {matter}."

DYN_TORTURE_NOTHING = "{name} cries out and bears it, and owns to nothing of {matter}."

DYN_COERCED_MEMORY = "Under the pain I owned to {matter}, though I never did it."

DYN_COERCED_RECANT = "{name} takes back what was drawn out of them under torture."

_reg("Matters - torture on a case", [
    ("torture_owns", "Torture - he owns to it", "DYN_TORTURE_OWNS", ("name", "matter"),
     "narration: the prisoner 'confesses' under torture (true or coerced: the line is the same)"),
    ("torture_tells", "Torture - he tells what he saw", "DYN_TORTURE_TELLS", ("name", "matter"),
     "narration: a witness held and tortured tells his true sighting"),
    ("torture_nothing", "Torture - he owns to nothing", "DYN_TORTURE_NOTHING", ("name", "matter"),
     "narration: he holds out OR knows nothing - one line for both, never telling which"),
    ("coerced_memory", "Memory - a false confession", "DYN_COERCED_MEMORY", ("matter",),
     "the memory of an innocent who owned to a deed under torture"),
    ("coerced_recant", "Court - a coerced confession taken back", "DYN_COERCED_RECANT", ("name",),
     "narration at a hearing: the accused takes back what torture drew out"),
])

_reg("Matters - the summons", [
    ("summons_form", "Summons - the sealed form", "DYN_SUMMONS_FORM", ("name", "keep", "days", "matter"),
     "the clerk's fixed schedule of a summons letter ({days} in words)"),
    ("summoned_memory", "Memory - you were summoned", "DYN_SUMMONED_MEMORY", ("matter",),
     "a memory for the soul who received the lord's summons"),
])

_reg("Matters - binding over", [
    ("table_press_proof", "Council - what bears a charge out", "DYN_TABLE_PRESS_PROOF", ("proof",),
     "a table fact when the council weighs bringing a man to answer; {proof} joins the parts below with commas and 'and'"),
    ("table_proof_saw", "Council - proof: who saw it", "DYN_TABLE_PROOF_SAW", ("n",),
     "a part of {proof}: the souls who told the lord they saw it ({n} in words)"),
    ("table_proof_saw_one", "Council - proof: one who saw it", "DYN_TABLE_PROOF_SAW_ONE", (),
     "a part of {proof}: a single soul who told the lord they saw it"),
    ("table_proof_sworn", "Council - proof: sworn witnesses", "DYN_TABLE_PROOF_SWORN", ("n",),
     "a part of {proof}: the witnesses who agreed to swear ({n} in words)"),
    ("table_proof_found", "Council - proof: an inquiry's findings", "DYN_TABLE_PROOF_FOUND", (),
     "a part of {proof}: an inquiry found something that bears it out"),
    ("table_proof_talk", "Council - proof: talk only", "DYN_TABLE_PROOF_TALK", (),
     "{proof} when nothing but hearsay bears it out"),
    ("table_press_cost", "Council - the cost of binding over", "DYN_TABLE_PRESS_COST", (),
     "a table fact beside the proof when the council weighs bringing a man to answer"),
    ("bind_thin_memory", "Memory - bound over on talk", "DYN_BIND_THIN_MEMORY", ("accused",),
     "a memory for the accused's kin when the lord binds him over on hearsay alone"),
])

# ============================================================================
# YOUR TESTIMONY (cases C5c, db/testimony.py): when the lord asks a soul a TOPIC question on an
# open matter, the soul picks its answer by id in `testify` (before `speech`) from a menu the
# server built from what it really holds, what it is hiding and any story it has prepared; the
# voiced line follows the recorded one. No option is marked true or false: the soul knows its own
# truth from its other blocks. The liar's tell line says how well a lie would be hidden.
# ============================================================================
DYN_TESTIFY_HEADER = (
    "YOUR TESTIMONY - the lord asks {topic}. Choose your answer by its id in testify before you "
    "speak, then say it in your own words, and add nothing to it the lord could hold you to:")

DYN_TESTIFY_OPT = "- [{id}] {claim}"

DYN_TESTIFY_TOPIC_SAW = "what you saw of the matter of {matter}"

DYN_TESTIFY_TOPIC_WHERE = "where you were at the hour of the matter of {matter}"

DYN_TESTIFY_TOPIC_WITH = "who was with you at the hour of the matter of {matter}"

DYN_TESTIFY_TOPIC_KEYS = "who holds the keys to the treasury chest"

DYN_TESTIFY_TOPIC_RECORD = "what the roll says of the matter of {matter}"

DYN_TESTIFY_CLAIM_AT = "You were at {place} at that hour."

DYN_TESTIFY_CLAIM_ELSEWHERE = "You were not there at that hour."

DYN_TESTIFY_CLAIM_WITH = "With you there then: {who}."

DYN_TESTIFY_CLAIM_SAW = "You saw {doer} at it."

DYN_TESTIFY_CLAIM_SAW_UNKNOWN = "You saw someone at it: {descriptor}."

DYN_TESTIFY_CLAIM_TOLD = "You were told of it by {source}."

DYN_TESTIFY_CLAIM_KEYS = "The keys to the treasury chest are held by {who}."

DYN_TESTIFY_CLAIM_RECORD = "{record}"

DYN_TESTIFY_CLAIM_COVER = "Tell the story you have ready: {story}."

DYN_TESTIFY_CLAIM_DONT_KNOW = "Say truly that you do not know."

# CASES C5i: the same menu, asked before the moot (a formal court sitting): the hall hears it all.
DYN_TESTIFY_AT_MOOT = (
    "You answer before the court: all in the hall hear what you say, and a lie sworn here is "
    "perjury.")

DYN_TESTIFY_CLAIM_DENY = "Deny any part in it, or any knowledge of it."

DYN_TESTIFY_CLAIM_REFUSE = "Refuse to answer."

DYN_TESTIFY_CLAIM_CONFESS = "Own that you did it."

DYN_TESTIFY_TELL_WELL = "Should you lie in this, you hide it well: little would show."

DYN_TESTIFY_TELL_POORLY = (
    "Should you lie in this, it would show on you - in your eyes, your hands, your voice - and you "
    "know it.")

_reg("Your testimony", [
    ("testify_header", "Testimony - header", "DYN_TESTIFY_HEADER", ("topic",),
     "when the lord asks the soul a topic question on an open matter (cases C5c)"),
    ("testify_opt", "Testimony - one answer, with its id", "DYN_TESTIFY_OPT", ("id", "claim"),
     "once per answer the soul may give (the claim is one of the lines below)"),
    ("testify_topic_saw", "Testimony topic - what you saw", "DYN_TESTIFY_TOPIC_SAW", ("matter",),
     "the header's topic for the 'What did you see?' question"),
    ("testify_topic_where", "Testimony topic - where you were", "DYN_TESTIFY_TOPIC_WHERE", ("matter",),
     "the header's topic for the 'Where were you at that hour?' question"),
    ("testify_topic_with", "Testimony topic - who was with you", "DYN_TESTIFY_TOPIC_WITH", ("matter",),
     "the header's topic for the 'Who was with you then?' question"),
    ("testify_topic_keys", "Testimony topic - the keys", "DYN_TESTIFY_TOPIC_KEYS", (),
     "the header's topic for the 'Who holds the keys?' question"),
    ("testify_topic_record", "Testimony topic - the roll", "DYN_TESTIFY_TOPIC_RECORD", ("matter",),
     "the header's topic for the 'What does the roll say?' question"),
    ("testify_claim_at", "Testimony - you were there", "DYN_TESTIFY_CLAIM_AT", ("place",),
     "where were you: the soul was on the deed's roster"),
    ("testify_claim_elsewhere", "Testimony - you were not there", "DYN_TESTIFY_CLAIM_ELSEWHERE", (),
     "where were you: the soul was not on the deed's roster"),
    ("testify_claim_with", "Testimony - who was with you", "DYN_TESTIFY_CLAIM_WITH", ("who",),
     "who was with you: the others on the roster, as the soul would name them"),
    ("testify_claim_saw", "Testimony - you saw the doer", "DYN_TESTIFY_CLAIM_SAW", ("doer",),
     "what did you see: the soul saw and can name the doer"),
    ("testify_claim_saw_unknown", "Testimony - you saw a stranger", "DYN_TESTIFY_CLAIM_SAW_UNKNOWN",
     ("descriptor",), "what did you see: the soul saw a doer it cannot name"),
    ("testify_claim_told", "Testimony - you were told", "DYN_TESTIFY_CLAIM_TOLD", ("source",),
     "what did you see: the soul only heard of it"),
    ("testify_claim_keys", "Testimony - the keyholders", "DYN_TESTIFY_CLAIM_KEYS", ("who",),
     "who holds the keys: the public office holders the soul knows"),
    ("testify_claim_record", "Testimony - the roll", "DYN_TESTIFY_CLAIM_RECORD", ("record",),
     "what does the roll say: the roll line the soul knows (DYN_CASE_ROLL_* filled)"),
    ("testify_claim_cover", "Testimony - a prepared story", "DYN_TESTIFY_CLAIM_COVER", ("story",),
     "a story the soul's cover-up prepared (an alibi, a blame)"),
    ("testify_claim_dont_know", "Testimony - you do not know", "DYN_TESTIFY_CLAIM_DONT_KNOW", (),
     "an honest soul who holds nothing on this question"),
    ("testify_at_moot", "Testimony - before the court", "DYN_TESTIFY_AT_MOOT", (),
     "after the testimony header when the question is put at a formal court sitting (cases C5i)"),
    ("testify_claim_deny", "Testimony - deny", "DYN_TESTIFY_CLAIM_DENY", (),
     "a doer, or a hushed soul"),
    ("testify_claim_refuse", "Testimony - refuse", "DYN_TESTIFY_CLAIM_REFUSE", (),
     "always offered"),
    ("testify_claim_confess", "Testimony - confess", "DYN_TESTIFY_CLAIM_CONFESS", (),
     "a doer of the deed"),
    ("testify_tell_well", "Testimony - a lie would be well hidden", "DYN_TESTIFY_TELL_WELL", (),
     "a doer or hushed soul whose deceit beats the lord's perception"),
    ("testify_tell_poorly", "Testimony - a lie would show", "DYN_TESTIFY_TELL_POORLY", (),
     "a doer or hushed soul whose deceit does not beat the lord's perception"),
])

# ============================================================================
# PRESSED OR CONFRONTED ON YOUR TESTIMONY (cases C5d, db/case_board.py): the lord presses a soul on
# what he said (no proof: a roll), or puts a piece of evidence against it (only what the player
# himself linked as contradicting it). The server rolls from the soul's OWN truth; this line tells
# the soul the outcome to voice. A cracked soul's next answer is limited to the truth (testimony).
# ============================================================================
DYN_PRESS_CRACK = (
    "The lord presses you on what you said of the matter of {matter}, and you cannot hold to it: "
    "take it back now, and say what is true.")

DYN_PRESS_HOLD = (
    "The lord presses you on what you said of the matter of {matter}; you hold to it, and you may "
    "take offence at being doubted as an honest soul would.")

DYN_PRESS_STUNG = (
    "The lord presses you on what you said of the matter of {matter} as though you lied, and you did "
    "not: it stings.")

DYN_CONFRONT_CRACK = (
    "The lord puts {evidence} to you against what you said of the matter of {matter}, and it undoes "
    "you: take it back now, and say what is true.")

DYN_CONFRONT_HOLD = (
    "The lord puts {evidence} to you against what you said of the matter of {matter}; you hold to "
    "your word, and you may take offence at it as an honest soul would.")

DYN_CONFRONT_STUNG = (
    "The lord puts {evidence} to you as though it proved you a liar, and it does not: you told the "
    "truth, and you know it.")

DYN_EVIDENCE_SAID = "what {who} said of it"

DYN_EVIDENCE_FOUND = "what {who} found"

_reg("Pressed or confronted", [
    ("press_crack", "Pressed - you crack", "DYN_PRESS_CRACK", ("matter",),
     "the lord pressed the soul on his testimony, he had lied, and the roll broke him (cases C5d)"),
    ("press_hold", "Pressed - you hold", "DYN_PRESS_HOLD", ("matter",),
     "the lord pressed the soul on his testimony, he had lied, and he held"),
    ("press_stung", "Pressed - an honest soul stung", "DYN_PRESS_STUNG", ("matter",),
     "the lord pressed the soul on his testimony, and he had told the truth"),
    ("confront_crack", "Confronted - you crack", "DYN_CONFRONT_CRACK", ("evidence", "matter"),
     "the lord put contradicting evidence to a lying soul, and it broke him"),
    ("confront_hold", "Confronted - you hold", "DYN_CONFRONT_HOLD", ("evidence", "matter"),
     "the lord put evidence to a lying soul, and he held"),
    ("confront_stung", "Confronted - an honest soul stung", "DYN_CONFRONT_STUNG", ("evidence",),
     "the lord put evidence to a soul who had told the truth"),
    ("evidence_said", "Evidence - a testimony", "DYN_EVIDENCE_SAID", ("who",),
     "the confronting piece is another soul's testimony"),
    ("evidence_found", "Evidence - an inquiry's finding", "DYN_EVIDENCE_FOUND", ("who",),
     "the confronting piece is an officer's finding"),
])

# ============================================================================
# THE CHEST'S KEEPING and the ROLL'S HANDS (cases C4, db/finance_facts): who holds the treasury
# chest's keys (office keys only: a secretly cut copy is its holder's secret), and who set down
# each recent entry. The 11-22 council invented five keyholders and a key register.
# ============================================================================
DYN_CHEST_CUSTODY = (
    "The treasury chest stands in {room}; its keys are held by {who}. No other key to it is "
    "known to you.")

DYN_CHEST_CUSTODY_OFFICES = (
    "The keys to the treasury chest go with the offices: held now by {who}. No other key to it "
    "is known to you.")

DYN_LEDGER_ENTRY_BY = "{entry}, set down by {by}"

_reg("The chest's keeping", [
    ("chest_custody", "Chest - where and who holds the keys", "DYN_CHEST_CUSTODY", ("room", "who"),
     "in the council's and the officers' finance facts, when the chest is placed in a room"),
    ("chest_custody_offices", "Chest - keys by office", "DYN_CHEST_CUSTODY_OFFICES", ("who",),
     "the same, before the chest has a room (the keep not yet walked)"),
    ("ledger_entry_by", "Roll - who set an entry down", "DYN_LEDGER_ENTRY_BY", ("entry", "by"),
     "once per recent ledger entry whose line names who drew it"),
])

# ============================================================================
# WHAT THE INQUIRY FOUND (cases C5a, db/officer_missions `inquire`): the facts an investigator
# carries back on a matter, as word.send_word facts (his own voice carries them in the talk; these
# are what he knows, never a scripted speech). A conflicted officer's report is built from the
# same lines - it simply leaves some out, or names the wrong man; the lord must judge it.
# ============================================================================
DYN_FIND_PRESENT = "{who} was at {place} at that hour."

DYN_FIND_RECORD_SHORT = "The month's roll enters the render at {entered}, though {real} was paid in."

DYN_FIND_RECORD_BOOKED = (
    "The roll enters a draw of {entered} on {when} as \"{label}\", set down by {by}, and nothing "
    "was received for it.")

DYN_FIND_KEYS = "Only {who} held keys to the treasury chest then."

DYN_FIND_WITNESS = "{witness} saw {doer} at it."

DYN_FIND_WITNESS_UNKNOWN = "{witness} saw someone at it: {descriptor}."

DYN_FIND_SILENT = "{witness} would say nothing of it."

DYN_FIND_LAUNDRY = "Bloodstained clothes belonging to {who} turned up in the wash around that time."

DYN_FIND_WITCHCRAFT = "Witching goods — {item} — were found in the keeping of {who}."

DYN_FIND_SUSPECT = "{officer} believes {suspect} did it."

DYN_FIND_NO_SUSPECT = "{officer} can name no one for it yet."

# C5g-2b: an inquiry into a TALE (a rumour deed). Nothing in the world bears it out (no trail was ever
# laid), and the tellers can be followed back; the trace may stop short of the one who began it.
DYN_FIND_NO_TRAIL = "Nothing bears it out: no one saw it done, and nothing shows it."

DYN_FIND_ORIGIN = "The tale goes back, teller by teller, to {who}."

DYN_FIND_ORIGIN_LOST = "The tale goes back as far as {who}, and there the trail of tellers is lost."

# C6b: a chamber searched, a soul watched, his letters read. What was found is fact; what it means is the lord's
# to judge (a planted thing is found exactly as a kept one is).
DYN_FIND_ITEM = "{item} was found among {owner}'s things."

DYN_FIND_BOX = "{owner}'s strongbox held {coin}."

DYN_FIND_LETTER = "A letter was found among {owner}'s things: {gist}."

DYN_FIND_WATCH = "{watched} was watched {days}: about {places}, and in company with {with}."

DYN_FIND_WATCH_ALONE = "{watched} was watched {days}: about {places}, and with no one worth the telling."

DYN_FIND_LETTERS = "{n} letters {watched} sent or had were read before they went on."

DYN_FIND_LETTERS_ONE = "One letter {watched} sent or had was read before it went on."

DYN_FIND_LETTERS_NONE = "{watched} sent and had no letters while they were watched."

DYN_WATCH_NOTICED_MEMORY = "These last days I have been watched, and I know by whom: {officer}."

_reg("What the inquiry found", [
    ("find_item", "Search found - a thing among his goods", "DYN_FIND_ITEM", ("item", "owner"),
     "a search of a chamber found a thing tied to the matter (planted or kept: the finder cannot tell)"),
    ("find_box", "Search found - the strongbox's coin", "DYN_FIND_BOX", ("owner", "coin"),
     "a search opened a soul's strongbox; {coin} in words ('forty pence')"),
    ("find_letter", "Search found - a letter among his goods", "DYN_FIND_LETTER", ("owner", "gist"),
     "a search found a letter the lord put on the matter; {gist} is the letter's own gist line"),
    ("find_watch", "Watch found - where he went and with whom", "DYN_FIND_WATCH", ("watched", "days", "places", "with"),
     "the spymaster's watch on a soul: {days} 'these three days', {places} and {with} joined lists"),
    ("find_watch_alone", "Watch found - he kept to himself", "DYN_FIND_WATCH_ALONE", ("watched", "days", "places"),
     "the watch when he met no one worth naming"),
    ("find_letters", "Letters read - how many", "DYN_FIND_LETTERS", ("n", "watched"),
     "the spymaster read a soul's letters for a while; {n} in words; the letters themselves go to the lord"),
    ("find_letters_one", "Letters read - one", "DYN_FIND_LETTERS_ONE", ("watched",),
     "the spymaster read a single letter of a soul's"),
    ("find_letters_none", "Letters read - none", "DYN_FIND_LETTERS_NONE", ("watched",),
     "the spymaster's watch on a soul's letters found none sent or received"),
    ("watch_noticed_memory", "Memory - you were watched", "DYN_WATCH_NOTICED_MEMORY", ("officer",),
     "a memory for a soul who noticed the lord's spymaster watching him"),
    ("find_no_trail", "Inquiry found - nothing bears the matter out", "DYN_FIND_NO_TRAIL", (),
     "an inquiry finds no witness, record or sign of the deed (true or tale alike)"),
    ("find_origin", "Inquiry found - where a tale began", "DYN_FIND_ORIGIN", ("who",),
     "the tellers followed back to the one who began the tale"),
    ("find_origin_lost", "Inquiry found - a tale traced part of the way", "DYN_FIND_ORIGIN_LOST", ("who",),
     "the tellers followed back part of the way; the trace stops at this teller"),
    ("find_present", "Inquiry found - who was there", "DYN_FIND_PRESENT", ("who", "place"),
     "a fact the investigator carries back: a soul on the deed's roster for that hour"),
    ("find_record_short", "Inquiry found - a render entered short", "DYN_FIND_RECORD_SHORT",
     ("entered", "real"), "a fact the investigator carries back from reading the rolls"),
    ("find_record_booked", "Inquiry found - a draw under a heading", "DYN_FIND_RECORD_BOOKED",
     ("entered", "when", "label", "by"), "a fact the investigator carries back from reading the rolls"),
    ("find_keys", "Inquiry found - the keyholders", "DYN_FIND_KEYS", ("who",),
     "a fact the investigator carries back about the chest's keys"),
    ("find_witness", "Inquiry found - a witness who names the doer", "DYN_FIND_WITNESS",
     ("witness", "doer"), "a witness questioned who saw and named the doer"),
    ("find_witness_unknown", "Inquiry found - a witness who saw a stranger", "DYN_FIND_WITNESS_UNKNOWN",
     ("witness", "descriptor"), "a witness questioned who saw a doer they could not name"),
    ("find_silent", "Inquiry found - a witness who would not speak", "DYN_FIND_SILENT", ("witness",),
     "a witness questioned who kept silent (hushed, afraid, or loyal to the doer)"),
    ("find_laundry", "Inquiry found - bloodstained clothes in the wash", "DYN_FIND_LAUNDRY", ("who",),
     "circumstantial finding when unwashed bloodstained laundry or a laundress's wash memory falls near a violent deed"),
    ("find_witchcraft", "Inquiry found - witching goods in a soul's keeping", "DYN_FIND_WITCHCRAFT", ("item", "who"),
     "physical witching items (poppet, slow poison, charm, nightshade, grave moss) found in a chamber, chest or scrip, planted or kept alike"),
    ("find_suspect", "Inquiry found - the investigator's conclusion", "DYN_FIND_SUSPECT",
     ("officer", "suspect"), "the investigator's own conclusion (it may be wrong, honestly or not)"),
    ("find_no_suspect", "Inquiry found - no conclusion", "DYN_FIND_NO_SUSPECT", ("officer",),
     "when the investigator names no one"),
])

# ============================================================================
# YOUR OFFICE AND YOUR PLACE (cases C4): how long an officer has held his seat (from the
# office_granted deed), or that it is not set down; and that a ruling-family member with no
# household office keeps no keys, rolls or stores. The 11-22 council invented "twelve years" of
# service and a mother who "keeps the chest's rolls".
# ============================================================================
DYN_OFFICE_SINCE = "You have held the office of {office} since {when}."

DYN_OFFICE_SINCE_UNKNOWN = "How long you have held your office is not set down: give no count of years."

DYN_FAMILY_NO_OFFICE = (
    "You hold no office in this household: its keys, rolls and stores are in its officers' "
    "keeping, not yours.")

_reg("Your office and your place", [
    ("office_since", "Office - held since", "DYN_OFFICE_SINCE", ("office", "when"),
     "in WHO YOU ARE, for an officer whose appointment is on record"),
    ("office_since_unknown", "Office - since unknown", "DYN_OFFICE_SINCE_UNKNOWN", (),
     "in WHO YOU ARE, for an officer whose appointment is not on record"),
    ("family_no_office", "Family - no household office", "DYN_FAMILY_NO_OFFICE", (),
     "in WHO YOU ARE, for a member of the ruling family who holds no household role"),
])

# ============================================================================
# LETTERS BETWEEN YOU AND <name> (db/post_engine.letter_thread_block)
# ============================================================================
DYN_LETTERS_HEADER = (
    "LETTERS BETWEEN YOU AND {name} (oldest first; the older ones "
    "in brief). They are part of what has passed between you: "
    "remember them as you would a conversation.")

DYN_LETTERS_LEAD_DATED = "- {on}, {who} wrote:"

DYN_LETTERS_LEAD = "- {who} wrote:"

DYN_LETTERS_QUOTED = "{lead} \"{body}\""

DYN_LETTERS_GIST = "{lead} {gist}"

_reg("Letters between you", [
    ("letters_header", "Letters thread - header", "DYN_LETTERS_HEADER", ("name",),
     "only when delivered letters exist between the soul and the correspondent (also rides letter-writing prompts)"),
    ("letters_lead_dated", "Letters thread - a dated letter's lead", "DYN_LETTERS_LEAD_DATED", ("on", "who"),
     "once per letter whose send day is known (who is 'you' or the correspondent's name)"),
    ("letters_lead", "Letters thread - an undated letter's lead", "DYN_LETTERS_LEAD", ("who",),
     "once per letter whose send day is not known"),
    ("letters_quoted", "Letters thread - a letter quoted whole", "DYN_LETTERS_QUOTED", ("lead", "body"),
     "once per recent letter whose body is short enough to quote (the last 3)"),
    ("letters_gist", "Letters thread - an older letter in brief", "DYN_LETTERS_GIST", ("lead", "gist"),
     "once per older or longer letter, quoted by its gist"),
])

# ============================================================================
# THE DEED MENU's list lines (db/deed_menu.menu_prompt_lines): the stations, people, doors,
# places, garments, the tellable secrets, the accusation put to the soul, and the blackmail
# notes. The act-description lines (VAMPIRE_*, CHAPERONE_ACT_LINE, TELL_ACT_LINE, PUT_TO_ACT_LINE,
# BLACKMAIL_ACT_LINE, PLOT_ANSWER_ACT_LINE, arm_wrestle_act_line, BARE_KNEEL_LINE) stay named
# constants in deed_menu.py - not lifted here. Each list's items (labels, ids, states) are data.
# ============================================================================
DYN_MENU_STATIONS = "- Furnishings you can use, each with its id: {stations}."

DYN_MENU_PEOPLE = "Those present, each with the id your deeds use: {people}."

DYN_MENU_DOORS = "The doors of this room, each with its id: {doors}."

DYN_MENU_PLACES = "The places your feet can take you, each with its id: {places}."

DYN_MENU_GARMENTS = "Clothes you could put on, each with its id: {garments}."

DYN_MENU_WORN_NOW = "worn now"

DYN_MENU_TELL_HEADER = "WHAT YOU COULD TELL THEM — things you know that they do not:"

DYN_MENU_TELL_ASKED = "They have asked what you know of {name}."

# CASES C5b: the lord's "Ask what they know of it" chip on an open matter.
DYN_MENU_ASK_MATTER = "They have asked what you know of the matter of {matter}."

# Living Towns WP-P5 T2: the lord's chip "What is being said?" (no subject).
DYN_MENU_TELL_NEWS = "They have asked what is being said hereabouts."

DYN_MENU_TELL_NEWS_NONE = (
    "They have asked what is being said hereabouts. You have heard nothing "
    "of note that they do not already know.")

DYN_MENU_ACCUSED_HEADER = "WHAT YOU ARE ACCUSED OF — the lord puts this to you:"

DYN_MENU_ACCUSED_TRUE = (
    "It is true: you did it. Whether you own it, deny it or turn it aside is yours to choose, "
    "as the person you are.")

DYN_MENU_ACCUSED_FALSE = "It is false: you did no such thing, and you know it."

# CASES C6a: a won Pry / Bribe / Intimidate FOR WHAT THEY KNOW of a matter or a soul. The talk's gate on what
# the soul may tell is lifted for that subject (its holdings on it join WHAT YOU COULD TELL THEM); these lines
# ride the volatile seam for the rest of the talk. A half win keeps back the name.
DYN_INFO_REVEAL = (
    "You have given way: tell them one thing you know of {about}, in your own words and nature.")

DYN_INFO_HALF = (
    "You have half given way: tell them something of what you know of {about}, but keep back who it was.")

DYN_MENU_BLACKMAIL_TARGET = (
    "{from_name} knows {deed_line}, and demands {demand_line} for their silence.{repeat_words}{cannot_words} Whether "
    "you yield or defy them is yours to decide, as the person you are. "
    "Paying buys silence for now rather than permanent erasure; refusing risks them pressing or exposing it.")

# WP-TRUTH (user 11-29): pressed with a tale she knows is false - her own truth, never the lord's.
DYN_MENU_BLACKMAIL_TARGET_FALSE = (
    "{from_name} threatens to spread it about that {deed_line}, and demands {demand_line} for their "
    "silence. It is false: you did no such thing, and you know it - but others may believe "
    "it.{repeat_words}{cannot_words} Whether you yield or defy them is yours to decide, as the person you are. "
    "Paying buys silence for now rather than permanent erasure; refusing risks them pressing or spreading the tale.")

DYN_MENU_BLACKMAIL_REPEAT_NTH = (
    "They have asked a price of you before; this is the {nth} time.")

DYN_MENU_BLACKMAIL_REPEAT_AGAIN = (
    "They have asked a price of you before, and they ask it again.")

DYN_MENU_BLACKMAIL_CANNOT = (
    "You could not meet it if you would: {why}. "
    "Refusing is the only road open to you.")

DYN_MENU_BLACKMAIL_HOLDER = (
    "You have put a demand to {target_name} in this talk: {demand_line}, for your silence on {deed_line}. "
    "{pronoun} gave no answer yet. Hold to it as your nature would - press, wait, or warn - until an answer "
    "comes; pressing aloud with third parties present records a formal extorted crime.")

_reg("The deed menu's lists", [
    ("menu_stations", "Deed menu - furnishings you can use", "DYN_MENU_STATIONS", ("stations",),
     "only when the room has furnishings the soul can use (the cached side of section 0)"),
    ("menu_people", "Deed menu - those present", "DYN_MENU_PEOPLE", ("people",),
     "only when other souls are present to act upon"),
    ("menu_doors", "Deed menu - the doors of this room", "DYN_MENU_DOORS", ("doors",),
     "only when the room has doors"),
    ("menu_places", "Deed menu - the places your feet can take you", "DYN_MENU_PLACES", ("places",),
     "only when the soul has places to walk to"),
    ("menu_garments", "Deed menu - clothes you could put on", "DYN_MENU_GARMENTS", ("garments",),
     "only when some reachable garment is not worn"),
    ("menu_worn_now", "Deed menu - a garment is worn now", "DYN_MENU_WORN_NOW", (),
     "inside a garment's bracket, when it is already worn"),
    ("menu_tell_header", "Tellable secrets - header", "DYN_MENU_TELL_HEADER", (),
     "only when the soul knows secrets the listeners lack"),
    ("menu_tell_asked", "Tellable secrets - they asked about someone", "DYN_MENU_TELL_ASKED", ("name",),
     "only when the listener has asked what the soul knows of a person"),
    ("menu_ask_matter", "Tellable - they asked about a matter", "DYN_MENU_ASK_MATTER", ("matter",),
     "only when the lord has asked what the soul knows of an open matter (cases C5b)"),
    ("menu_tell_news", "Tellable - they asked what is being said", "DYN_MENU_TELL_NEWS", (),
     "only when the lord has asked for the talk of the place and the soul knows something to tell"),
    ("menu_tell_news_none", "Tellable - they asked what is being said, nothing to tell",
     "DYN_MENU_TELL_NEWS_NONE", (),
     "only when the lord has asked for the talk of the place and the soul knows nothing he lacks"),
    ("menu_accused_header", "Accused - header", "DYN_MENU_ACCUSED_HEADER", (),
     "only when the lord has put an accusation to this soul"),
    ("menu_accused_true", "Accused - it is true", "DYN_MENU_ACCUSED_TRUE", (),
     "only after the accusation, when the soul did the deed"),
    ("menu_accused_false", "Accused - it is false", "DYN_MENU_ACCUSED_FALSE", (),
     "only after the accusation, when the soul did not do it"),
    ("info_reveal", "Attempts - you give way and tell", "DYN_INFO_REVEAL", ("about",),
     "after a won pry / bribe / threat for what the soul knows of a matter or a soul (cases C6a)"),
    ("info_half", "Attempts - you half give way", "DYN_INFO_HALF", ("about",),
     "after a partly won pry / bribe / threat for what the soul knows: the clue without the name"),
    ("menu_blackmail_target", "Blackmail - a demand is put to you", "DYN_MENU_BLACKMAIL_TARGET",
     ("from_name", "deed_line", "demand_line", "repeat_words", "cannot_words"),
     "only while a blackmail demand is open on this soul"),
    ("menu_blackmail_target_false", "Blackmail - a false tale is held over you", "DYN_MENU_BLACKMAIL_TARGET_FALSE",
     ("from_name", "deed_line", "demand_line", "repeat_words", "cannot_words"),
     "instead of the demand note, while the demand rests on a tale this soul knows is false"),
    ("menu_blackmail_repeat_nth", "Blackmail - asked before, the Nth time", "DYN_MENU_BLACKMAIL_REPEAT_NTH",
     ("nth",),
     "inside the demand note, when the blackmailer has asked a price before (2nd to 10th time)"),
    ("menu_blackmail_repeat_again", "Blackmail - asked before, again", "DYN_MENU_BLACKMAIL_REPEAT_AGAIN", (),
     "inside the demand note, past the tenth ask"),
    ("menu_blackmail_cannot", "Blackmail - you could not pay it", "DYN_MENU_BLACKMAIL_CANNOT", ("why",),
     "inside the demand note, when the soul cannot meet the price"),
    ("menu_blackmail_holder", "Blackmail - you have put a demand", "DYN_MENU_BLACKMAIL_HOLDER",
     ("target_name", "pronoun", "demand_line", "deed_line"),
     "only for the soul pressing a demand on someone in this talk, until they answer"),
])

# ============================================================================
# THE JEALOUSY LINE (db/jealousy_heat.prompt_line) - volatile, in the soul's turn lines.
# The one-word band words (BAND_WORDS) stay a dict in jealousy_heat.py - data.
# ============================================================================
DYN_JEALOUS_LINE = "You are {band_word} with jealousy over {beloved}{rival}."

DYN_JEALOUS_RIVAL_KNOWN = ", because of {rival}"

DYN_JEALOUS_RIVAL_UNKNOWN = "- you know their eyes turn elsewhere, though not yet to whom"

_reg("The jealousy line", [
    ("jealous_line", "Jealousy - how jealous of whom", "DYN_JEALOUS_LINE", ("band_word", "beloved", "rival"),
     "only while the soul burns with jealousy at or above the confrontation heat (one line per beloved, at most 2); blank it to silence the line"),
    ("jealous_rival_known", "Jealousy - because of a rival", "DYN_JEALOUS_RIVAL_KNOWN", ("rival",),
     "inside the jealousy line, when the soul knows the rival's name"),
    ("jealous_rival_unknown", "Jealousy - the rival unnamed", "DYN_JEALOUS_RIVAL_UNKNOWN", (),
     "inside the jealousy line, when the soul knows no rival's name (code adds the space before it)"),
])

# ============================================================================
# CONSCIENCE & STAKES (db/conscience_prompt.py) - compact volatile tail reminder
# placed right before DYN_CLOSING when a risky offer, plot, demand, testimony,
# accusation, finish choice or unlawful order is put to this soul. Never forbids;
# lays out concrete facts in 2-3 tight sentences and asks whether they truly
# mean to go through with it. PROMPT TEXT - Prompt Editor v2 owns wording.
# ============================================================================
DYN_CONSCIENCE_FRAME = "BEFORE YOU ANSWER ({what}): {body} {closing}"

DYN_CONSCIENCE_CLOSING = (
    "Weighing all of this as yourself, consider whether you truly mean to go "
    "through with it or hold back.")

DYN_CONSCIENCE_FAITH_SIN = "{faith} counts {sins}"

DYN_CONSCIENCE_FAITH_EXEMPT = (
    "your own faith ({faith}) holds no sin in {what}")

DYN_CONSCIENCE_LEGAL_COURT = (
    "Under local law here, {crime} answers to {court}{consequences}{witnesses}.")

DYN_CONSCIENCE_LEGAL_EXEMPT = (
    "Local courts here will not try {wrong}, though word still carries{witnesses}.")

DYN_CONSCIENCE_WITNESSES = "Within earshot and sight right now: {names}."

DYN_CONSCIENCE_PUBLIC_ROOM = "Others can see and hear in this public place."

_reg("Conscience and stakes", [
    ("conscience_frame", "Conscience - outer frame", "DYN_CONSCIENCE_FRAME",
     ("what", "body", "closing"),
     "at the tail before DYN_CLOSING when a risky offer, plot, demand, testimony, accusation or order is put to this soul"),
    ("conscience_closing", "Conscience - closing question", "DYN_CONSCIENCE_CLOSING", (),
     "fills {closing} inside DYN_CONSCIENCE_FRAME; invites the soul to weigh the stakes without forbidding"),
    ("conscience_faith_sin", "Conscience - sin under personal faith", "DYN_CONSCIENCE_FAITH_SIN",
     ("faith", "sins"),
     "clause inside {body} when the action violates the soul's own open or secret faith or clerical vows"),
    ("conscience_faith_exempt", "Conscience - permitted by own faith", "DYN_CONSCIENCE_FAITH_EXEMPT",
     ("faith", "what"),
     "clause inside {body} when own faith counts the act no sin (e.g. Sisters of the Moon) while local law still tries it"),
    ("conscience_legal_court", "Conscience - local court and consequences", "DYN_CONSCIENCE_LEGAL_COURT",
     ("crime", "court", "consequences", "witnesses"),
     "sentence inside {body} when local county law makes the action answerable before a church, shire or hall court"),
    ("conscience_legal_exempt", "Conscience - not tried locally", "DYN_CONSCIENCE_LEGAL_EXEMPT",
     ("wrong", "witnesses"),
     "sentence inside {body} when a personal faith sin or taboo is not prosecuted by local courts in this county"),
    ("conscience_witnesses", "Conscience - witnesses in earshot", "DYN_CONSCIENCE_WITNESSES",
     ("names",),
     "fallback visibility sentence when onlookers are present on a non-crime taboo"),
    ("conscience_public_room", "Conscience - public room visibility", "DYN_CONSCIENCE_PUBLIC_ROOM", (),
     "fallback visibility sentence when a non-crime taboo happens in a public place without named witnesses"),
])

DYN_WEDDING_OBJECTION = "- Before the altar, the wedding of {groom} and {bride} is being called. If you hold true cause against the match, emit 'object_wedding' with 'reason' ('prior_bond', 'kinship', 'enmity', or 'unwilling') alongside your speech."
DYN_HOMAGE_OATH = "- Your liege {liege} calls for your oath of fealty before the hall. Emit 'swear_homage' to pledge your faith, or 'refuse_homage' to withhold it, alongside your speech."
_reg("Wave 2 rites", [
    ("wedding_objection", "Wedding rite - altar objection cue", "DYN_WEDDING_OBJECTION", ("groom", "bride"), "only during a live wedding ceremony when the speaking guest may raise an altar objection"),
    ("homage_oath", "Liege hall - homage oath cue", "DYN_HOMAGE_OATH", ("liege",), "only during a homage oath scene when the speaker is called to swear or refuse fealty"),
])

DYN_GATHERING_ACTIVE = (
    "- Active gathering: {title} ({kind_label}, phase: {phase}). "
    "Speak in keeping with the grounds and company present; {acts_hint}."
)
DYN_GATHERING_PLOT_CLUE = (
    "- Danger noticed on the grounds: {detail} threatens {target}. "
    "If you mean to alert them, emit 'warn_accident' naming that target alongside your words."
)
_reg("Wave 3 gatherings", [
    ("gathering_active", "Gathering - active tournament or hunt cue", "DYN_GATHERING_ACTIVE",
     ("title", "kind_label", "phase", "acts_hint"),
     "only during an active tournament or hunt when gathering parley context is live"),
    ("gathering_plot_clue", "Gathering - noticed foul-play clue", "DYN_GATHERING_PLOT_CLUE",
     ("detail", "target"),
     "only when the speaker notices a lethal foul-play clue during a hunt or tournament"),
])

DYN_RECENT_BREAK = (
    "You shattered under strain within the last two days and your composure "
    "is still visibly thin, leaving you guarded, brittle, or quick to falter."
)
DYN_PENANCE_FAST = "You are bound by a penance fast ({rem} {unit} left) and must abstain from rich fare, drink, and feasting."
DYN_PILGRIM_BADGE = "You notice the pilgrim badge worn by {name} and hold them in quiet pious regard for keeping a holy road."
_reg("Living world cues", [
    ("recent_break", "Breaking point - recently shattered cue", "DYN_RECENT_BREAK", (), "volatile parley cue while a soul is within 2 days of last_break_day (affect.recently_broken)"),
    ("penance_fast", "Confession - active penance fast cue", "DYN_PENANCE_FAST", ("rem", "unit"), "volatile parley cue while a soul keeps an active penance fast (confession.fasting_prompt_cue)"),
    ("pilgrim_badge", "Pilgrimage - pilgrim badge regard cue", "DYN_PILGRIM_BADGE", ("name",), "volatile parley cue for clergy or Zealous NPCs facing a pilgrim-badge wearer (pilgrimage_vows.pilgrim_badge_cue)"),
])

# --- END OF TEMPLATES (append new sections above this line) ---
