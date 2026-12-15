"""Wild menu probe (Living Places epic 2, Open Country phase 6): forage, fish, walk, sit by the
water, and eating from the satchel.

The wild's places offered the lord nothing to DO, and a bought loaf sat in the satchel forever (food
ItemNodes could not be eaten). This probe holds the server half of the fix.

M1  THE MENU BY PLACE (db/wild_menu.menu_for_room): forage in a forest, scrub, hills and fen (and a
    cabin's, a ruin's grounds), fish where there is water (river, fen, shore, the shack, the ferry),
    walk anywhere wild, sit by the water where there is water; NEVER fish or sit where the scene has
    no water, however the kind is named (a Fishing Shack on a dry plain); a built landmark offers its
    acts on the open ground before its door (S6, the look spike: open-air rooms only, never a walled
    one); a castle room has no menu
M2  THE MENU BY SEASON AND LIGHT: the finds follow the season (spring herbs, summer berries, autumn
    nuts / mushrooms / berries, winter next to nothing); forage and fish are shut in full dark (with
    a reason), walk and sit never are
M3  FORAGE AND FISH through the act lane's primitive: the items are minted with `blob.good_key`, owned
    by the lord, and the verb's minutes (60 / 90) are billed on the world clock; the same lord,
    place, day and act fall the same way; a picked-over ground is harder; a refusal bills nothing and
    mints nothing; a place that does not offer the act refuses it
M4  THE DICE: Patient and Diligent help (whole words: Impatient does not); a shack's nets and a
    forest's cover ease the roll; winter forage is nigh impossible and yields at most one; a bad
    mushroom comes only from a partial failure of an autumn forage
M5  RAW FOODS are goods (the food class, a penny) with a food value, and a counter that buys food
    buys them (trade_engine's own counter sees them; a smith's does not)
M6  EAT FROM THE SATCHEL (POST /api/inventory/eat): a loaf and a berry fill hunger by their food
    values and the item is deleted; someone else's item, a non-food item and a stranger's id are
    refused with nothing moved; the satchel read says which items are food
M7  A BAD MUSHROOM: eating it gives a day's Ill with source `forage`, which can never fester to
    death (NO_FATALITY_SOURCES); a good mushroom gives nothing; a real fever already on him is left
M8  A SHARED WALK: a companion who follows him or sits in his parley, in his room, gets +social and
    ONE memory with the exact string, the lord ONE with his; once a day (no flood); a companion
    elsewhere does not walk; a walk alone eases only
M9  THE WIRE: act_payload and /api/act's own function carry `wild`; /api/room carries `wild_menu`

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe wild_menu_probe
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
import act_engine  # noqa: E402
import inventory_api  # noqa: E402
import tick_engine  # noqa: E402

# This probe jumps GameState.current_date across seasons and up to six years
# (1066..1071 via find_day) without advancing every daily engine's stored
# cursor; billing a forage act through act_engine._finish -> post_tick ->
# schedule_day_passes would otherwise replay hundreds/thousands of days of
# war, needs, town_growth and religion catch-up. This probe tests wild_menu,
# not the day passes (same pattern as dark_probe.py:69).
tick_engine.run_day_passes = lambda *_a, **_k: None
from db import challenge  # noqa: E402
from db import door_locks  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import needs  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402
from db import trade_catalog as tc  # noqa: E402
from db import trade_engine  # noqa: E402
from db import venue_life as vl  # noqa: E402
from db import wild_menu as wm  # noqa: E402
from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior  # noqa: E402

conn = main.conn
L = main.character_locations
tte.ensure_temp_traits_schema(conn)


def rows(q, p=None):
    return ph.rows(conn, q, p)


PID, PNAME = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id")[0]
PLAYER = {"id": PID, "name": PNAME, "roles": ["Player"]}
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)

SUMMER = datetime.date(1066, 7, 10)
SPRING = datetime.date(1066, 4, 10)
AUTUMN = datetime.date(1066, 10, 10)
WINTER = datetime.date(1067, 1, 10)


def set_clock(minute, day=None):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day or TODAY, "t": int(minute)})


def reset():
    ie._notes.clear()
    main.active_parley_members.clear()
    oc.reset_caches()
    vl.reset_caches()


def stand(room):
    main.dev_teleport(room)
    L[PID] = room
    return room


def first_room(sid):
    return move_engine.entrance_room_of(sid)


def keys_at(room, day=SUMMER, minute=9 * 60):
    set_clock(minute, day)
    menu = wm.menu_for_room(conn, PID, room, L)
    return None if menu is None else sorted(r["key"] for r in menu)


def set_traits(names):
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.hidden_traits = []",
                 {"c": PID, "t": list(names)})


_GIVEN = [0]


def give(owner, good_key, bad=False):
    """An item minted as trade_engine.buy mints a bought good."""
    _GIVEN[0] += 1
    iid = f"item_wmprobe_{_GIVEN[0]}"
    blob = {"good_key": good_key, "prov": {"bought": "wm_probe", "day": 1}}
    if bad:
        blob["bad"] = True
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                 {"id": iid, "n": tc.good_name(good_key), "v": tc.good_price(good_key), "b": json.dumps(blob)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": owner, "i": iid})
    return iid


def items_of(cid):
    out = []
    for iid, name, raw in rows("MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                               "RETURN i.id, i.name, coalesce(i.blob, '') ORDER BY i.id", {"c": cid}):
        try:
            b = json.loads(raw) if raw else {}
        except ValueError:
            b = {}
        out.append({"id": iid, "name": name, "blob": b})
    return out


def found_items():
    return [i for i in items_of(PID) if (i["blob"].get("prov") or {}).get("found")]


def energy(cid=PID):
    return (needs.read(conn, cid, de.now_abs(conn)) or {}).get("energy")


def reset_log(sid):
    row = rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid})[0][0]
    b = json.loads(row) if row else {}
    b.pop("wild_log", None)
    conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b", {"s": sid, "b": json.dumps(b)})


def mk_node(nid, name, ntype, blob=None, x=300.0, y=300.0):
    return {"id": nid, "name": name, "type": ntype, "x": x, "y": y, "elevation": 1.0,
            "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0, "blob": blob}


def mk_struct(nid, name, blob, x=301.0, y=301.0):
    d = mk_node(nid, name, "Structure", blob, x, y)
    d.update({"local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0})
    return d


# ===== the fixtures ==================================================================
county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
POINTS = {"forest": ("loc_wm_pt_forest", "WM Forest", "Forest"),
          "river": ("loc_wm_pt_river", "WM Riverbank", "Riverbank"),
          "fen": ("loc_wm_pt_fen", "WM Fen", "Wetlands"),
          "plain": ("loc_wm_pt_plain", "WM Plain", "Plains"),
          "hills": ("loc_wm_pt_hills", "WM Hills", "Hills"),
          "coast": ("loc_wm_pt_coast", "WM Coast", "Coastline"),
          "peak": ("loc_wm_pt_peak", "WM Peak", "Mountainside")}
SHACK, CABIN, RUINS, QUARRY, DRYSHACK = ("loc_wm_lm_shack", "loc_wm_lm_cabin", "loc_wm_lm_ruins",
                                         "loc_wm_lm_quarry", "loc_wm_lm_dryshack")
LANDMARKS = [(SHACK, "WM Fishing Shack", "Fishing Shack", "river"),
             (CABIN, "WM Hunter's Cabin", "Hunter's Cabin", "forest"),
             (RUINS, "WM Overgrown Ruins", "Overgrown Ruins", "forest"),
             (QUARRY, "WM Quarry", "Quarry", "hills"),
             (DRYSHACK, "WM Dry Fishing Shack", "Fishing Shack", "plain")]
_nodes = [mk_node(pid_, name, biome, x=300.0 + 3 * i) for i, (pid_, name, biome) in enumerate(POINTS.values())]
_edges = [{"type": "CONTAINS", "from": county, "to": pid_} for pid_, _n, _b in POINTS.values()]
for sid_, name, kind, pt in LANDMARKS:
    _nodes.append(mk_struct(sid_, name, {"kind": kind, "charter_subcategory": kind}, x=330.0))
    _edges.append({"type": "CONTAINS", "from": POINTS[pt][0], "to": sid_})
_insert_nodes_edges(conn, _nodes, _edges)

SCENE = {k: oc.ensure_point_scene(conn, v[0]) for k, v in POINTS.items()}
for sid_, _n, _k, _p in LANDMARKS:
    ensure_structure_interior(conn, sid_)
# THE LOOK SPIKE (S1, S6): a built landmark HOSTS its place -- the open ground before its door is its own wild
# room, its entrance -- and the wild is offered only in an OPEN-AIR room, never in its walled ones
WALLED = {sid_: first_room(sid_) for sid_ in (SHACK, CABIN, DRYSHACK)}
for sid_ in WALLED:
    oc.ensure_landmark_host(conn, sid_)
SCENE_ROOM = {k: first_room(s) for k, s in SCENE.items()}
SHACK_ROOM, CABIN_ROOM, RUINS_ROOM, QUARRY_ROOM, DRY_ROOM = (first_room(s) for s in
                                                              (SHACK, CABIN, RUINS, QUARRY, DRYSHACK))
check("substrate: seven point scenes and five landmark places stand",
      all(SCENE_ROOM.values()) and all((SHACK_ROOM, CABIN_ROOM, RUINS_ROOM, QUARRY_ROOM, DRY_ROOM)),
      str((SCENE_ROOM, SHACK_ROOM, CABIN_ROOM, RUINS_ROOM, QUARRY_ROOM, DRY_ROOM)))

fort = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")[0][0]
from db.generate_on_demand import ensure_poi_structures  # noqa: E402
import world_api  # noqa: E402
# A marked lone fort's estate is planned on the worker first; with estate.BACKGROUND set by
# world_api, ensure_poi_structures raises estate.Busy unless we wait off-lock first (84e222a1).
world_api._estate_ready(fort, 600.0)
ensure_poi_structures(conn, fort)
CASTLE_ROOM = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                   "WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fort})[0][0]

needs.activate_player(conn, PID, 9 * 60)
set_traits([])


# ===== M1: THE MENU BY PLACE ==========================================================
reset()
check("M1 a forest offers forage and walk (no water: no fish, no sit)",
      keys_at(SCENE_ROOM["forest"]) == ["forage", "walk"], str(keys_at(SCENE_ROOM["forest"])))
check("M1 a riverbank offers fish, sit by the water and walk (no cover: no forage)",
      keys_at(SCENE_ROOM["river"]) == ["fish", "sit_water", "walk"], str(keys_at(SCENE_ROOM["river"])))
check("M1 a fen offers all four", keys_at(SCENE_ROOM["fen"]) == ["fish", "forage", "sit_water", "walk"],
      str(keys_at(SCENE_ROOM["fen"])))
check("M1 a plain (dry, bare) offers only a walk", keys_at(SCENE_ROOM["plain"]) == ["walk"],
      str(keys_at(SCENE_ROOM["plain"])))
check("M1 hills offer forage and walk", keys_at(SCENE_ROOM["hills"]) == ["forage", "walk"],
      str(keys_at(SCENE_ROOM["hills"])))
check("M1 a coast offers fish, sit and walk (the sea is water)",
      keys_at(SCENE_ROOM["coast"]) == ["fish", "sit_water", "walk"], str(keys_at(SCENE_ROOM["coast"])))
check("M1 a mountainside offers only a walk", keys_at(SCENE_ROOM["peak"]) == ["walk"],
      str(keys_at(SCENE_ROOM["peak"])))
check("M1 a Fishing Shack's open ground (the wild room before its door) offers fish, sit and walk (a building "
      "by the water)", SHACK_ROOM == oc.wild_room_id(SHACK) and keys_at(SHACK_ROOM) == ["fish", "sit_water", "walk"],
      str((SHACK_ROOM, keys_at(SHACK_ROOM))))
check("M1 a Hunter's Cabin's open ground offers forage and walk",
      CABIN_ROOM == oc.wild_room_id(CABIN) and keys_at(CABIN_ROOM) == ["forage", "walk"], str(keys_at(CABIN_ROOM)))
upper = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                            "WHERE r.type = 'Room' AND r.z_level <> 0 RETURN r.id ORDER BY r.id", {"s": CABIN})]
check("M1 the cabin's sleeping loft (walled, upstairs) has no menu",
      bool(upper) and all(keys_at(r) is None for r in upper), str(upper))
check("M1 S6: a WALLED room on the ground floor has no menu either (the cabin's hall, the shack's): the wild is "
      "offered in open-air rooms only", all(keys_at(r) is None for r in WALLED.values()),
      str({k: keys_at(r) for k, r in WALLED.items()}))
check("M1 an outdoor landmark (a quarry in the hills, ruins in a forest) offers by its ground",
      keys_at(QUARRY_ROOM) == ["forage", "walk"] and keys_at(RUINS_ROOM) == ["forage", "walk"],
      str((keys_at(QUARRY_ROOM), keys_at(RUINS_ROOM))))
dry = wm.place_of(conn, DRY_ROOM)
check("M1 NEVER fish or sit where the scene has no water: a Fishing Shack on a dry plain offers only a walk",
      dry is not None and dry["water"] is None and keys_at(DRY_ROOM) == ["walk"],
      str((dry and dry["water"], keys_at(DRY_ROOM))))
INLAND_RIV_PT, INLAND_LAKE_PT, INLAND_FAR_PT = ("loc_wm_pt_inland_riv", "loc_wm_pt_inland_lake", "loc_wm_pt_inland_far")
_insert_nodes_edges(conn, [
    mk_node(INLAND_RIV_PT, "WM Inland River Plain", "Plains",
            blob={"setting": {"v": 1, "map_radius": 0.5, "coast": None,
                              "river": {"dist": 0.05, "through": True, "crossings": [],
                                        "flow_bearing_deg": 90.0, "width": 1.5, "bearing_deg": 180.0}}}, x=340.0),
    mk_node(INLAND_LAKE_PT, "WM Inland Lake Hills", "Hills",
            blob={"setting": {"v": 1, "map_radius": 0.5, "river": None,
                              "coast": {"dist": 0.3, "bearing_deg": 90.0, "kind": "shore", "lake": True}}}, x=343.0),
    mk_node(INLAND_FAR_PT, "WM Far River Plain", "Plains",
            blob={"setting": {"v": 1, "map_radius": 0.5, "coast": None,
                              "river": {"dist": 0.6, "through": True, "crossings": [],
                                        "flow_bearing_deg": 90.0, "width": 1.5, "bearing_deg": 180.0}}}, x=346.0),
], [{"type": "CONTAINS", "from": county, "to": p_} for p_ in (INLAND_RIV_PT, INLAND_LAKE_PT, INLAND_FAR_PT)])
INLAND_RIV_SID = oc.ensure_point_scene(conn, INLAND_RIV_PT)
INLAND_LAKE_SID = oc.ensure_point_scene(conn, INLAND_LAKE_PT)
INLAND_FAR_SID = oc.ensure_point_scene(conn, INLAND_FAR_PT)
INLAND_RIV_ROOM = first_room(INLAND_RIV_SID)
INLAND_LAKE_ROOM = first_room(INLAND_LAKE_SID)
INLAND_FAR_ROOM = first_room(INLAND_FAR_SID)
riv_pay = oc.scene_payload(conn, INLAND_RIV_SID)
lake_pay = oc.scene_payload(conn, INLAND_LAKE_SID)
far_pay = oc.scene_payload(conn, INLAND_FAR_SID)
riv_menu = wm.menu_for_room(conn, PID, INLAND_RIV_ROOM, L) or []
check("M1 an inland point with a river through it has scene payload water == 'river' and offers 'Sit by the water'",
      riv_pay is not None and riv_pay["water"] == "river" and "sit_water" in keys_at(INLAND_RIV_ROOM)
      and any(r["key"] == "sit_water" and r["label"] == "Sit by the water" for r in riv_menu),
      str((riv_pay, keys_at(INLAND_RIV_ROOM))))
check("M1 an inland point with a lake shore has water == 'lake' and offers sit_water; a river past 200 m has no water",
      lake_pay is not None and lake_pay["water"] == "lake" and "sit_water" in keys_at(INLAND_LAKE_ROOM)
      and far_pay is not None and far_pay["water"] is None and "sit_water" not in (keys_at(INLAND_FAR_ROOM) or []),
      str((lake_pay, far_pay, keys_at(INLAND_FAR_ROOM))))
check("M1 a castle room has no wild menu", keys_at(CASTLE_ROOM) is None)
check("M1 a bare room id and nobody placed are no wild place",
      wm.menu_for_room(conn, PID, None, L) is None and wm.menu_for_room(conn, PID, "no_such_room", L) is None)
# pure: by kind alone (the + list), by biome alone
check("M1 offered(): a kind enters the table by its own name (ruins on a dry plain still have cover)",
      wm.offered({"biome": "Plains", "kind": "Overgrown Ruins", "water": None}, "forage")[0]
      and not wm.offered({"biome": "Plains", "kind": "Plains", "water": None}, "forage")[0])
check("M1 offered(): no water, no fish and no sit, whatever the kind",
      not any(wm.offered({"biome": b, "kind": k, "water": None}, a)[0]
              for b in ("Riverbank", "Plains") for k in ("Fishing Shack", "Ferry Crossing", "Riverbank")
              for a in ("fish", "sit_water")))
check("M1 every key the tables name is a real biome or kind (no second list)",
      set(wm.FORAGE_BIOMES) | set(wm.FISH_BIOMES) <= set(oc.BIOMES)
      and set(wm.FORAGE_KINDS) | set(wm.FISH_KINDS) <= set(oc.KINDS))
check("M1 the minutes live in one table: forage 60, fish 90, walk 45, sit 30",
      wm.MINUTES == {"forage": 60, "fish": 90, "walk": 45, "sit_water": 30})

# ===== M2: SEASON AND LIGHT ==========================================================
FOREST_ROOM = SCENE_ROOM["forest"]


def forage_row(day, minute=9 * 60):
    set_clock(minute, day)
    return next(r for r in wm.menu_for_room(conn, PID, FOREST_ROOM, L) if r["key"] == "forage")


check("M2 spring offers herbs, summer berries, autumn nuts / mushrooms / berries, winter nuts",
      [forage_row(d)["finds"] for d in (SPRING, SUMMER, AUTUMN, WINTER)]
      == [["herbs"], ["berries"], ["nuts", "mushrooms", "berries"], ["nuts"]],
      str([forage_row(d)["finds"] for d in (SPRING, SUMMER, AUTUMN, WINTER)]))
check("M2 the season rides the row; winter's hint says little grows",
      forage_row(WINTER)["season"] == "winter" and "little" in forage_row(WINTER)["hint"].lower()
      and forage_row(AUTUMN)["season"] == "autumn")
dark_menu = {r["key"]: r for r in (set_clock(60, SUMMER) or wm.menu_for_room(conn, PID, SCENE_ROOM["fen"], L))}
check("M2 in full dark forage and fish are shut, each with a reason; walk and sit are open",
      not dark_menu["forage"]["available"] and dark_menu["forage"]["reason"]
      and not dark_menu["fish"]["available"] and dark_menu["fish"]["reason"]
      and dark_menu["walk"]["available"] and dark_menu["sit_water"]["available"]
      and dark_menu["walk"]["reason"] is None, str(dark_menu))
noon_menu = {r["key"]: r for r in (set_clock(12 * 60, SUMMER) or wm.menu_for_room(conn, PID, SCENE_ROOM["fen"], L))}
check("M2 by day all four are open, each row carries label and minutes",
      all(r["available"] for r in noon_menu.values())
      and noon_menu["sit_water"]["label"] == "Sit by the water" and noon_menu["fish"]["minutes"] == 90)


# ===== helpers for finding a day the dice fall as wanted ==================================
def days(months, years=range(1066, 1072)):
    for y in years:
        for m in months:
            for d in range(1, 29):
                yield datetime.date(y, m, d)


def try_for(act, day, sid, ease, tmod=0, attempt=0, pid=PID):
    season = wm.season_of(day)
    key = wm.roll_key(pid, sid, day.toordinal(), act, attempt)
    r = wm.roll_for(act, season, key, ease, tmod, attempt)
    return r, wm.haul(act, season, r["band"], key)


def find_day(act, months, sid, ease, pred, tmod=0, years=range(1066, 1072)):
    for day in days(months, years):
        r, h = try_for(act, day, sid, ease, tmod)
        if pred(r, h):
            return day
    return None


FOREST_PLACE = wm.place_of(conn, FOREST_ROOM)
RIVER_PLACE = wm.place_of(conn, SCENE_ROOM["river"])
SHACK_PLACE = wm.place_of(conn, SHACK_ROOM)
F_EASE = wm.offered(FOREST_PLACE, "forage")[1]
R_EASE = wm.offered(RIVER_PLACE, "fish")[1]
S_EASE = wm.offered(SHACK_PLACE, "fish")[1]
FOREST_SID, RIVER_SID, SHACK_SID = FOREST_PLACE["sid"], RIVER_PLACE["sid"], SHACK_PLACE["sid"]
AUTUMN_MONTHS, WINTER_MONTHS = (9, 10, 11), (12, 1, 2)

# ===== M4 (pure part first): THE DICE =====================================================
set_traits(["Patient"])
check("M4 Patient helps a fishing lord more than a forager",
      wm.trait_mod("fish", wm._actor_sheet(conn, PID)) == 12 and wm.trait_mod("forage", wm._actor_sheet(conn, PID)) == 6)
set_traits(["Diligent"])
check("M4 Diligent helps a forager most",
      wm.trait_mod("forage", wm._actor_sheet(conn, PID)) == 10 and wm.trait_mod("fish", wm._actor_sheet(conn, PID)) == 5)
set_traits(["Patient", "Diligent"])
check("M4 both add", wm.trait_mod("forage", wm._actor_sheet(conn, PID)) == 16)
set_traits(["Impatient"])
check("M4 Impatient is NOT Patient (whole words)",
      wm.trait_mod("fish", wm._actor_sheet(conn, PID)) == 0 and wm.trait_mod("forage", wm._actor_sheet(conn, PID)) == 0)
set_traits([])
check("M4 no traits, no modifier", wm.trait_mod("fish", wm._actor_sheet(conn, PID)) == 0)
check("M4 a forest's cover and a shack's nets ease the roll over a plain bank",
      F_EASE > 0 and S_EASE > R_EASE and wm.offered(FOREST_PLACE, "forage")[1] == wm.FORAGE_BIOMES["Forest"])
# a day when the same d100 would have failed at a plain bank but the shack's nets bring it home
nets_day = None
for _d in days((5, 6, 7, 8)):
    _key = wm.roll_key(PID, "same_place", _d.toordinal(), "fish", 0)
    _bank = wm.roll_for("fish", wm.season_of(_d), _key, R_EASE)
    _shack = wm.roll_for("fish", wm.season_of(_d), _key, S_EASE)
    if _bank["band"] != "success" and _shack["band"] == "success":
        nets_day = _d
        break
check("M4 a fish is easier at a Fishing Shack: a day the same d100 lands at the shack and not at the bank",
      nets_day is not None)
wins = {s: 0 for s in ("spring", "summer", "autumn", "winter")}
tries = {s: 0 for s in wins}
bare_winter_wins = bare_winter_tries = 0
winter_caps_ok = winter_nothing_else = True
# Sample 20 years (1,680 days/season) so world-dependent PID hashing cannot
# cross the bound by binomial noise: DC 92 is 9% on bare ground (ease 0) and
# 17% in a forest (F_EASE +8, where 336 samples had sigma ~2.05% and hit 0.211).
for _d in days(range(1, 13), years=range(1066, 1086)):
    _s = wm.season_of(_d)
    _r, _h = try_for("forage", _d, FOREST_SID, F_EASE)
    tries[_s] += 1
    if _r["band"] == "success":
        wins[_s] += 1
    if _s == "winter":
        winter_caps_ok = winter_caps_ok and len(_h["items"]) <= wm.WINTER_FORAGE_CAP
        winter_nothing_else = winter_nothing_else and all(i["good_key"] == "nuts" and not i["bad"] for i in _h["items"])
        _rb0, _ = try_for("forage", _d, FOREST_SID, 0)
        bare_winter_tries += 1
        if _rb0["band"] == "success":
            bare_winter_wins += 1
rate = {s: wins[s] / max(1, tries[s]) for s in wins}
bare_winter = bare_winter_wins / max(1, bare_winter_tries)
check("M4 winter forage is nigh impossible (a tenth of days on bare ground, ~17% in a forest) and far thinner than autumn's",
      bare_winter < 0.13 and rate["winter"] < 0.22 and rate["autumn"] > 0.5 and rate["winter"] < rate["spring"],
      str((rate, bare_winter)))
check("M4 winter yields at most one item and never a mushroom", winter_caps_ok and winter_nothing_else)
bad_seen = []
bad_where = True
for act in ("forage", "fish"):
    for _d in days(range(1, 13), years=range(1066, 1070)):
        _r, _h = try_for(act, _d, FOREST_SID, F_EASE)
        for it in _h["items"]:
            if it["bad"]:
                bad_seen.append((act, wm.season_of(_d), _r["band"], it["good_key"]))
                bad_where = bad_where and act == "forage" and wm.season_of(_d) == "autumn" \
                    and _r["band"] == "partial_failure" and it["good_key"] == "mushrooms" and len(_h["items"]) == 1
check("M4 a bad mushroom comes ONLY from a partial failure of an autumn forage that was after mushrooms, "
      "one at a time", bool(bad_seen) and bad_where, str(bad_seen[:3]))
check("M4 a good haul is three of a find (two fish); a little is one",
      any(len(try_for("forage", _d, FOREST_SID, F_EASE)[1]["items"]) == 3 for _d in days(AUTUMN_MONTHS))
      and any(len(try_for("fish", _d, RIVER_SID, R_EASE)[1]["items"]) == 2 for _d in days((5, 6, 7)))
      and any(try_for("forage", _d, FOREST_SID, F_EASE)[1]["outcome"] == "little" for _d in days(AUTUMN_MONTHS)))

# ===== M3: FORAGE AND FISH ===============================================================
reset()
stand(FOREST_ROOM)
good_day = find_day("forage", AUTUMN_MONTHS, FOREST_SID, F_EASE, lambda r, h: r["band"] == "success")
check("M3 substrate: an autumn day when the forest gives a good haul exists", good_day is not None)
set_clock(9 * 60, good_day)
reset_log(FOREST_SID)
p1 = wm.plan(conn, PID, PNAME, "forage", L)
p2 = wm.plan(conn, PID, PNAME, "forage", L)
check("M3 plan: the same lord, place, day and act fall the same way (roll and haul)",
      p1["ok"] and p1["roll"] == p2["roll"] and p1["haul"] == p2["haul"] and p1["narration"] == p2["narration"])
check("M3 plan: it is keyed on (lord, place, day, act, attempt) and nothing else",
      p1["key"] == wm.roll_key(PID, FOREST_SID, good_day.toordinal(), "forage", 0))
before_items = {i["id"] for i in items_of(PID)}
t0 = de.now_abs(conn)
res = act_engine.perform_act(conn, PLAYER, "forage")
t1 = de.now_abs(conn)
mine = [i for i in found_items() if i["id"] not in before_items]
target = p1["haul"]["target"]
check("M3 forage lands: ok, not refused, a good haul of three of the day's find",
      res["ok"] and not res["refused"] and res["wild"]["outcome"] == "good" and len(mine) == 3
      and all(i["blob"]["good_key"] == target for i in mine), str((res.get("narration"), mine)))
check("M3 a lord who forages before ever opening his satchel still has his starter kit (the mint grants it first)",
      inventory_api._starter_marked(PID) and any(i["name"].startswith("Signet Ring") for i in items_of(PID)),
      str([i["name"] for i in items_of(PID)]))
check("M3 the items are ItemNodes owned by the lord, named for their good, valued at its price",
      all(i["name"] == tc.good_name(target) for i in mine)
      and all(r[0] == tc.good_price(target) for r in rows(
          "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN i.value",
          {"c": PID, "ids": [i["id"] for i in mine]})))
check("M3 the verb's 60 minutes are billed on the world clock", t1 - t0 == 60 and res["minutes"] == 60,
      f"{t1 - t0} / {res['minutes']}")
check("M3 the narration is plain text naming what was found; the beat a witness reads is a starred line",
      isinstance(res["narration"], str) and "an hour" in res["narration"]
      and (res["history_line"] or "").startswith("*") and PNAME in res["history_line"])
p3 = wm.plan(conn, PID, PNAME, "forage", L)
check("M3 a picked-over ground is harder: the second try today is attempt 1, twelve harder, keyed apart",
      p3["roll"]["attempt"] == 1 and p3["roll"]["dc"] == p1["roll"]["dc"] + wm.DEPLETION_PER_ATTEMPT
      and p3["key"] != p1["key"])
reset_log(FOREST_SID)
set_clock(9 * 60, good_day)
before2 = {i["id"] for i in items_of(PID)}
res2 = act_engine.perform_act(conn, PLAYER, "forage")
mine2 = [i for i in found_items() if i["id"] not in before2]
check("M3 the same day on the same ground, the log reset, brings home the same haul again",
      res2["ok"] and [i["blob"]["good_key"] for i in mine2] == [i["blob"]["good_key"] for i in mine]
      and res2["wild"]["band"] == res["wild"]["band"])

# fish at a riverbank
reset()
stand(SCENE_ROOM["river"])
fish_day = find_day("fish", (5, 6, 7, 8), RIVER_SID, R_EASE, lambda r, h: r["band"] == "success")
set_clock(9 * 60, fish_day)
reset_log(RIVER_SID)
before3 = {i["id"] for i in items_of(PID)}
t0 = de.now_abs(conn)
resf = act_engine.perform_act(conn, PLAYER, "fish")
t1 = de.now_abs(conn)
fish = [i for i in found_items() if i["id"] not in before3]
check("M3 fish lands: a good catch of two fresh fish carrying good_key, 90 minutes billed",
      resf["ok"] and len(fish) == 2 and all(i["blob"]["good_key"] == "fresh_fish" for i in fish)
      and t1 - t0 == 90 and resf["minutes"] == 90, str((resf.get("narration"), fish, t1 - t0)))
# a little: a partial success is one
little_day = find_day("fish", (5, 6, 7, 8), RIVER_SID, R_EASE, lambda r, h: r["band"] == "partial_success")
set_clock(9 * 60, little_day)
reset_log(RIVER_SID)
before4 = {i["id"] for i in items_of(PID)}
resl = act_engine.perform_act(conn, PLAYER, "fish")
check("M3 a partial success is a little: one fish", resl["wild"]["outcome"] == "little"
      and len([i for i in found_items() if i["id"] not in before4]) == 1)
# nothing
nothing_day = find_day("fish", (5, 6, 7, 8), RIVER_SID, R_EASE, lambda r, h: r["band"] == "full_failure")
set_clock(9 * 60, nothing_day)
reset_log(RIVER_SID)
before5 = {i["id"] for i in items_of(PID)}
t0 = de.now_abs(conn)
resn = act_engine.perform_act(conn, PLAYER, "fish")
check("M3 a failed try is nothing: no item, but the time is spent",
      resn["ok"] and resn["wild"]["outcome"] == "nothing" and resn["wild"]["found"] == []
      and not [i for i in found_items() if i["id"] not in before5] and de.now_abs(conn) - t0 == 90)

# refusals bill nothing and mint nothing
reset()
stand(SCENE_ROOM["river"])
set_clock(60, SUMMER)
n_before, t0 = len(items_of(PID)), de.now_abs(conn)
rd = act_engine.perform_act(conn, PLAYER, "fish")
check("M3 in full dark the fish is refused in fiction: nothing minted, no minute billed",
      rd["refused"] and not rd["ok"] and rd["minutes"] == 0 and rd["narration"]
      and len(items_of(PID)) == n_before and de.now_abs(conn) == t0, str(rd))
set_clock(9 * 60, SUMMER)
stand(SCENE_ROOM["plain"])
rf = act_engine.perform_act(conn, PLAYER, "fish")
rg = act_engine.perform_act(conn, PLAYER, "forage")
check("M3 a place that does not offer the act refuses it (fish and forage on a bare dry plain)",
      rf["refused"] and rg["refused"] and rf["minutes"] == 0 and rg["narration"], str((rf, rg)))
stand(DRY_ROOM)
check("M3 a Fishing Shack on a dry plain refuses the fish", act_engine.perform_act(conn, PLAYER, "fish")["refused"])
stand(SCENE_ROOM["river"])
check("M3 a riverbank refuses forage (no cover) and a sit with no water refuses elsewhere",
      act_engine.perform_act(conn, PLAYER, "forage")["refused"])
stand(CASTLE_ROOM)
rc = act_engine.perform_act(conn, PLAYER, "forage")
check("M3 a castle room refuses all four, with the act lane's own refusal shape",
      all(act_engine.perform_act(conn, PLAYER, a)["refused"] for a in ("forage", "fish", "walk", "sit_water"))
      and rc["ok"] is False and rc["events"] == [] and rc["roll"] is None)
npc = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.name IS NOT NULL RETURN c.id, c.name "
           "ORDER BY c.id LIMIT 1")[0]
stand(FOREST_ROOM)
rn = act_engine.perform_act(conn, {"id": npc[0], "name": npc[1], "roles": []}, "forage")
check("M3 only the lord may take the wild's verbs (an NPC's act lane has none)", rn["refused"])
stand(SCENE_ROOM["fen"])
set_clock(9 * 60, SUMMER)
# M1 vitals (2026-12-07): ease retired; sit_water routes pastime comfort via affect.comfort.
from db import affect as _aff_wm
_aff_wm.reset_memo()
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": PID})
rs = act_engine.perform_act(conn, PLAYER, "sit_water")
check("M3 sit by the water: 30 minutes, pastime comfort relieves stress, nothing minted",
      rs["ok"] and rs["minutes"] == 30 and _aff_wm.get_stress(conn, PID) < 50 and rs["wild"]["found"] == [],
      f"stress={_aff_wm.get_stress(conn, PID)} {rs.get('wild')}")
stand(SCENE_ROOM["plain"])
rs2 = act_engine.perform_act(conn, PLAYER, "sit_water")
check("M3 sit by the water is refused where there is no water", rs2["refused"])

# ===== M5: RAW FOODS =====================================================================
RAW = ("berries", "nuts", "mushrooms", "herbs", "fresh_fish")
check("M5 the raw foods are GOODS in the food class at a penny (a farthing to a penny: the file's unit is "
      "whole pence)", all(k in tc.GOODS and tc.good_class(k) == tc.CLS_FOOD and tc.good_price(k) == 1 for k in RAW))
check("M5 every one carries a food value, and the existing loaf, cheese, salt fish and honey do too",
      all(tc.food_value(k) > 0 for k in RAW + ("loaf", "cheese_wheel", "salt_fish", "honey_pot"))
      and tc.food_value("berries") == 8 and tc.food_value("loaf") == 25
      and tc.food_value("ale_gallon") == 0 and tc.food_value("sword") == 0 and tc.food_value("no_such") == 0)
check("M5 every food value is a food-class good and below a whole meal (40) bar provisions",
      all(k in tc.GOODS and tc.good_class(k) == tc.CLS_FOOD for k in tc.FOOD_VALUE)
      and all(v < 40 for k, v in tc.FOOD_VALUE.items() if k != "provisions_day"))
check("M5 the season's finds are all raw foods", all(g in tc.GOODS for gs in wm.SEASON_FINDS.values() for g in gs))
settlement = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' OR s.type = 'Village' "
                  "RETURN s.id ORDER BY s.id LIMIT 1")[0][0]
for sid_, name, sub in (("wm_bakery", "WM Bakery", "Bakery"), ("wm_forge", "WM Forge", "Blacksmith")):
    conn.execute("CREATE (n:LocationNode {id: $i, name: $n, type: 'Structure', polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
                 {"i": sid_, "n": name, "b": json.dumps({"charter_subcategory": sub,
                                                         "parent_settlement_id": settlement})})
berry = give(PID, "berries")
fishy = give(PID, "fresh_fish")
view = trade_engine.counter_view(conn, PID, "wm_bakery")
sell_ids = {s["item_id"]: s for s in view.get("sellables", [])}
check("M5 a bakery's counter lists the foraged berries and fish as sellable, at an offer of a penny or more",
      view.get("ok") and berry in sell_ids and fishy in sell_ids and (sell_ids[berry]["offer_d"] or 0) >= 1
      and not sell_ids[berry]["refused"], str(view.get("sellables")))
view_f = trade_engine.counter_view(conn, PID, "wm_forge")
check("M5 a smith's counter has no use for them", view_f.get("ok") and berry not in
      {s["item_id"] for s in view_f.get("sellables", [])})
gold0 = int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": PID})[0][0])
sold = trade_engine.sell(conn, PID, "wm_bakery", berry)
gold1 = int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": PID})[0][0])
check("M5 selling a berry at the bakery pays at least a penny and the item is gone",
      sold.get("ok") and gold1 - gold0 >= 1 and berry not in {i["id"] for i in items_of(PID)}, str(sold))

# ===== M6: EAT FROM THE SATCHEL ===============================================================
reset()
stand(FOREST_ROOM)
set_clock(10 * 60, SUMMER)
now = de.now_abs(conn)
loaf, berries = give(PID, "loaf"), give(PID, "berries")
# the starter kit's Hunting Knife: an item with no blob at all
conn.execute("CREATE (i:ItemNode {id: 'item_wmprobe_knife', name: 'Hunting Knife', value: 15, bonus: 'utility'})")
conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'item_wmprobe_knife'}) CREATE (c)-[:OWNS_ITEM]->(i)",
             {"c": PID})
# M1 vitals (2026-12-07): hunger bar retired; needs.eat lifts energy (+EAT_ENERGY), stamps last_meal_min,
# and applies meal comfort (stress relief).
_aff_wm.reset_memo()
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50, c.last_meal_min = 0", {"c": PID})
needs.set_level(conn, PID, now, energy=40)
inv = inventory_api.get_inventory(PID)
by_id = {i["id"]: i for i in inv["items"]}
knife = by_id.get("item_wmprobe_knife")
check("M6 the satchel read says which items are food (the food value of each) and which are not",
      by_id[loaf]["food"] == 25 and by_id[berries]["food"] == 8 and knife is not None and knife["food"] is None,
      str((by_id[loaf].get("food"), by_id[berries].get("food"), knife and knife.get("food"))))
r_loaf = inventory_api.eat_from_satchel(inventory_api.EatRequest(item_id=loaf))
lm_loaf = int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.last_meal_min, 0)", {"c": PID})[0][0])
check("M6 a loaf eaten lifts energy (+EAT_ENERGY), comforts stress, stamps meal, deletes item, narrates",
      r_loaf["ok"] and not r_loaf["refused"] and (energy() or 0) >= 40 + needs.EAT_ENERGY - 1
      and _aff_wm.get_stress(conn, PID) < 50 and lm_loaf == now
      and loaf not in {i["id"] for i in items_of(PID)}
      and not rows("MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": loaf})
      and r_loaf["narration"] and r_loaf["ate"]["good_key"] == "loaf",
      f"energy={energy()} stress={_aff_wm.get_stress(conn, PID)} lm={lm_loaf}/{now} {r_loaf}")
e_pre_b = energy() or 0
r_b = wm.eat_item(conn, PID, berries, de.now_abs(conn))
check("M6 a berry eaten lifts energy and is gone", r_b["ok"] and (energy() or 0) >= e_pre_b + needs.EAT_ENERGY - 1
      and berries not in {i["id"] for i in items_of(PID)}, f"energy={e_pre_b}->{energy()} {r_b}")
other = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
theirs = give(other, "loaf")
e0 = energy()
r_t = wm.eat_item(conn, PID, theirs, de.now_abs(conn))
check("M6 eating someone else's item is refused: nothing moved, theirs still theirs",
      r_t["refused"] and not r_t["ok"] and energy() == e0
      and any(i["id"] == theirs for i in items_of(other)) and r_t["narration"], str(r_t))
sword = give(PID, "sword")
r_s = wm.eat_item(conn, PID, sword, de.now_abs(conn))
r_k = wm.eat_item(conn, PID, knife["id"], de.now_abs(conn))
r_ale = wm.eat_item(conn, PID, give(PID, "ale_gallon"), de.now_abs(conn))
r_x = wm.eat_item(conn, PID, "item_no_such", de.now_abs(conn))
check("M6 a sword, the starter knife (no blob), a gallon of ale and a stranger's id are not food: refused, "
      "nothing moved, nothing deleted",
      all(r["refused"] and not r["ok"] for r in (r_s, r_k, r_ale, r_x)) and energy() == e0
      and sword in {i["id"] for i in items_of(PID)} and knife["id"] in {i["id"] for i in items_of(PID)})
check("M6 full energy still eats (energy clamps at 100)",
      (needs.set_level(conn, PID, de.now_abs(conn), energy=98) or True)
      and wm.eat_item(conn, PID, give(PID, "cheese_wheel"), de.now_abs(conn))["ok"]
      and energy() == 100)
bad_item = give(PID, "mushrooms", bad=True)
bad_row = next(i for i in inventory_api.get_inventory(PID)["items"] if i["id"] == bad_item)
check("M6 the satchel read never leaks a bad mushroom's mark: it reads as food like any other, its blob clean "
      "(the mark stays on the node, where eat_item reads it)",
      bad_row["food"] == 8 and "bad" not in json.loads(bad_row["blob"])
      and items_of(PID)[[i["id"] for i in items_of(PID)].index(bad_item)]["blob"].get("bad") is True)

# ===== M7: THE BAD MUSHROOM ===================================================================
reset()
stand(FOREST_ROOM)
bad_day = find_day("forage", AUTUMN_MONTHS, FOREST_SID, F_EASE,
                   lambda r, h: r["band"] == "partial_failure" and h["items"] and h["items"][0]["bad"])
check("M7 substrate: an autumn day when the forest brings home a bad mushroom exists", bad_day is not None)
set_clock(9 * 60, bad_day)
reset_log(FOREST_SID)
b0 = {i["id"] for i in items_of(PID)}
rb = act_engine.perform_act(conn, PLAYER, "forage")
badi = [i for i in found_items() if i["id"] not in b0]
check("M7 a partial failure on a mushroom forage brings home ONE mushroom marked blob.bad; nothing in the "
      "narration or the wire says so",
      rb["ok"] and len(badi) == 1 and badi[0]["blob"]["good_key"] == "mushrooms" and badi[0]["blob"].get("bad") is True
      and not any(w in (rb["narration"] or "").lower() for w in ("bad", "sick", "poison", "rot"))
      # (a KEY or a name, never a substring of the dump: b, a and d are hex digits,
      # so a uuid item id could spell "bad" and flake this check one run in ~400)
      and all("bad" not in f and "bad" not in str(f.get("name") or "").lower()
              for f in rb["wild"].get("found") or []), str((rb.get("narration"), badi)))
now = de.now_abs(conn)
needs.set_level(conn, PID, now, energy=40)
tte.remove_temp_trait(conn, PID, "Ill")
re_ = wm.eat_item(conn, PID, badi[0]["id"], now)
cards = tte.get_active_temp_traits(conn, PID, now)
ill = next((c for c in cards if c.get("trait") == "Ill"), None)
check("M7 eating it gives a day's Ill with source `forage` (and still lifts energy): a sev-1 sickness condition (B1: no timer)",
      re_["ok"] and re_["ill"] is True and ill is not None and ill.get("source") == "forage"
      and isinstance(ill.get("cond"), dict) and ill["cond"].get("sev") == 1
      and (energy() or 0) >= 40 + needs.EAT_ENERGY - 1 and "sick" in re_["narration"],
      f"energy={energy()} {(re_, ill)}")
check("M7 `forage` can never fester to death: it is in NO_FATALITY_SOURCES, may_fester says no (a real "
      "sickness still may)",
      "forage" in tte.NO_FATALITY_SOURCES and tte.may_fester(ill) is False
      and tte.may_fester({"trait": "Ill", "source": "event"}) is True
      and tte.may_fester({"trait": "Feverish", "source": "forage"}) is False)
# NB the sweep itself (tick_temp_traits) has never run -- its query does not parse (docs/OPEN_ITEMS.md; the
# vampire bite probe reaches the roll through its gate the same way) -- so the gate may_fester is what is tested.
# a good mushroom: no sickness
good_m = find_day("forage", AUTUMN_MONTHS, FOREST_SID, F_EASE,
                  lambda r, h: r["band"] == "success" and h["target"] == "mushrooms")
set_clock(9 * 60, good_m)
reset_log(FOREST_SID)
g0 = {i["id"] for i in items_of(PID)}
act_engine.perform_act(conn, PLAYER, "forage")
goods = [i for i in found_items() if i["id"] not in g0]
tte.remove_temp_trait(conn, PID, "Ill")
now = de.now_abs(conn)
rg_ = wm.eat_item(conn, PID, goods[0]["id"], now)
check("M7 a good mushroom (a success) carries no mark and gives no sickness",
      len(goods) == 3 and not any(i["blob"].get("bad") for i in goods) and rg_["ok"] and rg_["ill"] is False
      and not any(c.get("trait") == "Ill" for c in tte.get_active_temp_traits(conn, PID, now)))
# a fever already on him is left as it is
tte.add_temp_trait(conn, PID, "Feverish", 600, now, source="event")
badi2 = give(PID, "mushrooms", bad=True)
rf_ = wm.eat_item(conn, PID, badi2, now)
check("M7 a real fever already on him is left alone: the bad mushroom adds no Ill and does not swap the source",
      rf_["ok"] and rf_["ill"] is False and not any(c.get("trait") == "Ill" for c in
                                                    tte.get_active_temp_traits(conn, PID, now))
      and any(c.get("trait") == "Feverish" and c.get("source") == "event"
              for c in tte.get_active_temp_traits(conn, PID, now)))
tte.remove_temp_trait(conn, PID, "Feverish")

# ===== M8: A SHARED WALK ======================================================================
reset()


def adults(n):
    """n grown souls whose bars run with normal social drain (a Shy/Autistic/Schizoid
    soul drains <=0.45 over a 45-minute walk, rounding 40 back to 40)."""
    out = []
    now_s = de.now_abs(conn)
    for cid, dob in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                         "AND coalesce(c.is_placeholder, false) = false "
                         "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL RETURN c.id, c.dob ORDER BY c.id"):
        age = vl._age_on(dob, TODAY)
        if (age is not None and 20 <= age <= 50 and cid not in ie._journey_riders()
                and needs.activate(conn, cid, 9 * 60)
                and needs.rate("social", needs.sheet_for(conn, cid, now_s)) >= 0.8):
            out.append(cid)
        if len(out) >= n:
            break
    return out


WA, WB, WC = adults(3)
FIRST = min(WA, WB)
WALK_DAY = datetime.date(1066, 6, 15)
set_clock(9 * 60, WALK_DAY)
stand(FOREST_ROOM)
FOREST_NAME = rows("MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": FOREST_SID})[0][0]
for cid in (WA, WB, WC):
    needs.activate(conn, cid, de.now_abs(conn))
L[WA] = L[WB] = FOREST_ROOM
L[WC] = SCENE_ROOM["river"]
armed = ie._begin_follow(conn, None, WA, "a companion", {"cid": PID, "name": "the lord", "is_player": True},
                         L, [], PID, [], de.now_abs(conn), reason="probe", max_min=240, on_lost="end")
main.active_parley_members.add(WB)
check("M8 substrate: one companion on the lord's tail, one in his parley, one elsewhere",
      str(armed) == "follow:begin" and WA in ie.player_tails() and WB in main.active_parley_members
      and L[WC] != FOREST_ROOM, str(armed))
now = de.now_abs(conn)
# M1 vitals (2026-12-07): social/ease bars retired; walk routes pastime & company comforts via affect.comfort.
_aff_wm.reset_memo()
for cid in (PID, WA, WB, WC):
    conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": cid})


def memories(cid, summary):
    return rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.subjective_summary = $s "
                "RETURN m.importance ORDER BY m.id", {"c": cid, "s": summary})


def stress_of(cid):
    return _aff_wm.get_stress(conn, cid)


NAME = {cid: rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})[0][0] for cid in (WA, WB, WC)}


def forget_names():
    """The lord knows NONE of the three by name (a directed delete: KNOWS_NAME is the lord's, not theirs)."""
    for cid in (WA, WB, WC):
        conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
                     {"a": PID, "b": cid})


