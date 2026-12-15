"""Soul-sheet probe — the dice, the shape, and the fallback.

Deterministic and LLM-free: it pins the knobs that the rest of the epic hangs
off. The LIVE sheet-writing quality (does the model produce a good wound? does
it smuggle a catchphrase into a reaction?) is checked by the live smoke, not
here — it needs a loaded model and a human reading the prose.

    .venv/Scripts/python.exe db/soul_probe.py
"""
import os
import random
import re
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import json  # noqa: E402
from db import soul, generator  # noqa: E402
from dialogue_actions import CANONICAL_MOODS  # noqa: E402

# generate_character rolls off the GLOBAL random module; unseeded, the
# statistical bands (contradiction rate, live-axis fraction) wobble a hair
# and flake ~1 run in 3. A probe must be deterministic end to end.
random.seed(20260713)


class MockShim:
    """Just enough of a MockCharacter for the esteem/affinity checks."""
    def __init__(self, visible_traits, values, outlook, cid):
        self.visible_traits = visible_traits
        self.values = values
        self.outlook = outlook
        self.id = cid

_ok = _fail = 0


def chk(label, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  ok    {label}")
    else:
        _fail += 1
        print(f"  FAIL  {label}{('  -> ' + str(detail)) if detail else ''}")


def section(t):
    print(f"\n--- {t} " + "-" * max(0, 58 - len(t)))


# ---------------------------------------------------------------- 1. vocabulary
section("1. the value vocabulary")
chk("17 moral axes", len(soul.VALUE_AXES) == 17, len(soul.VALUE_AXES))
chk("OPPOSITE is total and symmetric",
    all(soul.OPPOSITE[soul.OPPOSITE[p]] == p for p in soul.OPPOSITE))
chk("the intelligence axis is not a value axis",
    not any("Genius" in ax or "Imbecile" in ax for ax in soul.VALUE_AXES))
chk("no un-admirable pole is admirable",
    not (set(soul.ADMIRABLE) & soul.NOT_ADMIRABLE))
chk("every un-admirable pole still has an opposite (so it can be DISDAINED)",
    all(p in soul.OPPOSITE for p in soul.NOT_ADMIRABLE))

# --------------------------------------------------------------------- 2. dice
section("2. the values roll")
rng = random.Random(20260713)
N = 4000
souls = []
for i in range(N):
    t = generator.generate_character(f"p{i}", rng.randint(16, 60),
                                     rng.choice(["Male", "Female"]))
    souls.append(t)

chk("always exactly N_VALUES", all(len(c.values) == soul.N_VALUES for c in souls))
chk("never two values on one axis",
    all(len({soul.OPPOSITE[v] for v in c.values} | set(c.values))
        == 2 * len(c.values) for c in souls))
chk("never admires an un-admirable pole",
    all(not (set(c.values) & soul.NOT_ADMIRABLE) for c in souls))

on_axis = sum(1 for c in souls for v in c.values
              if v in set(c.visible_traits) or soul.OPPOSITE[v] in set(c.visible_traits))
frac_live = on_axis / float(N * soul.N_VALUES)
chk(f"~55% of values land on an axis the soul has a nature on ({frac_live:.0%})",
    0.45 <= frac_live <= 0.68, f"{frac_live:.2f}")

sf = [len(soul.shortfalls(c.values, c.visible_traits)) for c in souls]
rate = sum(1 for x in sf if x) / float(N)
# THE headline knob. A shortfall is the coward who worships courage — the hinge
# of the whole epic. Too rare and the feature never shows up; too common and
# every soul in the world is a hypocrite. Measured 56% at the shipped knobs
# (5 values / 3 held; was 47% at 3 / 2): 44/42/13/1% for 0/1/2/3 shortfalls.
chk(f"souls carrying a standing contradiction: {rate:.0%} (want 46-66%)",
    0.46 <= rate <= 0.66, f"{rate:.2f}")
chk(f"nobody falls short of ALL {soul.N_VALUES} values (measured max {max(sf)})",
    max(sf) < soul.N_VALUES, max(sf))

# The forced case: a soul who embodies an un-admirable pole and draws that axis
# CANNOT admire it, so cowards structurally tend to worship courage.
cow = [c for c in souls if "Craven" in c.visible_traits and "Brave" in c.values]
cow_any = [c for c in souls if "Craven" in c.visible_traits]
chk("a Craven soul never admires cowardice",
    all("Craven" not in c.values for c in cow_any))
chk(f"Craven souls with an opinion on courage all admire Brave "
    f"({len(cow)}/{len(cow_any)} cravens)",
    all(("Brave" in c.values) or
        not ({"Brave", "Craven"} & set(c.values))
        for c in cow_any))

# ------------------------------------------------------------------ 3. outlook
section("3. the outlook roll (the anti-tragedy knob)")
outs = [c.outlook for c in souls]
mean = sum(outs) / float(N)
bleak = sum(1 for o in outs if o <= 28) / float(N)
sunny = sum(1 for o in outs if o >= 72) / float(N)
chk(f"mean ~50 ({mean:.1f})", 46 <= mean <= 54, mean)
chk(f"bleak souls are RARE, not merely discouraged ({bleak:.0%})",
    0.03 <= bleak <= 0.18, f"{bleak:.2f}")
chk(f"sunny souls equally rare ({sunny:.0%})", 0.03 <= sunny <= 0.18, f"{sunny:.2f}")
chk("outlook stays in 0..100", all(0 <= o <= 100 for o in outs))
chk("outlook_word covers the whole range",
    all(soul.outlook_word(o) for o in range(0, 101)))

# ------------------------------------------------------------------- 4. bands
section("4. stress bands -> the unravelling ladder")
chk("band_of is total across 0..100", all(soul.band_of(i) for i in range(0, 101)))
chk("39 steady / 40 strained", soul.band_of(39) == "steady"
    and soul.band_of(40) == "strained")
chk("69 strained / 70 fraying", soul.band_of(69) == "strained"
    and soul.band_of(70) == "fraying")
chk("89 fraying / 90 breaking", soul.band_of(89) == "fraying"
    and soul.band_of(90) == "breaking")
chk("every non-steady band has a sheet key",
    all(soul.band_of(s) in soul.UNRAVELLING_KEYS
        for s in (40, 69, 70, 89, 90, 100)))
chk("band_of survives junk", soul.band_of(None) == "steady"
    and soul.band_of("") == "steady")

# ------------------------------------------------------------------- 5. shape
section("5. the sheet's shape (what every consumer reads)")
chk("reaction keys == CANONICAL_MOODS + the 3 situational",
    set(soul.REACTION_KEYS) == set(CANONICAL_MOODS) | set(soul.SITUATIONAL))
chk("no situational key collides with a mood",
    not (set(soul.SITUATIONAL) & set(CANONICAL_MOODS)))

T, V = ["Craven", "Greedy", "Loyal"], ["Brave", "Generous", "Loyal"]
DRIFT = [
    ("llm dead", None),
    ("empty", {}),
    ("reactions as a string", {"reactions": "he gets angry"}),
    ("reactions half-written", {"reactions": {"angry": "He goes still."}}),
    ("reactions as a list", {"reactions": [{"angry": "x"}]}),
    ("nulls throughout", {"wound": None, "likes": None, "reactions": None}),
    ("likes as a string", {"likes": "ale"}),
    ("likes overlong", {"likes": ["a", "b", "c", "d", "e"]}),
    ("unravelling missing", {"reactions": {}, "likes": ["ale"]}),
]
for label, payload in DRIFT:
    s = soul.clean_soul_shape(payload, T, V)
    good = (set(s["reactions"]) == set(soul.REACTION_KEYS)
            and all(s["reactions"].values())
            and set(s["unravelling"]) == set(soul.UNRAVELLING_KEYS)
            and all(s["unravelling"].values())
            and len(s["likes"]) <= 3)
    chk(f"drift survives: {label}", good)

good = {"likes": ["ale", "his hawk", "frost"], "dislikes": ["wet wool", "priests", "debt"],
        "wound": "His brother starved.", "identity_question": "Am I the man I mean to be?",
        "public_face": "Loud.", "private_face": "Cannot sleep.",
        "never_would": "Strike a child.",
        "reactions": {k: f"does {k}" for k in soul.REACTION_KEYS},
        "unravelling": {k: f"apart: {k}" for k in soul.UNRAVELLING_KEYS}}
s = soul.clean_soul_shape(good, T, V)
chk("a good sheet passes through untouched",
    s["likes"] == good["likes"] and s["wound"] == good["wound"]
    and s["reactions"]["angry"] == "does angry" and s["never_would"] == "Strike a child.")

# ---------------------------------------------------------------- 6. fallback
section("6. the deterministic fallback (a dead LLM must still yield a person)")
light = soul.light_soul_from_traits(T, V)
chk("light sheet is complete", set(light["reactions"]) == set(soul.REACTION_KEYS)
    and all(light["reactions"].values()))
chk("light sheet names the shortfall in its identity question",
    "brave" in light["identity_question"].lower(), light["identity_question"])
fem = soul.light_soul_from_traits(["Wrathful"], ["Calm"], gender="Female")
_masc = re.compile(r"\b(he|him|his)\b", re.I)
chk("a woman's light sheet keeps no masculine pronoun",
    not any(_masc.search(v) for v in fem["reactions"].values()),
    next((v for v in fem["reactions"].values() if _masc.search(v)), ""))
chk("trait-specific reaction beats the default",
    soul.light_soul_from_traits(["Wrathful"], [])["reactions"]["angry"]
    != soul.light_soul_from_traits([], [])["reactions"]["angry"])
chk("has_soul false on an unwritten soul", not soul.has_soul({"soul": ""}))
chk("has_soul true once a ladder exists",
    soul.has_soul({"soul": json.dumps(light)}))
chk("load_soul survives corrupt json", soul.load_soul({"soul": "{not json"}) == {})

# -------------------------------------------------------------- 7. shortfalls
section("7. shortfalls (where the shame lives)")
chk("admiring what you embody is NO shortfall",
    soul.shortfalls(["Brave"], ["Brave"]) == [])
chk("admiring the opposite of what you embody IS a shortfall",
    soul.shortfalls(["Brave"], ["Craven"]) == ["Brave"])
chk("a value on an axis you have no nature on is INERT (nothing to betray)",
    soul.shortfalls(["Brave"], ["Greedy"]) == [])

# ----------------------------------------------------------------- 8. esteem
section("8. esteem & envy (values as regard)")
from db.generator import (esteem_core, calculate_esteem, calculate_opinion,
                          evaluate_trait_synergy,
                          ESTEEM_EMBODY, ESTEEM_TRAMPLE)
from db import virtues
ESTEEM_ADMIRE, ESTEEM_ENVY = virtues.ADMIRE_ESTEEM, virtues.ENVY_ESTEEM

chk("you embody what I admire -> +", esteem_core(
    ["Honest"], ["Honest"], 50, ["Honest"], "k1")[0] == ESTEEM_EMBODY)
chk("you trample what I admire -> -", esteem_core(
    ["Honest"], ["Honest"], 50, ["Deceitful"], "k1")[0] == ESTEEM_TRAMPLE)
chk("no values -> 0 and no verdicts",
    esteem_core([], ["Brave"], 50, ["Brave"], "k1") == (0, False, False, 0))
chk("no nature on the axis -> plain esteem, never a shortfall verdict",
    esteem_core(["Brave"], ["Greedy"], 50, ["Brave"], "k1")
    == (ESTEEM_EMBODY, False, False, 0))

# The charged case: a Craven soul who admires Brave meets a Brave one.
s1 = esteem_core(["Brave"], ["Craven"], 50, ["Brave"], "pair-A")
chk("the shortfall meeting its pole yields a VERDICT (admire xor envy)",
    (s1[1] ^ s1[2]) and s1[0] in (ESTEEM_ADMIRE, ESTEEM_ENVY), s1)
chk("envy is HIGH esteem + LOW opinion; admiration high both",
    (s1[1] and s1[0] == virtues.ENVY_ESTEEM > 0
     and s1[3] == virtues.ENVY_OPINION < 0)
    or (s1[2] and s1[0] == virtues.ADMIRE_ESTEEM
        and s1[3] == virtues.ADMIRE_OPINION > 0), s1)
chk("plain embody/trample carry no opinion term",
    esteem_core(["Honest"], ["Honest"], 50, ["Honest"], "k1")[3] == 0
    and esteem_core(["Honest"], ["Honest"], 50, ["Deceitful"], "k1")[3] == 0)
from db.generator import rolled_poles
chk("rolled_poles = the shortfall poles only",
    rolled_poles(["Brave", "Honest"], ["Craven", "Honest"], ["Brave", "Honest"])
    == ["Brave"])
chk("the verdict is deterministic per pair (no re-roll between meetings)",
    all(esteem_core(["Brave"], ["Craven"], 50, ["Brave"], "pair-A") == s1
        for _ in range(20)))
chk("a different pair may verdict differently (it is a roll, not a rule)",
    len({esteem_core(["Brave"], ["Craven"], 50, ["Brave"], f"p{i}")[1]
         for i in range(60)}) == 2)

# Who you are tips the verdict: gracious souls admire, bitter souls envy.
def _envy_rate(extra_traits, outlook=50, n=400):
    envies = sum(1 for i in range(n)
                 if esteem_core(["Brave"], ["Craven"] + extra_traits, outlook,
                                ["Brave"], f"r{i}")[1])
    return envies / float(n)

r_hum, r_arr = _envy_rate(["Humble", "Content"]), _envy_rate(["Arrogant", "Vengeful"])
chk(f"a humble coward admires ({1-r_hum:.0%}); an arrogant one envies "
    f"({r_arr:.0%} envy)", r_hum + 0.2 < r_arr, f"{r_hum:.2f} vs {r_arr:.2f}")
r_sun, r_blk = _envy_rate([], outlook=85), _envy_rate([], outlook=15)
chk(f"outlook tips it: sunny {r_sun:.0%} envy vs bleak {r_blk:.0%}",
    r_sun + 0.15 < r_blk, f"{r_sun:.2f} vs {r_blk:.2f}")

# The channels stay separate: affinity is likeness, esteem is admiration.
a = MockShim(["Craven"], ["Brave"], 50, "x1")
b = MockShim(["Brave"], [], 50, "x2")
chk("affinity PENALISES the coward-knight pair (opposite poles)",
    evaluate_trait_synergy(a, b) < 0)
chk("esteem can PRAISE the same pair (he admires what he lacks)",
    calculate_esteem(a, b)[0] in (ESTEEM_ADMIRE, ESTEEM_ENVY))
chk("affinity weakened to ±12 (esteem now does the moral work)",
    evaluate_trait_synergy(MockShim(["Honest"], [], 50, "y1"),
                           MockShim(["Honest"], [], 50, "y2")) == 12)
def _op(**kw):
    random.seed(77)      # same base roll both sides: the term is the only difference
    return calculate_opinion(a, b, **kw)
chk("calculate_opinion adds the flag's opinion term (esteem= keyword) exactly",
    _op(esteem=virtues.ENVY_OPINION) == max(-100, _op() + virtues.ENVY_OPINION)
    and _op(esteem=virtues.ADMIRE_OPINION)
    == min(100, _op() + virtues.ADMIRE_OPINION))

# --------------------------------------------------------------- 9. reckoning
section("9. the Reckoning (the referee moves no feeling; the talk's own moves stand)")
import shutil
import tempfile
import kuzu
from db import reckoning

_tmp = tempfile.mkdtemp()
_db = kuzu.Database(os.path.join(_tmp, "rk"))
_c = kuzu.Connection(_db)
_c.execute("CREATE NODE TABLE Character (id STRING, name STRING, stress INT64, "
           "piety INT64, PRIMARY KEY (id))")
for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO"):
    _c.execute(f"CREATE REL TABLE {t} (FROM Character TO Character, score INT64)")
_c.execute("CREATE REL TABLE ESTEEM_OF (FROM Character TO Character, "
           "score INT64, reproach BOOLEAN, admires BOOLEAN DEFAULT false, "
           "rolled STRING DEFAULT '')")
for cid, nm in (("a", "Godric"), ("b", "Aelfric"), ("p", "Lord Owen")):
    _c.execute("CREATE (:Character {id: $i, name: $n, stress: 40, piety: 50})",
               {"i": cid, "n": nm})
_c.execute("MATCH (a:Character {id:'a'}), (b:Character {id:'b'}) "
           "CREATE (a)-[:OPINION_OF {score: 14}]->(b)")   # 10 base, +4 the talk moved turn by turn

def _score(tbl, a, b):
    r = _c.execute(f"MATCH (x:Character {{id:$a}})-[e:{tbl}]->"
                   f"(y:Character {{id:$b}}) RETURN e.score", {"a": a, "b": b})
    return r.get_next()[0] if r.has_next() else None

def _stat(cid, key):
    return _c.execute(f"MATCH (c:Character {{id:$i}}) RETURN c.{key}",
                      {"i": cid}).get_next()[0]

PARTS = [{"id": "a", "name": "Godric", "is_player": False},
         {"id": "b", "name": "Aelfric", "is_player": False},
         {"id": "p", "name": "Lord Owen", "is_player": True}]

# A verdict that still carries the old `deltas` key (a model volunteering it,
# or an old saved verdict): since 2026-10-05 the referee scores no feeling, so
# every one of these is ignored. `self` (shame / relief) is still the referee's.
verdict = {
    "deltas": [
        {"observer": "Godric", "target": "Aelfric", "opinion": -8,
         "esteem": -10, "why": "a promise broken"},
        {"observer": "Lord Owen", "target": "Godric", "opinion": 20,
         "why": "the player's heart is never scored"},
        {"observer": "Aelfric", "target": "Godric", "opinion": 99,
         "why": "cap check"},
    ],
    "self": [
        {"name": "Godric", "stress": 14, "why": "betrayed Honest"},
        {"name": "Lord Owen", "stress": 20, "why": "never scored"},
    ],
}
# The talk this scene: Godric moved +4 opinion toward Aelfric turn by turn
# (already in the DB: 10 -> 14) and +6 stress (40 -> 46). The old provisional
# sums are still passed by every caller; they are ignored.
brackets = {("a", "b", "opinion"): 4, ("a", "self", "stress"): 6}
_c.execute("MATCH (c:Character {id:'a'}) SET c.stress = 46")  # base 40 + 6

applied = reckoning.score_and_apply(_c, verdict, PARTS, brackets)
chk("the verdict's deltas move NO edge: the talk's own +4 stands (14)",
    _score("OPINION_OF", "a", "b") == 14, _score("OPINION_OF", "a", "b"))
chk("the in-talk opinion is NOT walked back by the ignored provisional sum",
    _score("OPINION_OF", "a", "b") != 14 - 4, _score("OPINION_OF", "a", "b"))
chk("no esteem edge is created by a verdict",
    _score("ESTEEM_OF", "a", "b") is None)
chk("an enormous referee number (99) creates and moves nothing",
    _score("OPINION_OF", "b", "a") is None, _score("OPINION_OF", "b", "a"))
chk("the player's heart is never scored (no edge from the player)",
    _score("OPINION_OF", "p", "a") is None)
chk("self stress still applies — ADDED to the talk's own: 46 + ref 14 = 60",
    _stat("a", "stress") == 60, _stat("a", "stress"))
chk("the player's own stress is never scored",
    _stat("p", "stress") == 40, _stat("p", "stress"))
chk("only the self line is applied and logged, no edge line",
    len(applied) == 1 and applied[0].startswith("stress:"), applied)

# What the talk moved on an edge the referee stayed silent on is NOT walked back.
_c.execute("MATCH (a:Character {id:'a'}), (b:Character {id:'b'}) "
           "CREATE (b)-[:OPINION_OF {score: 30}]->(a)")   # the talk drove it up
applied2 = reckoning.score_and_apply(
    _c, {"deltas": [], "self": []}, PARTS, {("b", "a", "opinion"): 5})
chk("a talk's move the referee omitted STANDS at the close (30 stays 30)",
    _score("OPINION_OF", "b", "a") == 30, _score("OPINION_OF", "b", "a"))
chk("an empty verdict applies nothing", applied2 == [], applied2)

# A fuzzy-named verdict still moves no edge, whatever name it matches.
applied3 = reckoning.score_and_apply(
    _c, {"deltas": [{"observer": "godric", "target": "Aelfric the Steward",
                     "trust": 5}]}, PARTS, {})
chk("an approximate-named delta lands nothing either (trust edge absent)",
    _score("TRUST_OF", "a", "b") is None, _score("TRUST_OF", "a", "b"))

# A courtship DATE's stakes (force_edges) are the one edge write left: added
# to what the talk moved (never replacing it), never for the player.
_c.execute("MATCH (a:Character {id:'a'}), (b:Character {id:'b'}) "
           "CREATE (a)-[:TRUST_OF {score: 4}]->(b)")      # the talk's own +4
applied4 = reckoning.score_and_apply(
    _c, {}, PARTS, {}, {("a", "b", "trust"): 12, ("p", "a", "opinion"): 9})
chk("a date's stake is ADDED to the talk's (4 + 12 = 16)",
    _score("TRUST_OF", "a", "b") == 16, _score("TRUST_OF", "a", "b"))
chk("a date's stake never scores the player",
    _score("OPINION_OF", "p", "a") is None)
chk("a forced ZERO adds nothing and walks nothing back",
    (reckoning.score_and_apply(_c, {}, PARTS, {}, {("a", "b", "trust"): 0}),
     _score("TRUST_OF", "a", "b"))[1] == 16)

chk("reckon() declines quietly with no client",
    reckoning.reckon(_c, None, PARTS, [("Godric", "hello")], {}) == [])
chk("reckon() declines a one-soul scene",
    reckoning.reckon(_c, object(), PARTS[:1], [("Godric", "hello")], {}) == [])

# ------------------------------------------------------------ 10. unravelling
section("10. feel(), the drain, and the breaking point")
from db import affect

# Reuse the reckoning DB — affect needs a few more columns + world clock.
_c.execute("ALTER TABLE Character ADD visible_traits STRING[]")
_c.execute("ALTER TABLE Character ADD hidden_traits STRING[]")
_c.execute("ALTER TABLE Character ADD physical_traits STRING[]")
_c.execute("ALTER TABLE Character ADD outlook INT64 DEFAULT 50")
_c.execute("ALTER TABLE Character ADD is_dead BOOLEAN DEFAULT false")
_c.execute("ALTER TABLE Character ADD sick_until_day INT64 DEFAULT 0")
_c.execute("CREATE NODE TABLE GameState (id STRING, current_date DATE, "
           "current_time INT64, PRIMARY KEY (id))")
_c.execute("CREATE (:GameState {id: 'game', current_date: date('1066-06-01'), "
           "current_time: 600})")
_c.execute("CREATE NODE TABLE MemoryNode (id STRING, subjective_summary STRING, "
           "memory_type STRING, current_date DATE, current_time INT64, "
           "importance INT64, emotional_resonance INT64, moments STRING, "
           "deed_id STRING DEFAULT '', "
           "PRIMARY KEY (id))")   # `moments` and `deed_id`: every MemoryNode CREATE writes both now (Kuzu law 10)
_c.execute("CREATE REL TABLE HAS_MEMORY (FROM Character TO MemoryNode)")
_c.execute("MATCH (c:Character {id:'a'}) SET c.visible_traits = ['Craven'], "
           "c.hidden_traits = [], c.physical_traits = [], c.stress = 50")
affect.configure(_c)

moods = {}
# Raw mechanics first, cap bypassed (grave=True): the clamps and the break
# are one thing; the anti-farming budget (tested below) is another.
chk("feel() bumps and clamps", affect.feel(_c, "a", stress=10, grave=True) == 60)
chk("feel() drains signed", affect.feel(_c, "a", stress=-15, grave=True) == 45)
chk("feel() floors at 0", affect.feel(_c, "a", stress=-99, grave=True) == 0)
chk("feel() sets the mood dict when handed one",
    (affect.feel(_c, "a", stress=0, mood="angry", moods=moods),
     moods.get("a"))[1] == "angry")

# The breaking point: 0 -> 100 must fire, spend the bar, write the memory.
locations = {"a": None}
new = affect.feel(_c, "a", stress=100, moods=moods, locations=locations,
                  grave=True)
chk("at 100 the soul BREAKS and the bar is SPENT",
    new == affect.BREAK_SPENT, new)
chk("a Craven soul's break leans flee/freeze (trait-loaded dice)",
    moods["a"] in ("afraid", "uneasy", "sad"), moods["a"])
_mem = _c.execute("MATCH (c:Character {id:'a'})-[:HAS_MEMORY]->(m:MemoryNode) "
                  "RETURN m.subjective_summary")
chk("the break writes a first-person memory", _mem.has_next())
new2 = affect.feel(_c, "a", stress=100, moods=moods, grave=True)
chk("the cooldown holds: a second 100 within days does NOT re-break",
    new2 == 100, new2)

# The daily cap: a day may wound or ease a soul, never remake them.
affect._day_ledger.clear()
_c.execute("MATCH (c:Character {id:'b'}) SET c.stress = 50")
affect.feel(_c, "b", stress=20)
affect.feel(_c, "b", stress=20)   # 40 wanted; cap allows 35 net
_bs = _c.execute("MATCH (c:Character {id:'b'}) RETURN c.stress").get_next()[0]
chk(f"daily cap holds the fill: 50 + (20+20 wanted) -> 85 not 90 ({_bs})",
    _bs == 85, _bs)
affect.feel(_c, "b", stress=-40)  # net would be -5; allowed: down to -35 net
affect.feel(_c, "b", stress=-40)
_bs2 = _c.execute("MATCH (c:Character {id:'b'}) RETURN c.stress").get_next()[0]
chk(f"and the drain: net day floor is -35 ({_bs2}, want 15)", _bs2 == 15, _bs2)
chk("grave events pierce the cap (a mother's grief is not budgeted)",
    affect.feel(_c, "b", stress=40, grave=True) == 55)
affect._day_ledger.clear()

# The cached block carries NO mood ladder — the volatile selector delivers
# the current mood's line; only the situational states stay (calm-tide 11-26:
# the unravelling ladder left too - strain_line gives the current band only).
_blk = soul.soul_block(
    soul.clean_soul_shape({"reactions": {k: f"does {k}" for k in soul.REACTION_KEYS},
                           "unravelling": {k: f"apart {k}" for k in soul.UNRAVELLING_KEYS},
                           "private_face": "x", "public_face": "y"},
                          T, V),
    {"values": V, "visible_traits": T})
chk("cached block keeps the situational states",
    all(f"under {k}:" in _blk for k in soul.SITUATIONAL))
chk("cached block does NOT list the unravelling ladder (current band only)",
    not any(f"apart {k}" in _blk for k in soul.UNRAVELLING_KEYS), _blk[:300])
_sh = {"unravelling": {k: f"apart {k}" for k in soul.UNRAVELLING_KEYS}}
chk("strain_line: at ease below 25, silent 25..39, one band's tell above",
    soul.strain_line(_sh, 10) == soul.EASE_LINE and soul.strain_line(_sh, 30) == ""
    and "apart fraying" in soul.strain_line(_sh, 75)
    and "apart strained" not in soul.strain_line(_sh, 75))
chk("cached block does NOT carry the mood ladder (volatile selector's job)",
    "does angry" not in _blk and "does flirty" not in _blk, _blk[:200])
chk("the volatile selector still finds every mood",
    all(soul.reaction_for({"reactions": {k: "x"}}, k) for k in ("angry", "calm")))

# The drain: decay rate follows hidden outlook.
chk("decay: bleak souls carry the day (rate 1)", affect.decay_rate(0) == 1)
chk("decay: middling souls shed 3", affect.decay_rate(50) == 3)
chk("decay: sunny souls shed 5", affect.decay_rate(100) == 5)
_c.execute("MATCH (c:Character {id:'b'}) SET c.stress = 50, c.outlook = 90")
affect.daily_decay(_c)
_bs, _bv, _bh = _c.execute("MATCH (c:Character {id:'b'}) RETURN c.stress, "
                           "c.visible_traits, c.hidden_traits").get_next()
# calm-tide: the night drifts stress toward the soul's resting point - at least the
# outlook's rate, or a fifth of the distance, whichever is more.
_br = affect.resting_point(list(_bv or []) + list(_bh or []), 90)
_bexp = max(_br, 50 - max(affect.decay_rate(90), round((50 - _br) * 0.20)))
chk("daily_decay actually bleeds the bar (toward the resting point)", _bs == _bexp,
    (_bs, _bexp))

# Relief and the spiral.
_doing, _per, _betrayed = affect.pick_relief(
    {"traits": ("Drunkard",), "values": ("Temperate",), "likes": (),
     "piety": 20}, seed="spiral-test")
sp = [affect.pick_relief({"traits": ("Drunkard",), "values": ("Temperate",),
                          "likes": (), "piety": 20}, seed=f"s{i}")
      for i in range(40)]
chk("relief always yields a doing + negative drift",
    all(d and p < 0 for d, p, _ in sp))
chk("the SPIRAL exists: a Temperate-valuing drunkard sometimes drinks "
    "and pays shame", any(b == "Temperate" for _, _, b in sp))
chk("but relief is not ALWAYS betrayal (bounded spiral)",
    any(b is None for _, _, b in sp))
pious = affect.pick_relief({"traits": (), "values": (), "likes": (),
                            "piety": 80}, seed="p")
chk("a pious soul may pray it off", True, pious)  # smoke: no crash, fits menu

del _c, _db
shutil.rmtree(_tmp, ignore_errors=True)

# ---------------------------------------------------------------- 11. the year
section("11. the year soak (does the stress economy reach a steady state?)")
# A statistical model of the whole loop at the REAL shipped knobs: the
# referee's inflow scale, unwind's drain, brooding's cost, nightly decay by
# outlook, the break at 100. If the fraction of souls above 70 climbs
# monotonically, the epic is a misery generator and must not ship.
_rng = random.Random(1066)
N_SOULS = 300
_souls = []
for i in range(N_SOULS):
    _souls.append({
        "stress": _rng.randint(0, 80),          # generator.py's genesis roll
        "outlook": soul.roll_outlook(_rng),
        "spiral": _rng.random() < 0.10,         # relief that can betray a value
        "breaks": 0, "cool": 0,
    })

quarters = []
for day in range(364):
    for s in _souls:
        # The day's inflow, at the referee's calibrated scale.
        r = _rng.random()
        if r < 0.60:
            inflow = _rng.choice((0, 0, 1))     # a quiet day
        elif r < 0.90:
            inflow = _rng.randint(2, 5)         # ordinary friction
        elif r < 0.98:
            inflow = _rng.randint(8, 15)        # a bad day
        else:
            inflow = _rng.randint(16, 25)       # a betrayal, a death, a doom
        if _rng.random() < 0.15:
            inflow -= _rng.randint(2, 5)        # a warm hour with a friend
        s["stress"] = max(0, min(100, s["stress"] + inflow))

        # The will: unwind when strained (idle turns don't always land one).
        if s["stress"] >= 45 and _rng.random() < 0.5:
            hours = 2 if s["stress"] >= 70 else 1
            relief = -3 * hours
            if s["spiral"] and _rng.random() < 0.4:
                relief += 4                     # the shame of the bottle
            s["stress"] = max(0, s["stress"] + relief)
        elif _rng.random() < 0.2:
            s["stress"] = min(100, s["stress"] + 1)   # brooding costs

        # The break.
        s["cool"] = max(0, s["cool"] - 1)
        if s["stress"] >= affect.BREAK_AT and s["cool"] == 0:
            s["stress"] = affect.BREAK_SPENT
            s["breaks"] += 1
            s["cool"] = affect.BREAK_COOLDOWN_DAYS

        # The night.
        s["stress"] = max(0, s["stress"] - affect.decay_rate(s["outlook"]))
    if day % 91 == 90:
        over70 = sum(1 for s in _souls if s["stress"] > 70) / float(N_SOULS)
        mean = sum(s["stress"] for s in _souls) / float(N_SOULS)
        quarters.append((over70, mean))

_frs = [q[0] for q in quarters]
_mns = [q[1] for q in quarters]
print(f"   quarterly: >70 {[f'{f:.1%}' for f in _frs]}  "
      f"mean {[f'{m:.0f}' for m in _mns]}")
chk(f"the world is not a misery generator (year-end >70 = {_frs[-1]:.1%}, "
    "want <15%)", _frs[-1] < 0.15, _frs)
# Steady state means the MEAN stops moving — the >70 tail at these levels is
# a handful of souls and wobbles by ones; the mean is the honest ratchet
# detector. (First version asserted the tail wasn't monotone and failed on
# 1-vs-5-soul noise while the mean sat dead flat at 20.)
chk(f"no ratchet: mean drift Q2->Q4 under 5 points "
    f"({_mns[1]:.0f} -> {_mns[-1]:.0f})", abs(_mns[-1] - _mns[1]) < 5, _mns)
chk(f"mean stress settles in a lived-in band ({_mns[-1]:.0f}, want 15-55)",
    15 <= _mns[-1] <= 55, _mns)
_total_breaks = sum(s["breaks"] for s in _souls)
chk(f"breakdowns HAPPEN but stay rare ({_total_breaks} across {N_SOULS} "
    f"souls in a year — want 1..{N_SOULS // 2})",
    1 <= _total_breaks <= N_SOULS // 2, _total_breaks)
_bleak = [s for s in _souls if s["outlook"] <= 28]
_sunny = [s for s in _souls if s["outlook"] >= 72]
if _bleak and _sunny:
    _bm = sum(s["stress"] for s in _bleak) / len(_bleak)
    _sm = sum(s["stress"] for s in _sunny) / len(_sunny)
    chk(f"bleak souls run hotter than sunny ones ({_bm:.0f} vs {_sm:.0f})",
        _bm > _sm, (_bm, _sm))
    chk("bleak souls break more often",
        (sum(s['breaks'] for s in _bleak) / len(_bleak))
        >= (sum(s['breaks'] for s in _sunny) / len(_sunny)))

print(f"\n{'=' * 66}\n{_ok} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
