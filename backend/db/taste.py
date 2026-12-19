"""Everyone has a type — and an anti-type.

Attraction used to read no appearance data at all. Every soul carries a full
head-to-toe feature sheet (`db/physique.py`), but `calculate_attraction` only
ever saw the coarse beauty TIER ("Comely", "Hideous"), so who a soul ended up
loving was the base roll and nothing else. Two of one man's lovers had no more
in common than two strangers.

Measured on a synthetic 140x140 court (db/taste_probe.py section 3 reproduces
every number in this file, including the before-state): the five women a man
scored highest agreed on the features he actually cares about only +0.5 points
more often than five women drawn at random. Noise. With the taste sheet below
and the base roll narrowed to +/-70, that lift is +8.9 points — 28% of the
ceiling you would get by ranking on taste alone with the dice switched off —
while the share of pairs clearing the lover gate holds at 10.70% against the
10.42% inherited, so the world has as many lovers as before and they now have
a look in common. (Re-measured 2026-09-28 when the seat joined the axes; it
was +9.7, 30% and 10.11% before.)

Ask that question ONLY about the axes a given soul has an opinion on. Averaged
over all ten tracked features it tops out near +9 even with the dice off,
because a man holds three opinions and shrugs at the other seven; measuring
the wrong thing sent the first two attempts at these weights in the wrong
direction entirely.

So each soul gets a TASTE SHEET: three ranked feature axes he cares about,
plus an age band. Match his type and the score climbs; sit at the far end of
one of his axes and it falls. Nothing here is ever shown — no dossier row, no
prompt slot, no client payload. It is arithmetic that runs before the clamp in
`calculate_attraction` and then disappears into one integer on an edge.

THREE RULES, each guarding a defect this codebase has already shipped:

  1. THE SHEET IS DERIVED FROM THE ID, NOT STORED. No column, no migration,
     and — the real reason — a soul minted after genesis (a household hire, a
     promoted placeholder) has a type the instant she exists. Every "thin soul
     reads zero on every bar" bug in this project's history came from a lane
     that only ever ran at world-gen.

  2. THE ROLL NEVER TOUCHES THE GLOBAL `random`. `taste_sheet` draws from its
     own `random.Random`, exactly as physique.py does. One stray draw from the
     global stream inside calculate_attraction would shift every subsequent
     roll in the world-gen loop and silently change every seeded world.

  3. NO PHYSIQUE ON EITHER SIDE -> EXACTLY ZERO. MockCharacter.physique is ""
     and bond_gate_probe monkey-patches random.randint to force a perfect
     roll; both stay honest only if a featureless soul scores a flat 0. It is
     also what makes the function safe to call on a placeholder.

Dependency-free by law, like db/bond_rules.py: this lands on the dossier read
path via household_generator.baseline_relation, and must never pull
db.population_engine (-> db.map_generator -> scipy) in behind it.
"""

import functools
import json
import random

# physique.py is dependency-free too (json and random at import), so the law
# above still holds: this pulls no scipy behind it.
from db import physique as _physique

# --- the axes ---------------------------------------------------------------
# ORDINAL axes have a direction, so the anti-type comes free: the score falls
# off with distance along the scale and goes NEGATIVE past the midpoint. The
# far end of a man's own axis is the body he actively dislikes.
#
# ONE SOURCE (appearance epic, 2026-09-28): every scale but the height band is
# physique.ORDINAL_SCALES — the same lists the wizard's Appearance step and
# the family-resemblance pass read, so a type and a body cannot disagree on
# what "broad" is. (FLESH and FRAME are two different questions, and "build"
# is both. The frame is ordered by the heft physique.py itself assigns each
# shape when it derives weight — slight -1.0 ... stout +2.0 on the BMI band —
# so `broad` sits below `stout`: a broad man is wide-framed, a stout one is
# simply heavier.)
_ORDINAL = {k: list(_physique.ORDINAL_SCALES[k]) for k in (
    "body_fat", "body_shape", "waist", "bust", "hips", "buttocks", "shoulders",
    "arms", "chest", "hair_length", "legs", "feet")}
