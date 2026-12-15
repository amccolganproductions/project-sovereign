"""
Targeted regression probe for Dialogue & Grounding Polish (#2, #3, #5, #6, #9, #14, #16, #18).

Runs on a COPY of the world via run_probes.py:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe dialogue_polish_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import act_engine  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
import infant_api  # noqa: E402
import main  # noqa: E402
import scene_context  # noqa: E402
import statecraft_api  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import deeds  # noqa: E402
from db import diplomacy as dp  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import fight  # noqa: E402
from db import masked_presence as mp  # noqa: E402
from db import post_engine as pe  # noqa: E402
from db import vampire_sun as vs  # noqa: E402

_PASSES = 0
FAILS = []


def check(label, cond, detail=""):
    global _PASSES
    if cond:
        _PASSES += 1
        print(f"  PASS  {label}")
    else:
        msg = f"  FAIL  {label}" + (f" -- {detail}" if detail else "")
        print(msg)
        FAILS.append(msg)


conn = main.conn
player, npcs = main.fetch_characters(conn)
pid = player["id"]

# --- #2: babes_block uses scene_player, not undefined `player` ---
import inspect
_dlg_src = inspect.getsource(main.run_dialogue_generation)
check(
    "#2 run_dialogue_generation passes scene_player to build_babes_prompt_line",
    "build_babes_prompt_line(conn, npc, scene_player, character_locations)" in _dlg_src
    and "build_babes_prompt_line(conn, npc, player," not in _dlg_src,
)
_bline = infant_api.build_babes_prompt_line(
    conn, npcs[0] if npcs else player, player, main.character_locations
)
check("#2 build_babes_prompt_line runs cleanly with scene_player", isinstance(_bline, str))

# --- #3: gendered his/her in pose deeds and fight log ---
check("#3 act_engine _poss_for Female", act_engine._poss_for(None, {"gender": "Female"}, None) == "her")
check("#3 act_engine _poss_for Male", act_engine._poss_for(None, {"gender": "Male"}, None) == "his")
check("#3 act_engine _poss_for unknown", act_engine._poss_for(None, {"gender": ""}, None) == "their")
check(
    "#3 act_engine stand/kneel templates use {poss}",
    "{poss}" in act_engine._POSE_LINES["stand"][1]
    and "{poss}" in act_engine._POSE_LINES["kneel"][1]
    and "{poss}" in act_engine._POSE_LINES_BARE["stand"][1]
    and "{poss}" in act_engine._POSE_LINES_BARE["kneel"][1],
)
check("#3 fight _poss Female", fight._poss({"gender": "Female", "is_player": False}) == "her")
check("#3 fight _poss Male", fight._poss({"gender": "Male", "is_player": False}) == "his")
check("#3 fight _poss unknown", fight._poss({"gender": "", "is_player": False}) == "their")
check("#3 fight _poss player", fight._poss({"gender": "Male", "is_player": True}) == "your")

_sim = fight.simulate(
    {"cid": "fa", "name": "Hakon", "gender": "Male", "weapon": "sword", "martial": 12},
    {"cid": "fb", "name": "Astrid", "gender": "Female", "weapon": "knife", "martial": 10},
    kind="duel_yield",
    seed="polish_gender_test",
)
_log_text = " ".join(str(x.get("text") or "") for x in (_sim.get("log") or []))
check(
    "#3 fight.simulate uses his/her instead of their for gendered fighters",
    ("his sword" in _log_text or "her knife" in _log_text) and "their " not in _log_text,
    _log_text[:200],
)

# --- #5: prefer council office roles over Courtier / Concubine ---
check(
    "#5 station_role prefers Steward over Courtier",
    mp.station_role(["Resident", "Household", "Courtier", "Steward"]) == "Steward",
)
check(
    "#5 station_role prefers Spymaster over Concubine",
    mp.station_role(["Resident", "Household", "Concubine", "Spymaster"]) == "Spymaster",
)
check(
    "#5 station_role prefers Court Godi over Courtier",
    mp.station_role(["Resident", "Household", "Courtier", "Court Godi"]) == "Court Godi",
)
check(
    "#5 station_role keeps Concubine when no office is held",
    mp.station_role(["Resident", "Household", "Concubine"]) == "Concubine",
)
check(
    "#5 council_session._station prefers Spymaster over Concubine",
    cs._station(["Resident", "Household", "Concubine", "Spymaster"], rank="courtier") == "Spymaster",
)

# --- #6: declared_war made_known names target title/realm, never "a noble gentleman" ---
_rulers = []
_seen_rc = set()
_rres = conn.execute(
    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
    "WHERE coalesce(c.is_dead, false) = false AND c.id <> $p "
    "RETURN c.id, c.name, t.id, t.name ORDER BY c.id, t.id LIMIT 30",
    {"p": pid},
)
while _rres.has_next():
    _row_r = _rres.get_next()
    if _row_r[0] not in _seen_rc:
        _seen_rc.add(_row_r[0])
        _rulers.append(_row_r)
if len(_rulers) >= 2:
    _atk_cid, _atk_nm, _atk_tid, _atk_tnm = _rulers[0]
    _def_cid, _def_nm, _def_tid, _def_tnm = _rulers[1]
    # Remove any HAS_MET / KNOWS_NAME from player to defender so viewer_namer masks defender
    conn.execute(
        "MATCH (p:Character {id: $p})-[r:HAS_MET]->(d:Character {id: $d}) DELETE r",
        {"p": pid, "d": _def_cid},
    )
    try:
        conn.execute(
            "MATCH (p:Character {id: $p})-[r:KNOWS_NAME]->(d:Character {id: $d}) DELETE r",
            {"p": pid, "d": _def_cid},
        )
    except Exception:
        pass
    _wdid = deeds.record(
        conn, "declared_war", _atk_cid, victim_id=_def_cid,
        deed_id="deed_declared_war_polish_probe", crime_key="",
        facts=["cb_conquest"], ref_id="war_polish_probe",
    )
    _mk_lines = pe.made_known_lines(conn, {"deed_ids": [_wdid]}, pid)
    _mk_s = " ".join(_mk_lines)
    check(
        "#6 declared_war made_known resolves defender title instead of 'a noble gentleman'",
        bool(_mk_s) and "a noble gentleman" not in _mk_s.lower()
        and (_def_tnm in _mk_s or _def_nm in _mk_s),
        _mk_s,
    )
else:
    check("#6 found two non-player rulers", False, f"found {len(_rulers)}")

# --- #9: incoming news letter with empty body gets non-blank narration in /api/letters/book ---
if npcs:
    _sender = npcs[0]["id"]
    _lid = pe.create_letter(conn, _sender, pid, "", intent="news", signed=True, origin="instrument")
    _lt = pe.load_letter(conn, _lid)
    _lt["instrument_id"] = "ins_polish_probe_news"
    _lt["state"] = "delivered_hand"
    pe.save_letter(conn, {**_lt, "id": _lid})
    _book = statecraft_api.build_letters_book(conn)
    _found_nar = None
    for _th in _book.get("threads") or []:
        for _le in _th.get("letters") or []:
            if _le.get("id") == _lid:
                _found_nar = _le.get("narration")
    check(
        "#9 incoming news letter in /api/letters/book has non-blank narration",
        isinstance(_found_nar, str) and bool(_found_nar.strip()),
        repr(_found_nar),
    )

# --- #14: privacy lock on another soul's private chamber ---
_priv_owner = npcs[0]["id"] if npcs else "ch_polish_owner"
_priv_owner_nm = npcs[0]["name"] if npcs else "Rohese"
_first_nm = _priv_owner_nm.split()[0]
_rm_named = "loc_polish_named_chamber"
_rm_plain = "loc_polish_plain_chamber"
_rm_solar = "loc_polish_solar"
for _rid, _rnm, _rrole in (
    (_rm_named, f"{_first_nm}'s Chamber", "family_chamber"),
    (_rm_plain, "East Chamber", "family_chamber"),
    (_rm_solar, "Lord's Solar", "solar"),
):
    _blob = json.dumps({"room_role": _rrole, "privacy": 3, "owner_cids": [_priv_owner]})
    conn.execute(
        "CREATE (:LocationNode {id: $id, name: $nm, type: 'Room', x: 0.0, y: 0.0, "
        "z_level: 0, polygon: '', blob: $b, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": _rid, "nm": _rnm, "b": _blob},
    )
_day_noon = 12 * 60
_locs_p = {_priv_owner: _rm_named, pid: _rm_named}
_ok1, _msg1, _kn1, _code1 = dl.door_verdict(conn, player, _rm_named, _day_noon, locations={_priv_owner: _rm_named})
check(
    "#14 named private chamber does not say 'the lord's own room'",
    (not _ok1) and _code1 == dl.PRIVACY and "the lord's own room" not in (_msg1 or "")
    and "a private chamber" in (_msg1 or ""),
    str(_msg1),
)
_ok2, _msg2, _kn2, _code2 = dl.door_verdict(conn, player, _rm_plain, _day_noon, locations={_priv_owner: _rm_plain})
check(
    "#14 unnamed private chamber does not say 'the lord's own room'",
    (not _ok2) and _code2 == dl.PRIVACY and "the lord's own room" not in (_msg2 or "")
    and "private chamber" in (_msg2 or ""),
    str(_msg2),
)
_ok3, _msg3, _kn3, _code3 = dl.door_verdict(conn, player, _rm_solar, _day_noon, locations={_priv_owner: _rm_solar})
check(
    "#14 solar still says 'the lord's own room'",
    (not _ok3) and _code3 == dl.PRIVACY and "the lord's own room" in (_msg3 or ""),
    str(_msg3),
)

# --- #16: wild _ground room reports outdoors=True matching open_sky=True ---
_wild_id = "loc_polish_pasture_ground"
conn.execute(
    "CREATE (:LocationNode {id: $id, name: 'Richbrook Grazing Pasture', type: 'Room', "
    "x: 0.0, y: 0.0, z_level: 0, polygon: '', blob: $b, footprint: '', visual_buildings: '', visual_roads: ''})",
    {"id": _wild_id, "b": json.dumps({"room_role": "wild", "style": {"kind": "outdoor"}})},
)
vs.clear_open_sky_cache(conn)
check("#16 open_sky is True for wild _ground Room", vs.open_sky(conn, _wild_id) is True)
_prev_room = main.character_locations.get(pid)
main.character_locations[pid] = _wild_id
try:
    _room_resp = main.get_room_details()
    check(
        "#16 /api/room reports outdoors=True for wild _ground Room",
        _room_resp.get("outdoors") is True,
        str(_room_resp.get("outdoors")),
    )
finally:
    if _prev_room is not None:
        main.character_locations[pid] = _prev_room

# --- #18: dungeon cell activity and scene_prompt_block have no hearth ---
_cell_id = "loc_polish_third_cell"
conn.execute(
    "CREATE (:LocationNode {id: $id, name: 'Third Cell', type: 'Room', "
    "x: 0.0, y: 0.0, z_level: -1, polygon: '', blob: $b, footprint: '', visual_buildings: '', visual_roads: ''})",
    {"id": _cell_id, "b": json.dumps({"room_role": "cell"})},
)
if npcs:
    _pris = npcs[0]["id"]
    _prev_p = main.character_locations.get(_pris)
    main.character_locations[_pris] = _cell_id
    try:
        _act_cell = main.castle_time_activity(
            conn, _pris, ["Resident", "Household", "Courtier"], "1066-01-19", 20
        )
        check(
            "#18 castle_time_activity in cell is 'Held in the cells' (never 'At the hearth')",
            _act_cell == "Held in the cells",
            repr(_act_cell),
        )
    finally:
        if _prev_p is not None:
            main.character_locations[_pris] = _prev_p
        else:
            main.character_locations.pop(_pris, None)

_cell_scene = scene_context.build_scene_context(conn, player, {pid: _cell_id})
_cell_blk = scene_context.scene_prompt_block(_cell_scene, player, npcs[0] if npcs else None, include_time=False)
check(
    "#18 scene_prompt_block for dungeon cell includes no-hearth grounding",
    ddx.DYN_SCENE_LOC_CELL_NOTE in _cell_blk,
    _cell_blk[:300],
)
_hall_scene = dict(_cell_scene, room_name="Great Hall", room_role="great_hall")
_hall_blk = scene_context.scene_prompt_block(_hall_scene, player, npcs[0] if npcs else None, include_time=False)
check(
    "#18 scene_prompt_block for Great Hall does not include cell note",
    ddx.DYN_SCENE_LOC_CELL_NOTE not in _hall_blk,
)

print(f"\n{_PASSES} passed, {len(FAILS)} failed")
if FAILS:
    for _f in FAILS:
        print(_f)
    sys.exit(1)
