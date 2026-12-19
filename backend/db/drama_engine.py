"""
The drama engine core (P7, phase D1).

The world's baseline metabolism: deterministic beats seeded per (fort, day)
over the real household roster, witnessed through the same schedule oracle
that moves people, spreading as rumors by an analytic curve with pinned
exceptions. Nobody is simulated while unobserved — seeding and knowledge are
pure functions of (fort, roster, clock), instantiated lazily, and N days of
catch-up produce the same DB as N daily ticks (drama_probe.py asserts it).

Hard rules kept here:
  * No shared random.Random streams — every decision is an independent keyed
    hash (crc32), so processing order can never change outcomes.
  * Check-before-create on every node/edge — deterministic PKs make crashed
    or repeated runs converge instead of duplicating.
  * No consequence may read the wall clock — all derived times come from
    closed-form spread crossings (t_star) or the beat's own minutes.
  * Per-entity queries only (Kuzu drops rows on chained multi-pattern MATCH
    with type predicates).
"""
import json
import math
import os
import threading
import zlib
from datetime import date as _date_cls, timedelta

from db import pass_memo

# ---------------------------------------------------------------------------
# Knobs (all data; D7 tunes)
# ---------------------------------------------------------------------------

# Expected seeded events per day by castle tier (mundane-weighted below).
EVENTS_PER_DAY_BY_TIER = {1: 0.7, 2: 1.0, 3: 1.5, 4: 2.0, 5: 3.0}
ACTIVE_BEAT_CAP = 40          # per fort; lowest-juice pruned first at seed
PAIR_COOLDOWN_DAYS = 3        # same template + same cast
STALE_AFTER_DAYS = 14         # math stops; journal keeps the record
SCANDAL_SPREAD = 0.6
TARGET_KNOWS_SPREAD = 0.85
NOTICE_PUBLIC = 0.9
NOTICE_PRIVATE = 0.5
MAX_WITNESS_MEMORIES = 4

_LOCK = threading.Lock()      # serializes seed/advance across the threadpool

# Read-time caches (process-local; invalidated by pin_epoch / clock bucket)
_pin_epoch = 0
_drift_memo = {}              # (a,b) -> (key, {opinion,trust,fear,attraction})
_rumors_about_cache = {}      # subject_id -> (key, [event rows])
_events_cache = {"key": None, "rows": []}


