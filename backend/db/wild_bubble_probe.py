"""Wild bubble probe (Living Places epic 2, Open Country phase 1): the wild bubble and the way out.

At a wilderness place the world's clock passes did nothing and the idle pulse returned at once, so no
feet-lane ever stepped and a companion's follow tail never moved; walking out through
/api/player/travel moved only the lord; a payload named no way out. This probe holds the server half.

W1  THE RECOGNISER (db/open_country.player_wild): a point's scene, a built landmark (both its rooms),
    an outdoor landmark, an unpeopled one and an old world's bare-named one are WILD
W2  ...and these are NOT: a castle room, a town building, a town tavern, a county inn, the roadside camp,
    the war field, a toll house under the County, the bare County node; an adversarial camp / war-field
    Structure under a point, and a county inn that carries `wild_scene`, are EXCLUDED (the table names
    what the place IS, never "an ancestor reaches the County")
W3  GUARD ORDER in tick_engine._schedule_pass: a county inn still gets the VENUE pass (never the wild
    one), a wild place gets the WILD pass (never the venue one), a town building neither; the pulse's
    recogniser answers in the same order
W4  THE LANES STEP: a follow tail armed in a landmark's front room crosses to the lord in its back room
    on a clock pass, and again on a bare PULSE (main.idle_pulse, which buys no time)
W5  THE PLACE'S OWN FOLK by the clock: at work (the entrance room) by day, in their beds by night; a
    visitor anchored there (no bed of its own there), a soul another engine holds, and the player never
    move; a folk who arrive after a pass found none are still placed (an empty answer is never cached)
W6  NO PUMP, NO ROSTER: a wild pass and the pulse in a wild place or a county inn never reach
    idle_engine.pump or drama_engine._load_roster; the pulse answers the town's no-op shape (idle:
    false) with `needs`; a pulse at a camp is the old bare no-op
W7  WALKING OUT carries the lord's company (player_api._carry_party, the same carry-or-close judgement as
    move_player's): a tail crosses with him, a parley member who is not following stays and drops from
    the talk, a lord alone closes nothing
W8  `parent` on GET /api/world/building/{id}: a point's scene names its POINT, a wilderness landmark its
    point, a county inn what it stands under, each as {id, name, type, county}; a town building keeps
    {id, name}; the camp and the war field keep None

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe wild_bubble_probe
"""
import datetime
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def _sitting_read():
    """The Day-1 court sitting's attendee list (council_session, seeded by the lord's day on any
    pulse since P3.5) reads the castle household once: a court's guest list, not the castle's actor
    loop, which is what these checks forbid."""
    import traceback as _tb_sr
    return any("council_session" in f.filename for f in _tb_sr.extract_stack())


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import world_api  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import venue_life as vl  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db.generate_on_demand import (  # noqa: E402
    _insert_nodes_edges, ensure_poi_structures, ensure_structure_interior)

conn = main.conn
L = main.character_locations


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


def reset():
    ie._notes.clear()
    main.active_parley_members.clear()
    oc.reset_caches()
    vl.reset_caches()


def stand(room):
    """The lord stands in `room` — both stores, as every move does."""
    main.dev_teleport(room)
    L[PID] = room
    return room


def wild(room):
    stand(room)
    return oc.player_wild(conn, L, PID)


def rooms_of(sid):
    return [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                               "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": sid})]


def first_room(sid):
    return move_engine.entrance_room_of(sid)


# ===== the fixtures ===============================================================
county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]