_ORDINAL["height_band"] = ["very short", "short", "middling", "tall", "very tall"]

# CATEGORICAL axes have no far end — "the opposite of green eyes" is not a
# thing — so the sheet names a loved value AND a separately drawn loathed one.
# Two pools per axis: nobody's type is pox scarring, but plenty of people are
# put off by it, and hair that has merely gone grey should cost a suitor
# nothing (a greying target matches neither pool and scores a clean 0).
_CATEGORICAL = {
    "hair_colour": (["dark-brown", "brown", "black", "chestnut",
                     "fair", "flaxen", "auburn", "red"],
                    ["dark-brown", "brown", "black", "chestnut",
                     "fair", "flaxen", "auburn", "red"]),
    "eye_colour":  (["brown", "hazel", "blue", "grey", "green"],
                    ["brown", "hazel", "blue", "grey", "green"]),
    "eye_shape":   (["round", "almond", "hooded", "deep-set", "narrow", "wide-set"],
                    ["round", "almond", "hooded", "deep-set", "narrow", "wide-set"]),
    "face_shape":  (["oval", "round", "long", "square", "heart", "angular"],
                    ["oval", "round", "long", "square", "heart", "angular", "gaunt"]),
    "complexion":  (["fair", "pale", "ruddy", "freckled", "tanned"],
                    ["fair", "pale", "ruddy", "freckled", "tanned",
                     "pocked", "blotchy", "weathered"]),
}

# SALIENCE. This table does two jobs at once, so change it knowingly:
#   1. how likely a soul is to CARE about an axis at all (the weighted draw), and
#   2. which of the three axes she drew gets the LOUD slot — taste_sheet ranks
#      the drawn three by this order, so the heaviest entry a soul draws is the
#      one worth 64 points.
# Build ahead of bust ahead of colouring (the user's order, 2026-09-06), and
# all three far ahead of feet, because that is how people describe who they
# fancy. BUILD IS TWO AXES, because the sheet rolls flesh and frame apart:
# `body_fat` is how much a soul carries (gaunt..stout-fat) and `body_shape` is
# the frame it hangs on (slight..stout). They are correlated at the forge
# (physique.py rolls fat conditioned on shape), so a soul who draws both has a
# doubly-insistent view of a body rather than two independent ones — which is
# what wanting a "type" of build actually looks like.
#
# THE ORDER COSTS A LITTLE DISCRIMINATION, KNOWINGLY. Ordinal axes are
# CENTRED, and a population piles up mid-scale (`average` flesh, a `modest`
# bust) where the axis is worth ~0 to everyone by construction; a categorical
# axis like hair colour matches sharply and only 1 in 8, so it separates
# people harder. Leading with build is therefore a deliberate trade of
# discrimination for sense — people describe a type by build long before they
# describe it by hair — not a regression to tune away. Adding the frame axis
# won most of it back.
_AXIS_WEIGHTS = {
    "body_fat": 16, "bust": 14, "body_shape": 13, "hair_colour": 12, "waist": 10,
    "height_band": 10, "hair_length": 9, "eye_colour": 8, "complexion": 7,
    # The seat sits in the hips' order (appearance epic). Adding an axis to
    # this draw shifts every soul's type — accepted for new worlds; the
    # taste_probe pins were re-baselined, its structural checks were not.
    "face_shape": 7, "hips": 6, "buttocks": 6, "shoulders": 5, "arms": 4, "chest": 3,
    "eye_shape": 3, "legs": 2, "feet": 2,
}