def bump_pin_epoch():
    """Any pin or state transition write calls this — read-time drift and
    rumor caches must see post-pin truth within the same tick."""
    global _pin_epoch
    _pin_epoch += 1


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def h01(key):
    """Deterministic 0..1 from a string key. THE randomness of this module."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


@pass_memo.memo(
    "drama.clock",
    r"\.current_date\b|\.current_time\b|GameState\s*\{[^}]*\bcurrent_(?:date|time)\b",
)
def game_clock(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row:
        return None, 480
    g_date, g_time = row[0], (row[1] if row[1] is not None else 480)
    # The transcripts' clock (db/when.py): a line appended after this read
    # is stamped with this minute.
    try:
        from db import when as _when
        _when.note_clock(g_date, g_time)
    except Exception:
        pass
    return g_date, g_time


def abs_of(d, minutes):
    return d.toordinal() * 1440 + int(minutes)


def date_of_abs(abs_minute):
    # A stamp under one day (0 = "no time", a negative) has no calendar date;
    # fromordinal(0) raised. Callers all hold a real clock, so the safe answer
    # is the epoch date (0001-01-01) - a date every caller can still format,
    # compare and .isoformat() - rather than None, which would crash them.
    return _date_cls.fromordinal(max(1, int(abs_minute) // 1440))


def now_abs(conn):
    d, m = game_clock(conn)
    return abs_of(d, m) if d else 0


# ---------------------------------------------------------------------------
# Schema (lazy, idempotent — the GameState.journeys pattern)
# ---------------------------------------------------------------------------

_EVENT_ALTERS = [
    "ALTER TABLE EventNode ADD fort_id STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD room_id STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD room_name STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD subject_id STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD target_id STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD thread_id STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD template_key STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD state STRING DEFAULT ''",
    "ALTER TABLE EventNode ADD juiciness INT64 DEFAULT 0",
    "ALTER TABLE EventNode ADD is_public BOOLEAN DEFAULT false",
    "ALTER TABLE EventNode ADD abs_minute INT64 DEFAULT 0",
    "ALTER TABLE EventNode ADD duration_min INT64 DEFAULT 60",
    "ALTER TABLE EventNode ADD created_date DATE",
    "ALTER TABLE EventNode ADD rumor_t0 INT64 DEFAULT 0",
    "ALTER TABLE EventNode ADD detail STRING DEFAULT ''",
]

_REL_CREATES = [
    "CREATE REL TABLE KNOWS_RUMOR (FROM Character TO EventNode, "
    "learned_minute INT64, source STRING, distorted BOOLEAN)",
    "CREATE REL TABLE ITEM_AT (FROM ItemNode TO LocationNode)",
]


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_drama_engine"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    for stmt in _EVENT_ALTERS + _REL_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_drama_engine"] = True


# ---------------------------------------------------------------------------
# Template catalog — D1 launch set: mundane + scandal standalones.
# Text uses {a}/{b} placeholders; rendering happens at surface time so
# names-as-knowledge masking can substitute descriptors.
# ---------------------------------------------------------------------------

def _sel_rank(*ranks):
    return ("rank", set(ranks))


def _sel_role(*keys):
    return ("role", set(keys))


def _sel_any():
    return ("any", None)


TEMPLATES = {
    "kitchen_mishap": {
        "j": 1, "public": True, "cast": "solo",
        "a": _sel_role("cook", "under_cook", "kitchen_boy", "baker"),
        "rooms": ["kitchen", "bakehouse"], "window": (7, 18), "duration": 30,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -1}},
        "text": {
            "occurrence": "{a} upset a full pot in the kitchen and scalded the flagstones.",
            "rumor": ["{a} ruined the dinner pottage, they say.",
                      "the kitchen lost half a day's broth to {a}'s elbows"],
            "distorted": "{a} spoiled a week of stores through plain carelessness",
            "journal": "The kitchen was in uproar over a spilled pot.",
            "whispers": ["Mind the cook today — that pot was half the larder.",
                         "Scalded flags and a black temper in the kitchen."],
        },
    },
    "hound_loose": {
        "j": 1, "public": True, "cast": "solo",
        "a": _sel_role("kennelman", "huntsman"),
        "rooms": ["courtyard", "kennels"], "window": (8, 16), "duration": 45,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -1}},
        "text": {
            "occurrence": "A hound slipped {a}'s leash and ran riot through the courtyard.",
            "rumor": ["a hound got loose and had a ham off the table",
                      "{a} chased that dog half the morning"],
            "distorted": "{a} lets the pack run wild on purpose, I'd swear it",
            "journal": "A loose hound caused chaos in the yard.",
            "whispers": ["That dog again. Third time this season.",
                         "Had a whole ham, I heard. A WHOLE ham."],
        },
    },
    "small_kindness": {
        "j": 1, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "need": lambda rel, A, B: rel["a_to_b"]["opinion"] >= 30,
        "rooms": ["kitchen", "great_hall", "courtyard", "laundry"],
        "window": (8, 19), "duration": 20, "discovery": "witness",
        "drift": {"subject": {"opinion": 2}},
        "text": {
            "occurrence": "{a} quietly covered {b}'s duties so they could rest.",
            "rumor": ["{a} did {b} a good turn and asked nothing for it",
                      "there's a kind heart in {a}, whatever they say"],
            "distorted": "{a} only helps {b} because they want something",
            "journal": "A small kindness passed between the household.",
            "whispers": ["Did you see what {a} did for {b}? Not a word of thanks asked.",
                         "There's decency yet under this roof."],
        },
    },
    "letter_from_home": {
        "j": 2, "public": False, "cast": "solo",
        "a": _sel_rank("low", "skilled", "garrison"),
        "need_kin": True,
        "rooms": ["servant_dorm", "kitchen", "stables"],
        "window": (17, 20), "duration": 30, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} had a letter from their family in town, read aloud twice.",
            "rumor": ["{a}'s people sent word from town",
                      "news from town reached {a}'s family"],
            "distorted": "{a}'s family are in some trouble in town, by their face",
            "journal": "Word from town reached the household.",
            "whispers": ["{a} had a letter from home. Read it to half the dorm.",
                         "News from town — nothing spreads faster."],
        },
    },
    "tender_moment": {
        "j": 2, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(), "adults": True,
        "need": lambda rel, A, B: rel["a_to_b"]["attraction"] >= 40,
        "rooms": ["mews", "stables", "courtyard", "chapel"],
        "window": (16, 20), "duration": 30, "discovery": "witness",
        "drift": {"subject": {"opinion": 1}, "target": {"opinion": 1}},
        "text": {
            "occurrence": "{a} and {b} lingered together long past their errand, close and quiet.",
            "rumor": ["{a} looks at {b} like the sun rises there",
                      "{a} and {b} were a long while about a short task"],
            "distorted": "{a} and {b} are far past lingering, mark me",
            "journal": "Two of the household seem sweet on each other.",
            "whispers": ["{a} and {b}, again. Third evening this week.",
                         "Someone should tell {b}'s mother."],
        },
    },
    "petty_quarrel": {
        "j": 3, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "need": lambda rel, A, B: rel["a_to_b"]["opinion"] <= 10,
        "rooms": ["kitchen", "laundry", "stables", "servant_dorm", "buttery"],
        "window": (9, 18), "duration": 20, "discovery": "witness",
        "drift": {"subject": {"opinion": -2}, "target": {"opinion": -1}},
        "text": {
            "occurrence": "{a} and {b} went at each other over a borrowed tool and hard words.",
            "rumor": ["{a} and {b} had words — sharp ones",
                      "there's bad blood between {a} and {b} over some trifle"],
            "distorted": "{a} struck {b}, or near enough",
            "journal": "A quarrel flared among the household.",
            "whispers": ["Don't put {a} and {b} on the same task this week.",
                         "It started over a pail. A PAIL."],
        },
    },
    "drunk_cellar": {
        "j": 3, "public": False, "cast": "solo",
        "a": _sel_any(), "trait_any": {"Drunkard"},
        "rooms": ["wine_cellar", "undercroft", "buttery"],
        "window": (21, 23), "duration": 90, "discovery": "evidence",
        "drift": {"subject": {"opinion": -4, "trust": -4}},
        "text": {
            "occurrence": "{a} spent the dark hours among the casks and left the bung ill-set.",
            "rumor": ["someone's been at the wine — {a}, if you ask the cellar",
                      "{a} was unsteady at dawn and the cellar smelt of it"],
            "distorted": "{a} has been stealing wine by the skinful for months",
            "journal": "Someone had been at the casks in the night.",
            "whispers": ["The bung was loose and a jug gone. Draw your own map.",
                         "{a} couldn't walk a straight flag this morning."],
            "evidence": "an emptied jug, tucked behind the wine racks",
        },
    },
    "meal_quarrel": {
        "j": 5, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "need": lambda rel, A, B: rel["a_to_b"]["opinion"] <= -20 or rel["rival"],
        "rooms": ["great_hall"], "window": (10, 17), "meal_hours": True,
        "duration": 30, "discovery": "witness",
        "drift": {"subject": {"opinion": -4}, "target": {"opinion": -3}},
        "text": {
            "occurrence": "{a} and {b} quarrelled openly at table, loud enough to still the hall.",
            "rumor": ["{a} and {b} shamed themselves at dinner",
                      "the whole hall heard {a} and {b} go at it"],
            "distorted": "{a} threw a cup at {b} before the whole household",
            "journal": "A quarrel broke out at table before the whole hall.",
            "whispers": ["You could hear a spoon drop when {a} stood up.",
                         "Those two again. The hall talks of nothing else."],
        },
    },
    "harsh_master": {
        "j": 5, "public": False, "cast": "pair",
        "a": _sel_rank("officer", "courtier"), "b": _sel_rank("low", "skilled"),
        "a_trait_any": {"Wrathful", "Callous", "Arbitrary", "Sadistic"},
        "rooms": ["kitchen", "buttery", "counting", "stables", "laundry"],
        "window": (9, 17), "duration": 20, "discovery": "witness",
        "drift": {"subject": {"opinion": -6, "fear": 8}},
        "text": {
            "occurrence": "{a} berated {b} beyond all deserving and raised a hand to make the point.",
            "rumor": ["{a} treats {b} worse than the dogs",
                      "{b} took a tongue-lashing from {a} that curdled milk"],
            "distorted": "{a} beat {b} bloody over nothing at all",
            "journal": "One of the officers dealt cruelly with a servant.",
            "whispers": ["Keep clear of {a} today. {b} learned that the hard way.",
                         "No one deserves what {b} got this morning."],
        },
    },
    "tryst": {
        "j": 7, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(), "adults": True,
        "a_trait_any": {"Lustful", "Adulterer"},
        # A SECRET tryst needs something to hide. `licit` says the two are
        # bound to EACH OTHER — married, or patron and concubine — and a lord
        # slipping off to his own wife is no scandal at all; the rank-gap arm
        # would otherwise cast that pair the moment their ranks differ.
        "need": lambda rel, A, B: (rel["a_to_b"]["attraction"] >= 60
                                   and rel["b_to_a"]["attraction"] >= 45
                                   and not rel["licit"]
                                   and (rel["a_married_elsewhere"]
                                        or rel["b_married_elsewhere"]
                                        or rel["rank_gap"] >= 2)),
        "rooms": ["wardrobe", "stables", "guest_chamber", "wine_cellar", "loft"],
        "window": (22, 23), "duration": 60, "discovery": "witness",
        "drift": {"subject": {"opinion": -8}, "target": {"opinion": -8}},
        "text": {
            "occurrence": "{a} and {b} slipped away to meet where no honest errand takes two people at that hour.",
            "rumor": ["{a} slips off after dark, and {b} is never far behind",
                      "there's more than duty between {a} and {b}"],
            "distorted": "{a} and {b} were caught all but bare in the {room}",
            "journal": "Two of the household are meeting in secret after dark.",
            "whispers": ["After the washing-up, watch the {room} door. You'll see.",
                         "Not for the horses, I'll tell you that much."],
        },
    },
    "secret_rite": {
        "j": 7, "public": False, "cast": "solo",
        "a": _sel_any(), "trait_any": {"Heretic"}, "or_secret_faith": True,
        "rooms": ["chapel", "undercroft"], "window": (23, 23), "duration": 60,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -10, "trust": -8}},
        "text": {
            "occurrence": "{a} kept a rite by candlelight that no chaplain of this house would bless.",
            "rumor": ["{a} was at strange prayers in the dead of night",
                      "there are candles burnt in the {room} that nobody owns to"],
            "distorted": "{a} works witchcraft below the keep, may it pass us by",
            "journal": "Someone keeps strange rites by night.",
            "whispers": ["The candle stubs weren't the chaplain's. Count them yourself.",
                         "{a} wasn't abed at matins. Nor the night before."],
        },
    },
}

# Weighted template classes: the mundane must dominate (design pillar 3).
_CLASS_WEIGHTS = [
    (["kitchen_mishap", "hound_loose", "small_kindness", "letter_from_home",
      "tender_moment"], 60),
    (["petty_quarrel", "drunk_cellar"], 25),
    (["meal_quarrel", "harsh_master"], 10),
    (["tryst", "secret_rite"], 5),
]

# War-time hearth talk (war epic M2b texture). Seeded ADDITIVELY by
# war_engine.seed_war_talk through the ensure_seeded splice — nothing lists
# it in _CLASS_WEIGHTS, so peacetime stays war-free (the death-template
# pattern). Registered permanently so restarts can render/advance beats
# already in the DB.
TEMPLATES.update({
    "talk_of_the_war": {
        "j": 3, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["kitchen", "guardroom", "great_hall", "courtyard"],
        "window": (9, 21), "duration": 25, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} and {b} talked the war over the pot; the pot "
                          "knew as much as anyone.",
            "rumor": ["{a} and {b} were chewing over the war again.",
                      "Talk of the war below stairs — {a} had it all wrong "
                      "and {b} had it worse."],
            "distorted": "They say {a} knows how the war will end.",
            "journal": "The war was talked over the pot again; the pot knew "
                       "as much as anyone.",
            "whispers": ["the war", "banners and burials"],
        },
    },
})

# Life under the leaguer (war epic M8). Seeded ADDITIVELY by
# war_leaguer.seed_leaguer_talk while the player's own county lies
# invested — nothing lists these in _CLASS_WEIGHTS, so an unbesieged
# castle never sees them. Registered permanently for restart rendering.
TEMPLATES.update({
    "wall_watch": {
        "j": 3, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["guardroom", "courtyard"], "window": (5, 23),
        "duration": 25, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} and {b} shared the wall watch and counted "
                          "their fires twice over.",
            "rumor": ["{a} says their camp grew a new street overnight",
                      "the watch counts fires instead of sheep now"],
            "distorted": "{a} saw ladders in the enemy camp, they say.",
            "journal": "The wall watch counted their fires twice over "
                       "and liked neither number.",
            "whispers": ["their fires", "the watch bell"],
        },
    },
    "the_ration_table": {
        "j": 3, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["kitchen", "great_hall"], "window": (7, 20),
        "duration": 20, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} weighed the bread out under {b}'s eye, and "
                          "neither liked the scales.",
            "rumor": ["the bread goes by weight now",
                      "{a} and {b} nearly came to words over the ladle"],
            "distorted": "They say the cellar is emptier than the "
                         "steward lets on.",
            "journal": "The bread went by weight today. Nobody joked "
                       "about it twice.",
            "whispers": ["short commons", "the scales"],
        },
    },
    "wounded_in_the_hall": {
        "j": 3, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["great_hall", "kitchen"], "window": (6, 23),
        "duration": 25, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} helped {b} carry water down the row of "
                          "pallets in the hall.",
            "rumor": ["the hall smells of vinegar and prayer",
                      "{a} sat with the hurt man from the wall all "
                      "evening"],
            "distorted": "They say a man died in the hall in the night.",
            "journal": "Water went down the row of pallets in the hall. "
                       "The holy man was sent for twice, needed once.",
            "whispers": ["the pallets", "vinegar and prayer"],
        },
    },
})

# After the peace (war epic M10): the fireside owns the war for a season.
# Seeded ADDITIVELY by war_engine.seed_veterans_tale; never in
# _CLASS_WEIGHTS, so a world with no ended wars never hears it.
TEMPLATES.update({
    "the_veterans_tale": {
        "j": 3, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["kitchen", "guardroom", "great_hall"], "window": (17, 23),
        "duration": 30, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} told the war again by the fire, and {b} "
                          "let him, and the field grew a little with "
                          "the telling.",
            "rumor": ["{a} was at the war, to hear him tell it",
                      "the same story by the fire, longer every night"],
            "distorted": "They say {a} saved a lord's life in the war.",
            "journal": "The war was told again by the fire. The field "
                       "grows a little with every telling; the dead do "
                       "not.",
            "whispers": ["the old field", "how it really was"],
        },
    },
})

# --- The muster & homecoming beats (war epic M5). Willed-only: they carry
# the muster_thread / homecoming_thread, never seeded standalone (nothing
# lists them in _CLASS_WEIGHTS). The thread pins one cast — the marshal and
# a soldier — across the whole arc, which reads exactly right for a muster.
TEMPLATES.update({
    "whetstones": {
        "j": 2, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["guardroom", "courtyard"], "window": (18, 23),
        "duration": 20, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} and {b} worked whetstones long after dark; "
                          "the guardroom rang with it.",
            "rumor": ["the whetstones went past midnight in the guardroom",
                      "{a} has an edge on everything that will hold one"],
            "distorted": "{a} is sharpening more than blades, they say.",
            "journal": "The guardroom rang with whetstones long after dark. "
                       "There is a war, then, and it is ours.",
            "whispers": ["a keen edge and a short prayer", "past midnight again"],
        },
    },
    "fletching": {
        "j": 2, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["courtyard", "workshop", "guardroom"], "window": (9, 18),
        "duration": 25, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} and {b} fletched arrows through the dinner "
                          "hour; goose feathers everywhere.",
            "rumor": ["nobody could eat for the feathers in the yard",
                      "{a} counted the sheaves twice and frowned both times"],
            "distorted": "They are making more arrows than there are men.",
            "journal": "Goose feathers everywhere; the fletching went "
                       "through the dinner hour and no one complained.",
            "whispers": ["a sheaf a man, and pray it's enough"],
        },
    },
    "quartermasters_count": {
        "j": 3, "public": False, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["storeroom", "counting", "courtyard"], "window": (9, 17),
        "duration": 30, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} and {b} counted the wagons and the salt "
                          "meat, and did not like the sum.",
            "rumor": ["{a} and {b} were grim over the stores ledger",
                      "the count came up short, and everyone knew it"],
            "distorted": "They say the larder won't see the host to the border.",
            "journal": "The wagons were counted, and the salt, and the sum "
                       "was not liked. War is paid in bread before blood.",
            "whispers": ["short by a third, and the road is long"],
        },
    },
    "muster_in_courtyard": {
        "j": 6, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["courtyard"], "window": (8, 12),
        "duration": 40, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "The levy stood in the yard in their fathers' "
                          "helmets, and {a} walked the line.",
            "rumor": ["the whole county's sons are in the yard this morning",
                      "{a} walked the muster line and named every man"],
            "distorted": "Half of them won't come back, and half of those "
                         "know it.",
            "journal": "The levy stood in the yard in their fathers' "
                       "helmets, and the marshal walked the line. So few, "
                       "and so young.",
            "whispers": ["their fathers' helmets", "count them now; count "
                         "them after"],
        },
    },
    "farewell_at_the_gate": {
        "j": 7, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["gatehouse", "courtyard"], "window": (7, 11),
        "duration": 30, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "The household stood at the gate until the column "
                          "was out of sight, and {a} a while after.",
            "rumor": ["they stood at the gate long after the dust settled",
                      "{a} did not come in from the gate till noon"],
            "distorted": "Someone at the gate this morning will wear black "
                         "by autumn.",
            "journal": "The household stood at the gate until the column "
                       "was out of sight, and a while after.",
            "whispers": ["out of sight, and a while after", "come home; "
                         "just come home"],
        },
    },
    "reading_of_the_names": {
        "j": 8, "public": True, "cast": "pair",
        "a": _sel_any(), "b": _sel_any(),
        "rooms": ["courtyard", "great_hall"], "window": (10, 14),
        "duration": 30, "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} read the names in the yard, bareheaded, and "
                          "the widows stepped forward as they were called.",
            "rumor": ["{a} read the roll bareheaded; it was a long roll",
                      "the widows knew their place in the line before the "
                      "name was said"],
            "distorted": "They say {a}'s voice did not break, and that was "
                         "the worst of it.",
            "journal": "The names were read in the yard, bareheaded. The "
                       "column came home lighter than it went.",
            "whispers": ["bareheaded, and did not hurry", "the roll is "
                         "shorter than the muster"],
        },
    },
})

# ---------------------------------------------------------------------------
# Thread beat templates (thread_only: never picked as standalones).
# ---------------------------------------------------------------------------

TEMPLATES.update({
    "courtship_glance": {
        "j": 2, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall"], "window": (10, 17), "meal_hours": True,
        "duration": 45, "discovery": "witness",
        "drift": {"subject": {"opinion": 1}},
        "text": {
            "occurrence": "{a} could not keep their eyes from {b} across the boards.",
            "rumor": ["{a} watches {b} at table like a hawk watches the warren",
                      "someone should seat {a} where they can't see {b}"],
            "distorted": "{a} and {b} held hands under the board, plain as day",
            "journal": "Looks passed at table that were not about the food.",
            "whispers": ["Watch {a} at dinner. Just watch.",
                         "{b} hasn't noticed. Everyone else has."],
        },
    },
    "courtship_token": {
        "j": 2, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["kitchen", "laundry", "solar", "stables"],
        "window": (8, 12), "duration": 15, "discovery": "witness",
        "drift": {"subject": {"opinion": 1}},
        "text": {
            "occurrence": "{a} left a sprig of meadowsweet tied with thread where {b} would find it.",
            "rumor": ["somebody's been leaving {b} favours",
                      "{a} was seen below the walls picking flowers, of all things"],
            "distorted": "{a} has been leaving {b} love letters for a month",
            "journal": "A token left; a courtship begun, perhaps.",
            "whispers": ["Meadowsweet, tied with red thread. I saw it myself.",
                         "{b} wore it at supper. Draw your own conclusion."],
        },
    },
    "courtship_walk": {
        "j": 3, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["courtyard"], "window": (17, 19), "duration": 45,
        "discovery": "witness",
        "drift": {"subject": {"opinion": 1}, "target": {"opinion": 1}},
        "text": {
            "occurrence": "{a} and {b} walked the yard at dusk, twice around and slowly.",
            "rumor": ["{a} and {b} walk out together of an evening now",
                      "twice round the yard, and neither remembered their errand"],
            "distorted": "{a} and {b} were kissing in the yard for all to see",
            "journal": "An evening walk that was plainly not about walking.",
            "whispers": ["Twice round the yard. TWICE.",
                         "My money's on a wedding by harvest."],
        },
    },
    "courtship_close": {
        "j": 3, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["mews", "chapel", "courtyard"], "window": (18, 20),
        "duration": 30, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} asked, and {b} gave their answer.",
            "rumor": ["{a} has spoken to {b} at last",
                      "it's settled between {a} and {b}, one way or the other"],
            "distorted": "{b} laughed in {a}'s face, cruel as winter",
            "journal": "A question was asked between two of the household.",
            "whispers": ["Well? Did {b} say yes or no? SOMEBODY knows.",
                         "{a} came back from the mews looking like weather."],
        },
    },
    "love_letter": {
        "j": 6, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["wardrobe", "guest_chamber", "solar"],
        "window": (13, 16), "duration": 15, "discovery": "evidence",
        "drift": {"subject": {"opinion": -6}, "target": {"opinion": -6}},
        "text": {
            "occurrence": "{a} pressed a letter into a hiding place for {b} — unsigned, but not unreadable.",
            "rumor": ["there are letters passing under this roof that no husband wrote",
                      "{a} writes a fair hand for someone with nothing to say"],
            "distorted": "there's a whole bundle of love letters hidden in the {room}",
            "journal": "A letter passed in secret.",
            "whispers": ["Paper costs money. Secrets cost more.",
                         "Unsigned. But I'd know that hand anywhere."],
            "evidence": "a love letter in a hurried hand, unsigned",
        },
    },
    "cook_books": {
        "j": 5, "public": False, "cast": "solo", "thread_only": True,
        "rooms": ["counting"], "window": (19, 21), "duration": 90,
        "discovery": "evidence",
        "drift": {"subject": {"trust": -8, "opinion": -5}},
        "text": {
            "occurrence": "{a} sat late over the accounts, and the accounts learned to lie.",
            "rumor": ["the sums from the counting room don't meet, they say",
                      "{a} burns a deal of candle over those ledgers"],
            "distorted": "{a} has been robbing the lord blind for a year",
            "journal": "The accounts are being kept at strange hours.",
            "whispers": ["Candles in the counting room past compline. Again.",
                         "Ask why the buttery tallies short. Go on, ask."],
            "evidence": "a ledger whose sums will not meet, however often cast",
        },
    },
    "plot_brood": {
        "j": 4, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["servant_dorm", "armoury", "stables", "battlements", "loft"],
        "window": (20, 22), "duration": 45, "discovery": "witness",
        "drift": {"subject": {"opinion": -2}},
        "text": {
            "occurrence": "{a} nursed their grievance against {b} in the dark, and said so aloud to the wrong ears.",
            "rumor": ["{a} has not forgiven {b}, whatever they show at table",
                      "{a} speaks of {b} through their teeth"],
            "distorted": "{a} swore to see {b} dead, I heard it plain",
            "journal": "Old grievances are being nursed, not buried.",
            "whispers": ["{a} said things about {b} last night that shouldn't be said.",
                         "Grudges curdle in the dark. That one's curdling."],
        },
    },
    "plot_procure": {
        "j": 7, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["servant_dorm", "stables", "undercroft", "loft"],
        "window": (18, 20), "duration": 30, "discovery": "evidence",
        "drift": {"subject": {"fear": 6, "trust": -6}},
        "text": {
            "occurrence": "{a} came back from an errand with something hidden in their sleeve, and hid it again better.",
            "rumor": ["{a} was at the hedge-wife's stall on market day, buying what nobody names",
                      "{a} has taken to locking things away"],
            "distorted": "{a} keeps poison in their bedding, as true as I stand here",
            "journal": "Something was bought that should not have been.",
            "whispers": ["What does {a} need from a hedge-wife, exactly?",
                         "Hidden once is a habit. Hidden twice is a plan."],
            "evidence": "a small pouch that smells of bitter roots",
        },
    },
    "plot_rehearse": {
        "j": 7, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["buttery", "kitchen", "great_hall"],
        "window": (21, 22), "duration": 30, "discovery": "witness",
        "drift": {"subject": {"fear": 8, "trust": -8}},
        "text": {
            "occurrence": "{a} lingered where {b}'s cup is kept, measuring something twice with steady hands.",
            "rumor": ["{a} was at the cups after hours, and not to drink",
                      "what business has {a} in the buttery at that hour?"],
            "distorted": "{a} was seen dosing {b}'s wine, I'll swear to it",
            "journal": "Someone was at the cups who had no business there.",
            "whispers": ["Ask {a} what they were doing among the cups at night.",
                         "I moved {b}'s cup. Call me a fool if you like."],
        },
    },
    "plot_attempt": {
        "j": 9, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall", "buttery"], "window": (17, 17), "duration": 60,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -20, "fear": 15, "trust": -20}},
        "text": {
            "occurrence": "{a} found their moment at {b}'s cup, and {b} drank.",
            "rumor": ["{b}'s sickness is no fever — look to the cup",
                      "they say {b} was well at noon and wrecked by night"],
            "distorted": "{a} poisoned {b} before the whole hall and none dared speak",
            "journal": "A cup was tampered with at supper.",
            "whispers": ["No fever comes on like THAT.",
                         "Who poured for {b}? Think. Who POURED?"],
        },
    },
    "insult_beat": {
        "j": 4, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall", "courtyard"], "window": (10, 17),
        "duration": 15, "discovery": "witness",
        "drift": {"subject": {"opinion": -3}},
        "text": {
            "occurrence": "{a} paid {b} an insult before witnesses, word for word as rehearsed.",
            "rumor": ["{a} shamed {b} in front of everyone",
                      "the feud between {a} and {b} is out in the open now"],
            "distorted": "{a} spat at {b}'s feet before the whole yard",
            "journal": "An insult was paid in public, deliberately.",
            "whispers": ["That wasn't temper. That was aimed.",
                         "{b} won't let that stand. Watch."],
        },
    },
    "sabotage_beat": {
        "j": 5, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["stables", "kitchen", "armoury", "laundry"],
        "window": (20, 22), "duration": 30, "discovery": "evidence",
        "drift": {"subject": {"opinion": -5, "trust": -6}},
        "text": {
            "occurrence": "{a} spoiled {b}'s work in the night, thoroughly and quietly.",
            "rumor": ["{b}'s work was found ruined — and everyone has a guess who",
                      "that was no accident in the {room}, whatever they say"],
            "distorted": "{a} has been ruining {b}'s work for months out of spite",
            "journal": "Someone's work was found deliberately spoiled.",
            "whispers": ["Tools don't bend themselves out of true.",
                         "First the insult, now this. Count the pattern."],
            "evidence": "tools bent out of true — not by accident",
        },
    },
    "duel_beat": {
        "j": 8, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["courtyard"], "window": (12, 12), "duration": 45,
        "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} and {b} met in the yard with steel, before the whole household.",
            "rumor": ["{a} and {b} fought in the yard — real steel, real blood",
                      "the whole household saw {a} and {b} settle it at noon"],
            "distorted": "{a} near killed {b} in the yard and laughed doing it",
            "journal": "Two of the household met with steel in the yard.",
            "whispers": ["Did you see it? The whole YARD saw it.",
                         "Honor's satisfied, they say. Somebody's rib says otherwise."],
        },
    },
    "reconcile_beat": {
        "j": 3, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["chapel"], "window": (11, 12), "duration": 30,
        "discovery": "witness",
        "drift": {"subject": {"opinion": 2}, "target": {"opinion": 2}},
        "text": {
            "occurrence": "{a} and {b} swore peace over the relics, to everyone's visible relief.",
            "rumor": ["{a} and {b} have made their peace at last",
                      "the chaplain got {a} and {b} to swear peace"],
            "distorted": "{a} grovelled to {b} before the altar",
            "journal": "A feud was sworn to rest in the chapel.",
            "whispers": ["Sworn on the relics, no less. It might even hold.",
                         "Peace at last. The kitchen owes the chapel a cake."],
        },
    },
    "caught_lord": {
        "j": 7, "public": False, "cast": "pair", "thread_only": True,
        "rooms": [], "window": (23, 23), "duration": 10,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -6}, "target": {"opinion": -5}},
        "text": {
            "occurrence": "A servant opened the lord's chamber door at an hour, and on a scene, that allowed no honest explanation.",
            "rumor": ["the lord keeps company at night that is not her ladyship's",
                      "a maid walked in on the lord — and NOT alone"],
            "distorted": "half the household has seen who shares the lord's bed",
            "journal": "You were walked in on. By morning, the household will know.",
            "whispers": ["I'll say nothing. But the DOOR was not locked.",
                         "Not a word of this. Not one word. …well. One word."],
        },
    },
    # Willed live events (evw_): minted by sneak_state.catch_sneaker when a
    # sneaker is SEEN, never by the daily seeder. The template supplies the
    # rendering + drift; rumor_t0 stays 0 until the witness DECIDES to talk.
    "caught_sneaking": {
        "j": 5, "public": False, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 5,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -3, "trust": -5}},
        "text": {
            "occurrence": "{a} was caught creeping where no honest errand goes — pressed to the wall, moving soft.",
            "rumor": ["{a} was seen skulking about the {room} like a cutpurse",
                      "what business has {a} creeping the corridors, I'd like to know"],
            "distorted": "{a} was caught red-handed at some dark work in the {room}",
            "journal": "You were caught skulking. The household will wonder why.",
            "whispers": ["Creeping. CREEPING. And at that hour.",
                         "Honest feet make noise. Remember that."],
        },
    },
    "caught_stealing": {
        "j": 6, "public": False, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 5,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -6, "trust": -10}},
        "text": {
            "occurrence": "{a} was seen taking what was not theirs to take, and pocketing it quick.",
            "rumor": ["{a} was caught with their hand where it had no business",
                      "count the spoons — {a} was seen lifting something in the {room}"],
            "distorted": "{a} has been robbing the household blind for months",
            "journal": "You were seen taking it. That look will not be forgotten.",
            "whispers": ["Light fingers. I always said so. I never said so — but I THOUGHT it.",
                         "Lock the plate chest. Say the damp got the lock, if anyone asks."],
        },
    },
    "caught_slaying": {
        "j": 10, "public": False, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 5,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -12, "trust": -15}},
        "text": {
            "occurrence": "{a} was caught red-handed doing murder in the {room}, the blood not yet cooled.",
            "rumor": ["{a} was seen striking the fatal blow in the {room}",
                      "there was blood spilled in the {room} — they say {a} did murder"],
            "distorted": "{a} butchered someone in cold blood in the {room} and walked away grinning",
            "journal": "You were caught red-handed at murder. That blood will not wash away.",
            "whispers": ["Murder, under our own roof.",
                         "I saw the blood. No scrubbing will ever take that stain out."],
        },
    },
    "caught_biting": {
        "j": 9, "public": False, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 5,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -10, "trust": -12}},
        "text": {
            "occurrence": "{a} was caught with their teeth at a throat in the {room}, drinking living blood.",
            "rumor": ["{a} was seen at someone's throat in the {room}, drinking like a beast",
                      "there is a blood-drinker among us — {a} was caught taking blood in the {room}"],
            "distorted": "{a} is a fiend that walks by night and drains the living dry in their beds",
            "journal": "You were caught at the throat. They know what horror walks among them.",
            "whispers": ["Teeth at the throat, under this very roof.",
                         "Lock your door and keep the candle burning. There are monsters here."],
        },
    },
    "confrontation_beat": {
        "j": 7, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall"], "window": (17, 17), "duration": 30,
        "discovery": "witness",
        "drift": {"target": {"opinion": -6}},
        "text": {
            "occurrence": "{a} stood at supper and named {b} to their face before the hall.",
            "rumor": ["{a} called {b} out before the whole hall at supper",
                      "supper went silent when {a} stood up"],
            "distorted": "{a} threw {b}'s sins across the hall like scraps to dogs",
            "journal": "An accusation was made openly at supper.",
            "whispers": ["You could hear the fire crackle. Nothing else.",
                         "Say what you like — it took courage to stand."],
        },
    },
    "approach_beat": {
        # The actor loop's cordial arrival: a soul comes seeking the lord's
        # ear. Willed only (never seeded); surfaced as an auto-opened parley,
        # not a walk-in card. j=3 clears the trivial-color bar without
        # feeding the rumor mill anything worth chewing.
        "j": 3, "public": True, "cast": "pair", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 30,
        "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} came seeking {b}, hat in hand, with something to say.",
            "rumor": ["{a} went to {b} about something or other",
                      "{a} had business with {b}, so I hear"],
            "distorted": "{a} has been whispering in {b}'s ear",
            "journal": "They came to me themselves, and said their piece.",
            "whispers": ["Went right up and spoke. Just like that.",
                         "Some have the nerve for it. I never did."],
        },
    },
})

# ---------------------------------------------------------------------------
# Death & funeral templates (death epic M2). Minted by the death engine and
# death_narrative, never by the seeder (nothing lists them in _CLASS_WEIGHTS).
# Mourning is a WRITE at the death, not read-time drift — drift stays empty.
# ---------------------------------------------------------------------------

TEMPLATES.update({
    "death_old_age": {
        "j": 6, "public": True, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 10, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} died in the night, full of years. The household woke to a quieter house.",
            "rumor": ["{a} has died - went in their sleep, rest them",
                      "the old one is gone at last; {a} did not wake"],
            "distorted": "{a} was found cold, and not everyone weeps",
            "journal": "{a} is dead. The years took them gently, in the end.",
            "whispers": ["Wore their years like a wet cloak these last months. Still - strange, the empty chair.",
                         "They say the chaplain sat with them till the candle went."],
        },
    },
    "death_illness": {   # also the public face of poison (detail.true_cause)
        "j": 7, "public": True, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 10, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "The fever won. {a} died abed, the room smelling of tallow and vinegar.",
            "rumor": ["the sickness took {a} in the end",
                      "{a} is dead of the fever - days, start to finish"],
            "distorted": "no honest fever comes on like {a}'s did - look to the cup",
            "journal": "{a} is dead of the sickness. The sickroom stands empty and scrubbed.",
            "whispers": ["Burn the rushes from that room, I said. TODAY, I said.",
                         "Well at Sunday, boxed by Friday. Say your prayers."],
        },
    },
    "death_duel": {
        "j": 8, "public": True, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 10, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "{a} took steel in the yard and did not rise.",
            "rumor": ["{a} is dead - killed at swords, before witnesses",
                      "it was meant to end at first blood; {a}'s did not stop"],
            "distorted": "that was murder in the yard, whatever they call it",
            "journal": "{a} died at steel. The yard sand was raked twice and still shows it.",
            "whispers": ["Honor's satisfied, they say. The widow looks unsatisfied.",
                         "That blood is a week from cool."],
        },
    },
    "death_road": {
        "j": 6, "public": True, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 10, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "Word came back from the road: {a} never reached the far gate.",
            "rumor": ["{a} died on the road - the party brought back the horse and the news",
                      "the road took {a}; they buried them where the parish would have them"],
            "distorted": "brigands did for {a}, whatever the escort swears",
            "journal": "{a} is dead on the road. The saddlebags came home; the rider did not.",
            "whispers": ["The escort won't meet anyone's eye.",
                         "That ford has taken better riders than {a}."],
        },
    },
    "death_childbirth": {
        "j": 7, "public": True, "cast": "solo", "thread_only": True,
        "rooms": [], "window": (0, 23), "duration": 10, "discovery": "witness",
        "drift": {},
        "text": {
            "occurrence": "The child lived; {a} did not. The midwife left with her eyes down.",
            "rumor": ["{a} died in the birthing bed, rest her",
                      "a cradle and a shroud in the same night - {a} is gone"],
            "distorted": "the midwife was sent for too late for {a}, and someone knows why",
            "journal": "{a} died bringing the child into the world.",
            "whispers": ["The babe cries and does not know what it cost.",
                         "Light a candle for {a}. Light two."],
        },
    },
    "funeral_beat": {
        "j": 4, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["chapel", "great_hall"], "window": (9, 9), "duration": 90,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "The household stood for {a}'s funeral rites, {b} foremost among the mourners.",
            "rumor": ["they buried {a} this morning; half the house was red-eyed",
                      "{a} had a good funeral - the chaplain gave full measure"],
            "distorted": "{b} did not shed one tear at {a}'s burying, not one",
            "journal": "{a} was laid to rest. The candles burned to the socket.",
            "whispers": ["A good turnout. {a} would have counted heads.",
                         "The grave is dug and the kitchen is baking - life is unsentimental."],
        },
        # doctrine funeral_rite overlays (detail.rite — religion epic, M6)
        "variants": {
            "pyre": {
                "occurrence": "The household stood as {a}'s pyre was lit, {b} foremost among the mourners.",
                "journal": "{a} was given to the fire. The smoke stood straight up into a still sky.",
                "rumor": ["they burned {a} at dusk; the glow was seen from the fields",
                          "{a} had a good pyre - dry wood, no rain, the gods take the rest"],
            },
            "sky_burial": {
                "occurrence": "The household watched {a} carried to the high place, {b} foremost among the mourners.",
                "journal": "{a} was given to the sky, as the kams teach. The birds were already circling.",
                "rumor": ["they bore {a} up to the high stones this morning",
                          "{a} rides the wind now, as their people say"],
            },
        },
    },
    # ---- religious rites (religion epic) — externally minted, never in the
    # standalone class weights. 'ceremony': congregation staging via
    # live_overrides + _resolve_ceremony at expiry. Text is deliberately
    # faith-neutral ("holy office" covers mass, jumu'ah and sabbath alike);
    # per-faith variants overlay at render (M6).
    "holy_service": {
        "j": 2, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["chapel", "great_hall"], "window": (9, 9), "duration": 60,
        "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "{a} led the household in the day's holy office.",
            "rumor": ["{a} gave full measure at the office today",
                      "half the house was at prayers this morning"],
            "distorted": "{a} preached at the household like each of them had sinned personally",
            "journal": "The household kept the holy day. The office was sung and the benches were full.",
            "whispers": ["Did you mark who was NOT at the office?",
                         "The office ran long. The pottage did not wait."],
        },
    },
    "feast_rite": {   # the solemn morning half of an annual feast
        "j": 4, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["chapel", "great_hall"], "window": (9, 9), "duration": 90,
        "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "{a} led the rites of {feast} before the gathered household.",
            "rumor": ["the whole house stood for {feast} this morning",
                      "{a} kept {feast} in the old full manner"],
            "distorted": "{a} rushed the {feast} rites to get to the food",
            "journal": "The house kept {feast}. Every bench was taken and the candles doubled.",
            "whispers": ["{feast} again already. The year turns fast.",
                         "The kitchen has been up since the third bell for {feast}."],
        },
    },
    "feast_revel": {   # the hall feast that follows, loud and long
        "j": 3, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["great_hall"], "window": (16, 16), "duration": 180,
        "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "The hall feasted for {feast}, {a} at the high seat.",
            "rumor": ["the {feast} board groaned - even the low tables had meat",
                      "there was singing in the hall for {feast} until late"],
            "distorted": "half the hall was drunk by dark on {feast}, {a} worst of all",
            "journal": "The hall kept {feast} with a full board. The fire was fed until midnight.",
            "whispers": ["Count who sat NEAR the high seat at {feast}.",
                         "The ale ran short before the singing did."],
        },
        "variants": {
            "lean": {
                "occurrence": "The hall kept {feast} quietly on lean commons, {a} at the high seat.",
                "rumor": ["{feast} was kept quietly in the hall; the larder could bear no revelry",
                          "there was no feasting for {feast}, only short commons and quiet talk"],
                "distorted": "they say the cellar was bone-dry for {feast} and {a} had nothing to pour",
                "journal": "The hall kept {feast} quietly on lean stores; there was no feast.",
                "whispers": ["No feast this {feast}. The larder won't bear it.",
                             "Quiet hall for {feast} — the barrels are hollow."],
            },
        },
    },
    "blot_ceremony": {   # the old gods take their share (mechanics land in M11)
        "j": 5, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["courtyard", "great_hall"], "window": (17, 17), "duration": 120,
        "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "{a} hallowed the {feast} blót; the bowl went round and the fire took its share.",
            "rumor": ["the blót was kept for {feast}; the posts are red again",
                      "{a} spoke the old words over the offering at {feast}"],
            "distorted": "{a} enjoyed the blót a little too much, if you follow me",
            "journal": "The {feast} blót was kept in the courtyard. The old words, the bowl, the fire.",
            "whispers": ["The gods had their share at {feast}. Now we get ours.",
                         "My grandmother said the blót smoke tells fortunes."],
        },
    },
    "wedding_rite": {   # the visible half of a marriage (edges land in M8)
        "j": 6, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["chapel", "great_hall", "courtyard"], "window": (11, 11),
        "duration": 120, "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "{a} and {b} were wed before witnesses, and the house made merry after.",
            "rumor": ["{a} and {b} are wed - the cup went round twice",
                      "a wedding in the house: {a} has taken {b}"],
            "distorted": "{a} wed {b} in unseemly haste, and you may draw your own conclusions",
            "journal": "{a} and {b} were wed. Rice or no rice, the hall was glad of an excuse.",
            "whispers": ["Watch the parents' faces at a wedding. That is where the truth sits.",
                         "A wedding means a bedding, and a bedding means an heir."],
        },
    },
    "vows_rite": {   # religious vows ceremony (OI-4680)
        "j": 5, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["chapel", "great_hall"], "window": (10, 10), "duration": 90,
        "discovery": "witness", "drift": {}, "ceremony": True,
        "text": {
            "occurrence": "{a} knelt before the altar and professed lifelong religious vows.",
            "rumor": ["{a} has taken the habit and left the world behind", "the vows were spoken in the chapel today for {a}"],
            "distorted": "{a} was pushed into the cloister, whatever smiles they wore",
            "journal": "{a} professed religious vows before witnesses in the chapel.",
            "whispers": ["Once the tonsure or veil is taken, there is no going back."],
        },
    },
    "baptism_rite": {   # a newborn is named before the faith (seeded in M6)
        "j": 3, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["chapel", "great_hall"], "window": (10, 10), "duration": 45,
        "discovery": "witness", "drift": {},
        "ceremony": True,
        "text": {
            "occurrence": "{a} and {b}'s newborn was named and blessed before the household.",
            "rumor": ["the babe was named this morning - a strong cry on it, they say",
                      "{a}'s child was carried to the blessing today"],
            "distorted": "the babe HOWLED through the whole blessing - an omen, mark me",
            "journal": "A child of the house was named and blessed. The women wept; the men pretended not to.",
            "whispers": ["A name is the first gift. The rest they must earn.",
                         "Healthy lungs. The whole keep can confirm it."],
        },
    },
    # ---- heresy process beats (religion epic M12) — thread_only, born from
    # a secret_rite scandal via religion_conflict.begin_heresy_process
    "heresy_denounce": {
        "j": 7, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall"], "window": (17, 17), "duration": 30,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -8, "trust": -8}},
        "text": {
            "occurrence": "{b} stood at supper and named {a} heretic before the whole hall.",
            "rumor": ["{b} called {a} heretic to their face, at table",
                      "there will be a reckoning over {a}'s midnight prayers"],
            "distorted": "{b} has hated {a} for years and finally found a stick to beat them with",
            "journal": "{b} denounced {a} as a heretic before the household. Nobody ate much after.",
            "whispers": ["Heresy, they said. Out loud. At supper.",
                         "Watch who sits NEXT to {a} tomorrow."],
        },
    },
    "heresy_inquiry": {
        "j": 6, "public": False, "cast": "pair", "thread_only": True,
        "rooms": ["chapel", "counting"], "window": (10, 14), "duration": 60,
        "discovery": "witness",
        "drift": {"subject": {"opinion": -4}},
        "text": {
            "occurrence": "{b} put questions about {a}'s devotions, and wrote the answers down.",
            "rumor": ["{b} has been asking the servants about {a}'s prayers",
                      "there is a little book now, with {a}'s name in it"],
            "distorted": "{b} is inventing testimony against {a}, plain and simple",
            "journal": "The inquiry into {a}'s faith proceeds. Ink, witnesses, and very quiet voices.",
            "whispers": ["Answer nothing you are not asked.",
                         "The book closes when it has enough in it. Not before."],
        },
    },
    "heresy_trial_beat": {
        "j": 9, "public": True, "cast": "pair", "thread_only": True,
        "rooms": ["great_hall"], "window": (11, 11), "duration": 120,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} stood trial for heresy before the lord's seat, {b} reading the charges.",
            "rumor": ["{a} was tried today - the hall was packed to the screens",
                      "the charges against {a} took {b} a quarter hour to read"],
            "distorted": "the verdict on {a} was written before the trial began",
            "journal": "{a} was tried for heresy. Whatever the verdict, the hall will not forget the reading of it.",
            "whispers": ["Trials are for the audience. The decision came earlier.",
                         "Did you see {a}'s hands? Steady. Make of that what you like."],
        },
    },
    # death-record texts for the new causes (the death event's template_key
    # is death_{cause}; render_text falls back to these for journal/rumor)
    "death_heresy": {
        "j": 9, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["courtyard"], "window": (12, 12), "duration": 30,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} was given to the fire for heresy.",
            "rumor": ["they burned {a} for heresy; the smoke hung all morning",
                      "{a} would not recant. So."],
            "distorted": "{a} cursed the whole county from inside the smoke",
            "journal": "{a} was burned for heresy. There were no rites, and no one asked for any.",
            "whispers": ["Say your prayers where the chaplain can hear them.",
                         "The fire does not take sides. The court does."],
        },
    },
    "death_execution": {
        # justice M6: the court's rope — no rites, unhallowed ground
        "j": 9, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["courtyard"], "window": (12, 12), "duration": 30,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} was hanged by the court's doom.",
            "rumor": ["they hanged {a} at the moot's word; the crows knew before we did",
                      "{a} swung for it. The doom book closes clean."],
            "distorted": "{a} spat on the reeve from the ladder, they say",
            "journal": "{a} was hanged by the court's doom. Unhallowed ground, and no bell.",
            "whispers": ["The rope is rare. That is what makes it work.",
                         "Pay your bot when it is asked. That is all. Pay it."],
        },
    },
    "death_slain_outlaw": {
        # justice M5: the wolf's head, lawfully felled — left where it lay
        "j": 7, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["courtyard"], "window": (12, 12), "duration": 20,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "The outlaw {a} was lawfully slain.",
            "rumor": ["someone finally took {a}'s head — the wolf's-head, I mean",
                      "{a} is dead on the road, and no court will ask by whom"],
            "distorted": "{a} was betrayed by their own band, mark it",
            "journal": "The outlaw {a} is dead. The law thanks the hand and asks no questions.",
            "whispers": ["Outside the law is outside the walls, come winter.",
                         "A wolf's head buys ale. Remember that, if you ever run."],
        },
    },
    "death_sacrifice": {
        "j": 9, "public": True, "cast": "solo", "thread_only": True,
        "rooms": ["courtyard"], "window": (17, 17), "duration": 30,
        "discovery": "witness", "drift": {},
        "text": {
            "occurrence": "{a} was given to the old gods.",
            "rumor": ["{a} went to the gods at the blót",
                      "the posts are red again, and {a} is not at roll call"],
            "distorted": "{a} is said to have walked willingly. Nobody walks willingly.",
            "journal": "{a} was offered to the gods. The fire took its share; the household took the rest home in silence.",
            "whispers": ["The gods eat first. That is the whole of the old law.",
                         "Do not stand near the posts in the offering season."],
        },
    },
})

# ---------------------------------------------------------------------------
# Thread (arc) templates. Dark arcs are slow ON PURPOSE — every beat is a
# discovery window (witnesses, evidence, leaks) before the culmination.
# NOTE: when the actor loop ships (D5), seeded dark genesis is suspended for
# the fort the player occupies — there, the AI wills these into being from
# goals and pressures; the seeder remains the deterministic understudy for
# away-forts, catch-up, and SOVEREIGN_NO_LLM.
# ---------------------------------------------------------------------------
ACTOR_LOOP_LIVE = True   # D5: where the player can see, the AI wills the dark arcs
BUBBLE_FORT = {"id": None}  # set each tick; suspension applies here only

THREAD_GENESIS_PER_DAY = {1: 0.02, 2: 0.04, 3: 0.05, 4: 0.06, 5: 0.08}
ACTIVE_THREAD_CAP = 3
DARK_THREAD_CAP = 2   # j >= 8 arcs running at once

THREAD_TEMPLATES = {
    "courtship": {
        "j": 4, "weight": 5, "dark": False,
        "beats": [(0, "courtship_glance"), (2, "courtship_token"),
                  (4, "courtship_walk"), (6, "courtship_close")],
    },
    "affair": {
        "j": 8, "weight": 2, "dark": True,
        "beats": [(0, "tryst"), (2, "tryst"), (4, "love_letter"), (6, "tryst")],
    },
    "embezzlement": {
        "j": 7, "weight": 2, "dark": True, "skim": True,
        "beats": [(0, "cook_books"), (5, "cook_books")],
        "span": 9,
    },
    "poison_plot": {
        "j": 9, "weight": 1, "dark": True,
        "beats": [(0, "plot_brood"), (2, "plot_procure"),
                  (4, "plot_rehearse"), (6, "plot_attempt")],
    },
    "feud": {
        "j": 6, "weight": 0, "dark": False,  # follow-up only, never genesis
        "beats": [(0, "insult_beat"), (2, "sabotage_beat")],
        "resolve_at": 4,  # duel or reconciliation, by the pair's hash
    },
    "heresy_trial": {
        # follow-up only (religion epic M12): born when a secret_rite scandal
        # finds an accuser — a = the accused, b = the accuser. Culminates in
        # a verdict (religion_conflict.apply_verdict).
        "j": 8, "weight": 0, "dark": True,
        "beats": [(0, "heresy_denounce"), (2, "heresy_inquiry"),
                  (4, "heresy_trial_beat")],
        "resolve_at": 5,
    },
    "muster_thread": {
        # willed only (war epic M5): born when the player answers the
        # summons. The marshal + a soldier carry the arc across the muster
        # window; the last beat is the column riding out.
        "j": 6, "weight": 0, "dark": False,
        "beats": [(0, "whetstones"), (3, "fletching"),
                  (7, "quartermasters_count"), (14, "muster_in_courtyard"),
                  (20, "farewell_at_the_gate")],
    },
    "homecoming_thread": {
        # willed only (war epic M5): born at demobilization when the
        # player's banners have served. The marshal reads the names.
        "j": 8, "weight": 0, "dark": False,
        "beats": [(0, "reading_of_the_names")],
    },
}

# Romance desire gates, NAMED — they sat as bare literals at each use site,
# which is how the courtship gate and the affair gate quietly stop agreeing
# with each other. (courter's pull, courted's answering pull), -100..100.
COURTSHIP_SPARK = (50, 25)
AFFAIR_SPARK = (60, 45)      # hotter on both sides: an affair costs more to want


def courtship_accept_p(attraction):
    """The courted heart's one acceptance law: p of yes from how drawn they
    are. Used by the seeded culmination here AND as the romance engine's
    deterministic fallback when the date verdict cannot be had — the same
    heart must answer by the same arithmetic wherever it is asked."""
    return max(0.25, min(0.9, attraction / 100 + 0.3))


# ---------------------------------------------------------------------------
# Roster + relations (deterministic casting inputs)
# ---------------------------------------------------------------------------

def _load_roster(conn, fort_id):
    """Fort household with everything casting needs. Sorted by cid so any
    index arithmetic is stable."""
    from db.household_generator import ROLE_CATALOG, role_key_of

    g_date, _m = game_clock(conn)
    out = []
    from db.roster import fort_roster
    for rec in fort_roster(conn, fort_id, exclude_player=True,
                           with_casting=True):
        roles = rec["roles"]
        key = role_key_of(roles)
        rank = ROLE_CATALOG.get(key, {}).get("rank") if key else "family"
        age = 30
        dob = rec["dob"]
        if dob and g_date:
            age = g_date.year - dob.year - (
                (g_date.month, g_date.day) < (dob.month, dob.day))
        out.append({
            "cid": rec["id"], "name": rec["name"], "roles": roles,
            "role_key": key, "rank": rank or "family",
            "gender": rec["gender"],
            "traits": set((rec["visible_traits"] or [])
                          + (rec["hidden_traits"] or [])),
            # `age` above DEFAULTS TO 30 when dob is missing, which is fine for
            # casting and wrong for any gate that turns on being a child — a
            # soul with no birthday would read as a grown woman. Carry the raw
            # dob so a caller that needs certainty (the council's ADULT_AGE
            # rule) can tell "thirty" from "we do not know".
            "is_placeholder": rec["is_placeholder"], "age": age,
            "dob": rec["dob"],
            "bed": rec["bed"], "secret_faith": rec["secret_faith"],
        })
    # Men away with a host (war epic M2b) leave gaps at the table — no
    # casting, no meals, no funerals attended until the banners come home.
    try:
        from db import war_engine
        _away = war_engine.away_cids(conn)
        if _away:
            out = [m for m in out if m["cid"] not in _away]
    except Exception:
        pass
    out.sort(key=lambda m: m["cid"])
    return out


# THE ACTOR LOOP'S ROSTER IN A TOWN OR VILLAGE (Living Towns WP-H, 2026-11-10).
# The owner: "people that came with me will be in the idle engine." A town has no
# household under one roof, so `_load_roster` (fort_roster: souls LOCATED_IN a
# Structure one hop under the place) would hand the loop the townsfolk anchored
# in its buildings - thin souls the lord never met - and miss his own company,
# whose anchor rides ON the settlement node. This is the town's own, small roster:
#   (a) the lord's COMPANY (journey_runtime.last_trip_company, the one store for
#       who rode in with him) whose LIVE location is the settlement or anything
#       in its CONTAINS tree - a companion left behind elsewhere is not here;
#   (b) every WRITTEN soul standing where he stands: the building he is in (its
#       node and its rooms), or the settlement node itself when he is in the
#       street.
# Never a placeholder (thin townsfolk keep their deterministic street life),
# never the dead, never the lord, never a man away with a host. Company first,
# then the rest by id, cut at SETTLEMENT_ROSTER_CAP. The records are exactly
# `_load_roster`'s shape, sorted by cid like it.
SETTLEMENT_ROSTER_CAP = 16


def _load_settlement_roster(conn, settlement_id, locations, player_id=None,
                            cap=SETTLEMENT_ROSTER_CAP, extra=()):
    from db.household_generator import ROLE_CATALOG, role_key_of
    from db.roster import fort_tree_ids

    locations = locations or {}
    if not settlement_id:
        return []
    if player_id is None:
        _p = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                        "RETURN c.id ORDER BY c.id LIMIT 1")
        player_id = _p[0] if _p else None
    tree = fort_tree_ids(conn, settlement_id)
    try:
        from db.journey_runtime import last_trip_company
        import move_engine as _me_sr
        _to, rode = last_trip_company(conn)
        # Only a trip that ENDED HERE makes company (WP-K; the test of
        # tick_engine._street_home_sweep and world_api._lord_company_here): a
        # town soul who rode elsewhere with him last week is at home here.
        if not _to or (_to != settlement_id
                       and _me_sr.outdoor_of(_to) != settlement_id):
            rode = set()
    except Exception:
        rode = set()
    company = sorted(c for c in (rode or ()) if c and c != player_id
                     and locations.get(c) in tree)
    lord_at = locations.get(player_id) if player_id else None
    here = set()
    if lord_at and lord_at in tree:
        if lord_at == settlement_id:
            here = {settlement_id}
        else:
            t_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                         {"id": lord_at})
            struct = lord_at if (t_row and t_row[0] == "Structure") else None
            if struct is None:
                up = _one(conn,
                          "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode "
                          "{id: $id}) WHERE s.type = 'Structure' "
                          "RETURN s.id ORDER BY s.id LIMIT 1", {"id": lord_at})
                struct = up[0] if up else None
            here = {lord_at}
            if struct:
                here.add(struct)
                here |= {r[0] for r in _rows(
                    conn,
                    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                    "(r:LocationNode) RETURN r.id", {"s": struct})}
    near = sorted(c for c, loc in locations.items()
                  if loc in here and c != player_id and c not in company)
    # `extra`: souls the town's loop is ENGAGED with wherever they stand in
    # it - a seeker on a hunt across the town and the soul she hunts, the cast
    # of the town's own talk (idle_engine.town_engaged_ids). After the
    # company, before the rest; the cap still holds.
    from db import idle_engine as _ie_sr
    engaged = sorted(c for c in (extra or ()) if c and c != player_id
                     and c not in company and c not in near
                     and (locations.get(c) in tree
                          or _ie_sr._town_owns_room(conn, settlement_id,
                                                    locations.get(c))))
    ids = company + engaged + near
    if not ids:
        return []
    g_date, _m = game_clock(conn)
    by_id = {}
    for row in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "OPTIONAL MATCH (c)-[:SLEEPS_AT]->(bed:LocationNode) "
            "OPTIONAL MATCH (c)-[:SECRETLY_FOLLOWS]->(sr:ReligionNode) "
            "RETURN c.id, c.name, c.roles, bed.id, c.gender, c.dob, "
            "c.visible_traits, c.hidden_traits, sr.id "
            "ORDER BY c.id, bed.id",
            {"ids": ids}):
        if row[0] in by_id:
            continue          # a second bed row: the first (by id) stands
        roles = list(row[2] or [])
        if "Player" in roles:
            continue
        key = role_key_of(roles)
        rank = ROLE_CATALOG.get(key, {}).get("rank") if key else "family"
        dob = row[5]
        age = 30
        if dob and g_date:
            age = g_date.year - dob.year - (
                (g_date.month, g_date.day) < (dob.month, dob.day))
        by_id[row[0]] = {
            "cid": row[0], "name": row[1], "roles": roles, "role_key": key,
            "rank": rank or "family", "gender": row[4],
            "traits": set((row[6] or []) + (row[7] or [])),
            "is_placeholder": False, "age": age, "dob": dob,
            "bed": row[3], "secret_faith": row[8],
        }
    try:
        from db import war_engine
        _away = war_engine.away_cids(conn)
    except Exception:
        _away = set()
    out = [by_id[c] for c in ids if c in by_id and c not in (_away or ())]
    out = out[:max(0, int(cap))]
    out.sort(key=lambda m: m["cid"])
    return out


_RANK_ORDER = {"family": 5, "officer": 4, "courtier": 3, "skilled": 2,
               "garrison": 2, "low": 1}


def feel_between(conn, x, y):
    """What x feels toward y — the ONE place that knows the order of consultation:
    the STORED edge if the world ever wrote one, else the deterministic baseline
    computed from traits (placeholders carry no edges by design).

    Everything that gates on feelings must come through here. A courtship once
    OPENED on the stored edge and then ENDED on the baseline — two different
    numbers for the same heart, so the arc's answer had nothing to do with the
    arc's beginning.
    """
    from db.household_generator import baseline_relation

    def _score(table):
        row = _one(
            conn,
            f"MATCH (p:Character {{id: $x}})-[r:{table}]->(q:Character {{id: $y}}) RETURN r.score",
            {"x": x, "y": y})
        return row[0] if row else None

    op = _score("OPINION_OF")
    att = _score("ATTRACTION_TO")
    if op is None and att is None:
        base = baseline_relation(conn, x, y)
        return {"opinion": base["opinion"], "attraction": base["attraction"]}
    return {"opinion": op or 0, "attraction": att or 0}


def _pair_relations(conn, a, b):
    """Feelings + facts casting gates need. Stored edges first, deterministic
    baseline where no edge exists (placeholders have none by design)."""

    def _feel(x, y):
        return feel_between(conn, x, y)

    def _married_elsewhere(x, other):
        # A licit bond is a licit bond: marriage OR concubinage (religion
        # epic M7) — bound to a third party makes the pair scandalous;
        # bound to EACH OTHER makes it lawful bedchamber business.
        rows = _rows(
            conn,
            "MATCH (p:Character {id: $x})-[:MARRIED_TO|CONCUBINE_OF]-(s:Character) "
            "RETURN s.id",
            {"x": x})
        return any(r[0] != other for r in rows)

    def _licit(x, y):
        """Are THESE TWO bound to each other — married, or her patron?

        THE SECOND WIFE WHO WAS AN "AFFAIR" (2026-09-03). A lord may now hold
        several wives and concubines at once. `_married_elsewhere` only asks
        whether a soul is bound to ANYONE but the other, so for the lord and
        his lawful SECOND wife it answered True — he is also married to the
        first — and the pair was cast in an affair, with the scandal, the
        rumours and the discovery that go with one. A bond between the two of
        them makes the bed lawful however many others they hold.

        The two tables are asked SEPARATELY: CONCUBINE_OF is created lazily,
        and a world that has never minted one must still get the marriage
        answer rather than an exception.
        """
        for table in ("MARRIED_TO", "CONCUBINE_OF"):
            try:
                if _one(conn,
                        f"MATCH (p:Character {{id: $x}})-[:{table}]-"
                        f"(q:Character {{id: $y}}) RETURN q.id",
                        {"x": x, "y": y}) is not None:
                    return True
            except Exception:
                continue
        return False

    rival = bool(_one(
        conn,
        "MATCH (p:Character {id: $a})-[r:IS_RIVAL]-(q:Character {id: $b}) RETURN r LIMIT 1",
        {"a": a["cid"], "b": b["cid"]}))

    # Lawful with each other: neither is "married elsewhere" as far as THIS
    # pair is concerned, whatever else their household holds.
    licit = _licit(a["cid"], b["cid"])

    return {
        "a_to_b": _feel(a["cid"], b["cid"]),
        "b_to_a": _feel(b["cid"], a["cid"]),
        "rival": rival,
        "licit": licit,
        "a_married_elsewhere": False if licit else _married_elsewhere(a["cid"], b["cid"]),
        "b_married_elsewhere": False if licit else _married_elsewhere(b["cid"], a["cid"]),
        "rank_gap": abs(_RANK_ORDER.get(a["rank"], 2) - _RANK_ORDER.get(b["rank"], 2)),
    }


def _matches(member, sel):
    kind, val = sel
    if kind == "any":
        return True
    if kind == "rank":
        return member["rank"] in val
    if kind == "role":
        return member["role_key"] in val
    return False


def _has_town_kin(conn, cid, fort_id):
    """A kin edge to somebody who does NOT live in this fort (recruits keep
    their family in town)."""
    for table in ("IS_CHILD_OF", "MARRIED_TO", "IS_PARENT_OF"):
        for row in _rows(
            conn,
            f"MATCH (c:Character {{id: $cid}})-[:{table}]-(k:Character)-[:LOCATED_IN]->(home:LocationNode) "
            "RETURN home.id LIMIT 4",
            {"cid": cid},
        ):
            home = row[0]
            inside = _one(
                conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode {id: $hid}) RETURN b.id",
                {"fid": fort_id, "hid": home})
            if home != fort_id and not inside:
                return True
    return False


# ---------------------------------------------------------------------------
# Seeding — the day loop
# ---------------------------------------------------------------------------

def _fort_blob(conn, fort_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": fort_id})
    if row and row[0]:
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            return {}
    return {}


def _write_fort_blob(conn, fort_id, blob):
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": fort_id, "b": json.dumps(blob)})


def _event_exists(conn, ev_id):
    return bool(_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}))


def _is_modern_plot(p):
    """A plot the legacy 20-day facade must never touch: a C2 plot (player's keep), a C4 plot
    (detail c4_plot) or any plt_ id. Legacy th_/thw_ threads stay with the facade exactly as
    they were - else its 20-day timeout would stale the longer-lived modern plots."""
    from db import plot_keep as _pk
    det = (p or {}).get("detail_obj") or {}
    return bool(_pk.is_c2_plot(p) or det.get("c4_plot")
                or str((p or {}).get("id") or "").startswith("plt_"))


def _recent_events(conn, fort_id, since, plots_rows=None):
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.created_date >= $d "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type",
        {"f": fort_id, "d": since})
    if plots_rows is None:
        from db import plots as _plots
        plots_rows = _plots.plots_at_court(conn, fort_id, include_ended=True)
    for p in plots_rows:
        if _is_modern_plot(p) or (p["kind"], p["aim"]) not in _PLOT_PAIR_TO_TKEY:
            continue
        det = p.get("detail_obj") or {}
        if date_of_abs(p["started_min"]) >= since or det.get("gaol") or det.get("sick"):
            rows.append(_plot_to_ev_row(p))
    return rows


def _pick_template(fort_id, day_key, slot):
    total = sum(w for _keys, w in _CLASS_WEIGHTS)
    roll = h01(f"{fort_id}|{day_key}|tmpl|{slot}") * total
    acc = 0
    for keys, w in _CLASS_WEIGHTS:
        acc += w
        if roll < acc:
            idx = int(h01(f"{fort_id}|{day_key}|tmplpick|{slot}") * len(keys))
            return keys[min(idx, len(keys) - 1)]
    return _CLASS_WEIGHTS[0][0][0]


def _cast_beat(conn, fort_id, day, slot, tmpl_key, roster, recent):
    """Deterministically cast a template. Returns (a, b|None) or None."""
    from db import ages
    t = TEMPLATES[tmpl_key]
    day_key = day.isoformat()

    def _ok_a(m):
        if not _matches(m, t["a"]):
            return False
        if t.get("adults") and m["age"] < ages.ROMANCE_MIN:
            return False
        if t.get("trait_any") and not (m["traits"] & t["trait_any"]):
            # a secret faith qualifies where the template says so (M12) —
            # heretics-by-edge keep midnight rites like heretics-by-trait
            if not (t.get("or_secret_faith") and m.get("secret_faith")):
                return False
        if t.get("a_trait_any") and not (m["traits"] & t["a_trait_any"]):
            return False
        if t.get("need_kin") and not _has_town_kin(conn, m["cid"], fort_id):
            return False
        return True

    cands_a = [m for m in roster if _ok_a(m)]
    if not cands_a:
        return None

    recent_pairs = {
        (r[1], r[2], r[3]) for r in recent
        if (day - r[13]).days <= PAIR_COOLDOWN_DAYS
    }

    for attempt in range(6):
        a = cands_a[int(h01(f"{fort_id}|{day_key}|{tmpl_key}|a|{slot}|{attempt}")
                        * len(cands_a)) % len(cands_a)]
        if t["cast"] == "solo":
            if (tmpl_key, a["cid"], "") in recent_pairs:
                continue
            if t.get("trait_any") is None and t.get("a_trait_any") is None:
                pass
            return (a, None)
        cands_b = [m for m in roster
                   if m["cid"] != a["cid"] and _matches(m, t["b"])
                   and (not t.get("adults") or m["age"] >= ages.ROMANCE_MIN)]
        if not cands_b:
            return None
        b = cands_b[int(h01(f"{fort_id}|{day_key}|{tmpl_key}|b|{slot}|{attempt}")
                        * len(cands_b)) % len(cands_b)]
        if (tmpl_key, a["cid"], b["cid"]) in recent_pairs:
            continue
        # THE MINOR FENCE (2026-10-04): the `adults` templates are the
        # romantic beats (a tender moment, a tryst — which consummates). The
        # roster age above defaults a missing birthday to thirty; the pair is
        # asked of the graph (contact_engine.romance_barred) instead.
        if t.get("adults") and _romance_barred(conn, a["cid"], b["cid"]):
            continue
        need = t.get("need")
        if need:
            rel = _pair_relations(conn, a, b)
            if not need(rel, a, b):
                continue
        return (a, b)
    return None


def _room_for_beat(conn, tmpl_key, salt, pools):
    by_role, _chambers = pools
    listed = TEMPLATES[tmpl_key]["rooms"]
    cands = [(role, by_role.get(role)) for role in listed]
    if "loft" in listed and by_role.get("loft"):
        # a beat that may climb to the loft (db/castle_lofts) draws from EVERY listed room the
        # castle has, by the same hash: first-present-wins left a trailing loft dead, and
        # loft-first would put every tryst in it. Only where a loft EXISTS: a loftless castle
        # keeps the list's own priority exactly as before.
        cands = [("room", list(dict.fromkeys(rid for _r, p in cands for rid in (p or []))))]
    for role, pool in cands:
        if pool:
            idx = int(h01(f"{salt}|room") * len(pool))
            rid = pool[min(idx, len(pool) - 1)]
            name_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                            {"id": rid})
            return rid, (name_row[0] if name_row else role)
    # fall back to the hall — a castle always has one
    pool = by_role.get("great_hall") or []
    if pool:
        name_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                        {"id": pool[0]})
        return pool[0], (name_row[0] if name_row else "the hall")
    return None, None


def _create_beat_event(conn, fort_id, ev_id, tmpl_key, a, b, day, pools,
                       thread_id="", at_abs=None, room_id=None):
    """Shared beat factory for standalone slots and thread beats. Everything
    about the beat keys off its deterministic ev_id. a/b are roster-style
    dicts ({cid, name}); b may be None. at_abs pins the start minute exactly
    (funerals are at nine sharp, not somewhere in a window)."""
    from db.schedule_model import CASTLE_MEAL_HOURS

    if _event_exists(conn, ev_id):
        return ev_id
    t = TEMPLATES[tmpl_key]
    if room_id:
        name_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                        {"id": room_id})
        room_name = name_row[0] if name_row and name_row[0] else "the chapel"
    else:
        room_id, room_name = _room_for_beat(conn, tmpl_key, ev_id, pools)
    if not room_id:
        return None

    h0, h1 = t["window"]
    if t.get("meal_hours"):
        hours = sorted(CASTLE_MEAL_HOURS.keys())
        hour = hours[int(h01(f"{ev_id}|h") * len(hours)) % len(hours)]
    else:
        span = max(1, h1 - h0 + 1)
        hour = h0 + int(h01(f"{ev_id}|h") * span) % span
    start_abs = int(at_abs) if at_abs is not None else (
        day.toordinal() * 1440 + hour * 60)

    detail = {
        "cast": {"a": a["cid"], "a_name": a["name"],
                 "b": b["cid"] if b else "", "b_name": b["name"] if b else ""},
        "flags": {},
    }
    if t["discovery"] == "evidence" and "evidence" in t["text"]:
        detail["evidence"] = {"description": t["text"]["evidence"]}

    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_beat',
            fort_id: $fort, room_id: $room, room_name: $room_name,
            subject_id: $subj, target_id: $targ, thread_id: $thread,
            template_key: $tmpl, state: 'scheduled', juiciness: $j,
            is_public: $pub, abs_minute: $abs, duration_min: $dur,
            created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": ev_id,
         "descr": t["text"]["occurrence"],
         "fort": fort_id, "room": room_id, "room_name": room_name or "",
         "subj": a["cid"], "targ": b["cid"] if b else "",
         "thread": thread_id,
         "tmpl": tmpl_key, "j": t["j"], "pub": bool(t["public"]),
         "abs": start_abs, "dur": t["duration"], "day": day,
         "detail": json.dumps(detail)})
    for cid, role in ((a["cid"], "subject"), ((b or {}).get("cid"), "target")):
        if not cid:
            continue
        if not _one(conn,
                    "MATCH (c:Character {id: $c})-[r:CONNECTED_TO_EVENT]->(e:EventNode {id: $e}) RETURN r LIMIT 1",
                    {"c": cid, "e": ev_id}):
            conn.execute(
                "MATCH (c:Character {id: $c}), (e:EventNode {id: $e}) "
                "CREATE (c)-[:CONNECTED_TO_EVENT {role: $role}]->(e)",
                {"c": cid, "e": ev_id, "role": role})

    # Real mail where the story says mail (letters epic M6): the letter
    # from home is an actual letter in the subject's hands — readable,
    # stealable, answerable. Cap-deferred mints degrade to flavor-only.
    if tmpl_key == "letter_from_home":
        try:
            from db import post_engine
            kin = _one(conn,
                       "MATCH (c:Character {id: $id})-"
                       "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
                       "WHERE coalesce(k.is_dead, false) = false "
                       "RETURN k.id LIMIT 1", {"id": a["cid"]})
            if kin:
                # NO CANNED VOICE (user, 2026-11-03): a letter home is the
                # writer's own words, written by the model (word.py draft
                # pass, purpose kin_home). It is minted held and reaches the
                # subject's hand when written; under NO_LLM the plain marker
                # body stands in and it lands at once.
                lid = post_engine.create_letter(
                    conn, kin[0], a["cid"], "", intent="news", signed=True,
                    origin="drama", drama_ev=ev_id,
                    draft={"purpose": "kin_home",
                           "facts": [_kin_bond_fact(conn, kin[0], a["cid"])],
                           "deliver": "hand"})
                if lid:
                    lt = post_engine.load_letter(conn, lid)
                    if not lt.get("draft"):
                        post_engine._give_item(conn, lid, a["cid"])
                        post_engine.set_state(conn, lt, "delivered_hand")
                        post_engine._receive_memory(conn, lt, now_abs(conn))
        except Exception as exc:
            print(f"[drama] letter_from_home mint skipped: {exc}")
    return ev_id


def _seed_day(conn, fort_id, day, tier, roster, pools):
    """Instantiate day K's standalone beats. Pure function of
    (fort, day, roster-as-of-K). Deterministic PKs + check-before-create
    make partial-crash re-runs converge."""
    # ---- THE SEEDER IS SILENT (user rule, 2026-09-03) ----------------
    # "I want the gossip engine gone and the melodrama stuff." Nothing here
    # invents an incident from templates and dice any more. What happens in
    # this world happens because a soul DID it -- the idle engine wills it,
    # a deed is done, someone dies, a crime is witnessed -- and those still
    # mint their own EventNodes elsewhere (sneak_state, deed_engine,
    # death_engine, death_narrative, idle_engine).
    #
    # THE RETURN IS HERE AND NOT AT on_tick/ensure_seeded, DELIBERATELY.
    # Those two also carry council sittings, holy days, advance_states, the
    # drama_seeded_until calendar marker, and _process_pending_hires -- the
    # staff-replacement queue death_engine leans on. Gate them and every
    # castle in the realm empties out permanently and nothing says why.
    return 0

    from db.schedule_model import CASTLE_MEAL_HOURS

    day_key = day.isoformat()
    expect = EVENTS_PER_DAY_BY_TIER.get(tier, 1.0)
    count = int(expect) + (1 if h01(f"{fort_id}|{day_key}|extra") < (expect % 1) else 0)
    if count <= 0:
        return 0

    recent = _recent_events(conn, fort_id, day - timedelta(days=PAIR_COOLDOWN_DAYS + 1))
    # COUNT DRAMA BEATS, NOT EVERY EVENT IN THE WORLD.
    #
    # _recent_events has no type filter, and this cap decides whether the
    # fort gets any story at all. Every other EventNode minter — the deed
    # lane above all, and it is about to be handed to NPCs — was therefore
    # spending drama's budget: forty deeds inside a week and the keep would
    # simply stop having beats, with nothing in any log to say why. "The
    # world went quiet" is a hard bug to find from the outside.
    #
    # Legacy rows carry no type; before the deed lane every EventNode WAS a
    # beat, so a null counts as one.
    active = [r for r in recent
              if r[4] in ("scheduled", "occurred", "rumor")
              and (r[14] is None or r[14] == "drama_beat")]
    if len(active) >= ACTIVE_BEAT_CAP:
        return 0

    made = 0
    for slot in range(count):
        ev_id = f"ev_{fort_id}_{day.toordinal()}_{slot}"
        if _event_exists(conn, ev_id):
            made += 1
            continue
        tmpl_key = _pick_template(fort_id, day_key, slot)
        cast = _cast_beat(conn, fort_id, day, slot, tmpl_key, roster, recent)
        if not cast:
            continue
        a, b = cast
        if _create_beat_event(conn, fort_id, ev_id, tmpl_key, a, b, day, pools):
            made += 1
            recent.append((ev_id, tmpl_key, a["cid"], (b or {}).get("cid", ""),
                           "scheduled", TEMPLATES[tmpl_key]["j"], 0,
                           TEMPLATES[tmpl_key]["duration"], 0,
                           TEMPLATES[tmpl_key]["public"], "", "", "{}", day,
                           "drama_beat"))
    return made


# ---------------------------------------------------------------------------
# Advancing — occurred / witnesses / rumor / scandal / stale
# ---------------------------------------------------------------------------

def mark_event_seen(conn, cid, ev_id, minute=0, source="", distorted=False, *,
                    clear_subject=None):
    """EventNode bookkeeping, NOT knowledge - knowledge is KNOWS_DEED."""
    if clear_subject is not None:
        conn.execute("MATCH (:Character)-[r:KNOWS_RUMOR]->(e:EventNode) "
                     "WHERE e.subject_id = $w DELETE r", {"w": clear_subject})
        bump_pin_epoch()
        return True
    if event_seen(conn, cid, ev_id):
        return False
    conn.execute(
        "MATCH (c:Character {id: $c}), (e:EventNode {id: $e}) "
        "CREATE (c)-[:KNOWS_RUMOR {learned_minute: $t, source: $s, distorted: $d}]->(e)",
        {"c": cid, "e": ev_id, "t": int(minute), "s": source or "", "d": bool(distorted)})
    bump_pin_epoch()
    return True


def event_seen(conn, cid, ev_id=None, *, detail=False, all_events=False,
               thread_id=None):
    """EventNode bookkeeping, NOT knowledge - knowledge is KNOWS_DEED."""
    if thread_id is not None:
        return _rows(
            conn,
            "MATCH (k:Character)-[kr:KNOWS_RUMOR]->(b:EventNode) "
            "WHERE b.type = 'drama_beat' AND b.thread_id = $tid "
            "RETURN k.id, coalesce(kr.source, ''), coalesce(kr.learned_minute, 0) "
            "ORDER BY kr.learned_minute ASC, k.id ASC",
            {"tid": thread_id})
    if all_events:
        return _rows(
            conn,
            "MATCH (c:Character {id: $p})-[r:KNOWS_RUMOR]->(e:EventNode) "
            "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
            "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
            "e.room_id, e.room_name, e.detail, e.created_date, e.type, "
            "r.learned_minute, r.source, r.distorted",
            {"p": cid})
    row = _one(conn,
               "MATCH (c:Character {id: $c})-[r:KNOWS_RUMOR]->(e:EventNode {id: $e}) "
               "RETURN r.learned_minute, r.source, r.distorted",
               {"c": cid, "e": ev_id})
    if detail:
        if row is None:
            return None
        return {"learned_minute": row[0], "source": row[1], "distorted": bool(row[2])}
    return row is not None


def _pin_rumor(conn, cid, ev_id, learned_minute, source="", distorted=False):
    # EventNode bookkeeping, NOT knowledge - knowledge is KNOWS_DEED
    return mark_event_seen(conn, cid, ev_id, learned_minute, source,
                           distorted=distorted)


def _witness_memory(conn, ev, witness, mem_text):
    mem_id = f"mem_{ev['id']}_{witness['cid']}"
    if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mem_id}):
        return
    ev_day = date_of_abs(ev["abs_minute"])
    conn.execute(
        """
        CREATE (m:MemoryNode {id: $id, subjective_summary: $s,
            memory_type: 'long_term', current_date: $d, current_time: $t,
            importance: $imp, emotional_resonance: $res, moments: '', deed_id: ''})
        """,
        {"id": mem_id, "s": mem_text.replace('"', "'"), "d": ev_day,
         "t": ev["abs_minute"] % 1440,
         "imp": min(9, 3 + ev["juiciness"] // 2),
         "res": min(9, 2 + ev["juiciness"])})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)",
                 {"c": witness["cid"], "m": mem_id})
    conn.execute("MATCH (m:MemoryNode {id: $m}), (e:EventNode {id: $e}) "
                 "CREATE (m)-[:REFERS_TO_EVENT]->(e)",
                 {"m": mem_id, "e": ev["id"]})
    for about in (ev["subject_id"], ev["target_id"]):
        if about:
            conn.execute(
                "MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) "
                "CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mem_id, "a": about})
    if ev["room_id"]:
        conn.execute(
            "MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) "
            "CREATE (m)-[:OCCURRED_AT]->(l)", {"m": mem_id, "l": ev["room_id"]})


def render_text(ev, key, name_a=None, name_b=None):
    t = TEMPLATES.get(ev["template_key"])
    if not t:
        # News that is no beat (a war event, word brought to the lord —
        # db/word.py) keeps its told text in detail.text; the rumour list
        # would otherwise show it as a blank line.
        return (ev.get("description", "")
                or (ev.get("detail_obj") or {}).get("text", ""))
    detail = ev.get("detail_obj") or {}
    txt = None
    # Faith-keyed overlays (religion epic, M6): a template may carry
    # {'variants': {'pyre': {'occurrence': ...}, ...}} chosen by the event's
    # detail.rite / detail.rite_style — funerals burn or bury per doctrine.
    style = detail.get("rite") or detail.get("rite_style")
    if style and t.get("variants", {}).get(style, {}).get(key) is not None:
        txt = t["variants"][style][key]
    if txt is None:
        txt = t["text"].get(key)
    if isinstance(txt, list):
        variant = int(h01(f"{ev['id']}|variant") * len(txt)) % len(txt)
        txt = txt[variant]
    if not txt:
        return ev.get("description", "")
    cast = detail.get("cast", {})
    return (txt.replace("{a}", name_a or cast.get("a_name", "someone"))
               .replace("{b}", name_b or cast.get("b_name", "someone"))
               .replace("{feast}", detail.get("feast_name") or "the feast")
               .replace("{room}", ev.get("room_name") or "dark corner"))


def _row_to_ev(row):
    ev = {
        "id": row[0], "template_key": row[1], "subject_id": row[2],
        "target_id": row[3], "state": row[4], "juiciness": row[5],
        "abs_minute": row[6], "duration_min": row[7], "rumor_t0": row[8],
        "is_public": row[9], "room_id": row[10], "room_name": row[11],
        "detail": row[12], "created_date": row[13],
        "type": row[14] if len(row) > 14 else "drama_beat",
    }
    try:
        ev["detail_obj"] = json.loads(ev["detail"]) if ev["detail"] else {}
    except (TypeError, ValueError):
        ev["detail_obj"] = {}
    ev["description"] = TEMPLATES.get(ev["template_key"], {}).get(
        "text", {}).get("occurrence", "")
    return ev


def _save_detail(conn, ev):
    if ev.get("_is_plot"):
        from db import plots as _plots
        _plots.save_detail(conn, ev["id"], ev["detail_obj"])
        return
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev["id"], "d": json.dumps(ev["detail_obj"])})


def _set_state(conn, ev, state, rumor_t0=None):
    ev["state"] = state
    if ev.get("_is_plot"):
        from db import plots as _plots
        pstate = _thread_state_to_plot_state(state)
        ev["_plot_state"] = pstate
        _plots.set_state(conn, ev["id"], pstate)
        bump_pin_epoch()
        return
    if rumor_t0 is not None:
        ev["rumor_t0"] = int(rumor_t0)
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s, e.rumor_t0 = $t",
                     {"id": ev["id"], "s": state, "t": int(rumor_t0)})
    else:
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = $s",
                     {"id": ev["id"], "s": state})
    bump_pin_epoch()


def _process_occurrence(conn, fort_id, ev, roster, pools):
    """The beat's window has passed: pin what is derivable — eyewitnesses,
    their memories, the rumor clock. Pure function of the day."""
    from db.schedule_model import castle_room_target

    t = TEMPLATES.get(ev["template_key"], {})
    end_abs = ev["abs_minute"] + ev["duration_min"]
    participants = {ev["subject_id"], ev["target_id"]} - {""}

    # A tryst is an ACT, not a rumour about one. Whether or not a soul saw it,
    # it happened — and the world must be able to show for it nine months on.
    if ev["template_key"] == "tryst" and len(participants) == 2:
        from db.lifecycle_engine import consummate
        # A tryst of an AFFAIR THREAD is that affair's own bed: its
        # culmination binds the pair as lovers, so it opens no one-night
        # matter (deed reactions P3) that could settle them as a single
        # night first. A lone tryst between two with no tie is one.
        # (_row_to_ev does not carry thread_id: read it for the tryst alone.)
        _th = ev.get("thread_id")
        if _th is None:
            _thr = _one(conn, "MATCH (e:EventNode {id: $id}) "
                              "RETURN coalesce(e.thread_id, '')", {"id": ev["id"]})
            _th = (_thr[0] if _thr else "") or ""
        consummate(conn, ev["subject_id"], ev["target_id"], f"tryst|{ev['id']}",
                   place_id=ev.get("room_id") or "", night=not _th)

    if t.get("discovery") == "evidence":
        # Concealment is real: each morning the rounds MIGHT find it. The
        # first day whose keyed hash says so names the finder; five clean
        # days means it stays hidden — a perfect crime stays 'occurred'.
        finders = [m for m in roster
                   if m["role_key"] in ("chambermaid", "steward", "butler")
                   and m["cid"] not in participants]
        found_offset = None
        if finders:
            for k in range(1, 6):
                if h01(f"{ev['id']}|find|{k}") < 0.4:
                    found_offset = k
                    break
        if found_offset is None:
            _set_state(conn, ev, "occurred")  # rumor_t0 stays 0: hidden
            return
        morning = ((date_of_abs(end_abs) + timedelta(days=found_offset)).toordinal()
                   * 1440 + 7 * 60)
        f = finders[int(h01(f"{ev['id']}|finder") * len(finders)) % len(finders)]
        ev["detail_obj"].setdefault("evidence", {})["found_by"] = f["cid"]
        ev["detail_obj"]["evidence"]["found_minute"] = morning
        _freeze_t0_town(conn, fort_id, ev, list(participants) + [f["cid"]], morning)
        _save_detail(conn, ev)
        _set_state(conn, ev, "occurred", rumor_t0=morning)
        return

    by_role, chambers = pools
    mid_abs = ev["abs_minute"] + ev["duration_min"] // 2
    hour = (mid_abs % 1440) // 60
    day_key = date_of_abs(mid_abs).isoformat()
    notice = NOTICE_PUBLIC if ev["is_public"] else NOTICE_PRIVATE

    # Participants are staged AT the beat; everyone else follows the oracle.
    overrides = {cid: ev["room_id"] for cid in participants}

    # The age each soul had on the beat's day — the same _age_on the live
    # castle pass feeds castle_room_target, so a small child is placed in the
    # nursery here exactly as she was there. From the raw dob, never the
    # roster's `age` (it defaults to 30 when the dob is missing).
    from db.memory_gen import _age_on
    beat_date = date_of_abs(mid_abs)

    # The VAMPIRES the sun keeps indoors by day (R13) — the same pre-fetch of
    # hidden traits the live castle pass (tick_engine) feeds the oracle, so
    # the reconstruction puts them where that pass did.
    vampires = set()
    try:
        from db.vampire import is_vampire as _is_vamp_occ
        _occ_ids = sorted(m["cid"] for m in roster if m["cid"] not in participants)
        if _occ_ids:
            for _vc, _vh in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                        "RETURN c.id, c.hidden_traits ORDER BY c.id",
                                  {"ids": _occ_ids}):
                if _is_vamp_occ(_vh):
                    vampires.add(_vc)
    except Exception as _vx:
        print(f"[drama] vampire pre-fetch skipped: {_vx}")

    _house_cids = set()
    try:
        from db import dungeon as _dg_occ
        _cell_occ = _dg_occ.room_overrides(conn, fort_id) or {}
        if _cell_occ:
            overrides = {**_cell_occ, **overrides}
        _house_cids = set(_dg_occ.house_arrest_cids(conn, fort_id) or ())
    except Exception:
        _house_cids = set()

    witnesses = []
    for m in roster:
        if m["cid"] in participants:
            continue
        room = castle_room_target(m["cid"], m["role_key"], hour, day_key,
                                  by_role, chambers, m["bed"], overrides=overrides,
                                  age=_age_on(m.get("dob"), beat_date),
                                  is_vampire=m["cid"] in vampires,
                                  house_arrest=m["cid"] in _house_cids)
        if room != ev["room_id"]:
            continue
        if h01(f"{m['cid']}|{ev['id']}|notice") >= notice:
            continue
        witnesses.append(m)

    named_memories = 0
    for w in witnesses:
        mark_event_seen(conn, w["cid"], ev["id"], end_abs, "eyewitness")
        if not _one(conn,
                    "MATCH (c:Character {id: $c})-[r:CONNECTED_TO_EVENT]->(e:EventNode {id: $e}) RETURN r LIMIT 1",
                    {"c": w["cid"], "e": ev["id"]}):
            conn.execute(
                "MATCH (c:Character {id: $c}), (e:EventNode {id: $e}) "
                "CREATE (c)-[:CONNECTED_TO_EVENT {role: 'witness'}]->(e)",
                {"c": w["cid"], "e": ev["id"]})
        if not w["is_placeholder"] and named_memories < MAX_WITNESS_MEMORIES:
            mem = "I saw it myself — " + render_text(ev, "occurrence")
            _witness_memory(conn, ev, w, mem)
            named_memories += 1

    ev["detail_obj"]["witness_count"] = len(witnesses)
    if witnesses:
        _freeze_t0_town(conn, fort_id, ev,
                        list(participants) + [w["cid"] for w in witnesses],
                        end_abs)
    _save_detail(conn, ev)
    if witnesses:
        _set_state(conn, ev, "occurred", rumor_t0=end_abs)
    else:
        # Nobody saw. A perfect crime stays 'occurred' — no rumor clock.
        _set_state(conn, ev, "occurred")


def _freeze_t0_town(conn, fort_id, ev, knower_cids, t0):
    """K is frozen at occurred-processing: town-kin-linked staff among the
    participants and eyewitnesses set how fast the walls leak. No circular
    definitions — this number never moves again."""
    k = 0
    kin_carriers = []
    for cid in sorted(set(c for c in knower_cids if c)):
        if _has_town_kin(conn, cid, fort_id):
            k += 1
            kin_carriers.append(cid)
    delay = int(1.5 * 1440 / max(1, min(3, k))) if k else int(3.0 * 1440)
    ev["detail_obj"]["t0_town"] = int(t0 + delay)
    if kin_carriers:
        ev["detail_obj"]["kin_carrier"] = kin_carriers[0]


def m_minutes(j):
    return 1440.0 * max(1.0, min(8.0, 9.0 - 0.8 * j))


def spread(ev, t_abs):
    """Monotonic 0..1 knowledge saturation. 0 before the rumor clock starts;
    curve anchors in detail (information-warfare pins, D4) are honored with
    continuity so nobody ever un-knows."""
    if ev["state"] not in ("occurred", "rumor", "scandal", "resolved"):
        return 0.0
    t0 = ev["rumor_t0"] or 0
    if not t0 or t_abs < t0:
        return 0.0
    m = m_minutes(ev["juiciness"])
    base = 1.0 / (1.0 + math.exp(-((t_abs - t0 - m) / (m / 3.0))))
    anchors = (ev.get("detail_obj") or {}).get("curve") or []
    for a in anchors:  # [{t, s, slope_mult}] in time order
        if t_abs < a["t"]:
            break
        # Continue FROM the anchored value: renormalized sigmoid that equals
        # a["s"] exactly at t = a["t"] and saturates to 1. Anything else
        # would let people un-know at the pin boundary.
        mult = a.get("slope_mult", 1.0)
        scale = m / (3.0 * mult)
        sig = lambda x: 1.0 / (1.0 + math.exp(-x))  # noqa: E731
        s0 = sig(-m / scale)
        s_now = sig((t_abs - a["t"] - m) / scale)
        rem = 1.0 - a["s"]
        base = a["s"] + rem * max(0.0, (s_now - s0) / (1.0 - s0))
    return max(0.0, min(1.0, base))


def t_star(ev, s):
    """Closed-form crossing minute for spread == s (base curve). All derived
    scheduling ('next supper after the scandal breaks') anchors here — never
    the wall clock."""
    if not ev["rumor_t0"]:
        return None
    m = m_minutes(ev["juiciness"])
    return int(ev["rumor_t0"] + m + (m / 3.0) * math.log(s / (1.0 - s)))


_reach_memo = {}  # (cid, fort_id) -> (epoch, tier)


def reach_of(conn, cid, ev, t_abs):
    """How far this rumor's fort carries to this person: 1.0 under the same
    roof · 0.9 for town kin of the staff (after t0_town) · 0.35 same
    settlement · 0.1 same county (t0_town + 2d) · 0.02 beyond. The kin
    channel is the recruitment work paying off."""
    fort_id = ev.get("fort_id") or ""
    if not fort_id:
        return 1.0
    key = (cid, fort_id)
    hit = _reach_memo.get(key)
    if hit and hit[0] == _pin_epoch:
        tier = hit[1]
    else:
        tier = "far"
        if _one(conn,
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                "<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE b.type = 'Structure' "
                "RETURN c.id LIMIT 1", {"f": fort_id, "c": cid}) or _one(
                conn,
                "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
                "RETURN c.id LIMIT 1", {"c": cid, "f": fort_id}):
            tier = "fort"
        else:
            kin_staff = False
            for table in ("IS_CHILD_OF", "MARRIED_TO", "IS_PARENT_OF"):
                for kid, in _rows(conn,
                                  f"MATCH (c:Character {{id: $c}})-[:{table}]-(k:Character) RETURN k.id",
                                  {"c": cid}):
                    if _one(conn,
                            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                            "<-[:LOCATED_IN]-(k:Character {id: $k}) WHERE b.type = 'Structure' "
                            "RETURN k.id LIMIT 1", {"f": fort_id, "k": kid}):
                        kin_staff = True
                        break
                if kin_staff:
                    break
            if kin_staff:
                tier = "kin"
            elif _one(conn,
                      "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}), "
                      "(county)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode)"
                      "<-[:LOCATED_IN]-(c:Character {id: $c}) "
                      "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id LIMIT 1",
                      {"f": fort_id, "c": cid}):
                tier = "county"
        _reach_memo[key] = (_pin_epoch, tier)
        if len(_reach_memo) > 8192:
            _reach_memo.clear()

    if tier == "fort":
        return 1.0
    t0_town = (ev.get("detail_obj") or {}).get("t0_town")
    if tier == "kin":
        return 0.9 if (t0_town and t_abs >= t0_town) else 0.0
    if tier == "county":
        if not t0_town:
            return 0.0
        # The settlement at large hears at t0_town; the county's far corners
        # two days later, and faintly.
        if t_abs >= t0_town + 2 * 1440:
            return 0.1
        return 0.35 if t_abs >= t0_town else 0.0
    return 0.02 if (t0_town and t_abs >= t0_town + 2 * 1440) else 0.0


def knows(conn, cid, ev, t_abs, reach=None):
    """O(1) analytic knowledge with pinned exceptions."""
    if event_seen(conn, cid, ev["id"]):
        return True
    if cid == ev["subject_id"]:
        return False  # knows the FACT, but never a gossip source about themselves
    s = spread(ev, t_abs)
    if cid == ev["target_id"] and s < TARGET_KNOWS_SPREAD:
        return False  # the wife hears last
    if reach is None:
        reach = reach_of(conn, cid, ev, t_abs)
    return h01(f"{cid}|{ev['id']}|knows") < s * reach


def voices_distorted(cid, ev):
    """Which carriers tell the twisted version. A pin's flag wins upstream."""
    return h01(f"{cid}|{ev['id']}|distort") < (0.2 + 0.03 * ev["juiciness"])


def _advance_events_once(conn, fort_id, upto_abs, roster, pools):
    rows = _recent_events(conn, fort_id,
                          date_of_abs(upto_abs) - timedelta(days=STALE_AFTER_DAYS + 1))
    evs = [_row_to_ev(r) for r in rows if r[14] == "drama_beat"]
    evs.sort(key=lambda e: (e["abs_minute"], e["id"]))

    lazy_roster = roster
    lazy_pools = pools
    transitions = 0
    for ev in evs:
        if ev["state"] == "scheduled" and ev["abs_minute"] + ev["duration_min"] <= upto_abs:
            if lazy_roster is None:
                lazy_roster = _load_roster(conn, fort_id)
            if lazy_pools is None:
                from db.schedule_model import build_castle_pools
                lazy_pools = build_castle_pools(conn, fort_id)
            _process_occurrence(conn, fort_id, ev, lazy_roster, lazy_pools)
            if TEMPLATES.get(ev["template_key"], {}).get("discovery") == "evidence":
                _mint_evidence_item(conn, ev)
            if ev["template_key"] == "duel_beat":
                _resolve_duel(conn, ev)
            if ev["template_key"] == "funeral_beat":
                _resolve_funeral(conn, ev)
            if TEMPLATES.get(ev["template_key"], {}).get("ceremony"):
                _resolve_ceremony(conn, ev)
            transitions += 1
        if ev["state"] == "occurred" and ev["rumor_t0"] and upto_abs >= ev["rumor_t0"]:
            _set_state(conn, ev, "rumor")
            # Evidence beats: the finder learns at the rumor clock — and the
            # item physically changes hands.
            found_by = (ev["detail_obj"].get("evidence") or {}).get("found_by")
            if found_by:
                mark_event_seen(conn, found_by, ev["id"], ev["rumor_t0"], "evidence")
                ev["detail_obj"]["evidence"]["found_minute"] = ev["rumor_t0"]
                _save_detail(conn, ev)
                _transfer_evidence_custody(conn, ev, found_by)
            transitions += 1
        if ev["state"] == "rumor" and ev["juiciness"] >= 6:
            ts = t_star(ev, SCANDAL_SPREAD)
            if ts is not None and upto_abs >= ts and not ev["detail_obj"].get(
                    "flags", {}).get("scandal_fired"):
                ev["detail_obj"].setdefault("flags", {})["scandal_fired"] = True
                _save_detail(conn, ev)
                _set_state(conn, ev, "scandal")
                _mutate_edges_for_scandal(conn, ev)
                if lazy_pools is None:
                    from db.schedule_model import build_castle_pools
                    lazy_pools = build_castle_pools(conn, fort_id)
                _confrontation_for_scandal(conn, fort_id, ev, lazy_pools)
                transitions += 1
        if ev["state"] in ("rumor", "scandal"):
            # She told her father: at t0_town, ONE town kin of a carrier is
            # pinned — the leak into town is guaranteed, not probable.
            t0_town = ev["detail_obj"].get("t0_town")
            carrier = ev["detail_obj"].get("kin_carrier")
            if t0_town and carrier and upto_abs >= t0_town and \
                    not ev["detail_obj"].get("flags", {}).get("town_pinned"):
                kin = []
                for table in ("IS_CHILD_OF", "MARRIED_TO", "IS_PARENT_OF"):
                    for kid, in _rows(conn,
                                      f"MATCH (c:Character {{id: $c}})-[:{table}]-(k:Character) RETURN k.id",
                                      {"c": carrier}):
                        inside = _one(conn,
                                      "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                                      "<-[:LOCATED_IN]-(k:Character {id: $k}) "
                                      "WHERE b.type = 'Structure' RETURN k.id",
                                      {"f": fort_id, "k": kid})
                        if not inside:
                            kin.append(kid)
                if kin:
                    mark_event_seen(conn, sorted(kin)[0], ev["id"], t0_town,
                                    source=carrier,
                                    distorted=voices_distorted(carrier, ev))
                ev["detail_obj"].setdefault("flags", {})["town_pinned"] = True
                _save_detail(conn, ev)
                transitions += 1
        if ev["state"] in ("occurred", "rumor", "scandal"):
            if (date_of_abs(upto_abs) - ev["created_date"]).days > STALE_AFTER_DAYS:
                _set_state(conn, ev, "stale")
                transitions += 1
    return transitions


def advance_states(conn, fort_id, upto_abs, roster=None, pools=None):
    """Fire every transition with analytic time ≤ upto_abs, in time order,
    to a fixpoint — a thread exposure may schedule a confrontation whose
    supper has already passed during catch-up, and that beat must land in
    the same call. Idempotent throughout."""
    lazy_pools = pools
    total = 0
    for _round in range(4):
        n = _advance_events_once(conn, fort_id, upto_abs, roster, lazy_pools)
        if lazy_pools is None:
            from db.schedule_model import build_castle_pools
            lazy_pools = build_castle_pools(conn, fort_id)
        n += _advance_threads(conn, fort_id, upto_abs, lazy_pools)
        total += n
        if n == 0:
            break
    return total


# ---------------------------------------------------------------------------
# Consequence library — every hard outcome, all mechanical, all idempotent
# (apply-once flags in detail), none reading the wall clock.
# ---------------------------------------------------------------------------

def _char_row(conn, cid):
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.gold, c.stress, c.health, "
               "c.roles, c.military_strength, c.visible_traits",
               {"id": cid})
    if not row:
        return None
    return {"gold": row[0] or 0, "stress": row[1] or 0, "health": row[2] or 0,
            "roles": row[3] or [], "mil": row[4] or 0, "traits": set(row[5] or [])}


