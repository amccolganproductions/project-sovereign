"""OPEN COUNTRY (Living Places, epic 2, phase 2, 2026-10-05): the WILD PLACE table.

A county's wilderness points (a LocationNode whose `type` IS its biome) and the
landmarks beside them (a Structure whose `blob.kind` is a BIOME_LOCATIONS kind)
used to be unenterable or, if entered, a walled two-room Workshop. This module
is the ONE table every reader takes them from, as `venues.py` is for inns:

  BIOMES  per biome: the ground (floor), the default woods and relief, the water
          it stands beside (or None), how many props its ground carries and which.
  KINDS   per BIOME_LOCATIONS kind: its MODE --
            "scene"   an open-air scene of its own (one Room, no walls), dressed
                      with its landmark props;
            "built"   a building a planner lays out (phase 4, db/landmark_plans.py;
                      until it lands such a kind keeps the old cascade and is NOT
                      purpose-built);
            "branch"  keeps the dedicated poi_generator branch it always had
                      (Windmill, Watermill, Isolated Monastery, Farmstead);
          whether it is UNPEOPLED (no soul is minted there), and its dressing.

THE SCENE. `ensure_point_scene(conn, point_id)` gives a wilderness point ONE child
scene Structure (`{point_id}_scene`) holding ONE open-air Room, the camp's pattern
(travel_api.ensure_camp / war_field.ensure_field): style kind 'courtyard' (the
client draws no walls), room_role 'wild', 180 x 180 m centred on local (50, 50) (40 m
before the look spike; rooms minted then keep it), its props AssetPoints in the Room
-- the landmark's dressing only: the biome's nature is the outdoor renderer's, from
db/wild_map. A point is not a Structure -- world_building 400s on
one and move_engine resolves only Structures -- so everything Structure-based
(entry, presence, arrival, the bubble) works on the scene unchanged. An outdoor
landmark gets the same Room inside its OWN Structure (`mint_scene_room`). A BUILT
or BRANCH landmark near its point HOSTS the point's place instead (THE HOST, below:
`place_of_point`, `ensure_landmark_host`).

THE LAYOUT is keyed on crc32 of the structure id (never `random`), so the same
structure always gets the same ground. No prop stands (a) beyond the room's
polygon, (b) within CLEAR_RADIUS of the centre, where the party arrives, (c) in
the WATER BAND -- the half-plane past `water_shore(bearing)` along the water_bearing,
which is the outer WATER_BAND metres of the side for a bearing along a side and the
client's own shoreline (render/wildBiomes.waterEdgeFor) for any other -- or (d)
closer to another prop than their two radii.

THE CONTRACT with the client (the plan's "contract between phases 2 and 3"):
  payload.scene {biome, kind, water_bearing, water, woods, relief, snow} on a wild
  scene or any wilderness landmark; Room style {kind: 'courtyard', floor: <one of
  FLOORS>, wall: 'stone', wild: True, biome, night: True}; room_role 'wild'; the
  AssetPoint names of NATURE_PROPS / the kinds' dressing; the AssetPoint blob may
  carry `scale` (0.6-1.6) and `tint` (-1..1).

BEARINGS are compass degrees, 0 = map north (-y), clockwise, as db/settlement_setting
keeps them. Old worlds have no `blob.setting`: a water biome's bearing is then a
crc32 of the point id, so a Riverbank always has its river; a dry biome has none.

PURE except the functions that take a `conn`. Nothing here draws from `random`.
"""
import json
import math
import re
import threading
import zlib

from db.siting import unit as _unit

# ---------------------------------------------------------------------------
# The room's geometry (local frame; the camp's centre)
#
# THE LOOK SPIKE (2026-10-05): the wild room is the 180 m square round the host's
# anchor (the plan's SPIKE CONTRACT: "the wild room (Room 0 of the host) is the
# 180 m square around the centre"), the walkable heart of a 600 m map of real
# terrain (db/wild_map.py). It was a 40 m slab. Rooms minted before keep theirs.
# ---------------------------------------------------------------------------
SCENE_SIZE = 180.0
HALF = SCENE_SIZE / 2.0
CENTRE = 50.0
CLEAR_RADIUS = 6.0      # where the party arrives: no prop's centre within this
WATER_BAND = 9.0        # the outer metres on the water side, drawn as water (when no reach is known)
EDGE_INSET = 1.5        # a prop's centre keeps this far inside the polygon
SCENE_RADIUS = 0.5      # the setting's radius for a scene, in map units (the
                        # Village default is 4-6; the room itself is 0.3 across)
HOST_NEAR = 3.0         # S1: a built landmark within this many map units (1.5 km) of its
                        # point IS the point's place; one farther off is its own place

FLOORS = ("forest_floor", "meadow", "heath", "scree", "sand", "marsh")
HIGH_BIOMES = ("Mountainside", "Highland Pass")

# Nature props: name -> (spacing radius in m, (scale lo, hi) or None). Stood only as a
# landmark's DRESSING now (a boulder at a cave mouth); the biome's own nature is the renderer's.
NATURE_PROPS = {
    "Broadleaf Tree": (1.7, (0.8, 1.35)), "Conifer Tree": (1.5, (0.8, 1.35)),
    "Dead Tree": (1.1, (0.8, 1.2)), "Bush": (0.9, (0.7, 1.3)),
    "Berry Bush": (0.9, (0.8, 1.1)), "Heather": (0.5, (0.8, 1.2)),
    "Boulder": (1.2, (0.6, 1.6)), "Stones": (0.6, (0.7, 1.3)),
    "Stump": (0.6, (0.8, 1.2)), "Fallen Log": (1.3, (0.8, 1.3)),
    "Reeds": (0.6, (0.8, 1.3)),
}
# Landmark dressing and the camp's own furnishings: name -> spacing radius.
DRESSING_RADIUS = {
    "Sheepfold": 5.0, "Burial Mound": 3.6, "Standing Stone": 0.8,
    "Ruined Wall": 2.0, "Tower Stump": 3.2, "Wreck Ribs": 4.5,
    "Salt Pan": 2.2, "Peat Stack": 1.3, "Woodpile": 1.3, "Sawpit": 2.0,
    "Log Stack": 1.4, "Stone Block": 1.0, "Quarry Face": 5.0,
    "Cave Mouth": 3.0, "Drying Rack": 1.5, "Rowing Boat": 2.0,
    "Grave Cairn": 1.2, "Rusted Arms": 0.7,
    "Campfire": 1.2, "Tent": 2.0, "Log Bench": 0.9, "Bedroll": 0.9, "Cart": 1.8,
}


# ---------------------------------------------------------------------------
# BIOMES. `water` is the kind of water on the water_bearing side, or None for a
# dry biome. (The biome's NATURE -- its trees, bushes, rocks and reeds -- is the
# outdoor renderer's now, from db/wild_map's layout: the server stands none. The
# look spike, 2026-10-05.)
# ---------------------------------------------------------------------------
BIOMES = {
    "Forest": {"floor": "forest_floor", "woods": 0.85, "relief": 0.30, "water": None},
    "Plains": {"floor": "meadow", "woods": 0.08, "relief": 0.10, "water": None},
    "Scrubland": {"floor": "heath", "woods": 0.20, "relief": 0.30, "water": None},
    "Hills": {"floor": "meadow", "woods": 0.20, "relief": 0.55, "water": None},
    "Foothills": {"floor": "heath", "woods": 0.30, "relief": 0.65, "water": None},
    "Mountainside": {"floor": "scree", "woods": 0.12, "relief": 0.90, "water": None},
    "Highland Pass": {"floor": "scree", "woods": 0.08, "relief": 0.85, "water": None},
    "Riverbank": {"floor": "meadow", "woods": 0.40, "relief": 0.10, "water": "river"},
    "Wetlands": {"floor": "marsh", "woods": 0.30, "relief": 0.05, "water": "fen"},
    "Coastline": {"floor": "heath", "woods": 0.10, "relief": 0.35, "water": "sea"},
    "Beach": {"floor": "sand", "woods": 0.00, "relief": 0.10, "water": "sea"},
    "Cliffs": {"floor": "scree", "woods": 0.05, "relief": 0.80, "water": "sea"},
}


# ---------------------------------------------------------------------------
# KINDS. Dressing specs: name, n (an int or (lo, hi), or "beds" = one per soul who
# sleeps there), and WHERE: ring=(rmin, rmax) about the centre, near=<dressing name>
# with d=(dmin, dmax) about that item, toward_water=True (the water side's inner
# edge); r overrides the spacing radius; scale=(lo, hi) is stored on the prop.
# ---------------------------------------------------------------------------
def radius_of(name):
    """The spacing radius of a prop, nature or dressing."""
    if name in DRESSING_RADIUS:
        return DRESSING_RADIUS[name]
    return NATURE_PROPS[name][0] if name in NATURE_PROPS else 1.0


def _d(name, n=1, ring=None, near=None, d=None, toward_water=False, r=None, scale=None):
    return {"name": name, "n": n, "ring": ring, "near": near, "d": d,
            "toward_water": toward_water, "r": r, "scale": scale}


def _camp(tents=1, fire_ring=(7.0, 11.0)):
    """A shelter where the folk of a place sleep: a fire, tents, a bedroll for
    each soul (the room's own beds -- the sleep pass reads them)."""
    return [_d("Campfire", 1, ring=fire_ring),
            _d("Tent", tents, near="Campfire", d=(3.6, 5.6)),
            _d("Bedroll", "beds", near="Campfire", d=(2.2, 3.4))]