# A type is legible when one thing matters MOST — "above all, red hair" — so
# the three loud axes are RANKED rather than dealt equal shares.
_RANK_WEIGHTS = (64, 38, 25)
# WHY SO LARGE — and the reason is the LOVER GATE, not the consistency.
# `lover_half_eligible` wants attraction >= 80: a fixed threshold on a
# distribution. Narrowing the base roll to +/-70 therefore cut the upper tail
# and took the lovers with it — 10.42% of pairs cleared 80 before this epic,
# 7.76% at ranks 48/29/19. Widening taste widens the whole spread again and
# hands that tail back (7.76% -> 9.08% -> 10.28% at ranks 48 / 56 / 64), so
# these weights restore the world's lover count almost exactly. The souls in
# the tail are now there because they are somebody's TYPE rather than because
# the dice were kind, which is the whole point of the epic.
#
# Consistency itself PLATEAUS around +12 points from 56 upward, so every point
# of weight above that buys lovers for free and costs nothing. Do not read
# these three numbers as a consistency dial — they are a tail-width dial.
#
# THREE, AND THE TAIL WAS TRIED AND REJECTED. Giving every remaining axis a
# quiet preference too (weight 4-12) looks like it should make a man's women
# resemble each other more. Measured on a 80x200 court ranked by taste alone,
# it does the opposite: feature agreement among his top five fell from 34.8%
# to 33.0% at tail 5 and 31.3% at tail 10, because the quiet axes dilute the
# loud ones — sixteen small opinions average out into no opinion at all. A
# type is three things a soul cares about and a shrug at the rest.

# The age band everyone carries, on top of the three drawn axes. Lighter: it
# rides alongside the existing age-gap penalty in calculate_attraction.
_AGE_WEIGHT = 14
# Preferred age offsets in years (target minus evaluator), weighted toward
# one's own generation.
_AGE_OFFSETS = {-12: 1, -8: 2, -4: 3, 0: 4, 4: 3, 8: 2, 12: 1}
# Past this many years off the preferred offset, the age axis is fully sour.
_AGE_SPAN = 12.0
# Romance does not exist around the under-16 anywhere in this engine; the
# minor mask in calculate_attraction pins those pairs to -100 regardless, but
# the age axis refuses to hold an opinion in the first place.
_AGE_FLOOR = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN

# Redistribute an inapplicable axis's weight over the axes that do apply
# (see taste_score). A switch only so taste_probe can PRICE it — the off
# state is the bug, not a supported mode.
_REDISTRIBUTE = True

# Height has no band of its own on the sheet (it is stored as raw cm) and the
# bands must be read against the soul's own sex, or every woman alive is short.
_HEIGHT_CUTS = {
    "Female": (152, 159, 166, 173),
    "Male":   (165, 172, 178, 185),
}


def _wpick(rng, weights):
    """Weighted pick from a {value: weight} dict, off a seeded rng."""
    total = sum(weights.values())
    r = rng.uniform(0, total)
    upto = 0.0
    for value, w in weights.items():
        if upto + w >= r:
            return value
        upto += w
    return next(iter(weights))


@functools.lru_cache(maxsize=64)
def _ordinal_mean(length, index):
    """What the raw ordinal ramp pays a target at `index`, averaged over every
    preference a soul might have drawn. Subtracting it is what keeps the axis
    ZERO-MEAN, and that is not a nicety — it was a bug.

    The ramp is +1 on the nose and -1 at the far end, so it looks symmetric.
    It is not. A soul sitting in the MIDDLE of a scale is never more than half
    a span from anybody's taste, so she collected a standing bonus from the
    whole world: measured, it tripled the share of pairs clearing the lover
    gate (5.6% -> 17.6%) and, worse, it meant the women scoring highest were
    the AVERAGE-BUILT ones rather than anyone's actual type — the exact
    opposite of the point.

    Centred, the middle of every scale is worth nothing to anyone and the
    extremes are polarising: an ample figure is loved by the men whose taste
    runs that way and told against by the rest, which is what a type IS.
    """
    span = length - 1
    if span <= 0:
        return 0.0
    return sum(1.0 - 2.0 * abs(index - p) / span
               for p in range(length)) / length


