"""
Physique sheets — every soul gets a head-to-toe rolled body (metric), stored
as compact JSON in `Character.physique` and consumed three ways:

  1. The client's ghost figures (silhouette params via `figure_of`).
  2. The LLM's eyes (`describe_physique` one-liner injected into enrichment
     profiles and parley dossiers, so generated prose matches the body).
  3. A future portrait/image-gen pipeline (the sheet is the canonical body).

Coherence over dice-salad: rolls run in dependency order and existing
traits bias them — Beautiful/Handsome pulls toward pleasing features
(and, at the top comeliness band, HARD-VETOES the outright blemishes: no
pocked or blotchy skin, no gaunt face — a "handsome, blotchy man" is a
contradiction, not a soft bias; the merely Comely never roll blotchy and only
rarely pocked), Hideous away; Strong builds broad and brawny,
Frail slight and sloped; Gluttonous leans stout and stocky, Lazy soft; Giant
and Dwarf force the height tails; Albino forces white hair and pale skin;
Hunchbacked slopes the shoulders. Weight is DERIVED from height x shape x
body-fat (BMI band), never rolled, so 190 cm / 50 kg stout men cannot exist.
COMPLEXION IS EARNED BY AGE: nothing blemished under 16, no "weathered" under
35, and elders lean weathered — a fifteen-year-old can no longer carry "a
weathered oval face". The FACE follows the BODY: no gaunt face on a fleshy
body, round faces rare on the starved.
Children roll their ADULT height target first and scale it by a growth curve,
so the same seed grows the same person consistently as years pass.
THE FACE IS IN NOUNS: nose, mouth, jaw and hair texture are rolled per soul
(see the tables below) because hair-colour-and-face-shape alone left the painter
nothing to draw and it fell back on its own mean face — the cast came out
related. The brow is deliberately not here; the trait mien owns it.

Deterministic: every roll comes from random.Random(f"physique:{cid}") — the
boot backfill is idempotent and a re-roll of the same soul is the same body.
KNOWN LIMIT: the sheet freezes at ROLL-time age — a soul rolled at 30 keeps
un-greyed hair and unweathered skin at 60, because nothing re-rolls with the
years. The painter compensates per CURRENT age (portrait._AGE_SKIN); the
dossier text does not.
"""

import json
import math
import random
import re

BODY_SHAPES = ["slight", "lean", "average", "stocky", "stout", "broad"]

# ---------------------------------------------------------------------------
# THE FACE, IN NOUNS
# ---------------------------------------------------------------------------
# Everything this sheet said above the neck used to be hair, eyes, face-shape
# and complexion — four soft words, none of which a diffusion model reliably
# distinguishes. Given only those, the painter falls back on its own mean face,
# which is exactly why every young, comely soul came out the same person in
# world after world while the seed varied perfectly well.
#
# A diffusion model draws NOUNS. A nose, a mouth, a jaw are the individuating
# ones, so they are rolled here like everything else and biased by comeliness
# like everything else.
#
# THE BROW IS DELIBERATELY ABSENT. portrait.TRAIT_MIEN owns it — "brows driven
# down and together", "the inner ends of the brows tilted upward", "one brow
# riding higher than the other" — and a rolled brow adjective would contradict
# the expression the soul is actually wearing. One owner per feature.
#
# These pools stay DISJOINT from portrait._HOMELY_FEATURES / _HIDEOUS_FEATURES,
# which deal their own nose, chin, lips and jowls. Two sources naming one nose
# is how the contradictory double-clause bugs got in before; describe_physique
# drops this whole segment for a Homely or Hideous soul and lets the dealt flaws
# have the face to themselves.
_NOSE = {"straight": 18, "long, straight": 10, "small, neat": 12,
         "aquiline": 9, "high-bridged": 7, "snub": 11, "broad": 11,
         "flat-bridged": 7, "hooked": 7, "thick": 8}
_NOSE_SHIFT = {"straight": 1.0, "long, straight": 0.6, "small, neat": 0.7,
               "aquiline": 0.5, "high-bridged": 0.4,
               "broad": -0.6, "flat-bridged": -0.9, "hooked": -0.7, "thick": -1.0}

# The jaw is the one face field with a real sexual dimorphism, so it rolls from
# two tables rather than one biased table — a square jaw is unremarkable on a
# man and a distinguishing mark on a woman.
_JAW_M = {"square": 20, "strong": 16, "long": 12, "heavy": 14, "narrow": 12,
          "round": 14, "soft": 12}
_JAW_F = {"square": 10, "strong": 10, "long": 10, "heavy": 8, "narrow": 20,
          "round": 20, "soft": 22}
_JAW_SHIFT = {"strong": 0.8, "square": 0.7, "narrow": 0.4, "long": 0.1,
              "soft": -0.5, "heavy": -0.9}

_MOUTH = {"wide": 16, "well-shaped": 16, "full": 14, "small": 14,
          "thin": 14, "narrow": 12, "downturned": 8, "uneven": 6}
_MOUTH_SHIFT = {"well-shaped": 1.0, "full": 0.8, "wide": 0.6, "small": 0.1,
                "narrow": -0.3, "thin": -0.6, "downturned": -0.9, "uneven": -1.0}

# Texture rides INSIDE the hair phrase ("collar-length wavy auburn hair"), so
# every value has to read as a single adjective in that slot. Not comeliness-
# biased: curls are not prettier than straight hair, they are just different,
# and this is the cheapest variety in the whole sheet.
_HAIR_TEXTURE = {"straight": 32, "wavy": 26, "thick": 12, "curling": 14,
                 "tightly-curled": 8, "fine": 8}

# A CHILD'S FACE IS NOT YET BONED — the bones that make a nose aquiline or a jaw
# heavy arrive with adolescence. Module-level because BOTH doors need them: the
# roll below, and face_marks() deriving a face for a sheet written before these
# fields existed. (They lived inline in roll_physique first, and the derive path
# went on handing four-year-olds a heavy jaw.)
_NOSE_CHILD = {"small, neat": 40, "snub": 30, "straight": 25, "broad": 5}
_MOUTH_CHILD = {"small": 35, "full": 30, "wide": 20, "well-shaped": 15}
_JAW_CHILD = {"soft": 40, "round": 35, "narrow": 25}
CHILD_FACE_AGE = 13

FACE_KEYS = ("nose", "mouth", "jaw", "hair_texture")

# ---------------------------------------------------------------------------
# FACIAL HAIR — a man's beard, by his faith and his calling
# ---------------------------------------------------------------------------
# The sheet rolled a man head to toe and never gave him a beard, so the dossier
# never said one, the enrichment LLM (which takes describe_physique as canon)
# invented or omitted it at will, and the painter bearded men by chance.
#
# THE SHEET STORES HIS ADULT STYLE — his destiny — and AGE IS APPLIED AT READ
# TIME by beard_of(): nothing under 15, the first down at 15-17, the destiny
# from 18. So a boy stamped at eight grows his beard on his own, with no
# re-roll and no migration. Women never carry the key.
#
# ITS OWN RNG STREAM. roll_physique's stream has a law (the face fields were
# APPENDED LAST so a soul rolled before they existed re-rolls the same body);
# a beard draw inside it would re-colour every existing soul. So the beard is
# one uniform draw from random.Random(f"physique:beard:{cid}"), read through
# the weight row by inverse CDF in the FIXED order below — a later weight tweak
# moves only the souls near a boundary, not everyone.
#
# BY THE PUBLIC FAITH ONLY. secret_religion_id is never consulted anywhere in
# this module — a hidden faith must not reach the face (the same law as
# portrait.FAITH_TOKEN).
FACIAL_HAIR_KEY = "facial_hair"
# The hair-way stamp (roll_physique): which auto-pick a figure's hair uses when the soul has
# chosen no style (adapter.hair_state). Absent = the first pick (before 2026-12-10).
HAIR_WAY_KEY = "hair_way"
HAIR_WAY = 2
FACIAL_HAIR_STYLES = ("clean-shaven", "moustache", "short beard", "pointed beard",
                      "forked beard", "full beard", "long beard")
# The faith argument for a soul KNOWN to follow no faith: it reads the secular
# row. (None / '' means the faith is NOT YET KNOWN — see roll_physique.)
SECULAR = "secular"
BEARD_AGE = 15          # the first down
BEARD_ADULT_AGE = 18    # the destiny, grown in
ELDER_BEARD_AGE = 60    # at stamp time: the long beard is three times as likely

# Weights in FACIAL_HAIR_STYLES order. CATHOLIC LAITY IS THE SECULAR ROW, and
# must stay so: a soul whose faith was not yet known when his beard was first
# derived (the secular fallback) cannot change once his faith is stamped.
_BEARD_SECULAR = (35, 6, 18, 12, 12, 12, 5)
_BEARD_LATIN_CLERGY = (92, 0, 8, 0, 0, 0, 0)
_BEARD_PAGAN_NORTH = (15, 10, 15, 0, 15, 30, 15)
_BEARD_ROWS = {
    # canonical faith id: (laity, clergy)
    "rel_catholic": (_BEARD_SECULAR, _BEARD_LATIN_CLERGY),
    "rel_cathar": (_BEARD_SECULAR, _BEARD_LATIN_CLERGY),
    "rel_orthodox": ((10, 5, 20, 10, 10, 30, 15), (0, 0, 0, 0, 0, 50, 50)),
    "rel_jewish": ((5, 0, 25, 10, 10, 35, 15), (0, 0, 10, 0, 0, 50, 40)),
    "rel_sunni": ((5, 5, 30, 15, 0, 35, 10), (0, 0, 10, 0, 0, 50, 40)),
    "rel_norse": (_BEARD_PAGAN_NORTH, _BEARD_PAGAN_NORTH),
    "rel_slavic": (_BEARD_PAGAN_NORTH, _BEARD_PAGAN_NORTH),
    "rel_tengri": ((25, 35, 15, 15, 0, 10, 0), (25, 35, 15, 15, 0, 10, 0)),
    # Sisters of the Moon (live again, P6): the SECULAR row for laity and for
    # clergy (their clergy are female - the clergy column is never read for a
    # man), so this changes no existing roll; it only records the choice.
    "rel_matriarchal": (_BEARD_SECULAR, _BEARD_SECULAR),
    # rel_atheism and anything unknown: the secular row.
}

# The words, as NOUN PHRASES (the prose law: dealt strings are noun phrases,
# and a clean-shaven man is said positively, never as a negation).
_BEARD_PHRASE = {
    "clean-shaven": "clean-shaven",
    "downy": "the first down of a beard",
    "moustache": "a {} moustache",
    "short beard": "a short {} beard",
    "pointed beard": "a pointed {} beard",
    "forked beard": "a forked {} beard",
    "full beard": "a full {} beard",
    "long beard": "a long {} beard",
}


def _an(word):
    """'a' or 'an' for the face-mark clause ('an aquiline nose')."""
    return "an" if str(word or "")[:1].lower() in "aeiou" else "a"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _wchoice(rng, choices):
    """generator.weighted_choice, but fed from a seeded rng."""
    total = sum(choices.values())
    r = rng.uniform(0, total)
    upto = 0
    for c, w in choices.items():
        if upto + w >= r:
            return c
        upto += w
    return next(iter(choices))


def _bias(base, shift, k):
    """Multiply weights by (1 + k*shift): +shift entries grow with comeliness,
    -shift entries shrink. Weights floor at 0.05 so nothing becomes impossible."""
    return {c: max(0.05, w * (1.0 + k * shift.get(c, 0.0))) for c, w in base.items()}


def _comeliness(traits):
    if "Beautiful/Handsome" in traits:
        return 2
    if "Comely" in traits:
        return 1
    if "Hideous" in traits:
        return -2
    if "Homely" in traits:
        return -1
    return 0


def _frame(traits):
    if "Strong" in traits:
        return 1
    if "Frail" in traits:
        return -1
    return 0


# Fraction of adult height by age (piecewise linear, 1066 children were
# smaller than modern ones but the curve SHAPE serves fine).
_GROWTH = [(0, 0.30), (1, 0.42), (3, 0.55), (5, 0.64), (8, 0.73),
           (10, 0.79), (12, 0.85), (14, 0.92), (16, 0.965), (18, 0.99), (19, 1.0)]


def _growth(age):
    a = max(0, min(19, age))
    for (x0, y0), (x1, y1) in zip(_GROWTH, _GROWTH[1:]):
        if a <= x1:
            return y0 + (y1 - y0) * (a - x0) / (x1 - x0)
    return 1.0


def age_bucket(age):
    if age < 13:
        return "child"
    if age < 20:
        return "youth"
    if age < 50:
        return "adult"
    return "elder"


def _is_female(sex):
    """The module's one sex test: anything not starting 'f' is a man."""
    return str(sex or "").lower().startswith("f")


# ---------------------------------------------------------------------------
# facial hair — the destiny roll (see the tables up top)
# ---------------------------------------------------------------------------


def _beard_faith(religion_id):
    """The canonical PUBLIC faith id for the beard table, or None (= secular).

    Guarded BEFORE resolve_id, which maps an unknown id to Catholicism — the
    same guard portrait._faith_token keeps. An empty id and an unknown id both
    read the secular row, never the Catholic one."""
    rid = str(religion_id or "").strip()
    if not rid:
        return None
    from db import religion_catalog
    if religion_catalog.ALIASES.get(rid, rid) not in religion_catalog.CATALOG:
        return None
    return religion_catalog.resolve_id(rid)


# Entries of a catalog faith's `clergy` dict that describe the office rather
# than name it (who may hold it, whether they wed) — never a role title.
_CLERGY_NON_TITLES = ("restriction", "celibate", "can_marry")


def _faith_clergy_titles(faith):
    """The clergy titles of ONE canonical faith, casefolded — every string
    value of religion_catalog.CATALOG[faith]['clergy'] that names an office."""
    if not faith:
        return frozenset()
    from db import religion_catalog
    table = (religion_catalog.CATALOG.get(faith) or {}).get("clergy") or {}
    return frozenset(v.strip().casefold() for k, v in table.items()
                     if k not in _CLERGY_NON_TITLES and isinstance(v, str) and v.strip())


def _beard_is_clergy(roles, is_noble, faith=None):
    """Clergy for the BEARD: the station resolver the painter dresses by, OR a
    role that is (whole string, any case) one of the clergy titles of his OWN
    public faith — station_of knows neither an Imam nor a Rabbi, nor a Cathar
    Perfect. `faith` is the canonical id from _beard_faith (None for an empty
    or unknown one, which checks no catalog titles), so a Cathar 'Elder' is
    clergy and a Catholic ruler's father 'Elder' is not. The dressing resolver
    itself (outfit_store) is deliberately left alone."""
    if not roles:
        return False
    from db import outfit_store
    if outfit_store.station_of(bool(is_noble), list(roles)) == "clergy":
        return True
    titles = _faith_clergy_titles(faith)
    return bool(titles) and any(str(r or "").strip().casefold() in titles
                                for r in roles)


def _beard_weights(religion_id=None, roles=None, is_noble=None, age=None):
    faith = _beard_faith(religion_id)
    laity, clergy = _BEARD_ROWS.get(faith, (_BEARD_SECULAR, _BEARD_SECULAR))
    w = list(clergy if _beard_is_clergy(roles, is_noble, faith) else laity)
    if age is not None and age >= ELDER_BEARD_AGE:
        w[-1] *= 3          # the long beard, before normalising
    return w


def roll_facial_hair(cid, age=None, religion_id=None, roles=None, is_noble=None):
    """A man's ADULT beard style — one of FACIAL_HAIR_STYLES.

    ONE uniform draw from its own stream, read by inverse CDF over the soul's
    weight row in the fixed style order. `age` is his age AT STAMP TIME (it
    only decides the elder's long-beard boost); `religion_id` his PUBLIC faith
    (None, '' and SECULAR all read the secular row). Deterministic."""
    w = _beard_weights(religion_id, roles, is_noble, age)
    total = float(sum(w))
    u = random.Random(f"physique:beard:{cid}").random()
    target = u * total
    upto = 0.0
    for style, weight in zip(FACIAL_HAIR_STYLES, w):
        upto += weight
        if weight > 0 and target < upto:
            return style
    # Float edge (target rounding onto the total): the last style that can win.
    return next(s for s, wt in zip(reversed(FACIAL_HAIR_STYLES), reversed(w)) if wt > 0)


def stamp_facial_hair_sheet(p, cid, sex, age, religion_id=None, roles=None,
                            is_noble=None):
    """WRITE ONCE: give a man's sheet dict its facial_hair if it has none.

    Returns True when it wrote. Never touches a woman's sheet, a sheet that
    already carries the key, or any other field. `religion_id` is his PUBLIC
    faith; a falsy one stamps the secular row (the caller knows the faith by
    now, or knows there is none)."""
    if not isinstance(p, dict) or _is_female(sex) or p.get(FACIAL_HAIR_KEY):
        return False
    p[FACIAL_HAIR_KEY] = roll_facial_hair(cid, age, religion_id or SECULAR,
                                          roles, is_noble)
    return True


def stamp_facial_hair_json(raw, cid, sex, age, religion_id=None, roles=None,
                           is_noble=None):
    """stamp_facial_hair_sheet over a stored JSON sheet: returns the new JSON,
    or `raw` untouched when there is nothing to write (a woman, an empty or
    unparseable sheet, a sheet already stamped)."""
    p = get_physique(raw)
    if p is None or not stamp_facial_hair_sheet(p, cid, sex, age, religion_id,
                                                roles, is_noble):
        return raw
    return json.dumps(p)


# ---------------------------------------------------------------------------
# the roll
# ---------------------------------------------------------------------------


