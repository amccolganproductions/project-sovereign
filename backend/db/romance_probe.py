"""
The romance arc — dates, verdicts, and the stakes that replace the referee.

Deterministic, no LLM (the courtship chronicler is deleted). Pins:

  1. GATES — begin_arc refuses the player, minors, close kin, existing
     lovers, and a second arc per soul; grants an honest pair; flags an
     affair when a marriage stands in the way.
  2. THE PULL — date_due surfaces a due arc; defer_date pushes it back.
  3. THE DRESSING — date_open hands each soul their OWN directive (courter
     proactive, courtee weighing), marks the fourth date last.
  4. THE CLOSE - close_date asks no model: too-short meetings do not count;
     no act on a non-final date is 'undecided' (next date 1-2 days out); an
     ACCEPTED be_intimate / lie_together (sess.bed_rolled_with, or a shared
     intimate hold) on ANY date culminates as lovers through lovers.bind,
     consummating once unless the scene already rolled; the LAST date with no
     act is answered by the keyed courtship_accept_p law (lovers or rebuffed
     + stress); the closing line is a fixed table keyed by outcome and by the
     net opinion the pair moved.
  5. THE STAKES — force_edges through reckoning.score_and_apply ADD the
     date's designed opinion/attraction numbers to whatever the talk itself
     moved turn by turn (the referee settles no feeling since 2026-10-05, so
     nothing is replaced or walked back); a mixed date forces ZERO and adds
     nothing; non-forced axes are untouched by the close; a verdict's own
     `deltas` never stack on a forced axis.
  6. THE EAR — a whispered line surfaces to the room masked, never verbatim.

Run with the game server STOPPED, on a world COPY (probe wrapper convention):
    SOVEREIGN_WORLD_DIR=<copy> backend\\.venv\\Scripts\\python.exe backend\\db\\romance_probe.py
Bare runs use the legacy in-tree world and clean up after themselves.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db import romance_engine as re_  # noqa: E402
from db import reckoning as rk  # noqa: E402
from db.ages import ROMANCE_MIN  # noqa: E402
from parley_session import NpcParley  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))

db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

PASSED, FAILED = [], []
CREATED_ARCS, CREATED_EDGES = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else f"FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def edge_score(table, a, b):
    r = rows(f"MATCH (x:Character {{id: $a}})-[e:{table}]->(y:Character {{id: $b}}) "
             f"RETURN e.score", {"a": a, "b": b})
    return r[0][0] if r else None


def set_edge(table, a, b, score):
    if edge_score(table, a, b) is None:
        rows(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
             f"CREATE (x)-[:{table} {{score: $s}}]->(y)", {"a": a, "b": b, "s": score})
        CREATED_EDGES.append((table, a, b))
    else:
        rows(f"MATCH (x:Character {{id: $a}})-[e:{table}]->(y:Character {{id: $b}}) "
             f"SET e.score = $s", {"a": a, "b": b, "s": score})


def stress_of(cid):
    return rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)",
                {"id": cid})[0][0]


# ---------------------------------------------------------------------------
# Cast: adults of one fort, plus the player and a child from anywhere.
# ---------------------------------------------------------------------------
from db.drama_probe import pick_fort  # noqa: E402

fort, staff = pick_fort(conn)
assert fort, "no staffed fort with plan rooms found"
now_min = de.now_abs(conn)
roster = de._load_roster(conn, fort)
adults = [m for m in roster if m["age"] >= ROMANCE_MIN]
assert len(adults) >= 6, f"fort {fort} holds too few adults ({len(adults)})"
print(f"[probe] fort {fort}: {len(adults)} adults, now_min {now_min}")

player = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.name")
player = {"cid": player[0][0], "name": player[0][1]} if player else None
child = rows("MATCH (c:Character) WHERE c.dob IS NOT NULL AND NOT 'Player' IN c.roles "
             "RETURN c.id, c.name, c.dob ORDER BY c.dob DESC LIMIT 1")
child = ({"cid": child[0][0], "name": child[0][1]}
         if child and re_._age_of(conn, child[0][2], now_min) < ROMANCE_MIN else None)

married = rows("MATCH (a:Character)-[:MARRIED_TO]-(s:Character) "
               "WHERE NOT 'Player' IN a.roles AND NOT 'Player' IN s.roles "
               "AND coalesce(a.is_dead, false) = false "
               "RETURN DISTINCT a.id, a.name ORDER BY a.id")
married_ids = {r[0] for r in married}


def free_pair(exclude=()):
    """Two unmarried, unrelated, arc-free adults (courtship, not affair)."""
    pool = [m for m in adults
            if m["cid"] not in married_ids and m["cid"] not in exclude
            and not m["is_placeholder"]]
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            arc = re_.begin_arc(conn, fort, {"cid": a["cid"], "name": a["name"]},
                                {"cid": b["cid"], "name": b["name"]}, now_min)
            if arc:
                CREATED_ARCS.append(arc)
                return a, b, arc
    return None, None, None


def teardown_arc(arc_id):
    rows("MATCH (e:EventNode {id: $id}) DELETE e", {"id": arc_id})


# ---------------------------------------------------------------------------
# 1. Gates
# ---------------------------------------------------------------------------
a, b, arc_id = free_pair()
check("an honest pair may begin an arc", arc_id is not None)
arc = re_.arc_for_pair(conn, a["cid"], b["cid"])
check("the arc is findable from either direction",
      arc is not None and re_.arc_for_pair(conn, b["cid"], a["cid"]) is not None)
check("an honest courtship is no affair", arc and not arc["detail"]["affair"])

if player:
    check("the player is refused (their courting is their own parley)",
          re_.begin_arc(conn, fort, player,
                        {"cid": a["cid"], "name": a["name"]}, now_min) is None)
if child:
    other = next(m for m in adults if m["cid"] not in (a["cid"], b["cid"]))
    check("a child is refused, either side",
          re_.begin_arc(conn, fort, {"cid": other["cid"], "name": other["name"]},
                        child, now_min) is None)

c2 = next((m for m in adults if m["cid"] not in (a["cid"], b["cid"])
           and m["cid"] not in married_ids), None)
if c2:
    check("one heart courts one at a time",
          re_.begin_arc(conn, fort, {"cid": a["cid"], "name": a["name"]},
                        {"cid": c2["cid"], "name": c2["name"]}, now_min) is None)
    check("...and the courted are spoken for too",
          re_.begin_arc(conn, fort, {"cid": c2["cid"], "name": c2["name"]},
                        {"cid": b["cid"], "name": b["name"]}, now_min) is None)

if married:
    lover = next((m for m in adults
                  if m["cid"] not in married_ids
                  and m["cid"] not in (a["cid"], b["cid"])
                  and (not c2 or m["cid"] != c2["cid"])), None)
    spouse_side = next((m for m in adults if m["cid"] in married_ids
                        and m["cid"] not in (a["cid"], b["cid"])), None)
    if lover and spouse_side:
        aff = re_.begin_arc(conn, fort,
                            {"cid": spouse_side["cid"], "name": spouse_side["name"]},
                            {"cid": lover["cid"], "name": lover["name"]}, now_min)
        if aff:
            CREATED_ARCS.append(aff)
            aff_arc = re_.arc_for_pair(conn, spouse_side["cid"], lover["cid"])
            check("a marriage in the way makes it an AFFAIR",
                  aff_arc and aff_arc["detail"]["affair"] is True)
            teardown_arc(aff)

# lovers are refused an arc
pair2 = [m for m in adults if m["cid"] not in (a["cid"], b["cid"])
         and (not c2 or m["cid"] != c2["cid"])][:2]
if len(pair2) == 2:
    rows("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
         "CREATE (x)-[:IS_LOVER]->(y)",
         {"a": pair2[0]["cid"], "b": pair2[1]["cid"]})
    check("lovers already: nothing to court",
          re_.begin_arc(conn, fort,
                        {"cid": pair2[0]["cid"], "name": pair2[0]["name"]},
                        {"cid": pair2[1]["cid"], "name": pair2[1]["name"]},
                        now_min) is None)
    rows("MATCH (x:Character {id: $a})-[r:IS_LOVER]->(y:Character {id: $b}) DELETE r",
         {"a": pair2[0]["cid"], "b": pair2[1]["cid"]})

# ---------------------------------------------------------------------------
# 2. The pull
# ---------------------------------------------------------------------------
due = re_.date_due(conn, fort, now_min)
check("a fresh arc's first date is due at once",
      due is not None and due["id"] == arc_id)
re_.defer_date(conn, due, now_min, 360)
# Arc-scoped: a PLAYED world copy may carry its own live arcs with dates
# already due (this one had three) — deferring OURS must silence OURS.
_after = re_.date_due(conn, fort, now_min)
check("deferred, it stops asking",
      _after is None or _after["id"] != arc_id)
check("...until the hour comes",
      re_.date_due(conn, fort, now_min + 361) is not None)
re_.defer_date(conn, due, now_min, 0)

# ---------------------------------------------------------------------------
# 3. The dressing
# ---------------------------------------------------------------------------
date = re_.date_open(conn, {"cid": a["cid"], "name": a["name"]},
                     {"cid": b["cid"], "name": b["name"]}, now_min)
check("a scene between the pair is a DATE", date is not None)
check("it is the first of at most four", date and date["n"] == 1 and not date["last"])
d_c = (date or {}).get("directives", {}).get(a["cid"], "")
d_e = (date or {}).get("directives", {}).get(b["cid"], "")
check("the courter is told to PRESS THE SUIT (10-06: 'MOVE' was read as walking)", "PRESS YOUR SUIT" in d_c and "WHAT THIS MEETING IS FOR" in d_c)
check("the courtee is told to WEIGH", "WEIGH IT AS YOURSELF" in d_e)
check("the two are told different things", d_c != d_e and d_c and d_e)
check("a stranger pair's scene is NOT a date",
      re_.date_open(conn, {"cid": pair2[0]["cid"], "name": pair2[0]["name"]},
                    {"cid": pair2[1]["cid"], "name": pair2[1]["name"]},
                    now_min) is None if len(pair2) == 2 else True)
# A date in progress is not due (10-06): dressing the scene holds the arc for
# as long as the scene may last, so date_due stops handing it back to the
# pump's date lane every pulse of the date.
from db.npc_scene import SCENE_MAX_MIN  # noqa: E402
_held = re_.arc_for_pair(conn, a["cid"], b["cid"])
check("a date in progress holds its arc past the scene's own hard stop",
      _held["detail"]["next_date_min"] >= now_min + SCENE_MAX_MIN)
_after_open = re_.date_due(conn, fort, now_min)
check("...so date_due does not hand the live date back",
      _after_open is None or _after_open["id"] != arc_id)
re_.defer_date(conn, _held, now_min, 0)   # the hour comes round for section 4

# ---------------------------------------------------------------------------
# 4. The close — no referee. The pair's own acts answer; every branch walked.
# ---------------------------------------------------------------------------
consummations = []
binds = []


def _fake_consummate(conn_, x, y, key):
    consummations.append((x, y, key))
    return None


import db.lifecycle_engine as lc  # noqa: E402
from db import lovers as _lovers_p  # noqa: E402
from db import handshake as _hs_p  # noqa: E402
_real_consummate = lc.consummate
lc.consummate = _fake_consummate
_real_bind = _lovers_p.bind


def _spy_bind(conn_, x, y):
    binds.append((x, y))
    return _real_bind(conn_, x, y)


_lovers_p.bind = _spy_bind
_real_iip = _hs_p.is_intimate_pair
_hs_p.is_intimate_pair = lambda x, y: False     # no shared hold unless a check says so
_real_h01, _real_acc = re_.h01, re_.courtship_accept_p
_no_llm = os.environ.pop("SOVEREIGN_NO_LLM", None)

check("the courtship chronicler is gone (no model call, no prompt)",
      not hasattr(re_, "_verdict_llm") and not hasattr(re_, "_verdict_fallback")
      and not hasattr(re_, "_WENT_EDGES"))


def _sess(x, y, lines=8, accepted=False):
    s = NpcParley([x["cid"], y["cid"]])
    for i in range(lines):
        s.history.append((x["name"] if i % 2 == 0 else y["name"], f"line {i}"))
    if accepted:
        s.bed_rolled_with.add(y["cid"])    # what handshake settle records
    return s


def _open(x, y, at=None):
    return re_.date_open(conn, {"cid": x["cid"], "name": x["name"]},
                         {"cid": y["cid"], "name": y["name"]},
                         now_min if at is None else at)


def run_close(accepted=False, lines=8):
    # The previous close paced the next date out; the probe plays the hour
    # forward by re-arming (dev/romance/start semantics).
    arc_o = re_.arc_for_pair(conn, a["cid"], b["cid"])
    if arc_o:
        re_.defer_date(conn, arc_o, now_min, 0)
    d = _open(a, b)
    return d, re_.close_date(conn, None, d, _sess(a, b, lines, accepted), now_min)


# too short to count
d0 = _open(a, b)
sess_short = NpcParley([a["cid"], b["cid"]])
sess_short.history.append((a["name"], "Oh — you."))
res0 = re_.close_date(conn, None, d0, sess_short, now_min)
arc_now = re_.arc_for_pair(conn, a["cid"], b["cid"])
check("a meeting that never happened is not a date",
      res0 is None and arc_now["detail"]["dates"] == 0)
check("...and the arc merely waits a few hours",
      arc_now["detail"]["next_date_min"] == now_min + re_.DATE_RETRY_MIN)

# a non-final date with no act of two bodies: undecided, another date
d1, res1 = run_close()
arc_now = re_.arc_for_pair(conn, a["cid"], b["cid"])
check("no act on a non-final date: undecided, the date counts, the arc stays",
      res1 and res1["choice"] == "undecided" and arc_now["state"] == "active"
      and arc_now["detail"]["dates"] == 1 and not d1["last"])
gap = arc_now["detail"]["next_date_min"] - now_min
check("the next date comes in one to two days",
      re_.DATE_GAP_MIN[0] <= gap <= re_.DATE_GAP_MIN[1], f"gap {gap}")
check("...no lovers made, nothing consummated, no force_edges",
      not binds and not consummations and "force_edges" not in res1)
check("the ending is the fixed narration for (undecided, flat)",
      res1["narration"] == re_._CLOSING_LINES[("undecided", "flat")])
check("an off-schedule meeting between the pair is NOT a date "
      "(no four-dates-in-an-afternoon)", _open(a, b) is None)

# the closing line follows the feelings the pair moved over the date
check("closing_line: warm / cold / flat by net opinion moved",
      re_.closing_line("undecided", re_.MOOD_WARM)
      == re_._CLOSING_LINES[("undecided", "warm")]
      and re_.closing_line("rebuffed", re_.MOOD_COLD)
      == re_._CLOSING_LINES[("rebuffed", "cold")]
      and re_.closing_line("lovers", 0) == re_._CLOSING_LINES[("lovers", "flat")])
arc_o = re_.arc_for_pair(conn, a["cid"], b["cid"])
re_.defer_date(conn, arc_o, now_min, 0)
d2 = _open(a, b)
check("date_open stamps the pair's opinion as the date opens",
      isinstance(d2.get("mood0"), int))
# the feeling the date stamped (a stored edge, else the traits' baseline): a rise is measured from THAT
_o_ab = int(re_.feel_between(conn, a["cid"], b["cid"])["opinion"])
set_edge("OPINION_OF", a["cid"], b["cid"], _o_ab + 10)      # their own feelings acts
res2 = re_.close_date(conn, None, d2, _sess(a, b), now_min)
check("a date whose feelings rose reads WARM in its closing line",
      res2["narration"] == re_._CLOSING_LINES[("undecided", "warm")],
      res2["narration"])
set_edge("OPINION_OF", a["cid"], b["cid"], _o_ab)

# an ACCEPTED intimate act on a non-final date (the bed referee rolled it
# mid-scene): lovers by lovers.bind, the dice not rolled twice
s_before = stress_of(a["cid"])
a2, b2, arc2 = free_pair(exclude={a["cid"], b["cid"]})
if arc2:
    d4 = _open(a2, b2)
    if d4["last"]:
        print("[probe] pair 2 opened on its last date; the any-date check is skipped")
    else:
        res4 = re_.close_date(conn, None, d4, _sess(a2, b2, accepted=True), now_min)
        check("an accepted be_intimate / lie_together on ANY date culminates as lovers",
              res4["choice"] == "sex" and res4["outcome"] == "lovers"
              and bool(rows("MATCH (x:Character {id: $a})-[r:IS_LOVER]-(y:Character {id: $b}) "
                            "RETURN r LIMIT 1", {"a": a2["cid"], "b": b2["cid"]})))
        check("...made by lovers.bind directly, once",
              binds == [(a2["cid"], b2["cid"])], str(binds))
        check("...and the mid-scene roll spends the close's (the dice speak once a night)",
              not consummations)
        arc_row = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": arc2})
        check("...the arc culminates as lovers",
              arc_row[0][0] == "culminated" and "lovers" in arc_row[0][1])
        check("...with the fixed 'lovers' closing line",
              res4["narration"] in {v for k, v in re_._CLOSING_LINES.items()
                                    if k[0] == "lovers"})
    rows("MATCH (x:Character {id: $a})-[r:IS_LOVER]->(y:Character {id: $b}) DELETE r",
         {"a": a2["cid"], "b": b2["cid"]})
    rows("MATCH (x:Character {id: $b})-[r:IS_LOVER]->(y:Character {id: $a}) DELETE r",
         {"a": a2["cid"], "b": b2["cid"]})
    teardown_arc(arc2)

# a shared intimate hold at the close (no roll recorded): lovers AND the close rolls once
binds.clear()
a3, b3, arc3 = free_pair(exclude={a["cid"], b["cid"], a2["cid"], b2["cid"]})
if arc3:
    d5 = _open(a3, b3)
    if not d5["last"]:
        _hs_p.is_intimate_pair = lambda x, y: True
        re_.close_date(conn, None, d5, _sess(a3, b3), now_min)
        _hs_p.is_intimate_pair = lambda x, y: False
        check("a scene closed on a shared intimate hold culminates and the close consummates ONCE",
              len(consummations) == 1 and consummations[0][2].startswith("romance|")
              and binds == [(a3["cid"], b3["cid"])])
    rows("MATCH (x:Character {id: $a})-[r:IS_LOVER]->(y:Character {id: $b}) DELETE r",
         {"a": a3["cid"], "b": b3["cid"]})
    rows("MATCH (x:Character {id: $b})-[r:IS_LOVER]->(y:Character {id: $a}) DELETE r",
         {"a": a3["cid"], "b": b3["cid"]})
    teardown_arc(arc3)

# the LAST date with no act: the one keyed acceptance law answers, both ways
for _label, _h, _want in (("under the law -> lovers", 0.0, "sex"),
                          ("over the law -> rebuffed", 0.99, "decline")):
    consummations.clear()
    binds.clear()
    a4, b4, arc4 = free_pair(exclude={a["cid"], b["cid"]})
    if not arc4:
        continue
    arc_o = re_.arc_for_pair(conn, a4["cid"], b4["cid"])
    arc_o["detail"]["dates"] = 3
    re_._save_detail(conn, arc_o)
    d6 = _open(a4, b4)
    check("the fourth date is marked LAST", d6["n"] == 4 and d6["last"])
    check("...and its courtee directive says so",
          "know your own mind" in d6["directives"][b4["cid"]])
    re_.h01 = lambda key, _v=_h: _v
    re_.courtship_accept_p = lambda att: 0.5
    s_b = stress_of(a4["cid"])
    res6 = re_.close_date(conn, None, d6, _sess(a4, b4), now_min)
    re_.h01, re_.courtship_accept_p = _real_h01, _real_acc
    check(f"last date, no act, keyed law {_label}", res6["choice"] == _want, str(res6))
    arc_row = rows("MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": arc4})
    check("...and the arc is over either way", arc_row[0][0] == "culminated")
    if _want == "sex":
        check("...bind called, the close consummates once",
              binds == [(a4["cid"], b4["cid"])] and len(consummations) == 1)
    else:
        check("...no bind, no consummation, the courter pays the rebuff in stress",
              not binds and not consummations
              and stress_of(a4["cid"]) == min(100, s_b + re_.REBUFF_STRESS))
    rows("MATCH (x:Character {id: $a})-[r:IS_LOVER]->(y:Character {id: $b}) DELETE r",
         {"a": a4["cid"], "b": b4["cid"]})
    rows("MATCH (x:Character {id: $b})-[r:IS_LOVER]->(y:Character {id: $a}) DELETE r",
         {"a": a4["cid"], "b": b4["cid"]})
    teardown_arc(arc4)

teardown_arc(arc_id)
lc.consummate = _real_consummate
_lovers_p.bind = _real_bind
_hs_p.is_intimate_pair = _real_iip
if _no_llm:
    os.environ["SOVEREIGN_NO_LLM"] = _no_llm

# ---------------------------------------------------------------------------
# 5. The stakes, through the reckoning: ADDED to what the talk moved.
# ---------------------------------------------------------------------------
participants = [{"id": a["cid"], "name": a["name"], "is_player": False},
                {"id": b["cid"], "name": b["name"], "is_player": False}]
set_edge("OPINION_OF", a["cid"], b["cid"], 3)     # the talk's own turn-by-turn move
set_edge("ATTRACTION_TO", a["cid"], b["cid"], 0)
brackets = {(a["cid"], b["cid"], "opinion"): 3}   # the old provisional sums: ignored
force = {(a["cid"], b["cid"], "opinion"): 12,
         (a["cid"], b["cid"], "attraction"): 10}
rk.score_and_apply(conn, {}, participants, brackets, force)
check("a forced opinion is ADDED to the talk's own move (3 + 12 = 15)",
      edge_score("OPINION_OF", a["cid"], b["cid"]) == 15)
check("forced attraction lands even where the talk never went (0 + 10)",
      edge_score("ATTRACTION_TO", a["cid"], b["cid"]) == 10)

set_edge("OPINION_OF", a["cid"], b["cid"], 5)
rk.score_and_apply(conn, {}, participants,
                   {(a["cid"], b["cid"], "opinion"): 5},
                   {(a["cid"], b["cid"], "opinion"): 0})
check("a forced ZERO adds nothing and walks NOTHING back (the talk's 5 stands)",
      edge_score("OPINION_OF", a["cid"], b["cid"]) == 5)

set_edge("TRUST_OF", a["cid"], b["cid"], 4)   # the talk's own move on a non-forced axis
rk.score_and_apply(conn, {},
                   participants, {(a["cid"], b["cid"], "trust"): 4},
                   {(a["cid"], b["cid"], "opinion"): 12})
check("non-forced axes are untouched by the close (trust stays at the talk's 4)",
      edge_score("TRUST_OF", a["cid"], b["cid"]) == 4)

# a verdict's delta on a forced axis is nothing: only the date's stake moves it
# (a fresh day's allowance: the stakes above already spent 24 of this pair's
# opinion for the day, and the close obeys the day's cap since 10-05)
set_edge("OPINION_OF", a["cid"], b["cid"], 0)
import dialogue_actions as _da_rp
_da_rp._FEEL_DAY_NET.clear()
rk.score_and_apply(conn, {"deltas": [{"observer": a["name"], "target": b["name"],
                                      "opinion": 25}]},
                   participants, {}, {(a["cid"], b["cid"], "opinion"): 12})
check("a verdict's delta never stacks on the date's stake (0 + 12, not +25)",
      edge_score("OPINION_OF", a["cid"], b["cid"]) == 12)

# ---------------------------------------------------------------------------
# 6. The ear — whispered lines surface masked.
# ---------------------------------------------------------------------------
from db import npc_scene  # noqa: E402

_prev_scene = npc_scene._scene
npc_scene._scene = {"room": "probe_room", "fort": fort,
                    "a": {"cid": a["cid"], "name": a["name"]},
                    "b": {"cid": b["cid"], "name": b["name"]},
                    "lines": ["Fine weather.", "Come closer, then."],
                    "line_low": [False, True]}
# The room reads the LIVE SCENE, not a copy left in the ambient channel.
rec = npc_scene.room_exchange("probe_room")
npc_scene._scene = _prev_scene
check("the scene surfaces to the room's ear", rec is not None)
check("a plain line carries verbatim", rec and rec["lines"][0] == "Fine weather.")
check("a whispered line is masked from the room",
      rec and "too low to catch" in rec["lines"][1])

# ---------------------------------------------------------------------------
# Cleanup: edges the probe minted, arcs it left behind.
# ---------------------------------------------------------------------------
for arc_left in CREATED_ARCS:
    rows("MATCH (e:EventNode {id: $id}) DELETE e", {"id": arc_left})
for table, x, y in CREATED_EDGES:
    rows(f"MATCH (p:Character {{id: $a}})-[r:{table}]->(q:Character {{id: $b}}) DELETE r",
         {"a": x, "b": y})
de._recent_chats["chats"] = [c for c in (de._recent_chats.get("chats") or [])
                             if c.get("room") != "probe_room"]

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
