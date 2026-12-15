"""
Street body probe — bodies outside an interior room are honest (street-bodies,
2026-09-28).

THE LAW THIS PINS
-----------------
  a. Outdoors (a street, the grounds, a camp) the deed menu carries the
     GROUND: a virtual station `ground`, labelled "the ground", serving
     sit / kneel / lie, always LAST (every furnishing keeps its alias). A
     bare kneel (a `kneel` act with a null target) is offered everywhere but
     the riding column.
  b. execute_structured accepts the ground and the bare kneel; the posture is
     a FLOOR HOLD (pose_book.hold_floor, carrying the noun) and body_truth
     says "seated on the ground" — and the prompt's body line says it too.
  c. Indoors with no free seat the same station is "the floor"; indoors with
     a free seat there is no floor station.
  d. The riding column: on foot, "on foot, walking with the column"; mounted,
     the saddle line. No ground, no bare kneel in the column.
  e. The outdoor variant of the body block's instruction line appears only
     outdoors; indoors the line is unchanged.
  f. A floor hold clears when its soul has left the room
     (pose_book.drop_moved_floor_holds, the idle pulse's sweep) and never
     blocks a real seat.

The LLM is a fake that captures the request and returns canned JSON.
Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe street_body_probe
"""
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
import move_engine     # noqa: E402
import parley_session  # noqa: E402
import act_engine      # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import deed_menu, pose_book, body_truth  # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import schedule_model        # noqa: E402
from db.ages import is_infant        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# The orchestrator's words, verbatim.
OUTDOOR_LINE = ("To truly rise, sit or kneel on the ground, or step "
                "elsewhere, list that deed in 'acts' this same turn; never "
                "let your beat show a posture you have not taken.")
INDOOR_LINE = ("To truly rise, sit elsewhere, kneel, or cross the room, list "
               "that deed in 'acts' this same turn; never let your beat show a "
               "posture you have not taken.")
ON_FOOT = "on foot, walking with the column"
SADDLE = "in the saddle, riding at a walk in the column"

# ---------------------------------------------------------------------------
# The stage: the player's keep and fort, two grown souls.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
KEEP_ROOM = main.character_locations.get(pid)
check("the player stands in a keep room", bool(KEEP_ROOM))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:2]
A, B = (s[0] for s in souls)

_made = [0]


def make_room(name, blob=None):
    """A bare Room in the keep (no furniture unless furnished)."""
    _made[0] += 1
    rid = f"loc_streetprobe_room_{_made[0]:02d}"
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 6.0, height: 6.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": rid, "n": name, "b": json.dumps(blob or {})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
                 "CREATE (s)-[:CONTAINS]->(r)", {"s": keep_id, "r": rid})
    return rid


def furnish(room, name):
    _made[0] += 1
    aid = f"loc_streetprobe_{_made[0]:02d}"
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "n": name, "x": float(_made[0]),
         "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": room, "a": aid})
    return aid


# The open air: a settlement (a street), else the fort's own grounds.
_st = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
           "RETURN l.id ORDER BY l.id LIMIT 1")
STREET = _st[0][0] if _st else fort_id
check("an outdoor node to stand on", bool(STREET))


def place_all(node):
    for _cid in (pid, A, B):
        move_engine._write_both(_cid, node)
    main.character_locations[pid] = node


def clear_bodies():
    for _cid in (A, B, pid):
        pose_book.release(conn, _cid)
    main.parley_stances.clear()
    main.parley_poses.clear()


for _cid in (A, B):
    move_engine._write_both(_cid, KEEP_ROOM)
player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}
npcA = by_id.get(A) or {"id": A, "name": souls[0][1], "roles": [],
                        "role_desc": "someone"}
npcB = by_id.get(B) or {"id": B, "name": souls[1][1], "roles": [],
                        "role_desc": "someone"}
ALL = [player, npcA, npcB]


def menu_for(npc=None):
    npc = npc or npcA
    return deed_menu.build_deed_menu(
        conn, npc, ALL, parley_session.NpcParley([npc["id"]]),
        locations=main.character_locations, dests=[])


def variant(menu, verb):
    return next((v for v in deed_menu.act_variants(menu)
                 if v["properties"]["verb"].get("const") == verb), None)