def roll_physique(cid, sex, age, physical_traits=None, visible_traits=None,
                  religion_id=None, roles=None, is_noble=None):
    """Roll the full sheet for one soul. Age in years; sex 'Male'/'Female'
    (any casing). Returns a plain dict ready for json.dumps.

    FACIAL HAIR (men only) is stamped here when the caller KNOWS the soul's
    public faith: pass `religion_id` (a faith id, or SECULAR for a soul known
    to follow none) plus his `roles` / `is_noble` for the clergy test. With no
    religion_id the faith is not known yet — the sheet goes out WITHOUT the key
    and the site that assigns the faith stamps it (stamp_facial_hair /
    stamp_facial_hair_sheet); a keyless sheet reads the secular derivation
    meanwhile. The beard never draws from this function's rng stream."""
    traits = list(physical_traits or [])
    if visible_traits:
        traits.extend(visible_traits)
    rng = random.Random(f"physique:{cid}")
    fem = str(sex or "").lower().startswith("f")
    B = _comeliness(traits)
    F = _frame(traits)
    giant = "Giant" in traits
    dwarf = "Dwarf" in traits
    albino = "Albino" in traits
    hunch = "Hunchbacked" in traits
    gluttonous = "Gluttonous" in traits
    # Lazy goes SOFT where Gluttonous goes STOUT (the user, 2026-09-10): a
    # milder lean toward the heavier shapes, and the plump band kept at its
    # full weight rather than halved as it is for everyone else.
    lazy = "Lazy" in traits and not gluttonous
    plump_ok = age < 13 or gluttonous or lazy

    # --- height: roll the ADULT target, then scale by the growth curve ------
    if giant:
        adult_h = rng.uniform(193, 208)
    elif dwarf:
        adult_h = rng.uniform(122, 145)
    else:
        adult_h = rng.gauss(157.0 if fem else 168.0, 5.5 if fem else 6.0)
        if F > 0:
            adult_h += 2.0
    height_cm = int(round(adult_h * _growth(age)))

    # --- body shape (summary) ------------------------------------------------
    if F < 0:
        shape = _wchoice(rng, {"slight": 55, "lean": 35, "average": 10})
    elif giant:
        shape = "broad"
    elif dwarf:
        shape = "stocky"
    elif age < 13:
        if F > 0:
            shape = _wchoice(rng, {"broad": 50, "stocky": 30, "average": 20})
        else:
            shape = _wchoice(rng, {"slight": 40, "lean": 30, "average": 25, "stocky": 5})
    elif gluttonous:
        if F > 0:
            shape = _wchoice(rng, {"broad": 60, "stout": 40})
        else:
            shape = _wchoice(rng, {"stout": 40, "stocky": 30, "broad": 20, "average": 10})
    elif F > 0:
        shape = _wchoice(rng, {"broad": 50, "stocky": 30, "average": 20})
    elif lazy:
        shape = _wchoice(rng, {"average": 35, "stocky": 25, "stout": 15,
                               "lean": 12, "broad": 8, "slight": 5})
    else:
        shape = _wchoice(rng, {"average": 34, "lean": 22, "stocky": 16,
                               "slight": 12, "stout": 3, "broad": 8})

    # --- body fat, conditioned on shape --------------------------------------
    fat_by_shape = {
        "slight": {"gaunt": 25, "lean": 55, "average": 20},
        "lean": {"gaunt": 10, "lean": 60, "average": 30},
        "average": {"lean": 20, "average": 60, "soft": 30 if lazy else 20},
        "stocky": {"average": 45, "soft": 40, "stout-fat": 15 if plump_ok else 7.5},
        "stout": {"average": 10, "soft": 45, "stout-fat": 45 if plump_ok else 22.5},
        "broad": {"lean": 10, "average": 45, "soft": 35, "stout-fat": 10 if plump_ok else 5},
    }
    fat_w = dict(fat_by_shape[shape])
    if age < 10:
        # Puppy-soft childhood: no gaunt babies unless the shape forces lean.
        fat_w.pop("gaunt", None)
        fat_w["soft"] = fat_w.get("soft", 0) + 15
    body_fat = _wchoice(rng, fat_w)

    # --- weight DERIVED from height x shape x fat (BMI band) ----------------
    bmi = {"gaunt": 17.0, "lean": 20.0, "average": 23.0,
           "soft": 26.5, "stout-fat": 30.5}[body_fat]
    bmi += {"slight": -1.0, "lean": -0.5, "average": 0.0,
            "stocky": 1.0, "stout": 2.0, "broad": 1.5}[shape]
    bmi += rng.uniform(-0.8, 0.8)
    if age < 13:
        bmi = max(14.5, bmi - 4.0)
    elif age < 18:
        bmi = max(16.0, bmi - 1.5)
    _w = bmi * (height_cm / 100.0) ** 2
    # Whole kilos read best, but an infant's 3 kg must not round its BMI
    # out of the human band — small bodies keep one decimal.
    weight_kg = round(_w, 1) if _w < 20 else int(round(_w))

    # --- torso & limbs --------------------------------------------------------
    if hunch:
        shoulders = "sloped"
    elif F > 0:
        shoulders = _wchoice(rng, {"broad": 55, "massive": 20, "average": 25})
    elif F < 0:
        shoulders = _wchoice(rng, {"sloped": 50, "narrow": 35, "average": 15})
    elif fem:
        shoulders = _wchoice(rng, {"narrow": 25, "sloped": 18, "average": 42, "broad": 13, "massive": 2})
    else:
        shoulders = _wchoice(rng, {"narrow": 10, "sloped": 14, "average": 41, "broad": 30, "massive": 5})

    chest_w = {"flat": 20, "average": 50, "deep": 22, "barrel": 8}
    if F > 0 or shape in ("broad", "stocky"):
        chest_w = {"flat": 4, "average": 26, "deep": 45, "barrel": 25}
    elif F < 0 or shape == "slight":
        chest_w = {"flat": 45, "average": 45, "deep": 9, "barrel": 1}
    chest = _wchoice(rng, chest_w)

    if F > 0:
        arms = _wchoice(rng, {"thick": 48, "brawny": 52})  # a beefcake — never sinewy
    elif F < 0:
        arms = _wchoice(rng, {"thin": 65, "average": 25, "sinewy": 10})
    else:
        arms_w = {"thin": 12, "average": 44, "sinewy": 20, "thick": 18, "brawny": 6}
        if shape in ("lean", "slight"):
            arms_w = {"thin": 25, "average": 30, "sinewy": 35, "thick": 8, "brawny": 2}
        elif shape in ("stout", "broad"):
            arms_w = {"thin": 3, "average": 27, "sinewy": 10, "thick": 40, "brawny": 20}
        arms = _wchoice(rng, arms_w)

    waist_center = {"gaunt": 0, "lean": 1, "average": 2, "soft": 3, "stout-fat": 4}[body_fat]
    waist_center += {"slight": -1, "lean": 0, "average": 0, "stocky": 0, "stout": 1, "broad": 0}[shape]
    if fem and B > 0:
        waist_center -= 1  # comeliness harmonises the waist-hip line
    waist = ["narrow", "trim", "average", "thick", "heavy"][max(0, min(4, waist_center))]

    if fem:
        hips = _wchoice(rng, _bias({"narrow": 15, "average": 40, "wide": 45},
                                   {"wide": 0.5, "narrow": -0.5}, 0.3 * B))
    else:
        hips = _wchoice(rng, {"narrow": 40, "average": 50, "wide": 10})

    legs = _wchoice(rng, _bias({"short": 25, "proportionate": 55, "long": 20},
                               {"proportionate": 0.5, "long": 0.6, "short": -0.8}, 0.35 * B))
    feet = _wchoice(rng, {"small": 30, "average": 55, "large": 15} if fem
                    else {"small": 12, "average": 55, "large": 33})

    bust = None
    if fem and age >= 14:
        bust_by_fat = {
            "gaunt": {"flat": 40, "small": 40, "modest": 20},
            "lean": {"flat": 12, "small": 40, "modest": 38, "full": 10},
            "average": {"small": 15, "modest": 45, "full": 30, "ample": 10},
            "soft": {"small": 5, "modest": 25, "full": 45, "ample": 25},
            "stout-fat": {"modest": 15, "full": 35, "ample": 50},
        }
        bw = dict(bust_by_fat[body_fat])
        if hips == "wide":
            for k in ("full", "ample"):
                if k in bw:
                    bw[k] *= 1.3
        bust = _wchoice(rng, bw)

    # --- the head -------------------------------------------------------------
    eye_shape = _wchoice(rng, _bias(
        {"round": 18, "almond": 22, "hooded": 18, "deep-set": 14, "narrow": 12, "wide-set": 16},
        {"almond": 1.0, "wide-set": 0.7, "round": 0.2, "deep-set": -0.7, "narrow": -0.8},
        0.45 * B))
    eye_colour = _wchoice(rng, {"brown": 40, "hazel": 20, "blue": 18, "grey": 14, "green": 8})
    # Albinism takes the eyes too. The complexion and hair branches below have
    # always honoured it, but the eye roll ran free — so a correctly-rolled
    # albino still came out brown-eyed while the painter's own mark for the
    # trait says pale pink-grey, and the two clauses fought inside one prompt.
    if albino:
        eye_colour = "pale pink-grey"

    face_w = _bias(
        {"oval": 20, "round": 18, "long": 15, "square": 14, "heart": 12, "angular": 12, "gaunt": 9},
        {"oval": 1.0, "heart": 0.8, "round": 0.1, "angular": -0.4, "gaunt": -1.0},
        0.45 * B)
    # The FACE follows the BODY: a fleshy body has no sunken face, a starved one
    # no round one. (A stout-fat soul used to roll "gaunt" at the base 9.)
    if body_fat == "gaunt":
        face_w["gaunt"] = face_w.get("gaunt", 5) * 3
        face_w["round"] = face_w.get("round", 18) * 0.4
    elif body_fat in ("soft", "stout-fat"):
        face_w.pop("gaunt", None)
    if age < 13:
        face_w = {"round": 55, "oval": 25, "heart": 15, "long": 5}
    if B >= 2:
        face_w.pop("gaunt", None)  # a sunken, gaunt face is no beauty's
    face_shape = _wchoice(rng, face_w)

    if albino:
        complexion = "pale"
    else:
        # COMPLEXION IS EARNED BY AGE, not dealt flat: "weathered" means decades
        # of sun and work (a fifteen-year-old rolled it under the old table and
        # her dossier read "a weathered oval face"), and pox scars want some
        # years too. The base five are ageless; the marks of time join by band.
        comp_w = {"fair": 16.0, "pale": 12.0, "ruddy": 16.0, "freckled": 12.0,
                  "tanned": 16.0}
        if age >= 16:
            comp_w["pocked"] = 5.0
            comp_w["blotchy"] = 5.0
        if age >= 35:
            comp_w["weathered"] = 10.0
        if age >= 50:
            comp_w["weathered"] *= 2.5
        if age >= 65:
            # An elder's skin should usually read weathered, rarely porcelain.
            comp_w["weathered"] *= 1.5
            comp_w["fair"] *= 0.7
            comp_w["pale"] *= 0.7
        comp_w = _bias(comp_w,
                       {"fair": 0.8, "freckled": 0.3, "tanned": 0.2, "weathered": -0.4,
                        "pocked": -1.0, "blotchy": -1.0},
                       0.45 * B)
        # Comeliness guards, applied AFTER the bias (a pop beats a floor):
        # blotchy is pure disfigurement — "comely and blotchy" is a contradiction,
        # so anyone Comely or better never rolls it. Old pox scars on a comely
        # face are a human story, kept RARE (x0.3); the truly Beautiful bear no
        # blemish at all. Weathered stays for both — with the age band it only
        # appears at 35+, where weather-beaten can be handsome.
        if B >= 1:
            comp_w.pop("blotchy", None)
            if "pocked" in comp_w:
                comp_w["pocked"] *= 0.3
        if B >= 2:
            comp_w.pop("pocked", None)
        complexion = _wchoice(rng, comp_w)

    if albino:
        hair_colour = "white"
    else:
        hair_w = {"dark-brown": 22, "brown": 22, "black": 10, "chestnut": 12,
                  "fair": 10, "flaxen": 8, "auburn": 8, "red": 6}
        if age > 40:
            grey = min(70.0, (age - 40) * 3.0)
            hair_w = {k: v * max(0.25, 1.0 - grey / 100.0) for k, v in hair_w.items()}
            hair_w["grey"] = grey
            if age > 58:
                hair_w["white"] = (age - 58) * 4.0
                if not fem:
                    hair_w["balding"] = (age - 50) * 2.0
        hair_colour = _wchoice(rng, hair_w)

    if hair_colour == "balding":
        hair_length = "shorn"
    elif fem:
        hair_length = _wchoice(rng, {"waist": 18, "long": 30, "shoulder": 32, "collar": 15, "cropped": 4, "shorn": 1})
    else:
        hair_length = _wchoice(rng, {"collar": 26, "cropped": 30, "shoulder": 22, "shorn": 12, "long": 8, "waist": 2})

    # --- the face, in nouns (see the tables up top) ---------------------------
    # APPENDED LAST, and it has to stay last: every roll above keeps its exact
    # position in the rng stream this way, so a soul rolled before these fields
    # existed re-rolls the same body with a face added, rather than a different
    # person. (Inserting these mid-sequence would have silently re-coloured the
    # hair and complexion of every soul in every existing world.)
    # A CHILD'S FACE IS NOT YET BONED. The bones that make a nose aquiline or a
    # jaw heavy arrive with adolescence — a nine-year-old was rolling "a heavy
    # jaw" and leading the painter's prompt on it. Same rule the face_shape roll
    # already keeps a few lines up (children roll round and oval, not gaunt).
    # Each branch still makes exactly one _wchoice call, so the stream is the
    # same length either way.
    if age < CHILD_FACE_AGE:
        nose_w, mouth_w, jaw_w = _NOSE_CHILD, _MOUTH_CHILD, _JAW_CHILD
    else:
        nose_w, mouth_w = _NOSE, _MOUTH
        jaw_w = _JAW_F if fem else _JAW_M
    nose = _wchoice(rng, _bias(nose_w, _NOSE_SHIFT, 0.45 * B))
    mouth = _wchoice(rng, _bias(mouth_w, _MOUTH_SHIFT, 0.45 * B))
    jaw = _wchoice(rng, _bias(jaw_w, _JAW_SHIFT, 0.45 * B))
    hair_texture = _wchoice(rng, _HAIR_TEXTURE)

    sheet = {
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "body_fat": body_fat,
        "body_shape": shape,
        "shoulders": shoulders,
        "chest": chest,
        "arms": arms,
        "waist": waist,
        "hips": hips,
        "legs": legs,
        "feet": feet,
        "bust": bust,
        "hair_length": hair_length,
        "hair_colour": hair_colour,
        "hair_texture": hair_texture,
        "eye_shape": eye_shape,
        "eye_colour": eye_colour,
        "face_shape": face_shape,
        "complexion": complexion,
        "nose": nose,
        "mouth": mouth,
        "jaw": jaw,
    }
    # THE SEAT (appearance epic, 2026-09-28): its OWN stream, after every draw
    # above, so the physique:{cid} stream is exactly what it was.
    sheet["buttocks"] = roll_buttocks(cid, sex, age, body_fat, hips)
    # Its OWN stream (roll_facial_hair), after every draw above — the body is
    # the same body whether or not a beard is stamped.
    if religion_id and not fem:
        stamp_facial_hair_sheet(sheet, cid, sex, age, religion_id, roles, is_noble)
    # HAIR WAY (wardrobe variety, 2026-12-10): a NEW sheet's figure wears its hair in any of
    # the styles its length allows (spikes/mannequin/gamemap/adapter.hair_state, a pick of its
    # own by cid); a sheet without the stamp keeps the older pick, so no existing figure moves.
    # A constant: no stream is drawn.
    sheet[HAIR_WAY_KEY] = HAIR_WAY
    return sheet


# ---------------------------------------------------------------------------
# THE SEAT — buttocks (appearance epic, 2026-09-28)
# ---------------------------------------------------------------------------
# Rolled like the bust: conditioned on body fat (the band it must sit in),
# nudged by the hips and by sex. ONE draw from its own stream
# `physique-seat:{cid}`, AFTER the main roll — roll_physique's `physique:{cid}`
# stream is untouched, so every other field of every sheet is the same body.
# A child's is not yet shaped: a narrow childish table. A sheet rolled before
# this field existed has no key, and every reader treats it as absent.
BUTTOCKS = ("flat", "slight", "average", "round", "full")
_BUTTOCKS_BY_FAT = {
    "gaunt": {"flat": 45, "slight": 40, "average": 15},
    "lean": {"flat": 20, "slight": 45, "average": 30, "round": 5},
    "average": {"flat": 5, "slight": 20, "average": 50, "round": 20, "full": 5},
    "soft": {"slight": 10, "average": 35, "round": 35, "full": 20},
    "stout-fat": {"average": 15, "round": 35, "full": 50},
}
_BUTTOCKS_CHILD = {"flat": 25, "slight": 45, "average": 30}


def roll_buttocks(cid, sex, age, body_fat, hips):
    """The seat, from its own stream. One _wchoice either way."""
    rng = random.Random(f"physique-seat:{cid}")
    if age is not None and age < CHILD_FACE_AGE:
        return _wchoice(rng, _BUTTOCKS_CHILD)
    w = dict(_BUTTOCKS_BY_FAT.get(body_fat) or _BUTTOCKS_BY_FAT["average"])
    fuller, flatter = ("round", "full"), ("flat", "slight")
    if hips == "wide":
        for k in fuller:
            if k in w:
                w[k] *= 1.4
    elif hips == "narrow":
        for k in flatter:
            if k in w:
                w[k] *= 1.3
    for k in (fuller if _is_female(sex) else flatter):
        if k in w:
            w[k] *= 1.25
    return _wchoice(rng, w)


# ---------------------------------------------------------------------------
# THE AXIS CATALOGUE — one source of truth for every physical field
# ---------------------------------------------------------------------------
# The wizard's Appearance step (GET /api/wizard/options -> appearance_axes),
# the attraction tastes (db/taste.py reads the ordinal scales from here), the
# resemblance pass and the server's own pick gate all read THESE lists, so
# they cannot drift. Ordinal scales are in order, low to high; the orders are
# taste.py's, which set them first (a broad frame sits below a stout one:
# physique ranks shapes by the heft it gives them when it derives weight).
# `weight_kg` is NOT an axis — it is derived, never chosen.
# The light hair a tanned line never carries, and the albino's eye.
LIGHT_HAIR_VALUES = ("fair", "flaxen", "auburn", "red")
_ALBINO_EYES_VALUE = "pale pink-grey"
# The vampire's eye (mirrors portrait.VAMPIRE_EYES; portrait imports this module,
# so it is copied, and a probe checks the two agree).
_VAMPIRE_EYES_VALUE = "blood-red"
BODY_SHAPE_SCALE = ("slight", "lean", "average", "stocky", "broad", "stout")
BODY_FAT_SCALE = ("gaunt", "lean", "average", "soft", "stout-fat")
ORDINAL_SCALES = {
    "body_shape": BODY_SHAPE_SCALE,
    "body_fat": BODY_FAT_SCALE,
    "shoulders": ("narrow", "sloped", "average", "broad", "massive"),
    "chest": ("flat", "average", "deep", "barrel"),
    "arms": ("thin", "average", "sinewy", "thick", "brawny"),
    "waist": ("narrow", "trim", "average", "thick", "heavy"),
    "hips": ("narrow", "average", "wide"),
    "legs": ("short", "proportionate", "long"),
    "feet": ("small", "average", "large"),
    "bust": ("flat", "small", "modest", "full", "ample"),
    "buttocks": BUTTOCKS,
    "hair_length": ("shorn", "cropped", "collar", "shoulder", "long", "waist"),
}
# A picked height is in whole centimetres, an ORDINARY height: a Giant or a
# Dwarf has the trait's height and the pick is locked.
HEIGHT_PICKS = tuple(range(140, 194, 2))
_BOTH = ("Male", "Female")
_PICK_HAIR = ("dark-brown", "brown", "black", "chestnut", "fair", "flaxen",
              "auburn", "red")


def _axis(key, label, group, kind, values, sexes=_BOTH, min_age=None, **extra):
    row = {"key": key, "label": label, "group": group, "kind": kind,
           "values": list(values), "sexes": list(sexes), "min_age": min_age}
    row.update(extra)
    return row


AXES = (
    _axis("height_cm", "Height", "build", "ordinal", HEIGHT_PICKS, unit="cm"),
    _axis("body_shape", "Build", "build", "ordinal", ORDINAL_SCALES["body_shape"]),
    _axis("body_fat", "Body fat", "build", "ordinal", ORDINAL_SCALES["body_fat"]),
    _axis("shoulders", "Shoulders", "build", "ordinal", ORDINAL_SCALES["shoulders"]),
    _axis("chest", "Chest", "build", "ordinal", ORDINAL_SCALES["chest"]),
    _axis("arms", "Arms", "build", "ordinal", ORDINAL_SCALES["arms"]),
    _axis("waist", "Waist", "build", "ordinal", ORDINAL_SCALES["waist"]),
    _axis("hips", "Hips", "build", "ordinal", ORDINAL_SCALES["hips"]),
    _axis("legs", "Legs", "build", "ordinal", ORDINAL_SCALES["legs"]),
    _axis("feet", "Feet", "build", "ordinal", ORDINAL_SCALES["feet"]),
    _axis("bust", "Bust", "build", "ordinal", ORDINAL_SCALES["bust"],
          sexes=("Female",), min_age=14),
    _axis("buttocks", "Buttocks", "build", "ordinal", ORDINAL_SCALES["buttocks"]),
    _axis("face_shape", "Face shape", "face", "categorical",
          ("oval", "round", "long", "square", "heart", "angular", "gaunt")),
    _axis("eye_shape", "Eye shape", "face", "categorical",
          ("round", "almond", "hooded", "deep-set", "narrow", "wide-set")),
    _axis("eye_colour", "Eye colour", "face", "categorical",
          ("brown", "hazel", "blue", "grey", "green")),
    _axis("nose", "Nose", "face", "categorical", tuple(_NOSE)),
    _axis("mouth", "Mouth", "face", "categorical", tuple(_MOUTH)),
    _axis("jaw", "Jaw", "face", "categorical", tuple(_JAW_M)),
    # The marks of time are earned by age (the age rows in COUPLING_RULES).
    _axis("complexion", "Skin", "colouring", "categorical",
          ("fair", "pale", "ruddy", "freckled", "tanned", "pocked", "blotchy",
           "weathered")),
    _axis("hair_colour", "Hair colour", "colouring", "categorical", _PICK_HAIR),
    _axis("hair_length", "Hair length", "colouring", "ordinal",
          ORDINAL_SCALES["hair_length"]),
    _axis("hair_texture", "Hair texture", "colouring", "categorical",
          tuple(_HAIR_TEXTURE)),
    _axis("facial_hair", "Facial hair", "facial_hair", "categorical",
          FACIAL_HAIR_STYLES, sexes=("Male",), min_age=BEARD_AGE),
)
AXIS_BY_KEY = {a["key"]: a for a in AXES}

# ---- the couplings, as DATA -------------------------------------------------
# One row: when field `if.field` holds a value in `if.in`, field `ban.field`
# may not hold any of `ban.values`. A row is read BOTH ways: with the `if`
# side fixed it bans the `ban` values, and with a banned value fixed it bans
# the `if` values. An AGE row has no `if.field`: `if.max_age` alone — a soul
# of that age or younger may not hold the banned values (the marks of time
# are earned by age, as in the roll). The wizard greys by these very rows (appearance_rules) and
# the server's allowed() / reconcile() evaluate the same list, so the two
# cannot drift. Every row matches what roll_physique itself can produce: a
# rolled body never breaks one, bar the rare gaunt-bodied round face the roll
# merely discourages and the tanned skin's light hair the skin line settles
# after the roll. `if.min_age` keeps a row to the grown: a child's puppy fat,
# face and seat come from its own tables.
def _rule(if_field, if_in, ban_field, ban_values, reason, min_age=None):
    cond = {"field": if_field, "in": list(if_in)}
    if min_age is not None:
        cond["min_age"] = min_age        # a child keeps its own table
    return {"if": cond,
            "ban": {"field": ban_field, "values": list(ban_values)},
            "reason": reason}


def _age_rule(max_age, ban_field, ban_values, reason):
    return {"if": {"max_age": max_age},
            "ban": {"field": ban_field, "values": list(ban_values)},
            "reason": reason}


COUPLING_RULES = (
    _rule("body_fat", ("soft", "stout-fat"), "face_shape", ("gaunt",),
          "a fleshy body has no gaunt face", min_age=CHILD_FACE_AGE),
    _rule("body_fat", ("gaunt",), "face_shape", ("round",),
          "a gaunt body has no round face", min_age=CHILD_FACE_AGE),
    _rule("body_shape", ("slight", "lean"), "body_fat", ("soft", "stout-fat"),
          "a slight or lean frame carries no heavy flesh", min_age=10),
    _rule("body_shape", ("average",), "body_fat", ("gaunt", "stout-fat"),
          "an average frame is neither gaunt nor stout", min_age=10),
    _rule("body_shape", ("stocky", "stout"), "body_fat", ("gaunt", "lean"),
          "a stocky or stout frame is not lean", min_age=10),
    _rule("body_shape", ("broad",), "body_fat", ("gaunt",),
          "a broad frame is not gaunt", min_age=10),
    _rule("body_fat", ("gaunt",), "waist", ("average", "thick", "heavy"),
          "a gaunt body has a narrow waist"),
    _rule("body_fat", ("lean",), "waist", ("thick", "heavy"),
          "a lean body has no thick waist"),
    _rule("body_fat", ("average",), "waist", ("heavy",),
          "an average body has no heavy waist"),
    _rule("body_fat", ("soft",), "waist", ("narrow",),
          "a soft body has no narrow waist"),
    _rule("body_fat", ("stout-fat",), "waist", ("narrow", "trim"),
          "a stout body has no trim waist"),
    _rule("body_fat", ("gaunt",), "bust", ("full", "ample"),
          "the bust keeps to the body's flesh"),
    _rule("body_fat", ("lean",), "bust", ("ample",),
          "the bust keeps to the body's flesh"),
    _rule("body_fat", ("average", "soft"), "bust", ("flat",),
          "the bust keeps to the body's flesh"),
    _rule("body_fat", ("stout-fat",), "bust", ("flat", "small"),
          "the bust keeps to the body's flesh"),
    _rule("body_fat", ("gaunt",), "buttocks", ("round", "full"),
          "the seat keeps to the body's flesh", min_age=CHILD_FACE_AGE),
    _rule("body_fat", ("lean",), "buttocks", ("full",),
          "the seat keeps to the body's flesh", min_age=CHILD_FACE_AGE),
    _rule("body_fat", ("soft",), "buttocks", ("flat",),
          "the seat keeps to the body's flesh", min_age=CHILD_FACE_AGE),
    _rule("body_fat", ("stout-fat",), "buttocks", ("flat", "slight"),
          "the seat keeps to the body's flesh", min_age=CHILD_FACE_AGE),
    _rule("complexion", ("tanned",), "hair_colour", LIGHT_HAIR_VALUES,
          "a tanned skin carries dark hair"),
    _rule("hair_colour", ("balding",), "hair_length",
          ("cropped", "collar", "shoulder", "long", "waist"),
          "a balding head is shorn"),
    _age_rule(15, "complexion", ("pocked", "blotchy"),
              "pox scars and blotches want some years"),
    _age_rule(34, "complexion", ("weathered",),
              "weathering is decades of sun and work"),
)


def _cond_holds(cond, sheet, age):
    """Does a row's `if` hold for this sheet (or picks dict) at this age? An
    unknown age reads as an adult of thirty, like the rest of this module."""
    a = 30 if age is None else age
    if "max_age" in cond and a > cond["max_age"]:
        return False
    if "min_age" in cond and a < cond["min_age"]:
        return False
    if "field" in cond:
        return sheet.get(cond["field"]) in cond["in"]
    return True


