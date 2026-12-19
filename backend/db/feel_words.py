"""The ONE band function for feelings in words.

A soul's opinion, trust, fear and attraction toward someone are numbers
(-100..100) on the graph and WORDS in every prompt that voices her. Those
words used to live in main.py (the dialogue) while the idle brain said
"hateful" at -60 where the dialogue said "dislikes / cool" — the same soul
reading two different ways in the two prompts. They live here now, and BOTH
read them: main imports the four `approx_*` back under the same names,
unchanged, and the idle snapshot (`db/snapshot_facts.py`) words the person
lines from the same functions.

Pure: no database, no clock, no imports. Keep it that way — main.py is on
the cold dossier path and this module must stay dependency-free.
"""


def approx_opinion(val):
    if val <= -80: return "deep hatred / hostile"
    elif val <= -40: return "dislikes / cool"
    elif val <= -10: return "slightly cool"
    elif val <= 9: return "indifferent"
    elif val <= 39: return "slightly friendly"
    elif val <= 79: return "friendly / warm"
    else: return "devoted / extremely friendly"


def approx_trust(val):
    if val <= -60: return "paranoiacally suspicious"
    elif val <= -20: return "distrustful"
    elif val <= 19: return "wary / neutral"
    elif val <= 59: return "trusting"
    else: return "complete trust"


def approx_fear(val):
    if val <= -40: return "unafraid / bold"
    elif val <= 19: return "indifferent"
    elif val <= 59: return "intimidated"
    else: return "terrified"


def approx_attraction(val):
    if val <= -60: return "repulsed"
    elif val <= -20: return "uninterested"
    elif val <= 19: return "neutral"
    elif val <= 59: return "interested"
    elif val <= 99: return "very attracted"
    else: return "deeply infatuated"


IMMEDIATE_KIN_WORDS = frozenset({
    "mother", "father", "parent",
    "son", "daughter", "child",
    "brother", "sister", "sibling",
})


def orientation_matches(sexuality, gender, other_gender):
    """Pure mirror of virtues.orientation_ok (no DB import)."""
    sx = str(sexuality or "").strip()
    if sx.lower().startswith("asexual"):
        return False
    if sx == "Heterosexual" and gender and other_gender and gender == other_gender:
        return False
    if sx == "Homosexual" and gender and other_gender and gender != other_gender:
        return False
    return True


def is_nuanced_attraction(sexuality="", gender="", other_gender="",
                          immediate_kin=False):
    """True when an adult pair should use nuanced (non-carnal-flat) wording:
    immediate blood kin OR incompatible orientation."""
    return bool(immediate_kin) or not orientation_matches(
        sexuality, gender, other_gender)


def approx_attraction_nuanced(val, *, nuanced=False, toward_you=False):
    """Band word for attraction. Compatible non-kin adults use approx_attraction
    unchanged; incompatible-orientation or adult immediate-kin pairs use
    aesthetic appreciation (+20..+59) or conflicted pull (>= +60)."""
    if not nuanced:
        return approx_attraction(val)
    if val >= 60:
        return "conflicted pull"
    if val >= 20:
        return "appreciates your looks" if toward_you else "appreciates their looks"
    return approx_attraction(val)


def nuance_attraction_word(word_str, *, nuanced=False, toward_you=False):
    """Apply the same nuance transform to an already-rendered band word."""
    w = str(word_str or "").strip()
    if not nuanced or not w:
        return w
    wl = w.lower()
    if wl == "interested":
        return "appreciates your looks" if toward_you else "appreciates their looks"
    if wl in ("very attracted", "deeply infatuated"):
        return "conflicted pull"
    return w


def conflicted_pull_cue(*, immediate_kin=False, orientation_mismatch=False):
    """Strictly 1 compact sentence (LLM Prompt Law, zero quoted samples) for
    nuanced attraction >= +60."""
    if immediate_kin and orientation_mismatch:
        return "Something about them tempts you even though blood and your nature forbid it."
    if immediate_kin:
        return "Something about them tempts you even though blood and nature forbid it."
    return "Something about them tempts you even though it cuts against your nature."