def target_enum(v):
    t = (v or {}).get("properties", {}).get("target") or {}
    if "enum" in t:
        return t["enum"], False
    en, nullable = None, False
    for alt in t.get("anyOf") or ():
        if "enum" in alt:
            en = alt["enum"]
        if alt.get("type") == "null":
            nullable = True
    if t.get("type") == "null":
        nullable = True
    return en, nullable


# --- the fake LLM -----------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


class _Fake:
    def __init__(self, reply):
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(json.dumps(reply))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=()):
    return {"thought": "t", "acts": list(acts), "speech": "Aye.",
            "beat": "", "feelings": [], "mood": None, "voice": "normal",
            "leave_room": False, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None,
            "stated_facts": {}, "change_clothing": None}


def prompt_text(npc=None):
    fake = _Fake(structured())
    main.run_dialogue_generation(fake, npc or npcA, [], conn, ALL)
    if not fake.calls:
        return ""
    msgs = fake.calls[-1].get("messages") or []
    return "\n".join(str(m.get("content") or "") for m in msgs)


# ===========================================================================
# a. The outdoor menu: the ground station, and a bare kneel.
# ===========================================================================
place_all(STREET)
clear_bodies()
m_out = menu_for()
st_out = m_out["stations"]
g = st_out[-1] if st_out else {}
check("a. outdoors: the menu is flagged outdoors", m_out.get("outdoors") is True)
check("a. outdoors: the LAST station is the ground",
      g.get("id") == deed_menu.GROUND_STATION_ID
      and g.get("label") == "the ground" and g.get("ground") == "ground")
check("a. ...serving sit, kneel and lie",
      sorted(g.get("verbs") or []) == ["kneel", "lie", "sit"])
_ga = m_out["alias_of"].get(deed_menu.GROUND_STATION_ID)
check("a. ...with an alias of its own, numbered last",
      _ga == f"s{len(st_out)}")
for _verb in ("sit", "lie"):
    _en, _nl = target_enum(variant(m_out, _verb))
    check(f"a. the grammar's {_verb} names the ground",
          bool(_en) and _ga in _en and not _nl)
_en_k, _nl_k = target_enum(variant(m_out, "kneel"))
check("a. the grammar's kneel names the ground and takes no null target "
      "(kneel works like lie, user 11-08)", bool(_en_k) and _ga in _en_k
      and not _nl_k)
_lines_out = deed_menu.menu_prompt_lines(m_out)
print(f"   outdoor stations line: {_lines_out['stations'].strip()}")
check("a. the stations line lists the ground (and no bare-kneel line)",
      f"the ground [{_ga}] (sit/kneel/lie)" in _lines_out["stations"]
      and "kneel where you stand" not in _lines_out["stations"])
check("a. the ground's alias is byte-stable across builds",
      menu_for()["alias_of"].get(deed_menu.GROUND_STATION_ID) == _ga)

# ===========================================================================
# b. execute_structured accepts it; a floor hold; body_truth says it.
# ===========================================================================
r_b = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "sit", "target": _ga}]}, m_out, tag="probe")
check("b. a structured sit on the ground is accepted",
      len(r_b) == 1 and r_b[0]["kind"] == "pose" and r_b[0]["verb"] == "sit"
      and r_b[0].get("ground") == "ground" and r_b[0].get("asset_id") is None
      and r_b[0].get("move") is None)
r_k = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "kneel", "target": None}]}, m_out, tag="probe")
check("b. a bare kneel is accepted (no station)",
      len(r_k) == 1 and r_k[0]["kind"] == "pose" and r_k[0]["verb"] == "kneel"
      and r_k[0].get("station_id") is None and not r_k[0].get("ground"))

# Enact it the way parley_turn does (perform_act with the noun).
res_b = act_engine.perform_act(conn, npcA, "sit", target=None, in_parley=True,
                               source="bracket", ground="ground")
now = de.now_abs(conn)
rec_b = pose_book.get(conn, A, now) or {}
print(f"   sit on the ground: {res_b.get('narration')!r} / "
      f"{res_b.get('history_line')!r}")
check("b. perform_act takes it (ok, a pose marked ground)",
      res_b.get("ok") and (res_b.get("pose") or {}).get("ground") == "ground"
      and (res_b.get("pose") or {}).get("kind") == "seat")
check("b. ...as a FLOOR HOLD carrying the noun",
      pose_book.is_floor_hold(rec_b) and rec_b.get("verb") == "sit"
      and rec_b.get("ground") == "ground" and rec_b.get("room") == STREET)