def _age_banned(f, age):
    """The values of `f` the age rows forbid at this age."""
    out = set()
    for r in COUPLING_RULES:
        if "field" not in r["if"] and r["ban"]["field"] == f \
                and _cond_holds(r["if"], {}, age):
            out.update(r["ban"]["values"])
    return out

# ---- the traits, as DATA ------------------------------------------------------
# THE TRAIT OUTRANKS THE SHEET (portrait.MARK_OVERRIDES). `locks` fixes a
# field to a value — or, with None, to whatever the trait itself makes of it
# (a Giant's height, a Homely face's dealt flaws), which no pick may name.
# `bans` removes values. The wizard shows a locked field with the reason; the
# server rejects a pick against either.
def _trait(trait, reason, locks=None, bans=None):
    return {"trait": trait, "locks": dict(locks or {}),
            "bans": {k: list(v) for k, v in (bans or {}).items()},
            "reason": reason}


TRAIT_RULES = (
    _trait("Albino", "an albino is pale, white-haired and pale-eyed",
           locks={"hair_colour": "white", "complexion": "pale",
                  "eye_colour": _ALBINO_EYES_VALUE}),
    # A VAMPIRE'S EYES (user, 2026-11-04: "vampires and albinos shouldn't get to
    # pick eye colour"). The painter already paints VAMPIRE_EYES over any sheet;
    # this lets the wizard show the row locked, as it does for an Albino. Vampire
    # is a HIDDEN trait: the client reads it (appearance.ts lookCtx), the server's
    # physique calls are handed physical traits only, so no NPC vampire's sheet
    # or prose is touched and the secret never reaches the face.
    _trait("Vampire", "a vampire's eyes are blood-red",
           locks={"eye_colour": _VAMPIRE_EYES_VALUE}),
    _trait("Blind", "the blind eye is clouded", locks={"eye_colour": None}),
    _trait("Giant", "a giant's height and frame are the trait's",
           locks={"height_cm": None, "body_shape": "broad", "jaw": "heavy"}),
    _trait("Dwarf", "a dwarf's height and frame are the trait's",
           locks={"height_cm": None, "body_shape": "stocky"}),
    _trait("Hunchbacked", "a hunched back slopes the shoulders",
           locks={"shoulders": "sloped"}),
    _trait("Strong", "the strong are built broad and brawny",
           bans={"body_shape": ("slight", "lean"),
                 "shoulders": ("narrow", "sloped"),
                 "arms": ("thin", "average", "sinewy")}),
    _trait("Frail", "the frail are built slight",
           bans={"body_shape": ("stocky", "stout", "broad"),
                 "shoulders": ("broad", "massive"),
                 "arms": ("thick", "brawny")}),
    _trait("Beautiful/Handsome", "a beauty bears no blemish",
           bans={"face_shape": ("gaunt",), "complexion": ("pocked", "blotchy")}),
    _trait("Comely", "the comely are never blotchy",
           bans={"complexion": ("blotchy",)}),
    _trait("Homely", "a homely face has its own dealt features",
           locks={"nose": None, "mouth": None, "jaw": None}),
    _trait("Hideous", "a hideous face has its own dealt features",
           locks={"nose": None, "mouth": None, "jaw": None}),
)


def _table(f, sex, age):
    """Every value the ROLL could give this (sex, age) for field `f` — the
    soul's own table, in scale order for an ordinal. Children keep theirs."""
    fem = _is_female(sex)
    a = 30 if age is None else age
    if f == "height_cm":
        return ()
    if f == "bust":
        return ORDINAL_SCALES["bust"] if (fem and a >= 14) else ()
    if f == "facial_hair":
        return FACIAL_HAIR_STYLES if (not fem and a >= BEARD_AGE) else ()
    if f == "buttocks":
        return (tuple(v for v in BUTTOCKS if v in _BUTTOCKS_CHILD)
                if a < CHILD_FACE_AGE else BUTTOCKS)
    if f == "body_fat":
        return tuple(v for v in BODY_FAT_SCALE if not (a < 10 and v == "gaunt"))
    if f == "body_shape":
        return tuple(v for v in BODY_SHAPE_SCALE if not (a < 13 and v == "stout"))
    if f == "face_shape":
        return (("round", "oval", "heart", "long") if a < CHILD_FACE_AGE
                else tuple(AXIS_BY_KEY["face_shape"]["values"]))
    if f == "nose":
        return tuple(_NOSE_CHILD) if a < CHILD_FACE_AGE else tuple(_NOSE)
    if f == "mouth":
        return tuple(_MOUTH_CHILD) if a < CHILD_FACE_AGE else tuple(_MOUTH)
    if f == "jaw":
        return tuple(_JAW_CHILD) if a < CHILD_FACE_AGE else tuple(_JAW_M)
    if f == "complexion":
        banned = _age_banned("complexion", a)
        return tuple(v for v in AXIS_BY_KEY["complexion"]["values"] if v not in banned)
    if f == "hair_colour":
        out = list(_PICK_HAIR)
        if a > 40:
            out.append("grey")
        if a > 58:
            out.append("white")
            if not fem:
                out.append("balding")
        return tuple(out)
    if f in ORDINAL_SCALES:
        return ORDINAL_SCALES[f]
    ax = AXIS_BY_KEY.get(f)
    return tuple(ax["values"]) if ax else ()


def _pickable(f, sex, age):
    """The values the WIZARD offers for field `f` to this (sex, age): the
    axis's own list, gated by sex and minimum age (the age ROWS do the rest)."""
    ax = AXIS_BY_KEY.get(f)
    if ax is None:
        return ()
    if sex is not None and str(sex).capitalize() not in ax["sexes"]:
        return ()
    a = 30 if age is None else age
    if ax["min_age"] is not None and a < ax["min_age"]:
        return ()
    return tuple(ax["values"])


def _rows_against(f, sheet, age=None):
    """Values of `f` the coupling rows ban, given the other fields of `sheet`
    (a sheet or a picks dict) and the soul's age. Both directions of every
    field row; an age row one way."""
    banned = set()
    for r in COUPLING_RULES:
        cond = r["if"]
        a = cond.get("field")
        b, V = r["ban"]["field"], r["ban"]["values"]
        if b == f and a != f and _cond_holds(cond, sheet, age):
            banned.update(V)
        if (a is not None and a == f and b != f and sheet.get(b) in V
                and _cond_holds({k: v for k, v in cond.items() if k not in ("field", "in")},
                                sheet, age)):
            banned.update(cond["in"])
    return banned


def _trait_gate(f, values, traits):
    """(values after every trait's locks and bans, locked?)."""
    vals = list(values)
    for row in TRAIT_RULES:
        if row["trait"] not in (traits or ()):
            continue
        if f in row["locks"]:
            v = row["locks"][f]
            return ([] if v is None else [v]), True
        if f in row["bans"]:
            vals = [x for x in vals if x not in row["bans"][f]]
    return vals, False


def _allowed_values(p, f, sex, age, traits, couplings=True):
    """Every value the soul's own table, its traits and (optionally) the
    couplings against the rest of its sheet allow for field `f`."""
    vals, _locked = _trait_gate(f, _table(f, sex, age), traits)
    if couplings:
        banned = _rows_against(f, p or {}, age)
        vals = [v for v in vals if v not in banned]
    return vals


def allowed(field, picks, sex, age, traits=None):
    """The values the wizard may offer for `field`, given the OTHER picks, the
    soul's sex and age and its traits — the server's side of the greying, from
    the same data rows the client reads (appearance_axes / appearance_rules).
    A height is a list of centimetres. Empty = nothing may be picked there."""
    others = {k: v for k, v in (picks or {}).items() if k != field}
    if field == "height_cm":
        vals, _locked = _trait_gate(field, HEIGHT_PICKS if _pickable(field, sex, age)
                                    else (), traits)
        return list(vals)
    vals, locked = _trait_gate(field, _pickable(field, sex, age), traits)
    if locked:
        # A trait's lock is shown, not chosen: the locked value is the only one.
        return list(vals)
    banned = _rows_against(field, others, age)
    return [v for v in vals
            if v not in banned and not _strands_partner(field, v, others, sex, age, traits)]


def _strands_partner(field, v, others, sex, age, traits):
    """Would `v` on `field` leave some OTHER field with no value its table, its
    traits and the couplings allow? A Strong soul's trait bans slight and lean
    frames, so a picked gaunt flesh (which an average or broad frame bans) can
    never be honoured: reconcile moved the frame to average and left a banned
    pair on the sheet. An unpicked partner field is checked against the traits
    that gate it; a picked one is already handled by `_rows_against`."""
    tentative = dict(others)
    tentative[field] = v
    partners = set()
    for r in COUPLING_RULES:
        a = r["if"].get("field")
        b = r["ban"]["field"]
        if a is None:
            continue
        if b == field and a != field:
            partners.add(a)
        elif a == field and b != field:
            partners.add(b)
    for g in partners:
        if g in others or g == "height_cm":
            continue
        free, locked = _trait_gate(g, _table(g, sex, age), traits)
        if locked or not free:
            continue
        banned = _rows_against(g, tentative, age)
        if all(x in banned for x in free):
            return True
    return False


_BLANK_PICK = (None, "", "random", "any", "Random", "Any")


def normalise_picks(picks):
    """{field: value} with every blank / 'random' dropped and a height made an
    int. Unknown fields and unreadable heights are kept as-is for the gate to
    reject by name."""
    out = {}
    for k, v in (picks or {}).items():
        if v in _BLANK_PICK or (isinstance(v, str) and v.strip().lower() in ("", "random", "any")):
            continue
        k = str(k)
        if k == "height_cm":
            try:
                v = int(round(float(v)))
            except (TypeError, ValueError):
                pass
        elif isinstance(v, str):
            v = v.strip()
        out[k] = v
    return out


def check_picks(picks, sex, age, traits=None):
    """[(field, value, reason)] for every pick the server's gate refuses:
    unknown field or value, not for this sex or age, a trait's lock or ban,
    or a coupling with an EARLIER pick (catalogue order). The accepted rest is
    what apply_picks writes."""
    bad, _ok = _gate_picks(picks, sex, age, traits)
    return bad


def _gate_picks(picks, sex, age, traits):
    clean = normalise_picks(picks)
    bad, accepted = [], {}
    for k in clean:
        if k not in AXIS_BY_KEY:
            bad.append((k, clean[k], "not a physical field"))
    for ax in AXES:
        f = ax["key"]
        if f not in clean:
            continue
        v = clean[f]
        if f == "height_cm":
            if not isinstance(v, int) or not (HEIGHT_PICKS[0] <= v <= HEIGHT_PICKS[-1]):
                bad.append((f, v, f"a height between {HEIGHT_PICKS[0]} and "
                                  f"{HEIGHT_PICKS[-1]} cm"))
                continue
            if not allowed(f, accepted, sex, age, traits):
                bad.append((f, v, _why(f, traits) or "not for this soul"))
                continue
            accepted[f] = v
            continue
        if v not in ax["values"]:
            bad.append((f, v, f"not a {ax['label'].lower()}"))
            continue
        if v not in allowed(f, accepted, sex, age, traits):
            bad.append((f, v, _why(f, traits, v, accepted) or "not for this soul"))
            continue
        accepted[f] = v
    return bad, accepted


def _why(f, traits, v=None, others=None):
    for row in TRAIT_RULES:
        if row["trait"] in (traits or ()) and (
                f in row["locks"] or (v is not None and v in row["bans"].get(f, ()))):
            return row["reason"]
    for r in COUPLING_RULES:
        a, S = r["if"].get("field"), r["if"].get("in", ())
        b, V = r["ban"]["field"], r["ban"]["values"]
        o = others or {}
        if a is None:
            if b == f and v in V:
                return r["reason"]
            continue
        if (b == f and v in V and o.get(a) in S) or (a == f and v in S and o.get(b) in V):
            return r["reason"]
    return None


def conflicting_traits(picks, sex=None, age=None):
    """The physical traits a set of picks contradicts (review decision 5):
    a trait whose lock names a different value (or any value, for a lock the
    trait fills itself), or whose bans hold a picked value. Fate must not deal
    them — Albino against a picked brown hair, a Giant against a picked
    ordinary height, Hunchbacked against picked broad shoulders."""
    clean = normalise_picks(picks)
    out = []
    for row in TRAIT_RULES:
        hit = False
        for f, v in row["locks"].items():
            if f in clean and (v is None or clean[f] != v):
                hit = True
        for f, vals in row["bans"].items():
            if clean.get(f) in vals:
                hit = True
        if hit:
            out.append(row["trait"])
    return out


def apply_picks(p, picks, sex, age, traits=None, cid=None):
    """Set the soul's CHOSEN fields on sheet `p` in place, record them in
    `picked` (the fields no later pass may move) with their rolled originals
    in `rolled`, then reconcile the rest of the body around them.

    The server's own gate: a pick a trait forbids, one that is not for this
    sex or age, or one a coupling with an earlier pick forbids is REFUSED and
    returned as (field, value, reason) — the wizard greys them first. A picked
    beard overwrites the stamp roll_physique made (review decision 7); a
    woman's or a boy's is refused. Returns the refused list."""
    if not isinstance(p, dict):
        return []
    traits = list(traits or ())
    if p.get("vampire_dormant") and "Vampire" not in traits:
        traits.append("Vampire")
    bad, accepted = _gate_picks(picks, sex, age, traits)
    if accepted:
        picked = list(p.get(PICKED_KEY) or [])
        for f, v in accepted.items():
            _set(p, f, v)
            if f not in picked:
                picked.append(f)
        order = [a["key"] for a in AXES]
        p[PICKED_KEY] = sorted(picked, key=lambda f: order.index(f) if f in order else 99)
        reconcile(p, sex, age, traits, cid)
        _finish_rolled(p)
    if "Vampire" in traits and p.get("eye_colour") != _VAMPIRE_EYES_VALUE:
        _set(p, "eye_colour", _VAMPIRE_EYES_VALUE)
        _finish_rolled(p)
    return bad


# ---- reconcile: the couplings, after every change -----------------------------
_WAIST = ORDINAL_SCALES["waist"]
_FAT_BMI = {"gaunt": 17.0, "lean": 20.0, "average": 23.0, "soft": 26.5, "stout-fat": 30.5}
_SHAPE_BMI = {"slight": -1.0, "lean": -0.5, "average": 0.0, "stocky": 1.0,
              "stout": 2.0, "broad": 1.5}
# The categorical tables a moved field is re-drawn from (the roll's own bases).
_CAT_WEIGHTS = {
    "face_shape": {"oval": 20, "round": 18, "long": 15, "square": 14, "heart": 12,
                   "angular": 12, "gaunt": 9},
    "complexion": {"fair": 16, "pale": 12, "ruddy": 16, "freckled": 12, "tanned": 16,
                   "pocked": 5, "blotchy": 5, "weathered": 10},
    "eye_shape": {"round": 18, "almond": 22, "hooded": 18, "deep-set": 14,
                  "narrow": 12, "wide-set": 16},
    "eye_colour": {"brown": 40, "hazel": 20, "blue": 18, "grey": 14, "green": 8},
    "hair_colour": {"dark-brown": 22, "brown": 22, "black": 10, "chestnut": 12,
                    "fair": 10, "flaxen": 8, "auburn": 8, "red": 6},
    "nose": _NOSE, "mouth": _MOUTH, "jaw": _JAW_M, "hair_texture": _HAIR_TEXTURE,
}


def _derive_waist(fat, shape, sex, traits):
    """roll_physique's waist, from the flesh and the frame (deterministic)."""
    c = BODY_FAT_SCALE.index(fat) if fat in BODY_FAT_SCALE else 2
    c += {"slight": -1, "stout": 1}.get(shape, 0)
    if _is_female(sex) and _comeliness(traits or ()) > 0:
        c -= 1
    return _WAIST[max(0, min(4, c))]


def _derive_weight(h, shape, fat, age, cid):
    """roll_physique's weight, re-derived when height, frame or flesh moved,
    its noise from its OWN stream `physique:weight:{cid}` (review decision 6)."""
    bmi = _FAT_BMI.get(fat, 23.0) + _SHAPE_BMI.get(shape, 0.0)
    bmi += random.Random(f"physique:weight:{cid}").uniform(-0.8, 0.8)
    a = 30 if age is None else age
    if a < 13:
        bmi = max(14.5, bmi - 4.0)
    elif a < 18:
        bmi = max(16.0, bmi - 1.5)
    w = bmi * (h / 100.0) ** 2
    return round(w, 1) if w < 20 else int(round(w))


def _moved(p, rolled, f):
    return f in rolled and p.get(f) != rolled[f]


def _nearest(p, f, sex, age, traits, cid, avoid=()):
    """A new value for field `f` the soul's table, traits and couplings allow,
    outside `avoid`: the nearest on the scale for an ordinal, a draw from the
    roll's own weights (seeded `reconcile:{f}:{cid}`) for a categorical."""
    vals = [v for v in _allowed_values(p, f, sex, age, traits, True) if v not in avoid]
    if not vals:
        vals = [v for v in _allowed_values(p, f, sex, age, traits, False) if v not in avoid]
    if not vals:
        return None
    if f in ORDINAL_SCALES:
        scale = ORDINAL_SCALES[f]
        cur = p.get(f)
        ci = scale.index(cur) if cur in scale else 0
        return min(vals, key=lambda v: (abs(scale.index(v) - ci), scale.index(v)))
    base = _CAT_WEIGHTS.get(f) or {}
    return _wchoice(random.Random(f"reconcile:{f}:{cid}"),
                    {v: base.get(v, 1) for v in vals})


def reconcile(p, sex, age, traits=None, cid=None):
    """THE COUPLINGS HOLD AFTER EVERY CHANGE — the one function that enforces
    them, called after picks and after resemblance. In place; returns True
    when the sheet changed.

    Only what a change TOUCHED is re-checked (a field that moved from its roll,
    a pick, an anchor): a sheet no pass changed is byte-identical, and so the
    roll's own rare gaunt-bodied round face stays as rolled. In order: the
    trait's locks, the waist from flesh and frame, every coupling row to a
    fixpoint (the banned side moves unless it is fixed, else the other side),
    the trait's bans, and last the weight — re-derived only when the height,
    frame or flesh moved (review decision 6). Picked and anchored fields never
    move."""
    if not isinstance(p, dict):
        return False
    before = json.dumps(p, sort_keys=True)
    traits = list(traits or ())
    rolled = _rolled(p)
    fixedf = _fixed_fields(p)

    def touched():
        return {f for f, v in rolled.items() if p.get(f) != v} | fixedf

    t = touched()
    for row in TRAIT_RULES:
        if row["trait"] not in traits:
            continue
        for f, v in row["locks"].items():
            if v is not None and f in t and f in p and p.get(f) != v:
                _set(p, f, v)
    locked = _locked_fields(traits)
    if "waist" in p and "waist" not in fixedf:
        if _moved(p, rolled, "body_fat") or _moved(p, rolled, "body_shape"):
            _set(p, "waist", _derive_waist(p.get("body_fat"), p.get("body_shape"),
                                           sex, traits))
        elif "waist" in rolled:
            p["waist"] = rolled["waist"]
    for _round in range(8):
        moved = False
        t = touched()
        for r in COUPLING_RULES:
            a, S = r["if"].get("field"), r["if"].get("in", ())
            b, V = r["ban"]["field"], r["ban"]["values"]
            if not _cond_holds(r["if"], p, age) or p.get(b) not in V:
                continue
            if a not in t and b not in t:
                continue
            for f, avoid in ((b, V), (a, S)):
                if f is None:
                    continue
                if f in fixedf or f in locked:
                    continue
                new = _nearest(p, f, sex, age, traits, cid, avoid)
                if new is not None and new != p.get(f):
                    _set(p, f, new)
                    moved = True
                    break
        for row in TRAIT_RULES:
            if row["trait"] not in traits:
                continue
            for f, vals in row["bans"].items():
                if p.get(f) in vals and f in t and f not in fixedf:
                    new = _nearest(p, f, sex, age, traits, cid, vals)
                    if new is not None and new != p.get(f):
                        _set(p, f, new)
                        moved = True
        if not moved:
            break
    if "weight_kg" in p and p.get("height_cm"):
        if any(_moved(p, rolled, k) for k in ("height_cm", "body_shape", "body_fat")):
            _set(p, "weight_kg", _derive_weight(p["height_cm"], p.get("body_shape"),
                                                p.get("body_fat"), age, cid))
        elif "weight_kg" in rolled:
            p["weight_kg"] = rolled["weight_kg"]
    _finish_rolled(p)
    return json.dumps(p, sort_keys=True) != before


# ---------------------------------------------------------------------------
# THE LORD'S TASTES — the player's forge-time preferences (appearance M5)
# ---------------------------------------------------------------------------
# Simple dropdowns for the PLAYER's attraction that steer every lover pick at
# world-gen, and shape the wives and concubines the forge generates for him.
# The player still holds no attraction edges (the thin-souls law): these are
# forge-time preferences only. Blank = today's code, untouched.
#
# ONE MAPPING: a body type is matched on the sheet by `match` (a soul is that
# type when every listed field holds one of its values), and a generated wife
# of that type is given ONE body_shape and ONE body_fat from `shapes` /
# `fats`, seeded per soul — every pairing of the two obeys the couplings.
BODY_TYPES = (
    {"key": "slender", "label": "Slender",
     "match": {"body_shape": ("slight", "lean")},
     "shapes": ("slight", "lean"), "fats": ("lean",)},
    {"key": "average", "label": "Average",
     "match": {"body_shape": ("average",)},
     "shapes": ("average",), "fats": ("average",)},
    {"key": "broad", "label": "Broad",
     "match": {"body_shape": ("stocky", "broad")},
     "shapes": ("stocky", "broad"), "fats": ("average", "soft")},
    {"key": "full", "label": "Full-figured",
     "match": {"body_fat": ("soft", "stout-fat")},
     "shapes": ("stocky", "stout"), "fats": ("soft", "stout-fat")},
)
HAIR_TASTES = (
    {"key": "dark", "label": "Dark", "values": ("black", "dark-brown")},
    {"key": "brown", "label": "Brown", "values": ("brown", "chestnut")},
    {"key": "fair", "label": "Fair", "values": ("fair", "flaxen")},
    {"key": "red", "label": "Red", "values": ("auburn", "red")},
)
_BODY_TYPE = {b["key"]: b for b in BODY_TYPES}
_HAIR_TASTE = {h["key"]: h for h in HAIR_TASTES}
TASTE_AGE_MIN = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN


