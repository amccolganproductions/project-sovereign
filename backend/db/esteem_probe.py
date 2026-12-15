"""
Esteem probe - virtues.py, the ONE door for esteem moving in play
(the esteem-flags epic, 2026-10-20).

Pins, on the module's own tiny Kuzu database (never the live world):
  1. MAPS - DEED_VIRTUES has an entry for EVERY deed_catalog kind (87 today: + concubine_taken, Knights P5b);
     every pole named anywhere is a real value pole; HIDDEN_VIRTUES keys are real
     hidden traits and the axis-less ones (Fecund, Sterile, Time Traveler) are
     absent; DEED_VIRTUES_LIVE = the non-empty entries.
  2. THE AXIS RULE - a Cynical-valuing knower's esteem RISES on a discovered
     Heretic, a Zealous-valuing one's FALLS; a Greedy-valuing knower's falls at
     a gift.
  3. EVERY BRANCH - earn admiration, earn envy, envy deepens (+stress), envy
     relief, disillusion, grace (and a failed grace); the new edge writes all
     four properties non-null.
  4. THE LATCHES - a broken flag is NOT re-earned on the same pole (`rolled`);
     one call cannot both earn and deepen; a repeat of the same transition the
     same day is a no-op (S4).
  5. THE DAY CAP - plain moves stop at +/-ESTEEM_DAY_CAP per (knower, actor)
     per game day and resume the next; flag flips are not capped.
  6. GUARDS - the Player is never a knower; a no-values knower and a self-judge
     do nothing; a missing knower / a dead connection never raises.
  7. esteem_effective.

DICE: no monkeypatching of the rng. The grace-or-gall lean is made decisive by
the knower's traits - six GRACIOUS traits + outlook 100 always admires (lean
>= 64), six BITTER traits + outlook 0 always envies (lean -65). The one place
the dice matter (a FAILED grace for a bitter knower) searches for a deed id
whose seeded roll fails, via virtues._roll with the same seed.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe esteem_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu                                  # noqa: E402
from db import virtues as V                  # noqa: E402
from db import soul                          # noqa: E402
from db import deed_catalog                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


# ----------------------------------------------------------------- 1. the maps
_traits = json.load(open(os.path.join(os.path.dirname(__file__), "traits.json"),
                         encoding="utf-8"))
_hidden = set(_traits["hidden"]["independent"])

check("1. DEED_VIRTUES covers every catalogue kind",
      set(V.DEED_VIRTUES) == set(deed_catalog.CATALOG),
      f"missing {set(deed_catalog.CATALOG) - set(V.DEED_VIRTUES)} "
      f"extra {set(V.DEED_VIRTUES) - set(deed_catalog.CATALOG)}")
# 87 + the five commodities deeds (waves 2-5: open_granary, hoard_in_dearth,
# claim_wreck, return_wreck, ravage_lands) + three market crimes (forestalling,
# false_measure, smuggling), each mapped above. + four feast kinds (scarcity P4:
# feast_modest / feast_grand / feast_lavish / feast_in_dearth; the customary tier
# is the old "feast") + usury and ambition_taken_up (scarcity) + the five war
# events of The Word W5 (battle, siege, storming, fall_of_place, peace_made) +
# broken_confidence (The Word W4b) + left_unpaid and knight_retired (Knights II)
# + plots 4: plot_begun, conspired, pledged, informed (Epic C, C1).
# 134 = 132 + C8 sold_secret, opened_gate; 139 = + marriage under strain P1: divorce, repudiation, annulment, khul, concubine_put_aside; 140 = + P6 faith_declared; 141 = + CONVERSION V3 converted; 142 = + V4b church_seized; 143 = + paternity P2 pregnancy; 144 = + WP-S2 alms
check("1. the catalogue is 167 kinds (+ bribe_taken, parole_broken; 165 before)",
      len(deed_catalog.CATALOG) == 167 and "bribe_taken" in deed_catalog.CATALOG and V.DEED_VIRTUES.get("bribe_taken") == ((), ("Honest", "Just", "Loyal")) and "parole_broken" in deed_catalog.CATALOG and V.DEED_VIRTUES.get("parole_broken") == ((), ("Honest", "Loyal")) and "wrecking" in deed_catalog.CATALOG and V.DEED_VIRTUES.get("wrecking") == ((), ("Compassionate", "Honest", "Just")) and "broken_vow" in deed_catalog.CATALOG and V.DEED_VIRTUES.get("broken_vow") == ((), ("Honest", "Zealous")) and "testified" in deed_catalog.CATALOG and "false_witness" in deed_catalog.CATALOG and "hallmote_ruling" in deed_catalog.CATALOG and "judgement" in deed_catalog.CATALOG and "rite_attended" in deed_catalog.CATALOG and "public_punishment" in deed_catalog.CATALOG and "overrule_choice" in deed_catalog.CATALOG and "pregnancy" in deed_catalog.CATALOG and "sold_secret" in deed_catalog.CATALOG and "opened_gate" in deed_catalog.CATALOG and "left_unpaid" in deed_catalog.CATALOG
      and all(k in deed_catalog.CATALOG for k in ("witch_craft", "witch_initiation", "witch_patronage", "witch_hex", "witch_coven"))
      and V.DEED_VIRTUES.get("witch_craft") == ((), ("Zealous",))
      and V.deed_virtues_for("witch_craft", ("white",)) == (("Compassionate",), ())
      and V.DEED_VIRTUES.get("witch_hex") == ((), ("Compassionate", "Zealous"))
      and V.DEED_VIRTUES.get("refused_fealty") == ((), ("Loyal",))
      and V.DEED_VIRTUES.get("crowned") == ((), ())
      and V.DEED_VIRTUES.get("spared_foe") == (("Compassionate",), ())
      and V.DEED_VIRTUES.get("struck_yielding") == ((), ("Compassionate", "Just"))
      and V.DEED_VIRTUES.get("duel_fought") == (("Brave",), ())
      and V.DEED_VIRTUES.get("refused_challenge") == ((), ("Brave",))
      and V.DEED_VIRTUES.get("looted_dead") == ((), ("Just",))
      and V.DEED_VIRTUES.get("plot_begun") == (("Ambitious",), ("Honest", "Loyal"))
      and V.DEED_VIRTUES.get("conspired") == ((), ("Honest", "Loyal"))
      and V.DEED_VIRTUES.get("pledged") == ((), ("Honest", "Loyal"))
      and V.DEED_VIRTUES.get("informed") == (("Honest", "Loyal"), ())
      and V.DEED_VIRTUES.get("informer_service") == (("Greedy",), ("Honest", "Loyal"))
      and V.DEED_VIRTUES.get("spy_defected") == ((), ("Honest", "Loyal"))
      and V.DEED_VIRTUES.get("kin_informant") == ((), ("Loyal", "Honest"))
      and V.DEED_VIRTUES.get("envoy_defected") == ((), ("Loyal", "Honest"))
      and V.DEED_VIRTUES.get("office_handed_off") == ((), ())
      and V.DEED_VIRTUES.get("extorted") == (("Greedy",), ("Honest", "Just"))
      and "knight_retired" in deed_catalog.CATALOG
      and V.DEED_VIRTUES.get("left_unpaid") == ((), ("Generous", "Loyal"))
      and V.DEED_VIRTUES.get("knight_retired") == (("Generous", "Loyal"), ()),
      str(len(deed_catalog.CATALOG)))
# the feast tiers are judged by values through the one door (scarcity P4, v2.10 #1):
# the generous and the proud approve lavishness, the temperate and the pious frown, a
# feast over a hungry county is held against him by the compassionate and the temperate
_lav_s, _lav_b = V.DEED_VIRTUES["feast_lavish"]
check("1. feast_lavish: shows Generous and Arrogant, betrays Temperate and Zealous",
      {"Generous", "Arrogant"} <= set(_lav_s) and {"Temperate", "Zealous"} <= set(_lav_b))
check("1. feast_in_dearth betrays Compassionate and Temperate",
      {"Compassionate", "Temperate"} <= set(V.DEED_VIRTUES["feast_in_dearth"][1]))
check("1. every feast tier is a live (judged) kind",
      all(k in V.DEED_VIRTUES_LIVE for k in ("feast_modest", "feast", "feast_grand",
                                              "feast_lavish", "feast_in_dearth")))
_poles = set()
for _k, (_s, _b) in V.DEED_VIRTUES.items():
    _poles.update(_s)
    _poles.update(_b)
for _k, (_s, _b) in V.HIDDEN_VIRTUES.items():
    _poles.update(_s)
    _poles.update(_b)
check("1. every pole named is a real value pole",
      all(p in soul.OPPOSITE for p in _poles),
      str([p for p in _poles if p not in soul.OPPOSITE]))
check("1. no map names a pole nobody can hold or despise (NOT_ADMIRABLE is "
      "legal only as the despised side - none are listed)",
      not (_poles & soul.NOT_ADMIRABLE), str(_poles & soul.NOT_ADMIRABLE))
check("1. HIDDEN_VIRTUES keys are real hidden traits",
      set(V.HIDDEN_VIRTUES) <= _hidden, str(set(V.HIDDEN_VIRTUES) - _hidden))
check("1. only the axis-less hidden traits are left out (Fecund, Sterile, "
      "Time Traveler)",
      _hidden - set(V.HIDDEN_VIRTUES) == {"Fecund", "Sterile", "Time Traveler"},
      str(_hidden - set(V.HIDDEN_VIRTUES)))
check("1. the sensitive ones stay in (user, 10-20)",
      {"Deviant", "Against Nature", "Witch", "Vampire"}
      <= set(V.HIDDEN_VIRTUES))
check("1. DEED_VIRTUES_LIVE is exactly the non-empty entries",
      V.DEED_VIRTUES_LIVE == {k for k, v in V.DEED_VIRTUES.items()
                              if v[0] or v[1]})
check("1. the plan's table: theft Honest; murder Compassionate+Just; "
      "duel_slaying Brave; gift Generous; prisoner_ransomed says nothing",
      V.DEED_VIRTUES["theft"] == ((), ("Honest",))
      and V.DEED_VIRTUES["murder"] == ((), ("Compassionate", "Just"))
      and V.DEED_VIRTUES["duel_slaying"] == (("Brave",), ())
      and V.DEED_VIRTUES["gift"] == (("Generous",), ())
      and V.DEED_VIRTUES["prisoner_ransomed"] == ((), ())
      and "prisoner_ransomed" not in V.DEED_VIRTUES_LIVE)
check("1. esteem_effective: raw when no reproach; min(score,0)-20 when envied",
      V.esteem_effective(40, False) == 40
      and V.esteem_effective(-30, False) == -30
      and V.esteem_effective(40, True) == -20
      and V.esteem_effective(-30, True) == -50
      and V.esteem_effective(0, True) == -20
      and V.esteem_effective(None, False) == 0)
check("2. poles_for: Heretic betrays Zealous, so Cynical SEES it as showing",
      V.poles_for("Zealous", (), ("Zealous",)) == (False, True)
      and V.poles_for("Cynical", (), ("Zealous",)) == (True, False)
      and V.poles_for("Greedy", ("Generous",), ()) == (False, True)
      and V.poles_for("Brave", (), ("Zealous",)) == (False, False))

# ------------------------------------- 1b. four axes for adults (user, 10-20)
import random as _random                                       # noqa: E402
from db import generator as _gen                               # noqa: E402
_groups = _gen.load_traits()["visible_personality"]["mutually_exclusive_groups"]


def _axes(vis):
    return sum(1 for g in _groups if any(t in g for t in vis))


_random.seed(1013)
_adult = [_gen.generate_character("A", 30, "Male").visible_traits
          for _ in range(400)]
_youth = [len(_gen.generate_character("Y", 14, "Female").visible_traits)
          for _ in range(60)]
_child = [len(_gen.generate_character("C", 8, "Male").visible_traits)
          for _ in range(30)]
check("1b. an adult holds FOUR visible traits; a youth (13-15) and a child "
      "three - never one more",
      {len(v) for v in _adult} == {4} and set(_youth) == {3}
      and set(_child) == {3},
      f"{ {len(v) for v in _adult} } {set(_youth)} {set(_child)}")
_with_indep = [v for v in _adult if _axes(v) == 3]
check("1b. an independent trait TAKES AN AXIS'S PLACE (3 axes + 1), it is "
      "never a fifth; ~10% of adults carry one",
      all(_axes(v) in (3, 4) for v in _adult)
      and 15 <= len(_with_indep) <= 70, f"{len(_with_indep)} of 400")
_indep3 = ["Brave", "Honest", "Lunatic"]
check("1b. coming of age counts the independent trait: 2 axes + Lunatic "
      "gains one axis, to four in all",
      len(_gen.add_coming_of_age_trait(_indep3, "y2") or []) == 4)
_three = ["Brave", "Honest", "Calm"]
_four = _gen.add_coming_of_age_trait(_three, "youth-1")
check("1b. coming of age adds ONE trait on an axis not yet held, seeded "
      "(same salt, same trait), and is idempotent",
      _four is not None and len(_four) == 4 and _axes(_four) == 4
      and _four[:3] == _three
      and _gen.add_coming_of_age_trait(_three, "youth-1") == _four
      and _gen.add_coming_of_age_trait(_four, "youth-1") is None, str(_four))
_both = 0
for _i in range(400):
    _s, _rp, _ad, _od = _gen.esteem_core(
        ["Brave", "Honest", "Chaste"], ["Craven", "Deceitful", "Lustful"], 50,
        ["Brave", "Honest", "Chaste"], pair_key=f"multi-{_i}")
    _both += bool(_rp and _ad)
check("1b. esteem_core: a soul with THREE shortfall poles still ends with at "
      "most ONE flag (never both envy and admiration)", _both == 0, str(_both))
check("1b. trait_axes_for: 16+ four, under sixteen three",
      _gen.trait_axes_for(16) == 4 and _gen.trait_axes_for(15) == 3
      and _gen.trait_axes_for(None) == 3)

# --------------------------------------------------------------------- the DB
_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
_tmp = tempfile.mkdtemp(prefix="esteem_", dir=_work)
_db = kuzu.Database(os.path.join(_tmp, "es"))
conn = kuzu.Connection(_db)
conn.execute("CREATE NODE TABLE Character (id STRING, name STRING, dob DATE, "
             "stress INT64, values STRING[], visible_traits STRING[], "
             "outlook INT64, roles STRING[], gender STRING, sexuality STRING, "
             "PRIMARY KEY (id))")
for t in ("OPINION_OF", "ATTRACTION_TO"):
    conn.execute(f"CREATE REL TABLE {t} (FROM Character TO Character, "
                 "score INT64)")
conn.execute("CREATE REL TABLE ESTEEM_OF (FROM Character TO Character, "
             "score INT64, reproach BOOLEAN, admires BOOLEAN DEFAULT false, "
             "rolled STRING DEFAULT '')")
conn.execute("CREATE REL TABLE IS_PARENT_OF (FROM Character TO Character)")
conn.execute("CREATE NODE TABLE GameState (id STRING, current_date DATE, "
             "current_time INT64, PRIMARY KEY (id))")
conn.execute("CREATE (:GameState {id: 'game', current_date: date('1066-06-01'), "
             "current_time: 600})")


def set_day(iso):
    conn.execute("MATCH (g:GameState) SET g.current_date = date($d)", {"d": iso})


GRACIOUS = ["Craven", "Humble", "Content", "Compassionate", "Forgiving",
            "Trusting", "Loyal"]          # lean +48, outlook 100 -> +64: admires
BITTER = ["Craven", "Arrogant", "Ambitious", "Vengeful", "Paranoid",
          "Wrathful", "Greedy"]            # lean -48, outlook 0 -> -65: envies
_n = [0]


# Knowers default to a heterosexual woman, actors (a1..a39) to men, so a
# plain admiration is between COMPATIBLE adults.
def mk(cid, values=(), vis=(), outlook=50, roles=("Noble",), dob="1030-01-01",
       gender="Female", sexuality="Heterosexual"):
    conn.execute("CREATE (:Character {id: $i, name: $i, dob: date($d), "
                 "stress: 40, values: $v, visible_traits: $t, outlook: $o, "
                 "roles: $r, gender: $g, sexuality: $x})",
                 {"i": cid, "d": dob, "v": list(values), "t": list(vis),
                  "o": outlook, "r": list(roles), "g": gender, "x": sexuality})


def edge(a, b, tbl):
    r = conn.execute(f"MATCH (x:Character {{id:$a}})-[e:{tbl}]->"
                     f"(y:Character {{id:$b}}) RETURN e.score", {"a": a, "b": b})
    return r.get_next()[0] if r.has_next() else None


def stress(cid):
    return conn.execute("MATCH (c:Character {id:$i}) RETURN c.stress",
                        {"i": cid}).get_next()[0]


def er(a, b):
    return V.esteem_row(conn, a, b)


def seed_edge(a, b, score=0, reproach=False, admires=False, rolled=""):
    conn.execute("MATCH (x:Character {id:$a}), (y:Character {id:$b}) CREATE "
                 "(x)-[:ESTEEM_OF {score:$s, reproach:$r, admires:$m, "
                 "rolled:$o}]->(y)",
                 {"a": a, "b": b, "s": score, "r": reproach, "m": admires,
                  "o": rolled})


def j(k, a, shows=(), betrays=(), weight=1.0, **kw):
    return V.judge(conn, k, a, shows, betrays, weight, "probe", **kw)


set_day("1066-06-01")
V.reset_tallies()
mk("hero", roles=("Noble",))              # an actor with nothing to say
for _i in range(1, 40):
    mk(f"a{_i}", vis=["Brave"], gender="Male")   # a fresh actor per test

# --------------------------------------------------------------- 2. axis rule
mk("cyn", values=["Cynical"])
mk("zea", values=["Zealous"])
mk("gry", values=["Greedy"])
j("cyn", "a1", betrays=V.HIDDEN_VIRTUES["Heretic"][1])
j("zea", "a1", betrays=V.HIDDEN_VIRTUES["Heretic"][1])
check("2. a Cynical-valuing knower's esteem RISES on a discovered Heretic",
      er("cyn", "a1")["score"] == V.ESTEEM_STEP, str(er("cyn", "a1")))
check("2. a Zealous-valuing knower's esteem FALLS on it",
      er("zea", "a1")["score"] == -V.ESTEEM_STEP, str(er("zea", "a1")))
j("gry", "a2", shows=V.DEED_VIRTUES["gift"][0])
check("2. a Greedy-valuing knower's esteem FALLS at a lavish gift",
      er("gry", "a2")["score"] == -V.ESTEEM_STEP, str(er("gry", "a2")))
mk("hon", values=["Honest"])
mk("dec", values=["Deceitful"])
j("hon", "a3", *V.DEED_VIRTUES["theft"])
j("dec", "a3", *V.DEED_VIRTUES["theft"])
check("2. theft: an Honest knower thinks less, a Deceitful one thinks more",
      er("hon", "a3")["score"] < 0 < er("dec", "a3")["score"])

# ---------------------------------------------------- 3. earn admire, create row
mk("grac", values=["Brave"], vis=GRACIOUS, outlook=100)
r = j("grac", "a4", shows=("Brave",))
row = er("grac", "a4")
check("3. earn admiration: the shortfall taken graciously sets `admires`, "
      "esteem +ADMIRE_ESTEEM, no reproach",
      row["admires"] and not row["reproach"]
      and row["score"] == V.ADMIRE_ESTEEM, str(row))
check("3. ...opinion +ADMIRE_OPINION and attraction +ADMIRE_PULL_COMPAT (both "
      "adult, not kin, her orientation runs his way)",
      edge("grac", "a4", "OPINION_OF") == V.ADMIRE_OPINION
      and edge("grac", "a4", "ATTRACTION_TO") == V.ADMIRE_PULL_COMPAT,
      f"{edge('grac', 'a4', 'OPINION_OF')} {edge('grac', 'a4', 'ATTRACTION_TO')}")
check("3. ...the pole is latched in `rolled`; the edge was CREATED with all "
      "four properties non-null",
      row["rolled"] == "Brave" and row["exists"]
      and conn.execute("MATCH ()-[e:ESTEEM_OF]->() WHERE e.rolled IS NULL OR "
                       "e.admires IS NULL OR e.reproach IS NULL OR "
                       "e.score IS NULL RETURN count(*)").get_next()[0] == 0)

# kin, or a mismatched orientation, get the LESSER pull (user, 10-20)
mk("kinf", values=["Brave"], vis=GRACIOUS, outlook=100)
conn.execute("MATCH (p:Character {id:'hero'}), (x:Character {id:'kinf'}) "
             "CREATE (p)-[:IS_PARENT_OF]->(x)")
j("kinf", "hero", shows=("Brave",))
check("3. admiration of a PARENT (kin) earns only ADMIRE_PULL_OTHER",
      er("kinf", "hero")["admires"] and edge("kinf", "hero", "ATTRACTION_TO")
      == V.ADMIRE_PULL_OTHER, str(edge("kinf", "hero", "ATTRACTION_TO")))
mk("same", values=["Brave"], vis=GRACIOUS, outlook=100, gender="Male")
j("same", "a15", shows=("Brave",))
check("3. ...as does a heterosexual man admiring a man (orientation mismatch)",
      er("same", "a15")["admires"] and edge("same", "a15", "ATTRACTION_TO")
      == V.ADMIRE_PULL_OTHER, str(edge("same", "a15", "ATTRACTION_TO")))
check("3. admire_pull: compatible 30, kin or mismatch 15, a minor 0",
      V.admire_pull(True, False, True) == 30
      and V.admire_pull(True, True, True) == 15
      and V.admire_pull(True, False, False) == 15
      and V.admire_pull(False, False, True) == 0)
mk("kid", values=["Brave"], vis=GRACIOUS, outlook=100, dob="1062-01-01")
j("kid", "a5", shows=("Brave",))
check("3. ...nor does a child's (under 16)",
      er("kid", "a5")["admires"] and edge("kid", "a5", "ATTRACTION_TO") is None)

# ---------------------------------------------------------------- earn envy
mk("bit", values=["Brave"], vis=BITTER, outlook=0)
st0 = stress("bit")
j("bit", "a6", shows=("Brave",))
row = er("bit", "a6")
check("3. earn envy: the shortfall curdled sets `reproach`, esteem "
      "+ENVY_ESTEEM (HIGH), opinion ENVY_OPINION (LOW)",
      row["reproach"] and not row["admires"] and row["score"] == V.ENVY_ESTEEM
      and edge("bit", "a6", "OPINION_OF") == V.ENVY_OPINION
      and edge("bit", "a6", "ATTRACTION_TO") is None, str(row))

# ---------------------------------------------------------------- envy deepens
# (S4: the earn claimed today's ('show', Brave) transition for this pair, so
# the deepening is a later day's deed.)
set_day("1066-06-02")
j("bit", "a6", shows=("Brave",))
row = er("bit", "a6")
check("3. envy DEEPENS: esteem +STEP, opinion -ENVY_DEEPEN_OPINION, stress "
      "+ENVY_DEEPEN_STRESS, flag unchanged",
      row["reproach"] and row["score"] == V.ENVY_ESTEEM + V.ESTEEM_STEP
      and edge("bit", "a6", "OPINION_OF")
      == V.ENVY_OPINION - V.ENVY_DEEPEN_OPINION
      and stress("bit") == st0 + V.ENVY_DEEPEN_STRESS,
      f"{row} stress {stress('bit')}")
sc, st = er("bit", "a6")["score"], stress("bit")
j("bit", "a6", shows=("Brave",))
check("4. S4: the same transition the same game day is not judged twice",
      er("bit", "a6")["score"] == sc and stress("bit") == st)

# ------------------------------------------------------------------ envy relief
set_day("1066-06-03")
r = j("bit", "a6", betrays=("Brave",))
row = er("bit", "a6")
check("3. envy RELIEF (so you are no better): reproach cleared, the envy GIVES "
      "BACK what it gave (esteem -ENVY_ESTEEM, opinion -ENVY_OPINION), then "
      "the betrayal's -STEP; the deepening's cost stays (it was lived)",
      not row["reproach"] and not row["admires"]
      and row["score"] == V.ENVY_ESTEEM + V.ESTEEM_STEP - V.ENVY_ESTEEM
      - V.ESTEEM_STEP
      and edge("bit", "a6", "OPINION_OF") == -V.ENVY_DEEPEN_OPINION,
      str(row))
j("bit", "a6", shows=("Brave",))
row = er("bit", "a6")
check("4. `rolled` latch: after the flag broke, the same pole is NOT re-earned "
      "(a plain step instead)",
      not row["reproach"] and not row["admires"], str(row))

# ------------------------------------------------------------------ disillusion
set_day("1066-06-04")
op0 = edge("grac", "a4", "OPINION_OF")
j("grac", "a4", betrays=("Brave",))
row = er("grac", "a4")
check("3. DISILLUSION: `admires` cleared, the admiration GIVES BACK its "
      "esteem, opinion and attraction, then the fall lands (-DISILLUSION_*)",
      not row["admires"] and row["score"] == -V.DISILLUSION_ESTEEM
      and edge("grac", "a4", "OPINION_OF")
      == op0 - V.ADMIRE_OPINION - V.DISILLUSION_OPINION
      and edge("grac", "a4", "ATTRACTION_TO") == 0,
      str(row))
sc = row["score"]
V.reset_tallies()
j("grac", "a4", shows=("Brave",))
row = er("grac", "a4")
check("4. a BROKEN admiration is not re-earned on the same pole (no farming "
      "of attraction): a plain +STEP only",
      not row["admires"] and not row["reproach"]
      and row["score"] == sc + V.ESTEEM_STEP
      and edge("grac", "a4", "ATTRACTION_TO") == 0, str(row))

# ---------------------------------------- one call: earn then never deepen/break
mk("two", values=["Brave", "Honest"], vis=BITTER, outlook=0)
r = j("two", "a7", shows=("Brave", "Honest"))
row = er("two", "a7")
ev = r.get("events", [])
check("4. ONE call cannot both earn and deepen: envy on the first pole, the "
      "second pole is a plain move",
      ev[:1] == ["envy:Brave"] and ev[1:] == ["up:Honest"]
      and row["reproach"] and stress("two") == 40, f"{ev} {row}")
mk("three", values=["Brave", "Honest"], vis=GRACIOUS, outlook=100)
r = j("three", "a8", shows=("Brave",), betrays=("Honest",))
row = er("three", "a8")
check("4. ...and a flag earned this call is not broken in the same call",
      row["admires"] and any(e.startswith("down") for e in r["events"])
      and not any(e.startswith("disillusion") for e in r["events"]), str(r))

# ------------------------------------------------------------------------ grace
mk("env", values=["Brave"], vis=GRACIOUS, outlook=100)
seed_edge("env", "a9", score=15, reproach=True, rolled="Brave")
r = j("env", "a9", graced=True, deed_id="d-1")
row = er("env", "a9")
check("3. GRACE: a benefit from an envied actor wins the envier over "
      "(reproach cleared and its boosts given back, then admiration: "
      "+ADMIRE_ESTEEM, +ADMIRE_OPINION)",
      row["admires"] and not row["reproach"]
      and row["score"] == 15 - V.ENVY_ESTEEM + V.ADMIRE_ESTEEM
      and edge("env", "a9", "OPINION_OF")
      == -V.ENVY_OPINION + V.ADMIRE_OPINION, str(row))
mk("env2", values=["Brave"], vis=GRACIOUS, outlook=100)
r = j("env2", "a10", graced=True, deed_id="d-2")
check("3. grace does nothing for a knower who does not envy the actor",
      r == {} and not er("env2", "a10")["exists"])
mk("env3", values=["Brave"], vis=BITTER, outlook=0)
seed_edge("env3", "a11", score=15, reproach=True, rolled="Brave")
bad = next(f"d-{i}" for i in range(500) if not V._roll(
    f"esteem-grace:env3:a11:d-{i}", V._lean(set(BITTER), 0) + V.GRACE_LEAN))
r = j("env3", "a11", graced=True, deed_id=bad)
row = er("env3", "a11")
check("3. a FAILED grace roll leaves the envy in place",
      row["reproach"] and not row["admires"] and row["score"] == 15, str(row))
good = next(f"d-{i}" for i in range(500) if V._roll(
    f"esteem-grace:env3:a11:d-{i}", V._lean(set(BITTER), 0) + V.GRACE_LEAN))
j("env3", "a11", shows=("Brave",), graced=True, deed_id=good)
row = er("env3", "a11")
check("3. a gift (shows Generous-type pole + graced) that wins the roll turns "
      "envy to admiration without also deepening it",
      row["admires"] and not row["reproach"], str(row))

# --------------------------------------------------------------------- day cap
V.reset_tallies()
set_day("1066-07-01")
mk("plain", values=["Generous", "Brave", "Forgiving", "Loyal"])
for _p in ("Generous", "Brave", "Forgiving", "Loyal"):
    j("plain", "a12", shows=(_p,))
check("5. the DAY CAP: plain moves on four poles stop at +ESTEEM_DAY_CAP "
      "(6+6+3, then 0)",
      er("plain", "a12")["score"] == V.ESTEEM_DAY_CAP, str(er("plain", "a12")))
set_day("1066-07-02")
j("plain", "a12", shows=("Generous",))
check("5. ...and resume the next game day",
      er("plain", "a12")["score"] == V.ESTEEM_DAY_CAP + V.ESTEEM_STEP)
j("plain", "a12", shows=("Generous",))
check("5. the SAME pole moves once a day (gift spam): a second gift today "
      "is nothing",
      er("plain", "a12")["score"] == V.ESTEEM_DAY_CAP + V.ESTEEM_STEP)

# ------------------------------------------- the flags live on shortfall poles
set_day("1066-08-01")
V.reset_tallies()
mk("gree", values=["Brave", "Greedy"], vis=["Craven", "Greedy"] + BITTER[1:],
   outlook=0)
seed_edge("gree", "a16", score=15, reproach=True, rolled="Brave")
j("gree", "a16", shows=V.DEED_VIRTUES["feast"][0])
check("6. a FEAST before an envier who merely values Greed is a plain step "
      "down - not 'so you're no better' (the envy stands)",
      er("gree", "a16")["reproach"]
      and er("gree", "a16")["score"] == 15 - V.ESTEEM_STEP,
      str(er("gree", "a16")))
mk("chas", values=["Chaste", "Brave"], vis=["Lustful", "Brave"])
j("chas", "a17", betrays=V.DEED_VIRTUES["intimacy"][1])
j("chas", "a17", *V.HIDDEN_VIRTUES["Adulterer"])
check("6. one betrayal, two reports (the affair seen AND the Adulterer it "
      "reveals): Chaste moves ONCE",
      er("chas", "a17")["score"] == -V.ESTEEM_STEP, str(er("chas", "a17")))
mk("twin", values=["Ambitious", "Honest"], vis=["Content", "Deceitful"]
   + GRACIOUS[1:], outlook=100)
j("twin", "a18", *V.HIDDEN_VIRTUES["Schemer"])
_r1 = er("twin", "a18")
j("twin", "a18", *V.DEED_VIRTUES["concealment"])
check("6. a flag earned by one report is NOT broken by the second report "
      "of the same confession the same day",
      _r1["admires"] and er("twin", "a18")["admires"], f"{_r1} {er('twin', 'a18')}")
j("plain", "a13", shows=("Generous",), weight=0.5)
j("plain", "a14", shows=("Generous",), weight=1.5)
check("5. weight scales the step (0.5 -> 3, 1.5 -> 9)",
      er("plain", "a13")["score"] == 3 and er("plain", "a14")["score"] == 9)
mk("capd", values=["Brave"], vis=GRACIOUS, outlook=100)
seed_edge("capd", "a15", score=14)
mk("capd2", values=["Generous"])
for _ in range(3):
    j("capd2", "a15", shows=("Generous",))
j("capd", "a15", shows=("Brave",))
check("5. a FLAG flip is not capped (a different knower's flip lands in full "
      "even beside a spent cap)",
      er("capd", "a15")["admires"] and er("capd", "a15")["score"]
      == 14 + V.ADMIRE_ESTEEM)

# ---------------------------------------------------------------------- guards
mk("PLAYER", values=["Brave"], vis=GRACIOUS, outlook=100, roles=("Player",))
r = j("PLAYER", "a16", shows=("Brave",))
check("6. the Player is never a knower", r == {} and not er("PLAYER", "a16")
      ["exists"])
mk("blank", values=[])
r = j("blank", "a16", shows=("Brave",), betrays=("Honest",))
check("6. a knower with no values judges nothing",
      r == {} and not er("blank", "a16")["exists"])
r = j("grac", "grac", shows=("Brave",))
check("6. nobody judges themselves", r == {})
check("6. an unknown knower / actor never raises",
      j("ghost", "a16", shows=("Brave",)) == {}
      and j("grac", "ghost", shows=("Brave",)) == {})
check("6. a dead connection never raises",
      V.judge(None, "grac", "a16", ("Brave",), (), 1.0, "x") == {})
check("6. an empty verdict (no poles, not graced) does nothing",
      j("grac", "a16") == {} and not er("grac", "a16")["exists"])
check("6. a pole the knower does not hold moves nothing",
      j("grac", "a16", shows=("Zealous",)) == {})

# ----------------------------------------------------------------------- done
try:
    del conn
    del _db
    shutil.rmtree(_tmp, ignore_errors=True)
except Exception:
    pass
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
