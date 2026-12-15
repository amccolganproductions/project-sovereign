"""
Place-aware destinations, outdoor leave, R15 walk/lead, S2.7 handoff & S2.8 pose pin
(epic on-foot P1.2b).

Pins:
  A1  Town soul destinations hold town places + reachable building doors (by Structure
      id via _outdoor_earshot_doors) and NO keep room / NO inner Room, even when
      SLEEPS_AT points into a keep; outdoor prompt uses P12B_TEXT labels & open-places line.
  A2  Castle-grounds soul gets outdoor grounds places + the Keep door (by Structure id)
      and NO keep Room.
  A3  Indoors unchanged: a keep Room has outdoor_node=False, outdoor_destinations=None,
      and its destinations + prompt labels keep "Rooms in this keep" / DYN_FEET_OTHER_ROOMS.
  B1  leave_room outdoors (town and castle grounds) withdraws to her home/schedule
      Structure or outdoor place and NEVER lands in a Room.
  B2  PDA 'leave' outdoors (town street) uses the same path: never degrades to
      "no door she may use" and never lands in a Room.
  C1  R15 walk-proposal: with a walking-hold partner, verb="walk" accepts a Structure id
      ("Enter"), a "lot:i" id, a Settlement id ("Step outside"), and a Fortification id,
      while refusing a remote unreachable place.
  C2  R15 outdoor/cross-building lead: lead_request outdoors succeeds (no 409), resolves
      a destination Room id to its Structure id (doors key) on both goto and /life
      presence_payload (outdoor=True) while keeping the real Room id on the lead note;
      a keep lead to another building's room is accepted via threshold_step.
  D1  S2.7 scene_scope_of + 3-soul street parley leave hands off to npc_scene.
  E1  S2.8 stepping outside via move_engine.move_player pins the lord's street pose
      (door stand point) BEFORE _move_parley_hook runs _earshot_scope.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe place_destinations_probe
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

import dialogue_dynamic_prompts as ddp  # noqa: E402
import main  # noqa: E402
import move_engine  # noqa: E402
import parley_turn  # noqa: E402
import tick_engine  # noqa: E402
from db import deed_menu as dm  # noqa: E402
from db import door_state  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import dungeon  # noqa: E402
from db import earshot  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import location_chain as lc  # noqa: E402
from db import npc_scene  # noqa: E402
from db import pda_reaction as pda  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import pose_store  # noqa: E402
from db import presence_payload as pp  # noqa: E402
from db import presence_seed  # noqa: E402
from db import send_out as so  # noqa: E402

tick_engine.run_day_passes = lambda *_a, **_k: None

conn = main.conn
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def node_type_of(nid):
    r = rows("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": str(nid)})
    return r[0][0] if r else None


def mint_loc(lid, name, ltype, blob=""):
    if rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": lid}):
        return
    conn.execute(
        "CREATE (:LocationNode {id: $id, name: $nm, type: $tp, x: 0.0, y: 0.0, "
        "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 10.0, height: 10.0, "
        "z_level: 0, polygon: '', footprint: '', blob: $b, visual_buildings: '', "
        "visual_roads: ''})",
        {"id": lid, "nm": name, "tp": ltype, "b": blob})


def link_contains(parent_id, child_id):
    if not rows("MATCH (a:LocationNode {id: $a})-[:CONTAINS]->(b:LocationNode {id: $b}) "
                "RETURN a.id", {"a": parent_id, "b": child_id}):
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                     "CREATE (a)-[:CONTAINS]->(b)", {"a": parent_id, "b": child_id})


def link_connects(a_id, b_id):
    if not rows("MATCH (a:LocationNode {id: $a})-[:CONNECTS_TO]->(b:LocationNode {id: $b}) "
                "RETURN a.id", {"a": a_id, "b": b_id}):
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                     "CREATE (a)-[:CONNECTS_TO]->(b)", {"a": a_id, "b": b_id})


def mint_soul(cid, name, gender, roles, loc_id, home_id=None):
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        pg.insert_placeholder_char(
            conn, cid, name, datetime.date(1044, 6, 15), gender,
            is_noble=False, roles=roles)
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = false, "
        "c.roles = $r, c.home_id = $h",
        {"id": cid, "r": list(roles), "h": home_id or loc_id})
    move_engine._write_both(cid, home_id or loc_id)
    main.character_locations[cid] = loc_id


class _FakeMsg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, c):
        self.message = _FakeMsg(c)


class _FakeResp:
    def __init__(self, c):
        self.choices = [_FakeChoice(c)]


CANNED = ('{"thought": "…", "acts": [], "voice": "normal", "speech": "Aye.", '
          '"beat": "", "feelings": [], "mood": null, "leave_room": false, '
          '"new_purpose": false, "resolve": null, "order_response": null, '
          '"note_to_self": null}')


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = type(
            "CC", (), {"create": lambda _s, **kw: (self.calls.append(kw), _FakeResp(CANNED))[1]}
        )()


# --- Fixture: keep + grounds + town + remote county -------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
p_home = rows(
    "MATCH (p:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) "
    "RETURN r.id ORDER BY r.id LIMIT 1", {"p": pid})
keep_room = p_home[0][0] if p_home else rows(
    "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(s:LocationNode {type: 'Structure'})"
    "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id LIMIT 1")[0][0]
keep_struct = rows(
    "MATCH (s:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {id: $r}) "
    "RETURN s.id ORDER BY s.id LIMIT 1", {"r": keep_room})[0][0]
fort_id = rows(
    "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(s:LocationNode {id: $s}) "
    "RETURN f.id ORDER BY f.id LIMIT 1", {"s": keep_struct})[0][0]

# Find a Settlement in the player's county (or mint one) + a remote county town
cty_rows = rows(
    "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {id: $f}) "
    "RETURN c.id ORDER BY c.id LIMIT 1", {"f": fort_id})
county_id = cty_rows[0][0] if cty_rows else rows(
    "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
town_id = "loc_probe_p12b_town"
mint_loc(town_id, "Leawick Market", "Settlement", json.dumps({"kind": "Town"}))
link_contains(county_id, town_id)

st_shop, rm_shop = "loc_probe_p12b_shop", "loc_probe_p12b_shop_rm"
st_inn, rm_inn = "loc_probe_p12b_inn", "loc_probe_p12b_inn_rm"
st_church, rm_church = "loc_probe_p12b_church", "loc_probe_p12b_church_rm"
st_home, rm_home = "loc_probe_p12b_home", "loc_probe_p12b_home_rm"
st_far_cot, rm_far_cot = "loc_probe_p12b_farcot", "loc_probe_p12b_farcot_rm"

for sid_, snm_, sub_, rid_, rnm_, rrole_ in (
    (st_shop, "Dyer's Shop", "Dyer", rm_shop, "Dye Workroom", "shop"),
    (st_inn, "The Boar Inn", "Inn", rm_inn, "Inn Taproom", "tavern"),
    (st_church, "St. Hilda's Church", "Church", rm_church, "Nave", "church"),
    (st_home, "Saethryth's Cottage", "House", rm_home, "Cottage Hearth", "living"),
    (st_far_cot, "Wulfric's Cottage", "House", rm_far_cot, "Wulfric's Room", "living"),
):
    mint_loc(sid_, snm_, "Structure", json.dumps({"charter_subcategory": sub_}))
    mint_loc(rid_, rnm_, "Room", json.dumps({"room_role": rrole_}))
    link_contains(town_id, sid_)
    link_contains(sid_, rid_)
    link_connects(town_id, rid_)
    link_connects(rid_, town_id)

# Layout: shop door near (10, 10), inn at (80, 80), church at (110, 40),
# home at (140, 140), far private cottage at (180, 180), plus unmaterialized lot:5.
layout = {
    "version": 2, "kind": "town", "size": 240, "roads": [], "greens": [],
    "buildings": [
        {"structure_id": st_shop, "name": "Dyer's Shop", "shape": "rect",
         "x": 10.0, "z": 10.0, "w": 8.0, "l": 8.0, "angle": 0.0, "door_x": 10.0, "door_z": 10.0},
        {"structure_id": st_inn, "name": "The Boar Inn", "shape": "rect",
         "x": 80.0, "z": 80.0, "w": 10.0, "l": 10.0, "angle": 0.0, "door_x": 80.0, "door_z": 80.0},
        {"structure_id": st_church, "name": "St. Hilda's Church", "shape": "rect",
         "x": 110.0, "z": 40.0, "w": 12.0, "l": 14.0, "angle": 0.0, "door_x": 110.0, "door_z": 40.0},
        {"structure_id": st_home, "name": "Saethryth's Cottage", "shape": "rect",
         "x": 140.0, "z": 140.0, "w": 6.0, "l": 6.0, "angle": 0.0, "door_x": 140.0, "door_z": 140.0},
        {"structure_id": st_far_cot, "name": "Wulfric's Cottage", "shape": "rect",
         "x": 180.0, "z": 180.0, "w": 6.0, "l": 6.0, "angle": 0.0, "door_x": 180.0, "door_z": 180.0},
        {"structure_id": "", "name": "Bakery", "shape": "rect",
         "x": 50.0, "z": 50.0, "w": 8.0, "l": 8.0, "angle": 0.0, "door_x": 50.0, "door_z": 50.0},
    ],
}
god.save_layout(town_id, layout)

remote_town = "loc_probe_p12b_remote_town"
mint_loc(remote_town, "Faraway Burgh", "Settlement", json.dumps({"kind": "Town"}))

# Cast on the town street
dyer_id = "ch_probe_p12b_dyer"
pal_b = "ch_probe_p12b_palb"
pal_c = "ch_probe_p12b_palc"
mint_soul(dyer_id, "Saethryth Dyer", "Female", ["Resident", "Dyer"], town_id, home_id=st_home)
mint_soul(pal_b, "Edith Baker", "Female", ["Resident", "Baker"], town_id, home_id=st_inn)
mint_soul(pal_c, "Osric Weaver", "Male", ["Resident", "Weaver"], town_id, home_id=st_shop)

now_m = int(de.now_abs(conn))
move_engine._write_both(pid, town_id)
earshot.clear()
earshot.note_spots(town_id, now_m, [
    {"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False},
    {"id": pal_b, "x": 14.0, "z": 12.0, "bailey": False},
    {"id": pal_c, "x": 15.0, "z": 13.0, "bailey": False},
])

# === A1: Town destinations & outdoor prompt labels ==========================
town_dests = main._destinations_for(conn, dyer_id, with_player=True)
town_ids = {d["id"] for d in town_dests}
town_kinds = {d["id"]: d["kind"] for d in town_dests}
check("A1a town soul gets reachable building door (Dyer's Shop) keyed by Structure id",
      st_shop in town_ids and town_kinds.get(st_shop) == "door", str(town_dests))
check("A1b town soul gets town places (Inn, Church, own Cottage)",
      st_inn in town_ids and st_church in town_ids and st_home in town_ids
      and town_kinds.get(st_inn) == "in this town", str(town_dests))
check("A1c town soul gets NO Room id and NO keep room (and no far private cottage)",
      keep_room not in town_ids and rm_shop not in town_ids and st_far_cot not in town_ids
      and all(node_type_of(did) != "Room" for did in town_ids), str(town_dests))

main.active_parley_members = {pid, dyer_id}
player, npcs = main.fetch_characters(conn)
dyer = next(n for n in npcs if n["id"] == dyer_id)
fake = _FakeClient()
main.run_dialogue_generation(fake, dyer, [(player["name"], "Good day.")], conn, [player, dyer])
userm = next(m["content"] for m in fake.calls[-1]["messages"] if m["role"] == "user")
check("A1d outdoor prompt uses P12B_TEXT labels & open-places sentence, never 'Rooms in this keep'",
      ddp.DYN_FEET_KIND_DOORS in userm and ddp.DYN_FEET_KIND_TOWN in userm
      and ddp.DYN_FEET_OTHER_PLACES_OPEN in userm
      and ddp.DYN_FEET_KIND_KEEP not in userm and ddp.DYN_FEET_OTHER_ROOMS not in userm)

# A1e (B6): hollow (unvisited) shop 2 m away is offered as kind "door"; burnt lot is skipped
st_hollow = "loc_probe_p12b_hollow_shop"
st_burnt = "loc_probe_p12b_burnt_lot"
mint_loc(st_hollow, "Aelfric's Bakery", "Structure", json.dumps({"charter_subcategory": "Baker"}))
mint_loc(st_burnt, "Burnt Shed", "Structure", json.dumps({"charter_subcategory": "House", "plot_state": "burnt"}))
link_contains(town_id, st_hollow)
link_contains(town_id, st_burnt)
layout["buildings"].extend([
    {"structure_id": st_hollow, "name": "Aelfric's Bakery", "shape": "rect",
     "x": 13.0, "z": 12.0, "w": 8.0, "l": 8.0, "angle": 0.0, "door_x": 13.0, "door_z": 12.0},
    {"structure_id": st_burnt, "name": "Burnt Shed", "shape": "rect",
     "x": 11.0, "z": 12.0, "w": 6.0, "l": 6.0, "angle": 0.0, "door_x": 11.0, "door_z": 12.0},
])
god.save_layout(town_id, layout)
hd_dests = dm.outdoor_destinations(conn, town_id, dyer_id, now_min=now_m)
hd_kinds = {d["id"]: d["kind"] for d in (hd_dests or ())}
check("A1e hollow StreetPlan shop within earshot offered as 'door'; burnt plot_state skipped",
      hd_kinds.get(st_hollow) == "door" and st_burnt not in hd_kinds, str(hd_dests))

# A1f (B3): build_deed_menu never triggers cold earshot.spot_map; pose_store & street_of find speaker
_orig_spot_map = earshot.spot_map
_cold_hits = []


def _ban_cold_spot_map(*_a, **_k):
    _cold_hits.append(1)
    raise AssertionError("cold earshot.spot_map called")


earshot.clear()
earshot.spot_map = _ban_cold_spot_map
try:
    pose_store.set_pose(conn, dyer_id, {"kind": "settlement", "ref": town_id,
                                        "x": 12.0, "z": 12.0, "station": None})
    _menu_pose = dm.build_deed_menu(conn, dyer, [player, dyer], room_id=town_id, now_min=now_m)
    _pose_doors = [str(d) for d in _menu_pose.get("doors") or ()]
    _def_kept = dm._outdoor_earshot_doors(conn, town_id, dyer_id, [{"room_id": rm_shop}], now_m)
    pose_store.set_pose(conn, dyer_id, {})
    _ears_tok = earshot._CUR.set(earshot.Ears(
        "street", town=town_id, lord_xz=(11.0, 11.0), members=lambda: {pid, dyer_id}))
    try:
        _menu_ears = dm.build_deed_menu(conn, dyer, [player, dyer], room_id=town_id, now_min=now_m)
    finally:
        earshot._CUR.reset(_ears_tok)
    _ears_doors = [str(d) for d in _menu_ears.get("doors") or ()]
finally:
    earshot.spot_map = _orig_spot_map
    earshot.note_spots(town_id, now_m, [
        {"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False},
        {"id": pal_b, "x": 14.0, "z": 12.0, "bailey": False},
        {"id": pal_c, "x": 15.0, "z": 13.0, "bailey": False},
    ])
check("A1f build_deed_menu & _outdoor_earshot_doors stay cold-safe (no spot_map) and resolve via pose_store & street_of",
      not _cold_hits
      and bool(_def_kept)
      and any(rm_shop in dk for dk in _pose_doors)
      and any(rm_shop in dk for dk in _ears_doors),
      f"cold={_cold_hits} def={_def_kept} pose={_pose_doors} ears={_ears_doors}")

# === A2: Castle grounds destinations ========================================
grounds_soul = "ch_probe_p12b_grounds"
mint_soul(grounds_soul, "Gunnvor Watch", "Female", ["Guard"], fort_id, home_id=keep_struct)
g_dests = main._destinations_for(conn, grounds_soul, with_player=True)
g_ids = {d["id"] for d in g_dests}
g_kinds = {d["id"]: d["kind"] for d in g_dests}
check("A2a castle-grounds soul gets grounds place_kind + the Keep door keyed by Structure id",
      dm.place_of(conn, fort_id)["place_kind"] == "grounds"
      and dm.place_of(conn, fort_id)["dest_kind"] == "on these grounds"
      and keep_struct in g_ids and g_kinds.get(keep_struct) == "door", str(g_dests))
check("A2b castle-grounds soul gets ZERO keep Room ids",
      keep_room not in g_ids and all(node_type_of(did) != "Room" for did in g_ids),
      str(g_dests))

# A2c (B1): estate Hamlet under County resolves through blob.fort_id in location_chain, walk_reachable & threshold_step
hamlet_id = "loc_probe_p12b_hamlet"
mint_loc(hamlet_id, "Netherfield Hamlet", "Hamlet", json.dumps({"fort_id": fort_id}))
link_contains(county_id, hamlet_id)
g_dests_h = dm.outdoor_destinations(conn, fort_id, grounds_soul, now_min=now_m)
_ham_exit = so._outdoor_exit(conn, grounds_soul, hamlet_id)
check("A2c estate Hamlet offered on grounds is reachable via location_chain, walk_reachable, threshold_step & _outdoor_exit",
      any(d["id"] == hamlet_id for d in (g_dests_h or ()))
      and lc.place_of_location(conn, hamlet_id) == fort_id
      and lc.fort_of_location(conn, hamlet_id) == fort_id
      and lc.fort_of_location(conn, hamlet_id, strict=True) is None
      and move_engine.grounds_of(hamlet_id) == fort_id
      and move_engine.walk_reachable(fort_id, hamlet_id, cid=grounds_soul, locations=main.character_locations)
      and ie.threshold_step(conn, grounds_soul, fort_id, hamlet_id, main.character_locations) == hamlet_id
      and _ham_exit[0] is not None and _ham_exit[0] != hamlet_id
      and lc.with_each_other(conn, _ham_exit[0], hamlet_id)
      and node_type_of(_ham_exit[0]) != "Room",
      f"place={lc.place_of_location(conn, hamlet_id)} exit={_ham_exit}")

# === A3: Indoors unchanged ==================================================
check("A3a keep Room has outdoor_node=False and outdoor_destinations=None",
      dm.place_of(conn, keep_room)["outdoor_node"] is False
      and dm.outdoor_destinations(conn, keep_room, dyer_id) is None)
main.character_locations[dyer_id] = keep_room
move_engine._write_both(pid, keep_room)
in_dests = main._destinations_for(conn, dyer_id, with_player=True)
in_dests_2 = main._destinations_for(conn, dyer_id, with_player=True)
check("A3b indoors returns deterministic keep Room list (kinds in keep/adjoining/duty)",
      in_dests == in_dests_2 and bool(in_dests)
      and all(d["kind"] in ("in this keep", "adjoining", "duty") for d in in_dests)
      and all(node_type_of(d["id"]) == "Room" for d in in_dests), str(in_dests[:5]))
fake_in = _FakeClient()
main.run_dialogue_generation(fake_in, dyer, [(player["name"], "A word.")], conn, [player, dyer])
userm_in = next(m["content"] for m in fake_in.calls[-1]["messages"] if m["role"] == "user")
check("A3c indoor prompt keeps DYN_FEET_OTHER_ROOMS and no outdoor open-places sentence",
      ddp.DYN_FEET_OTHER_ROOMS in userm_in and ddp.DYN_FEET_OTHER_PLACES_OPEN not in userm_in)

# Put player & dyer back on town street for B/C/D/E
move_engine._write_both(pid, town_id)
main.character_locations[dyer_id] = town_id

# === B1: leave_room outdoors (materialised -> threshold Room; hollow -> Structure) ===
ex_id, ex_nm = parley_turn._exit_destination(main, conn, dyer_id)
check("B1a town leave_room exit picks her home Structure (never a Room)",
      ex_id == st_home and node_type_of(ex_id) == "Structure", f"{ex_id} ({ex_nm})")
ie.depart_after_parley(conn, dyer_id, now_m, locations=main.character_locations,
                       dest=ex_id, via_send_to=True)
check("B1b after depart_after_parley outdoors to materialised home, soul enters its threshold Room",
      main.character_locations.get(dyer_id) == rm_home
      and main.character_locations.get(dyer_id) != keep_room,
      str(main.character_locations.get(dyer_id)))

main.character_locations[grounds_soul] = fort_id
gx_id, gx_nm = parley_turn._exit_destination(main, conn, grounds_soul)
check("B1c castle-grounds leave_room exit never picks a Room",
      gx_id is not None and node_type_of(gx_id) != "Room", f"{gx_id} ({gx_nm})")

st_hollow = "loc_probe_p12b_hollow"
mint_loc(st_hollow, "Aldith's Hut", "Structure", json.dumps({"charter_subcategory": "House"}))
link_contains(town_id, st_hollow)
hollow_soul = "ch_probe_p12b_hollow"
mint_soul(hollow_soul, "Aldith Spinner", "Female", ["Resident", "Spinner"], town_id, home_id=st_hollow)
ie.depart_after_parley(conn, hollow_soul, now_m, locations=main.character_locations,
                       dest=st_hollow, via_send_to=True)
check("B1d depart_after_parley outdoors to a hollow Structure keeps landing on the Structure id",
      main.character_locations.get(hollow_soul) == st_hollow
      and node_type_of(main.character_locations.get(hollow_soul)) == "Structure",
      str(main.character_locations.get(hollow_soul)))

# B1e (B7): _outdoor_exit fallback skips ruin/burnt/empty/spare lots and prefers public buildings
town_b7 = "loc_probe_p12b_b7_town"
mint_loc(town_b7, "Ashby Market", "Settlement", json.dumps({"kind": "Town"}))
link_contains(county_id, town_b7)
st_b7_ruin = "loc_probe_p12b_b7_0_ruin"
st_b7_house = "loc_probe_p12b_b7_1_house"
st_b7_inn = "loc_probe_p12b_b7_2_inn"
mint_loc(st_b7_ruin, "Burnt Barn", "Structure", json.dumps({"plot_state": "burnt"}))
mint_loc(st_b7_house, "Aldred's Cottage", "Structure", json.dumps({"charter_subcategory": "House"}))
mint_loc(st_b7_inn, "The Oak Tavern", "Structure", json.dumps({"charter_subcategory": "Inn"}))
for _b7s in (st_b7_ruin, st_b7_house, st_b7_inn):
    link_contains(town_b7, _b7s)
stranger_b7 = "ch_probe_p12b_stranger"
mint_soul(stranger_b7, "Wulfstan Stranger", "Male", ["Traveler"], town_b7, home_id=remote_town)
_b7_ex = so._outdoor_exit(conn, stranger_b7, town_b7)
town_b7_ruins = "loc_probe_p12b_b7_allruin"
mint_loc(town_b7_ruins, "Ruined Wick", "Settlement", json.dumps({"kind": "Town"}))
link_contains(county_id, town_b7_ruins)
st_b7_empty = "loc_probe_p12b_b7_empty"
mint_loc(st_b7_empty, "Empty Lot", "Structure", json.dumps({"plot_state": "empty"}))
link_contains(town_b7_ruins, st_b7_empty)
_b7_none = so._outdoor_exit(conn, stranger_b7, town_b7_ruins)
check("B1e _outdoor_exit fallback skips burnt/empty lots and prefers a public building",
      _b7_ex[0] == st_b7_inn and _b7_none == (None, None),
      f"ex={_b7_ex} none={_b7_none}")

# === B2: PDA 'leave' outdoors ===============================================
main.character_locations[dyer_id] = town_id
pda_dest = pda._leave(conn, dyer_id, "Saethryth Dyer", town_id,
                      main.character_locations, now_m)
check("B2a PDA leave outdoors to materialised home succeeds and enters its threshold Room",
      bool(pda_dest) and main.character_locations.get(dyer_id) == rm_home,
      f"dest={pda_dest}, loc={main.character_locations.get(dyer_id)}")

main.character_locations[hollow_soul] = town_id
pda_hollow = pda._leave(conn, hollow_soul, "Aldith Spinner", town_id,
                        main.character_locations, now_m)
check("B2b PDA leave outdoors to hollow Structure succeeds and lands on the Structure id",
      bool(pda_hollow) and main.character_locations.get(hollow_soul) == st_hollow,
      f"dest={pda_hollow}, loc={main.character_locations.get(hollow_soul)}")

# === B3: A1 seam — Structure door locks, already-inside, and presence_seed ==
main.character_locations[dyer_id] = town_id
door_state.set_state(conn, town_id, rm_home, "bolted", pal_b, rm_home, now_m, until=now_m + 60)
try:
    step_st = ie.threshold_step(conn, dyer_id, town_id, st_home, main.character_locations, now_m)
    check("B3a threshold_step to materialised Structure returns its threshold Room (not Structure id)",
          step_st == rm_home, str(step_st))
    held_st = ie.send_to(conn, town_id, dyer_id, "Saethryth Dyer", st_home, "Saethryth's Cottage",
                         main.character_locations, now_m, why="probe")
    check("B3b send_to to locked/bolted materialised Structure is held (does not bypass door_locks)",
          held_st == "held" and main.character_locations.get(dyer_id) == town_id,
          f"got={held_st}, loc={main.character_locations.get(dyer_id)}")
    pda_locked = pda._leave(conn, dyer_id, "Saethryth Dyer", town_id,
                            main.character_locations, now_m)
    check("B3c PDA leave to locked/bolted materialised Structure is refused (does not bypass door_locks)",
          pda_locked is None and main.character_locations.get(dyer_id) == town_id,
          f"dest={pda_locked}, loc={main.character_locations.get(dyer_id)}")
finally:
    door_state.clear(conn, town_id, rm_home)

main.character_locations[dyer_id] = rm_inn
check("B3d soul already inside a Structure does not walk out to reach it (threshold_step=None, send_to=already)",
      ie.threshold_step(conn, dyer_id, rm_inn, st_inn, main.character_locations, now_m) is None
      and ie.send_to(conn, town_id, dyer_id, "Saethryth Dyer", st_inn, "The Boar Inn",
                     main.character_locations, now_m, why="probe") == "already",
      f"step={ie.threshold_step(conn, dyer_id, rm_inn, st_inn, main.character_locations, now_m)}")

# Non-resident (anchored to st_home) sitting on bare st_inn -> seated into rm_inn on entry
main.character_locations[dyer_id] = st_inn
presence_seed.seed_structure_presence(conn, st_inn, main.character_locations, player_id=pid)
check("B3e seed_structure_presence seats a live non-resident on bare Structure id into entrance Room",
      main.character_locations.get(dyer_id) == rm_inn,
      str(main.character_locations.get(dyer_id)))

# === B4: A2 — topology cache invalidation on materialisation & world switch =
check("B4a hollow Structure caches empty threshold_rooms before materialisation",
      ie.threshold_rooms(conn, st_hollow) == [] and st_hollow in ie._THRESHOLDS,
      str(ie._THRESHOLDS.get(st_hollow)))
rm_hollow = "loc_probe_p12b_hollow_rm"
god._insert_nodes_edges(
    conn,
    [{"id": rm_hollow, "name": "Hut Hearth", "type": "Room",
      "x": 0.0, "y": 0.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0,
      "width": 6.0, "height": 6.0, "z_level": 0, "polygon": "",
      "blob": {"room_role": "living"}}],
    [{"type": "CONTAINS", "from": st_hollow, "to": rm_hollow},
     {"type": "CONNECTS_TO", "from": town_id, "to": rm_hollow,
      "locked": False, "lock_dc": 0, "path": "", "kind": "normal"},
     {"type": "CONNECTS_TO", "from": rm_hollow, "to": town_id,
      "locked": False, "lock_dc": 0, "path": "", "kind": "normal"}],
)
main.character_locations[hollow_soul] = town_id
check("B4b _insert_nodes_edges clears topology cache so threshold_rooms & threshold_step see new Room",
      ie.threshold_rooms(conn, st_hollow) == [rm_hollow]
      and ie.threshold_step(conn, hollow_soul, town_id, st_hollow, main.character_locations, now_m) == rm_hollow,
      f"thr={ie.threshold_rooms(conn, st_hollow)}")
ie._town_geo(conn, town_id)
ie._ground_stage(conn, main.character_locations)
ie.reset_town_memos()
check("B4c reset_town_memos clears all topology caches",
      not ie._STRUCT_OF and not ie._THRESHOLDS and not ie._PLACE_OF
      and not ie._THR_OUTS and not ie._GROUND_STAGE and not ie._TOWN_GEO,
      f"sizes={(len(ie._STRUCT_OF), len(ie._THRESHOLDS), len(ie._PLACE_OF), len(ie._THR_OUTS), len(ie._GROUND_STAGE), len(ie._TOWN_GEO))}")

# === C1: R15 walk-proposal with a walking-hold partner ======================
main.character_locations[dyer_id] = town_id
move_engine._write_both(pid, town_id)
ie.clear_held_poses()
ie._notes.clear()
ie.begin_pose(conn, "hold_hands", [pid, dyer_id], now_m, main.character_locations)
main.active_parley_members = {pid, dyer_id}
player, npcs = main.fetch_characters(conn)

_b, _e, _a, reach_st, _c, _v, _ls = main._execute_player_tokens(
    conn, player, npcs,
    [{"verb": "walk", "place_id": st_inn, "place_name": "The Boar Inn", "target_cid": dyer_id}],
    now_m)
check("C1a walking-hold walk to Structure id ('Enter') is accepted",
      (reach_st or {}).get("verb") == "walk" and (reach_st or {}).get("place_id") == st_inn,
      str(reach_st))

_b, _e, _a, reach_lot, _c, _v, _ls = main._execute_player_tokens(
    conn, player, npcs,
    [{"verb": "walk", "place_id": "lot:5", "target_cid": dyer_id}],
    now_m)
check("C1b walking-hold walk to 'lot:i' id is accepted and resolves lot name",
      (reach_lot or {}).get("verb") == "walk" and (reach_lot or {}).get("place_id") == "lot:5"
      and (reach_lot or {}).get("place_name") == "Bakery",
      str(reach_lot))

_b, _e, _a, reach_rem, _c, _v, _ls = main._execute_player_tokens(
    conn, player, npcs,
    [{"verb": "walk", "place_id": remote_town, "place_name": "Faraway Burgh", "target_cid": dyer_id}],
    now_m)
check("C1c walking-hold walk to remote settlement is still refused",
      reach_rem is None, str(reach_rem))

# Indoors -> "Step outside" to town_id
move_engine._write_both(pid, rm_inn)
main.character_locations[dyer_id] = rm_inn
ie.begin_pose(conn, "hold_hands", [pid, dyer_id], now_m, main.character_locations)
player, npcs = main.fetch_characters(conn)
_b, _e, _a, reach_out, _c, _v, _ls = main._execute_player_tokens(
    conn, player, npcs,
    [{"verb": "walk", "place_id": town_id, "place_name": "Leawick Market", "target_cid": dyer_id}],
    now_m)
check("C1d walking-hold 'Step outside' from building Room to town id is accepted",
      (reach_out or {}).get("verb") == "walk" and (reach_out or {}).get("place_id") == town_id,
      str(reach_out))

# Keep Room -> Fortification id ("Step outside")
move_engine._write_both(pid, keep_room)
main.character_locations[dyer_id] = keep_room
ie.begin_pose(conn, "hold_hands", [pid, dyer_id], now_m, main.character_locations)
player, npcs = main.fetch_characters(conn)
_b, _e, _a, reach_fort, _c, _v, _ls = main._execute_player_tokens(
    conn, player, npcs,
    [{"verb": "walk", "place_id": fort_id, "target_cid": dyer_id}],
    now_m)
check("C1e walking-hold 'Step outside' from keep Room to Fortification id is accepted",
      (reach_fort or {}).get("verb") == "walk" and (reach_fort or {}).get("place_id") == fort_id,
      str(reach_fort))

# C1f (B4): shut_in (without dungeon.confined) blocks both walk_reachable fallbacks
_orig_shut_in = dl.shut_in
dl.shut_in = lambda _c, _cid, _rm, _now, _locs=None: _rm == rm_inn
try:
    _not_conf = not dungeon.confined(dyer_id, conn)
    _wr_out_shut = move_engine.walk_reachable(rm_inn, town_id, cid=dyer_id, locations=main.character_locations)
    _wr_lot_shut = move_engine.walk_reachable(rm_inn, "lot:5", cid=dyer_id, locations=main.character_locations)
finally:
    dl.shut_in = _orig_shut_in
check("C1f walk_reachable blocks step-out and lot:i when door_locks.shut_in holds (even if not confined)",
      _not_conf and not _wr_out_shut and not _wr_lot_shut,
      f"not_conf={_not_conf} out={_wr_out_shut} lot={_wr_lot_shut}")
ie.clear_held_poses()

# === C2: R15 outdoor & cross-building leads =================================
move_engine._write_both(pid, town_id)
main.character_locations[dyer_id] = town_id
earshot.note_spots(town_id, now_m, [
    {"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False},
])
pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town_id, "x": 11.0, "z": 11.0, "station": None})
main.active_parley_members = {pid, dyer_id}
lead_res = main.lead_request(dyer_id, main.LeadRequest(room_id=rm_inn, room_name="Inn Taproom"))
check("C2a outdoor lead_request succeeds (no 409) and resolves Room dest to Structure id",
      lead_res.get("accepted") is True
      and (lead_res.get("goto") or {}).get("room_id") == st_inn,
      str(lead_res))
check("C2b stored lead note retains real Room id while outdoor presence_payload maps it to Structure id",
      (ie.lead_info(dyer_id) or {}).get("dest") == rm_inn
      and (ie.lead_info(dyer_id, conn=conn, outdoor=True) or {}).get("dest") == st_inn,
      f"in={ie.lead_info(dyer_id)} out={ie.lead_info(dyer_id, conn=conn, outdoor=True)}")
life_rows = [{"id": dyer_id, "name": "Saethryth Dyer"}]
pp.enrich_presence_rows(conn, pid, life_rows, outdoor=True)
check("C2c presence_payload(outdoor=True) emits Structure id as lead.dest",
      (life_rows[0].get("lead") or {}).get("dest") == st_inn, str(life_rows[0].get("lead")))

# Cross-building lead: from inside shop Room to inn Room (via threshold_step)
move_engine._write_both(pid, rm_shop)
main.character_locations[dyer_id] = rm_shop
ie._notes.clear()
cross_v = ie._begin_lead(conn, town_id, dyer_id, "Saethryth Dyer", rm_inn, "Inn Taproom",
                         pid, main.character_locations, now_m)
check("C2d cross-building lead (shop Room -> inn Room) begins via threshold_step",
      cross_v == "lead:begin", str(cross_v))
ie._notes.clear()

# === D1: S2.7 3-soul street talk hands off on leave =========================
if npc_scene.live():
    npc_scene.close("probe cleanup")
move_engine._write_both(pid, town_id)
main.character_locations[pal_b] = town_id
main.character_locations[pal_c] = town_id
main.active_parley_members = {pid, pal_b, pal_c}
main.session_history = [("Edith Baker", "A brisk morning."), ("Osric Weaver", "Aye, cold.")]
check("D1a scene_scope_of resolves both fort rooms and street towns",
      npc_scene.scene_scope_of(conn, keep_room) == fort_id
      and npc_scene.scene_scope_of(conn, town_id) == town_id,
      f"keep={npc_scene.scene_scope_of(conn, keep_room)} town={npc_scene.scene_scope_of(conn, town_id)}")
lv_res = main.post_parley_leave()
sc_after = npc_scene.live()
check("D1b post_parley_leave on a 3-soul street talk hands off to npc_scene",
      bool(lv_res.get("talks_on")) and sc_after is not None
      and sc_after.get("fort") == town_id and sc_after.get("room") == town_id,
      f"res={lv_res} sc={None if not sc_after else (sc_after.get('fort'), sc_after.get('room'))}")
if npc_scene.live():
    npc_scene.close("probe cleanup")

# === E1: S2.8 travel pins street pose BEFORE _move_parley_hook ==============
move_engine._write_both(pid, rm_shop)
pose_store.set_pose(conn, pid, {"kind": "room", "ref": rm_shop, "x": 1.0, "z": 1.0, "station": None})
seen_in_hook = {}
orig_hook = move_engine._parley_hook


def _spy_hook(old_n, new_n, n_typ, evs, noop=False, **kw):
    with main._earshot_scope():
        e = earshot.current()
        seen_in_hook["pose"] = pose_store.get_pose(conn, pid)
        seen_in_hook["lord_xz"] = e.lord_xz if e else None
        seen_in_hook["mode"] = e.mode if e else None
    return orig_hook(old_n, new_n, n_typ, evs, noop=noop, **kw) if orig_hook else False


move_engine._parley_hook = _spy_hook
try:
    move_engine.move_player(town_id, charge_minutes=False, run_schedule=False)
finally:
    move_engine._parley_hook = orig_hook

check("E1 stepping outside pins lord street pose BEFORE _move_parley_hook runs _earshot_scope",
      (seen_in_hook.get("pose") or {}).get("ref") == town_id
      and seen_in_hook.get("mode") == "street"
      and seen_in_hook.get("lord_xz") is not None,
      str(seen_in_hook))

# === E2 (B2): _pin_street_pose uses fort frame on joined fort_id, town frame on town_id ===
_orig_cl = move_engine.castle_link
_orig_fort_lay = god.load_cached_layout(fort_id)
_fake_link = {
    "town_id": town_id,
    "fort_id": fort_id,
    "feat": {"keep_door": {"sill": [999.0, 999.0], "stand": [999.0, 999.0]}, "lots": []},
}
_fort_lay_b2 = {
    "version": 2, "kind": "castle_grounds", "size": 120, "roads": [], "greens": [],
    "buildings": [
        {"structure_id": keep_struct, "name": "Keep", "shape": "rect",
         "x": 20.0, "z": 30.0, "w": 12.0, "l": 12.0, "angle": 0.0, "door_x": 20.0, "door_z": 30.0},
    ],
}
try:
    god.save_layout(fort_id, _fort_lay_b2)
    move_engine.castle_link = lambda nid: _fake_link if nid in (town_id, fort_id) else _orig_cl(nid)
    move_engine._pin_street_pose(pid, fort_id, keep_struct, old_node=keep_room)
    _pose_fort = pose_store.get_pose(conn, pid) or {}
    move_engine._pin_street_pose(pid, town_id, keep_struct, old_node=keep_room)
    _pose_town = pose_store.get_pose(conn, pid) or {}
finally:
    move_engine.castle_link = _orig_cl
    if _orig_fort_lay is not None:
        god.save_layout(fort_id, _orig_fort_lay)
check("E2 _pin_street_pose uses fort StreetPlan frame on joined fort_id and town frame on town_id",
      _pose_fort.get("ref") == fort_id
      and abs(float(_pose_fort.get("x", 0.0)) - 20.0) <= 5.0
      and abs(float(_pose_fort.get("z", 0.0)) - 30.0) <= 5.0
      and _pose_town.get("ref") == town_id
      and float(_pose_town.get("x", 0.0)) == 999.0
      and float(_pose_town.get("z", 0.0)) == 999.0,
      f"fort={_pose_fort} town={_pose_town}")

# === E3 (B5): resolve_target materializes hollow Structure interior before raising ===
# (its own hollow building: the bakery minted for A1e - section B4 fills Aldith's Hut, which
#  rebinds st_hollow, before this runs)
st_hollow = "loc_probe_p12b_hollow_shop"
_had_none = move_engine.entrance_room_of(st_hollow) is None
_res_rm, _res_tp, _res_from = move_engine.resolve_target(st_hollow)
_orphan_st = "loc_probe_p12b_orphan_st"
mint_loc(_orphan_st, "Orphan Shed", "Structure", "")
_orphan_raised = False
try:
    move_engine.resolve_target(_orphan_st)
except move_engine.MoveTargetMissing:
    _orphan_raised = True
check("E3 resolve_target materializes hollow Structure interior and still raises MoveTargetMissing on orphan",
      _had_none and _res_tp == "Room" and _res_from == st_hollow
      and node_type_of(_res_rm) == "Room" and _orphan_raised,
      f"had_none={_had_none} res={(_res_rm, _res_tp, _res_from)} orphan_raised={_orphan_raised}")

# === F1 (w1gate C5): lot:i walking-hold arrival matches only its own structure & nameless lot ===
move_engine._write_both(pid, town_id)
main.character_locations[dyer_id] = town_id
pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": town_id, "x": 11.0, "z": 11.0, "station": None})
earshot.note_spots(town_id, now_m, [{"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False}])
ie.clear_held_poses()
ie._notes.clear()
ie.clear_player_walk()
ie.begin_pose(conn, "hold_hands", [pid, dyer_id], now_m, main.character_locations)
main.active_parley_members = {pid, dyer_id}
ie.set_player_walk(pid, "lot:5", dyer_id)
try:
    main.travel_to_room(main.TravelRequest(room_id=st_shop))
    check("F1a entering a DIFFERENT building does not mark a lot:5 player_walk arrived",
          (ie.player_walk() or {}).get("place_id") == "lot:5", str(ie.player_walk()))
    layout["buildings"][5]["structure_id"] = st_inn
    god.save_layout(town_id, layout)
    move_engine._write_both(pid, town_id)
    main.character_locations[dyer_id] = town_id
    ie.begin_pose(conn, "hold_hands", [pid, dyer_id], now_m, main.character_locations)
    main.active_parley_members = {pid, dyer_id}
    ie.set_player_walk(pid, "lot:5", dyer_id)
    main.travel_to_room(main.TravelRequest(room_id=st_inn))
    check("F1b entering the lot's OWN materialized structure marks lot:5 player_walk arrived",
          ie.player_walk() is None, str(ie.player_walk()))
finally:
    layout["buildings"][5]["structure_id"] = ""
    god.save_layout(town_id, layout)
    ie.clear_player_walk()
    ie.clear_held_poses()
_pt_src = open(parley_turn.__file__, encoding="utf-8").read()
check("F1c parley_turn resolves nameless lot:i requests via move_engine._lot_slot",
      "_me_rq._lot_slot(_r_pid, _cur_room_rq)" in _pt_src
      and (move_engine._lot_slot("lot:5", town_id) or {}).get("name") == "Bakery")

# === F2 (w1gate C6): leader door pass into her own private building + _judge_party kept =========
from db import door_locks as _dl_f2  # noqa: E402
# door_locks.door_verdict bars daytime entry to a BARRED_KINDS room only when
# privacy >= 3 and an owner is inside (_owners_inside > 0): seat co-owner pal_b
# inside while dyer_id stands outside on town_id leading the lord into st_home.
conn.execute(
    "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
    {"id": rm_home,
     "b": json.dumps({"room_role": "family_chamber", "privacy": 3,
                      "owner_cids": [dyer_id, pal_b]})})
_dl_f2._door_grants.pop((pid, rm_home), None)
try:
    move_engine._write_both(pid, town_id)
    main.character_locations[dyer_id] = town_id
    main.character_locations[pal_b] = rm_home
    ie._notes.clear()
    _lord_alone_ok = _dl_f2.door_verdict(
        conn, {"id": pid}, rm_home, now_m, locations=main.character_locations)[0]
    _dyer_ok = _dl_f2.door_state(
        conn, {"id": dyer_id}, rm_home, now_m, locations=main.character_locations)[0]
    check("F2a substrate: rm_home bars the lord alone and admits its owner",
          _lord_alone_ok is False and _dyer_ok is True,
          f"lord={_lord_alone_ok} owner={_dyer_ok}")
    _lv_f2 = ie._begin_lead(conn, town_id, dyer_id, "Saethryth Dyer", st_home,
                            "Saethryth's Cottage", pid, main.character_locations, now_m)
    main.active_parley_members = {pid, dyer_id}
    _mv_f2, _bar_f2 = None, None
    try:
        _mv_f2 = move_engine.move_player(st_home, charge_minutes=False, run_schedule=False)
    except move_engine.MoveBarred as _be_f2:
        _bar_f2 = str(_be_f2)
    check("F2b leader taking lord into her own private building (dest=st_home) passes her door",
          _lv_f2 == "lead:begin" and _bar_f2 is None and (_mv_f2 or {}).get("room_id") == rm_home,
          f"lv={_lv_f2} bar={_bar_f2} mv={_mv_f2}")
finally:
    conn.execute(
        "MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
        {"id": rm_home, "b": json.dumps({"room_role": "living"})})
    main.character_locations[pal_b] = town_id

move_engine._write_both(pid, town_id)
main.character_locations[dyer_id] = st_home
ie._notes.clear()
ie._note(dyer_id)["lead_arrived"] = {
    "dest": st_home, "dest_name": "Saethryth's Cottage",
    "name": "Saethryth Dyer", "t_cid": pid,
}
main.active_parley_members = {pid, dyer_id}
_jp_f2 = main._judge_party(town_id, rm_home)
check("F2c _judge_party treats a leader standing on Structure st_home as kept at rm_home",
      dyer_id in _jp_f2["kept"] and dyer_id not in _jp_f2["carried"], str(_jp_f2))
move_engine.move_player(st_home, charge_minutes=False, run_schedule=False)
check("F2d entering st_home pops lead_arrived and seats the waiting leader into rm_home",
      not ie._note(dyer_id).get("lead_arrived")
      and main.character_locations.get(dyer_id) == rm_home,
      f"note={ie._note(dyer_id)} loc={main.character_locations.get(dyer_id)}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