KINDS = {
    # ---- open-air scenes (this phase) -----------------------------------
    "Grazing Pasture": {"mode": "scene", "unpeopled": False, "dressing":
                        [_d("Sheepfold", 1, ring=(8.0, 13.0))] + _camp(1)},
    "Ancient Battlefield": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Rusted Arms", (6, 10), ring=(6.5, 17.0)), _d("Grave Cairn", (2, 4), ring=(8.0, 16.0)),
        _d("Burial Mound", 1, ring=(10.0, 14.0))]},
    "Nomad Camp": {"mode": "scene", "unpeopled": False, "dressing":
                   _camp(3) + [_d("Log Bench", 2, near="Campfire", d=(1.8, 2.6)),
                               _d("Cart", 1, ring=(9.0, 13.0))]},
    "Scavenger's Tent": {"mode": "scene", "unpeopled": False, "dressing":
                         _camp(1) + [_d("Cart", 1, ring=(9.0, 13.0)), _d("Rusted Arms", (1, 3), ring=(7.0, 12.0))]},
    "Burial Mound": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Burial Mound", 1, ring=(9.0, 12.0)), _d("Standing Stone", (3, 5), ring=(8.0, 15.0)),
        _d("Grave Cairn", (1, 2), ring=(7.0, 14.0))]},
    "Peat Bog": {"mode": "scene", "unpeopled": False, "water": "fen", "dressing":
                 [_d("Peat Stack", (3, 5), ring=(6.5, 14.0))] + _camp(1)},
    "Salt Pans": {"mode": "scene", "unpeopled": False, "dressing":
                  [_d("Salt Pan", (3, 4), ring=(7.5, 14.0)), _d("Woodpile", 1, ring=(7.0, 12.0))] + _camp(1)},
    "Pearl Diver's Camp": {"mode": "scene", "unpeopled": False, "dressing":
                           _camp(2) + [_d("Rowing Boat", 1, toward_water=True),
                                       _d("Drying Rack", 1, ring=(8.0, 13.0)),
                                       _d("Log Bench", 1, near="Campfire", d=(1.8, 2.6))]},
    "Shipwreck": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Wreck Ribs", 1, toward_water=True), _d("Fallen Log", (2, 3), ring=(7.0, 15.0)),
        _d("Rusted Arms", (0, 2), ring=(7.0, 14.0))]},
    "Overgrown Ruins": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Ruined Wall", (4, 6), ring=(6.5, 15.0)), _d("Stones", (3, 5), ring=(6.5, 15.0))]},
    "Griffon's Peak": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Boulder", (5, 7), ring=(7.0, 16.0)), _d("Stones", (3, 5), ring=(7.0, 16.0)),
        _d("Dead Tree", 2, ring=(8.0, 15.0)), _d("Grave Cairn", 1, ring=(8.0, 13.0))]},
    "Quarry": {"mode": "scene", "unpeopled": False, "dressing":
               [_d("Quarry Face", 1, ring=(12.0, 15.0)), _d("Stone Block", (5, 7), ring=(6.5, 13.0)),
                _d("Cart", 1, ring=(8.0, 12.0))] + _camp(1)},
    "Logging Camp": {"mode": "scene", "unpeopled": False, "dressing":
                     [_d("Sawpit", 1, ring=(8.0, 12.0)), _d("Woodpile", 2, ring=(7.0, 12.0)),
                      _d("Log Stack", 3, ring=(7.0, 13.0))] + _camp(2)},
    "Cave Entrance": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Cave Mouth", 1, ring=(12.0, 15.0)), _d("Boulder", (3, 5), ring=(7.0, 15.0)),
        _d("Stones", (2, 4), ring=(7.0, 15.0))]},
    "Watchtower Ruin": {"mode": "scene", "unpeopled": True, "dressing": [
        _d("Tower Stump", 1, ring=(7.5, 11.0)), _d("Ruined Wall", (3, 4), ring=(7.0, 14.0)),
        _d("Stones", (3, 5), ring=(6.5, 14.0))]},
    # ---- buildings a planner lays out (phase 4; the old cascade until then) ---
    "Hunter's Cabin": {"mode": "built", "unpeopled": False, "dressing": []},
    "Shepherd's Hut": {"mode": "built", "unpeopled": False, "dressing": []},
    "Alpine Cabin": {"mode": "built", "unpeopled": False, "dressing": []},
    "Fishing Shack": {"mode": "built", "unpeopled": False, "dressing": []},
    "Ferry Crossing": {"mode": "built", "unpeopled": False, "dressing": []},
    "Charcoal Burner's Kiln": {"mode": "built", "unpeopled": False, "dressing": []},
    "Lighthouse": {"mode": "built", "unpeopled": False, "dressing": []},
    "Mine Shaft": {"mode": "built", "unpeopled": False, "dressing": []},
    "Ranger's Outpost": {"mode": "built", "unpeopled": False, "dressing": []},
    "Swamp Witch's Hut": {"mode": "built", "unpeopled": False, "dressing": []},
    "Smuggler's Cove": {"mode": "built", "unpeopled": True, "dressing": []},
    "Bandit Hideout": {"mode": "built", "unpeopled": True, "dressing": []},
    # a forged site (poi_generator stamps it by the county's iron, not BIOME_LOCATIONS): the bog-iron man's hut and works
    "Iron Bog": {"mode": "built", "unpeopled": False, "water": "fen", "dressing": []},
    "Hermitage": {"mode": "built", "unpeopled": False, "dressing": []},
    # a forged southern-slope site (poi_generator stamps it by econ_catalog.vine_land, not BIOME_LOCATIONS)
    "Vineyard": {"mode": "built", "unpeopled": False, "dressing": []},
    # ---- the dedicated poi_generator branches they always had ----------------
    "Windmill": {"mode": "branch", "unpeopled": False, "dressing": []},
    "Watermill": {"mode": "branch", "unpeopled": False, "dressing": []},
    "Isolated Monastery": {"mode": "branch", "unpeopled": False, "dressing": []},
    "Farmstead": {"mode": "branch", "unpeopled": False, "dressing": []},
}

# The "built" kinds whose layout planner (db/landmark_plans.py, phase 4) has
# landed. Until a kind is here it keeps the old cascade and is_purpose_built
# answers False for it, so the county map still gives it the placeholder card.
BUILT_READY = frozenset({
    "Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack", "Ferry Crossing",
    "Charcoal Burner's Kiln", "Lighthouse", "Mine Shaft", "Ranger's Outpost",
    "Swamp Witch's Hut", "Smuggler's Cove", "Bandit Hideout", "Iron Bog", "Hermitage", "Vineyard",
})  # all built kinds: db/landmark_plans.PLANNERS (phase 4)

_KINDS_LONGEST_FIRST = sorted(KINDS, key=len, reverse=True)


# ---------------------------------------------------------------------------
# Reading a structure's kind
# ---------------------------------------------------------------------------
def kind_of(blob, name=None):
    """The BIOME_LOCATIONS kind a structure IS, or None. A new world's landmark
    stores it (blob.kind, charter_subcategory), and that is what is tested: a
    blob that names something else ('Keep', 'Toll House') is not a landmark. An
    old world's has no blob and is told by its name ("<County> <Kind>"), longest
    kind first."""
    blob = blob if isinstance(blob, dict) else {}
    stored = False
    for key in ("kind", "charter_subcategory"):
        k = blob.get(key)
        if k:
            stored = True
            if k in KINDS:
                return k
    if stored:
        return None
    low = (name or "").lower()
    if not low:
        return None
    for k in _KINDS_LONGEST_FIRST:
        if k.lower() in low:
            return k
    return None


def _stamped_kind(blob):
    """Planned landmark kind from a Structure's v2 `landmark_plan` stamp (e.g. unified Mine Works)."""
    st = blob.get("landmark_plan") if isinstance(blob, dict) else None
    k = st.get("kind") if isinstance(st, dict) else None
    return k if k in KINDS else None


def mode_of(kind):
    """"scene" | "built" | "branch", or None for a kind the table does not know."""
    row = KINDS.get(kind)
    return row["mode"] if row else None


def is_unpeopled(blob, name=None):
    """No soul is minted here: a structure stamped `blob.unpeopled` (a point's scene,
    a scene landmark of an unpeopled kind) or of a kind the table marks unpeopled.
    The table wins over placeholder_generator.OCCUPATIONS: a Watchtower Ruin keeps
    no watchmen."""
    blob = blob if isinstance(blob, dict) else {}
    if blob.get("unpeopled"):
        return True
    k = kind_of(blob, name)
    return bool(k and KINDS[k]["unpeopled"])