def lord_walk_memories():
    """Every shared-walk memory the lord holds (the summary only: the names are what is in question)."""
    return [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                               "WHERE m.subjective_summary STARTS WITH 'a walk with ' "
                               "RETURN m.subjective_summary ORDER BY m.id", {"c": PID})]


forget_names()
SHOWN = {cid: door_locks._shown_name(conn, PID, cid) for cid in (WA, WB, WC)}
check("M8 substrate: the lord has EARNED none of the three names (a stranger shows as a descriptor, never the name)",
      all(SHOWN[c] != NAME[c] and NAME[c] not in SHOWN[c] for c in (WA, WB, WC)), str((SHOWN, NAME)))
m_comp = {cid: f"a walk with {PNAME} in {FOREST_NAME}" for cid in (WA, WB, WC)}
m_lord = {cid: f"a walk with {SHOWN[cid]} in {FOREST_NAME}" for cid in (WA, WB, WC)}
t0 = de.now_abs(conn)
rw = act_engine.perform_act(conn, PLAYER, "walk")
t1 = de.now_abs(conn)
w = rw.get("wild") or {}
check("M8 a walk: 45 minutes billed; the companions on his tail and in his parley walk with him, the one "
      "elsewhere does not", rw["ok"] and t1 - t0 == 45 and rw["minutes"] == 45
      and {c["cid"] for c in w.get("companions", [])} == {WA, WB}, str(w))
