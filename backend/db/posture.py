"""
Posture — what a body is DOING in a room, as words the dialogue model can
be told. The client seats, warms and beds wisps from the same two tables
(game/src/sim/SpotManager.ts); this module is the server's copy, so the
prompt can state as FACT the posture the screen shows: "seated on the bench
at the long table, midway through a meal" instead of leaving the model to
invent a body it cannot see.

MIRROR: keep ACTIVITY_STANCES and FURNITURE_KINDS in sync with
game/src/sim/SpotManager.ts (stationKindForActivity / STATION_KINDS).
Extending is data-only: a new stance or furniture kind is a row here, a row
there, and a phrase below — nothing else moves.

Stances: seat, warm, rest, stand, gaze, work (same vocabulary as the
client's StationKind).
"""
import math
import re

# What someone's ACTIVITY suggests their body is doing. Ordered — first
# match wins, mirroring stationKindForActivity.
ACTIVITY_STANCES = [
    # A servant on her HALF-DAY (db/outings.py: "On her half-day, with her kin in <town>") is at her
    # ease - at her kin's hearth or the keep's off-duty places - and sits, not stands stiffly.
    # FIRST on purpose: the label carries a TOWN's name, which must not match a row below.
    (re.compile(r"half-day", re.I), "seat"),
    (re.compile(r"asleep|abed|lying|resting", re.I), "rest"),
    (re.compile(r"hearth|warm", re.I), "warm"),
    (re.compile(r"prayer|worship|offices|at the holy office"
                r"|wedding rite|baptism|naming rite|funeral rite"
                r"|standing at the rites|at the ceremony|oaths", re.I), "seat"),
    # "supper" bare, not "at supper": the servers' second sitting ("At the
    # servers' supper") must seat them too. "evening cup": a thin tavern
    # patron's activity is the bare "An evening cup" (masked_presence, Living
    # Inn C2: "posture reads it as a seat") — "cup at" alone never matched it,
    # so every patron stood about the taproom walls.
    (re.compile(r"dining|at table|supper|breaking their fast|cup at|evening cup",
                re.I), "seat"),
    # A council SITS. It is the one duty in the castle that is defined by being
    # round a board, and it had been falling through to "standing" with the
    # labour row below — ten officers on their feet round a table nobody used.
    (re.compile(r"council|at the board|in session", re.I), "seat"),
    # The family's afternoon (schedule_model.FAMILY_AFTERNOON) and the off
    # hours in the day rooms are "At leisure", which matched nothing and stood
    # the whole household about the great hall all afternoon — and courtesy
    # raises only the SEATED, so nobody rose when the lord came in (bug inbox
    # 10-21). A soul at leisure in a hall sits.
    (re.compile(r"leisure", re.I), "seat"),
    (re.compile(r"spit|scrubbing|pots|wash|tidying|inspect|drill|mash|ovens"
                r"|loaves|butts|stalls|hounds|hawks|wardrobe|arms|lessons"
                r"|serving", re.I), "work"),
    # Letters and ledgers are WORK, and work has a phrase that says so — "at
    # the writing desk, hands busy with the task". They sat in the standing row
    # below, so a chancellor at his correspondence read as a man loitering
    # beside a desk. (Holding COURT stays standing: that is a lord on his feet
    # before petitioners, not a clerk at a board.)
    (re.compile(r"ledgers|letters|accounts|correspondence", re.I), "work"),
    (re.compile(r"on watch|keeping the gate", re.I), "stand"),
    (re.compile(r"labour|court|toilette", re.I), "stand"),
]