def mk_node(nid, name, ntype, blob=None, x=300.0, y=300.0):
    return {"id": nid, "name": name, "type": ntype, "x": x, "y": y, "elevation": 1.0,
            "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0, "blob": blob}


def mk_struct(nid, name, blob, x=301.0, y=301.0):
    d = mk_node(nid, name, "Structure", blob, x, y)
    d.update({"local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0})
    return d


P_FOREST, P_HILLS = "loc_wbprobe_pt_forest", "loc_wbprobe_pt_hills"
CABIN, QUARRY, MOUND, OLD_QUARRY = ("loc_wbprobe_lm_cabin", "loc_wbprobe_lm_quarry",
                                    "loc_wbprobe_lm_mound", "loc_wbprobe_lm_old_quarry")
FAKE_CAMP, FAKE_FIELD, TOLL = "loc_wbprobe_fake_camp", "loc_wbprobe_fake_field", "loc_wbprobe_toll"
_nodes = [mk_node(P_FOREST, "WB Forest", "Forest"), mk_node(P_HILLS, "WB Hills", "Hills", x=310.0),
          mk_struct(CABIN, "WB Hunter's Cabin", {"kind": "Hunter's Cabin", "charter_subcategory": "Hunter's Cabin"}),
          mk_struct(QUARRY, "WB Quarry", {"kind": "Quarry", "charter_subcategory": "Quarry"}, x=311.0),
          mk_struct(MOUND, "WB Burial Mound", {"kind": "Burial Mound", "charter_subcategory": "Burial Mound"},
                    x=311.0),
          # an old world's landmark: no blob, named "<County> <Kind>"
          mk_struct(OLD_QUARRY, "Kingsmarket Quarry", None, x=311.0),
          # a camp-flagged and a war-field-flagged Structure under a point: excluded by what they ARE
          mk_struct(FAKE_CAMP, "WB Fake Camp", {"camp": True}),
          mk_struct(FAKE_FIELD, "WB Fake Field", {"war_field": True}),
          # a toll house directly under the County: an ancestor reaches the County, but it is no wild place
          mk_struct(TOLL, "WB Toll House", {"kind": "Toll House", "charter_subcategory": "Toll House"})]
_edges = [{"type": "CONTAINS", "from": county, "to": P_FOREST}, {"type": "CONTAINS", "from": county, "to": P_HILLS},
          {"type": "CONTAINS", "from": P_FOREST, "to": CABIN}, {"type": "CONTAINS", "from": P_HILLS, "to": QUARRY},
          {"type": "CONTAINS", "from": P_HILLS, "to": MOUND}, {"type": "CONTAINS", "from": P_HILLS, "to": OLD_QUARRY},
          {"type": "CONTAINS", "from": P_FOREST, "to": FAKE_CAMP}, {"type": "CONTAINS", "from": P_FOREST, "to": FAKE_FIELD},
          {"type": "CONTAINS", "from": county, "to": TOLL}]
_insert_nodes_edges(conn, _nodes, _edges)

SCENE = oc.ensure_point_scene(conn, P_FOREST)
for sid_ in (CABIN, QUARRY, MOUND, OLD_QUARRY, FAKE_CAMP, FAKE_FIELD, TOLL):
    ensure_structure_interior(conn, sid_)

SCENE_ROOM = first_room(SCENE)
CABIN_ROOMS = rooms_of(CABIN)
CABIN_FRONT = first_room(CABIN)
from db import sneak_state  # noqa: E402


def next_door(room, rooms):
    """A room one door from `room` inside `rooms` (a tail steps one room a minute)."""
    return next((r for r in sorted(sneak_state._adjacent_rooms(conn, room)) if r in rooms and r != room), None)


CABIN_BACK = next_door(CABIN_FRONT, CABIN_ROOMS)
QUARRY_ROOM, MOUND_ROOM, OLD_ROOM = first_room(QUARRY), first_room(MOUND), first_room(OLD_QUARRY)
check("substrate: the fixtures stand (a point's scene, a two-room cabin, three outdoor landmarks, the "
      "fakes, a toll house)",
      bool(SCENE_ROOM and CABIN_FRONT and CABIN_BACK and QUARRY_ROOM and MOUND_ROOM and OLD_ROOM
           and first_room(FAKE_CAMP) and first_room(FAKE_FIELD) and first_room(TOLL)),
      str((SCENE_ROOM, CABIN_ROOMS, QUARRY_ROOM, MOUND_ROOM, OLD_ROOM)))

# the world's own places the wild bubble must leave alone
fort = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")[0][0]
# A marked lone fort's estate is planned on the worker first; with estate.BACKGROUND set by
# world_api, ensure_poi_structures raises estate.Busy unless we wait off-lock first (84e222a1).
world_api._estate_ready(fort, 600.0)
ensure_poi_structures(conn, fort)
castle_room = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                   "WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})[0][0]

reset()
wv = vl.world_venues(conn)
towns = sorted(((rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                      "WHERE b.type = 'Structure' RETURN count(c)", {"s": sid})[0][0], sid)
                for sid in wv["by_settlement"]), reverse=True)
TOWN = towns[0][1] if towns else None
town_venue_ids = {v["sid"] for v in wv["by_settlement"].get(TOWN, [])}
house_room = None
tavern_room = None
if TOWN:
    hr = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
              "WHERE b.type = 'Structure' AND r.type = 'Room' AND NOT b.id IN $v RETURN r.id ORDER BY r.id",
              {"s": TOWN, "v": sorted(town_venue_ids)})
    house_room = hr[0][0] if hr else None
    tavern_room = wv["by_settlement"][TOWN][0]["taproom"]

inn_poi = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" RETURN p.id ORDER BY p.id")
INN = INN_TAP = None
if inn_poi:
    structs = ensure_poi_structures(conn, inn_poi[0][0])
    reset()
    wv = vl.world_venues(conn)
    INN = next((s["id"] for s in structs if s["id"] in wv["by_sid"]), None)
    INN_TAP = wv["by_sid"][INN]["taproom"] if INN else None