def is_purpose_built(name, kind=None):
    """Does this structure have a PURPOSE-BUILT inside (the county map's
    "built | generic")? The table first: a scene kind and a branch kind are, a
    "built" kind is only once its planner has landed (BUILT_READY). Everything
    else is the old cascade's test.

    The old test: the cascade's `sub_lower in ("keep", "castle")` is a SUBCATEGORY
    test; here the input is a structure NAME ("Dorthorpe Keep — Keep", "Keep [1]"),
    so keep/castle match as whole words. A new world's structure stores its KIND
    (a wilderness landmark's BIOME_LOCATIONS name, 'Toll House'), and that is what
    is tested -- a county called Kingsmarket does not raise a market hall at its
    landmarks; an old world's has none, and its name is."""
    k = kind_of({"kind": kind} if kind else {}, name)
    if k is not None:
        mode = KINDS[k]["mode"]
        return mode in ("scene", "branch") or k in BUILT_READY
    from db import tolls, venues
    from db.poi_generator import DEDICATED_INTERIOR_BRANCHES

    if kind in ("Toll House", "Mountain Pass Tollgate") or (
            not kind and tolls.toll_kind(name) in ("bridge", "road", "ferry", "pass")):
        return True
    low = (kind or name or "").lower()
    # A tavern or inn has its own branch too (Living Inn), but "inn" is a substring of
    # "skinner" and "spinney", so it cannot sit in DEDICATED_INTERIOR_BRANCHES: venues
    # reads the kind (or an old world's name) for whole words (inn, tavern, alehouse) instead.
    return (bool(re.search(r"\b(keep|castle)\b", low)) or any(w in low for w in DEDICATED_INTERIOR_BRANCHES)
            or venues.is_venue_name(kind or name))


def headcount_for(kind):
    """How many souls sleep at a kind of place: the trade's headcount in
    placeholder_generator.OCCUPATIONS (phase 5 owns the rows), 1-4."""
    if kind == "Swamp Witch's Hut":
        return 1
    try:
        from db.placeholder_generator import OCCUPATIONS
        return max(1, min(4, int(OCCUPATIONS.get(kind, ("Keeper", 2))[1])))
    except Exception:
        return 2


# ---------------------------------------------------------------------------
# The water: kind and bearing
# ---------------------------------------------------------------------------
def water_unit_bearing(point_id):
    """The old-world bearing of a water biome's water: crc32 of the point id."""
    return round(_unit(f"{point_id}|water") * 360.0, 1)


def water_shore(bearing, reach=None):
    """Metres from the centre, along `bearing`, where the water band begins.
    `reach` is the place's own water's edge (db/wild_map.water_reach: the cliff top,
    the waterline, the river's bank), and when it is known it IS the shore. Without
    it, the old square's rule: the room's reach along a bearing off the axes is
    HALF * (|sin b| + |cos b|) and the band is the WATER_BAND metres short of it.
    BEARING is compass degrees, 0 = map north (-y), clockwise: the unit vector
    toward the water is (sin b, -cos b) in the room's (x, y). No water (bearing
    None): None."""
    if bearing is None:
        return None
    if reach is not None:
        return max(2.0, float(reach))
    b = math.radians(bearing)
    return max(2.0, HALF * (abs(math.sin(b)) + abs(math.cos(b))) - WATER_BAND)


def in_water_band(x, y, bearing, margin=0.0, reach=None):
    """Is (x, y) in the water band: the half-plane past water_shore(bearing, reach)
    along `bearing`? No water (bearing None): never."""
    if bearing is None:
        return False
    b = math.radians(bearing)
    proj = (x - CENTRE) * math.sin(b) - (y - CENTRE) * math.cos(b)
    return proj + margin > water_shore(bearing, reach)


M_PER_UNIT = 500.0          # S1 (db/wild_map): one world map unit in metres
INLAND_COAST_BAND = (60.0, 250.0)
INLAND_RIVER_BAND = (30.0, 240.0)


def _toward_m(offset, bearing_deg):
    """How far `offset` (ox, oy) in world map units stands along `bearing_deg`, in metres."""
    if not offset or bearing_deg is None:
        return 0.0
    ox, oy = float(offset[0] or 0.0), float(offset[1] or 0.0)
    if ox == 0.0 and oy == 0.0:
        return 0.0
    b = math.radians(float(bearing_deg))
    return (ox * math.sin(b) - oy * math.cos(b)) * M_PER_UNIT


def water_facts(biome, point_id, setting=None, kind=None, offset=(0.0, 0.0)):
    """The ONE water source shared by scene_meta / scene_payload and db/wild_map.facts:
    {water, water_bearing, inland_coast, inland_river}.

    A water biome (Coastline, Beach, Cliffs, Riverbank, Wetlands) or a kind with its own
    water (Peat Bog) takes its water from the biome/kind and its bearing from `setting`
    (lake coast -> 'lake'), else crc32 of `point_id`. An inland biome gets water when
    `setting` puts a river running through the 600 m map ('river') or a lake / sea coast
    within it ('lake' / 'sea'). Pure and fast (no raster, no query)."""
    spec = BIOMES[biome]
    setting = setting if isinstance(setting, dict) else {}
    coast_set = setting.get("coast") if isinstance(setting.get("coast"), dict) else None
    river_set = setting.get("river") if isinstance(setting.get("river"), dict) else None
    water = spec["water"]
    if (KINDS.get(kind) or {}).get("water"):
        water = KINDS[kind]["water"]
    if water is not None:
        if biome in ("Coastline", "Beach", "Cliffs"):
            bearing = coast_set.get("bearing_deg") if coast_set else None
            if water == "sea" and coast_set and coast_set.get("lake"):
                water = "lake"
        elif biome == "Riverbank":
            bearing = river_set.get("bearing_deg") if river_set else None
        else:
            bearing = river_set.get("bearing_deg") if river_set else None
            if bearing is None and coast_set:
                bearing = coast_set.get("bearing_deg")
        bearing = round(float(bearing) % 360.0, 1) if bearing is not None else water_unit_bearing(point_id)
        return {"water": water, "water_bearing": bearing, "inland_coast": None, "inland_river": None}

    inland_coast = None
    if coast_set and coast_set.get("dist") is not None and coast_set.get("bearing_deg") is not None:
        cb = float(coast_set["bearing_deg"])
        dc = float(coast_set["dist"]) * M_PER_UNIT - _toward_m(offset, cb)
        if INLAND_COAST_BAND[0] < dc < INLAND_COAST_BAND[1] or (
                coast_set.get("lake") and 0.0 < dc <= INLAND_COAST_BAND[0]):
            dc_eff = max(60.5, dc) if dc <= INLAND_COAST_BAND[0] else dc
            ck = "lake" if coast_set.get("lake") else {"cliff": "cliff", "beach": "beach"}.get(
                coast_set.get("kind"), "shore")
            inland_coast = {"kind": ck, "bearing": cb, "dist": dc_eff,
                            "water": "lake" if coast_set.get("lake") else "sea"}

    inland_river = None
    if river_set and (river_set.get("dist") is not None or river_set.get("through")):
        rb = river_set.get("bearing_deg")
        if rb is None and river_set.get("crossings"):
            c0 = river_set["crossings"][0]
            rb = c0.get("bearing_deg") if isinstance(c0, dict) else c0
        if rb is None and river_set.get("flow_bearing_deg") is not None:
            rb = (float(river_set["flow_bearing_deg"]) + 90.0) % 360.0
        if rb is not None:
            rb = float(rb)
            raw_d = (float(river_set["dist"]) * M_PER_UNIT - _toward_m(offset, rb)
                     if river_set.get("dist") is not None else 60.0)
            if INLAND_RIVER_BAND[0] < raw_d < INLAND_RIVER_BAND[1] or (
                    river_set.get("through") and 0.0 <= raw_d <= INLAND_RIVER_BAND[0]):
                dr = max(30.5, raw_d) if raw_d <= INLAND_RIVER_BAND[0] else raw_d
                width = min(20.0, max(6.0, 5.0 + 4.0 * float(river_set.get("width") or 1.0)))
                inland_river = {"bearing": rb, "dist": dr, "width": width,
                                "flow": float(river_set.get("flow_bearing_deg") or 0.0)}

    if inland_river is not None:
        water = "river"
        bearing = round(inland_river["bearing"] % 360.0, 1)
    elif inland_coast is not None:
        water = inland_coast["water"]
        bearing = round(inland_coast["bearing"] % 360.0, 1)
    else:
        water = None
        bearing = None
    return {"water": water, "water_bearing": bearing,
            "inland_coast": inland_coast, "inland_river": inland_river}


def scene_meta(biome, point_id, point_blob=None, kind=None):
    """{water, water_bearing, woods, relief} of the ground at a point (and its
    landmarks): from the point's `blob.setting` when it has one (a new world),
    else from the biome alone. Deterministic."""
    spec = BIOMES[biome]
    setting = point_blob.get("setting") if isinstance(point_blob, dict) else None
    setting = setting if isinstance(setting, dict) else {}
    wf = water_facts(biome, point_id, setting, kind)
    water, bearing = wf["water"], wf["water_bearing"]
    woods = spec["woods"]
    relief = spec["relief"]
    wd = (setting.get("woods") or {}).get("density") if isinstance(setting.get("woods"), dict) else None
    if wd is not None:
        woods = 0.5 * woods + 0.5 * max(0.0, min(1.0, float(wd)))
    rel8 = (setting.get("relief") or {}).get("relief8") if isinstance(setting.get("relief"), dict) else None
    if rel8 is not None:
        relief = 0.5 * relief + 0.5 * max(0.0, min(1.0, float(rel8) / 8.0))
    return {"water": water, "water_bearing": bearing, "woods": round(woods, 2), "relief": round(relief, 2)}


def snow_now(conn, biome, node_id=None):
    """The county's lying snow when a node_id is given (and weather is seeded);
    without it, the high biomes in winter (the world clock's date)."""
    if node_id is not None:
        try:
            from db import weather
            if weather.has_state(conn):
                return bool(weather.weather_at(conn, node_id).get("lying", 0.0) >= 0.35)
        except Exception as exc:
            print(f"[open_country] weather snow lookup skipped: {exc}")
    if biome not in HIGH_BIOMES:
        return False
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        d = res.get_next()[0] if res.has_next() else None
        return bool(d is not None and d.month in (12, 1, 2))
    except Exception as exc:
        print(f"[open_country] snow_now clock lookup skipped: {exc}")
        return False