# What each piece of furniture offers a body. Ordered — first match wins,
# mirroring STATION_KINDS (labour stations before the generic tables, so a
# "Counting Table" is work, not a place to stand idle).
FURNITURE_KINDS = [
    # (?<!work)bench: a WORKbench is a labour surface, not a pew.
    # A DAIS IS NOT A SEAT (bug inbox 10-31, "sitting on my throne... through
    # the throne"). It is the raised floor the throne stands on: castle_plan
    # and poi_generator never lay a dais without its throne, and drop the
    # dais (never the throne) when a hall's end will not take both. As a seat
    # it had no seat surface (a 0.22 m platform), so its sitter was drawn at
    # chair height on its centre — inside the throne. MIRROR: SpotManager.
    # TRADE BENCHES ARE NOT PEWS either (POI interiors P1): a Skinning Bench and a Fletching Bench are labour surfaces
    # (the work row below), not three-person dining seats. MIRROR: SpotManager.STATION_KINDS, character for character.
    (re.compile(r"chair|(?<!work)(?<!skinning )(?<!fletching )bench|pew|throne|stool", re.I), "seat"),
    (re.compile(r"hearth|brazier|oven|furnace|forge|campfire|fire ?pit",
                re.I), "warm"),
    (re.compile(r"bed|\bcot\b|pallet|sleeping mat", re.I), "rest"),
    (re.compile(r"cook's table|butcher block|wash tub|dough table"
                r"|counting table|training post|watch post|broom"
                # A writing desk is a labour surface like any other. It sat in
                # the generic table row below and so offered only "stand",
                # which is why nobody in the game could be seen WORKING at one
                # — the `work` phrase existed and was unreachable. A bare
                # "Desk" keeps the old generic behaviour.
                # ...and a writing TABLE is the same board by another name.
                # It fell to the generic row, so the one in the player's
                # solar read as a plain table and the client seated him on
                # the floor beside it.
                r"|writing desk|writing table|escritoire|lectern"
                # the landmarks' trades (POI interiors P1): a hunter's skinning and fletching surfaces, the dairy's
                # press and churn, the fisher's salting tub and mending frame, the mine's grindstone, the keeper's
                # log desk are all WORK. MIRROR: SpotManager.STATION_KINDS.
                r"|skinning|fletching|cheese press|butter churn|salting tub|grindstone|mending frame|log desk"
                # Phase C working stations: well head, smithy anvil/quench tub, cauldron, laundry basket.
                r"|well head|wellhead|anvil|quench tub|cauldron|cook ?pot|laundry basket",
                re.I), "work"),
    # A CANDLE STAND IS A THING YOU LIGHT. Before this row it matched no
    # pattern at all, so `furniture_kind("Candle Stand")` returned None and
    # act_engine.affordances_for defaulted it to kind "stand" with the single
    # verb ["stand"] — a candle stand was, in the fiction the menu offered, a
    # thing you stood next to. Above the generic "stand" row, or "candle
    # stand" would be eaten by it.
    # Room lighting (2026-09-25): "Candelabrum" does NOT contain "candle",
    # and the Rushlight Holder is new — both are lights (light_state knows
    # them by the same stems).
    (re.compile(r"candelabr|rushlight|candle|taper|sconce|torch|lantern"
                r"|lamp|cresset", re.I), "light"),
    (re.compile(r"table|counter|bar\b|desk|workbench|altar|market stall",
                re.I), "stand"),
    (re.compile(r"window", re.I), "gaze"),
]

# How many bodies a furnishing holds, and what the places are CALLED.
#
# MIRROR, and this one is load-bearing in a way the tables above are not: the
# client already fans a bench into `<id>:a|:b|:c` (SpotManager.addFromAssets)
# and the server already strips that suffix back off (act_engine). Until now
# nothing owned the NUMBER, so the three seats existed on screen and not in
# the ledger — two souls could be booked onto one chair and the room payload
# would cheerfully show both.
#
# Ships at exact client parity: bench and pews seat three, EVERY bed takes
# two (they squeeze in — a pallet as readily as a lord's bed; most of the
# time it is because they want to snuggle anyway), everything else seats
# one. The bed row is FIRST so no bed name can fall through to a later
# generic row. sleep_assign.BED_CAPACITY is deliberately untouched: it
# governs household sleep ASSIGNMENT (who is billeted where for the night),
# a different question from two bodies squeezing in for a while.
# MIRROR: the bed pattern is FURNITURE_KINDS' own `rest` row, and the client
# fans the same names in SpotManager.addFromAssets.
FURNITURE_SLOTS = [
    (re.compile(r"bed|\bcot\b|pallet|sleeping mat", re.I), ("a", "b")),
    # (a trade bench seats nobody: it is a work surface, see FURNITURE_KINDS' seat row)
    (re.compile(r"(?<!skinning )(?<!fletching )bench|pews?", re.I), ("a", "b", "c")),
]
DEFAULT_SLOTS = (None,)