import travel_api as ta  # noqa: E402
ta.ensure_camp(conn)
CAMP_ROOM = ta.CAMP_ROOM_ID
from db import war_field  # noqa: E402
WAR_SID = war_field.ensure_field(conn, {"id": "wbprobe_war", "detail": json.dumps({"goal_name": "the Probe Walls"}),
                                        "goal_title": None})
WAR_ROOM = f"{WAR_SID}_ground"
check("substrate: a castle room, a town house and tavern, a county inn, the camp and the war field exist",
      bool(castle_room and house_room and tavern_room and INN and INN_TAP and CAMP_ROOM and WAR_ROOM),
      str((castle_room, house_room, tavern_room, INN, INN_TAP)))

# ===== W1: THE RECOGNISER =========================================================
reset()
check("W1 a point's SCENE is a wild place", wild(SCENE_ROOM) == SCENE)
check("W1 a BUILT landmark is, in both its rooms",
      wild(CABIN_FRONT) == CABIN and wild(CABIN_BACK) == CABIN)
check("W1 an OUTDOOR landmark is (peopled Quarry, unpeopled Burial Mound)",
      wild(QUARRY_ROOM) == QUARRY and wild(MOUND_ROOM) == MOUND)
check("W1 an old world's bare-named landmark is (told by its point, not its blob)", wild(OLD_ROOM) == OLD_QUARRY)
check("W1 the Structure of a bare room is asked directly too",
      oc.wild_structure_of(conn, CABIN_BACK) == CABIN and oc.wild_structure_of(conn, None) is None
      and oc.wild_structure_of(conn, "no_such_room") is None)

# ===== W2: NOT wild ===============================================================
check("W2 a castle room is not", wild(castle_room) is None)
check("W2 a town building is not", wild(house_room) is None)
check("W2 a town TAVERN is not (a venue, under a Settlement)", wild(tavern_room) is None)
check("W2 a county INN is not", wild(INN_TAP) is None)
check("W2 the roadside camp is not", wild(CAMP_ROOM) is None)
check("W2 the war field is not", wild(WAR_ROOM) is None)
check("W2 a toll house under the County is not (an ancestor reaches the County; the place is no wild one)",
      wild(first_room(TOLL)) is None)
check("W2 a camp-flagged and a war-field-flagged Structure UNDER A POINT are excluded by what they are",
      wild(first_room(FAKE_CAMP)) is None and wild(first_room(FAKE_FIELD)) is None)
# a venue that carries the wild flag is still a venue
blob_inn = rows("MATCH (b:LocationNode {id: $b}) RETURN b.blob", {"b": INN})[0][0]
_b = json.loads(blob_inn) if blob_inn else {}
conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": INN, "v": json.dumps({**_b, "wild_scene": True})})
check("W2 a county inn that carries `wild_scene` is STILL no wild place (venues are excluded by the venue table)",
      wild(INN_TAP) is None)
conn.execute("MATCH (b:LocationNode {id: $b}) SET b.blob = $v", {"b": INN, "v": blob_inn or "{}"})
stand(CABIN_FRONT)
L[PID] = P_FOREST   # the bare point node: not a Room, not inside any Structure
check("W2 the lord at a bare node (not a Room) is not; nobody placed is not",
      oc.player_wild(conn, L, PID) is None and oc.player_wild(conn, {}, PID) is None)
stand(CABIN_FRONT)

# ===== W3: GUARD ORDER ====================================================================
calls = []
_orig = {k: getattr(tick_engine, k) for k in ("_venue_pass", "_wild_pass")}


def _spy(name):
    def run(*a, **k):
        calls.append(name)
        return _orig[name](*a, **k)
    return run


tick_engine._venue_pass = _spy("_venue_pass")
tick_engine._wild_pass = _spy("_wild_pass")
pump_calls = []
_orig_pump, _orig_roster = ie.pump, de._load_roster
ie.pump = lambda *a, **k: pump_calls.append("pump") or _orig_pump(*a, **k)
de._load_roster = lambda *a, **k: (None if _sitting_read() else pump_calls.append("roster")) or _orig_roster(*a, **k)

CLOCK = [12 * 60]


def run_pass():
    CLOCK[0] += 1
    set_clock(CLOCK[0])
    del calls[:]
    tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, lanes_timeout_s=None)
    return list(calls)


