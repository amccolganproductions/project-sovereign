"""Open Country probe (Living Places epic 2, phase 2): the wild place table and the open-air mint.

db/open_country.py: the ONE table of the wilderness (BIOMES, KINDS), the keyed layout of a scene's
props, the mint of a point's scene Structure and an outdoor landmark's Room, the `scene` payload.

O1  THE TABLE: BIOMES are exactly poi_generator.BIOME_LOCATIONS' biomes; KINDS are exactly its 31
    kinds, partitioned by mode (15 scene, 12 built, 4 branch) into the lists the design names,
    every kind in exactly one; the unpeopled set is the nine the design names
O2  is_purpose_built: a scene kind and a branch kind are, a "built" kind is not (until its planner
    lands), the old cascade's answers are unchanged (a keep, a market, an inn, a toll house), an old
    world's bare name is told through the table
O3  THE LAYOUT (pure): the same key gives the same props; no prop outside the polygon, in the water
    band (checked for the four cardinal bearings by an independent rectangle test, and for any other
    bearing against the CLIENT's own shoreline: 19.3 m out at 45 degrees), within 6 m of the
    centre or closer to another prop than their radii; a dry biome plans with no band
O4  EVERY BIOME MINTS A POINT SCENE (real database copy): one Structure under the point, ONE
    open-air Room (courtyard, the biome's floor, wild, room_role wild, 40 x 40 on 50,50), props
    inside the room's rules; the call twice creates nothing; a point with NO blob (an old world's)
    mints, its water biome's bearing a crc32 of its id; a point WITH a setting reads its bearings
O5  EVERY "scene" KIND MINTS: a landmark of each outdoor kind, entered through
    ensure_structure_interior, becomes ONE wild Room with its dressing, is stamped, and a second
    entry changes nothing; a "built" or "branch" kind still falls through to the cascade
O6  BEDS AND EMPTINESS: a peopled scene kind lays a Bedroll per soul of its trade; an unpeopled
    kind (and every point's scene) lays none and, entered through world_building, gets NO occupants
    (and backfill_structure_occupants refuses them); a peopled one is still staffed and bedded
O7  move_engine: a biome node resolves to the Room of its scene, and place_player stands the player
    there, both stores agreeing
O8  world_building on a POINT id serves the scene Structure's payload with `scene` filled; a landmark
    carries `scene`; asset points carry `scale` and `tint`; the county listing never lists a point's
    own scene as a landmark and tells built from generic by the table
O9  UNCHANGED: the roadside camp, the war field and a county inn get no `scene` and no wild style
O10 THE FORGE: forge_setting, on a synthetic heightfield, gives a scene-sized setting whose coast and
    river bearings a scene's water comes from
O11 THE SET-PIECE IS THE POINT'S PLACE (bug inbox 10-30): a point with an outdoor landmark within
    HOST_NEAR is entered as that landmark (its dressing, its folk), an old save's bare point scene
    is left standing, a far one is its own place, and the county card calls it no host

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe open_country_probe
"""
import json
import math
import os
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
from db import open_country as oc  # noqa: E402
from db import poi_generator as pg  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


SCENE_KINDS = {"Grazing Pasture", "Ancient Battlefield", "Nomad Camp", "Scavenger's Tent", "Burial Mound",
               "Peat Bog", "Salt Pans", "Pearl Diver's Camp", "Shipwreck", "Overgrown Ruins",
               "Griffon's Peak", "Quarry", "Logging Camp", "Cave Entrance", "Watchtower Ruin"}
BUILT_KINDS = {"Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack", "Ferry Crossing",
               "Charcoal Burner's Kiln", "Lighthouse", "Mine Shaft", "Ranger's Outpost",
               "Swamp Witch's Hut", "Smuggler's Cove", "Bandit Hideout", "Iron Bog", "Hermitage", "Vineyard"}
BRANCH_KINDS = {"Windmill", "Watermill", "Isolated Monastery", "Farmstead"}
UNPEOPLED_KINDS = {"Overgrown Ruins", "Ancient Battlefield", "Burial Mound", "Shipwreck", "Griffon's Peak",
                   "Cave Entrance", "Watchtower Ruin", "Bandit Hideout", "Smuggler's Cove"}


def biome_of_kind(kind):
    if kind == "Iron Bog":
        return "Wetlands"            # a forged site (poi_generator stamps it by a river), not a BIOME_LOCATIONS kind
    if kind == "Vineyard":
        return "Hills"               # a forged site (poi_generator stamps it by vine_land), not a BIOME_LOCATIONS kind
    return next(b for b, lst in pg.BIOME_LOCATIONS.items() if any(k == kind for k, _w in lst))


# ---------------------------------------------------------------------------
# What a prop must obey, from the numbers in the contract (not from the module's helpers)
# ---------------------------------------------------------------------------
def room_shore(bearing, reach=None):
    """Where the water band begins along a bearing, from the contract's numbers (not the module's helpers): the
    place's own water's edge when it is known (`reach`, db/wild_map.water_reach), else the 180 m square's reach
    along the bearing, 90 * (|dx| + |dz|) with (dx, dz) = (sin b, -cos b), less the 9 m band, never under 2 m.
    (The look spike, 2026-10-05: the room is the 180 m square; it was 40 m, its shore the old client's.)"""
    if reach is not None:
        return max(2.0, float(reach))
    b = math.radians(bearing)
    return max(2.0, 90.0 * (abs(math.sin(b)) + abs(math.cos(b))) - 9.0)


def obeys(props, bearing, label, reach=None):
    """(ok, detail): every prop inside the 180 x 180 polygon, 6 m clear of the centre, out of the water band:
    the half-plane past room_shore(bearing, reach) along the bearing."""
    for p in props:
        x, y = p["x"], p["y"]
        if not (-40.0 <= x <= 140.0 and -40.0 <= y <= 140.0):
            return False, f"{label}: {p['name']} off the polygon at {x},{y}"
        if math.hypot(x - 50.0, y - 50.0) < 6.0:
            return False, f"{label}: {p['name']} in the arrival clearing at {x},{y}"
        if bearing is not None:
            b = math.radians(bearing)
            if (x - 50.0) * math.sin(b) - (y - 50.0) * math.cos(b) > room_shore(bearing, reach):
                return False, f"{label}: {p['name']} in the water band at {x},{y} (bearing {bearing})"
    return True, ""


def cardinal_ok(props, bearing, reach=None):
    """The same band as a plain rectangle for the four sides (an independent test)."""
    shore = room_shore(bearing, reach)
    for p in props:
        x, y = p["x"], p["y"]
        if bearing == 0.0 and y < 50.0 - shore:
            return False
        if bearing == 180.0 and y > 50.0 + shore:
            return False
        if bearing == 90.0 and x > 50.0 + shore:
            return False
        if bearing == 270.0 and x < 50.0 - shore:
            return False
    return True