def normalise_tastes(tastes):
    """The SET preferences only: {body_type?, hair?, age_min?, age_max?}.
    'any' / blank / None drop out, and age_min is clamped to 16 (review
    decision 4). An empty dict means blank — today's code."""
    t = tastes if isinstance(tastes, dict) else {}
    out = {}
    bt = str(t.get("body_type") or "").strip().lower()
    if bt in _BODY_TYPE:
        out["body_type"] = bt
    hr = str(t.get("hair") or "").strip().lower()
    if hr in _HAIR_TASTE:
        out["hair"] = hr
    for k in ("age_min", "age_max"):
        v = t.get(k)
        if v in (None, "", "any"):
            continue
        try:
            out[k] = int(v)
        except (TypeError, ValueError):
            continue
    if "age_min" in out:
        out["age_min"] = max(TASTE_AGE_MIN, out["age_min"])
    return out


# The oldest a taste age may be as the WIZARD offers it (its stepper ceiling,
# game/src/ui/menu/appearance.ts TASTE_AGE_CEIL). A taste fate picks never
# reaches past it.
TASTE_AGE_CEIL = 80
TASTE_RANDOM = "random"


def _is_taste_random(v):
    return isinstance(v, str) and v.strip().lower() == TASTE_RANDOM


def resolve_tastes(tastes, stream, lord_age):
    """The lord's tastes with every 'random' (the wizard's die: "fate picks a
    real value at the forge, which then binds" — user, 2026-09-30) replaced by
    a concrete value. A key ABSENT stays absent (no preference); a chosen value
    is untouched. Each key draws from its OWN stream, random.Random(
    f"tastes:{stream}:{key}"), never the global rng, so the forge's other rolls
    do not move and the same stream always resolves the same way.

      body_type / hair  a uniform pick from BODY_TYPES / HAIR_TASTES.
      age_min           in [16, min(lord's age, a chosen age_max, CEIL)].
      age_max           in [max(age_min, min(lord's age, CEIL)), CEIL] — a
                        window that holds the lord's own years, never below
                        the (chosen or fated) age_min.
    Returns a new dict; normalise_tastes still does the cleaning."""
    t = dict(tastes) if isinstance(tastes, dict) else {}
    if not any(_is_taste_random(t.get(k)) for k in ("body_type", "hair", "age_min", "age_max")):
        return t

    def rng(key):
        return random.Random(f"tastes:{stream}:{key}")

    if _is_taste_random(t.get("body_type")):
        t["body_type"] = rng("body_type").choice([b["key"] for b in BODY_TYPES])
    if _is_taste_random(t.get("hair")):
        t["hair"] = rng("hair").choice([h["key"] for h in HAIR_TASTES])

    def chosen(k):
        try:
            return int(t.get(k))
        except (TypeError, ValueError):
            return None
    try:
        lord = int(lord_age)
    except (TypeError, ValueError):
        lord = TASTE_AGE_MIN
    floor, ceil = TASTE_AGE_MIN, TASTE_AGE_CEIL
    rand_min, rand_max = _is_taste_random(t.get("age_min")), _is_taste_random(t.get("age_max"))
    if rand_min:
        cap = min(max(floor, lord), ceil)
        top = None if rand_max else chosen("age_max")
        if top is not None:
            cap = min(cap, max(floor, top))
        t["age_min"] = rng("age_min").randint(floor, cap)
    if rand_max:
        lo_bound = chosen("age_min")
        lo = max(floor if lo_bound is None else lo_bound, min(lord, ceil))
        t["age_max"] = rng("age_max").randint(lo, max(lo, ceil))
    return t


def taste_age_range(tastes):
    """(lo, hi) of the tastes' age window, or None when no age is set."""
    t = normalise_tastes(tastes)
    if "age_min" not in t and "age_max" not in t:
        return None
    lo = t.get("age_min", TASTE_AGE_MIN)
    hi = t.get("age_max", 200)
    return lo, max(lo, hi)


def _tastes_judge(tastes, npc):
    """(strict_ok, score) — THE ONE PLACE the tastes are judged; `tastes_fit`
    is its public face.

    EVERY SET TASTE BINDS (user, 2026-09-30: "in the wizard, can we have it
    so that if the player picks something, then that is binding, but if they
    leave it blank, then there is no preference?"): body type, hair and the
    age range each fail `strict_ok` when set and missed; a blank one filters
    nobody. `score` counts the set tastes she meets."""
    t = normalise_tastes(tastes)
    if not t:
        return True, 0
    if isinstance(npc, dict):
        raw, age = npc.get("physique"), npc.get("age")
    else:
        raw, age = getattr(npc, "physique", ""), getattr(npc, "age", None)
    p = raw if isinstance(raw, dict) else (get_physique(raw) or {})
    strict_ok, score = True, 0
    if "body_type" in t:
        match = _BODY_TYPE[t["body_type"]]["match"]
        if p and all(p.get(f) in vals for f, vals in match.items()):
            score += 1
        else:
            strict_ok = False
    if "hair" in t:
        if p.get("hair_colour") in _HAIR_TASTE[t["hair"]]["values"]:
            score += 1
        else:
            strict_ok = False
    rng = taste_age_range(t)
    if rng is not None:
        if age is not None and rng[0] <= age <= rng[1]:
            score += 1
        else:
            strict_ok = False
    return strict_ok, score


def tastes_fit(tastes, npc):
    """(matches_all, score) — does this soul fit the lord's set tastes?

    `matches_all` is a GATE: every forge site that makes the lord a lover,
    and his secret partner, refuse a soul it calls False (user, 2026-09-30:
    "I don't think a lover should be eligible if they don't match the
    criteria. I'd rather one less lover if there really isn't anyone else
    eligible."). Every taste he SET binds — body type, hair and age range
    alike; one he left blank is no preference at all (user, 2026-09-30: "if
    the player picks something, then that is binding, but if they leave it
    blank, then there is no preference"). `score` counts the set tastes she
    meets and still weighs the secret partner's draw. Blank tastes: (True,
    0), so nobody is turned away and a blank pick is today's pick. `npc` is
    a character (reads .physique and .age) or a dict with 'physique' and
    'age'."""
    return _tastes_judge(tastes, npc)


def taste_picks(tastes, cid):
    """The picks a generated wife or concubine takes from the lord's tastes:
    one body_shape + body_fat inside his body type and one hair colour inside
    his hair group, each seeded on HER id. {} for blank tastes."""
    t = normalise_tastes(tastes)
    out = {}
    if "body_type" in t:
        bt = _BODY_TYPE[t["body_type"]]
        rng = random.Random(f"taste-body:{cid}")
        out["body_shape"] = rng.choice(bt["shapes"])
        out["body_fat"] = rng.choice(bt["fats"])
    if "hair" in t:
        out["hair_colour"] = random.Random(f"taste-hair:{cid}").choice(
            _HAIR_TASTE[t["hair"]]["values"])
    return out


def wizard_axes():
    """appearance_axes for GET /api/wizard/options (the Contract)."""
    return [dict(a) for a in AXES]


def wizard_rules():
    """appearance_rules for GET /api/wizard/options: the coupling rows
    ({if, ban, reason} — read both ways) followed by the trait rows
    ({trait, locks, bans, reason}; a lock of None = the trait decides)."""
    return ([dict(r) for r in COUPLING_RULES]
            + [dict(r) for r in TRAIT_RULES])


def wizard_tastes():
    """tastes for GET /api/wizard/options (the Contract)."""
    return {"body_types": [{"key": b["key"], "label": b["label"]} for b in BODY_TYPES],
            "hair": [{"key": h["key"], "label": h["label"]} for h in HAIR_TASTES],
            "age_min": TASTE_AGE_MIN}


# ---------------------------------------------------------------------------
# THE SKIN LINE — colouring runs in families (2026-09-28)
# ---------------------------------------------------------------------------
# roll_physique rolls every soul's complexion on its own, so a freshly forged
# lord came out ginger and fair beside a mother the painter drew South Asian.
# The dynasty face (portrait.dynasty_seed) already makes the BONES run in
# families; this is the colouring step it left for later, for the SKIN only,
# plus the one hair rule that follows from it. The user's rule: "if a family
# member gets a tanned kind of skin colour, all the siblings/children do", and
# "I just don't want to see a ginger kid from a dark skinned parent".
#
#   * A family has a SKIN LINE, 'tanned' or 'light', stored on the sheet as
#     `skin_line` so it survives a marked complexion (a weathered grandmother
#     of a tanned line still passes it down).
#   * A soul with parents in the graph takes it from them: 'tanned' if ANY
#     parent's line is tanned, else 'light'. Full siblings therefore agree.
#   * A FOUNDER (no parents in the graph) keeps its own roll: 'tanned' if it
#     rolled tanned, else 'light'. A sheet with no key derives it the same way.
#   * Tanned line: a light base tone becomes 'tanned', and the hair is DARK
#     (black, dark-brown, brown, chestnut). Light line: a rolled 'tanned' is
#     re-picked among the light base tones; the hair is whatever was rolled.
#     The age marks (pocked, blotchy, weathered) are marks, not tones, and are
#     left alone; so is age-grey/white/balding hair (only a grey head's
#     underlying base colour is kept dark). Albino stays pale and white.
#
# RNG LAW: NOTHING here draws from roll_physique's `physique:{cid}` stream —
# the harmoniser is a separate pass with its own seeded streams, applied AFTER
# the roll, so every other field of every sheet comes out identical.
#
# REVERSIBLE BY DESIGN: the first time the harmoniser overwrites a rolled
# complexion, hair colour or grey-hair base it records the rolled value under
# `skin_rolled`, and every later application starts from the rolled values. So
# the sheet is always a pure function of (the roll, the final line), whatever
# order the passes ran in — a newborn is settled as a founder when minted and
# again from its parents once the edges exist, and comes out exactly as if
# only the second pass had run.
SKIN_LINE_KEY = "skin_line"
# ONE ROLLED MAP (appearance epic, 2026-09-28): the skin line's `skin_rolled`
# generalised to every field any pass changes — picks, anchors, resemblance,
# the skin line, reconcile. {field: the value roll_physique gave it}. Every
# pass starts from it, so the passes are order-proof and idempotent. A sheet
# written before the rename still carries `skin_rolled`; _rolled() folds it in
# on first touch. SKIN_ROLLED_KEY is kept as the name the probes know.
ROLLED_KEY = "rolled"
SKIN_ROLLED_KEY = ROLLED_KEY
LEGACY_SKIN_ROLLED_KEY = "skin_rolled"
PICKED_KEY = "picked"        # [fields] the soul CHOSE — no pass may move them
ANCHORED_KEY = "anchored"    # {field: value} pulled into line by a picked child
# True on a consort the forge generated to the lord's TASTES: her picks are
# his taste, not her choice, and set no pick window (_pick_windows).
TASTE_DEALT_KEY = "taste_dealt"
SKIN_TANNED = "tanned"
SKIN_LIGHT = "light"
SKIN_LINES = (SKIN_TANNED, SKIN_LIGHT)
# roll_physique's base tone table, minus 'tanned' (keep the two in step).
LIGHT_TONES = {"fair": 16.0, "pale": 12.0, "ruddy": 16.0, "freckled": 12.0}
SKIN_MARKS = ("pocked", "blotchy", "weathered")
# The dark entries of roll_physique's hair table, at their own weights.
DARK_HAIR = {"dark-brown": 22, "brown": 22, "black": 10, "chestnut": 12}
_AGED_HAIR = ("grey", "white", "balding")
_ALBINO_EYES = _ALBINO_EYES_VALUE   # roll_physique's albino eye, set nowhere else
# The light hair a tanned line never carries (and a picked one fixes a light line).
LIGHT_HAIR = LIGHT_HAIR_VALUES


def _is_albino_sheet(p, traits=None):
    return "Albino" in (traits or ()) or (p or {}).get("eye_colour") == _ALBINO_EYES


def _rolled_view(p):
    """The sheet's rolled originals, read-only: the legacy `skin_rolled` map
    folded under the unified one (the unified map wins a key both hold)."""
    if not isinstance(p, dict):
        return {}
    out = dict(p.get(LEGACY_SKIN_ROLLED_KEY) or {})
    out.update(p.get(ROLLED_KEY) or {})
    return out


def _rolled(p):
    """The sheet's rolled map, LIVE (mutated in place - the same dict on every
    call while it exists). Folds a legacy `skin_rolled` into it on first touch
    and drops the old key."""
    r = p.get(ROLLED_KEY)
    if not isinstance(r, dict):
        r = {}
    legacy = p.pop(LEGACY_SKIN_ROLLED_KEY, None)
    if isinstance(legacy, dict) and legacy:
        merged = dict(legacy)
        merged.update(r)
        r = merged
    p[ROLLED_KEY] = r
    return r


def _finish_rolled(p):
    """Prune every rolled entry the sheet now matches again, and drop an empty
    map — so an untouched sheet carries no bookkeeping at all."""
    rolled = _rolled(p)
    for f in [f for f, v in rolled.items() if p.get(f) == v]:
        del rolled[f]
    if not rolled:
        p.pop(ROLLED_KEY, None)


def _set(p, f, v):
    """Set one field, recording its rolled original the first time it moves."""
    if p.get(f) == v and f in p:
        return False
    rolled = _rolled(p)
    if f not in rolled:
        rolled[f] = p.get(f)
    p[f] = v
    return True


def _picked(p):
    return set((p or {}).get(PICKED_KEY) or ())


def _fixed_fields(p):
    """Fields no pass may move: the soul's own picks and its anchors."""
    return _picked(p) | set(((p or {}).get(ANCHORED_KEY) or {}).keys())


def skin_line_of(p):
    """The sheet's line: its stored `skin_line`, else derived from the ROLLED
    complexion ('tanned' -> tanned, anything else -> light) — or from the
    PICKED one, which is the soul's own word. None for no sheet."""
    if not isinstance(p, dict):
        return None
    line = p.get(SKIN_LINE_KEY)
    if line in SKIN_LINES:
        return line
    if "complexion" in _picked(p):
        comp = p.get("complexion")
    else:
        comp = _rolled_view(p).get("complexion", p.get("complexion"))
    return SKIN_TANNED if comp == "tanned" else SKIN_LIGHT


def _dark_hair(cid):
    return _wchoice(random.Random(f"skin-hair:{cid}"), DARK_HAIR)


_SKIN_FIELDS = ("complexion", "hair_colour", "hair_base")


def _restore_fields(p, fields):
    """Put `fields` back to their rolled originals (a picked field keeps its
    pick). An original of None means the key was absent (bust keeps None)."""
    rolled = _rolled(p)
    picked = _picked(p)
    for f in fields:
        if f in picked or f not in rolled:
            continue
        v = rolled[f]
        if v is None and f != "bust":
            p.pop(f, None)
        else:
            p[f] = v


def _apply_skin_now(p, cid, line, albino=False):
    """The skin line on the sheet AS IT STANDS (the harmoniser has already put
    it back to its rolled originals and applied resemblance). Never touches a
    picked or anchored complexion or hair. Draws only from its own streams
    (`skin-line:{cid}` for a light tone, `skin-hair:{cid}` for a dark hair)."""
    fixedf = _fixed_fields(p)
    rolled = _rolled(p)
    comp0, hair0 = p.get("complexion"), p.get("hair_colour")
    albino = albino or _is_albino_sheet(p)
    comp, hair = comp0, hair0
    if not albino:
        if line == SKIN_TANNED:
            if comp0 in LIGHT_TONES and "complexion" not in fixedf:
                comp = "tanned"
            if (hair0 and hair0 not in DARK_HAIR and hair0 not in _AGED_HAIR
                    and "hair_colour" not in fixedf):
                hair = _dark_hair(cid)
        elif comp0 == "tanned" and "complexion" not in fixedf:
            comp = _wchoice(random.Random(f"skin-line:{cid}"), LIGHT_TONES)
    for key, orig, now in (("complexion", comp0, comp), ("hair_colour", hair0, hair)):
        if now != orig and key not in rolled:
            rolled[key] = orig
        if now is not None:
            p[key] = now
    # A GREY head names its underlying colour ("greying chestnut", 45-59) via
    # _derive_base_hair. Stamp that base explicitly — the cid-seeded value every
    # reader with a cid already derives — so a reader WITHOUT a cid (whose
    # fallback seed includes the complexion just settled) says the same thing,
    # and keep it dark on a tanned line. An ANCHORED base (a picked child's
    # hair, pulled up onto a greying parent) is the soul's truth and stays.
    if hair == "grey" and cid:
        base0 = rolled.get("hair_base") or p.get("hair_base") or _derive_base_hair(None, cid)
        base = base0
        if "hair_base" in fixedf:
            base = p.get("hair_base") or base0
        elif line == SKIN_TANNED and not albino and base0 not in DARK_HAIR:
            base = _dark_hair(cid)
        if base != base0 and "hair_base" not in rolled:
            rolled["hair_base"] = base0
        p["hair_base"] = base
    p[SKIN_LINE_KEY] = line


def apply_skin_line(p, cid, line, albino=False):
    """Settle ONE sheet dict onto `line` in place. Returns True when anything
    on the sheet changed. Starts again from the rolled complexion, hair and
    hair base (so a second application, or a founder-settle then a parent-
    settle, lands exactly where one application would). Draws only from its
    own streams — never physique:."""
    if not isinstance(p, dict) or line not in SKIN_LINES:
        return False
    before = json.dumps(p, sort_keys=True)
    _restore_fields(p, _SKIN_FIELDS)
    _apply_skin_now(p, cid, line, albino)
    _finish_rolled(p)
    return json.dumps(p, sort_keys=True) != before


def settle_founder_skin(p, cid, albino=False):
    """A soul with no parents (yet): its own rolled line, applied. For a fresh
    sheet at mint; a later harmonise from its parents overrides it cleanly."""
    return apply_skin_line(p, cid, skin_line_of(p), albino)


def _in_order(sheets, order):
    """Every cid of `sheets` once: `order`'s first (oldest first), then the rest."""
    seen = set()
    for cid in list(order or ()) + sorted(sheets):
        if cid in sheets and cid not in seen:
            seen.add(cid)
            yield cid


def resolve_skin_lines(sheets, parents, fixed=None, order=None):
    """{cid: line} for every cid in `sheets` ({cid: sheet dict or None}).

    `parents` is {child cid: [parent cids]}. A parent outside `sheets` reads
    its line from `fixed` ({cid: line}) — a soul this pass must not rewrite —
    or is unknown. A soul with at least one known parent line takes 'tanned'
    if any is tanned, else 'light'; otherwise it is a founder and keeps its
    own (skin_line_of). Memoised recursion, so the line flows down however
    many generations and in whatever order; a cycle in the parentage (a data
    bug) falls back to the soul's own line rather than hanging.

    (The skin line's own resolver, kept for its readers. The harmoniser below
    resolves the line inline, parents first, with the picks forcing it.)"""
    fixed = fixed or {}
    memo = {}
    visiting = set()

    def line_of(cid):
        if cid in memo:
            return memo[cid]
        if cid not in sheets:
            return fixed.get(cid)
        if cid in visiting:
            return skin_line_of(sheets[cid])
        visiting.add(cid)
        known = [ln for ln in (line_of(pid) for pid in parents.get(cid) or ()) if ln]
        visiting.discard(cid)
        if known:
            res = SKIN_TANNED if SKIN_TANNED in known else SKIN_LIGHT
        else:
            res = skin_line_of(sheets[cid])
        memo[cid] = res
        return res

    for cid in _in_order(sheets, order):
        line_of(cid)
    return {cid: memo.get(cid) for cid in sheets}


# ---------------------------------------------------------------------------
# THE HARMONISER — families that look like families (appearance epic M2)
# ---------------------------------------------------------------------------
# One pipeline replaces the skin line's own. Per soul, oldest first (in fact
# PARENTS FIRST, by memoised recursion, so it is order-proof):
#
#   rolled originals -> apply_picks -> anchors -> resemblance -> skin line
#   -> reconcile
#
#   * ROLLED ORIGINALS: every field any pass moved is put back to its roll
#     (the `rolled` map). Picked fields keep the pick. So a second pass
#     changes nothing, and a founder-settle at mint then a parent-settle later
#     lands where one settle would.
#   * PICKS persist on the sheet (`picked`) — apply_picks ran at the mint.
#   * STAGE 0, ANCHORS (review decision 1): every soul with picked (or
#     anchored) fields pulls its PARENTS to within +-1 of each ordinal pick
#     and, for a categorical, sets the parent its brood takes after to match;
#     a picked tanned skin anchors that parent's line tanned, a picked light
#     skin or light hair anchors every parent light. The pulled values are
#     recorded on the parent (`anchored`) so the top-down pass treats them as
#     fixed, and they propagate upward (a pulled parent pulls its own). The
#     player is the anchor for what he picked: his siblings then follow.
#   * RESEMBLANCE: ordinals clamp into [min(parents) - 1, max(parents) + 1]
#     (height in adult-equivalent z, sex-normed) — for a picker's siblings
#     and children further intersected with a window round each picked
#     ordinal (_pick_windows, user 2026-09-28): [pick - 1, pick + 1] on a
#     scale of four steps or more, the EXACT pick on one of three (hips, legs,
#     feet — a middle pick's +-1 there is the whole scale and would hold
#     nothing), widened to +-1 only for a soul whose own table or traits bar
#     the exact value (_window_for); eye and hair colour take a
#     parent's value with p=0.75 (which parent: seeded per COUPLE), eye shape,
#     mouth and hair texture with p=0.5; face shape, nose and jaw follow the
#     SAME favoured parent as portrait.dynasty_seed, so the written face and
#     the painted face agree. Every result is intersected with the child's own
#     (sex, age, traits) table. Not inherited: facial hair, hair length,
#     complexion (the skin line owns it), waist (derived).
#   * SKIN LINE: reads the POST-resemblance sheet, never touches a picked
#     complexion or hair — the dark-hair rule comes last so it always wins.
#   * RECONCILE: the couplings, weight re-derived.
#
# RNG LAW: nothing draws from `physique:{cid}`. Every decision has its own
# seeded stream (`resemble:{field}:{cid}`, `resemble-parent:{field}:{couple}`,
# `face-sport:` / `face-parent:` exactly as dynasty_seed seeds them,
# `reconcile:{field}:{cid}`, `physique:weight:{cid}`).
#
# A switch only so the forge's byte-identity proof can price resemblance on
# its own; the off state is not a supported mode.
_RESEMBLE = True

# Ordinal fields that run in families, in the order they are settled (frame
# before flesh, so the flesh is clamped against the frame it now hangs on).
RESEMBLE_ORDINALS = ("body_shape", "body_fat", "shoulders", "chest", "arms",
                     "hips", "legs", "feet", "bust", "buttocks")
# Categoricals: (field, chance the child takes the parent's value).
RESEMBLE_CATEGORICAL = (("eye_colour", 0.75), ("hair_colour", 0.75),
                        ("eye_shape", 0.5), ("mouth", 0.5), ("hair_texture", 0.5))