def slots_for(name):
    """The named places on this furnishing. `(None,)` for a single seat."""
    for pat, slots in FURNITURE_SLOTS:
        if name and pat.search(name):
            return slots
    return DEFAULT_SLOTS


def capacity(name):
    return len(slots_for(name))


# Within a stance, the humbler furniture makes the truer phrase: a steward
# dines "on the bench", never "on the throne" just because the throne is
# listed first in the room. Ordered — earlier rows are preferred; matches no
# row lists rank after all rows (the last row is the last resort).
#
# ONE WORD PER ROW. Two different pieces must never tie on a row: a tie falls
# to pose_book.resolve_room's name sort, and an alphabet is not a precedence
# ("Dais" sorted ahead of "Throne" and seated the lord's sister inside the
# throne — bug inbox 10-31).
FURNITURE_PREFERENCE = {
    "seat": [re.compile(r"bench", re.I),
             re.compile(r"(?<!stage )stool", re.I),
             re.compile(r"chair", re.I),
             re.compile(r"\bpews?\b", re.I),
             # An inn's musicians' corner: a patron takes a Stage Stool only
             # when every bench and stool is full — the stools are the
             # performer's (venue_life._seat_on_stool).
             re.compile(r"stage stool", re.I),
             re.compile(r"throne", re.I)],
    # bf1107 D-SERV-3 (user 11-06: the page slept in the lord's bed): the HUMBLE order for lying
    # down - the pallet, then the cot, the bunk, the bed last. A servant takes the straw before the
    # master's bed; pose_book.resolve_room reads this for everyone below STATION_RANK 4.
    "rest": [re.compile(r"pallet|sleeping mat|bedroll", re.I),
             re.compile(r"\bcot\b", re.I),
             re.compile(r"bunk", re.I),
             re.compile(r"trundle", re.I),
             re.compile(r"bed", re.I)],
}

# The PROUD end of the same vocabulary, finer-grained: rank decides the
# throne over the chair over the bench (M9). Only souls at STATION_RANK >= 4
# read this table; everyone else keeps to FURNITURE_PREFERENCE's humble order.
# One word per row, as above: the throne outranks the rest by its ROW, never
# by how its name sorts.
# The lord's own seat, and nobody else's: a throne is one chair with one
# owner (pose_book._throne_barred).
THRONE_RE = re.compile(r"throne", re.I)

FURNITURE_PRECEDENCE = {
    "seat": [re.compile(r"throne", re.I),
             re.compile(r"high seat", re.I),
             re.compile(r"chair", re.I),
             re.compile(r"\bpews?\b", re.I),
             re.compile(r"bench", re.I),
             re.compile(r"stool", re.I)],
    # bf1107 D-SERV-3: the PROUD order for lying down - a noble takes the great bed before a cot or
    # the straw (rank >= 4, like the seat rows). Before this there was no 'rest' row at all, so
    # every bed tied and the alphabet ('Bed' < 'Straw Pallet') seated the page in the lord's bed.
    "rest": [re.compile(r"canopy|four.poster|great bed", re.I),
             re.compile(r"(?<!bunk )(?<!trundle )\bbed\b", re.I),
             re.compile(r"trundle", re.I),
             re.compile(r"\bcot\b", re.I),
             re.compile(r"bunk", re.I),
             re.compile(r"pallet|sleeping mat|bedroll", re.I)],
}