def _set_char(conn, cid, **props):
    sets = ", ".join(f"c.{k} = ${k}" for k in props)
    params = {"id": cid}
    params.update({k: int(v) if isinstance(v, bool) is False and isinstance(v, (int, float)) else v
                   for k, v in props.items()})
    conn.execute(f"MATCH (c:Character {{id: $id}}) SET {sets}", params)


def _bump_edge(conn, frm, to, table, delta):
    row = _one(conn,
               f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
               {"a": frm, "b": to})
    if row:
        new = max(-100, min(100, (row[0] or 0) + delta))
        conn.execute(
            f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) SET r.score = $s",
            {"a": frm, "b": to, "s": new})
    else:
        # ESTEEM_OF carries four properties, none NULL (esteem-flags S2)
        props = ("score: $s, reproach: false, admires: false, rolled: ''"
                 if table == "ESTEEM_OF" else "score: $s")
        conn.execute(
            f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
            f"CREATE (a)-[:{table} {{{props}}}]->(b)",
            {"a": frm, "b": to, "s": max(-100, min(100, delta))})
    bump_pin_epoch()


_BUMP_EDGE_TABLES = frozenset((
    "OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO", "ESTEEM_OF",
))


def bump_edges_batch(conn, items):
    """Batched equivalent of _bump_edge(conn, a, b, table, delta).
    Preserves sequential ±100 clamping per (table, a, b), non-null ESTEEM_OF
    properties, and bumps pin epoch once when any edge is written."""
    by_table = {}
    for item in items or ():
        if not item or len(item) < 4:
            continue
        frm, to, table, delta = item[0], item[1], item[2], item[3]
        if not frm or not to or table not in _BUMP_EDGE_TABLES:
            continue
        by_table.setdefault(table, {}).setdefault((str(frm), str(to)), []).append(int(delta))
    if not by_table:
        return 0
    written = 0
    for table, pairs in by_table.items():
        a_ids = sorted({a for a, _ in pairs})
        b_ids = sorted({b for _, b in pairs})
        existing = {}
        for a, b, sc in _rows(
                conn,
                f"MATCH (a:Character)-[r:{table}]->(b:Character) "
                "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                {"a": a_ids, "b": b_ids}):
            existing.setdefault((a, b), int(sc or 0))
        upd, cre = [], []
        for (a, b), deltas in sorted(pairs.items()):
            if (a, b) in existing:
                s = existing[(a, b)]
                for d in deltas:
                    s = max(-100, min(100, s + d))
                upd.append({"a": a, "b": b, "s": s})
            else:
                s = 0
                for d in deltas:
                    s = max(-100, min(100, s + d))
                cre.append({"a": a, "b": b, "s": s})
        if upd:
            conn.execute(
                f"UNWIND $rows AS r MATCH (a:Character {{id: r.a}})-[e:{table}]->"
                f"(b:Character {{id: r.b}}) SET e.score = r.s",
                {"rows": upd})
            written += len(upd)
        if cre:
            # ESTEEM_OF carries four properties, none NULL (esteem-flags S2)
            props = ("score: r.s, reproach: false, admires: false, rolled: ''"
                     if table == "ESTEEM_OF" else "score: r.s")
            conn.execute(
                f"UNWIND $rows AS r MATCH (a:Character {{id: r.a}}), "
                f"(b:Character {{id: r.b}}) CREATE (a)-[:{table} {{{props}}}]->(b)",
                {"rows": cre})
            written += len(cre)
    if written:
        bump_pin_epoch()
    return written


def _ensure_flag_edge(conn, frm, to, table):
    """Write a flag bond (IS_LOVER, IS_RIVAL) in BOTH directions.

    Flag edges written here are mutual by the time they fire — the existence
    check is undirected, so one stored direction is enough to answer "are they
    lovers?", but every reader that matches directionally used to see the bond
    from one side only. Gen-time one-way crushes never pass through this
    helper; they are seeded straight into the graph and stay one-way by design.
    """
    if not _one(conn,
                f"MATCH (a:Character {{id: $a}})-[r:{table}]-(b:Character {{id: $b}}) RETURN r LIMIT 1",
                {"a": frm, "b": to}):
        for x, y in ((frm, to), (to, frm)):
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{table}]->(b)",
                {"a": x, "b": y})
        # bf1031: a NEW friendship or rivalry is a deed in the Deeds window
        # (world-gen deals these; a bond made in play wrote nothing). Once
        # per pair: life_deeds.bond_begun skips a pair that holds one.
        kind = {"IS_FRIEND": "friendship_begun", "IS_RIVAL": "rivalry_begun",
                "IS_LOVER": "lovers_begun"}.get(table)
        if kind:
            from db import life_deeds
            life_deeds.bond_begun(conn, kind, frm, to)