try:
    reset()
    stand(INN_TAP)
    c_inn = run_pass()
    check("W3 a county inn still gets the VENUE pass, never the wild one",
          c_inn == ["_venue_pass"], str(c_inn))
    check("W3 the pulse's recogniser names the inn, in the same order",
          tick_engine.player_lane_bubble(L) == INN)
    got_wild = {}
    for label, room in (("scene", SCENE_ROOM), ("cabin front", CABIN_FRONT), ("cabin back", CABIN_BACK),
                        ("quarry", QUARRY_ROOM), ("mound", MOUND_ROOM)):
        stand(room)
        got_wild[label] = run_pass()
    check("W3 a wild place gets the WILD pass, never the venue one (scene, both cabin rooms, quarry, mound)",
          all(v == ["_wild_pass"] for v in got_wild.values()), str(got_wild))
    check("W3 the pulse's recogniser names the wild Structure",
          tick_engine.player_lane_bubble(L) == MOUND)
    stand(house_room)
    c_town = run_pass()
    check("W3 a town building gets neither (the town's own pass), and the pulse's recogniser says None",
          c_town == [] and tick_engine.player_lane_bubble(L) is None, str(c_town))
    stand(CAMP_ROOM)
    check("W3 the camp gets neither", run_pass() == [] and tick_engine.player_lane_bubble(L) is None)
    stand(castle_room)
    check("W3 a castle room: the pulse's recogniser says None (the fort's own pump, untouched)",
          tick_engine.player_lane_bubble(L) is None)
finally:
    tick_engine._venue_pass, tick_engine._wild_pass = _orig["_venue_pass"], _orig["_wild_pass"]


# ===== the souls the rest of the probe stands about =====================================
def adults(n):
    out = []
    for cid, dob in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                         "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL RETURN c.id, c.dob ORDER BY c.id"):
        age = vl._age_on(dob, TODAY)
        if age is not None and 20 <= age <= 50 and cid not in ie._journey_riders():
            out.append(cid)
        if len(out) >= n:
            break
    return out


SOULS = adults(8)
check("substrate: eight grown souls to stand about the probe", len(SOULS) == 8)
TAIL1, TAIL2, ST_A, ST_B, VISITOR, PARLEY, TAIL3, TAIL4 = SOULS


def anchor(cid, sid, bed=None):
    """Anchor a soul on a Structure (LOCATED_IN) and, if `bed`, give it a bed there (SLEEPS_AT)."""
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                 {"c": cid, "s": sid})
    if bed:
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
                     {"c": cid, "r": bed})


def arm_tail(cid, room):
    """Stand `cid` in `room` with the lord and arm a tail on him (a warm trail)."""
    L[cid] = room
    L[PID] = room
    r = ie._begin_follow(conn, None, cid, "a companion", {"cid": PID, "name": "the lord", "is_player": True},
                         L, [], PID, [], de.now_abs(conn), reason="probe", max_min=240, on_lost="end")
    return str(r)


# ===== W4: THE LANES STEP =================================================================
reset()
set_clock(12 * 60)
CLOCK[0] = 12 * 60
armed = arm_tail(TAIL1, CABIN_FRONT)
check("W4 a tail arms in the cabin's front room", armed == "follow:begin" and TAIL1 in ie.player_tails(), armed)
L[PID] = CABIN_BACK                 # the lord steps through into the back room
before = ie._pulse_tick["n"]
run_pass()
check("W4 a clock pass in the wild place crosses the tail to the lord (the lanes step: one room, one minute)",
      L.get(TAIL1) == CABIN_BACK and ie._pulse_tick["n"] > before, f"{L.get(TAIL1)} vs {CABIN_BACK}")

# the control: the same tail in a place the recogniser refuses (a camp-flagged Structure under a point) does
# NOT step -- so it is the wild bubble that steps it, and this probe can tell
reset()
fc_front = first_room(FAKE_CAMP)
fc_back = next_door(fc_front, rooms_of(FAKE_CAMP))
armed_c = arm_tail(TAIL1, fc_front)
L[PID] = fc_back
run_pass()
check("W4 control: where no bubble breathes (an excluded camp-flagged Structure) the same tail stays put",
      fc_back is not None and armed_c == "follow:begin" and L.get(TAIL1) == fc_front, f"{armed_c} {L.get(TAIL1)}")

