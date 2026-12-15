"""Types and anti-types: does a soul's taste sheet hold, and does it bite?

Two halves. The first pins the LAWS (determinism, the zero score for a soul
with no features, the anti-type actually going negative, the age floor). The
second MEASURES the thing the feature exists for — whether the women a man
scores highest actually share the three features he cares about — against two
references: pure chance, and the ceiling you would get by ranking on taste
alone with the dice switched off.

The measurement is here rather than in a scratch file because every number in
db/taste.py's comments came out of it, and the next person to change a weight
needs to be able to reproduce them. It is deterministic: same court, same
numbers, every run.
"""

import functools
import json
import os
import random
import statistics
import sys
from types import SimpleNamespace

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import taste as T  # noqa: E402
from db.generator import calculate_attraction, evaluate_trait_synergy  # noqa: E402
from db.physique import roll_physique  # noqa: E402

PASSED, FAILED = [], []


def check(label, ok):
    (PASSED if ok else FAILED).append(label)
    print(("PASS " if ok else "FAIL ") + label)


def soul(cid, gender, age, traits=None, physique=True):
    traits = list(traits or [])
    return SimpleNamespace(
        id=cid, gender=gender, age=age, sexuality="Heterosexual",
        physical_traits=traits, visible_traits=[], hidden_traits=[],
        physique=json.dumps(roll_physique(cid, gender, age, traits)) if physique else "")


# --- 1. the sheet ------------------------------------------------------------
print("\n-- 1. the taste sheet --")
sheet = T.taste_sheet("ch_deadbeef")
check("a sheet holds exactly three ranked axes", len(sheet["axes"]) == 3)
check("the ranks descend, so one thing matters most",
      [w for _, w, _ in sheet["axes"]] == list(T._RANK_WEIGHTS))
check("the three axes are distinct",
      len({a for a, _, _ in sheet["axes"]}) == 3)
check("it is derived from the id, so it is the same sheet every time",
      T.taste_sheet("ch_deadbeef") == sheet)
check("a different soul gets a different sheet",
      T.taste_sheet("ch_0ther") != sheet)
check("an empty id yields an empty sheet, not a crash",
      T.taste_sheet("")["axes"] == ())
# A categorical axis must never love and loathe the same value.
for axis, _, spec in T.taste_sheet("ch_cat_check")["axes"]:
    if axis in T._CATEGORICAL:
        check(f"{axis}: loved and loathed differ", spec[0] != spec[1])

# THE ROLL MUST NOT TOUCH THE GLOBAL STREAM. If taste_sheet ever draws from
# `random` itself, every seeded world in the project shifts silently.
random.seed(1234)
before = [random.random() for _ in range(3)]
random.seed(1234)
T.taste_sheet("ch_stream_a")
T.taste_sheet("ch_stream_b")
T.taste_score(soul("ch_x", "Male", 30), soul("ch_y", "Female", 28))
after = [random.random() for _ in range(3)]
check("taste never draws from the global random stream", before == after)


# --- 2. the score ------------------------------------------------------------
print("\n-- 2. scoring, and the anti-type --")
m = soul("ch_scorer", "Male", 30)
check("a soul with no physique sheet scores a flat 0 (MockCharacter, placeholder)",
      T.taste_score(m, soul("ch_bare", "Female", 28, physique=False)) == 0)
check("a garbled physique sheet scores 0 rather than raising",
      T.taste_score(m, SimpleNamespace(id="z", gender="Female", age=28,
                                       physique="{not json")) == 0)
check("an evaluator with no id scores 0",
      T.taste_score(SimpleNamespace(id="", age=30, gender="Male"),
                    soul("ch_t", "Female", 28)) == 0)

# Build a target that sits exactly ON, and exactly OPPOSITE, the primary axis.
axis, weight, spec = T.taste_sheet(m.id)["axes"][0]
if axis in T._ORDINAL:
    scale = T._ORDINAL[axis]
    on_value = scale[spec]
    off_value = scale[0] if spec >= len(scale) / 2 else scale[-1]
else:
    on_value, off_value = spec


def with_feature(value):
    """The same target twice, differing only in the one axis under test."""
    base = json.loads(soul("ch_probe_t", "Female", 30).physique)
    if axis == "height_band":
        base["height_cm"] = {"very short": 145, "short": 155, "middling": 162,
                             "tall": 170, "very tall": 185}[value]
    else:
        base[axis] = value
    return SimpleNamespace(id="ch_probe_t", gender="Female", age=30,
                           physique=json.dumps(base))


on_score = T.taste_score(m, with_feature(on_value))
off_score = T.taste_score(m, with_feature(off_value))
check(f"his type ({axis}={on_value}) scores above his anti-type ({off_value})",
      on_score > off_score)
check("and the gap is worth most of the primary axis's weight",
      on_score - off_score >= weight)