def _delete_flag_edge(conn, frm, to, table):
    # Kuzu cannot DELETE an undirected rel — sever each direction explicitly.
    for x, y in ((frm, to), (to, frm)):
        conn.execute(
            f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) DELETE r",
            {"a": x, "b": y})


def _spouse_of(conn, cid):
    # ORDER BY keeps the pick deterministic under polygyny (religion M7):
    # jealousy and confrontations stay first-wife business.
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
               "RETURN s.id, s.name ORDER BY s.id LIMIT 1",
               {"id": cid})
    return {"cid": row[0], "name": row[1]} if row else None


def _spouses_of(conn, cid):
    """All spouses, cid-sorted — polygynous households have several."""
    return [{"cid": r[0], "name": r[1]} for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
              "RETURN DISTINCT s.id, s.name ORDER BY s.id", {"id": cid})]


def _fort_lord(conn, fort_id):
    """The lord of the house — highest title seated here (the player counts:
    the steward may skim YOUR treasury)."""
    tier_rank = {"Emperor": 5, "King": 4, "Duke": 3, "Count": 2, "Baron": 1}
    best, best_rank = None, -1
    for query in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) RETURN c.id, c.name",
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' RETURN c.id, c.name",
    ):
        for cid, name in _rows(conn, query, {"fid": fort_id}):
            trow = _one(conn,
                        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                        "RETURN t.tier LIMIT 1", {"id": cid})
            if not trow:
                continue
            rank = tier_rank.get(str(trow[0]), 0)
            if rank > best_rank or (rank == best_rank and best and cid < best["cid"]):
                best, best_rank = {"cid": cid, "name": name}, rank
    return best


def _pools_or_load(conn, fort_id, pools):
    if pools:
        return pools
    from db.schedule_model import build_castle_pools
    return build_castle_pools(conn, fort_id)


def apply_dismissal(conn, fort_id, cid, at_abs, seed_suffix, move_home=True):
    """Strip the post, send them home (kin household in town if recruited),
    queue a deterministic replacement for next morning. move_home=False for
    the gaoled — they serve their term first."""
    from db.household_generator import ROLE_CATALOG, role_key_of

    row = _char_row(conn, cid)
    if not row:
        return
    role_key = role_key_of(row["roles"])
    was_knight = (
        "Household Knight" in (row["roles"] or [])
        or role_key == "household_knight"
    )
    old_home_id = ""
    if was_knight:
        try:
            from db import knights as _kn_pre
            _kn_pre._ensure_home_col(conn)
            hrow = _one(
                conn,
                "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                {"id": cid},
            )
            old_home_id = (hrow[0] if hrow and hrow[0] else "") or ""
        except Exception:
            old_home_id = ""
    spec = ROLE_CATALOG.get(role_key) if role_key else None
    keep = [r for r in row["roles"]
            if r not in ("Household", "Household Knight")
            and (not spec or r != spec["title"])]
    _set_char(conn, cid, roles=keep)
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                 {"id": cid})

    home = None
    if move_home:
        # Home: the first (sorted) kin household outside the fort, else the
        # county's first settlement node.
        for table in ("IS_CHILD_OF", "MARRIED_TO", "IS_PARENT_OF"):
            for hid, in sorted(_rows(
                    conn,
                    f"MATCH (c:Character {{id: $cid}})-[:{table}]-(k:Character)-[:LOCATED_IN]->(h:LocationNode) "
                    "WHERE h.type = 'Structure' RETURN h.id", {"cid": cid})):
                inside = _one(conn,
                              "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode {id: $hid}) RETURN b.id",
                              {"fid": fort_id, "hid": hid})
                if not inside:
                    home = hid
                    break
            if home:
                break
        if not home:
            setts = sorted(r[0] for r in _rows(
                conn,
                "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
                "(county)-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id", {"fid": fort_id}))
            home = setts[0] if setts else fort_id
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": home})

    skip_knight_refill = False
    if was_knight:
        try:
            from db import knights as _knights
            resolved_fort = _knights.fort_of_node(conn, fort_id) if fort_id else None
            home_fort = _knights.fort_of_node(conn, old_home_id) if old_home_id else None
            skip_knight_refill = bool(
                (resolved_fort and _knights.is_player_fort(conn, resolved_fort))
                or (home_fort and _knights.is_player_fort(conn, home_fort))
                or (fort_id and _knights.is_player_fort(conn, fort_id))
            )
            _knights.on_leave(
                conn, cid,
                new_home=(home if (move_home and home and home != fort_id) else None),
                strip_roles=True,
                fort_id=(resolved_fort or home_fort or fort_id),
                was_knight=True,
            )
        except Exception as exc:
            print(f"[drama] dismissal knight cleanup skipped for {cid}: {exc}")

    if role_key and not skip_knight_refill:
        blob = _fort_blob(conn, fort_id)
        queue = blob.setdefault("pending_hire_queue", [])
        entry_seed = f"{fort_id}|hire|{cid}|{seed_suffix}"
        if not any(q.get("seed") == entry_seed for q in queue):
            queue.append({"role": role_key,
                          "day": (date_of_abs(at_abs) + timedelta(days=1)).isoformat(),
                          "seed": entry_seed})
            counts = blob.setdefault("pending_hires", {})
            counts[role_key] = counts.get(role_key, 0) + 1
            _write_fort_blob(conn, fort_id, blob)
    bump_pin_epoch()


def _process_pending_hires(conn, fort_id, day):
    if isinstance(day, _date_cls):
        day_date = day
    elif isinstance(day, int):
        day_date = _date_cls.fromordinal(day)
    elif isinstance(day, str):
        try:
            day_date = _date_cls.fromisoformat(day)
        except ValueError:
            day_date = game_clock(conn)[0] or _date_cls(1066, 1, 1)
    else:
        day_date = game_clock(conn)[0] or _date_cls(1066, 1, 1)
    day_ord = day_date.toordinal()
    day_iso = day_date.isoformat()

    blob = _fort_blob(conn, fort_id)
    queue = blob.get("pending_hire_queue") or []
    from db import ruler_ai as _rai
    is_player = _rai._is_player_fort(conn, fort_id)
    visited_npc = (not is_player) and _rai.fort_is_visited_npc(conn, fort_id, blob)
    target_k = _rai.fort_knights_target(conn, fort_id) if visited_npc else 0
    active_k = _rai.fort_active_knights(conn, fort_id, day_ord) if visited_npc else 0
    if not queue and (not visited_npc or active_k >= target_k):
        return 0

    from db.household_generator import hire_replacement
    knight_hired_today = (blob.get("last_knight_hire_day") == day_iso)
    remaining, hired, dirty = [], 0, False
    counts = blob.setdefault("pending_hires", {})
    for q in queue:
        try:
            due = _date_cls.fromisoformat(q["day"])
        except (KeyError, ValueError):
            dirty = True
            continue
        role_k = q.get("role")
        if role_k == "household_knight":
            if is_player or not visited_npc or active_k >= target_k:
                if counts.get("household_knight", 0) > 0:
                    counts["household_knight"] -= 1
                    if not counts["household_knight"]:
                        counts.pop("household_knight", None)
                dirty = True
                continue
            if due <= day_date and knight_hired_today:
                remaining.append(q)
                continue
        if due <= day_date:
            try:
                hire_replacement(conn, fort_id, role_k, q["seed"],
                                 as_of_date=due)
                hired += 1
                dirty = True
                if counts.get(role_k, 0) > 0:
                    counts[role_k] -= 1
                    if not counts[role_k]:
                        counts.pop(role_k, None)
                if role_k == "household_knight":
                    knight_hired_today = True
                    active_k += 1
                    blob["last_knight_hire_day"] = day_iso
            except Exception as exc:
                print(f"[drama] hire failed ({role_k}): {exc}")
                remaining.append(q)
        else:
            remaining.append(q)

    if visited_npc and not is_player and not knight_hired_today and active_k < target_k:
        seed = f"{fort_id}|hire|household_knight|{day_iso}|{active_k}"
        try:
            hire_replacement(conn, fort_id, "household_knight", seed,
                             as_of_date=day_date)
            hired += 1
            knight_hired_today = True
            active_k += 1
            blob["last_knight_hire_day"] = day_iso
            dirty = True
            for idx, rq in enumerate(remaining):
                if rq.get("role") == "household_knight":
                    remaining.pop(idx)
                    if counts.get("household_knight", 0) > 0:
                        counts["household_knight"] -= 1
                        if not counts["household_knight"]:
                            counts.pop("household_knight", None)
                    break
        except Exception as exc:
            print(f"[drama] knight target hire failed ({fort_id}): {exc}")

    if dirty or hired:
        blob["pending_hire_queue"] = remaining
        _write_fort_blob(conn, fort_id, blob)
    return hired