reset()
armed = arm_tail(TAIL2, CABIN_FRONT)
L[PID] = CABIN_BACK
pump_calls.clear()
main._last_pulse["t"] = 0.0
before = ie._pulse_tick["n"]
pr = main.idle_pulse(main.IdlePulseRequest())
check("W4 a bare PULSE in the wild place (it buys no time) crosses the tail to the lord",
      L.get(TAIL2) == CABIN_BACK and ie._pulse_tick["n"] > before, f"{L.get(TAIL2)} vs {CABIN_BACK}")
check("W4 ...and reports `refresh` so the client re-reads the room (and `worked`, so it keeps the beat)",
      pr.get("refresh") is True and pr.get("worked") is True, str(pr))

# ===== W6: NO PUMP, NO ROSTER (the pulse's shape) =============================================
check("W6 the wild pulse never reached idle_engine.pump or drama_engine._load_roster", not pump_calls,
      str(pump_calls))
check("W6 it answers the town's no-op shape (idle: false, not throttled, not dispatched) with `needs`",
      pr.get("idle") is False and pr.get("throttled") is False and pr.get("dispatched") is False
      and "needs" in pr and isinstance(pr.get("events"), list), str(sorted(pr)))
stand(INN_TAP)
main._last_pulse["t"] = 0.0
before = ie._pulse_tick["n"]
pr_inn = main.idle_pulse(main.IdlePulseRequest())
check("W6 a county inn's pulse steps the feet too (it used to give a venue bubble nothing), with no pump",
      ie._pulse_tick["n"] > before and pr_inn.get("idle") is False and "needs" in pr_inn and not pump_calls,
      str((pr_inn, pump_calls)))
stand(CAMP_ROOM)
main._last_pulse["t"] = 0.0
before = ie._pulse_tick["n"]
pr_camp = main.idle_pulse(main.IdlePulseRequest())
check("W6 a pulse at a place that is neither (the camp) is the OLD bare no-op: no lanes, no `needs`",
      ie._pulse_tick["n"] == before and pr_camp == {"events": [], "idle": False, "refresh": False,
                                                    "throttled": False, "dispatched": False, "worked": False},
      str(pr_camp))
stand(CABIN_FRONT)
pump_calls.clear()
run_pass()
check("W6 a wild clock pass reaches neither the pump nor the roster", not pump_calls, str(pump_calls))
ie.pump, de._load_roster = _orig_pump, _orig_roster

# ===== W5: THE PLACE'S OWN FOLK =========================================================
def clear_cabin_lanes():
    for cid in (ST_A, ST_B, VISITOR):
        ie._notes.get(cid, {}).pop("goto", None)
        ie._barred_cd.pop(cid, None)


def drive_cabin_feet(n=10):
    fort_id = ie.fort_of_room(conn, L.get(PID) or CABIN_FRONT)
    start_mins = [
        ie._notes[c]["goto"]["started_min"]
        for c in (ST_A, ST_B)
        if (ie._notes.get(c) or {}).get("goto", {}).get("started_min") is not None
    ]
    base_t = max(start_mins) if start_mins else de.now_abs(conn)
    cabin_folk = {ST_A, ST_B}
    for t in range(base_t + 1, base_t + n + 1):
        if not (ie.walking_cids() & cabin_folk):
            break
        ie._advance_gotos(conn, fort_id, L, [], PID, [], t)
        if not (ie.walking_cids() & cabin_folk):
            break


reset()
clear_cabin_lanes()
for cid in (ST_A, ST_B):
    anchor(cid, CABIN, bed=CABIN_BACK)
anchor(VISITOR, CABIN)                                   # anchored there, no bed there: a visitor
day, night = 12 * 60, 2 * 60
L[VISITOR] = CABIN_BACK
L[PID] = CABIN_FRONT
L.pop(ST_A, None)
L[ST_B] = CABIN_BACK
clear_cabin_lanes()
oc.wild_pass(conn, CABIN, TODAY, day, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 by DAY the place's own folk stand at work: the entrance room (a soul with no live place is put "
      "there, one abed is woken to it) (after walking)",
      L.get(ST_A) == CABIN_FRONT and L.get(ST_B) == CABIN_FRONT, f"{L.get(ST_A)} {L.get(ST_B)}")
check("W5 ...a visitor anchored there is NOT theirs to move, and the lord is never moved",
      L.get(VISITOR) == CABIN_BACK and L.get(PID) == CABIN_FRONT and VISITOR not in ie.walking_cids())
clear_cabin_lanes()
oc.wild_pass(conn, CABIN, TODAY, night, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 by NIGHT they lie in their beds (the back room) (after walking)",
      L.get(ST_A) == CABIN_BACK and L.get(ST_B) == CABIN_BACK, f"{L.get(ST_A)} {L.get(ST_B)}")