t_b = body_truth.body_truth(conn, A, room_id=STREET, now_min=now) or {}
check("b. body_truth: seated on the ground",
      (t_b.get("state") or {}).get("phrase") == "seated on the ground"
      and t_b.get("posture") == "seat" and t_b.get("ground") == "ground"
      and not t_b.get("station_id"))
check("b. ...and the wire pose carries the noun",
      (body_truth.wire_pose(t_b) or {}).get("ground") == "ground")
p_b = prompt_text()
check("b. the prompt's body line says it",
      "YOUR BODY RIGHT NOW — seated on the ground" in p_b)
# (2026-11-10, prompt shortening: the head is "YOUR BODY RIGHT NOW — {phrase}",
# no longer "...— you are {phrase}".)
res_again = act_engine.perform_act(conn, npcA, "sit", target=None,
                                   in_parley=True, source="bracket",
                                   ground="ground")
check("b. a restated ground sit is a no-op, not a new deed",
      res_again.get("note") == "already_posed")
for _verb, _phrase in (("lie", "lying on the ground"),
                       ("kneel", "kneeling on the ground")):
    act_engine.perform_act(conn, npcA, _verb, target=None, in_parley=True,
                           source="bracket", ground="ground")
    _t = body_truth.body_truth(conn, A, room_id=STREET,
                               now_min=de.now_abs(conn)) or {}
    check(f"b. {_verb} on the ground -> {_phrase}",
          (_t.get("state") or {}).get("phrase") == _phrase)
clear_bodies()
act_engine.perform_act(conn, npcA, "kneel", target=None, in_parley=True,
                       source="bracket")
_tk = body_truth.body_truth(conn, A, room_id=STREET,
                            now_min=de.now_abs(conn)) or {}
check("b. a bare kneel is a floor hold that reads kneeling",
      pose_book.is_floor_hold(pose_book.get(conn, A, de.now_abs(conn)))
      and (_tk.get("state") or {}).get("phrase") == "kneeling")

# ===========================================================================
# e. The outdoor instruction line, outdoors only.
# ===========================================================================
clear_bodies()
p_out = prompt_text()
check("e. outdoors the body block carries the outdoor line",
      OUTDOOR_LINE in p_out and INDOOR_LINE not in p_out)

# ===========================================================================
# c. Indoors: no free seat -> the floor; a free seat -> no floor station.
# ===========================================================================
R_BARE = make_room("Probe Cell")
place_all(R_BARE)
clear_bodies()
m_bare = menu_for()
check("c. indoors, a room with no seat at all: the floor",
      m_bare.get("outdoors") is False and m_bare.get("ground") == "floor"
      and m_bare["stations"]
      and m_bare["stations"][-1]["id"] == deed_menu.GROUND_STATION_ID
      and m_bare["stations"][-1]["label"] == "the floor")
p_in = prompt_text()
check("e. indoors the body block keeps the indoor line, not the outdoor one",
      INDOOR_LINE in p_in and OUTDOOR_LINE not in p_in)

R_CHAIR = make_room("Probe Parlour")
CHAIR = furnish(R_CHAIR, "Probe Chair")
place_all(R_CHAIR)
clear_bodies()
m_free = menu_for()
_fl_free = [s for s in m_free["stations"]
            if s["id"] == deed_menu.GROUND_STATION_ID]
check("c. indoors with a free seat: the floor is still listed, for kneel "
      "and lie but NOT sit (user 11-08)",
      m_free.get("ground") == "floor" and len(_fl_free) == 1
      and _fl_free[0]["verbs"] == ["kneel", "lie"])
_en_kf, _nl_kf = target_enum(variant(m_free, "kneel"))
check("c. ...and kneel names the floor, with no null target",
      bool(_en_kf) and m_free["alias_of"].get(deed_menu.GROUND_STATION_ID)
      in _en_kf and not _nl_kf)
_chair_asset = {"id": CHAIR, "name": "Probe Chair"}
_cb = pose_book.claim(conn, B, R_CHAIR, _chair_asset, "sit",
                      de.now_abs(conn), assets=[_chair_asset])
m_taken = menu_for()
_fl = m_taken["stations"][-1] if m_taken["stations"] else {}
check("c. indoors, the only seat taken by another: the floor",
      _cb.get("ok") and m_taken.get("ground") == "floor"
      and _fl.get("id") == deed_menu.GROUND_STATION_ID
      and _fl.get("label") == "the floor")