_GAOL_PICKS = {}   # fort -> {cid: (room, at_abs)}: cells picked, not yet placed


def apply_gaol(conn, fort_id, carrier_ev, cid, at_abs, pools, days=3):
    """A schedule override, NOT a LOCATED_IN move — the prisoner stays in
    every roster query and the player can visit the cell."""
    by_role, _ch = _pools_or_load(conn, fort_id, pools)
    cell = (by_role.get("gaol") or by_role.get("guard_room") or [None])[0]
    if by_role.get("cell"):
        # THE CELL BLOCK (Realm Statecraft 2.4): an empty cell first, a noble
        # never sharing, the gaol passage when every cell is taken - the one
        # rule the escort to the cells keeps (crime_actions.pick_cell). A
        # castle built before the cell block has no "cell" pool and keeps the
        # line above exactly.
        try:
            import tick_engine as _te
            _live = (_te._get_locations() if _te._get_locations else None) or {}
        except Exception:
            _live = {}
        # OPEN_ITEMS L2978: a gaoling picked moments ago is not on the live
        # map until the castle pass places him - overlay this fort's recent
        # picks so two gaolings in one pass never share a cell by accident.
        _live = dict(_live)
        _rec = _GAOL_PICKS.setdefault(fort_id, {})
        for _o, (_rm, _at) in list(_rec.items()):
            if abs(int(at_abs) - _at) > 120:
                _rec.pop(_o, None)
            elif _o != cid:
                _live[_o] = _rm
        from db import crime_actions as _ca
        _pick = _ca.pick_cell(conn, fort_id, cid, _live)
        if _pick:
            cell = _pick[0]
            _rec[cid] = (cell, int(at_abs))
    carrier_ev["detail_obj"]["gaol"] = {
        "cid": cid, "room": cell, "until": int(at_abs + days * 1440)}
    _save_detail(conn, carrier_ev)
    bump_pin_epoch()


def apply_exile(conn, fort_id, cid, at_abs):
    setts = sorted(r[0] for r in _rows(
        conn,
        "MATCH (county:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}), "
        "(county)-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id", {"fid": fort_id}))
    dest = setts[int(h01(f"{cid}|exile") * len(setts)) % len(setts)] if setts else None
    if not dest:
        return
    row = _char_row(conn, cid)
    was_knight = bool(row and "Household Knight" in (row.get("roles") or []))
    if was_knight:
        try:
            from db import knights as _knights
            _knights.on_leave(
                conn, cid, new_home=dest, strip_roles=True,
                fort_id=fort_id, was_knight=True,
            )
        except Exception as exc:
            print(f"[drama] exile knight cleanup skipped for {cid}: {exc}")
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": dest})
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                 {"id": cid})
    bump_pin_epoch()


def apply_gravely_ill(conn, carrier_ev, cid, at_abs, days=5, doomed=False):
    row = _char_row(conn, cid)
    if not row:
        return
    _set_char(conn, cid, stress=min(100, row["stress"] + 20))
    try:
        from db import conditions as _conditions
        doom_day = (date_of_abs(int(at_abs)).toordinal() + int(days)) if doomed else 0
        _conditions.add(
            conn, cid, "poison", 4, int(at_abs),
            source="poison", detail="a sudden violent sickness",
            hp_cost=50, doom_day=doom_day,
        )
    except Exception as exc:
        print(f"[drama] gravely ill condition skipped: {exc}")
    bump_pin_epoch()


def _schedule_followup(conn, fort_id, parent_id, tmpl_key, a, b, at_abs, pools,
                       thread_id=""):
    """A consequence beat, anchored to analytic time — deterministic under
    catch-up because at_abs derives from t*/beat minutes, never the wall
    clock."""
    ev_id = f"evf_{parent_id}_{tmpl_key}"
    day = date_of_abs(at_abs)
    return _create_beat_event(conn, fort_id, ev_id, tmpl_key, a, b, day, pools,
                              thread_id=thread_id)


def _next_supper_after(at_abs):
    d = date_of_abs(at_abs)
    supper = d.toordinal() * 1440 + 17 * 60
    if at_abs >= supper:
        supper += 1440
    return supper


def _resolve_duel(conn, ev):
    """Steel in the yard: resolved through fight.quick(kind='duel_yield').
    Wounds and lawful duel lethality (death_engine.kill) are handled by the
    fight engine (DUEL_DEATH_P in lifecycle_engine is kept defined, unused)."""
    flags = ev["detail_obj"].setdefault("flags", {})
    if flags.get("duel_resolved"):
        return
    a, b = ev["subject_id"], ev["target_id"]
    ra, rb = _char_row(conn, a), _char_row(conn, b)
    if not ra or not rb:
        return

    from db import arms as _arms_duel
    from db import fight as _fight_duel

    wa = _arms_duel.weapon_of(conn, a) or "fists"
    wb = _arms_duel.weapon_of(conn, b) or "fists"
    weapons = {
        a: "sword" if wa == "fists" else wa,
        b: "sword" if wb == "fists" else wb,
    }
    now_min = int((ev.get("abs_minute") or 0) + (ev.get("duration_min") or 0))
    room_id = ev.get("room_id") or (ev.get("detail_obj") or {}).get("room") or ""

    f_res = _fight_duel.quick(
        conn,
        [a],
        [b],
        kind="duel_yield",
        room_id=room_id,
        now_min=now_min,
        aims={a: "hurt", b: "hurt"},
        weapons=weapons,
        events_out=[],
    ) or {}
    if not f_res.get("ok"):
        flags["duel_resolved"] = True
        _save_detail(conn, ev)
        bump_pin_epoch()
        return
    outcome = f_res.get("outcome") or f_res
    fighters = outcome.get("fighters") or {}
    fa = fighters.get(a) or {}
    fb = fighters.get(b) or {}

    a_dead = bool(fa.get("dead"))
    b_dead = bool(fb.get("dead"))
    w_side = outcome.get("winner_side") or ""

    if a_dead and not b_dead:
        winner, loser = b, a
    elif b_dead and not a_dead:
        winner, loser = a, b
    elif w_side == "a":
        winner, loser = a, b
    elif w_side == "b":
        winner, loser = b, a
    else:
        sa = (int(fa.get("sev_dealt", 0)) - int(fa.get("sev_taken", 0)),
              h01(f"{ev['id']}|{a}|steel"))
        sb = (int(fb.get("sev_dealt", 0)) - int(fb.get("sev_taken", 0)),
              h01(f"{ev['id']}|{b}|steel"))
        winner, loser = (a, b) if sa >= sb else (b, a)

    mortal = a_dead or b_dead
    if mortal:
        from db import affect as _aff_duel
        for _dc, _dd in ((a, a_dead), (b, b_dead)):
            if _dc and not _dd:
                _aff_duel.comfort(conn, _dc, "release", now_min=now_min, grudge=True)
        flags["duel_resolved"] = True
        ev["detail_obj"]["outcome"] = {"winner": winner, "loser": loser,
                                       "fled": False, "dead": True}
        _save_detail(conn, ev)
        bump_pin_epoch()
        return

    lrow = _char_row(conn, loser) or (ra if loser == a else rb)
    _set_char(conn, loser, stress=min(100, lrow["stress"] + 20))
    from db import affect as _aff_duel
    for _dc in (a, b):
        if _dc:
            _aff_duel.comfort(conn, _dc, "release", now_min=now_min, grudge=True)
    _ensure_flag_edge(conn, winner, loser, "IS_RIVAL")
    fled = h01(f"{ev['id']}|flee") < 0.2
    if fled:
        fort = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id",
                    {"id": ev["id"]})
        apply_exile(conn, fort[0] if fort else "", loser, now_min)
    flags["duel_resolved"] = True
    ev["detail_obj"]["outcome"] = {"winner": winner, "loser": loser, "fled": fled}
    _save_detail(conn, ev)
    bump_pin_epoch()


def _mutate_edges_for_scandal(conn, ev):
    """One-time edge mutations when a beat crosses into open scandal."""
    tmpl = ev["template_key"]
    a, b = ev["subject_id"], ev["target_id"]
    # An exposed sin costs the sinner piety under their own faith's law
    # (religion epic M10 — doctrine sin_templates).
    try:
        from db import religion_mechanics as _rm
        _rm.on_sin_exposed(conn, ev)
    except Exception:
        pass
    # A secret rite in open scandal finds an accuser (religion epic M12).
    if tmpl == "secret_rite":
        try:
            from db import religion_conflict as _rc
            fort_row = _one(conn, "MATCH (e:EventNode {id: $id}) "
                                  "RETURN e.fort_id", {"id": ev["id"]})
            if fort_row and fort_row[0]:
                _rc.begin_heresy_process(conn, fort_row[0], ev)
        except Exception as exc:
            print(f"[drama] heresy process skipped: {exc}")
    if tmpl in ("tryst", "love_letter") and a and b:
        for lover, other in ((a, b), (b, a)):
            spouse = _spouse_of(conn, lover)
            if spouse and spouse["cid"] != other:
                _ensure_flag_edge(conn, spouse["cid"], other, "IS_RIVAL")
                _bump_edge(conn, spouse["cid"], lover, "OPINION_OF", -40)
                _bump_edge(conn, spouse["cid"], other, "OPINION_OF", -30)
                srow = _char_row(conn, spouse["cid"])
                if srow:
                    _set_char(conn, spouse["cid"],
                              stress=min(100, srow["stress"] + 15))
        if h01(f"{ev['id']}|loversplit") < 0.5:
            _delete_flag_edge(conn, a, b, "IS_LOVER")
            # Past as Deeds D3 (R10): the lovers parted, so their open
            # affair closes and `affair_ended` is minted (the one closer).
            try:
                from db import life_deeds
                life_deeds.close_affair(
                    conn, a, b, int(ev.get("abs_minute") or 0) or now_abs(conn),
                    mint=True)
            except Exception as exc:
                print(f"[drama] affair close skipped: {exc}")
    elif tmpl == "harsh_master" and a and b:
        _bump_edge(conn, b, a, "FEAR_OF", 15)
    elif tmpl in ("meal_quarrel", "insult_beat") and a and b:
        _ensure_flag_edge(conn, a, b, "IS_RIVAL")


def _resolve_funeral(conn, ev):
    """The rites vent grief: every mourner's stress eases, and the chief
    mourner is seen standing well. Flag-guarded, idempotent, no clocks."""
    flags = ev["detail_obj"].setdefault("flags", {})
    if flags.get("funeral_resolved"):
        return
    mourners = [c for c in ev["detail_obj"].get("mourners", [])
                if c and c != ev["subject_id"]]
    chief = ev["target_id"]
    for cid in mourners:
        row = _char_row(conn, cid)
        if row:
            _set_char(conn, cid, stress=max(0, row["stress"] - 5))
        if chief and cid != chief:
            _bump_edge(conn, cid, chief, "OPINION_OF", 2)
    flags["funeral_resolved"] = True
    _save_detail(conn, ev)
    # Past as Deeds D3 (R8): the rite is a deed (rite and mourners from the
    # beat's detail). Flag-guarded above, so once per funeral.
    try:
        from db import life_deeds
        life_deeds.on_funeral(conn, ev)
    except Exception as exc:
        print(f"[drama] funeral deed skipped: {exc}")
    # The player's chronicle, if he was under this roof for the morning.
    try:
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id LIMIT 1")
        ev_fort = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id",
                       {"id": ev["id"]})
        if prow and ev_fort and ev_fort[0]:
            from db.household_generator import _fort_around
            if _fort_around(conn, prow[0]) == ev_fort[0]:
                import player_api
                player_api._write_player_memory(
                    prow[0], render_text(ev, "journal"),
                    loc_id=ev["room_id"] or None,
                    about_id=ev["subject_id"] or None,
                    dedup_key=f"{ev['id']}_funeral")
    except Exception:
        pass  # headless probes run without player_api configured
    try:
        from db import bodies as _bodies
        _end_min = int(ev.get("abs_minute") or 0) + int(ev.get("duration_min") or 0)
        _bodies.bury(conn, ev["subject_id"], _end_min)
    except Exception as exc:
        print(f"[drama] funeral burial skipped: {exc}")
    bump_pin_epoch()


def _provision_feast_revel(conn, fort_id, ev):
    """Gate scheduled feast_revel on live siege + castle barn food/ale (idempotent)."""
    det = ev["detail_obj"] = ev.get("detail_obj") or {}
    flags = det.setdefault("flags", {})
    if det.get("staged_feast"): return False
    if flags.get("feast_checked"): return bool(det.get("lean_observance") or flags.get("lean_observance"))
    fid = fort_id or ((_one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id", {"id": ev["id"]}) or [""])[0] if ev.get("id") else "")
    if not fid: return False
    gd = game_clock(conn)[0]
    day_ord = int((ev.get("abs_minute") or 0) // 1440) or (gd.toordinal() if gd else 0)
    lean = False
    try:
        from db import econ as _econ, econ_catalog as _ec, war_leaguer as _wl
        besieged = bool(day_ord and _wl.besieged_at(conn, fid, day_ord) is not None)
        with _econ.ECON_LOCK:
            est = _econ.load(conn)
            seeded = bool(est.get("seeded_day"))
            if besieged or (seeded and _econ.is_fort_besieged(est, fid)):
                lean = True
            elif seeded:
                need_pd = max(4, len([c for c in (det.get("congregation") or ()) if c]) + 1)
                if _econ.barn_food_pd(est, fid) < need_pd: lean = True
                else:
                    ale_u = _econ.barn_take(est, fid, "ale_cask", 0.25) if _econ.barn_has_ale(est, fid) else 0.0
                    rem_pd = max(0, need_pd - int(round(ale_u * float(_ec.good_food_pd("ale_cask")))))
                    if rem_pd > 0: _econ.barn_eat(est, fid, rem_pd)
                    _econ.sync_larder(conn, est, fid); _econ.save(conn, est)
    except Exception as exc:
        print(f"[drama] feast_revel store check skipped: {exc}")
    flags["feast_checked"] = True
    if lean: det["lean_observance"] = flags["lean_observance"] = True; det["rite"] = "lean"
    _save_detail(conn, ev)
    return lean


def _resolve_feast_crier(conn, fort_id, roster, now_min, exclude=()):
    """Resolve the keep's herald, falling back to seneschal/steward/crier."""
    excl = {c for c in (exclude or ()) if c}
    try:
        from db import herald as _herald
        cid, stand_in, lbl = _herald.resolve_crier(conn, fort_id, now_min=now_min, exclude=excl)
        if cid: return cid, bool(stand_in), (lbl or ("herald" if not stand_in else "steward"))
    except Exception: pass
    cands = [m for m in (roster or ()) if m.get("cid") and m["cid"] not in excl]
    for rk in ("herald", "seneschal", "steward", "chamberlain", "usher", "page", "butler"):
        hit = next((m for m in cands if m.get("role_key") == rk or any(rk in str(r).lower() for r in (m.get("roles") or ()))), None)
        if hit: return hit["cid"], (rk != "herald"), rk
    hit = next((m for m in cands if m.get("rank") == "officer"), None) or (cands[0] if cands else None)
    return (hit["cid"], True, (hit.get("role_key") or "steward")) if hit else ("", False, "")


def stage_hall_feast(conn, fort_id, host_cid, tier, occasion, day_ord, *, guests=None, defiant=False, deed_id=""):
    """Stage a live Great Hall feast gathering: guests + musicians + herald/crier, comfort('feast'), and feast-talk memory."""
    if not conn or not fort_id: return {"ok": False, "reason": "no_fort"}
    ensure_schema(conn)
    g_date, g_time = game_clock(conn)
    d_ord = int(day_ord or (g_date.toordinal() if g_date else 0))
    if d_ord <= 0: return {"ok": False, "reason": "no_clock"}
    day_date, is_today = _date_cls.fromordinal(d_ord), bool(g_date and g_date.toordinal() == d_ord)
    start_abs = abs_of(g_date, g_time) if is_today else (d_ord * 1440 + 16 * 60)
    pid = (_one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0]
    roster = _load_roster(conn, fort_id)
    by_cid = {m["cid"]: m for m in roster if m.get("cid")}
    try:
        from db import dungeon as _dung_f
        held = set(_dung_f.prisoner_cids(conn, list(by_cid) + list(guests or ())) or ())
    except Exception: held = set()
    musicians = [m["cid"] for m in roster if m.get("cid") and m["cid"] != pid and m["cid"] not in held and (
        m.get("role_key") == "musician" or any(w in str(r).lower() for r in (m.get("roles") or ()) for w in ("musician", "minstrel", "bard")))]
    crier_cid, stand_in, crier_role = _resolve_feast_crier(conn, fort_id, roster, start_abs, exclude=({pid, host_cid} | held))
    picked, seen = [], ({pid, host_cid} | held) - {""}
    for c in list(guests or ()) + [m["cid"] for m in sorted(
            roster, key=lambda m: (0 if m.get("rank") in ("family", "officer", "courtier") else 1, m.get("cid") or ""))]:
        if c and c not in seen and len(picked) < (20 if str(occasion or "") == "coronation" else 14): seen.add(c); picked.append(c)
    for c in musicians + ([crier_cid] if crier_cid else []):
        if c and c not in seen: seen.add(c); picked.append(c)
    from db.schedule_model import build_castle_pools
    pools = build_castle_pools(conn, fort_id)
    hall_room = (((pools[0] if pools else None) or {}).get("great_hall") or ((pools[0] if pools else None) or {}).get("dining") or [None])[0]
    _nm = lambda c, d="": (((_one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": c}) or [""])[0]) if c else "") or d
    host_name, occ, tier_s = _nm(host_cid, "The lord"), str(occasion or "feast"), str(tier or "customary")
    feast_name = ("the defiant siege feast" if defiant
                  else "the coronation feast" if occ == "coronation"
                  else "the wedding feast" if occ == "wedding"
                  else f"a {tier_s} feast")
    c_bit = f", announced by {_nm(crier_cid, f'the {crier_role}')} ({crier_role})" if crier_cid else ""
    m_bit = " with musicians at the strings" if musicians else ""
    note = (f"{host_name} held a defiant feast in the Great Hall under siege{c_bit}{m_bit}." if defiant
            else f"{host_name} held {feast_name} in the Great Hall{c_bit}{m_bit}.")
    player_here = bool(pid and host_cid == pid)
    if pid and not player_here:
        try:
            from db.household_generator import _fort_around
            player_here = _fort_around(conn, pid) == fort_id
        except Exception: pass
    ev_id = ""
    if hall_room:
        ev_id = f"evf_{fort_id}_{d_ord}_{'defiant' if defiant else occ.replace(' ', '_')}"
        subj_cid = host_cid if (host_cid and host_cid != pid) else (crier_cid or (picked[0] if picked else ""))
        if subj_cid:
            if not _event_exists(conn, ev_id):
                _create_beat_event(conn, fort_id, ev_id, "feast_revel",
                                   {"cid": subj_cid, "name": by_cid.get(subj_cid, {}).get("name") or _nm(subj_cid, "the steward")},
                                   None, day_date, pools, at_abs=start_abs, room_id=hall_room)
            drow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
            det = json.loads(drow[0] or "{}") if (drow and drow[0]) else {}
            det.update({"congregation": [c for c in picked if c != subj_cid], "host_cid": host_cid or "", "tier": tier_s,
                        "occasion": occ, "defiant": bool(defiant), "staged_feast": True, "secular": occ != "holy_day",
                        "feast_name": feast_name, "musicians": musicians, "crier_cid": crier_cid or "",
                        "crier_role": crier_role or "", "crier_stand_in": bool(stand_in), "note": note})
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.abs_minute = $m", {"id": ev_id, "d": json.dumps(det), "m": int(start_abs)})
            bump_pin_epoch()
            if is_today and player_here:
                try:
                    import mainref, tick_engine as _te_sf
                    lm = mainref.live_main()
                    locs = getattr(lm, "character_locations", None)
                    parley = set(getattr(lm, "active_parley_members", None) or ())
                    trav = set()
                    try:
                        from db.journey_runtime import travelling_cids
                        if getattr(_te_sf, "_conn", None) is conn:
                            trav = set(travelling_cids(_te_sf._load_journeys(hydrate=False)))
                    except Exception: pass
                    if isinstance(locs, dict):
                        for c in picked + ([subj_cid] if subj_cid != pid else []):
                            if c and c != pid and c in locs and c not in held and c not in parley and c not in trav:
                                locs[c] = hall_room
                except Exception: pass
    comforted = 0
    try:
        from db import affect as _aff_sf
        for c in dict.fromkeys(list(picked) + ([host_cid] if host_cid and not (defiant and host_cid == pid) else [])):
            if c and _aff_sf.comfort(conn, c, "feast", now_min=start_abs) is not None: comforted += 1
    except Exception as exc: print(f"[drama] stage_hall_feast comfort skipped: {exc}")
    if crier_cid and is_today and deed_id and player_here:
        try:
            from db import herald as _herald
            if _herald._client() is not None:
                _herald._queue_line(conn, crier_cid, host_cid or pid, fort_id, deed_id, _herald.place_nodes(conn, fort_id), pid)
        except Exception as exc: print(f"[drama] feast herald cry skipped: {exc}")
    if ev_id:
        ev_stub = {"id": ev_id, "abs_minute": start_abs, "juiciness": 3, "subject_id": host_cid or "", "target_id": "", "room_id": hall_room or ""}
        for idx, cid in enumerate(list(dict.fromkeys(([crier_cid] if crier_cid else []) + musicians[:1] + picked))[:6]):
            try:
                mark_event_seen(conn, cid, ev_id, start_abs, "eyewitness")
                if idx < 4: _witness_memory(conn, ev_stub, {"cid": cid}, note)
            except Exception: pass
    if player_here:
        try:
            import player_api
            player_api._write_player_memory(pid, note, loc_id=hall_room or None, about_id=host_cid or None,
                                            dedup_key=f"feast_{fort_id}_{d_ord}_{'defiant' if defiant else occ}")
        except Exception: pass
    return {"ok": True, "event_id": ev_id, "room_id": hall_room or "", "attendees": picked, "musicians": musicians,
            "crier_cid": crier_cid or "", "crier_role": crier_role or "", "crier_stand_in": bool(stand_in),
            "comforted": comforted, "note": note}


def _resolve_ceremony(conn, ev):
    """A rite ends (religion epic, M5): the congregation's burdens ease, the
    officiant is seen standing well, the flock's piety stays warm — and a
    player who stood in the room is rewarded. Flag-guarded, idempotent."""
    flags = ev["detail_obj"].setdefault("flags", {})
    if flags.get("ceremony_resolved"):
        return
    try:
        from db import religion as _religion
    except Exception:
        _religion = None
    from db import affect as _aff_cer
    det = ev.get("detail_obj") or {}
    secular = bool(det.get("secular")
                   or (isinstance(det.get("feast"), dict) and det["feast"].get("secular")))
    staged_feast = bool(det.get("staged_feast"))
    lean = (_provision_feast_revel(conn, "", ev)
            if (ev.get("template_key") == "feast_revel" and not staged_feast)
            else False)
    is_feast = (ev.get("template_key") in ("feast_revel", "blot_ceremony")) and not lean
    end_min = int((ev.get("abs_minute") or 0) + (ev.get("duration_min") or 0))
    congregation = [c for c in det.get("congregation", []) if c]
    officiant = det.get("officiant") or ev["subject_id"]
    if is_feast and not staged_feast and officiant and officiant not in congregation:
        _aff_cer.comfort(conn, officiant, "feast", now_min=end_min)   # the host feasts too
    for cid in congregation:
        if is_feast:
            if not staged_feast:
                _aff_cer.comfort(conn, cid, "feast", now_min=end_min)
        else:
            row = _char_row(conn, cid)
            if row:
                _set_char(conn, cid, stress=max(0, row["stress"] - (2 if lean else 3)))
        if officiant and cid != officiant and not staged_feast:
            _bump_edge(conn, cid, officiant, "OPINION_OF", 1)
        if _religion and not secular:
            try:
                _religion.grant_piety(conn, cid, 2, "rite_attendance")
            except Exception:
                pass
    flags["ceremony_resolved"] = True
    _save_detail(conn, ev)
    # Past as Deeds D3 (R8): a wedding_rite adds its congregation (and the end
    # minute) to the marriage's ONE wedding deed; only feast_revel /
    # blot_ceremony mint a feast, a baptism_rite a naming. Never feast_rite
    # or holy_service. Flag-guarded above, so once per rite.
    if not lean and not staged_feast:
        try:
            from db import life_deeds
            life_deeds.on_ceremony(conn, ev)
        except Exception as exc:
            print(f"[drama] ceremony deed skipped: {exc}")
    if ev.get("template_key") == "vows_rite":
        try:
            from db import religious_vows as _rv_cer
            _rv_cer.resolve_vows_rite(conn, ev["id"], attended=bool(flags.get("player_attended")), day=end_min // 1440)
        except ImportError: pass
        except Exception as exc: print(f"[drama] vows_rite resolve skipped: {exc}")
    if flags.get("player_attended"):
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id ORDER BY p.id LIMIT 1")
        if prow and is_feast and not staged_feast:
            _aff_cer.comfort(conn, prow[0], "feast", now_min=end_min)
        if prow and _religion and not secular:
            try:
                _religion.grant_piety(conn, prow[0], 2, "rite_attendance")
            except Exception:
                pass
        if prow and (not secular or ev.get("template_key") == "feast_revel"):
            try:
                import player_api
                player_api._write_player_memory(
                    prow[0], render_text(ev, "journal"),
                    loc_id=ev["room_id"] or None,
                    about_id=ev["subject_id"] or None,
                    dedup_key=f"{ev['id']}_attended")
            except Exception:
                pass  # headless probes run without player_api configured
    bump_pin_epoch()


def _confrontation_for_scandal(conn, fort_id, ev, pools):
    """A married participant's spouse names them at the next supper after
    the scandal breaks — silently resolved if the player never sees it."""
    a, b = ev["subject_id"], ev["target_id"]
    if ev["template_key"] not in ("tryst", "love_letter") or not (a and b):
        return
    flags = ev["detail_obj"].setdefault("flags", {})
    if flags.get("confrontation_scheduled"):
        return
    for lover, other in ((a, b), (b, a)):
        spouse = _spouse_of(conn, lover)
        if spouse and spouse["cid"] != other:
            ts = t_star(ev, SCANDAL_SPREAD) or (ev["abs_minute"] + ev["duration_min"])
            when = _next_supper_after(ts)
            lname = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                         {"id": lover})
            _schedule_followup(conn, fort_id, ev["id"], "confrontation_beat",
                               spouse,
                               {"cid": lover, "name": lname[0] if lname else "them"},
                               when, pools, thread_id=ev.get("thread_id") or "")
            flags["confrontation_scheduled"] = True
            _save_detail(conn, ev)
            mark_event_seen(conn, spouse["cid"], ev["id"], when, "confrontation")
            return


# ---------------------------------------------------------------------------
# Evidence as real items
# ---------------------------------------------------------------------------

_EVIDENCE_FALLBACK = {
    "tryst": "a lady's favour where none should lie",
    "love_letter": "a letter in a careful hand",
    "secret_rite": "candle stubs no chaplain blessed",
    "cook_books": "a ledger leaf, torn and re-inked",
    "drunk_cellar": "an emptied skin of the lord's wine",
    "plot_procure": "a small blade wrapped in oiled cloth",
}


def _kin_bond_fact(conn, writer, reader):
    """A plain fact for the drafter: how the writer is kin to the reader."""
    if _one(conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->"
                  "(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
            {"a": writer, "b": reader}):
        return "The writer is the reader's parent, writing from home."
    if _one(conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->"
                  "(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
            {"a": reader, "b": writer}):
        return "The writer is the reader's child, writing from home."
    if _one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-"
                  "(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
            {"a": writer, "b": reader}):
        return "The writer is the reader's spouse, writing from home."
    return "The writer is the reader's kin, writing from home."


def _mint_evidence_item(conn, ev):
    evd = ev["detail_obj"].get("evidence")
    if not evd or evd.get("item"):
        return
    # A love letter is a REAL letter (letters epic M6): unsigned, readable,
    # keepable — and it outlives the beat (ltr_ ids escape the tidy sweep).
    if ev.get("template_key") == "love_letter" and ev.get("subject_id") \
            and ev.get("target_id"):
        try:
            from db import post_engine
            item_id = f"ltr_{ev['id']}"
            if not _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id",
                        {"id": item_id}):
                now = now_abs(conn)
                # NO CANNED VOICE (user, 2026-11-03): the lover's words are
                # the model's (word.py draft pass, purpose love). The letter
                # lies in its room only once written ("drafting" until then);
                # under NO_LLM the plain marker body stands in at once.
                _live = not post_engine.no_llm()
                body = "" if _live else post_engine.NO_LLM_MARKER
                blob = {"kind": "letter", "body": body,
                        "sender_cid": ev["subject_id"],
                        "recipient_cid": ev["target_id"],
                        "intent": "affection", "signed": False,
                        "state": "drafting" if _live else "delivered_room",
                        "origin": "drama",
                        "sent_minute": now, "from_place": "", "to_place": "",
                        "reply_to": "", "thread_id": "",
                        "reply_due_minute": 0, "courier_cid": "",
                        "drop_room": ev["room_id"] or "", "read_minute": 0,
                        "returned": False, "drama_ev": ev["id"],
                        "delivered_minute": now}
                if _live:
                    blob["draft"] = {
                        "purpose": "love", "deliver": "room",
                        "facts": ["The writer and the reader are lovers in "
                                  "secret. The letter carries no name and "
                                  "may be found."]}
                conn.execute(
                    "CREATE (i:ItemNode {id: $id, name: 'A folded letter', "
                    "value: 1, bonus: '', blob: $b})",
                    {"id": item_id, "b": json.dumps(blob)})
                # A letter still being written lies nowhere (Argon review
                # 11-03: a blank page was findable); finish_draft lays it
                # in its room once the model has written it.
                if ev["room_id"] and not _live:
                    conn.execute(
                        "MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) "
                        "CREATE (i)-[:ITEM_AT]->(l)",
                        {"i": item_id, "l": ev["room_id"]})
            evd["item"] = item_id
            if not evd.get("description"):
                evd["description"] = _EVIDENCE_FALLBACK["love_letter"]
            _save_detail(conn, ev)
            return
        except Exception as exc:
            print(f"[drama] letter mint fell back to a token: {exc}")
    # An item called "something out of place" tells the finder nothing.
    # Name it from the beat so the pickup carries its own meaning.
    if not evd.get("description"):
        evd["description"] = _EVIDENCE_FALLBACK.get(
            ev.get("template_key"), "a token that belongs to someone's secret")
    item_id = f"itm_{ev['id']}"
    if not _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": item_id}):
        conn.execute(
            "CREATE (i:ItemNode {id: $id, name: $name, value: 1, bonus: ''})",
            {"id": item_id, "name": evd.get("description", "something out of place")[:80]})
        if ev["room_id"]:
            conn.execute(
                "MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) "
                "CREATE (i)-[:ITEM_AT]->(l)", {"i": item_id, "l": ev["room_id"]})
    evd["item"] = item_id
    _save_detail(conn, ev)


def _transfer_evidence_custody(conn, ev, cid):
    evd = ev["detail_obj"].get("evidence")
    if not evd or not evd.get("item") or evd.get("custody"):
        return
    item_id = evd["item"]
    conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r",
                 {"i": item_id})
    if not _one(conn,
                "MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN r LIMIT 1",
                {"c": cid, "i": item_id}):
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": cid, "i": item_id})
    evd["custody"] = cid
    _save_detail(conn, ev)
    bump_pin_epoch()


# ---------------------------------------------------------------------------
# Threads: genesis, daily beats, advancement
# ---------------------------------------------------------------------------

FACADE_PLOT_KEYS = {
    "feud": ("undermine", "feud"),
    "poison_plot": ("kill", "poison"),
}
_PLOT_PAIR_TO_TKEY = {v: k for k, v in FACADE_PLOT_KEYS.items()}


def _plot_state_to_thread_state(pstate):
    if pstate in ("brewing", "ripe"):
        return "active"
    if pstate == "exposed":
        return "exposed"
    if pstate == "succeeded":
        return "culminated"
    return "stale"


def _thread_state_to_plot_state(state):
    if state in ("brewing", "ripe", "exposed", "succeeded", "failed", "abandoned"):
        return state
    return {
        "active": "brewing",
        "exposed": "exposed",
        "culminated": "succeeded",
        "stale": "abandoned",
    }.get(state, "abandoned")


def _plot_to_thread_ev(p):
    tkey = _PLOT_PAIR_TO_TKEY.get((p["kind"], p["aim"]), "poison_plot")
    j = THREAD_TEMPLATES.get(tkey, {}).get("j", 6)
    det_obj = p.get("detail_obj")
    if not isinstance(det_obj, dict):
        try:
            det_obj = json.loads(p.get("detail") or "{}")
        except (TypeError, ValueError):
            det_obj = {}
    return {
        "id": p["id"],
        "template_key": tkey,
        "subject_id": p["leader_id"],
        "target_id": p["target_id"],
        "state": _plot_state_to_thread_state(p["state"]),
        "juiciness": j,
        "abs_minute": p["started_min"],
        "duration_min": 0,
        "rumor_t0": 0,
        "is_public": (p["secrecy"] <= 0),
        "room_id": "",
        "room_name": "",
        "detail": p["detail"],
        "detail_obj": det_obj,
        "created_date": date_of_abs(p["started_min"]),
        "type": "drama_thread",
        "description": "",
        "fort_id": p["court_id"],
        "_is_plot": True,
        "_plot_state": p["state"],
    }


def _plot_to_ev_row(p):
    tkey = _PLOT_PAIR_TO_TKEY.get((p["kind"], p["aim"]), "poison_plot")
    j = THREAD_TEMPLATES.get(tkey, {}).get("j", 6)
    return (
        p["id"],
        tkey,
        p["leader_id"],
        p["target_id"],
        _plot_state_to_thread_state(p["state"]),
        j,
        p["started_min"],
        0,
        0,
        bool(p["secrecy"] <= 0),
        "",
        "",
        p["detail"],
        date_of_abs(p["started_min"]),
        "drama_thread",
    )


def _load_thread_or_plot_ev(conn, thread_id):
    if not thread_id:
        return None
    from db import plot_keep as _pk, plots as _plots
    p = _plots.get_plot(conn, thread_id)
    if p is not None and not _is_modern_plot(p):
        return _plot_to_thread_ev(p)
    row = _one(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type, e.fort_id",
        {"id": thread_id})
    if not row:
        return None
    ev = _row_to_ev(row[:15])
    ev["fort_id"] = row[15] or ""
    return ev


def _load_threads(conn, fort_id):
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_thread' "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type",
        {"f": fort_id})
    out = [_row_to_ev(r) for r in rows]
    seen_ids = {ev["id"] for ev in out}
    from db import plot_keep as _pk, plots as _plots
    for p in _plots.plots_at_court(conn, fort_id, include_ended=True):
        if _is_modern_plot(p):
            continue
        if (p["kind"], p["aim"]) in _PLOT_PAIR_TO_TKEY and p["id"] not in seen_ids:
            out.append(_plot_to_thread_ev(p))
            seen_ids.add(p["id"])
    return out


def _load_thread_beats(conn, thread_id):
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.thread_id = $t AND e.type = 'drama_beat' "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type",
        {"t": thread_id})
    return sorted((_row_to_ev(r) for r in rows), key=lambda e: e["id"])


def _busy_cids(threads):
    busy = set()
    for th in threads:
        if th["state"] == "active":
            busy.add(th["subject_id"])
            busy.add(th["target_id"])
    busy.discard("")
    return busy


def _conscience(conn, cid, poles, day_key):
    """Values resist a deed that betrays them (soul M6).

    A soul who ADMIRES one of `poles` usually cannot bring themselves to
    start the thread — conscience wins ~60% of days. When the deed goes
    ahead ANYWAY, the shame is priced at once (+8 stress through the one
    door): the man who admires Justice and embezzles regardless is the
    better story, and he pays for it every time he begins.

    Returns True when conscience STOPS the deed today.
    """
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.values",
               {"id": cid})
    held = set(row[0] or []) if row else set()
    in_the_way = held & set(poles)
    if not in_the_way:
        return False
    pole = sorted(in_the_way)[0]
    if h01(f"{cid}|{day_key}|conscience|{pole}") < 0.6:
        return True
    try:
        from db import affect
        affect.feel(conn, cid, stress=8,
                    why=f"begins what betrays {pole}", tag="drama/shame")
    except Exception:
        pass
    return False


