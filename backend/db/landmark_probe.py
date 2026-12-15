"""Landmark probe (Living Places epic 2, phase 4): the purpose-built landmark interiors.

db/landmark_plans.py: plan_landmark (pure layouts of the twelve "built" kinds), emit_landmark_interior (the
Room / Window / AssetPoint nodes and the doors), ensure_landmark_interior (the call
generate_on_demand.ensure_structure_interior makes for a "built" kind before its cascade).

L1  THE PLANS (pure): a planner for each of the twelve "built" kinds in open_country.KINDS and no other; every
    plan across many keys and water bearings is sound (rects tile without overlap, every door has a wall, every
    stair a shared rect, every room reachable from the entrance, the entrance on the ground floor's front face,
    beds at least the headcount); the same key gives the same plan, other keys vary it; every prop name is one
    the client draws or one the module lists as new; the unpeopled kinds lay bedrolls as dressing only
L1b THE ROUND TOWER (pure, 2026-10-05): every lighthouse room carries a ring (the drum rooms 20-gons and more),
    every vertex inside the tower at its storey, the plan sound and reachable; emitted, every prop stands inside its
    room's ring, the spiral's point (the vertical links' path) is one point on every storey; the other eleven kinds
    are still rect plans (no ring, their known room counts, no point on a rect stair's link)
L2  THE EMITTER (pure): turned through 37 degrees every door point lies on both its rooms' polygons (the
    rounding-error miss that fattening the polygons by 1e-6 patches in the inn is no concern here), every window
    on a wall of its room, every prop inside its room, no floor prop stands in a doorway, every room has a
    light, a signature piece (`must`) is never missed
L3  EVERY KIND BUILDS (real database copy): a landmark of each of the twelve kinds, entered through
    ensure_structure_interior, becomes the planned rooms (deterministic ids), every room reachable from the
    entrance by CONNECTS_TO, the parent joined to the entrance room both ways, beds at least the soul count of
    its trade, props in their rooms and storeys, a light in every room, a valid style (never the wild one), the
    Structure's footprint the plan's; twice creates nothing; the mine goes below grade, the lighthouse up five
    storeys of its tower to an open lamp gallery, the cove's chamber stands behind a locked door; a turned lot (37 degrees) and an old world's
    landmark (no blob, told by its name) build too; the world's own hollow landmark, if it has one, builds
L4  PEOPLE (world_building): an unpeopled kind (cove, hideout) has NO occupants on entry and the backfill
    refuses it; a peopled kind is staffed with the trade's headcount and every soul sleeps in a room with a bed
L5  UNCHANGED: a toll house still gets the generic Workshop, a town workshop the town shop plan (2026-11-12) and never
    the landmark planner; a town lot whose subcategory is a
    built kind's name is still the cascade's (the PARENT must be a wilderness point); the Monastery's and the
    Farmstead's rooms and props are exactly what generate_house_interior makes of them. (The two MILLS are planned
    since the machine slice, 2026-11-01: PLANNERS holds them beside the twelve while their table mode stays
    "branch"; their own checks are in mill_probe.py, and L5 holds that an unminted one is planned and stamped.)

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe landmark_probe
"""
import json
import math
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402
from db import landmark_plans as lp  # noqa: E402
from db import open_country as oc  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db.sleep_assign import BED_CAPACITY  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


BUILT_KINDS = {"Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack", "Ferry Crossing",
               "Charcoal Burner's Kiln", "Lighthouse", "Mine Shaft", "Ranger's Outpost",
               "Swamp Witch's Hut", "Smuggler's Cove", "Bandit Hideout", "Iron Bog", "Hermitage", "Vineyard"}
BRANCH_KINDS = ("Windmill", "Watermill", "Isolated Monastery", "Farmstead")
UNPEOPLED = {"Smuggler's Cove", "Bandit Hideout"}
LIGHTABLE = re.compile(r"candle|candelabr|rushlight|taper|sconce|torch|lantern|lamp|cresset", re.I)
KEPT_FIRE = re.compile(r"hearth|campfire|brazier|oven|furnace|forge", re.I)
VALID_FLOORS = {"planks", "stone", "dirt", "rushes", "carpet"}
VALID_WALLS = {"plaster", "stone", "timber"}
BEDS = set(BED_CAPACITY)
KEYS = [f"loc_lmprobe_key_{i}" for i in range(10)]


def biome_of_kind(kind):
    if kind == "Iron Bog":
        return "Wetlands"            # a forged site (poi_generator stamps it by a river), not a BIOME_LOCATIONS kind
    if kind == "Vineyard":
        return "Hills"               # a forged site (poi_generator stamps it by vine_land), not a BIOME_LOCATIONS kind
    return next(b for b, lst in pg.BIOME_LOCATIONS.items() if any(k == kind for k, _w in lst))