pos_before = (L.get(ST_A), L.get(ST_B))
clear_cabin_lanes()
oc.wild_pass(conn, CABIN, TODAY, night, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 a second pass at the same hour moves nobody (positions only; idempotent) (after walking)",
      L.get(ST_A) == pos_before[0] and L.get(ST_B) == pos_before[1]
      and ST_A not in ie.walking_cids() and ST_B not in ie.walking_cids())
clear_cabin_lanes()
oc.wild_pass(conn, CABIN, TODAY, day, L, held={ST_B}, player_id=PID)
drive_cabin_feet()
check("W5 a soul another engine holds (`held`) is not moved: ST_A goes to work, ST_B stays abed (after walking)",
      L.get(ST_A) == CABIN_FRONT and L.get(ST_B) == CABIN_BACK and ST_B not in ie.walking_cids(), f"{L.get(ST_A)} {L.get(ST_B)}")
# through the tick: the same, on the pass the world clock fires
stand(CABIN_FRONT)
main.active_parley_members.clear()
clear_cabin_lanes()
CLOCK[0] = 2 * 60
set_clock(CLOCK[0])
tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, lanes_timeout_s=None)
drive_cabin_feet()
check("W5 the clock pass at 02:00 puts them abed (both stores of truth: the live map the tick writes) (after walking)",
      L.get(ST_A) == CABIN_BACK and L.get(ST_B) == CABIN_BACK, f"{L.get(ST_A)} {L.get(ST_B)}")
clear_cabin_lanes()
main.active_parley_members.add(ST_A)       # a soul in the lord's parley is `held` by _feet_held
CLOCK[0] = 12 * 60
set_clock(CLOCK[0])
tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, lanes_timeout_s=None)
drive_cabin_feet()
check("W5 the clock pass at noon puts the folk to work, and leaves a parley member where she stands (after walking)",
      L.get(ST_B) == CABIN_FRONT and L.get(ST_A) == CABIN_BACK and ST_A not in ie.walking_cids(), f"{L.get(ST_A)} {L.get(ST_B)}")
main.active_parley_members.discard(ST_A)

# an empty answer is never cached: folk who arrive after a pass found none are placed on the very next
reset()
clear_cabin_lanes()
anchor(ST_A, QUARRY)             # (anchored on the quarry, no bed yet)
L.pop(ST_A, None)
none_yet = oc.wild_pass(conn, QUARRY, TODAY, day, L, held=(), player_id=PID)
conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
             {"c": ST_A, "r": QUARRY_ROOM})
later = oc.wild_pass(conn, QUARRY, TODAY, day, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 a place with no folk yet answers 0, and the folk minted after it are placed on the next pass "
      "the same day (an empty answer is not cached)",
      none_yet == 0 and later == 1 and L.get(ST_A) == QUARRY_ROOM, f"{none_yet} {later} {L.get(ST_A)}")

# THE DAY'S CACHE NEVER KEEPS A SOUL WHO DIED OR WAS MOVED ON: the folk are read once a day and kept, so each pass
# asks again whether the cached ones are still alive and still anchored here
reset()
clear_cabin_lanes()
for cid in (ST_A, ST_B):
    anchor(cid, CABIN, bed=CABIN_BACK)
L[ST_A] = L[ST_B] = CABIN_BACK
oc.wild_pass(conn, CABIN, TODAY, day, L, held=(), player_id=PID)         # the cache is filled: both are at work
clear_cabin_lanes()
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ST_A})
L[ST_A] = L[ST_B] = CABIN_BACK
oc.wild_pass(conn, CABIN, TODAY, day, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 a soul who dies after the day's cache was filled is not walked to his bench (a pass asks again); "
      "the living are (after walking)", L.get(ST_A) == CABIN_BACK and ST_A not in ie.walking_cids() and L.get(ST_B) == CABIN_FRONT,
      f"{L.get(ST_A)} {L.get(ST_B)}")
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": ST_A})
conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(b:LocationNode {id: $b}) DELETE r", {"c": ST_B, "b": CABIN})
L[ST_A] = L[ST_B] = CABIN_BACK
clear_cabin_lanes()
oc.wild_pass(conn, CABIN, TODAY, day, L, held=(), player_id=PID)
drive_cabin_feet()
check("W5 ...nor one who was moved on (no longer anchored here): he is left where he stands (after walking)",
      L.get(ST_B) == CABIN_BACK and ST_B not in ie.walking_cids() and L.get(ST_A) == CABIN_FRONT, f"{L.get(ST_A)} {L.get(ST_B)}")
anchor(ST_B, CABIN, bed=CABIN_BACK)
clear_cabin_lanes()
oc.reset_caches()