# A parley move_to verb, as a stance (superset of stationKindForMove — the
# verbs that leave you on your feet are stances here too).
MOVE_STANCES = {"seat": "seat", "hearth": "warm", "window": "gaze",
                "approach": "stand", "door": "stand"}

# A seated diner sits AT one of these; meals and cups colour the phrase.
TABLE_RE = re.compile(r"table|board|counter", re.I)
MEAL_RE = re.compile(r"dining|supper|at table|breaking their fast", re.I)
DRINK_RE = re.compile(r"cup at|evening cup", re.I)

# The words for each stance: (with a matched furniture, without). {f} is the
# furniture, lowercased. Neutral participles — they read the same after
# "You are ..." and "Godwin is ...".
STANCE_PHRASES = {
    "seat": ("seated on the {f}", "seated"),
    "warm": ("standing close by the {f}, warming at the fire",
             "warming at the fire"),
    "rest": ("lying on the {f}, resting", "lying down, resting"),
    "work": ("at the {f}, hands busy with the task",
             "busy about the work, hands full"),
    "gaze": ("standing at the {f}, looking out", "standing, looking out"),
    "stand": ("standing at the {f}", "standing"),
    # An act verb, not a station kind: nothing in a room is FOR kneeling,
    # so no FURNITURE_KINDS row — only the phrase (The Stage M1).
    "kneel": ("kneeling at the {f}", "kneeling"),
}

# A posture taken on the bare ground or floor (pose_book.hold_floor with a
# `ground` noun — db/deed_menu's ground station). {g} is "ground" | "floor".
# PROMPT TEXT — orchestrator owns wording (these three are the orchestrator's,
# verbatim).
GROUND_PHRASES = {
    "seat": "seated on the {g}",
    "kneel": "kneeling on the {g}",
    "rest": "lying on the {g}",
}


# A kneel's manner (pose_book.KNEEL_MANNERS, user 11-24: Kneel / Pray / Homage
# are three bodies). PROMPT TEXT - orchestrator's wording. Replaces the leading
# "kneeling" of whichever kneel phrase was chosen ("kneeling at the altar",
# "kneeling on the floor", "kneeling"); a plain kneel keeps its phrase.
KNEEL_MANNER_WORDS = {
    "pray": "kneeling in prayer, hands joined",
    "homage": "down on one knee in homage, hand on heart",
}


def with_kneel_manner(state, manner):
    """`state` (a physical_state / state_for_* dict) with its phrase telling a
    kneel's manner; unchanged for any other stance or no manner."""
    words = KNEEL_MANNER_WORDS.get(manner or "")
    if not words or not isinstance(state, dict) or state.get("stance") != "kneel":
        return state
    phrase = str(state.get("phrase") or "")
    if not phrase.startswith("kneeling"):
        return state
    return {**state, "phrase": words + phrase[len("kneeling"):]}


def ground_phrase(stance, ground):
    """The phrase for a body holding `stance` on the bare `ground` ("ground"
    | "floor"), or None when there is none (standing keeps its own)."""
    tpl = GROUND_PHRASES.get(stance)
    if not tpl or ground not in ("ground", "floor"):
        return None
    return tpl.format(g=ground)


def _stance_phrase(stance, furniture_name):
    """The phrase for `stance` with `furniture_name`, or the bare stance.
    When `furniture_name` is a generic chair, uses the indefinite article
    ("seated on a chair") instead of "seated on the chair".
    """
    with_f, without = STANCE_PHRASES.get(stance, STANCE_PHRASES["stand"])
    if not furniture_name:
        return without
    fn = furniture_name.strip().lower()
    if stance == "seat" and fn == "chair":
        with_f = "seated on a {f}"
    return with_f.format(f=fn)


# The stance each act-lane verb means (The Stage M1). Deliberate acts, so
# a chosen verb beats the furniture's own kind: sitting on a bed's edge is
# "seated on the canopy bed", not lying.
ACT_STANCES = {"sit": "seat", "lie": "rest", "kneel": "kneel",
               "warm": "warm", "gaze": "gaze", "work": "work",
               "stand": "stand"}

