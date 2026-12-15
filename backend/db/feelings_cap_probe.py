"""
Feelings cap probe — a heart moves by small steps (the user's rule, 2026-10-05).

A soul's FEELING toward another soul (opinion / trust / fear / attraction) and
their own STRESS, when moved by the conversation channel, change by at most 1
per turn (2 until 2026-10-20) (either sign) and by at most 25 net in either direction per game day,
for each (observer, target, stat) — for stress, per (soul, 'stress').
dialogue_actions.apply_felt is the ONE door both lanes (the bracket lane,
execute_actions, and the structured `feelings` lane, execute_structured) use.

Pins:
  1. THE TURN CAP — the user's step is 1: a delta of 5 applies as 1; -4 applies
     as -1; 0 moves nothing and writes nothing. Sections 2-8 then pin the
     step at 2 (the clamp is step-generic) so the day-cap arithmetic below
     keeps its worked numbers.
  2. THE DAY CAP — thirteen +2 turns in one game day reach +25 and stop (the
     13th applies 1, the 14th 0 and writes nothing); the DB holds exactly +25.
     The cap is a NET: from +25 a -2 still lands (net 23).
  3. THE KEY — the cap is per (observer, target, stat): a different stat, a
     different target, the reverse direction and a different observer are all
     untouched by a capped one.
  4. THE NEXT DAY — a new game day resets the allowance, and the past day's
     tally is pruned (the dict never grows).
  5. STRESS — a soul's own stress obeys the same two caps, per soul.
  6. THE ENTRY — through BOTH lanes the turn's `kind == 'stat'` entry reports,
     in `value`, the delta that LANDED after both clamps; a capped-out turn
     emits NO entry (and writes nothing); self-stress entries carry
     `self: True`, no target_id; a refused entry (ok False) carries value 0.
  7. THE BOUNDS — a score at its ceiling spends none of the day's allowance and
     reports the true move; a write that throws gives its reservation back.
  8. THE RAW WRITER — `_apply_stat` (handshake's feeding opinion) is untouched:
     still +/-5, no tally.

Runs on its OWN tiny Kuzu database (never the live world), under the job's
private dir when the runner sets one:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe feelings_cap_probe
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu                                  # noqa: E402
import dialogue_actions as dax               # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


# --------------------------------------------------------------------- the DB
_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
_tmp = tempfile.mkdtemp(prefix="feelcap_", dir=_work)
_db = kuzu.Database(os.path.join(_tmp, "fc"))
conn = kuzu.Connection(_db)
conn.execute("CREATE NODE TABLE Character (id STRING, name STRING, "
             "stress INT64, PRIMARY KEY (id))")
for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO"):
    conn.execute(f"CREATE REL TABLE {t} (FROM Character TO Character, "
                 "score INT64)")
conn.execute("CREATE NODE TABLE GameState (id STRING, current_date DATE, "
             "current_time INT64, PRIMARY KEY (id))")
conn.execute("CREATE (:GameState {id: 'game', current_date: date('1066-06-01'), "
             "current_time: 600})")
for cid, nm in (("a", "Godric"), ("b", "Bertha"), ("c", "Cuthbert")):
    conn.execute("CREATE (:Character {id: $i, name: $n, stress: 40})",
                 {"i": cid, "n": nm})

EDGES = {"opinion": "OPINION_OF", "trust": "TRUST_OF", "fear": "FEAR_OF",
         "attraction": "ATTRACTION_TO"}
for _stat_name, tbl in EDGES.items():
    for x, y in (("a", "b"), ("a", "c"), ("b", "a"), ("c", "a")):
        conn.execute(f"MATCH (x:Character {{id:$x}}), (y:Character {{id:$y}}) "
                     f"CREATE (x)-[:{tbl} {{score: 0}}]->(y)",
                     {"x": x, "y": y})


def score(stat, x, y):
    r = conn.execute(f"MATCH (x:Character {{id:$x}})-[e:{EDGES[stat]}]->"
                     f"(y:Character {{id:$y}}) RETURN e.score",
                     {"x": x, "y": y})
    return r.get_next()[0] if r.has_next() else None


def set_score(stat, x, y, v):
    conn.execute(f"MATCH (x:Character {{id:$x}})-[e:{EDGES[stat]}]->"
                 f"(y:Character {{id:$y}}) SET e.score = $v",
                 {"x": x, "y": y, "v": v})


def stress(cid):
    return conn.execute("MATCH (c:Character {id:$i}) RETURN c.stress",
                        {"i": cid}).get_next()[0]


def set_stress(cid, v):
    conn.execute("MATCH (c:Character {id:$i}) SET c.stress = $v",
                 {"i": cid, "v": v})


def set_day(n):
    """Move the world clock to game day n of June 1066 (the cap's 'day')."""
    conn.execute(f"MATCH (g:GameState) SET g.current_date = "
                 f"date('1066-06-{n:02d}'), g.current_time = 600")


def fresh_tally():
    dax._FEEL_DAY_NET.clear()


def feel(stat, x, y, d):
    return dax.apply_felt(conn, x, None if stat == "stress" else y, stat, d)


# ===========================================================================
# 1. The turn cap
# ===========================================================================
set_day(1)
fresh_tally()
check("1. the caps are the user's: 1 a turn, 25 a game day",
      dax.FEEL_TURN_CAP == 1 and dax.FEEL_DAY_CAP == 25)
check("1. a delta of 5 applies as 1",
      feel("opinion", "a", "b", 5) == (1, 1) and score("opinion", "a", "b") == 1)
check("1. a delta of -4 applies as -1",
      feel("opinion", "a", "b", -4) == (-1, 0) and score("opinion", "a", "b") == 0)
before = dict(dax._FEEL_DAY_NET)
check("1. a delta of 0 moves nothing and writes nothing",
      feel("opinion", "a", "b", 0) == (0, None)
      and score("opinion", "a", "b") == 0 and dax._FEEL_DAY_NET == before)
check("1. a junk delta is nothing, not a crash",
      feel("opinion", "a", "b", "lots") == (0, None))

# The rest pins a step of 2 (the clamp reads FEEL_TURN_CAP at call time), so
# the day-cap worked numbers below stay as they were written.
dax.FEEL_TURN_CAP = 2

# ===========================================================================
# 2. The day cap: thirteen +2 turns reach +25 and stop
# ===========================================================================
fresh_tally()
set_score("trust", "a", "b", 0)
landed = [feel("trust", "a", "b", 2)[0] for _ in range(14)]
check("2. twelve +2 turns apply 2 each (net 24)",
      landed[:12] == [2] * 12, landed)
check("2. the 13th applies 1 (net 25) and the 14th applies 0",
      landed[12] == 1 and landed[13] == 0, landed)
check("2. the DB holds exactly +25 (the 14th wrote nothing)",
      score("trust", "a", "b") == 25, score("trust", "a", "b"))
check("2. a capped-out call returns (0, None)",
      feel("trust", "a", "b", 2) == (0, None))
check("2. the cap is a NET: from +25 a -2 still lands (net 23)",
      feel("trust", "a", "b", -2)[0] == -2 and score("trust", "a", "b") == 23)
# and the negative side has its own 25
fresh_tally()
set_score("fear", "a", "b", 0)
landed = [feel("fear", "a", "b", -2)[0] for _ in range(14)]
check("2. the same in the other direction: twelve -2, then -1, then 0",
      landed == [-2] * 12 + [-1, 0] and score("fear", "a", "b") == -25, landed)

# ===========================================================================
# 3. The cap is per (observer, target, stat)
# ===========================================================================
fresh_tally()
set_score("trust", "a", "b", 0)
for _ in range(14):
    feel("trust", "a", "b", 2)
check("3. (a, b, trust) is capped out",
      feel("trust", "a", "b", 2)[0] == 0)
check("3. another STAT toward the same soul is untouched",
      feel("opinion", "a", "b", 2)[0] == 2
      and feel("fear", "a", "b", 2)[0] == 2
      and feel("attraction", "a", "b", 2)[0] == 2)
check("3. another TARGET for the same stat is untouched",
      feel("trust", "a", "c", 2)[0] == 2)
check("3. the REVERSE direction is untouched",
      feel("trust", "b", "a", 2)[0] == 2)
check("3. another OBSERVER toward the same target is untouched",
      feel("trust", "c", "a", 2)[0] == 2)

# ===========================================================================
# 4. The next game day resets
# ===========================================================================
set_day(2)
check("4. the next game day resets the allowance (+2 lands again)",
      feel("trust", "a", "b", 2)[0] == 2)
check("4. ...and the past day's tally was pruned",
      dax._FEEL_DAY_NET and all(k[0] == dax._feel_day(conn)
                                for k in dax._FEEL_DAY_NET),
      sorted(dax._FEEL_DAY_NET))
landed = [feel("trust", "a", "b", 2)[0] for _ in range(14)]
check("4. a fresh day allows a fresh 25 (2 landed above, 11 more +2, then 1, then 0)",
      landed[:11] == [2] * 11 and landed[11] == 1 and landed[12] == 0,
      landed)
fresh_tally()

# ===========================================================================
# 5. Stress obeys the same caps, per soul
# ===========================================================================
set_day(3)
fresh_tally()
set_stress("a", 40)
set_stress("b", 40)
check("5. stress: a delta of 5 applies as 2, -4 as -2",
      feel("stress", "a", None, 5) == (2, 42)
      and feel("stress", "a", None, -4) == (-2, 40))
fresh_tally()
landed = [feel("stress", "a", None, 2)[0] for _ in range(14)]
check("5. stress: twelve +2, then 1, then 0",
      landed == [2] * 12 + [1, 0], landed)
check("5. stress: the DB holds 40 + 25", stress("a") == 65, stress("a"))
check("5. stress: another soul is untouched",
      feel("stress", "b", None, 2) == (2, 42))
check("5. stress: from +25 a -2 still lands",
      feel("stress", "a", None, -2) == (-2, 63))
check("5. stress's key is (day, soul, 'self', 'stress')",
      any(k[1:] == ("a", "self", "stress") for k in dax._FEEL_DAY_NET))

# ===========================================================================
# 6. The entry the turn reports, through both lanes
# ===========================================================================
set_day(4)
fresh_tally()
for _stat_name in EDGES:
    set_score(_stat_name, "a", "b", 0)
set_stress("a", 40)
speaker = {"id": "a", "name": "Godric"}
menu = {"people": [{"id": "b", "label": "Bertha"}],
        "alias": {"c1": "b"}, "names": {"b": "Bertha"}}


def stat_entries(results):
    return [r for r in results if r.get("kind") == "stat"]


r1 = dax.execute_structured(conn, speaker, {"feelings": [
    {"toward": "c1", "stat": "opinion", "delta": 5},
    {"toward": "self", "stat": "stress", "delta": -4}]}, menu, tag="probe")
e = {r["verb"]: r for r in stat_entries(r1)}
check("6. structured: a delta of 5 reports value 2 and names its target by id",
      e["opinion"]["value"] == 2 and e["opinion"]["ok"]
      and e["opinion"]["target_id"] == "b" and e["opinion"]["target"] == "Bertha"
      and score("opinion", "a", "b") == 2)
check("6. structured: self stress reports value -2, verb 'stress', "
      "self True, no target_id",
      e["stress"]["value"] == -2 and e["stress"]["self"] is True
      and "target_id" not in e["stress"] and e["stress"]["target"] == ""
      and stress("a") == 38)
check("6. structured: the entry keeps its shape {verb,target,kind,ok,note,value}",
      all(k in e["opinion"] for k in ("verb", "target", "kind", "ok", "note",
                                      "value")))

# drive (a, b, opinion) to the cap through the STRUCTURED lane, one turn each
vals = []
for _ in range(14):
    rr = dax.execute_structured(conn, speaker, {"feelings": [
        {"toward": "c1", "stat": "opinion", "delta": 2}]}, menu, tag="probe")
    ent = [x for x in stat_entries(rr) if x["verb"] == "opinion"]
    vals.append(ent[0]["value"] if ent else None)
check("6. structured: after 2 landed above, 11 more +2 turns, the next reports "
      "value 1, and every capped-out turn after emits NO entry",
      vals[:11] == [2] * 11 and vals[11] == 1 and vals[12:] == [None, None],
      vals)
check("6. ...and the DB holds exactly +25", score("opinion", "a", "b") == 25,
      score("opinion", "a", "b"))

# the BRACKET lane
fresh_tally()
set_score("trust", "a", "b", 0)
present = {"Bertha": "b", "player": "p"}
rb = dax.execute_actions(conn, speaker, ["trust > Bertha > +5"], present)
eb = stat_entries(rb)
check("6. bracket: [trust > Bertha > +5] reports value 2 for target_id b",
      len(eb) == 1 and eb[0]["value"] == 2 and eb[0]["ok"]
      and eb[0]["target_id"] == "b" and score("trust", "a", "b") == 2)
rb = dax.execute_actions(conn, speaker, ["stress > -3"], present)
eb = stat_entries(rb)
check("6. bracket: [stress > -3] reports value -2 with self True",
      len(eb) == 1 and eb[0]["value"] == -2 and eb[0]["self"] is True
      and eb[0]["verb"] == "stress")
vals = []
for _ in range(14):
    rb = dax.execute_actions(conn, speaker, ["trust > Bertha > +2"], present)
    ent = stat_entries(rb)
    vals.append(ent[0]["value"] if ent else None)
check("6. bracket: 11 more +2 turns land, the next 1, then NO entry at all",
      vals[:11] == [2] * 11 and vals[11] == 1 and vals[12:] == [None, None],
      vals)
rb = dax.execute_actions(conn, speaker,
                         ["trust > Bertha > +2", "trust > Bertha > +2"], present)
check("6. bracket: a capped stat does not eat the turn's one move (no entries)",
      stat_entries(rb) == [])
fresh_tally()
rb = dax.execute_actions(conn, speaker,
                         ["opinion > Bertha > +2", "opinion > Bertha > +2"],
                         present)
eb = stat_entries(rb)
check("6. bracket: a second move of the same stat in a turn is refused, "
      "ok False and value 0",
      len(eb) == 2 and eb[0]["ok"] and eb[0]["value"] == 2
      and not eb[1]["ok"] and eb[1]["value"] == 0)
rb = dax.execute_actions(conn, speaker, ["fear > Nobody > +2"], present)
eb = stat_entries(rb)
check("6. bracket: a target who is not present is refused, ok False, value 0",
      len(eb) == 1 and not eb[0]["ok"] and eb[0]["value"] == 0)

# ===========================================================================
# 7. The bounds: a ceiling spends nothing; a throw gives the reservation back
# ===========================================================================
fresh_tally()
set_score("attraction", "a", "c", 99)
check("7. a score at 99 +2 moves 1 and reports 1",
      feel("attraction", "a", "c", 2) == (1, 100))
check("7. a score at the 100 ceiling moves nothing and spends none of the day",
      feel("attraction", "a", "c", 2) == (0, None)
      and dax._FEEL_DAY_NET[(dax._feel_day(conn), "a", "c", "attraction")] == 1)
set_stress("c", 0)
check("7. stress at 0 +(-2) moves nothing, spends nothing, writes nothing",
      feel("stress", "c", None, -2) == (0, None) and stress("c") == 0
      and not any(k[1] == "c" and k[3] == "stress" and v
                  for k, v in dax._FEEL_DAY_NET.items()))

fresh_tally()
_real_write = dax._write_stat


def _boom(*a, **k):
    raise RuntimeError("write failed")


dax._write_stat = _boom
try:
    raised = False
    try:
        feel("opinion", "a", "c", 2)
    except RuntimeError:
        raised = True
finally:
    dax._write_stat = _real_write
check("7. a write that throws raises, and gives the day's reservation back",
      raised and not any(v for v in dax._FEEL_DAY_NET.values()),
      dict(dax._FEEL_DAY_NET))

# the entry for a throwing write is a refused one (ok False, value 0), not a crash
dax._write_stat = _boom
try:
    rt = dax.execute_actions(conn, speaker, ["opinion > Bertha > +2"], present)
finally:
    dax._write_stat = _real_write
et = stat_entries(rt)
check("7. a throwing write becomes an ok False entry with value 0",
      len(et) == 1 and not et[0]["ok"] and et[0]["value"] == 0
      and et[0]["note"].startswith("err:"))

# ===========================================================================
# 8. The raw writer is untouched
# ===========================================================================
fresh_tally()
_f0 = score("fear", "a", "b")
check("8. _apply_stat still moves up to 5 (a 9 is cut to 5) and returns the "
      "new value",
      dax._apply_stat(conn, "a", "b", "fear", 5) == _f0 + 5
      and dax._apply_stat(conn, "a", "b", "fear", 9) == _f0 + 10
      and score("fear", "a", "b") == _f0 + 10)
check("8. ...and never touches the day's tally", not dax._FEEL_DAY_NET,
      dict(dax._FEEL_DAY_NET))

# ===========================================================================
# 9. The close obeys the day too (user, 10-05: "make sure the referee can't
#    go over the daily cap") - reserve_day_allowance, no per-turn clamp
# ===========================================================================
fresh_tally()
check("9. a writer at the close may spend more than 2 at once (14 of 14)",
      dax.reserve_day_allowance(conn, "c", None, "stress", 14) == 14)
check("9. ...but only what is left of the day: 14 more asks, 11 allowed",
      dax.reserve_day_allowance(conn, "c", None, "stress", 14) == 11)
check("9. ...and then nothing", dax.reserve_day_allowance(
      conn, "c", None, "stress", 3) == 0)
fresh_tally()
for _ in range(12):
    feel("attraction", "a", "b", 2)
check("9. a date's stake after twelve +2 turns gets only the last 1",
      dax.reserve_day_allowance(conn, "a", "b", "attraction", 10) == 1)
check("9. the close shares the turns' key (one tally, not two)",
      dax._FEEL_DAY_NET.get((dax._feel_day(conn), "a", "b", "attraction"))
      == 25, dict(dax._FEEL_DAY_NET))
_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "reckoning.py"), encoding="utf-8").read()
check("9. reckoning spends a date's stake and its own stress through it",
      _src.count("reserve_day_allowance(") >= 2)