# ---------------------------------------------------------------------------
# The layout (pure)
# ---------------------------------------------------------------------------
def plan_scene(key, biome, kind=None, meta=None, beds=2, reach=None):
    """The props of one scene, keyed on `key` (the structure id): a list of
    {name, x, y, yaw, [scale], [tint]} in the structure's local frame -- the
    landmark's DRESSING only (its fire, tents and beds, its quarry face, its
    wreck). The biome's nature is not stood here any more: the outdoor renderer
    draws it from db/wild_map's layout (the look spike, 2026-10-05).

    `reach` is the place's own water's edge along the bearing (wild_map.water_reach);
    None keeps the old square's band.

    Every prop obeys the room: inside the polygon, clear of the centre, out of the
    water band, apart from every other prop. A prop that finds no place in its
    tries is dropped, never forced."""
    spec = BIOMES[biome]
    meta = meta or {"water_bearing": None, "woods": spec["woods"], "relief": spec["relief"]}
    bearing = meta.get("water_bearing")
    shore = water_shore(bearing, reach)     # where the water begins along the bearing (None: dry)
    placed = []        # (x, y, radius) of everything stood so far
    props = []
    anchors = {}       # a dressing item's name -> where the first one stands

    def ok(x, y, r):
        margin = max(EDGE_INSET, 0.6 * r)
        if abs(x - CENTRE) > HALF - margin or abs(y - CENTRE) > HALF - margin:
            return False
        if math.hypot(x - CENTRE, y - CENTRE) < CLEAR_RADIUS + 0.5 * r:
            return False
        if in_water_band(x, y, bearing, 0.5 * r, reach):
            return False
        return all(math.hypot(x - qx, y - qy) >= r + qr for qx, qy, qr in placed)

    def sample(tag, attempt, how):
        u1 = _unit(f"{key}|{tag}|{attempt}|a")
        u2 = _unit(f"{key}|{tag}|{attempt}|b")
        mode = how["mode"]
        if mode == "ring":
            lo, hi = how["ring"]
            ang = u1 * 2.0 * math.pi
            rad = math.sqrt(lo * lo + (hi * hi - lo * lo) * u2)
            return CENTRE + rad * math.sin(ang), CENTRE + rad * math.cos(ang)
        if mode == "near":
            ax, ay = how["at"]
            lo, hi = how["d"]
            ang = u1 * 2.0 * math.pi
            rad = lo + (hi - lo) * u2
            return ax + rad * math.sin(ang), ay + rad * math.cos(ang)
        if mode == "water":
            # the water side's inner edge: s along the bearing, lat across it
            lo, hi = how["s"]
            b = math.radians(bearing)
            dx, dy = math.sin(b), -math.cos(b)
            tx, ty = -dy, dx
            s = lo + (hi - lo) * u1
            lat = (u2 * 2.0 - 1.0) * 13.0
            return CENTRE + dx * s + tx * lat, CENTRE + dy * s + ty * lat
        return CENTRE + (u1 * 2.0 - 1.0) * (HALF - EDGE_INSET), CENTRE + (u2 * 2.0 - 1.0) * (HALF - EDGE_INSET)

    def stand(name, r, tag, how, face=None, scale_rng=None):
        for attempt in range(28):
            x, y = sample(tag, attempt, how)
            # the rules are checked on the centimetre the prop is STORED at
            x, y = round(x, 2), round(y, 2)
            if ok(x, y, r):
                placed.append((x, y, r))
                if face is not None:
                    yaw = math.atan2(face[0] - x, face[1] - y)
                else:
                    yaw = _unit(f"{key}|{tag}|yaw") * 2.0 * math.pi
                prop = {"name": name, "x": x, "y": y, "yaw": round(yaw, 3)}
                if scale_rng is not None:
                    prop["scale"] = round(scale_rng[0] + (scale_rng[1] - scale_rng[0]) * _unit(f"{key}|{tag}|s"), 2)
                    prop["tint"] = round((_unit(f"{key}|{tag}|t") * 2.0 - 1.0) * 0.4, 2)
                props.append(prop)
                return (x, y)
        return None

    # ---- the landmark's dressing -------------------------------------------
    for si, d in enumerate((KINDS.get(kind) or {}).get("dressing") or ()):
        n = d["n"]
        if n == "beds":
            n = max(1, int(beds))
        elif isinstance(n, tuple):
            n = n[0] + int(_unit(f"{key}|dn{si}") * (n[1] - n[0] + 1))
        r = d["r"] if d["r"] is not None else radius_of(d["name"])
        # a nature prop used as dressing (a boulder at a cave mouth) varies like any other
        scale_rng = d["scale"] or (NATURE_PROPS[d["name"]][1] if d["name"] in NATURE_PROPS else None)
        for i in range(n):
            tag = f"d{si}.{i}"
            face = None
            if d["near"]:
                at = anchors.get(d["near"])
                if at is None:
                    continue
                how = {"mode": "near", "at": at, "d": d["d"]}
                face = at
            elif d["toward_water"] and bearing is not None:
                how = {"mode": "water", "s": (shore - 8.0, shore - 2.5)}
            else:
                how = {"mode": "ring", "ring": d["ring"] or (7.0, 15.0)}
            at = stand(d["name"], r, tag, how, face=face, scale_rng=scale_rng)
            if at is not None and d["name"] not in anchors:
                anchors[d["name"]] = at
    return props


# ---------------------------------------------------------------------------
# The mint (needs a conn).
#
# ONE LOCK. move_engine.resolve_target / place_player (the player's walk, no lock
# of their own) and world_api.world_building (under its _generation_lock) both mint
# a point's scene, and the connection is shared by every thread: two mints
# interleaving would each pass the `_has_room` test and each insert the room's
# nodes. _MINT_LOCK serialises them. It is an RLock because ensure_point_scene
# calls mint_scene_room. THE ORDER IS FIXED: a caller that holds the generation
# lock takes this one inside it (world_api does); nothing here, under this lock,
# may ever take the generation lock.
#
# ONE TRANSACTION. A room and its props go in together or not at all, as
# landmark_plans.ensure_landmark_interior writes a built landmark: a mint that
# fails halfway must leave NO room, because `_has_room` is the "already minted"
# test and a stub room with half its props would be served as the finished place
# forever (the next call would see a room and mint nothing).
# ---------------------------------------------------------------------------
_MINT_LOCK = threading.RLock()


def point_scene_id(point_id):
    return f"{point_id}_scene"


def scene_room_id(structure_id):
    return f"{structure_id}_ground"


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _blob(raw):
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        out = {}
    return out if isinstance(out, dict) else {}


def _biome_parent(conn, structure_id):
    """The wilderness point (a node whose type is a biome, or a unified Mine POI mapped to Hills/Mountainside)
    that holds this structure: {id, type, name, blob}, or None."""
    row = _one(conn,
               "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
               "WHERE p.type IN $types RETURN p.id, p.type, p.name, p.blob, b.blob ORDER BY p.id LIMIT 1",
               {"id": structure_id, "types": list(BIOMES) + ["Mine"]})
    if row is None:
        return None
    pid, ptype, pname, praw, braw = row
    pblob = _blob(praw)
    if ptype == "Mine":
        if _stamped_kind(_blob(braw)) != "Mine Shaft":
            return None
        ptype = "Hills" if pblob.get("vein") else "Mountainside"
    return {"id": pid, "type": ptype, "name": pname, "blob": pblob}


def _has_room(conn, structure_id):
    row = _one(conn, "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                     "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"id": structure_id})
    return row is not None


def ensure_point_scene(conn, point_id):
    """The scene Structure of a wilderness point, minted on first need. Idempotent
    (a second call creates nothing); the id is deterministic. Raises LookupError
    for a node that is not a wilderness point.

    Under _MINT_LOCK, the Structure and its CONTAINS edge in ONE transaction (a
    Structure with no parent would never be given its edge: the next call finds it
    standing), its Room by mint_scene_room in another. A failed room leaves the
    Structure with no room, and the next call mints the room whole."""
    with _MINT_LOCK:
        row = _one(conn, "MATCH (p:LocationNode {id: $id}) RETURN p.name, p.type, p.x, p.y, p.elevation, p.blob",
                   {"id": point_id})
        if row is None or row[1] not in BIOMES:
            raise LookupError(f"{point_id} is not a wilderness point")
        name, biome, px, py, elev, raw = row
        sid = point_scene_id(point_id)
        if _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": sid}) is None:
            meta = scene_meta(biome, point_id, _blob(raw), biome)
            blob = {"wild_scene": True, "point_scene": True, "biome": biome, "kind": biome,
                    "unpeopled": True, "scene": meta}
            conn.execute("BEGIN TRANSACTION")
            try:
                conn.execute(
                    "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', x: $x, y: $y, "
                    "elevation: $e, local_x: $cx, local_y: $cy, width: $w, height: $h, z_level: 0, "
                    "polygon: '[]', footprint: '', visual_buildings: '', visual_roads: '', "
                    "blob: $blob})",
                    {"id": sid, "n": name, "x": float(px or 0.0), "y": float(py or 0.0), "e": float(elev or 0.0),
                     "cx": CENTRE, "cy": CENTRE, "w": SCENE_SIZE, "h": SCENE_SIZE, "blob": json.dumps(blob)})
                conn.execute("MATCH (p:LocationNode {id: $p}), (s:LocationNode {id: $s}) "
                             "CREATE (p)-[:CONTAINS]->(s)", {"p": point_id, "s": sid})
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        if not _has_room(conn, sid):
            mint_scene_room(conn, sid)
        return sid