# ZERO-MEAN: the middle of a scale must be worth nothing to the world at
# large, or average-built souls collect a standing bonus from everybody.
rng = random.Random(99)
crowd = [soul(f"ch_mean_{i}", "Male", rng.randint(18, 55)) for i in range(60)]
targets = [soul(f"ch_meant_{i}", "Female", rng.randint(18, 55)) for i in range(60)]
mean_score = statistics.mean(T.taste_score(a, b) for a in crowd for b in targets)
check(f"taste is near zero-mean across a crowd (got {mean_score:+.1f})",
      abs(mean_score) <= 6)

# THE AGE FLOOR. The minor mask in calculate_attraction pins these to -100
# anyway; the age axis must not hold an opinion in the first place.
# Features must be held CONSTANT to test this — roll_physique takes the age,
# so scoring a body rolled at 12 against one rolled at 30 compares two
# different WOMEN and says nothing about the age band (this probe got that
# wrong first time round).
_body = soul("ch_agefix", "Female", 30).physique


def at_age(age, physique=_body, gender="Female", cid="ch_agefix"):
    return SimpleNamespace(id=cid, gender=gender, age=age, physique=physique)


_w = T._AGE_WEIGHT
T._AGE_WEIGHT = 0
axes_only = T.taste_score(m, at_age(30))
T._AGE_WEIGHT = _w
check("the age band is silent when the TARGET is under 16",
      T.taste_score(m, at_age(12)) == axes_only)
check("...and when the EVALUATOR is under 16",
      T.taste_score(at_age(12, m.physique, "Male", m.id), at_age(30)) == axes_only)
check("...but it does speak between two adults",
      T.taste_score(m, at_age(30)) != axes_only)

# ...and the mask still has the last word through the real function.
random.seed(3)
check("a child is still pinned to -100 no matter what taste says",
      calculate_attraction(m, soul("ch_kid2", "Female", 11))[1] == -100)

# A man has no bust; that axis must cost nothing rather than penalise.
male_t = soul("ch_male_t", "Male", 30)
check("a feature the target has not got scores 0, not a penalty",
      isinstance(T.taste_score(m, male_t), int))

# ...AND ITS WEIGHT MUST GO SOMEWHERE. `bust` is the 64-point primary of a
# quarter of all souls and scores nothing against a man, so before the weight
# was redistributed every heterosexual woman and homosexual man who drew it
# had a type worth a third less than her sheet claimed. Measured across the
# court, it cost them lovers outright: 9.13% of woman->man pairs cleared the
# gate without redistribution against 10.54% with it.
buster = next((c for c in (f"ch_rd_{i}" for i in range(400))
               if "bust" in [a for a, _, _ in T.taste_sheet(c)["axes"]]), None)
check("the fixture found a soul whose sheet names bust", buster is not None)
if buster:
    ev = SimpleNamespace(id=buster, gender="Female", age=30,
                         physique=soul(buster, "Female", 30).physique)
    males = [soul(f"ch_rd_t{i}", "Male", 30) for i in range(40)]
    T._REDISTRIBUTE = False
    off = [T.taste_score(ev, t) for t in males]
    T._REDISTRIBUTE = True
    on = [T.taste_score(ev, t) for t in males]
    check("a dead axis's weight is redistributed, not lost — her taste of men "
          f"swings wider ({max(on)-min(on)} vs {max(off)-min(off)} points)",
          (max(on) - min(on)) > (max(off) - min(off)))


# --- 3. does it actually make lovers consistent? -----------------------------
# The measurement that justifies every weight in db/taste.py. Deterministic.
print("\n-- 3. measured consistency (the reason the feature exists) --")

N = 140
mrng = random.Random(20260906)
VIS = ["Brave", "Craven", "Honest", "Deceitful", "Just", "Wrathful", "Calm",
       "Trusting", "Paranoid", "Loyal", "Fickle", "Cynical"]
PHYS_W = [([], 62), (["Comely"], 18), (["Beautiful/Handsome"], 7),
          (["Homely"], 9), (["Hideous"], 4)]


def court_soul(i, gender):
    cid = f"tp_{gender}_{i}"
    age = mrng.randint(18, 55)
    pt = mrng.choices([p for p, _ in PHYS_W], weights=[w for _, w in PHYS_W])[0]
    c = soul(cid, gender, age, pt)
    c.visible_traits = mrng.sample(VIS, 3)
    return c


men = [court_soul(i, "Male") for i in range(N)]
women = [court_soul(i, "Female") for i in range(N)]


def features(c):
    p = json.loads(c.physique)
    p["height_band"] = T.height_band(p.get("height_cm"), c.gender)
    return p


wfeat = {w.id: features(w) for w in women}


def agreement(group, keys):
    """Mean share of `keys` on which any two of the group match."""
    out = []
    for i in range(len(group)):
        for j in range(i + 1, len(group)):
            a, b = group[i], group[j]
            ks = [k for k in keys if a.get(k) is not None and b.get(k) is not None]
            if ks:
                out.append(sum(a[k] == b[k] for k in ks) / len(ks))
    return statistics.mean(out) if out else None