def run(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    from shapely.geometry import Point, Polygon

    # ===== L1: THE PLANS (pure) ==================================================================
    built_in_table = {k for k, v in oc.KINDS.items() if v["mode"] == "built"}
    # (the machine slice, 2026-11-01: the two MILLS joined PLANNERS while their table mode stays "branch" -- the
    # Monastery and the Farmstead are still poi_generator's -- so the planners are the twelve + the two mills)
    check("L1 a planner for each of the twelve 'built' kinds of open_country.KINDS and for the two mills "
          "(Watermill, Windmill: lp.MILL_KINDS, 'branch' in the table), and for no other",
          set(lp.PLANNERS) == built_in_table | set(lp.MILL_KINDS) and built_in_table == BUILT_KINDS
          and all(oc.mode_of(k) == "branch" for k in lp.MILL_KINDS),
          str(set(lp.PLANNERS) ^ (built_in_table | set(lp.MILL_KINDS))))
    bad, plans = [], 0
    for kind in sorted(lp.PLANNERS):
        for key in KEYS:
            for bearing in (None, 90.0, 270.0, 0.0):
                plan = lp.plan_landmark(kind, key, None, bearing)
                plans += 1
                issues = lp.validate_plan(plan)
                if issues:
                    bad.append(f"{kind}/{key}/{bearing}: {issues[:2]}")
    check(f"L1 {plans} plans (every kind x {len(KEYS)} keys x 4 water bearings) are sound: no overlap, a wall for every "
          "door, a shared rect for every stair, every room reachable, the entrance on the ground floor's front "
          "face, beds >= headcount", not bad, "; ".join(bad[:3]))
    check("L1 a plan's shape is plan_inn's: {rooms, links} with keyed rooms {key, name, rect, z, role, reserved, "
          "kind, windows} and (key, key) links",
          all({"key", "name", "rect", "z", "role", "reserved", "kind", "windows"} <= set(r)
              for k in lp.PLANNERS for r in lp.plan_landmark(k, KEYS[0])["rooms"])
          and all(isinstance(l, tuple) and len(l) == 2 for k in lp.PLANNERS for l in lp.plan_landmark(k, KEYS[0])["links"]))
    same = all(repr(lp.plan_landmark(k, KEYS[1])) == repr(lp.plan_landmark(k, KEYS[1])) for k in lp.PLANNERS)
    varies = sum(1 for k in lp.PLANNERS
                 if len({repr(lp.plan_landmark(k, key)) for key in KEYS}) > 1)
    check("L1 the same key gives the same plan; other keys vary it (the mirror, the floors) for every kind",
          same and varies == len(lp.PLANNERS), f"same={same} varies={varies}")
    water = [lp.plan_landmark("Ferry Crossing", k, None, 270.0) for k in KEYS] \
        + [lp.plan_landmark("Fishing Shack", k, None, 270.0) for k in KEYS]
    east = [lp.plan_landmark("Ferry Crossing", k, None, 90.0) for k in KEYS] \
        + [lp.plan_landmark("Fishing Shack", k, None, 90.0) for k in KEYS]
    by_water = lambda p: next(r for r in p["rooms"] if r["key"] in ("landing", "nets"))["rect"][0]  # noqa: E731
    check("L1 the room by the water (the ferry's landing, the shack's net store) stands on the water's side "
          "(x < 0 for a western bearing, x > 0 for an eastern one)",
          all(by_water(p) < 0 for p in water) and all(by_water(p) >= 0 for p in east))
    used = lp.used_asset_names()
    check("L1 every prop name asked for is one the client draws (MAPPED_NAMES) or one the module lists as new",
          used <= set(lp.MAPPED_NAMES) | set(lp.NEW_ASSET_NAMES), str(sorted(used - set(lp.MAPPED_NAMES) - set(lp.NEW_ASSET_NAMES))))
    print(f"     new asset names (fall back to a crate until a mesh is added): {sorted(used - set(lp.MAPPED_NAMES))}")
    unp = [lp.plan_landmark(k, KEYS[0]) for k in UNPEOPLED]
    # (a v2 room's bedding is a `sleep` op of its zones program; the lighthouse's round rooms keep v1 `dress`)
    check("L1 an unpeopled kind lays bedrolls and pallets as dressing and a plan of headcount 0",
          all(p["headcount"] == 0 for p in unp)
          and all(d["name"] in ("Bedroll", "Bed", "Straw Pallet") for p in unp for r in p["rooms"] for d in r["dress"] if d["op"] == "beds")
          and all(op["name"] in ("Bedroll", "Bed", "Straw Pallet") for p in unp for r in p["rooms"]
                  for op in (r.get("zones") or {}).get("ops", ()) if op["op"] == "sleep"))
    check("L1 a peopled kind lays at least its trade's headcount of beds (capacity counts a bunk as two)",
          all(lp.plan_landmark(k, KEYS[0])["capacity"] >= oc.headcount_for(k) for k in BUILT_KINDS - UNPEOPLED))
    # (the look spike, S7: the lighthouse is a TOWER now -- seven storeys up its drum (taller and slimmer after the spike review), the lamp gallery on top --
    # where it was three stacked boxes; the shepherd's hut is one room, its fold out on the open ground)
    check("L1 the mine has rooms below grade (z -1) and the lighthouse seven storeys up its tower (0-6)",
          {r["z"] for r in lp.plan_landmark("Mine Shaft", KEYS[0])["rooms"]} == {-1, 0}
          and {r["z"] for r in lp.plan_landmark("Lighthouse", KEYS[0])["rooms"]} == {0, 1, 2, 3, 4, 5, 6})

    # ===== L1b: THE ROUND TOWER (round rooms, 2026-10-05) ==========================================
    # (the user: "the inside isn't really reflective of this circular tower". Every lighthouse room is a RING now:
    # the drum less the west stair sector, the stair the sector, one shared core where the spiral stands)
    tw = lp.LIGHTHOUSE_TOWER
    round_bad = []
    for key in KEYS:
        for bearing in (None, 90.0):
            plan = lp.plan_landmark("Lighthouse", key, None, bearing)
            keys_ = {r["key"] for r in plan["rooms"]}
            if keys_ != {"keeper", "chamber", "store", "upper", "loft", "watch", "lantern", "gallery_n", "gallery_s",
                         *(f"stairs{z}" for z in range(7))}:
                round_bad.append(f"{key}: rooms {sorted(keys_)}")
            for r in plan["rooms"]:
                ring = r.get("poly")
                if not ring:
                    round_bad.append(f"{key}: {r['key']} carries no poly")
                    continue
                drum_room = r["z"] < tw["deck_z"] and not r["key"].startswith("stairs")
                if drum_room and len(ring) < 20:
                    round_bad.append(f"{key}: {r['key']} is a {len(ring)}-gon, not the drum")
                lim = tw["deck_r"] if r["z"] >= tw["deck_z"] else lp.tower_inner_radius(r["z"])
                far = max(math.hypot(x, y) for x, y in ring)
                if far > lim + 1e-6:
                    round_bad.append(f"{key}: {r['key']} reaches {far:.3f} m, past {lim:.3f} m")
                if r["key"].startswith("stairs") and (r.get("stair_kind") != "spiral" or not r.get("core")):
                    round_bad.append(f"{key}: {r['key']} is no spiral with a core")
            issues = lp.validate_plan(plan)
            if issues:
                round_bad.append(f"{key}/{bearing}: {issues[:2]}")
            adj = {}
            for a, b in plan["links"]:
                adj.setdefault(a, set()).add(b)
                adj.setdefault(b, set()).add(a)
            seen, frontier = set(), [plan["entrance"]["room"]]
            while frontier:
                k = frontier.pop()
                if k not in seen:
                    seen.add(k)
                    frontier.extend(adj.get(k, set()) - seen)
            if seen != keys_:
                round_bad.append(f"{key}: unreachable {sorted(keys_ - seen)}")
    check("L1b the lighthouse's rooms are ROUND: each carries a ring (the drum rooms 20-gons or more), every vertex "
          "inside the tower at its storey (the deck at the top), the stairs spirals sharing a core, the plan sound "
          "(validate_plan == []) and every room reachable from the front door", not round_bad, "; ".join(round_bad[:3]))
    em_round = []
    for ang, key in ((0.0, KEYS[0]), (37.0, KEYS[1]), (212.0, KEYS[5]), (90.0, KEYS[6])):
        plan = lp.plan_landmark("Lighthouse", key)
        nodes, edges = [], []
        lp.emit_landmark_interior(plan, nodes, edges, key, 52.0, 47.0, ang, 3.0, "loc_lmprobe_parent")
        rooms_ = {n["id"]: n for n in nodes if n["type"] == "Room"}
        polys_ = {rid: Polygon(json.loads(n["polygon"])[0]) for rid, n in rooms_.items()}
        by_id = {n["id"]: n for n in nodes}
        for e in edges:
            if e["type"] == "CONTAINS" and e["from"] in rooms_ and by_id[e["to"]]["type"] == "AssetPoint":
                a = by_id[e["to"]]
                if not polys_[e["from"]].contains(Point(a["local_x"], a["local_y"])):
                    em_round.append(f"@{ang}: {a['name']} stands outside {rooms_[e['from']]['name']}'s ring")
        stair_paths = [e.get("path") for e in edges if e["type"] == "CONNECTS_TO" and e["from"] in rooms_
                       and e["to"] in rooms_ and rooms_[e["from"]]["z_level"] != rooms_[e["to"]]["z_level"]]
        if len(stair_paths) != 12 or len(set(stair_paths)) != 1 or stair_paths[0] is None:
            em_round.append(f"@{ang}: stair points {sorted(set(map(str, stair_paths)))[:3]} ({len(stair_paths)} edges)")
        spirals = [n for n in rooms_.values() if str((n.get("blob") or {}).get("plan_key", "")).startswith("stairs")]
        if len(spirals) != 7 or any((n.get("blob") or {}).get("stair_kind") != "spiral" for n in spirals):
            em_round.append(f"@{ang}: {len(spirals)} stair rooms, not all spirals")
        if any(len(json.loads(n["polygon"])[0]) < 21 for n in rooms_.values()
               if (n.get("blob") or {}).get("plan_key") in ("keeper", "chamber", "store", "upper", "loft", "watch")):
            em_round.append(f"@{ang}: a drum room's emitted polygon is not the drum's ring")
    check("L1b the lighthouse emitted (0, 37, 90, 212 degrees): every AssetPoint inside its own room's RING, the stair's "
          "point (the vertical links' path) one and the same on every storey, every stair room a spiral, the drum "
          "rooms drawn as their rings", not em_round, "; ".join(em_round[:4]))
    # the other eleven kinds are the rect plans they were: no ring, the room counts the planners lay, rect-only keys,
    # and their stairs' vertical links still carry no point
    # (P1: the Alpine Cabin gains its z1 log loft and a stair pair over the drystone cabin, stair passage and byre; and
    # F2: the wing under each two-storey box -- the Hunter's larder, the Alpine byre, the Ranger's stable -- its loft)
    ROOM_COUNTS = {"Hunter's Cabin": 7, "Shepherd's Hut": 1, "Alpine Cabin": 6, "Fishing Shack": 2,
                   "Ferry Crossing": 2, "Charcoal Burner's Kiln": 3, "Mine Shaft": 7, "Ranger's Outpost": 6,
                   "Swamp Witch's Hut": 1, "Smuggler's Cove": 3, "Bandit Hideout": 2, "Iron Bog": 2,
                   "Hermitage": 1, "Vineyard": 3}
    RECT_KEYS = {"key", "name", "rect", "z", "role", "reserved", "kind", "windows", "style", "light_role", "dress",
                 "zones"}                  # (a v2 room carries its furnishing program; the v1 key set is landmark_v2_probe's)
    rect_bad = []
    for kind, cnt in ROOM_COUNTS.items():
        for key in KEYS[:3]:
            plan = lp.plan_landmark(kind, key)
            if len(plan["rooms"]) != cnt or any(set(r) != RECT_KEYS for r in plan["rooms"]):
                rect_bad.append(f"{kind}/{key}: {len(plan['rooms'])} rooms, keys {[sorted(set(r) - RECT_KEYS) for r in plan['rooms']]}")
            nodes, edges = [], []
            lp.emit_landmark_interior(plan, nodes, edges, key, 52.0, 47.0, 0.0, 3.0, None)
            zs = {n["id"]: n["z_level"] for n in nodes if n["type"] == "Room"}
            if any(e.get("path") is not None for e in edges if e["type"] == "CONNECTS_TO" and e["from"] in zs
                   and e["to"] in zs and zs[e["from"]] != zs[e["to"]]):
                rect_bad.append(f"{kind}/{key}: a rect stair's vertical link carries a point")
            if any("stair_kind" in (n.get("blob") or {}) for n in nodes if n["type"] == "Room"):
                rect_bad.append(f"{kind}/{key}: a rect room says stair_kind")
    check("L1b the other eleven kinds are unchanged rect plans: no ring, their known room counts, rect-only room keys, "
          "no point on a rect stair's vertical link (the round windmill joins the lighthouse as the other non-rect "
          "plan, the watermill is a rect plan: tests in mill_probe)",
          set(ROOM_COUNTS) | {"Lighthouse"} | set(lp.MILL_KINDS) == set(lp.PLANNERS)
          and not rect_bad, "; ".join(rect_bad[:3]))

    # ===== L2: THE EMITTER (pure, turned) ===========================================================
    em_bad = []
    for kind in sorted(lp.PLANNERS):
        for ang, key in ((37.0, KEYS[2]), (0.0, KEYS[3]), (212.0, KEYS[4])):
            plan = lp.plan_landmark(kind, key)
            nodes, edges = [], []
            made = lp.emit_landmark_interior(plan, nodes, edges, key, 52.0, 47.0, ang, 3.0, "loc_lmprobe_parent")
            rooms = {n["id"]: n for n in nodes if n["type"] == "Room"}
            polys = {rid: Polygon(json.loads(n["polygon"])[0]) for rid, n in rooms.items()}
            # every door point on both its rooms
            for e in edges:
                if e["type"] != "CONNECTS_TO" or not e.get("path") or e["from"] not in rooms or e["to"] not in rooms:
                    continue
                pt = Point(json.loads(e["path"])[0])
                if polys[e["from"]].distance(pt) > 1e-6 or polys[e["to"]].distance(pt) > 1e-6:
                    em_bad.append(f"{kind}@{ang}: a door point is off its rooms")
                    break
            # the front door on the entrance room
            ent_edges = [e for e in edges if e["type"] == "CONNECTS_TO" and e["from"] == "loc_lmprobe_parent"]
            if len(ent_edges) != 1 or ent_edges[0]["to"] != made["entrance"] \
                    or polys[made["entrance"]].distance(Point(json.loads(ent_edges[0]["path"])[0])) > 1e-6:
                em_bad.append(f"{kind}@{ang}: the front door")
            # every window on a wall of a room of its storey; every prop inside its room and storey
            for n in nodes:
                if n["type"] == "Window":
                    c = Point(n["local_x"], n["local_y"])
                    if not any(polys[r].exterior.distance(c) < 0.05 for r, rn in rooms.items() if rn["z_level"] == n["z_level"]):
                        em_bad.append(f"{kind}@{ang}: a window off any wall")
                        break
            contained = {}
            for e in edges:
                if e["type"] == "CONTAINS" and e["from"] in rooms:
                    contained.setdefault(e["from"], []).append(e["to"])
            by_id = {n["id"]: n for n in nodes}
            for rid, aids in contained.items():
                for aid in aids:
                    a = by_id[aid]
                    if a["z_level"] != rooms[rid]["z_level"] or polys[rid].distance(Point(a["local_x"], a["local_y"])) > 1e-6:
                        em_bad.append(f"{kind}@{ang}: {a['name']} off its room")
                        break
                names = [by_id[a]["name"] for a in aids]
                if not any(LIGHTABLE.search(nm) for nm in names):
                    em_bad.append(f"{kind}@{ang}: {rooms[rid]['name']} has no light")
            if len({n["id"] for n in nodes}) != len(nodes):
                em_bad.append(f"{kind}@{ang}: duplicate ids")
            # no floor prop in a doorway (0.55 m of any door point of its room)
            doors_of = {}
            for e in edges:
                if e["type"] == "CONNECTS_TO" and e.get("path") and e["from"] in rooms:
                    doors_of.setdefault(e["from"], []).append(json.loads(e["path"])[0])
                if e["type"] == "CONNECTS_TO" and e.get("path") and e["from"] == "loc_lmprobe_parent":
                    doors_of.setdefault(e["to"], []).append(json.loads(e["path"])[0])
            for rid, aids in contained.items():
                for aid in aids:
                    a = by_id[aid]
                    if a["name"] in lp.HUNG:
                        continue
                    for dx, dy in doors_of.get(rid, ()):
                        if math.hypot(a["local_x"] - dx, a["local_y"] - dy) < 0.55:
                            em_bad.append(f"{kind}@{ang}: {a['name']} stands in a doorway of {rooms[rid]['name']}")
            # a `must` piece is never missed (it is forced): only plain pieces appear in `missed`
            dress_of = {r["key"]: r["dress"] for r in plan["rooms"]}
            for rk, nm in made["missed"]:
                if isinstance(nm, str) and any(d.get("must") and d.get("name") == nm for d in dress_of[rk]):
                    em_bad.append(f"{kind}@{ang}: a signature piece ({nm}) was missed")
            for rk, nm in made.get("essential", ()):
                em_bad.append(f"{kind}@{ang}: {rk}: the {nm} (hearth, table, a bed or a signature piece) found no place")
    check("L2 every kind emitted at 0, 37 and 212 degrees: door points on both rooms' polygons, the front door on the "
          "entrance room, windows on walls, props inside their room and storey, a light in every room, no floor "
          "prop in a doorway, unique ids, no signature piece missed", not em_bad, "; ".join(em_bad[:4]))

    # ===== the fixtures: synthetic points under a real county ====================================
    from db.generate_on_demand import (_insert_nodes_edges, backfill_structure_occupants, ensure_structure_interior,
                                       occupation_subcategory)
    from db.placeholder_generator import OCCUPATIONS

    county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]

    def count_nodes():
        return rows("MATCH (n:LocationNode) RETURN count(n)")[0][0]

    pts = {}
    nodes, edges = [], []
    for i, biome in enumerate(sorted(oc.BIOMES)):
        pid = f"loc_lmprobe_pt_{i:02d}"
        pts[biome] = pid
        nodes.append({"id": pid, "name": f"Probe {biome}", "type": biome, "x": 400.0 + 10 * i, "y": 400.0,
                      "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0,
                      "z_level": 0, "blob": None})
        edges.append({"type": "CONTAINS", "from": county, "to": pid})
    lm, struct_blobs = {}, {}
    for kind in sorted(oc.KINDS):
        lid = f"loc_lmprobe_lm_{kind.replace(' ', '_').replace(chr(39), '')}"
        lm[kind] = lid
        struct_blobs[kind] = {"kind": kind, "charter_subcategory": kind}
        nodes.append({"id": lid, "name": f"Probe {kind}", "type": "Structure", "x": 401.0, "y": 401.0,
                      "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                      "z_level": 0, "blob": struct_blobs[kind]})
        edges.append({"type": "CONTAINS", "from": pts[biome_of_kind(kind)], "to": lid})
    # a turned lot (a landmark's blob may carry an angle) and an old world's landmark (no blob, told by its name)
    turned = "loc_lmprobe_lm_turned"
    nodes.append({"id": turned, "name": "Probe Turned Hunter", "type": "Structure", "x": 401.0, "y": 401.0,
                  "elevation": 1.0, "local_x": 53.0, "local_y": 46.0, "width": 10.0, "height": 10.0, "z_level": 0,
                  "blob": {"kind": "Hunter's Cabin", "charter_subcategory": "Hunter's Cabin", "angle": 37.0}})
    edges.append({"type": "CONTAINS", "from": pts["Forest"], "to": turned})
    old = "loc_lmprobe_lm_old_lighthouse"
    nodes.append({"id": old, "name": "Kingsmarket Lighthouse", "type": "Structure", "x": 401.0, "y": 401.0,
                  "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
                  "blob": None})
    edges.append({"type": "CONTAINS", "from": pts["Coastline"], "to": old})
    _insert_nodes_edges(conn, nodes, edges)

    def structure_state(sid):
        rm = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                  "RETURN r.id, r.name, r.z_level, r.polygon, r.blob ORDER BY r.id", {"s": sid})
        assets = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                      "WHERE r.type = 'Room' AND a.type = 'AssetPoint' "
                      "RETURN r.id, a.name, a.local_x, a.local_y, a.z_level ORDER BY a.id", {"s": sid})
        wins = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(w:LocationNode) WHERE w.type = 'Window' "
                    "RETURN w.local_x, w.local_y, w.z_level", {"s": sid})
        door_rows = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode)"
                         "<-[:CONTAINS]-(s2:LocationNode {id: $s}) WHERE a.type = 'Room' AND b.type = 'Room' "
                         "RETURN a.id, b.id, e.locked, e.lock_dc, e.path ORDER BY a.id, b.id", {"s": sid})
        return rm, assets, wins, door_rows

    def reachable(start, door_rows):
        adj = {}
        for a, b, *_rest in door_rows:
            adj.setdefault(a, set()).add(b)
        seen, frontier = set(), [start]
        while frontier:
            k = frontier.pop()
            if k in seen:
                continue
            seen.add(k)
            frontier.extend(adj.get(k, set()) - seen)
        return seen

    # ===== L3: EVERY KIND BUILDS ======================================================================
    built_bad = []
    ids_ok = True
    for kind in sorted(BUILT_KINDS):
        sid = lm[kind]
        parent = pts[biome_of_kind(kind)]
        want_heads = 0 if kind in UNPEOPLED else max(
            oc.headcount_for(kind), OCCUPATIONS.get(occupation_subcategory(struct_blobs[kind], f"Probe {kind}"),
                                                    ("Keeper", 1))[1])
        before = count_nodes()
        made = ensure_structure_interior(conn, sid)
        after1 = count_nodes()
        again = ensure_structure_interior(conn, sid)
        after2 = count_nodes()
        rm, assets, wins, door_rows = structure_state(sid)
        if not (made is True and again is False and after2 == after1 and after1 > before):
            built_bad.append(f"{kind}: mint {made}/{again}, nodes {before}/{after1}/{after2}")
            continue
        # the planned rooms, by deterministic id
        res = conn.execute("MATCH (a:LocationNode {id: $p}) RETURN a.type, a.blob", {"p": parent})
        pbl = res.get_next()
        meta = oc.scene_meta(pbl[0], parent, json.loads(pbl[1]) if pbl[1] else {}, kind)
        plan = lp.plan_landmark(kind, sid, 0 if kind in UNPEOPLED else oc.headcount_for(kind), meta.get("water_bearing"))
        want_ids = sorted(f"{sid}_{r['key']}" for r in plan["rooms"])
        if sorted(r[0] for r in rm) != want_ids:
            built_bad.append(f"{kind}: rooms {sorted(r[1] for r in rm)} != plan")
            ids_ok = False
            continue
        if sorted((r[1], r[2]) for r in rm) != sorted((r["name"], r["z"]) for r in plan["rooms"]):
            built_bad.append(f"{kind}: names or storeys differ from the plan")
        # the parent <-> entrance
        ent_rows = rows("MATCH (p:LocationNode {id: $p})-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
                        "RETURN r.id, r.z_level", {"p": parent, "s": sid})
        back = rows("MATCH (r:LocationNode)-[e:CONNECTS_TO]->(p:LocationNode {id: $p}) WHERE r.id STARTS WITH $pre "
                    "RETURN r.id", {"p": parent, "pre": sid})
        if len(ent_rows) != 1 or ent_rows[0][1] != 0 or [b[0] for b in back] != [ent_rows[0][0]]:
            built_bad.append(f"{kind}: the front door {ent_rows} / {back}")
            continue
        seen = reachable(ent_rows[0][0], door_rows)
        if seen != {r[0] for r in rm}:
            built_bad.append(f"{kind}: unreachable {sorted(r[1] for r in rm if r[0] not in seen)}")
        # beds
        cap = sum(BED_CAPACITY.get(a[1], 0) for a in assets)
        if cap < want_heads:
            built_bad.append(f"{kind}: {cap} beds for {want_heads} souls")
        if kind == "Swamp Witch's Hut" and not {"Bed", "Hearth", "Cauldron"} <= {a[1] for a in assets}:
            built_bad.append(f"{kind}: missing core witch furnishings (bed, hearth, cauldron)")
        if kind in UNPEOPLED and not any(a[1] in ("Bedroll", "Bed", "Straw Pallet") for a in assets):
            built_bad.append(f"{kind}: no bedding as dressing")
        # props in their rooms and storeys, a light in every room, a valid non-wild style
        by_room = {r[0]: r for r in rm}
        poly = {r[0]: Polygon(json.loads(r[3])[0]) for r in rm}
        for a in assets:
            if a[0] not in by_room or by_room[a[0]][2] != a[4] or poly[a[0]].distance(Point(a[2], a[3])) > 1e-6:
                built_bad.append(f"{kind}: {a[1]} is off its room")
                break
        for r in rm:
            names = [a[1] for a in assets if a[0] == r[0]]
            if not any(LIGHTABLE.search(n) or KEPT_FIRE.search(n) for n in names):
                built_bad.append(f"{kind}: {r[1]} has no light")
            st = (json.loads(r[4]) or {}).get("style") or {}
            if not (st.get("floor") in VALID_FLOORS and st.get("wall") in VALID_WALLS and st.get("kind")
                    and st.get("wild") is not True):
                built_bad.append(f"{kind}: {r[1]} style {st}")
        # footprint and windows
        dims = rows("MATCH (s:LocationNode {id: $s}) RETURN s.width, s.height", {"s": sid})[0]
        if abs(dims[0] - plan["w"]) > 1e-6 or abs(dims[1] - plan["l"]) > 1e-6:
            built_bad.append(f"{kind}: footprint {dims} != {plan['w']}x{plan['l']}")
        if kind == "Smuggler's Cove" and wins:
            built_bad.append("Smuggler's Cove has windows (natural rock)")
        if kind not in ("Smuggler's Cove", "Bandit Hideout") and not wins:
            built_bad.append(f"{kind}: no windows at all")
        # P1 (F13): every above-ground HABITABLE room of the plan has a window of its own (not merely the Structure)
        by_key = {json.loads(r_[4] or "{}").get("plan_key"): r_ for r_ in rm}
        for pr in plan["rooms"]:
            if pr["windows"] is True and pr["z"] >= 0 and pr["kind"] in ("hall", "bedroom", "workshop") and not pr.get("poly"):
                rr = by_key.get(pr["key"])
                if rr is None:
                    continue
                ring = Polygon(json.loads(rr[3])[0]).exterior
                if not any(w_[2] == pr["z"] and ring.distance(Point(w_[0], w_[1])) < 0.2 for w_ in wins):
                    built_bad.append(f"{kind}: the habitable room {pr['key']} has no window of its own")
    check("L3 each of the twelve kinds builds through ensure_structure_interior (a second entry creates nothing): "
          "the planned rooms by deterministic id, every room reachable from the entrance by CONNECTS_TO, the parent "
          "joined to the entrance room both ways, beds >= the trade's headcount, props in their room and storey, a "
          "light in every room, a valid non-wild style, the Structure's footprint the plan's", not built_bad,
          "; ".join(built_bad[:4]))

    rm, assets, wins, door_rows = structure_state(lm["Mine Shaft"])
    check("L3 the mine goes below grade: a z -1 gallery and ore face, a stair pair joining them to the adit",
          {r[2] for r in rm} == {-1, 0} and sum(1 for r in rm if r[2] == -1) == 3)
    rm, assets, wins, door_rows = structure_state(lm["Lighthouse"])
    check("L3 the lighthouse stands seven storeys up its tower, its lantern carries the Great Lamp and the watch "
          "light role, and its lamp gallery is OPEN (courtyard) round it",
          {r[2] for r in rm} == {0, 1, 2, 3, 4, 5, 6}
          and any(a[1] == "Great Lamp" for a in assets)
          and any((json.loads(r[4]) or {}).get("light_role") == lp.WATCH_ROLE and r[1] == "Lantern" for r in rm)
          and any(r[1] == "Lamp Gallery" and r[2] == 6
                  and ((json.loads(r[4]) or {}).get("style") or {}).get("kind") == "courtyard" for r in rm))
    rm, assets, wins, door_rows = structure_state(lm["Smuggler's Cove"])
    chamber = next(r[0] for r in rm if r[1] == "Hidden Chamber")
    store = next(r[0] for r in rm if r[1] == "Smugglers' Store")
    locked = [d for d in door_rows if d[0] == store and d[1] == chamber]
    check("L3 the cove's hidden chamber stands behind a locked door off the store (the one thing it keeps barred)",
          len(locked) == 1 and locked[0][2] is True and locked[0][3] == 15
          and all(d[2] is False for d in door_rows if (d[0], d[1]) != (store, chamber)))

    # a turned lot, an old world's landmark
    made_t = ensure_structure_interior(conn, turned)
    rm_t, assets_t, wins_t, doors_t = structure_state(turned)
    ent_t = rows("MATCH (p:LocationNode {id: $p})-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
                 "RETURN r.id", {"p": pts["Forest"], "s": turned})
    poly_t = {r[0]: Polygon(json.loads(r[3])[0]) for r in rm_t}
    door_ok = all(poly_t[a].distance(Point(json.loads(path)[0])) < 1e-6 and poly_t[b].distance(Point(json.loads(path)[0])) < 1e-6
                  for a, b, _l, _d, path in doors_t if path)
    check("L3 a turned lot (angle 37) builds: every room reachable, every door point on both its rooms' turned polygons",
          made_t is True and len(rm_t) == 7 and ent_t and reachable(ent_t[0][0], doors_t) == {r[0] for r in rm_t} and door_ok
          and bool(doors_t), f"{len(rm_t)} rooms")
    made_o = ensure_structure_interior(conn, old)
    rm_o, assets_o, _w, _d = structure_state(old)
    check("L3 an old world's landmark (no blob, named '<County> Lighthouse') is told by its name and builds the lighthouse",
          made_o is True and len(rm_o) == len(lp.plan_landmark("Lighthouse", old)["rooms"])
          and any(a[1] == "Great Lamp" for a in assets_o))
    real = rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' AND p.type IN $biomes "
                "AND NOT s.id STARTS WITH 'loc_lmprobe' AND NOT s.id STARTS WITH 'loc_ocprobe' RETURN s.id, s.name, s.blob, p.id "
                "ORDER BY s.id", {"biomes": list(oc.BIOMES)})
    real_pick = None
    for sid_, name_, blob_, pid_ in real:
        k = oc.kind_of(json.loads(blob_) if blob_ else {}, name_)
        if k in BUILT_KINDS and not structure_state(sid_)[0]:
            real_pick = (sid_, name_, k)
            break
    if real_pick:
        made_r = ensure_structure_interior(conn, real_pick[0])
        rm_r, assets_r, _w, doors_r = structure_state(real_pick[0])
        ent_r = rows("MATCH (p:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
                     "WHERE p.type IN $biomes RETURN r.id", {"s": real_pick[0], "biomes": list(oc.BIOMES)})
        check(f"L3 the world's own hollow {real_pick[2]} ('{real_pick[1]}') builds and is reachable",
              made_r is True and rm_r and ent_r and reachable(ent_r[0][0], doors_r) == {r[0] for r in rm_r})
    else:
        check("L3 the world has no hollow built-kind landmark of its own to enter (the fixtures above stand)", True)

    # ===== L4: PEOPLE ==============================================================================
    import world_api
    world_api.configure(conn)
    ppl_bad = []
    for kind in sorted(UNPEOPLED):
        sid = lm[kind]
        payload = world_api.world_building(sid)
        again = backfill_structure_occupants(conn, sid)
        n_chars = rows("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) RETURN count(c)", {"s": sid})[0][0]
        if payload["occupants"] != [] or again is not False or n_chars != 0:
            ppl_bad.append(f"{kind}: {len(payload['occupants'])} occupants, backfill {again}, {n_chars} chars")
        if payload["scene"] is None or payload["scene"]["kind"] != kind:
            ppl_bad.append(f"{kind}: scene {payload['scene']}")
    check("L4 an unpeopled kind (cove, hideout) entered through world_building has NO occupants (not a Keeper), the "
          "backfill refuses it, and it carries its `scene`", not ppl_bad, "; ".join(ppl_bad[:3]))
    ppl_bad = []
    for kind in sorted(BUILT_KINDS - UNPEOPLED):
        sid = lm[kind]
        payload = world_api.world_building(sid)
        want = OCCUPATIONS.get(occupation_subcategory(struct_blobs[kind], f"Probe {kind}"), ("Keeper", 1))[1]
        sleepers = payload["sleepers"] or {}
        bed_rooms = {a["room_id"] for a in payload["asset_points"] if a["name"] in BEDS}
        slept = [c for r, cs in sleepers.items() for c in cs]
        if len(payload["occupants"]) != want or len(slept) != want or any(r not in bed_rooms for r in sleepers):
            ppl_bad.append(f"{kind}: {len(payload['occupants'])} occupants (want {want}), {len(slept)} sleepers, "
                           f"rooms with beds {len(bed_rooms)}")
        if len(payload["entrances"]) != 1 or payload["entrances"][0]["room"] not in {r["id"] for r in payload["rooms"]}:
            ppl_bad.append(f"{kind}: entrances {payload['entrances']}")
    check("L4 a peopled kind is staffed with its trade's headcount on entry, every soul sleeps in a room that has a bed, "
          "the payload carries its entrance", not ppl_bad, "; ".join(ppl_bad[:3]))
    # by day the household stands in the room the front door opens into (presence_seed's common room), not in the
    # first room by id (the byre, the net store, the adit)
    from db import presence_seed
    day_bad = []
    for kind in sorted(BUILT_KINDS - UNPEOPLED):
        sid = lm[kind]
        meta_rows = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                         "RETURN r.id, r.z_level, r.blob", {"s": sid})
        meta_rows.sort(key=lambda r: (r[1] or 0, r[0]))
        # THE FRONT DOOR'S ROOM. Entered through world_building, a built landmark HOSTS its place (the look spike,
        # S1): the point connects to its open-air wild room, and THAT room's door opens into the common room
        entrance = rows("MATCH (w:LocationNode {id: $w})-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-"
                        "(s:LocationNode {id: $s}) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                        {"s": sid, "w": oc.wild_room_id(sid)})
        if not entrance:
            entrance = rows("MATCH (p:LocationNode)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode "
                            "{id: $s}) WHERE p.type IN $biomes RETURN r.id", {"s": sid, "biomes": list(oc.BIOMES)})
        entrance = entrance[0][0]
        got = presence_seed._house_room_for("probe_soul", 12, "1066-03-01", meta_rows, None)
        if got != entrance:
            day_bad.append(f"{kind}: {got} != {entrance}")
    check("L4 by day a peopled kind's household stands in its common room (the one the front door opens into, "
          "room_role hall), as presence_seed seats it", not day_bad, "; ".join(day_bad[:3]))

    # ===== L5: UNCHANGED ===============================================================================
    toll = "loc_lmprobe_toll"
    village = rows("MATCH (v:LocationNode) WHERE v.type IN ['Village', 'Settlement'] RETURN v.id ORDER BY v.id LIMIT 1")
    nodes = [{"id": toll, "name": "Probe Bridge Toll House", "type": "Structure", "x": 5.0, "y": 5.0,
              "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
              "blob": {"kind": "Toll House", "charter_subcategory": "Toll House"}}]
    edges = [{"type": "CONTAINS", "from": county, "to": toll}]
    town = {}
    if village:
        town = {"workshop": ("loc_lmprobe_workshop", "Carpenter"), "lighthouse": ("loc_lmprobe_vlight", "Lighthouse"),
                "cabin": ("loc_lmprobe_vcabin", "Hunter's Cabin")}
        for _k, (tid, sub) in town.items():
            nodes.append({"id": tid, "name": f"{sub} [9]", "type": "Structure", "x": 1.0, "y": 1.0, "elevation": 0.0,
                          "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
                          "blob": {"charter_category": "Function", "charter_subcategory": sub,
                                   "parent_settlement_id": village[0][0]}})
            edges.append({"type": "CONTAINS", "from": village[0][0], "to": tid})
    branch_ids = {}
    for kind in BRANCH_KINDS:
        branch_ids[kind] = lm[kind]
    _insert_nodes_edges(conn, nodes, edges)

    def plan_keys(sid):
        return [r for r in structure_state(sid)[0] if "plan_key" in (json.loads(r[4]) or {})]

    ensure_structure_interior(conn, toll)
    rm_toll, assets_toll, _w_toll, _d_toll = structure_state(toll)
    toll_blob = json.loads(rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": toll})[0][0] or "{}")
    check("L5 a toll house gets its purpose-built TOLL_PLANNERS interior (Toll Chamber + Keeper's Quarters, stamped)",
          {r[1] for r in rm_toll} == {"Toll Chamber", "Keeper's Quarters"} and len(plan_keys(toll)) == 2
          and (toll_blob.get("landmark_plan") or {}).get("kind") == "Toll House"
          and {"Chest", "Tally Board"} <= {a[1] for a in assets_toll}, str([r[1] for r in rm_toll]))
    if village:
        for _k, (tid, sub) in town.items():
            ensure_structure_interior(conn, tid)
        rm_w = structure_state(town["workshop"][0])[0]
        # (the town shops, 2026-11-12, a deliberate change: a Carpenter lot is laid out by db/town_shop_plan.py on the
        # same engine -- its rooms carry `shop_plan` -- and still never by the wilderness landmark planner, whose
        # mint stamps every room `plan_version`)
        blobs_w = [json.loads(r[4] or "{}") or {} for r in rm_w]
        check("L5 a town workshop (a Carpenter lot) is the town shop plan's (a Shop and its Workshop, every room "
              "`shop_plan`), never the wilderness landmark planner's (no room stamped `plan_version`)",
              any(r[1] == "Workshop" for r in rm_w) and any(r[1] == "Shop" for r in rm_w) and blobs_w
              and all(b.get("shop_plan") for b in blobs_w) and not any(b.get("plan_version") for b in blobs_w),
              str([r[1] for r in rm_w]))
        rm_l = structure_state(town["lighthouse"][0])[0]
        rm_c = structure_state(town["cabin"][0])[0]
        check("L5 a town lot whose subcategory is a built kind's name ('Lighthouse', 'Hunter's Cabin') is still the cascade's "
              "(the PARENT must be a wilderness point): rooms, none of them planned",
              rm_l and rm_c and not plan_keys(town["lighthouse"][0]) and not plan_keys(town["cabin"][0]))
    else:
        check("L5 the world has no village to hold town lots (the toll house above stands)", True)
    branch_bad = []
    for kind, sid in branch_ids.items():
        if kind in lp.MILL_KINDS:
            continue          # (the two mills are PLANNED now: the check below; mill_probe has the rest)
        made_b = ensure_structure_interior(conn, sid)
        rm_b, assets_b, wins_b, _d = structure_state(sid)
        exp_nodes, exp_edges = [], []
        # (the Isolated Monastery is db/religious_plan.py's since bug batch 11-21 P10: planned rooms, fitted for the
        # faith ensure_structure_interior hands it -- its place's -- so the expectation is built for that faith)
        from db.generate_on_demand import _place_faith
        holy = kind == "Isolated Monastery"
        pg.generate_house_interior(exp_nodes, exp_edges, sid, kind, 48.0, 52.0, 10.0, 10.0, 0.0, 1.0, pts[biome_of_kind(kind)],
                                   faith=_place_faith(conn, pts[biome_of_kind(kind)], (kind,)) if holy else None)
        exp_rooms = sorted((n["name"], n["z_level"]) for n in exp_nodes if n["type"] == "Room")
        # (a Choir Bench is a plain Bench once the place's faith turns the Latin fittings, holy_fittings_rename: Neon diff2 #9)
        exp_assets = sorted(n["name"].replace("Choir Bench", "Bench") for n in exp_nodes if n["type"] == "AssetPoint")
        exp_wins = sum(1 for n in exp_nodes if n["type"] == "Window")
        if not (made_b is True and sorted((r[1], r[2]) for r in rm_b) == exp_rooms
                and sorted(a[1].replace("Choir Bench", "Bench") for a in assets_b) == exp_assets and len(wins_b) == exp_wins
                and bool(plan_keys(sid)) == holy):
            branch_bad.append(kind)
    check("L5 the two poi_generator 'branch' kinds still left (Isolated Monastery, Farmstead) build exactly what "
          "generate_house_interior makes of them: the same rooms, props and windows (the monastery's planned by "
          "religious_plan, the farmstead's not)",
          not branch_bad, str(branch_bad))
    mill_bad = []
    for kind in lp.MILL_KINDS:
        sid = branch_ids[kind]
        made_m = ensure_structure_interior(conn, sid)
        rm_m = structure_state(sid)[0]
        blob_m = json.loads(rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid})[0][0])
        stamp = blob_m.get("landmark_plan") or {}
        want = {r["key"] for r in lp.plan_landmark(kind, sid)["rooms"]}
        if not (made_m is True and {json.loads(r[4])["plan_key"] for r in rm_m} == want
                and stamp.get("kind") == kind and stamp.get("version") == lp.MILL_PLAN_VERSION
                and (blob_m.get("machine") or {}).get("kind") == kind.lower() and blob_m["machine"]["parts"]
                and ensure_structure_interior(conn, sid) is False):
            mill_bad.append(kind)
    check("L5 an unminted Watermill and Windmill under a wilderness point are PLANNED (the machine slice): the "
          "planned rooms by plan_key, the `landmark_plan` stamp and the `machine` on the Structure's blob, and a "
          "second entry creates nothing", not mill_bad, str(mill_bad))
    gen_src = open(os.path.join(_HERE, "generate_on_demand.py"), encoding="utf-8").read()
    check("L5 the hook keys on the table's mode and the PARENT's type, before the cascade (the mills' hook after it)",
          "open_country.mode_of(open_country.kind_of(blob, b_name)) == \"built\"" in gen_src
          and "open_country.kind_of(blob, b_name) in (\"Watermill\", \"Windmill\")" in gen_src
          and gen_src.index("landmark_plans.ensure_landmark_interior") < gen_src.index("generate_house_interior(\n        new_nodes"))

    # ===== L6: S1b WATER LANDMARK EXTERIORS (pure) =================================================
    fc_exts = [lp.exterior_of(lp.plan_landmark("Ferry Crossing", k, 2, 180.0)) for k in KEYS]
    check("L6 Ferry Crossing exterior has house box, landing lean_to, jetty (w 2-3, d 8-14, deck_y 0.5-0.9, pile_step) "
          "and raft (w 3-4, d 5-7, deck_y 0.2) moored at the jetty's end",
          all([b["shape"] for b in e["massing"]] == ["box", "lean_to", "jetty", "raft"]
              and 2.0 <= e["massing"][2]["w"] <= 3.0 and 8.0 <= e["massing"][2]["d"] <= 14.0
              and 0.5 <= e["massing"][2]["deck_y"] <= 0.9 and e["massing"][2]["pile_step"] > 0
              and 3.0 <= e["massing"][3]["w"] <= 4.0 and 5.0 <= e["massing"][3]["d"] <= 7.0
              and abs(e["massing"][3]["deck_y"] - 0.2) < 1e-6
              for e in fc_exts))
    fs_exts = [lp.exterior_of(lp.plan_landmark("Fishing Shack", k, 1, 90.0)) for k in KEYS]
    check("L6 Fishing Shack exterior has shack box, nets lean_to, jetty (w 2-3, d 8-14, deck_y 0.5-0.9, pile_step) "
          "and outdoor boat/rack props",
          all([b["shape"] for b in e["massing"]] == ["box", "lean_to", "jetty"]
              and 2.0 <= e["massing"][2]["w"] <= 3.0 and 8.0 <= e["massing"][2]["d"] <= 14.0
              and 0.5 <= e["massing"][2]["deck_y"] <= 0.9 and e["massing"][2]["pile_step"] > 0
              and {"Rowing Boat", "Net Rack", "Drying Rack"} <= {p[0] for p in e["props"]}
              for e in fs_exts))
    sw_exts = [lp.exterior_of(lp.plan_landmark("Swamp Witch's Hut", k, 0)) for k in KEYS]
    check("L6 Swamp Witch's Hut exterior has stilted box (stilts_h 1.2-2.0 m) and plank walkway jetty (deck_y 0.3-0.6 m)",
          all([b["shape"] for b in e["massing"]] == ["box", "jetty"]
              and 1.2 <= e["massing"][0].get("stilts_h", 0.0) <= 2.0
              and 2.0 <= e["massing"][1]["w"] <= 3.0 and 8.0 <= e["massing"][1]["d"] <= 14.0
              and 0.3 <= e["massing"][1]["deck_y"] <= 0.6 and e["massing"][1]["pile_step"] > 0
              for e in sw_exts))
    sc_exts = [lp.exterior_of(lp.plan_landmark("Smuggler's Cove", k, 0)) for k in KEYS]
    check("L6 Smuggler's Cove exterior is a cave_mouth (w 4-7, h 3-5, depth 6-10) at the front door plus a timber lean_to",
          all([b["shape"] for b in e["massing"]] == ["cave_mouth", "lean_to"]
              and 4.0 <= e["massing"][0]["w"] <= 7.0 and 3.0 <= e["massing"][0]["h"] <= 5.0
              and 6.0 <= e["massing"][0]["depth"] <= 10.0
              and (e["massing"][0]["x"], e["massing"][0]["y"]) == e["door"]
              for e in sc_exts))

    # ===== L7: S2 HIGH-GROUND LANDMARK EXTERIORS (pure) ============================================
    ms_plans = [lp.plan_landmark("Mine Shaft", k, 3) for k in KEYS]
    ms_exts = [lp.exterior_of(pl) for pl in ms_plans]
    check("L7 Mine Shaft exterior has winding house box, headframe (w 3.5-5, h 8-12) and adit (w 2.5-3.5, h 2.5-3.2, "
          "depth 6-10) outside the house box, with the door unchanged",
          all([b["shape"] for b in e["massing"]] == ["box", "headframe", "adit"]
              and 3.5 <= e["massing"][1]["w"] <= 5.0 and 8.0 <= e["massing"][1]["h"] <= 12.0
              and 2.5 <= e["massing"][2]["w"] <= 3.5 and 2.5 <= e["massing"][2]["h"] <= 3.2
              and 6.0 <= e["massing"][2]["depth"] <= 10.0
              and (abs(e["massing"][1]["x"] - e["massing"][0]["x"]) >= (e["massing"][1]["w"] + e["massing"][0]["w"]) * 0.5
                   or abs(e["massing"][1]["y"] - e["massing"][0]["y"]) >= (e["massing"][1]["d"] + e["massing"][0]["d"]) * 0.5)
              and (abs(e["massing"][2]["x"] - e["massing"][0]["x"]) >= (e["massing"][2]["w"] + e["massing"][0]["w"]) * 0.5
                   or abs(e["massing"][2]["y"] - e["massing"][0]["y"]) >= (e["massing"][2]["d"] + e["massing"][0]["d"]) * 0.5)
              and e["door"] == (pl["entrance"]["x"], pl["entrance"]["y"])
              for pl, e in zip(ms_plans, ms_exts)))
    ac_exts = [lp.exterior_of(lp.plan_landmark("Alpine Cabin", k, 2)) for k in KEYS]
    check("L7 Alpine Cabin exterior has a two-storey box (stone ground storey, material_upper='timber', steep roof_pitch) "
          "and an uphill woodpile lean_to",
          all([b["shape"] for b in e["massing"]] == ["box", "lean_to"]
              and e["material"] == "stone"
              and e["massing"][0].get("material_upper") == "timber"
              and 50.0 <= float(e["massing"][0].get("roof_pitch") or 0.0) <= 56.0
              and e["massing"][0]["h"] >= 5.0
              and e["massing"][1]["low_dir"] == (0.0, 1.0)
              and {"Woodpile", "Log Stack"} <= {p[0] for p in e["props"]}
              for e in ac_exts))

    # ===== L8: S3b LOWLAND BUILT LANDMARK EXTERIORS (pure) =========================================
    cb_plans = [lp.plan_landmark("Charcoal Burner's Kiln", k, 2) for k in KEYS]
    cb_exts = [lp.exterior_of(pl) for pl in cb_plans]
    check("L8 Charcoal Burner's Kiln exterior has burner's hut box plus active smoking clamp (r 2.5-4, h 1.6-2.4) "
          "and spent clamp ring (r 2.5-4, h 0.3) beside it",
          all([b["shape"] for b in e["massing"]] == ["box", "clamp", "clamp"]
              and 2.5 <= e["massing"][1]["r"] <= 4.0 and 1.6 <= e["massing"][1]["h"] <= 2.4
              and 2.5 <= e["massing"][2]["r"] <= 4.0 and abs(e["massing"][2]["h"] - 0.3) < 1e-6
              and e["door"] == (pl["entrance"]["x"], pl["entrance"]["y"])
              for pl, e in zip(cb_plans, cb_exts)))
    ib_plans = [lp.plan_landmark("Iron Bog", k, 1) for k in KEYS]
    ib_exts = [lp.exterior_of(pl) for pl in ib_plans]
    ib_names = lambda e: [p[0] for p in e["props"]]  # noqa: E731
    check("L8 Iron Bog exterior has the bog-iron man's turf-roofed hut, its ore shed lean-to and a smoking charcoal "
          "stack (r 2.5-4, h 1.6-2.4); one bloomery, 2-3 ore heaps, 3-4 bog pits, a plank walk; and no two bogs alike",
          all([b["shape"] for b in e["massing"]] == ["box", "lean_to", "clamp"] and e["massing"][0]["roof"] == "turf"
              and 2.5 <= e["massing"][2]["r"] <= 4.0 and 1.6 <= e["massing"][2]["h"] <= 2.4
              and e["massing"][2]["smoking"] is True
              and ib_names(e).count("Bloomery") == 1 and 2 <= ib_names(e).count("Ore Heap") <= 3
              and 3 <= ib_names(e).count("Bog Pit") <= 4 and ib_names(e).count("Plank Walk") >= 1
              and set(ib_names(e)) <= set(lp.MAPPED_NAMES) | set(lp.NEW_ASSET_NAMES)
              and e["door"] == (pl["entrance"]["x"], pl["entrance"]["y"])
              for pl, e in zip(ib_plans, ib_exts))
          and len({repr(e["props"]) for e in ib_exts}) == len(ib_exts))
    ro_plans = [lp.plan_landmark("Ranger's Outpost", k, 2) for k in KEYS]
    ro_exts = [lp.exterior_of(pl) for pl in ro_plans]
    check("L8 Ranger's Outpost exterior has lodge box, closed palisade ring (h 2.2-3.0, one gate on front) and corner "
          "timber watch tower (roof='none', parapet)",
          all([b["shape"] for b in e["massing"]] == ["box", "palisade", "tower"]
              and 2.2 <= e["massing"][1]["h"] <= 3.0
              and len(e["massing"][1]["ring"]) >= 4 and e["massing"][1]["ring"][0] == e["massing"][1]["ring"][-1]
              and isinstance(e["massing"][1]["gate"], (list, tuple)) and len(e["massing"][1]["gate"]) == 2
              and e["massing"][2]["roof"] == "none" and 0.8 <= float(e["massing"][2].get("parapet") or 0.0) <= 1.5
              and e["door"] == (pl["entrance"]["x"], pl["entrance"]["y"])
              for pl, e in zip(ro_plans, ro_exts)))
    bh_plans = [lp.plan_landmark("Bandit Hideout", k, 4) for k in KEYS]
    bh_exts = [lp.exterior_of(pl) for pl in bh_plans]
    check("L8 Bandit Hideout exterior has hideout box, rim palisade (h 2.2-3.0, closed ring, one gate) and two lean_to blocks",
          all([b["shape"] for b in e["massing"]] == ["box", "palisade", "lean_to", "lean_to"]
              and 2.2 <= e["massing"][1]["h"] <= 3.0
              and len(e["massing"][1]["ring"]) >= 4 and e["massing"][1]["ring"][0] == e["massing"][1]["ring"][-1]
              and isinstance(e["massing"][1]["gate"], (list, tuple)) and len(e["massing"][1]["gate"]) == 2
              and e["door"] == (pl["entrance"]["x"], pl["entrance"]["y"])
              for pl, e in zip(bh_plans, bh_exts)))


def main():
    work = tempfile.mkdtemp(prefix="landmark_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "landmark_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