# Face fields that follow the dynasty face's favoured parent (always, bar a sport).
DYNASTY_FACE_FIELDS = ("face_shape", "nose", "jaw")
# Mirrors portrait._FACE_MUTATION_P — a child who favours neither parent.
FACE_SPORT_P = 0.10
# Every field a picked child can pull up onto a parent.
_ANCHOR_FIELDS = (("height_cm",) + RESEMBLE_ORDINALS
                  + tuple(f for f, _ in RESEMBLE_CATEGORICAL) + DYNASTY_FACE_FIELDS)

# Adult height in the roll: gauss(157, 5.5) for a woman, (168, 6.0) for a man.
_HEIGHT_NORM = {True: (157.0, 5.5), False: (168.0, 6.0)}


def _who(info, cid):
    """(sex, age, traits) for a soul from the caller's info map."""
    row = (info or {}).get(cid) or {}
    return row.get("sex"), row.get("age"), list(row.get("traits") or ())


def _height_z(h, sex, age):
    if not h or sex is None:
        return None
    g = _growth(30 if age is None else age)
    mean, sd = _HEIGHT_NORM[_is_female(sex)]
    return (h / g - mean) / sd


def _height_of_z(z, sex, age, toward=0):
    """Whole centimetres for adult-equivalent z. `toward` is the direction the
    clamp came from: +1 rounds UP (clamped to a floor), -1 DOWN (clamped to a
    ceiling), so the whole number still sits inside the band — for a babe one
    centimetre is most of a standard deviation of grown height."""
    mean, sd = _HEIGHT_NORM[_is_female(sex)]
    h = (mean + z * sd) * _growth(30 if age is None else age)
    if toward > 0:
        return int(math.ceil(h - 1e-9))
    if toward < 0:
        return int(math.floor(h + 1e-9))
    return int(round(h))


def _stature_trait(traits):
    return bool({"Giant", "Dwarf"} & set(traits or ()))


def _youth_hair(p, cid):
    """The hair colour a soul passes on: its own, or under an aged head the
    base colour it grew up with."""
    h = (p or {}).get("hair_colour")
    if h in _AGED_HAIR:
        return (p or {}).get("hair_base") or _derive_base_hair(p, cid)
    return h


def _parent_value(ps, pid, f, info):
    """The value parent `pid` hands down for field `f`."""
    if ps is None:
        return None
    if f == "hair_colour":
        return _youth_hair(ps, pid)
    if f in FACE_KEYS:
        psex, page, _t = _who(info, pid)
        return face_marks(ps, pid, psex, page).get(f)
    return ps.get(f)


def _couple(par):
    return "|".join(par)


def _face_parent(cid, par):
    """portrait.dynasty_seed's favoured parent: None for a sport."""
    if not par:
        return None
    if random.Random(f"face-sport:{cid}").random() < FACE_SPORT_P:
        return None
    return par[random.Random("face-parent:" + _couple(par)).randrange(len(par))]


def _field_parent(f, par):
    """The parent a couple's brood takes after for a categorical field."""
    if not par:
        return None
    if f in DYNASTY_FACE_FIELDS:
        return par[random.Random("face-parent:" + _couple(par)).randrange(len(par))]
    key = "complexion" if f == SKIN_LINE_KEY else f
    return par[random.Random(f"resemble-parent:{key}:" + _couple(par)).randrange(len(par))]


def _inband(p, f, lo, hi, sex, age, traits, couplings):
    """Scale indices of ordinal `f` inside [lo, hi] the soul's own table and
    traits allow — and, when `couplings`, the couplings against the rest of
    sheet `p`. The two passes of _band_pick, and the test _resemble makes
    before it repairs a coupling's partner (_repair_partner)."""
    scale = ORDINAL_SCALES[f]
    ok = [scale.index(v) for v in _allowed_values(p, f, sex, age, traits, couplings)
          if v in scale]
    return [i for i in ok if lo <= i <= hi]


def _band_pick(p, f, lo, hi, sex, age, traits):
    """The value for ordinal `f` inside [lo, hi] (scale indices) nearest the
    sheet's current one: first among the values the soul's own table, traits
    AND couplings allow, then its table and traits alone, then (no allowed
    value in the band) the allowed value nearest the band. None when the field
    has no allowed value at all."""
    scale = ORDINAL_SCALES[f]
    cur = p.get(f)
    ci = scale.index(cur) if cur in scale else (lo + hi) // 2
    lo, hi = max(0, lo), min(len(scale) - 1, hi)
    for couplings in (True, False):
        inband = _inband(p, f, lo, hi, sex, age, traits, couplings)
        if inband:
            return scale[min(inband, key=lambda i: (abs(i - ci), i))]
    ok = [scale.index(v) for v in _allowed_values(p, f, sex, age, traits, False)
          if v in scale]
    if not ok:
        return None
    target = min(max(ci, lo), hi)
    return scale[min(ok, key=lambda i: (abs(i - target), i))]


def _coupling_partners(f):
    """The RESEMBLE_ORDINALS fields a coupling row ties to ordinal `f`, in
    settling order (body_fat for the bust and the seat, body_shape for the
    flesh)."""
    out = set()
    for r in COUPLING_RULES:
        a, b = r["if"].get("field"), r["ban"]["field"]
        for x, y in ((a, b), (b, a)):
            if y == f and x != f and x in RESEMBLE_ORDINALS:
                out.add(x)
    return sorted(out, key=RESEMBLE_ORDINALS.index)


def _repair_partner(p, f, lo, hi, bands, fixedf, sex, age, traits):
    """THE COUPLING REPAIR (2026-10-05; the appearance_probe G flake, ~1 forge
    in 5). _resemble settles ordinals greedily, body_fat before bust, and a
    field whose every in-band value the couplings bar against what is ALREADY
    settled used to take _band_pick's coupling-blind second pass — a value in
    its band that reconcile then moved straight back OUT of it (a gaunt child
    of full-busted parents ended modest; the bust band held full and ample,
    gaunt flesh bars both). Here, when `f` has no in-band value its couplings
    allow but one its table and traits allow, a partner already settled in
    THIS pass (`bands`: field -> the band it was settled in) is re-picked
    within its OWN band, the nearest value to its current one that gives `f`
    an in-band value — so an in-band pair exists before `f` is picked. A
    partner that is picked, anchored or trait-locked (`fixedf`) never moves.
    No rng draw, and nothing at all when `f`'s band already holds a value its
    couplings allow (the common path). True when a partner moved."""
    scale = ORDINAL_SCALES[f]
    lo, hi = max(0, lo), min(len(scale) - 1, hi)
    if _inband(p, f, lo, hi, sex, age, traits, True) \
            or not _inband(p, f, lo, hi, sex, age, traits, False):
        return False
    # `f` is about to be re-picked, so its current value must not bar the
    # partner's candidates (the rows read both ways).
    rest = {k: v for k, v in p.items() if k != f}
    for g in _coupling_partners(f):
        if g not in bands or g in fixedf or p.get(g) is None:
            continue
        gscale = ORDINAL_SCALES[g]
        glo, ghi = max(0, bands[g][0]), min(len(gscale) - 1, bands[g][1])
        gcur = gscale.index(p[g]) if p[g] in gscale else (glo + ghi) // 2
        fits = []
        for i in _inband(rest, g, glo, ghi, sex, age, traits, True):
            trial = dict(rest)
            trial[g] = gscale[i]
            if _inband(trial, f, lo, hi, sex, age, traits, True):
                fits.append(i)
        if fits:
            _set(p, g, gscale[min(fits, key=lambda i: (abs(i - gcur), i))])
            return True
    return False


def _locked_fields(traits):
    out = set()
    for row in TRAIT_RULES:
        if row["trait"] in (traits or ()):
            out.update(row.get("locks", {}))
    return out


def _forced_line(p):
    """The skin line a soul's own word fixes: an anchored line, a picked
    tanned skin, or a picked light skin or light hair. None otherwise."""
    an = ((p or {}).get(ANCHORED_KEY) or {}).get(SKIN_LINE_KEY)
    if an in SKIN_LINES:
        return an
    picked = _picked(p)
    if "complexion" in picked:
        c = p.get("complexion")
        if c == "tanned":
            return SKIN_TANNED
        if c in LIGHT_TONES:
            return SKIN_LIGHT
    if "hair_colour" in picked and p.get("hair_colour") in LIGHT_HAIR:
        return SKIN_LIGHT
    return None


def _constraints(p):
    """{field: value} a soul pulls its parents toward: its picks of an
    inheritable field, its own anchors (propagating upward), and its forced
    skin line."""
    out = {}
    if not isinstance(p, dict):
        return out
    for f in (p.get(PICKED_KEY) or ()):
        if f in _ANCHOR_FIELDS and p.get(f) is not None:
            out[f] = p.get(f)
    for f, v in (p.get(ANCHORED_KEY) or {}).items():
        if f == "hair_base":
            out.setdefault("hair_colour", v)
        elif f in _ANCHOR_FIELDS:
            out.setdefault(f, v)
    line = _forced_line(p)
    if line:
        out[SKIN_LINE_KEY] = line
    return out


def _anchor_value(pp, pid, f, v, src, sid, info):
    """What parent `pp` is anchored to for its child's constraint (f, v), or
    None when it cannot be (not applicable, forbidden by its traits/table).
    Returns (key, value): the key is `hair_base` for a greying head."""
    psex, page, ptraits = _who(info, pid)
    if f == "height_cm":
        ssex, sage, straits = _who(info, sid)
        if _stature_trait(ptraits) or _stature_trait(straits) \
                or "height_cm" in _locked_fields(ptraits):
            return None
        zs, zp = _height_z(v, ssex, sage), _height_z(pp.get("height_cm"), psex, page)
        if zs is None or zp is None:
            return None
        z = min(max(zp, zs - 1.0), zs + 1.0)
        return (f, pp.get("height_cm") if z == zp
                else _height_of_z(z, psex, page, 1 if z > zp else -1))
    if f in ORDINAL_SCALES:
        scale = ORDINAL_SCALES[f]
        if v not in scale or pp.get(f) is None or f in _locked_fields(ptraits):
            return None
        i = scale.index(v)
        # Judge the band against the parent's FIXED fields only (picks,
        # anchors, trait locks): a ROLLED field such as the waist is still
        # movable, and reconcile settles it around the anchor afterwards.
        # Against a rolled thick waist a slight child's parent was anchored lean
        # yet kept the soft flesh (appearance_probe D, 2026-11-29).
        keep = _fixed_fields(pp) | _locked_fields(ptraits) | {f}
        movable = set(_ANCHOR_FIELDS) | set(ORDINAL_SCALES) \
            | {r["ban"]["field"] for r in COUPLING_RULES} \
            | {r["if"].get("field") for r in COUPLING_RULES}
        view = {k: x for k, x in pp.items() if k not in movable or k in keep}
        val = _band_pick(view, f, i - 1, i + 1, psex, page, ptraits)
        return None if val is None else (f, val)
    # categorical
    if f in _locked_fields(ptraits):
        return None
    if f == "hair_colour" and pp.get("hair_colour") in _AGED_HAIR:
        if pp.get("hair_colour") == "grey" and v in BASE_HAIR_COLOURS:
            return ("hair_base", v)
        return None
    if f in FACE_KEYS and pp.get(f) is None:
        return None
    # The parent's own table and traits, not its couplings: those are settled
    # AROUND the anchor afterwards (a picked red head pulls its parents onto a
    # light line in the same stage; a picked gaunt face moves a parent's flesh).
    if v not in _allowed_values(pp, f, psex, page, ptraits, False):
        return None
    return (f, v)


def _anchor_stage(live, fixed, parents, info):
    """STAGE 0 (review decision 1): pull the parents of every picked soul.
    Writes `anchored` on the writable parents and sets the pulled fields."""
    every = dict(fixed)
    every.update(live)
    queue = sorted(c for c, p in every.items() if isinstance(p, dict)
                   and (p.get(PICKED_KEY) or p.get(ANCHORED_KEY)))
    done = set()
    while queue:
        sid = queue.pop(0)
        if sid in done:
            continue
        done.add(sid)
        src = every.get(sid)
        cons = _constraints(src)
        par = sorted(set(parents.get(sid) or ()))
        if not cons or not par:
            continue
        for f, v in cons.items():
            if f == SKIN_LINE_KEY:
                targets = par if v == SKIN_LIGHT else [_field_parent(f, par)]
            elif f in ORDINAL_SCALES or f == "height_cm":
                targets = par
            else:
                targets = [_field_parent(f, par)]
            for pid in targets:
                pp = live.get(pid)
                if not isinstance(pp, dict):
                    continue
                anc = pp.setdefault(ANCHORED_KEY, {})
                if f == SKIN_LINE_KEY:
                    if SKIN_LINE_KEY in anc:
                        continue
                    anc[SKIN_LINE_KEY] = v
                else:
                    if f in anc or (f == "hair_colour" and "hair_base" in anc):
                        continue
                    got = _anchor_value(pp, pid, f, v, src, sid, info)
                    if got is None:
                        continue
                    key, val = got
                    anc[key] = val
                    _set(pp, key, val)
                if pid not in done:
                    queue.append(pid)
    for p in live.values():
        if isinstance(p, dict) and not p.get(ANCHORED_KEY):
            p.pop(ANCHORED_KEY, None)


def _pick_radius(f):
    """How far a picker's kin may stray from his pick of ordinal `f`: one
    step on a scale of four values or more, none on a scale of three or fewer
    (hips, legs, feet). There a middle pick's +-1 is the whole scale — a lord
    who picked average hips held nothing, and his sister kept her narrow ones
    (hartsvale, 2026-09-29)."""
    return 0 if len(ORDINAL_SCALES[f]) <= 3 else 1


def _window_for(p, f, w, sex, age, traits):
    """The pick window `w` = (lo, hi) as this soul may keep it: an EXACT
    window (lo == hi) whose one value the soul's own table or traits bar
    (couplings aside — reconcile settles those around it) widens to the step
    either side, rather than holding nothing. Anything else is `w` itself.
    No draw: a pure function of the sheet, so every pass agrees."""
    if w is None or w[0] != w[1]:
        return w
    scale = ORDINAL_SCALES[f]
    if not 0 <= w[0] < len(scale):
        return w
    if scale[w[0]] in _allowed_values(p, f, sex, age, traits, False):
        return w
    return (w[0] - 1, w[1] + 1)


def _pick_windows(live, fixed, parents):
    """THE PICK WINDOW (user, 2026-09-28: "family is only based on the
    player's pick"). {cid: {field: (lo, hi)}} for every WRITABLE soul whose
    immediate blood kin picked an ordinal: each picked RESEMBLE_ORDINALS field
    at scale index i holds the picker's siblings (full and half — any other
    child of either of his parents) and his own children to [i-r, i+r], r
    from _pick_radius: one step on a long scale, the exact pick on a scale of
    three (_resemble widens that to +-1 for a soul whose own table bars the
    pick — _window_for). His parents are held within +-1 of the pick by the
    anchor stage, so the pick always lies in his siblings' parent band.
    Nobody further out —
    grandparents, nephews, cousins, grandchildren, spouses — and no unpicked
    or categorical field: those keep the parent band alone. Two pickers over
    one soul intersect (an empty result leaves the parent band as it is).

    Without it a sibling of a picked lean lord, both parents anchored at
    average, could still clamp to soft — one step past what he chose.
    A pure function of the picks and the parent links, so every pass lands in
    the same place (idempotent)."""
    every = dict(fixed)
    every.update(live)
    # Only a soul's OWN picks set a window — "only based on the player's
    # pick". A consort dealt the lord's tastes carries picks too, and hers
    # would narrow his children, or, not overlapping his, drop his window
    # from them altogether (a gaunt lord, a stout-fat wife).
    pickers = sorted(c for c, p in every.items() if isinstance(p, dict) and p.get(PICKED_KEY)
                     and not p.get(TASTE_DEALT_KEY))
    if not pickers:
        return {}
    kids_of = {}
    for c, ps in parents.items():
        for q in set(ps or ()):
            kids_of.setdefault(q, set()).add(c)
    out = {}
    for sid in pickers:
        p = every[sid]
        wins = {}
        for f in sorted(_picked(p)):
            if f in RESEMBLE_ORDINALS and p.get(f) in ORDINAL_SCALES[f]:
                i = ORDINAL_SCALES[f].index(p[f])
                r = _pick_radius(f)
                wins[f] = (i - r, i + r)
        if not wins:
            continue
        kin = set(kids_of.get(sid, ()))
        for q in set(parents.get(sid) or ()):
            kin |= kids_of.get(q, set())
        kin.discard(sid)
        for c in sorted(kin):
            if c not in live:
                continue
            cw = out.setdefault(c, {})
            for f, (lo, hi) in wins.items():
                if f in cw:
                    lo, hi = max(lo, cw[f][0]), min(hi, cw[f][1])
                cw[f] = (lo, hi)
    return out


def _resemble(p, cid, sex, age, traits, par, psheets, info, albino, window=None):
    """The child's sheet takes after its parents (see THE HARMONISER).
    `window` is its {field: (lo, hi)} from _pick_windows (an exact window
    the soul's own table bars widened to +-1 by _window_for): the parent band
    is intersected with it (never empty for a picker's sibling or child — his
    parents are anchored within +-1 of his pick, so the pick lies in his
    siblings' band, and his own value lies in his children's; were it empty,
    the parent band stands alone)."""
    fixedf = _fixed_fields(p) | _locked_fields(traits)
    known = {pid: ps for pid, ps in psheets.items() if isinstance(ps, dict)}
    if not known:
        return
    # --- height, in adult-equivalent z (review decision 3) -------------------
    if ("height_cm" not in fixedf and not _stature_trait(traits)
            and p.get("height_cm") and sex is not None):
        zs = []
        for pid, ps in known.items():
            psex, page, ptraits = _who(info, pid)
            if _stature_trait(ptraits):
                continue
            z = _height_z(ps.get("height_cm"), psex, page)
            if z is not None:
                zs.append(z)
        z0 = _height_z(p.get("height_cm"), sex, age)
        if zs and z0 is not None:
            lo, hi = min(zs) - 1.0, max(zs) + 1.0
            if z0 < lo or z0 > hi:
                _set(p, "height_cm", _height_of_z(min(max(z0, lo), hi), sex, age,
                                                  1 if z0 < lo else -1))
    # --- the ordinals ------------------------------------------------------
    bands = {}      # field -> the band it was settled in (for _repair_partner)
    for f in RESEMBLE_ORDINALS:
        if f in fixedf or p.get(f) is None:
            continue
        if f == "bust" and not (_is_female(sex) and (age or 0) >= 14):
            continue
        scale = ORDINAL_SCALES[f]
        vals = [scale.index(ps.get(f)) for ps in known.values() if ps.get(f) in scale]
        if not vals:
            continue
        lo, hi = min(vals) - 1, max(vals) + 1
        w = _window_for(p, f, (window or {}).get(f), sex, age, traits)
        if w is not None and max(lo, w[0]) <= min(hi, w[1]):
            lo, hi = max(lo, w[0]), min(hi, w[1])
        # Every in-band value barred by a coupling with what is settled: move
        # the partner inside ITS band first (2026-10-05, _repair_partner).
        _repair_partner(p, f, lo, hi, bands, fixedf, sex, age, traits)
        val = _band_pick(p, f, lo, hi, sex, age, traits)
        if val is not None:
            _set(p, f, val)
        bands[f] = (lo, hi)
    # --- colour and the softer face fields: a parent's value, by chance ------
    for f, chance in RESEMBLE_CATEGORICAL:
        if f in fixedf or p.get(f) is None:
            continue
        if f in ("hair_colour", "eye_colour") and albino:
            continue
        if f == "eye_colour" and ("Vampire" in traits or p.get("vampire_dormant")
                                  or p.get("eye_colour") == _VAMPIRE_EYES_VALUE):
            continue
        if f == "hair_colour" and p.get(f) in _AGED_HAIR:
            continue
        if random.Random(f"resemble:{f}:{cid}").random() >= chance:
            continue
        pid = _field_parent(f, par)
        v = _parent_value(known.get(pid), pid, f, info)
        if v and v in _allowed_values(p, f, sex, age, traits, True):
            _set(p, f, v)
    # --- the dynasty face: the favoured parent's bones ------------------------
    fav = _face_parent(cid, par)
    if fav is not None and fav in known:
        for f in DYNASTY_FACE_FIELDS:
            if f in fixedf or p.get(f) is None:
                continue
            v = _parent_value(known[fav], fav, f, info)
            if v and v in _allowed_values(p, f, sex, age, traits, True):
                _set(p, f, v)


def _settle_one(cid, live, fixed, parents, info, albino, window=None):
    p = live[cid]
    sex, age, traits = _who(info, cid)
    albino = albino or _is_albino_sheet(p, traits)
    par = sorted(set(parents.get(cid) or ()))
    psheets = {pid: (live[pid] if pid in live else fixed.get(pid)) for pid in par}
    if _RESEMBLE:
        _resemble(p, cid, sex, age, traits, par, psheets, info, albino, window)
    line = _forced_line(p)
    if line is None:
        plines = [skin_line_of(ps) for ps in psheets.values() if isinstance(ps, dict)]
        plines = [ln for ln in plines if ln]
        if plines:
            line = SKIN_TANNED if SKIN_TANNED in plines else SKIN_LIGHT
        else:
            line = skin_line_of(p)
    _apply_skin_now(p, cid, line, albino)
    reconcile(p, sex, age, traits, cid)
    _finish_rolled(p)


# ---------------------------------------------------------------------------
# IDENTICAL TWINS (wg-tweaks T4, 2026-09-29)
# ---------------------------------------------------------------------------
#
# Souls of the SAME sex born together are identical IDENTICAL_TWIN_P of the
# time: ONE roll per same-sex group per birth, on its own stream
# `twin:identical:<sorted ids>` (never physique: — the body stream is frozen).
# An identical group has an ANCHOR — the lord when he is in it (his sheet is
# the wizard's), else the LOWEST id (twins share one dob, so "eldest" is not
# in the data; the lowest id is the stable rule) — and every other member is
# a FOLLOWER whose sheet is the anchor's, whole (its `rolled` map included),
# with `twin_anchor: <anchor id>` stored in the sheet itself (the flag, no
# column). The harmoniser never settles a follower on its own: every pass
# copies the anchor's finished sheet onto it (lock_to_anchor), so no re-run,
# in any order, can make the two drift.
#
# What stays the follower's own: its beard (a grooming and faith matter,
# stamped from its own roles), and the fields an AFFLICTION fixes when only
# one of the two has it — a Hunchbacked follower's sloped shoulders, or, when
# the ANCHOR is the hunchback, the follower's own settled shoulders. The
# anchor's picks are its choices and are not copied (a follower chose
# nothing; the anchor's picks already anchor the shared parents); its
# `anchored` map IS copied, since those fields are the shared body's and
# hold for the follower exactly as for the anchor.
IDENTICAL_TWIN_P = 0.8
TWIN_ANCHOR_KEY = "twin_anchor"
# Congenital LOOK traits: an identical twin has the anchor's (and loses its
# own of these). Every other physical trait — the afflictions and marks
# (Blind, Clubfooted, Hunchbacked, Lisping, Stuttering, and any mark
# the portrait reads) — stays the follower's own.
TWIN_LOOK_TRAITS = ("Beautiful/Handsome", "Comely", "Homely", "Hideous",
                    "Strong", "Frail", "Albino", "Dwarf", "Giant")