check("c. ...and the chair keeps its alias (the floor sorts last)",
      m_taken["alias_of"].get(CHAIR) == m_free["alias_of"].get(CHAIR))
act_engine.perform_act(conn, npcA, "sit", target=None, in_parley=True,
                       source="bracket", ground="floor")
_tf = body_truth.body_truth(conn, A, room_id=R_CHAIR,
                            now_min=de.now_abs(conn)) or {}
check("c. sitting on the floor reads seated on the floor",
      (_tf.get("state") or {}).get("phrase") == "seated on the floor")

# ===========================================================================
# f. A floor hold never blocks a real seat, and clears on a room change.
# ===========================================================================
pose_book.release(conn, B)
_occ = pose_book.occupants(conn, R_CHAIR, de.now_abs(conn))
check("f. a floor hold occupies no furnishing", CHAIR not in _occ)
_cb2 = pose_book.claim(conn, B, R_CHAIR, _chair_asset, "sit",
                       de.now_abs(conn), assets=[_chair_asset])
check("f. another soul takes the chair while she sits on the floor",
      _cb2.get("ok"))
pose_book.release(conn, B)
_ca = act_engine.perform_act(conn, npcA, "sit", target=_chair_asset,
                             in_parley=True, source="bracket")
_ra = pose_book.get(conn, A, de.now_abs(conn)) or {}
check("f. she can rise from the floor into the chair (the claim replaces "
      "the hold)",
      _ca.get("ok") and _ra.get("station") == CHAIR and not _ra.get("ground"))
_tc = body_truth.body_truth(conn, A, room_id=R_CHAIR,
                            now_min=de.now_abs(conn)) or {}
check("f. ...and body_truth has her in the chair",
      "probe chair" in ((_tc.get("state") or {}).get("phrase") or "")
      and not _tc.get("ground"))

pose_book.hold_floor(conn, A, R_CHAIR, "sit", de.now_abs(conn), ground="floor")
_stay = pose_book.drop_moved_floor_holds(conn, {A: R_CHAIR})
check("f. the sweep keeps a floor hold whose soul is still in its room",
      A not in _stay and pose_book.is_floor_hold(
          pose_book.get(conn, A, de.now_abs(conn))))
_gone = pose_book.drop_moved_floor_holds(conn, {A: R_BARE})
check("f. the sweep drops a floor hold whose soul has left its room",
      A in _gone and pose_book.get(conn, A, de.now_abs(conn)) is None)
pose_book.hold_floor(conn, A, R_CHAIR, "kneel", de.now_abs(conn))
_unk = pose_book.drop_moved_floor_holds(conn, {B: R_BARE})
check("f. ...and leaves alone a soul the map does not know",
      not _unk and pose_book.get(conn, A, de.now_abs(conn)) is not None)
# The idle pulse runs the sweep over the live map.
pose_book.hold_floor(conn, A, R_CHAIR, "sit", de.now_abs(conn), ground="floor")
main.character_locations[A] = R_BARE
try:
    main.idle_pulse(main.IdlePulseRequest())
except Exception as _px:
    print(f"   idle pulse raised: {_px}")
check("f. the idle pulse clears the moved soul's floor hold",
      pose_book.get(conn, A, de.now_abs(conn)) is None)

# ===========================================================================
# d. The riding column: on foot walks, mounted rides; no ground in it.
# ===========================================================================
R_COL = make_room("Probe Column", {"room_role": "column"})
place_all(R_COL)
clear_bodies()
m_col = menu_for()
check("d. the column: outdoors, but no ground station and no kneel act",
      m_col.get("outdoors") is True and m_col.get("ground") is None
      and m_col.get("road_held") is True
      and all(s["id"] != deed_menu.GROUND_STATION_ID
              for s in m_col["stations"])
      and variant(m_col, "kneel") is None
      and "kneel where you stand"
      not in deed_menu.menu_prompt_lines(m_col)["stations"])

_real_journey_of = schedule_model._journey_of
_mode = {"v": "foot"}


def _fake_journey_of(conn_, cid):
    if cid != pid:
        return _real_journey_of(conn_, cid)
    return {"char_id": pid, "from": KEEP_ROOM, "to": STREET, "leg_index": 0,
            "itinerary": [1, 2], "mode": _mode["v"], "is_player": False}