def mint_scene_room(conn, structure_id):
    """Give a wild-scene Structure (a point's scene, or an outdoor landmark) its ONE
    open-air Room and its props. Idempotent: a structure that has a room is left
    alone. Returns True if a room was minted.

    Under _MINT_LOCK, with the room tested AGAIN inside it (a second thread may have
    minted it while this one waited), and the room, its props and the Structure's
    stamp written in ONE transaction: a failure leaves NO room."""
    with _MINT_LOCK:
        return _mint_scene_room_locked(conn, structure_id)


def _mint_scene_room_locked(conn, structure_id):
    if _has_room(conn, structure_id):
        return False
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.x, s.y, s.elevation, s.blob",
               {"id": structure_id})
    if row is None:
        return False
    name, sx, sy, elev, raw = row
    blob = _blob(raw)
    parent = _biome_parent(conn, structure_id)
    if parent is None:
        return False
    biome = parent["type"]
    point_scene = bool(blob.get("point_scene"))
    kind = (kind_of(blob, None) or biome) if point_scene else kind_of(blob, name)
    if not point_scene and mode_of(kind) != "scene":
        return False
    fresh = scene_meta(biome, parent["id"], parent["blob"], kind)
    meta = {**fresh, **(blob["scene"] if isinstance(blob.get("scene"), dict) else {})}
    if fresh.get("water") is not None and meta.get("water") is None:
        meta["water"] = fresh["water"]
        meta["water_bearing"] = fresh["water_bearing"]
    beds = 0 if ((point_scene and kind not in KINDS) or KINDS[kind]["unpeopled"]) else headcount_for(kind)
    reach = None
    if meta.get("water_bearing") is not None:
        # the dressing that wants the water's side stands inside the map's own water's edge
        try:
            from db import wild_map
            reach = wild_map.water_reach(conn, structure_id)
        except Exception as exc:
            print(f"[open_country] no water reach for {structure_id}: {exc}")
    props = plan_scene(structure_id, biome, None if (point_scene and kind not in KINDS) else kind, meta, beds, reach)

    rid = scene_room_id(structure_id)
    lo, hi = CENTRE - HALF, CENTRE + HALF
    poly = [[lo, lo], [hi, lo], [hi, hi], [lo, hi], [lo, lo]]
    spec = BIOMES[biome]
    x, y, e = float(sx or 0.0), float(sy or 0.0), float(elev or 0.0)
    from db.generate_on_demand import _insert_nodes_edges

    nodes = [{"id": rid, "name": name, "type": "Room", "x": x, "y": y, "elevation": e,
              "local_x": CENTRE, "local_y": CENTRE, "width": 0.0, "height": 0.0, "z_level": 0,
              "polygon": json.dumps([poly]),
              # NB: "wall" must pass VALID_WALLS (interiorStyles.ts) or the whole style is
              # DISCARDED and the room renders walled; the 'courtyard' kind is what
              # actually suppresses walls.
              "blob": {"style": {"kind": "courtyard", "floor": spec["floor"], "wall": "stone",
                                 "wild": True, "biome": biome, "night": True},
                       "room_role": "wild", "privacy": 0}}]
    edges = [{"type": "CONTAINS", "from": structure_id, "to": rid}]
    for i, p in enumerate(props):
        ab = {"yaw": p["yaw"]}
        if "scale" in p:
            ab["scale"] = p["scale"]
            ab["tint"] = p["tint"]
        aid = f"{rid}_p{i:03d}"
        nodes.append({"id": aid, "name": p["name"], "type": "AssetPoint", "x": x, "y": y, "elevation": e,
                      "local_x": p["x"], "local_y": p["y"], "width": 0.0, "height": 0.0, "z_level": 0,
                      "polygon": "[]", "blob": ab})
        edges.append({"type": "CONTAINS", "from": rid, "to": aid})
    # What the structure now is: a landmark that became a scene says so (the
    # bubble's recogniser and the payload read it), and an unpeopled kind is
    # stamped so no backfill mints a keeper into it.
    want = {"wild_scene": True, "biome": biome, "scene": meta}
    if not point_scene and KINDS[kind]["unpeopled"]:
        want["unpeopled"] = True
    stamp = any(blob.get(k) != v for k, v in want.items())
    if stamp:
        blob.update(want)
    conn.execute("BEGIN TRANSACTION")
    try:
        _insert_nodes_edges(conn, nodes, edges)
        if stamp:
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                         {"id": structure_id, "b": json.dumps(blob)})
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    print(f"[open_country] {name} ({structure_id}): {len(props)} props, {biome}"
          + ("" if point_scene else f", {kind}"))
    return True


def scene_payload(conn, structure_id, blob=None, name=None):
    """`scene` for GET /api/world/building/{id}: for a wild scene and for any
    wilderness landmark (a Structure whose parent is a wilderness point), else
    None -- the camp, the war field, an inn and a town building get none."""
    parent = _biome_parent(conn, structure_id)
    if parent is None:
        return None
    blob = blob if isinstance(blob, dict) else {}
    biome = parent["type"]
    if blob.get("point_scene"):
        kind = kind_of(blob, None) or biome
    else:
        kind = kind_of(blob, name) or _stamped_kind(blob) or blob.get("kind") or biome
    fresh = scene_meta(biome, parent["id"], parent["blob"], kind)
    meta = {**fresh, **(blob["scene"] if isinstance(blob.get("scene"), dict) else {})}
    if fresh.get("water") is not None and meta.get("water") is None:
        meta["water"] = fresh["water"]
        meta["water_bearing"] = fresh["water_bearing"]
    return {"biome": biome, "kind": kind, "water_bearing": meta.get("water_bearing"),
            "water": meta.get("water"), "woods": meta.get("woods"), "relief": meta.get("relief"),
            "snow": snow_now(conn, biome, parent["id"])}


# ---------------------------------------------------------------------------
# THE HOST (the look spike, S1, 2026-10-05): ONE PLACE, NOT TWO.
#
# A wilderness point and its landmark used to be two places: the point's open-air
# `{point}_scene`, and the landmark's walled rooms. A built landmark now HOSTS its
# point's place: it gets a wild room of its own (`{landmark}_wild`, the 180 m
# square round its door step, style courtyard/wild, room_role 'wild') which
# CONNECTS_TO its interior's entrance room through the front door, and the point
# connects into THAT room -- so entrance_room_of(landmark) is the open ground in
# front of the door, and the lord arrives outdoors and walks in. Its residents stay
# LOCATED_IN the landmark (the bubble's wild_structure_of finds every one of its
# rooms, the wild room too).
#
# A point resolves to its landmark host when it has one within HOST_NEAR (S1: a
# landmark 400 m - 1 km off is the point's place; an old world's landmark tens of
# units away is simply its own place, and the point keeps `{point}_scene`). Only
# the "built" kinds a planner lays out host (db/landmark_plans.PLANNERS), and so do
# the four "branch" kinds (Windmill, Watermill, Isolated Monastery, Farmstead:
# poi_generator's own interior, wired to the wild room through the front door it
# already has); an outdoor ("scene") kind is already an open-air room. (bug inbox
# 10-21 eve: the plains' windmill stood in `{point}_scene` with no door -- its rooms
# were no part of that place -- and only if somebody had entered it first; as its
# point's host it is built when the point is, and walked into.) A `{point}_scene`
# minted in an old save is left standing.
#
# THE SET-PIECE (bug inbox 10-30). A point with no host but an outdoor kind within
# HOST_NEAR (a Nomad Camp in the scrubland, a Shipwreck on the coast) is entered AS
# that landmark (scene_landmark_of_point): its own open-air room is the point's place,
# so the camp's tents, fire and folk are what the lord walks into. It needs no door
# and no rewiring: the scene's one room is its entrance.
# ---------------------------------------------------------------------------
OUTDOOR_WORK = frozenset({"Shepherd's Hut", "Hunter's Cabin", "Charcoal Burner's Kiln", "Ferry Crossing",
                          "Fishing Shack", "Mine Shaft", "Ranger's Outpost", "Iron Bog", "Vineyard"})


def wild_room_id(structure_id):
    return f"{structure_id}_wild"


def is_host_kind(kind):
    """A kind whose landmark hosts its point's place: a "built" kind with a planner, or a
    "branch" kind (its interior is poi_generator's; ensure_landmark_host wires its own
    front door to the wild room)."""
    if mode_of(kind) == "branch":
        return True
    if mode_of(kind) != "built":
        return False
    from db import landmark_plans
    return kind in landmark_plans.PLANNERS


def wild_room_of(conn, structure_id):
    """{id, x, y, half} of a Structure's open-air WILD room (room_role 'wild': a scene's
    one room, a host's `_wild` room), or None. `half` is half the room's side."""
    for rid, lx, ly, poly, raw in _rows_of(
            conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                  "RETURN r.id, r.local_x, r.local_y, r.polygon, r.blob ORDER BY r.id", {"id": structure_id}):
        if _blob(raw).get("room_role") != "wild":
            continue
        half = HALF
        try:
            ring = json.loads(poly)[0]
            half = (max(p[0] for p in ring) - min(p[0] for p in ring)) / 2.0
        except Exception:
            pass
        return {"id": rid, "x": float(lx if lx is not None else CENTRE), "y": float(ly if ly is not None else CENTRE),
                "half": float(half)}
    return None