# The band of each feeling that says NOTHING — a person with no history and no
# pull. The idle person line gives opinion always and the other three only
# outside this band; the table is derived from the functions above so the two
# can never drift apart.
_BANDS = {
    "opinion": approx_opinion,
    "trust": approx_trust,
    "fear": approx_fear,
    "attraction": approx_attraction,
}
_NEUTRAL_WORD = {
    "opinion": approx_opinion(0),
    "trust": approx_trust(0),
    "fear": approx_fear(0),
    "attraction": approx_attraction(0),
}


def word(kind, val):
    """The band word for one feeling ("opinion" | "trust" | "fear" |
    "attraction"). A missing value reads as 0 — no edge, no history."""
    try:
        v = int(round(val if val is not None else 0))
    except (TypeError, ValueError):
        v = 0
    return _BANDS[kind](v)


def is_neutral(kind, val):
    """True when the feeling's band is the one that says nothing."""
    return word(kind, val) == _NEUTRAL_WORD[kind]


def words_of(opinion=0, trust=0, fear=0, attraction=0, always=("opinion",),
             nuanced_attraction=False):
    """{"opinion", "trust", "fear", "attraction"} as WORDS. A feeling in its
    neutral band is None unless it is named in `always` (opinion by default;
    the lord's line asks for fear as well). The renderer chooses what to
    print; None means 'nothing to say', never 'unknown'."""
    vals = {"opinion": opinion, "trust": trust, "fear": fear,
            "attraction": attraction}
    out = {k: (word(k, v) if (k in always or not is_neutral(k, v)) else None)
           for k, v in vals.items()}
    if nuanced_attraction and out["attraction"] is not None:
        out["attraction"] = nuance_attraction_word(out["attraction"], nuanced=True)
    return out


# A READ OF SOMEONE ELSE'S HEART (user, 2026-10-06). How someone feels toward
# you is never known, only read from their bearing — and the less well you know
# them, the worse the read. The read is a value ROLLED within the spread around
# the truth; the word describes the roll, and the range shown is centred on the
# roll, so the truth lies inside it - except where a trait FOOLS the reader
# (the bias tables below). Seeded per (reader, other, axis, game day): steady
# within a day, drifting day to day. Spread by familiarity tier
# (db/familiarity: 0 stranger, 1 acquaintance, 2 inner circle).
#
# NO FEELING, NO READ. A feeling that has never formed — no edge, which the
# readers see as exactly 0 — is not rolled: a stranger never met has no edges
# at all, and an acquaintance has only the first glance (attraction, fear)
# until history writes opinion and trust. Rolling around that zero would
# invent a feeling; read_of answers None and the prompts say there is nothing
# to read yet.
READ_SPREAD = {0: 50, 1: 40, 2: 12}

# WHAT A READ ALSO WEIGHS: TRAITS (user, 2026-10-06: "reading people should
# weigh in their traits"). Familiarity sets the base spread; the traits of the
# one being read (how much they show) and of the reader (how well they read)
# then scale it, and a few traits move the read itself. All of it is DATA, so
# it is tuned here and nowhere else. Traits arrive as names or as described
# strings ("Lustful (You are ...)"); only the LEADING WORD counts, as
# idle_engine._has_trait does.
#
# A. How much the OTHER shows: a multiplier on the spread, and every trait
#    that applies multiplies in. The guarded are harder to read, the open easier.
READ_SHOWN_BY_OTHER = {
    "Deceitful": 1.5, "Shy": 1.3, "Calm": 1.3,
    "Honest": 0.6, "Wrathful": 0.7, "Gregarious": 0.8, "Impatient": 0.8,
}
#    ... and a trait that shows on ONE axis only: {axis: {trait: multiplier}}.
READ_SHOWN_BY_OTHER_AXIS = {"attraction": {"Lustful": 0.6}}
# B. How well the READER reads: a multiplier on the spread.
READ_SKILL_OF_READER = {
    "Genius": 0.5, "Intelligent": 0.75,
    "Unintelligent": 1.3, "Imbecile": 1.6, "Lunatic": 1.5,
}
# D. However the traits stack, a spread stays inside this band.
READ_SPREAD_MIN, READ_SPREAD_MAX = 5, 70
# C. BIAS moves the read, not its spread - and this is where a soul can be
#    FOOLED: the truth may lie OUTSIDE the range shown, deliberately.
#    THE MASK: a Deceitful other's NEGATIVE opinion or trust reads shifted
#    toward warmth by READ_MASK_SHARE of its size (-40 reads around -20) ...
READ_MASK_TRAIT = "Deceitful"
READ_MASK_AXES = ("opinion", "trust")
READ_MASK_SHARE = 0.5
#    ... times the reader's take of that half-shift: an ordinary reader takes
#    it as it is (1.0, -40 reads around -20); a Trusting reader is fooled
#    fully (2.0: the WHOLE size, -40 reads around 0); a Paranoid one sees
#    through half of it (0.5: a quarter of the size, -40 reads around -30).
READ_MASK_TAKEN = {"Trusting": 2.0, "Paranoid": 0.5}
#    A reader's own temper: {trait: {axis: points}}, a flat shift of the read.
READ_BIAS_OF_READER = {
    "Paranoid": {"opinion": -15, "trust": -15},
    "Trusting": {"opinion": 10, "trust": 10},
}