schedule_model._journey_of = _fake_journey_of
try:
    p_foot = prompt_text()
    _mode["v"] = "horse"
    p_horse = prompt_text()
finally:
    schedule_model._journey_of = _real_journey_of
check("d. a party on foot: the column walks",
      f"YOUR BODY RIGHT NOW — {ON_FOOT}" in p_foot
      and SADDLE not in p_foot.split("YOUR BODY RIGHT NOW")[-1][:200])
check("d. a mounted party keeps the saddle",
      f"YOUR BODY RIGHT NOW — {SADDLE}" in p_horse)
check("e. the column gets its own line: no ground invited, never the room's",
      "You move with the column; never let your beat show a posture you "
      "have not taken." in p_foot
      and OUTDOOR_LINE not in p_foot and INDOOR_LINE not in p_foot)

# ===========================================================================
# g. P2.1b: outdoor floor-hold spot pin, /life drift context, /api/pose stand.
# ===========================================================================
import datetime as _dt_g  # noqa: E402
import player_api         # noqa: E402
import world_api          # noqa: E402
from db import earshot as _ear_g, pose_drift as _pd_g  # noqa: E402

place_all(STREET)
clear_bodies()
_saved_clock = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
_pin_x, _pin_z = 42.25, 63.75
_now_g = de.now_abs(conn)
_ear_g.note_spots(STREET, _now_g, [
    {"id": A, "x": _pin_x, "z": _pin_z},
    {"id": B, "x": 15.5, "z": 21.0},
])
pose_book.hold_floor(conn, A, STREET, "sit", _now_g, ground="ground")
_rec_g = pose_book.get(conn, A, _now_g) or {}
check("g. a street sit records x/z from earshot's spot map",
      _rec_g.get("x") == _pin_x and _rec_g.get("z") == _pin_z)

_life1 = world_api.world_settlement_life(STREET, consume=False)
_row_a1 = next((p for p in _life1.get("people") or [] if p["id"] == A), None)
check("g. /life draws the seated soul at her recorded x/z",
      _row_a1 is not None
      and abs(_row_a1["x"] - _pin_x) < 1e-6 and abs(_row_a1["z"] - _pin_z) < 1e-6
      and _row_a1.get("posture") == "seat")

# Advance clock by an hour and change another soul's floor-hold `since`: A stays put.
_next_min = _now_g + 60
conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
             {"d": _dt_g.date.fromordinal(_next_min // 1440), "t": _next_min % 1440})
pose_book.hold_floor(conn, B, STREET, "kneel", _next_min, ground="ground")
_life2 = world_api.world_settlement_life(STREET, consume=False)
_row_a2 = next((p for p in _life2.get("people") or [] if p["id"] == A), None)
check("g. /life keeps her at her recorded x/z across an hour and another soul's since change",
      _row_a2 is not None
      and abs(_row_a2["x"] - _pin_x) < 1e-6 and abs(_row_a2["z"] - _pin_z) < 1e-6)

# Drift context outdoors: remembered on consume=True only (R1).
_pd_g._CTX.clear()
world_api.world_settlement_life(STREET, consume=False)
check("g. /life consume=False does not write pose_drift context",
      not _pd_g._CTX)
world_api.world_settlement_life(STREET, consume=True)
check("g. /life consume=True remembers pose_drift context for the lord's outdoor node",
      _pd_g._CTX.get("room") == STREET and pid in (_pd_g._CTX.get("acts") or {}))

# /api/pose {stand: true} on a Settlement node ends the player's floor hold.
pose_book.hold_floor(conn, pid, STREET, "sit", de.now_abs(conn), ground="ground")
check("g. player booked sitting on the street before stand",
      (pose_book.get(conn, pid, de.now_abs(conn)) or {}).get("verb") == "sit")
player_api.set_player_pose(player_api.PoseBody(stand=True))
_rec_ps = pose_book.get(conn, pid, de.now_abs(conn)) or {}
check("g. /api/pose {stand: true} on a Settlement books a stand floor hold",
      pose_book.is_floor_hold(_rec_ps) and _rec_ps.get("verb") == "stand"
      and _rec_ps.get("room") == STREET)

conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
             {"d": _saved_clock[0], "t": _saved_clock[1]})

# ---------------------------------------------------------------------------
place_all(KEEP_ROOM)
clear_bodies()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
