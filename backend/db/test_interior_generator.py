r"""
Smoke tests for generate_house_interior — runs standalone, no KuzuDB needed
(the generator only appends dicts to lists).

    cd backend && .venv\Scripts\python.exe db\test_interior_generator.py

Checks:
  1. Every archetype generates without raising, and all asset points land
     inside the structure footprint.
  2. Wall furniture sits flush: known wall-snapped props are within
     WALL_CLEAR + half-depth (+ tolerance) of their room's polygon edge.
  3. Houses vary: two structures of the same subcategory get different
     furniture layouts.
  4. Determinism: the same structure id regenerates identically.
  5. The market is an open-air plaza: one wall-less 'plaza' room full of
     stalls, no windows.
"""
import json
import math
import os
import sys

from shapely.geometry import Point, Polygon

from db.poi_generator import generate_house_interior

WALL_CLEAR = 0.18
# Mirror of the generator's half-depth table for the props we verify.
DEPTHS = {
    "Bed": 1.0, "Lord's Bed": 1.25, "Bunk Bed": 1.0, "Shelf": 0.22,
    "Cupboard": 0.28, "Dresser": 0.31, "Chest": 0.33, "Hearth": 0.5,
    "Counter": 0.38, "Service Bar": 0.38, "Workbench": 0.43,
    "Cattle Stall": 0.55, "Horse Stall": 0.55, "Infirmary Bed": 1.0,
}

ARCHETYPES = [
    "Small House", "Big House", "Large Farm", "Tavern", "Inn", "Market",
    "Fish Market", "Blacksmith", "Church", "Barracks", "Stables",
    "Watchtower", "Guildhall", "Keep", "Kennel", "Bakery", "Cathedral",
    "Monastery", "Windmill", "Watermill", "Gatehouse", "Barber-Surgeon",
    "Prison", "Bathhouse", "Infirmary", "Alchemist", "Scribe", "Cooper",
    "Carpenter", "Weaver", "Fletcher", "Glassblower", "Potter", "Brewery",
]

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print(f"  FAIL: {msg}")


def gen(sid, sub, w=9.0, l=11.0, angle=0.0, lx=50.0, ly=50.0):
    nodes, edges = [], []
    generate_house_interior(nodes, edges, sid, sub, lx, ly, w, l, angle, 0.0, "parent")
    return nodes, edges


def rooms_of(nodes):
    return [n for n in nodes if n["type"] == "Room"]


def assets_of(nodes):
    return [n for n in nodes if n["type"] == "AssetPoint"]


def room_poly(room):
    return Polygon(json.loads(room["polygon"])[0])


def room_of_asset(nodes, edges, asset):
    contains = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    rid = contains.get(asset["id"])
    for n in nodes:
        if n["id"] == rid:
            return n
    return None


def dist_to_edge(poly, x, y):
    return poly.exterior.distance(Point(x, y))


# ---- 1. every archetype generates, assets stay inside the footprint --------
print("1. all archetypes generate; assets inside footprint")
for i, sub in enumerate(ARCHETYPES):
    big = sub in ("Keep", "Cathedral", "Monastery", "Guildhall", "Market", "Fish Market")
    w, l = (24.0, 28.0) if big else (9.0, 11.0)
    angle = 30.0 if i % 3 == 0 else 0.0
    try:
        nodes, edges = gen(f"loc_test_{sub}", sub, w=w, l=l, angle=angle)
    except Exception as exc:  # noqa: BLE001
        check(False, f"{sub}: generator raised {exc!r}")
        continue
    rooms = rooms_of(nodes)
    assets = assets_of(nodes)
    check(len(rooms) >= 1, f"{sub}: no rooms")
    check(len(assets) >= 2, f"{sub}: only {len(assets)} asset points")
    # Footprint = union bound: everything must be within the rotated rect
    # (checked against each room poly with a small margin).
    polys = [room_poly(r) for r in rooms]
    for a in assets:
        p = Point(a["local_x"], a["local_y"])
        inside = any(poly.buffer(0.12).contains(p) for poly in polys)
        check(inside, f"{sub}: '{a['name']}' outside every room polygon")

# ---- 2. wall furniture is flush ---------------------------------------------
print("2. wall furniture sits flush against walls")
nodes, edges = gen("loc_flush", "Small House")
for a in assets_of(nodes):
    if a["name"] not in DEPTHS:
        continue
    room = room_of_asset(nodes, edges, a)
    if room is None or room["type"] != "Room":
        continue
    d = dist_to_edge(room_poly(room), a["local_x"], a["local_y"])
    expected = WALL_CLEAR + DEPTHS[a["name"]]
    # Wall pieces must hug the wall; freestanding pieces (tables) aren't listed.
    check(d <= expected + 0.1,
          f"Small House '{a['name']}': {d:.2f} m from wall (expected <= {expected + 0.1:.2f})")