# Never copied onto a follower (its own, or the anchor's decisions).
_TWIN_OWN_KEYS = (PICKED_KEY, TASTE_DEALT_KEY, TWIN_ANCHOR_KEY, FACIAL_HAIR_KEY)
# A VAMPIRE'S BODY KEYS (db/vampire.py owns them; named here so this module
# needs no import): the age the body stopped at and the berserk week's record.
# They are the SOUL's, never the shared body's — a mortal twin of a vampire
# must not inherit a turned age, and a vampire follower keeps its own through
# every re-lock (lock_to_anchor carries the follower's values across).
VAMPIRE_BODY_KEYS = ("turned_age", "blood_mad_until", "was_lunatic",
                     "turned_by", "sire_cid", "turned_day", "vampire_dormant",
                     "last_kill_min", "last_turn_min",
                     # V9: the failed-bite cooldown (db/vampire.BITE_FAIL_KEY)
                     "bite_fail_until")


def _affliction_locks(traits):
    """{field: value} the non-look traits in `traits` fix to a value."""
    out = {}
    for row in TRAIT_RULES:
        if row["trait"] in (traits or ()) and row["trait"] not in TWIN_LOOK_TRAITS:
            for f, v in row.get("locks", {}).items():
                if v is not None:
                    out[f] = v
    return out


def twin_anchor_of(p):
    """The anchor id an identical twin's sheet names, else None."""
    if not isinstance(p, dict):
        return None
    a = p.get(TWIN_ANCHOR_KEY)
    return a if isinstance(a, str) and a else None


def identical_twin_roll(ids):
    """ONE roll for a same-sex group born together: True = identical. Its own
    stream, keyed on the sorted ids, so any caller asking about the same
    group gets the same answer."""
    key = "twin:identical:" + ":".join(sorted(set(ids)))
    return random.Random(key).random() < IDENTICAL_TWIN_P


def pick_twin_anchor(ids, lord_id=None):
    """The lord when he is in the group, else the lowest id."""
    ids = sorted(set(ids))
    return lord_id if lord_id in ids else ids[0]


def identical_twin_plan(groups, sex_of, lord_id=None):
    """{follower id: anchor id} for every identical same-sex group.

    `groups` is an iterable of id collections, ONE per birth (the souls born
    together); `sex_of` is {cid: sex}. Each birth splits by sex and every
    same-sex set of two or more rolls once. A soul of unknown sex never
    joins a set."""
    out = {}
    for g in groups:
        by_sex = {}
        for c in sorted(set(g or ())):
            sx = sex_of.get(c)
            if not sx:
                continue
            by_sex.setdefault("F" if _is_female(sx) else "M", []).append(c)
        for ids in by_sex.values():
            if len(ids) < 2 or not identical_twin_roll(ids):
                continue
            a = pick_twin_anchor(ids, lord_id)
            for c in ids:
                if c != a:
                    out[c] = a
    return out


def twin_traits(anchor_traits, follower_traits):
    """The follower's physical traits once it is the anchor's identical twin:
    its own afflictions and marks, plus the anchor's look traits."""
    own = [t for t in (follower_traits or ()) if t not in TWIN_LOOK_TRAITS]
    looks = [t for t in (anchor_traits or ())
             if t in TWIN_LOOK_TRAITS and t not in own]
    return own + looks


def _is_whole_sheet(p):
    """A real sheet, not the skin line's old {cid: line} stand-in."""
    return isinstance(p, dict) and bool(set(p) - {SKIN_LINE_KEY})


def lock_to_anchor(p, anchor_sheet, anchor_id, traits=None, anchor_traits=None):
    """Make follower sheet `p` (in place) its anchor's sheet: every field and
    the rolled map, minus the anchor's own keys (picks, taste flag, beard),
    plus the follower's own beard and its `twin_anchor` flag. A field an
    affliction fixes (Hunchbacked's shoulders) follows the follower's own
    `traits`: the affliction's value when the follower has it, else — the
    ANCHOR's affliction (`anchor_traits`) not being inherited — the value
    `p` holds now (its own roll, or the harmoniser's own settle of it).
    Draws nothing. Returns True when `p` changed."""
    if not isinstance(p, dict) or not _is_whole_sheet(anchor_sheet):
        return False
    before = json.dumps(p, sort_keys=True)
    beard = p.get(FACIAL_HAIR_KEY)
    own_vamp = {k: p[k] for k in VAMPIRE_BODY_KEYS if k in p}
    mine = _affliction_locks(traits)
    own = {f: p.get(f) for f in _affliction_locks(anchor_traits) if f not in mine}
    new = json.loads(json.dumps(anchor_sheet))
    for k in _TWIN_OWN_KEYS + VAMPIRE_BODY_KEYS:
        new.pop(k, None)
    new.update(own_vamp)
    if beard is not None:
        new[FACIAL_HAIR_KEY] = beard
    new[TWIN_ANCHOR_KEY] = anchor_id
    for f, v in own.items():
        # The follower's own value, with no rolled entry that would put the
        # anchor's afflicted one back at the next pass's restore.
        r = new.get(ROLLED_KEY)
        if isinstance(r, dict):
            r.pop(f, None)
            if not r:
                new.pop(ROLLED_KEY, None)
        if v is None:
            new.pop(f, None)
        else:
            new[f] = v
    for f, v in mine.items():
        _set(new, f, v)
    # THE HAIR AS WORN is the soul's own, not the shared body's (wardrobe variety 2026-12-10): a
    # chosen style (dressing.set_hair_style) and a barber's cut (town_services.cut_hair: the cut
    # length, `hair_natural`, the regrowth clock) stay the follower's. The anchor's are dropped;
    # an anchor's cut leaves the follower the shared NATURAL length, uncut.
    def _dressing(k):
        return k in ("hair_style", "hair_natural") or k.startswith("hair_grow_")
    own_hair = {k: v for k, v in p.items() if _dressing(k)}
    if "hair_natural" in p:
        own_hair["hair_length"] = p.get("hair_length")
    if "hair_natural" in new:
        new["hair_length"] = new["hair_natural"]
    for k in [k for k in new if _dressing(k)]:
        new.pop(k)
    new.update(own_hair)
    if new.get("vampire_dormant"):
        new["eye_colour"] = _VAMPIRE_EYES_VALUE
    p.clear()
    p.update(new)
    return json.dumps(p, sort_keys=True) != before


def harmonise_sheets(sheets, parents, fixed=None, order=None, albino_ids=(),
                     info=None, keep_anchors=False):
    """THE HARMONISER over {cid: sheet dict}, in place. Returns the set of
    cids whose sheet changed.

    `parents` is {child cid: [parent cids]}. `fixed` holds souls this pass
    reads but must not rewrite: {cid: sheet dict}, or (the skin line's old
    form) {cid: line}. `info` is {cid: {"sex", "age", "traits"}} for every
    soul in either map — without it a soul is read as an adult of unknown sex
    (no height, bust or beard decisions). `order` is a hint (oldest first);
    the pass is parents-first by recursion and order-proof. `keep_anchors`
    keeps each writable sheet's stored anchors (a targeted pass, whose picked
    children may not be in view); otherwise they are recomputed."""
    fixed_sheets = {}
    for cid, v in (fixed or {}).items():
        if isinstance(v, dict):
            fixed_sheets[cid] = v
        elif v in SKIN_LINES:
            fixed_sheets[cid] = {SKIN_LINE_KEY: v}
    albino_ids = set(albino_ids or ())
    live = {c: p for c, p in sheets.items() if isinstance(p, dict)}
    before = {c: json.dumps(p, sort_keys=True) for c, p in live.items()}
    # ROLLED ORIGINALS: every moved field back to its roll (picks kept).
    for p in live.values():
        _restore_fields(p, list(_rolled(p)))
        if not keep_anchors:
            p.pop(ANCHORED_KEY, None)
        else:
            for f, v in (p.get(ANCHORED_KEY) or {}).items():
                if f != SKIN_LINE_KEY:
                    _set(p, f, v)
    _anchor_stage(live, fixed_sheets, parents, info)
    windows = _pick_windows(live, fixed_sheets, parents)
    done, visiting = set(), set()

    def settle(c):
        if c in done or c not in live or c in visiting:
            return
        visiting.add(c)
        for pid in parents.get(c) or ():
            settle(pid)
        # AN IDENTICAL TWIN ends every pass as its anchor's sheet: the anchor
        # is settled first (if this pass writes it) and its finished sheet
        # copied over the follower's own settle (which only decides the
        # fields an affliction of the anchor's alone fixes — lock_to_anchor).
        # An anchor with no whole sheet in view leaves the follower to the
        # ordinary pass (the DB door reads the anchor in, so this is rare).
        a = twin_anchor_of(live[c])
        if a and a != c and a in live:
            settle(a)
        visiting.discard(c)
        _settle_one(c, live, fixed_sheets, parents, info, c in albino_ids,
                    windows.get(c))
        src = None
        if a and a != c:
            src = live.get(a) if a in live else fixed_sheets.get(a)
        if _is_whole_sheet(src):
            lock_to_anchor(live[c], src, a, _who(info, c)[2], _who(info, a)[2])
        done.add(c)

    for c in _in_order(live, order):
        settle(c)
    return {c for c in live if json.dumps(live[c], sort_keys=True) != before[c]}


# ---------------------------------------------------------------------------
# consumers
# ---------------------------------------------------------------------------


def get_physique(raw):
    """Parse the stored JSON column ('' / None / garbage -> None)."""
    if not raw:
        return None
    try:
        p = json.loads(raw)
        return p if isinstance(p, dict) else None
    except (ValueError, TypeError):
        return None


# The rolled hair_length is a bare noun ("waist", "shoulder", "collar"); on its
# own it reads as nonsense to a reader OR a painter ("waist brown hair"). Say the
# length as a length. "cropped"/"shorn"/"long" are already adjectives.
_HAIR_LEN = {"waist": "waist-length", "shoulder": "shoulder-length",
             "collar": "collar-length"}

BASE_HAIR_COLOURS = {
    "dark-brown": 22,
    "brown": 22,
    "black": 10,
    "chestnut": 12,
    "fair": 10,
    "flaxen": 8,
    "auburn": 8,
    "red": 6,
}


def _derive_base_hair(p, cid=None):
    """Derive a stable base hair colour for a soul whose sheet rolled 'grey'.
    If the sheet has an explicit 'hair_base', use it. Otherwise, seed deterministically
    from the character ID (or the sheet's immutable metric attributes if cid is absent)
    so the same soul always recovers the same underlying youth colour.
    """
    if p and p.get("hair_base"):
        return p["hair_base"]
    if cid:
        seed = f"physique:hair_base:{cid}"
    elif p and p.get("cid"):
        seed = f"physique:hair_base:{p['cid']}"
    elif p:
        # Fallback for anonymous sheet dicts: seed on fixed body metrics
        seed = f"physique:hair_base:{p.get('height_cm')}:{p.get('weight_kg')}:{p.get('eye_colour')}:{p.get('complexion')}:{p.get('face_shape')}:{p.get('hair_length')}"
    else:
        seed = "physique:hair_base:default"
    rng = random.Random(seed)
    return _wchoice(rng, BASE_HAIR_COLOURS)


def face_marks(p, cid=None, sex=None, age=None):
    """The sheet's nose / mouth / jaw / hair texture.

    Sheets rolled before these fields existed do not carry them, and
    ensure_physique only backfills EMPTY sheets — so an old world would keep a
    faceless cast forever. Same idiom as _derive_base_hair: seed on the
    character id and derive, so the same soul recovers the same face on every
    read, in every world, without a migration.

    KNOWN LIMIT: a derived face is UNBIASED by comeliness (the traits are not
    in scope here), so an old world's Beautiful souls get an average nose where
    a freshly rolled one would lean straight. A fresh roll is always preferred.
    """
    have = {k: (p or {}).get(k) for k in FACE_KEYS}
    if all(have.values()) or not cid:
        return {k: v for k, v in have.items() if v}
    fem = str(sex or "").lower().startswith("f")
    rng = random.Random(f"physique:face:{cid}")
    # The child tables apply HERE TOO. roll_physique guards the age and this
    # path did not, so an old sheet's eight-year-old derived an adult's heavy
    # jaw and hooked nose and led the painter's prompt on it. An unknown age
    # (None) is treated as adult — the same default the rest of this module
    # takes when it cannot see the years.
    child = age is not None and age < CHILD_FACE_AGE
    derived = {
        "nose": _wchoice(rng, _NOSE_CHILD if child else _NOSE),
        "mouth": _wchoice(rng, _MOUTH_CHILD if child else _MOUTH),
        "jaw": _wchoice(rng, _JAW_CHILD if child else (_JAW_F if fem else _JAW_M)),
        "hair_texture": _wchoice(rng, _HAIR_TEXTURE),
    }
    return {k: (have.get(k) or derived[k]) for k in FACE_KEYS}


def beard_of(p, sex, age, cid=None):
    """The man's facial hair at his CURRENT age — the one accessor every reader
    uses. None for a woman and for anyone under 15; at 15-17 'downy' (or
    'clean-shaven' if that is his destiny); from 18 the stamped destiny.

    A sheet without the key (an old world, a read before stamping) derives one
    from the same stream with the SECULAR row — the face_marks() idiom: seeded
    on the cid, no migration. Catholic laity IS the secular row, so most souls
    derive exactly what a stamp would give them. With no key and no cid there
    is nothing to derive from, and nothing is said. An unknown age (None) is
    read as adult, like the rest of this module."""
    if _is_female(sex):
        return None
    try:
        a = int(age) if age is not None else None
    except (ValueError, TypeError):
        a = None
    if a is not None and a < BEARD_AGE:
        return None
    destiny = (p or {}).get(FACIAL_HAIR_KEY)
    if destiny not in FACIAL_HAIR_STYLES:
        if not cid:
            return None
        destiny = roll_facial_hair(cid, a, SECULAR)
    if a is not None and a < BEARD_ADULT_AGE:
        return "clean-shaven" if destiny == "clean-shaven" else "downy"
    return destiny


def _beard_phrase(style, colour):
    """The noun phrase for a beard_of() style, in the hair's colour."""
    tmpl = _BEARD_PHRASE.get(style)
    if not tmpl:
        return None
    return tmpl.format(colour) if "{}" in tmpl else tmpl


# The named segments of describe_physique, in the order the flat string says
# them. The old four come first; the lower body is LAST and is never the
# painter's (review decision 2: the portrait frames crown to waist, and a
# fifth segment sliced by position would have landed in its head clause).
PHYSIQUE_SEGMENTS = ("build", "torso", "head", "face_marks", "lower_body")


def stamp_vampire_eyes_json(raw, hidden_traits=None):
    """Ensure a Vampire (or dormant-bloodline) physique JSON carries blood-red eyes."""
    p = get_physique(raw)
    if not p:
        return raw or ""
    if ("Vampire" in (hidden_traits or ()) or bool(p.get("vampire_dormant"))):
        if p.get("eye_colour") != _VAMPIRE_EYES_VALUE:
            p["eye_colour"] = _VAMPIRE_EYES_VALUE
            return json.dumps(p)
    return raw if isinstance(raw, str) else json.dumps(p)


_MORTAL_EYE_PROSE_RX = re.compile(
    r"\b((?:pale|bright|deep|dark|light|warm|cold|clear|soft|sharp|watery)\s+)?"
    r"(blue|brown|hazel|grey|gray|green|amber)(\s+eyes)\b",
    re.IGNORECASE,
)


def _effective_eye_colour(p, physical_traits=None, hidden_traits=None):
    """Lock eye colour prose to blood-red for Vampire or dormant bloodline (OI-1807)."""
    if ("Vampire" in (hidden_traits or ()) or "Vampire" in (physical_traits or ())
            or bool((p or {}).get("vampire_dormant"))):
        return _VAMPIRE_EYES_VALUE
    return (p or {}).get("eye_colour", "brown")


def describe_physique(p, sex, age, cid=None, physical_traits=None,
                      bust_and_seat=True, hidden_traits=None):
    """ONE compact sentence — the LLM's eyes. Kept mechanical on purpose; the
    prompts' voice rules make prose of it.

    `bust_and_seat=False` drops the bust and buttocks from the line. The two
    enrichment prompts that WRITE physical_description pass it (user,
    2026-09-28): handed them as canon, the model wrote "modest breasts and
    average hips, buttocks" into every woman's description. Every other
    reader — the dialogue fallback, the idle glance, the dossier — keeps them.

    `; `-delimited segments: build; torso; head; face marks; lower body. The
    face marks are the individuating nose/mouth/jaw, OMITTED for a Homely or
    Hideous soul — those have concrete flaws dealt to them by
    portrait._ugly_features, and two sources naming one nose is a
    contradiction, not a description. The painter never reads this string: it
    takes describe_physique_parts BY NAME and leaves the lower body out.
    """
    parts = describe_physique_parts(p, sex, age, cid, physical_traits,
                                    hidden_traits=hidden_traits)
    if not bust_and_seat:
        parts["torso"] = ", ".join(s for s in parts["torso"].split(", ")
                                   if s and not s.endswith(" bust"))
        parts["lower_body"] = ", ".join(s for s in parts["lower_body"].split(", ")
                                        if s and not s.endswith(" buttocks"))
    return "; ".join(parts[k] for k in PHYSIQUE_SEGMENTS if parts.get(k))


def shown_age(p, age):
    """The age the BODY shows (vampires epic, R4): a sheet carrying
    `turned_age` stopped ageing that day, so every age-driven look — greying,
    weathering, the beard's white, the painter's age — reads the apparent age
    (db/vampire.apparent_age). Every mortal sheet has no such key and shows
    its true age. The TRUE age stays everyone else's (the dossier's "Aged N",
    the manifest, the census)."""
    if not p or age is None:
        return age
    if isinstance(p, dict) and p.get("turned_age") is None:
        return age
    try:
        from db import vampire as _vampire
        return _vampire.apparent_age(p, age)
    except Exception:
        return age


def describe_physique_parts(p, sex, age, cid=None, physical_traits=None,
                            hidden_traits=None):
    """describe_physique as NAMED segments: {build, torso, head, face_marks,
    lower_body} — '' where a segment says nothing (no sheet at all: every one
    empty). The painter (portrait.compose) reads these by name. A vampire's
    sheet is described at its APPARENT age (shown_age)."""
    if not p:
        return {k: "" for k in PHYSIQUE_SEGMENTS}
    age = shown_age(p, age)
    bits = ["{}-built".format(p.get("body_shape", "average"))]
    if p.get("height_cm"):
        bits[0] += ", {} cm and {} kg".format(p.get("height_cm"), p.get("weight_kg"))
    torso = "{} shoulders, {} arms, {} waist".format(
        p.get("shoulders", "average"), p.get("arms", "average"), p.get("waist", "average"))
    if p.get("bust"):
        torso += ", {} bust".format(p["bust"])
    hair_len = p.get("hair_length", "collar")
    hair_col = p.get("hair_colour", "brown")

    # In the 45-59 band, 'grey' hair reads a decade older (an elder in their 60s+).
    # Describe as 'greying {base_colour}' so the underlying natural colour shows
    # through. Age 60+ keeps plain 'grey'/'white'.
    try:
        age_num = int(age) if age is not None else 30
    except (ValueError, TypeError):
        age_num = 30

    if hair_col == "grey" and 45 <= age_num <= 59:
        base_col = _derive_base_hair(p, cid)
        hair_col = f"greying {base_col}"

    fm = face_marks(p, cid, sex, age_num)
    # Texture rides inside the hair phrase — "collar-length wavy auburn hair".
    # A balding head has no texture worth naming, and neither has a shorn one:
    # "shorn wavy hair" is a contradiction, and the painter answered it with
    # long curls (blackmere, 2026-10-19).
    tex = (fm.get("hair_texture")
           if p.get("hair_colour") != "balding" and hair_len != "shorn" else None)
    eye_col = _effective_eye_colour(p, physical_traits, hidden_traits)
    head = "{} {}{} hair, {} {} eyes, a {} {} face".format(
        _HAIR_LEN.get(hair_len, hair_len), (tex + " ") if tex else "", hair_col,
        p.get("eye_shape", "round"), eye_col,
        p.get("complexion", "fair"), p.get("face_shape", "oval"))
    if p.get("hair_colour") == "balding":
        head = "balding, " + head.split("hair, ", 1)[-1]

    # THE BEARD rides straight after the hair and before the eyes — after the
    # balding rewrite too, so it keeps its place there. Its colour is the hair
    # AS SAID above (the "greying X" band included); a balding head greys its
    # beard, white from seventy. Women and boys get nothing added.
    style = beard_of(p, sex, age_num, cid)
    if style:
        if p.get("hair_colour") == "balding":
            beard_col = "white" if age_num >= 70 else "grey"
        else:
            beard_col = hair_col
        beard = _beard_phrase(style, beard_col)
        if beard:
            hair_part, _sep, rest = head.partition(", ")
            head = f"{hair_part}, {beard}, {rest}"

    marks = ""
    # THE TRAIT OUTRANKS THE SHEET (the MARK_OVERRIDES law, applied to features
    # rather than colouring): a soul with dealt flaws gets no rolled face marks.
    if not {"Homely", "Hideous"} & set(physical_traits or []):
        parts = [f"{_an(fm[k])} {fm[k]} {k}"
                 for k in ("nose", "mouth", "jaw") if fm.get(k)]
        marks = ", ".join(parts)
    # THE LOWER BODY (appearance epic): hips, seat and legs, said as plainly as
    # the shoulders/arms/waist above. Not for a child — the seat is not said
    # under fourteen (the bust's gate), nor the clause at all under thirteen —
    # and a sheet rolled before the seat existed says nothing of it.
    lower = []
    if age_num >= CHILD_FACE_AGE:
        if p.get("hips"):
            lower.append("{} hips".format(p["hips"]))
        if p.get("buttocks") and age_num >= 14:
            lower.append("{} buttocks".format(p["buttocks"]))
        if p.get("legs"):
            lower.append("{} legs".format(p["legs"]))
    return {"build": bits[0], "torso": torso, "head": head, "face_marks": marks,
            "lower_body": ", ".join(lower)}