# THE MINOR FENCE (2026-10-04): the threads that are romance — a courtship, an
# affair. Neither may be BEGUN between a pair with a minor, or a soul of
# unknown age, in it: not seeded by the daily director (_pick_thread_genesis
# skips such a pair; _create_thread refuses it), not willed by an actor
# (create_willed_thread refuses it), not routed to a romance arc
# (romance_engine.begin_arc refuses it). The roster's `age` defaults a missing
# birthday to thirty, so the ROSTER cannot be the age test: the one test is
# contact_engine.romance_barred, which reads the graph.
ROMANTIC_THREADS = frozenset({"courtship", "affair"})


def _romance_barred(conn, a_cid, b_cid):
    """Is romance barred between these two (a minor, or an unknown age)?
    contact_engine.romance_barred, FAIL CLOSED: a read that throws opens
    nothing."""
    try:
        from db import contact_engine as _ce_rb
        return _ce_rb.romance_barred(conn, a_cid, b_cid)
    except Exception as exc:
        print(f"[drama] minor fence failed closed: {exc}")
        return True


def _pick_thread_genesis(conn, fort_id, day, roster, threads, suppress_dark=False):
    """Deterministic understudy for 'what does somebody decide to start
    today' — pressures and traits, not free dice. The actor loop (D5)
    replaces this wherever the player can see."""
    day_key = day.isoformat()
    busy = _busy_cids(threads)
    adults = [m for m in roster if m["age"] >= 16 and m["cid"] not in busy]
    if len(adults) < 2:
        return None

    dark_active = sum(1 for t in threads
                      if t["state"] == "active"
                      and THREAD_TEMPLATES.get(t["template_key"], {}).get("dark"))

    # Grievance pressures: who was wronged by whom in the last week.
    grievances = []
    week_ago = day - timedelta(days=7)
    for r in _recent_events(conn, fort_id, week_ago):
        ev = _row_to_ev(r)
        if ev["type"] != "drama_beat":
            continue
        if ev["template_key"] in ("harsh_master", "meal_quarrel", "petty_quarrel",
                                  "insult_beat", "duel_beat") and ev["target_id"]:
            grievances.append((ev["target_id"], ev["subject_id"]))

    options = []

    # Courtship: sampled attraction pairs.
    for k in range(6):
        i = int(h01(f"{fort_id}|{day_key}|court|a|{k}") * len(adults)) % len(adults)
        j = int(h01(f"{fort_id}|{day_key}|court|b|{k}") * len(adults)) % len(adults)
        if i == j:
            continue
        a, b = adults[i], adults[j]
        if _romance_barred(conn, a["cid"], b["cid"]):
            continue
        rel = _pair_relations(conn, a, b)
        if (rel["a_to_b"]["attraction"] >= COURTSHIP_SPARK[0]
                and rel["b_to_a"]["attraction"] >= COURTSHIP_SPARK[1]
                and not rel["a_married_elsewhere"] and not rel["b_married_elsewhere"]):
            options.append(("courtship", a, b, THREAD_TEMPLATES["courtship"]["weight"]))
            break

    # Affair: a lustful heart and a marriage in the way.
    lustful = [m for m in adults if m["traits"] & {"Lustful", "Adulterer"}]
    for k in range(4):
        if not lustful:
            break
        a = lustful[int(h01(f"{fort_id}|{day_key}|aff|a|{k}") * len(lustful)) % len(lustful)]
        b = adults[int(h01(f"{fort_id}|{day_key}|aff|b|{k}") * len(adults)) % len(adults)]
        if a["cid"] == b["cid"]:
            continue
        if _romance_barred(conn, a["cid"], b["cid"]):
            continue
        rel = _pair_relations(conn, a, b)
        if (rel["a_to_b"]["attraction"] >= AFFAIR_SPARK[0]
                and rel["b_to_a"]["attraction"] >= AFFAIR_SPARK[1]
                and (rel["a_married_elsewhere"] or rel["b_married_elsewhere"])):
            # A soul who ADMIRES Chastity resists the bed that betrays it —
            # and pays shame on the days lust wins anyway (soul M6).
            if _conscience(conn, a["cid"], ("Chaste",), day_key):
                continue
            options.append(("affair", a, b, THREAD_TEMPLATES["affair"]["weight"]))
            break

    # Embezzlement: the wrong hands on the ledgers.
    lord = _fort_lord(conn, fort_id)
    if lord and not any(t["template_key"] == "embezzlement" and t["state"] == "active"
                        for t in threads):
        keepers = [m for m in adults
                   if m["role_key"] in ("steward", "butler", "pantler")
                   and (("Embezzler" in m["traits"])
                        or ({"Greedy", "Deceitful"} <= m["traits"]))]
        if keepers:
            a = keepers[int(h01(f"{fort_id}|{day_key}|emb") * len(keepers)) % len(keepers)]
            if a["cid"] != lord["cid"] and not _conscience(
                    conn, a["cid"], ("Honest", "Just"), day_key):
                options.append(("embezzlement", a, lord,
                                THREAD_TEMPLATES["embezzlement"]["weight"]))

    # Poison: a dark heart and a fresh grievance.
    dark_hearts = {m["cid"]: m for m in adults
                   if m["traits"] & {"Murderer", "Sadistic", "Vengeful"}}
    for wronged, wronger in grievances:
        if wronged in dark_hearts and wronger not in busy:
            target = next((m for m in roster if m["cid"] == wronger), None)
            if target and not _conscience(
                    conn, wronged, ("Compassionate", "Forgiving", "Just"),
                    day_key):
                options.append(("poison_plot", dark_hearts[wronged], target,
                                THREAD_TEMPLATES["poison_plot"]["weight"] + 2))
                break

    if not options:
        return None
    options.sort(key=lambda o: (o[0], o[1]["cid"], o[2]["cid"] if o[2] else ""))
    if dark_active >= DARK_THREAD_CAP:
        options = [o for o in options if not THREAD_TEMPLATES[o[0]].get("dark")]
        if not options:
            return None
    # Where the player can see, only the AI starts the dark arcs — the
    # seeded generator stays the understudy for away-forts and CATCH-UP
    # (suppression is passed in only for TODAY-with-the-player-present, so
    # backfill days replay identically no matter where the player stands).
    if suppress_dark:
        options = [o for o in options if not THREAD_TEMPLATES[o[0]].get("dark")]
        if not options:
            return None
    total = sum(o[3] for o in options)
    roll = h01(f"{fort_id}|{day_key}|genesis_pick") * total
    acc = 0
    for tkey, a, b, w in options:
        acc += w
        if roll < acc:
            return tkey, a, b
    return options[-1][:3]


def _create_thread(conn, fort_id, day, tkey, a, b):
    if tkey in ROMANTIC_THREADS and b and _romance_barred(
            conn, a["cid"], b["cid"]):
        print(f"[drama] {tkey} between {a['name']} and {b['name']} refused: "
              f"a minor (or an unknown age) is party to it")
        return None
    from db import plots as _plots
    th_id = f"th_{fort_id}_{day.toordinal()}_0"
    if _event_exists(conn, th_id) or _plots.get_plot(conn, th_id) is not None:
        return th_id
    tdef = THREAD_TEMPLATES[tkey]
    detail = {
        "cast": {"a": a["cid"], "a_name": a["name"],
                 "b": b["cid"] if b else "", "b_name": b["name"] if b else ""},
        "flags": {}, "skimmed": 0,
    }
    started_min = day.toordinal() * 1440 + 6 * 60
    if tkey in FACADE_PLOT_KEYS:
        pkind, paim = FACADE_PLOT_KEYS[tkey]
        ripe_days = 4 if tkey == "feud" else 6
        pid = _plots.create_plot(
            conn,
            kind=pkind,
            aim=paim,
            leader_id=a["cid"],
            target_id=b["cid"] if b else "",
            court_id=fort_id,
            started_min=started_min,
            ripe_min=started_min + ripe_days * 1440,
            secrecy=0 if tkey == "feud" else 80,
            detail=detail,
            leader_job="poisoner" if tkey == "poison_plot" else "",
            plot_id=th_id,
            record_deed=(tkey != "feud"),
        )
        if pid:
            bump_pin_epoch()
        return pid
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_thread',
            fort_id: $fort, room_id: '', room_name: '',
            subject_id: $subj, target_id: $targ, thread_id: '',
            template_key: $tmpl, state: 'active', juiciness: $j,
            is_public: false, abs_minute: $abs, duration_min: 0,
            created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": th_id, "descr": f"arc:{tkey}", "fort": fort_id,
         "subj": a["cid"], "targ": b["cid"] if b else "",
         "tmpl": tkey, "j": tdef["j"],
         "abs": started_min, "day": day,
         "detail": json.dumps(detail)})
    return th_id


def create_willed_thread(conn, fort_id, tkey, a, b, day):
    """An arc the actor loop DECIDED into being — a pin, never replayed.
    Agency, not exemption: caps and busy-checks still hold."""
    if tkey not in THREAD_TEMPLATES:
        return None
    if tkey in ROMANTIC_THREADS and b and _romance_barred(
            conn, a["cid"], b["cid"]):
        print(f"[drama] willed {tkey} between {a['name']} and {b['name']} "
              f"refused: a minor (or an unknown age) is party to it")
        return None
    threads = _load_threads(conn, fort_id)
    active = [t for t in threads if t["state"] == "active"]
    if len(active) >= ACTIVE_THREAD_CAP:
        return None
    if THREAD_TEMPLATES[tkey].get("dark") and sum(
            1 for t in active if THREAD_TEMPLATES.get(t["template_key"], {}).get("dark")
    ) >= DARK_THREAD_CAP:
        return None
    busy = _busy_cids(threads)
    if a["cid"] in busy or (b and b["cid"] in busy):
        return None
    from db import plots as _plots
    th_id = f"thw_{fort_id}_{a['cid'][:8]}_{day.toordinal()}"
    if _event_exists(conn, th_id) or _plots.get_plot(conn, th_id) is not None:
        return th_id
    tdef = THREAD_TEMPLATES[tkey]
    detail = {
        "cast": {"a": a["cid"], "a_name": a["name"],
                 "b": b["cid"] if b else "", "b_name": b["name"] if b else ""},
        "flags": {"willed": True}, "skimmed": 0,
    }
    started_min = day.toordinal() * 1440 + 6 * 60
    if tkey in FACADE_PLOT_KEYS:
        pkind, paim = FACADE_PLOT_KEYS[tkey]
        ripe_days = 4 if tkey == "feud" else 6
        pid = _plots.create_plot(
            conn,
            kind=pkind,
            aim=paim,
            leader_id=a["cid"],
            target_id=b["cid"] if b else "",
            court_id=fort_id,
            started_min=started_min,
            ripe_min=started_min + ripe_days * 1440,
            secrecy=0 if tkey == "feud" else 80,
            detail=detail,
            leader_job="poisoner" if tkey == "poison_plot" else "",
            plot_id=th_id,
            record_deed=(tkey != "feud"),
        )
        if pid:
            bump_pin_epoch()
        return pid
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_thread',
            fort_id: $fort, room_id: '', room_name: '',
            subject_id: $subj, target_id: $targ, thread_id: '',
            template_key: $tmpl, state: 'active', juiciness: $j,
            is_public: false, abs_minute: $abs, duration_min: 0,
            created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": th_id, "descr": f"arc:{tkey} (willed)", "fort": fort_id,
         "subj": a["cid"], "targ": b["cid"] if b else "",
         "tmpl": tkey, "j": tdef["j"],
         "abs": started_min, "day": day,
         "detail": json.dumps(detail)})
    bump_pin_epoch()
    return th_id


def _thread_beat_plan(th):
    tdef = THREAD_TEMPLATES.get(th["template_key"], {})
    plan = list(tdef.get("beats", []))
    if "resolve_at" in tdef:  # feuds end in steel or a sworn peace
        resolve = "duel_beat" if h01(f"{th['id']}|resolve") < 0.5 else "reconcile_beat"
        plan.append((tdef["resolve_at"], resolve))
    return plan


def _thread_daily(conn, fort_id, day, tier, roster, pools, threads=None,
                  suppress_dark=False):
    """Genesis roll, today's thread beats, and skim ticks — the thread half
    of the day loop."""
    day_key = day.isoformat()
    threads = threads if threads is not None else _load_threads(conn, fort_id)
    active = [t for t in threads if t["state"] == "active"]

    # GENESIS ONLY. This function does TWO jobs and only the first is
    # melodrama: it rolls a NEW thread from THREAD_TEMPLATES, and it advances
    # the beats of threads that already exist. Returning early from the whole
    # function (the first cut of this, 2026-09-03) silenced the invention AND
    # froze every WILLED arc — idle_engine.create_willed_thread would mint a
    # scheme or a courtship that then never moved again, which is the exact
    # lane the user asked to keep. drama_probe caught it: "willed arc
    # progresses through the day loop beats=0".
    if (SEED_NEW_THREADS
            and h01(f"{fort_id}|{day_key}|genesis") < THREAD_GENESIS_PER_DAY.get(tier, 0.04)
            and len(active) < ACTIVE_THREAD_CAP):
        choice = _pick_thread_genesis(conn, fort_id, day, roster, threads,
                                      suppress_dark=suppress_dark)
        if choice:
            tkey, a, b = choice
            # suppress_dark is only ever true for TODAY, in the bubble, with
            # the actor loop live — exactly where romance should be DATES
            # (romance_engine), not a staged beat pantomime. Catch-up days
            # replay with it false, so backfill stays deterministic threads.
            # And only for a pair the player KNOWS at least one of: a
            # stranger couple's love is none of the lord's business and none
            # of the slot's either — they keep the seeded beats.
            routed = False
            if (suppress_dark and tkey in ("courtship", "affair")
                    and not os.environ.get("SOVEREIGN_NO_LLM")):
                try:
                    from db import romance_engine
                    if romance_engine.player_knows_either(
                            conn, a["cid"], b["cid"]):
                        romance_engine.begin_arc(conn, fort_id, a, b,
                                                 abs_of(day, 10 * 60))
                        routed = True
                except Exception as exc:
                    print(f"[drama] romance genesis failed: {exc}")
            if not routed:
                _create_thread(conn, fort_id, day, tkey, a, b)
                threads = _load_threads(conn, fort_id)
                active = [t for t in threads if t["state"] == "active"]

    for th in active:
        genesis = th["created_date"]
        cast_a = {"cid": th["subject_id"],
                  "name": th["detail_obj"].get("cast", {}).get("a_name", "someone")}
        cast_b = ({"cid": th["target_id"],
                   "name": th["detail_obj"].get("cast", {}).get("b_name", "someone")}
                  if th["target_id"] else None)
        cancel_after = th["detail_obj"].get("flags", {}).get("cancel_after")
        for idx, (off, tmpl) in enumerate(_thread_beat_plan(th)):
            if cancel_after is not None and idx > cancel_after:
                continue
            if genesis + timedelta(days=off) == day:
                _create_beat_event(conn, fort_id, f"{th['id']}_b{idx}", tmpl,
                                   cast_a, cast_b, day, pools,
                                   thread_id=th["id"])
                if th.get("_is_plot"):
                    from db import plots as _plots
                    _plots.step_plot(conn, th["id"], day.toordinal() * 1440 + 6 * 60)

        tdef = THREAD_TEMPLATES.get(th["template_key"], {})
        if tdef.get("skim") and th["target_id"] and day >= th["created_date"]:
            flags = th["detail_obj"].setdefault("flags", {})
            key = f"skim_{day_key}"
            if not flags.get(key):
                amt = 2 + int(h01(f"{th['id']}|{day_key}|amt") * 3)
                victim = _char_row(conn, th["target_id"])
                culprit = _char_row(conn, th["subject_id"])
                if victim and culprit:
                    _set_char(conn, th["target_id"], gold=max(0, victim["gold"] - amt))
                    _set_char(conn, th["subject_id"], gold=culprit["gold"] + amt)
                    th["detail_obj"]["skimmed"] = th["detail_obj"].get("skimmed", 0) + amt
                flags[key] = True
                _save_detail(conn, th)


def _thread_exposure(conn, fort_id, th, exposure_min, pools):
    flags = th["detail_obj"].setdefault("flags", {})
    if flags.get("exposure_fired"):
        return
    flags["exposure_fired"] = True
    flags["exposed_at"] = int(exposure_min)
    made = sum(1 for _b in _load_thread_beats(conn, th["id"]))
    flags["cancel_after"] = made - 1 if made else -1
    _save_detail(conn, th)
    _set_state(conn, th, "exposed")

    tkey = th["template_key"]
    a, b = th["subject_id"], th["target_id"]
    if tkey == "affair":
        # The wronged spouse takes it to the hall; edges shift now.
        for lover, other in ((a, b), (b, a)):
            spouse = _spouse_of(conn, lover)
            if spouse and spouse["cid"] != other:
                _ensure_flag_edge(conn, spouse["cid"], other, "IS_RIVAL")
                _bump_edge(conn, spouse["cid"], lover, "OPINION_OF", -40)
                lname = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                             {"id": lover})
                _schedule_followup(conn, fort_id, th["id"], "confrontation_beat",
                                   spouse,
                                   {"cid": lover, "name": lname[0] if lname else "them"},
                                   _next_supper_after(exposure_min), pools,
                                   thread_id=th["id"])
                break
    elif tkey == "embezzlement":
        skimmed = th["detail_obj"].get("skimmed", 0)
        frac = 0.3 + h01(f"{th['id']}|resti") * 0.4
        back = int(skimmed * frac)
        culprit, victim = _char_row(conn, a), _char_row(conn, b)
        if culprit and victim and back:
            _set_char(conn, a, gold=max(0, culprit["gold"] - back))
            _set_char(conn, b, gold=victim["gold"] + back)
        # On the player's own soke the case WAITS for the lord's doom
        # (justice M1) — recovery of the skim is not the doom, so the
        # restitution above stands either way. Elsewhere, summary justice
        # as ever, recorded on the roll (M0).
        if _soke_defers(conn, fort_id, th, exposure_min,
                        {"restitution": int(back)}):
            pass
        else:
            gaoled = h01(f"{th['id']}|gaol") < 0.5
            if gaoled:
                apply_gaol(conn, fort_id, th, a, exposure_min, pools)
            # A prisoner serves their term under this roof; the walk of
            # shame to town happens only if they are NOT in the cells.
            apply_dismissal(conn, fort_id, a, exposure_min, th["id"],
                            move_home=not gaoled)
            _mint_summary_case(conn, fort_id, th, exposure_min,
                               {"gaol": bool(gaoled), "dismissed": True,
                                "restitution": int(back)})
    elif tkey == "poison_plot":
        if _soke_defers(conn, fort_id, th, exposure_min, {}):
            pass
        else:
            apply_gaol(conn, fort_id, th, a, exposure_min, pools)
            apply_dismissal(conn, fort_id, a, exposure_min, th["id"],
                            move_home=False)
            _mint_summary_case(conn, fort_id, th, exposure_min,
                               {"gaol": True, "dismissed": True})
    bump_pin_epoch()


def _soke_defers(conn, fort_id, th, exposure_min, extra_detail):
    """Justice M1: on the player's own soke an exposed wrong becomes an
    OPEN case before the lord instead of summary punishment. Returns True
    when the case was minted open (the caller then skips its own doom)."""
    try:
        from db import justice_engine
        if not justice_engine.player_holds_soke(conn, fort_id):
            return False
        crime = justice_engine.exposure_crime(conn, th)
        if not crime:
            return False
        # The court is the ACCUSED's (court_for, Crimes & Punishment C5a): a
        # commoner steward waits for the lord's weekly moot; a noble plotter
        # is bound over to the shire.
        cid = justice_engine.mint_case(
            conn, th["id"], crime,
            accused_id=th.get("subject_id") or "",
            victim_id=th.get("target_id") or "",
            fort_id=fort_id or "",
            county_id=justice_engine.county_of(conn, fort_id),
            minted_minute=exposure_min,
            detail=dict(extra_detail or {}),
            court=None, state="accused")
        kase = justice_engine.case_of(conn, cid) if cid else None
        if kase and kase["court"] == "shire" and kase["state"] == "accused":
            justice_engine._set_case(conn, cid, state="bound_over")
            justice_engine.bind_over(conn, cid, kase.get("accused_id") or "",
                                     kase.get("accuser_id") or "", exposure_min, bound_by="")
        return True
    except Exception as exc:
        print(f"[justice] soke deferral skipped: {exc}")
        return False


def _mint_summary_case(conn, fort_id, th, exposure_min, summary_doom):
    """The doom book (justice M0): the wrong AND the summary doom already
    spoken both enter the roll."""
    try:
        from db import justice_engine
        justice_engine.mint_from_thread_exposure(
            conn, fort_id, th, exposure_min, summary_doom)
    except Exception as exc:
        print(f"[justice] exposure case skipped: {exc}")