# Same check under rotation — snug must survive the world transform.
nodes, edges = gen("loc_flush_rot", "Small House", angle=47.0, lx=120.0, ly=80.0)
for a in assets_of(nodes):
    if a["name"] not in ("Bed", "Shelf", "Hearth", "Workbench"):
        continue
    room = room_of_asset(nodes, edges, a)
    if room is None:
        continue
    d = dist_to_edge(room_poly(room), a["local_x"], a["local_y"])
    expected = WALL_CLEAR + DEPTHS[a["name"]]
    check(d <= expected + 0.1,
          f"rotated Small House '{a['name']}': {d:.2f} m from wall")

# ---- 3. two houses differ ----------------------------------------------------
print("3. houses vary between structures")
n1, _ = gen("loc_var_a", "Small House", lx=50.0, ly=50.0)
n2, _ = gen("loc_var_b", "Small House", lx=120.0, ly=85.0)
sig1 = sorted((a["name"], round(a["local_x"], 2), round(a["local_y"], 2)) for a in assets_of(n1))
sig2 = sorted((a["name"], round(a["local_x"], 2), round(a["local_y"], 2)) for a in assets_of(n2))
check(sig1 != sig2, "two Small Houses generated identical furniture layouts")

# ---- 4. determinism -----------------------------------------------------------
print("4. same structure id regenerates identically")
n3, _ = gen("loc_var_a", "Small House", lx=50.0, ly=50.0)
sig3 = sorted((a["name"], round(a["local_x"], 2), round(a["local_y"], 2)) for a in assets_of(n3))
check(sig1 == sig3, "same structure id produced a different layout on regeneration")

# ---- 4b. nothing blocks a doorway, nothing overlaps hard ---------------------
print("4b. placement respects doors and existing furniture")
RADII = {
    "Chair": 0.35, "Stool": 0.3, "Bench": 0.85, "Table": 0.85,
    "Refectory Table": 1.3, "Bed": 1.05, "Lord's Bed": 1.3, "Bunk Bed": 1.05,
    "Chest": 0.5, "Cupboard": 0.62, "Dresser": 0.68, "Shelf": 0.55,
    "Hearth": 0.95, "Counter": 1.15, "Service Bar": 1.15, "Workbench": 0.9,
    "Candle Stand": 0.25, "Wall Sconce": 0.15, "Spinning Wheel": 0.6,
    "Loom": 0.8, "Cradle": 0.55, "Washbasin": 0.35, "Barrel": 0.4,
    "Crate": 0.42, "Crate Stack": 0.7, "Sack": 0.35, "Sack Pile": 0.5,
    "Basket": 0.35, "Firewood": 0.45,
}
IGNORE_PAIRS = {"Dais", "Throne", "Banner", "Pews Row"}  # intentionally close

def edges_to_doors(nodes, edges):
    """door path points per room id (world coords) from CONNECTS_TO edges."""
    by_room = {}
    for e in edges:
        if e["type"] != "CONNECTS_TO" or not e.get("path"):
            continue
        pts = json.loads(e["path"])
        if pts:
            by_room.setdefault(e["from"], []).append(tuple(pts[0]))
            by_room.setdefault(e["to"], []).append(tuple(pts[0]))
    return by_room

from db import landmark_zones as _lz, room_catalog as _rc  # noqa: E402
_WALL_SKIP = set(_lz.WALL_FLAT) | set(_lz.RAFTER_HUNG) | set(_rc._WALL_HUNG) | {"Banner", "Tapestry"}

