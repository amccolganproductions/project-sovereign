"""The knock: a private door is not a barred door.

User, 2026-10-12: a seeker who reaches a shut door that refuses her does not
turn away - she KNOCKS and waits. The lord is told and answers, sends his page,
or ignores it. `_advance_searches` -> `_begin_knock` creates the knock;
`answer_knock` is the endpoint's whole logic (POST /api/door/knock/answer);
`current_knock` is the pulse's `knock` object.

K7-K10 (user, 2026-10-12) boot the real main: an answered knock opens the
door but she WAITS AT THE THRESHOLD - an inbound door talk, her hunt a
success - until the lord bids her enter (main.door_parley_bid_enter).

The door law itself (door_locks.door_verdict) has its own probes; here the
verdict is pinned so the probe tests the SEEKER's side of it, deterministically
and headless (NO_LLM). Run on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe seeker_knock_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import door_answer  # noqa: E402
from db import door_locks  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import sightings_store  # noqa: E402
from db import sneak_state  # noqa: E402
from db import valet_engine  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(conn)  # a fresh world's keep is a shell
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"

# Two rooms joined by a door: A (the seeker's) and B (the guess, behind the door).
A = B = None
for (rid,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}):
    nb = sorted(sneak_state._adjacent_rooms(conn, rid))
    if nb:
        A, B = rid, nb[0]
        break
assert A, "no two rooms joined by a door in the fort"

LORD, SEEKER, OCC, PAGE = "knock-lord", "knock-seeker", "knock-occupant", "knock-page"
NOON = (600000 // 1440) * 1440 + 12 * 60
NO_LLM_ROSTER = [{"cid": SEEKER, "name": "Seeker", "is_placeholder": True}]

# --- the pinned door law ----------------------------------------------------
_real_verdict = door_locks.door_verdict
VERDICT = {"v": (False, "shut", True, door_locks.PRIVACY)}


def _verdict(conn_, player, room_id, now_minute, locations=None, from_room=None):
    if room_id == B:
        return VERDICT["v"]
    return _real_verdict(conn_, player, room_id, now_minute,
                         locations=locations, from_room=from_room)


door_locks.door_verdict = _verdict

# --- pinned occupants / opener ---------------------------------------------
OCCUPANTS = {"v": []}
OPENED = []
_real_occupants = door_answer.occupants
door_answer.occupants = lambda c, pid, room, loc, now: (
    list(OCCUPANTS["v"]) if room == B else [])
_real_open = ie._open_door_as


def _fake_open(c, opener, inside, door_to):
    OPENED.append((opener, inside, door_to))
    return True


ie._open_door_as = _fake_open
BOUND = {"v": set()}
valet_engine.bound_servants_of = lambda c, cids, lord: (
    {x for x in cids if x in BOUND["v"]})
ie._light_level = lambda c, r, m, t: "lit"


def occ(cid, asleep=False, rank=0):
    return {"cid": cid, "name": cid, "asleep": asleep,
            "servant_rank": rank, "owner": False, "roles": []}


def fresh(player_in_b=True, target=LORD):
    """A seeker in A hunting `target`, believing them in B."""
    ie._notes.clear()
    ie._pending_knocks.clear()
    ie._last_seen.clear()
    door_locks._door_grants.clear()
    OPENED.clear()
    now = NOON
    ie._note_sighting(SEEKER, target, B, now - 1)
    s = {"t_cid": target, "t_name": "the lord", "is_player": target == LORD,
         "hostile": False, "opening": None, "tone": None,
         "seeker_name": "Seeker", "seeker_noble": False, "why": None,
         "reasoning": None, "flags": None, "rooms": [], "asked": [],
         "steps": 0, "refuted": {}, "max_rooms": None, "trailer_cid": None,
         "trailer_name": None, "last_step_min": now - 10, "started_min": now,
         "last_step_tick": -1, "started_tick": ie._pulse_tick["n"]}
    ie._note(SEEKER)["search"] = s
    locations = {SEEKER: A}
    if player_in_b:
        locations[LORD] = B
    return s, locations


def step(locations, now, events=None):
    ie._pulse_tick["n"] += 1
    ie._advance_searches(conn, fort, locations, NO_LLM_ROSTER, LORD,
                         [] if events is None else events, now)


# --- K1: PRIVACY with the lord inside: one pending knock, no step, no refute
s, loc = fresh()
BOUND["v"] = {PAGE}
OCCUPANTS["v"] = [occ(PAGE)]
VERDICT["v"] = (False, "shut", True, door_locks.PRIVACY)
ev = []
step(loc, NOON, ev)
check("K1 one pending knock is created", len(ie._pending_knocks) == 1,
      f"{ie._pending_knocks}")
k = next(iter(ie._pending_knocks.values()), {})
check("K1b she did not step (still in A)", loc[SEEKER] == A)
check("K1c the room behind the door is NOT refuted, nor the guess",
      B not in s["refuted"])
check("K1d her search is marked knocking", s.get("knocking") == k.get("id"))
check("K1e the knock names the right door pair",
      k.get("room_id") == B and k.get("door_to") == A
      and k.get("kind") == door_locks.PRIVACY)
check("K1f the page in the room is offered",
      k.get("page_cid") == PAGE, f"{k.get('page_cid')}")
check("K1g a toast line is fed", "A knock at the door." in ev, f"{ev}")
pj = ie.current_knock(LORD, B)
check("K1h the pulse object has the contract keys",
      pj is not None and set(pj) == {"id", "who", "room_id", "door_to",
                                     "page", "expires_min"}
      and pj["page"] == {"cid": PAGE, "name": PAGE}
      and pj["expires_min"] == NOON + ie.KNOCK_WAIT_MIN, f"{pj}")
check("K1i the pulse object is null elsewhere",
      ie.current_knock(LORD, A) is None)
n_before = len(ie._pending_knocks)
step(loc, NOON + 1)
check("K1j a second pass neither steps her nor stacks a knock",
      loc[SEEKER] == A and len(ie._pending_knocks) == n_before)

# --- K2: answer -> grant + seeker in the room (HEADLESS: no live main, so no
# talk to open at the threshold - the old walk-in; K7 pins the live path) ----
res = ie.answer_knock(conn, k["id"], "answer", loc, LORD, NOON + 2, fort_id=fort)
check("K2 answer is ok and admits the seeker",
      res.get("ok") and res.get("admitted_cid") == SEEKER
      and res.get("opener") == "player"
      and res.get("door") == {"to_room_id": A, "status": "open"}, f"{res}")
check("K2b the player's hand opened the door", OPENED == [(LORD, B, A)],
      f"{OPENED}")
check("K2c a door grant exists for her",
      door_locks._door_grants.get((SEEKER, B), -1) >= NOON + 2)
check("K2d she stands in the room and the knock is spent",
      loc[SEEKER] == B and not ie._pending_knocks
      and not s.get("knocking") and ie._note(SEEKER).get("search") is s)
check("K2e a second answer is gone",
      ie.answer_knock(conn, k["id"], "answer", loc, LORD, NOON + 2)
      == {"ok": False, "reason": "gone"})

# --- K2f: the page answers ----------------------------------------------------
s, loc = fresh()
step(loc, NOON)
k = next(iter(ie._pending_knocks.values()))
res = ie.answer_knock(conn, k["id"], "page", loc, LORD, NOON + 1, fort_id=fort)
loc[PAGE] = B
res = ie.answer_knock(conn, k["id"], "page", loc, LORD, NOON + 1, fort_id=fort)
check("K2f the page opens it: opener page, seeker admitted",
      res.get("ok") and res.get("opener") == "page"
      and OPENED == [(PAGE, B, A)] and loc[SEEKER] == B, f"{res} {OPENED}")

# page gone from the room -> rejected, knock stays
s, loc = fresh()
step(loc, NOON)
k = next(iter(ie._pending_knocks.values()))
loc[PAGE] = A     # he stepped out
res = ie.answer_knock(conn, k["id"], "page", loc, LORD, NOON + 1)
check("K2g a page who left the room is refused, the knock stands",
      res == {"ok": False, "reason": "no_page"} and k["id"] in ie._pending_knocks
      and loc[SEEKER] == A, f"{res}")
BOUND["v"] = set()
s, loc = fresh()
step(loc, NOON)
check("K2h no bound servant inside -> page is null",
      ie.current_knock(LORD, B)["page"] is None)

# --- K3: ignore -> unanswered_door, room not refuted, search over -------------
s, loc = fresh()
step(loc, NOON)
k = next(iter(ie._pending_knocks.values()))
res = ie.answer_knock(conn, k["id"], "ignore", loc, LORD, NOON + 1, fort_id=fort)
ud = ie._note(SEEKER).get("unanswered_door")
check("K3 ignore ends the knock", res == {"ok": True, "ignored": True}
      and not ie._pending_knocks, f"{res}")
check("K3b unanswered_door is recorded",
      bool(ud) and ud["room_id"] == B and ud["door_to"] == A
      and ud["kind"] == door_locks.PRIVACY and ud["target_cid"] == LORD
      and ud["min"] == NOON + 1, f"{ud}")
check("K3c the room was not refuted (she does not know it is empty)",
      B not in s["refuted"])
check("K3d her search is over and she never moved",
      ie._note(SEEKER).get("search") is None and loc[SEEKER] == A)
notes = rows("MATCH (c:Character) RETURN count(c)")
plan = ie._note(SEEKER)
check("K3e she backs off for a while", plan.get("next_after", 0) > NOON + 1)

# --- K4: expiry == ignore -----------------------------------------------------
s, loc = fresh()
step(loc, NOON)
step(loc, NOON + ie.KNOCK_WAIT_MIN - 1)
check("K4 still waiting just before the deadline",
      len(ie._pending_knocks) == 1 and loc[SEEKER] == A)
step(loc, NOON + ie.KNOCK_WAIT_MIN)
ud = ie._note(SEEKER).get("unanswered_door")
check("K4b at the deadline it is unanswered, room not refuted, search over",
      not ie._pending_knocks and bool(ud) and B not in s["refuted"]
      and ie._note(SEEKER).get("search") is None, f"{ud}")
check("K4c the pulse object is gone", ie.current_knock(LORD, B) is None)

# L3396: a paused clock - pulses alone run the wait out
s, loc = fresh()
step(loc, NOON)
_kp = len(ie._pending_knocks) == 1
# bugs-1130: pulses alone no longer run it out (it lapsed in ~25 s, before
# the lord in a parley ever saw the chip); real time from showing does.
_fake = {"t": 1000.0}
_real_clock = ie._knock_clock
ie._knock_clock = lambda: _fake["t"]
for _k in ie._pending_knocks.values():
    _k["since_real"] = _fake["t"]
ie._pulse_tick["n"] += ie.KNOCK_WAIT_MIN * 3   # < SEEK_MAX_MIN (the hunt's own give-up)
step(loc, NOON)
check("K4d0 many pulses on a paused clock do not lapse it",
      len(ie._pending_knocks) == 1)
_fake["t"] += 60
check("K4d1 it is shown", ie.current_knock(LORD, B) is not None,
      f"{list(ie._pending_knocks.values())} {ie._note(SEEKER).get('search')}")
_fake["t"] += ie.KNOCK_WAIT_REAL_S - 1
step(loc, NOON)
check("K4d2 still waiting just inside its real wait from showing",
      len(ie._pending_knocks) == 1)
_fake["t"] += 2
step(loc, NOON)
check("K4d on a paused clock the wait runs out by real time",
      _kp and not ie._pending_knocks
      and bool(ie._note(SEEKER).get("unanswered_door")))
ie._knock_clock = _real_clock

# a hunt that ended some other way takes its knock with it
s, loc = fresh()
step(loc, NOON)
ie._note(SEEKER).pop("search")
step(loc, NOON + 1)
check("K4d an orphaned knock is swept", not ie._pending_knocks)

# a load forgets knocks, and a stale mark does not freeze her
s, loc = fresh()
step(loc, NOON)
sightings_store.restore("")
check("K4e a load clears pending knocks", not ie._pending_knocks)
step(loc, NOON + 1)
check("K4f a stale knocking mark is forgotten, not obeyed (she knocks afresh)",
      len(ie._pending_knocks) == 1
      and s.get("knocking") in ie._pending_knocks)

# --- K5: an NPC-only room ------------------------------------------------------
s, loc = fresh(player_in_b=False, target=OCC)
OCCUPANTS["v"] = [occ(OCC)]
step(loc, NOON)
check("K5 an awake occupant opens: she is in the room at once",
      loc[SEEKER] == B and OPENED == [(OCC, B, A)] and not ie._pending_knocks
      and door_locks._door_grants.get((SEEKER, B), -1) >= NOON, f"{OPENED}")
s, loc = fresh(player_in_b=False, target=OCC)
OCCUPANTS["v"] = []
step(loc, NOON)
ud = ie._note(SEEKER).get("unanswered_door")
check("K5b an empty room is unanswered, not refuted",
      loc[SEEKER] == A and bool(ud) and B not in s["refuted"]
      and ie._note(SEEKER).get("search") is None, f"{ud}")
s, loc = fresh(player_in_b=False, target=OCC)
VERDICT["v"] = (False, "barred", True, door_locks.NIGHT_BAR)
OCCUPANTS["v"] = [occ(OCC, asleep=True)]
step(loc, NOON)
check("K5c a night-barred room whose every soul sleeps is unanswered",
      loc[SEEKER] == A and bool(ie._note(SEEKER).get("unanswered_door")))

# --- K6: a refusal that cannot be knocked at keeps the old behaviour ----------
VERDICT["v"] = (False, "barred", False, door_locks.BAR)
s, loc = fresh()
step(loc, NOON)
check("K6 a bar is not knocked at: refuted, no knock, tries elsewhere",
      not ie._pending_knocks and B in s["refuted"] and "knocking" not in s
      and ie._note(SEEKER).get("unanswered_door") is None
      and loc[SEEKER] == A)
# knockable, but the room is not her guess (she is only passing through)
VERDICT["v"] = (False, "shut", True, door_locks.PRIVACY)
s, loc = fresh(player_in_b=False)
ie._last_seen.clear()
ie._note_sighting(SEEKER, LORD, A, NOON - 1)   # she believes him in her own room
real_step = ie._first_step
ie._first_step = lambda c, a, b, cap=None: B     # the path runs through B
real_bel = ie._believe_room
ie._believe_room = lambda *a, **kw: ("far-room", "memory")
try:
    step(loc, NOON)
finally:
    ie._first_step = real_step
    ie._believe_room = real_bel
check("K6b a door she is only passing is not knocked at",
      not ie._pending_knocks and B in s["refuted"])
# errand bearers keep their own knocked_bar path
s, loc = fresh()
s["flags"] = {"valet": True}
step(loc, NOON)
check("K6c a valet hunt does not wait at a door",
      not ie._pending_knocks and "knocking" not in s)

door_locks.door_verdict = _real_verdict
door_answer.occupants = _real_occupants
ie._open_door_as = _real_open

# --- K7: LIVE MAIN - she waits at the threshold (user, 2026-10-12) -----------
# Everything above runs headless (no main: answer_knock keeps the old walk-in,
# there being no talk to open). With the server's main live, answering opens
# the door but she STAYS where she knocked: the talk opens with her as an
# INBOUND door partner, her hunt has succeeded, and only the lord's "Bid ...
# enter" (/api/door/parley/bid_enter) brings her in. main boots the same
# world copy, so this probe's own handle is closed first (Kuzu law 6).
conn.close()
db.close()
import main  # noqa: E402  - boots the world copy exactly as uvicorn would
mconn = main.conn
LOCS = main.character_locations


def mrows(q, p=None):
    res = mconn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


PID = mrows("MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id")[0][0]
_souls = [r[0] for r in mrows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND c.name IS NOT NULL RETURN c.id ORDER BY c.id")]
S, OTHER, X = _souls[0], _souls[1], _souls[2]
S_NAME = mrows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": S})[0][0]

door_locks.door_verdict = _verdict
VERDICT["v"] = (False, "shut", True, door_locks.PRIVACY)
ie._open_door_as = _fake_open
_real_status = main._door_parley_status
main._door_parley_status = lambda c, a, b, now: "open"


def mode():
    return mrows("MATCH (g:GameState) RETURN g.current_mode")[0][0]


def live_knock(now):
    """A pending knock by S at the lord's door (B), S standing in A - the
    shape _begin_knock leaves (K1 pins its making)."""
    main._clear_parley_state()
    main.door_parley.clear()
    ie._notes.clear()
    ie._pending_knocks.clear()
    door_locks._door_grants.clear()
    OPENED.clear()
    LOCS[PID] = B
    LOCS[S] = A
    s = {"t_cid": PID, "t_name": "the lord", "is_player": True,
         "hostile": False, "opening": None, "tone": None,
         "seeker_name": S_NAME, "seeker_noble": True, "why": "a matter of land",
         "reasoning": None, "flags": None, "rooms": [], "asked": [],
         "steps": 0, "refuted": {}, "max_rooms": None, "trailer_cid": None,
         "trailer_name": None, "last_step_min": now - 10, "started_min": now,
         "last_step_tick": -1, "started_tick": ie._pulse_tick["n"]}
    kid = f"knock_{S}_{now}"
    ie._pending_knocks[kid] = {
        "id": kid, "seeker_cid": S, "seeker_name": S_NAME,
        "target_cid": PID, "target_name": "the lord", "room_id": B,
        "room_name": "the chamber", "door_to": A, "kind": door_locks.PRIVACY,
        "since_min": now, "expires_min": now + ie.KNOCK_WAIT_MIN,
        "shown_name": None, "page_cid": None, "page_name": None,
        "player_id": PID, "fort_id": fort}
    s["knocking"] = kid
    ie._note(S)["search"] = s
    return kid, s


from db import drama_engine as _de_k7  # noqa: E402
NOW = _de_k7.now_abs(mconn)

# K7: a fresh talk at the threshold
kid, s = live_knock(NOW)
res = ie.answer_knock(mconn, kid, "answer", LOCS, PID, NOW, fort_id=fort)
dp = dict(main.door_parley)
check("K7 answer is ok and she is AT THE DOOR",
      res.get("ok") and res.get("at_door") and res.get("opener") == "player"
      and (res.get("partner") or {}).get("id") == S
      and res.get("door") == {"to_room_id": A, "status": "open"}, f"{res}")
check("K7b she still stands where she knocked, with no grant to the room",
      LOCS.get(S) == A and door_locks._door_grants.get((S, B), -1) < 0
      and OPENED == [(PID, B, A)], f"{LOCS.get(S)} {OPENED}")
check("K7c an INBOUND door talk is open with her across the open door",
      dp.get("cid") == S and dp.get("inbound") is True
      and dp.get("room") == A and dp.get("from_room") == B
      and dp.get("door_open") is True and dp.get("player") == PID, f"{dp}")
check("K7d the talk is a parley: the lord and she are its members",
      mode() == "parley" and PID in main.active_parley_members
      and S in main.active_parley_members, f"{main.active_parley_members}")
n = ie._note(S)
check("K7e her hunt SUCCEEDED: search over, knock spent, no failure marks",
      n.get("search") is None and not ie._pending_knocks
      and not n.get("search_failed") and "search_aborted_min" not in n
      and "unanswered_door" not in n, f"{n}")
pay = res.get("door_parley") or {}
check("K7f the payload offers Bid-enter and no Step-inside",
      pay.get("inbound") is True and pay.get("can_bid_enter") is True
      and pay.get("can_step_in") is False, f"{pay}")
# PLAN_opener (11-30): nothing is written for her - her first word is her own turn
check("K7g her first word is her own turn: none written, the client asks for it",
      res.get("speech") is None and res.get("opener_turn") is True
      and main.parley_pending_opener == S
      and bool(res.get("narration")), f"{res}")
check("K7h the caption is a stage direction, not a line in her mouth",
      any("stands at the open door" in t and who != S_NAME
          for who, t in main.session_history[-3:]),
      f"{main.session_history[-3:]}")
kept, refused = main._door_filter_tokens(
    [{"verb": "offer", "target_cid": S}], PID)
check("K7i a hold is refused across the sill",
      not kept and len(refused) == 1
      and refused[0]["line"] == main.DOOR_SILL_REFUSAL, f"{kept} {refused}")
# the search loop leaves her be: nothing walks her in
ie._advance_searches(mconn, fort, LOCS, [{"cid": S, "name": S_NAME}], PID,
                     [], NOW + 1)
check("K7j a search pass does not walk her in", LOCS.get(S) == A)

# K8: bid her enter
r = main.door_parley_bid_enter()
check("K8 bid_enter is ok and the door record is gone",
      r.get("ok") and r.get("entered_cid") == S and r.get("door_parley") is None
      and not main.door_parley, f"{r} {dict(main.door_parley)}")
check("K8b she stands in his room, granted it, a full member; talk goes on",
      LOCS.get(S) == B and door_locks._door_grants.get((S, B), -1) >= 0
      and S in main.active_parley_members and mode() == "parley",
      f"{LOCS.get(S)} {main.active_parley_members}")
check("K8c the deed is a stage direction under the lord's name",
      "bids" in main.session_history[-1][1]
      and main.session_history[-1][1].startswith("*"),
      f"{main.session_history[-1:]}")
try:
    main.door_parley_bid_enter()
    _again = None
except main.HTTPException as _he:
    _again = _he.status_code
check("K8d a second bid finds no one at the door (409)", _again == 409,
      f"{_again}")

# K9: mid-talk - she becomes the door partner, the talk is not reseeded
kid, s = live_knock(NOW)
LOCS[OTHER] = B
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members.add(PID)
main._admit_to_parley(OTHER)
res = ie.answer_knock(mconn, kid, "answer", LOCS, PID, NOW, fort_id=fort)
check("K9 mid-talk she joins AT THE DOOR, the circle kept",
      res.get("at_door") and LOCS.get(S) == A
      and main.door_parley.get("cid") == S and main.door_parley.get("inbound")
      and {PID, OTHER, S} <= set(main.active_parley_members), f"{res}")

# K10: a talk already across ANOTHER door is not clobbered: the old walk-in
kid, s = live_knock(NOW)
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members.add(PID)
main._admit_to_parley(X)
main.door_parley.update({"cid": X, "room": A, "player": PID, "from_room": B,
                         "door_open": False, "answered_knock": True})
res = ie.answer_knock(mconn, kid, "answer", LOCS, PID, NOW, fort_id=fort)
check("K10 another door talk stands: she is let in as before",
      res.get("ok") and not res.get("at_door") and LOCS.get(S) == B
      and main.door_parley.get("cid") == X
      and S in main.active_parley_members, f"{res}")

# K11 (bf1107 D-DOOR-1, user 11-07: "Bjorn answers the door, yet I'm still
# pulled into the conversation"): when the PAGE answers, no threshold talk
# opens; a relay play carries her business to the lord (Admit / Have them wait
# / Send them away). The lord answering in person (K7) is unchanged.
from db import door_engine as _de_k11  # noqa: E402
main._clear_parley_state()
main.door_parley.clear()
_de_k11._plays.clear()
kid, s = live_knock(NOW)
ie._pending_knocks[kid]["page_cid"] = PAGE
ie._pending_knocks[kid]["page_name"] = "Bjorn"
door_answer.occupants = lambda c, pid, room, loc, now: (
    [occ(PAGE)] if room == B else [])
LOCS[PAGE] = B
res = ie.answer_knock(mconn, kid, "page", LOCS, PID, NOW, fort_id=fort)
play = next(iter(_de_k11._plays.values()), None)
check("K11 the page answers: ok, NO threshold talk, no partner",
      res.get("ok") and res.get("opener") == "page" and res.get("page_relay")
      and not res.get("at_door") and not res.get("partner")
      and not main.door_parley and PID not in main.active_parley_members
      and S not in main.active_parley_members, f"{res} {dict(main.door_parley)}")
check("K11b a relay play holds her at the threshold, at the relay stage",
      play is not None and play["stage"] == "relay" and play["page"] == PAGE
      and play["seeker"] == S and play["lord_room"] == B
      and play["threshold_room"] == A and LOCS.get(S) == A
      and ie._note(S).get("door") == play["id"]
      and not ie._pending_knocks and ie._note(S).get("search") is None,
      f"{play} {LOCS.get(S)}")
play["stage"] = "await"       # the page has carried the word in
play["page_word"] = "page"
chips = _de_k11.door_matters(mconn, PID, {PAGE})
check("K11c the lord is offered Admit / Have them wait / Send them away",
      len(chips) == 1 and [v["id"] for v in chips[0]["verbs"]]
      == ["admit", "wait", "refuse"], f"{chips}")
r11 = _de_k11.maybe_catch_answer(
    mconn, {"id": PID}, f"door:{play['id']}", {PAGE}, [], {}, LOCS, None,
    None, verdict="admit")
check("K11d choosing Admit records the verdict on the play",
      r11 and r11.get("ok") and play.get("verdict") == "admit", f"{r11}")
check("K11e a second knock cannot start a second play while one is live",
      _de_k11.begin_page_relay(mconn, {"seeker_cid": S, "seeker_name": S_NAME,
                                       "fort_id": fort, "page_cid": PAGE,
                                       "room_id": B, "door_to": A},
                               "x", LOCS, PID, NOW) is None)
_de_k11._plays.clear()
ie._note(S).pop("door", None)
# bf1107 D-DOOR-1 review: her private WHY is never her spoken opening / relayed words
_k11f = _de_k11.begin_page_relay(
    mconn, {"seeker_cid": S, "seeker_name": S_NAME, "fort_id": fort,
            "page_cid": PAGE, "room_id": B, "door_to": A},
    "", LOCS, PID, NOW, why="she means to confide a private grief")
_k11f_rec = _de_k11._plays.get(_k11f) or {}
check("K11f no words -> no opening, no relayed line; the why is kept apart",
      _k11f_rec.get("opening") is None and _k11f_rec.get("seeker_line") is None
      and "private grief" in (_k11f_rec.get("why") or ""), f"{_k11f_rec}")
_de_k11._plays.clear()
ie._note(S).pop("door", None)

main._door_parley_status = _real_status
door_locks.door_verdict = _real_verdict
ie._open_door_as = _real_open
main._clear_parley_state()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