check("M8 each walker takes company/pastime comfort (stress drops), the lord eases too; the one elsewhere does not",
      stress_of(WA) < 50 and stress_of(WB) < 50 and stress_of(WC) == 50 and stress_of(PID) < 50,
      str((stress_of(WA), stress_of(WB), stress_of(WC), stress_of(PID))))
check("M8 each companion keeps ONE memory with the exact string, at the low end of the importance scale",
      all(len(memories(c, m_comp[c])) == 1 and memories(c, m_comp[c])[0][0] <= 3 for c in (WA, WB))
      and not memories(WC, m_comp[WC]))
check("M8 the lord keeps ONE memory, naming the first companion by the name he has earned (not both)",
      len(memories(PID, m_lord[FIRST])) == 1 and len(lord_walk_memories()) == 1,
      str((FIRST, lord_walk_memories())))
check("M8 an UNEARNED companion's name reaches neither the lord's memory nor the wire "
      "(he walked with 'a man', not with his name)",
      not any(NAME[c] in m for c in (WA, WB, WC) for m in lord_walk_memories())
      and {c["cid"]: c["name"] for c in w.get("companions", [])} == {WA: SHOWN[WA], WB: SHOWN[WB]}
      and all(c["name"] != NAME[c["cid"]] for c in w.get("companions", [])),
      str((lord_walk_memories(), w.get("companions"))))
