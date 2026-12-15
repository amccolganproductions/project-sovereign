"""
Parley prompt lists probe (user 11-09): short-term memories in true order and
collapsed, and the one "where your feet can take you" list.

Runs on a COPY of the world (never the live file):
    python backend/db/run_probes.py --probe parley_lists_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _FakeMsg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMsg(content)


class _FakeResp:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


CANNED_TURN = ('{"thought": "t", "action": "*Nods.*", '
               '"speech": "Aye.", "stated_facts": [], '
               '"change_clothing": null, "whisper": false, '
               '"transition_to_passive": false, "leave_room": false, '
               '"approve_join": null, "move_to": "none", "order": null}')


class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        return _FakeResp(CANNED_TURN)


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


def prompt_for(npc, player, npcs):
    fake = _FakeClient()
    main.run_dialogue_generation(fake, npc, [], main.conn, [player] + npcs)
    msgs = fake.calls[-1]["messages"]
    sysm = next(m["content"] for m in msgs if m["role"] == "system")
    userm = next(m["content"] for m in msgs if m["role"] == "user")
    return sysm, userm


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
check("player has a fort", bool(fort_id))

from db import roster as _roster  # noqa: E402
members = _roster.fort_roster(main.conn, fort_id, exclude_player=True)
servant = next((m for m in members
                if "Household" in (m.get("roles") or [])
                and not m.get("is_noble")), None)
check("fort has a household servant", servant is not None)

# Materialize the keep so both bodies stand in a real room.
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room_id = rows(
    "MATCH (n:LocationNode {id: $n})-[:CONTAINS*0..2]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id LIMIT 1", {"n": keep_id})[0][0]

main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
    {"id": servant["id"]})
move_engine._write_both(pid, room_id)
move_engine._write_both(servant["id"], room_id)
player, npcs = main.fetch_characters(main.conn)
npc = next((n for n in npcs if n["id"] == servant["id"]), None)
check("servant enriched into the scene", npc is not None)


import re  # noqa: E402
import datetime  # noqa: E402

# ---- A. short-term memories: date AND time order, collapsed, capped ----------
gd = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
sid = servant["id"]
main.conn.execute("MATCH (c:Character {id: $c})-[h:HAS_MEMORY]->(m:MemoryNode "
                  "{memory_type: 'short_term'}) DELETE h", {"c": sid})
_n = [0]


def put_mem(text, day, minute, idle):
    _n[0] += 1
    mid = ("mem_will_%s_%d" % (sid, _n[0])) if idle else ("mem_probe_%d" % _n[0])
    main.conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
        "memory_type: 'short_term', current_date: $d, current_time: $t, "
        "importance: 4, emotional_resonance: 4, moments: '', deed_id: ''})",
        {"id": mid, "s": text, "d": day, "t": minute})
    main.conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                      "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": sid, "m": mid})


yday = gd - datetime.timedelta(days=1)
for minute in (600, 700, 800):
    put_mem("sets out for the Great Hall to drink.", gd, minute, True)
put_mem("spoke with the steward about the grain.", gd, 650, False)
put_mem("sets out for the kitchen.", gd, 900, True)
put_mem("a late supper in the hall.", yday, 1200, False)
sysm, userm = prompt_for(npc, player, npcs)
blob = sysm + userm
check("A: identical same-day lines collapse with a count",
      blob.count("sets out for the Great Hall to drink. (3 times)") == 1
      and blob.count("sets out for the Great Hall to drink.") == 1)
_ix = [blob.find(t) for t in ("sets out for the kitchen.",
                              "sets out for the Great Hall to drink.",
                              "spoke with the steward", "a late supper")]
check("A: printed newest first by date AND time of day, scene and idle mixed",
      all(i >= 0 for i in _ix) and _ix == sorted(_ix))
# the cap keeps scene lines over a flood of idle ones
for k in range(20):
    put_mem("idle chore number %d." % k, gd, 100 + k, True)
sysm, userm = prompt_for(npc, player, npcs)
blob = sysm + userm
check("A: the cap keeps scene memories ahead of idle floods",
      "spoke with the steward" in blob and "a late supper" in blob)
check("A: the cap holds (12 lines)",
      len(re.findall(r"\n  - \(\d+ \w+ \d{4}\) (?:idle chore|sets out|spoke|a late)",
                     blob)) <= 12)

# ---- B. one wish, one place: covered in address_check_probe ------------------

# ---- C. one places list ------------------------------------------------------
check("C: the deed menu's separate places line is not printed",
      "The places your feet can take you" not in blob)
feet = (blob.split("WHERE YOUR FEET CAN TAKE YOU")[-1].split("\n\n")[0]
        if "WHERE YOUR FEET CAN TAKE YOU" in blob else "")
check("C: the grouped list carries each room's menu id",
      bool(re.search(r"[A-Za-z' ]+ \[p\d+\]", feet)))

yg = main._yard_cell_group
check("C: ordinal yard cells detected by the generator's naming",
      yg("Third Outer Court") == "Outer Court"
      and yg("Second South Court") == "South Court"
      and yg("First Inner Ward") == "Inner Ward")
check("C: other ordinal rooms are not yard cells",
      yg("First Wall Walk") is None and yg("Second Cell") is None
      and yg("Seventh Tower") is None and yg("Outer Court") is None
      and yg("Great Hall") is None)
check("C: a forename skips courtesy titles",
      main._forename_of("Duke Robert of Stagcross") == "Robert"
      and main._forename_of("Tangwystl of Stagcross") == "Tangwystl")

# own room by forename when no SLEEPS_AT; council hall for a councillor
main.conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                  {"c": sid})
fore = main._forename_of(rows("MATCH (c:Character {id: $c}) RETURN c.name",
                               {"c": sid})[0][0])
here = main.character_locations.get(sid)
from db import idle_engine as _ie  # noqa: E402
fort = _ie.fort_of_room(main.conn, here)
cand = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
            "(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
            "RETURN r.id, r.name ORDER BY r.id", {"f": fort, "h": here})
if cand and fore:
    target = cand[-1]
    main.conn.execute("MATCH (r:LocationNode {id: $r}) SET r.name = $n",
                      {"r": target[0], "n": fore + "'s Chamber"})
    d1 = main._destinations_for(main.conn, sid, with_player=True)
    check("C: no bed edge -> the room named for her forename is listed",
          any(d["id"] == target[0] for d in d1))
    # she stands in it: not listed
    main.character_locations[sid] = target[0]
    d2 = main._destinations_for(main.conn, sid, with_player=True)
    check("C: not listed while she stands in it",
          all(d["id"] != target[0] for d in d2))
    main.character_locations[sid] = here
    # a bed edge wins
    main.conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                      "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": sid, "r": cand[0][0]})
    d3 = main._destinations_for(main.conn, sid, with_player=True)
    check("C: with a bed edge, the bed is guaranteed",
          any(d["id"] == cand[0][0] for d in d3))
_cells = [yg(d["name"]) for d in main._destinations_for(main.conn, sid, with_player=True)
          if yg(d["name"])]
check("C: no two listed rooms are cells of the same yard",
      len(_cells) == len(set(_cells)))
ruler = None
try:
    from db import household_roles as _hr
    ruler = _hr.lord_of_keep(main.conn, fort)
except Exception:
    pass
if ruler:
    check("C: the keep's ruler sits on the council", main._sits_on_council(main.conn, ruler, fort))
check("C: a sworn councillor sits on the council",
      main._sits_on_council(main.conn, sid, fort, "someone"))

# ---- D. G#7: SLEEPS_AT reachability & wild/camp _on_road (P2.1c) ------------
import travel_api as _ta_d  # noqa: E402
from db import open_country as _oc_d  # noqa: E402
from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior  # noqa: E402

_ta_d.ensure_camp(main.conn)
_camp_room = _ta_d.CAMP_ROOM_ID

_county_d = rows("MATCH (c:LocationNode) WHERE c.type = 'County' "
                 "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
_pt_bare = "loc_plprobe_bare_forest"
_pt_lm = "loc_plprobe_lm_forest"
_lm_cabin = "loc_plprobe_lm_cabin"
_insert_nodes_edges(
    main.conn,
    [
        {"id": _pt_bare, "name": "PL Bare Wood", "type": "Forest",
         "x": 300.0, "y": 300.0, "elevation": 1.0,
         "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
         "z_level": 0, "blob": None},
        {"id": _pt_lm, "name": "PL Cabin Wood", "type": "Forest",
         "x": 305.0, "y": 300.0, "elevation": 1.0,
         "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
         "z_level": 0, "blob": None},
        {"id": _lm_cabin, "name": "PL Hunter's Cabin", "type": "Structure",
         "x": 306.0, "y": 301.0, "elevation": 1.0,
         "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
         "z_level": 0, "blob": {"kind": "Hunter's Cabin",
                                "charter_subcategory": "Hunter's Cabin"}},
    ],
    [
        {"type": "CONTAINS", "from": _county_d, "to": _pt_bare},
        {"type": "CONTAINS", "from": _county_d, "to": _pt_lm},
        {"type": "CONTAINS", "from": _pt_lm, "to": _lm_cabin},
    ],
)
_bare_sid = _oc_d.ensure_point_scene(main.conn, _pt_bare)
_bare_room = move_engine.entrance_room_of(_bare_sid)
ensure_structure_interior(main.conn, _lm_cabin)
_cabin_inside = move_engine.entrance_room_of(_lm_cabin)
_oc_d.ensure_landmark_host(main.conn, _lm_cabin)
_cabin_yard = move_engine.entrance_room_of(_lm_cabin)

# Give both speaker and player known keep beds (Solar Scar control).
_spk_bed = cand[0][0] if cand else None
_lord_bed = cand[-1][0] if len(cand) > 1 else _spk_bed
if _spk_bed and _lord_bed:
    main.conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                      {"c": sid})
    main.conn.execute("MATCH (c:Character {id: $c})-[s:SLEEPS_AT]->(:LocationNode) DELETE s",
                      {"c": pid})
    main.conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                      "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": sid, "r": _spk_bed})
    main.conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                      "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": pid, "r": _lord_bed})
    # Inside the keep, the Solar Scar (same-fort SLEEPS_AT) still holds.
    main.character_locations[pid] = here
    main.character_locations[sid] = here
    _d_keep = main._destinations_for(main.conn, sid, with_player=True)
    check("D: inside the keep, speaker and lord SLEEPS_AT rooms are still offered (Solar Scar)",
          any(d["id"] == _spk_bed for d in _d_keep)
          and any(d["id"] == _lord_bed for d in _d_keep))

    import dialogue_dynamic_prompts as _ddp_d  # noqa: E402
    import scene_context as _sc_d  # noqa: E402
    _FEET_D = (
        _ddp_d.DYN_FEET_GO_OR_LEAD, _ddp_d.DYN_FEET_LEAD_ONLY,
        _ddp_d.DYN_FEET_GO_ALONE_ESCORTING, _ddp_d.DYN_FEET_GO_TOGETHER_HELD,
        _ddp_d.DYN_FEET_PLACES_HELD, _ddp_d.DYN_FEET_OTHER_ROOMS,
        _ddp_d.DYN_FEET_OTHER_PLACES_OPEN,
    )

    # At camp: distant SLEEPS_AT rooms are NOT offered, and _on_road hides the volatile
    # feet block in userm (sysm always carries static schema wording referencing the header).
    main.character_locations[pid] = _camp_room
    main.character_locations[sid] = _camp_room
    _scene_c = _sc_d.build_scene_context(main.conn, player, main.character_locations)
    _d_camp = main._destinations_for(main.conn, sid, with_player=True)
    check("D: at camp, distant SLEEPS_AT rooms are not offered",
          all(d["id"] not in (_spk_bed, _lord_bed) for d in _d_camp))
    _sc_c, _uc_c = prompt_for(npc, player, npcs)
    check("D: at camp, _on_road suppresses WHERE YOUR FEET CAN TAKE YOU",
          _scene_c.get("road_role") == "camp"
          and "WHERE YOUR FEET CAN TAKE YOU" not in _uc_c
          and not any(x in _uc_c for x in _FEET_D))

    # At a bare wild point (wild_building False): no distant bed, no volatile feet block.
    main.character_locations[pid] = _bare_room
    main.character_locations[sid] = _bare_room
    _scene_b = _sc_d.build_scene_context(main.conn, player, main.character_locations)
    _d_bare = main._destinations_for(main.conn, sid, with_player=True)
    check("D: at a bare wild point, distant SLEEPS_AT rooms are not offered",
          all(d["id"] not in (_spk_bed, _lord_bed) for d in _d_bare))
    _sc_b, _uc_b = prompt_for(npc, player, npcs)
    check("D: at a bare wild point (wild_building False), _on_road suppresses feet block",
          _scene_b.get("room_role") == "wild" and not _scene_b.get("wild_building")
          and "WHERE YOUR FEET CAN TAKE YOU" not in _uc_b
          and not any(x in _uc_b for x in _FEET_D))

    # At a wild landmark yard (wild_building True): no distant bed, BUT walking in through
    # its door into the cabin IS still offered in the volatile feet block.
    if _cabin_yard and _cabin_inside and _cabin_yard != _cabin_inside:
        main.character_locations[pid] = _cabin_yard
        main.character_locations[sid] = _cabin_yard
        _scene_y = _sc_d.build_scene_context(main.conn, player, main.character_locations)
        _d_yard = main._destinations_for(main.conn, sid, with_player=True)
        check("D: at a wild landmark yard, distant beds are absent but the cabin door is offered",
              all(d["id"] not in (_spk_bed, _lord_bed) for d in _d_yard)
              and any(d["id"] == _cabin_inside for d in _d_yard))
        _sc_y, _uc_y = prompt_for(npc, player, npcs)
        check("D: at a wild landmark yard (wild_building True), feet block still offers the door",
              _scene_y.get("room_role") == "wild" and bool(_scene_y.get("wild_building"))
              and "WHERE YOUR FEET CAN TAKE YOU" in _uc_y
              and any(x in _uc_y for x in _FEET_D))

    main.character_locations[pid] = here
    main.character_locations[sid] = here

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    sys.exit(1)