def _thread_culmination(conn, fort_id, th, end_min, pools):
    flags = th["detail_obj"].setdefault("flags", {})
    if flags.get("culmination_fired"):
        return
    flags["culmination_fired"] = True
    flags["culminated"] = True
    _save_detail(conn, th)

    tkey = th["template_key"]
    a, b = th["subject_id"], th["target_id"]
    if tkey == "courtship":
        # The COURTED party's heart decides, read the same way the arc's opening
        # gate read it — the stored edge if one exists, the baseline only where
        # none was ever written. (This once asked the baseline outright, so a
        # sister stored at 89 was answered for by a hypothetical -100.)
        # Where the player can SEE, romance runs as dates instead (the romance
        # engine); this keyed formula is the away-fort/no-LLM understudy, and
        # doubles as the date verdict's deterministic fallback (romance_engine
        # imports it) — one acceptance law, not two.
        from db.lifecycle_engine import consummate
        rel = feel_between(conn, b, a)
        if h01(f"{th['id']}|answer") < courtship_accept_p(rel["attraction"]):
            _ensure_flag_edge(conn, a, b, "IS_LOVER")
            flags["outcome"] = "lovers"
            consummate(conn, a, b, f"courtship|{th['id']}")
        else:
            arow = _char_row(conn, a)
            if arow:
                _set_char(conn, a, stress=min(100, arow["stress"] + 10))
            flags["outcome"] = "rebuffed"
    elif tkey == "affair":
        from db.lifecycle_engine import consummate
        _ensure_flag_edge(conn, a, b, "IS_LOVER")
        flags["outcome"] = "lovers_undiscovered"
        consummate(conn, a, b, f"affair|{th['id']}")
    elif tkey == "embezzlement":
        flags["outcome"] = "got_away_with_it"
    elif tkey == "heresy_trial":
        try:
            from db import religion_conflict
            religion_conflict.heresy_verdict(conn, fort_id, th, end_min, pools)
        except Exception as exc:
            print(f"[drama] heresy verdict failed: {exc}")
            flags["outcome"] = "heresy_moot"
    elif tkey == "poison_plot":
        # Poison looks like illness: the victim collapses either way, but a
        # lethal dose marks the condition's doom_day — conditions.daily kills
        # at expiry with cause 'illness'. The TRUTH stays in this thread
        # (flags.outcome), for whatever investigation comes later (M3).
        lethal = False
        try:
            from db.lifecycle_engine import POISON_LETHAL_P
            lethal = h01(f"{th['id']}|lethal") < POISON_LETHAL_P
        except Exception:
            pass
        apply_gravely_ill(conn, th, b, end_min, doomed=lethal)
        flags["outcome"] = "victim_doomed" if lethal else "victim_stricken"
        # The poisoner carries it: only he knows ('did'); the victim collapses
        # believing it illness. Deed id is the thread's, so a re-run adds none.
        try:
            from db import deeds, life_deeds
            deeds.record(conn, "poison", a, victim_id=b,
                         place_id=life_deeds.location_of(conn, b),
                         minute=int(end_min), deed_id=f"deed_poison_{th['id']}")
        except Exception as exc:
            print(f"[drama] poison deed skipped: {exc}")
    elif tkey == "feud":
        flags["outcome"] = "resolved"
        from db import affect as _aff_feud
        for _fc in (a, b):
            if _fc:
                _aff_feud.comfort(conn, _fc, "release", now_min=int(end_min), grudge=True)
    _save_detail(conn, th)
    _set_state(conn, th, "culminated")


def _advance_threads(conn, fort_id, upto_abs, pools):
    transitions = 0
    for th in _load_threads(conn, fort_id):
        if th["state"] != "active":
            continue
        # A thread that could never stage its beats must not squat the caps.
        if (date_of_abs(upto_abs) - th["created_date"]).days > 20:
            _set_state(conn, th, "stale")
            transitions += 1
            continue
        beats = _load_thread_beats(conn, th["id"])
        tdef = THREAD_TEMPLATES.get(th["template_key"], {})

        # Exposure: any beat gone scandal, or its evidence found.
        exposure_min = None
        if tdef.get("dark"):
            for bev in beats:
                if bev["state"] == "scandal":
                    ts = t_star(bev, SCANDAL_SPREAD) or bev["rumor_t0"]
                    exposure_min = min(exposure_min or ts, ts)
                evd = bev["detail_obj"].get("evidence") or {}
                fm = evd.get("found_minute")
                if fm and evd.get("found_by") and fm <= upto_abs and bev["state"] in (
                        "rumor", "scandal", "occurred"):
                    exposure_min = min(exposure_min or fm, fm)
        if exposure_min and exposure_min <= upto_abs:
            _thread_exposure(conn, fort_id, th, exposure_min, pools)
            transitions += 1
            continue

        # Culmination: the last planned beat has run its course.
        plan = _thread_beat_plan(th)
        last_id = f"{th['id']}_b{len(plan) - 1}"
        last = next((bv for bv in beats if bv["id"] == last_id), None)
        if last and last["state"] in ("occurred", "rumor", "scandal", "resolved", "stale"):
            end_min = last["abs_minute"] + last["duration_min"]
            if end_min <= upto_abs:
                _thread_culmination(conn, fort_id, th, end_min, pools)
                transitions += 1
    return transitions


# ---------------------------------------------------------------------------
# The public entry points
# ---------------------------------------------------------------------------

def ensure_seeded(conn, fort_id, events_out=None, until=None):
    """The day loop: seed(K) then advance through end-of-K, in order — this
    IS catch-up, and a single day's live play is the same loop at finer
    grain. Serialized; marker persisted per day batch.

    `until` (a date before today): seed only the days up to it and leave the
    rest to the next call. The forge passes the eve of the start: it backfills
    the fortnight before the game, and the first tick seeds the first day
    itself, in the live server, where every docket adapter can read the world
    (in the forge's child the justice / sentenced / sanctuary adapters have no
    connection, so a sitting minted there could miss its lead matter)."""
    with _LOCK:
        today, minutes = game_clock(conn)
        if not today:
            return 0
        current_abs = abs_of(today, minutes)
        real_today = today
        if until is not None and until < today:
            today, current_abs = until, abs_of(until, 1439)

        blob = _fort_blob(conn, fort_id)
        marker = blob.get("drama_seeded_until")
        try:
            marker_date = _date_cls.fromisoformat(marker) if marker else None
        except ValueError:
            marker_date = None

        # The window is reckoned from the REAL today, not `until` (Carbon 11-23): the forge's
        # call and the first tick's together seed exactly STALE_AFTER_DAYS days.
        start = real_today - timedelta(days=STALE_AFTER_DAYS - 1)
        if marker_date and marker_date + timedelta(days=1) > start:
            start = marker_date + timedelta(days=1)
        if start > today:
            # Fully seeded — just advance today's states to now.
            advance_states(conn, fort_id, current_abs)
            return 0

        from db.castle_tier import castle_tier
        from db.schedule_model import build_castle_pools
        tier = castle_tier(conn, fort_id)
        pools = build_castle_pools(conn, fort_id)
        if not pools[0]:
            return 0  # no plan-built rooms yet; the castle materializes first

        made = 0
        day = start
        try:
            from db.world_start import START_DATE as _world_start  # a leaf: never world-gen
        except Exception:
            _world_start = None
        while day <= today:
            # NO SITTING BEFORE THE WORLD BEGAN (bug inbox 11-23, report 20261123-165045: a new
            # game's first message took 9.4 s). The 14-day backfill of a fort never seeded
            # reaches days before 1066-01-01; the council and the moot of those days are empty
            # sittings (nothing heard, closed unattended, no memory or word), ~1 s each. The
            # drama beats, holy days, feasts and hires of those days ARE history and stay.
            pre_start = bool(_world_start and day < _world_start)
            # THE day-loop invariant: yesterday's remainder settles first (a
            # daily 09:00 tick leaves the evening unprocessed — its beats,
            # culminations and hires must land BEFORE today decides
            # anything), then hires, then the day seeds against the
            # post-consequence roster, then the day advances. Live play and
            # catch-up are the same loop at different grain.
            advance_states(conn, fort_id, abs_of(day, 0) - 1, pools=pools)
            _process_pending_hires(conn, fort_id, day)
            roster = _load_roster(conn, fort_id)  # roster as of that day
            made += _seed_day(conn, fort_id, day, tier, roster, pools)
            try:
                from db import religion_ceremonies
                _hm = religion_ceremonies.seed_holy_day(
                    conn, fort_id, day, roster, pools)
                made += _hm
                if _hm:
                    _fr = _one(conn,
                               "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key, "
                               "e.subject_id, e.target_id, e.state, e.juiciness, e.abs_minute, "
                               "e.duration_min, e.rumor_t0, e.is_public, e.room_id, e.room_name, "
                               "e.detail, e.created_date, e.type",
                               {"id": f"evh_{fort_id}_{day.toordinal()}_feast_revel"})
                    if _fr:
                        _provision_feast_revel(conn, fort_id, _row_to_ev(_fr))
            except Exception as exc:
                print(f"[drama] holy-day seed failed for {fort_id}: {exc}")
            try:
                # The council sits three days a week. Same hook, same shape and
                # the same weekday convention as the holy service above — which
                # is deliberate: they are the two standing appointments in a
                # castle's week and they must be measured off the same calendar
                # or they will drift past each other.
                from db import council_session
                if not pre_start and council_session.seed_day(conn, fort_id, day):
                    made += 1
            except Exception as exc:
                print(f"[drama] council seed failed for {fort_id}: {exc}")
            try:
                # The lord's moot sits once a week (council_session.MOOT_DAYS),
                # at a fort that is a lord's county seat - the player's and the
                # NPC lords' alike (moot_session.seed_day checks the seat).
                from db import moot_session
                if not pre_start and moot_session.seed_day(conn, fort_id, day):
                    made += 1
            except Exception as exc:
                print(f"[drama] moot seed failed for {fort_id}: {exc}")
            try:
                from db import war_engine
                made += war_engine.seed_war_talk(
                    conn, fort_id, day, roster, pools)
            except Exception as exc:
                print(f"[drama] war-talk seed failed for {fort_id}: {exc}")
            try:
                from db import war_leaguer
                made += war_leaguer.seed_leaguer_talk(
                    conn, fort_id, day, roster, pools)
            except Exception as exc:
                print(f"[drama] leaguer seed failed for {fort_id}: {exc}")
            try:
                from db import war_engine as _we10
                made += _we10.seed_veterans_tale(
                    conn, fort_id, day, roster, pools)
            except Exception as exc:
                print(f"[drama] veterans seed failed for {fort_id}: {exc}")
            suppress = (ACTOR_LOOP_LIVE and day == today
                        and BUBBLE_FORT["id"] == fort_id)
            _thread_daily(conn, fort_id, day, tier, roster, pools,
                          suppress_dark=suppress)
            end_abs = (abs_of(day, 1439) if day < today else current_abs)
            advance_states(conn, fort_id, end_abs, roster=roster, pools=pools)
            blob = _fort_blob(conn, fort_id)
            blob["drama_seeded_until"] = day.isoformat()
            _write_fort_blob(conn, fort_id, blob)
            day += timedelta(days=1)
        return made


def on_tick(conn, fort_id, events_out=None):
    """Called from the tick's fortification branch, before movement."""
    try:
        ensure_seeded(conn, fort_id, events_out)
    except Exception as exc:
        print(f"[drama] ensure_seeded failed for {fort_id}: {exc}")
    try:
        # THE COUNCIL IS CALLED HALF AN HOUR EARLY, AND WALKS. This must run
        # every tick, not only on the day the sitting is seeded: the summons is
        # a clock event (CALL_LEAD_MIN before the hour), and the whole reason
        # the table can walk at all is that the minutes between the call and
        # the hour are real minutes in which _advance_gotos steps them.
        from db import council_session
        council_session.on_tick(conn, fort_id)
    except Exception as exc:
        print(f"[drama] council summons failed for {fort_id}: {exc}")
    try:
        # The lord's appointments are called the same way: CALL_LEAD_MIN
        # before the hour, on the clock (db/appointment_engine.py).
        from db import appointment_engine
        appointment_engine.call_due(conn, now_abs(conn))
    except Exception as exc:
        print(f"[drama] appointment call failed for {fort_id}: {exc}")
    try:
        from db import knights_make
        knights_make.ceremony_tick(conn, now_abs(conn))
    except Exception as exc:
        print(f"[drama] knights ceremony tick failed for {fort_id}: {exc}")
    try:
        # A visit's guest on his leaving day seeks the lord to take his leave
        # (db/visits.py farewell_tick; a no-op unless a visit is 'leaving').
        from db import visits
        visits.farewell_tick(conn, fort_id, now_abs(conn), events_out)
    except Exception as exc:
        print(f"[drama] visit farewell tick failed for {fort_id}: {exc}")
    try:
        from db import death_narrative as _dn_fb
        _t_fb = now_abs(conn)
        for _eid_fb, _subj_fb, _rid_fb, _abs_fb, _dur_fb in _rows(
                conn,
                "MATCH (e:EventNode) WHERE e.fort_id = $f AND e.type = 'drama_beat' "
                "AND e.template_key = 'funeral_beat' AND e.state = 'scheduled' "
                "RETURN e.id, e.subject_id, coalesce(e.room_id, ''), coalesce(e.abs_minute, 0), coalesce(e.duration_min, 60) ORDER BY e.id",
                {"f": str(fort_id)}):
            _am_fb, _dm_fb = int(_abs_fb or 0), int(_dur_fb or 60)
            if (_am_fb - 30) <= _t_fb < (_am_fb + _dm_fb):
                _dn_fb.stage_funeral_for_beat(conn, {"id": _eid_fb, "subject_id": _subj_fb, "room_id": _rid_fb, "fort_id": fort_id, "abs_minute": _am_fb}, _t_fb)
    except Exception as exc:
        print(f"[drama] funeral bier stage skipped for {fort_id}: {exc}")
    try:
        # The lord's moot: the unattended sitting closed, the court called
        # CALL_LEAD_MIN before the hour, the hall turned out before it.
        from db import moot_session
        moot_session.on_tick(conn, fort_id)
    except Exception as exc:
        print(f"[drama] moot hook failed for {fort_id}: {exc}")
    try:
        # C7: the household's souls summoned to the shire / church court go
        # out at dawn and come home at dusk (db/shire_session.py).
        from db import shire_session
        shire_session.on_tick(conn, fort_id)
    except Exception as exc:
        print(f"[drama] shire hook failed for {fort_id}: {exc}")
    try:
        # C9: the stocks open on the clock and the dawn's rope is done on the
        # green the minute it is due (db/punishments.py; the daily pass
        # catches whatever a long jump skipped).
        from db import punishments
        punishments.on_tick(conn, fort_id)
    except Exception as exc:
        print(f"[drama] punishments hook failed for {fort_id}: {exc}")
    try:
        _sweep_stale_evidence(conn)
    except Exception as exc:
        print(f"[drama] evidence sweep failed: {exc}")
    try:
        _mark_player_attendance(conn, fort_id)
    except Exception as exc:
        print(f"[drama] attendance sweep failed: {exc}")
    try: _tick_chapel_confession(conn, fort_id, events_out=events_out)
    except Exception as exc: print(f"[drama] chapel confession beat failed: {exc}")


_confess_beat_sweep: dict[str, int] = {}


def _tick_chapel_confession(conn, fort_id, events_out=None, locations=None):
    t = now_abs(conn)
    if t - _confess_beat_sweep.get(fort_id, -10**9) < 120: return None
    _confess_beat_sweep[fort_id] = t
    try:
        from db import confession as _cf_bt
        from db.schedule_model import build_castle_pools
    except ImportError: return None
    by_role, _chambers = build_castle_pools(conn, fort_id)
    chapels = (by_role or {}).get("chapel") or []
    if not chapels: return None
    locs = _cf_bt._live_locations(locations)
    beat = _cf_bt.chapel_confession_beat(conn, chapels[0], t // 1440, hour=(t % 1440) // 60, locations=locs)
    if beat and beat.get("ok") and beat.get("narration") and isinstance(events_out, list):
        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        pid = str(prow[0]) if prow and prow[0] else ""
        if pid and _cf_bt._char_loc(conn, pid, locations=locs) == chapels[0]:
            events_out.append(beat["narration"])
    return beat


_attendance_sweep = {"last": -10**9}


def _mark_player_attendance(conn, fort_id):
    """If the player is standing in a live ceremony's room, flag the beat —
    _resolve_ceremony rewards it at expiry. Reads main's live room mirror;
    headless runs (no mirror) simply never flag."""
    t = now_abs(conn)
    if t - _attendance_sweep["last"] < 5:
        return
    _attendance_sweep["last"] = t
    import mainref
    m = mainref.live_main()
    locs = getattr(m, "character_locations", None) if m else None
    if not locs:
        return
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    proom = locs.get(prow[0]) if prow else None
    if not proom:
        return
    for row in _recent_events(conn, fort_id, date_of_abs(t) - timedelta(days=1)):
        ev = _row_to_ev(row)
        if ev["type"] != "drama_beat" or ev["state"] != "scheduled":
            continue
        if not TEMPLATES.get(ev["template_key"], {}).get("ceremony"):
            continue
        if not (ev["abs_minute"] <= t < ev["abs_minute"] + ev["duration_min"]):
            continue
        flags = ev["detail_obj"].setdefault("flags", {})
        if ev["room_id"] == proom and not flags.get("player_attended"):
            flags["player_attended"] = True
            _save_detail(conn, ev)


_evidence_sweep = {"last": -10**9}


def _sweep_stale_evidence(conn, max_age_min=2880):
    """Servants tidy: loose, unclaimed evidence vanishes after ~2 days.
    Without this the floors slowly carpet themselves in glints — a castle
    of a hundred souls does not leave tokens lying for weeks."""
    t = now_abs(conn)
    if t - _evidence_sweep["last"] < 360:  # sweep a few times a day
        return
    _evidence_sweep["last"] = t
    rows = _rows(conn,
                 "MATCH (i:ItemNode)-[:ITEM_AT]->(:LocationNode) "
                 "WHERE i.id STARTS WITH 'itm_' RETURN i.id")
    for (item_id,) in rows:
        ev_id = item_id[len("itm_"):]
        row = _one(conn,
                   "MATCH (e:EventNode {id: $id}) RETURN e.abs_minute, e.state",
                   {"id": ev_id})
        if row and row[0] is not None and t - int(row[0]) < max_age_min \
                and row[1] not in ("stale",):
            continue
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r",
                     {"i": item_id})
        conn.execute("MATCH (i:ItemNode {id: $i}) WHERE NOT EXISTS "
                     "{ MATCH (:Character)-[:OWNS_ITEM]->(i) } DETACH DELETE i",
                     {"i": item_id})


def live_overrides(conn, fort_id):
    """{cid: room_id} for everyone the story is holding somewhere right now:
    beat participants staged at their scene, prisoners in the gaol, the
    gravely ill in their beds. Consumed by _castle_pass and the oracle
    alike — what you see is what the engine swears happened."""
    t = now_abs(conn)
    out = {}
    try:
        from db import conditions as _conditions
        out.update(_conditions.bed_pins(conn, fort_id) or {})
    except Exception:
        pass
    from db import plots as _plots
    plots_rows = _plots.plots_at_court(conn, fort_id, include_ended=True)
    for p in plots_rows:
        det = p.get("detail_obj") or {}
        for key in ("gaol", "sick"):
            rec = det.get(key)
            if rec and rec.get("cid") and rec.get("until", 0) > t and rec.get("room"):
                out[rec["cid"]] = rec["room"]
    for row in _recent_events(conn, fort_id,
                              date_of_abs(t) - timedelta(days=STALE_AFTER_DAYS + 1),
                              plots_rows=plots_rows):
        ev = _row_to_ev(row)
        det = ev["detail_obj"]
        for key in ("gaol", "sick"):
            rec = det.get(key)
            if rec and rec.get("cid") and rec.get("until", 0) > t and rec.get("room"):
                out[rec["cid"]] = rec["room"]
        vig = det.get("vigil")
        if vig and vig.get("cid") and ev["state"] in ("scheduled", "gathering", "open") \
                and int(vig.get("start", 0) or 0) <= t < int(vig.get("until", 0) or 0) \
                and vig.get("room"):
            out[vig["cid"]] = vig["room"]
        if ev["type"] != "drama_beat" or ev["state"] != "scheduled":
            continue
        if ev["abs_minute"] <= t < ev["abs_minute"] + ev["duration_min"]:
            tmpl = TEMPLATES.get(ev["template_key"], {})
            if ev["template_key"] == "funeral_beat":
                # The house gathers at the rites; the subject is the DEAD and
                # is never staged, and the player is never pinned by a beat.
                for cid in ev["detail_obj"].get("mourners", []):
                    if cid and cid != ev["subject_id"]:
                        out[cid] = ev["room_id"]
                continue
            if tmpl.get("ceremony"):
                # Rites stage their whole congregation; the subject is the
                # LIVING officiant (unlike funerals) and stands at the altar.
                # The player is never listed — the seeder guarantees it.
                for cid in ev["detail_obj"].get("congregation", []):
                    if cid:
                        out[cid] = ev["room_id"]
                if ev["subject_id"]:
                    out[ev["subject_id"]] = ev["room_id"]
                if ev["template_key"] == "baptism_rite":
                    _pr = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
                    _b_pid = _pr.get_next()[0] if _pr.has_next() else ""
                    if _b_pid and out.get(_b_pid) == ev["room_id"]:
                        out.pop(_b_pid, None)
                    _b_child, _b_car = ev["detail_obj"].get("child"), ""
                    if _b_child:
                        try:
                            from db import infant_care as _ic_bap
                            _b_car = _ic_bap.carrier_of(conn, _b_child) or ""
                        except Exception:
                            pass
                    for cid in (ev["target_id"], ev["detail_obj"].get("officiant"),
                                ev["detail_obj"].get("godparent"),
                                (_b_child if _b_car != _b_pid else ""), _b_car):
                        if cid and cid != _b_pid:
                            out[cid] = ev["room_id"]
                continue
            for cid in (ev["subject_id"], ev["target_id"]):
                if cid:
                    out[cid] = ev["room_id"]
    try:
        from db import fight as _fight
        out.update(_fight.fight_pins(conn) or {})
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# L1 — Mechanical chatter: the mundane metabolism (no LLM, every tick).
# Co-present, well-disposed pairs chat. Topics: a rumor (physical spread with
# a source chain), family (KNOWS_OF introductions), or plain color. What the
# ambient channel surfaces is a chat that really happened.
# ---------------------------------------------------------------------------

CHATS_PER_TICK = 4
# ZERO — THE GOSSIP LANE IS SHUT (user rule, 2026-09-03). Servants no longer
# pass rumours hand to hand: "I want the gossip engine gone... I don't think it
# works as it is and needs a total rebuild, another time." Set this back above
# zero and the whole branch below wakes up exactly as it was, which is why it
# is a constant rather than a deletion.
#
# SUPERSEDED, and left here as the record of an order that changed: this note
# used to say the 25% family roll and the _COLOR_LINES fallback were kept
# alive. They are not. The user's later word took the colour lines too ("I'm
# happy to remove the colour lines and leave it up to the idle engine... it
# will get old quickly otherwise"), and mechanical_chats now returns at its
# first line, so EVERY topic below this constant is unreachable. The claim
# that the family roll mints "the KNOWS_OF edges the acquaintance fabric
# needs" was also wrong: KNOWS_OF is write-only — the only references in the
# repo are its DDL, this comment, its dedup check and its own write. The real
# fabric is HAS_MET, from acquaintance.ensure_social_fabric_met, untouched.
#
# So this constant no longer gates anything on its own. Restoring the lane
# means lifting mechanical_chats' early return AND raising this above zero.
RUMOR_TOPIC_ODDS = 0.0

# FALSE — no new thread is ever dealt from THREAD_TEMPLATES (user rule,
# 2026-09-03, "the melodrama stuff"). A thread a SOUL wills into being
# (idle_engine.create_willed_thread) is untouched and still advances through
# the day loop below; only the dice-dealt genesis is off. One bool to restore.
# Epic C2 Law: keep plots are willed via plot_keep.begin_plot, never seeded.
SEED_NEW_THREADS = False

# The most recent tick's chats, for the ambient channel and entry-overheard
# exchanges. Ephemeral by design: pins/edges persist, the words are wind.
_recent_chats = {"minute": None, "fort": None, "chats": []}

# Four-beat exchanges (a, b, a, b): a conversation you can stand inside,
# not a call-and-response that dies in two sentences.
_COLOR_LINES = [
    ("Rain again. The yard will be a bog by vespers.",
     "And my boots not dry from the last.",
     "Stuff them with straw tonight — old carter's trick.",
     "The straw's for the horses. But I'll chance it."),
    ("The cook's in a temper today.",
     "When is he not? Mind the ladles fly.",
     "He caught the spit-boy dozing before terce.",
     "Then the pottage will taste of temper till Sunday."),
    ("Her ladyship's hound has fleas.",
     "The hound has fleas, the hall has the hound…",
     "…and by supper the whole choir will be scratching.",
     "Pity the rushes, for nothing else will."),
    ("They say the bread ran short at the second sitting.",
     "The baker will hear of it, poor soul.",
     "It wasn't the baker — the granary tally came up light.",
     "Then someone's cart left heavier than it came."),
    ("Cold coming off the stones tonight.",
     "Winter remembers where it lived.",
     "I'll take the pallet nearest the kitchen fire, thank you.",
     "You'll fight the kitchen boys for it, and lose."),
    ("The watch found the postern unbarred again.",
     "Someone's ears will burn for that.",
     "Third time this month, and always the same watch.",
     "That's not carelessness, that's habit. Or purpose."),
    ("A pedlar at the gate this morning — ribbons and needles.",
     "And half the dorm's wages gone by noon.",
     "Sigrid bought a ribbon red as a cock's comb.",
     "For whom, I wonder? Not for prayers."),
    ("The candles are burning short.",
     "Everything burns short this season.",
     "The chaplain says we'll fast for it soon enough.",
     "He says that when the wine runs short as well."),
]


def _chat_line_for_rumor(conn, teller_cid, ev):
    key = "distorted" if _pin_says_distorted(conn, teller_cid, ev) else "rumor"
    return render_text(ev, key)


def _pin_says_distorted(conn, cid, ev):
    pin = event_seen(conn, cid, ev["id"], detail=True)
    if pin is not None:
        return bool(pin["distorted"])
    return voices_distorted(cid, ev)


def mechanical_chats(conn, fort_id, locations, roster, now_minute):
    """One tick's chats for the bubble fort. Deterministic per (tick minute,
    co-presence): the same tick replayed yields the same chats. Returns the
    chat records for the ambient channel."""
    # ---- NOBODY CHATS MECHANICALLY ANY MORE (user rule, 2026-09-03) ------
    # "I'm happy to remove the colour lines and leave it up to the idle
    # engine to start a conversation when you walk into a room. It will get
    # old quickly otherwise." And it would: eight colour lines about the
    # weather and the cook, dealt on a keyed die, are a loop a player hears
    # through twice in an evening.
    #
    # All three topics are gone with it, and nothing of substance goes with
    # them. The rumour lane was already shut (RUMOR_TOPIC_ODDS). The family
    # lane looked mechanical -- the comment above it claims it mints "the
    # KNOWS_OF edges the acquaintance fabric needs" -- but KNOWS_OF is
    # WRITE-ONLY: grep the repo and the only references are this table's DDL,
    # that comment, and its own dedup check. The real fabric is HAS_MET, from
    # acquaintance.ensure_social_fabric_met, which is untouched.
    #
    # A room is silent now unless two souls are genuinely talking, which
    # npc_scene.room_exchange reports and ambient_for_room reads FIRST.
    return []

    by_room = {}
    roster_by_cid = {m["cid"]: m for m in roster}
    try:  # hidden people don't stand about chatting — they're hiding
        from db import sneak_state
        skulking = set(sneak_state.sneaking_now(conn, fort_id))
    except Exception:
        skulking = set()
    try:  # nor does anyone who is ALREADY talking, in a real conversation
        from parley_session import busy_cids
        skulking |= busy_cids()
    except Exception:
        pass
    for cid, m in roster_by_cid.items():
        if cid in skulking:
            continue
        room = locations.get(cid)
        if room:
            by_room.setdefault(room, []).append(m)

    chats = []
    rooms = sorted(by_room)
    for room in rooms:
        if len(chats) >= CHATS_PER_TICK:
            break
        folk = sorted(by_room[room], key=lambda m: m["cid"])
        if len(folk) < 2:
            continue
        i = int(h01(f"{fort_id}|{now_minute}|{room}|a") * len(folk)) % len(folk)
        j = int(h01(f"{fort_id}|{now_minute}|{room}|b") * len(folk)) % len(folk)
        if i == j:
            j = (j + 1) % len(folk)
        a, b = folk[i], folk[j]
        # (The old ≥15-opinion gate is gone: neutral pairs may pass the time
        # of day too — a keep where only friends spoke sounded half-dead.)

        chat = {"room": room, "a": a, "b": b, "kind": "color", "lines": None,
                "event_id": None, "about": None}
        topic_roll = h01(f"{fort_id}|{now_minute}|{room}|topic")

        if topic_roll < RUMOR_TOPIC_ODDS:
            # A rumor passes hand to hand — whichever of the two knows one
            # the other lacks tells it (talk flows both ways).
            t = now_abs(conn)
            passed = False
            for teller, hearer in ((a, b), (b, a)):
                for ev in _active_events(conn):
                    if ev["fort_id"] != fort_id:
                        continue
                    if teller["cid"] in (ev["subject_id"], ev["target_id"]):
                        continue
                    if not knows(conn, teller["cid"], ev, t):
                        continue
                    if knows(conn, hearer["cid"], ev, t):
                        continue
                    distorted = _pin_says_distorted(conn, teller["cid"], ev)
                    mark_event_seen(conn, hearer["cid"], ev["id"], now_minute,
                                    source=teller["cid"], distorted=distorted)
                    line = _chat_line_for_rumor(conn, teller["cid"], ev)
                    chat["a"], chat["b"] = teller, hearer
                    lines = [f"They say {line}.", "No…! Who told you that?"]
                    try:
                        lines.append(render_text(ev, "whispers"))
                        lines.append("Not a word of this from me, mind.")
                    except Exception:
                        pass
                    chat.update(kind="rumor", event_id=ev["id"], lines=lines)
                    passed = True
                    break
                if passed:
                    break
            if not passed:
                chat["kind"] = "color"

        if chat["kind"] == "color":
            pick = int(h01(f"{fort_id}|{now_minute}|{room}|color") * len(_COLOR_LINES))
            chat["lines"] = list(_COLOR_LINES[pick % len(_COLOR_LINES)])

        # Standing together warms people to each other, a little, once a day.
        day_key = date_of_abs(now_minute).isoformat()
        warm_flag = f"{a['cid']}|{b['cid']}|{day_key}|warm"
        if not _chat_warmed.get(warm_flag):
            _bump_edge(conn, a["cid"], b["cid"], "OPINION_OF", 1)
            _chat_warmed[warm_flag] = True
            if len(_chat_warmed) > 4096:
                _chat_warmed.clear()

        chats.append(chat)

    # A REAL conversation OUTRANKS invented small talk in its own room. It used
    # to ride this very record, so the tick had to be taught to carry it
    # forward or a wholesale replace blanked the overheard panel between its
    # lines; now the room payload reads the live scene directly
    # (npc_scene.room_exchange) and all that is left of the rule is this: put
    # no canned colour where two people are really talking.
    try:
        from db import npc_scene
        live_room = (npc_scene.live() or {}).get("room")
        if live_room:
            chats = [c for c in chats if c.get("room") != live_room]
    except Exception:
        pass
    _recent_chats["minute"] = now_minute
    _recent_chats["fort"] = fort_id
    _recent_chats["chats"] = chats
    return chats