# MIRROR: keep in sync with game/src/core/courtesy.ts (RANK). The client
# decides who RISES with this ladder; the server decides which knee is worth
# a memory (eyeshot's whitelist). Fail closed: an unknown station ranks 0
# and never qualifies — a disguised lord earns no deference and no record.
STATION_RANK = {
    "servant": 1, "commoner": 2, "merchant": 2, "clergy": 3,
    "officer": 3, "martial": 3, "noble": 4, "ruler": 5,
}


def state_for_act(verb, furniture_name=None):
    """The body dict for a soul who ACTED a posture (the act lane), by verb
    rather than by station kind — same shape as physical_state, no meal
    claim (an act says where the body is, not what fills its hands)."""
    stance = ACT_STANCES.get(verb, "stand")
    phrase = _stance_phrase(stance, furniture_name)
    return {"stance": stance, "furniture": furniture_name, "at_table": None,
            "meal": False, "drink": False, "phrase": phrase}


def stance_for_activity(activity):
    """The stance an activity string implies, or None (free floor — the
    client leaves such souls standing about the room)."""
    if not activity:
        return None
    for pat, kind in ACTIVITY_STANCES:
        if pat.search(activity):
            return kind
    return None


_LAUNDRY_ROOM_RE = re.compile(r"laundry|bathhouse|\bbath\b|well|courtyard|kitchen|scullery", re.I)
_BASKET_RE = re.compile(r"\bbasket\b", re.I)


def furniture_kind(name, room_name=None):
    """The stance a piece of furniture offers, or None."""
    if not name:
        return None
    if room_name and _BASKET_RE.search(name) and _LAUNDRY_ROOM_RE.search(room_name):
        return "work"
    for pat, kind in FURNITURE_KINDS:
        if pat.search(name):
            return kind
    return None


def furniture_for(stance, objects):
    """The room object that best serves the stance, or None. Preference
    rows (FURNITURE_PREFERENCE) break ties; room order breaks the rest."""
    # (the 'rest' row is pose_book's alone: a prompt's phrase for a sleeper keeps room order)
    prefs = FURNITURE_PREFERENCE.get(stance) if stance != "rest" else None
    best, best_rank = None, None
    for name in objects or []:
        if furniture_kind(name) != stance:
            continue
        if not prefs:
            return name
        rank = next((i for i, p in enumerate(prefs) if p.search(name)),
                    len(prefs))
        if best_rank is None or rank < best_rank:
            best, best_rank = name, rank
            if rank == 0:
                break
    return best


def is_meal(activity):
    return bool(activity and MEAL_RE.search(activity))

def has_hearth(objects):
    return any(furniture_kind(o) == "warm" for o in (objects or ()))

def _meal_suffix(meal, drink, *, compact_meal=False, dish=None):
    if meal:
        return ", dining" if compact_meal else (f", midway through a meal ({dish})" if dish else ", midway through a meal")
    return (", with a cup" if compact_meal else ", a cup at hand") if drink else ""

def compact_meal_phrase(phrase):
    return re.sub(r",\s*midway through a meal(?:\s*(?:—[^;.]*|\([^)]*\)))?", ", dining", str(phrase)) if phrase else phrase

def seat_xy(truth, assets_by_id=None, book_rec=None):
    aid = (truth or {}).get("asset_id")
    if aid and assets_by_id and aid in assets_by_id:
        a = assets_by_id[aid]
        if a.get("x") is not None and a.get("z") is not None:
            return (float(a["x"]) + {"a": -0.7, "b": 0.0, "c": 0.7}.get((truth or {}).get("slot"), 0.0), float(a["z"]))
    if isinstance(book_rec, dict) and book_rec.get("x") is not None and book_rec.get("z") is not None:
        return (float(book_rec["x"]), float(book_rec["z"]))
    return None