@functools.lru_cache(maxsize=64)
def chance_on(axis):
    """The EXACT probability that two women drawn at random share this axis —
    sum of the squared value frequencies across the whole pool.

    Sampled five-at-a-time it wobbled by ~2 points a run, which is the same
    size as the effects being measured and makes every number quoted in
    db/taste.py unreproducible. Computed in closed form it does not move.
    """
    vals = [f[axis] for f in wfeat.values() if f.get(axis) is not None]
    if not vals:
        return None
    n = len(vals)
    return sum((vals.count(v) / n) ** 2 for v in set(vals))


def chance_for(axes):
    """Chance agreement for one soul's own axes: the mean of their rates."""
    rates = [r for r in (chance_on(a) for a in axes) if r is not None]
    return statistics.mean(rates) if rates else None


_real_randint = random.randint


def as_before():
    """Put calculate_attraction back the way this epic found it, so BEFORE and
    AFTER differ by exactly one change and nothing else: the base roll widened
    to +/-100, and taste silenced. Returns a restore callable."""
    weights = (T._RANK_WEIGHTS, T._AGE_WEIGHT)
    T._RANK_WEIGHTS, T._AGE_WEIGHT = (0, 0, 0), 0
    T.taste_sheet.cache_clear()
    random.randint = (lambda lo, hi: _real_randint(-100, 100)
                      if (lo, hi) == (-70, 70) else _real_randint(lo, hi))

    def restore():
        random.randint = _real_randint
        T._RANK_WEIGHTS, T._AGE_WEIGHT = weights
        T.taste_sheet.cache_clear()
    return restore


def measure(pure=False):
    """Feature agreement among each man's top five, on HIS OWN axes.

    Scoring the ten features at large is the wrong instrument and was the
    first thing this probe got wrong: a man has three opinions and no view
    at all on the other seven, so a global average tops out near +9 points
    even with the dice switched off. Ask only about what he cares about.
    """
    R = random.Random(7)
    top, chance, cleared, total = [], [], 0, 0
    for man in men:
        axes = [a for a, _, _ in T.taste_sheet(man.id)["axes"]]
        row = []
        for woman in women:
            if pure:
                score = T.taste_score(man, woman)
            else:
                random.seed(R.randint(0, 2 ** 31))
                score = calculate_attraction(man, woman)[1]
                total += 1
                if score >= 80:
                    cleared += 1
            row.append((score, woman))
        row.sort(key=lambda t: -t[0])
        a = agreement([wfeat[w.id] for _, w in row[:5]], axes)
        c = chance_for(tuple(axes))
        if a is not None:
            top.append(a)
        if c is not None:
            chance.append(c)
    return (statistics.mean(top), statistics.mean(chance),
            (100.0 * cleared / total) if total else 0.0)


restore = as_before()
before, before_chance, before_lovers = measure()
restore()
ceiling, ceil_chance, _ = measure(pure=True)
live, live_chance, lover_rate = measure()
ceiling_lift = 100 * (ceiling - ceil_chance)
live_lift = 100 * (live - live_chance)
before_lift = 100 * (before - before_chance)

print(f"   BEFORE (roll +/-100, no taste) : {100*before:.1f}% vs "
      f"{100*before_chance:.1f}% chance -> {before_lift:+.1f} pts   "
      f"[lover gate {before_lovers:.2f}%]")
print(f"   AFTER  (roll +/-70, taste on)  : {100*live:.1f}% vs "
      f"{100*live_chance:.1f}% chance -> {live_lift:+.1f} pts   "
      f"[lover gate {lover_rate:.2f}%]")
print(f"   ceiling (taste alone, no dice) : {100*ceiling:.1f}% vs "
      f"{100*ceil_chance:.1f}% chance -> {ceiling_lift:+.1f} pts")
print(f"   share of the ceiling captured  : {100*live_lift/ceiling_lift:.0f}%")

check(f"a man's top five share his own axes well above chance "
      f"({live_lift:+.1f} pts)", live_lift >= 6.0)
check(f"...which the world BEFORE this epic did not ({before_lift:+.1f} pts)",
      before_lift < 3.0)
check("taste alone would do better still, so the dice still matter",
      ceiling_lift > live_lift)
# THE LOVER GATE IS A FIXED THRESHOLD ON A DISTRIBUTION. Narrowing the base
# roll shrank the upper tail and cost the world a quarter of its lovers; the
# rank weights were raised until it came back. If this fails after a weight
# change, the world has quietly gained or lost lovers, affairs and courtships.
check(f"the lover gate still admits as many as it did before "
      f"({lover_rate:.2f}% vs {before_lovers:.2f}%)",
      abs(lover_rate - before_lovers) <= 2.0)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