for sub in ("Small House", "Big House", "Tavern", "Large Farm", "Bakery", "Barber-Surgeon", "Fish Market"):
    nodes, edges = gen(f"loc_coll_{sub}", sub)
    doors = edges_to_doors(nodes, edges)
    contains = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    rooms_by_id = {n["id"]: n for n in rooms_of(nodes)}
    by_room = {}
    for a in assets_of(nodes):
        by_room.setdefault(contains.get(a["id"]), []).append(a)
    for rid, assets in by_room.items():
        rnode = rooms_by_id.get(rid) or {}
        rblob = rnode.get("blob") or {}
        is_plan = bool(rblob.get("shop_plan") or rblob.get("house_plan"))
        for a in assets:
            for dx, dy in doors.get(rid, ()):
                d = math.hypot(a["local_x"] - dx, a["local_y"] - dy)
                check(d >= 0.7,
                      f"{sub}: '{a['name']}' {d:.2f} m from a doorway (blocks it)")
        floor_assets = [a for a in assets if a["name"] not in _WALL_SKIP and not (a.get("blob") or {}).get("hang")]
        if is_plan:
            shapes = []
            for a in floor_assets:
                yaw = (a.get("blob") or {}).get("yaw")
                face = (math.sin(yaw), math.cos(yaw)) if yaw is not None else None
                shapes.append(_lz.foot(a["name"], a["local_x"], a["local_y"], face))
            for i in range(len(shapes)):
                for j in range(i + 1, len(shapes)):
                    s, t = shapes[i], shapes[j]
                    check(_rc.penetration(s, t) <= _rc.overlap_allowance(s.name, t.name) + 1e-6,
                          f"{sub}: '{s.name}' and '{t.name}' overlap")
        else:
            for i in range(len(floor_assets)):
                for j in range(i + 1, len(floor_assets)):
                    a, b = floor_assets[i], floor_assets[j]
                    if a["name"] in IGNORE_PAIRS or b["name"] in IGNORE_PAIRS:
                        continue
                    if {a["name"], b["name"]} == {"Table", "Bench"}:
                        continue
                    d = math.hypot(a["local_x"] - b["local_x"], a["local_y"] - b["local_y"])
                    ra = RADII.get(a["name"], 0.5)
                    rb = RADII.get(b["name"], 0.5)
                    check(d >= (ra + rb) * 0.5,
                          f"{sub}: '{a['name']}' and '{b['name']}' overlap ({d:.2f} m apart)")
    doors_by_z = {}
    for rid, pts in doors.items():
        rz = (rooms_by_id.get(rid) or {}).get("z_level", 0)
        doors_by_z.setdefault(int(rz), []).extend(pts)
    for wnode in [n for n in nodes if n["type"] == "Window"]:
        wz = int(wnode.get("z_level", 0))
        for dx, dy in doors_by_z.get(wz, ()):
            check(math.hypot(wnode["local_x"] - dx, wnode["local_y"] - dy) >= 1.15,
                  f"{sub}: z{wz} window at ({wnode['local_x']:.2f}, {wnode['local_y']:.2f}) overlaps doorway ({dx:.2f}, {dy:.2f})")

# ---- 4c. every sleeping room is lit -------------------------------------------
print("4c. bedrooms are lit")
LIGHTS = ("Wall Sconce", "Candle Stand", "Hearth", "Lantern", "Rushlight Holder")
for seed in ("light_a", "light_b", "light_c"):
    nodes, edges = gen(f"loc_{seed}", "Small House")
    contains = {e["to"]: e["from"] for e in edges if e["type"] == "CONTAINS"}
    rooms_by_id = {n["id"]: n for n in rooms_of(nodes)}
    lit = {}
    for a in assets_of(nodes):
        rid = contains.get(a["id"])
        if a["name"] in LIGHTS:
            lit[rid] = True
    for n in rooms_of(nodes):
        if "sleeping" in n["name"].lower() or "chamber" in n["name"].lower():
            check(lit.get(n["id"], False), f"{seed}: '{n['name']}' has no light source")

# ---- 5. the market is an open-air plaza --------------------------------------
print("5. market is an open-air stall plaza")
nodes, edges = gen("loc_market", "Market", w=32.0, l=36.0)
rooms = rooms_of(nodes)
check(len(rooms) == 1, f"Market: expected 1 plaza room, got {len(rooms)}")
if rooms:
    style = rooms[0].get("blob", {}).get("style", {})
    check(style.get("kind") == "plaza", f"Market room kind = {style.get('kind')!r}, wanted 'plaza'")
    check(style.get("floor") == "dirt", f"Market floor = {style.get('floor')!r}, wanted 'dirt'")
windows = [n for n in nodes if n["type"] == "Window"]
check(len(windows) == 0, f"Market: {len(windows)} windows on an open-air plaza")
stalls = [a for a in assets_of(nodes) if "Market Stall" in a["name"]]
check(len(stalls) >= 4, f"Market: only {len(stalls)} stalls")
canopy_kinds = {a["name"] for a in stalls}
check(len(canopy_kinds) >= 2, f"Market: stalls all share one canopy ({canopy_kinds})")
check(any(a["name"] == "Well Head" for a in assets_of(nodes)), "Market: no well head")
fish_nodes, _ = gen("loc_fish", "Fish Market", w=18.0, l=20.0)
check(any("Fish" in a["name"] for a in assets_of(fish_nodes)),
      "Fish Market: no fish anywhere")

print()
if failures:
    print(f"{len(failures)} FAILURE(S)")
    sys.exit(1)
print("all interior-generator checks passed")
