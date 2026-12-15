"""
Headless bond-gate probe — no lover under 16, none past forgiving, kin is kin.

A fresh world handed the lord a 15-year-old sister as a lover who also
despised him. Three converging holes: the minor attraction mask was computed
then DISCARDED (and only covered adult->minor), lover edges checked attraction
alone (no age, no opinion), and is_closely_related never recognised Sibling
entries so the incest penalty never fired for siblings. Asserts:

  1. MASK      — calculate_attraction pins the stored (masked) score to -100
                 when EITHER soul is under 16, both directions; adults keep
                 their raw score.
  2. LOVER     — lover_half_eligible demands 16+ on both sides, attraction
                 >= 80, opinion >= -20.
  2b. NPC PAIR — two NPCs at the forge: bond_rules.npc_lover_pair_ok, 80 one
                 way and 40 the other (user, 2026-09-30), same age and
                 opinion floors; the lord's own 80 is untouched.
  3. KIN      — build_close_kin_map links siblings to the anchor's parents
                 (or a shared stem when no parents exist), so siblings and
                 sibling-pairs count as closely related.
  4. BOND      — bond_word yields a stance for crush/rival/friend and their
                 poisoned-longing combination, silence otherwise.
  5. THE ROW   — kin DO get an attraction bar in the dossier (the taboo is in
                 the score, not in a hidden row), children never do, and
                 "Repelled by you" is reserved for souls whose opinion is cold
                 as well — absent a grudge, a low score is merely no pull.
  6. THE SUM   — the modifiers accumulate UNCLAMPED and clamp once at the end,
                 so a rolled buff is never eaten by a rail before the taboo is
                 subtracted: a beautiful sibling on a perfect roll reads
                 100 + 30 - 80 = 50, and beauty is worth its full 30 either way.

Pure python, no world, no kuzu, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\bond_gate_probe.py
"""
import os
import random
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.generator import calculate_attraction  # noqa: E402
from db.population_engine import (  # noqa: E402
    LOVER_MIN_AGE, LOVER_MIN_OPINION, bond_word, build_close_kin_map,
    closely_related, lover_half_eligible,
)
from relationship_text import _attraction_word, regard_bars  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def soul(age, gender="Female", sexuality="Heterosexual", physical_traits=()):
    return types.SimpleNamespace(
        age=age, gender=gender, sexuality=sexuality,
        physical_traits=list(physical_traits), visible_traits=[], hidden_traits=[])


# 1. The mask, both directions --------------------------------------------
adult_m, adult_f, girl = soul(30, "Male"), soul(28), soul(15)
for _ in range(20):
    _, masked = calculate_attraction(adult_m, girl)
    check_val = masked == -100
    if not check_val:
        break
check("adult -> minor masks to -100", check_val)
for _ in range(20):
    _, masked = calculate_attraction(girl, adult_m)
    check_val = masked == -100
    if not check_val:
        break
check("minor -> adult masks to -100", check_val)
raw, masked = calculate_attraction(adult_m, adult_f)
check("adults keep the raw score", raw == masked)

# 2. Lover eligibility ------------------------------------------------------
a, b = soul(24), soul(26, "Male")
check("of-age, drawn, warm -> eligible", lover_half_eligible(a, b, 85, 10))
check("opinion at the floor passes", lover_half_eligible(a, b, 85, LOVER_MIN_OPINION))
check("hatred bars the bed", not lover_half_eligible(a, b, 100, -21))
check("tepid attraction bars it", not lover_half_eligible(a, b, 79, 50))
check("a 15-year-old is barred", not lover_half_eligible(soul(15), b, 100, 100))
check("a 15-year-old beloved is barred", not lover_half_eligible(a, soul(15, "Male"), 100, 100))
check(f"the age line sits at {LOVER_MIN_AGE}", LOVER_MIN_AGE == 18 and lover_half_eligible(soul(LOVER_MIN_AGE), b, 80, 0)
      and not lover_half_eligible(soul(LOVER_MIN_AGE - 1), b, 80, 0))

# 2b. Two NPCs at the forge: 80 one way, 40 the other -----------------------
# User, 2026-09-30: "For NPCs, I do like the idea of relaxing the bar one way.
# Let's say 80 one way, 40 the other." The lord's own rule (above) stays 80.
import inspect  # noqa: E402
from db import bond_rules  # noqa: E402
from db import population_engine as _pe  # noqa: E402
pair_ok = bond_rules.npc_lover_pair_ok
x, y = soul(24), soul(26, "Male")
check("NPC pair: the numbers are named once (80 strong, 40 weak)",
      (bond_rules.NPC_LOVER_STRONG, bond_rules.NPC_LOVER_WEAK) == (80, 40)
      and _pe.npc_lover_pair_ok is pair_ok)
check("NPC pair: 80 one way and 40 the other -> lovers", pair_ok(x, y, 80, 40, 0, 0))
check("NPC pair: ...either way round", pair_ok(x, y, 40, 80, 0, 0))
check("NPC pair: 79 and 79 -> not lovers", not pair_ok(x, y, 79, 79, 0, 0))
check("NPC pair: 80 and 39 -> not lovers", not pair_ok(x, y, 80, 39, 0, 0))
check("NPC pair: 100 and 100 still lovers", pair_ok(x, y, 100, 100, 50, 50))
check("NPC pair: opinion past forgiving on either side bars it",
      not pair_ok(x, y, 90, 90, LOVER_MIN_OPINION - 1, 10)
      and not pair_ok(x, y, 90, 90, 10, LOVER_MIN_OPINION - 1)
      and pair_ok(x, y, 90, 40, LOVER_MIN_OPINION, LOVER_MIN_OPINION))
