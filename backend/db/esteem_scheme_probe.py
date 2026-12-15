"""
Esteem scheme probe - P4 of the esteem-flags epic (2026-10-20): the READERS
and the scheme genesis that sit on top of the two flags.

On a tiny Kuzu database of its own (never the live world) it pins:
  1. officer_missions.rel(.., "esteem") reads esteem_effective: a plain score
     as itself, an ENVIOUS regard as min(score, 0) - 20, no edge as 0; the
     other regard axes are untouched.
  2. drama_engine._bump_edge CREATES an ESTEEM_OF edge with all four
     properties non-null (score, reproach false, admires false, rolled ''),
     and an OPINION_OF edge as before.
  3. span_choice._grievance_target_for - the envy source: an envier with a
     BITTER trait picks the envied soul, and the LORD (the player) is a normal
     target; a soul with no bitter trait picks nobody; a dead or unknown
     target is skipped; the ADMIRATION SHIELD drops an admired lord/soul from
     the lord-opinion source and the envy source alike, falling through.

NOT driven here (it needs the whole world: roster, clock, fort events):
idle_engine._snapshot_context's grudge block, _execute's shield and
_decide_understudy's. Those are read-audited and covered for regression by
idle_snapshot_probe / idle_loops_probe.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe esteem_scheme_probe
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu                                  # noqa: E402
from db import officer_missions as om       # noqa: E402
from db import drama_engine as de           # noqa: E402
from db import span_choice as sc            # noqa: E402
from db import virtues as V                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
_tmp = tempfile.mkdtemp(prefix="esteem_scheme_", dir=_work)
conn = kuzu.Connection(kuzu.Database(os.path.join(_tmp, "es")))
conn.execute("CREATE NODE TABLE Character (id STRING, name STRING, "
             "visible_traits STRING[], is_dead BOOLEAN, roles STRING[], "
             "PRIMARY KEY (id))")
for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO"):
    conn.execute(f"CREATE REL TABLE {t} (FROM Character TO Character, "
                 "score INT64)")
conn.execute("CREATE REL TABLE ESTEEM_OF (FROM Character TO Character, "
             "score INT64, reproach BOOLEAN, admires BOOLEAN DEFAULT false, "
             "rolled STRING DEFAULT '')")
conn.execute("CREATE REL TABLE IS_RIVAL (FROM Character TO Character)")


def mk(cid, traits=(), dead=False, roles=("Noble",)):
    conn.execute("CREATE (:Character {id: $i, name: $i, visible_traits: $t, "
                 "is_dead: $d, roles: $r})",
                 {"i": cid, "t": list(traits), "d": dead, "r": list(roles)})


def esteem(a, b, score=0, reproach=False, admires=False):
    conn.execute("MATCH (x:Character {id:$a}), (y:Character {id:$b}) CREATE "
                 "(x)-[:ESTEEM_OF {score:$s, reproach:$r, admires:$m, "
                 "rolled:''}]->(y)",
                 {"a": a, "b": b, "s": score, "r": reproach, "m": admires})


def opinion(a, b, score):
    conn.execute("MATCH (x:Character {id:$a}), (y:Character {id:$b}) CREATE "
                 "(x)-[:OPINION_OF {score:$s}]->(y)", {"a": a, "b": b, "s": score})


# ---------------------------------------------------------------- 1. rel()
mk("p1", roles=("Player",))
mk("k1", ["Vengeful"])
mk("k2", ["Humble"])
mk("t1")
mk("t2")
mk("t3", dead=True)
esteem("k1", "t1", 30, reproach=True)          # envy: HIGH esteem, hostile heart
esteem("k1", "t2", 30)                         # plain respect
esteem("k1", "t3", 40, reproach=True)          # envied but dead
opinion("k1", "t1", -12)
check("rel esteem: plain score is itself", om.rel(conn, "k1", "t2", "esteem") == 30)
check("rel esteem: envy reads min(score,0)-20 (= -20 at +30)",
      om.rel(conn, "k1", "t1", "esteem") == V.esteem_effective(30, True) == -20)
check("rel esteem: no edge is 0", om.rel(conn, "k2", "t1", "esteem") == 0)
check("rel opinion untouched by the esteem branch",
      om.rel(conn, "k1", "t1", "opinion") == -12)
conn.execute("MATCH (x:Character {id:'k1'})-[e:ESTEEM_OF]->(y:Character {id:'t1'}) "
             "SET e.score = -35")
check("rel esteem: envy of a negative score reads score-20",
      om.rel(conn, "k1", "t1", "esteem") == -55)
conn.execute("MATCH (x:Character {id:'k1'})-[e:ESTEEM_OF]->(y:Character {id:'t1'}) "
             "SET e.score = 30")

# ------------------------------------------------------- 2. _bump_edge create
mk("n1")
mk("n2")
de._bump_edge(conn, "n1", "n2", "ESTEEM_OF", 7)
r = conn.execute("MATCH (:Character {id:'n1'})-[e:ESTEEM_OF]->(:Character {id:'n2'}) "
                 "RETURN e.score, e.reproach, e.admires, e.rolled").get_next()
check("_bump_edge ESTEEM_OF create: four properties, none NULL",
      r[0] == 7 and r[1] is False and r[2] is False and r[3] == "", str(r))
de._bump_edge(conn, "n1", "n2", "ESTEEM_OF", 5)
check("_bump_edge ESTEEM_OF update keeps the flags",
      V.esteem_row(conn, "n1", "n2")["score"] == 12)
de._bump_edge(conn, "n1", "n2", "OPINION_OF", 4)
check("_bump_edge OPINION_OF create unchanged",
      conn.execute("MATCH (:Character {id:'n1'})-[o:OPINION_OF]->(:Character "
                   "{id:'n2'}) RETURN o.score").get_next()[0] == 4)

# ----------------------------------------------- 3. _grievance_target_for
KNOWN = {"p1", "t1", "t2", "t3", "k1", "k2"}


def target(cid, opinions=None):
    return sc._grievance_target_for(conn, cid, None, 0, KNOWN, opinions or {}, "p1")


check("envy source: a bitter envier picks the envied soul",
      target("k1") == "t1", str(target("k1")))
check("envy source: a dead envied soul is skipped (t3 never chosen)",
      target("k1") != "t3")
esteem("k2", "t1", 30, reproach=True)
check("envy source: no bitter trait, no scheme",
      target("k2") is None, str(target("k2")))
mk("k3", ["Wrathful"])
esteem("k3", "p1", 40, reproach=True)
check("envy source: the LORD (player) is a normal target",
      target("k3") == "p1", str(target("k3")))
mk("k4", ["Greedy"])
esteem("k4", "p1", 40, reproach=True)
check("envy source: an UNKNOWN soul is not picked",
      sc._grievance_target_for(conn, "k4", None, 0, {"t1"}, {}, "p1") is None)

# the shield
mk("k5", ["Arrogant"])
esteem("k5", "p1", 40, admires=True)
check("shield: an admired lord is not taken on lord opinion <= -30",
      target("k5", {"p1": -50}) is None, str(target("k5", {"p1": -50})))
mk("k6", ["Arrogant"])
esteem("k6", "t1", 50, reproach=True)
esteem("k6", "t2", 20, reproach=True)
check("envy order: the higher esteem is envied first", target("k6") == "t1")
conn.execute("MATCH (x:Character {id:'k6'})-[e:ESTEEM_OF]->(y:Character {id:'t1'}) "
             "SET e.admires = true")
check("shield: an admired soul falls through to the next envied one",
      target("k6") == "t2", str(target("k6")))
mk("k7", ["Arrogant"])
esteem("k7", "p1", 30, admires=True)
opinion("k7", "p1", -60)
check("shield: opinion source also falls through to None for an admired lord",
      target("k7", {"p1": -60}) is None)
mk("k8", ["Arrogant"])
opinion("k8", "p1", -60)
check("lord-opinion source unchanged for a non-admirer",
      target("k8", {"p1": -60}) == "p1")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