def spaced(props):
    """No two props closer than their two radii."""
    rad = {k: v[0] for k, v in oc.NATURE_PROPS.items()}
    rad.update(oc.DRESSING_RADIUS)
    for i, a in enumerate(props):
        for b in props[i + 1:]:
            # (a stored position is a 32-bit float: a hair of tolerance)
            if math.hypot(a["x"] - b["x"], a["y"] - b["y"]) < rad.get(a["name"], 1.0) + rad.get(b["name"], 1.0) - 1e-3:
                return False
    return True


def run(conn):
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    # ===== O1: THE TABLE ====================================================
    biomes_gen = set(pg.BIOME_LOCATIONS)
    kinds_gen = {k for lst in pg.BIOME_LOCATIONS.values() for k, _w in lst}
    forged = {"Iron Bog", "Vineyard"}  # forged sites (site_rarity.FORGED_KINDS): in the table, never in BIOME_LOCATIONS
    by_mode = {m: {k for k, v in oc.KINDS.items() if v["mode"] == m} for m in ("scene", "built", "branch")}
    check("O1 BIOMES are exactly the generator's biomes (12: the plan's 13 counted Mountain, a range polygon)",
          set(oc.BIOMES) == biomes_gen and len(oc.BIOMES) == 12, f"{sorted(set(oc.BIOMES) ^ biomes_gen)}")
    check("O1 every biome's floor is one of the six the client maps, and its water is a known kind or None",
          all(v["floor"] in oc.FLOORS and v["water"] in (None, "river", "lake", "sea", "fen") for v in oc.BIOMES.values()))
    check("O1 KINDS are exactly the 32 BIOME_LOCATIONS kinds and the forged Iron Bog",
          set(oc.KINDS) == kinds_gen | forged and len(kinds_gen) == 32 and not (kinds_gen & forged),
          f"{sorted(set(oc.KINDS) ^ (kinds_gen | forged))}")
    check("O1 the kinds are partitioned exactly: each in ONE of scene / built / branch, none left out",
          not (by_mode["scene"] & by_mode["built"]) and not (by_mode["scene"] & by_mode["branch"])
          and not (by_mode["built"] & by_mode["branch"])
          and by_mode["scene"] | by_mode["built"] | by_mode["branch"] == kinds_gen | forged
          and all(v["mode"] in ("scene", "built", "branch") for v in oc.KINDS.values()))
    check("O1 the lists are the design's: 15 outdoor scenes (Watchtower Ruin among them), 14 built "
          "(Bandit Hideout, Hermitage and the forged Iron Bog among them), 4 branches",
          by_mode["scene"] == SCENE_KINDS and by_mode["built"] == BUILT_KINDS and by_mode["branch"] == BRANCH_KINDS,
          str({m: sorted(s ^ w) for (m, s), w in zip(by_mode.items(), (SCENE_KINDS, BUILT_KINDS, BRANCH_KINDS))}))
    check("O1 the unpeopled kinds are exactly the nine the design names",
          {k for k, v in oc.KINDS.items() if v["unpeopled"]} == UNPEOPLED_KINDS)
    check("O1 a scene kind has dressing, and every dressing name is one the client knows",
          all(oc.KINDS[k]["dressing"] for k in SCENE_KINDS)
          and all(d["name"] in oc.DRESSING_RADIUS or d["name"] in oc.NATURE_PROPS
                  for k in SCENE_KINDS for d in oc.KINDS[k]["dressing"]))
    contract_names = {"Broadleaf Tree", "Conifer Tree", "Dead Tree", "Bush", "Berry Bush", "Heather", "Boulder",
                      "Stones", "Stump", "Fallen Log", "Reeds", "Sheepfold", "Burial Mound", "Standing Stone",
                      "Ruined Wall", "Tower Stump", "Wreck Ribs", "Salt Pan", "Peat Stack", "Woodpile", "Sawpit",
                      "Log Stack", "Stone Block", "Quarry Face", "Cave Mouth", "Drying Rack", "Rowing Boat",
                      "Grave Cairn", "Rusted Arms", "Campfire", "Tent", "Log Bench", "Bedroll", "Cart"}
    # (the look spike: the server stands no biome NATURE any more -- the outdoor renderer draws it from
    # db/wild_map's layout -- so the names stood are the dressing's alone)
    used = {d["name"] for k in SCENE_KINDS for d in oc.KINDS[k]["dressing"]}
    check("O1 every asset name stood is one of the contract's", used <= contract_names, str(sorted(used - contract_names)))
    check("O1 the biome table carries no nature to stand (the renderer's now)",
          all("nature" not in v and "count" not in v for v in oc.BIOMES.values()))

    # ===== O2: is_purpose_built =============================================
    pb = oc.is_purpose_built
    check("O2 a scene kind is purpose-built, by its stored kind and by an old world's bare name",
          pb("Dengate Salt Pans", "Salt Pans") is True and pb("Kingsmarket Salt Pans") is True
          and pb("Dengate Watchtower Ruin", "Watchtower Ruin") is True and pb("Quarry") is True)
    check("O2 a branch kind is (Windmill, Watermill, Isolated Monastery, Farmstead)",
          all(pb(f"Ashby {k}", k) is True for k in BRANCH_KINDS))
    check("O2 a 'built' kind is, now its planner has landed (BUILT_READY names all twelve, phase 4)",
          oc.BUILT_READY == frozenset(BUILT_KINDS) and all(pb(f"Ashby {k}", k) is True for k in BUILT_KINDS)
          and pb("Lighthouse") is True)
    check("O2 the old cascade's answers stand: a keep, a market, an inn, a toll house/tollgate; not a skinner or "
          "a county called Kingsmarket's tannery",
          pb("Dorthorpe Keep — Keep") is True and pb("Market [3]") is True and pb("Ashby Inn", "Inn") is True
          and pb("Kingsmarket Bridge Toll House", "Toll House") is True
          and pb("Ashby Mountain Pass Tollgate", "Mountain Pass Tollgate") is True
          and pb("Kingsmarket Tannery", "Tannery") is False and pb("Skinner") is False)
    check("O2 kind_of: the stored kind first, a blob that names something else is no landmark, a name only "
          "when there is no blob",
          oc.kind_of({"kind": "Quarry"}) == "Quarry" and oc.kind_of({"charter_subcategory": "Lighthouse"}) == "Lighthouse"
          and oc.kind_of({"kind": "Keep"}, "Dorthorpe Quarry Keep") is None
          and oc.kind_of({}, "Dengate Watchtower Ruin") == "Watchtower Ruin" and oc.kind_of({}, "Tom's Barn") is None)
    check("O2 is_unpeopled: the stamp, the kind's table row, an old world's name; not a Quarry or a farmstead",
          oc.is_unpeopled({"unpeopled": True}) and oc.is_unpeopled({"kind": "Cave Entrance"})
          and oc.is_unpeopled({}, "Dengate Watchtower Ruin") and oc.is_unpeopled({"kind": "Bandit Hideout"})
          and not oc.is_unpeopled({"kind": "Quarry"}) and not oc.is_unpeopled({}, "Ashby Farmstead"))

    # ===== O3: THE LAYOUT (pure) ===============================================
    # (the look spike, 2026-10-05: a scene stands its landmark's DRESSING only -- the biome's nature is the
    # outdoor renderer's, from db/wild_map's layout -- in the 180 m room, with the water band at the place's own
    # water's edge when wild_map knows it)
    nat = []
    plans = 0
    for biome in sorted(oc.BIOMES):
        for bearing in (None, 0.0, 90.0, 180.0, 270.0, 37.5, 211.0):
            if bearing is not None and oc.BIOMES[biome]["water"] is None:
                continue
            meta = {"water_bearing": bearing, "woods": oc.BIOMES[biome]["woods"], "relief": oc.BIOMES[biome]["relief"]}
            plans += 1
            if oc.plan_scene(f"loc_layout_{biome}", biome, None, meta, 0):
                nat.append(f"{biome}@{bearing}")
    check(f"O3 {plans} plans of a point's scene across every biome and bearing stand NO nature (the renderer's now)",
          not nat, str(nat[:4]))
    bad = []
    for kind in sorted(SCENE_KINDS):
        biome = biome_of_kind(kind)
        for bearing in ([None] if oc.BIOMES[biome]["water"] is None else [None, 0.0, 90.0, 180.0, 270.0, 300.0]):
            for reach in ((None,) if bearing is None else (None, 35.0)):
                meta = {"water_bearing": bearing, "woods": oc.BIOMES[biome]["woods"],
                        "relief": oc.BIOMES[biome]["relief"]}
                props = oc.plan_scene(f"loc_layout_kind_{kind}", biome, kind, meta, 3, reach)
                ok, why = obeys(props, bearing, kind, reach)
                if not ok or not spaced(props) or (bearing in (0.0, 90.0, 180.0, 270.0)
                                                   and not cardinal_ok(props, bearing, reach)):
                    bad.append(why or f"{kind} spacing/cardinal at {bearing} reach {reach}")
    check("O3 every outdoor kind's dressing obeys the room at every bearing of its biome, with and without a "
          "known water's edge (polygon, clearing, water band, spacing)", not bad, "; ".join(bad[:3]))
    check("O3 the shoreline: the place's own water's edge when it is known, else the 180 m square's reach less "
          "9 m (81 m along a side)",
          all(abs(oc.water_shore(b) - room_shore(b)) < 1e-9 for b in (0.0, 45.0, 90.0, 135.0, 180.0, 225.0,
                                                                       270.0, 315.0, 37.5, 211.0))
          and abs(oc.water_shore(0.0) - 81.0) < 1e-9 and oc.water_shore(45.0, 33.0) == 33.0
          and oc.water_shore(None) is None and oc.water_shore(None, 33.0) is None,
          str((oc.water_shore(0.0), oc.water_shore(45.0), oc.water_shore(45.0, 33.0))))
    s45, c45 = math.sin(math.radians(45.0)), math.cos(math.radians(45.0))
    check("O3 at 45 degrees with the water 33 m out: a point 30 m out along the bearing is dry land, one 36 m "
          "out is water",
          not oc.in_water_band(50.0 + 30.0 * s45, 50.0 - 30.0 * c45, 45.0, reach=33.0)
          and oc.in_water_band(50.0 + 36.0 * s45, 50.0 - 36.0 * c45, 45.0, reach=33.0))

    def proj45(p):
        return (p["x"] - 50.0) * s45 - (p["y"] - 50.0) * c45

    wet = {}
    for kind, biome, what in (("Pearl Diver's Camp", "Coastline", "Rowing Boat"), ("Shipwreck", "Beach", "Wreck Ribs")):
        got = []
        for i in range(6):
            props = oc.plan_scene(f"loc_diag_kind_{kind}_{i}", biome, kind,
                                  {"water_bearing": 45.0, "woods": 0.1, "relief": 0.3}, 3, 40.0)
            got += [round(proj45(p), 1) for p in props if p["name"] == what]
        wet[what] = got
    check("O3 at 45 degrees the boat and the wreck stand toward the water, inside its edge (40 m out) and within "
          "8.5 m of it", all(wet[n] and all(40.0 - 8.5 <= v <= 40.0 for v in wet[n]) for n in wet), str(wet))
    a = oc.plan_scene("loc_same_key", "Forest", "Logging Camp", {"water_bearing": None, "woods": 0.85, "relief": 0.3}, 2)
    b = oc.plan_scene("loc_same_key", "Forest", "Logging Camp", {"water_bearing": None, "woods": 0.85, "relief": 0.3}, 2)
    c = oc.plan_scene("loc_other_key", "Forest", "Logging Camp", {"water_bearing": None, "woods": 0.85, "relief": 0.3}, 2)
    check("O3 the same key gives the same layout, a different key a different one",
          a == b and a != c and len(a) > 5, f"{len(a)} props")
    cave = oc.plan_scene("loc_cave", "Hills", "Cave Entrance", {"water_bearing": None, "woods": 0.2, "relief": 0.5}, 0)
    rocks = [p for p in cave if p["name"] in ("Boulder", "Stones")]
    check("O3 a nature piece stood as DRESSING (a boulder at a cave mouth) still carries a scale and a tint in the "
          "contract's ranges", rocks and all(0.6 <= p["scale"] <= 1.6 and -1.0 <= p["tint"] <= 1.0 for p in rocks),
          str(rocks[:2]))

    # ===== the fixtures: synthetic points under a real county ===================
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior, backfill_structure_occupants

    county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1")[0][0]

    def mk_node(nid, name, ntype, blob=None, x=300.0, y=300.0):
        return {"id": nid, "name": name, "type": ntype, "x": x, "y": y, "elevation": 1.0,
                "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0, "blob": blob}

    def count_nodes():
        return rows("MATCH (n:LocationNode) RETURN count(n)")[0][0]

    def setting(coast_bearing=None, river_bearing=None, woods=None, relief8=None, lake=False):
        st = {"v": 1, "map_radius": 0.5, "coast": None, "river": None, "woods": None, "relief": None}
        if coast_bearing is not None:
            st["coast"] = {"dist": 3.0, "bearing_deg": coast_bearing, "kind": "beach", "lake": lake}
        if river_bearing is not None:
            st["river"] = {"dist": 1.5, "through": False, "crossings": [], "flow_bearing_deg": 10.0,
                           "width": 1.0, "bearing_deg": river_bearing}
        if woods is not None:
            st["woods"] = {"density": woods, "by_octant": [woods] * 8}
        if relief8 is not None:
            st["relief"] = {"elevation": 2.0, "relief8": relief8, "slope": 0.1, "aspect_deg": None, "hilltop": False}
        return st

    # old-world style (no blob) for the odd biomes, a new world's setting for the even
    settings = {
        "Riverbank": None,
        "Wetlands": {"setting": setting(river_bearing=250.0, woods=0.3, relief8=0.5)},
        "Coastline": {"setting": setting(coast_bearing=90.0, woods=0.1, relief8=3.0)},
        "Beach": {"setting": setting(coast_bearing=135.0, lake=True)},
        "Cliffs": None,
        "Forest": {"setting": setting(woods=0.9, relief8=2.0)},
    }
    pts = {}
    nodes, edges = [], []
    for i, biome in enumerate(sorted(oc.BIOMES)):
        pid = f"loc_ocprobe_pt_{i:02d}"
        pts[biome] = pid
        nodes.append(mk_node(pid, f"Probe {biome}", biome, settings.get(biome), x=300.0 + 10 * i))
        edges.append({"type": "CONTAINS", "from": county, "to": pid})
    _insert_nodes_edges(conn, nodes, edges)

    # ===== O4: EVERY BIOME MINTS A POINT SCENE ==================================
    def scene_state(sid):
        room = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                    "RETURN r.id, r.blob, r.polygon, r.local_x, r.local_y ORDER BY r.id", {"s": sid})
        assets = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                      "WHERE r.type = 'Room' AND a.type = 'AssetPoint' RETURN a.name, a.local_x, a.local_y, a.blob "
                      "ORDER BY a.id", {"s": sid})
        props = [{"name": a[0], "x": a[1], "y": a[2], "blob": json.loads(a[3] or "{}")} for a in assets]
        return room, props

    minted_all = True
    style_ok = True
    shape_ok = True
    rule_bad = []
    sids = {}
    for biome in sorted(oc.BIOMES):
        pid = pts[biome]
        before = count_nodes()
        sid = oc.ensure_point_scene(conn, pid)
        sids[biome] = sid
        after1 = count_nodes()
        again = oc.ensure_point_scene(conn, pid)
        after2 = count_nodes()
        room, props = scene_state(sid)
        minted_all &= (sid == f"{pid}_scene" and again == sid and after1 > before and after2 == after1)
        blob_s = json.loads(rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sid})[0][0])
        parent_rows = rows("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN p.id", {"s": sid})
        shape_ok &= (len(room) == 1 and props == [] and [r[0] for r in parent_rows] == [pid]
                     and blob_s.get("wild_scene") is True and blob_s.get("biome") == biome
                     and blob_s.get("kind") == biome and blob_s.get("unpeopled") is True)
        if room:
            rb = json.loads(room[0][1])
            st = rb.get("style") or {}
            style_ok &= (st.get("kind") == "courtyard" and st.get("floor") == oc.BIOMES[biome]["floor"]
                         and st.get("wall") == "stone" and st.get("wild") is True and st.get("biome") == biome
                         and st.get("night") is True and rb.get("room_role") == "wild"
                         and room[0][3] == 50.0 and room[0][4] == 50.0)
            ring = json.loads(room[0][2])[0]
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            style_ok &= (min(xs) == -40.0 and max(xs) == 140.0 and min(ys) == -40.0 and max(ys) == 140.0)
        meta = blob_s.get("scene") or {}
        ok, why = obeys(props, meta.get("water_bearing"), biome)
        if not ok or not spaced(props):
            rule_bad.append(why or f"{biome} spacing")
        # the same layout as a pure plan of the same key
        plan = oc.plan_scene(sid, biome, None, meta, 0)
        got = [(p["name"], round(p["x"], 2), round(p["y"], 2)) for p in props]
        want = [(p["name"], p["x"], p["y"]) for p in plan]
        if got != want:
            first = next((i for i, (g, w) in enumerate(zip(got, want)) if g != w), min(len(got), len(want)))
            rule_bad.append(f"{biome}: the stored scene is not the keyed plan ({len(got)} vs {len(want)} props, "
                            f"first difference at {first}: {got[first:first + 1]} vs {want[first:first + 1]})")
    check("O4 every one of the 12 biomes mints a point scene under its point, and a second call creates nothing",
          minted_all)
    check("O4 each has ONE structure-held Room: courtyard, the biome's floor, wild, 180 x 180 on 50,50 (the look "
          "spike: the walkable heart of its map), blob {wild_scene, biome, kind, unpeopled}, and NO props (a point's "
          "scene has no landmark to dress; its nature is the renderer's)", shape_ok and style_ok)
    check("O4 every stored scene obeys the room's rules (polygon, clearing, water band, spacing) and is the keyed plan",
          not rule_bad, "; ".join(rule_bad[:3]))
    metas = {b: json.loads(rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": sids[b]})[0][0])["scene"]
             for b in oc.BIOMES}
    check("O4 an old world's point (no blob) still mints: a water biome has a crc32 bearing of the point id, "
          "a dry biome none",
          metas["Riverbank"]["water_bearing"] == oc.water_unit_bearing(pts["Riverbank"])
          and metas["Cliffs"]["water_bearing"] == oc.water_unit_bearing(pts["Cliffs"])
          and metas["Riverbank"]["water"] == "river" and metas["Cliffs"]["water"] == "sea"
          and metas["Plains"]["water_bearing"] is None and metas["Plains"]["water"] is None
          and metas["Hills"]["water_bearing"] is None, str({b: metas[b]["water_bearing"] for b in metas}))
    check("O4 a point WITH a setting reads it: the river bearing, the coast bearing, a lake coast is a lake, "
          "the woods blend with the biome's",
          metas["Wetlands"]["water_bearing"] == 250.0 and metas["Wetlands"]["water"] == "fen"
          and metas["Coastline"]["water_bearing"] == 90.0 and metas["Coastline"]["water"] == "sea"
          and metas["Beach"]["water_bearing"] == 135.0 and metas["Beach"]["water"] == "lake"
          and abs(metas["Forest"]["woods"] - 0.875) < 0.011, str(metas["Forest"]))
    inland_riv = oc.scene_meta("Plains", "loc_ocprobe_inland_riv",
                               {"setting": {"river": {"dist": 0.05, "through": True, "bearing_deg": 180.0,
                                                      "flow_bearing_deg": 90.0, "width": 1.5}}})
    inland_lake = oc.scene_meta("Hills", "loc_ocprobe_inland_lake",
                                {"setting": {"coast": {"dist": 0.3, "bearing_deg": 90.0, "kind": "shore", "lake": True}}})
    inland_far = oc.scene_meta("Plains", "loc_ocprobe_inland_far",
                               {"setting": {"river": {"dist": 0.6, "through": True, "bearing_deg": 180.0,
                                                      "flow_bearing_deg": 90.0, "width": 1.5}}})
    check("O4 water_facts is shared by scene_meta and wild_map: an inland point with a river through it gets "
          "water=='river', a lake coast gets 'lake', and a river past 200 m stays dry",
          inland_riv["water"] == "river" and inland_riv["water_bearing"] == 180.0
          and inland_lake["water"] == "lake" and inland_lake["water_bearing"] == 90.0
          and inland_far["water"] is None and inland_far["water_bearing"] is None,
          str((inland_riv, inland_lake, inland_far)))
    try:
        oc.ensure_point_scene(conn, county)
        refused = False
    except LookupError:
        refused = True
    check("O4 a node that is not a wilderness point is refused", refused)

    # THE MINT IS ONE TRANSACTION UNDER ONE LOCK: a room that fails halfway leaves NO room (the next call mints
    # it whole), and four threads minting one fresh point at once make ONE room with every prop once
    import threading
    import db.generate_on_demand as _god
    tx_pid, race_pid = "loc_ocprobe_pt_txn", "loc_ocprobe_pt_race"
    _insert_nodes_edges(conn, [mk_node(tx_pid, "Probe Txn Forest", "Forest", None, x=420.0),
                               mk_node(race_pid, "Probe Race Forest", "Forest", None, x=430.0)],
                        [{"type": "CONTAINS", "from": county, "to": tx_pid},
                         {"type": "CONTAINS", "from": county, "to": race_pid}])
    real_insert = _god._insert_nodes_edges

    def _half_then_boom(c, ns, es):
        keep = {n["id"] for n in ns[:6]}
        real_insert(c, ns[:6], [e for e in es if e["to"] in keep])
        raise RuntimeError("probe: the write failed halfway")

    _god._insert_nodes_edges = _half_then_boom
    try:
        try:
            oc.ensure_point_scene(conn, tx_pid)
            boomed = False
        except RuntimeError:
            boomed = True
    finally:
        _god._insert_nodes_edges = real_insert
    tx_sid = oc.point_scene_id(tx_pid)
    stray = rows("MATCH (n:LocationNode) WHERE n.id STARTS WITH $p RETURN count(n)", {"p": oc.scene_room_id(tx_sid)})[0][0]
    check("O4 a mint that fails halfway leaves NO room and no stray prop (one transaction, rolled back); the "
          "Structure stands", boomed and stray == 0 and not oc._has_room(conn, tx_sid)
          and rows("MATCH (s:LocationNode {id: $s}) RETURN count(s)", {"s": tx_sid})[0][0] == 1,
          str((boomed, stray)))
    got_sid = oc.ensure_point_scene(conn, tx_pid)
    _room, tx_props = scene_state(got_sid)
    want_n = len(oc.plan_scene(got_sid, "Forest", None, json.loads(rows(
        "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": got_sid})[0][0])["scene"], 0))
    check("O4 the next call mints the room whole: ONE room, every prop of the keyed plan (none, for a point)",
          len(_room) == 1 and len(tx_props) == want_n == 0, str((len(_room), len(tx_props), want_n)))
    errs = []

    def _mint_race():
        try:
            oc.ensure_point_scene(conn, race_pid)
        except Exception as exc:
            errs.append(repr(exc))

    ts = [threading.Thread(target=_mint_race) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    race_sid = oc.point_scene_id(race_pid)
    race_room, race_props = scene_state(race_sid)
    race_want = len(oc.plan_scene(race_sid, "Forest", None, json.loads(rows(
        "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": race_sid})[0][0])["scene"], 0))
    check("O4 four threads minting one fresh point at once make ONE room with every prop once, no error; the "
          "lock is the module's one re-entrant lock", not errs and len(race_room) == 1 and len(race_props) == race_want
          and type(oc._MINT_LOCK) is type(threading.RLock()), str((errs[:2], len(race_room), len(race_props), race_want)))
    gen_src = open(os.path.join(_HERE, "generate_on_demand.py"), encoding="utf-8").read()
    check("O4 R2.7: ensure_structure_interior's parent lookup is ordered (Kuzu law: no LIMIT 1 without ORDER BY)",
          "RETURN p.id, p.type ORDER BY p.id LIMIT 1" in gen_src and "RETURN p.id LIMIT 1" not in gen_src)

    # ===== O5: EVERY "scene" KIND MINTS ==========================================
    lm = {}
    nodes, edges = [], []
    for kind in sorted(oc.KINDS):
        biome = biome_of_kind(kind)
        lid = f"loc_ocprobe_lm_{kind.replace(' ', '_').replace(chr(39), '')}"
        lm[kind] = lid
        nodes.append({"id": lid, "name": f"Probe {kind}", "type": "Structure", "x": 301.0, "y": 301.0,
                      "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                      "z_level": 0, "blob": {"kind": kind, "charter_subcategory": kind}})
        edges.append({"type": "CONTAINS", "from": pts[biome], "to": lid})
    # an old world's landmark: no blob, named "<County> <Kind>"
    old_lid = "loc_ocprobe_lm_old_quarry"
    nodes.append({"id": old_lid, "name": "Kingsmarket Quarry", "type": "Structure", "x": 301.0, "y": 301.0,
                  "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 10.0, "height": 10.0, "z_level": 0,
                  "blob": None})
    edges.append({"type": "CONTAINS", "from": pts["Hills"], "to": old_lid})
    _insert_nodes_edges(conn, nodes, edges)

    minted_kinds = []
    kind_bad = []
    for kind in sorted(SCENE_KINDS):
        lid = lm[kind]
        biome = biome_of_kind(kind)
        before = count_nodes()
        made = ensure_structure_interior(conn, lid)
        after1 = count_nodes()
        again = ensure_structure_interior(conn, lid)
        after2 = count_nodes()
        room, props = scene_state(lid)
        blob = json.loads(rows("MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": lid})[0][0])
        names = [p["name"] for p in props]
        dressing = {d["name"] for d in oc.KINDS[kind]["dressing"]
                    if not (isinstance(d["n"], tuple) and d["n"][0] == 0)}
        if not (made is True and again is False and after2 == after1 and after1 > before and len(room) == 1):
            kind_bad.append(f"{kind}: mint {made}/{again}, rooms {len(room)}")
            continue
        rb = json.loads(room[0][1])
        st = rb.get("style") or {}
        if not (rb.get("room_role") == "wild" and st.get("kind") == "courtyard" and st.get("wild") is True
                and st.get("floor") == oc.BIOMES[biome]["floor"]):
            kind_bad.append(f"{kind}: style {st}")
        if not (blob.get("wild_scene") is True and blob.get("kind") == kind and blob.get("biome") == biome
                and bool(blob.get("unpeopled")) == (kind in UNPEOPLED_KINDS)
                and blob.get("charter_subcategory") == kind):
            kind_bad.append(f"{kind}: blob {blob}")
        missing = sorted(d for d in dressing if d not in names)
        if missing:
            kind_bad.append(f"{kind}: no {missing}")
        ok, why = obeys(props, (blob.get("scene") or {}).get("water_bearing"), kind)
        if not ok or not spaced(props):
            kind_bad.append(why or f"{kind} spacing")
        minted_kinds.append(kind)
    check("O5 each of the 15 outdoor kinds mints ONE wild Room through ensure_structure_interior (a second "
          "entry changes nothing), stamps its Structure, stands its dressing, and obeys the room's rules",
          len(minted_kinds) == 15 and not kind_bad, "; ".join(kind_bad[:4]))
    made_old = ensure_structure_interior(conn, old_lid)
    room_o, props_o = scene_state(old_lid)
    check("O5 an old world's landmark (no blob, named '<County> Quarry') is told by its name and mints too",
          made_old is True and len(room_o) == 1 and any(p["name"] == "Quarry Face" for p in props_o))
    # a built / branch kind still goes down the cascade: rooms, not a wild scene
    fell = []
    for kind in ("Lighthouse", "Windmill", "Hunter's Cabin", "Farmstead"):
        made = ensure_structure_interior(conn, lm[kind])
        room, props = scene_state(lm[kind])
        rb = json.loads(room[0][1]) if room else {}
        if not (made is True and room and (rb.get("style") or {}).get("wild") is not True
                and rb.get("room_role") != "wild"):
            fell.append(kind)
    check("O5 a 'built' or 'branch' kind still falls through to the old cascade (no wild style)", not fell, str(fell))
    # a VILLAGE building whose subcategory is also 'Quarry' is NOT turned into a scene
    village = rows("MATCH (v:LocationNode) WHERE v.type IN ['Village', 'Settlement'] RETURN v.id ORDER BY v.id LIMIT 1")
    if village:
        vlot = "loc_ocprobe_village_quarry"
        _insert_nodes_edges(conn, [{"id": vlot, "name": "Quarry [9]", "type": "Structure", "x": 1.0, "y": 1.0,
                                    "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 8.0,
                                    "height": 9.0, "z_level": 0,
                                    "blob": {"charter_category": "Function", "charter_subcategory": "Quarry",
                                             "parent_settlement_id": village[0][0]}}],
                            [{"type": "CONTAINS", "from": village[0][0], "to": vlot}])
        ensure_structure_interior(conn, vlot)
        room, _p = scene_state(vlot)
        rb = json.loads(room[0][1]) if room else {}
        check("O5 a town lot whose subcategory is 'Quarry' stays a building (the parent must be a wilderness point)",
              room and rb.get("room_role") != "wild" and (rb.get("style") or {}).get("wild") is not True)

    # ===== O6: BEDS AND EMPTINESS ===================================================
    from db.placeholder_generator import OCCUPATIONS
    bed_bad = []
    for kind in sorted(SCENE_KINDS):
        room, props = scene_state(lm[kind])
        beds = sum(1 for p in props if p["name"] == "Bedroll")
        want = 0 if kind in UNPEOPLED_KINDS else oc.headcount_for(kind)
        if kind not in UNPEOPLED_KINDS:
            # a kind that sleeps its people lays a bed for each soul of its trade, the headcount
            # placeholder_generator.OCCUPATIONS gives it (1-4)
            want = max(1, min(4, OCCUPATIONS.get(kind, ("Keeper", 2))[1]))
        if beds != want:
            bed_bad.append(f"{kind}: {beds} bedrolls, want {want}")
    check("O6 a peopled scene kind lays a Bedroll per soul of its trade, an unpeopled one none", not bed_bad,
          "; ".join(bed_bad[:3]))
    ghost = {}
    for sid in list(sids.values()) + [lm[k] for k in UNPEOPLED_KINDS if k in lm]:
        ghost[sid] = backfill_structure_occupants(conn, sid)
    n_chars = rows("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) WHERE s.id IN $ids RETURN count(c)",
                   {"ids": list(ghost)})[0][0]
    check("O6 backfill_structure_occupants refuses every point's scene and every unpeopled kind, "
          "and mints nobody", not any(ghost.values()) and n_chars == 0, f"{sum(1 for v in ghost.values() if v)} / {n_chars}")

    # ===== O7: move_engine ==========================================================
    import move_engine as me
    locs = {}
    me.configure(conn, lambda: locs)
    try:
        pt = pts["Forest"]
        node, ntype, frm = me.resolve_target(pt)
        sid = sids["Forest"]
        room_id = f"{sid}_ground"
        check("O7 a biome node resolves to the Room of its scene (resolved from the point)",
              (node, ntype, frm) == (room_id, "Room", pt), str((node, ntype, frm)))
        # a point that has no scene yet gets one on the way
        fresh = "loc_ocprobe_pt_fresh"
        _insert_nodes_edges(conn, [mk_node(fresh, "Probe Fresh Plains", "Plains")],
                            [{"type": "CONTAINS", "from": county, "to": fresh}])
        node2, nt2, _f = me.resolve_target(fresh)
        check("O7 ...minting the scene on first need", node2 == f"{fresh}_scene_ground" and nt2 == "Room",
              str((node2, nt2)))
        pid = me.player_id()
        final = me.place_player(pt, reason="open_country_probe")
        edge = rows("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"id": pid})
        check("O7 place_player stands the player in that Room, the dict and the edge agreeing",
              final == room_id and locs.get(pid) == room_id and [r[0] for r in edge] == [room_id],
              str((final, locs.get(pid), edge)))
        check("O7 resolving a Structure and a county is unchanged",
              me.resolve_target(lm["Quarry"])[1] == "Room" and me.resolve_target(county) == (county, "County", None))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O7 move_engine resolves a biome node", False, str(exc))

    # ===== O8: world_building ===========================================================
    import world_api
    world_api.configure(conn)
    try:
        pb_ = world_api.world_building(pts["Wetlands"])
        sc = pb_["scene"]
        check("O8 world_building on a POINT id serves its scene Structure's payload (building.id is the "
              "scene's), one Room, no props (its nature is the renderer's), no occupants, scene filled",
              pb_["building"]["id"] == sids["Wetlands"] and len(pb_["rooms"]) == 1
              and pb_["asset_points"] == [] and pb_["occupants"] == []
              and sc is not None and sc["biome"] == "Wetlands" and sc["kind"] == "Wetlands"
              and sc["water"] == "fen" and sc["water_bearing"] == 250.0
              and 0.0 <= sc["woods"] <= 1.0 and 0.0 <= sc["relief"] <= 1.0
              and sc["snow"] is oc.snow_now(conn, "Wetlands", pts["Wetlands"]),
              str(sc))
        check("O8 the payload's room says it is a wild open-air room",
              pb_["rooms"][0]["blob"]["room_role"] == "wild" and pb_["rooms"][0]["blob"]["style"]["wild"] is True)
        check("O8 ...and the land it stands on: `terrain` (the wild heightmap's address) and `wild_layout`",
              (pb_.get("terrain") or {}).get("url") == f"/api/world/terrain/wild/{sids['Wetlands']}/heightmap"
              and (pb_.get("wild_layout") or {}).get("biome") == "Wetlands")
        cave_p = world_api.world_building(lm["Cave Entrance"])
        trees = [a for a in cave_p["asset_points"] if "scale" in a]
        check("O8 asset points carry `scale` and `tint` (and only where the prop has them: a cave mouth's boulders)",
              len(trees) >= 3 and all("tint" in a for a in trees)
              and all(0.6 <= a["scale"] <= 1.6 for a in trees)
              and all("scale" not in a for a in cave_p["asset_points"] if a["name"] == "Cave Mouth"))
        # the high biomes' winter snow follows the world clock -- only while the world has no weather; once
        # db/weather is seeded the lying snow is the county's (one lying-snow rule, the weather epic 10-17)
        from db import weather as _weather
        if _weather.has_state(conn):
            hi = world_api.world_building(pts["Mountainside"])["scene"]["snow"]
            check("O8 snow: a seeded world's scene snow is its county's lying snow (db/weather)",
                  hi is oc.snow_now(conn, "Mountainside", pts["Mountainside"]), str(hi))
        today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
        conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-01-10')")
        snow_hi = world_api.world_building(pts["Mountainside"])["scene"]["snow"]
        snow_lo = world_api.world_building(pts["Forest"])["scene"]["snow"]
        conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-07-10')")
        summer_hi = world_api.world_building(pts["Mountainside"])["scene"]["snow"]
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": today})
        check("O8 snow: the high biomes in winter only (no weather state)", _weather.has_state(conn) or snow_hi is True and snow_lo is False and summer_hi is False,
              str((snow_hi, snow_lo, summer_hi)))
        # a landmark: the scene of an outdoor kind, an unpeopled one left EMPTY, a peopled one staffed and bedded
        for kind in ("Burial Mound", "Cave Entrance", "Watchtower Ruin"):
            payload = world_api.world_building(lm[kind])
            check(f"O8 {kind} entered through world_building: scene filled, its own kind, NO occupants "
                  "(not a Keeper, not the Watchmen OCCUPATIONS give a Watchtower Ruin)",
                  payload["scene"] is not None and payload["scene"]["kind"] == kind
                  and payload["occupants"] == []
                  # phase 1 (R1.5): a landmark's parent is its wilderness POINT, with its County
                  and (payload["parent"] or {}).get("id") == pts[biome_of_kind(kind)]
                  and payload["parent"]["type"] == biome_of_kind(kind)
                  and (payload["parent"]["county"] or {}).get("id") == county, str(payload["parent"]))
        q = world_api.world_building(lm["Quarry"])
        sleepers = q["sleepers"] or {}
        room_q = q["rooms"][0]["id"]
        check("O8 a peopled outdoor kind (Quarry) is still staffed on entry and every soul has a bed in its room",
              len(q["occupants"]) == oc.headcount_for("Quarry") and q["scene"]["kind"] == "Quarry"
              and q["scene"]["biome"] == "Hills" and len(sleepers.get(room_q, [])) == len(q["occupants"]),
              str((len(q["occupants"]), {k: len(v) for k, v in sleepers.items()})))
        # a built / branch landmark carries `scene` too (the grounds around it are wild)
        built = world_api.world_building(lm["Hunter's Cabin"])
        check("O8 a 'built' landmark carries `scene` (its biome and kind): the grounds around it are wild",
              built["scene"] is not None and built["scene"]["kind"] == "Hunter's Cabin"
              and built["scene"]["biome"] == "Forest" and built["scene"]["water"] is None)
        # the county listing
        cp = world_api.world_county(county)
        listed = {s["id"]: s for m in cp["members"] for s in m["structures"]}
        check("O8 the county listing never lists a point's own scene as a landmark",
              not any(i.endswith("_scene") for i in listed) and lm["Quarry"] in listed)
        check("O8 ...and says 'built' for a scene kind, a branch kind and a planned built kind",
              listed[lm["Quarry"]]["interior"] == "built" and listed[lm["Watchtower Ruin"]]["interior"] == "built"
              and listed[lm["Windmill"]]["interior"] == "built" and listed[lm["Lighthouse"]]["interior"] == "built"
              and listed[lm["Hunter's Cabin"]]["interior"] == "built")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O8 world_building serves a point and a landmark", False, str(exc))

    # ===== O11: THE SET-PIECE IS THE POINT'S PLACE (bug inbox 10-30) ==========================
    # a fresh scrubland point with a Nomad Camp beside it (a new world's 0.8-2 units off), and
    # an old save's bare `{point}_scene` already minted at a second one: both enter the camp
    try:
        camp_pt, camp_lm = "loc_ocprobe_pt_camp", "loc_ocprobe_lm_camp"
        old_pt, old_lm = "loc_ocprobe_pt_camp_old", "loc_ocprobe_lm_camp_old"
        far_pt, far_lm = "loc_ocprobe_pt_camp_far", "loc_ocprobe_lm_camp_far"
        nb = {"kind": "Nomad Camp", "charter_subcategory": "Nomad Camp"}
        _insert_nodes_edges(conn, [
            mk_node(camp_pt, "Probe Camp Scrubland", "Scrubland", x=700.0, y=300.0),
            mk_node(camp_lm, "Probe Camp Nomad Camp", "Structure", dict(nb), x=701.2, y=300.9),
            mk_node(old_pt, "Probe Old Scrubland", "Scrubland", x=720.0, y=300.0),
            mk_node(old_lm, "Probe Old Nomad Camp", "Structure", dict(nb), x=721.0, y=301.0),
            mk_node(far_pt, "Probe Far Scrubland", "Scrubland", x=740.0, y=300.0),
            mk_node(far_lm, "Probe Far Nomad Camp", "Structure", dict(nb), x=740.0, y=310.0),
        ], [{"type": "CONTAINS", "from": county, "to": camp_pt}, {"type": "CONTAINS", "from": camp_pt, "to": camp_lm},
            {"type": "CONTAINS", "from": county, "to": old_pt}, {"type": "CONTAINS", "from": old_pt, "to": old_lm},
            {"type": "CONTAINS", "from": county, "to": far_pt}, {"type": "CONTAINS", "from": far_pt, "to": far_lm}])
        old_scene = oc.ensure_point_scene(conn, old_pt)          # the save that entered the point before 10-30
        got = oc.place_of_point(conn, camp_pt)
        cb = world_api.world_building(camp_pt)
        cnames = [a["name"] for a in cb["asset_points"]]
        check("O11 a point holding an outdoor set-piece within HOST_NEAR is entered AS it (place_of_point, "
              "world_building): its own wild room, its dressing (tents, fire, cart), its folk, `scene` of its kind; "
              "no bare `{point}_scene` is minted",
              got == camp_lm and cb["building"]["id"] == camp_lm and oc.scene_landmark_of_point(conn, camp_pt) == camp_lm
              and oc.landmark_host_of_point(conn, camp_pt) is None
              and {"Tent", "Campfire", "Cart"} <= set(cnames) and cb["scene"]["kind"] == "Nomad Camp"
              and len(cb["occupants"]) == oc.headcount_for("Nomad Camp")
              and not rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": oc.point_scene_id(camp_pt)}),
              str((got, cb["building"]["id"], cnames, len(cb["occupants"]))))
        node, ntype, frm = me.resolve_target(camp_pt)
        check("O11 ...and the walk in (move_engine) stands the lord in the camp's own room",
              (node, ntype, frm) == (oc.scene_room_id(camp_lm), "Room", camp_pt), str((node, ntype, frm)))
        check("O11 an old save's bare point scene is left standing, and the point now enters its set-piece",
              old_scene == oc.point_scene_id(old_pt) and oc.place_of_point(conn, old_pt) == old_lm
              and rows("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": old_scene}) != [],
              str((old_scene, oc.place_of_point(conn, old_pt))))
        check("O11 a set-piece farther than HOST_NEAR (an old world's) is its own place: the point keeps its scene",
              oc.place_of_point(conn, far_pt) == oc.point_scene_id(far_pt), oc.place_of_point(conn, far_pt))
        cp2 = world_api.world_county(county)
        held = {m["id"]: m.get("holds") for m in cp2["members"]}.get(camp_pt) or []
        check("O11 the county card does not call the set-piece a host ('Go straight into' is for a real inside)",
              any(h["id"] == camp_lm and h["hosts"] is False for h in held), str(held))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O11 a point's set-piece is its place", False, str(exc))

    # ===== O9: UNCHANGED =======================================================================
    try:
        import travel_api as ta
        ta.ensure_camp(conn)
        camp = world_api.world_building(ta.CAMP_STRUCT_ID)
        cstyle = camp["rooms"][0]["blob"]["style"]
        check("O9 the roadside camp: no `scene`, no wild style, still its own (camp, dirt courtyard, unpeopled)",
              camp["scene"] is None and "wild" not in cstyle and cstyle.get("camp") is True
              and cstyle.get("floor") == "dirt" and camp["rooms"][0]["blob"]["room_role"] == "camp"
              and camp["occupants"] == [])
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O9 the camp is unchanged", False, str(exc))
    try:
        from db import war_field
        war = {"id": "ocprobe_war", "detail": json.dumps({"goal_name": "the Probe Walls"}), "goal_title": None}
        fsid = war_field.ensure_field(conn, war)
        field = world_api.world_building(fsid)
        fstyle = field["rooms"][0]["blob"]["style"]
        check("O9 the war field: no `scene`, no wild style, still a war-field courtyard",
              field["scene"] is None and "wild" not in fstyle and fstyle.get("war_field") is True
              and field["rooms"][0]["blob"]["room_role"] == "war_field")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O9 the war field is unchanged", False, str(exc))
    try:
        from db.generate_on_demand import ensure_poi_structures
        inn = rows("MATCH (i:LocationNode) WHERE i.type = \"Traveler's Inn\" RETURN i.id ORDER BY i.id LIMIT 1")
        if inn:
            structs = ensure_poi_structures(conn, inn[0][0])
            ip = world_api.world_building(structs[0]["id"])
            wild_rooms = [r for r in ip["rooms"] if (r["blob"] or {}).get("room_role") == "wild"
                          or ((r["blob"] or {}).get("style") or {}).get("wild")]
            check("O9 a county inn: no `scene`, no wild room, its taproom and chambers as ever",
                  ip["scene"] is None and not wild_rooms and len(ip["rooms"]) >= 4, str(ip["scene"]))
        else:
            check("O9 a county inn: none in this world to test (the camp and the field above stand)", True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O9 a county inn is unchanged", False, str(exc))

    # ===== O10: THE FORGE ===============================================================
    try:
        import numpy as np
        from db import settlement_setting as ss
        h = np.full((200, 200), 5.0, dtype=np.float32)
        h[:, 85:] = 0.0                       # the sea lies east of x = 85 (15 units from the point)
        terrain = ss.Terrain(h)
        river = ss.Rivers([{"from": "a", "to": "b", "path": [[60.0, 0.0], [60.0, 199.0]]}])   # a river due north-south at x = 60
        woods = ss.Woods([(70.0, 100.0, "Forest")])
        st = oc.forge_setting(70.0, 100.0, terrain, terrain, river, woods, None, [], [])
        coast_b = (st.get("coast") or {}).get("bearing_deg")
        river_b = (st.get("river") or {}).get("bearing_deg")
        check("O10 forge_setting: a scene-sized setting (map_radius 0.5) with the coast due east and the river due west",
              st["map_radius"] == oc.SCENE_RADIUS and coast_b is not None and abs(coast_b - 90.0) < 5.0
              and river_b is not None and abs(river_b - 270.0) < 5.0 and st["woods"]["density"] > 0.2,
              str((st["map_radius"], coast_b, river_b, st["woods"])))
        m_coast = oc.scene_meta("Coastline", "p", {"setting": st})
        m_river = oc.scene_meta("Riverbank", "p", {"setting": st})
        check("O10 and a scene's water follows them (sea east, river west)",
              abs(m_coast["water_bearing"] - coast_b) < 0.11 and m_coast["water"] == "sea"
              and abs(m_river["water_bearing"] - river_b) < 0.11 and m_river["water"] == "river")
        none = oc.forge_setting(70.0, 100.0, terrain, terrain, ss.Rivers([]), woods, None, [], [])
        check("O10 no river in the world: the setting has none and a Riverbank falls back on its crc32 bearing",
              none["river"] is None
              and oc.scene_meta("Riverbank", "pt_x", {"setting": none})["water_bearing"] == oc.water_unit_bearing("pt_x"))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("O10 forge_setting runs", False, str(exc))
    poi_src = open(os.path.join(_HERE, "poi_generator.py"), encoding="utf-8").read()
    check("O10 the forge hands every wilderness point its setting (poi_generator calls open_country.forge_setting)",
          "open_country.forge_setting(" in poi_src and "open_country.BIOMES" in poi_src)


def main():
    work = tempfile.mkdtemp(prefix="open_country_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "open_country_probe"))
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