check("NPC pair: a 15-year-old on either side bars it",
      not pair_ok(soul(15), y, 100, 100, 50, 50) and not pair_ok(x, soul(15, "Male"), 100, 100, 50, 50))
check("the LORD's rule is untouched: 40 is no lover of his", not lover_half_eligible(a, b, 40, 50))
check("NPC pair: the forge's NPC lover pass reads the pair rule",
      "npc_lover_pair_ok(char_a, char_b" in inspect.getsource(_pe.insert_into_db))

# 3. Sibling kinship --------------------------------------------------------
def realm_of(entries):
    return types.SimpleNamespace(characters=entries)


def person(name):
    return types.SimpleNamespace(id=name, name=name)


anchor, father, mother = person("anchor"), person("father"), person("mother")
sib1, sib2, stranger = person("sib1"), person("sib2"), person("stranger")
realm = realm_of([
    {"char": anchor, "relation": None, "relative_to": None},
    {"char": father, "relation": "Father", "relative_to": anchor},
    {"char": mother, "relation": "Mother", "relative_to": anchor},
    {"char": sib1, "relation": "Sibling", "relative_to": anchor},
    {"char": sib2, "relation": "Sibling", "relative_to": anchor},
    {"char": stranger, "relation": None, "relative_to": None},
])
kin = build_close_kin_map(realm)
check("sibling <-> anchor is close kin", closely_related(kin, "sib1", "anchor"))
check("sibling <-> sibling is close kin", closely_related(kin, "sib1", "sib2"))
check("parent <-> anchor is close kin", closely_related(kin, "father", "anchor"))
check("stranger stays a stranger", not closely_related(kin, "sib1", "stranger"))

orphan_anchor, orphan_sib = person("o_anchor"), person("o_sib")
orphan_realm = realm_of([
    {"char": orphan_anchor, "relation": None, "relative_to": None},
    {"char": orphan_sib, "relation": "Sibling", "relative_to": orphan_anchor},
])
orphan_kin = build_close_kin_map(orphan_realm)
check("parentless siblings still close kin",
      closely_related(orphan_kin, "o_sib", "o_anchor"))

# 4. Bond words -------------------------------------------------------------
check("crush yields a stance", bond_word(True, False, False) is not None)
check("crush+rival is the poisoned longing",
      "poisoned" in (bond_word(True, True, False) or ""))
check("rival yields a stance", "rivalry" in (bond_word(False, True, False) or ""))
check("friend yields a stance", "friendship" in (bond_word(False, False, True) or ""))
check("nothing burns, nothing said", bond_word(False, False, False) is None)

# 5. The dossier row --------------------------------------------------------
def keys_of(scores, **kw):
    return [r["key"] for r in regard_bars(scores, "known", seed_id="c1", **kw)]


warm_kin = {"opinion": 55, "trust": 30, "fear": 0, "attraction": -95}
check("kin are given the attraction row",
      "attraction" in keys_of(warm_kin, blood_kin=True))
check("children are not", "attraction" not in keys_of(warm_kin, minor=True))

# Revulsion needs a grudge behind it, kin or no kin.
check("a devoted mother feels no such pull, and is NOT repelled",
      _attraction_word(-98, blood_kin=True, opinion=60) == "Feels no such pull toward you")
check("nor is a merely indifferent one",
      _attraction_word(-98, blood_kin=True, opinion=-2) == "Feels no such pull toward you")
check("a brother who hates you IS repelled",
      _attraction_word(-90, blood_kin=True, opinion=-80) == "Repelled by you")
check("a friend who isn't drawn to you is not repelled either",
      _attraction_word(-90, opinion=40) == "Feels no pull toward you")
check("a stranger who loathes you is repelled",
      _attraction_word(-90, opinion=-50) == "Repelled by you")
# ...but warmth is never softened away: the taboo reading is the whole point.
check("a sibling taken with you says so out loud",
      _attraction_word(89, blood_kin=True, opinion=50) == "Taken with you")
check("and a smitten one is not spared either",
      _attraction_word(100, blood_kin=True, opinion=-70) == "Infatuated with you")

# 6. The arithmetic: ONE clamp, and it comes last ---------------------------
# Every modifier lands in a running total that is allowed to swing past +/-100
# mid-flight; only the RETURN clamps. That deferral is the whole design: clamp
# the roll before the taboo is subtracted and a beautiful sibling's beauty is
# silently eaten, which is the same as never rolling it. Deferred, both count.
# Do not "tidy" this by clamping the intermediates.
#
# The forced roll below is the TOP OF THE BASE RANGE, which narrowed from
# +/-100 to +/-70 on 2026-09-06 so a soul's type could outvote the dice (see
# db/taste.py). These souls are MockCharacters with no physique sheet, so
# taste_score returns a flat 0 and the arithmetic under test is untouched --
# which is exactly the property being pinned. If this section fails after a
# roll-width change, move the EXPECTED numbers, never the clamp.
_real_randint = random.randint
random.randint = lambda lo, hi: hi  # a perfect roll (=70), every time
try:
    sister = soul(28, "Female")
    plain_brother = soul(30, "Male")
    fair_brother = soul(30, "Male", physical_traits=["Beautiful/Handsome"])
    plain = calculate_attraction(sister, plain_brother, is_closely_related=True)[0]
    fair = calculate_attraction(sister, fair_brother, is_closely_related=True)[0]
    husband = calculate_attraction(sister, fair_brother, is_spouse=True)[0]
finally:
    random.randint = _real_randint

check("a perfect roll on a plain sibling: 70 - 80 = -10", plain == -10)
check("beauty is NOT clamped away before the taboo: 70 + 30 - 80 = 20", fair == 20)
check("...so it is worth exactly its 30 points, taboo or no", fair - plain == 30)
check("and the total still clamps at the end: 70 + 40 + 30 -> 100", husband == 100)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