check("M8 the narration names the company; the beat a witness reads says who walked",
      " with " in rw["narration"] and PNAME in rw["history_line"])
# the same day again: comfort applies in a new hour, no second memory
set_clock(15 * 60, WALK_DAY)
_aff_wm.reset_memo()
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": WA})
L[WA] = L[WB] = FOREST_ROOM
L[PID] = FOREST_ROOM
rw2 = act_engine.perform_act(conn, PLAYER, "walk")
check("M8 a second walk the same day comforts again but writes NO second memory (no flood)",
      rw2["ok"] and stress_of(WA) < 50 and len(memories(WA, m_comp[WA])) == 1 and len(memories(PID, m_lord[FIRST])) == 1,
      f"stress={stress_of(WA)}")
set_clock(9 * 60, WALK_DAY + datetime.timedelta(days=1))
L[WA] = L[WB] = FOREST_ROOM
L[PID] = FOREST_ROOM
# a warm trail lapses with the hours (the probe's tail is gone by the next morning): the lord's friend falls in
# behind him again
ie._begin_follow(conn, None, WA, "a companion", {"cid": PID, "name": "the lord", "is_player": True},
                 L, [], PID, [], de.now_abs(conn), reason="probe", max_min=240, on_lost="end")
rw3 = act_engine.perform_act(conn, PLAYER, "walk")
check("M8 the next day's walk is remembered afresh", rw3["ok"] and len(memories(WA, m_comp[WA])) == 2
      and len(memories(PID, m_lord[FIRST])) == 2,
      str((rw3.get("wild"), sorted(ie.player_tails()), sorted(main.active_parley_members),
           len(memories(WA, m_comp[WA])), len(memories(WB, m_comp[WB])), len(memories(PID, m_lord[FIRST])),
           wm.log_today(conn, FOREST_SID, (WALK_DAY + datetime.timedelta(days=1)).toordinal()))))