def _nearest_landmark(conn, point_id, wanted, hidden=None):
    """The nearest Structure under this wilderness point, within HOST_NEAR map units (a tie
    by id), whose kind passes `wanted`; None when there is none (or no such point)."""
    row = _one(conn, "MATCH (p:LocationNode {id: $id}) RETURN p.type, p.x, p.y", {"id": point_id})
    if row is None or row[0] not in BIOMES:
        return None
    if hidden is None:
        from db import sites
        hidden = sites.hidden_ids(conn)
    if str(point_id) in hidden:
        return None
    px, py = float(row[1] or 0.0), float(row[2] or 0.0)
    best = None
    for sid, name, sx, sy, raw in _rows_of(
            conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' "
                  "RETURN s.id, s.name, s.x, s.y, s.blob ORDER BY s.id", {"id": point_id}):
        if str(sid) in hidden:
            continue
        blob = _blob(raw)
        if blob.get("point_scene") or sx is None or sy is None:
            continue
        if not wanted(kind_of(blob, name)):
            continue
        d = math.hypot(float(sx) - px, float(sy) - py)
        if d <= HOST_NEAR and (best is None or d < best[0]):
            best = (d, sid)
    return best[1] if best else None


def landmark_host_of_point(conn, point_id, hidden=None):
    """The built landmark that hosts this wilderness point's place (the nearest within
    HOST_NEAR map units; a tie by id), or None."""
    return _nearest_landmark(conn, point_id, is_host_kind, hidden=hidden)


def scene_landmark_of_point(conn, point_id, hidden=None):
    """The outdoor SET-PIECE that is this wilderness point's place (bug inbox 10-30): the
    nearest "scene"-mode landmark (a Nomad Camp, a Shipwreck, a Burial Mound) within
    HOST_NEAR map units, a tie by id; None when there is none.

    A scene kind was always meant to BE an open-air place -- its own one Room, dressed with
    its set-piece (mint_scene_room) -- and the county map folds it into its point's token
    (one token, one card: user, 2026-10-17). But the point was still entered as its own
    `{point}_scene`, which carries no dressing, so "Stonehollow Scrubland, contains nomad
    camp" opened onto empty heath while the camp's tents, fire and people stood in a room
    nothing led to. The point is entered as its set-piece instead, as it is as its built
    host: one place, not two. Its folk are LOCATED_IN it, so they are there too."""
    return _nearest_landmark(conn, point_id, lambda k: mode_of(k) == "scene", hidden=hidden)


def needs_host(conn, structure_id):
    """Is this a built wilderness landmark that is not yet the host of its place? (A
    cheap test, no lock: a caller takes its locks only when there is work.)"""
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob", {"id": structure_id})
    if row is None or row[1] != "Structure":
        return False
    blob = _blob(row[2])
    if blob.get("wild_host") or blob.get("point_scene") or blob.get("wild_scene"):
        return False
    if not is_host_kind(kind_of(blob, row[0]) or _stamped_kind(blob)):
        return False
    if _biome_parent(conn, structure_id) is None:
        return False
    if blob.get("estate_of") and not _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.id", {"id": wild_room_id(structure_id)}):
        return not _has_room(conn, structure_id)     # (estates-int5) an estate's mill: its rooms only (ensure_landmark_host)
    return _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.id", {"id": wild_room_id(structure_id)}) is None


def place_of_point(conn, point_id):
    """The Structure a wilderness point is ENTERED as: its landmark host (made a host
    on first need) when it has one, else its outdoor set-piece (scene_landmark_of_point:
    its open-air room minted on first need), else its own `{point}_scene` (minted on
    first need). LookupError for a node that is not a wilderness point.

    A world that already minted the point's bare `{point}_scene` (any save from before
    10-30 where the point was entered) keeps it standing, as an old host's point does:
    the next entry goes to the set-piece, and nothing of the old scene is read."""
    from db import sites
    hidden = sites.hidden_ids(conn) | sites.hidden_secret_pois(conn)
    if str(point_id) in hidden:
        raise LookupError(f"{point_id} is not a wilderness point")
    host = landmark_host_of_point(conn, point_id, hidden=hidden)
    if host is not None and ensure_landmark_host(conn, host) is not None:
        return host
    piece = scene_landmark_of_point(conn, point_id, hidden=hidden)
    if piece is not None:
        mint_scene_room(conn, piece)
        if _has_room(conn, piece):
            return piece
    return ensure_point_scene(conn, point_id)


def _rotate(px, py, angle):
    th = math.radians(angle)
    return px * math.cos(th) - py * math.sin(th), px * math.sin(th) + py * math.cos(th)