def height_band(height_cm, gender):
    """The 5-point ordinal band for a raw height, read against the soul's sex."""
    if not height_cm:
        return None
    cuts = _HEIGHT_CUTS.get(gender or "Male", _HEIGHT_CUTS["Male"])
    scale = _ORDINAL["height_band"]
    for i, cut in enumerate(cuts):
        if height_cm < cut:
            return scale[i]
    return scale[-1]


@functools.lru_cache(maxsize=4096)
def taste_sheet(cid):
    """This soul's type, derived from her id alone and stable forever.

    Returns {"axes": ((axis, rank_weight, spec), ...), "age_offset": int},
    where spec is the preferred INDEX for an ordinal axis and a
    (loved, loathed) pair for a categorical one. Never raises; an empty id
    yields an empty sheet, which scores 0 against everyone.
    """
    if not cid:
        return {"axes": (), "age_offset": 0}
    rng = random.Random(f"taste:{cid}")

    pool = dict(_AXIS_WEIGHTS)
    drawn = []
    for _ in _RANK_WEIGHTS:
        if not pool:
            break
        axis = _wpick(rng, pool)
        pool.pop(axis, None)
        if axis in _ORDINAL:
            spec = rng.randrange(len(_ORDINAL[axis]))
        else:
            loved_pool, loathed_pool = _CATEGORICAL[axis]
            loved = rng.choice(loved_pool)
            # A soul cannot loathe what she loves; draw the aversion from what
            # is left of the (wider) loathed pool.
            rest = [v for v in loathed_pool if v != loved]
            spec = (loved, rng.choice(rest) if rest else None)
        drawn.append((axis, spec))

    # THE LOUD SLOT GOES TO THE MOST NOTICEABLE FEATURE HE DREW, not to
    # whichever came out of the bag first. Ranking by draw order let a soul's
    # PRIMARY axis — the single largest term in calculate_attraction, heavier
    # than the beauty tier — come out as `feet`, which is both absurd and
    # invisible across a hall. Sorting by the axis's own salience keeps the
    # variety (he may still have a view on feet) and puts it where it belongs,
    # third.
    drawn.sort(key=lambda pair: -_AXIS_WEIGHTS[pair[0]])
    axes = [(axis, weight, spec)
            for (axis, spec), weight in zip(drawn, _RANK_WEIGHTS)]

    return {"axes": tuple(axes), "age_offset": _wpick(rng, _AGE_OFFSETS)}


@functools.lru_cache(maxsize=8192)
def _parse(raw, gender):
    """The physique sheet as a dict, plus the derived height band.

    CACHED ON THE RAW JSON, not on the character id: world-gen evaluates every
    ordered pair, so one woman's sheet is read once per suitor — 250k parses on
    a 500-soul realm, measured at 0.8s of pure JSON on the forge's critical
    path. Keying on the string rather than the id also stays correct when a
    sheet is RE-ROLLED (population_engine re-rolls on a body-trait change); an
    id key would serve the old body forever.
    """
    try:
        p = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(p, dict):
        return None
    p = dict(p)
    p["height_band"] = height_band(p.get("height_cm"), gender)
    return p


def _features(char):
    """This soul's features, or None where there is no sheet to read — a
    placeholder, a MockCharacter, a soul mid-backfill."""
    raw = getattr(char, "physique", "") or ""
    if not raw:
        return None
    return _parse(raw, getattr(char, "gender", None))


def effective_age_offset(offset, evaluator_age):
    """The rolled offset, clamped so the IDEAL partner is never under
    _AGE_FLOOR (bug inbox 10-21: a 21-year-old 'prefers 12 years younger').
    The sheet stays derived from the id and never stored (Law 1); the clamp is
    applied where the offset is USED."""
    off = int(offset or 0)
    if evaluator_age is None:
        return off
    try:
        if int(evaluator_age) < _AGE_FLOOR:
            return off      # a child holds no opinion here at all (minor mask)
        return max(off, _AGE_FLOOR - int(evaluator_age))
    except (TypeError, ValueError):
        return off


