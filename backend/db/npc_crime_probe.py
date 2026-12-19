"""
NPC crime probe - the will to do wrong (Crimes & Punishment C2b).

THE LAWS THIS PINS (the user, 2026-10-10: "NPCs need parity ... they
effectively should have the same freedom as players in the idle engine")
------------------------------------------------------------------------------
  G  THE GATE   `steal`, `strike`, `pick_lock` are in INTENTS (the gate under
     the decision silently demotes any unlisted intent to brood - it once
     ate a whole epic, and the probe that "verified the full flow" called
     _execute directly and never crossed it). The probe drives the REAL
     decision path: _decide_llm with a fake model that returns the intent,
     then _execute on what it decided.
  O  THE OFFER  ctx["crime_choices"] (idle_engine._crime_offers) names a wrong
     only to a GROWN soul with the OPENING and the NATURE for it:
       steal      a mark beside her (awake or asleep; not her spouse, her
                  betrothed or her child; grown; a purse with coin in it;
                  never the lord) AND hidden Thief / Greedy / Deceitful, or a
                  destitute purse;
       strike     a quarry beside her (a grudge, a rival, an opinion of -40
                  or worse) AND Wrathful / Vengeful, or a Drunkard who is
                  Drunk now;
       pick_lock  a locked door beside her she holds no key to AND Thief /
                  Deceitful / Greedy.
     Never a child; never the player; no mark -> no steal; no locked door ->
     no pick_lock. The prompt's menu names a wrong only when it is offered.
  X  THE ACT    steal moves coin through crime_actions.pickpocket and records
     a THEFT deed (the mark the victim; a catch's witnesses). strike ends the
     holds, costs the struck soul stress (the strike bracket's own helpers,
     contact_engine.strike_holds / strike_stress) and records an ASSAULT
     deed seen by the room's awake eyes. pick_lock records HOUSEBREAK on
     success. A soul it is not on offer to (or who is held) broods.
  M  MURDER     crime_actions.murder / attempt_murder are safe for an NPC
     actor: no player-journal lines; the lord is beyond a soul's blade; the
     PLAYER's own path still writes his lines.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_crime_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import crime_actions as ca          # noqa: E402
from db import contact_engine as ce         # noqa: E402
from db import door_locks as dl             # noqa: E402
from db import drama_engine as de           # noqa: E402
from db import idle_engine as ie            # noqa: E402
from db import idle_render                  # noqa: E402
from db import name_knowledge as nk         # noqa: E402
from db import sneak_state                  # noqa: E402
from db import temp_traits_engine as tte    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ===========================================================================
# G - the gate (static)
# ===========================================================================
check("G1 steal / strike / pick_lock are decidable intents (INTENTS)",
      all(i in ie.INTENTS for i in ("steal", "strike", "pick_lock")))
check("G2 CRIME_INTENTS names exactly the three",
      tuple(ie.CRIME_INTENTS) == ("steal", "strike", "pick_lock"))
check("G3 no alias steals another intent's name",
      all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))
check("G4 the aliases resolve to the wrongs",
      ie.normalize_intent("Pickpocket") == "steal"
      and ie.normalize_intent("pick a lock") == "pick_lock"
      and ie.normalize_intent("Strike") == "strike")
check("G5 each wrong holds a soul an hour (OCCUPY_MIN)",
      all(ie.OCCUPY_MIN.get(i) for i in ie.CRIME_INTENTS))
check("G6 the shared static prefix never names them - they ride the per-soul "
      "choices",
      not any(f"- {i}:" in ie.IDLE_STATIC_RULES for i in ie.CRIME_INTENTS))
_main_src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
                 encoding="utf-8").read()
check("G7 the player's side never reads crime_choices (it is the idle "
      "menu's, never the lord's)", "crime_choices" not in _main_src)

# ===========================================================================
# The stage
# ===========================================================================
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 80")]
assert len(souls) >= 14, "the world needs fourteen souls"
(A, A_n), (M, M_n), (B, B_n), (Q, Q_n), (S, S_n), (C, C_n), (K, K_n), \
    (V, V_n), (V2, V2_n), (V3, V3_n), (N, N_n) = souls[:11]
POOL = [s[0] for s in souls]
print(f"actor {A_n}; mark {M_n}; bystander {B_n}; quarry {Q_n}")

from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
room_ids = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "RETURN r.id ORDER BY r.id", {"s": keep_id})]
ROOM2 = next((r for r in room_ids if r != ROOM), None)
ROOM3 = next((r for r in room_ids if r not in (ROOM, ROOM2)), None)
check("stage: three rooms in the keep", bool(ROOM and ROOM2 and ROOM3),
      f"{ROOM} {ROOM2} {ROOM3}")

NOW = de.now_abs(conn)
TODAY, _tm = de.game_clock(conn)


def _years_ago(years):
    try:
        return TODAY.replace(year=TODAY.year - years)
    except ValueError:           # a 29 February
        return TODAY.replace(year=TODAY.year - years, day=28)


# -- stage helpers ----------------------------------------------------------
def set_traits(cid, vis=(), hid=()):
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
                 "c.hidden_traits = $h", {"id": cid, "v": list(vis),
                                          "h": list(hid)})


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g",
                 {"id": cid, "g": int(g)})


def gold_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)",
                    {"id": cid})[0][0])


def set_age(cid, years):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": cid, "d": _years_ago(years)})


def set_stress(cid, v):
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s",
                 {"id": cid, "s": int(v)})


def stress_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN "
                    "coalesce(c.stress, 0)", {"id": cid})[0][0])


def set_opinion(a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                 "(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


def clean_kin(cid):
    """Cut every marriage, betrothal and parent edge of one soul (both
    directions, each its own directed delete - Kuzu refuses undirected)."""
    for q in ("MATCH (x:Character {id: $a})-[r:MARRIED_TO]->(y:Character) "
              "DELETE r",
              "MATCH (y:Character)-[r:MARRIED_TO]->(x:Character {id: $a}) "
              "DELETE r",
              "MATCH (x:Character {id: $a})-[r:BETROTHED_TO]->(y:Character) "
              "DELETE r",
              "MATCH (y:Character)-[r:BETROTHED_TO]->(x:Character {id: $a}) "
              "DELETE r",
              "MATCH (x:Character {id: $a})-[r:IS_CHILD_OF]->(y:Character) "
              "DELETE r",
              "MATCH (y:Character)-[r:IS_CHILD_OF]->(x:Character {id: $a}) "
              "DELETE r",
              "MATCH (x:Character {id: $a})-[r:IS_PARENT_OF]->(y:Character) "
              "DELETE r",
              "MATCH (y:Character)-[r:IS_PARENT_OF]->(x:Character {id: $a}) "
              "DELETE r",
              "MATCH (x:Character {id: $a})-[r:IS_RIVAL]->(y:Character) "
              "DELETE r",
              "MATCH (y:Character)-[r:IS_RIVAL]->(x:Character {id: $a}) "
              "DELETE r"):
        try:
            conn.execute(q, {"a": cid})
        except Exception as exc:
            print(f"[probe] kin clean skipped: {exc}")


def member(cid, role_key=None):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.name, c.dob, "
             "c.visible_traits, c.hidden_traits", {"id": cid})[0]
    return {"cid": cid, "name": r[0], "role_key": role_key, "rank": "low",
            "gender": "", "traits": set((r[2] or []) + (r[3] or [])),
            "is_placeholder": False, "age": 30, "dob": r[1], "roles": []}


# -- a clean slate for the cast ---------------------------------------------
for _c in POOL:
    set_traits(_c)
    set_gold(_c, 300)
    set_age(_c, 30)
for _c in (A, N):
    clean_kin(_c)
# Epic B (882d89d1) made the lord beside the actor a strike target; stage a
# neutral opinion toward pid too so a world's standing dislike of the player
# cannot leak into the quarry-only strike checks (O13-O16b).
for _x in (M, B, Q, S, C, K, V, V2, V3, N, pid):
    set_opinion(A, _x, 10)     # explicit: a baseline opinion must not wander
set_age(K, 9)                  # a child, no kin of A's
nk_ok = True
for _x in (M, B, Q, K):
    try:
        nk.ensure_knows_name(conn, A, _x, "probe", NOW)
    except Exception as exc:
        nk_ok = False
        print(f"[probe] name knowledge skipped: {exc}")

# -- the patches (physician_seek_probe's, plus the eyes) ----------------------
ASLEEP, PARLEY = set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}
# Every soul is AWAKE to the sight rolls (the schedule oracle at the world's
# hour could put the cast to bed and nobody would be a witness).
sneak_state._observer_state = lambda m, hour, day_key: {
    "asleep": False, "on_watch": False, "traits": m.get("traits") or set()}

mA = member(A)
mM, mB, mQ, mS, mC, mK = (member(x) for x in (M, B, Q, S, C, K))
ROSTER = [mA, mM, mB, mQ]
ie._roster_hint = lambda conn_, fort_: ROSTER
L = {A: ROOM, M: ROOM, B: ROOM, Q: ROOM2, pid: ROOM}


def offers(m=None, roster=None, loc=None, grudge=None):
    return ie._crime_offers(conn, m or mA, roster or ROSTER, loc or L, pid,
                            NOW, grudge_cid=grudge)


def refresh_A():
    global mA
    mA = member(A)
    ROSTER[0] = mA
    return mA


def cids(lst):
    return [m["cid"] for m in lst]


# ===========================================================================
# O - the offer
# ===========================================================================
# steal ---------------------------------------------------------------------
set_traits(A, hid=["Thief"])
set_gold(A, 50)
set_gold(M, 5000)
set_gold(B, 300)
refresh_A()
o = offers()
check("O1 a hidden Thief with a mark beside her is offered steal, the "
      "richest purse first", o["choices"] == ["steal"]
      and cids(o["steal"]) == [M, B], str(o))
check("O2 ...and strike / pick_lock are NOT (no quarry, no locked door)",
      "strike" not in o["choices"] and "pick_lock" not in o["choices"]
      and o["strike"] == [] and o["pick_lock"] is None)
o = offers(loc={A: ROOM, pid: ROOM, M: ROOM2, B: ROOM2})
check("O3 nobody beside her -> no steal", o["choices"] == [], str(o))
set_gold(M, 0)
set_gold(B, 0)
check("O4 a purse with no coin in it is no mark",
      offers()["choices"] == [])
set_gold(M, 5000)
set_gold(B, 300)
o = offers(roster=[mA, mK], loc={A: ROOM, K: ROOM, pid: ROOM})
check("O5 a child is no mark", o["choices"] == [], str(o))
conn.execute("MATCH (a:Character {id: $a}), (s:Character {id: $s}) "
             "CREATE (a)-[:MARRIED_TO]->(s)", {"a": A, "s": S})
o = offers(roster=[mA, mS], loc={A: ROOM, S: ROOM, pid: ROOM})
check("O6a her spouse is no mark", o["choices"] == [], str(o))
o = offers(roster=[mA, mS, mM], loc={A: ROOM, S: ROOM, M: ROOM, pid: ROOM})
check("O6b ...with another beside her, only the other is", cids(o["steal"])
      == [M], str(o))
conn.execute("MATCH (x:Character {id: $a})-[r:MARRIED_TO]->(y:Character) "
             "DELETE r", {"a": A})
conn.execute("MATCH (c:Character {id: $c}), (a:Character {id: $a}) "
             "CREATE (c)-[:IS_CHILD_OF]->(a)", {"c": C, "a": A})
o = offers(roster=[mA, mC], loc={A: ROOM, C: ROOM, pid: ROOM})
check("O7 her grown child is no mark", o["choices"] == [], str(o))
conn.execute("MATCH (x:Character {id: $c})-[r:IS_CHILD_OF]->(y:Character) "
             "DELETE r", {"c": C})
o = offers(roster=[mA, mM], loc={A: ROOM, M: ROOM, pid: ROOM})
check("O8 the player is never a mark, nor offered the menu: he stands "
      "beside her with a full purse and is not named",
      cids(o["steal"]) == [M]
      and pid not in cids(o["steal"]) + cids(o["strike"]), str(o))
_pm = {"cid": pid, "name": pname, "role_key": None, "traits": set(),
       "is_placeholder": False, "age": 40, "roles": []}
o = offers(roster=[mA, _pm], loc={A: ROOM, pid: ROOM})
check("O8b ...even if a roster were to list him", o["choices"] == [],
      str(o))

# the child, the nature, the poverty ----------------------------------------
set_age(A, 10)
mchild = refresh_A()
try:
    snap = ie._snapshot_context(conn, fort_id, mchild, ROSTER, L, pid, NOW)
    _snap_cc = snap.get("crime_choices")
except Exception as exc:
    _snap_cc = repr(exc)
check("O9 a child is offered nothing, however she is made",
      offers()["choices"] == [] and _snap_cc == [], str(_snap_cc))
set_age(A, 30)
set_traits(A)
set_gold(A, 5000)
refresh_A()
check("O10 a soul of no such nature with a full purse is offered nothing",
      offers()["choices"] == [])
set_gold(A, 0)
refresh_A()
check("O11 a destitute purse is offered steal (the poverty arm: "
      "finance_model's 'destitute' band)", offers()["choices"] == ["steal"],
      str(offers()))
set_gold(A, 5000)
set_traits(A, vis=["Greedy"])
refresh_A()
check("O12 a visible Greedy / Deceitful soul is offered steal",
      offers()["choices"] == ["steal"])
set_traits(A, vis=["Deceitful"])
refresh_A()
check("O12b ...Deceitful too", offers()["choices"] == ["steal"])

# strike --------------------------------------------------------------------
set_gold(A, 50)
set_traits(A, vis=["Wrathful"])
refresh_A()
L_Q = {A: ROOM, Q: ROOM, M: ROOM, pid: ROOM}
R_Q = [mA, mQ, mM]
check("O13 Wrathful with nobody she quarrels with beside her: no strike",
      offers(roster=R_Q, loc=L_Q)["strike"] == [])
set_opinion(A, Q, -60)
o = offers(roster=R_Q, loc=L_Q)
check("O14 Wrathful + a quarry (opinion -60) beside her: strike, at the "
      "quarry only", o["choices"] == ["strike"] and cids(o["strike"]) == [Q],
      str(o))
set_opinion(A, Q, -40)
check("O14b ...-40 is a quarrel enough",
      cids(offers(roster=R_Q, loc=L_Q)["strike"]) == [Q])
set_opinion(A, Q, -39)
check("O14c ...-39 is not",
      offers(roster=R_Q, loc=L_Q)["strike"] == [])
check("O14d ...but a standing GRUDGE (the snapshot's) is, at any opinion",
      cids(offers(roster=R_Q, loc=L_Q, grudge=Q)["strike"]) == [Q])
set_opinion(A, Q, -60)
set_traits(A)
refresh_A()
check("O15 a quarry beside her and no Wrathful / Vengeful nature: no strike",
      offers(roster=R_Q, loc=L_Q)["strike"] == [])
set_traits(A, hid=["Vengeful"])
refresh_A()
check("O15b ...Vengeful is nature enough",
      cids(offers(roster=R_Q, loc=L_Q)["strike"]) == [Q])
set_traits(A, vis=["Drunkard"])
tte.remove_temp_trait(conn, A, "Drunk")
refresh_A()
check("O16 a Drunkard who is not drunk is offered no strike",
      offers(roster=R_Q, loc=L_Q)["strike"] == [])
tte.add_temp_trait(conn, A, "Drunk", 360, NOW, source="probe")
check("O16b ...one who is Drunk now is",
      cids(offers(roster=R_Q, loc=L_Q)["strike"]) == [Q])
tte.remove_temp_trait(conn, A, "Drunk")
set_opinion(A, Q, 10)
set_traits(A)

# pick_lock -----------------------------------------------------------------
lock_pair = None
for ra, rb in rows(
        "MATCH (a:LocationNode)-[r:CONNECTS_TO]->(b:LocationNode) "
        "WHERE r.locked = true AND a.type = 'Room' AND b.type = 'Room' "
        "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 200"):
    if (rb, True, True) in dl._room_exits(conn, ra) \
            and dl.lock_engaged(conn, ra, rb):
        lock_pair = (ra, rb)
        break
check("stage: the world has a locked room-to-room door", lock_pair is not None)
if lock_pair:
    RA, RB = lock_pair
    holders = dl.key_holders(conn, RA, RB)
    sleepers = {r[0] for r in rows(
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
        "RETURN c.id", {"r": RB})}
    locker = next((c for c in POOL if c not in holders
                   and c not in sleepers and c not in (A,)), None)
    keyholder = next((c for c in holders if c), None)
    check("stage: a soul with no key to that door", locker is not None)
    LK = locker
    set_traits(LK, hid=["Thief"])
    mLK = member(LK)
    L_L = {LK: RA, pid: ROOM}
    o = ie._crime_offers(conn, mLK, [mLK], L_L, pid, NOW)
    check("O17 a Thief beside a locked door she holds no key to is offered "
          "pick_lock, aimed at the room beyond",
          o["choices"] == ["pick_lock"] and o["pick_lock"] == RB, str(o))
    set_traits(LK, vis=["Honest"])
    mLK2 = member(LK)
    check("O18 ...a soul of no such nature is not",
          ie._crime_offers(conn, mLK2, [mLK2], L_L, pid, NOW)["choices"]
          == [])
    set_traits(LK, hid=["Thief"])
    if keyholder and keyholder != pid:
        mKH = member(keyholder)
        mKH["traits"] = {"Thief"}
        mKH.pop("dob", None)      # an adult whatever the sheet says
        mKH["age"] = 40
        o = ie._crime_offers(conn, mKH, [mKH], {keyholder: RA, pid: ROOM},
                             pid, NOW)
        check("O19 ...nor one who holds the key (no wrong in turning it)",
              o["pick_lock"] is None, str(o))
    child_lk = dict(mLK)
    child_lk.pop("dob", None)
    child_lk["age"] = 11
    check("O20 ...nor a child",
          ie._crime_offers(conn, child_lk, [child_lk], L_L, pid,
                           NOW)["choices"] == [])
    # open EVERY locked door of the room to her (a room can hold more than
    # one; the offer would aim at whichever is left)
    _granted = [o for o, is_room, lk in dl._room_exits(conn, RA)
                if is_room and lk]
    for _o in _granted:
        dl._door_grants[(LK, _o)] = NOW + 30
    check("O21 ...nor a door already opened to her",
          ie._crime_offers(conn, mLK, [mLK], L_L, pid, NOW)["pick_lock"]
          is None)
    for _o in _granted:
        dl._door_grants.pop((LK, _o), None)
    if not any(lk and ok for _o, ok, lk in dl._room_exits(conn, ROOM)):
        check("O22 a room with no locked door offers no pick_lock",
              ie._crime_offers(conn, mLK, [mLK], {LK: ROOM, pid: ROOM}, pid,
                               NOW)["pick_lock"] is None)

# ===========================================================================
# The snapshot and the menu
# ===========================================================================
set_gold(A, 50)
set_gold(M, 5000)
set_traits(A, hid=["Thief"])
# calm-tide B2 (5c9f9852 / bf364d4d): _snapshot_context gates steal/strike on
# heat = stress - resting_point (100% open at heat >= 34; resting_point <= 45).
set_stress(A, 80)
refresh_A()
snap_A = ie._snapshot_context(conn, fort_id, mA, ROSTER, L_Q, pid, NOW)
# a plain, calm soul in the same room (no traits, no quarrel, calm mood)
set_traits(B)
set_stress(B, 10)
for _bx in (A, M, Q, pid):
    set_opinion(B, _bx, 10)
main.character_moods[B] = "calm"
mB = member(B)
ROSTER_B = [mA, mM, mB, mQ]
snap_plain = ie._snapshot_context(conn, fort_id, mB, ROSTER_B,
                                  {A: ROOM, M: ROOM, B: ROOM, Q: ROOM,
                                   pid: ROOM}, pid, NOW)
main.character_moods.pop(B, None)
check("S1 the snapshot carries the offer for the Thief, not for a plain soul",
      snap_A.get("crime_choices") == ["steal"]
      and (snap_A.get("crime_marks") or {}).get("steal")
      and snap_plain.get("crime_choices") == [],
      f"{snap_A.get('crime_choices')} {snap_plain.get('crime_choices')}")


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


SENT = []


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                SENT.append(kw.get("messages"))
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


def decide(snap, reply):
    SENT.clear()
    return ie._decide_llm(_FakeClient(reply), dict(snap, letter=None))


try:
    d = decide(snap_A, {"intent": "steal", "target": M_n})
    _ut = SENT[-1][1]["content"]
    check("S2 the menu names steal for the Thief and no other wrong",
          "- steal:" in _ut and "- strike:" not in _ut
          and "- pick_lock:" not in _ut, _ut[-500:])
    decide(snap_plain, {"intent": "brood"})
    _ut = SENT[-1][1]["content"]
    check("S3 a plain soul's menu names none of them",
          "- steal:" not in _ut and "- strike:" not in _ut
          and "- pick_lock:" not in _ut)
except Exception as exc:
    check("S _decide_llm ran", False, repr(exc))

# ===========================================================================
# G - crossing the demotion gate (the REAL decision path)
# ===========================================================================
try:
    d = decide(snap_A, {"intent": "steal", "target": M_n, "doing": "x"})
    check("G8 a decision naming steal CROSSES the gate and aims at the mark",
          d["intent"] == "steal" and (d.get("target") or {}).get("cid") == M,
          str(d))
    d = decide(snap_A, {"intent": "Pickpocket", "target": None})
    check("G8b ...a spelling the model might use, with no target, takes the "
          "richest mark",
          d["intent"] == "steal" and (d.get("target") or {}).get("cid") == M,
          str(d))
    d = decide(snap_A, {"intent": "steal", "target": "a purse lying about"})
    check("G8c ...a steal at something that is no soul broods (there is no "
          "such mechanism; never the nearest bystander)",
          d["intent"] == "brood", str(d))
    d = decide(snap_A, {"intent": "strike", "target": Q_n})
    check("G9 a strike she was not offered is demoted to brood",
          d["intent"] == "brood", str(d.get("intent")))
    d = decide(snap_A, {"intent": "pick_lock"})
    check("G9b ...so is a pick_lock", d["intent"] == "brood")
    d = decide(snap_plain, {"intent": "steal", "target": M_n})
    check("G10 a plain soul's steal is demoted to brood (the enum is shared)",
          d["intent"] == "brood")
except Exception as exc:
    check("G _decide_llm ran", False, repr(exc))

# ===========================================================================
# X - the acts, through _decide_llm AND _execute
# ===========================================================================
EV = []


def deeds_of(kind, actor, victim=None):
    q = ("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
         "WHERE r.role = 'actor' AND d.kind = $k "
         + ("AND d.victim_id = $v " if victim else "")
         + "RETURN d.id, d.place_id, d.victim_id ORDER BY d.id")
    p = {"a": actor, "k": kind}
    if victim:
        p["v"] = victim
    return rows(q, p)


def knows(cid, deed_id):
    r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
             "RETURN k.via", {"c": cid, "d": deed_id})
    return r[0][0] if r else None


# -- steal ------------------------------------------------------------------
set_gold(A, 50)
set_gold(M, 5000)
set_traits(A, hid=["Thief"])
set_stress(A, 80)
refresh_A()
L_X = {A: ROOM, M: ROOM, B: ROOM, Q: ROOM2, pid: ROOM}
snap_A = ie._snapshot_context(conn, fort_id, mA, ROSTER_B, L_X, pid, NOW)
before = deeds_of("theft", A, M)
d = decide(snap_A, {"intent": "steal", "target": M_n, "doing": "x"})
ie._notes.pop(A, None)
applied = ie._execute(conn, fort_id, snap_A, d, L_X, pid, EV)
gA, gM = gold_of(A), gold_of(M)
check("X1 a steal decided through the gate is EXECUTED: coin moves from the "
      "mark to the thief",
      applied in ("steal:taken", "steal:seen") and gM < 5000 and gA > 50
      and (gA - 50) == (5000 - gM), f"{applied} A={gA} M={gM}")
after = deeds_of("theft", A, M)
check("X2 ...and a THEFT deed is on the book, the mark its victim",
      len(after) == len(before) + 1 and after[-1][2] == M, str(after))
check("X3 ...the thief knows it (did)", bool(after) and
      knows(A, after[-1][0]) == "did")
check("X4 ...the chronicle line is fixed narration, not the model's",
      "x" != d.get("doing") and (A_n in (d.get("doing") or "")),
      str(d.get("doing")))
d = decide(snap_A, {"intent": "steal", "target": Q_n})
check("X4b a steal at a soul who is NOT beside her (so no mark) broods",
      d["intent"] == "brood", str(d.get("intent")))

# a sweep of 15-minute buckets for a SEEN taking (the dice are keyed)
seen_deed = None
unseen_ok = False
set_gold(M, 1_000_000)
set_gold(A, 50)
ie._roster_hint = lambda conn_, fort_: ROSTER_B
for k in range(1, 90):
    t = NOW + 15 * k
    dec = {"intent": "steal", "target": {"cid": M, "name": M_n}}
    ap = ie._execute_crime(conn, fort_id, snap_A, dec, "steal",
                           dec["target"], L_X, pid, [], t)
    if ap == "steal:seen" and seen_deed is None:
        row = rows("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                   "WHERE r.role = 'actor' AND d.kind = 'theft' "
                   "AND d.minute = $m RETURN d.id", {"a": A, "m": t})
        seen_deed = row[0][0] if row else None
        if seen_deed:
            seers = [r[0] for r in rows(
                "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                "WHERE k.via STARTS WITH 'saw' RETURN c.id", {"d": seen_deed})]
            check("X5 a SEEN theft is known by the eye that saw it (a "
                  "witness on the deed)", len(seers) >= 1
                  and set(seers) <= {M, B}, str(seers))
    if ap == "steal:taken":
        unseen_ok = True
    if seen_deed and unseen_ok:
        break
check("X5b the dice gave both a seen and an unseen taking", bool(seen_deed)
      and unseen_ok, f"seen={seen_deed} unseen={unseen_ok}")
_dups = rows("MATCH (d:Deed) WHERE d.kind = 'theft' "
             "RETURN d.minute, count(d) AS n ORDER BY n DESC LIMIT 1")
check("X5c ...each taking is ONE deed (the catch's and the executor's "
      "records converge)", not _dups or int(_dups[0][1]) == 1, str(_dups))

# -- strike -------------------------------------------------------------------
set_traits(A, vis=["Wrathful"])
set_opinion(A, Q, -60)
set_stress(A, 80)
set_stress(Q, 20)
refresh_A()
L_S = {A: ROOM, Q: ROOM, B: ROOM, M: ROOM3, pid: ROOM2}
R_S = [mA, mQ, mB, mM]
ie._roster_hint = lambda conn_, fort_: R_S
snap_S = ie._snapshot_context(conn, fort_id, mA, R_S, L_S, pid, NOW)
check("X6 the Wrathful soul is offered strike, at her quarry",
      snap_S.get("crime_choices") == ["strike"]
      and cids(snap_S["crime_marks"]["strike"]) == [Q],
      str(snap_S.get("crime_choices")))
d = decide(snap_S, {"intent": "strike", "target": Q_n, "doing": "x"})
check("X7 a strike CROSSES the gate", d["intent"] == "strike"
      and (d.get("target") or {}).get("cid") == Q, str(d))
d2 = decide(snap_S, {"intent": "strike", "target": B_n})
check("X7b ...a strike at a soul who is no quarry broods",
      d2["intent"] == "brood", str(d2.get("intent")))
d3 = decide(snap_S, {"intent": "strike", "target": None})
check("X7c ...with no one named, it falls on the bitterest quarrel",
      d3["intent"] == "strike" and (d3.get("target") or {}).get("cid") == Q)
ie._notes.pop(A, None)
EV = []
applied = ie._execute(conn, fort_id, snap_S, d, L_S, pid, EV)
check("X8 ...and EXECUTES", applied == "strike:struck", applied)
_as = deeds_of("assault", A, Q)
check("X9 an ASSAULT deed is on the book, the quarry its victim",
      len(_as) == 1 and _as[0][1] == ROOM, str(_as))
if _as:
    check("X10 ...the quarry knows it and so does the awake bystander",
          knows(Q, _as[0][0]) is not None and knows(B, _as[0][0]) == "saw",
          f"{knows(Q, _as[0][0])} {knows(B, _as[0][0])}")
    check("X10b ...the soul in another room does not",
          knows(M, _as[0][0]) is None)
check("X11 the struck soul pays in stress (the strike bracket's helper)",
      stress_of(Q) > 20, str(stress_of(Q)))
check("X11b no case is minted for a blow (a case comes only by pressing)",
      not rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
               {"d": _as[0][0]}) if _as else False)
_h = ce.strike_holds(conn, {"id": A, "name": A_n}, Q, player_id=pid)
check("X11c contact_engine.strike_holds returns (own, hit) and raises "
      "nothing for souls holding nothing", _h[0] is None and not _h[1],
      str(_h))
set_stress(M, 20)
ce.strike_stress(conn, M, A_n, locations=L_S, now_min=NOW)
check("X11d contact_engine.strike_stress is the bracket's six",
      stress_of(M) == 20 + ce.STRIKE_STRESS, str(stress_of(M)))

# a strike on a quarry who left the room before the blow: nothing offered
L_gone = dict(L_S)
L_gone[Q] = ROOM3
ap = ie._execute_crime(conn, fort_id, snap_S, {"intent": "strike"}, "strike",
                       {"cid": Q, "name": Q_n}, L_gone, pid, [], NOW + 5)
check("X12 the world moved while she thought: no quarry beside her -> brood",
      ap == "brood", ap)

# -- held souls do nothing wrong -------------------------------------------
set_traits(A, hid=["Thief"])
ie._roster_hint = lambda conn_, fort_: ROSTER_B
snap_A2 = ie._snapshot_context(conn, fort_id, member(A), ROSTER_B, L_X, pid,
                               NOW)
de.live_overrides = lambda conn_, fort_: {A: ROOM}
ie._notes.pop(A, None)
gM_before = gold_of(M)
d = {"intent": "steal", "target": {"cid": M, "name": M_n}, "doing": None}
applied = ie._execute(conn, fort_id, snap_A2, d, L_X, pid, [])
check("X13 a soul held in a gaol or on a sickbed brooded instead of stealing",
      applied == "brood" and gold_of(M) == gM_before, applied)
de.live_overrides = lambda conn_, fort_: {}

# -- not offered => brood in _execute too -------------------------------------
set_traits(B)
ie._notes.pop(B, None)
gM_before = gold_of(M)
snap_B = ie._snapshot_context(conn, fort_id, member(B), ROSTER_B, L_X, pid,
                              NOW)
applied = ie._execute(conn, fort_id, snap_B,
                      {"intent": "steal", "target": {"cid": M, "name": M_n},
                       "doing": None}, L_X, pid, [])
check("X14 a soul it is not on offer to broods in _execute, no coin moved",
      applied == "brood" and gold_of(M) == gM_before, applied)

# -- pick_lock ----------------------------------------------------------------
if lock_pair:
    real_h01 = ca.h01
    set_traits(LK, hid=["Thief"])
    mLK = member(LK)
    R_L = [mLK]
    ie._roster_hint = lambda conn_, fort_: R_L
    L_K = {LK: RA, pid: ROOM}
    snap_L = ie._snapshot_context(conn, fort_id, mLK, R_L, L_K, pid, NOW)
    check("X15 the Thief at the locked door is offered pick_lock",
          snap_L.get("crime_choices") == ["pick_lock"]
          and snap_L["crime_marks"]["pick_lock"] == RB,
          str(snap_L.get("crime_choices")))
    ca.h01 = lambda key: 0.999 if key.startswith("pick|") else real_h01(key)
    d = decide(snap_L, {"intent": "pick_lock", "doing": "x"})
    check("X16 a pick_lock CROSSES the gate", d["intent"] == "pick_lock",
          str(d.get("intent")))
    ie._notes.pop(LK, None)
    nh = len(deeds_of("housebreak", LK))
    applied = ie._execute(conn, fort_id, snap_L, d, L_K, pid, [])
    check("X17 a lock that holds: pick_lock:failed, no housebreak deed",
          applied == "pick_lock:failed" and len(deeds_of("housebreak", LK))
          == nh, applied)
    ca.h01 = lambda key: 0.0 if key.startswith("pick|") else real_h01(key)
    ie._notes.pop(LK, None)
    EV = []
    applied = ie._execute(conn, fort_id, snap_L, d, L_K, pid, EV)
    hb = deeds_of("housebreak", LK)
    check("X18 a lock that gives: pick_lock:opened, a HOUSEBREAK deed at the "
          "room beyond", applied == "pick_lock:opened" and len(hb) == nh + 1
          and hb[-1][1] == RB, f"{applied} {hb}")
    check("X19 ...the door is open to her for a while, and she walks in",
          dl._door_grants.get((LK, RB), -1) >= NOW
          and ((ie._notes.get(LK) or {}).get("goto") or {}).get("dest")
          == RB, f"{dl._door_grants.get((LK, RB))} "
                 f"{(ie._notes.get(LK) or {}).get('goto')}")
    check("X20 ...and the lord's journal heard nothing of it", EV == [],
          str(EV))
    ca.h01 = real_h01
    dl._door_grants.pop((LK, RB), None)
    ie._notes.pop(LK, None)

# ===========================================================================
# M - murder / attempt_murder with an NPC actor
# ===========================================================================
set_traits(A)
L_M = {A: ROOM2, V: ROOM2, pid: ROOM}
EV = []
try:
    res = ca.murder(conn, A, V, ROOM2, L_M, NOW, EV)
    check("M1 an NPC's murder resolves through the kill gate",
          bool(res.get("ok")) and (res.get("dead") == V
                                   or res.get("deferred")), str(res))
    check("M2 ...and writes NO line into the player's journal", EV == [],
          str(EV))
except Exception as exc:
    check("M1 an NPC's murder resolves", False, repr(exc))
EV = []
res = ca.murder(conn, A, pid, ROOM2, {A: ROOM2, pid: ROOM2}, NOW, EV)
alive = rows("MATCH (c:Character {id: $id}) RETURN "
             "coalesce(c.is_dead, false)", {"id": pid})[0][0]
check("M3 the lord is beyond a soul's blade (murder)",
      res.get("ok") is False and not alive and EV == [], str(res))
res = ca.attempt_murder(conn, A, pid, ROOM2, {A: ROOM2, pid: ROOM2}, NOW, EV)
check("M3b ...and beyond a soul's dice (attempt_murder)",
      res.get("ok") is False and EV == [], str(res))
EV = []
L_M2 = {A: ROOM3, V2: ROOM3, pid: ROOM}
try:
    res = ca.attempt_murder(conn, A, V2, ROOM3, L_M2, NOW, EV)
    check("M4 an NPC's attempt_murder resolves (a kill or a mark who lives)",
          bool(res.get("ok")), str(res))
    check("M5 ...and writes NO player-journal line", EV == [], str(EV))
except Exception as exc:
    check("M4 an NPC's attempt_murder resolves", False, repr(exc))
EV = []
L_M3 = {pid: ROOM3, V3: ROOM3}
try:
    res = ca.murder(conn, pid, V3, ROOM3, L_M3, NOW, EV)
    check("M6 the PLAYER's murder is unchanged: it still writes his journal "
          "line", bool(res.get("ok")) and len(EV) >= 1, f"{res} {EV}")
except Exception as exc:
    check("M6 the player's murder resolves", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