def ensure_landmark_host(conn, structure_id):
    """Make a built wilderness landmark the host of its place: its interior (built on
    first need, its front door turned to the nearest road first), its WILD room round
    the door step with the game props of the open ground (the shepherd's fold, the
    hunter's woodpile), the wild room CONNECTS_TO the interior's entrance through the
    front door, and the point's own connection moved from the entrance to the wild
    room. Idempotent; returns the wild room's id, or None for a structure that hosts
    nothing (not a host kind -- built or branch, is_host_kind --, not under a
    wilderness point, a scene).

    Under _MINT_LOCK (the order: a caller holding the generation lock takes this one
    inside it); the wild room, its props, its doors, the point's rewiring and the
    host's stamp are ONE transaction: a failure leaves the landmark as it was."""
    with _MINT_LOCK:
        row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.x, s.y, s.elevation, "
                         "s.local_x, s.local_y, s.blob", {"id": structure_id})
        if row is None or row[1] != "Structure":
            return None
        name, _t, sx, sy, elev, lx, ly, raw = row
        blob = _blob(raw)
        if blob.get("point_scene") or blob.get("wild_scene"):
            return None
        kind = kind_of(blob, name) or _stamped_kind(blob)
        if not is_host_kind(kind):
            return None
        parent = _biome_parent(conn, structure_id)
        if parent is None:
            return None
        rid = wild_room_id(structure_id)
        if _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.id", {"id": rid}) is not None:
            return rid
        from db import landmark_plans as lp
        from db import wild_map
        if not _has_room(conn, structure_id):
            # THE DOOR FACES THE ROAD: the plan's front door is on its -y face, which
            # the layout's angle turns to that compass bearing (emit_landmark_interior's
            # rotation), so the angle IS the bearing to the nearest road.
            brg = wild_map.road_bearing(conn, float(sx or 0.0), float(sy or 0.0))
            turn = wild_map.mill_bank_turn(conn, structure_id) if kind == "Watermill" else None
            if turn is not None:
                # A WATERMILL BY ITS RIVER is turned to the river, not to the road (user, 2026-11-01: the wheel in
                # line with the water): the stream side faces the river, the door looks along the bank, to the
                # side the road is on. `mill_bank` records that this mill was TURNED (wild_map.facts lays the river
                # along its wheel only for such a mill). Written here, inside the no-rooms branch, so a mill that
                # already has rooms is never turned or moved under them.
                blob["angle"] = turn["angle"]
                blob["mill_bank"] = turn["bank"]
                conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                             {"id": structure_id, "b": json.dumps(blob)})
            elif brg is not None:
                blob["angle"] = brg
                conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                             {"id": structure_id, "b": json.dumps(blob)})
            from db.generate_on_demand import ensure_structure_interior
            ensure_structure_interior(conn, structure_id)
            if not _has_room(conn, structure_id):
                return None
            # The mint may have written the Structure's blob (a mill's `landmark_plan` stamp and `machine`): this
            # function writes the blob back below (`wild_host`), so it works from the blob as it stands NOW, or it
            # would erase the stamp with its stale copy.
            fresh = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
            if fresh is not None:
                blob = _blob(fresh[0])
        if kind in lp.PLANNERS and lp.repair_landmark_stamp(conn, structure_id):
            # a mill minted with its stamp write lost (rooms, no `landmark_plan` / `machine`), or a P1 landmark whose
            # rooms say `plan_version` 2 but whose stamp is gone: the stamp is back BEFORE the plan below is made from
            # it (an unstamped mill re-plan would flip the stream side), and the blob is re-read for the same reason
            # as above. A legacy v1 landmark is never touched (repair_landmark_stamp refuses it).
            fresh = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": structure_id})
            if fresh is not None:
                blob = _blob(fresh[0])
        if blob.get("estate_of"):
            # (estates-int5) an ESTATE's mill (poi_generator._raise_estate_mill): its rooms and machine minted above as
            # any wild mill's, entered from its estate, whose scene draws the house - no open ground, no wild room of
            # its own, the point's connection left as it was (one already hosted keeps its host: returned above)
            return None
        angle = float(blob.get("angle", 0.0) or 0.0)
        ax, ay = float(lx if lx is not None else CENTRE), float(ly if ly is not None else CENTRE)

        def to_local(px, py):
            rx, ry = _rotate(px, py, angle)
            return rx + ax, ry + ay

        # ---- the exterior: from the plan the rooms were emitted from, when they are its --------------
        meta = blob.get("scene") if isinstance(blob.get("scene"), dict) else scene_meta(
            parent["type"], parent["id"], parent["blob"], kind)
        headcount = 0 if is_unpeopled(blob, name) else headcount_for(kind)
        # A "branch" kind with no planner (Isolated Monastery, Farmstead; plan_landmark raises KeyError): its rooms
        # are poi_generator's, so it always takes the own-front-door path below. A mill HAS a planner now, but an
        # old world's mill (no stamp, no plan_key on its rooms) matches no plan and takes that path too; a stamped
        # one is re-planned from its stamp.
        minted_v = {}
        for r_id, r_raw, z in _rows_of(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
                                              "WHERE r.type = 'Room' RETURN r.id, r.blob, r.z_level ORDER BY r.id",
                                        {"id": structure_id}):
            rb = _blob(r_raw)
            k = rb.get("plan_key")
            if k:
                minted_v[k] = (int(z or 0), int(rb.get("plan_version") or 0))
        minted = {k: z for k, (z, _v) in minted_v.items()}
        # THE PLAN THE ROOMS CAME FROM, in every path (landmark_plans.replan): the stamp's v2, or -- a landmark with
        # plan_key rooms and no stamp -- the frozen v1, so an old landmark's exterior, pens, jetty, tower and door are
        # exactly what they were on every later visit
        plan = (lp.replan(kind, structure_id, headcount, meta.get("water_bearing"), blob, minted_v)
                if kind in lp.PLANNERS else None)
        props = []
        if plan and minted and minted == {r["key"]: r["z"] for r in plan["rooms"]}:
            ext = lp.exterior_of(plan)
            entrance = f"{structure_id}_{plan['entrance']['room']}"
            door_wall = to_local(plan["entrance"]["x"], plan["entrance"]["y"])
            door_plan = ext["door"]
            props = ext["props"]
        else:
            # an interior built before this plan (an old save), or a branch kind's (poi_generator's):
            # its own front door, as the point had it
            entrance, door_wall = None, None
            for r_id, path in _rows_of(conn, "MATCH (p:LocationNode {id: $p})-[e:CONNECTS_TO]->(r:LocationNode)"
                                             "<-[:CONTAINS]-(s:LocationNode {id: $s}) WHERE r.type = 'Room' "
                                             "RETURN r.id, e.path ORDER BY r.id", {"p": parent["id"], "s": structure_id}):
                try:
                    pt = json.loads(path)[0] if path else None
                except (TypeError, ValueError, IndexError):
                    pt = None
                entrance = r_id
                if pt is not None:
                    door_wall = (float(pt[0]), float(pt[1]))
                break
            if entrance is None:
                hit = _one(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                                 "RETURN r.id, r.local_x, r.local_y ORDER BY abs(r.z_level), r.id LIMIT 1",
                           {"id": structure_id})
                entrance, door_wall = hit[0], (float(hit[1] or ax), float(hit[2] or ay))
            if door_wall is None:
                door_wall = (ax, ay)
            # back into the plan frame (the door's own point)
            dx, dy = door_wall[0] - ax, door_wall[1] - ay
            door_plan = _rotate(dx, dy, -angle)
        door = to_local(*door_plan)
        ddx, ddy = _rotate(0.0, -1.0, angle)              # the front's outward normal
        cx, cy = door[0] + 1.5 * ddx, door[1] + 1.5 * ddy  # THE DOOR STEP: the wild room's centre
        arrive = (cx + 12.0 * ddx, cy + 12.0 * ddy)        # where the lord stands on arrival: the yard

        spec = BIOMES[parent["type"]]
        x, y, e = float(sx or 0.0), float(sy or 0.0), float(elev or 0.0)
        lo_x, hi_x, lo_y, hi_y = cx - HALF, cx + HALF, cy - HALF, cy + HALF
        poly = [[lo_x, lo_y], [hi_x, lo_y], [hi_x, hi_y], [lo_x, hi_y], [lo_x, lo_y]]
        from db.generate_on_demand import _insert_nodes_edges
        nodes = [{"id": rid, "name": name, "type": "Room", "x": x, "y": y, "elevation": e,
                  "local_x": cx, "local_y": cy, "width": 0.0, "height": 0.0, "z_level": 0,
                  "polygon": json.dumps([poly]),
                  # (the same style as a scene's room: "wall" must pass VALID_WALLS or the
                  # client discards the style and walls the room; 'courtyard' is what opens it)
                  "blob": {"style": {"kind": "courtyard", "floor": spec["floor"], "wall": "stone",
                                     "wild": True, "biome": parent["type"], "night": True},
                           "room_role": "wild", "privacy": 0}}]
        edges = [{"type": "CONTAINS", "from": structure_id, "to": rid}]
        for i, (pname, px, py, facing) in enumerate(props):
            lx_, ly_ = to_local(px, py)
            fdx, fdy = _rotate(facing[0], facing[1], angle)
            aid = f"{rid}_p{i:03d}"
            nodes.append({"id": aid, "name": pname, "type": "AssetPoint", "x": x, "y": y, "elevation": e,
                          "local_x": lx_, "local_y": ly_, "width": 0.0, "height": 0.0, "z_level": 0,
                          "polygon": "[]", "blob": {"yaw": round(math.atan2(fdx, fdy), 4)}})
            edges.append({"type": "CONTAINS", "from": rid, "to": aid})
        door_path = json.dumps([[round(door_wall[0], 3), round(door_wall[1], 3)]])
        edges += [{"type": "CONNECTS_TO", "from": rid, "to": entrance, "locked": False, "lock_dc": 0,
                   "path": door_path, "kind": "normal"},
                  {"type": "CONNECTS_TO", "from": entrance, "to": rid, "locked": False, "lock_dc": 0,
                   "path": door_path, "kind": "normal"}]
        arrive_path = json.dumps([[round(arrive[0], 3), round(arrive[1], 3)]])
        edges += [{"type": "CONNECTS_TO", "from": parent["id"], "to": rid, "locked": False, "lock_dc": 0,
                   "path": arrive_path},
                  {"type": "CONNECTS_TO", "from": rid, "to": parent["id"], "locked": False, "lock_dc": 0,
                   "path": arrive_path}]
        blob["wild_host"] = {"room": rid, "entrance": entrance,
                             "center": [round(cx, 3), round(cy, 3)], "door": [round(door[0], 3), round(door[1], 3)],
                             "door_wall": [round(door_wall[0], 3), round(door_wall[1], 3)],
                             "door_dir": [round(ddx, 5), round(ddy, 5)],
                             "door_plan": [round(door_plan[0], 3), round(door_plan[1], 3)]}
        conn.execute("BEGIN TRANSACTION")
        try:
            # the point stepped into the interior; it steps onto the open ground now
            # (two directed deletes: Kuzu refuses an undirected DELETE)
            conn.execute("MATCH (p:LocationNode {id: $p})-[e:CONNECTS_TO]->(r:LocationNode)"
                         "<-[:CONTAINS]-(s:LocationNode {id: $s}) WHERE r.type = 'Room' DELETE e",
                         {"p": parent["id"], "s": structure_id})
            conn.execute("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)"
                         "-[e:CONNECTS_TO]->(p:LocationNode {id: $p}) WHERE r.type = 'Room' DELETE e",
                         {"p": parent["id"], "s": structure_id})
            _insert_nodes_edges(conn, nodes, edges)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        # The blob goes AFTER the commit, never inside it: a mill's blob carries its `machine` (several KB) and a
        # ROLLBACK of a >1.5 KB STRING update wedges the row (Kuzu law; memory kuzu-rollback-wedges-big-string).
        # Losing this write cannot host the place twice: needs_host also answers False once the wild room exists.
        try:
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                         {"id": structure_id, "b": json.dumps(blob)})
        except Exception as exc:
            print(f"[open_country] {structure_id}: wild_host blob not written after the host commit: {exc}")
        print(f"[open_country] {name} ({structure_id}) hosts its place: {rid}, door to {entrance}, "
              f"{len(props)} props")
        return rid


# ---------------------------------------------------------------------------
# The forge: a wilderness point's setting (new worlds only)
# ---------------------------------------------------------------------------
def forge_setting(x, y, water, terrain, rivers, woods, mountain_tree, mountain_polys, coast_points=()):
    """The setting record of a wilderness point, computed by
    db/settlement_setting.topographic_setting with a SCENE-sized radius (the
    towns' is their map's, 4-13 units). Its `river` also carries `bearing_deg`,
    the bearing to the nearest river line, which a scene needs to put its water
    on the right side (river_setting reports only the flow and the crossings of
    its disc). Old worlds have none; scene_meta falls back on the biome."""
    from db import settlement_setting as ss

    st = ss.topographic_setting(x, y, SCENE_RADIUS, water, terrain, rivers, woods,
                                mountain_tree, mountain_polys, coast_points)
    river = st.get("river")
    if river is not None:
        near = rivers.near(x, y, ss.RIVER_RECORD)
        if near:
            from shapely.geometry import Point
            from shapely.ops import nearest_points
            q = nearest_points(near[0][1]["line"], Point(x, y))[0]
            river["bearing_deg"] = round(ss.bearing(x, y, q.x, q.y), 1)
    if ss.CROSSING_RULE >= 2:
        st["crossing_rule"] = int(ss.CROSSING_RULE)     # (PLAN_CT2 X1) the marker: its roads cross as the rule says
    return st