# ===== W7: WALKING OUT =====================================================================
reset()
armed = arm_tail(TAIL3, CABIN_FRONT)
L[PARLEY] = CABIN_FRONT
main.active_parley_members.add(PARLEY)       # a parley member who is NOT following
OUT = SCENE_ROOM
events = []
import player_api  # noqa: E402
old = CABIN_FRONT
final = stand(OUT)
player_api._carry_party(old, final, events)
check("W7 walking out carries the soul at his heels to the lord's new room (the move hook's own carry)",
      armed == "follow:begin" and L.get(TAIL3) == OUT, f"{armed} {L.get(TAIL3)} vs {OUT}")
check("W7 ...a parley member who is not following STAYS where she stood and drops from the talk, with a line "
      "that says so",
      L.get(PARLEY) == CABIN_FRONT and PARLEY not in main.active_parley_members
      and any("stays behind" in str(e) for e in events), f"{L.get(PARLEY)} {events}")
reset()
arm_tail(TAIL4, CABIN_FRONT)
stand(CABIN_FRONT)
ie._notes.clear()                            # nobody walks with him
L[TAIL4] = CABIN_FRONT
events = []
player_api._carry_party(CABIN_FRONT, stand(OUT), events)
check("W7 a lord who walks alone carries nobody and closes nothing (the soul not at his heels stays)",
      L.get(TAIL4) == CABIN_FRONT and not events, f"{L.get(TAIL4)} {events}")

# THE ROAD ANSWERS FOR A SCENE ITSELF: the route engine's snapshot of the world predates a scene Structure (minted on
# first need), so travel_routing.resolve_location maps `<point>_scene` to its point, for the source and the target
# alike -- no caller has to know. A fresh point goes into the snapshot (reload) and its scene is minted AFTER it.
import player_api as _pa  # noqa: E402
import travel_api as _ta  # noqa: E402
from db import travel_model  # noqa: E402
P_ROUTE = "loc_wbprobe_pt_route"
_insert_nodes_edges(conn, [mk_node(P_ROUTE, "WB Route Wood", "Forest", x=305.0)],
                    [{"type": "CONTAINS", "from": county, "to": P_ROUTE}])
_eng = main.route_engine
_eng.reload()
SCENE_ROUTE = oc.ensure_point_scene(conn, P_ROUTE)
r_pt = _eng.get_route_between(P_ROUTE, P_HILLS)
r_from = _eng.get_route_between(SCENE_ROUTE, P_HILLS)
r_to = _eng.get_route_between(P_HILLS, SCENE_ROUTE)
r_ghost = _eng.get_route_between("loc_wbprobe_ghost_scene", P_HILLS)
r_notpt = _eng.get_route_between(f"{county}_scene", P_HILLS)
check("W7 the scene is not in the engine's snapshot, yet get_route_between from it succeeds and is the road from "
      "its point; so does a route TO it",
      SCENE_ROUTE not in _eng.locations and P_ROUTE in _eng.locations and r_pt.get("success")
      and r_from.get("success") and r_to.get("success")
      and r_from.get("total_time_minutes") == r_pt.get("total_time_minutes")
      and (r_from.get("source") or {}).get("id") == P_ROUTE and (r_to.get("target") or {}).get("id") == P_ROUTE,
      str((r_pt.get("success"), r_from.get("success"), r_to.get("success"), r_from.get("error"))))
check("W7 ...but a made-up `_scene` id, and one whose prefix is not a wilderness point, are still 'not found'",
      not r_ghost.get("success") and "not found" in str(r_ghost.get("error"))
      and not r_notpt.get("success") and "not found" in str(r_notpt.get("error")),
      str((r_ghost.get("error"), r_notpt.get("error"))))
stand(first_room(SCENE_ROUTE))
_chain, _ = _pa._player_chain(PID)
_trip = _pa.simple_trip(_chain, P_HILLS, engine=_eng)
check("W7 simple_trip (/api/player/travel's judge) plans a walk OUT of a scene with the scene id as it is: no "
      "'Source location not found', no call-site wrapper",
      _trip["source_id"] == SCENE_ROUTE and _trip["route"].get("success") and _trip["minutes"] >= 1,
      str((_trip.get("source_id"), SCENE_ROUTE)))
check("W7 travel_api's source of a chain is the scene's own id, and the realm walk from it still reaches the "
      "County (county_of reads the point's place for a scene)",
      _ta._source_of_chain(_chain) == SCENE_ROUTE and travel_model.county_of(_eng, SCENE_ROUTE, {}) == county,
      str((_ta._source_of_chain(_chain), travel_model.county_of(_eng, SCENE_ROUTE, {}), county)))