def proximity_cue(pos_a, pos_b, *, same_asset=False, same_table=False, placed_close=False):
    if same_asset or placed_close: return "beside you"
    dist = math.hypot(pos_a[0] - pos_b[0], pos_a[1] - pos_b[1]) if (pos_a and pos_b) else None
    if dist is not None and dist <= 2.4: return "beside you"
    if same_table and (dist is None or dist <= 7.0): return "across the board"
    return "across the room" if (dist is not None and dist >= 4.5) else ""


def physical_state(activity, objects, move_override=None, *,
                   allow_meal=True, compact_meal=False, dish=None):
    """Everything the prompt needs about one body, from what the server
    already knows: the activity string and the room's furniture. A
    move_override (a parley move_to verb the soul chose mid-scene) beats
    the schedule — they left the board, so no meal claim follows them.

    -> {"stance", "furniture", "at_table", "meal", "drink", "phrase"}
    """
    stance = MOVE_STANCES.get(move_override) if move_override else None
    if stance is None:
        stance = stance_for_activity(activity) or "stand"
    furniture = furniture_for(stance, objects)
    # NOTHING TO SIT ON / NO HEARTH TO WARM AT: degrade seat or warm with no
    # matching furnishing in the room to standing (no "warming at the fire" in Nave).
    if stance in ("seat", "warm") and not furniture:
        stance = "stand"
        furniture = furniture_for(stance, objects)
    at_table = None
    if stance == "seat":
        for name in objects or []:
            if TABLE_RE.search(name):
                at_table = name
                break
    meal = bool(allow_meal) and stance == "seat" and is_meal(activity)
    drink = bool(allow_meal) and stance == "seat" and bool(activity and DRINK_RE.search(activity))

    phrase = _stance_phrase(stance, furniture)
    if stance == "seat" and at_table:
        phrase += f" at the {at_table.lower()}"
    phrase += _meal_suffix(meal, drink, compact_meal=compact_meal, dish=dish)
    return {"stance": stance, "furniture": furniture, "at_table": at_table,
            "meal": meal, "drink": drink, "phrase": phrase}


def state_for_pose(pose, activity=None, *,
                   allow_meal=True, compact_meal=False, dish=None, objects=None):
    """The body dict from a RESOLVED binding (db/pose_book.resolve_room)."""
    stance = (ACT_STANCES.get((pose or {}).get("verb"))
              or (pose or {}).get("kind") or "stand")
    furniture = (pose or {}).get("furniture_name")
    at_table = (pose or {}).get("at_table")
    # Hearthless room guard: never claim "warming at the fire" without a fire source.
    if stance == "warm" and not furniture and (objects is None or not has_hearth(objects)):
        stance = "stand"
    phrase = _stance_phrase(stance, furniture)
    on_ground = False
    if not furniture:
        _gp = ground_phrase(stance, (pose or {}).get("ground"))
        if _gp:
            phrase = _gp
            at_table = None
            on_ground = True
    if stance == "seat" and at_table:
        phrase += f" at the {at_table.lower()}"
    # No laid board on bare ground or outside a dining room.
    meal = bool(allow_meal) and stance == "seat" and not on_ground and is_meal(activity)
    drink = bool(allow_meal) and stance == "seat" and not on_ground and bool(
        activity and DRINK_RE.search(activity))
    phrase += _meal_suffix(meal, drink, compact_meal=compact_meal, dish=dish)
    return {"stance": stance, "furniture": furniture, "at_table": at_table,
            "meal": meal, "drink": drink, "phrase": phrase}


def state_for_station(station_name):
    """The same dict, for a body whose claimed STATION we know by name (the
    player's persisted pose) instead of by schedule. No meal claim — a
    station says where the body is, not what fills its hands."""
    stance = furniture_kind(station_name) or "stand"
    phrase = _stance_phrase(stance, station_name)
    return {"stance": stance, "furniture": station_name, "at_table": None,
            "meal": False, "drink": False, "phrase": phrase}
