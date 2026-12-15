"""
Vampire night probe — a thirsting vampire wakes at night for a REAL turn.

THE LAWS THIS PINS (the user, 2026-09-29: "if an NPC gets a turn on the idle
engine while thirsty, they can decide what to do")
------------------------------------------------------------------------------
  N1  `_thirst_stirs`: a vampire below the sated line (needs.thirst_band !=
      "sated") is awake for the league AT NIGHT; sated, by day, or a mortal:
      no.
  N2  priority_queue: such a vampire asleep at night keeps its league place;
      a sated one and a mortal sleeper have none; by day a thirsting vampire
      abed (above the force line) sleeps as anyone does.
  N3  the league dispatch gives it the TURN (the pump's league loop no longer
      skips it for sleeping); a mortal sleeper still gets none.
  N4  its `feed` stands in _decide_llm; in _execute by night, with nobody in
      reach, a sleeper elsewhere is STALKED (the goto lane, purpose "feed",
      the model's named prey first) — the bite lands on arrival.
  N5  at/below the force line the forced lane still acts first, as before.
  N6  (V9) a vampire whose last bite FAILED is barred a day: it is not woken
      to feed, the forced lane falls back as with no prey, a decided `feed`
      broods; the bar lifts after 24 hours.

crime_actions.bite and the walk are STUBBED here: this probe pins who gets
a turn and what the turn does, not the bite itself (vampire_feed_probe).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe vampire_night_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import crime_actions               # noqa: E402
from db import needs                       # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# --- The stage ---------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
from db import drama_engine as _de_np  # noqa: E402
from db import noble_travel  # noqa: E402
from db import order_engine as _oe_np  # noqa: E402
from db import physique as _phys_np  # noqa: E402
from db import placeholder_generator as _pg_np  # noqa: E402
from db import vampire_balance as _vb_np  # noqa: E402
fort_id = noble_travel._fort_of(pid)
_now_np = _de_np.now_abs(conn)
_today_rows_np = rows("MATCH (g:GameState) RETURN g.current_date")
_today_np = (_today_rows_np[0][0] if _today_rows_np and _today_rows_np[0][0]
             else datetime.date(1066, 9, 15))
_raw_souls_np = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL AND NOT 'Vampire' IN coalesce(c.hidden_traits, []) "
    "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 200")
# HARNESS (northwatchmoor, 2026-10-27 / 2026-10-29): the forced lane stands off
# any soul with a standing order or drama override, and _pick_prey's G3 guard
# (vampire_balance.unfit_prey) skips anyone at 0 < health < PREY_MIN_HEALTH (50)
# or carrying a fresh bite mark.
_unfit_np = _vb_np.unfit_prey(conn, [r[0] for r in _raw_souls_np], _now_np)
_overrides_np = _de_np.live_overrides(conn, fort_id) if fort_id else {}
souls = []
for _cid, _nm, _dob in _raw_souls_np:
    if _dob is None:
        continue
    _age_np = (_today_np.year - _dob.year
               - ((_today_np.month, _today_np.day) < (_dob.month, _dob.day)))
    if _age_np < ie.ADULT_AGE:
        continue
    if _cid in _unfit_np or _cid in _overrides_np:
        continue
    if _oe_np.active_order(conn, _cid, _now_np):
        continue
    if ie._bite_barred(conn, _cid, _now_np):
        continue
    if _vb_np.lying_low(conn, _cid, fort_id, _now_np):
        continue
    souls.append((_cid, _nm))
    if len(souls) >= 40:
        break
while len(souls) < 3:
    _idx_np = len(souls)
    _ncid = f"ch_probe_vnight_{_idx_np}"
    _nnm = f"Probe NightSoul{_idx_np}"
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _ncid}):
        _pg_np.insert_placeholder_char(
            conn, _ncid, _nnm, datetime.date(_today_np.year - 30, 5, 10),
            "Female", is_noble=False, roles=["Resident"], health=80,
            religion_id=_phys_np.SECULAR)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false, c.health = 80",
            {"id": _ncid})
    souls.append((_ncid, _nnm))
(V, V_n), (S, S_n), (A, A_n) = souls[:3]
print(f"vampire {V_n}; sleeper {S_n}; other {A_n}")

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
check("stage: two rooms in the keep", bool(ROOM) and bool(ROOM2),
      f"{ROOM} / {ROOM2}")


def member(cid, name, traits=(), age=30):
    return {"cid": cid, "name": name, "role_key": None, "rank": "low",
            "gender": "", "traits": set(traits), "is_placeholder": False,
            "age": age, "roles": []}


mV = member(V, V_n, {"Vampire"})
mS = member(S, S_n)
mA = member(A, A_n)
ROSTER = [mV, mS, mA]

# --- the patches: sleep, thirst, parley and roster are the probe's to say ----
ASLEEP, PARLEY = set(), set()
THIRST = {}
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set()
ie._roster_hint = lambda conn_, fort_: ROSTER
ie._thirst_of = lambda conn_, cid, now_min: THIRST.get(cid)
ie._needs_read = lambda conn_, cid, now_min: {
    "hunger": 90, "energy": 90, "social": 90, "ease": 90, "love": 90,
    "purpose": 90}
BITES, GOTOS = [], []


def _fake_bite(conn_, biter, target, kind, room_id, now_min, events_out,
               blocked=None, willing=False, **kw):
    BITES.append({"biter": biter, "target": target, "kind": kind,
                  "room": room_id, "asleep": kw.get("victim_asleep")})
    return {"ok": True, "kind": kind, "died": False, "turned": False,
            "witnesses": [], "reason": None}


crime_actions.bite = _fake_bite
# V9: every bite rolls — the dice are the probe's here (always a success),
# so the lanes above the bite are what is pinned.
from db import challenge as _ch_np  # noqa: E402
_ch_np.roll_challenge = lambda conn_, actor, target, ctype, tier, ctx=None: {
    "ctype": ctype, "tier": tier, "dc": 50, "roll": 50, "mod": 0,
    "total": 50, "margin": 0, "band": "success", "directive": "OUTCOME.",
    "breakdown": []}


def _fake_goto(conn_, fort_, cid, name, dest_room, dest_name, locations,
               now_min):
    GOTOS.append({"cid": cid, "dest": dest_room})
    ie._note(cid)["goto"] = {"dest": dest_room, "dest_name": dest_name or "",
                             "name": name, "stalls": 0,
                             "started_min": now_min, "last_step_min": now_min,
                             "last_step_tick": 0, "started_tick": 0}
    return "goto:begin"


ie._begin_goto = _fake_goto

NOW = de.now_abs(conn)
DAY0 = NOW - NOW % 1440
NIGHT = DAY0 + 2 * 60      # 02:00 — dark in every season
NOON = DAY0 + 12 * 60
SATED = 60
# The night stir is for a PARCHED thirst (user, 2026-09-29: a mild thirst
# is not pressing); MILD is the thirsting band, which sleeps on.
THIRSTING = 20
MILD = 40
check("stage: the bands are as the user set them",
      needs.thirst_band(SATED) == "sated"
      and needs.thirst_band(THIRSTING) == "parched"
      and needs.thirst_band(MILD) == "thirsting"
      and THIRSTING > needs.THIRST_FORCE,
      f"{needs.thirst_band(SATED)} {needs.thirst_band(THIRSTING)} "
      f"{needs.THIRST_FORCE}")

# --- N1: the gate ------------------------------------------------------------
THIRST[V] = THIRSTING
check("N1a a thirsting vampire stirs at night",
      ie._thirst_stirs(conn, mV, NIGHT) is True)
check("N1b ...not by day", ie._thirst_stirs(conn, mV, NOON) is False)
THIRST[V] = MILD
check("N1b2 a MILD thirst (thirsting band) does not stir it at night",
      ie._thirst_stirs(conn, mV, NIGHT) is False)
THIRST[V] = THIRSTING
THIRST[V] = SATED
check("N1c a sated vampire does not stir",
      ie._thirst_stirs(conn, mV, NIGHT) is False)
THIRST[V] = 5
check("N1d a ravenous one does", ie._thirst_stirs(conn, mV, NIGHT) is True)
check("N1e a mortal never stirs", ie._thirst_stirs(conn, mS, NIGHT) is False)

# --- N2: the league ------------------------------------------------------------
for _c in (V, S, A):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "MERGE (a)-[r:SPOKE_WITH]->(b)", {"a": _c, "b": pid})


def _league(now):
    return {m["cid"]: sc for sc, m, _w in
            ie.priority_queue(conn, fort_id, ROSTER, pid, {}, now)}


ASLEEP.clear(); ASLEEP.update({V, S})
THIRST[V] = THIRSTING
lg = _league(NIGHT)
check("N2a a thirsting vampire asleep at night keeps its league place",
      V in lg, str(lg))
check("N2b ...a mortal sleeper has none", S not in lg, str(lg))
THIRST[V] = SATED
check("N2c a SATED vampire asleep at night sleeps as anyone does",
      V not in _league(NIGHT))
THIRST[V] = THIRSTING
check("N2d by day a thirsting vampire abed (above the force line) sleeps",
      V not in _league(NOON))

# --- N3: the league dispatch gives it the turn ---------------------------------
TURNS = []
_real_execute = ie._execute


def _rec_execute(conn_, fort_, ctx, decision, locations, player_id,
                 events_out):
    TURNS.append((ctx["cid"], decision.get("intent")))
    return "brood"


_real_now = de.now_abs
try:
    import tick_engine  # noqa: F401
    ie._execute = _rec_execute
    de.now_abs = lambda conn_=None: NIGHT
    ASLEEP.clear(); ASLEEP.update({V, S, A})
    THIRST[V] = THIRSTING
    for _c in (V, S, A):
        ie._notes.pop(_c, None)
    ie._llm_inflight["cid"] = None
    L = {V: ROOM, S: ROOM2, A: ROOM2, pid: ROOM2}
    ie.pump(conn, fort_id, L, ROSTER, pid, [], None)
    check("N3a the pump hands the thirsting vampire a turn by night",
          any(c == V for c, _i in TURNS), str(TURNS))
    check("N3b ...and no mortal sleeper gets one",
          not any(c in (S, A) for c, _i in TURNS), str(TURNS))
    TURNS.clear()
    THIRST[V] = SATED
    ie._notes.pop(V, None)
    ie.pump(conn, fort_id, L, ROSTER, pid, [], None)
    check("N3c a sated vampire sleeps through the night (no turn)",
          not TURNS, str(TURNS))
except Exception as exc:
    check("N3 the pump ran", False, repr(exc))
finally:
    ie._execute = _real_execute
    de.now_abs = _real_now
    for _c in (V, S, A):
        ie._notes.pop(_c, None)


# --- N4: the model's feed stands, and by night it stalks ----------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


THIRST[V] = THIRSTING
ASLEEP.clear(); ASLEEP.update({V, S})
L = {V: ROOM, S: ROOM2, A: ROOM2, pid: ROOM2}
SNAP = ie._snapshot_context(conn, fort_id, mV, ROSTER, L, pid, NIGHT)
check("N4a the woken vampire's snapshot knows its thirst",
      SNAP.get("is_vampire") is True and SNAP.get("thirst") == THIRSTING,
      f"{SNAP.get('is_vampire')} {SNAP.get('thirst')}")
try:
    ctx = dict(SNAP)
    ctx["letter"] = None
    d = ie._decide_llm(_FakeClient({"intent": "feed", "target": S_n}), ctx)
    check("N4b its `feed` stands in _decide_llm", d["intent"] == "feed",
          str(d.get("intent")))
except Exception as exc:
    check("N4b _decide_llm ran", False, repr(exc))

BITES.clear(); GOTOS.clear()
ie._notes.pop(V, None)
_real_now = de.now_abs
try:
    de.now_abs = lambda conn_=None: NIGHT
    # Two sleepers elsewhere; the one the model named is stalked first.
    ASLEEP.clear(); ASLEEP.update({V, S, A})
    applied = ie._execute(conn, fort_id, SNAP,
                          {"intent": "feed",
                           "target": {"cid": A, "name": A_n},
                           "doing": None, "again_min": None},
                          L, pid, [])
finally:
    de.now_abs = _real_now
G = (ie._notes.get(V) or {}).get("goto") or {}
check("N4c by night, nobody in reach: the feed STALKS a sleeper elsewhere",
      applied == "feed_stalk:begin" and len(GOTOS) == 1 and not BITES,
      f"{applied} {GOTOS} {BITES}")
check("N4d ...the walk bites on arrival (purpose feed) the NAMED sleeper",
      G.get("purpose") == "feed" and G.get("prey") == A, str(G))
ie._notes.pop(V, None)

BITES.clear(); GOTOS.clear()
_real_now = de.now_abs
try:
    de.now_abs = lambda conn_=None: NOON
    ASLEEP.clear(); ASLEEP.update({S, A})
    applied = ie._execute(conn, fort_id, SNAP,
                          {"intent": "feed",
                           "target": {"cid": A, "name": A_n},
                           "doing": None, "again_min": None},
                          L, pid, [])
finally:
    de.now_abs = _real_now
check("N4e by day nobody is stalked (the feed broods)",
      applied == "brood" and not GOTOS and not BITES,
      f"{applied} {GOTOS} {BITES}")
ie._notes.pop(V, None)

# --- N5: at/below the force line the forced lane acts first -------------------
BITES.clear(); GOTOS.clear()
THIRST[V] = needs.THIRST_FORCE
ASLEEP.clear(); ASLEEP.update({V, S})
L5 = {V: ROOM, S: ROOM, A: ROOM2, pid: ROOM2}
took = ie._needs_forced_lane(conn, fort_id, [(1.0, mV, "")], L5, ROSTER,
                             pid, [], NIGHT)
check("N5a at the force line the forced lane feeds (a sleeper in reach)",
      took is True and len(BITES) == 1 and BITES[0]["target"] == S,
      f"{took} {BITES}")
BITES.clear()
THIRST[V] = THIRSTING
ie._notes.pop(V, None)
took = ie._needs_forced_lane(conn, fort_id, [(1.0, mV, "")], L5, ROSTER,
                             pid, [], NIGHT)
check("N5b above it the forced lane leaves the choice to the model",
      took is False and not BITES, f"{took} {BITES}")

# --- N6: retired 24h cooldown is a safe no-op; active heat makes vampires lie low ---
from db import vampire as _vamp_np  # noqa: E402
_ph = rows("MATCH (c:Character {id: $c}) RETURN c.physique", {"c": V})
_sheet = {}
try:
    _sheet = json.loads(_ph[0][0]) if _ph and _ph[0][0] else {}
except Exception:
    _sheet = {}
_sheet = dict(_sheet or {"probe": True})
_sheet["bite_fail_until"] = NIGHT + 1440
conn.execute("MATCH (c:Character {id: $c}) SET c.physique = $p",
             {"c": V, "p": json.dumps(_sheet)})
THIRST[V] = needs.THIRST_FORCE
ASLEEP.clear(); ASLEEP.update({V, S})
check("N6a retired 24h cooldown never blocks waking at night to feed",
      ie._thirst_stirs(conn, mV, NIGHT) is True)
check("N6b bite_barred_hours always returns 0",
      _vamp_np.bite_barred_hours(conn, V, NIGHT) == 0
      and _vamp_np.bite_barred_hours(conn, V, NIGHT + 1439) == 0)
BITES.clear(); GOTOS.clear(); ie._notes.pop(V, None)
took = ie._needs_forced_lane(conn, fort_id, [(1.0, mV, "")], L5, ROSTER,
                             pid, [], NIGHT)
check("N6c forced lane feeds normally without retired 24h lockout",
      took is True and len(BITES) == 1, f"{took} {BITES}")
# Active heat (an open bite CaseNode in the fort) causes lying_low -> sleepers only
from db import probe_fixtures as _pf_n6  # noqa: E402
_pf_n6.create_cypher(
    conn,
    "CREATE (k:CaseNode {id: 'case_probe_n6_heat', event_id: '', crime: 'bite', "
    "state: 'inquiry', court: 'hall', accused_id: '', accuser_id: '', victim_id: '', "
    "fort_id: $f, county_id: '', minted_minute: $m, detail: '{}', deed_id: ''})",
    {"f": fort_id, "m": NIGHT})
try:
    check("N6d open bite CaseNode triggers heat_active & lying_low",
          _vb_np.heat_active(conn, V, fort_id, NIGHT) == "open_case"
          and _vb_np.lying_low(conn, V, fort_id, NIGHT) is True)
    ASLEEP.clear()
    _prey_awake = ie._pick_prey(conn, V, {V: ROOM, S: ROOM}, ROSTER, pid, NIGHT, stalk=False, fort_id=fort_id)
    ASLEEP.add(S)
    _prey_asleep = ie._pick_prey(conn, V, {V: ROOM, S: ROOM}, ROSTER, pid, NIGHT, stalk=False, fort_id=fort_id)
    check("N6e under heat, vampire passes over waking prey and takes sleepers",
          _prey_awake is None and bool(_prey_asleep) and _prey_asleep["cid"] == S,
          f"awake={_prey_awake} asleep={_prey_asleep}")
finally:
    conn.execute("MATCH (k:CaseNode {id: 'case_probe_n6_heat'}) DETACH DELETE k")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