def physique_rows(p, sex, age, cid=None, physical_traits=None, hidden_traits=None):
    """The body as LABELLED ROWS for the dossier's "in full" list (user,
    2026-10-22: the run-on describe_physique sentence read as a wall).
    [{"label", "value"}] in reading order, top to toe. The SAME facts and the
    same rules as describe_physique_parts, said one per row: apparent age for
    a vampire, "greying X" from 45 to 59, no texture on a shorn or balding
    head, the beard only where beard_of grants one, no rolled nose/mouth/jaw
    for a Homely or Hideous soul, no seat under fourteen and no lower body
    under CHILD_FACE_AGE. [] when there is no sheet."""
    if not p:
        return []
    age = shown_age(p, age)
    try:
        age_num = int(age) if age is not None else 30
    except (ValueError, TypeError):
        age_num = 30
    rows = []

    def row(label, value):
        value = str(value or "").strip()
        if value:
            rows.append({"label": label, "value": value})

    if p.get("height_cm"):
        row("Height", f"{p['height_cm']} cm")
    if p.get("weight_kg"):
        row("Weight", f"{p['weight_kg']} kg")
    row("Build", p.get("body_shape", "average"))
    row("Shoulders", p.get("shoulders", "average"))
    row("Arms", p.get("arms", "average"))
    row("Waist", p.get("waist", "average"))
    if p.get("bust") and age_num >= 14:
        row("Bust", p["bust"])
    if age_num >= CHILD_FACE_AGE:
        if p.get("hips"):
            row("Hips", p["hips"])
        if p.get("buttocks") and age_num >= 14:
            row("Seat", p["buttocks"])
        if p.get("legs"):
            row("Legs", p["legs"])
    fm = face_marks(p, cid, sex, age_num)
    hair_len = p.get("hair_length", "collar")
    hair_col = p.get("hair_colour", "brown")
    if hair_col == "grey" and 45 <= age_num <= 59:
        hair_col = f"greying {_derive_base_hair(p, cid)}"
    if p.get("hair_colour") == "balding":
        row("Hair", "balding")
    else:
        tex = fm.get("hair_texture") if hair_len != "shorn" else None
        row("Hair", " ".join(x for x in (_HAIR_LEN.get(hair_len, hair_len), tex,
                                          hair_col) if x))
    style = beard_of(p, sex, age_num, cid)
    if style:
        beard_col = (("white" if age_num >= 70 else "grey")
                     if p.get("hair_colour") == "balding" else hair_col)
        row("Beard", _beard_phrase(style, beard_col))
    row("Eyes", f"{_effective_eye_colour(p, physical_traits, hidden_traits)}, "
                f"{p.get('eye_shape', 'round')}")
    row("Complexion", p.get("complexion", "fair"))
    row("Face", p.get("face_shape", "oval"))
    if not {"Homely", "Hideous"} & set(physical_traits or []):
        for k in ("nose", "mouth", "jaw"):
            if fm.get(k):
                row(k.capitalize(), fm[k])
    return rows


# ---------------------------------------------------------------------------
# THE PROSE ANSWERS TO THE SHEET — a mechanical guard after enrichment
# ---------------------------------------------------------------------------
# The enrichment model is handed describe_physique's line as canon and still
# shuffles it: hartsvale (2026-09-29) was handed "narrow waist ... average
# hips" and wrote "narrow hips", and the dossier showed the player a body he
# did not pick. A prose ban does not hold on this model class (AGENTS.md, LLM
# prompt law 3), so the written description is corrected in code.
#
# THE GUARD UNDOES ONE FAILURE and nothing else: a scale word attached to a
# body-part noun that the sheet gives a DIFFERENT word (the model moved a word
# from the waist to the hips, or invented one). It is CONSERVATIVE by design —
# a wrong correction rewrites correct prose and is saved for good, while a
# miss is only what happens with no guard at all — so whenever the sentence is
# ambiguous it is left alone. The text is tokenised and each guarded noun
# (shoulders, chest, arms, waist, hips, legs, feet) gets the scale words
# SYNTACTICALLY attached to it, in exactly three shapes:
#
#   * attributive — "<adj> <noun>", with the scale words that run back from it
#     joined by commas or 'and' ("long, lean legs"). A run of two or more is
#     taken whole only when what stands before it is a break (the start, a
#     punctuation mark, or an introducing word: "with", "and", "has"); after a
#     noun or a copula it is NOT: in "his neck thick, broad shoulders" and
#     "her build is lean, long legs" the first word belongs to the neck and the
#     build, so only the word touching the noun is looked at.
#   * predicative — "<noun> is/are <adj>" and the verbless "<noun> <adj>," that
#     ends its clause. A further word joins the run only when it too ends its
#     clause ("hips narrow and wide"): a scale word that is followed by more
#     words ("broad, heavy boots"; "wide, thick thighs") starts a new phrase and
#     belongs to that phrase.
#   * coordinated — "her hips and legs are average", "long arms and legs": the
#     adjective governs EVERY noun of the list. It is corrected only when all of
#     them carry ONE sheet word and the adjective is none of it; if the sheet
#     words differ and the adjective is one of them (hips average, legs short:
#     "hips and legs are average") the sentence is the model's compression and
#     stands, and so does a list that holds a noun this guard does not know
#     ("her hands and feet are large").
#
# WHICH WORDS ARE CORRECTED. A run is rewritten to the sheet's word only when
# it holds none of the sheet's words and every scale word in it is one the
# guard can vouch for: a word of THIS part's own scale ("narrow hips" on
# average hips), or a girth word that the sheet gives another of the
# shoulders/arms/waist/hips (the moved word: "heavy shoulders" when the waist is
# heavy). Anything else stands — "long arms" (the arms have no length: that word
# is the legs'), "heavy arms", "wide shoulders", "flat feet", "round shoulders",
# "deep shoulders of the valley" — because it may not be a scale word here at
# all. Build words ("lean", "stocky", "slight") ride along inside a run that is
# being corrected but never trigger one. A "feet" after a number or a number
# word is a unit ("three feet long"), a "chest of drawers" and a "coat of
# arms" are not bodies, hyphen compounds ("waist-length", "broad-shouldered")
# are single words that name no part, and a waist or shoulders right after the
# hair is the hair's length. The bust and the seat are never named here — they
# are kept out of the prose on purpose (29c4f47).
_PROSE_FIELDS = {"shoulders": "shoulders", "chest": "chest", "arms": "arms",
                 "waist": "waist", "hips": "hips", "legs": "legs", "feet": "feet"}
# Every word of every body scale; hair length is a noun scale ("waist",
# "shoulder"), not an adjective one, and is left out.
_PROSE_SCALE_WORDS = sorted({v for f, sc in ORDINAL_SCALES.items() if f != "hair_length"
                             for v in sc}, key=lambda w: (-len(w), w))
# Kept as a regex string: physique_prose_bench reads the words out of a fix.
_P_ADJ = r"(?<![\w-])(?:" + "|".join(re.escape(w) for w in _PROSE_SCALE_WORDS) + r")(?![\w-])"
_P_VOCAB = frozenset(_PROSE_SCALE_WORDS)
# The words of the seven guarded scales; the rest of the vocabulary (the build,
# the fat, the bust, the seat) is texture, never corrected and never a trigger.
_P_GUARDED = frozenset(w for f in _PROSE_FIELDS for w in ORDINAL_SCALES[f])
_P_SOFT = _P_VOCAB - _P_GUARDED
# The parts whose scales share one dimension (how wide/thick), so a word can be
# MOVED between them; the chest is depth, the legs length, the feet size.
_P_GIRTH = ("shoulders", "arms", "waist", "hips")
_P_GIRTH_WORDS = frozenset(w for f in _P_GIRTH for w in ORDINAL_SCALES[f])
_P_TOKEN = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*|\d+(?:[.,]\d+)*|\S")
_P_COPULAS = frozenset(("is", "are", "was", "were"))
_P_DETS = frozenset(("a", "an", "the", "his", "her", "their", "its", "my", "your", "our",
                     "this", "that", "these", "those"))
# What may stand right before a run of scale words and not own its first word:
# a determiner, a preposition, a conjunction or a verb of having. After a noun,
# a copula or any other word the first word is taken to belong to that word.
_P_INTRO = _P_DETS | frozenset((
    "with", "and", "but", "or", "of", "in", "on", "at", "by", "for", "from", "to", "than",
    "like", "as", "above", "below", "over", "under", "across", "between", "beneath",
    "beyond", "against", "around", "into", "onto", "upon", "past", "through", "toward",
    "towards", "without", "has", "have", "had", "having", "bears", "bore", "boasts",
    "carries", "shows", "displays", "sports", "features", "possesses", "owns", "very",
    "quite", "rather", "somewhat", "most", "more", "some", "any", "both", "no", "each",
    "every", "all", "such", "so", "too", "also", "yet", "still", "just", "only", "even"))
_P_NUMWORDS = frozenset((
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
    "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "hundred", "dozen", "half",
    "few", "several", "many", "some", "another"))
_P_HAIR = frozenset(("hair", "braid", "braids", "plait", "plaits", "tresses", "locks",
                     "ponytail", "mane", "curls", "ringlets"))
_P_ARTICLE = re.compile(r"(?<![\w-])(?P<art>an?)\s+$", re.IGNORECASE)


def _p_tokens(text):
    """[(start, end, lower, kind)]: kind 'w' word (a hyphen compound is ONE
    word), 'n' number, 'p' any other mark."""
    out = []
    for m in _P_TOKEN.finditer(text):
        w = m.group()
        out.append((m.start(), m.end(), w.lower(),
                    "n" if w[0].isdigit() else "w" if w[0].isalpha() else "p"))
    return out


def _p_sep_back(toks, j):
    """(k, kind): k is the token before the comma / 'and' / ', and' that ends
    right before toks[j] (-1 at the start of the text); None if no separator."""
    if j >= 1:
        a = toks[j - 1][2]
        if a == ",":
            return j - 2, ","
        if a == "and":
            if j >= 2 and toks[j - 2][2] == ",":
                return j - 3, ", and"
            return j - 2, "and"
    return None


def _p_sep_fwd(toks, j):
    """Index of the first token after the separator that follows toks[j], or
    None (it may equal len(toks): a separator that ends the text)."""
    n = len(toks)
    if j + 1 < n:
        a = toks[j + 1][2]
        if a == ",":
            return j + 3 if j + 2 < n and toks[j + 2][2] == "and" else j + 2
        if a == "and":
            return j + 2
    return None


def _p_excluded(toks, i):
    """True where the guarded noun at toks[i] is not a body part on show: a
    'feet' that is a unit, a 'chest of drawers', a 'coat of arms', or a waist /
    shoulders straight after the hair (that is the hair's length)."""
    low, n = toks[i][2], len(toks)
    if low == "feet":
        if i and (toks[i - 1][3] == "n" or toks[i - 1][2] in _P_NUMWORDS):
            return True
        if i + 1 < n and toks[i + 1][2] in ("tall", "high"):
            return True
    elif low == "chest":
        if i + 1 < n and toks[i + 1][2] == "of":
            return True
    elif low == "arms":
        if i and toks[i - 1][2] == "of":
            return True
    elif low in ("waist", "shoulders"):
        j = i - 1
        while j >= 0 and toks[j][2] == ",":
            j -= 1
        if j >= 0 and toks[j][2] in _P_HAIR:
            return True
    return False


def _p_terminated(toks, j):
    """True where the scale word at toks[j] ends its clause (the same
    lookahead a predicate has always needed: a mark, the end, 'and'/'but'/'with')."""
    if j + 1 >= len(toks):
        return True
    t = toks[j + 1]
    return (t[3] == "p" and t[2] in ",.;:!?)") or t[2] in ("and", "but", "with")


def _p_attr_run(toks, i):
    """Token indices of the scale words that modify the noun at toks[i] from
    before it, or None. The word touching the noun always; the words that run
    back from it over commas / 'and' only when what stands before the run is a
    break (see the guard's header)."""
    j = i - 1
    if j < 0 or toks[j][3] != "w" or toks[j][2] not in _P_VOCAB:
        return None
    run = [j]
    while True:
        sep = _p_sep_back(toks, run[0])
        if sep is None or sep[0] < 0 or toks[sep[0]][3] != "w" or toks[sep[0]][2] not in _P_VOCAB:
            break
        run.insert(0, sep[0])
    if len(run) > 1:
        before = run[0] - 1
        if before >= 0 and toks[before][3] != "p" and toks[before][2] not in _P_INTRO:
            run = [run[-1]]
    return run


def _p_pred_run(toks, i):
    """Token indices of the scale words that are said OF the noun at toks[i]
    after it ('<noun> is broad', '<noun> narrow,'), or None. Every word must end
    its clause; a scale word followed by more words belongs to those words."""
    n = len(toks)
    j = i + 1
    if j < n and toks[j][2] in _P_COPULAS:
        j += 1
    if j >= n or toks[j][3] != "w" or toks[j][2] not in _P_VOCAB or not _p_terminated(toks, j):
        return None
    run = [j]
    while True:
        m = _p_sep_fwd(toks, run[-1])
        if (m is None or m >= n or toks[m][3] != "w" or toks[m][2] not in _P_VOCAB
                or not _p_terminated(toks, m)):
            break
        run.append(m)
    return run


def _p_governed_after(toks, i):
    """The nouns an attributive run before toks[i] governs: the noun and any
    guarded noun coordinated straight after it ('long arms and legs')."""
    group, n = [i], len(toks)
    while True:
        m = _p_sep_fwd(toks, group[-1])
        if m is None or m >= n or toks[m][3] != "w" or toks[m][2] not in _PROSE_FIELDS:
            break
        after = toks[m + 1] if m + 1 < n else None
        if after is not None and (after[2] in _P_COPULAS or after[2] in _P_VOCAB):
            break  # that noun has a predicate of its own: 'narrow shoulders, waist trim'
        group.append(m)
    return group


def _p_governed_before(toks, i):
    """(nouns, unknown): the nouns a predicate after toks[i] is said of — the
    noun and every guarded noun coordinated before it ('her hips and legs are
    ...') — and whether the list holds a noun this guard does not know ('her
    hands and feet are large'): then the adjective is not said of the body parts
    alone and the caller leaves the sentence be."""
    group, cur = [i], i
    while True:
        det = cur >= 1 and toks[cur - 1][2] in _P_DETS
        sep = _p_sep_back(toks, cur - 1 if det else cur)
        if sep is None or sep[0] < 0:
            break
        if det and sep[1] == ", and":
            break  # ', and his arms are thin' opens a clause, it does not extend a list
        k = sep[0]
        t = toks[k]
        if t[3] == "w" and t[2] in _PROSE_FIELDS:
            group.insert(0, k)
            cur = k
            continue
        if (not det and sep[1] == "and" and t[3] == "w" and t[2] not in _P_VOCAB
                and t[2] not in _P_INTRO and t[2] not in _P_COPULAS):
            return group, True
        break
    return group, False


def _p_correctable(w, f, p):
    """May the guard call scale word `w` wrong on part `f`? Its own scale's
    words yes; a girth word that the sheet gives another girth part (moved), yes;
    nothing else (it may not be a scale word here at all)."""
    if w in ORDINAL_SCALES.get(f, ()):
        return True
    if f in _P_GIRTH and w in _P_GIRTH_WORDS:
        return any(p.get(g) == w for g in _P_GIRTH if g != f)
    return False


def _p_decide(p, fields, words):
    """The sheet's word to put over a run of scale `words` that governs
    `fields`, or None to leave it alone (see the header: ambiguity stands)."""
    want = set()
    for f in fields:
        v = p.get(f)
        if not isinstance(v, str) or v not in ORDINAL_SCALES.get(f, ()):
            return None
        want.add(v)
    if len(want) != 1 or want & set(words):
        return None
    wrong = False
    for w in words:
        if w in _P_SOFT:
            continue
        if not all(_p_correctable(w, f, p) for f in fields):
            return None
        wrong = True
    return next(iter(want)) if wrong else None


def _reconcile_prose(text, p):
    toks = _p_tokens(text)
    edits, taken = [], []
    for pred in (False, True):
        for i, t in enumerate(toks):
            if t[3] != "w" or t[2] not in _PROSE_FIELDS or _p_excluded(toks, i):
                continue
            if pred:
                run = _p_pred_run(toks, i)
                if run is None:
                    continue
                group, unknown = _p_governed_before(toks, i)
                if unknown:
                    continue
            else:
                run = _p_attr_run(toks, i)
                if run is None:
                    continue
                group = _p_governed_after(toks, i)
            if any(_p_excluded(toks, k) for k in group):
                continue
            fields = [_PROSE_FIELDS[toks[k][2]] for k in group]
            new = _p_decide(p, fields, [toks[k][2] for k in run])
            if new is None:
                continue
            s, e = toks[run[0]][0], toks[run[-1]][1]
            if any(s < t1 and t0 < e for t0, t1 in taken):
                continue
            taken.append((s, e))
            if text[s:s + 1].isupper():
                new = new[:1].upper() + new[1:]
            art = _P_ARTICLE.search(text, 0, s) if not pred else None
            edits.append((s, e, fields, text[s:e].lower(), new, art.span("art") if art else None))
    if not edits:
        return text, []
    out, fixes = text, []
    for s, e, fields, was, new, art in sorted(edits, key=lambda x: x[0], reverse=True):
        out = out[:s] + new + out[e:]
        if art is not None:
            s0, s1 = art
            fixed = _an(new)
            if out[s0:s0 + 1].isupper():
                fixed = fixed.capitalize()
            out = out[:s0] + fixed + out[s1:]
        for f in reversed(fields):
            fixes.append((f, was, new.lower()))
    fixes.reverse()
    return out, fixes


def reconcile_prose_to_sheet(text, sheet):
    """(text, fixes): `text` with the scale words attached to each body-part
    noun set to the sheet's value (see THE PROSE ANSWERS TO THE SHEET), and
    [(field, was, now)] for each run changed ('was' is the run as written,
    lower-cased; a run that governs several parts is listed once per part).
    `sheet` is a sheet dict or its stored JSON. No sheet, no text, or nothing
    to change: (text, []). It never raises: on anything unforeseen the text
    stands.

    A run that already holds the sheet's word is left alone ('long, lean
    legs' on long legs keeps its texture); any other run the guard can vouch
    for becomes the sheet's word alone ('long, lean legs' on proportionate
    legs -> 'proportionate legs'). An 'a'/'an' right before a changed run is
    made to agree with it, and a capital on the run's first letter is kept."""
    try:
        p = get_physique(sheet) if isinstance(sheet, str) else sheet
        if not isinstance(text, str) or not text or not isinstance(p, dict):
            return text, []
        out, fixes = _reconcile_prose(text, p)
        if p.get("eye_colour") == _VAMPIRE_EYES_VALUE:
            def _sub_eye(m):
                was = m.group(0)
                rep = ("Blood-red" if was[0].isupper() else _VAMPIRE_EYES_VALUE) + m.group(3)
                fixes.append(("eye_colour", was.lower(), rep.lower()))
                return rep
            out = _MORTAL_EYE_PROSE_RX.sub(_sub_eye, out)
        return out, fixes
    except Exception:
        return text, []


def figure_of(p, sex, age, physical_traits=None):
    """Compact known-gated client bundle for ghost-figure silhouettes.
    No head fields — the ghost is faceless; the head serves prompts/portraits.
    When `p` is empty (e.g. an unrolled placeholder sheet), still emits sex and
    age_bucket so children and women are sized and shaped honestly (OI-2687)."""
    p = p if isinstance(p, dict) else {}
    if not p and sex is None and age is None and not physical_traits:
        return None
    age = shown_age(p, age)      # a vampire's figure is the age it stopped at
    if age is None:
        age = 30
    traits = physical_traits or []
    stature = "giant" if "Giant" in traits else "dwarf" if "Dwarf" in traits else None
    frame = "strong" if "Strong" in traits else "frail" if "Frail" in traits else None
    return {
        "sex": "f" if str(sex or "").lower().startswith("f") else "m",
        "age_bucket": age_bucket(age),
        "height_cm": p.get("height_cm"),
        "shape": p.get("body_shape"),
        "shoulders": p.get("shoulders"),
        "waist": p.get("waist"),
        "hips": p.get("hips"),
        "bust": p.get("bust"),
        # None on a sheet rolled before the seat existed: the client reads a
        # missing value as 'average' before any arithmetic.
        "buttocks": p.get("buttocks"),
        "body_fat": p.get("body_fat"),
        "frame": frame,
        "stature": stature,
    }


# ---------------------------------------------------------------------------
# schema + boot backfill
# ---------------------------------------------------------------------------


def _age_of(dob, current_date):
    if not dob or not current_date:
        return 30
    return current_date.year - dob.year - (
        (current_date.month, current_date.day) < (dob.month, dob.day))


def _game_today(conn):
    tres = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    return tres.get_next()[0] if tres.has_next() else None


def public_faith_of(conn, cid):
    """The soul's OPEN faith id (its FOLLOWS_RELIGION edge), or None.
    SECRETLY_FOLLOWS is never queried in this module. Ordered, so a soul with
    a stray second edge still reads one faith every time."""
    res = conn.execute(
        "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "RETURN r.id ORDER BY r.id", {"id": cid})
    return res.get_next()[0] if res.has_next() else None


def _public_faiths(conn):
    """{cid: public faith id} for the whole world, in one read (it is an edge,
    not a column). The lowest id wins where a soul has two, deterministically."""
    faiths = {}
    try:
        res = conn.execute(
            "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
            "RETURN c.id, r.id")
        while res.has_next():
            cid, rid = res.get_next()
            if rid and (cid not in faiths or rid < faiths[cid]):
                faiths[cid] = rid
    except Exception:
        pass  # a world with no religion tables: everyone reads secular
    return faiths


def stamp_facial_hair(conn, cid, today=None):
    """Stamp ONE soul's facial_hair from the graph, right after his faith is
    assigned: the public faith edge, his roles and nobility, his age now.

    WRITE ONCE — a woman, an empty sheet or a sheet already carrying the key is
    left exactly as it is. No faith edge at all stamps the secular row (the
    soul truly has none). Safe inside a caller's transaction: plain reads of
    base columns and one SET. Returns True when it wrote."""
    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.gender, c.dob, c.roles, "
        "coalesce(c.is_noble, false), coalesce(c.physique, '')", {"id": cid})
    if not res.has_next():
        return False
    gender, dob, roles, is_noble, raw = res.get_next()
    if _is_female(gender):
        return False
    p = get_physique(raw)
    if p is None or p.get(FACIAL_HAIR_KEY):
        return False
    if today is None:
        today = _game_today(conn)
    faith = public_faith_of(conn, cid)
    stamp_facial_hair_sheet(p, cid, gender, _age_of(dob, today),
                            faith or SECULAR, list(roles or []), is_noble)
    conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                 {"id": cid, "p": json.dumps(p)})
    return True