stand(SCENE_ROOM)

# ===== W8: `parent` ===========================================================================
reset()
world_api.configure(conn)


def parent_of(sid):
    return world_api.world_building(sid)["parent"]


try:
    ps = parent_of(P_FOREST)       # a POINT id serves its scene Structure's payload
    check("W8 a point's SCENE names its POINT: {id, name, type: the biome, county}",
          ps is not None and ps["id"] == P_FOREST and ps["type"] == "Forest" and ps["name"] == "WB Forest"
          and ps["county"] == {"id": county, "name": rows("MATCH (c:LocationNode {id: $c}) RETURN c.name",
                                                           {"c": county})[0][0]}, str(ps))
    pc = parent_of(CABIN)
    pq = parent_of(QUARRY)
    check("W8 a wilderness landmark (built, scene) names its point",
          pc is not None and pc["id"] == P_FOREST and pc["type"] == "Forest"
          and pq is not None and pq["id"] == P_HILLS and pq["type"] == "Hills", str((pc, pq)))
    pi = parent_of(INN)
    check("W8 a county inn names what it stands under (its Traveler's Inn POI), with the County it belongs to "
          "(found by name or polygon: the POI sits under no county)",
          pi is not None and pi["type"] in ("Traveler's Inn", "County")
          and (pi["county"] or {}).get("id") is not None
          and rows("MATCH (c:LocationNode {id: $c}) RETURN c.type", {"c": pi["county"]["id"]})[0][0] == "County",
          str(pi))
    ph_ = parent_of(rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                         "WHERE b.type = 'Structure' AND r.id = $r RETURN b.id ORDER BY b.id",
                         {"s": TOWN, "r": house_room})[0][0])
    check("W8 a town building keeps its Settlement parent exactly: {id, name} only",
          ph_ is not None and ph_["id"] == TOWN and set(ph_) == {"id", "name"}, str(ph_))
    check("W8 the camp, the war field and a toll house keep None",
          parent_of(ta.CAMP_STRUCT_ID) is None and parent_of(WAR_SID) is None and parent_of(TOLL) is None)
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("W8 world_building's parent", False, str(exc))

# ===== W9: G#34 non-fort sneak detection at a wild place and at camp (P2.1c) ===============
reset()
sneak_state.clear_sneaking(conn, PID)
sneak_state.clear_pending_challenges()
_w9_pump = []
_w9_orig_pump, _w9_orig_roster = ie.pump, de._load_roster
ie.pump = lambda *a, **k: _w9_pump.append("pump") or _w9_orig_pump(*a, **k)
de._load_roster = lambda *a, **k: _w9_pump.append("roster") or _w9_orig_roster(*a, **k)
try:
    def _run_sneak_window(room_id, start_min):
        sneak_state.clear_sneaking(conn, PID)
        sneak_state.clear_pending_challenges()
        stand(room_id)
        L[ST_A] = room_id
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": ST_A})
        set_clock(start_min)
        now0 = de.now_abs(conn)
        sneak_state.set_sneaking(conn, PID, now0)
        evs = []
        for step in range(1, 10):
            set_clock(start_min + step * 15)
            tick_engine._schedule_pass(
                15, evs, dispatch_idle=False, heavy=False, ambience=False,
                lanes_timeout_s=None)
            if not sneak_state.is_sneaking(conn, PID):
                break
        return (not sneak_state.is_sneaking(conn, PID)), evs

    _w9_pump.clear()
    _wild_caught, _wild_evs = _run_sneak_window(CABIN_FRONT, 11 * 60)
    check("W9 sneaking lord at a wild place is rolled against and caught within the bucket window",
          _wild_caught and bool(_wild_evs), str((_wild_caught, _wild_evs)))
    check("W9 wild detection never calls idle_engine.pump or drama_engine._load_roster",
          not _w9_pump, str(_w9_pump))

    _w9_pump.clear()
    _camp_caught, _camp_evs = _run_sneak_window(CAMP_ROOM, 11 * 60)
    check("W9 sneaking lord at camp is rolled against and caught within the bucket window",
          _camp_caught and bool(_camp_evs), str((_camp_caught, _camp_evs)))
    check("W9 camp detection never calls idle_engine.pump or drama_engine._load_roster",
          not _w9_pump, str(_w9_pump))
finally:
    sneak_state.clear_sneaking(conn, PID)
    sneak_state.clear_pending_challenges()
    ie.pump, de._load_roster = _w9_orig_pump, _w9_orig_roster

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