# ===========================================================================
# 10. bf1107b P5 (user 11-05: "I don't get the asked section?" - a letter's
#     attraction already at 100 read as a cap): apply_felt_detail says WHY a
#     move fell short; apply_felt keeps its 2-tuple
# ===========================================================================
def detail(d, cap=None):
    return dax.apply_felt_detail(conn, "a", "b", "attraction", d, turn_cap=cap)


fresh_tally()
set_score("attraction", "a", "b", 100)
check("10. a score at its height moves 0, and says 'bound'",
      detail(1) == (0, None, "bound"), detail(1))
check("10. ...apply_felt itself still answers the 2-tuple (0, None)",
      feel("attraction", "a", "b", 1) == (0, None))
set_score("attraction", "a", "b", -100)
check("10. a score at its depth says 'bound' too", detail(-1) == (0, None, "bound"))
set_score("attraction", "a", "b", 99)
fresh_tally()
check("10. a move cut short by the bound lands its part and says 'bound'",
      detail(2) == (1, 100, "bound"), detail(2))
fresh_tally()
set_score("attraction", "a", "b", 0)
for _ in range(13):
    detail(2)
check("10. the day's allowance spent says 'day_cap' (not 'bound')",
      detail(2) == (0, None, "day_cap"), detail(2))
fresh_tally()
set_score("attraction", "a", "b", 0)
check("10. a whole move says nothing held it", detail(-1) == (-1, -1, None))
check("10. a letter's +5 at its cap of 3 says 'turn_cap'",
      detail(5, cap=3) == (3, 2, "turn_cap"), detail(5, cap=3))
_pe = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "post_engine.py"), encoding="utf-8").read()
check("10. the letter path records the why through the detail door",
      "apply_felt_detail(" in _pe and 'mv["why"] = why' in _pe)

# ===========================================================================
# Results summary
# ===========================================================================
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