# ---------------------------------------------------------------------------
# THE WILD BUBBLE (Living Places epic 2, phase 1, 2026-10-05)
#
# At a wilderness place the world's clock passes did nothing at all: the
# schedule pass returned at `_player_settlement` (a scene and its landmarks sit
# under no Settlement, Village or Fortification) and the idle pulse returned for
# anything but a fort, so no feet-lane ever stepped and a companion's follow
# tail never moved. `player_wild` is the ONE recogniser; tick_engine's
# `_schedule_pass` and main.py's idle pulse both ask it, AFTER the settlement
# and the venue (a county inn also sits under no settlement). It keys on WHAT
# the place is -- never on "an ancestor reaches the County": inns, war fields,
# mines and toll houses all sit directly under the County too.
#
# A wild pass is the venue pass's cousin: the feet lanes step, the place's own
# people stand at their work by day and in their beds by night, and that is all.
# No pump, no league, no LLM, no npc_scene, no priority queue: those assume a
# Fortification roster and drop strangers (df415cf is the precedent).
# ---------------------------------------------------------------------------
def _rows_of(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _player_cid(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def wild_structure_of(conn, room_id):
    """The wild place (a Structure) this Room stands in, or None.

    A wild place is a scene Structure (`blob.wild_scene`: a point's own scene, or an
    outdoor landmark that became one) or a Structure whose parent is a wilderness
    point (a biome node): a wilderness landmark, scene or built. It is NEVER:
      * a venue (a county inn: venue_life.world_venues()["by_sid"]),
      * the war field (`blob.war_field`),
      * the roadside camp (`blob.camp`)
    however its blob or parentage reads. A Structure is asked through its own
    parent, so a Room that stands under a Settlement, a fort, a toll house or the
    County itself answers None."""
    if not room_id:
        return None
    for sid, raw, ptype in _rows_of(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
            "WHERE b.type = 'Structure' AND r.type = 'Room' "
            "RETURN b.id, b.blob, p.type ORDER BY b.id, p.id", {"r": room_id}):
        blob = _blob(raw)
        if blob.get("camp") or blob.get("war_field"):
            continue
        if not (blob.get("wild_scene") or ptype in BIOMES or (ptype == "Mine" and _stamped_kind(blob) == "Mine Shaft")):
            continue
        from db import venue_life
        if sid in venue_life.world_venues(conn)["by_sid"]:
            continue
        return sid
    return None


def player_wild(conn, locations, player_id=None):
    """The Structure of the wild place the player stands inside, or None (see
    wild_structure_of). `locations` is the live position map (cid -> room id)."""
    pid = player_id or _player_cid(conn)
    room = (locations or {}).get(pid) if pid else None
    return wild_structure_of(conn, room) if room else None


# structure id -> that place's folk for one day. Only a NON-empty answer is kept:
# an occupant minted after the first pass (world_building mints a peopled
# landmark's folk on first entry) must not be hidden for the day by a cached empty.
_HOUSE = {}


def reset_caches():
    """Forget every cached answer (probes switch worlds and clocks)."""
    _HOUSE.clear()


def _wild_house(conn, structure_id, day):
    """{"work": the room the place's folk keep by day, "staff": [{cid, bed, [work]}]}
    for one wild place on one date (a soul's own `work`, at a host, wins).

    WHO BELONGS HERE: a soul anchored (LOCATED_IN) on this Structure who has a bed
    (SLEEPS_AT) in one of its own rooms. The anchor alone is not enough -- a
    companion who rode in with the lord, or one the dev door brought, is anchored on
    the structure too (journey_runtime.arrive_party, place_npc) and is a VISITOR:
    putting him to work or to bed here would strand him when the party walks on."""
    hit = _HOUSE.get(structure_id)
    if hit is not None and hit["day"] == day.toordinal():
        return hit
    from db import venue_life
    from db.ages import is_infant
    from move_engine import entrance_room_of    # (here, not above: move_engine imports this module)

    mine = {r[0] for r in _rows_of(conn, "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                                         "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"b": structure_id})}
    srows = _rows_of(conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "RETURN c.id, c.dob, c.roles ORDER BY c.id", {"b": structure_id})
    beds = {}
    if srows:
        for cid, rid in _rows_of(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                                       "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id",
                                 {"ids": [r[0] for r in srows]}):
            if rid in mine:
                beds.setdefault(cid, rid)
    staff = []
    for cid, dob, roles in srows:
        if cid not in beds:
            continue          # a visitor, not one of the place's own
        if "Player" in (roles or []):
            continue
        if is_infant(venue_life._age_on(dob, day)):
            continue          # a babe goes where she is carried (presence_seed)
        staff.append({"cid": cid, "bed": beds[cid]})
    work = entrance_room_of(structure_id) if staff else None
    wild = wild_room_of(conn, structure_id) if staff else None
    if wild is not None and wild["id"] == work and len(mine) > 1:
        # A HOST (the look spike): the door opens onto the open ground, so the entrance room
        # is the wild room. Its folk work out of doors AND in: by turns (keyed on their
        # ids' order), the kinds whose work is outside (OUTDOOR_WORK: the shepherd at his
        # fold, the hunter) sending their first soul out, the rest (the lighthouse keeper)
        # their first one in, to the interior room the front door opens into.
        inside = _one(conn, "MATCH (w:LocationNode {id: $w})-[:CONNECTS_TO]->(r:LocationNode)"
                            "<-[:CONTAINS]-(s:LocationNode {id: $s}) WHERE r.type = 'Room' "
                            "RETURN r.id ORDER BY r.id LIMIT 1", {"w": wild["id"], "s": structure_id})
        if inside is not None:
            row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": structure_id})
            _rb = _blob(row[1]) if row else {}
            out_first = (kind_of(_rb, row[0]) or _stamped_kind(_rb)) in OUTDOOR_WORK if row else True
            for i, s in enumerate(staff):
                s["work"] = wild["id"] if (i % 2 == 0) == out_first else inside[0]
    house = {"day": day.toordinal(), "staff": staff, "work": work}
    if staff:
        _HOUSE[structure_id] = house
    return house


def _still_here(conn, structure_id, staff):
    """The cached staff who are STILL the place's own today: alive and still anchored
    (LOCATED_IN) on this Structure. The day's cache is read once and kept, so a soul
    who dies or is moved away after it was filled would otherwise be walked to his
    bench or his bed until midnight (a corpse put to work). Asked of EVERY pass --
    one small read -- so only the cache's membership is ever a day old, never the
    answer to "is he alive"."""
    if not staff:
        return []
    here = {r[0] for r in _rows_of(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
              "WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"b": structure_id, "ids": [s["cid"] for s in staff]})}
    return [s for s in staff if s["cid"] in here]


def wild_pass(conn, structure_id, day, minute_of_day, locations, *, held=(), player_id=None, now_abs=None):
    """One step of a wild place's bubble, POSITIONS ONLY (venue_life.venue_pass's
    shape): the place's own folk at their work by day, in their beds by night
    (world_clock.household_night_hour, the household's night for the date). The live
    position map only -- no write to the graph, no LLM. `held` (whom another engine's
    feet own: the parley, the road, a tail, a walk) and the player are never moved.
    Returns how many moved."""
    import world_clock
    from db import venue_life
    day = venue_life._as_date(day)
    if day is None:
        return 0
    if now_abs is None:
        try:
            from db import drama_engine
            now_abs = drama_engine.abs_of(day, minute_of_day) if day else 0
        except Exception:
            now_abs = (day.toordinal() * 1440 + int(minute_of_day)) if day else 0
    house = _wild_house(conn, structure_id, day)
    staff = _still_here(conn, structure_id, house["staff"])
    if not staff:
        return 0
    skip = set(held)
    if player_id:
        skip.add(player_id)
    night = world_clock.household_night_hour(day, (int(minute_of_day) // 60) % 24)
    moved = 0
    for s in staff:
        cid = s["cid"]
        if cid in skip:
            continue
        target = (s["bed"] if night else None) or s.get("work") or house["work"]
        if target and locations.get(cid) != target:
            from db import idle_engine
            fort_id = idle_engine.fort_of_room(conn, target)
            res = idle_engine.send_to(
                conn, fort_id, cid, "", target, "",
                locations, now_abs, why="wild_staff_rota")
            if res == "placed":
                moved += 1
    return moved


# ---------------------------------------------------------------------------
# Leaving (R1.5): the `parent` a wild place's building payload names
# ---------------------------------------------------------------------------
def _county_of(conn, node_id, hops=5):
    """{id, name} of the County at or above this node (single-hop walks up CONTAINS:
    Kuzu's variable-length paths are not trusted), or None."""
    cur = node_id
    for _hop in range(hops):
        row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.id, n.name, n.type", {"id": cur})
        if row is None:
            return None
        if row[2] == "County":
            return {"id": row[0], "name": row[1]}
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        if up is None:
            return None
        cur = up[0]
    return None


def parent_ref(conn, node_id):
    """{id, name, type, county} of a node a building payload names as the place you
    step OUT to when it is not a town: the wilderness point (a scene's own point, a
    landmark's point), or what a county inn stands under (its Traveler's Inn POI,
    else the County). `county` is the County at or above it ({id, name} or None), so
    a client leaving by Backspace can ascend to the county map from any of them."""
    row = _one(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.id, n.name, n.type", {"id": node_id})
    if row is None:
        return None
    return {"id": row[0], "name": row[1], "type": row[2], "county": _county_of(conn, row[0])}


def wild_parent(conn, structure_id):
    """`parent` for a wild place: the wilderness POINT that holds this Structure (a
    point's scene -> the point; a wilderness landmark -> its point), or None."""
    p = _biome_parent(conn, structure_id)
    return parent_ref(conn, p["id"]) if p else None