def _lead_words(traits):
    """The set of LEADING WORDS of a trait list: "Lustful (You are ...)" and
    "Lustful" are both "Lustful". A description that merely contains a trait's
    word never answers for it."""
    if not traits:
        return set()
    if isinstance(traits, str):
        traits = (traits,)
    out = set()
    for t in traits:
        s = str(t or "").strip()
        i = 0
        while i < len(s) and s[i].isalpha():
            i += 1
        if i:
            out.add(s[:i])
    return out


def read_spread(tier, axis=None, reader_traits=(), other_traits=()):
    """The half-width of a read: the familiarity tier's spread, scaled by the
    traits of both souls (tables above), held inside READ_SPREAD_MIN..MAX."""
    reader = _lead_words(reader_traits)
    other = _lead_words(other_traits)
    spread = READ_SPREAD.get(max(0, min(2, int(tier or 0))), 40)
    # Every product below walks the traits in SORTED order: a set of strings
    # iterates differently per process, and a float product is not exactly
    # associative - the same seed must roll the same read tomorrow.
    mult = 1.0
    for t in sorted(other):
        mult *= READ_SHOWN_BY_OTHER.get(t, 1.0)
        if axis:
            mult *= READ_SHOWN_BY_OTHER_AXIS.get(axis, {}).get(t, 1.0)
    for t in sorted(reader):
        mult *= READ_SKILL_OF_READER.get(t, 1.0)
    return max(READ_SPREAD_MIN, min(READ_SPREAD_MAX, int(round(spread * mult))))


def read_of(val, tier, seed, axis=None, reader_traits=(), other_traits=()):
    """(read, lo, hi): a soul's read of another's feeling, or None when the
    feeling has never formed (see above). `seed` is a stable string. `axis`
    ("opinion" | "trust" | "fear" | "attraction") and the two trait lists
    bring the traits in (tables above); without them the read is exactly the
    familiarity read, unchanged. Same seed, same read."""
    import zlib
    try:
        v = int(round(val if val is not None else 0))
    except (TypeError, ValueError):
        v = 0
    if v == 0:
        return None
    reader = _lead_words(reader_traits)
    other = _lead_words(other_traits)
    spread = read_spread(tier, axis, reader, other)
    # The bias, summed in SORTED order for the same reason as the spread.
    shift = 0.0
    if axis in READ_MASK_AXES and v < 0 and READ_MASK_TRAIT in other:
        taken = 1.0
        for t in sorted(reader):
            taken *= READ_MASK_TAKEN.get(t, 1.0)
        shift += -v * READ_MASK_SHARE * taken
    if axis:
        for t in sorted(reader):
            shift += READ_BIAS_OF_READER.get(t, {}).get(axis, 0)
    h = (zlib.crc32(str(seed).encode("utf-8")) & 0xFFFFFFFF) / 2 ** 32
    r = max(-100, min(100,
                      v + int(round(shift)) + int(round((2 * h - 1) * spread))))
    return r, max(-100, r - spread), min(100, r + spread)


def perceived_range(val, spread=15):
    """(lo, hi): the fuzzy range main._perceived_rel gives for how someone
    ELSE feels — a gist from their bearing, never the exact point."""
    try:
        v = int(round(val if val is not None else 0))
    except (TypeError, ValueError):
        v = 0
    return max(-100, v - spread), min(100, v + spread)