def stamp_facial_hair_many(conn, cids, today=None):
    """stamp_facial_hair for many souls: the same read, the same rule and the
    same sheet per soul, asked in two queries and written in one UNWIND
    instead of three statements each. A soul's faith is public_faith_of's
    answer (the lowest faith id). Returns how many sheets it wrote."""
    ids = list(dict.fromkeys(c for c in cids if c))
    if not ids:
        return 0
    res = conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender, c.dob, "
        "c.roles, coalesce(c.is_noble, false), coalesce(c.physique, '')", {"ids": ids})
    rows = {}
    while res.has_next():
        r = res.get_next()
        rows.setdefault(r[0], r[1:])
    todo = []
    for cid in ids:
        if cid not in rows:
            continue
        gender, dob, roles, is_noble, raw = rows[cid]
        if _is_female(gender):
            continue
        p = get_physique(raw)
        if p is None or p.get(FACIAL_HAIR_KEY):
            continue
        todo.append((cid, gender, dob, roles, is_noble, p))
    if not todo:
        return 0
    if today is None:
        today = _game_today(conn)
    faiths = {}
    res = conn.execute(
        "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY r.id",
        {"ids": [t[0] for t in todo]})
    while res.has_next():
        cid, rid = res.get_next()
        faiths.setdefault(cid, rid)
    writes = []
    for cid, gender, dob, roles, is_noble, p in todo:
        stamp_facial_hair_sheet(p, cid, gender, _age_of(dob, today),
                                faiths.get(cid) or SECULAR, list(roles or []), is_noble)
        writes.append({"id": cid, "p": json.dumps(p)})
    for i in range(0, len(writes), _SKIN_WRITE_CHUNK):
        conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) "
                     "SET c.physique = r.p", {"rows": writes[i:i + _SKIN_WRITE_CHUNK]})
    return len(writes)


def ensure_facial_hair(conn):
    """Every MAN's sheet without facial_hair gets it, from the DB's public faith
    + roles, his age taken as current. Old worlds (forged before the beard) and
    any mint that did not know its faith. Per-row auto-commit SETs, no manual
    transaction (Kuzu 0.11.3 rolls back on stalls). Idempotent; never touches a
    sheet that already has the key, a woman's sheet, or any other field.
    Returns how many sheets it stamped."""
    # The CONTAINS is only a prefilter — every row is parsed and re-checked. A wizard-made sheet carries the
    # key NESTED in its "rolled" record (the lord's picks), so the bare text is no proof of a top-level key:
    # those rows always come through to the re-check (physique_probe: the lord went unkeyed).
    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.physique, '') <> '' "
        "AND (NOT (c.physique CONTAINS $key) OR c.physique CONTAINS '\"rolled\"') "
        "RETURN c.id, c.gender, c.dob, c.roles, coalesce(c.is_noble, false), "
        "c.physique", {"key": f'"{FACIAL_HAIR_KEY}"'})
    rows = []
    while res.has_next():
        row = res.get_next()
        if not _is_female(row[1]):
            rows.append(row)
    if not rows:
        return 0
    today = _game_today(conn)
    faiths = _public_faiths(conn)
    done = 0
    for cid, gender, dob, roles, is_noble, raw in rows:
        new = stamp_facial_hair_json(raw, cid, gender, _age_of(dob, today),
                                     faiths.get(cid) or SECULAR,
                                     list(roles or []), is_noble)
        if new == raw:
            continue
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                     {"id": cid, "p": new})
        done += 1
    return done


def ensure_physique(conn):
    """Boot doctor pass: lazy column + one-time deterministic backfill for
    every Character with an empty sheet, then the facial-hair pass for every
    man whose sheet lacks one (ensure_facial_hair). Per-row auto-commit SETs
    (no manual transaction — Kuzu 0.11.3 rolls back on stalls). Idempotent.
    Returns the number of BODIES rolled (the beard pass counts its own)."""
    try:
        conn.execute("ALTER TABLE Character ADD physique STRING DEFAULT ''")
    except Exception:
        pass  # column exists (the established lazy-column pattern)

    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.physique, '') = '' RETURN count(c)")
    missing = res.get_next()[0] if res.has_next() else 0

    done = 0
    # NOT an early return: the beard pass below must run on a world whose
    # bodies are all rolled already — that is every world forged before it.
    if missing:
        today = _game_today(conn)
        faiths = _public_faiths(conn)
        rows = []
        res = conn.execute(
            "MATCH (c:Character) WHERE coalesce(c.physique, '') = '' "
            "RETURN c.id, c.dob, c.gender, c.physical_traits, c.roles, "
            "coalesce(c.is_noble, false)")
        while res.has_next():
            rows.append(res.get_next())

        for cid, dob, gender, traits, roles, is_noble in rows:
            sheet = roll_physique(cid, gender, _age_of(dob, today), list(traits or []),
                                  religion_id=faiths.get(cid) or SECULAR,
                                  roles=list(roles or []), is_noble=is_noble)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.physique = $p",
                {"id": cid, "p": json.dumps(sheet)},
            )
            done += 1

    _repair_trait_bans(conn)
    ensure_facial_hair(conn)
    return done


def _repair_trait_bans(conn):
    """Boot doctor pass: heal stored sheets whose frame/shoulders/arms violate
    their own Frail/Strong trait bans (e.g. a placeholder materialized before
    main._prepare_ondemand re-rolled physique on new physical_traits, or a
    Giant+Frail rolled before Frail beat Giant on body_shape). Idempotent."""
    today = _game_today(conn)
    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.physique, '') <> '' "
        "RETURN c.id, c.dob, c.gender, c.physical_traits, c.physique")
    todo = []
    while res.has_next():
        cid, dob, gender, traits, raw = res.get_next()
        t = list(traits or ())
        if "Frail" not in t and "Strong" not in t:
            continue
        p = get_physique(raw)
        if not isinstance(p, dict):
            continue
        frail = "Frail" in t
        bad = (
            (frail and (p.get("body_shape") in ("stocky", "stout", "broad")
                        or p.get("shoulders") in ("broad", "massive")
                        or p.get("arms") in ("thick", "brawny")))
            or (not frail and "Strong" in t
                and (p.get("body_shape") in ("slight", "lean")
                     or (p.get("shoulders") in ("narrow", "sloped") and "Hunchbacked" not in t)
                     or p.get("arms") in ("thin", "average", "sinewy")))
        )
        if bad:
            todo.append((cid, dob, gender, t, p))
    for cid, dob, gender, t, p in todo:
        age = _age_of(dob, today)
        moved_body = False
        if "Frail" in t:
            if p.get("body_shape") in ("stocky", "stout", "broad"):
                p["body_shape"] = "average"
                moved_body = True
            if p.get("shoulders") in ("broad", "massive"):
                p["shoulders"] = "sloped" if "Hunchbacked" in t else "average"
            if p.get("arms") in ("thick", "brawny"):
                p["arms"] = "sinewy"
            if moved_body and age >= 10 and p.get("body_fat") in ("gaunt", "stout-fat"):
                p["body_fat"] = "soft" if p["body_fat"] == "stout-fat" else "lean"
        elif "Strong" in t:
            if p.get("body_shape") in ("slight", "lean"):
                p["body_shape"] = "average"
                moved_body = True
            if p.get("shoulders") in ("narrow", "sloped") and "Hunchbacked" not in t:
                p["shoulders"] = "average"
            if p.get("arms") in ("thin", "average", "sinewy"):
                p["arms"] = "thick"
            if moved_body and age >= 10 and p.get("body_fat") in ("gaunt", "stout-fat"):
                p["body_fat"] = "lean" if p["body_fat"] == "gaunt" else "soft"
        if moved_body:
            if "waist" in p:
                p["waist"] = _derive_waist(p.get("body_fat"), p.get("body_shape"), gender, t)
            if "weight_kg" in p and p.get("height_cm"):
                p["weight_kg"] = _derive_weight(
                    p["height_cm"], p.get("body_shape"), p.get("body_fat"), age, cid)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.physique = $p",
            {"id": cid, "p": json.dumps(p)})
    return len(todo)


# ---------------------------------------------------------------------------
# the skin line over the graph (see THE SKIN LINE above)
# ---------------------------------------------------------------------------

_SKIN_WRITE_CHUNK = 500


def _skin_rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _sired_edges(conn):
    d = getattr(conn, "__dict__", {})
    if not d.get("_sov_sired"):
        try:
            tables = {str(r[0]) for r in _skin_rows(
                conn, "CALL show_tables() RETURN name, type")
                if str(r[1]).upper() == "REL"}
        except Exception:
            return []
        if "SIRED" not in tables:
            return []
        try:
            conn.__dict__["_sov_sired"] = True
        except Exception:
            pass
    return _skin_rows(
        conn,
        "MATCH (s:Character)-[:SIRED]->(c:Character) RETURN s.id, c.id")


def harmonise_skin_lines_db(conn, cids=None):
    """THE HARMONISER over the GRAPH (the skin line's old door, kept by name —
    every call site already has it). Parents are read the way
    portrait._parents_of reads them — (p)-[:IS_PARENT_OF]->(c), with any
    (s)-[:SIRED]->(c) biological father replacing the male legal parent.

    cids=None: the WHOLE WORLD, parents first — the forge's pass, after every
    family and parent link exists and before any portrait is painted. Three
    reads for the whole cast (the game date, every sheet, every parent edge),
    never a query per soul, and the changed sheets written back in UNWIND
    chunks. Anchors are recomputed from the picks.

    cids=[...]: ONLY those souls are settled (a newborn, a freshly minted
    household) and only they are written; their parents outside the list are
    read, never rewritten — an existing soul's sheet is already its truth. Their
    children are read too, so a picked child still anchors a re-rolled parent,
    and so are their siblings who picked, whose picks hold them (the pick
    window); each target's stored anchors are kept.

    Plain reads of base columns and SETs of `physique`, so it is safe inside
    a caller's transaction. Returns how many sheets it rewrote."""
    if cids is not None:
        targets = list(dict.fromkeys(c for c in cids if c))
        if not targets:
            return 0
    else:
        targets = None
    today = _game_today(conn)
    sired_rows = _sired_edges(conn)
    sired_of = {c: s for s, c in sired_rows if s and c}
    if targets is None:
        rows = _skin_rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.physique, '') <> '' "
            "RETURN c.id, c.physique, c.physical_traits, c.dob, c.gender")
        edges = _skin_rows(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
            "RETURN p.id, c.id")
    else:
        edges = _skin_rows(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
            "WHERE c.id IN $ids RETURN p.id, c.id", {"ids": targets})
        edges += [(sired_of[c], c) for c in targets if c in sired_of]
        kid_edges = _skin_rows(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
            "WHERE p.id IN $ids RETURN p.id, c.id", {"ids": targets})
        kid_edges += [(s, c) for s, c in sired_rows if s in targets]
        kids = sorted({c for _p, c in kid_edges} - set(targets))
        want = sorted(set(targets) | {p for p, _c in edges} | set(kids))
        rows = _skin_rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.physique, '') <> '' "
            "RETURN c.id, c.physique, c.physical_traits, c.dob, c.gender",
            {"ids": want})
        sex_of = {r[0]: r[4] for r in rows}
        if sired_of:
            edges = [(p, c) for p, c in edges
                     if c not in sired_of or p == sired_of[c] or _is_female(sex_of.get(p))]
            kid_edges = [(p, c) for p, c in kid_edges
                         if c not in sired_of or p == sired_of[c] or _is_female(sex_of.get(p))]
            kids = sorted({c for _p, c in kid_edges} - set(targets))
        # A child who CHOSE (or was pulled into line) anchors its parents, and
        # which parent it pulls hangs on the whole couple: read its other
        # parents too, only when there is such a child in view.
        kid_ids = set(kids)
        pulling = [cid for cid, raw, *_rest in rows if cid in kid_ids
                   and any(k in (get_physique(raw) or {})
                           for k in (PICKED_KEY, ANCHORED_KEY))]
        edges = list(edges) + [e for e in kid_edges if e[1] in kid_ids]
        if pulling:
            edges += _skin_rows(
                conn,
                "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                "WHERE c.id IN $ids RETURN p.id, c.id", {"ids": sorted(pulling)})
            edges += [(sired_of[c], c) for c in pulling if c in sired_of]
        # A sibling who CHOSE holds a target (a newborn brother or sister) to
        # his picks (_pick_windows): read the targets' picked siblings too,
        # with every parent edge of theirs, only when there is one. Unpicked
        # siblings are never read — they change nothing here.
        par_ids = sorted({p for p, _c in edges})
        if par_ids:
            have = set(want)
            par_set = set(par_ids)
            sibs = sorted(({c for _p, c in _skin_rows(
                conn,
                "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                "WHERE p.id IN $ids RETURN p.id, c.id", {"ids": par_ids})}
                | {c for s, c in sired_rows if s in par_set}) - have)
            srows = []
            if sibs:
                sib_rows = _skin_rows(
                    conn,
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "AND coalesce(c.physique, '') <> '' "
                    "RETURN c.id, c.physique, c.physical_traits, c.dob, c.gender",
                    {"ids": sibs})
                srows = [r for r in sib_rows
                         if (get_physique(r[1]) or {}).get(PICKED_KEY)
                         or twin_anchor_of(get_physique(r[1])) in targets]
                # An IDENTICAL TWIN of a target is written with it: a target
                # anchor's sheet may move, and its followers move with it.
                targets += [r[0] for r in srows
                            if twin_anchor_of(get_physique(r[1])) in targets
                            and r[0] not in targets]
            if srows:
                rows = list(rows) + srows
                edges += _skin_rows(
                    conn,
                    "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                    "WHERE c.id IN $ids RETURN p.id, c.id",
                    {"ids": sorted(r[0] for r in srows)})
                edges += [(sired_of[r[0]], r[0]) for r in srows if r[0] in sired_of]
        # An IDENTICAL TWIN in the targets is locked to its anchor: read the
        # anchor too (read, never rewritten, unless it is a target itself).
        have = {r[0] for r in rows}
        tw_anchors = sorted((
            {twin_anchor_of(get_physique(r[1])) for r in rows if r[0] in targets}
            | {sired_of[c] for _p, c in edges if c in sired_of}
            | {p for p, c in edges if c in sired_of}
        ) - have - {None})
        if tw_anchors:
            rows = list(rows) + _skin_rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.physique, '') <> '' "
                "RETURN c.id, c.physique, c.physical_traits, c.dob, c.gender",
                {"ids": tw_anchors})

    sex_of = {cid: gender for cid, _raw, _tr, _dob, gender in rows}
    parents = {}
    for pid, cid in edges:
        lst = parents.setdefault(cid, [])
        if pid not in lst:
            lst.append(pid)
    if sired_of:
        sired_cids = (set(sired_of) if targets is None
                      else set(sired_of) & (set(parents) | set(targets)))
        for cid in sired_cids:
            sid = sired_of[cid]
            kept = [p for p in parents.get(cid, ())
                    if _is_female(sex_of.get(p)) and p != sid]
            parents[cid] = kept + ([sid] if sid else [])
    sheets, fixed, albino, dob_of, info = {}, {}, set(), {}, {}
    tset = None if targets is None else set(targets)
    for cid, raw, traits, dob, gender in rows:
        p = get_physique(raw)
        if p is None:
            continue
        info[cid] = {"sex": gender, "age": _age_of(dob, today) if dob else None,
                     "traits": list(traits or [])}
        if tset is not None and cid not in tset:
            fixed[cid] = p
            continue
        sheets[cid] = p
        dob_of[cid] = dob
        if "Albino" in (traits or []):
            albino.add(cid)
    # OLDEST FIRST, so the pass reads down the generations (the recursion in
    # harmonise_sheets makes it order-proof; the order keeps it readable).
    order = sorted(sheets, key=lambda c: (dob_of.get(c) is None,
                                          dob_of.get(c) or 0, c))
    changed = harmonise_sheets(sheets, parents, fixed, order, albino, info=info,
                               keep_anchors=targets is not None)
    writes = [{"id": c, "p": json.dumps(sheets[c])} for c in order if c in changed]
    for i in range(0, len(writes), _SKIN_WRITE_CHUNK):
        conn.execute(
            "UNWIND $rows AS r MATCH (c:Character {id: r.id}) "
            "SET c.physique = r.p", {"rows": writes[i:i + _SKIN_WRITE_CHUNK]})
    return len(writes)


def twin_anchor_db(conn, cid):
    """The anchor id of `cid` when it is an identical twin's follower, else
    None (one read of its sheet; any failure is None)."""
    try:
        rows = _skin_rows(conn, "MATCH (c:Character {id: $id}) "
                                "RETURN c.physique", {"id": cid})
    except Exception:
        return None
    a = twin_anchor_of(get_physique(rows[0][0])) if rows else None
    return a if a and a != cid else None


def lock_identical_twins_db(conn, ids, lord_id=None):
    """IN-PLAY TWINS (lifecycle._give_birth): `ids` were born together. Each
    same-sex set rolls once (identical_twin_plan); an identical follower takes
    the anchor's look traits and sheet and is flagged, then the harmoniser
    runs over the whole birth so the anchor is settled and the follower
    locked to it. Idempotent: a replay rolls the same dice and writes the
    same rows. Returns {follower: anchor}."""
    ids = sorted({c for c in ids or () if c})
    if len(ids) < 2:
        return {}
    rows = _skin_rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, c.physique, c.physical_traits, c.gender", {"ids": ids})
    by_id = {r[0]: r for r in rows}
    plan = identical_twin_plan([ids], {r[0]: r[3] for r in rows}, lord_id)
    for f, a in sorted(plan.items()):
        fr, ar = by_id.get(f), by_id.get(a)
        if fr is None or ar is None:
            continue
        p, ap = get_physique(fr[1]), get_physique(ar[1])
        if p is None or not _is_whole_sheet(ap):
            continue
        traits = twin_traits(list(ar[2] or []), list(fr[2] or []))
        lock_to_anchor(p, ap, a, traits, list(ar[2] or []))
        conn.execute("MATCH (c:Character {id: $id}) SET c.physical_traits = $t, "
                     "c.physique = $p", {"id": f, "t": traits, "p": json.dumps(p)})
    if plan:
        harmonise_skin_lines_db(conn, ids)
    return plan


# The unified name; the skin line's name above stays for its call sites.
harmonise_family_db = harmonise_skin_lines_db


# ---------------------------------------------------------------------------
# HAIR GROWS BACK (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai; user
# 11-21: "hair grows back one step every few months up to the length the person had before
# cutting"). Only a head a barber cut carries `hair_natural` (the length before the FIRST cut,
# set with setdefault so a second cut never forgets it) and `hair_grow_month` (its stored
# cursor: the month index of the last cut or the last step). Nobody else's sheet is touched.
# ---------------------------------------------------------------------------
HAIR_GROW_MONTHS = 3


def hair_month(day_ord):
    import datetime
    d = datetime.date.fromordinal(max(1, int(day_ord)))
    return d.year * 12 + d.month - 1


# The month the pass last ran, per connection: a once-a-month gate, not the store - each head's own
# hair_grow_month is the stored cursor, so a restart that runs the pass again is a no-op.
_HAIR_PASS_MONTH = {}


def hair_regrow_pass(conn, day_ord):
    """The month's growth, run on the FIRST DAY PROCESSED in each month (tick_engine.
    _run_day_passes_impl): a multi-day jump calls the day passes with its landing day only, so a
    journey over the 1st that lands on the 5th must still grow it (diff review N9/C7). Replay-safe:
    each head's own stored cursor says how many steps are owed, so a replayed or a skipped 1st
    neither doubles nor loses one. A style the longer hair no longer allows is dropped (the figure's
    own way at that length, always a valid one); grown back, the book-keeping goes. -> heads grown."""
    if _HAIR_PASS_MONTH.get(id(conn)) == hair_month(day_ord):
        return 0
    _HAIR_PASS_MONTH[id(conn)] = hair_month(day_ord)
    from db import body_bake
    scale = ORDINAL_SCALES["hair_length"]
    now = hair_month(day_ord)
    res = conn.execute("MATCH (c:Character) WHERE c.physique CONTAINS 'hair_natural' "
                       "AND coalesce(c.is_dead, false) = false RETURN c.id, c.physique ORDER BY c.id")
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    grown = 0
    for cid, raw in rows:
        p = get_physique(raw)
        if not p or p.get("hair_natural") not in scale:
            continue
        nat = scale.index(p["hair_natural"])
        i = scale.index(p["hair_length"]) if p.get("hair_length") in scale else nat
        bald = "bald" in str(p.get("hair_colour") or "").lower()
        last = int(p.get("hair_grow_month") or now)
        steps = 0
        while not bald and i < nat and now - last >= HAIR_GROW_MONTHS:
            i, last, steps = i + 1, last + HAIR_GROW_MONTHS, steps + 1
        if bald or i >= nat:
            p.pop("hair_natural", None)          # grown back (or never to grow): the sheet's own
            p.pop("hair_grow_month", None)
        elif not steps:
            continue
        else:
            p["hair_grow_month"] = last
        if steps:
            p["hair_length"] = scale[i]
            ad = body_bake._adapter()
            snap = body_bake.snapshot(conn, cid) if ad is not None else None
            if snap is not None:
                snap["physique"] = p
            if p.get("hair_style") and ad is not None and p["hair_style"] not in (
                    ad.hair_styles_for(snap) if snap is not None
                    else ad.HAIR_LEN_STYLES.get(scale[i], ())):
                p.pop("hair_style", None)
            grown += 1
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p", {"id": cid, "p": json.dumps(p)})
        if steps:
            body_bake.invalidate(cid)
    _drop_lapsed_faith_styles(conn, body_bake)
    return grown


def _drop_lapsed_faith_styles(conn, body_bake):
    """A chosen style a faith owns (the kegul, the forelock, the sidelocks, the Norse knot; spike
    adapter FAITHS), worn by a soul who has since left that faith, is laid down as a cut lays a style
    down: the figure already wears its own way (adapter.chosen_hair refuses it), and without this the
    old style would come back if the soul converted back. Here, in the month's pass, and not in
    religion.follow, which a peace treaty calls inside its transaction (a big string write must not
    be rolled back there). Only a faith-owned style is touched; a lock or a length is not."""
    ad = body_bake._adapter()
    if ad is None:
        return
    who = ad._hair_who()
    owned = {s for s, (_w, faiths) in who.items() if faiths}
    if not owned:
        return
    res = conn.execute("MATCH (c:Character) WHERE c.physique CONTAINS 'hair_style' "
                       "AND coalesce(c.is_dead, false) = false RETURN c.id, c.physique ORDER BY c.id")
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    for cid, raw in rows:
        p = get_physique(raw)
        st = (p or {}).get("hair_style")
        if st not in owned:
            continue
        snap = body_bake.snapshot(conn, cid)
        if snap is None or snap.get("religion_id") in who[st][1]:
            continue
        p.pop("hair_style", None)
        conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p", {"id": cid, "p": json.dumps(p)})
        body_bake.invalidate(cid)