def overhear_lines(room_id, now_minute, max_lines=2):
    """Up to `max_lines` VERBATIM lines of the talk alive in room_id — for
    a listener whose dice already paid (the act lane's ear at the door,
    The Stage M3). No cooldown, no carry roll — those gate the passive
    ambient channel; a deliberate, successful listen earned the words.
    Names stay withheld by the caller: words through wood have no faces.
    None when the room holds no living talk."""
    # A real conversation first, straight from the scene that is having it —
    # no staleness to check, because it is happening now.
    try:
        from db import npc_scene
        live = npc_scene.room_exchange(room_id)
        if live:
            # A STAGE DIRECTION THE SCENE FILED (a wordless turn's beat, the
            # walk's narration - `stage` flags) is no voice through wood:
            # nothing there to hear, and it names names. (A whispered line's
            # lean-in IS heard, and it is not flagged.)
            _stg = live.get("stage") or []
            lines = [ln for i, ln in enumerate(live.get("lines") or [])
                     if ln and not (i < len(_stg) and _stg[i])]
            if lines:
                return lines[-max_lines:]
    except Exception:
        pass
    if _recent_chats["minute"] is None:
        return None
    if now_minute - _recent_chats["minute"] > 60:
        return None
    here = [c for c in _recent_chats["chats"] if c.get("room") == room_id]
    if not here:
        return None
    lines = [ln for ln in (here[0].get("lines") or []) if ln]
    return lines[:max_lines] or None


_chat_warmed = {}


def _kin_word(conn, cid, kin_cid):
    if _one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": cid, "b": kin_cid}):
        return "wife" if _is_female(conn, kin_cid) else "husband"
    if _one(conn, "MATCH (a:Character {id: $a})-[r:IS_CHILD_OF]->(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": cid, "b": kin_cid}):
        return "mother" if _is_female(conn, kin_cid) else "father"
    if _one(conn, "MATCH (b:Character {id: $b})-[r:IS_CHILD_OF]->(a:Character {id: $a}) RETURN r LIMIT 1",
            {"a": cid, "b": kin_cid}):
        return "daughter" if _is_female(conn, kin_cid) else "son"
    return "sister" if _is_female(conn, kin_cid) else "brother"


def _is_female(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
    return bool(row and row[0] == "Female")


def check_caught_lord(conn, fort_id, locations, roster, player_id, now_minute):
    """You are not exempt: a servant whose rounds enter the player's chamber
    while the player is abed with a lover becomes an eyewitness — a rumor
    about YOU. Fires at most once per day."""
    # ABED is the household's night for this date (room lighting epic):
    # bedtime to rising, not a fixed ten o'clock.
    import world_clock
    if not world_clock.household_night_at(now_minute):
        return None
    player_room = locations.get(player_id)
    if not player_room:
        return None
    # Is this the player's own chamber?
    own = _one(conn,
               "MATCH (c:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode {id: $r}) RETURN r.id",
               {"p": player_id, "r": player_room})
    if not own:
        return None
    # A lover (or strong flame) co-present who is not the spouse.
    lover = None
    for m in roster:
        if locations.get(m["cid"]) != player_room:
            continue
        if _one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) RETURN r LIMIT 1",
                {"a": player_id, "b": m["cid"]}):
            continue
        if _one(conn, "MATCH (a:Character {id: $a})-[r:IS_LOVER]-(b:Character {id: $b}) RETURN r LIMIT 1",
                {"a": player_id, "b": m["cid"]}):
            lover = m
            break
    if not lover:
        return None
    # A witness who just walked in (any other resident in the room).
    witness = next((m for m in roster
                    if m["cid"] not in (lover["cid"],)
                    and locations.get(m["cid"]) == player_room), None)
    if not witness:
        return None

    day = date_of_abs(now_minute)
    ev_id = f"evw_caught_{fort_id}_{day.toordinal()}"
    if _event_exists(conn, ev_id):
        return None
    pname = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": player_id})
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_beat',
            fort_id: $fort, room_id: $room, room_name: '', subject_id: $subj,
            target_id: $targ, thread_id: '', template_key: 'caught_lord',
            state: 'occurred', juiciness: 7, is_public: false,
            abs_minute: $abs, duration_min: 10, created_date: $day,
            rumor_t0: $abs, detail: $detail})
        """,
        {"id": ev_id, "descr": "The lord was walked in on.",
         "fort": fort_id, "room": player_room,
         "subj": player_id, "targ": lover["cid"],
         "abs": int(now_minute), "day": day,
         "detail": json.dumps({"cast": {
             "a": player_id, "a_name": pname[0] if pname else "the lord",
             "b": lover["cid"], "b_name": lover["name"]}, "flags": {}})})
    mark_event_seen(conn, witness["cid"], ev_id, now_minute, "eyewitness")
    _set_state(conn, {"id": ev_id, "rumor_t0": int(now_minute)}, "rumor",
               rumor_t0=int(now_minute))
    # THE PLAYER CAUGHT (Past as Deeds D5, R11): the lord is the DOER here and
    # the servant the witness. The walked-in-on night is also an intimacy
    # occurrence on the record (deeds.record_intimacy), the servant its
    # witness; deed_witness then lets them tell the wronged, hold it over him,
    # keep it secret or say nothing - never press it, never burst in.
    try:
        from db import deeds
        deeds.record_intimacy(conn, player_id, lover["cid"],
                              place_id=player_room, minute=now_minute,
                              kind="intimacy", witnesses=[witness["cid"]],
                              fort_id=fort_id or "")
    except Exception as exc:
        print(f"[drama] caught-lord deed skipped: {exc}")
    return {"witness": witness, "event_id": ev_id}


# ---------------------------------------------------------------------------
# Surfacing helpers — the room ambient channel, live scenes, player rumors.
# ---------------------------------------------------------------------------

AMBIENT_COOLDOWN_MIN = 30
_ambient_state = {"last_minute": -10**9, "voiced": {}}  # (rumor,player)->minute


def ambient_for_room(conn, fort_id, room_id, player_id, now_minute,
                     eavesdrop_rooms=None):
    """≤1 overheard line per refresh, from a chat that actually happened in
    the player's room this tick. Never returns while a fresher line's
    cooldown holds; rumor lines pin the player (idempotently).

    eavesdrop_rooms: adjoining room ids, passed ONLY while the player is
    sneaking unseen — a chat behind one of those doors may carry (a keyed
    roll; whispered rumors carry worse). What comes through is muffled:
    words without faces, so the speakers' ids are withheld.

    A LIVE SCENE (two souls actually talking, npc_scene) comes from the SCENE
    ITSELF and answers ahead of everything below: its transcript grows line by
    line, so a reader needs the current one on every refresh, not a snapshot.
    (The client no longer draws a live scene from here: the lord's bubbles ride
    the idle pulse, npc_scene.pop_scene_talk, and there is no overheard panel.)
    None of the gates below apply to it — no cooldown
    (they were written to stop canned colour REPLAYING, and a real conversation
    is not a replay), no fort or minute staleness (it is happening now)."""
    live_scene = None
    try:
        from db import npc_scene
        live_scene = npc_scene.room_exchange(room_id, conn=conn,
                                            player_id=player_id)
    except Exception as exc:
        print(f"[drama] live scene unavailable to the room: {exc}")
    if _recent_chats["fort"] != fort_id or _recent_chats["minute"] is None:
        if live_scene is None:
            return None
    if live_scene is None \
            and now_minute - _ambient_state["last_minute"] < AMBIENT_COOLDOWN_MIN:
        return None
    if live_scene is None and now_minute - _recent_chats["minute"] > 60:
        return None
    overheard_through = None
    here = [live_scene] if live_scene else [
        c for c in _recent_chats["chats"] if c["room"] == room_id]
    if not here and eavesdrop_rooms:
        for adj in eavesdrop_rooms:
            for c in _recent_chats["chats"]:
                if c["room"] != adj:
                    continue
                carry = 0.35 if c["kind"] == "rumor" else 0.55
                if h01(f"sneakear|{player_id}|{adj}|{now_minute}") < carry:
                    here = [c]
                    overheard_through = adj
                    break
            if here:
                break
    if not here:
        return None
    chat = here[0]
    if chat["kind"] == "rumor" and chat["event_id"]:
        key = (chat["event_id"], player_id)
        if now_minute - _ambient_state["voiced"].get(key, -10**9) < 1440:
            chat = next((c for c in here if c["kind"] != "rumor"), None)
            if not chat:
                return None
        else:
            _ambient_state["voiced"][key] = now_minute

    _ambient_state["last_minute"] = now_minute
    speaker = chat["a"]
    all_lines = chat["lines"] or ["…"]
    # WHAT HE WAS ACTUALLY IN THE ROOM FOR. A live scene (npc_scene) stamps
    # every line with whether the lord stood there when it was spoken; walking
    # in on a talk used to hand him the whole of it, back to its first word.
    # Only a live scene carries the flags — canned colour and rumour have no
    # such history, and they omit the key entirely.
    _heard = chat.get("heard")
    _voiced = all_lines
    if _heard is not None:
        _kept = [ln for i, ln in enumerate(all_lines)
                 if i >= len(_heard) or _heard[i]]
        # Nothing heard yet: the bubble path still needs a string, so fall
        # back to the old first-two. The client filters on the flags below.
        if _kept:
            _voiced = _kept
    out = {
        "speaker_id": speaker["cid"],
        "text": _voiced[0],
        "whisper": chat["kind"] == "rumor",
        "kind": chat["kind"],
        "event_id": chat.get("event_id"),
        "listener_id": chat["b"]["cid"],
        "reply": _voiced[1] if len(_voiced) > 1 else None,
        # The whole exchange, in speaking order: the client plays it out so a
        # conversation lives longer than two sentences.
        #
        # `chat['by']` is the SPEAKER PER LINE where the source knows it (a
        # live npc_scene records it). Alternation is the fallback for sources
        # that genuinely alternate by construction — but it must never be the
        # rule for a real conversation: one turn that produces no line shifts
        # every later name by one, and a handmaid's words appear under her
        # lady's name (reported from play, with the box open).
        "lines": [{"who": (chat.get("by") or [])[i]
                          if i < len(chat.get("by") or [])
                          else ("a" if i % 2 == 0 else "b"),
                   "text": ln}
                  for i, ln in enumerate(all_lines)],
    }
    if _heard is not None:
        for i, _entry in enumerate(out["lines"]):
            # Short list means heard: the flags must never shorten a
            # transcript, only mark it.
            _entry["heard"] = bool(_heard[i]) if i < len(_heard) else True
    if overheard_through:
        # Words through a door: no faces, no anchors — the client plays this
        # as a disembodied feed, and the ids stay out of the payload.
        out["overheard"] = True
        out["speaker_id"] = ""
        out["listener_id"] = ""
    if chat["kind"] == "rumor" and chat["event_id"]:
        pinned = mark_event_seen(conn, player_id, chat["event_id"], now_minute,
                                 source=speaker["cid"],
                                 distorted=_pin_says_distorted(conn, speaker["cid"],
                                                               {"id": chat["event_id"],
                                                                "juiciness": 5}))
        out["pinned"] = pinned
        if pinned and overheard_through:
            try:
                import player_api
                ev_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, "
                              "e.template_key, e.subject_id, e.target_id, e.state, "
                              "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, "
                              "e.is_public, e.room_id, e.room_name, e.detail, "
                              "e.created_date, e.type", {"id": chat["event_id"]})
                if ev_row:
                    heard = render_text(_row_to_ev(ev_row), "rumor")
                    player_api._write_player_memory(
                        player_id,
                        f"Through the door, I heard it plain: {heard}.",
                        loc_id=room_id, about_id=None,
                        dedup_key=f"{chat['event_id']}_overheard")
            except Exception:
                pass
    return out


def exchange_for_entry(conn, fort_id, room_id, now_minute):
    """Walking in mid-chat: the 2-3 audible lines of a conversation that is
    genuinely in progress in this room this tick.

    A live scene answers first and needs no freshness check — nothing is more
    'in progress' than two people who are talking as he opens the door."""
    chat = None
    try:
        from db import npc_scene
        chat = npc_scene.room_exchange(room_id, conn=conn)
    except Exception:
        chat = None
    if chat is None and (_recent_chats["fort"] != fort_id
                         or _recent_chats["minute"] is None):
        return None
    if chat is None and now_minute - _recent_chats["minute"] > 60:
        return None
    if chat is None:
        chat = next((c for c in _recent_chats["chats"]
                     if c["room"] == room_id), None)
    if not chat or not chat["lines"]:
        return None
    # The words he walked in on are SPOKEN ones: a filed stage direction (a
    # wordless turn's beat, the walk's narration) is not what was said when
    # he interrupted - "interrupted: <the first line>" quotes this.
    _stg_e = chat.get("stage") or []
    _spoken_e = [ln for i, ln in enumerate(chat["lines"])
                 if not (i < len(_stg_e) and _stg_e[i])]
    return {
        "a_id": chat["a"]["cid"], "b_id": chat["b"]["cid"],
        "lines": (_spoken_e or chat["lines"])[:3], "kind": chat["kind"],
        "event_id": chat.get("event_id"),
    }


def rumor_pinned(conn, cid, ev_id):
    # EventNode bookkeeping, NOT knowledge - knowledge is KNOWS_DEED
    return event_seen(conn, cid, ev_id)


def scene_in_room(conn, fort_id, room_id, now_minute, viewer_cid=None):
    """A live staged beat in this room right now → the walk-in scene payload
    (non-committal: narration + participants; the caller adds verbs).
    With viewer_cid, beats that viewer has already seen (a durable rumor
    pin) are looked PAST, not stopped at — two live beats can share a room
    (a spent approach must not mask a fresh one)."""
    for row in _recent_events(conn, fort_id,
                              date_of_abs(now_minute) - timedelta(days=1)):
        ev = _row_to_ev(row)
        if ev["type"] != "drama_beat" or ev["state"] != "scheduled":
            continue
        if ev["room_id"] != room_id:
            continue
        if not (ev["abs_minute"] <= now_minute < ev["abs_minute"] + ev["duration_min"]):
            continue
        t = TEMPLATES.get(ev["template_key"], {})
        if t.get("j", 0) < 3 and not ev["thread_id"]:
            continue  # trivial color isn't a scene
        if ev["template_key"] == "funeral_beat":
            continue  # a funeral is ambient, not a walk-in confrontation
        if t.get("ceremony"):
            # Nor is a feast or a rite (bug inbox 20261130-010026 / -010117,
            # user: "It says she is caught, but she doesn't know what she has
            # done"): the New Year revel (religion_ceremonies.
            # seed_new_year_revel) came up as "A scene interrupted -
            # Confront Hild Hayward", and the talk opened "(They know they
            # are caught.)" over a hall at its feast.
            continue
        if viewer_cid and event_seen(conn, viewer_cid, ev["id"]):
            continue  # already witnessed this one; another may be live
        cast = ev["detail_obj"].get("cast", {})
        return {
            "event_id": ev["id"],
            "template": ev["template_key"],
            "juiciness": ev["juiciness"],
            "narration": render_text(ev, "occurrence"),
            "participants": [c for c in (
                {"id": cast.get("a"), "name": cast.get("a_name")},
                {"id": cast.get("b"), "name": cast.get("b_name")},
            ) if c["id"]],
        }
    return None


_scene_cooldowns = {}  # event_id -> last shown minute
SCENE_COOLDOWN_MIN = 360


def should_show_scene(event_id, now_minute):
    """Window-based dedupe: the scene re-derives while the beat is live, but
    one barge-in doesn't replay every refresh."""
    last = _scene_cooldowns.get(event_id, -10**9)
    if now_minute - last < SCENE_COOLDOWN_MIN:
        return False
    _scene_cooldowns[event_id] = now_minute
    if len(_scene_cooldowns) > 512:
        _scene_cooldowns.clear()
        _scene_cooldowns[event_id] = now_minute
    return True


def staged_activity(ev_template):
    """Beat-authored activity text so station selection co-locates the
    participants instead of scattering them to work posts."""
    return {
        "tryst": "In a furtive embrace",
        "love_letter": "Hiding something away",
        "plot_brood": "Muttering in the shadows",
        "plot_procure": "Concealing something",
        "plot_rehearse": "Lingering by the cups",
        "plot_attempt": "Hovering at the board",
        "cook_books": "Bent over the ledgers",
        "secret_rite": "At strange devotions",
        "courtship_walk": "Walking close together",
        "courtship_close": "In close conversation",
        "duel_beat": "Squared up, blade drawn",
        "confrontation_beat": "Standing, voice raised",
        "approach_beat": "Waiting to be received",
        "funeral_beat": "Standing at the rites",
        "feast_revel": "At the feast",
        "meal_quarrel": "In a blazing row",
        "harsh_master": "Berating a servant",
        "tender_moment": "Lost in each other",
    }.get(ev_template)


def live_staged_cids(conn, fort_id):
    """{cid: template_key} for participants of beats live right now."""
    t = now_abs(conn)
    out = {}
    for row in _recent_events(conn, fort_id, date_of_abs(t) - timedelta(days=1)):
        ev = _row_to_ev(row)
        if ev["type"] != "drama_beat" or ev["state"] != "scheduled":
            continue
        if ev["abs_minute"] <= t < ev["abs_minute"] + ev["duration_min"]:
            for cid in (ev["subject_id"], ev["target_id"]):
                if cid:
                    out[cid] = ev["template_key"]
    return out


def player_rumors(conn, player_id, now_minute):
    """Everything the player has actually heard or seen, freshest first,
    with source chains where they exist."""
    out = []
    for row in event_seen(conn, player_id, all_events=True):
        ev = _row_to_ev(row[:15])
        learned, source, distorted = row[15], row[16], row[17]
        if ev["state"] == "stale" and now_minute - learned > 7 * 1440:
            continue
        s = spread(ev, now_minute)
        freshness = ("an open scandal" if s >= SCANDAL_SPREAD
                     else "common talk" if s >= 0.25 else "a whisper")
        chain = []
        hop_cid, hop_ev = source, ev["id"]
        for _ in range(3):
            if not hop_cid or hop_cid in ("eyewitness", "evidence", "confrontation"):
                break
            chain.append(hop_cid)
            nxt = event_seen(conn, hop_cid, hop_ev, detail=True)
            hop_cid = nxt["source"] if nxt else None
        out.append({
            "event_id": ev["id"],
            "text": render_text(ev, "distorted" if distorted else "rumor"),
            "freshness": freshness,
            "spread": round(s, 2),
            "about_you": player_id in (ev["subject_id"], ev["target_id"]),
            "subject_id": ev["subject_id"],
            "target_id": ev["target_id"],
            "learned_minute": learned,
            "source_chain": chain,
            "juiciness": ev["juiciness"],
            "state": ev["state"],
        })
    out.sort(key=lambda r: -r["learned_minute"])
    return out


def gossip_block(conn, npc_id, transcript_lower, now_minute, day_key):
    """Occasion-gated parley gossip: the block exists ONLY when the moment
    calls for it — asked for news, subject mentioned, or this NPC is in a
    gossip mood while a rumor is at voice-weight peak. Absence is the
    guarantee that not every parley becomes gossip hour."""
    asked = any(w in transcript_lower for w in
                ("news", "rumor", "rumour", "gossip", "heard anything",
                 "any word", "what word", "talk of"))
    mood = h01(f"{npc_id}|{day_key}|gossipmood") < 0.25

    # WHOSE TALE IT IS. The same rumour is not worth the same telling from
    # every mouth: a story about the man you cannot stand is the one you
    # reach for, and you do not carry tales about your friend. One query
    # per speaker, undirected, before the loop.
    rivals_of, kind_to = set(), set()
    try:
        for _rel, _bag in (("IS_RIVAL", rivals_of), ("IS_FRIEND", kind_to),
                           ("IS_LOVER", kind_to)):
            res_b = conn.execute(
                f"MATCH (a:Character {{id: $a}})-[:{_rel}]-(b:Character) "
                "RETURN DISTINCT b.id", {"a": npc_id})
            while res_b.has_next():
                _bid = res_b.get_next()[0]
                if _bid:
                    _bag.add(_bid)
    except Exception as exc:
        print(f"[drama] bond weighting skipped for {npc_id}: {exc}")

    known = []
    for ev in _active_events(conn):
        if npc_id in (ev["subject_id"], ev["target_id"]):
            continue
        if not knows(conn, npc_id, ev, now_minute):
            continue
        s = spread(ev, now_minute)
        voice = s * (1 - s) * 4
        cast = ev["detail_obj"].get("cast", {})
        mentioned = any(n and n.lower() in transcript_lower
                        for n in (cast.get("a_name"), cast.get("b_name")))
        weight = float(ev["juiciness"] or 0)
        if ev["subject_id"] in rivals_of:
            weight *= 1.5
        elif ev["subject_id"] in kind_to:
            weight *= 0.5
        known.append((ev, voice, mentioned, weight))
    if not known:
        return None
    peak = any(v >= 0.5 for _e, v, _m, _w in known)
    mentioned_any = any(m for _e, _v, m, _w in known)
    if not (asked or mentioned_any or (mood and peak)):
        return None

    known.sort(key=lambda k: (-k[3], -k[1]))
    lines = []
    from db import when as _when
    for ev, _v, _m, _w in known[:3]:
        variant = "distorted" if _pin_says_distorted(conn, npc_id, ev) else "rumor"
        # Dated by the EVENT (db/when.py): when it happened, not when this
        # soul heard of it — a rumour a month old must not read as today's.
        lines.append("- " + _when.dated(render_text(ev, variant),
                                        ev.get("abs_minute")
                                        or ev.get("created_date")))
    return ("GOSSIP YOU'VE HEARD (raise it naturally or hold your tongue, "
            "as your nature dictates):\n" + "\n".join(lines))


_director_state = {"day": None, "drama_lines": 0, "last_was_drama": False,
                   "voiced": set()}
DIRECTOR_DRAMA_CAP_PER_DAY = 3


def director_line(conn, fort_id, now_minute):
    """The narrator: at most one line per tick, drama-capped and alternated
    so the feed never turns into a soap ticker. Canned always; the LLM may
    rephrase later on the background slot."""
    day = date_of_abs(now_minute).isoformat()
    if _director_state["day"] != day:
        _director_state.update(day=day, drama_lines=0, last_was_drama=False)
        _director_state["voiced"].clear()

    if _director_state["last_was_drama"] or \
            _director_state["drama_lines"] >= DIRECTOR_DRAMA_CAP_PER_DAY:
        _director_state["last_was_drama"] = False
        return None

    candidates = []
    for ev in _active_events(conn):
        if ev["fort_id"] != fort_id or ev["id"] in _director_state["voiced"]:
            continue
        if not ev["rumor_t0"] or ev["rumor_t0"] > now_minute:
            continue
        if now_minute - ev["rumor_t0"] > 2 * 1440:
            continue  # old news isn't news
        candidates.append(ev)
    if not candidates:
        _director_state["last_was_drama"] = False
        return None
    candidates.sort(key=lambda e: (-e["juiciness"], e["id"]))
    ev = candidates[0]
    _director_state["voiced"].add(ev["id"])
    _director_state["drama_lines"] += 1
    _director_state["last_was_drama"] = True
    return f"Word about the keep: {render_text(ev, 'rumor')}."


_C2_CONSPIRATOR_DIRECTIVE = (
    "You are part of a plot against the lord before you, and he does not know it. Carry yourself as you would to hide "
    "it: as courteous as your station asks, giving nothing away. You do not speak of it unless you are cornered, or "
    "guilt or fear breaks you - and whether either does is yours to feel."
)


_PLOT_MEMBER_DIRECTIVE = (
    "You are part of a secret plot against {target_shown}. Keep it hidden: give nothing of it away to anyone outside "
    "it, and speak of it only with those you know are in it with you - unless you are cornered with proof, and then "
    "only as far as your nerve gives way."
)


def conspirator_directive(conn, npc_id, fort_id):
    """The behavioral tell: an active dark thread's subject knows what they
    are hiding — injected at prompt build, never written to Character.secret."""
    for th in _load_threads(conn, fort_id):
        if th["state"] == "active" and th["subject_id"] == npc_id:
            tdef = THREAD_TEMPLATES.get(th["template_key"], {})
            if tdef.get("dark"):
                target = th["detail_obj"].get("cast", {}).get("b_name", "someone")
                return (f"YOU ARE HIDING SOMETHING GRAVE: your designs regarding "
                        f"{target} ({th['template_key'].replace('_', ' ')}). You are "
                        "on edge. Deflect questions about your errands and hours; "
                        "do NOT confess unless cornered with proof.")
    from db import deeds as _deeds, plot_keep as _pk, plots as _plots
    c2_plots = [
        p for p in _plots.plots_of(conn, npc_id, roles=("leader", "recruit"), active_only=True)
        if _pk.is_c2_plot(p)
    ]
    if c2_plots:
        prow = _one(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1",
        )
        player_id = str(prow[0] or "") if prow else ""
        if player_id:
            for p in c2_plots:
                if p.get("target_id") == player_id and not _plots._already_knows_plot(
                    conn, player_id, p["id"]
                ):
                    return _C2_CONSPIRATOR_DIRECTIVE
    # Any other active plot of this soul at this castle (not the legacy feud): one directive.
    for p in _plots.plots_of(conn, npc_id, roles=("leader", "recruit", "supporter"), active_only=True):
        if p.get("court_id") != fort_id or (p.get("kind"), p.get("aim")) == ("undermine", "feud"):
            continue
        if str(p.get("id") or "").startswith(("th_", "thw_")) or _pk.is_c2_plot(p):
            continue  # a C2 plot keeps C2's directive (or none): plot_leaks_probe pins it
        target_shown = _deeds.viewer_namer(conn, npc_id)(p.get("target_id") or "")
        return _PLOT_MEMBER_DIRECTIVE.format(target_shown=target_shown or "someone")
    return None


# ---------------------------------------------------------------------------
# Read-time drift — the only place rumor feeling touches relation scores.
# Zero writes; memoized per (pair, pin_epoch, quarter-hour).
# ---------------------------------------------------------------------------

def _active_events(conn):
    key = (_pin_epoch,)
    if _events_cache["key"] == key:
        return _events_cache["rows"]
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'drama_beat' "
        "AND e.state IN ['rumor', 'scandal'] "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type, e.fort_id")
    evs = []
    for r in rows:
        ev = _row_to_ev(r[:15])
        ev["fort_id"] = r[15]
        evs.append(ev)
    _events_cache["key"] = key
    _events_cache["rows"] = evs
    return evs


def rumors_about(conn, cid):
    key = (_pin_epoch,)
    hit = _rumors_about_cache.get(cid)
    if hit and hit[0] == key:
        return hit[1]
    evs = [e for e in _active_events(conn)
           if e["subject_id"] == cid or e["target_id"] == cid]
    _rumors_about_cache[cid] = (key, evs)
    return evs


def _trait_multiplier(conn, a_id, b_id):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.visible_traits",
               {"id": a_id})
    traits = set(row[0] or []) if row else set()
    mult = 1.0
    if "Zealous" in traits:
        mult *= 2.0
    if "Compassionate" in traits:
        mult *= 0.5
    if _one(conn,
            "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": a_id, "b": b_id}):
        mult *= 3.0
    return mult


def drift(conn, a_id, b_id):
    # Retired (W5): deeds already move regard when learned; rumour drift would
    # count twice. Kept in place returning None - the "no drift" answer every
    # legacy caller already handled (it returned a dict or None, never a pair).
    return None