def _age_score(evaluator, target, sheet):
    """The age-band term, in attraction points. Silent when either soul is
    under 16 — the minor mask pins those pairs to -100 anyway, but this refuses
    to hold the opinion in the first place."""
    e_age = getattr(evaluator, "age", None)
    t_age = getattr(target, "age", None)
    if (e_age is None or t_age is None
            or e_age < _AGE_FLOOR or t_age < _AGE_FLOOR):
        return 0.0
    off = abs((t_age - e_age) - effective_age_offset(sheet["age_offset"], e_age))
    return _AGE_WEIGHT * max(-1.0, 1.0 - off / _AGE_SPAN)


def taste_score(evaluator, target):
    """How far this target sits from the evaluator's type, in attraction points.

    Roughly [-141, +141] at the rails, far less in practice: three ranked
    feature axes (64/38/25) and an age band (14). A feature the target has not got — the bust of a man, the sheet of a
    placeholder — scores 0 rather than a penalty: an unanswerable question is
    not a disappointment. Reads only; draws no dice, touches no global state,
    and never raises.
    """
    try:
        feats = _features(target)
        if feats is None:
            return 0
        sheet = taste_sheet(getattr(evaluator, "id", "") or "")
        if not sheet["axes"]:
            return 0

        # WHICH AXES CAN THIS TARGET EVEN ANSWER? A man has no bust; a bald
        # soul no hair length. Such an axis used to score 0 and simply
        # disappear, which quietly gutted the types of everyone whose eye is
        # on men: `bust` is the 64-point PRIMARY of a quarter of all souls, so
        # every heterosexual woman and homosexual man who drew it walked
        # around with a dead loudest preference and a type worth a third less
        # than her sheet says. The weight is REDISTRIBUTED over the axes that
        # do apply instead, so a soul's taste is full-strength whoever she is
        # looking at, and an unanswerable question stays what it was — not a
        # disappointment, and now not a mutilation either.
        usable = []
        for axis, weight, spec in sheet["axes"]:
            value = feats.get(axis)
            if value is None:
                continue
            if axis in _ORDINAL and (value not in _ORDINAL[axis]
                                     or len(_ORDINAL[axis]) < 2):
                continue
            usable.append((axis, weight, spec, value))
        if not usable:
            return _age_score(evaluator, target, sheet)
        spread = 1.0
        if _REDISTRIBUTE:
            ev_sx = str(getattr(evaluator, "sexuality", "") or "").strip()
            ev_g = getattr(evaluator, "gender", None)
            tg_g = getattr(target, "gender", None)
            _orient_ok = not (
                ev_sx.lower().startswith("asexual")
                or (ev_sx == "Heterosexual" and ev_g and tg_g and ev_g == tg_g)
                or (ev_sx == "Homosexual" and ev_g and tg_g and ev_g != tg_g)
            )
            if _orient_ok:
                spread = (sum(w for _, w, _ in sheet["axes"])
                          / sum(w for _, w, _, _ in usable))

        score = 0.0
        for axis, weight, spec, value in usable:
            weight *= spread
            if axis in _ORDINAL:
                scale = _ORDINAL[axis]
                span = len(scale) - 1
                # +weight on the nose, -weight at the far end — this IS the
                # anti-type — then centred so the middle of the scale is worth
                # nothing to anyone (see _ordinal_mean).
                index = scale.index(value)
                ramp = 1.0 - 2.0 * abs(index - spec) / span
                score += weight * (ramp - _ordinal_mean(len(scale), index))
            else:
                loved, loathed = spec
                if value == loved:
                    score += weight
                elif value == loathed:
                    score -= weight

        # The age band, on top of the three drawn axes. NOT part of the
        # redistribution above: it is a preference about the person, not about
        # a feature the body may or may not have, so it never goes missing.
        return int(round(score + _age_score(evaluator, target, sheet)))
    except Exception:
        # Attraction is rolled on the dossier read path; a malformed sheet
        # must cost a bar, never a request.
        return 0