# alone
reset()
set_clock(9 * 60, WALK_DAY + datetime.timedelta(days=2))
stand(FOREST_ROOM)
L[WA] = FOREST_ROOM          # in the room, but on no tail and in no talk
_aff_wm.reset_memo()
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": PID})
conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 50", {"c": WA})
mem_before = len(rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.id", {"c": PID}))
ra = act_engine.perform_act(conn, PLAYER, "walk")
check("M8 a walk alone (a bystander on no tail, in no talk, does not walk): lord eases (bystander untouched), "
      "no companions, no memory",
      ra["ok"] and ra["wild"]["companions"] == [] and stress_of(PID) < 50
      and stress_of(WA) == 50 and "alone" in (ra["history_line"] or "")
      and len(rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.id", {"c": PID})) == mem_before,
      f"stress_pid={stress_of(PID)} stress_wa={stress_of(WA)} {ra}")

# an EARNED name does reach the memory and the wire: teach the lord WA's name, walk again (a fresh day)
reset()
set_clock(9 * 60, WALK_DAY + datetime.timedelta(days=3))
stand(FOREST_ROOM)
L[WA] = FOREST_ROOM
nk.ensure_knows_name(conn, PID, WA, "probe", de.now_abs(conn))
ie._begin_follow(conn, None, WA, "a companion", {"cid": PID, "name": "the lord", "is_player": True},
                 L, [], PID, [], de.now_abs(conn), reason="probe", max_min=240, on_lost="end")
re_ = act_engine.perform_act(conn, PLAYER, "walk")
check("M8 once the lord has EARNED a companion's name, the name is what his memory and the wire carry",
      re_["ok"] and f"a walk with {NAME[WA]} in {FOREST_NAME}" in lord_walk_memories()
      and [c["name"] for c in (re_.get("wild") or {}).get("companions", [])] == [NAME[WA]],
      str((lord_walk_memories(), (re_.get("wild") or {}).get("companions"))))

# ===== M9: THE WIRE ===========================================================================
reset()
stand(SCENE_ROOM["fen"])
set_clock(9 * 60, SUMMER)
reset_log(wm.place_of(conn, SCENE_ROOM["fen"])["sid"])
res_w = act_engine.perform_act(conn, PLAYER, "forage")
wire = act_engine.act_payload(res_w)
check("M9 act_payload carries `wild` with the shape the client reads",
      set(wire.get("wild") or {}) >= {"act", "place", "season", "outcome", "band", "found", "companions", "needs"}
      and wire["roll"] and set(wire["roll"]) >= {"ctype", "tier", "roll", "mod", "dc", "band"}
      and all(set(f) == {"item_id", "good_key", "name"} for f in wire["wild"]["found"]), str(wire))
set_clock(9 * 60, SUMMER)
http = act_engine.post_act(act_engine.ActRequest(act="sit_water"))
check("M9 /api/act's own function returns the payload with `wild`, narration, minutes and the clock",
      http["ok"] and http["minutes"] == 30 and http["wild"]["act"] == "sit_water" and http["narration"]
      and "current_time" in http and http["wild"]["place"], str(http))
room_payload = main.get_room_details()
wmenu = room_payload.get("wild_menu")
check("M9 /api/room carries `wild_menu` at a wild place: rows of {key, label, minutes, available, reason, finds, "
      "season, hint}, beside a null venue_menu",
      isinstance(wmenu, list) and {r["key"] for r in wmenu} == {"forage", "fish", "walk", "sit_water"}
      and all(set(r) == {"key", "label", "minutes", "available", "reason", "finds", "season", "hint"} for r in wmenu)
      and room_payload.get("venue_menu") is None, str(wmenu))
stand(CASTLE_ROOM)
check("M9 /api/room carries `wild_menu` null away from the wild", main.get_room_details().get("wild_menu") is None)
http2 = act_engine.post_act(act_engine.ActRequest(act="forage"))
check("M9 a refused wild act over the wire: ok false, refused true, a line, no wild block",
      http2["ok"] is False and http2["refused"] is True and http2["narration"] and not http2.get("wild"))

# ===== M10: G#34 walking company + _act_wild breaks holds & bookings (P2.1c) =================
from db import bind_gate as _bg_m10, pose_book as _pb_m10  # noqa: E402
reset()
ie.clear_held_poses()
set_clock(9 * 60, WALK_DAY + datetime.timedelta(days=4))
stand(FOREST_ROOM)
L[WA] = FOREST_ROOM
_t_m10 = de.now_abs(conn)
ie.begin_pose(conn, "hold_hands", [PID, WA], _t_m10, L, by_cid=PID)
_comp_hh = [c["cid"] for c in wm.companions_of(conn, PID, FOREST_ROOM, L, parley=())]
check("M10 companions_of includes a hand-in-hand partner (no follow tail, no parley)",
      WA in _comp_hh, str(_comp_hh))
ie.clear_held_poses()

# Non-walking hold (embrace) + booked floor posture: _act_wild ends both and attaches `bind`
ie.begin_pose(conn, "embrace", [PID, WA], _t_m10, L, by_cid=PID)
_pb_m10.hold_floor(conn, PID, FOREST_ROOM, "sit", _t_m10, ground="ground")
reset_log(FOREST_SID)
_rw_m10 = act_engine.perform_act(conn, PLAYER, "forage")
_wire_m10 = act_engine.act_payload(_rw_m10)
check("M10 _act_wild while seated and embracing leaves no live hold and no live booking, and attaches bind",
      _rw_m10.get("ok") is True
      and _bg_m10.bound_pose(PID) is None
      and _pb_m10.get(conn, PID, de.now_abs(conn)) is None
      and (_rw_m10.get("bind") or {}).get("effect") == "ends"
      and (_wire_m10.get("bind") or {}).get("pose_broken") is not None,
      str((_bg_m10.bound_pose(PID), _pb_m10.get(conn, PID, de.now_abs(conn)), _rw_m10.get("bind"))))
ie.clear_held_poses()

# ===== summary ==============================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
